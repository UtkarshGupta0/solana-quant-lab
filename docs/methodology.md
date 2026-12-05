# Methodology

This note states the research principles the lab follows. It links to the
code for details and does not repeat parameter values or output formats.

## Point-in-time rule

- Replay orders events by `known_time`, the time the system could have
  known them, not by the time the market event happened
  ([fixtures.py](../src/solana_quant/data/fixtures.py)).
- A decision at time `t` sees only events with `known_time <= t`.
  `MarketState.as_of` returns the latest observation of each field known
  at `t`. `MarketState.require` marks an observation stale when it is
  older than the configured maximum age for that field
  ([state.py](../src/solana_quant/features/state.py)).
- A simulated fill takes effect only at its fill time, which is the
  decision time plus the configured latency. The fill is priced against
  reserves known at that time. Replay changes cash and positions only
  when the order settles
  ([replay_runner.py](../src/solana_quant/evaluation/replay_runner.py)).
- If an input is missing or stale, the gate abstains and does not guess
  a value. All screening gates are mandatory, and a candidate passes only
  when every gate passes. So an abstaining gate rejects the candidate
  ([engine.py](../src/solana_quant/screening/engine.py)).

Replay, compare, and offline decision evaluation give
`mint_authority_revoked` and `freeze_authority_revoked` no age limit by
default. On an SPL mint, revoking either authority is irreversible, so a
`true` observation stays true. A retained `false` observation can only
keep the corresponding revocation gate closed until a newer observation
shows revocation. It cannot cause a false approval. Both observations
still become visible only at their respective `known_time`.

An active bonding curve's `liquidity_usd` counts only its real quote-side reserves.
DexScreener AMM liquidity counts both sides, making the figures unsuitable for direct
comparison. The same liquidity threshold therefore makes the gate stricter for curve coins.
The SOL/USD rate comes from the pair's own `priceUsd / priceNative`, which can be stale for a
quiet pair: in the 2026-12-05 pilot three curve pairs implied 54-57 USD while PumpSwap pairs
implied 61.6 USD, so curve liquidity may read roughly 7-12% low (again stricter, not looser).

## LP burn and creation-slot ownership

For a verified PumpSwap pool, `lp_locked_or_burned_pct` is
`100 * (lp_supply - lp_mint_supply) / lp_supply`, clamped to [0, 100].
Both values are raw units. The pool account supplies `lp_supply` and a finalized mint read
supplies `lp_mint_supply`. The estimate credits only burns, so it conservatively assigns
zero credit to LP held in lockers. The field is absent when LP data is missing or pool LP
supply is zero.

A bundle wallet gained a net balance of the mint in at least one successful transaction in the
creation slot, after excluding the bonding curve and verified PumpSwap pools. This identifies
same-slot activity and does not establish common control. At a holder snapshot, use the latest
complete bundle observation for that mint whose `known_time` is at or before the snapshot's
`known_time`. Sum the listed non-excluded balances of those wallets to get `known`. For a
complete holder list, `upper = known`. Otherwise, `upper = known + missing * smallest`, where
`missing` counts bundle wallets with no listed account and `smallest` is the smallest listed
account balance. `insider_bundle_pct = 100 * upper / supply`. The estimate is a conservative
upper bound under the assumption of at most one token account per wallet outside the listed
accounts. The field is absent without a complete bundle observation or with zero mint supply.

Both calculations preserve raw balances through Decimal division before converting to JSON numbers.

### Qualifying wallet observations

At each holder snapshot, `prepare-data --wallets` uses wallets whose activity interval
includes the snapshot's `known_time`. Without an active wallet, both wallet fields are
omitted. Count each active owner once if it has any positive, non-excluded listed
account. On an incomplete holder list this is a lower bound, so the minimum-quorum
gate can only become stricter.

For sales, sum each active wallet's non-excluded listed balances across accounts
within each snapshot. Compare this mint's observations in the inclusive 60-minute
window ending at the current snapshot's `known_time`. For tied availability times,
use replay order, then list completeness and sorted wallet balances to break
remaining ties. Count a wallet once if its visible balance falls below an earlier
balance. A previously visible wallet missing from a complete list has zero visible
balance. If it is missing from any subsequent incomplete list in the window,
omit the sale field even if another observation shows a decrease. The count misses
sales by wallets never visible in the window. A visible balance decrease can also
reflect changing list coverage or a transfer.

## Cost model

