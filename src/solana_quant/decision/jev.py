"""Bounded SystemOne decisions and offline replay of their attempt archive."""

import json
import math
import os
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from threading import Lock

from .types import Decision, DecisionRequest, Option, _json_default

URL = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-1.14.0"
DEADLINE_S = 30.0
INPUT_TOKEN_USD = 0.042e-6
RETRYABLE = {429, 529}


def build_body(request: DecisionRequest) -> bytes:
    return json.dumps({
        "model": MODEL,
        "state": request.state,
        "questions": {"entry": {
            "type": "choice",
            "instructions": "Select the entry decision supported by the supplied state.",
            "criteria": {option.name: option.description for option in request.options},
        }},
    }, default=_json_default, allow_nan=False).encode("utf-8")


def parse_response(payload: object, options: tuple[Option, ...]) -> tuple[str, dict[str, float]]:
    try:
        answer = payload["answers"]["entry"]
        choice = answer["choice"]
        probabilities = answer["probabilities"]
    except (KeyError, TypeError):
        raise ValueError("missing_answer") from None
    names = {option.name for option in options}
    if not isinstance(choice, str) or choice not in names:
        raise ValueError("invalid_choice")
    if (
        not isinstance(probabilities, dict)
        or probabilities.keys() != names
        or any(type(p) not in (int, float) or not 0 <= p <= 1 for p in probabilities.values())
        or abs(math.fsum(probabilities.values()) - 1) > 1e-6
    ):
        raise ValueError("invalid_probabilities")
    return choice, {name: float(probabilities[name]) for name in sorted(names)}


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    retry_after: str | None = None


def urllib_transport(url: str, body: bytes, headers: dict[str, str], timeout: float) -> HttpResponse:
    # Keep network modules unloaded until the opt-in transport actually runs.
    urllib_request = import_module("urllib.request")
    urllib_error = import_module("urllib.error")
    from solana_quant.collect.http_transport import _NoRedirect

    request = urllib_request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}), _NoRedirect())
    try:
        response = opener.open(request, timeout=timeout)
    except urllib_error.HTTPError as error:
        response = error
    except urllib_error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise TimeoutError("Jev transport timed out") from None
        raise
    with response:
        return HttpResponse(response.code, response.read(), response.headers.get("Retry-After"))


def _decode(body: bytes) -> object:
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None


def _input_tokens(payload: object) -> int | None:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
    # Bound the token count to the range of a signed 64-bit API counter.
    return tokens if type(tokens) is int and 0 <= tokens < 2**63 else None


def _retry_delay(value: str | None, attempt: int) -> float:
    try:
        delay = float(value)
    except (ValueError, TypeError):
        delay = -1
    return delay if delay >= 0 else float(2 ** (attempt - 1))


class JevBackend:
    def __init__(
        self, transport: Callable[..., HttpResponse] = urllib_transport, *,
        max_calls: int, archive: Path,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if type(max_calls) is not int or max_calls < 0:
            raise ValueError("max_calls must be a non-negative integer")
        self._transport = transport
        self._remaining = max_calls
        self._archive = Path(archive)
        self._sleep = sleep
        self._clock = clock
        self._lock = Lock()
        self._archive.touch(exist_ok=True)

    def _append(self, request: DecisionRequest, **record: object) -> None:
        with self._archive.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps({
                "request_hash": request.request_hash, "model": MODEL, **record,
            }, sort_keys=True, allow_nan=False) + "\n")

    def decide(self, request: DecisionRequest) -> Decision:
        with self._lock:
            return self._decide(request)

    def _decide(self, request: DecisionRequest) -> Decision:
        started = self._clock()
        key = os.environ.get("TYPESAFE_API_KEY") if self._remaining else None
        if not key:
            status, reason = ("error", "missing_api_key") if self._remaining else ("abstain", "budget_exhausted")
            decision = Decision(request.default, {}, "jev", MODEL, status, 0, self._clock() - started, 0, 0.0, reason)
            # Preserve outcomes even when there was no HTTP attempt.
            self._append(request, attempt=None, decision=asdict(decision))
            return decision

        body = build_body(request)
        deadline = started + DEADLINE_S
        total_tokens = 0
        delay = 0.0
        for attempt in range(1, 4):
            if delay:
                self._sleep(delay)
            attempt_start = self._clock()
            if attempt_start >= deadline:
                decision = Decision(
                    request.default, {}, "jev", MODEL, "error", attempt - 1,
                    attempt_start - started, total_tokens, total_tokens * INPUT_TOKEN_USD, "deadline_exceeded",
                )
                self._append(request, attempt=None, decision=asdict(decision))
                return decision
            response = None
            try:
                self._remaining -= 1
                response = self._transport(URL, body, {
                    "Authorization": f"Bearer {key}", "Content-Type": "application/json",
                }, deadline - attempt_start)
            except TimeoutError:
                reason = "timeout"
            except Exception:  # noqa: BLE001
                # Transport exceptions may embed the request and its credentials.
                reason = "transport_error"

            latency = self._clock() - attempt_start
            http_status = response.status if response is not None else None
            payload = _decode(response.body) if response is not None else None
            tokens = _input_tokens(payload)
            total_tokens += tokens or 0
            status = "error"
            answer = None
            retry = False
            if self._clock() >= deadline:
                reason = "deadline_exceeded"
            elif http_status == 200:
                if payload is None:
                    reason = "invalid_json"
                else:
                    try:
                        choice, probabilities = parse_response(payload, request.options)
                    except ValueError as error:
                        reason = str(error)
                    else:
                        status, reason = "ok", None
                        answer = {"choice": choice, "probabilities": probabilities}
            elif http_status is not None:
                reason = f"http_{http_status}"
                if http_status in RETRYABLE and attempt < 3:
                    delay = _retry_delay(response.retry_after, attempt)
                    if not self._remaining:
                        status, reason = "abstain", "budget_exhausted"
                    elif delay >= deadline - self._clock():
                        reason = "deadline_exceeded"
                    else:
                        retry = True

            decision = Decision(
                answer["choice"] if answer else request.default,
                answer["probabilities"] if answer else {},
                "jev", MODEL, status, attempt, self._clock() - started,
                total_tokens, total_tokens * INPUT_TOKEN_USD, reason,
            )
            self._append(
                request, attempt=attempt, http_status=http_status, answer=answer, usage={"input_tokens": tokens},
                latency_s=latency, status="retry" if retry else status, reason=reason,
                decision=None if retry else asdict(decision),
            )
            if not retry:
                return decision
        raise AssertionError("Jev retry limit exceeded")


class ArchiveBackend:
    def __init__(self, path: Path) -> None:
        self._decisions: dict[str, Decision] = {}
        with Path(path).open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                request_hash = row["request_hash"]
                if row["decision"] is None:
                    self._decisions.pop(request_hash, None)
                else:
                    self._decisions[request_hash] = Decision(**row["decision"])

    def decide(self, request: DecisionRequest) -> Decision:
        decision = self._decisions.get(request.request_hash)
        if decision is None:
            return Decision(request.default, {}, "jev", MODEL, "error", 0, 0.0, 0, 0.0, "not_archived")
        return decision
