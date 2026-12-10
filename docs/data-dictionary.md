# Data dictionary

Payload keys of recorded and prepared events. Field names are written exactly as the code writes them.

## dexscreener `pair_snapshot`

Keys are copied from the DexScreener pair object, with null values dropped; a key is only present when the API sent it.

| field | JSON type | meaning | produced by (file) |
| --- | --- | --- | --- |
| `priceUsd` | as received (string from DexScreener) | Pair price in USD | `src/solana_quant/collect/dexscreener.py` |
| `priceNative` | string, as received | Price of one base token in quote-token units | `src/solana_quant/collect/dexscreener.py` |
| `quoteToken.address` | string | Quote-token mint address | `src/solana_quant/collect/dexscreener.py` |
| `volume` | object, as received | Traded volume by window (e.g. `m5`, `h1`) | `src/solana_quant/collect/dexscreener.py` |
| `txns` | object, as received | Buy and sell counts by window (e.g. `m5.buys`, `m5.sells`) | `src/solana_quant/collect/dexscreener.py` |
| `pairCreatedAt` | number, as received | Pair creation time in Unix milliseconds | `src/solana_quant/collect/dexscreener.py` |
| `fdv` | number, as received | Fully diluted valuation in USD | `src/solana_quant/collect/dexscreener.py` |
| `marketCap` | number, as received | Market capitalisation in USD | `src/solana_quant/collect/dexscreener.py` |
| `priceChange` | object, as received | Price change in percent by window (e.g. `h1`) | `src/solana_quant/collect/dexscreener.py` |
| `liquidity` | object | Pool liquidity, holding whichever of `usd`, `base`, `quote` were sent | `src/solana_quant/collect/dexscreener.py` |
| `usd` | number, as received | Child of `liquidity`: pool liquidity in USD | `src/solana_quant/collect/dexscreener.py` |
| `base` | number, as received | Child of `liquidity`: base-token reserve of the pool | `src/solana_quant/collect/dexscreener.py` |
| `quote` | number, as received | Child of `liquidity`: quote-token reserve of the pool | `src/solana_quant/collect/dexscreener.py` |

## jupiter `quote`

| field | JSON type | meaning | produced by (file) |
| --- | --- | --- | --- |
| `input_mint` | string | Mint being sold, from the lookup | `src/solana_quant/collect/jupiter.py` |
| `output_mint` | string | Mint being bought, from the lookup | `src/solana_quant/collect/jupiter.py` |
| `internal_only` | boolean (always `true`) | Marks the quote as internal research data | `src/solana_quant/collect/jupiter.py` |
| `in_amount` | string (integer) | Input amount in base units, from response `inAmount` | `src/solana_quant/collect/jupiter.py` |
| `out_amount` | string (integer) | Quoted output amount in base units, from response `outAmount` | `src/solana_quant/collect/jupiter.py` |
| `fee_bps` | as received (`null` if absent) | Fee in basis points, from response `feeBps` | `src/solana_quant/collect/jupiter.py` |
| `router` | as received | Router that produced the order, from response `router`; present only when the response has it | `src/solana_quant/collect/jupiter.py` |

Jupiter quotes are internal-only: never committed, published or shared; see [docs/decisions/0002-jupiter-internal-only.md](decisions/0002-jupiter-internal-only.md).

## solana_rpc `mint_authority`

| field | JSON type | meaning | produced by (file) |
| --- | --- | --- | --- |
| `decimals` | integer | Mint decimals | `src/solana_quant/collect/solana_rpc.py` |
| `supply` | string (integer) | Total supply in base units | `src/solana_quant/collect/solana_rpc.py` |
| `mint_authority_revoked` | boolean | `true` when the mint's `mintAuthority` is null; present only when the account info has `mintAuthority` | `src/solana_quant/collect/solana_rpc.py` |
| `freeze_authority_revoked` | boolean | `true` when the mint's `freezeAuthority` is null; present only when the account info has `freezeAuthority` | `src/solana_quant/collect/solana_rpc.py` |

## helius_rpc `largest_accounts`

Each event uses the lookup mint and reports up to 20 token accounts in RPC response order.
The accounts are token accounts and may share an owner. Prepare-data counts this event as skipped.
The event supplies neither `top10_pct` nor `creator_pct`.

