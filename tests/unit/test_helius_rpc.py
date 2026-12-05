import base64
import io
import json
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPSHandler

import pytest
from test_collect import START, FakeClock, records
from test_solana_rpc import MINT, OTHER_MINT

from solana_quant.cli import main
from solana_quant.collect.collector import collect
from solana_quant.collect.helius_rpc import (
    API_KEY_ENV,
    HOST,
    SOURCE,
    URL,
    HeliusRpcConfig,
    HeliusRpcLookup,
    largest_accounts_events,
)
from solana_quant.collect.http_transport import HttpTransport

CONFIG = Path(__file__).resolve().parents[2] / "configs/data/helius-rpc.toml"
LOOKUP = HeliusRpcLookup(MINT)
ACCOUNTS = [
    {"address": OTHER_MINT, "amount": "21000", "decimals": 9},
    {"address": MINT, "amount": "005", "decimals": 9},
]
SENTINEL = "sentinel-helius-secret&#/+"


def _response(accounts):
    return {"jsonrpc": "2.0", "id": 1, "result": {"context": {"slot": 42}, "value": accounts}}


def test_config(tmp_path):
    assert HeliusRpcConfig().max_requests_per_minute == 60
    config = HeliusRpcConfig.load(CONFIG)
    assert (config.allowed_hosts, config.max_requests_per_minute) == ((HOST,), 60)
    assert "docs/sources/helius-2026-12-05.md" in CONFIG.read_text()
    assert HeliusRpcConfig(max_requests_per_minute=600).max_requests_per_minute == 600

    path = tmp_path / "invalid.toml"
    for contents, pattern in [
        ('allowed_hosts = ["mainnet.helius-rpc.com", "example.test"]', "allowed_hosts"),
        ('allowed_hosts = []', "allowed_hosts"),
        ('max_requests_per_minute = 601', "at most 600"),
        ('api_key = "unexpected"', "invalid collector config"),
    ]:
        path.write_text(contents)
        with pytest.raises(ValueError, match=pattern):
            HeliusRpcConfig.load(path)


@pytest.mark.parametrize("accounts", [[], ACCOUNTS, ACCOUNTS * 10])
def test_largest_accounts_decoder(accounts):
    body = json.dumps(_response([{**account, "uiAmount": 0.5} for account in accounts])).encode()
    event, = largest_accounts_events(LOOKUP, body, START)
    assert (event.source, event.kind, event.mint, event.pool) == (SOURCE, "largest_accounts", MINT, None)
    assert event.known_time == event.event_time == START
    assert json.loads(event.to_canonical_json())["payload"] == {"slot": 42, "accounts": accounts}


@pytest.mark.parametrize("response", [
    {"error": {"code": -32001}},
    {"result": {"context": {"slot": 42}}},
    {"result": {"context": {"slot": True}, "value": []}},
    _response(None),
    _response(ACCOUNTS * 10 + ACCOUNTS[:1]),
    _response([{**ACCOUNTS[0], "amount": "12.5"}]),
    _response([{**ACCOUNTS[0], "amount": "١"}]),
    _response([{**ACCOUNTS[0], "decimals": False}]),
    _response([{**ACCOUNTS[0], "address": 123}]),
])
def test_malformed_responses_record_collection_errors(response, tmp_path):
    body = json.dumps(response).encode()

    with pytest.raises(ValueError):
        largest_accounts_events(LOOKUP, body, START)

    transport = HttpTransport([HOST], lambda request, timeout: _reply(body))
    collect(
        HeliusRpcConfig(max_requests=1), [LOOKUP], tmp_path, transport=transport,
        clock=FakeClock(), source=SOURCE, decoder=largest_accounts_events,
    )
    row, = records(tmp_path / "events.jsonl")
    assert (row["source"], row["kind"], row["mint"]) == (SOURCE, "collection_error", MINT)
    assert row["payload"]["error"].startswith("invalid helius_rpc response:")


def _reply(body):
    response = io.BytesIO(body)
    response.status = 200
    return response


@pytest.fixture
def cli_args(tmp_path):
    config = tmp_path / "helius.toml"
    config.write_text("max_requests = 4\n")
    tokens = tmp_path / "mints.txt"
    tokens.write_text(f"# mints\n{MINT} # first\n{OTHER_MINT}\n{MINT}\n")
    return [
        "collect", "--source", SOURCE, "--config", str(config), "--tokens", str(tokens),
        "--out", str(tmp_path / "out"),
    ]


