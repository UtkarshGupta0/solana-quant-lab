"""Collect wallet balance gains in a Pump mint's finalized creation slot."""

import json
import re
from collections import Counter
from collections.abc import Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from solana_quant.collect.dexscreener import SCHEMA_VERSION
from solana_quant.collect.helius_holders import (
    POOL,
    PUMP_PROGRAM,
    PUMPSWAP_PROGRAM,
    _multiple,
    _owner_account,
)
from solana_quant.collect.helius_holders import _request as account_request
from solana_quant.collect.helius_rpc import HeliusRpcConfig, HeliusRpcLookup, read_helius_rpc_lookups
from solana_quant.collect.pump_feed import _instruction_names, _result
from solana_quant.data.events import Event

SOURCE = "pump_bundle"
_ACCOUNT_BATCH_SIZE = 100


@dataclass(frozen=True)
class PumpBundleConfig(HeliusRpcConfig):
    max_requests: int = 2000
    max_slot_transactions: int = 50

    def __post_init__(self) -> None:
        super().__post_init__()
        if type(self.max_slot_transactions) is not int or self.max_slot_transactions < 1:
            raise ValueError("max_slot_transactions must be a positive integer")


def _request(mint: str, **options: object) -> bytes:
    return json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "getTransactionsForAddress",
        "params": [mint, {"commitment": "finalized", **options}],
    }, separators=(",", ":")).encode()


@dataclass(frozen=True)
class BundleLookup(HeliusRpcLookup):
    @property
    def body(self) -> bytes:
        return _request(self.mint, transactionDetails="signatures", sortOrder="asc", limit=1)


def _page(body: bytes) -> tuple[list, str | None]:
    match _result(body):
        case {"data": list(rows)} as result:
            token = result.get("paginationToken")
            if token is None or isinstance(token, str):
                return rows, token
            raise ValueError("expected string or null paginationToken")
        case _:
            raise ValueError("expected getTransactionsForAddress result with a data list")


def _oldest_successful_slot(body: bytes) -> int | None:
    rows, _ = _page(body)
    match rows:
        case []:
            return None
        case [{"signature": str(signature), "slot": slot, "err": error}] if (
            signature and type(slot) is int and slot >= 0
            and (error is None or isinstance(error, (dict, str)))
        ):
            return slot if error is None else None
        case _:
            raise ValueError("expected up to one row with signature, slot and err")


def _slot_transactions(body: bytes, slot: int) -> tuple[list[tuple[str, dict]], int, str | None]:
    rows, token = _page(body)
    successful = []
    seen = set()
    for row in rows:
        match row:
            case {
                "slot": actual,
                "transaction": {
                    "signatures": [str(signature), *others],
                    "message": {"instructions": list()},
                },
                "meta": {"err": error},
            } if (
                type(actual) is int and actual == slot and signature
                and all(isinstance(other, str) and other for other in others)
                and (error is None or isinstance(error, (dict, str)))
            ):
                if signature in seen:
                    raise ValueError("duplicate signature in creation slot")
                seen.add(signature)
                if error is None:
                    successful.append((signature, row))
            case _:
                raise ValueError("expected a transaction with signatures and meta.err at the creation slot")
    return successful, len(rows), token


def _creation_curve(transaction: dict, mint: str) -> str | None:
    match transaction:
        case {
            "transaction": {"message": {"instructions": list(instructions)}},
            "meta": {"logMessages": list(logs)} as meta,
        } if all(isinstance(line, str) for line in logs):
            pass
        case _:
            raise ValueError("expected transaction instructions and log messages")
    inner = {}
    groups = meta.get("innerInstructions")
    if groups is not None and not isinstance(groups, list):
        raise ValueError("expected a list of inner transaction instructions")
    for group in groups or []:
        match group:
            case {"index": index, "instructions": list(nested)} if (
                type(index) is int and 0 <= index < len(instructions) and index not in inner
            ):
                inner[index] = nested
            case _:
                raise ValueError("expected indexed inner transaction instructions")
    pump = [
        ix for index, instruction in enumerate(instructions)
        for ix in (instruction, *inner.get(index, ()))
        if isinstance(ix, dict) and ix.get("programId") == PUMP_PROGRAM
    ]
    names = _instruction_names(logs, include_inner=True)
    if len(names) != len(pump):
        return None
    for name, ix in zip(names, pump, strict=True):
        if name in ("Create", "CreateV2"):
            match ix:
                case {"accounts": [created, _, str(curve), *_]} if created == mint and curve:
                    return curve
    return None


