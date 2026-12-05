"""Finalized largest token accounts from Helius JSON-RPC."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from solana_quant.collect import reject_json_constant
from solana_quant.collect.collector import CollectionConfig, read_lookup_entries
from solana_quant.collect.dexscreener import SCHEMA_VERSION
from solana_quant.data.events import Event

SOURCE = "helius_rpc"
HOST = "mainnet.helius-rpc.com"
URL = f"https://{HOST}/"
API_KEY_ENV = "SOLANA_RPC_API_KEY"


@dataclass(frozen=True)
class HeliusRpcConfig(CollectionConfig):
    _public_host = HOST
    allowed_hosts: tuple[str, ...] = (HOST,)
    max_requests_per_minute: int = 60

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.max_requests_per_minute > 600:
            raise ValueError("Helius RPC max_requests_per_minute must be at most 600")
        if not self.allowed_hosts:
            raise ValueError(f"Helius RPC allowed_hosts must include {HOST}")


@dataclass(frozen=True)
class HeliusRpcLookup:
    mint: str

    method = "POST"
    url = URL
    pool = None

    def __post_init__(self) -> None:
        if not isinstance(self.mint, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", self.mint):
            raise ValueError(f"invalid Helius RPC mint {self.mint!r}")

    @property
    def body(self) -> bytes:
        return json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getTokenLargestAccounts",
            "params": [self.mint, {"commitment": "finalized"}],
        }, separators=(",", ":")).encode("utf-8")


def read_helius_rpc_lookups(path: Path) -> list[HeliusRpcLookup]:
    return [HeliusRpcLookup(mint) for mint in read_lookup_entries(path)]


def largest_accounts_events(lookup: HeliusRpcLookup, body: bytes, received: datetime) -> list[Event]:
    response = json.loads(body, parse_constant=reject_json_constant)
    if not isinstance(response, dict) or "error" in response:
        raise ValueError("expected a successful JSON-RPC response")

    match response.get("result"):
        case {"context": {"slot": slot}, "value": list(entries)} if type(slot) is int and len(entries) <= 20:
            pass
        case _:
            raise ValueError("expected an integer slot and a list of up to 20 token accounts")

    accounts = []
    for entry in entries:
        match entry:
            case {"address": str(address), "amount": str(amount), "decimals": decimals} if (
                type(decimals) is int and re.fullmatch(r"[0-9]+", amount)
            ):
                accounts.append({"address": address, "amount": amount, "decimals": decimals})
            case _:
                raise ValueError("expected a token account address, digit-string amount, and integer decimals")

    return [Event(
        source=SOURCE, kind="largest_accounts", mint=lookup.mint, pool=lookup.pool,
        event_time=received, known_time=received, schema_version=SCHEMA_VERSION,
        payload={"slot": slot, "accounts": accounts},
    )]
