# 2026-12-10 graduates pilot (24 h): results

Plan: [2026-12-graduates-pilot-plan.md](2026-12-graduates-pilot-plan.md) (24 h run section). Paper only; no
wallet, no orders. Config `configs/pilot/graduates-24h-2026-12.toml` (sha256 05f8c41d...). Wallet list
`configs/wallets/qualifying.toml` (rule v1, 35 wallets derived from the 8 h run, so out of sample here).
Artifacts (gitignored): `runs/pilot-graduates-24h-2026-12-09/`.

## Collection

- 287 rounds of 300 s, 2026-12-08 20:00 to 2026-12-10 08:33 UTC wall clock, stop reason `duration`;
  268,757 Helius requests, 310,364 estimated credits of the 650,000 cap. Every collector exited 0 in every round.
- Two holes, neither a collector fault:
  - Laptop suspend: rounds stopped 22:58 Dec 8 to 11:12 Dec 9 UTC (12.2 h; journald "Suspending..."), plus
    a 28 min suspend earlier. The pilot clock is monotonic, so about 24 h of collection still ran.
  - Network outage about 23:00 Dec 9 to 02:45 Dec 10 UTC: holders 29,299 error events, DexScreener 22,240
    (TLS `CERTIFICATE_VERIFY_FAILED`), feed 887, authority 44, bundle 48. NetworkManager reported
    `CONNECTED_SITE` (LAN without internet), consistent with the campus network or a captive portal
    intercepting HTTPS. That also plausibly explains the hostname-mismatch TLS errors of the 2026-12-05 pilot.
    Outside the outage, error rates were near 0, so this was not rate limiting.
