import base64
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlsplit

import pytest
from test_collect import FakeClock, records
from test_helius_rpc import SENTINEL, _reply

from solana_quant.cli import main
from solana_quant.collect import http_transport
from solana_quant.collect.collector import collect
from solana_quant.collect.helius_rpc import API_KEY_ENV, URL
from solana_quant.collect.pump_feed import FEEDS, SOURCE, PumpFeed, PumpFeedConfig

CONFIG = Path(__file__).resolve().parents[2] / "configs/data/pump-feed.toml"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/pump_feed/transactions.json"


def transactions():
    return json.loads(FIXTURE.read_text())


def signatures(*names):
    return {"jsonrpc": "2.0", "id": 1, "result": [{"signature": name, "err": None} for name in names]}


def collect_feed(out, replies, *, max_requests, lookups=FEEDS, **options):
    config = PumpFeedConfig(max_requests=max_requests, **options)
    feed = PumpFeed(config, out)
    calls = []
    responses = iter(replies)

    def opener(request, *, timeout):
        parsed = urlsplit(request.full_url)
        assert request.method == "POST"
        assert parsed._replace(query="").geturl() == URL
        assert parse_qs(parsed.query) == {"api-key": [SENTINEL]}
        calls.append(json.loads(request.data))
        return _reply(json.dumps(next(responses)).encode())

    receipt = collect(
        config, lookups, out, source=SOURCE, sequence=feed.poll, skipped_count=feed.skipped_count,
        transport=http_transport.HttpTransport(config.allowed_hosts, opener, api_key=SENTINEL),
        endpoint=URL, clock=FakeClock(),
    )
    return receipt, calls


def test_poll_both_feeds_decodes_idl_accounts(tmp_path):
    replies = transactions()
    receipt, calls = collect_feed(tmp_path, [
        signatures("c2", "c1"), replies["Create"], replies["CreateV2"],
        signatures("m2", "m1"), replies["Migrate"], replies["MigrateV2"],
    ], launch_sample_mod=1, max_requests=6)
    expected = [
        ("getSignaturesForAddress", "TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM"),
        ("getTransaction", "c1"), ("getTransaction", "c2"),
        ("getSignaturesForAddress", "39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg"),
        ("getTransaction", "m1"), ("getTransaction", "m2"),
    ]
    for call, (method, address) in zip(calls, expected, strict=True):
        options = {"commitment": "finalized"}
        if method == "getTransaction":
            options.update(encoding="jsonParsed", maxSupportedTransactionVersion=1)
        else:
            options["limit"] = 1000
        assert call == {"method": method, "params": [address, options], "jsonrpc": "2.0", "id": 1}
    events = records(tmp_path / "events.jsonl")
    raw = records(tmp_path / "raw.jsonl")
    for record in raw:
        assert record["url"] == URL
    for event, (name, sig, raw_index) in zip(
        events, [("Create", "c1", 1), ("CreateV2", "c2", 2), ("Migrate", "m1", 4), ("MigrateV2", "m2", 5)],
        strict=True,
    ):
        launch = name.startswith("Create")
        assert (event["source"], event["kind"]) == (SOURCE, "launch" if launch else "migration")
        assert event["mint"] == "1" * 31 + "m"
        assert event["pool"] == "1" * 31 + "p"
        assert event["slot"] == 123
        assert event["event_time"] == "2026-12-03T23:59:59.000000+00:00"
        assert datetime.fromisoformat(event["known_time"]) == datetime.fromisoformat(raw[raw_index]["received_time"])
        assert event["payload"] == {
            "signature": sig, "slot": 123, "block_time": 1796342399, "instruction": name,
            "user": "1" * 31 + "u" if launch else None,
            "quote_mint": "1" * 31 + "q" if name == "MigrateV2" else None,
        }
    assert receipt["requests"] == receipt["responses"] == 6
    assert receipt["snapshots"] == 4
    assert receipt["skipped"] == receipt["errors"] == 0
    assert receipt["stop_reason"] == "max_requests"


@pytest.mark.parametrize(("lookup", "name"), [(FEEDS[0], "Create"), (FEEDS[1], "Migrate")])
def test_sampling(tmp_path, lookup, name):
    page = signatures(*(f"sig-{i}" for i in reversed(range(12))))
    transaction = transactions()[name]
    _, calls = collect_feed(
        tmp_path, [page, transaction, transaction, signatures()], lookups=[lookup],
        max_requests=4, **{f"{lookup.kind}_sample_mod": 3},
    )
    assert [call["params"][0] for call in calls if call["method"] == "getTransaction"] == ["sig-2", "sig-5"]


