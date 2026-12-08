# Qualifying wallets: research list rule v1 (pre-registered 2026-12-09)

Committed before the list was computed. Thresholds below are not tuned after seeing results; if few or no wallets
qualify, the list is reported as such and not loosened in this version.

## Why a derived list

The brief asks for a time-versioned user/research list. Public "top wallet" leaderboards (GMGN, Kolscan,
SolanaTracker, Nansen) need keyed APIs or scraping, and blog lists are unaudited and survivorship-biased, so none is
used. This list is derived only from this lab's own recorded data.

## Inputs

Pilots `runs/pilot-graduates-2026-12-05/` and `runs/pilot-graduates-8h-2026-12-07/`: `holders/events.jsonl`
(`holder_snapshot`) and `dex/events.jsonl` (`pair_snapshot`).

## Rule

1. Entry point per mint: the first `holder_snapshot` (by known_time). Entry price: the first SOL-quoted
   (`quoteToken.address` = wrapped SOL) `priceNative` at or after that time, from the mint's pool with the most
   SOL-quoted snapshots. Mints with no such price are skipped.
2. Early holders: accounts in that first snapshot with `exclusion` null, `owner_program` the System Program
   (`11111111111111111111111111111111`), positive amount, and owner different from the snapshot's `creator`.
   The wallet is the account `owner`.
3. Outcome window: entry time to entry time + 6 h. Win: some snapshot of the same pool in the window has
   `priceNative` >= 1.5 x entry price. Resolvable: the pool has a snapshot at or after entry + 6 h, or a win occurred.
   Unresolvable appearances are ignored.
4. A wallet qualifies with at least 2 wins and a win rate of at least 50% over its resolvable appearances.
5. Every qualifying wallet is added at the derivation time (UTC, after both pilots ended) with source
   `research:pilot-derived-v1`. The list is therefore used only on data collected after it was made (the 24 h run),
   which keeps the evaluation out-of-sample.

## Known limits

Early top holders of winners include snipers and insiders; the insider/bundle gate is evaluated separately and may
conflict. Two pilots (about 10 h) is a small base: few wallets may qualify. Holder snapshots list only the largest
accounts, so small early buyers are invisible.

## Outcome (computed after the rule above was committed in 7b0bc8f)

`python scripts/derive_qualifying_wallets.py runs/pilot-graduates-2026-12-05 runs/pilot-graduates-8h-2026-12-07`:
559 mints with a holder snapshot, 461 priced, 96 resolvable (48 wins), 972 candidate wallets, **35 qualifying**,
added 2026-12-08T18:36:37Z to `configs/wallets/qualifying.toml`. 20 of the 35 rest on exactly 2 wins of 2; 10 appear
early in 9-19 resolvable mints, which looks like automated sniping rather than discretionary trading.

Caveats found after computing, kept for v2 rather than changing v1: a win can resolve early while a loss needs a
full 6 h of data, so win rates are biased upward when tracking ends before 6 h; and 2-of-2 is a thin basis. The
list is evaluated only on the 24 h run collected after it was made.
