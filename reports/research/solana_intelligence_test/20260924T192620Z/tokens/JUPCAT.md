# JUPCAT — Jupiter Cat

**CA** `AaEhFTX4naHSWSXz9TVe5QgLbtSLT8ZqYJGZzDDcoroh`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $498,428
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $50,239
- 24H VOLUME: $79,701  (organic $25,519, score medium)
- 24H BUYS/SELLS: 667 / 400 · traders 319
- HOLDERS: 1758  (source: jupiter token api v2)
- AGE: 18 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **19**
- held by those wallets: **39.56%** of supply
- in program-owned accounts (pools, vaults): **1.70%**
- Jupiter's own top-holder figure: 22.24% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL` | 8.14% | 4 other sampled token(s) ⚠ |
| 2 | `25kNLApuF3VoFbb9RY1UcMnbNggLfTWZzVete7gmm96R` | 4.38% | 0 other sampled token(s) |
| 3 | `cDtJU1Q1CFz4ACwu1fAAWyEkcnscoqik54czhAa1pYn` | 3.38% | 0 other sampled token(s) |
| 4 | `9c9KPezE5PQ2B1sHCrFZE5QNYVnysXizhscnXzZ4bSZZ` | 2.53% | 0 other sampled token(s) |
| 5 | `CiWLjGEPfwF7SnZNndCnUGMt5NM8hGW6bziyDBAX8cvY` | 2.00% | 0 other sampled token(s) |
| 6 | `AcKpsk3AKJR8YiTrHr2XCFZ2WV8gcM3zjgcr4P1MjHD1` | 1.81% | 0 other sampled token(s) |
| 7 | `GcyzDa66Rc1yrqjCjv7TBLRfTuiwwShMGsR6hXtGRQKF` | 1.80% | 0 other sampled token(s) |
| 8 | `4AHsS456ATFmbtuupcqj8UbCv9vntEYquq4rzRvEBsZJ` | 1.70% | 0 other sampled token(s) |
| 10 | `8nufC2qTR4D3Z7qRMb6819XHYhFcvLiGxvAaenHByLr6` | 1.65% | 0 other sampled token(s) |
| 11 | `D4Y6zht1VGKQ2PgGLPZM4iszNANsZv9tVZrrVgb44kAZ` | 1.54% | 0 other sampled token(s) |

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
