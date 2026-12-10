"""Load per-field freshness overrides for offline replay and evaluation."""

import tomllib
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path

from solana_quant.decision.bridge import ENTRY_FEATURES
from solana_quant.evaluation.replay_runner import WATCH_AND_EXECUTION_FIELDS
from solana_quant.features import IRREVERSIBLE_FIELDS

# ENTRY_FEATURES includes the screening observation fields. Derived gates
# use the age limits of their inputs.
_KNOWN_FIELDS = ENTRY_FEATURES | WATCH_AND_EXECUTION_FIELDS


def load_max_age_config(path: Path) -> Mapping[str, timedelta]:
    """Read a TOML table of finite age limits in whole seconds."""
    with path.open("rb") as stream:
        table = tomllib.load(stream).get("max_age_seconds")
    if not isinstance(table, dict):
        # A malformed table is a configuration value error, like an invalid entry.
        raise ValueError(f"{path}: max_age_seconds must be a TOML table")  # noqa: TRY004

    ages = {}
    for field, seconds in table.items():
        if field in IRREVERSIBLE_FIELDS:
            raise ValueError(f"{path}: max_age_seconds.{field} is irreversible and has no age limit")
        if field not in _KNOWN_FIELDS:
            raise ValueError(f"{path}: unknown max_age_seconds field {field!r}")
        if type(seconds) is not int or seconds < 0:
            raise ValueError(f"{path}: max_age_seconds.{field} must be a nonnegative integer")
        try:
            ages[field] = timedelta(seconds=seconds)
        except OverflowError as error:
            raise ValueError(f"{path}: max_age_seconds.{field} exceeds the supported duration") from error
    return ages
