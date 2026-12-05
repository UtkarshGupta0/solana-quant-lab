import json
from datetime import UTC, datetime, timedelta

import pytest

from solana_quant.cli import main

WALLET = "A" * 32
OTHER = "B" * 32
START = datetime(2026, 1, 1, tzinfo=UTC)
HOLDING = "qualifying_wallets_holding"
SALES = "listed_wallet_sells_60m"


def _account(owner, amount, exclusion=None):
    return {"owner": owner, "amount": str(amount), "exclusion": exclusion}


def _holder(minute, *accounts, complete=True, mint="sample"):
    known = (START + timedelta(minutes=minute)).isoformat()
    return {
        "source": "helius_holders",
        "kind": "holder_snapshot",
        "mint": mint,
        "event_time": min(known, START.isoformat()),
        "known_time": known,
        "schema_version": 1,
        "payload": {"accounts": accounts, "complete_list": complete, "supply": "100"},
    }


def _prepare(tmp_path, records, config=None):
    raw = tmp_path / "raw.jsonl"
    raw.write_text("".join(json.dumps(record) + "\n" for record in records))
    out = tmp_path / "out.jsonl"
    args = ["prepare-data", "--events", str(raw), "--out", str(out)]
    if config is not None:
        wallets = tmp_path / "wallets.toml"
        wallets.write_text(config)
        args += ["--wallets", str(wallets)]
    assert main(args) == 0
    return out.read_bytes()


def _wallet(address=WALLET, added="2026-01-01T00:00:00Z"):
    return f'[[wallets]]\naddress = "{address}"\nadded = {added}\nsource = "synthetic"\n'


def test_no_wallets_matches_existing_output(tmp_path):
    records = [_holder(0, _account(WALLET, 10))]
    baseline = (
        b'{"event_time":"2026-01-01T00:00:00.000000+00:00","kind":"snapshot",'
        b'"known_time":"2026-01-01T00:00:00.000000+00:00","mint":"sample",'
        b'"payload":{"top10_pct":10.0},"pool":null,"schema_version":1,'
        b'"slot":null,"source":"helius_holders"}\n'
    )
    assert _prepare(tmp_path, records) == baseline
    assert _prepare(tmp_path, records, "# Empty list\n") == baseline
    assert _prepare(tmp_path, records, _wallet(added="2026-01-01T00:00:01Z")) == baseline


@pytest.mark.parametrize(
    ("first_minute", "later_accounts", "complete", "expected"),
    [
        (0, [_account(WALLET, 4), _account(WALLET, 5)], True, 1),
        (0, [_account(WALLET, 4), _account(WALLET, 6)], True, 0),
        (0, [_account(WALLET, 11)], True, 0),
        (0, [], False, None),
        (0, [], True, 1),
        (0, [_account(WALLET, 10, "pool")], False, None),
        (0, [_account(WALLET, 0)], False, 1),
        (-1, [], False, 0),
        (-1, [], True, 0),
    ],
)
def test_sales_window(tmp_path, first_minute, later_accounts, complete, expected):
    rows = [
        _holder(60, *later_accounts, complete=complete),
        _holder(first_minute, _account(WALLET, 10)),
        _holder(30, _account(WALLET, 99), mint="different"),
        _holder(61),
    ]
    if first_minute < 0:
        rows.append(_holder(1))
    output = _prepare(tmp_path, rows, _wallet())
    observation = json.loads(output.splitlines()[-2])["payload"]
    if expected is None:
        assert SALES not in observation
    else:
        assert observation[SALES] == expected


def test_quorum_counts_owners_and_ignores_excluded_accounts(tmp_path):
    row = _holder(
        0, _account(WALLET, 2), _account(WALLET, 3), _account(OTHER, 10, "pool"),
        complete=False,
    )
    payload = json.loads(_prepare(tmp_path, [row], _wallet() + _wallet(OTHER)))["payload"]
    assert payload[HOLDING] == 1
    assert payload[SALES] == 0


@pytest.mark.parametrize("complete", [False, True])
def test_disappearance_followed_by_lower_balance(tmp_path, complete):
    rows = [
        _holder(0, _account(WALLET, 10), _account(OTHER, 20)),
        _holder(10, complete=complete),
        _holder(20, _account(WALLET, 7), _account(OTHER, 15)),
        _holder(30, _account(WALLET, 3), _account(OTHER, 12)),
    ]
    config = _wallet() + _wallet(OTHER) + "removed = 2026-01-01T00:30:00Z\n"
    payloads = [json.loads(line)["payload"] for line in _prepare(tmp_path, rows, config).splitlines()]
    assert payloads[-1][HOLDING] == 1
    if complete:
        assert payloads[-2][SALES] == 2
        assert payloads[-1][SALES] == 1
    else:
        assert SALES not in payloads[-1]


def test_equal_availability_times_have_deterministic_sales(tmp_path):
    rows = [
        {**_holder(0, _account(WALLET, 10)), "slot": 1},
        {**_holder(0, _account(WALLET, 5)), "slot": 2},
    ]
    output = _prepare(tmp_path, rows, _wallet())
    assert output == _prepare(tmp_path, list(reversed(rows)), _wallet())
    assert all(json.loads(line)["payload"][SALES] == 1 for line in output.splitlines())
