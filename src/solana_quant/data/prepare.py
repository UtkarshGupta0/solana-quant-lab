"""Convert recorded market, mint-authority and holder observations to offline replay snapshots."""

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, DecimalException, localcontext
from itertools import chain
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

from solana_quant.collect import WRAPPED_SOL_MINT

from .events import Event
from .fixtures import FixtureError, _decode_record, _replay_order
from .wallets import load_wallets

_DEX_PAIR = ("dexscreener", "pair_snapshot")
_RPC_MINT = ("solana_rpc", "mint_authority")
_BUNDLE = ("pump_bundle", "bundle")
_HOLDERS = ("helius_holders", "holder_snapshot")
_USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
_MAX_PRICE_AGE = timedelta(seconds=60)
_WALLET_SALE_WINDOW = timedelta(minutes=60)
_DECIMAL_PRICE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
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
PriceObservation = tuple[tuple[datetime, datetime, tuple[bool, int], str], Decimal, Decimal]
CurvePrices = dict[tuple[str, str], list[PriceObservation]]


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

    volume = payload.get("volume")
    for window, field in (("m5", "vol_5m"), ("h1", "vol_1h")):
        if isinstance(volume, dict) and window in volume:
            continue
        txns = _get(payload, ("txns", window))
        if isinstance(txns, dict):
            buys, sells = _number(txns.get("buys")), _number(txns.get("sells"))
            if buys is not None and sells is not None and buys + sells == 0:
                fields[field] = 0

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
        lp = payload.get("lp")
        if lp is not None and (lp_supply := int(lp["lp_supply"])) > 0:
            burned = lp_supply - int(lp["lp_mint_supply"])
            fields["lp_locked_or_burned_pct"] = float(
                Decimal(100 * min(lp_supply, max(0, burned))) / Decimal(lp_supply)
            )
    return fields


def _bundle_percentage(payload: dict, wallets: frozenset[str]) -> float | None:
    supply = int(payload["supply"])
    if not supply:
        return None
    accounts = payload["accounts"]
    known = sum(
        int(account["amount"]) for account in accounts
        if account["exclusion"] is None and account["owner"] in wallets
    )
    if not payload["complete_list"]:
        missing = wallets.difference(account["owner"] for account in accounts)
        if missing and not accounts:
            return None
        known += len(missing) * min((int(account["amount"]) for account in accounts), default=0)
    with localcontext() as context:
        context.prec = 50
        return float(Decimal(100 * known) / Decimal(supply))


@dataclass(frozen=True)
class _WalletObservation:
    event: Event
    amounts: dict[str, int]
    complete: bool

    @property
    def known_time(self) -> datetime:
        return self.event.known_time


def _wallet_observation(event: Event, holder: dict, listed: set[str]) -> _WalletObservation:
    amounts: Counter[str] = Counter()
    for account in holder["accounts"]:
        owner = account["owner"]
        if account["exclusion"] is None and owner in listed:
            amounts[owner] += int(account["amount"])
    return _WalletObservation(event, dict(amounts), holder["complete_list"])


def _wallet_sales(history: list[_WalletObservation], active: frozenset[str], time: datetime) -> int | None:
    start = bisect_left(history, -_WALLET_SALE_WINDOW, key=lambda row: row.known_time - time)
    stop = bisect_right(history, time, key=lambda row: row.known_time)
    peaks: dict[str, int] = {}
    sellers = set()
    for row in history[start:stop]:
        for address in active:
            amount = row.amounts.get(address)
            if amount is None:
                if address not in peaks:
                    continue
                if not row.complete:
                    return None
                amount = 0
            peak = peaks.get(address, 0)
            if amount < peak:
                sellers.add(address)
            peaks[address] = max(peak, amount)
    return len(sellers)


def _positive_price(value: object) -> Decimal | None:
    if type(value) in (int, float):
        value = str(value)
    if isinstance(value, str) and _DECIMAL_PRICE.fullmatch(value):
        try:
            price = Decimal(value)
            if price.is_finite() and price > 0:
                return price
        except DecimalException:
            pass
    return None


def _curve_liquidity(event: Event, curve: object, prices: CurvePrices) -> float | None:
    match curve:
        case {"address": str(address), "complete": False, "quote_mint": str(mint),
              "real_quote_reserves": str(reserves)} if re.fullmatch(r"[0-9]{1,20}", reserves):
            pass
        case _:
            return None
    if mint == _USDC_MINT:
        return float(Decimal(reserves) / Decimal(10**6))
    if mint != WRAPPED_SOL_MINT:
        return None
    observations = prices.get((event.mint, address), [])
    index = bisect_right(observations, event.known_time, key=lambda price: price[0][0])
    if not index:
        return None
    order, usd, native = observations[index - 1]
    if event.known_time - order[0] > _MAX_PRICE_AGE:
        return None
    try:
        with localcontext() as context:
            # Keep reserve scaling and the price conversion in Decimal.
            context.prec = 50
            liquidity = float(Decimal(reserves).scaleb(-9) * usd / native)
    except DecimalException:
        return None
    return liquidity if isfinite(liquidity) else None


