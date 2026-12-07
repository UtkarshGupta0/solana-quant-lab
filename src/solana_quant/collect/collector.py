"""Poll market data lookups and append raw responses, events, and run receipts."""

import base64
import hashlib
import json
import math
import time
import tomllib
from collections import deque
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import cycle
from pathlib import Path
from typing import ClassVar, Protocol, TextIO
from unicodedata import category
from uuid import uuid4

from solana_quant.collect import DEFAULT_USER_AGENT
from solana_quant.collect.dexscreener import SCHEMA_VERSION, SOURCE, Lookup, snapshot_events
from solana_quant.data.events import Event


@dataclass(frozen=True)
class CollectionConfig:
    _public_host: ClassVar[str] = "api.dexscreener.com"
    allowed_hosts: tuple[str, ...] = (_public_host,)
    max_requests_per_minute: int = 20
    max_requests: int = 100
    max_duration_s: float = 300
    user_agent: str = DEFAULT_USER_AGENT
    min_poll_interval_s: float = 30

    def __post_init__(self) -> None:
        if not isinstance(self.allowed_hosts, (tuple, list)) or any(
            not isinstance(host, str) or not host.strip() for host in self.allowed_hosts
        ):
            raise ValueError("allowed_hosts must be an array of host names")
        hosts = tuple(host.strip() for host in self.allowed_hosts)
        if any(host.lower() != self._public_host for host in hosts):
            raise ValueError(f"allowed_hosts may contain only {self._public_host}")
        object.__setattr__(self, "allowed_hosts", hosts)
        for name in ("max_requests_per_minute", "max_requests"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        _validate_duration(self.max_duration_s)
        _validate_duration(self.min_poll_interval_s, name="min_poll_interval_s")
        if (
            not isinstance(self.user_agent, str)
            or not self.user_agent.strip()
            or any(category(char) == "Cc" for char in self.user_agent)
        ):
            raise ValueError("user_agent must be a non-empty string without control characters")

    @classmethod
    def load(cls, path: Path) -> "CollectionConfig":
        with path.open("rb") as file:
            try:
                return cls(**tomllib.load(file))
            except TypeError as error:
                raise ValueError(f"invalid collector config: {error}") from error


def _validate_duration(seconds: float, *, name: str = "duration") -> None:
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} must be a positive finite number of seconds")


