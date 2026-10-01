# PURR — Hypurr

**CA** `8RNUw4N655VSrZKuhGdywhbSMDTrheguFPfxbpE2NZHQ`

**VALIDATION** VALID MINT · Token-2022 · decimals 9 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $7,578,050
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $260,021
- 24H VOLUME: $1,503,450  (organic $177,251, score high)
- 24H BUYS/SELLS: 5459 / 4514 · traders 1673
- HOLDERS: 13934  (source: jupiter token api v2)
- AGE: 35 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **19**
- held by those wallets: **33.82%** of supply
- in program-owned accounts (pools, vaults): **2.97%**
- Jupiter's own top-holder figure: 26.05% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `Beqv6dzTcjV2eodo8RRXCiCcnSYrS1vkQKhfqwHXqeit` | 5.88% | 0 other sampled token(s) |
| 2 | `EFAmoHKE5YekcoJHtLBenfGjcRQeG18T1ngBUxGwBsie` | 4.12% | 0 other sampled token(s) |
| 3 | `Hn5gVKAApv69t5HX7Q77uX7o5ayhEwArgYx7kukMLVGn` | 3.87% | 0 other sampled token(s) |
| 4 | `J2iegTG1JetVeYjpCmdeh2tTCMANB1ZDRiGCf24SmgHH` | 3.22% | 0 other sampled token(s) |
| 5 | `35QSEZdfRDboUayim6Ai4qL4qeTjVwYHdn2cY736PCbe` | 3.09% | 0 other sampled token(s) |
| 7 | `AHgfahqfdE4BgiPPRTGtaMtqxN7pyB1t8b6tvzVpo1Rt` | 1.38% | 0 other sampled token(s) |
| 8 | `DmopudSGaQQenK4cW5NgmHUsexMB3sEJNn6n1EfLKs28` | 1.33% | 0 other sampled token(s) |
| 9 | `9HZ185PU9Ri2RHoT5SBh6N8rzpZqZmVogxDioumyUfyy` | 1.08% | 0 other sampled token(s) |
| 10 | `FVZcX64KuR4xjZjSstbjHLusbz7WQrszSryDWZgVGTVk` | 1.05% | 0 other sampled token(s) |
| 11 | `5rCFQAK87FesXP1Gnhn66gwPUNZfXtyMJaCtj1ikgBni` | 1.04% | 0 other sampled token(s) |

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
