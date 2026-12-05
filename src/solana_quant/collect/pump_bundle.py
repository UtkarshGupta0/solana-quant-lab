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
from solana_quant.collect.pump_feed import _instruction_names, _request, _result
from solana_quant.data.events import Event

SOURCE = "pump_bundle"
_PAGE_SIZE = 1000
_ACCOUNT_BATCH_SIZE = 100


@dataclass(frozen=True)
class PumpBundleConfig(HeliusRpcConfig):
    max_requests: int = 2000
    max_pages: int = 30
    max_slot_transactions: int = 50

    def __post_init__(self) -> None:
        super().__post_init__()
        for name in ("max_pages", "max_slot_transactions"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class BundleLookup(HeliusRpcLookup):
    @property
    def body(self) -> bytes:
        return _request("getSignaturesForAddress", self.mint, limit=_PAGE_SIZE)


def _signature_rows(body: bytes) -> list[tuple[str, int, bool]]:
    result = _result(body)
    if not isinstance(result, list) or len(result) > _PAGE_SIZE:
        raise ValueError("expected up to 1000 signature rows")
    rows = []
    for row in result:
        match row:
            case {"signature": str(signature), "slot": slot, "err": error} if (
                signature and type(slot) is int and slot >= 0
            ):
                rows.append((signature, slot, error is None))
            case _:
                raise ValueError("expected signature, slot and err in each signature row")
    return rows


def _transaction_request(signature: str) -> bytes:
    return _request("getTransaction", signature, encoding="jsonParsed", maxSupportedTransactionVersion=1)


def _transaction(body: bytes, slot: int) -> dict:
    result = _result(body)
    match result:
        case {"slot": actual, "meta": {"err": None}} if type(actual) is int and actual == slot:
            return result
        case _:
            raise ValueError("expected a successful finalized transaction at the signature slot")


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
    for group in meta.get("innerInstructions") or []:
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
    entries = meta.get(field)
    if not isinstance(entries, list):
        raise TypeError("expected transaction token balances")
    balances: Counter[str] = Counter()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("mint"), str):
            raise TypeError("expected mint in transaction token balance")
        if entry["mint"] != mint:
            continue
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
        request = lookup.body
        rows = {}
        for pages_read in range(1, self.config.max_pages + 1):
            body, received = yield request
            page = _signature_rows(body)
            for signature, slot, success in page:
                if signature in rows:
                    raise ValueError("duplicate signature in mint history")
                rows[signature] = slot, success
            if len(page) < _PAGE_SIZE:
                break
            request = _request("getSignaturesForAddress", lookup.mint, limit=_PAGE_SIZE, before=page[-1][0])
        else:
            # A full final page leaves the oldest signature and creation slot unverified.
            return [self._event(lookup, received, pages_read)]

        scanned: dict[str, dict] = {}
        scanned_slot = None
        for signature, (slot, success) in reversed(rows.items()):
            if not success:
                continue
            body, received = yield _transaction_request(signature)
            if scanned_slot != slot:
                scanned.clear()
                scanned_slot = slot
            creation = scanned[signature] = _transaction(body, slot)
            curve = _creation_curve(creation, lookup.mint)
            if curve is not None:
                break
        else:
            return [self._event(lookup, received, pages_read)]

        same_slot = [(sig, ok) for sig, (row_slot, ok) in rows.items() if row_slot == slot]
        wallets: set[str] = set()
        complete = len(same_slot) <= self.config.max_slot_transactions
        if complete:
            for other, success in same_slot:
                if not success:
                    continue
                if other in scanned:
                    transaction = scanned[other]
                else:
                    body, received = yield _transaction_request(other)
                    transaction = _transaction(body, slot)
                meta = transaction["meta"]
                post = _balances(meta, "postTokenBalances", lookup.mint)
                pre = _balances(meta, "preTokenBalances", lookup.mint)
                wallets.update(post - pre)
            wallets.discard(curve)

            # A token transfer can fund a pool without invoking its AMM program.
            owners = sorted(wallets)
            for start in range(0, len(owners), _ACCOUNT_BATCH_SIZE):
                batch = owners[start:start + _ACCOUNT_BATCH_SIZE]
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
            lookup, received, pages_read, signature, slot, event_time, sorted(wallets), complete,
        )]

    @staticmethod
    def _event(
        lookup: BundleLookup, received: datetime, pages_read: int,
        signature: str | None = None, slot: int | None = None, event_time: datetime | None = None,
        wallets: list[str] | None = None, complete: bool = False,
    ) -> Event:
        return Event(
            source=SOURCE, kind="bundle", mint=lookup.mint, slot=slot,
            event_time=event_time or received, known_time=received, schema_version=SCHEMA_VERSION,
            payload={
                "creation_signature": signature, "slot": slot, "wallets": wallets or [],
                "complete": complete, "pages_read": pages_read,
            },
        )
