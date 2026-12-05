import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from test_collect import START, FakeClock, records
from test_helius_holders import MINT, OWNERS, POOL_DISC, PUMP, SWAP, _owner
from test_helius_rpc import SENTINEL, _reply, _response

from solana_quant.cli import main
from solana_quant.collect.collector import collect
from solana_quant.collect.helius_rpc import API_KEY_ENV, HOST, URL
from solana_quant.collect.http_transport import HttpTransport
from solana_quant.collect.pump_bundle import SOURCE, PumpBundle, PumpBundleConfig

CONFIG = Path(__file__).resolve().parents[2] / "configs/data/pump-bundle.toml"
CURVE, CREATOR, BUYER1, BUYER2, SELLER, POOL = OWNERS[:6]


def _signature(signature, slot=10, err=None):
    return {"signature": signature, "slot": slot, "err": err}


def _transaction(*, name=None, pre=(), post=(), mint=MINT, program=PUMP):
    def balances(items):
        return [{"mint": MINT, "owner": owner, "uiTokenAmount": {"amount": str(amount)}} for owner, amount in items]

    instructions = [] if name is None else [{"programId": program, "accounts": [mint, "authority", CURVE]}]
    logs = [] if name is None else [
        f"Program {program} invoke [1]", f"Program log: Instruction: {name}", f"Program {program} success",
    ]
    return {
        "slot": 10, "blockTime": int(START.timestamp()), "transaction": {"message": {"instructions": instructions}},
        "meta": {"err": None, "logMessages": logs, "preTokenBalances": balances(pre),
                 "postTokenBalances": balances(post)},
    }


