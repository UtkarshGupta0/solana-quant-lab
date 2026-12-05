# pump.fun programs: verified facts (2026-12-05)

Source: official repository pump-fun/pump-public-docs at commit e244b35ba70864c029411e81ed1bbd4dee4d2926, files
`idl/pump.json`, `idl/pump_amm.json`, `docs/PUMP_PROGRAM_README.md`. Live checks: 3 read-only Helius calls on
2026-12-05 for one pilot mint (`4qWMuGL8ue6wThd9txVVm3yZjq5vJhGFWE4aaVjjpump`).

- Program IDs (IDL `address`): pump (bonding curve) `6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P`; PumpSwap AMM
  `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`.
- Each coin has a bonding curve account, PDA of `["bonding-curve", mint]` under the pump program (README). It holds
  the coin in an associated token account whose owner is the bonding curve account.
- Account discriminators (first 8 bytes): `BondingCurve` `[23, 183, 248, 55, 96, 216, 172, 96]`; PumpSwap `Pool`
  `[241, 154, 109, 4, 17, 177, 109, 188]`.
- `BondingCurve` fields in order: `virtual_token_reserves` u64, `virtual_quote_reserves` u64,
  `real_token_reserves` u64, `real_quote_reserves` u64, `token_total_supply` u64, `complete` bool, `creator` pubkey,
  then later fields. The README says fields were appended by upgrades, so older accounts are shorter.
- PumpSwap `Pool` fields in order: `pool_bump` u8, `index` u16, `creator` pubkey, `base_mint` pubkey, `quote_mint`
  pubkey, `lp_mint` pubkey, `pool_base_token_account` pubkey, `pool_quote_token_account` pubkey, `lp_supply` u64,
  `coin_creator` pubkey, then later fields.
- The collector reads `BondingCurve.creator` from `data[49:81]` and `Pool.coin_creator` from
  `data[211:243]`. These zero-based slices include the 8-byte account discriminator in the offset.
- Live chain for the pilot mint: the largest token account (958309117425880 raw units, 6 decimals) is a Token-2022
  account for the mint; its owner `6f4bPVZ2sFXio4kox99y23oxhbLYhuJbxpkqFBu7LKxc` is a 207-byte account owned by the
  pump program, i.e. the bonding curve.
- Not verified here: Raydium or other AMM pools and lockers.
- Live check of the `BondingCurve.creator` offset (2026-12-05): for mint
  `JDcTgkyPgrdDbJkAhoM2Hw1Z5mwSAuDPh4NgJnUjpump`, `helius_holders` decoded creator
  `Cm19SGBFQQ21A1N8ZHH7YQTPNBNCKv3Ed4easotYZ6hv`. The mint's oldest transaction (found by paging
  `getSignaturesForAddress`) invokes the pump program and is paid and signed by that same address together with the
  mint keypair. Three other pilot mints had more than 6000 signatures, so their creation transactions were not reached.
- `docs/PUMP_PROGRAM_README.md` (same commit) defines `BondingCurve.creator` as "the address the coin's creator fees
  accrue to", and notes that `create` may be submitted by a different `user` than the `creator`. `creator_pct`
  therefore measures the creator-fee address's holdings, which normally but not necessarily is the original creator.
- Trailing `BondingCurve` fields missing from older (shorter) accounts read as `0` / `false` / `Pubkey::default()`.
  After `creator` (bytes 49..81) come `is_mayhem_mode` (81), `is_cashback_coin` (82) and `quote_mint` (83..115);
  `quote_mint` is `Pubkey::default()` for SOL-paired coins, and USDC or another mint otherwise. Reserves are raw
  units of the quote asset (lamports for SOL).

## PumpSwap LP supply

The PumpSwap IDL layout places `lp_mint` at bytes `[107:139]` and `lp_supply` at
`[203:211]` as a little-endian u64, with zero-based offsets including the discriminator.
The pool field tracks LP issued through pool operations. The finalized SPL LP mint supply,
returned as the raw `getTokenSupply` amount, reflects outstanding LP. External burns reduce
that mint supply without reducing the pool's tracked LP supply. LP held in a locker remains
outstanding. The collector requires at least 211 pool-account bytes before reading these fields.

## Launch and migration discovery

The feed addresses were provided in the collector specification. They were selected by their pump
account roles, the mint authority used by the create instructions and the withdraw authority used by
the migration instructions. Polling signatures for those accounts scopes discovery to transactions
referencing the corresponding authority.

| Feed | Authority | Address |
| --- | --- | --- |
| Launch | Mint authority | `TSLvdd1pWpHVjahSpsvCXUbgwsL3JAcvokwaKt1eokM` |
| Migration | Withdraw authority | `39azUYFWPz3VHgKCf3VChUwbpURdCHRxjWVowf5jUJjg` |

Zero-based indices in the top-level pump instruction accounts, from `idl/pump.json`:

| IDL instruction | Log name | Mint | Bonding curve or pool | User | Quote mint |
| --- | --- | --- | --- | --- | --- |
| `create` | `Create` | 0 | 2 (bonding curve) | 7 | |
| `create_v2` | `CreateV2` | 0 | 2 (bonding curve) | 5 | |
| `migrate` | `Migrate` | 2 | 9 (pool) | | |
| `migrate_v2` | `MigrateV2` | 2 | 10 (pool) | | 3 |

The IDL also includes `set_creator` and `migrate_bonding_curve_creator`. These instructions can change
`BondingCurve.creator` after creation.
