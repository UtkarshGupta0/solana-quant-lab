"""Point-in-time evaluation of mandatory screening gates."""

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Literal

from solana_quant.features import MarketState, Missing, Stale

from .config import BOOLEAN_FIELDS, COMPARISONS, Gate, ScreeningConfig, is_number

DERIVED_INPUTS = {
    "heat": ("vol_5m", "vol_1h"),
    "net_buys_5m": ("buys_5m", "sells_5m"),
}


@dataclass(frozen=True)
class GateResult:
    gate: str
    outcome: Literal["pass", "fail", "abstain"]
    observed: bool | int | float | Fraction | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Verdict:
    passed: bool
    rule_version: str
    gates: tuple[GateResult, ...]


def _evaluate(state: MarketState, mint: str, t: datetime, gate: Gate) -> GateResult:
    fields = DERIVED_INPUTS.get(gate.field, (gate.field,))
    observations = [state.require(mint, t, field) for field in fields]
    values = []
    for field, observation in zip(fields, observations, strict=True):
        if isinstance(observation, (Missing, Stale)):
            return GateResult(gate.name, "abstain", reason=observation.reason)
        value = observation.value
        valid = type(value) is bool if field in BOOLEAN_FIELDS else is_number(value)
        if not valid:
            return GateResult(gate.name, "abstain", reason="invalid_field_value")
        values.append(value)

    observed = values[0]
    if gate.field in BOOLEAN_FIELDS:
        passed = observed == gate.value
    elif gate.field in DERIVED_INPUTS:
        # Use exact arithmetic on the decimal representations of the observations.
        short, baseline = (Fraction(str(value)) for value in values)
        if gate.field == "heat":
            if baseline == 0:
                return GateResult(gate.name, "abstain", reason="heat_baseline_zero")
            observed = short * 12 / baseline
        else:
            observed = short - baseline
        passed = COMPARISONS[gate.operator](observed, Fraction(str(gate.value)))
    else:
        passed = COMPARISONS[gate.operator](observed, gate.value)
    return GateResult(gate.name, "pass" if passed else "fail", observed)


def screen(state: MarketState, mint: str, t: datetime, config: ScreeningConfig) -> Verdict:
    """Evaluate every gate against observations available at t."""
    gates = tuple(_evaluate(state, mint, t, gate) for gate in config.gates)
    return Verdict(bool(gates) and all(gate.outcome == "pass" for gate in gates), config.rule_version, gates)
