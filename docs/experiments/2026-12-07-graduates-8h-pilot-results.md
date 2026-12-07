# 2026-12-07 graduates pilot (8 h): results

Plan: [2026-12-graduates-pilot-plan.md](2026-12-graduates-pilot-plan.md) (8 h follow-up section). Paper only; no
wallet, no orders. Config `configs/pilot/graduates-8h-2026-12.toml` (sha256 9a20d72c...). Artifacts (gitignored):
`runs/pilot-graduates-8h-2026-12-07/`.

## Collection

- 96 rounds of 300 s, 08:31-16:32 UTC, stop reason `duration`; 83,026 Helius requests, 97,912 estimated credits
  (bundle requests weighted 10) of the 175,000 cap.
- Every collector exited 0 in every round. Error events: feed 0; DexScreener 48 (44 read timeouts, 4 TLS handshake
  timeouts; no certificate mismatches this run); holders 89 (77 HTTP, 11 cut by the request cap, 1 malformed);
  bundle 2 (cut by the cap); authority 0.
- 584 mints tracked (360 in the last round). Coverage of tracked mints: authority 584/584 at first sighting (8i),
  creation-slot bundles 584 looked up and 497 complete (8k; the 2 h pilot had 12/111), DexScreener 578, holders 370
  (the 1,500-request per-round cap does not reach every tracked mint once the tracked set is large).
- Point-in-time throughout: no backfill was needed.

## Strategy replay (compare, start 1,000, pool cap 1%, slippage 5%)

| Strategy | Fee 0.3% / 0 s | Fee 0.3% / 5 s | Fee 1% / 0 s | Fee 1% / 5 s |
|---|---|---|---|---|
| bramo-v1, bramo-v1-creator25 | 0 trades | 0 | 0 | 0 |
| bramo-v1-nowallets | 1 entry, still open at end | same | same | same |
| st1ne-v1, st1ne-v1-strict (identical) | 21 exits, +6.49 | 21, +1.64 | 21, +1.48 | 21, -3.30 |

- Realized P&L only. st1ne ends with one open position (cost 25); bramo-v1-nowallets with one (cost 25).
- st1ne at 0.3% / 0 s: hit rate 0.38, profit factor 1.05, fees 2.21, max drawdown 94.3 (9.4% of starting cash).
  At 1% / 5 s: profit factor 0.97, fees 7.29, max drawdown 101.2.
- bramo rejections were dominated by heat, liquidity_usd and insider_bundle_pct (now measured, not missing).
- `verify-run` reconciliation: status ok, 0 violations.

## Decision evaluation (evaluate-decisions, design s6)

- Split by mint, cutoff 11:44 UTC: train 111 requests (4 eligible), test 2,259 requests (261 eligible), purged
  193 mints (6,772 requests). 10 test cohorts, so the policy comparison is not descriptive-only.
- Test positive rate 15.7%. Rules backends (bramo variants) and logistic enter nothing: balanced accuracy 0.5.
  Logistic has 4 eligible training rows and so learns nothing useful.
- st1ne enters 14: balanced accuracy 0.51, 11 of 14 entries negative; policy value vs bramo-v1-nowallets
  -0.109 per eligible request, 95% block-bootstrap interval [-0.325, 0.000].
- Jev and router: not run (no `TYPESAFE_API_KEY`; live use needs owner approval).

## Conclusions

- No evidence of an edge. st1ne's small realized gain at the lowest cost (+0.65% of cash, profit factor 1.05)
  turns negative at 1% fee and 5 s latency, carries ~10% drawdown, and its entry decisions score worse than
  skipping on the held-out evaluation (interval reaches 0 from below).
- The bundle gap is closed (85% complete). The binding data limits are now the holders request cap and the
  small training split: the purged split leaves almost no training rows in an 8 h window, so learned baselines
  need multi-day collection.
- Variants tried: 5 strategies x 4 cost settings on one fixture.