- 1,619 mints tracked. Coverage: authority 1,619; creation-slot bundle complete 1,384; DexScreener 1,616;
  holders 1,619 (8l rotation closed the 8 h run's holder gap, 370/584).
- Fixture: 204,433 events (DexScreener 163,657, holders 39,157, authority 1,619 snapshots).
  Block-B sensitivity fixture keeps the 184,423 events after the suspend (known time >= 2026-12-09 11:12:16).

## Strategy replay (compare, start 1,000, buy 25, slippage 5%)

Full fixture; results are identical for 0 s and 5 s latency:

| Strategy | Fee 0.3% | Fee 1% |
|---|---|---|
| bramo-v1, bramo-v1-creator25 | 0 trades | 0 trades |
| bramo-v1-nowallets | 7 exits, -18.04 | 7, -20.03 |
| st1ne-v1, st1ne-v1-strict (identical) | 24 exits, -74.94 | 24, -80.60 |

- Realized P&L only. At the end, st1ne holds positions costing 70.0 and bramo-v1-nowallets 90.0.
- st1ne max drawdown 118.7 at 0.3% (11.9% of starting cash), 121.1 at 1%; fees 2.87 and 9.53.
- Block B only: st1ne 15 exits, -36.56 / -40.32; bramo-v1-nowallets unchanged (all 7 entries fall in block B).
- `verify-run` reconciliation: 10 of 10 compare directories ok, 0 violations.

### Why bramo-v1 never enters with the wallet list active

- The list is not selective: 529 of 1,619 mints showed >= 3 listed wallets at some screening (counts up to 12).
  The rule-v1 wallets are broad, active traders.
- Of 16,048 screenings that passed the wallet gate, none passed the remaining gates together. The most common
  blockers were:
  - heat abstaining (15,610, field not fresh)
  - price_change_1h_pct abstaining (12,726)
  - liquidity_usd failing (7,535) or abstaining (8,512)
  - net_buys_5m failing (7,400)
- 12,418 screenings failed on the wallet gate alone. bramo-v1-nowallets, which drops that gate, made 7 round trips
  with net realized P&L -18.04.

## Decision evaluation (evaluate-decisions, baseline bramo-v1-nowallets)

- Full fixture: split by mint, cutoff 2026-12-09 18:34 UTC. Eligible rows: train 1,162, test 1,988 of
  14,430 requests, of which 11,003 had no fill and 1,439 were censored. 23 test cohorts.
- Test positive rate 7.8%. bramo-v1 and creator25 enter nothing (balanced accuracy 0.5).
- bramo-v1-nowallets enters 3, all negative. logistic enters 20, of which 14 have labels and 12 are negative;
  value vs baseline +0.010, 95% interval [-0.001, 0.050].
- st1ne enters 157, of which 105 have labels and 91 (87%) are negative; balanced accuracy 0.52. Value vs
  baseline -0.059 per eligible request, interval [-0.236, 0.021].
- Block B (cutoff 2026-12-09 21:53 UTC, 1,626 eligible test rows, 17 cohorts): st1ne -0.082,
  interval [-0.395, -0.023], which excludes 0. logistic enters nothing.
- Jev and router were not run, because `TYPESAFE_API_KEY` is not set and live use needs owner approval. The
  LLM baseline (9e) was not built, because it needs separate approval.

## Conclusions

- No evidence of an edge. st1ne's small gain in the 8 h run (+6.49) did not replicate: over 24 h it loses
  7.5% of cash at the lowest cost, and its entries score worse than skipping. In block B that is statistically
  clear (interval excludes 0).
- The rule-v1 wallet list does not discriminate. It is satisfied on a third of mints, and the 7 entries it
  blocked lost money in total. A narrower rule, for example a higher win multiple,
  more wins, or wallets that are early and rare, would need a new pre-registered version and a fresh
  out-of-sample run.
- bramo is bound by field freshness: heat and price_change_1h_pct are rarely within 60 s when the other fields
  are, so the conjunction almost never evaluates. That is a data-alignment limit, not evidence about the rules.
- Operations: run future pilots under `systemd-inhibit --what=sleep` and on a network without a captive portal.
  The outage cost about 3.6 h of usable data, and the suspend cost the overnight window.
- Variants tried: 5 strategies x 4 cost settings x 2 fixtures (full and block B), plus one evaluation per
  fixture.

## Diagnostic re-run with freshness v1 (2026-12-11)

[Freshness v1](2026-12-11-freshness-v1.md) adds two changes: zero-filled empty DexScreener volume windows, and
`--max-age-config configs/freshness/cadence-v1.toml` (DexScreener fields 300 s, holder fields 900 s). This
run is diagnostic only, because the ages were measured on this same run. Artifacts:
`runs/pilot-graduates-24h-2026-12-09/diag-freshness-v1/`.

| Strategy | Fee 0.3% / 0 s | 0.3% / 5 s | 1% / 0 s | 1% / 5 s |
|---|---|---|---|---|
| bramo-v1, bramo-v1-creator25 | 0 trades | 0 | 0 | 0 |
| bramo-v1-nowallets | 11, -47.89 | 11, -47.89 | 12, -58.84 | 12, -58.84 |
| st1ne-v1 | 23, -110.50 | 41, -87.65 | 23, -115.87 | 41, -98.86 |

- Gates now evaluate rather than abstain. bramo-v1 is rejected by its rules: net_buys_5m fails 186,289 of
  204,433 screenings, liquidity_usd fails 100,680, and heat has no 1 h volume baseline 117,808 times. Only
  126 screenings missed by one gate, 111 of them the wallet gate. Those blocked entries lost money in
  bramo-v1-nowallets.
- st1ne now differs by latency: 5 s moves fills to later price snapshots. Treat this as a fill-timing effect,
  not as a benefit of latency.
- verify-run: 4 of 4 ok, 0 violations.
- Evaluation: test eligible rows rose from 1,988 to 5,759, and train eligible rows from 1,162 to 3,063.
  - st1ne enters 384, with balanced accuracy 0.55 and 75% of labelled entries negative. Its value against
    the baseline is +0.001, with interval [-0.179, 0.122].
  - logistic enters 40, with interval [-0.001, 0.013].
  - None of these intervals excludes 0, so there is still no evidence of an edge.
- Conclusion: the abstention problem is fixed. bramo's thresholds, not missing data, are what keep it out on
  this token population. Confirmation of the ages needs the next out-of-sample pilot.
