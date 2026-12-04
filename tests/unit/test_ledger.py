import sqlite3
from contextlib import closing
from decimal import Decimal, localcontext

import pytest

from solana_quant.simulator import Fill, FillRejected, Ledger, Position


def make_fill(fill_id, side, qty, price, fee="0", mint="token"):
    return Fill(
        fill_id, mint, side, Decimal(qty), Decimal(price), Decimal(fee),
        "2026-12-04T00:00:00Z", "test_signal", "1",
    )


def test_decimal_values_are_exact_and_stored_as_text(tmp_path):
    path = tmp_path / "ledger.sqlite"
    qty = "9007199254740993.123456789012345678901"
    fee = "0.000000000000000000001"
    with closing(Ledger(path, "9007199254740994")) as ledger, localcontext() as context:
        context.prec = 8
        ledger.record_fill(make_fill("buy", "buy", qty, "1", fee))
        assert ledger.cash == Decimal("0.876543210987654321098")
        assert ledger.position("token") == Position(
            Decimal(qty), Decimal("9007199254740993.123456789012345678902"), Decimal(0)
        )
        assert ledger.reconcile() == []
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT qty, price, fee, typeof(qty) FROM fills").fetchone() == (
            qty, "1", str(Decimal(fee)), "text",
        )


def test_duplicate_fill_and_reopen_are_idempotent(tmp_path):
    path = tmp_path / "ledger.sqlite"
    buy = make_fill("first", "buy", "5", "3", "1")
    sell = make_fill("second", "sell", "2", "4", "1")
    with closing(Ledger(path, "100")) as ledger:
        assert ledger.record_fill(buy) == buy
        assert ledger.record_fill(make_fill("first", "buy", "8", "5")) == buy
        assert ledger.record_fill(sell) == sell
        snapshot = ledger.cash, ledger.position("token")
    with closing(Ledger(path)) as ledger:
        assert [ledger.record_fill(fill) for fill in (buy, sell)] == [buy, sell]
        assert (ledger.cash, ledger.position("token")) == snapshot
        assert ledger.reconcile() == []
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM fills").fetchone() == (2,)


@pytest.mark.parametrize(
    ("side", "qty", "price", "fee", "reason"),
    [
        ("buy", "1", "6", "1", "insufficient_cash"),
        ("sell", "3", "10", "0", "insufficient_quantity"),
        ("sell", "1", "1", "8", "insufficient_cash"),
    ],
)
def test_rejected_fill_leaves_ledger_unchanged(tmp_path, side, qty, price, fee, reason):
    path = tmp_path / "ledger.sqlite"
    with closing(Ledger(path, "10")) as ledger:
        ledger.record_fill(make_fill("seed", "buy", "2", "2"))
        snapshot = ledger.cash, ledger.position("token")
        with pytest.raises(FillRejected) as rejection:
            ledger.record_fill(make_fill("rejected", side, qty, price, fee))
        assert rejection.value.reason == reason
        assert (ledger.cash, ledger.position("token")) == snapshot
        assert ledger.reconcile() == []
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT fill_id FROM fills").fetchall() == [("seed",)]


def test_average_cost_and_pnl_with_fees(tmp_path):
    # Buy 10 at 10 plus 10 fee: cash 1000 - 110 = 890, unit basis 110 / 10 = 11.
    # Sell 4 at 15 less 4 fee: cash 890 + 56 = 946, basis 110 - 44 = 66,
    # realized 56 - 44 = 12, and 6 units at a mark of 15 give unrealized 24.
    # Buy 4 at 20 plus 4 fee: cash 946 - 84 = 862, basis 66 + 84 = 150,
    # unit basis 150 / 10 = 15, and 10 units at a mark of 20 give unrealized 50.
    # Sell 10 at 18 less 10 fee: cash 862 + 170 = 1032, basis 0,
    # cumulative realized 12 + 170 - 150 = 32.
    scenarios = [
        (make_fill("1", "buy", "10", "10", "10"), "890", "10", "110", "11", "0", "15", "40"),
        (make_fill("2", "sell", "4", "15", "4"), "946", "6", "66", "11", "12", "15", "24"),
        (make_fill("3", "buy", "4", "20", "4"), "862", "10", "150", "15", "12", "20", "50"),
        (make_fill("4", "sell", "10", "18", "10"), "1032", "0", "0", "0", "32", "18", "0"),
    ]
    with closing(Ledger(tmp_path / "ledger.sqlite", "1000")) as ledger:
        assert ledger.cash == Decimal("1000")
        assert ledger.position("token") == Position()
        for fill, cash, qty, basis, unit_basis, realized, mark, unrealized in scenarios:
            ledger.record_fill(fill)
            position = ledger.position("token")
            assert ledger.cash == Decimal(cash)
            assert position == Position(*map(Decimal, (qty, basis, realized)))
            assert position.average_cost == Decimal(unit_basis)
            assert position.unrealized_pnl(mark) == Decimal(unrealized)
            assert ledger.reconcile() == []


def test_reconcile_detects_direct_fill_tampering_after_reopen(tmp_path):
    path = tmp_path / "ledger.sqlite"
    with closing(Ledger(path, "100")) as ledger:
        ledger.record_fill(make_fill("first", "buy", "3", "7"))
        ledger.record_fill(make_fill("second", "buy", "2", "4", mint="other"))
        assert ledger.reconcile() == []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE fills SET qty = '4' WHERE fill_id = 'first'")
    with closing(Ledger(path)) as ledger:
        assert ledger.reconcile() == [
            "cash: stored 71, expected 64",
            "qty for token: stored 3, expected 4",
        ]
