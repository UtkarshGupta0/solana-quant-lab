"""Validate and version the Bramo exit and account risk parameters."""

import hashlib
import operator
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

COMPARISONS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
_RULES = {
    "liquidity_drop": (">=", "percent_from_entry"),
    "creator_sale": (">", "sales_since_entry"),
    "top10_holder_sale": (">", "percent_of_supply"),
    "sell_pressure": (">", "multiple_of_buys_5m"),
    "price_stop": ("<=", "percent_from_entry"),
    "take_profit_1": (">=", "percent_from_entry"),
    "take_profit_2": (">=", "percent_from_entry"),
    "trailing_stop": ("<=", "percent_from_peak"),
    "time_exit": (">=", "hours_since_entry"),
    "daily_loss": (">=", "account_units"),
    "max_open": (">=", "positions"),
}
_EXTRA_KEYS = {
    "take_profit_1": {"fraction_of_original"},
    "take_profit_2": {"fraction_of_original"},
    "trailing_stop": {"after_stage"},
    "time_exit": {"peak_gain_operator", "peak_gain_pct", "peak_gain_unit"},
}


@dataclass(frozen=True)
class Rule:
    operator: str
    value: Decimal
    unit: str
    source: str
    fraction_of_original: Decimal = Decimal(0)
    after_stage: int | None = None
    peak_gain_operator: str | None = None
    peak_gain_pct: Decimal | None = None
    peak_gain_unit: str | None = None

    def matches(self, measured: Fraction | int | Decimal) -> bool:
        return COMPARISONS[self.operator](measured, self.value)


@dataclass(frozen=True)
class ExitConfig:
    rules: Mapping[str, Rule]
    rule_version: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "rules", MappingProxyType(dict(self.rules)))


def _keys(table: object, expected: set[str], label: str) -> None:
    if not isinstance(table, dict):
        raise ValueError(f"{label}: expected a table")
    if table.keys() != expected:
        raise ValueError(
            f"{label}: missing {sorted(expected - table.keys())}, "
            f"unexpected {sorted(table.keys() - expected)}"
        )


def _number(value: object, label: str) -> Decimal:
    if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
        raise ValueError(f"{label}: expected a finite number")
    return Decimal(value)


def _parse_rule(name: str, table: dict) -> Rule:
    _keys(table, {"operator", "value", "unit", "source"} | _EXTRA_KEYS.get(name, set()), name)
    if (table["operator"], table["unit"]) != _RULES[name]:
        raise ValueError(f"{name}: unexpected operator or unit")
    if not isinstance(table["source"], str) or not table["source"].strip():
        raise ValueError(f"{name}: source must be a non-blank string")

    value = _number(table["value"], name)
    minimum = -100 if name in {"price_stop", "trailing_stop"} else 0
    if value < minimum or (minimum < 0 and value >= 0):
        raise ValueError(f"{name}: threshold out of range")
    if name in {"liquidity_drop", "top10_holder_sale"} and value > 100:
        raise ValueError(f"{name}: percent exceeds 100")
    if name in {"creator_sale", "max_open"} and type(table["value"]) is not int:
        raise ValueError(f"{name}: expected an integer threshold")

    values = dict(table, value=value)
    if "fraction_of_original" in table:
        fraction = _number(table["fraction_of_original"], name)
        if not 0 < fraction < 1:
            raise ValueError(f"{name}: fraction must be between 0 and 1")
        values["fraction_of_original"] = fraction
    if name == "trailing_stop" and (
        type(table["after_stage"]) is not int or table["after_stage"] != 2
    ):
        raise ValueError("trailing_stop: expected after_stage = 2")
    if name == "time_exit":
        if (table["peak_gain_operator"], table["peak_gain_unit"]) != ("<", "percent_from_entry"):
            raise ValueError("time_exit: unexpected peak gain operator or unit")
        values["peak_gain_pct"] = _number(table["peak_gain_pct"], "time_exit.peak_gain_pct")
        if values["peak_gain_pct"] <= 0:
            raise ValueError("time_exit: peak gain must be positive")
    return Rule(**values)


def load_config(path: str | Path) -> ExitConfig:
    """Load the exit TOML and hash its raw bytes, including whitespace and comments."""
    raw = Path(path).read_bytes()
    data = tomllib.loads(raw.decode("utf-8"), parse_float=Decimal)
    _keys(data, set(_RULES), "config")
    rules = {name: _parse_rule(name, data[name]) for name in _RULES}
    first, second = rules["take_profit_1"], rules["take_profit_2"]
    if first.value >= second.value:
        raise ValueError("take-profit thresholds must increase")
    if Fraction(first.fraction_of_original) + Fraction(second.fraction_of_original) >= 1:
        raise ValueError("take-profit fractions must leave a residual")
    return ExitConfig(rules, hashlib.sha256(raw).hexdigest())
