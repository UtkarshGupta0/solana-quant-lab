import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from solana_quant.evaluation.replay_runner import DEFAULT_EXECUTION, run_replay
from solana_quant.screening import ScreeningConfig

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/replay"
STRATEGIES = ROOT / "configs/strategies"
EXITS = STRATEGIES / "bramo-v1-exits.toml"
START = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("fixture", sorted(FIXTURES.glob("*.jsonl")), ids=lambda path: path.stem)
def test_zero_latency_matches_historical_baseline_with_authority_override(fixture, tmp_path):
    # The historical goldens used the 60-second limit for both authority fields.
    run_replay(
        fixture, STRATEGIES / "bramo-v1.toml", EXITS, tmp_path,
        max_age={"mint_authority_revoked": timedelta(seconds=60), "freeze_authority_revoked": timedelta(seconds=60)},
    )
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    ages = manifest["parameters"]["max_age_seconds"]
    assert ages["mint_authority_revoked"] == ages["freeze_authority_revoked"] == 60

    for name in ("decisions.jsonl", "summary.json"):
        assert (tmp_path / name).read_bytes() == (FIXTURES / "golden" / fixture.stem / name).read_bytes()


def _time(seconds):
    return (START + timedelta(seconds=seconds)).isoformat()


def _event(mint, seconds, **changes):
    payload = {
        "price_usd": 1, "liquidity_usd": 100_000,
        "reserve_quote": 50_000, "reserve_token": 50_000,
    }
    return {
        "mint": mint, "known_time": _time(seconds), "event_time": _time(seconds),
        "payload": {**payload, **changes}, "source": "synthetic", "kind": "snapshot", "schema_version": 1,
    }


def _run_delayed(tmp_path, events, *, cash=1000, exit_config=EXITS):
    fixture = tmp_path / "input.jsonl"
    fixture.write_text("".join(json.dumps(event) + "\n" for event in events))
    out = tmp_path / "out"
    run_replay(
        fixture, ScreeningConfig((), "test"), exit_config, out, starting_cash=Decimal(cash),
        execution=replace(DEFAULT_EXECUTION, latency=timedelta(seconds=30)),
    )
    records = [json.loads(line) for line in (out / "decisions.jsonl").read_text().splitlines()]
    return records, json.loads((out / "summary.json").read_text())


@pytest.mark.parametrize("block_reason", ["insufficient_cash", "daily_risk_guard"])
def test_pending_buy_reserves_cash_and_position_slot(tmp_path, block_reason):
    cash = 25
    exits = EXITS
    if block_reason == "daily_risk_guard":
        cash = 100
        exits = tmp_path / "exits.toml"
        exits.write_text(EXITS.read_text().replace("value = 4\n", "value = 1\n"))
    records, summary = _run_delayed(
        tmp_path, [_event("A", 0), _event("A", 5), _event("B", 10), _event("B", 40)],
        cash=cash, exit_config=exits,
    )

    a, before, settlement, after = records
    assert a["entry"] == {
        "status": "PENDING", "fill_id": None, "fee": None, "order_id": settlement["order_id"],
        "decision_time": _time(0), "fill_time": _time(30),
    }
    assert (before["mint"], before["time"]) == ("B", _time(10))
    assert before["entry"] == {"status": "BLOCKED", "reason": block_reason, "fill_id": None, "fee": None}
    assert Decimal(before["cash"]) == cash
    assert Decimal(before["available_cash"]) == cash - 25
    assert Decimal(before["reserved_cash"]) == 25
    assert before["open_positions"] == []
    assert settlement["type"] == "settlement"
    assert settlement["time"] == _time(30)
    assert settlement["execution"]["status"] == "FILLED"
    assert Decimal(settlement["execution"]["qty"]) > 0
    assert Decimal(settlement["execution"]["price"]) > 0
    assert (after["mint"], after["time"], after["open_positions"]) == ("B", _time(40), ["A"])
    assert Decimal(after["reserved_cash"]) == 0
    assert Decimal(after["cash"]).quantize(Decimal("0.01")) == cash - 25
    assert summary["trades"] == 1
    assert records[-1]["cash"] == summary["ending_cash"] == f"{cash - 25:.8f}"


def test_pending_exit_keeps_holding_and_defers_cash_and_risk_update(tmp_path):
    exits = tmp_path / "exits.toml"
    exits.write_text(EXITS.read_text().replace(
        'value = 50\nunit = "account_units"', 'value = 1\nunit = "account_units"',
    ))
    drop = {"liquidity_usd": 50_000, "reserve_quote": 40_000}
    records, summary = _run_delayed(
        tmp_path,
        [_event("A", 0), _event("A", 40, **drop), _event("A", 45, **drop),
         _event("B", 50), _event("C", 70)],
        exit_config=exits,
    )

    buy, bought, exit_order, before, sold, after, bought_b = records
    assert buy["mint"] == bought["mint"] == exit_order["mint"] == "A"
    assert exit_order["execution"] == {
        "status": "PENDING", "fill_id": None, "fee": None, "order_id": sold["order_id"],
        "decision_time": _time(40), "fill_time": _time(70),
    }
    assert before["mint"] == "B"
    assert before["entry"]["status"] == "PENDING"
    assert before["cash"] == bought["cash"]
    assert before["open_positions"] == ["A"]
    assert Decimal(before["realized_pnl"]) == 0
    assert (sold["type"], sold["side"], sold["time"]) == ("settlement", "sell", _time(70))
    assert sold["execution"]["status"] == "FILLED"
    assert Decimal(sold["cash"]) > Decimal(before["cash"])
    assert Decimal(sold["realized_pnl"]) < -1
    assert after["mint"] == "C"
    assert after["entry"] == {
        "status": "BLOCKED", "reason": "daily_risk_guard", "fill_id": None, "fee": None,
    }
    assert after["open_positions"] == []
    assert (bought_b["type"], bought_b["mint"], bought_b["time"]) == ("settlement", "B", _time(80))
    assert summary["trades"] == 3
    assert list(summary["open_positions"]) == ["B"]


@pytest.mark.parametrize(
    ("reserves", "status", "cash_after"),
    [
        ({"reserve_quote": 1000, "reserve_token": 1000}, "PARTIAL", 65),
        ({"reserve_quote": 1000, "reserve_token": 100}, "REJECTED", 75),
        ({"reserve_quote": 0}, "NO_FILL", 75),
        ({"price_usd": 0}, "BLOCKED", 75),
    ],
)
def test_drain_settles_buys_in_fill_order_and_releases_reservations(tmp_path, reserves, status, cash_after):
    records, summary = _run_delayed(
        tmp_path,
        [_event("A", 0, reserve_quote=1000, reserve_token=1000),
         _event("B", 10), _event("A", 20, **reserves)],
        cash=75,
    )

    _, _, first, second = records
    assert (first["mint"], first["time"], first["execution"]["status"]) == ("A", _time(30), status)
    assert Decimal(first["cash"]).quantize(Decimal("0.01")) == cash_after
    assert Decimal(first["reserved_cash"]) == 25
    if status != "PARTIAL":
        assert first["execution"]["qty"] is None
        assert first["execution"]["price"] is None
    assert (second["mint"], second["time"], second["execution"]["status"]) == ("B", _time(40), "FILLED")
    assert Decimal(second["reserved_cash"]) == 0
    assert Decimal(summary["ending_cash"]) == cash_after - 25
