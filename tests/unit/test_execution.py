from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from sqlite3 import connect

import pytest

from solana_quant.data import Event
from solana_quant.features import MarketState, MarketStateConfig
from solana_quant.simulator import ExecutionParams, ExecutionStatus, Ledger, Order, simulate

DECISION = datetime(2026, 1, 1, tzinfo=UTC)
ORDER = Order("order-1", "mint", "buy", DECISION, Decimal(20), Decimal(2))
PARAMS = ExecutionParams(timedelta(seconds=5), Decimal(1), Decimal("0.5"))


def reserves(quote=90, token=100, *, delay=0):
    return Event(
        "test", "reserves", ORDER.mint, DECISION, DECISION + timedelta(seconds=delay),
        {"reserve_quote": quote, "reserve_token": token}, 1, slot=delay,
    )


@pytest.fixture
def account(tmp_path):
    path = tmp_path / "ledger.sqlite"
    ledger = Ledger(path, starting_cash=100)
    try:
        yield ledger, path
    finally:
        ledger.close()


def stored_fills(path):
    with connect(path) as db:
        return db.execute("SELECT fill_id, qty, price, fee FROM fills").fetchall()


def test_latency_uses_only_reserves_known_at_evaluation(account):
    ledger, _ = account
    state = MarketState(
        [reserves(30, 100, delay=6), reserves(), reserves("90", "200", delay=3)],
        MarketStateConfig({}),
    )

    result = simulate(ORDER, state, ledger, PARAMS)

    assert result.status == ExecutionStatus.FILLED
    assert result.eval_time == DECISION + PARAMS.latency
    # With 10 net quote, the decision, evaluation, and later reserves yield 10, 20, and 25 tokens.
    assert result.qty == Decimal(20)


def test_buy_constant_product_and_replay(account):
    ledger, path = account
    state = MarketState([reserves()], MarketStateConfig({}))

    result = simulate(ORDER, state, ledger, PARAMS)
    # Fee = 20 * 0.5 = 10. k = 90 * 100 = 9000. New token reserve = 9000 / 100 = 90.
    assert result.status == ExecutionStatus.FILLED
    assert result.qty == Decimal(10)
    assert result.filled_amount == Decimal(20)
    assert result.unfilled_amount == result.proceeds == 0
    assert simulate(ORDER, state, ledger, PARAMS) == result
    assert ledger.cash == 80
    assert ledger.position(ORDER.mint).qty == 10
    rows = stored_fills(path)
    assert len(rows) == 1
    fill_id, qty, price, fee = rows[0]
    assert fill_id == result.fill_id
    assert tuple(map(Decimal, (qty, price, fee))) == (Decimal(10), Decimal(1), Decimal(10))


def test_partial_sell_records_only_capped_quantity(account):
    ledger, path = account
    state = MarketState([reserves()], MarketStateConfig({}))
    simulate(ORDER, state, ledger, PARAMS)
    sell = replace(ORDER, order_id="sell", side="sell", size=Decimal(15))
    sell_state = MarketState([reserves(110, 100)], MarketStateConfig({}))

    result = simulate(sell, sell_state, ledger, replace(PARAMS, max_pool_fraction=Decimal("0.1")))

    # Sell 10 tokens into 100. Gross quote = 110 * 10 / 110 = 10. The fee is 5.
    assert result.status == ExecutionStatus.PARTIAL
    assert result.filled_amount == result.qty == Decimal(10)
    assert result.unfilled_amount == result.proceeds == Decimal(5)
    assert ledger.cash == 85
    assert ledger.position(ORDER.mint).qty == 0
    assert len(stored_fills(path)) == 2
    assert ledger.reconcile() == []


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_slippage_rejection_leaves_ledger_untouched(account, side):
    ledger, path = account
    state = MarketState([reserves()], MarketStateConfig({}))
    order = replace(ORDER, side=side, max_slippage_pct=Decimal("0.1"))

    result = simulate(order, state, ledger, PARAMS)

    assert result.status == ExecutionStatus.REJECTED
    assert result.reason == "slippage"
    assert result.filled_amount == result.qty == result.proceeds == 0
    assert result.unfilled_amount == order.size
    assert ledger.cash == 100
    assert stored_fills(path) == []


@pytest.mark.parametrize(
    ("events", "max_age", "reason"),
    [
        ([], {}, "missing_reserves"),
        ([reserves()], {"reserve_token": timedelta(seconds=4)}, "stale_reserves"),
        ([reserves(), reserves(0, delay=4)], {}, "nonpositive_reserves"),
        ([reserves(delay=4)], {}, "decision_missing_reserves"),
    ],
)
def test_unavailable_reserves_do_not_fill(account, events, max_age, reason):
    ledger, path = account
    result = simulate(ORDER, MarketState(events, MarketStateConfig(max_age)), ledger, PARAMS)

    assert result.status == ExecutionStatus.NO_FILL
    assert result.reason == reason
    assert result.filled_amount == 0
    assert result.unfilled_amount == ORDER.size
    assert ledger.cash == 100
    assert stored_fills(path) == []


def test_ledger_rejection_preserves_reason(account):
    ledger, path = account
    order = replace(ORDER, side="sell")
    result = simulate(order, MarketState([reserves()], MarketStateConfig({})), ledger, PARAMS)

    assert result.status == ExecutionStatus.REJECTED
    assert result.reason == "insufficient_quantity"
    assert stored_fills(path) == []
