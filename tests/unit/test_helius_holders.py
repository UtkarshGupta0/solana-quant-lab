import base64
import io
import json
from datetime import timedelta
from math import ceil
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from test_collect import START, FakeClock, records
from test_helius_rpc import SENTINEL, _reply, _response

from solana_quant.cli import main
from solana_quant.collect import helius_rpc
from solana_quant.collect.collector import collect
from solana_quant.collect.helius_holders import SOURCE, holder_snapshot, rotate_lookups
from solana_quant.collect.helius_rpc import API_KEY_ENV, HOST, URL, HeliusRpcConfig, HeliusRpcLookup
from solana_quant.collect.http_transport import HttpTransport

MINT = "1" * 32
ADDRESSES = ["1" * 31 + suffix for suffix in "234567"]
OWNERS = ["1" * 31 + suffix for suffix in "ABCDEFG"]
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
SWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
CURVE_DISC = bytes([23, 183, 248, 55, 96, 216, 172, 96])
POOL_DISC = bytes([241, 154, 109, 4, 17, 177, 109, 188])
CONFIG = Path(__file__).resolve().parents[2] / "configs/data/helius-holders.toml"
CREATOR = "1" * 31 + "8"
CREATOR_BYTES = bytes(31) + b"\x07"


def _snapshot_row(mint, known_time, *, source=SOURCE, kind="holder_snapshot"):
    return json.dumps({"source": source, "kind": kind, "mint": mint, "known_time": known_time})


def test_rotation_uses_latest_snapshot_and_preserves_ties(tmp_path):
    recent, tied_first, new_first, tied_second, new_second = ADDRESSES[:5]
    lookups = [HeliusRpcLookup(mint) for mint in ADDRESSES[:5]]
    rows = [
        _snapshot_row(recent, "2026-12-07T02:00:00Z"),
        _snapshot_row(tied_second, "2026-12-07T01:00:00Z"),
        _snapshot_row(recent, "2026-12-06T00:00:00Z"),
        _snapshot_row(new_first, "2026-12-06T00:00:00Z", source=helius_rpc.SOURCE),
        _snapshot_row(new_second, "2026-12-06T00:00:00Z", kind="collection_error"),
        _snapshot_row(tied_first, "2026-12-07T02:00:00+01:00"),
        _snapshot_row(tied_first, "invalid time"),
        _snapshot_row(new_second, "2026-12-06T00:00:00"),
        "null",
        _snapshot_row(new_first, "2026-12-06T00:00:00Z")[:-1],
    ]
    (tmp_path / "events.jsonl").write_text("\n".join(rows))

    assert [lookup.mint for lookup in rotate_lookups(lookups, tmp_path)] == [
        new_first, new_second, tied_first, tied_second, recent,
    ]


def test_rotation_covers_all_mints_over_capacity_limited_rounds(tmp_path):
    lookups = [HeliusRpcLookup(mint) for mint in ADDRESSES[:5]]
    capacity = 2
    seen = set()
    assert rotate_lookups(lookups, tmp_path) == lookups
    for round_number in range(ceil(len(lookups) / capacity)):
        selected = rotate_lookups(lookups, tmp_path)[:capacity]
        known_time = (START + timedelta(minutes=5 * round_number)).isoformat()
        with (tmp_path / "events.jsonl").open("a", encoding="utf-8") as stream:
            for lookup in selected:
                stream.write(_snapshot_row(lookup.mint, known_time) + "\n")
                seen.add(lookup.mint)
    assert seen == {lookup.mint for lookup in lookups}


