"""Immutable events and their canonical JSON representation."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import MappingProxyType


def _freeze_json(value: object) -> object:
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("payload object keys must be strings")
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise ValueError("payload must contain only JSON values")


def _encode_proxy(value: object) -> dict[str, object]:
    if isinstance(value, MappingProxyType):
        return dict(value)
    raise TypeError(f"cannot serialize {type(value).__name__}")


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=_encode_proxy)


def _utc_time(value: datetime, name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError(f"{name} must be a timezone-aware UTC datetime")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class Event:
    """An observation with separate occurrence and availability times."""

    source: str
    kind: str
    mint: str
    event_time: datetime
    known_time: datetime
    payload: Mapping[str, object]
    schema_version: int
    pool: str | None = None
    slot: int | None = None
    dedup_key: str = field(init=False)

    def __post_init__(self) -> None:
        for name in ("source", "kind", "mint"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-blank string")
        if self.pool is not None and not isinstance(self.pool, str):
            raise ValueError("pool must be a string or null")
        if self.slot is not None and type(self.slot) is not int:
            raise ValueError("slot must be an integer or null")
        if type(self.schema_version) is not int:
            raise ValueError("schema_version must be an integer")
        if not isinstance(self.payload, Mapping):
            raise TypeError("payload must be an object")

        event_time = _utc_time(self.event_time, "event_time")
        known_time = _utc_time(self.known_time, "known_time")
        if known_time < event_time:
            raise ValueError("known_time must be at or after event_time")
        object.__setattr__(self, "event_time", event_time)
        object.__setattr__(self, "known_time", known_time)
        object.__setattr__(self, "payload", _freeze_json(self.payload))
        _canonical_json(self.payload)  # Reject non-finite numbers before replay.

        identity = self._identity_fields()
        if "id" in self.payload:
            identity["id"] = self.payload["id"]
        key = hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()
        object.__setattr__(self, "dedup_key", key)

    def _identity_fields(self) -> dict[str, object]:
        return {
            "source": self.source,
            "kind": self.kind,
            "mint": self.mint,
            "pool": self.pool,
            "slot": self.slot,
            "event_time": self.event_time.isoformat(timespec="microseconds"),
        }

    def to_canonical_json(self) -> str:
        """Serialize the event with stable key order and UTC timestamps."""
        return _canonical_json({
            **self._identity_fields(),
            "known_time": self.known_time.isoformat(timespec="microseconds"),
            "payload": self.payload,
            "schema_version": self.schema_version,
        })
