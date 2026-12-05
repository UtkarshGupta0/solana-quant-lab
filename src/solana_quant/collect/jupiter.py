"""Keyless Jupiter order quotes for internal research."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from solana_quant.collect.collector import CollectionConfig
from solana_quant.data.events import Event

SOURCE = "jupiter"
HOST = "api.jup.ag"
ORDER_URL = f"https://{HOST}/swap/v2/order"
_MINT = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_BASE_UNITS = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class JupiterConfig(CollectionConfig):
    _public_host = HOST
    allowed_hosts: tuple[str, ...] = (HOST,)
    max_requests_per_minute: int = 30

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.max_requests_per_minute > 30:
            raise ValueError("Jupiter max_requests_per_minute must be at most 30")
        if HOST not in {host.lower() for host in self.allowed_hosts}:
            raise ValueError(f"Jupiter allowed_hosts must include {HOST}")


@dataclass(frozen=True)
class JupiterLookup:
    input_mint: str
    output_mint: str
    amount: int

    def __post_init__(self) -> None:
        for mint in (self.input_mint, self.output_mint):
            if not isinstance(mint, str) or not _MINT.fullmatch(mint):
                raise ValueError(f"invalid Jupiter mint {mint!r}")
        if type(self.amount) is not int or self.amount <= 0:
            raise ValueError("Jupiter amount must be a positive integer in base units")

    @property
    def mint(self) -> str:
        return self.output_mint

    @property
    def pool(self) -> None:
        return None

    @property
    def url(self) -> str:
        from solana_quant.collect.http_transport import encode_query

        query = encode_query({
            "inputMint": self.input_mint, "outputMint": self.output_mint, "amount": self.amount,
        })
        return f"{ORDER_URL}?{query}"


def read_jupiter_lookups(path: Path) -> list[JupiterLookup]:
    """Read unique input mint, output mint, and base-unit amount triples in file order."""
    lookups = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        try:
            if len(fields) != 3:
                raise ValueError("expected INPUT_MINT OUTPUT_MINT AMOUNT")
            input_mint, output_mint, amount = fields
            if not _BASE_UNITS.fullmatch(amount):
                raise ValueError("Jupiter amount must be a positive integer in base units")
            lookups.append(JupiterLookup(input_mint, output_mint, int(amount)))
        except ValueError as error:
            raise ValueError(f"{path}:{line_number}: {error}") from error
    return list(dict.fromkeys(lookups))


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def quote_events(lookup: JupiterLookup, body: bytes, received: datetime) -> list[Event]:
    data = json.loads(body, parse_constant=_reject_constant)
    if not isinstance(data, dict):
        raise TypeError("expected a Jupiter order object")
    if "errorCode" in data or "errorMessage" in data:
        raise ValueError("Jupiter order contains an errorCode or errorMessage")
    payload: dict[str, object] = {"input_mint": lookup.input_mint, "output_mint": lookup.output_mint, "internal_only": True}
    for field, key in (("inAmount", "in_amount"), ("outAmount", "out_amount")):
        value = data.get(field)
        if not isinstance(value, str) or not _BASE_UNITS.fullmatch(value):
            raise ValueError(f"Jupiter {field} must be an integer string")
        payload[key] = value
    payload["fee_bps"] = data.get("feeBps")
    if "router" in data:
        payload["router"] = data["router"]
    return [Event(
        source=SOURCE, kind="quote", mint=lookup.mint, pool=lookup.pool,
        event_time=received, known_time=received, schema_version=1, payload=payload,
    )]
