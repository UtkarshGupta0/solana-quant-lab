"""Simulate execution in an assumed constant-product pool.

The model uses reserve_quote and reserve_token, with quote denominated in
simulation cash units and fee_pct charged on the quote side. This code never
signs or sends anything.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Context, Decimal, InvalidOperation, localcontext
from enum import StrEnum
from typing import Literal

from solana_quant.features.state import MarketState, Missing, Stale

from .ledger import Fill, FillRejected, Ledger, _multiply, _subtract

_ZERO = Decimal(0)


class ExecutionStatus(StrEnum):
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    REJECTED = "REJECTED"
    NO_FILL = "NO_FILL"


@dataclass(frozen=True)
class Order:
    """Size is gross quote for a buy or token quantity for a sell.

    max_slippage_pct is a Decimal fraction, so Decimal("0.01") means 1%.
    """

    order_id: str
    mint: str
    side: Literal["buy", "sell"]
    decision_time: datetime
    size: Decimal
    max_slippage_pct: Decimal


@dataclass(frozen=True)
class ExecutionParams:
    """max_pool_fraction and fee_pct are Decimal fractions."""

    latency: timedelta
    max_pool_fraction: Decimal
    fee_pct: Decimal


@dataclass(frozen=True)
class ExecutionResult:
    """Filled and unfilled amounts use the order's size units.

    qty is the number of tokens traded and proceeds is the net quote received
    on a sell. A buy has zero proceeds.
    """

    status: ExecutionStatus
    reason: str | None
    eval_time: datetime
    fill_id: str
    filled_amount: Decimal
    unfilled_amount: Decimal
    qty: Decimal = _ZERO
    proceeds: Decimal = _ZERO


def _reserves(state: MarketState, mint: str, when: datetime) -> tuple[Decimal, Decimal] | str:
    quote = state.require(mint, when, "reserve_quote")
    token = state.require(mint, when, "reserve_token")
    if isinstance(quote, Missing) or isinstance(token, Missing):
        return "missing_reserves"
    if isinstance(quote, Stale) or isinstance(token, Stale):
        return "stale_reserves"

    try:
        reserve_quote, reserve_token = Decimal(str(quote.value)), Decimal(str(token.value))
    except InvalidOperation:
        return "invalid_reserves"
    if not reserve_quote.is_finite() or not reserve_token.is_finite():
        return "invalid_reserves"
    if reserve_quote <= 0 or reserve_token <= 0:
        return "nonpositive_reserves"
    return reserve_quote, reserve_token


def simulate(order: Order, state: MarketState, ledger: Ledger, params: ExecutionParams) -> ExecutionResult:
    """Price a single order and record its fill using a stable order-derived ID.

    Replay uses the same order, state and params. Ledger price rounding on buys
    is downward so a recurring price cannot cause a debit above the quote budget.
    """
    if order.side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    if order.size <= 0 or order.max_slippage_pct < 0:
        raise ValueError("size must be positive and max_slippage_pct must be nonnegative")
    if params.latency < timedelta(0):
        raise ValueError("latency must be nonnegative")
    if not 0 < params.max_pool_fraction <= 1 or not 0 <= params.fee_pct < 1:
        raise ValueError("max_pool_fraction must be in (0, 1] and fee_pct in [0, 1)")

    eval_time = order.decision_time + params.latency
    fill_id = f"execution:{order.order_id}"
    no_fill = ExecutionResult(ExecutionStatus.NO_FILL, None, eval_time, fill_id, _ZERO, order.size)
    reserves = _reserves(state, order.mint, eval_time)
    if isinstance(reserves, str):
        return replace(no_fill, reason=reserves)
    reference = _reserves(state, order.mint, order.decision_time)
    if isinstance(reference, str):
        return replace(no_fill, reason=f"decision_{reference}")

    reserve_quote, reserve_token = reserves
    buying = order.side == "buy"
    with localcontext(Context(prec=50)) as ctx:
        input_reserve = reserve_quote if buying else reserve_token
        filled = min(order.size, input_reserve * params.max_pool_fraction)
        unfilled = order.size - filled
        if buying:
            fee = filled * params.fee_pct
            net_quote = filled - fee
            qty = reserve_token * net_quote / (reserve_quote + net_quote)
            price = Context(prec=ctx.prec, rounding=ROUND_DOWN).divide(net_quote, qty)
        else:
            qty = filled
            gross_quote = reserve_quote * qty / (reserve_token + qty)
            fee = gross_quote * params.fee_pct
            price = gross_quote / qty

        # Compare fee-inclusive prices by cross multiplication to avoid division at the limit.
        reference_quote, reference_token = reference
        fee_multiplier = 1 - params.fee_pct
        if buying:
            exceeds_slippage = (reserve_quote + net_quote) * reference_token > (
                reference_quote * reserve_token * fee_multiplier * (1 + order.max_slippage_pct)
            )
        else:
            exceeds_slippage = reserve_quote * fee_multiplier * reference_token < (
                reference_quote * (reserve_token + qty) * (1 - order.max_slippage_pct)
            )
        if exceeds_slippage:
            return replace(no_fill, status=ExecutionStatus.REJECTED, reason="slippage")

    status = ExecutionStatus.PARTIAL if unfilled else ExecutionStatus.FILLED
    reason = "pool_cap" if unfilled else None
    fill = Fill(fill_id, order.mint, order.side, qty, price, fee, eval_time.isoformat(), reason or "filled", "1")
    try:
        recorded = ledger.record_fill(fill)
    except FillRejected as exc:
        return replace(no_fill, status=ExecutionStatus.REJECTED, reason=exc.reason)
    proceeds = _ZERO
    if recorded.side == "sell":
        proceeds = _subtract(_multiply(recorded.qty, recorded.price), recorded.fee)
    return ExecutionResult(status, reason, eval_time, recorded.fill_id, filled, unfilled, recorded.qty, proceeds)
