"""Point-in-time market observations and freshness checks."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType

from solana_quant.data import Event, replay

IRREVERSIBLE_FIELDS = frozenset({"mint_authority_revoked", "freeze_authority_revoked"})


def default_max_ages(fields: Iterable[str], seconds: int) -> dict[str, timedelta | None]:
    """Build per-field age limits for replay and evaluation."""
    max_age = timedelta(seconds=seconds)
    return {field: None if field in IRREVERSIBLE_FIELDS else max_age for field in fields}


@dataclass(frozen=True)
class FieldValue:
    value: object
    known_time: datetime
    source: str
    event_time: datetime


@dataclass(frozen=True)
class Missing:
    field: str
    reason: str


@dataclass(frozen=True)
class Stale:
    field: str
    reason: str
    known_time: datetime
    age: timedelta
    max_age: timedelta


@dataclass(frozen=True)
class MarketStateConfig:
    """Maximum age by field, with unlimited age for absent or None entries."""

    max_age: Mapping[str, timedelta | None]

    def __post_init__(self) -> None:
        max_age = dict(self.max_age)
        if any(age is not None and age < timedelta(0) for age in max_age.values()):
            raise ValueError("max_age must be non-negative")
        object.__setattr__(self, "max_age", MappingProxyType(max_age))

    @property
    def max_age_seconds(self) -> dict[str, float | None]:
        return {
            field: age.total_seconds() if age is not None else None
            for field, age in self.max_age.items()
        }


class MarketState:
    """Retain replayed events in availability order by mint.

    Replay keeps the first record for each identity. Reordering conflicting
    records with the same identity can therefore change the selected record.
    """

    def __init__(self, events: Iterable[Event], config: MarketStateConfig) -> None:
        self._config = config
        self._events_by_mint: dict[str, list[Event]] = {}
        for event in replay(events):
            self._events_by_mint.setdefault(event.mint, []).append(event)

    def as_of(self, mint: str, t: datetime) -> dict[str, FieldValue]:
        """Return the latest observations known at t, including stale observations."""
        fields: dict[str, FieldValue] = {}
        for event in self._events_by_mint.get(mint, ()):
            if event.known_time > t:
                break
            for field, value in event.payload.items():
                fields[field] = FieldValue(value, event.known_time, event.source, event.event_time)
        return fields

    def require(self, mint: str, t: datetime, field: str) -> FieldValue | Missing | Stale:
        """Return a required observation or the reason it cannot be used at t."""
        value = self.as_of(mint, t).get(field)
        if value is None:
            return Missing(field, "field_not_observed")
        age = t - value.known_time
        max_age = self._config.max_age.get(field)
        if max_age is not None and age > max_age:
            return Stale(field, "max_age_exceeded", value.known_time, age, max_age)
        return value