@pytest.mark.parametrize(("source", "indices"), [(SOURCE, [1, 0]), (helius_rpc.SOURCE, [0, 1])])
@pytest.mark.parametrize("dry_run", [False, True])
def test_cli_rotates_only_holder_lookups(tmp_path, monkeypatch, capsys, source, indices, dry_run):
    mints = ADDRESSES[:2]
    expected = [mints[index] for index in indices]
    tokens = tmp_path / "tokens"
    tokens.write_text("\n".join(mints))
    (tmp_path / "events.jsonl").write_text(_snapshot_row(mints[0], START.isoformat()) + "\n")
    args = ["collect", "--source", source, "--tokens", str(tokens), "--config", str(CONFIG),
            "--out", str(tmp_path)]
    collected = []

    def capture_collect(config, lookups, out, **kwargs):
        collected.extend(lookup.mint for lookup in lookups)

    monkeypatch.setattr("solana_quant.cli.collect", capture_collect)
    monkeypatch.setenv(API_KEY_ENV, SENTINEL)
    assert main([*args, "--dry-run"] if dry_run else args) == 0
    if dry_run:
        lines = capsys.readouterr().out.splitlines()
        assert [json.loads(line.split(" ", 2)[2])["params"][0] for line in lines] == expected
        assert collected == []
    else:
        assert collected == expected


def _owner(program, data):
    return {"owner": program, "data": [base64.b64encode(data).decode(), "base64"]}


def _pool(base_byte=0, account_byte=2):
    return POOL_DISC + bytes(35) + bytes(31) + bytes([base_byte]) + bytes(95) + bytes([account_byte])


def _responses():
    return [
        _response([
            {"address": address, "amount": str(900 - n), "decimals": 6}
            for n, address in enumerate(ADDRESSES)
        ]),
        _response([
            {"owner": TOKEN if n % 2 else TOKEN_2022, "data": {"parsed": {
                "type": "account", "info": {"mint": MINT, "owner": owner},
            }}}
            for n, owner in enumerate([*OWNERS[:5], OWNERS[1]])
        ]),
        _response([
            _owner(PUMP, CURVE_DISC),
            _owner(SWAP, _pool()),
            _owner(PUMP, b"looklike"),
            _owner(SWAP, _pool(base_byte=1, account_byte=4)),
            None,
        ]),
        _response({"data": {"parsed": {"type": "mint", "info": {"supply": "9000", "decimals": 6}}}}),
    ]


def _collect(out, responses, *, max_requests=4, duration=None):
    clock = FakeClock()
    replies = iter(responses)
    calls = []

    def opener(request, *, timeout):
        assert request.full_url == URL
        calls.append((clock.elapsed, json.loads(request.data)))
        reply = next(replies)
        if isinstance(reply, int):
            raise HTTPError(URL, reply, "failed", {}, io.BytesIO(b"failed"))
        return _reply(json.dumps(reply).encode())

    receipt = collect(
        HeliusRpcConfig(max_requests=max_requests), [HeliusRpcLookup(MINT)], out,
        source=SOURCE, endpoint=URL, sequence=holder_snapshot,
        transport=HttpTransport([HOST], opener), clock=clock, duration=duration,
    )
    return receipt, calls


