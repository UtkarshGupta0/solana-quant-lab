# December 2026 graduates pilot plan

The paper-only universe is all observed Pump migrations plus a 1-in-100 sample of observed launches,
selected by SHA-256 of the transaction signature modulo 100. Collection limits and availability constrain
which events are observed. Track each mint for 7,200 seconds after a qualifying event.

Run `configs/pilot/graduates-2026-12.toml` for up to 7,200 seconds of round admission in 300-second
rounds, subject to the 35,000 estimated Helius credit budget. Each feed and holders request
counts as one estimated credit, and each bundle request counts as ten estimated credits.
The bundle weight applies to owner-account calls as well, which conservatively overestimates
their cost. Retries carry the same weights. Record raw request totals, weighted credit estimates,
and the stop reason.
DexScreener and public Solana RPC authority requests are outside the Helius credit budget.

The authority collector records mint and freeze authority snapshots for tracked mints that lack a prior
`solana_rpc` `mint_authority` event. It uses the public Solana RPC endpoint, with a cap of 120 requests
per 300-second round at up to 60 requests per minute. The 2026-12-05 pilot ran without this collector.
Its authority data was backfilled post hoc in a labelled sensitivity run.

Replay all five strategy configs from `configs/strategies/` on the same collected fixture.

- `bramo-v1.toml`
- `bramo-v1-nowallets.toml`
- `bramo-v1-creator25.toml`
- `st1ne-v1.toml`
- `st1ne-v1-strict.toml`

Use the same paper execution assumptions for every variant. Start with 1,000 cash units and use a 0.3%
fee per fill, a 1% pool cap, and a 5% maximum slippage threshold. Report collection coverage, missing
evidence and abstentions, trades, and PnL for every variant, including zero-trade and negative results.
Report the outcome even if the pilot stops early or coverage is insufficient to compare strategies.

Results: [2026-12-05-graduates-pilot-results.md](2026-12-05-graduates-pilot-results.md).

## 8 h follow-up (2026-12-07)

`configs/pilot/graduates-8h-2026-12.toml`: same universe, collectors and paper assumptions; 28,800 s of rounds,
28,800 s tracking per mint, 175,000 estimated Helius credits (bundle requests weighted 10). Adds point-in-time
authority (8i) and getTransactionsForAddress creation-slot bundles (8k). Mints first seen in roughly the first
2 h get the full 6 h label horizon; later mints are censored by the evaluation.

Results: [2026-12-07-graduates-8h-pilot-results.md](2026-12-07-graduates-8h-pilot-results.md).

## 24 h run

Use `configs/pilot/graduates-24h-2026-12.toml` for up to 86,400 s of round admission with 300 s rounds,
28,800 s of tracking per mint, and a budget of 650,000 estimated Helius credits. It uses the same
collectors as the 8 h run. The holder collector allows 360 requests per minute and up to 2,500 requests
per round, with a 240 s minimum poll interval.

Each round prioritizes mints without a holder snapshot, then mints whose latest snapshot is oldest.
This lets later rounds reach mints that previously went unpolled when the holder collector ran out
of time before reaching the end of the sorted token file.

Results: [2026-12-10-graduates-24h-pilot-results.md](2026-12-10-graduates-24h-pilot-results.md).