| field | JSON type | meaning | produced by (file) |
| --- | --- | --- | --- |
| `slot` | integer | Finalized RPC context slot | `src/solana_quant/collect/helius_rpc.py` |
| `accounts` | array of objects | Largest token accounts in response order | `src/solana_quant/collect/helius_rpc.py` |
| `accounts[].address` | string | Token account address | `src/solana_quant/collect/helius_rpc.py` |
| `accounts[].amount` | string (decimal digits) | Token balance in base units | `src/solana_quant/collect/helius_rpc.py` |
| `accounts[].decimals` | integer | Mint decimals | `src/solana_quant/collect/helius_rpc.py` |

## helius_holders `holder_snapshot`

A snapshot reports the lookup mint and uses the final response's receive time as its `known_time`.
Accounts follow the order from `getTokenLargestAccounts`. Multiple token accounts with the same
owner remain separate entries.

| field | JSON type | meaning |
| --- | --- | --- |
| `supply` | string (decimal digits) | Total mint supply in base units |
| `decimals` | integer | Mint decimals |
| `complete_list` | boolean | The largest-accounts response contained fewer than 20 entries |
| `accounts[].address` | string | Token account address |
| `accounts[].owner` | string | Owner from the parsed token account |
| `accounts[].owner_program` | string or null | Program that owns the owner account, or null if the owner account is absent |
| `accounts[].amount` | string (decimal digits) | Balance from the largest-accounts response in base units |
| `accounts[].exclusion` | string or null | Verified `pump_bonding_curve` or `pumpswap_pool`, otherwise null |
| `creator` | string or null | Coin creator pubkey decoded from excluded owner accounts. Null when no field can be decoded, decoded pubkeys disagree, or the only pubkey is all zeros |
| `creator_amount` | string (decimal digits) or null | Sum of the creator's finalized token account balances for this mint in base units. Zero for an empty account list and null when `creator` is null |
| `curve` | object or null | Decoded owner account when exactly one token account is excluded as `pump_bonding_curve` and owner data contains at least 49 bytes |
| `curve.address` | string | Bonding-curve owner address |
| `curve.virtual_token_reserves` | string (decimal digits) | Virtual base-token reserves in base units, little-endian u64 at byte 8 |
| `curve.virtual_quote_reserves` | string (decimal digits) | Virtual quote reserves in base units, little-endian u64 at byte 16 |
| `curve.real_token_reserves` | string (decimal digits) | Real base-token reserves in base units, little-endian u64 at byte 24 |
| `curve.real_quote_reserves` | string (decimal digits) | Real quote reserves in base units, little-endian u64 at byte 32 |
| `curve.complete` | boolean | Completion flag at byte 48 |
| `curve.quote_mint` | string | Base58 pubkey from bytes 83 through 114. Missing, truncated, or all-zero pubkeys default to wrapped SOL (`So11111111111111111111111111111111111111112`) |

Prepare-data computes `top10_pct = 100 × (sum of the 10 largest non-excluded amounts) / total mint supply`.
Unverified pools, lockers, and absent owner accounts count as holders. A complete list can contribute
fewer than 10 accounts. Zero supply or an incomplete list with fewer than 10 non-excluded accounts
sets the replay field to null so the gate abstains, even if an earlier snapshot supplied a number.

Prepare-data computes `creator_pct = 100 × creator_amount / supply`. Zero supply or a null
creator clears the replay field to null so the gate abstains. Older snapshots without both
creator fields omit `creator_pct` from their replay update.

For an incomplete curve with USDC quote mint (`EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`),
prepare-data computes `liquidity_usd = real_quote_reserves / 10^6`. For wrapped SOL it computes
`liquidity_usd = real_quote_reserves / 10^9 × (priceUsd / priceNative)` using the latest
DexScreener pair snapshot for the same base mint, with `pool` equal to `curve.address`, wrapped SOL
as the quote mint, and both prices finite and positive. Its `known_time` must be at or before
the holder snapshot's `known_time`, within 60 seconds inclusive. The arithmetic uses Decimal
until conversion to a JSON number. Holder snapshots omit this field when the calculation is
unavailable or a DexScreener liquidity value already exists in replay order.

## pump_feed `launch` and `migration`

A launch reports the mint and bonding curve in the event's `mint` and `pool` fields. A migration
reports the mint and destination pool. `event_time` is the transaction's UTC block time, and
`known_time` is when the transaction response arrived.

