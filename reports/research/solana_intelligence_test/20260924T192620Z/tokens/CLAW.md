# CLAW — clawpump.tech

**CA** `739dnZEG4yaBWFsY8L8ZwrfhGG6dhtCSercW8Umspump`

**VALIDATION** VALID MINT · SPL Token · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $12,328,487
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $262,125
- 24H VOLUME: $535,446  (organic $63,842, score medium)
- 24H BUYS/SELLS: 3080 / 2856 · traders 1353
- HOLDERS: 3726  (source: jupiter token api v2)
- AGE: 211 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **11**
- held by those wallets: **26.16%** of supply
- in program-owned accounts (pools, vaults): **56.81%**
- Jupiter's own top-holder figure: 73.95% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 2 | `GSiqvKLVGmTJ9UzautG4vE8vT3uSEoKZp3cGzSrb6ak6` | 15.06% | 0 other sampled token(s) |
| 7 | `8QUvHb1tzFczzXVEzgBBgm4HDZYHqNjUBFqnJartSK8A` | 3.25% | 0 other sampled token(s) |
| 10 | `DvMyi7GB5FvpGv6VoKwxM6ouK4MQtQc6m7HzeGgRPSUn` | 1.10% | 0 other sampled token(s) |
| 11 | `A7PKQL3yfC9VXm8hsciAnVPZJjFoUrk9iQDpfgg4Dqts` | 1.01% | 0 other sampled token(s) |
| 12 | `BczSpDycKs2YYsGZwd5yvG1bLwppdB97TEgMoFh4PdE4` | 1.00% | 0 other sampled token(s) |
| 13 | `63cLb3CUS7HuQUqd32C9u5z1aQfgN1LPC7VD5bsCBQSz` | 0.99% | 0 other sampled token(s) |
| 14 | `8VknbL73acufE8wBre249QZ2vPZwnxc5ae8Q2dnzHvKr` | 0.95% | 0 other sampled token(s) |
| 16 | `7BruL6VCBtxewJTCWCMZRAbcdxS114ALRiUbd8VCJAdd` | 0.81% | 0 other sampled token(s) |
| 17 | `CgzAtK78rvrgi6BHa6LETqRd5iQzDtdUdtupERPNdwn3` | 0.73% | 0 other sampled token(s) |
| 18 | `H331tfnnNf9FJJwwPx7vhia9G4PLDqKrgbQmowU3K7pR` | 0.70% | 0 other sampled token(s) |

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