def _read_events(path: Path) -> Iterator[tuple[Event, tuple[str, str], dict]]:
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
            yield event, group, payload


def _pool_rank(event: Event) -> tuple:
    liquidity = event.payload.get("liquidity_usd", float("-inf"))
    # Prefer named pools, then break exact pool ties independently of input order.
    return -liquidity, event.pool is None, event.pool or "", event.to_canonical_json()


def prepare_data(paths: Iterable[Path], out: Path, wallets: Path | None = None) -> tuple[Counts, Counts]:
    """Atomically replace out and count written outputs and skipped inputs by source and kind."""
    wallet_list = load_wallets(wallets) if wallets is not None else None
    listed = {row.address for row in wallet_list.intervals} if wallet_list else set()
    wallet_history: dict[str, list[_WalletObservation]] = defaultdict(list)
    selected: dict[tuple[str, datetime], Event] = {}
    enrichment_snapshots: list[tuple[Event, dict | None, _WalletObservation | None]] = []
    bundles: dict[str, list[tuple[datetime, frozenset[str]]]] = defaultdict(list)
    curve_prices: CurvePrices = defaultdict(list)
    skipped: Counts = Counter()
    for path in paths:
        for event, group, raw_payload in _read_events(path):
            if group in (_RPC_MINT, _HOLDERS):
                holder = raw_payload if group == _HOLDERS else None
                observation = None
                if holder is not None and listed:
                    observation = _wallet_observation(event, holder, listed)
                    wallet_history[event.mint].append(observation)
                enrichment_snapshots.append((event, holder, observation))
                continue
            if group == _BUNDLE:
                if raw_payload.get("complete") is True:
                    bundles[event.mint].append((event.known_time, frozenset(raw_payload["wallets"])))
                continue
            if group != _DEX_PAIR:
                skipped[group] += 1
                continue
            # Index matching prices before pool selection can discard them.
            if event.pool is not None and _get(raw_payload, ("quoteToken", "address")) == WRAPPED_SOL_MINT:
                usd = _positive_price(raw_payload.get("priceUsd"))
                native = _positive_price(raw_payload.get("priceNative"))
                if usd is not None and native is not None:
                    curve_prices[event.mint, event.pool].append((_replay_order(event), usd, native))
            key = event.mint, event.known_time
            previous = selected.get(key)
            if previous is None:
                selected[key] = event
            else:
                skipped[group] += 1
                if _pool_rank(event) < _pool_rank(previous):
                    selected[key] = event

    for observations in curve_prices.values():
        observations.sort()

    for observations in bundles.values():
        observations.sort(key=lambda observation: observation[0])

    for observations in wallet_history.values():
        # The replay order can tie for distinct holder payloads with the same identity.
        observations.sort(key=lambda row: (_replay_order(row.event), row.complete, sorted(row.amounts.items())))

    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=out.parent, delete=False) as stream:
            temporary = Path(stream.name)
            # Sorting alone preserves every availability time even when event identities repeat.
            snapshots = chain(((event, None, None) for event in selected.values()), enrichment_snapshots)
            dex_liquidity_mints = set()
            for event, holder, observation in sorted(snapshots, key=lambda snapshot: _replay_order(snapshot[0])):
                if event.source == _DEX_PAIR[0] and "liquidity_usd" in event.payload:
                    dex_liquidity_mints.add(event.mint)
                if holder is not None:
                    fields = dict(event.payload)
                    if event.mint not in dex_liquidity_mints:
                        liquidity = _curve_liquidity(event, holder.get("curve"), curve_prices)
                        if liquidity is not None:
                            fields["liquidity_usd"] = liquidity
                    history = bundles.get(event.mint, [])
                    index = bisect_right(history, event.known_time, key=lambda observation: observation[0])
                    if index:
                        percentage = _bundle_percentage(holder, history[index - 1][1])
                        if percentage is not None:
                            fields["insider_bundle_pct"] = percentage
                    if (
                        observation is not None and wallet_list is not None
                        and (active := wallet_list.active_at(event.known_time))
                    ):
                        fields["qualifying_wallets_holding"] = sum(
                            observation.amounts.get(address, 0) > 0 for address in active
                        )
                        sales = _wallet_sales(wallet_history[event.mint], active, event.known_time)
                        if sales is not None:
                            fields["listed_wallet_sells_60m"] = sales
                    event = replace(event, payload=fields)
                stream.write(event.to_canonical_json() + "\n")
        temporary.replace(out)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    written: Counts = Counter({("dexscreener", "snapshot"): len(selected)})
    written.update((event.source, event.kind) for event, _, _ in enrichment_snapshots)
    return written, skipped
