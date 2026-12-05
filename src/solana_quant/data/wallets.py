"""Load the time-versioned list of qualifying wallets."""

import re
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

_ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"(?:\.[0-9]+)?(?:[Zz]|[+-]00:00)")


@dataclass(frozen=True)
class WalletInterval:
    address: str
    added: datetime
    removed: datetime | None
    source: str


@dataclass(frozen=True)
class WalletList:
    intervals: tuple[WalletInterval, ...]

    def active_at(self, time: datetime) -> frozenset[str]:
        return frozenset(
            row.address for row in self.intervals
            if row.added <= time and (row.removed is None or time < row.removed)
        )


def _utc_timestamp(value: object, field: str) -> datetime:
    if isinstance(value, str) and _TIMESTAMP.fullmatch(value):
        try:
            value = datetime.fromisoformat(value.upper())
        except ValueError:
            pass
    if isinstance(value, datetime) and value.utcoffset() == timedelta(0):
        return value
    raise ValueError(f"{field} must be an RFC 3339 UTC timestamp")


def _parse_wallet(row: object) -> WalletInterval:
    if not isinstance(row, dict):
        raise ValueError("expected a [[wallets]] table")
    address, source = row.get("address"), row.get("source")
    if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
        raise ValueError("address must be a 32–44 character base58 string")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source must be a non-empty string")
    added = _utc_timestamp(row.get("added"), "added")
    removed = _utc_timestamp(row["removed"], "removed") if "removed" in row else None
    if removed is not None and removed <= added:
        raise ValueError("removed must be later than added")
    return WalletInterval(address, added, removed, source)


def load_wallets(path: Path) -> WalletList:
    """Read TOML wallet intervals and reject overlapping activity for each address."""
    with path.open("rb") as stream:
        try:
            document = tomllib.load(stream)
        except ValueError as error:
            raise ValueError(f"{path}: {error}") from error

    rows = document.get("wallets", [])
    if not isinstance(rows, list):
        raise ValueError(f"{path}: expected an array of [[wallets]] tables")
    intervals = []
    for index, row in enumerate(rows, start=1):
        try:
            intervals.append(_parse_wallet(row))
        except ValueError as error:
            raise ValueError(f"{path}: wallet {index}: {error}") from error
    intervals.sort(key=lambda row: (row.address, row.added))
    for earlier, later in zip(intervals, intervals[1:]):
        if earlier.address == later.address and (earlier.removed is None or later.added < earlier.removed):
            raise ValueError(f"{path}: overlapping activity intervals for {later.address}")
    return WalletList(tuple(intervals))
