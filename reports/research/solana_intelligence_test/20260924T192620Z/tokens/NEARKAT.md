# NEARKAT — NearKat

**CA** `6UtY9iTZMQQ5QZVrbzFnNaJntV7oySm9k97mvwnuZcxr`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $8,623,811
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $490,890
- 24H VOLUME: $979,523  (organic $209,198, score high)
- 24H BUYS/SELLS: 2542 / 2276 · traders 1218
- HOLDERS: 7284  (source: jupiter token api v2)
- AGE: 17 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **20**
- held by those wallets: **30.26%** of supply
- in program-owned accounts (pools, vaults): **0.00%**
- Jupiter's own top-holder figure: 17.96% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `8twsWnstwn2MvWiZNaLBYzQjaeo16mNmn4y29zYWwQuS` | 2.82% | 0 other sampled token(s) |
| 2 | `8BWxMy6NxhfNnvqQJtBiLuqeEZmHExtXQRcpJME6G6P6` | 2.54% | 0 other sampled token(s) |
| 3 | `GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL` | 2.48% | 4 other sampled token(s) ⚠ |
| 4 | `Ei1dmgYK1av31iuQHzpTx4e7vAg5nXxA9mE7x1Gr34Ao` | 2.13% | 0 other sampled token(s) |
| 5 | `8HS1ZzhGszR4jGP92EhqDJjF4Z3fmA41jiePSvnZXWK6` | 2.01% | 0 other sampled token(s) |
| 6 | `47hGpFXAkbWFtfpeAo4Hr2KcxAWVpaUH5ojAbwzzxobN` | 1.57% | 0 other sampled token(s) |
| 7 | `AVHR6Zedgq5qGPaAZYf9dfS4hHXed17NSh3t5ShNPkzA` | 1.53% | 0 other sampled token(s) |
| 8 | `3HEfkkmaAyfn4tn3pXhk6ZXkapArNki52kJ6F5oYbDWq` | 1.46% | 0 other sampled token(s) |
| 9 | `GdpB8fL9oMaUjFPp7w3vsyu43MGr6PcwioRGyURMcE9Z` | 1.35% | 0 other sampled token(s) |
| 10 | `EE6rJJU53BqgrT4vRexKUSLPK4zHJakUjKXwL6MH7TDL` | 1.28% | 0 other sampled token(s) |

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
