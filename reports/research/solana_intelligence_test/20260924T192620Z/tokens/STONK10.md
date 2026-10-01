# STONK10 — Stonk10 Index

**CA** `AqoPZcUumKUBHrnfBsNtoNuneYEjoimaiWYq8GH8gpX9`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $714,352
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $69,015
- 24H VOLUME: $411,751  (organic $74,358, score medium)
- 24H BUYS/SELLS: 2956 / 2689 · traders 1064
- HOLDERS: 4016  (source: jupiter token api v2)
- AGE: 11 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **19**
- held by those wallets: **26.29%** of supply
- in program-owned accounts (pools, vaults): **9.98%**
- Jupiter's own top-holder figure: 21.00% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 2 | `GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL` | 6.78% | 4 other sampled token(s) ⚠ |
| 3 | `GNwN6RTuBV2XpGbRbYRuLMELQv8ipmpUb9nQckvBGUkT` | 2.00% | 0 other sampled token(s) |
| 4 | `2uq6smTaf3W7xs8RJkhN1ui7qs6tqmGdo9pGkiCHceJy` | 1.23% | 0 other sampled token(s) |
| 5 | `dwzws6pTseHMdAw1bANez4ogK6npsTjsRLKjkw3PteQ` | 1.22% | 0 other sampled token(s) |
| 6 | `5LdJzGhPLXXppaQMHKpaMo6b4zTLZhq2uHSa5WzPVouB` | 1.17% | 0 other sampled token(s) |
| 7 | `3Jm9BMjb9d94zoS66HbTnSmvBaV8nLj9Rmjy4XxLMoCE` | 1.15% | 0 other sampled token(s) |
| 8 | `EDNw5sq1F9zDQfvFzNK6wCzAJZho2nKaFQArhauq399v` | 1.10% | 0 other sampled token(s) |
| 9 | `5hLYAcCyZoDVkosb3LwSf1uQ3rdDwf42EfYgwLqpzz8d` | 1.07% | 0 other sampled token(s) |
| 10 | `6VLfpNXnwNyJAkzAkxXtnnzv6vgnPfBrC1Tuz3CyzrTj` | 1.04% | 0 other sampled token(s) |
| 11 | `4Hw4QR35CHmfU99MRTZPUwU6h1zzToaw5yBW2pu6BP5x` | 1.03% | 0 other sampled token(s) |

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