def test_collect_validates_exclusions_and_uses_final_receive_time(tmp_path):
    receipt, calls = _collect(tmp_path, _responses())
    assert [time for time, _ in calls] == [0, 1, 2, 3]
    assert [request["method"] for _, request in calls] == [
        "getTokenLargestAccounts", "getMultipleAccounts", "getMultipleAccounts", "getAccountInfo",
    ]
    assert [request["params"] for _, request in calls] == [
        [MINT, {"commitment": "finalized"}],
        [ADDRESSES, {"commitment": "finalized", "encoding": "jsonParsed"}],
        [OWNERS[:5], {"commitment": "finalized", "encoding": "base64"}],
        [MINT, {"commitment": "finalized", "encoding": "jsonParsed"}],
    ]
    assert receipt["requests"] == receipt["responses"] == 4
    assert (receipt["snapshots"], receipt["errors"], receipt["stop_reason"]) == (1, 0, "max_requests")
    assert [row["url"] for row in records(tmp_path / "raw.jsonl")] == [URL] * 4
    event, = records(tmp_path / "events.jsonl")
    assert (event["source"], event["kind"], event["mint"]) == (SOURCE, "holder_snapshot", MINT)
    assert event["known_time"] == (START + timedelta(seconds=3)).isoformat(timespec="microseconds")
    payload = event["payload"]
    assert (payload["supply"], payload["decimals"], payload["complete_list"]) == ("9000", 6, True)
    assert payload["creator"] is payload["creator_amount"] is payload["lp"] is None
    assert [account["address"] for account in payload["accounts"]] == ADDRESSES
    assert [account["owner"] for account in payload["accounts"]] == [*OWNERS[:5], OWNERS[1]]
    assert [account["amount"] for account in payload["accounts"]] == [str(900 - n) for n in range(6)]
    assert [account["owner_program"] for account in payload["accounts"]] == [PUMP, SWAP, PUMP, SWAP, None, SWAP]
    assert [account["exclusion"] for account in payload["accounts"]] == [
        "pump_bonding_curve", "pumpswap_pool", None, None, None, None,
    ]

    prepared = tmp_path / "prepared.jsonl"
    assert main(["prepare-data", "--events", str(tmp_path / "events.jsonl"), "--out", str(prepared)]) == 0
    snapshot, = records(prepared)
    assert snapshot["payload"] == {"top10_pct": 39.84444444444444, "creator_pct": None}
    assert snapshot["known_time"] == event["known_time"]


def _creator_responses(curve_creator=b"", pool_creator=b""):
    responses = _responses()
    owners = responses[2]["result"]["value"]
    owners[0] = _owner(PUMP, CURVE_DISC + bytes(41) + curve_creator)
    owners[1] = _owner(SWAP, _pool() + bytes(40) + pool_creator)
    # This pool has a different base mint and must never supply a creator.
    owners[3] = _owner(SWAP, _pool(base_byte=1, account_byte=4) + bytes(72))
    return responses


def _creator_account(index, amount):
    return {"pubkey": ADDRESSES[index], "account": {
        "owner": (TOKEN, TOKEN_2022)[index],
        "data": {"parsed": {"type": "account", "info": {
            "mint": MINT, "owner": CREATOR, "tokenAmount": {"amount": amount},
        }}},
    }}


@pytest.mark.parametrize(("curve", "pool", "amounts", "total", "percentage"), [
    (CREATOR_BYTES, b"", [], "0", 0),
    (b"", CREATOR_BYTES, ["90", "180"], "270", 3),
    (CREATOR_BYTES, CREATOR_BYTES, ["9007199254740993", "2"], "9007199254740995", 100079991719344.39),
])
def test_creator_snapshot_and_prepare(tmp_path, curve, pool, amounts, total, percentage):
    responses = _creator_responses(curve, pool)
    responses.append(_response([_creator_account(index, amount) for index, amount in enumerate(amounts)]))
    responses.append(_response({"amount": "0"}))
    receipt, calls = _collect(tmp_path, responses, max_requests=len(responses))
    assert receipt["requests"] == receipt["responses"] == len(responses)
    assert (receipt["snapshots"], receipt["errors"], receipt["stop_reason"]) == (1, 0, "max_requests")
    time, request = calls[4]
    assert time == 4
    assert request["method"] == "getTokenAccountsByOwner"
    assert request["params"] == [CREATOR, {"mint": MINT}, {"encoding": "jsonParsed", "commitment": "finalized"}]
    assert [row["url"] for row in records(tmp_path / "raw.jsonl")] == [URL] * len(responses)
    event, = records(tmp_path / "events.jsonl")
    assert event["known_time"] == (START + timedelta(seconds=len(responses) - 1)).isoformat(timespec="microseconds")
    assert (event["payload"]["creator"], event["payload"]["creator_amount"]) == (CREATOR, total)
    prepared = tmp_path / "prepared.jsonl"
    assert main(["prepare-data", "--events", str(tmp_path / "events.jsonl"), "--out", str(prepared)]) == 0
    snapshot, = records(prepared)
    assert snapshot["payload"] == {"top10_pct": 39.84444444444444, "creator_pct": percentage}


