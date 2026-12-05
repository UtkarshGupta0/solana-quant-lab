import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import pytest

from solana_quant import __version__
from solana_quant.cli import main
from solana_quant.collect.dexscreener import Lookup, snapshot_events
from solana_quant.data.events import Event
from solana_quant.evaluation.replay_runner import WATCH_AND_EXECUTION_FIELDS
from solana_quant.screening import load_config
from solana_quant.screening.engine import DERIVED_INPUTS
from solana_quant.simulator.ledger import Ledger

ROOT = Path(__file__).resolve().parents[2]
STRATEGY = ROOT / "configs/strategies/bramo-v1.toml"
EXITS = ROOT / "configs/strategies/bramo-v1-exits.toml"


def _fixture(name):
    return ROOT / "tests/fixtures/replay" / name


def _run(out, fixture_name, *options):
    return main([
        "replay", "--fixture", str(_fixture(fixture_name)), "--strategy", str(STRATEGY),
        "--exits", str(EXITS), "--out", str(out), *options,
    ])


def _read(out):
    records = [json.loads(line) for line in (out / "decisions.jsonl").read_text().splitlines()]
    summary = json.loads((out / "summary.json").read_text())
    return records, summary


def _ledger_rows(out):
    with closing(sqlite3.connect(out / "ledger.sqlite")) as db:
        return (
            db.execute("SELECT fill_id, mint, side, timestamp FROM fills ORDER BY rowid").fetchall(),
            db.execute("SELECT starting_cash, cash FROM balances").fetchall(),
            db.execute("SELECT * FROM positions ORDER BY mint").fetchall(),
        )


def _check_trace(records, fills):
    expected = []
    for record in records:
        if record["type"] == "screening" and record["passed"]:
            execution, side = record["entry"], "buy"
        elif record["type"] == "exit_intent":
            execution, side = record["execution"], "sell"
        else:
            continue
        if execution["status"] in {"FILLED", "PARTIAL"}:
            expected.append((execution["fill_id"], record["mint"], side, execution["eval_time"]))
    assert fills == expected


