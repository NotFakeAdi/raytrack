# pippin — Pippin

**CA** `Dfh5DzRgSvvCFDoYc2ciTkMrbDfRKybA4SoFbPmApump`

**VALIDATION** VALID MINT · SPL Token · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $19,241,495
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $2,191,127
- 24H VOLUME: $423,942  (organic $3,258, score medium)
- 24H BUYS/SELLS: 2938 / 2392 · traders 626
- HOLDERS: 48191  (source: jupiter token api v2)
- AGE: 683 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **20**
- held by those wallets: **80.02%** of supply
- in program-owned accounts (pools, vaults): **0.00%**
- Jupiter's own top-holder figure: 31.33% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `u6PJ8DtQuPFnfmwHbGFULQ4u4EgjDiyYKjVEsynXq2w` | 27.56% | 0 other sampled token(s) |
| 2 | `5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1` | 11.24% | 0 other sampled token(s) |
| 3 | `9ZPsRWGkukYeWg2Z7eZ8NaTBZ1DSuBUVzLcGQWZgE4Y4` | 10.78% | 0 other sampled token(s) |
| 4 | `4QuB7hY3H512CLG1orbVrA7HTeXbBYCPxBpNfQ6gs5ru` | 7.90% | 0 other sampled token(s) |
| 5 | `28RWPC6XPxSxUVjd27KiNRtcHVxKtd6cjms7eBcxiqdV` | 4.27% | 0 other sampled token(s) |
| 6 | `5PAhQiYdLBd6SVdjzBQDxUAEFyDdF5ExNPQfcscnPRj5` | 3.18% | 0 other sampled token(s) |
| 7 | `44P5Ct5JkPz76Rs2K6juC65zXMpFRDrHatxcASJ4Dyra` | 2.30% | 0 other sampled token(s) |
| 8 | `G5tj6pUqxhQhoLqYpCifyJsZBTkw1zhWQR9UcRxEWsxZ` | 2.24% | 0 other sampled token(s) |
| 9 | `C3Rbp6t4H6TNQ3hxQnQGu5WPHmeRcE87Rve66WZNDDw` | 1.19% | 0 other sampled token(s) |
| 10 | `C4B4XFxWrhsedA2TTcwZDVqa4vZ3f4jigySkvPbn5qMA` | 1.03% | 0 other sampled token(s) |

## Deployer

- **UNKNOWN** — history deeper than 4000 signatures; creation not reached
- This is a limitation of the Solana resolver, not a finding about the token. It walks back signature history and stops; a token with heavy activity buries its own creation.

## Layers that could not answer

- **wallet_intelligence** — UNAVAILABLE: services.wallet_ledger turns trades into money and the trades table is empty; positions, PnL and ROI are derived from it
- **nansen** — UNAVAILABLE: NANSEN_API_KEY is not set in this environment
- **funding** — UNAVAILABLE: funding_edges is written by the Helius webhook on the running bot; this store has no rows
- **deployer** — UNAVAILABLE: deployments is written by the chain-wide deploy watcher on the running bot; this store has no rows
- **relationships_clusters** — UNAVAILABLE: relationships are derived from stored trades and funding, both empty here
- **dormant_freshie_whale** — UNAVAILABLE: these are judgements over a wallet's own trade history, which this store does not have
- **patterns** — UNAVAILABLE: the pattern engine mines stored observations; none exist here
- **autonomous** — UNAVAILABLE: the engine's events and investigations live on the running bot
- **outcomes** — UNAVAILABLE: outcomes mature against market readings this store never took

## What RayTrack does not know about this token

- ATH market cap and drawdown: no canonical supply-aware method
- who is SELLING: needs the trade ledger, which is empty here
- funding sources of these holders: `funding_edges` is empty
- whether any holder is Smart Money: Nansen is not configured in this environment
- holder counts beyond the top 20: `getTokenLargestAccounts` caps there