def test_cap_failed_and_seen_signatures(tmp_path):
    page = signatures("new", "failed", "seen", "old")
    page["result"][1]["err"] = {"InstructionError": [0, "Custom"]}
    create = transactions()["Create"]
    collect_feed(tmp_path, [signatures("seen"), create], launch_sample_mod=1, max_requests=2)
    receipt, calls = collect_feed(
        tmp_path, [page, create, signatures(), page, create, signatures(), page],
        launch_sample_mod=1, max_transactions_per_poll=1, max_requests=7,
    )
    assert [call["params"][0] for call in calls if call["method"] == "getTransaction"] == ["old", "new"]
    assert receipt["requests"] == 7
    assert receipt["errors"] == receipt["skipped"] == 0
    assert [e["payload"]["signature"] for e in records(tmp_path / "events.jsonl")] == ["seen", "old", "new"]


@pytest.mark.parametrize(("lookup", "name", "buy_first"), [
    (FEEDS[0], "CreateV2", False),
    (FEEDS[1], "MigrateV2", True),
])
def test_matches_layout_instruction_among_buys(tmp_path, lookup, name, buy_first):
    transaction = transactions()[name]
    result = transaction["result"]
    instructions = result["transaction"]["message"]["instructions"]
    ix = instructions[0]
    logs = result["meta"]["logMessages"]
    buy = {**ix, "accounts": ["buy-account"] * len(ix["accounts"])}
    buy_logs = [logs[0], "Program log: Instruction: BuyExactQuoteInV3", logs[-1]]
    position = 0 if buy_first else 1
    instructions.insert(position, buy)
    offset = 0 if buy_first else len(logs)
    logs[offset:offset] = buy_logs
    receipt, _ = collect_feed(
        tmp_path, [signatures("mixed"), transaction], lookups=[lookup],
        launch_sample_mod=1, max_requests=2,
    )
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == lookup.kind
    assert event["mint"] == "1" * 31 + "m"
    assert event["pool"] == "1" * 31 + "p"
    assert event["payload"]["instruction"] == name
    assert event["payload"]["user"] == ("1" * 31 + "u" if not buy_first else None)
    assert event["payload"]["quote_mint"] == ("1" * 31 + "q" if buy_first else None)
    assert receipt["snapshots"] == 1
    assert receipt["skipped"] == receipt["errors"] == 0


@pytest.mark.parametrize("case", [
    "ambiguous", "count mismatch", "missing account", "failed", "cpi", "inner name", "later name",
])
def test_skipped_transaction(tmp_path, case):
    create = transactions()["CreateV2"]
    result = create["result"]
    instructions = result["transaction"]["message"]["instructions"]
    ix = instructions[0]
    logs = result["meta"]["logMessages"]
    if case == "ambiguous":
        instructions.append(ix)
        logs.extend(logs.copy())
    elif case == "count mismatch":
        instructions.append(ix)
    elif case == "missing account":
        ix["accounts"] = []
    elif case == "failed":
        result["meta"]["err"] = {"InstructionError": [0, "InvalidArgument"]}
    elif case == "cpi":
        logs[0] = logs[0].replace("[1]", "[2]")
        logs.insert(0, "Program OtherProgram invoke [1]")
        logs.append("Program OtherProgram success")
    elif case == "inner name":
        logs.insert(1, logs[0].replace("[1]", "[2]"))
        logs.insert(3, logs[-1])
    else:
        logs.insert(1, "Program log: Instruction: Buy")
    receipt, calls = collect_feed(
        tmp_path, [signatures("first"), create, signatures(), signatures("first")],
        launch_sample_mod=1, max_requests=4,
    )
    assert sum(call["method"] == "getTransaction" for call in calls) == 1
    assert receipt["skipped"] == 1
    assert receipt["errors"] == 0
    assert records(tmp_path / "events.jsonl") == []
    assert records(tmp_path / "runs.jsonl")[0]["skipped"] == 1


@pytest.mark.parametrize("malformed", [{"error": {}}, {"result": None}, {"result": [{}]}, {"result": []}])
def test_malformed_transaction_keeps_prior_event(tmp_path, malformed):
    receipt, _ = collect_feed(
        tmp_path, [signatures("second", "first"), transactions()["Create"], malformed],
        launch_sample_mod=1, max_requests=3,
    )
    first, failure = records(tmp_path / "events.jsonl")
    assert first["payload"]["signature"] == "first"
    assert failure["kind"] == "collection_error"
    assert failure["mint"] == FEEDS[0].mint
    assert failure["pool"] is None
    assert receipt["errors"] == receipt["snapshots"] == 1
    assert receipt["skipped"] == 0