def read_lookup_entries(path: Path) -> list[str]:
    entries = (line.partition("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return list(dict.fromkeys(entry for entry in entries if entry))


def read_lookups(path: Path) -> list[Lookup]:
    """Read one token per line, with an optional pair: prefix for pair addresses."""
    return [
        Lookup(entry.removeprefix("pair:"), by_pair=entry.startswith("pair:"))
        for entry in read_lookup_entries(path)
    ]


class MarketLookup(Protocol):
    @property
    def url(self) -> str: ...

    @property
    def mint(self) -> str: ...

    @property
    def pool(self) -> str | None: ...


class Transport(Protocol):
    def request(
        self, method: str, url: str, *, timeout: float,
        body: bytes | None = None, content_type: str | None = None,
    ) -> tuple[int, bytes]: ...


class Clock(Protocol):
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...
    def now(self) -> datetime: ...


class SystemClock:
    monotonic = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    @staticmethod
    def now() -> datetime:
        return datetime.now(UTC)


def _append_json(file: TextIO, record: dict) -> None:
    file.write(json.dumps(record, allow_nan=False) + "\n")


SequenceRequest = bytes | tuple[bytes, list[Event]]


def collect[LookupT: MarketLookup](
    config: CollectionConfig,
    lookups: Sequence[LookupT],
    out: Path,
    *,
    transport: Transport,
    clock: Clock,
    duration: float | None = None,
    source: str = SOURCE,
    endpoint: str | None = None,
    decoder: Callable[[LookupT, bytes, datetime], list[Event]] | None = None,
    sequence: Callable[[LookupT], Generator[SequenceRequest, tuple[bytes, datetime], list[Event]]] | None = None,
    once: bool = False,
    skipped_count: Callable[[], int] | None = None,
) -> dict:
    """Poll lookups. After the initial POST, sequences can yield events with the next POST body."""
    if duration is not None:
        _validate_duration(duration)
    limit = min(config.max_duration_s, duration) if duration is not None else config.max_duration_s
    out.mkdir(parents=True, exist_ok=True)
    started = clock.now()
    deadline = clock.monotonic() + limit
    recent: deque[float] = deque()
    last_requested: dict[tuple[str, str, str | None], float] = {}
    request_spacing = 60 / config.max_requests_per_minute
    consecutive_forbidden = 0
    source_label = "DexScreener" if source == SOURCE else source
    run_id = uuid4().hex
    counts = {"requests": 0, "responses": 0, "retries": 0, "snapshots": 0, "errors": 0}

    with (
        (out / "raw.jsonl").open("a", encoding="utf-8", buffering=1) as raw,
        (out / "events.jsonl").open("a", encoding="utf-8", buffering=1) as events,
    ):
        def write_error(lookup: MarketLookup, received: datetime, failure: str) -> None:
            events.write(Event(
                source=source, kind="collection_error", mint=lookup.mint, pool=lookup.pool,
                event_time=received, known_time=received, schema_version=SCHEMA_VERSION,
                payload={"id": f"{run_id}:{counts['requests']}", "url": lookup.url, "error": failure},
            ).to_canonical_json() + "\n")
            counts["errors"] += 1

        def write_observations(observations: list[Event]) -> None:
            for observation in observations:
                events.write(observation.to_canonical_json() + "\n")
            counts["snapshots"] += len(observations)

        for lookup in (lookups if once else cycle(lookups)):
            url = lookup.url
            method = getattr(lookup, "method", "GET")
            steps = sequence(lookup) if sequence is not None else None
            request = next(steps) if steps is not None else getattr(lookup, "body", None)
            requests_before_lookup = counts["requests"]
            later_step = False
            pending_error = None

            # POST lookups can share an endpoint while polling different mints.
            poll_key = (method, url, lookup.mint if method == "POST" else None)
            retry = 0
            ready_at = clock.monotonic()
            while counts["requests"] < config.max_requests:
                now = clock.monotonic()
                if now >= deadline:
                    break
                while recent and recent[0] + 60 <= now:
                    recent.popleft()
                if recent:
                    ready_at = max(ready_at, recent[-1] + request_spacing)
                if len(recent) >= config.max_requests_per_minute:
                    ready_at = max(ready_at, recent[0] + 60)
                if not later_step and poll_key in last_requested:
                    ready_at = max(ready_at, last_requested[poll_key] + config.min_poll_interval_s)
                if now < ready_at:
                    clock.sleep(min(ready_at, deadline) - now)
                    continue

                recent.append(now)
                if not later_step:
                    last_requested[poll_key] = now
                counts["requests"] += 1
                counts["retries"] += int(retry > 0)
                retryable = False
                try:
                    if method == "POST":
                        status, body = transport.request(
                            method, url, timeout=deadline - now, body=request,
                            content_type="application/json",
                        )
                    else:
                        status, body = transport.request(method, url, timeout=deadline - now)
                except OSError as error:
                    consecutive_forbidden = 0
                    received = clock.now()
                    failure = str(error) if steps is None else "Authenticated HTTP request failed"
                    if steps is not None:
                        _append_json(raw, {
                            "run_id": run_id, "url": url, "status": None,
                            "received_time": received.isoformat(), "schema_version": SCHEMA_VERSION,
                            "sha256": None, "body_base64": None,
                        })
                else:
                    consecutive_forbidden = consecutive_forbidden + 1 if status == 403 else 0
                    received = clock.now()
                    counts["responses"] += 1
                    _append_json(raw, {
                        "run_id": run_id, "url": url, "status": status,
                        "received_time": received.isoformat(), "schema_version": SCHEMA_VERSION,
                        "sha256": hashlib.sha256(body).hexdigest(),
                        "body_base64": base64.b64encode(body).decode("ascii"),
                    })
                    if 200 <= status < 300:
                        try:
                            if steps is not None:
                                try:
                                    request = steps.send((body, received))
                                except StopIteration as done:
                                    observations = done.value
                                else:
                                    later_step = True
                                    retry = 0
                                    ready_at = clock.monotonic()
                                    pending_error = (received, "request or duration limit interrupted lookup")
                                    if isinstance(request, tuple):
                                        request, observations = request
                                        write_observations(observations)
                                    continue
                            elif decoder is not None:
                                observations = decoder(lookup, body, received)
                            elif isinstance(lookup, Lookup):
                                observations = snapshot_events(lookup, body, received)
                            else:
                                raise TypeError("a decoder is required for this lookup")
                        except (TypeError, ValueError, RecursionError) as error:
                            failure = f"invalid {source_label} response: {error}"
                        else:
                            # A bundle sequence sees successful responses. Count HTTP retries here too.
                            if source == "pump_bundle":
                                observations = [
                                    replace(event, payload={
                                        **event.payload, "requests": counts["requests"] - requests_before_lookup,
                                    }) if event.kind == "bundle" else event
                                    for event in observations
                                ]
                            write_observations(observations)
                            pending_error = None
                            break
                    else:
                        failure = f"HTTP {status}"
                        retryable = status == 429 or 500 <= status < 600

                if steps is None:
                    write_error(lookup, received, failure)
                else:
                    pending_error = (received, failure)
                if not retryable or retry == 2:
                    break
                ready_at = clock.monotonic() + 2**retry
                retry += 1

            if steps is not None:
                steps.close()
                if pending_error is not None:
                    write_error(lookup, *pending_error)

            if (
                consecutive_forbidden == 3
                or counts["requests"] >= config.max_requests
                or clock.monotonic() >= deadline
            ):
                break

    reason = "no_lookups"
    if consecutive_forbidden == 3:
        reason = "forbidden"
    elif lookups:
        if counts["requests"] >= config.max_requests:
            reason = "max_requests"
        elif clock.monotonic() >= deadline:
            reason = "max_duration_s"
        else:
            reason = "lookups_exhausted"
    receipt = {
        "run_id": run_id, "schema_version": SCHEMA_VERSION, "started_time": started.isoformat(),
        "finished_time": clock.now().isoformat(), "stop_reason": reason, **counts,
    }
    if skipped_count is not None:
        receipt["skipped"] = skipped_count()
    if endpoint is not None:
        receipt["url"] = endpoint
    with (out / "runs.jsonl").open("a", encoding="utf-8") as runs:
        _append_json(runs, receipt)
    return receipt
