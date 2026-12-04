# solana-quant-lab

Research-only laboratory for testing whether published Solana memecoin screening and risk-monitoring rules
have a reproducible, net-of-cost edge. It does paper trading only: historical replay with simulated fills. There
is no wallet, no signing and no live orders. Market data comes only from read-only public endpoints.

Background: [docs/brief.md](docs/brief.md), [docs/design.md](docs/design.md),
[docs/source-audit.md](docs/source-audit.md). Operating commands: [docs/runbook.md](docs/runbook.md).

## Setup

Requires Python >= 3.12.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
quant-lab --help
```

## Demo (offline)

These commands use only committed files and make no network requests. Run them from the repository root. Each
`--out` directory must be new: `replay` refuses to overwrite existing artifacts, and `compare` refuses an existing
report or run directory. `runs/` is gitignored.

```sh
# One replay of the synthetic screening fixture with the Bramo v1 rules.
quant-lab replay \
  --fixture tests/fixtures/replay/screening.jsonl \
  --strategy configs/strategies/bramo-v1.toml \
  --exits configs/strategies/bramo-v1-exits.toml \
  --out runs/demo-replay

# Compare Bramo v1 with its creator25 variant and a cash baseline, at two fee levels.
quant-lab compare \
  --fixture tests/fixtures/replay/screening.jsonl \
  --exits configs/strategies/bramo-v1-exits.toml \
  --strategy configs/strategies/bramo-v1.toml \
  --strategy configs/strategies/bramo-v1-creator25.toml \
  --fee-pct 0.003 0.01 \
  --out runs/demo-compare

# Tests and lint.
pytest
ruff check .
```

`runs/demo-replay/` then contains `decisions.jsonl`, `summary.json`, `manifest.json` and `ledger.sqlite`.
`runs/demo-compare/` contains `comparison.json`, `comparison.md` and one `run-NNN/` replay directory per
strategy, ablation or cash baseline at each fee/latency setting. The fixture is synthetic, so these outputs are
not evidence of any edge.

## Architecture

Packages under `src/solana_quant/`:

- `collect`: bounded, rate-limited polling of DexScreener pairs, Solana JSON-RPC mint authorities and Jupiter
  quotes through a host allow-list. It appends raw responses, decoded events and a run receipt to JSONL.
- `data`: immutable events with canonical JSON, fixture loading with deterministic replay order, and
  `prepare-data` conversion of collector events into replay snapshots.
- `features`: point-in-time market state with freshness checks. `as_of` returns the latest value of each field
  known at the query time, stale values included; `require` returns a single field, or `Missing` if it was never
  observed, or `Stale` if it is older than its configured maximum age.
- `screening`: versioned TOML gate rules, evaluated fail-closed. A gate whose field is missing or stale abstains,
  and any non-pass rejects the token.
- `simulator`: constant-product pool fill simulation (latency, fee, pool-fraction cap, slippage limit) and a SQLite
  ledger of simulated fills. It never signs or sends anything.
- `watcher`: versioned exit rules evaluated on point-in-time observations, plus a UTC-day entry guard on realized
  P&L and open positions.
- `evaluation`: the replay runner, strategy/ablation/cash comparison over fee and latency grids, and metrics.

The `quant-lab` CLI (`src/solana_quant/cli.py`) exposes `collect`, `prepare-data`, `replay` and `compare`.

## Status and results

First live paper pilot: [docs/experiments/2026-12-05-pilot-bramo-v1.md](docs/experiments/2026-12-05-pilot-bramo-v1.md).
Result as stated there: **no trades; every screen rejected**. Mostly the rejections came from missing evidence,
not from failed thresholds. This is a coverage result, not a strategy result. (Trades 0, realized PnL 0, ending
cash 1,000.)

### Limitations

- 6 of the 13 Bramo gates cannot be evaluated from keyless public data. `top10_pct` and `creator_pct` need
  `getTokenLargestAccounts`, which is disabled on the public RPC
  ([docs/sources/solana-rpc-2026-12-05.md](docs/sources/solana-rpc-2026-12-05.md)). LP lock, insider bundles and
  wallet gates need wallet-history analysis that has not been built.
- Tokens still on the pump.fun bonding curve have no DexScreener liquidity, so the Bramo liquidity gate cannot
  pass before graduation.
- The st1ne 80/100 quality score cannot be reproduced from the available sources: the original st1ne post
  returned HTTP 402 and was not retrieved. The st1ne configs therefore screen without the rank, and their
  thresholds are the brief author's unverified transcription. See the header and `source` fields of
  [configs/strategies/st1ne-v1.toml](configs/strategies/st1ne-v1.toml) and
  [configs/strategies/st1ne-v1-strict.toml](configs/strategies/st1ne-v1-strict.toml),
  [docs/source-audit.md](docs/source-audit.md) (§7) and
  [docs/sources/bramo-article-2026-12-04.md](docs/sources/bramo-article-2026-12-04.md).
- Results are not statistically meaningful yet. The pilot covered 2 minutes and 5 mints.
- Jupiter quote data is internal-only and cannot be used in published results
  ([docs/decisions/0002-jupiter-internal-only.md](docs/decisions/0002-jupiter-internal-only.md)).
