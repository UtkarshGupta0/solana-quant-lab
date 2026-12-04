# Pilot 2026-12-05: live public data, Bramo v1 baseline (paper only)

Status: completed. Result: **no trades; every screen rejected**. Mostly the rejections came from missing evidence,
not from failed thresholds. This is a coverage result, not a strategy result.

## Setup
- Revision: b79d285 (main). Strategy `configs/strategies/bramo-v1.toml`, exits
  `configs/strategies/bramo-v1-exits.toml`, replay defaults (1,000 cash units, 0.3% fee, 1% pool cap, 5%
  slippage, 60 s field freshness).
- Universe: the first 5 unique Solana mints in DexScreener `/token-profiles/latest/v1` at 2026-12-04T21:54Z (all
  pump.fun mints). This is a convenience sample, not a representative one (profiles are paid listings).
- Collection: 120 s, run concurrently. DexScreener token-pairs got 20 requests and 20 HTTP 200s, yielding 28 pair
  snapshots. Solana RPC getAccountInfo got 20 requests and 20 HTTP 200s, yielding 20 authority observations.
  There were 0 errors and 0 retries.
- `prepare-data` wrote 20 DexScreener snapshots (highest-liquidity pool per mint and time) and 20 authority
  snapshots. It skipped 8 lower-ranked pool snapshots.
- Raw data and outputs are kept locally under `runs/pilot-2026-12-05/` (gitignored), not committed.
  Fixture sha256 prefix 6ff4a3266217317e.

## Results (40 screens over 5 mints)
| Gate | fail (threshold) | abstain (field not observed) |
|---|---|---|
| creator_pct, insider_bundle_pct, top10_pct, lp_locked_or_burned_pct, qualifying_wallets_holding, listed_wallet_sells_60m | 0 | 40 each |
| liquidity_usd | 14 | 26 |
| heat | 28 | 4 |
| net_buys_5m | 21 | 4 |
| token_age_min, price_change_1h_pct | 0 | 4 each |
| mint_authority_revoked, freeze_authority_revoked | 0 | 1 each |

- All 5 mints had mint and freeze authority revoked (JSON null). The single abstention per authority gate is the
  first screen, which ran before the first RPC observation was known.
- `liquidity_usd` is absent for tokens still on the pump.fun bonding curve: DexScreener returned no
  `liquidity.usd` for every `pumpfun` pair (20/20). Only graduated `pumpswap` pairs (2 of 5 mints) had it, and
  those failed the 20,000 USD threshold 14 times.
- Trades 0, realized PnL 0, ending cash 1,000.
- Determinism: a second replay of the same fixture and revision gave byte-identical decisions.jsonl and
  summary.json.

## Limitations
- 6 of the 13 Bramo gates cannot be evaluated from keyless public data. top10_pct and creator_pct need
  getTokenLargestAccounts, which is disabled on the public RPC (docs/sources/solana-rpc-2026-12-05.md). LP lock,
  insider bundles and wallet gates need wallet-history analysis that has not been built.
- Bonding-curve tokens have no DexScreener liquidity, so the Bramo liquidity gate cannot pass before graduation.
- 2 minutes and 5 mints: no statistical meaning.

## Next hypotheses (not tested)
1. Derive bonding-curve liquidity from the pump.fun curve account via getAccountInfo. This needs a verified
   account layout, which is not yet sourced.
2. Use a keyed RPC provider for top holders. This needs owner approval: an account and an API key.
