"""Copy allow-listed market observations into backend requests."""

from collections.abc import Iterable
from dataclasses import asdict
from datetime import datetime
from math import isfinite

from solana_quant.features import FieldValue, MarketState
from solana_quant.screening.config import BOOLEAN_FIELDS, NUMERIC_FIELDS
from solana_quant.screening.engine import DERIVED_INPUTS

from .actions import entry_options
from .types import DecisionRequest, EntryContext

ENTRY_FEATURES = (BOOLEAN_FIELDS | NUMERIC_FIELDS | {"price_usd"}) - DERIVED_INPUTS.keys()


def entry_request(
    market: MarketState, mint: str, t: datetime, context: EntryContext, features: Iterable[str],
) -> DecisionRequest:
    """Build an entry request without exposing the market or portfolio objects."""
    if (mint, t) != (context.mint, context.as_of):
        raise ValueError("entry request must match the context mint and time")
    values = {}
    for name in sorted(ENTRY_FEATURES.intersection(features)):
        observation = market.require(mint, t, name)
        if not isinstance(observation, FieldValue):
            values[name] = {"value": None, "reason": observation.reason}
            continue
        value = observation.value
        if type(value) not in (bool, int, float, str) or (type(value) is float and not isfinite(value)):
            values[name] = {"value": None, "reason": "invalid_field_value"}
        else:
            values[name] = {"value": value, "reason": None}

    verdict = context.verdict
    state = {
        "features": values,
        "gates": [asdict(result) for result in verdict.gates] if verdict else [],
    }
    return DecisionRequest("entry.v1", mint, t, state, entry_options(context), "skip")