@pytest.mark.parametrize(("curve", "pool"), [
    (CREATOR_BYTES, bytes(31) + b"\x08"),
    (bytes(32), b""),
    (CREATOR_BYTES, bytes(32)),
    (CREATOR_BYTES[:-1], CREATOR_BYTES[:-1]),
])
def test_unresolved_creator_skips_balance_lookup(tmp_path, curve, pool):
    responses = _creator_responses(curve, pool)
    responses.append(_response({"amount": "0"}))
    receipt, calls = _collect(tmp_path, responses, max_requests=5)
    assert [call["method"] for _, call in calls[4:]] == ["getTokenSupply"]
    assert (receipt["snapshots"], receipt["errors"]) == (1, 0)
    event, = records(tmp_path / "events.jsonl")
    assert event["payload"]["creator"] is event["payload"]["creator_amount"] is None


@pytest.mark.parametrize("field", ["mint", "owner", "tokenAmount", "program", "result"])
def test_malformed_creator_response_fails_entire_snapshot(tmp_path, field):
    account = _creator_account(0, "123")
    info = account["account"]["data"]["parsed"]["info"]
    if field == "program":
        account["account"]["owner"] = PUMP
    elif field != "result":
        info[field] = ADDRESSES[0]
    response = _response({} if field == "result" else [account])
    receipt, _ = _collect(tmp_path, [*_creator_responses(CREATOR_BYTES), response], max_requests=5)
    assert (receipt["requests"], receipt["snapshots"], receipt["errors"]) == (5, 0, 1)
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"


def test_request_budget_can_interrupt_creator_lookup(tmp_path):
    receipt, calls = _collect(tmp_path, _creator_responses(CREATOR_BYTES))
    assert len(calls) == receipt["requests"] == 4
    assert (receipt["snapshots"], receipt["errors"], receipt["stop_reason"]) == (0, 1, "max_requests")
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"


@pytest.mark.parametrize("mutation", ["wrong-program", "wrong-mint", "middle-http", "base64", "mint-supply"])
def test_failure_writes_one_error_and_no_snapshot(tmp_path, mutation):
    responses = _responses()
    token = responses[1]["result"]["value"][0]
    if mutation == "wrong-program":
        token["owner"] = PUMP
    elif mutation == "wrong-mint":
        token["data"]["parsed"]["info"]["mint"] = ADDRESSES[0]
    elif mutation == "middle-http":
        responses[1] = 401
    elif mutation == "base64":
        responses[2]["result"]["value"][0]["data"][0] = "?"
    else:
        responses[3]["result"]["value"]["data"]["parsed"]["info"]["supply"] = "4.5"
    max_requests = {"base64": 3, "mint-supply": 4}.get(mutation, 2)
    receipt, _ = _collect(tmp_path, responses, max_requests=max_requests)
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"
    assert (receipt["errors"], receipt["snapshots"], receipt["requests"]) == (1, 0, max_requests)


def test_retries_only_failed_step(tmp_path):
    responses = _responses()
    responses.insert(1, 429)
    receipt, calls = _collect(tmp_path, responses, max_requests=5)
    assert calls[1][1] == calls[2][1]
    assert [time for time, _ in calls] == [0, 1, 2, 3, 4]
    assert (receipt["requests"], receipt["retries"], receipt["errors"], receipt["snapshots"]) == (5, 1, 0, 1)


@pytest.mark.parametrize(("max_requests", "duration", "reason"), [
    (3, None, "max_requests"),
    (4, 2.5, "max_duration_s"),
])
def test_interrupted_poll_has_one_error(tmp_path, max_requests, duration, reason):
    receipt, _ = _collect(tmp_path, _responses(), max_requests=max_requests, duration=duration)
    assert (receipt["requests"], receipt["stop_reason"]) == (3, reason)
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"


