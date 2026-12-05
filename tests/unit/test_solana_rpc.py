import io
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPSHandler

import pytest
from test_collect import START, FakeClock, records

from solana_quant.cli import main
from solana_quant.collect.collector import collect
from solana_quant.collect.http_transport import HttpTransport
from solana_quant.collect.solana_rpc import (
    HOST,
    SolanaRpcConfig,
    SolanaRpcLookup,
    mint_authority_events,
)

CONFIG = Path(__file__).resolve().parents[2] / "configs/data/solana-rpc.toml"
MINT = "So11111111111111111111111111111111111111112"
OTHER_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
LOOKUP = SolanaRpcLookup(MINT)
JSON_POST = {"body": b'{"jsonrpc":"2.0"}', "content_type": "application/json"}


@pytest.mark.parametrize(("method", "url", "options"), [
    ("POST", "http://api.mainnet.solana.com", JSON_POST),
    ("POST", "https://elsewhere.test", JSON_POST),
    ("POST", LOOKUP.url, {}),
    ("POST", LOOKUP.url, {**JSON_POST, "content_type": "text/plain"}),
    ("POST", LOOKUP.url, {**JSON_POST, "body": b"{invalid}"}),
    ("POST", LOOKUP.url, {**JSON_POST, "body": b'{"value":NaN}'}),
    ("POST", LOOKUP.url, {**JSON_POST, "body": b'"\xff"'}),
    ("GET", LOOKUP.url, JSON_POST),
    ("PUT", LOOKUP.url, JSON_POST),
])
def test_transport_rejects_disallowed_requests(method, url, options):
    def unexpected_open(*args, **kwargs):
        pytest.fail("disallowed request reached opener")

    with pytest.raises(ValueError):
        HttpTransport([HOST], unexpected_open).request(method, url, timeout=1, **options)


@pytest.mark.parametrize("method", ["POST", "GET"])
def test_transport_does_not_follow_redirects(monkeypatch, method):
    calls = []

    def redirect(self, request):
        calls.append(request.full_url)
        body = io.BytesIO(b"redirect")
        body.status = body.code = 302
        body.msg = "Found"
        body.info = lambda: {"location": f"https://{HOST}/elsewhere"}
        return body

    monkeypatch.setattr(HTTPSHandler, "https_open", redirect)
    options = JSON_POST if method == "POST" else {}
    assert HttpTransport([HOST]).request(method, LOOKUP.url, timeout=1, **options) == (302, b"redirect")
    assert calls == [LOOKUP.url]


def _mint_data(authorities=None, *, program="spl-token", parsed_type="mint"):
    return {
        "program": program,
        "parsed": {
            "type": parsed_type,
            "info": {"decimals": 9, "supply": "42000000000", **(authorities or {})},
        },
    }


def _result(data):
    return {"jsonrpc": "2.0", "id": 1, "result": {"value": {"data": data}}}


@pytest.mark.parametrize("program", ["spl-token", "spl-token-2022"])
@pytest.mark.parametrize(("authorities", "flags"), [
    ({"mintAuthority": None, "freezeAuthority": None},
     {"mint_authority_revoked": True, "freeze_authority_revoked": True}),
    ({"mintAuthority": MINT, "freezeAuthority": OTHER_MINT},
     {"mint_authority_revoked": False, "freeze_authority_revoked": False}),
    ({"freezeAuthority": None}, {"freeze_authority_revoked": True}),
    ({"mintAuthority": MINT}, {"mint_authority_revoked": False}),
    ({}, {}),
])
def test_decode_mint_authorities(program, authorities, flags):
    body = json.dumps(_result(_mint_data(authorities, program=program))).encode()
    event, = mint_authority_events(LOOKUP, body, START)
    assert (event.source, event.kind, event.mint, event.pool) == ("solana_rpc", "mint_authority", MINT, None)
    assert event.event_time == event.known_time == START
    assert event.payload == {"decimals": 9, "supply": "42000000000", **flags}


