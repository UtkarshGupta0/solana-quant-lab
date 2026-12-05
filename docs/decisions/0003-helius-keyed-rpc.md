# ADR 0003: Use Helius as a keyed read-only RPC provider

- Status: accepted (owner decision, 2026-12-05)
- Date: 2026-12-05
- Evidence: `docs/sources/helius-2026-12-05.md`, `docs/sources/solana-rpc-2026-12-05.md`

## Context

- `getTokenLargestAccounts` is disabled on the public mainnet RPC, so `top10_pct` and `creator_pct` cannot be
  evaluated from keyless data (pilot doc, audit limitations).
- The owner chose a keyed provider over building wallet-history analysis first, and chose Helius (free plan).

## Decision

- Add source `helius_rpc`, host `mainnet.helius-rpc.com` only, read-only JSON-RPC methods only.
- The key is read from environment variable `SOLANA_RPC_API_KEY` at request time. It is never committed, never
  written to `raw.jsonl`, `events.jsonl`, `runs.jsonl`, manifests, logs or error messages, and never passed on the
  command line. Logged URLs are the keyless form.
- A missing key stops `helius_rpc` collection with a clear error before any request.
- Rate: default 60 requests/min, hard cap 600/min (the free plan's 10/s).
- `top10_pct` must exclude verified pool and locker accounts (brief §5). Until that verification exists, raw
  largest-account snapshots are recorded but no `top10_pct` value is derived from them.

## Consequences

- Collection now depends on a personal credential; runs without the key still work for all other sources.
- Changing provider or host is a code change (audit F2), reviewed like any other.
