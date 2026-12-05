"""Validate decisions before constructing simulated orders."""

import logging
from collections.abc import Mapping
from math import fsum, isfinite

from solana_quant.simulator.execution import Order

from .actions import entry_options
from .types import Decision, EntryContext

_LOG = logging.getLogger(__name__)


def _rejection_reason(decision: Decision, names: set[str]) -> str | None:
    if decision.status != "ok":
        return "decision_status"
    if not isinstance(decision.probabilities, Mapping) or decision.probabilities.keys() != names:
        return "probability_keys"
    values = tuple(decision.probabilities.values())
    try:
        if any(not isfinite(value) or not 0 <= value <= 1 for value in values):
            return "invalid_probability"
        if abs(fsum(values) - 1) > 1e-6:
            return "probability_sum"
    except (TypeError, ValueError, OverflowError):
        return "invalid_probability"
    if not isinstance(decision.choice, str) or decision.choice not in names:
        return "unavailable_choice"
    return None


def admit(decision: Decision, context: EntryContext) -> Order | None:
    """Recompute the allowed options and default to skip on invalid decisions."""
    names = {option.name for option in entry_options(context)}
    if reason := _rejection_reason(decision, names):
        _LOG.debug("Defaulting to skip for %s: %s", context.mint, reason)
        return None
    if decision.choice == "skip":
        return None
    return Order(
        context.order_id, context.mint, "buy", context.as_of, context.ticket, context.max_slippage_pct,
    )
