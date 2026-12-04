"""Evaluate exit rules against point-in-time observations."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction

from solana_quant.features import FieldValue, MarketState

from .config import COMPARISONS, ExitConfig


@dataclass(frozen=True)
class WatchedPosition:
    """Entry snapshot for one position, with prices and liquidity in USD."""

    mint: str
    entered_at: datetime
    entry_price: Decimal
    entry_liquidity: Decimal


@dataclass(frozen=True)
class ExitIntent:
    fraction_of_original: Decimal
    reason: str
    rule_version: str


@dataclass(frozen=True)
class WatcherState:
    """Decision history for one position. Advance it only for accepted decisions."""

    market: MarketState
    peak_price: Decimal | None = None
    stages_taken: tuple[int, ...] = ()
    exit_requested: bool = False
    remaining_fraction: Decimal = Decimal(1)


@dataclass(frozen=True)
class ExitIssue:
    field: str
    detail: str
    reason: str = "exit_unverifiable"


@dataclass(frozen=True)
class Evaluation:
    intents: list[ExitIntent]
    state: WatcherState
    issues: tuple[ExitIssue, ...] = ()


def _utc(t: datetime) -> datetime:
    if t.utcoffset() is None:
        raise ValueError("expected a timezone-aware timestamp")
    return t.astimezone(UTC)


def _decimal(value: object) -> Decimal:
    if type(value) not in (int, float, str, Decimal):
        raise ValueError("expected a nonnegative finite number")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("expected a nonnegative finite number") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("expected a nonnegative finite number")
    return result


def _change_pct(current: Decimal, baseline: Decimal) -> Fraction:
    return 100 * (Fraction(current) - Fraction(baseline)) / Fraction(baseline)


def _remaining_after(remaining: Decimal, sold: Decimal) -> Decimal:
    with localcontext() as context:
        # Both operands are fractions of the original position, bounded by one.
        context.prec = 2 - min(0, remaining.as_tuple().exponent, sold.as_tuple().exponent)
        return remaining - sold


def evaluate(
    position: WatchedPosition, state: WatcherState, t: datetime, config: ExitConfig
) -> Evaluation:
    """Return intents and next state for a single position.

    creator_sells_since_entry counts creator sales during the position lifetime.
    top10_single_holder_sale_pct_of_supply measures the largest observed sale
    by one top-10 holder since entry, in percentage points of total supply.
    Missing optional abort observations are reported alongside verified decisions.
    A fresh price contributes to the peak even when liquidity cannot be verified.
    """
    if state.exit_requested:
        return Evaluation([], state)

    t = _utc(t)
    elapsed = t - _utc(position.entered_at)
    entry_price = _decimal(position.entry_price)
    entry_liquidity = _decimal(position.entry_liquidity)
    if elapsed.days < 0 or not entry_price or not entry_liquidity:
        raise ValueError("evaluation requires a valid entry snapshot at or before t")

    issues: list[ExitIssue] = []

    def read(field: str) -> Decimal | None:
        observation = state.market.require(position.mint, t, field)
        if isinstance(observation, FieldValue):
            try:
                return _decimal(observation.value)
            except ValueError:
                issues.append(ExitIssue(field, "invalid_value"))
        else:
            issues.append(ExitIssue(field, observation.reason))
        return None

    price = read("price_usd")
    liquidity = read("liquidity_usd")
    peak = max(entry_price, state.peak_price or entry_price)
    if price is not None:
        peak = max(peak, price)
        state = replace(state, peak_price=peak)
    if price is None or liquidity is None:
        return Evaluation([], state, tuple(issues))

    creator_sales = read("creator_sells_since_entry")
    holder_sale = read("top10_single_holder_sale_pct_of_supply")
    buys = read("buys_5m")
    sells = read("sells_5m")
    price_gain = _change_pct(price, entry_price)
    rules = config.rules

    def full_exit(reason: str) -> Evaluation:
        intent = ExitIntent(state.remaining_fraction, reason, config.rule_version)
        closed = replace(state, remaining_fraction=Decimal(0), exit_requested=True)
        return Evaluation([intent], closed, tuple(issues))

    for reason, metric in (
        ("liquidity_drop", -_change_pct(liquidity, entry_liquidity)),
        ("creator_sale", creator_sales),
        ("top10_holder_sale", holder_sale),
        ("price_stop", price_gain),
    ):
        if metric is not None and rules[reason].matches(metric):
            return full_exit(reason)

    pressure = rules["sell_pressure"]
    if buys is not None and sells is not None and COMPARISONS[pressure.operator](
        Fraction(sells), Fraction(buys) * Fraction(pressure.value)
    ):
        return full_exit("sell_pressure")

    trail = rules["trailing_stop"]
    if trail.after_stage in state.stages_taken and trail.matches(_change_pct(price, peak)):
        return full_exit("trailing_stop")

    time_exit = rules["time_exit"]
    elapsed_hours = Fraction(
        (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds,
        3_600_000_000,
    )
    if time_exit.matches(elapsed_hours) and COMPARISONS[time_exit.peak_gain_operator](
        _change_pct(peak, entry_price), time_exit.peak_gain_pct
    ):
        return full_exit("time_exit")

    intents = []
    for stage in (1, 2):
        reason = f"take_profit_{stage}"
        rule = rules[reason]
        if stage not in state.stages_taken and rule.matches(price_gain):
            fraction = rule.fraction_of_original
            intents.append(ExitIntent(fraction, reason, config.rule_version))
            state = replace(
                state,
                stages_taken=(*state.stages_taken, stage),
                remaining_fraction=_remaining_after(state.remaining_fraction, fraction),
            )
    return Evaluation(intents, state, tuple(issues))
