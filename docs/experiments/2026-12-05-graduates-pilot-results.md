# 2026-12-05 graduates pilot: results

Plan: [2026-12-graduates-pilot-plan.md](2026-12-graduates-pilot-plan.md). Paper only; no wallet, no orders.
Artifacts (gitignored): `runs/pilot-graduates-2026-12-05/`.

## Collection

- 24 rounds of 300 s, 19:14-21:14 UTC, stop reason `duration`; 29,608 of 35,000 estimated Helius credits.
- Every collector exited 0 in every round. Error events: feed 4 (HTTP), DexScreener 124 (117 TLS
  certificate-verification failures spread over 19:39-21:04, 7 timeouts), holders 64,
  bundle 91 (70 HTTP, 21 lookups cut by the request cap).
- The TLS failures were "Hostname mismatch, certificate is not valid for 'api.dexscreener.com'": some connections
  reached a server presenting another certificate. Rechecked 2026-12-07: DNS returns Cloudflare addresses, IPv4
  serves the correct `*.dexscreener.com` certificate, IPv6 is unreachable; not reproducible. Most likely transient
  network-side interception or resolution on the collection host's network. The collector correctly refused the
  connection and logged an error event; no code change.
- Universe: 189 pump mints (graduates plus 1-in-100 sampled launches); 111 tracked in the last round. The
  fixture also holds 65 non-feed mints that appeared as DexScreener pair counterparts (no holder data).
- Coverage of tracked mints: prices 111/111, holders 111/111, creation-slot bundles 12/111. Finding a
  graduate's creation slot pages back through hours of history and usually exhausted the per-round cap.
- **Gap:** the pilot collected no mint/freeze authority (the solana_rpc collector was left out of the 8g spec).
  Fixed for future pilots in 8i.

## Variants run

1. Point-in-time fixture `fixture.jsonl` (primary, as collected).
2. Labelled sensitivity `fixture-authbackfill.jsonl`: authorities read from the public RPC after the pilot
   (254/254 reads, all revoked) and dated to each pump mint's first fixture time by
   `scripts/backfill_authorities.py`. Justification: SPL revocation is irreversible and pump mints are created with
   the mint authority revoked and no freeze authority. This violates the point-in-time rule and is reported only
   as a sensitivity.

Results below use the code after 8j (authority observations do not go stale). An earlier run with a 60 s
authority max age gave st1ne 5 closed trades (-14.43) on the backfill fixture; it is superseded, not hidden.

## Strategy replay (compare, start 1,000, pool cap 1%, slippage 5%)

| Fixture | Strategy | Fee 0.3% / 0 s | Fee 0.3% / 5 s | Fee 1% / 0 s | Fee 1% / 5 s |
|---|---|---|---|---|---|
| point-in-time | all five | 0 trades | 0 | 0 | 0 |
| backfill | bramo-v1, -nowallets, -creator25 | 0 trades | 0 | 0 | 0 |
| backfill | st1ne-v1, st1ne-v1-strict (identical) | 12 exits, -81.75 | 12, -81.75 | 12, -84.45 | 12, -84.45 |

- Cash baseline 0 in every cell. st1ne exits: 9 price stops, 2 liquidity drops, 1 first take-profit; fees 1.41;
  no residual positions. Max drawdown equals the loss.
- bramo variants: of about 18,174 screens, `liquidity_usd` rejected 17,783 and `insider_bundle_pct` 17,717 (bundle
  coverage above). Their zero trades reflect data coverage and the $20k liquidity bar, not a tested edge.
- `verify-run` reconciliation: status ok, 0 violations, for both comparisons.
- `comparison.md` said "synthetic fixtures"; that boilerplate was wrong for collected data and is fixed.

## Decision evaluation (evaluate-decisions, design s6)

- Split by mint: train 1, test 74, purged 108 (test 551 requests, purged 1,179). The pre-registered 6 h label
  horizon is longer than the 2 h pilot, so most labels are censored or overlap the cutoff. Only 4 test cohorts:
  descriptive only.
- Test: 551 requests, 193 eligible, 11 positive (5.7%).
- Rules (all bramo variants; st1ne on point-in-time): enter 0, accuracy 0.943 (= base rate), balanced 0.5.
- st1ne on backfill: enter 11, balanced accuracy 0.497, policy value vs bramo-v1-nowallets -0.0005 per eligible
  request.
- Logistic: one training mint, so it predicts 0.5 and enters everything; -3.09 per eligible request vs baseline.
- Jev and router: not run (no `TYPESAFE_API_KEY`; live use needs owner approval).

## Conclusions

- No evidence of an edge. The only strategy that traded (st1ne, on the labelled backfill) lost 8.2-8.4% of
  starting cash net of costs in a single 2 h window with 12 exits; this sample is too small to rank strategies.
- The evaluation cannot discriminate backends on this data. A useful run needs tracking of at least 8 h per mint
  (6 h horizon plus purge), point-in-time authority (8i) and better graduate bundle coverage.
- Variants tried: 5 strategies x 4 cost settings x 2 fixtures, plus the superseded pre-8j run.
