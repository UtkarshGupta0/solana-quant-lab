"""Discover finalized pump launches and migrations from two authority feeds."""

import hashlib
import json
from collections.abc import Generator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from solana_quant.collect import reject_json_constant
from solana_quant.collect.collector import SequenceRequest
from solana_quant.collect.dexscreener import SCHEMA_VERSION
from solana_quant.collect.helius_holders import PUMP_PROGRAM
from solana_quant.collect.helius_rpc import HeliusRpcConfig, HeliusRpcLookup
from solana_quant.data.events import Event

SOURCE = "pump_feed"

# Each layout contains mint, pool, user and quote_mint indices.
_LAYOUTS = {
    "launch": {"Create": (0, 2, 7, None), "CreateV2": (0, 2, 5, None)},
    "migration": {"Migrate": (2, 9, None, None), "MigrateV2": (2, 10, None, 3)},
}


@dataclass(frozen=True)
class PumpFeedConfig(HeliusRpcConfig):
    max_requests_per_minute: int = 120
    max_requests: int = 2000
    launch_sample_mod: int = 100
    migration_sample_mod: int = 1
    max_transactions_per_poll: int = 30

    def __post_init__(self) -> None:
        super().__post_init__()
        for name in ("launch_sample_mod", "migration_sample_mod", "max_transactions_per_poll"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")


def _request(method: str, address: str, **options: str | int) -> bytes:
    return json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method,
        "params": [address, {"commitment": "finalized", **options}],
    }, separators=(",", ":")).encode()


@dataclass(frozen=True)
class FeedLookup(HeliusRpcLookup):
    kind: str

    @property
    def body(self) -> bytes:
        return _request("getSignaturesForAddress", self.mint, limit=1000)


FEEDS = (
    FeedLookup("TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM", "launch"),
    FeedLookup("39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg", "migration"),
)


def _result(body: bytes) -> object:
    try:
        response = json.loads(body, parse_constant=reject_json_constant)
    except (ValueError, RecursionError):
        raise ValueError("expected valid JSON-RPC JSON") from None
    if not isinstance(response, dict) or "error" in response or "result" not in response:
        raise ValueError("expected a successful JSON-RPC response")
    return response["result"]


def _signature_rows(body: bytes) -> list[tuple[str, object]]:
    result = _result(body)
    if not isinstance(result, list) or len(result) > 1000:
        raise ValueError("expected a list of up to 1000 signature rows")
    rows = []
    for row in result:
        match row:
            case {"signature": str(signature), "err": error} if signature:
                rows.append((signature, error))
            case _:
                raise ValueError("expected a signature and err in each signature row")
    return rows


def _instruction_names(logs: list[str], *, include_inner: bool = False) -> list[str | None]:
    prefix = "Program log: Instruction: "
    stack: list[tuple[str, int | None]] = []
    names: list[str | None] = []
    for line in logs:
        if line.startswith(prefix) and stack:
            _, index = stack[-1]
            if index is not None and names[index] is None:
                names[index] = line.removeprefix(prefix)
        elif line.startswith("Program "):
            program, _, action = line.removeprefix("Program ").partition(" ")
            if action.startswith("invoke ["):
                if action == "invoke [1]":
                    stack.clear()
                elif not stack:
                    continue
                index = None
                if program == PUMP_PROGRAM and (include_inner or not stack):
                    index = len(names)
                    names.append(None)
                stack.append((program, index))
            elif stack and stack[-1][0] == program and (action == "success" or action.startswith("failed:")):
                stack.pop()
    return names


def _event(lookup: FeedLookup, signature: str, body: bytes, received: datetime) -> Event | None:
    result = _result(body)
    match result:
        case {"meta": {"err": error}} if error is not None:
            return None
        case {
            "slot": slot, "blockTime": block_time,
            "meta": {"err": None} as meta,
            "transaction": {"message": {"instructions": list(instructions)}},
        } if type(slot) is int and slot >= 0:
            pass
        case _:
            raise ValueError("expected a finalized transaction with metadata and instructions")
    logs = meta.get("logMessages")
    if logs is None:
        return None
    if not isinstance(logs, list) or any(not isinstance(line, str) for line in logs):
        raise ValueError("expected transaction log strings")
    if any(not isinstance(ix, dict) or not isinstance(ix.get("programId"), str) for ix in instructions):
        raise ValueError("expected top-level instructions with program IDs")
    pump = [ix for ix in instructions if ix["programId"] == PUMP_PROGRAM]
    names = _instruction_names(logs)
    layouts = _LAYOUTS[lookup.kind]
    if len(pump) != len(names):
        return None
    matches = [
        (name, ix) for name, ix in zip(names, pump, strict=True)
        if name is not None and name in layouts
    ]
    if len(matches) != 1:
        return None
    (name, instruction), = matches
    accounts = instruction.get("accounts")
    if not isinstance(accounts, list):
        return None
    fields = []
    for index in layouts[name]:
        if index is None:
            fields.append(None)
        elif index >= len(accounts) or not isinstance(accounts[index], str) or not accounts[index].strip():
            return None
        else:
            fields.append(accounts[index])
    mint, pool, user, quote_mint = fields
    if type(block_time) is not int:
        raise ValueError("expected an integer transaction blockTime")
    try:
        event_time = datetime.fromtimestamp(block_time, UTC)
    except (OverflowError, OSError, ValueError):
        raise ValueError("transaction blockTime is out of range") from None
    return Event(
        source=SOURCE, kind=lookup.kind, mint=mint, pool=pool, slot=slot,
        event_time=event_time, known_time=received, schema_version=SCHEMA_VERSION,
        payload={
            "signature": signature, "slot": slot, "block_time": block_time,
            "instruction": name, "user": user, "quote_mint": quote_mint,
        },
    )


class PumpFeed:
    def __init__(self, config: PumpFeedConfig, out: Path) -> None:
        self.config = config
        self.seen: set[str] = set()
        self.skipped = 0
        try:
            events = (out / "events.jsonl").open(encoding="utf-8")
        except FileNotFoundError:
            return
        with events:
            for line in events:
                if line.strip():
                    match json.loads(line):
                        case {"source": source, "payload": {"signature": str(signature)}} if source == SOURCE:
                            self.seen.add(signature)

    def skipped_count(self) -> int:
        return self.skipped

    def poll(self, lookup: FeedLookup) -> Generator[SequenceRequest, tuple[bytes, datetime], list[Event]]:
        body, _ = yield lookup.body
        modulus = self.config.launch_sample_mod if lookup.kind == "launch" else self.config.migration_sample_mod
        selected: dict[str, None] = {}
        for signature, error in reversed(_signature_rows(body)):
            if error is None and signature not in self.seen:
                digest = hashlib.sha256(signature.encode()).digest()
                if int.from_bytes(digest[:8], "big") % modulus == 0:
                    selected[signature] = None
                    if len(selected) == self.config.max_transactions_per_poll:
                        break

        observations = []
        for signature in selected:
            request = _request("getTransaction", signature, encoding="jsonParsed", maxSupportedTransactionVersion=1)
            body, received = yield request, observations
            event = _event(lookup, signature, body, received)
            self.seen.add(signature)
            self.skipped += int(event is None)
            observations = [] if event is None else [event]
        return observations
