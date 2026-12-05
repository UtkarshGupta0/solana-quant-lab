import base64
import hashlib
import io
import json
from collections import deque
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from urllib.error import HTTPError

import pytest

from solana_quant import __version__
from solana_quant.cli import main
from solana_quant.collect.collector import CollectionConfig, collect
from solana_quant.collect.dexscreener import BASE_URL, Lookup, snapshot_events
from solana_quant.collect.http_transport import HttpTransport

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "dexscreener"
CONFIG = Path(__file__).resolve().parents[2] / "configs" / "data" / "dexscreener.toml"
START = datetime(2026, 12, 4, tzinfo=UTC)
TOKEN = Lookup("SyntheticMint")
PAIR = Lookup("SyntheticPair", by_pair=True)


class FakeClock:
    def __init__(self):
        self.elapsed = 0
        self.sleeps = []

    def monotonic(self):
        return self.elapsed

    def now(self):
        return START + timedelta(seconds=self.elapsed)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.elapsed += seconds


class FakeTransport:
    def __init__(self, clock, responses):
        self.clock = clock
        self.responses = deque(responses)
        self.calls = []

    def request(self, method, url, *, timeout):
        self.calls.append((method, url, self.clock.monotonic(), timeout))
        response = self.responses.popleft()
        if isinstance(response, OSError):
            raise response
        return response


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_transport_rejects_requests_before_opening():
    def unexpected_open(*args, **kwargs):
        pytest.fail("disallowed request reached opener")

    transport = HttpTransport(["api.dexscreener.com"], unexpected_open)
    for method, url in [
        ("POST", TOKEN.url),
        ("GET", "https://api.dexscreener.com.example/path"),
        ("GET", "https://elsewhere.example@api.dexscreener.com/path"),
        ("GET", "http://api.dexscreener.com/path"),
        ("GET", "https://api.dexscreener.com:8443/path"),
        ("GET", "https://api.dexscreener.com\\@elsewhere.example/path"),
    ]:
        with pytest.raises(ValueError):
            transport.request(method, url, timeout=1)


@pytest.mark.parametrize("configured", [False, True])
def test_transport_uses_configured_host_and_returns_http_error_body(configured):
    url = "https://example.test/snapshot"
    custom_agent = "snapshot-collector/1.0"
    config = CollectionConfig(user_agent=custom_agent) if configured else CollectionConfig()
    expected_agent = custom_agent if configured else f"solana-quant-lab/{__version__} (research; read-only)"
    assert config.user_agent == expected_agent

    def opener(request, *, timeout):
        assert request.get_method() == "GET"
        assert request.full_url == url
        assert request.get_header("User-agent") == expected_agent
        assert timeout == 2
        raise HTTPError(url, 429, "Too Many Requests", {}, io.BytesIO(b"limited"))

    options = {"user_agent": config.user_agent} if configured else {}
    transport = HttpTransport(["example.test"], opener, **options)
    assert transport.request("GET", url, timeout=2) == (429, b"limited")


def test_source_config_rejects_extra_host():
    with pytest.raises(ValueError, match="allowed_hosts"):
        CollectionConfig(allowed_hosts=("api.dexscreener.com", "example.test"))


def test_source_config_accepts_mixed_case_public_host():
    config = CollectionConfig(allowed_hosts=(" API.DexScreener.COM ",))
    assert config.allowed_hosts == ("API.DexScreener.COM",)


def test_public_dexscreener_config_loads():
    assert CollectionConfig.load(CONFIG).allowed_hosts == ("api.dexscreener.com",)


@pytest.mark.parametrize("value", [None, 42, "", " ", "agent\r\nHeader: value", "agent\x7f", "agent\x85"])
def test_config_rejects_invalid_user_agent(value):
    with pytest.raises(ValueError, match="user_agent"):
        CollectionConfig(user_agent=value)


@pytest.mark.parametrize("value", [True, "30", 0, -1, float("inf"), float("nan")])
def test_config_rejects_invalid_poll_interval(value):
    with pytest.raises(ValueError, match="min_poll_interval_s"):
        CollectionConfig(min_poll_interval_s=value)