The collector pairs top-level pump invocations in `meta.logMessages` with top-level pump
instructions in transaction message order. The first instruction-name log emitted while the
top-level pump invocation is the only active stack frame supplies its name. Logs emitted by
inner invocations are ignored. The collector skips the transaction if the invocation and
instruction counts differ or if zero or multiple paired names match the feed. When exactly
one name matches, the collector uses the accounts from its paired instruction.

| field | JSON type | meaning |
| --- | --- | --- |
| `signature` | string | Finalized transaction signature |
| `slot` | integer | Transaction slot, also stored on the event |
| `block_time` | integer | RPC `blockTime` in Unix seconds |
| `instruction` | string | `Create` or `CreateV2` for launches, `Migrate` or `MigrateV2` for migrations |
| `user` | string or null | Submitting user account for launches |
| `quote_mint` | string or null | Quote asset's mint account for `MigrateV2` |

Each feed polls the latest 1,000 finalized signatures. A candidate must have a null signature error
and be unseen. It is selected when the first eight bytes of the SHA-256 digest of its UTF-8 signature,
interpreted as a big-endian unsigned integer, are divisible by the feed's sample modulus. The launch
modulus defaults to 100 and the migration modulus defaults to 1. The collector fetches selected
transactions oldest first, up to the configured cap per feed poll. The remainder stays eligible while
it is still in the signature page. Existing `pump_feed` event signatures in the output directory are
seen on startup. Within the run, successfully processed transactions are seen even if they yielded
no event. The receipt's `skipped` count tracks those transactions without an event.

A feed-level `collection_error` uses the feed address as `mint` and null for `pool`.

## Holder LP supply and Pump creation-slot bundles

A `helius_holders` snapshot includes `lp` when exactly one account is excluded as a PumpSwap
pool and its data contains the LP fields. The object contains `pool` (pool address), `lp_mint`
(LP mint address), `lp_supply` (pool-account supply), and `lp_mint_supply` (finalized SPL mint
supply). The two supply fields are raw-unit digit strings. Otherwise `lp` is null.

The `pump_bundle` source emits `bundle` events for mint lookups. The envelope uses creation block
time as `event_time` and the final response time as `known_time`. If creation is unknown,
`event_time` is the final response time. The collector uses an ascending
`getTransactionsForAddress` signatures request to locate the oldest slot, then fetches
full parsed transactions filtered to that slot.

| Field | JSON type | Meaning |
| --- | --- | --- |
| `creation_signature` | string or null | First matching successful Pump Create signature in the oldest slot |
| `slot` | integer or null | Creation transaction slot |
| `wallets` | array of strings | Sorted owners with an increase in mint balance in at least one successful creation-slot transaction, excluding the curve and verified PumpSwap pools |
| `complete` | boolean | True when creation was found and the full slot fit within the transaction cap (Helius returns a cursor even on a short final page, so the cursor is not used) |
| `requests` | integer | Number of RPC attempts for the mint, including retries and owner-account requests |

Incomplete bundle events carry an empty wallet list.

## `collection_error` (any source)

| field | JSON type | meaning | produced by (file) |
| --- | --- | --- | --- |
| `id` | string | `<run_id>:<request number>` identifying the failed request | `src/solana_quant/collect/collector.py` |
| `url` | string | Request URL | `src/solana_quant/collect/collector.py` |
| `error` | string | Failure description | `src/solana_quant/collect/collector.py` |

## prepare-data `snapshot`

Produced by `src/solana_quant/data/prepare.py` from DexScreener `pair_snapshot`, Solana RPC `mint_authority`, Helius `holder_snapshot`, and Pump `bundle` observations.

