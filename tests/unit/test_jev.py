import json
import threading
from dataclasses import replace
from datetime import UTC, datetime
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from urllib.request import HTTPHandler
from urllib.response import addinfourl

import pytest

from solana_quant.decision.jev import MODEL, URL, ArchiveBackend, HttpResponse, JevBackend, urllib_transport
from solana_quant.decision.router import RouterBackend
from solana_quant.decision.types import Decision, DecisionRequest, Option
from solana_quant.screening.config import Gate, ScreeningConfig

KEY = "sentinel-secret-not-for-output"
OPTIONS = (Option("enter", "Enter"), Option("skip", "Skip"))


@pytest.fixture
def request_data():
    return DecisionRequest("entry", "mint", datetime(2026, 1, 1, tzinfo=UTC), {"features": {}}, OPTIONS, "skip")


def response(status=200, *, choice="enter", probabilities=None, tokens=5, retry_after=None):
    payload = {
        "answers": {"entry": {
            "choice": choice, "probabilities": {"enter": .8, "skip": .2} if probabilities is None else probabilities,
            "untrusted_text": KEY,
        }},
        "usage": {"input_tokens": tokens},
    }
    return HttpResponse(status, json.dumps(payload).encode(), retry_after)


class FakeTransport:
    def __init__(self, responses, latency=0.25):
        self.responses = iter(responses)
        self.latency = latency
        self.now = 0.0
        self.delays = []
        self.timeouts = []
        self.body = None

    def __call__(self, url, body, headers, timeout):
        assert url == URL
        assert headers == {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}
        self.body = json.loads(body)
        self.timeouts.append(timeout)
        self.now += self.latency
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return result

    def sleep(self, delay):
        self.delays.append(delay)
        self.now += delay


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", KEY)

    def make(*responses, budget=10, latency=.25):
        transport = FakeTransport(responses, latency)
        path = tmp_path / "attempts.jsonl"
        backend = JevBackend(transport, max_calls=budget, archive=path, sleep=transport.sleep,
                             clock=lambda: transport.now)
        return transport, path, backend

    return make


def test_success_retry_and_replay(setup, request_data):
    transport, path, backend = setup(response(429, retry_after="3"), response(tokens=7))
    decision = backend.decide(request_data)
    assert transport.body == {
        "model": MODEL, "state": {"features": {}},
        "questions": {"entry": {"type": "choice",
                                "instructions": "Select the entry decision supported by the supplied state.",
                                "criteria": {"enter": "Enter", "skip": "Skip"}}},
    }
    assert transport.delays == [3]
    assert transport.timeouts == [30, 26.75]
    assert decision == Decision("enter", {"enter": .8, "skip": .2}, "jev", MODEL, "ok",
                                2, 3.5, 12, 12 * .042e-6, None)
    replay = ArchiveBackend(path)
    assert replay.decide(request_data) == decision
    assert replay.decide(replace(request_data, mint="unknown")).detail == "not_archived"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(row["attempt"], row["http_status"], row["status"]) for row in rows] == [
        (1, 429, "retry"), (2, 200, "ok"),
    ]
    assert rows[-1]["answer"] == {"choice": "enter", "probabilities": {"enter": .8, "skip": .2}}
    assert KEY not in path.read_text()
    assert KEY not in str(decision)


@pytest.mark.parametrize(("responses", "budget", "latency", "status", "reason", "attempts", "delays"), [
    ((response(529),) * 3, 10, .25, "error", "http_529", 3, [1, 2]),
    ((response(529),) * 2 + (response(500),), 10, .25, "error", "http_500", 3, [1, 2]),
    ((response(500),), 10, .25, "error", "http_500", 1, []),
    ((response(429, retry_after="30"),), 10, .25, "error", "deadline_exceeded", 1, []),
    ((response(),), 10, 30, "error", "deadline_exceeded", 1, []),
    ((response(429),), 1, .25, "abstain", "budget_exhausted", 1, []),
    ((), 0, .25, "abstain", "budget_exhausted", 0, []),
    ((TimeoutError(KEY),), 10, .25, "error", "timeout", 1, []),
    ((RuntimeError(KEY),), 10, .25, "error", "transport_error", 1, []),
])
def test_attempt_limits(setup, request_data, responses, budget, latency, status, reason, attempts, delays):
    transport, path, backend = setup(*responses, budget=budget, latency=latency)
    decision = backend.decide(request_data)
    assert (decision.choice, decision.status, decision.detail, decision.attempts) == ("skip", status, reason, attempts)
    assert transport.delays == delays
    assert len(transport.timeouts) == attempts
    assert ArchiveBackend(path).decide(request_data) == decision
    assert KEY not in str(decision)
    assert KEY not in path.read_text()


