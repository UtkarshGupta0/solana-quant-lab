"""Load the time-versioned list of qualifying wallets."""

import re
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

_ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"(?:\.[0-9]+)?(?:[Zz]|[+-]00:00)")


class WalletListError(ValueError):
    """Invalid wallet-list file or entry."""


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
    raise WalletListError(f"{field} must be an RFC 3339 UTC timestamp")


def _parse_wallet(row: object) -> WalletInterval:
    if not isinstance(row, dict):
        raise WalletListError("expected a [[wallets]] table")
    address, source = row.get("address"), row.get("source")
    if not isinstance(address, str) or not _ADDRESS.fullmatch(address):
        raise WalletListError("address must be a 32–44 character base58 string")
    if not isinstance(source, str) or not source.strip():
        raise WalletListError("source must be a non-empty string")
    added = _utc_timestamp(row.get("added"), "added")
    removed = _utc_timestamp(row["removed"], "removed") if "removed" in row else None
    if removed is not None and removed <= added:
        raise WalletListError("removed must be later than added")
    return WalletInterval(address, added, removed, source)


def load_wallets(path: Path) -> WalletList:
    """Read TOML wallet intervals and reject overlapping activity for each address."""
    with path.open("rb") as stream:
        try:
            document = tomllib.load(stream)
        except ValueError as error:
            raise WalletListError(f"{path}: {error}") from error

    rows = document.get("wallets", [])
    if not isinstance(rows, list):
        raise WalletListError(f"{path}: expected an array of [[wallets]] tables")
    intervals = []
    for index, row in enumerate(rows, start=1):
        try:
            intervals.append(_parse_wallet(row))
        except WalletListError as error:
            raise WalletListError(f"{path}: wallet {index}: {error}") from error
    intervals.sort(key=lambda row: (row.address, row.added))
    for earlier, later in pairwise(intervals):
        if earlier.address == later.address and (earlier.removed is None or later.added < earlier.removed):
            raise WalletListError(f"{path}: overlapping activity intervals for {later.address}")
    return WalletList(tuple(intervals))