@pytest.mark.parametrize("value", [None, ""])
def test_missing_key_fails_before_open(monkeypatch, cli_args, capsys, tmp_path, value):
    if value is None:
        monkeypatch.delenv(API_KEY_ENV, raising=False)
    else:
        monkeypatch.setenv(API_KEY_ENV, value)

    def unexpected_open(self, request):
        pytest.fail("missing key reached the opener")

    monkeypatch.setattr(HTTPSHandler, "https_open", unexpected_open)
    with pytest.raises(SystemExit) as error:
        main(cli_args)
    assert error.value.code != 0
    assert API_KEY_ENV in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_dry_run_needs_no_key(monkeypatch, cli_args, capsys, tmp_path):
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    assert main([*cli_args, "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line.removeprefix(f"POST {URL} "))["params"][0] for line in lines] == [MINT, OTHER_MINT]
    assert not (tmp_path / "out").exists()


def test_helius_collection_keeps_key_out_of_outputs(monkeypatch, cli_args, capsys, tmp_path):
    monkeypatch.setenv(API_KEY_ENV, SENTINEL)
    monkeypatch.setattr("solana_quant.cli.SystemClock", FakeClock)
    statuses = iter([200, 401, 429, None])
    calls = []

    def opener(request, *, timeout):
        parsed = urlsplit(request.full_url)
        assert parsed._replace(query="").geturl() == URL
        assert parse_qs(parsed.query) == {"api-key": [SENTINEL]}
        assert request.get_method() == "POST"
        assert request.get_header("Content-type") == "application/json"
        calls.append(json.loads(request.data))
        status = next(statuses)
        if status is None:
            raise HTTPException(f"Failed to open {request.full_url} with {SENTINEL}")
        if status != 200:
            raise HTTPError(request.full_url, status, SENTINEL, {}, io.BytesIO(b"error"))
        return _reply(json.dumps(_response(ACCOUNTS)).encode())

    def make_transport(hosts, **kwargs):
        return HttpTransport(hosts, opener, **kwargs)

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", make_transport)
    assert main(cli_args) == 0
    assert calls == [
        {
            "jsonrpc": "2.0", "id": 1, "method": "getTokenLargestAccounts",
            "params": [mint, {"commitment": "finalized"}],
        }
        for mint in (MINT, OTHER_MINT, MINT, MINT)
    ]
    out = tmp_path / "out"
    raw = records(out / "raw.jsonl")
    assert [(row["status"], row["url"]) for row in raw] == [(200, URL), (401, URL), (429, URL)]
    for row in raw:
        assert b"sentinel-helius-secret" not in base64.b64decode(row["body_base64"])
    success, *errors = records(out / "events.jsonl")
    assert (success["source"], success["kind"], success["mint"]) == (SOURCE, "largest_accounts", MINT)
    assert success["payload"] == {"slot": 42, "accounts": ACCOUNTS}
    assert [row["payload"]["url"] for row in errors] == [URL] * 3
    assert [row["payload"]["error"] for row in errors] == [
        "HTTP 401", "HTTP 429", "Authenticated HTTP request failed",
    ]
    receipt, = records(out / "runs.jsonl")
    assert (receipt["url"], receipt["errors"], receipt["retries"]) == (URL, 3, 1)
    for path in out.rglob("*"):
        if path.is_file():
            assert b"sentinel-helius-secret" not in path.read_bytes()
    captured = capsys.readouterr()
    assert "sentinel-helius-secret" not in captured.out + captured.err


@pytest.mark.parametrize("error_type", [HTTPException, OSError, URLError, RuntimeError])
def test_transport_exception_does_not_expose_authenticated_url(error_type):
    def opener(request, *, timeout):
        raise error_type(f"{request.full_url} with {SENTINEL}")

    transport = HttpTransport([HOST], opener, api_key=SENTINEL)
    with pytest.raises(OSError, match="Authenticated HTTP request failed") as error:
        transport.request("POST", URL, timeout=1, body=LOOKUP.body, content_type="application/json")
    assert "sentinel-helius-secret" not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.__context__ is None


def test_transport_rejects_response_echoing_authenticated_url():
    def opener(request, *, timeout):
        raise HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(request.full_url.encode()))

    transport = HttpTransport([HOST], opener, api_key=SENTINEL)
    with pytest.raises(OSError, match="Authenticated HTTP request failed"):
        transport.request("POST", URL, timeout=1, body=LOOKUP.body, content_type="application/json")


@pytest.mark.parametrize("url", [f"http://{HOST}/", "https://example.test/", f"{URL}?api-key=other", f"{URL}#x"])
def test_transport_validates_keyless_endpoint_before_opening(url):
    def unexpected_open(*args, **kwargs):
        pytest.fail("invalid endpoint reached the opener")

    transport = HttpTransport([HOST], unexpected_open, api_key=SENTINEL)
    with pytest.raises(ValueError):
        transport.request("POST", url, timeout=1, body=LOOKUP.body, content_type="application/json")
