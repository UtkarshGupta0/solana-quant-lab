"""Interfaces for offline event providers."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from .events import Event
from .fixtures import load_fixture


@runtime_checkable
class Provider(Protocol):
    """Supply events in a window of availability times."""

    name: str

    def events(self, start: datetime, end: datetime) -> Iterable[Event]:
        """Return events with start <= known_time <= end."""


@dataclass
class FixtureProvider:
    """Read events from a local JSONL fixture."""

    name: str
    path: str | Path

    def events(self, start: datetime, end: datetime) -> list[Event]:
        """Return events in file order within the inclusive known_time window."""
        return [event for event in load_fixture(self.path) if start <= event.known_time <= end]
