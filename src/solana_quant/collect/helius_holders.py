"""Collect finalized holder snapshots with verified pump program exclusions."""

import base64
import json
import re
import struct
from collections.abc import Generator
from datetime import datetime
from pathlib import Path

from solana_quant.collect import WRAPPED_SOL_MINT, reject_json_constant
from solana_quant.collect.dexscreener import SCHEMA_VERSION
from solana_quant.collect.helius_rpc import HeliusRpcLookup, largest_accounts_events
from solana_quant.data.events import Event

SOURCE = "helius_holders"
TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
}
PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP_PROGRAM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
BONDING_CURVE = bytes([23, 183, 248, 55, 96, 216, 172, 96])
POOL = bytes([241, 154, 109, 4, 17, 177, 109, 188])
_CREATOR_OFFSETS = {"pump_bonding_curve": 49, "pumpswap_pool": 211}
_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")


def rotate_lookups(lookups: list[HeliusRpcLookup], out: Path) -> list[HeliusRpcLookup]:
    """Prioritize mints with the oldest or no successful holder snapshot."""
    try:
        stream = (out / "events.jsonl").open("rb")
    except FileNotFoundError:
        return lookups

    tracked = {lookup.mint for lookup in lookups}
    latest: dict[str, datetime] = {}
    with stream:
        for line in stream:
            try:
                row = json.loads(line, parse_constant=reject_json_constant)
                match row:
                    case {"source": source, "kind": "holder_snapshot", "mint": str(mint),
                          "known_time": str(known_time)} if source == SOURCE and mint in tracked:
                        snapshot = datetime.fromisoformat(known_time)
                    case _:
                        continue
            except (ValueError, RecursionError):
                continue
            if snapshot.tzinfo is not None and (mint not in latest or snapshot > latest[mint]):
                latest[mint] = snapshot

    return sorted(lookups, key=lambda lookup: (lookup.mint in latest, latest.get(lookup.mint)))


def _base58(data: bytes) -> str:
    zeros = len(data) - len(data.lstrip(b"\0"))
    number = int.from_bytes(data, "big")
    digits = []
    while number:
        number, remainder = divmod(number, 58)
        digits.append(_BASE58[remainder])
    return "1" * zeros + "".join(reversed(digits))


def _request(method: str, params: list, encoding: str) -> bytes:
    return json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method,
        "params": [*params, {"encoding": encoding, "commitment": "finalized"}],
    }).encode()


def _value(body: bytes) -> object:
    response = json.loads(body, parse_constant=reject_json_constant)
    match response:
        case {"result": {"context": {"slot": slot}, "value": value}} if (
            "error" not in response and type(slot) is int and slot >= 0
        ):
            return value
        case _:
            raise ValueError("expected a successful JSON-RPC account response with a finalized context slot")


def _multiple(body: bytes, addresses: list[str]) -> list:
    value = _value(body)
    if not isinstance(value, list) or len(value) != len(addresses):
        raise ValueError("account response length does not match request")
    return value


def _token_owner(account: object, mint: str) -> str:
    match account:
        case {"owner": str(program), "data": {"parsed": {"type": "account", "info": {
            "mint": parsed_mint, "owner": str(owner),
        }}}} if program in TOKEN_PROGRAMS and parsed_mint == mint and _ADDRESS.fullmatch(owner):
            return owner
        case _:
            raise ValueError("expected a parsed SPL token account for the requested mint")


def _owner_account(account: object) -> tuple[str | None, bytes]:
    match account:
        case None:
            return None, b""
        case {"owner": str(program), "data": [str(encoded), "base64"]} if _ADDRESS.fullmatch(program):
            return program, base64.b64decode(encoded, validate=True)
        case _:
            raise ValueError("expected a base64 owner account or null")


def _creator_balance(body: bytes, mint: str, creator: str) -> str:
    match _value(body):
        case list(accounts):
            pass
        case _:
            raise ValueError("expected a list of creator token accounts")
    total = 0
    for entry in accounts:
        match entry:
            case {"account": {"data": {"parsed": {"info": {
                "tokenAmount": {"amount": str(raw)},
            }}}} as account} if _token_owner(account, mint) == creator and re.fullmatch(r"[0-9]+", raw):
                total += int(raw)
            case _:
                raise ValueError("expected a parsed token account owned by the creator with a digit-string amount")
    return str(total)


def _exclusion(program: str | None, data: bytes, mint: str, address: str) -> str | None:
    if program == PUMP_PROGRAM and data.startswith(BONDING_CURVE):
        return "pump_bonding_curve"
    if (
        program == PUMPSWAP_PROGRAM and data.startswith(POOL) and len(data) >= 171
        and _base58(data[43:75]) == mint and _base58(data[139:171]) == address
    ):
        return "pumpswap_pool"
    return None