def _collect(tmp_path, responses, **options):
    out = tmp_path / "out"
    tokens = tmp_path / "mints"
    tokens.write_text(MINT, encoding="utf-8")
    config = PumpBundleConfig(**options)
    bundle = PumpBundle(config, out)
    calls = []
    replies = iter(responses)

    def opener(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url._replace(query="").geturl() == URL
        assert parse_qs(url.query) == {"api-key": [SENTINEL]}
        calls.append(json.loads(request.data))
        return _reply(json.dumps(next(replies)).encode())

    receipt = collect(
        config, bundle.lookups(tokens), out, source=SOURCE, sequence=bundle.poll, once=True, endpoint=URL,
        transport=HttpTransport([HOST], opener, api_key=SENTINEL), clock=FakeClock(),
    )
    assert len(calls) == receipt["requests"]
    return receipt, calls, records(out / "events.jsonl")


@pytest.mark.parametrize("extra_buyers", [False, True])
def test_bundle_gains_and_seen_mint(tmp_path, extra_buyers):
    signatures = [_signature("create")]
    transactions = [_transaction(name="CreateV2", post=[(CREATOR, 10), (CURVE, 90), (POOL, 5)])]
    wallets = [CREATOR]
    if extra_buyers:
        signatures = [
            _signature("later", slot=11), _signature("sell"), _signature("buy2"), _signature("buy1"),
            _signature("failed", err={"InstructionError": [0, "InvalidArgument"]}), *signatures,
        ]
        transactions.extend([
            _transaction(pre=[(SELLER, 10)], post=[(SELLER, 4)]),
            _transaction(post=[(BUYER2, 7)]),
            _transaction(pre=[(BUYER1, 1)], post=[(BUYER1, 3)]),
        ])
        wallets.extend([BUYER1, BUYER2])
    owners = sorted([*wallets, POOL])
    owner_response = _response([_owner(SWAP, POOL_DISC) if owner == POOL else None for owner in owners])
    responses = [{"result": signatures}, *({"result": tx} for tx in transactions), owner_response]
    receipt, calls, (event,) = _collect(tmp_path, responses)
    assert receipt["snapshots"] == 1
    assert [call["method"] for call in calls] == [
        "getSignaturesForAddress", *(["getTransaction"] * len(transactions)), "getMultipleAccounts",
    ]
    assert calls[0]["params"] == [MINT, {"limit": 1000, "commitment": "finalized"}]
    assert calls[1]["params"] == [
        "create", {"commitment": "finalized", "encoding": "jsonParsed", "maxSupportedTransactionVersion": 1},
    ]
    assert calls[-1]["params"][0] == owners
    assert event["event_time"] == START.isoformat(timespec="microseconds")
    assert event["known_time"] == (START + timedelta(seconds=len(calls) - 1)).isoformat(timespec="microseconds")
    assert event["payload"] == {
        "creation_signature": "create", "slot": 10, "wallets": sorted(wallets), "complete": True, "pages_read": 1,
    }
    receipt, calls, (same_event,) = _collect(tmp_path, [])
    assert receipt["stop_reason"] == "no_lookups"
    assert not calls
    assert same_event == event


def test_full_final_page_emits_incomplete_bundle_within_request_budget(tmp_path):
    signatures = [_signature(f"s{i}") for i in range(1000)]
    _, calls, (event,) = _collect(tmp_path, [
        {"result": signatures}, *({"result": _transaction()} for _ in range(4)),
    ], max_pages=1, max_requests=5)
    assert len(calls) == 1
    assert event["kind"] == "bundle"
    assert event["payload"] == {
        "creation_signature": None, "slot": None, "wallets": [], "complete": False, "pages_read": 1,
    }


def test_history_exhausted_without_creation(tmp_path):
    first = [_signature(f"failed-{i}", err="failed") for i in range(1000)]
    second = [_signature("wrong-program"), _signature("wrong-mint")]
    _, calls, (event,) = _collect(tmp_path, [
        {"result": first}, {"result": second},
        {"result": _transaction(name="Create", mint=CREATOR)},
        {"result": _transaction(name="CreateV2", program=SWAP)},
    ], max_pages=2)
    assert len(calls) == 4
    assert calls[1]["params"] == [MINT, {"limit": 1000, "commitment": "finalized", "before": "failed-999"}]
    assert event["payload"] == {
        "creation_signature": None, "slot": None, "wallets": [], "complete": False, "pages_read": 2,
    }


def test_creation_slot_cap_counts_failed_signatures(tmp_path):
    _, calls, (event,) = _collect(tmp_path, [
        {"result": [_signature("failed", err="failed"), _signature("create")]},
        {"result": _transaction(name="Create", post=[(CREATOR, 10)])},
    ], max_slot_transactions=1)
    assert len(calls) == 2
    assert event["payload"] == {
        "creation_signature": "create", "slot": 10, "wallets": [], "complete": False, "pages_read": 1,
    }


def test_request_budget_interrupts_bundle(tmp_path):
    receipt, calls, (event,) = _collect(tmp_path, [
        {"result": [_signature("buy"), _signature("create")]},
        {"result": _transaction(name="Create", post=[(CREATOR, 10)])},
    ], max_requests=2)
    assert len(calls) == 2
    assert receipt["stop_reason"] == "max_requests"
    assert event["kind"] == "collection_error"


def test_keyed_cli_does_not_persist_credentials(tmp_path, monkeypatch, capsys):
    tokens = tmp_path / "mints"
    tokens.write_text(MINT, encoding="utf-8")
    out = tmp_path / "out"
    monkeypatch.setenv(API_KEY_ENV, SENTINEL)
    monkeypatch.setattr("solana_quant.cli.SystemClock", FakeClock)

    def opener(request, *, timeout):
        assert parse_qs(urlsplit(request.full_url).query) == {"api-key": [SENTINEL]}
        raise OSError(request.full_url)

    monkeypatch.setattr(
        "solana_quant.collect.http_transport.HttpTransport", lambda hosts, **kw: HttpTransport(hosts, opener, **kw),
    )
    assert main(["collect", "--source", SOURCE, "--tokens", str(tokens), "--config", str(CONFIG),
                 "--out", str(out)]) == 0
    event, = records(out / "events.jsonl")
    assert event["payload"]["error"] == "Authenticated HTTP request failed"
    assert all(SENTINEL.encode() not in path.read_bytes() for path in out.iterdir())
    capture = capsys.readouterr()
    assert SENTINEL not in capture.out + capture.err
    with pytest.raises(OSError, match="^Authenticated HTTP request failed$") as error:
        HttpTransport([HOST], opener, api_key=SENTINEL).request(
            "POST", URL, timeout=1, body=b"{}", content_type="application/json",
        )
    assert error.value.__cause__ is error.value.__context__ is None


@pytest.mark.parametrize(("complete_list", "later", "complete", "supply", "expected"), [
    (True, False, True, "1000", 10),
    (False, False, True, "1000", 12),
    (False, True, True, "1000", None),
    (False, False, False, "1000", None),
    (True, False, True, "0", None),
])
def test_prepare_bundle_as_of_snapshot(tmp_path, complete_list, later, complete, supply, expected):
    from solana_quant.data.events import Event
    from solana_quant.data.prepare import prepare_data

    holder_time = START + timedelta(seconds=1)
    bundle = Event(
        source=SOURCE, kind="bundle", mint=MINT, event_time=START,
        known_time=holder_time + timedelta(seconds=int(later)), schema_version=1,
        payload={"complete": complete, "wallets": [CREATOR, BUYER1, POOL]},
    )
    holder = Event(
        source="helius_holders", kind="holder_snapshot", mint=MINT,
        event_time=holder_time, known_time=holder_time, schema_version=1,
        payload={"supply": supply, "complete_list": complete_list, "accounts": [
            {"amount": "100", "owner": CREATOR, "exclusion": None},
            {"amount": "200", "owner": POOL, "exclusion": "pumpswap_pool"},
            {"amount": "20", "owner": SELLER, "exclusion": None},
        ]},
    )
    raw, out = tmp_path / "events.jsonl", tmp_path / "prepared.jsonl"
    raw.write_text(holder.to_canonical_json() + "\n" + bundle.to_canonical_json() + "\n", encoding="utf-8")
    prepare_data([raw], out)
    snapshot, = records(out)
    if expected is None:
        assert "insider_bundle_pct" not in snapshot["payload"]
    else:
        assert snapshot["payload"]["insider_bundle_pct"] == expected


def test_nested_creation_and_same_slot_transactions_across_pages(tmp_path):
    first = [_signature(f"later-{i}", slot=11) for i in range(999)] + [_signature("buy")]
    second = [_signature("create"), _signature("older")]
    create = _transaction(name="CreateV2", post=[(CREATOR, 10)])
    message = create["transaction"]["message"]
    wrapper, = message["instructions"]
    message["instructions"] = [{"programId": SWAP}]
    create["meta"]["innerInstructions"] = [{"index": 0, "instructions": [wrapper]}]
    create["meta"]["logMessages"] = [
        f"Program {SWAP} invoke [1]", f"Program {PUMP} invoke [2]",
        "Program log: Instruction: CreateV2", f"Program {PUMP} success", f"Program {SWAP} success",
    ]
    _, calls, (event,) = _collect(tmp_path, [
        {"result": first}, {"result": second},
        {"result": _transaction(post=[(BUYER2, 7)])},
        {"result": create},
        {"result": _transaction(post=[(BUYER1, 9)])},
        _response([None, None, None]),
    ])
    assert calls[1]["params"][1]["before"] == "buy"
    assert [call["params"][0] for call in calls[2:5]] == ["older", "create", "buy"]
    assert event["payload"] == {
        "creation_signature": "create", "slot": 10, "wallets": sorted([CREATOR, BUYER1, BUYER2]),
        "complete": True, "pages_read": 2,
    }
