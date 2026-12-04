# Solana JSON-RPC: verified facts (2026-12-05)

Source: official docs, read from their source repository because solana.com returned HTTP 429 to every page
fetch. Repository solana-foundation/solana-com at commit a489f06fb5a4dac74fa16d0dd5417c12a92766b8, files
`apps/docs/content/docs/en/rpc/http/{getaccountinfo,gettokensupply,gettokenlargestaccounts}.mdx` and
`apps/docs/content/docs/en/references/clusters.mdx`. Live checks: 3 read-only POSTs to the public mainnet endpoint
on 2026-12-05 (USDC mint, chosen as a well-known mint, not as a research subject).

## Public mainnet endpoint
- URL `https://api.mainnet.solana.com` (docs; the live check used it).
- Documented limits per IP: 100 requests / 10 s; 40 requests / 10 s for a single RPC method; 40 concurrent
  connections; 40 connections / 10 s; 100 MB data / 30 s. "Subject to change without prior notice".
- Docs: public endpoints "are not intended for production applications". This lab is research-only and
  low-volume, so it stays far below these limits; it is not a production service.
- HTTP 403 means the IP is blocked; HTTP 429 means rate-limited, with a Retry-After header.

## getAccountInfo (verified live, HTTP 200)
- params: [pubkey, {"encoding": "jsonParsed", "commitment": "finalized"}].
- For an SPL Token mint, `result.value.data` is `{program: "spl-token", parsed: {type: "mint", info: {...}}, space}`.
  `info` held `mintAuthority`, `freezeAuthority` (base58 strings), `decimals`, `supply` (string), `isInitialized`.
- A revoked authority appears as JSON null: live check of the wrapped SOL mint (So111...112) returned
  `"mintAuthority": null, "freezeAuthority": null`. An absent key is not confirmed to mean revoked; treat it as
  missing evidence. Not verified: Token-2022 output (`program` is documented to identify
  the parser; the value for Token-2022 was not observed).
- If no parser exists the node falls back to `[data, "base64"]`; treat that as missing evidence.

## getTokenSupply (verified live, HTTP 200)
- `result.value` = {amount (string, base units), decimals, uiAmount, uiAmountString}.

## getTokenLargestAccounts: NOT AVAILABLE on public endpoints
- Docs warning: the public mainnet, devnet and testnet endpoints turn this method off and answer HTTP 429 "Too many
  requests for a specific RPC call", which waiting does not clear. Live check confirmed: JSON-RPC error 429 with
  that message, HTTP 429.
- When available it returns the 20 largest token accounts (token accounts, not owner wallets).
- Consequence: top10_pct and creator_pct cannot be computed from the public endpoint. They stay missing (the
  screener rejects on missing evidence) unless the owner later approves a keyed RPC provider.
