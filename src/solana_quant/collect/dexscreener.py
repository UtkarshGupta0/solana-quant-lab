"""DexScreener request paths and snapshot event decoding."""

import json
import re
from dataclasses import dataclass
from datetime import datetime

from solana_quant.data.events import Event

BASE_URL = "https://api.dexscreener.com"
SCHEMA_VERSION = 1
SOURCE = "dexscreener"


@dataclass(frozen=True)
class Lookup:
    address: str
    by_pair: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.address):
            raise ValueError(f"invalid DexScreener address {self.address!r}")

    @property
    def mint(self) -> str:
        return self.address

    @property
    def pool(self) -> str | None:
        return self.address if self.by_pair else None

    @property
    def path(self) -> str:
        endpoint = "latest/dex/pairs" if self.by_pair else "token-pairs/v1"
        return f"/{endpoint}/solana/{self.address}"

    @property
    def url(self) -> str:
        return BASE_URL + self.path


def _without_null_fields(value: object) -> object:
    if isinstance(value, dict):
        return {key: _without_null_fields(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_null_fields(item) for item in value]
    return value


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def snapshot_events(lookup: Lookup, body: bytes, received_time: datetime) -> list[Event]:
    data = json.loads(body, parse_constant=_reject_constant)
    pairs = data.get("pairs") if isinstance(data, dict) else data
    if pairs is None:
        return []
    if not isinstance(pairs, list):
        raise TypeError("expected a DexScreener pair list")
    events = []
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        base_token = pair.get("baseToken")
        mint = base_token.get("address") if isinstance(base_token, dict) else None
        if not isinstance(mint, str) or not mint.strip():
            if lookup.by_pair:
                continue
            mint = lookup.address
        pool = pair.get("pairAddress")
        if not isinstance(pool, str) or not pool.strip():
            pool = lookup.address if lookup.by_pair else None
        payload = {
            key: _without_null_fields(pair[key])
            for key in (
                "priceUsd", "priceNative", "volume", "txns", "pairCreatedAt", "fdv", "marketCap", "priceChange",
            )
            if pair.get(key) is not None
        }
        quote_token = pair.get("quoteToken")
        if isinstance(quote_token, dict) and quote_token.get("address") is not None:
            payload["quoteToken"] = {"address": _without_null_fields(quote_token["address"])}
        liquidity = pair.get("liquidity")
        if isinstance(liquidity, dict):
            retained = {
                key: _without_null_fields(liquidity[key])
                for key in ("usd", "base", "quote")
                if liquidity.get(key) is not None
            }
            if retained:
                payload["liquidity"] = retained
        events.append(Event(
            source=SOURCE, kind="pair_snapshot", mint=mint, pool=pool,
            event_time=received_time, known_time=received_time,
            payload=payload, schema_version=SCHEMA_VERSION,
        ))
    return events