def test_replay_screening_and_determinism(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    assert _run(first, "screening.jsonl") == _run(second, "screening.jsonl") == 0
    for name in ("decisions.jsonl", "summary.json", "manifest.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()

    records, summary = _read(first)
    fills, balances, positions = _ledger_rows(first)
    assert (fills, balances, positions) == _ledger_rows(second)
    assert {row[1] for row in fills} == {row[0] for row in positions} == {"synthetic-profit", "synthetic-stale"}
    assert [row[2] for row in fills] == ["buy", "sell", "buy"]
    _check_trace(records, fills)

    screened = [record for record in records if record["type"] == "screening"]
    assert [record["mint"] for record in screened] == [
        "synthetic-profit", "synthetic-rejected", "synthetic-stale", "synthetic-stale",
    ]
    assert [record["passed"] for record in screened] == [True, False, False, True]
    assert screened[1]["rule_version"] == hashlib.sha256(STRATEGY.read_bytes()).hexdigest()
    assert {
        "gate": "mint_authority_revoked", "outcome": "fail", "reason": "threshold_not_met",
    } in screened[1]["gates"]
    assert {
        "gate": "freeze_authority_revoked", "outcome": "pass", "reason": None,
    } in screened[-1]["gates"]
    assert [record["reason"] for record in records if record["type"] == "exit_intent"] == ["take_profit_1"]
    assert summary["trades"] == 3
    assert Decimal(summary["realized_pnl"]) > 0
    assert summary["ending_cash"] == format(
        Decimal(balances[0][1]).quantize(Decimal("1E-8"), rounding=ROUND_HALF_EVEN), "f",
    )
    reported = [summary["ending_cash"], summary["realized_pnl"]]
    for position in summary["open_positions"].values():
        reported.extend(position.values())
    assert all(-Decimal(value).as_tuple().exponent <= 8 for value in reported)
    assert Decimal(summary["open_positions"]["synthetic-profit"]["qty"]) > 0
    assert summary["rejected_per_gate"]["mint_authority_revoked"] == 2
    assert summary["rejected_per_gate"]["freeze_authority_revoked"] == 0

    manifest = json.loads((first / "manifest.json").read_text())
    assert manifest["package_version"] == __version__
    for key, path in (
        ("fixture_sha256", _fixture("screening.jsonl")),
        ("strategy_sha256", STRATEGY),
        ("exits_sha256", EXITS),
    ):
        assert manifest[key] == hashlib.sha256(path.read_bytes()).hexdigest()
    ages = manifest["parameters"]["max_age_seconds"]
    assert {field for field, age in ages.items() if age is None} == {
        "mint_authority_revoked", "freeze_authority_revoked",
    }
    assert {age for age in ages.values() if age is not None} == {60}
    assert ages.keys() == WATCH_AND_EXECUTION_FIELDS | {
        field for gate in load_config(STRATEGY).gates
        for field in DERIVED_INPUTS.get(gate.field, (gate.field,))
    }

    with closing(Ledger(first / "ledger.sqlite")) as ledger:
        assert ledger.reconcile() == []
    with pytest.raises(SystemExit) as failure:
        _run(first, "screening.jsonl")
    assert failure.value.code == 2
    assert (fills, balances, positions) == _ledger_rows(first)


@pytest.mark.parametrize("recovered", [False, True])
def test_vanishing_liquidity_and_exit_retry(tmp_path, recovered):
    fixture_name = "recovered.jsonl" if recovered else "vanished.jsonl"
    assert _run(tmp_path, fixture_name) == 0
    records, summary = _read(tmp_path)
    failed_exit = records[1]
    assert failed_exit["type"] == "exit_intent"
    assert failed_exit["reason"] == "liquidity_drop"
    assert failed_exit["execution"]["status"] == "NO_FILL"
    assert failed_exit["execution"]["reason"] == "nonpositive_reserves"
    assert failed_exit["execution"]["fill_id"] is None

    fills, _, _ = _ledger_rows(tmp_path)
    _check_trace(records, fills)
    with closing(Ledger(tmp_path / "ledger.sqlite")) as ledger:
        assert ledger.reconcile() == []
        position = ledger.position("synthetic-vanished")
        if recovered:
            assert records[2]["execution"]["status"] == "FILLED"
            assert summary["trades"] == 2
            assert position.qty == 0
            assert position.realized_pnl < 0
            assert summary["open_positions"] == {}
        else:
            assert summary["trades"] == 1
            assert position.qty > 0
            assert Decimal(summary["realized_pnl"]) == position.realized_pnl == 0
            assert "synthetic-vanished" in summary["open_positions"]
            assert Decimal(summary["ending_cash"]) < 1000


def test_replay_uses_holder_curve_liquidity(tmp_path):
    time = datetime(2026, 12, 4, tzinfo=UTC)
    quote_mint = "So11111111111111111111111111111111111111112"
    dex, = snapshot_events(Lookup("synthetic-curve"), json.dumps([{
        "pairAddress": "synthetic-pool", "priceUsd": "0.02", "priceNative": "0.0002",
        "quoteToken": {"address": quote_mint},
    }]).encode(), time)
    holder_time = time + timedelta(seconds=1)
    holder = Event(
        source="helius_holders", kind="holder_snapshot", mint=dex.mint, schema_version=1,
        event_time=holder_time, known_time=holder_time,
        payload={"supply": "100", "accounts": [], "complete_list": True, "curve": {
            "address": dex.pool, "quote_mint": quote_mint, "complete": False,
            "real_quote_reserves": "500000000000",
        }},
    )
    raw = tmp_path / "raw.jsonl"
    raw.write_text("\n".join(event.to_canonical_json() for event in (holder, dex)) + "\n")
    prepared = tmp_path / "prepared.jsonl"
    assert main(["prepare-data", "--events", str(raw), "--out", str(prepared)]) == 0
    out = tmp_path / "replay"
    assert main([
        "replay", "--fixture", str(prepared), "--strategy", str(STRATEGY),
        "--exits", str(EXITS), "--out", str(out),
    ]) == 0
    records, _ = _read(out)
    liquidity = [
        next(gate["outcome"] for gate in record["gates"] if gate["gate"] == "liquidity_usd")
        for record in records if record["type"] == "screening"
    ]
    assert liquidity == ["abstain", "pass"]
