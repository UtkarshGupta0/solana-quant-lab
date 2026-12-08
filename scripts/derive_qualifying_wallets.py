"""Derive the research qualifying-wallet list (rule v1, docs/experiments/2026-12-09-qualifying-wallets-rule.md).

Usage: python scripts/derive_qualifying_wallets.py RUN_DIR [RUN_DIR ...] > wallets.toml
Reads RUN_DIR/holders/events.jsonl and RUN_DIR/dex/events.jsonl; prints [[wallets]] TOML tables and a summary on
stderr. The rule's thresholds are fixed here; do not tune them against the output.
"""

import json
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

WSOL = "So11111111111111111111111111111111111111112"
SYSTEM_PROGRAM = "11111111111111111111111111111111"
HORIZON = timedelta(hours=6)
WIN_MULTIPLE = 1.5
MIN_WINS = 2
MIN_WIN_RATE = 0.5
SOURCE = "research:pilot-derived-v1"


def _lines(path: Path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def derive(run_dirs: list[Path]) -> tuple[list[dict], dict]:
    first: dict[str, dict] = {}
    for run in run_dirs:
        for row in _lines(run / "holders/events.jsonl"):
            if row.get("kind") != "holder_snapshot":
                continue
            current = first.get(row["mint"])
            if current is None or row["known_time"] < current["known_time"]:
                first[row["mint"]] = row
    prices: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for run in run_dirs:
        for row in _lines(run / "dex/events.jsonl"):
            payload = row.get("payload") or {}
            if row.get("kind") != "pair_snapshot" or row["mint"] not in first:
                continue
            if (payload.get("quoteToken") or {}).get("address") != WSOL:
                continue
            try:
                price = float(payload["priceNative"])
            except (KeyError, TypeError, ValueError):
                continue
            if price > 0:
                prices[row["mint"]][row.get("pool")].append((datetime.fromisoformat(row["known_time"]), price))

    stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # wins, resolvable
    counts = {"mints": len(first), "priced": 0, "resolvable": 0, "wins": 0}
    for mint, snapshot in first.items():
        pools = prices.get(mint)
        if not pools:
            continue
        series = sorted(max(pools.values(), key=len))
        entry_time = datetime.fromisoformat(snapshot["known_time"])
        after = [(time, price) for time, price in series if time >= entry_time]
        if not after:
            continue
        counts["priced"] += 1
        start, entry = after[0]
        window = [price for time, price in after if time <= start + HORIZON]
        win = any(price >= WIN_MULTIPLE * entry for price in window)
        if not (win or series[-1][0] >= start + HORIZON):
            continue
        counts["resolvable"] += 1
        counts["wins"] += win
        payload = snapshot["payload"]
        owners = {
            account["owner"] for account in payload.get("accounts", [])
            if account.get("exclusion") is None and account.get("owner_program") == SYSTEM_PROGRAM
            and int(account.get("amount") or 0) > 0 and account.get("owner") != payload.get("creator")
        }
        for owner in owners:
            stats[owner][0] += win
            stats[owner][1] += 1
    wallets = [
        {"address": owner, "wins": wins, "resolvable": resolvable}
        for owner, (wins, resolvable) in sorted(stats.items())
        if wins >= MIN_WINS and wins / resolvable >= MIN_WIN_RATE
    ]
    counts["candidate_wallets"] = len(stats)
    return wallets, counts


def main(argv: list[str]) -> None:
    wallets, counts = derive([Path(arg) for arg in argv])
    added = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    for wallet in wallets:
        print(f'\n# rule v1: {wallet["wins"]} wins of {wallet["resolvable"]} resolvable early appearances')
        print(f'[[wallets]]\naddress = "{wallet["address"]}"\nadded = "{added}"\nsource = "{SOURCE}"')
    print(json.dumps({**counts, "qualifying": len(wallets)}), file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