def _curve_fields(address: str, data: bytes) -> dict | None:
    if len(data) < 49:
        return None
    virtual_token, virtual_quote, real_token, real_quote = struct.unpack_from("<4Q", data, 8)
    quote_key = data[83:115]
    return {
        "address": address,
        "virtual_token_reserves": str(virtual_token),
        "virtual_quote_reserves": str(virtual_quote),
        "real_token_reserves": str(real_token),
        "real_quote_reserves": str(real_quote),
        "complete": bool(data[48]),
        "quote_mint": _base58(quote_key) if len(quote_key) == 32 and any(quote_key) else WRAPPED_SOL_MINT,
    }


def holder_snapshot(
    lookup: HeliusRpcLookup,
) -> Generator[bytes, tuple[bytes, datetime], list[Event]]:
    body, received = yield lookup.body
    largest, = largest_accounts_events(lookup, body, received)
    entries = largest.payload["accounts"]
    if largest.payload["slot"] < 0 or any(not 0 <= entry["decimals"] <= 255 for entry in entries):
        raise ValueError("expected a non-negative slot and unsigned byte token decimals")
    addresses = [entry["address"] for entry in entries]
    if any(not _ADDRESS.fullmatch(address) for address in addresses) or len(set(addresses)) != len(addresses):
        raise ValueError("expected distinct token account addresses")

    body, _ = yield _request("getMultipleAccounts", [addresses], "jsonParsed")
    owners = [_token_owner(account, lookup.mint) for account in _multiple(body, addresses)]
    unique_owners = list(dict.fromkeys(owners))

    body, _ = yield _request("getMultipleAccounts", [unique_owners], "base64")
    owner_accounts = {
        owner: _owner_account(account)
        for owner, account in zip(unique_owners, _multiple(body, unique_owners), strict=True)
    }

    body, received = yield _request("getAccountInfo", [lookup.mint], "jsonParsed")
    match _value(body):
        case {"data": {"parsed": {"type": "mint", "info": {"supply": str(supply), "decimals": decimals}}}} if (
            re.fullmatch(r"[0-9]+", supply) and type(decimals) is int and 0 <= decimals <= 255
        ):
            pass
        case _:
            raise ValueError("expected a parsed mint with a digit-string supply and unsigned byte decimals")

    accounts = []
    creators = set()
    curve_owners = []
    pool_owners = []
    for entry, owner in zip(entries, owners, strict=True):
        address = entry["address"]
        program, data = owner_accounts[owner]
        exclusion = _exclusion(program, data, lookup.mint, address)
        if exclusion == "pump_bonding_curve":
            curve_owners.append(owner)
        if exclusion == "pumpswap_pool":
            pool_owners.append(owner)
        if exclusion is not None:
            offset = _CREATOR_OFFSETS[exclusion]
            if len(data) >= offset + 32:
                creators.add(data[offset:offset + 32])
        accounts.append({
            "address": address, "owner": owner, "owner_program": program, "amount": entry["amount"],
            "exclusion": exclusion,
        })

    curve = None
    if len(curve_owners) == 1:
        owner, = curve_owners
        curve = _curve_fields(owner, owner_accounts[owner][1])

    creator = creator_amount = None
    if len(creators) == 1 and bytes(32) not in creators:
        creator = _base58(creators.pop())
        body, received = yield _request("getTokenAccountsByOwner", [creator, {"mint": lookup.mint}], "jsonParsed")
        creator_amount = _creator_balance(body, lookup.mint, creator)

    lp = None
    if len(pool_owners) == 1:
        pool, = pool_owners
        data = owner_accounts[pool][1]
        if len(data) >= 211:
            lp_mint = _base58(data[107:139])
            body, received = yield json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "getTokenSupply",
                "params": [lp_mint, {"commitment": "finalized"}],
            }).encode()
            match _value(body):
                case {"amount": str(amount)} if re.fullmatch(r"[0-9]+", amount):
                    lp = {
                        "pool": pool, "lp_mint": lp_mint, "lp_mint_supply": amount,
                        "lp_supply": str(struct.unpack_from("<Q", data, 203)[0]),
                    }
                case _:
                    raise ValueError("expected a digit-string LP mint supply")

    return [Event(
        source=SOURCE, kind="holder_snapshot", mint=lookup.mint, pool=lookup.pool,
        event_time=received, known_time=received, schema_version=SCHEMA_VERSION,
        payload={
            "supply": supply, "decimals": decimals, "complete_list": len(accounts) < 20, "accounts": accounts,
            "creator": creator, "creator_amount": creator_amount, "curve": curve, "lp": lp,
        },
    )]
