"""Typed inputs and results for point-in-time decisions."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from typing import Literal, Protocol

from solana_quant.screening import ScreeningConfig, Verdict


@dataclass(frozen=True)
class Option:
    name: str
    description: str


def _freeze(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _json_default(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (Decimal, Fraction)):
        return str(value)
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"unsupported decision state value: {type(value).__name__}")


@dataclass(frozen=True)
class DecisionRequest:
    question: str
    mint: str
    as_of: datetime
    state: Mapping[str, object]
    options: tuple[Option, ...]
    default: str
    request_hash: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", _freeze(self.state))
        object.__setattr__(self, "options", tuple(self.options))
        payload = json.dumps(
            [self.question, self.mint, self.as_of.isoformat(), self.state,
             [option.name for option in self.options]],
            sort_keys=True, separators=(",", ":"), allow_nan=False, default=_json_default,
        )
        object.__setattr__(self, "request_hash", hashlib.sha256(payload.encode("utf-8")).hexdigest())


@dataclass(frozen=True)
class Decision:
    choice: str
    probabilities: Mapping[str, float]
    backend: str
    model_version: str
    status: Literal["ok", "abstain", "error"]
    attempts: int
    latency_s: float
    input_tokens: int
    cost_usd: float
    detail: str | None


@dataclass(frozen=True)
class EntryContext:
    mint: str
    as_of: datetime
    order_id: str
    ticket: Decimal
    max_slippage_pct: Decimal
    held: bool
    pending: bool
    guard_allows: bool
    cash: Decimal
    reserved_cash: Decimal
    snapshot_valid: bool
    strategy_config: ScreeningConfig | None
    verdict: Verdict | None
    mint_authority_revoked: bool | None = None
    freeze_authority_revoked: bool | None = None
    liquidity_usd: Decimal | int | float | None = None  # Fresh observation, if available.


@dataclass(frozen=True)
class _ReplayEntryContext(EntryContext):
    """Compatibility for historical deterministic rules replays."""

    delayed: bool = False


class Backend(Protocol):
    def decide(self, request: DecisionRequest) -> Decision: ...