def _balances(meta: dict, field: str, mint: str) -> Counter[str]:
    match meta.get(field):
        case list(entries):
            pass
        case _:
            raise ValueError("expected transaction token balances")
    balances: Counter[str] = Counter()
    for entry in entries:
        match entry:
            case {"mint": str(balance_mint)}:
                if balance_mint != mint:
                    continue
            case _:
                raise ValueError("expected mint in transaction token balance")
        match entry:
            case {"owner": str(owner), "uiTokenAmount": {"amount": str(amount)}} if (
                owner and re.fullmatch(r"[0-9]+", amount)
            ):
                balances[owner] += int(amount)
            case _:
                raise ValueError("expected token balance owner and digit-string amount")
    return balances


class PumpBundle:
    def __init__(self, config: PumpBundleConfig, out: Path) -> None:
        self.config = config
        self.seen: set[str] = set()
        try:
            events = (out / "events.jsonl").open(encoding="utf-8")
        except FileNotFoundError:
            return
        with events:
            for line in events:
                if line.strip():
                    match json.loads(line):
                        case {"source": source, "kind": "bundle", "mint": str(mint)} if source == SOURCE:
                            self.seen.add(mint)

    def lookups(self, tokens: Path) -> list[BundleLookup]:
        return [
            BundleLookup(lookup.mint) for lookup in read_helius_rpc_lookups(tokens)
            if lookup.mint not in self.seen
        ]

    def poll(self, lookup: BundleLookup) -> Generator[bytes, tuple[bytes, datetime], list[Event]]:
        body, received = yield lookup.body
        slot = _oldest_successful_slot(body)
        if slot is None:
            return [self._event(lookup, received, 1)]

        body, received = yield _request(
            lookup.mint, transactionDetails="full", sortOrder="asc", encoding="jsonParsed",
            maxSupportedTransactionVersion=1, filters={"slot": {"gte": slot, "lte": slot}},
            limit=self.config.max_slot_transactions + 1,
        )
        requests = 2
        # Helius returns a cursor even on a short final page; overflow shows as more than the cap.
        transactions, slot_count, _ = _slot_transactions(body, slot)
        for signature, creation in transactions:
            curve = _creation_curve(creation, lookup.mint)
            if curve is not None:
                break
        else:
            return [self._event(lookup, received, requests)]

        wallets: set[str] = set()
        complete = slot_count <= self.config.max_slot_transactions
        if complete:
            for _, transaction in transactions:
                meta = transaction["meta"]
                post = _balances(meta, "postTokenBalances", lookup.mint)
                pre = _balances(meta, "preTokenBalances", lookup.mint)
                wallets.update(post - pre)
            wallets.discard(curve)

            # A token transfer can fund a pool without invoking its AMM program.
            owners = sorted(wallets)
            for start in range(0, len(owners), _ACCOUNT_BATCH_SIZE):
                batch = owners[start:start + _ACCOUNT_BATCH_SIZE]
                requests += 1
                body, received = yield account_request("getMultipleAccounts", [batch], "base64")
                for owner, account in zip(batch, _multiple(body, batch), strict=True):
                    program, data = _owner_account(account)
                    if program == PUMPSWAP_PROGRAM and data.startswith(POOL):
                        wallets.remove(owner)

        block_time = creation.get("blockTime")
        if type(block_time) is not int:
            raise ValueError("expected integer creation blockTime")
        try:
            event_time = datetime.fromtimestamp(block_time, UTC)
        except (ValueError, OverflowError, OSError):
            raise ValueError("creation blockTime is out of range") from None
        return [self._event(
            lookup, received, requests, signature, slot, event_time, sorted(wallets), complete,
        )]

    @staticmethod
    def _event(
        lookup: BundleLookup, received: datetime, requests: int,
        signature: str | None = None, slot: int | None = None, event_time: datetime | None = None,
        wallets: list[str] | None = None, complete: bool = False,
    ) -> Event:
        return Event(
            source=SOURCE, kind="bundle", mint=lookup.mint, slot=slot,
            event_time=event_time or received, known_time=received, schema_version=SCHEMA_VERSION,
            payload={
                "creation_signature": signature, "slot": slot, "wallets": wallets or [],
                "complete": complete, "requests": requests,
            },
        )
