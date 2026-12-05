"""Move post-hoc mint-authority observations to each mint's first fixture time (labelled sensitivity input).

Usage: python scripts/backfill_authorities.py AUTHORITY_EVENTS FIXTURE PUMP_FEED_EVENTS OUT

Deviation from the point-in-time rule, used only for runs labelled "authority backfill":
- revocation is irreversible, so "not revoked" observed later implies "not revoked" earlier;
- "revoked" observed later is assumed for the earlier time because pump mints are created with the mint
  authority revoked and no freeze authority (docs/sources/). Only mints seen by the pump-program feed are
  backfilled; other mints keep no authority observation.
"""

import json
import sys


def _rows(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main(authority_path: str, fixture_path: str, feed_path: str, out_path: str) -> None:
    pump = {row["mint"] for row in _rows(feed_path) if row["kind"] in ("launch", "migration")}
    first: dict[str, str] = {}
    for row in _rows(fixture_path):
        if row["mint"] in pump and row["known_time"] < first.get(row["mint"], "￿"):
            first[row["mint"]] = row["known_time"]
    written = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for row in _rows(authority_path):
            if row["kind"] != "mint_authority" or row["mint"] not in first:
                continue
            row["event_time"] = row["known_time"] = first.pop(row["mint"])
            out.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
            written += 1
    print(f"backfilled {written}; pump mints without an observation: {len(first)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