Orders are simulated against a constant-product pool built from the
`reserve_quote` and `reserve_token` observations. Fees are charged on the
quote side. Fill size is capped at a fraction of the pool, so a capped
order fills only in part. Pricing uses the reserves known after the
configured latency. An order is rejected if its fee-inclusive price moves
past the slippage limit relative to the reserves known at decision time
([execution.py](../src/solana_quant/simulator/execution.py)). For
collected DexScreener data, `prepare-data` derives `reserve_quote` as
`liquidity.usd - liquidity.base * priceUsd`. This is an approximation, not
an observed pool reserve ([prepare.py](../src/solana_quant/data/prepare.py)).

## Replay reconciliation

Replay verification joins each filled entry, immediate exit, and delayed
settlement to one ledger fill by its identifier. It checks the side, mint,
exact quantity, price and fee, and requires each ledger fill to appear once
in the log. Outcomes without a fill carry null fill identifiers and fees.
Verification reports a run as incomplete when orders remain unsettled and
the artifacts pass the other checks.

The verifier reads the ledger in one read transaction and recomputes cash,
quantities, fees, fee-inclusive cost basis and realized PnL in fill order.
It checks for negative cash or quantity, reconciles the ledger balances and
positions, and checks the summary including residual holdings. Display
values use eight decimal places with half-even rounding through
`report_decimal`. Comparison verification also reconciles each child and
checks the row against the child's summary and manifest. The
[`verify-run` commands](runbook.md#verify-replay-and-comparison-artifacts)
can repeat these checks on saved outputs.

## Evaluation rules

The project brief ([brief.md](brief.md), section 8) sets four rules:

1. Report results net of costs.
2. Keep development, validation and held-out spans chronologically
   separate.
3. Do not tune on held-out or forward data.
4. Record negative and failed results, along with how many variants were
   tried.

`compare` runs
strategies, single-gate ablations and a cash baseline over a grid of fee
and latency settings for sensitivity analysis
([compare.py](../src/solana_quant/evaluation/compare.py)). The code has no
chronological split and no held-out guard. Rule 1 is partly built in:
every simulated fill pays the configured `fee_pct` and price impact, but
`fee_pct` may be set to 0. Rules 2-4 are not enforced by code. They are
followed by procedure, and anyone writing up a result is responsible for
following them.

Model backends can only choose among options derived from trusted point-in-time state.
Exits stay deterministic and are evaluated by the watcher.

## Offline decision evaluation

`evaluate-decisions` samples each mint at Helius holder-snapshot availability
times where the latest known token age is at least ten minutes. It keeps the
first candidate and then the next candidate at least five minutes later. The
decision bridge archives point-in-time features and baseline gate results
under a fixed context with an empty portfolio, 1,000 cash units, and a clear
risk guard. Each screening policy evaluates the same archived features.

Each request starts a separate 25-unit simulated buy with the replay execution
and freshness defaults. The watcher evaluates later observations of that mint.
At six hours after the request, the evaluator attempts to liquidate remaining
tokens at the last available snapshot with valid reserves. It values any
remaining tokens at zero. Net PnL above zero gives label 1. Breakeven and losses
give label 0. Failed entries and trades still open when the fixture ends
before the horizon are ineligible. Independent 30-minute and two-hour trades
measure the sign of realized returns from executable sells at those times,
including returns on the filled quantity of a partial sell.

Mints are ordered by first request time. The cutoff uses the zero-based index
floor(0.6 × mint count), and all mints tied at the cutoff go into test.
An earlier mint is purged if any primary label lacks a resolved availability
time or resolves at or after the cutoff. Logistic standardization and weight
fitting use eligible train rows. The model encodes missingness with one
indicator per numeric feature and uses zero for its standardized value.
Training uses a zero initialization, L2 penalty of 1 on feature weights,
and 500 full-batch steps with learning rate 0.1.

The report scores each policy on the same eligible test requests and reports
denominators with false approval rates. Empty denominators produce JSON nulls.
Deterministic rules and logistic backends record zero latency, tokens, and cost. Policy value uses net
PnL for enter and zero for skip, compared per request with
`bramo-v1-nowallets`. The paired 95% percentile interval uses 1,000 bootstrap
resamples of 30-minute mint cohorts with seed 0. Each resample pools requests
from the selected cohorts. Fewer than ten cohorts give descriptive results
without an interval.

When Jev is enabled or an archive is supplied, the report adds standalone Jev
and router policies. The router uses the `bramo-v1-nowallets` verdict.
It escalates when at least one gate abstains, every other gate passes or
abstains, and all three hard gates (liquidity, mint authority, and freeze
authority) pass. The standalone policy and router share the same Jev result
for each test request. An archive replay preserves the original latency,
token count, and cost.

`escalations` counts all test requests that reach the router's fallback,
including fallback errors and budget abstentions. `unnecessary_escalations`
counts those requests whose returned choice equals the rules choice, even
if the fallback returned its default after an error or budget abstention.
