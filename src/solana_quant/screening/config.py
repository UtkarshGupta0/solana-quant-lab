"""Load and validate versioned screening rules."""

import hashlib
import operator
import tomllib
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

COMPARISONS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
BOOLEAN_FIELDS = frozenset({"mint_authority_revoked", "freeze_authority_revoked"})
# This observation counts sales of the screened mint by listed wallets over 60 minutes.
SALE_FIELD = "listed_wallet_sells_60m"
NUMERIC_FIELDS = frozenset({
    "token_age_min", "liquidity_usd", "lp_locked_or_burned_pct", "insider_bundle_pct",
    "creator_pct", "top10_pct", "qualifying_wallets_holding", SALE_FIELD,
    "price_change_1h_pct", "vol_5m", "vol_1h", "buys_5m", "sells_5m",
    "heat", "net_buys_5m",
})
REQUIRED_KEYS = frozenset({"name", "field", "operator", "value", "unit", "source"})


@dataclass(frozen=True)
class Gate:
    name: str
    field: str
    operator: str
    value: int | float | bool
    unit: str
    source: str
    lookback_min: int | None = None


@dataclass(frozen=True)
class ScreeningConfig:
    gates: tuple[Gate, ...]
    rule_version: str


def is_number(value: object) -> bool:
    return type(value) is int or (type(value) is float and isfinite(value))


def _parse_gate(entry: object, index: int) -> Gate:
    label = f"gate {index}"
    if not isinstance(entry, dict):
        raise TypeError(f"{label}: expected a table")
    for key in sorted(REQUIRED_KEYS - entry.keys()):
        raise ValueError(f"{label}: missing {key}")
    for key in ("name", "field", "operator", "unit", "source"):
        if not isinstance(entry[key], str) or not entry[key].strip():
            raise ValueError(f"{label}: {key} must be a non-blank string")

    label = f"gate {entry['name']!r}"
    field, op, value = entry["field"], entry["operator"], entry["value"]
    if field in BOOLEAN_FIELDS:
        if op != "==":
            raise ValueError(f"{label}: unknown operator {op!r} for boolean field")
        if value is not True:
            raise ValueError(f"{label}: boolean authority threshold must be true")
    elif field in NUMERIC_FIELDS:
        if op not in COMPARISONS:
            raise ValueError(f"{label}: unknown operator {op!r} for numeric field")
        if not is_number(value):
            raise ValueError(f"{label}: value must be a finite number")
    else:
        raise ValueError(f"{label}: unknown field {field!r}")

    allowed_keys = REQUIRED_KEYS
    if field == SALE_FIELD:
        allowed_keys = REQUIRED_KEYS | {"lookback_min"}
        lookback = entry.get("lookback_min")
        if type(lookback) is not int or lookback != 60:
            raise ValueError(f"{label}: lookback_min must be 60 for {SALE_FIELD}")
    if extra_keys := entry.keys() - allowed_keys:
        raise ValueError(f"{label}: unexpected keys {sorted(extra_keys)}")
    return Gate(**entry)


def load_config(path: str | Path) -> ScreeningConfig:
    """Load TOML and hash its raw bytes, including whitespace and comments."""
    raw = Path(path).read_bytes()
    config = tomllib.loads(raw.decode("utf-8"))
    if set(config) != {"gates"} or not isinstance(config["gates"], list) or not config["gates"]:
        raise ValueError("config must contain a nonempty gates array of tables")
    gates = tuple(_parse_gate(entry, index) for index, entry in enumerate(config["gates"], 1))
    if len({gate.name for gate in gates}) != len(gates):
        raise ValueError("gate names must be unique")
    return ScreeningConfig(gates, hashlib.sha256(raw).hexdigest())
