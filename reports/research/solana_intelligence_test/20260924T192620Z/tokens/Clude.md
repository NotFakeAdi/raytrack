# Clude — CLUDE

**CA** `AWGCDT2gd8JadbYbYyZy1iKxfWokPNgrEQoU24zUpump`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $792,577
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $70,881
- 24H VOLUME: $69,147  (organic $8,832, score medium)
- 24H BUYS/SELLS: 251 / 287 · traders 156
- HOLDERS: 3604  (source: jupiter token api v2)
- AGE: 212 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **17**
- held by those wallets: **36.52%** of supply
- in program-owned accounts (pools, vaults): **26.18%**
- Jupiter's own top-holder figure: 39.70% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 4 | `CA1HYUXZXKc7CasRGpQotMM9RiYJbVuPJq3n8Ar9oQZb` | 5.07% | 0 other sampled token(s) |
| 5 | `GFDVVq2e1JUqHquzX6z8pm34iXz2pE2K9WaDcZKuDSqC` | 3.55% | 0 other sampled token(s) |
| 6 | `34CyZFfaYHNtJhZksH6VbXa282uEUqumfXuNdptGffY7` | 2.54% | 0 other sampled token(s) |
| 7 | `3p6pMXQ3tFF13taVRvbSTeY52TZV75dP2Y34J656MsMQ` | 2.50% | 0 other sampled token(s) |
| 8 | `mP4tnNkwAtRLpSZG5CqcH3CVPJHgVw7XH3j6YRyayQP` | 2.32% | 1 other sampled token(s) ⚠ |
| 9 | `9igEyPWysUYTu7wM7k1fhpT4344pt2UM7Ww4PY62PHSz` | 2.19% | 0 other sampled token(s) |
| 10 | `8BbGqGfMNVHPxEwc9DrhDq5wCZcEnYoyBLvYcLJbZAEL` | 2.16% | 0 other sampled token(s) |
| 11 | `mDR91ufq4S2uSHa9E2PYL7xg4LwcQXaQFP7YK864a1z` | 2.06% | 0 other sampled token(s) |
| 12 | `GM8XerXoDr95bqtugiom7uq9qowr8y4jGeYydKmHMKGa` | 2.00% | 0 other sampled token(s) |
| 13 | `98yZb1gN73thnyYyryAxULCFtzPt3DS5juyrARgigtsV` | 1.81% | 0 other sampled token(s) |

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
