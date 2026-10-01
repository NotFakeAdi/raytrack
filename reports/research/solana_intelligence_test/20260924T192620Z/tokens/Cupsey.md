# Cupsey — Cupsey

**CA** `6NwarBvDkXhByqVp2Qkq5i9XbtA2B3Bwe8SWGu9vpump`

**VALIDATION** VALID MINT · SPL Token · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $6,246,756
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $245,800
- 24H VOLUME: $98,040  (organic $12,505, score medium)
- 24H BUYS/SELLS: 555 / 599 · traders 355
- HOLDERS: 12883  (source: jupiter token api v2)
- AGE: 247 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **19**
- held by those wallets: **40.72%** of supply
- in program-owned accounts (pools, vaults): **3.46%**
- Jupiter's own top-holder figure: 32.91% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `ATp2cipw8TgLVGWQXGyV3pURUDfg6sVkVEkvPxRnB8BM` | 16.84% | 0 other sampled token(s) |
| 2 | `6DtEedWf9Wk5hA7Xth82Eq441yf5DA4aGLqaQAVfDokm` | 4.00% | 0 other sampled token(s) |
| 4 | `GV6UUmNxz2RpKxmNAPadYKb7uQpszwqQAu3qLJxVdC52` | 2.50% | 0 other sampled token(s) |
| 5 | `3fHdjLkZQrJGrpEFPDDDowi4D51jvHJb1nZ9Hp3hm185` | 2.02% | 0 other sampled token(s) |
| 6 | `7QZGS7MQ4S6hRmE8iXoFTXgQ2hXVUCho2ZhgeWvLNPZT` | 2.00% | 0 other sampled token(s) |
| 7 | `EiR8rrmcuA9ux7ZMNbhKsKFCnEWktc9YGUnBhJMPtAQK` | 1.50% | 0 other sampled token(s) |
| 8 | `FryCLQonMXmfEZSMpvs6pCcFmfeK3roJYFDPVtpQPrWz` | 1.03% | 0 other sampled token(s) |
| 9 | `9gfYFwnoDMFqDjcMnAAX3JCow68dXRqySjrjjZeNyKqb` | 1.01% | 0 other sampled token(s) |
| 10 | `D9uxiKBtBX1iuMq8uQP7eLjdCZZ8gRG5fgUU8fjpPrHE` | 1.00% | 0 other sampled token(s) |
| 11 | `5cUJF5VpGxnyKymeZhWFUtcfFX4zGdL82LuZ5zVBBGVS` | 1.00% | 0 other sampled token(s) |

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