def test_malformed_signature_page(tmp_path):
    receipt, calls = collect_feed(tmp_path, [{"result": [{"signature": "missing-err"}]}], max_requests=1)
    assert [call["method"] for call in calls] == ["getSignaturesForAddress"]
    failure, = records(tmp_path / "events.jsonl")
    assert failure["kind"] == "collection_error"
    assert receipt["errors"] == 1
    assert receipt["skipped"] == 0


def test_budget_stops_mid_poll_and_unfetched_signature_is_retried(tmp_path):
    page = signatures("second", "first")
    create = transactions()["Create"]
    receipt, calls = collect_feed(tmp_path, [page, create], launch_sample_mod=1, max_requests=2)
    assert receipt["requests"] == len(calls) == 2
    assert receipt["snapshots"] == receipt["errors"] == 1
    _, calls = collect_feed(tmp_path, [page, create], launch_sample_mod=1, max_requests=2)
    assert calls[1]["params"][0] == "second"


@pytest.mark.parametrize("setting", ["launch_sample_mod", "migration_sample_mod", "max_transactions_per_poll"])
@pytest.mark.parametrize("value", [True, 1.0, -1, 0])
def test_positive_integer_config(setting, value):
    with pytest.raises(ValueError, match=setting):
        PumpFeedConfig(**{setting: value})


def test_config_file():
    assert PumpFeedConfig.load(CONFIG) == PumpFeedConfig()
    with pytest.raises(ValueError, match="allowed_hosts"):
        PumpFeedConfig(allowed_hosts=["api.mainnet-beta.solana.com"])


def test_cli_key_boundary(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.toml"
    config.write_text("max_requests = 3\nlaunch_sample_mod = 1\n")
    out = tmp_path / "out"
    args = ["collect", "--source", SOURCE, "--config", str(config), "--out", str(out), "--duration", "5"]
    monkeypatch.setenv(API_KEY_ENV, SENTINEL)
    monkeypatch.setattr("solana_quant.cli.SystemClock", FakeClock)
    real_transport = http_transport.HttpTransport
    requests = []

    def opener(request, *, timeout):
        assert parse_qs(urlsplit(request.full_url).query) == {"api-key": [SENTINEL]}
        if request.method == "GET":
            raise OSError(request.full_url)
        requests.append(json.loads(request.data)["method"])
        if len(requests) == 1:
            return _reply(json.dumps(signatures("signature")).encode())
        if len(requests) == 2:
            return _reply(request.full_url.encode())
        raise OSError(request.full_url)

    def transport(*args, **kwargs):
        assert kwargs["api_key"] == SENTINEL
        return real_transport(*args, opener=opener, **kwargs)

    monkeypatch.setattr(http_transport, "HttpTransport", transport)
    assert main([*args, "--dry-run"]) == 0
    assert not out.exists()
    assert main(args) == 0
    assert requests == ["getSignaturesForAddress", "getTransaction", "getSignaturesForAddress"]
    assert records(out / "runs.jsonl")[0]["errors"] == 2
    with pytest.raises(SystemExit, match="2") as error:
        main([*args, "--tokens", "unused"])
    streams = capsys.readouterr()
    assert "--tokens is not accepted for pump_feed" in streams.err
    outputs = [str(error.value), streams.out, streams.err, *(file.read_text() for file in out.iterdir())]
    outputs.extend(
        base64.b64decode(record["body_base64"]).decode()
        for record in records(out / "raw.jsonl") if record["body_base64"]
    )
    for output in outputs:
        assert SENTINEL not in output
        assert quote_plus(SENTINEL) not in output
    with pytest.raises(OSError, match="^Authenticated HTTP request failed$") as error:
        real_transport(["mainnet.helius-rpc.com"], opener, api_key=SENTINEL).request("GET", URL, timeout=1)
    assert error.value.__context__ is None


def test_missing_key_and_tokens_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    args = ["collect", "--config", str(CONFIG), "--out", str(tmp_path)]
    with pytest.raises(SystemExit, match="2"):
        main([*args, "--source", SOURCE])
    assert API_KEY_ENV in capsys.readouterr().err
    with pytest.raises(SystemExit, match="2"):
        main(args)
    assert "required: --tokens" in capsys.readouterr().err
