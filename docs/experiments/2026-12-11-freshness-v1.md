# Freshness v1 pre-registration

The [24 h graduates pilot](2026-12-10-graduates-24h-pilot-results.md)
showed that missing or stale inputs frequently made Bramo's heat and 1 h
price-change gates abstain. This revision tests two changes to data availability.

## Infer volume from zero transactions

During fixture preparation, retain observed DexScreener volume. If a
window's volume key is absent, emit zero only when that window has numeric
buy and sell counts that sum to zero. Leave ambiguous volume and absent
price change omitted.

| Window | Volume absent with zero transactions | Volume present with zero transactions | Ambiguous absent volume |
| --- | ---: | ---: | ---: |
| 5 min | 71,837 | 0 | 1,288 |
| 1 h | 55,074 | 0 | 6,243 |

## Match freshness limits to collection cadence

In the 24 h pilot, the median (p50) per-mint observation gap was 184 s
for DexScreener and 616 s for Helius holder snapshots. The
[cadence v1 config](../../configs/freshness/cadence-v1.toml) allows 300 s
for market fields and 900 s for holder and related fields. These limits come
from collection cadence. Strategy outcomes played no part in selecting them.

A longer window can reduce freshness-related abstentions while allowing
observations up to 300 s or 900 s old to inform decisions with simulated
fill latencies of 0–5 s. Assess the age and availability of those inputs
alongside fills.

## Evaluation

A rerun of the 24 h fixture is diagnostic only because its observations
motivated both rules. Compare missing and stale gate counts, complete
screenings, and fills with the original replay. Use the next out-of-sample
pilot to confirm whether the changes improve usable coverage and to
evaluate decision and fill outcomes under the pre-registered limits.
