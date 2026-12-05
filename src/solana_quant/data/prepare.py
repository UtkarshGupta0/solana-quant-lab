"""Convert recorded market, mint-authority and holder observations to offline replay snapshots."""

from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from decimal import Decimal, localcontext
from itertools import chain
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

from .events import Event
from .fixtures import FixtureError, _decode_record, _replay_order

_DEX_PAIR = ("dexscreener", "pair_snapshot")
_RPC_MINT = ("solana_rpc", "mint_authority")
_HOLDERS = ("helius_holders", "holder_snapshot")
_AUTHORITY_FLAGS = ("mint_authority_revoked", "freeze_authority_revoked")
_FIELDS = {
    "liquidity_usd": ("liquidity", "usd"),
    "vol_5m": ("volume", "m5"),
    "vol_1h": ("volume", "h1"),
    "buys_5m": ("txns", "m5", "buys"),
    "sells_5m": ("txns", "m5", "sells"),
    "price_change_1h_pct": ("priceChange", "h1"),
    "reserve_token": ("liquidity", "base"),
}
Counts = Counter[tuple[str, str]]


def _number(value: object, *, allow_string: bool = False) -> int | float | None:
    try:
        if allow_string and isinstance(value, str):
            value = float(value)
        if type(value) in (int, float) and isfinite(value):
            return value
    except (ValueError, OverflowError):
        pass
    return None


def _get(payload: dict, path: tuple[str, ...]) -> object:
    value = payload
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _snapshot_payload(payload: dict, event_time: datetime) -> dict[str, int | float]:
    fields = {}
    for field, path in _FIELDS.items():
        if (value := _number(_get(payload, path))) is not None:
            fields[field] = value

    price = _number(payload.get("priceUsd"), allow_string=True)
    if price is not None:
        fields["price_usd"] = price
    created_at = _number(payload.get("pairCreatedAt"))
    if created_at is not None:
        age = (event_time.timestamp() * 1000 - created_at) / 60_000
        if isfinite(age) and age >= 0:
            fields["token_age_min"] = age
    usd, base = fields.get("liquidity_usd"), fields.get("reserve_token")
    if usd is not None and base is not None and price is not None:
        quote = _number(usd - float(base) * price)
        if quote is not None and quote > 0:
            fields["reserve_quote"] = quote
    return fields


def _holder_fields(payload: dict) -> dict[str, float | None]:
    supply = int(payload["supply"])
    amounts = sorted(
        (int(account["amount"]) for account in payload["accounts"] if account["exclusion"] is None),
        reverse=True,
    )
    # Clear unavailable observations so replay abstains at this availability time.
    fields: dict[str, float | None] = {"top10_pct": None}
    with localcontext() as context:
        # Preserve precision for u64 balances until the final JSON-number conversion.
        context.prec = 50
        if supply and (len(amounts) >= 10 or payload["complete_list"]):
            fields["top10_pct"] = float(Decimal(100 * sum(amounts[:10])) / Decimal(supply))
        if "creator" in payload and "creator_amount" in payload:
            fields["creator_pct"] = None
            if payload["creator"] is not None and supply:
                fields["creator_pct"] = float(Decimal(100 * int(payload["creator_amount"])) / Decimal(supply))
    return fields


def _read_events(path: Path) -> Iterator[tuple[Event, tuple[str, str]]]:
    with path.open("rb") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            try:
                line = raw_line.decode("utf-8")
                if not line.strip():
                    continue
                record = _decode_record(line)
                payload = record["payload"]
                if not isinstance(payload, dict):
                    raise TypeError("payload must be an object")
                group = record["source"], record["kind"]
                if group == _DEX_PAIR:
                    record["kind"] = "snapshot"
                    record["payload"] = _snapshot_payload(payload, record["event_time"])
                elif group == _RPC_MINT:
                    record["kind"] = "snapshot"
                    record["payload"] = {field: payload[field] for field in _AUTHORITY_FLAGS if field in payload}
                elif group == _HOLDERS:
                    record["kind"] = "snapshot"
                    record["payload"] = _holder_fields(payload)
                else:
                    # Validate the envelope without carrying excluded payloads into replay.
                    record["payload"] = {}
                event = Event(**record)
            except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as error:
                raise FixtureError(f"{path}, line {line_number}: {error}") from error
            yield event, group


def _pool_rank(event: Event) -> tuple:
    liquidity = event.payload.get("liquidity_usd", float("-inf"))
    # Prefer named pools, then break exact pool ties independently of input order.
    return -liquidity, event.pool is None, event.pool or "", event.to_canonical_json()


def prepare_data(paths: Iterable[Path], out: Path) -> tuple[Counts, Counts]:
    """Atomically replace out and count written outputs and skipped inputs by source and kind."""
    selected: dict[tuple[str, datetime], Event] = {}
    enrichment_snapshots: list[Event] = []
    skipped: Counts = Counter()
    for path in paths:
        for event, group in _read_events(path):
            if group in (_RPC_MINT, _HOLDERS):
                enrichment_snapshots.append(event)
                continue
            if group != _DEX_PAIR:
                skipped[group] += 1
                continue
            key = event.mint, event.known_time
            previous = selected.get(key)
            if previous is None:
                selected[key] = event
            else:
                skipped[group] += 1
                if _pool_rank(event) < _pool_rank(previous):
                    selected[key] = event

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=out.parent, delete=False) as stream:
            temporary = Path(stream.name)
            # Sorting alone preserves every availability time even when event identities repeat.
            for event in sorted(chain(selected.values(), enrichment_snapshots), key=_replay_order):
                stream.write(event.to_canonical_json() + "\n")
        temporary.replace(out)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    written: Counts = Counter({("dexscreener", "snapshot"): len(selected)})
    written.update((event.source, event.kind) for event in enrichment_snapshots)
    return written, skipped