def test_snapshot_paths_and_payloads():
    assert TOKEN.path == "/token-pairs/v1/solana/SyntheticMint"
    assert PAIR.path == "/latest/dex/pairs/solana/SyntheticPair"
    snapshot, partial = snapshot_events(TOKEN, (FIXTURES / "token-pairs.json").read_bytes(), START)
    assert snapshot.source == "dexscreener"
    assert snapshot.event_time == snapshot.known_time == START
    assert (snapshot.mint, snapshot.pool) == ("SyntheticMint", "SyntheticPair")
    assert snapshot.payload == {
        "priceUsd": "0.002",
        "priceNative": "0.00002",
        "quoteToken": {"address": "SyntheticQuote"},
        "liquidity": {"usd": 42.5, "base": 19, "quote": 2},
        "priceChange": {"h1": -12},
        "volume": {"m5": 0, "futureWindow": 12},
        "txns": {"m5": {"buys": 0}, "futureWindow": {"buys": 9, "sells": 2}},
        "pairCreatedAt": 1730000000123,
        "fdv": 2400,
    }
    assert partial.mint == TOKEN.address
    assert partial.payload == {}
    pair, = snapshot_events(PAIR, (FIXTURES / "pair.json").read_bytes(), START)
    assert (pair.mint, pair.pool) == ("SyntheticMint", "SyntheticPair")
    assert pair.payload == {"marketCap": 810}


def test_retries_and_errors_are_bounded_and_raw_is_append_only(tmp_path):
    snapshot = (FIXTURES / "pair.json").read_bytes()
    responses = [(429, b"limited"), (500, b""), (503, b""), (404, b""), (200, b"{"), (200, snapshot)]
    clock = FakeClock()
    transport = FakeTransport(clock, responses)
    config = CollectionConfig(max_requests=len(responses))
    raw = tmp_path / "raw.jsonl"
    previous = b'{ "existing": true }\n'
    raw.write_bytes(previous)

    receipt = collect(config, [TOKEN, PAIR], tmp_path, transport=transport, clock=clock)
    assert clock.sleeps == [30, 30, 3, 27, 3]
    assert [call[2] for call in transport.calls] == [0, 30, 60, 63, 90, 93]
    assert [call[1] for call in transport.calls] == [TOKEN.url] * 3 + [PAIR.url, TOKEN.url, PAIR.url]
    assert raw.read_bytes().startswith(previous)
    for row, (status, body), call in zip(records(raw)[1:], responses, transport.calls, strict=True):
        assert row["url"] == call[1]
        assert row["status"] == status
        assert row["received_time"] == (START + timedelta(seconds=call[2])).isoformat()
        assert row["schema_version"] == 1
        assert row["sha256"] == hashlib.sha256(body).hexdigest()
        assert base64.b64decode(row["body_base64"]) == body
    events = records(tmp_path / "events.jsonl")
    assert [event["kind"] for event in events] == ["collection_error"] * 5 + ["pair_snapshot"]
    assert "invalid DexScreener response" in events[4]["payload"]["error"]
    assert events[-1]["event_time"] == events[-1]["known_time"] == "2026-12-04T00:01:33.000000+00:00"
    assert records(tmp_path / "runs.jsonl") == [receipt]
    assert receipt["stop_reason"] == "max_requests"
    assert [receipt[key] for key in ("requests", "responses", "retries", "snapshots", "errors")] == [
        6, 6, 2, 1, 5,
    ]


@pytest.mark.parametrize(
    ("configured_duration", "duration", "expected_sleeps", "start_times"),
    [(100, 200, [30, 30, 30, 10], [0, 30, 60, 90]), (300, 4, [4], [0]), (300, 30, [30], [0])],
)
def test_rolling_rate_and_duration_limits(tmp_path, configured_duration, duration, expected_sleeps, start_times):
    clock = FakeClock()
    transport = FakeTransport(clock, [(200, b"[]")] * len(start_times))
    config = CollectionConfig(max_requests_per_minute=2, max_duration_s=configured_duration)
    receipt = collect(config, [TOKEN, PAIR], tmp_path, transport=transport, clock=clock, duration=duration)
    assert clock.sleeps == expected_sleeps
    actual_times = [call[2] for call in transport.calls]
    assert actual_times == start_times
    assert all(later - earlier >= 30 for earlier, later in pairwise(actual_times))
    assert all(sum(start <= t < start + 60 for t in actual_times) <= 2 for start in actual_times)
    assert [call[3] for call in transport.calls] == [min(duration, configured_duration) - t for t in start_times]
    assert receipt["stop_reason"] == "max_duration_s"
    assert receipt["requests"] == len(start_times)


