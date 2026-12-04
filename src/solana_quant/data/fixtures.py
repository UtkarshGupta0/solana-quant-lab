"""Offline fixture loading and deterministic event replay."""

import hashlib
import json
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path

from .events import Event

SUPPORTED_SCHEMA_VERSIONS = frozenset({1})


class FixtureError(ValueError):
    """An invalid event record in a JSONL fixture."""


def load_fixture(path: str | Path) -> list[Event]:
    """Read versioned events from a local JSONL file."""
    events = []
    with Path(path).open("rb") as fixture:
        for line_number, raw_line in enumerate(fixture, start=1):
            try:
                line = raw_line.decode("utf-8")
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise TypeError("expected an event object")
                version = record["schema_version"]
                if type(version) is not int or version not in SUPPORTED_SCHEMA_VERSIONS:
                    raise ValueError(f"unsupported schema_version {version!r}")
                record.pop("_comment", None)
                for name in ("event_time", "known_time"):
                    record[name] = datetime.fromisoformat(record[name])
                events.append(Event(**record))
            except (ValueError, KeyError, TypeError, RecursionError) as error:
                raise FixtureError(f"{path}, line {line_number}: {error}") from error
    return events


def _replay_order(event: Event) -> tuple[datetime, datetime, tuple[bool, int], str]:
    slot = (event.slot is not None, event.slot if event.slot is not None else 0)
    return event.known_time, event.event_time, slot, event.dedup_key


def replay(events: Iterable[Event]) -> Iterator[Event]:
    """Keep the first event for each identity, then sort by availability."""
    unique: dict[str, Event] = {}
    for event in events:
        unique.setdefault(event.dedup_key, event)
    yield from sorted(unique.values(), key=_replay_order)


def replay_digest(events: Iterable[Event]) -> str:
    """Hash replayed canonical JSON records joined by newlines."""
    stream = "\n".join(event.to_canonical_json() for event in replay(events))
    return hashlib.sha256(stream.encode("utf-8")).hexdigest()
