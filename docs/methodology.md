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

## Evaluation rules

The project brief ([brief.md](brief.md), section 8) sets four rules:

1. Report results net of costs.
2. Keep development, validation and held-out spans chronologically
   separate.
3. Do not tune on held-out or forward data.
4. Record negative and failed results, along with how many variants were
   tried.

At present the code offers `replay` and `compare`. `compare` runs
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