def test_poll_interval_is_per_url(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(clock, [(200, b"[]")] * 4)
    config = CollectionConfig(max_requests=4, min_poll_interval_s=42.5)
    collect(config, [TOKEN, PAIR], tmp_path, transport=transport, clock=clock)
    assert [(call[1], call[2]) for call in transport.calls] == [
        (TOKEN.url, 0), (PAIR.url, 3), (TOKEN.url, 42.5), (PAIR.url, 45.5),
    ]
    assert clock.sleeps == [3, 39.5, 3]


@pytest.mark.parametrize("interrupt", [None, (200, b"[]"), (404, b""), OSError("offline")])
def test_stops_after_three_consecutive_forbidden_responses(tmp_path, interrupt):
    clock = FakeClock()
    forbidden = (403, b"forbidden")
    prefix = [] if interrupt is None else [forbidden, forbidden, interrupt]
    transport = FakeTransport(clock, [*prefix, forbidden, forbidden, forbidden, (200, b"[]")])
    receipt = collect(CollectionConfig(), [TOKEN, PAIR], tmp_path, transport=transport, clock=clock)
    assert receipt["stop_reason"] == "forbidden"
    assert receipt["requests"] == len(transport.calls) == len(prefix) + 3
    assert [row["status"] for row in records(tmp_path / "raw.jsonl")][-3:] == [403, 403, 403]
    assert records(tmp_path / "runs.jsonl") == [receipt]


def test_rate_and_duration_apply_to_retries(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(clock, [(429, b""), (500, b"")])
    config = CollectionConfig(max_requests_per_minute=1, max_duration_s=61)
    receipt = collect(config, [TOKEN], tmp_path, transport=transport, clock=clock)
    assert [call[2] for call in transport.calls] == [0, 60]
    assert clock.sleeps == [60, 1]
    assert receipt["retries"] == 1


def test_retry_backoff_applies_when_longer_than_pacing(tmp_path):
    clock = FakeClock()
    transport = FakeTransport(clock, [(429, b""), (500, b""), (200, b"[]")])
    config = CollectionConfig(max_requests=3, max_requests_per_minute=120, min_poll_interval_s=0.5)
    receipt = collect(config, [TOKEN], tmp_path, transport=transport, clock=clock)
    assert clock.sleeps == [1, 2]
    assert [call[2] for call in transport.calls] == [0, 1, 3]
    assert receipt["retries"] == 2


def test_collect_cli_dry_run(tmp_path, capsys, monkeypatch):
    def unexpected_transport(*args, **kwargs):
        pytest.fail("dry run constructed an HTTP transport")

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", unexpected_transport)
    tokens = tmp_path / "tokens.txt"
    tokens.write_text("# synthetic addresses\nSyntheticMint\npair:SyntheticPair\n")
    out = tmp_path / "out"
    assert main(["collect", "--config", str(CONFIG), "--tokens", str(tokens), "--out", str(out), "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"GET {BASE_URL}{lookup.path}" for lookup in (TOKEN, PAIR)]
    assert not out.exists()


def test_collect_cli_wires_config_transport_and_repeated_runs(tmp_path, monkeypatch):
    clock = FakeClock()
    transport = FakeTransport(clock, [(200, b"[]"), (200, b"[]")])
    monkeypatch.setattr("solana_quant.cli.SystemClock", lambda: clock)

    def make_transport(allowed_hosts, *, user_agent):
        assert allowed_hosts == ("api.dexscreener.com",)
        assert user_agent == "snapshot-collector/1.0"
        return transport

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", make_transport)
    config = tmp_path / "collector.toml"
    config.write_text(
        'allowed_hosts = ["api.dexscreener.com"]\nmax_requests = 1\nuser_agent = "snapshot-collector/1.0"\n'
    )
    tokens = tmp_path / "tokens.txt"
    tokens.write_text("SyntheticMint\n")
    out = tmp_path / "out"
    args = ["collect", "--config", str(config), "--tokens", str(tokens), "--out", str(out), "--duration", "2"]
    assert main(args) == 0
    raw = out / "raw.jsonl"
    first_run = raw.read_bytes()
    assert main(args) == 0
    assert raw.read_bytes().startswith(first_run)
    receipts = records(out / "runs.jsonl")
    assert len(receipts) == 2
    assert receipts[0]["run_id"] != receipts[1]["run_id"]
    assert [row["run_id"] for row in records(raw)] == [receipt["run_id"] for receipt in receipts]
    assert transport.calls == [("GET", TOKEN.url, 0, 2)] * 2
