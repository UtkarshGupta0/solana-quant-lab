# Resolution of the Codex critique of the decision-layer design

Critique: `docs/reviews/design-decision-layer-critique.md` (obj-d0f715c2f8, Codex, verdict APPROVE WITH CHANGES).
Design updated to v2 in `docs/design-decision-layer.md`. Each finding was checked against the code before acceptance.

| Finding | Checked | Decision | Where in v2 |
|---|---|---|---|
| Gap table corrections (rows 2, 6, 9; controller claims) | Rows 2 and 6 confirmed in `replay_runner.py:283-320` and `metrics.py:80-91`. | Accepted. | s1 |
| F1 label chronology and validity (critical) | Accepted as stated; the draft left horizon, no-fill, residual and censoring undefined. | Accepted: isolated counterfactual per request, 6 h horizon, explicit ineligible/censored/residual rules, purge by label availability, frozen costs. | s6 |
| F2 power and metrics | Accepted. | Accepted: one pre-registered primary paired comparison (policy value vs bramo-v1-nowallets), 30-minute cohort block bootstrap, descriptive only under 10 blocks, 5-bin reliability with counts, both false-approval rates with denominators. | s6 |
| F3 enforcement boundary (critical) | Confirmed: delayed settlement calls `simulate()` after only the snapshot recheck (`replay_runner.py:238-266`). | Accepted with a scope cut: v1 models decide entries only, so watcher/model exit conflicts cannot occur. One `admit()` recomputes options from trusted context and maps any non-ok status, invalid probabilities or invalid choice to skip. Daily-guard timing kept at order placement (an order already sent still settles) and documented, not changed. | s4 |
| F4 read-only bridge | Confirmed: `Ledger.__init__` runs DDL and `BEGIN IMMEDIATE` (`ledger.py:120-138`). | Accepted: bridge does no I/O and no ledger reads in v1; evaluation uses a fixed reference context. The verifier's SELECT-only reader is specified and tested for WAL and permissions. | s5, s7 |
| F5 reconciliation scope | Confirmed: settlement records omit fee and fill id (`replay_runner.py:267-275`). | Accepted: fill id and fee added to records (schema version bump, goldens updated deliberately); full join and recomputation including cost basis, realized PnL, residuals, rounding and compare rows. | s7 |
| F6 Jev reproducibility and opt-in | Accepted. | Accepted: `--enable-jev` plus call cap; key never used implicitly; per-attempt archive and offline re-scoring; bounded retries; cost over all attempts; redirects refused. | s6 |
| s11 answers | Accepted: keep the trade label as primary with a fixed-horizon sensitivity label; strategy gates stay hard for rules baselines; escalation replaced by fallback-by-reason and avoidable abstention; 60/40 as a pilot cutoff only. | s6 |

Second review round: the implementation of each milestone is reviewed independently by the orchestrator
(cross-family), which is the second round allowed by the protocol; no further design-only round is planned.