@pytest.mark.parametrize("response", [
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "Invalid params"}},
    {"jsonrpc": "2.0", "id": 1, "result": {"value": None}},
    _result(["dGVzdA==", "base64"]),
    _result(_mint_data(program="unknown")),
    _result(_mint_data(parsed_type="account")),
])
def test_invalid_rpc_responses_become_collection_errors(tmp_path, response):
    response_body = json.dumps(response).encode()
    with pytest.raises(ValueError):
        mint_authority_events(LOOKUP, response_body, START)

    class Transport:
        def request(self, method, url, *, timeout, body, content_type):
            return 200, response_body

    receipt = collect(
        SolanaRpcConfig(max_requests=1), [LOOKUP], tmp_path, transport=Transport(),
        clock=FakeClock(), source="solana_rpc", decoder=mint_authority_events,
    )
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"
    assert (event["source"], event["mint"], event["pool"]) == ("solana_rpc", MINT, None)
    assert "invalid solana_rpc response" in event["payload"]["error"]
    assert (receipt["errors"], receipt["snapshots"], receipt["retries"]) == (1, 0, 0)


def test_cli_posts_mints_with_shared_pacing_and_stop_rules(tmp_path, monkeypatch):
    config = CONFIG.read_text()
    config_path = tmp_path / "solana-rpc.toml"
    config_path.write_text(config)
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(f"# mints\n\n{MINT} # first\n{OTHER_MINT}\n {MINT}\n")
    clock = FakeClock()
    statuses = iter([429, 200, 200, 403, 403, 403])
    calls = []
    response = json.dumps(_result(_mint_data())).encode()

    def opener(request, *, timeout):
        assert request.get_method() == "POST"
        assert request.full_url == "https://api.mainnet.solana.com"
        assert request.get_header("Content-type") == "application/json"
        assert request.get_header("User-agent") == SolanaRpcConfig().user_agent
        calls.append((request.data, clock.monotonic()))
        raise HTTPError(request.full_url, next(statuses), "", {}, io.BytesIO(response))

    def make_transport(allowed_hosts, *, user_agent):
        assert allowed_hosts == ("api.mainnet.solana.com",)
        return HttpTransport(allowed_hosts, opener, user_agent=user_agent)

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", make_transport)
    monkeypatch.setattr("solana_quant.cli.SystemClock", lambda: clock)
    out = tmp_path / "out"
    assert main([
        "collect", "--source", "solana_rpc", "--config", str(config_path), "--tokens", str(tokens),
        "--out", str(out),
    ]) == 0
    for (body, elapsed), mint, expected_elapsed in zip(
        calls, [MINT, MINT, OTHER_MINT, MINT, OTHER_MINT, MINT], [0, 30, 31, 60, 61, 90], strict=True,
    ):
        assert json.loads(body) == {
            "jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
            "params": [mint, {"encoding": "jsonParsed", "commitment": "finalized"}],
        }
        assert elapsed == expected_elapsed
    assert [row["status"] for row in records(out / "raw.jsonl")] == [429, 200, 200, 403, 403, 403]
    assert [row["kind"] for row in records(out / "events.jsonl")] == [
        "collection_error", "mint_authority", "mint_authority", *["collection_error"] * 3,
    ]
    receipt, = records(out / "runs.jsonl")
    assert receipt["stop_reason"] == "forbidden"
    assert (receipt["requests"], receipt["retries"], receipt["snapshots"], receipt["errors"]) == (6, 1, 2, 4)


def test_source_config_rejects_extra_host():
    with pytest.raises(ValueError, match="allowed_hosts"):
        SolanaRpcConfig(allowed_hosts=("api.mainnet.solana.com", "example.test"))


def test_source_config_accepts_mixed_case_public_host():
    config = SolanaRpcConfig(allowed_hosts=(" API.Mainnet.Solana.COM ",))
    assert config.allowed_hosts == ("API.Mainnet.Solana.COM",)


def test_public_rpc_config_and_limit(tmp_path):
    config = SolanaRpcConfig.load(CONFIG)
    assert config.allowed_hosts == ("api.mainnet.solana.com",)
    assert config.max_requests_per_minute <= 60
    assert "docs/sources/solana-rpc-2026-12-05.md" in CONFIG.read_text()
    assert SolanaRpcConfig(max_requests_per_minute=240).max_requests_per_minute == 240

    excessive = tmp_path / "excessive.toml"
    excessive.write_text("max_requests_per_minute = 241\n")
    with pytest.raises(ValueError, match="at most 240"):
        SolanaRpcConfig.load(excessive)