| field | JSON type | meaning | input path | produced by (file) |
| --- | --- | --- | --- | --- |
| `liquidity_usd` | number | USD liquidity for the pool or the active curve | DexScreener `liquidity.usd` or the holder curve formula above | `src/solana_quant/data/prepare.py` |
| `vol_5m` | number | 5-minute volume | Use `volume.m5` when present. For an absent key, emit 0 only when numeric `txns.m5.buys` and `txns.m5.sells` sum to 0. The 24 h pilot had 71,837 absent with zero transactions, 0 present with zero transactions, and 1,288 ambiguous absent values. [Freshness v1](experiments/2026-12-11-freshness-v1.md) | `src/solana_quant/data/prepare.py` |
| `vol_1h` | number | 1-hour volume | Use `volume.h1` when present. For an absent key, emit 0 only when numeric `txns.h1.buys` and `txns.h1.sells` sum to 0. The 24 h pilot had 55,074 absent with zero transactions, 0 present with zero transactions, and 6,243 ambiguous absent values. [Freshness v1](experiments/2026-12-11-freshness-v1.md) | `src/solana_quant/data/prepare.py` |
| `buys_5m` | number | 5-minute buy count | `buys_5m <- txns.m5.buys` | `src/solana_quant/data/prepare.py` |
| `sells_5m` | number | 5-minute sell count | `sells_5m <- txns.m5.sells` | `src/solana_quant/data/prepare.py` |
| `price_change_1h_pct` | number | 1-hour price change in percent | `price_change_1h_pct <- priceChange.h1` | `src/solana_quant/data/prepare.py` |
| `reserve_token` | number | Base-token reserve | `reserve_token <- liquidity.base` | `src/solana_quant/data/prepare.py` |
| `price_usd` | number | Price in USD (string input parsed as a number) | `price_usd <- priceUsd` | `src/solana_quant/data/prepare.py` |
| `token_age_min` | number | Pair age in minutes at the event time | `token_age_min <- (event_time in ms - pairCreatedAt) / 60000` | `src/solana_quant/data/prepare.py` |
| `reserve_quote` | number | Quote-side reserve in USD | `reserve_quote <- liquidity.usd - liquidity.base * priceUsd` | `src/solana_quant/data/prepare.py` |
| `mint_authority_revoked` | boolean | Copied from the solana_rpc payload | `mint_authority_revoked <- mint_authority_revoked` | `src/solana_quant/data/prepare.py` |
| `freeze_authority_revoked` | boolean | Copied from the solana_rpc payload | `freeze_authority_revoked <- freeze_authority_revoked` | `src/solana_quant/data/prepare.py` |
| `top10_pct` | number or null | Share of total supply held by the largest eligible accounts | `holder_snapshot` formula above | `src/solana_quant/data/prepare.py` |
| `creator_pct` | number or null | Share of total supply held by the coin creator | `holder_snapshot` formula above | `src/solana_quant/data/prepare.py` |
| `lp_locked_or_burned_pct` | number, optional | Conservative burn share | `clamp(100 * (lp_supply - lp_mint_supply) / lp_supply, 0, 100)` for positive pool LP supply | `src/solana_quant/data/prepare.py` |
| `insider_bundle_pct` | number, optional | Upper bound on creation-slot wallet holdings at the holder snapshot | `100 * upper / supply` using a complete bundle known by the holder snapshot and positive supply | `src/solana_quant/data/prepare.py` |
| `qualifying_wallets_holding` | integer, optional | Active listed wallets with a positive non-excluded listed balance | Count distinct owners at the holder snapshot's `known_time`. A partial list gives a lower bound. | `src/solana_quant/data/prepare.py` |
| `listed_wallet_sells_60m` | integer, optional | Active listed wallets whose visible balance fell within the trailing 60 minutes | Use this mint's holder snapshots by `known_time`, including both endpoints. Omit the field if a previously visible active wallet is missing from a later incomplete list. | `src/solana_quant/data/prepare.py` |

For `insider_bundle_pct`, `upper` starts with the sum of non-excluded listed balances held by
bundle wallets. For an incomplete holder list, add the smallest listed balance once per bundle
wallet with no listed account. The upper bound assumes at most one unlisted token account per
wallet. LP held in a locker receives zero credit in the LP burn share.

## Replay execution records

`manifest.json` contains the integer `decision_log_schema_version`. The current
version is 2. Earlier manifests without the field describe implicit version 1.

These fields appear in `screening.entry`, `exit_intent.execution`, and
`settlement.execution`.

| Field | JSON type | Meaning |
| --- | --- | --- |
| `fill_id` | string or null | Exact ledger fill identifier. Null when there is no fill. |
| `fee` | string or null | Exact ledger fee in quote units. Null when there is no fill. |
| `exact_qty` | string or null | Ledger quantity before display rounding. May be omitted on outcomes without a fill. |
| `exact_price` | string or null | Ledger price in quote units per token before display rounding. May be omitted on outcomes without a fill. |
| `qty`, `price` | string or null | Settlement display values, rounded to eight fractional digits using half-even rounding. Null when there is no fill. |