def test_keyed_cli_and_dry_run(tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    tokens = tmp_path / "tokens"
    tokens.write_text(MINT)
    args = ["collect", "--source", SOURCE, "--tokens", str(tokens), "--config", str(CONFIG),
            "--out", str(out), "--duration", "5"]
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    with pytest.raises(SystemExit) as missing:
        main(args)
    assert missing.value.code == 2
    assert API_KEY_ENV in capsys.readouterr().err
    assert main([*args, "--dry-run"]) == 0
    assert capsys.readouterr().out.startswith(f"POST {URL} ")
    assert not out.exists()

    monkeypatch.setenv(API_KEY_ENV, SENTINEL)
    monkeypatch.setattr("solana_quant.cli.SystemClock", FakeClock)
    replies = iter(_creator_responses(CREATOR_BYTES))

    def opener(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url._replace(query="").geturl() == URL
        assert parse_qs(url.query) == {"api-key": [SENTINEL]}
        if json.loads(request.data)["method"] == "getTokenAccountsByOwner":
            raise OSError(request.full_url + SENTINEL)
        return _reply(json.dumps(next(replies)).encode())

    def transport(hosts, **kwargs):
        return HttpTransport(hosts, opener, **kwargs)

    monkeypatch.setattr("solana_quant.collect.http_transport.HttpTransport", transport)
    assert main(args) == 0
    event, = records(out / "events.jsonl")
    assert event["kind"] == "collection_error"
    for path in out.iterdir():
        assert b"sentinel-helius-secret" not in path.read_bytes()
    raw = records(out / "raw.jsonl")
    assert [row["status"] for row in raw] == [200, 200, 200, 200, None]
    assert all(row["url"] == URL for row in raw)
    assert all(b"sentinel-helius-secret" not in base64.b64decode(row["body_base64"]) for row in raw[:-1])
    captured = capsys.readouterr()
    assert "sentinel-helius-secret" not in captured.out + captured.err
    with pytest.raises(OSError, match="^Authenticated HTTP request failed$") as error:
        transport([HOST], api_key=SENTINEL).request(
            "POST", URL, timeout=1, body=b'{"method":"getTokenAccountsByOwner"}',
            content_type="application/json",
        )
    assert error.value.__cause__ is error.value.__context__ is None
    assert "sentinel-helius-secret" not in str(error.value)


def test_retry_exhaustion_records_one_poll_error(tmp_path):
    receipt, calls = _collect(tmp_path, [_responses()[0], 503, 429, 500])
    assert [call["method"] for _, call in calls] == ["getTokenLargestAccounts"] + ["getMultipleAccounts"] * 3
    assert (receipt["errors"], receipt["retries"], receipt["snapshots"]) == (1, 2, 0)
    event, = records(tmp_path / "events.jsonl")
    assert event["kind"] == "collection_error"
    assert event["payload"]["error"] == "HTTP 500"


def test_repeated_polls_respect_per_mint_interval(tmp_path):
    receipt, calls = _collect(tmp_path, _responses() * 2, max_requests=8)
    assert [time for time, _ in calls] == [0, 1, 2, 3, 30, 31, 32, 33]
    assert (receipt["snapshots"], receipt["errors"]) == (2, 0)


def test_stops_after_three_consecutive_forbidden_responses(tmp_path):
    receipt, _ = _collect(tmp_path, [403, 403, 403], max_requests=10)
    assert (receipt["stop_reason"], receipt["requests"], receipt["errors"]) == ("forbidden", 3, 3)


@pytest.mark.parametrize(("length", "quote", "account_count", "expected_quote"), [
    (48, b"", 1, None),
    (49, b"", 1, "So11111111111111111111111111111111111111112"),
    (114, b"\x07" * 31, 1, "So11111111111111111111111111111111111111112"),
    (115, bytes(32), 1, "So11111111111111111111111111111111111111112"),
    (115, CREATOR_BYTES, 1, CREATOR),
    (115, CREATOR_BYTES, 2, None),
    (115, CREATOR_BYTES, 0, None),
])
def test_curve_account_payload(tmp_path, length, quote, account_count, expected_quote):
    responses = _responses()
    reserves = (2**64 - 1, 3, 41, 1234567)
    data = CURVE_DISC + b"".join(value.to_bytes(8, "little") for value in reserves)
    data = (data + bytes(8) + b"\x01" + bytes(34) + quote)[:length]
    owners = responses[2]["result"]["value"]
    owners[0] = _owner(PUMP, data) if account_count == 1 else None
    if account_count == 2:
        # This owner has two distinct token accounts in the response.
        owners[1] = _owner(PUMP, data)
    _collect(tmp_path, responses)
    event, = records(tmp_path / "events.jsonl")
    assert event["payload"]["curve"] == (None if expected_quote is None else {
        "address": OWNERS[0], "complete": True, "quote_mint": expected_quote,
        "virtual_token_reserves": str(reserves[0]), "virtual_quote_reserves": str(reserves[1]),
        "real_token_reserves": str(reserves[2]), "real_quote_reserves": str(reserves[3]),
    })


@pytest.mark.parametrize(("pool_supply", "mint_supply", "percentage"), [
    (100, "0", 100),
    (100, "25", 75),
    (100, "125", 0),
    (0, "0", None),
    (100, 25, None),
])
def test_lp_supply_and_prepare(tmp_path, pool_supply, mint_supply, percentage):
    responses = _responses()
    lp_bytes = bytes(31) + b"\x07"
    pool_data = bytearray(_pool() + bytes(40))
    pool_data[107:139] = lp_bytes
    pool_data[203:211] = pool_supply.to_bytes(8, "little")
    responses[2]["result"]["value"][1] = _owner(SWAP, pool_data)
    responses.append(_response({"amount": mint_supply}))
    receipt, calls = _collect(tmp_path, responses, max_requests=5)
    assert receipt["requests"] == receipt["responses"] == 5
    assert calls[-1][1]["method"] == "getTokenSupply"
    assert calls[-1][1]["params"] == [CREATOR, {"commitment": "finalized"}]
    event, = records(tmp_path / "events.jsonl")
    if isinstance(mint_supply, int):
        assert event["kind"] == "collection_error"
        assert receipt["errors"] == 1
        return
    assert event["payload"]["lp"] == {
        "pool": OWNERS[1], "lp_mint": CREATOR, "lp_supply": str(pool_supply),
        "lp_mint_supply": mint_supply,
    }
    prepared = tmp_path / "prepared.jsonl"
    assert main(["prepare-data", "--events", str(tmp_path / "events.jsonl"), "--out", str(prepared)]) == 0
    snapshot, = records(prepared)
    if percentage is None:
        assert "lp_locked_or_burned_pct" not in snapshot["payload"]
    else:
        assert snapshot["payload"]["lp_locked_or_burned_pct"] == percentage


@pytest.mark.parametrize("ambiguous", [True, False])
def test_lp_lookup_requires_one_pool_and_remaining_budget(tmp_path, ambiguous):
    responses = _responses()
    owners = responses[2]["result"]["value"]
    owners[1] = _owner(SWAP, _pool() + bytes(40))
    if ambiguous:
        owners[3] = _owner(SWAP, _pool(account_byte=4) + bytes(40))
    receipt, calls = _collect(tmp_path, responses)
    assert len(calls) == receipt["requests"] == 4
    event, = records(tmp_path / "events.jsonl")
    if ambiguous:
        assert event["kind"] == "holder_snapshot"
        assert event["payload"]["lp"] is None
    else:
        assert event["kind"] == "collection_error"
        assert receipt["stop_reason"] == "max_requests"
