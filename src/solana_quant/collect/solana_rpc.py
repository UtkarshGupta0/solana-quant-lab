"""Finalized SPL mint authorities from the public Solana JSON-RPC endpoint."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from solana_quant.collect import reject_json_constant
from solana_quant.collect.collector import CollectionConfig, read_lookup_entries
from solana_quant.collect.dexscreener import SCHEMA_VERSION
from solana_quant.data.events import Event

SOURCE = "solana_rpc"
HOST = "api.mainnet.solana.com"


@dataclass(frozen=True)
class SolanaRpcConfig(CollectionConfig):
    _public_host = HOST
    allowed_hosts: tuple[str, ...] = (HOST,)
    max_requests_per_minute: int = 60

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.max_requests_per_minute > 240:
            raise ValueError("Solana RPC max_requests_per_minute must be at most 240")
        if HOST not in {host.lower() for host in self.allowed_hosts}:
            raise ValueError(f"Solana RPC allowed_hosts must include {HOST}")


@dataclass(frozen=True)
class SolanaRpcLookup:
    mint: str

    method = "POST"
    url = f"https://{HOST}"
    pool = None

    def __post_init__(self) -> None:
        if not isinstance(self.mint, str) or not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", self.mint):
            raise ValueError(f"invalid Solana RPC mint {self.mint!r}")

    @property
    def body(self) -> bytes:
        return json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getAccountInfo",
            "params": [self.mint, {"encoding": "jsonParsed", "commitment": "finalized"}],
        }, separators=(",", ":")).encode("utf-8")


def read_solana_rpc_lookups(path: Path) -> list[SolanaRpcLookup]:
    return [SolanaRpcLookup(mint) for mint in read_lookup_entries(path)]


def mint_authority_events(lookup: SolanaRpcLookup, body: bytes, received: datetime) -> list[Event]:
    response = json.loads(body, parse_constant=reject_json_constant)
    if not isinstance(response, dict) or "error" in response:
        raise ValueError("expected a successful JSON-RPC response")
    match response.get("result"):
        case {"value": {"data": data}}:
            pass
        case _:
            raise ValueError("expected a Solana account with data")
    if not isinstance(data, dict) or data.get("program") not in ("spl-token", "spl-token-2022"):
        raise ValueError("expected parsed SPL Token account data")
    parsed = data.get("parsed")
    if not isinstance(parsed, dict) or parsed.get("type") != "mint":
        raise ValueError("expected a parsed mint account")
    info = parsed.get("info")
    if not isinstance(info, dict):
        raise TypeError("expected mint info")
    decimals, supply = info.get("decimals"), info.get("supply")
    if type(decimals) is not int or not 0 <= decimals <= 255:
        raise ValueError("mint decimals must be an unsigned byte")
    if not isinstance(supply, str) or not re.fullmatch(r"[0-9]+", supply):
        raise ValueError("mint supply must be an unsigned integer string")
    payload: dict[str, object] = {"decimals": decimals, "supply": supply}
    for key, field in (
        ("mintAuthority", "mint_authority_revoked"),
        ("freezeAuthority", "freeze_authority_revoked"),
    ):
        if key in info:
            payload[field] = info[key] is None
    return [Event(
        source=SOURCE, kind="mint_authority", mint=lookup.mint, pool=lookup.pool,
        event_time=received, known_time=received, schema_version=SCHEMA_VERSION, payload=payload,
    )]