@pytest.mark.parametrize(("invalid", "reason"), [
    (HttpResponse(200, b"malformed"), "invalid_json"),
    (HttpResponse(200, b"{}"), "missing_answer"),
    (response(choice=KEY), "invalid_choice"),
    (response(probabilities={"enter": .5, KEY: .5}), "invalid_probabilities"),
    (response(probabilities={"enter": float("nan"), "skip": .2}), "invalid_probabilities"),
    (response(probabilities={"enter": float("inf"), "skip": .2}), "invalid_probabilities"),
    (response(probabilities={"enter": -.1, "skip": 1.1}), "invalid_probabilities"),
    (response(probabilities={"enter": True, "skip": 0}), "invalid_probabilities"),
    (response(probabilities={"enter": .7, "skip": .2}), "invalid_probabilities"),
])
def test_invalid_responses(setup, request_data, invalid, reason):
    _, path, backend = setup(invalid)
    decision = backend.decide(request_data)
    assert (decision.choice, decision.status, decision.detail, decision.attempts) == ("skip", "error", reason, 1)
    assert KEY not in str(decision)
    assert KEY not in path.read_text()


def test_retry_sleep_overrun_preserves_attempt_without_usage(setup, request_data, monkeypatch):
    transport, path, backend = setup(HttpResponse(429, b"{}", "1"))

    def oversleep(delay):
        transport.sleep(delay + 30)

    monkeypatch.setattr(backend, "_sleep", oversleep)
    decision = backend.decide(request_data)
    assert decision.detail == "deadline_exceeded"
    assert decision.attempts == 1
    assert decision.input_tokens == decision.cost_usd == 0
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows[0]["attempt"] == 1
    assert rows[0]["usage"] == {"input_tokens": None}
    assert rows[1]["attempt"] is None
    assert ArchiveBackend(path).decide(request_data) == decision


def test_reads_key_at_call_time_and_stops_after_success(setup, request_data, monkeypatch):
    transport, path, backend = setup(response(), budget=1)
    monkeypatch.delenv("TYPESAFE_API_KEY")
    assert backend.decide(request_data).detail == "missing_api_key"
    monkeypatch.setenv("TYPESAFE_API_KEY", KEY)
    assert backend.decide(request_data).status == "ok"
    next_request = replace(request_data, mint="next")
    decision = backend.decide(next_request)
    assert (decision.attempts, decision.status, decision.detail) == (0, "abstain", "budget_exhausted")
    assert len(transport.timeouts) == 1
    assert ArchiveBackend(path).decide(next_request) == decision


def test_default_transport_refuses_redirect(monkeypatch):
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            paths.append(self.path)
            if self.headers["Authorization"] != f"Bearer {KEY}":
                self.send_error(401)
                return
            self.send_response(307)
            self.send_header("Location", "/redirected")
            self.end_headers()

    try:
        server = HTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        # Feed the actual opener a stub response when the sandbox blocks loopback.
        def stub_open(self, request):
            paths.append(request.selector)
            headers = Message()
            headers["Location"] = "/redirected"
            result = addinfourl(BytesIO(b""), headers, request.full_url, 307)
            result.msg = "Temporary Redirect"
            return result

        monkeypatch.setattr(HTTPHandler, "http_open", stub_open)
        result = urllib_transport("http://localhost/entry", b"{}", {"Authorization": f"Bearer {KEY}"}, 2)
        assert result.status == 307
        assert paths == ["/entry"]
        assert KEY not in str(result)
        return
    with server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            result = urllib_transport(f"http://127.0.0.1:{server.server_port}/entry", b"{}", {
                "Authorization": f"Bearer {KEY}",
            }, 2)
            assert result.status == 307
            assert paths == ["/entry"]
            assert KEY not in str(result)
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize(("observations", "escalates"), [
    ({"liquidity_usd": 10, "mint_authority_revoked": True, "freeze_authority_revoked": True}, True),
    ({"liquidity_usd": 10, "mint_authority_revoked": True, "freeze_authority_revoked": True, "creator_pct": 1}, False),
    ({"liquidity_usd": 0, "mint_authority_revoked": True, "freeze_authority_revoked": True}, False),
    ({"liquidity_usd": 10, "mint_authority_revoked": True}, False),
    ({"liquidity_usd": 10, "freeze_authority_revoked": True}, False),
    ({"mint_authority_revoked": True, "freeze_authority_revoked": True}, False),
])
def test_router_uses_gate_fields(setup, request_data, observations, escalates):
    transport, _, fallback = setup(response())
    config = ScreeningConfig((
        Gate("unrelated liquidity label", "liquidity_usd", ">=", 10, "", ""),
        Gate("mint authority", "mint_authority_revoked", "==", True, "", ""),
        Gate("freeze authority", "freeze_authority_revoked", "==", True, "", ""),
        Gate("creator share", "creator_pct", "<", 10, "", ""),
    ), "version")
    request_data = replace(request_data, state={
        "features": {field: {"value": value, "reason": None} for field, value in observations.items()},
    })
    decision = RouterBackend(config, fallback).decide(request_data)
    assert decision.backend == "router"
    assert decision.detail == ("escalated" if escalates else "rules")
    assert len(transport.timeouts) == int(escalates)
    assert decision.model_version == (MODEL if escalates else "version")
