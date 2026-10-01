# CHONK — Honky Chonk Beardonkadonk⁣⁣

**CA** `LajaWASvTidvX9u6PbrhYCK1yFGYRjrFJi1WCoG4Pas`

**VALIDATION** VALID MINT · SPL Token · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: UNKNOWN
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $0
- 24H VOLUME: $10,753,732  (organic UNKNOWN, score low)
- 24H BUYS/SELLS: 10352 / 6609 · traders 3511
- HOLDERS: 10  (source: jupiter token api v2)
- AGE: 0 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **16**
- held by those wallets: **50.10%** of supply
- in program-owned accounts (pools, vaults): **49.90%**
- Jupiter's own top-holder figure: 100.00% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `62qc2CNXwrYqQScmEdiZFFAnJR262PxWEuNQtxfafNgV` | 49.90% | 0 other sampled token(s) |
| 3 | `mP4tnNkwAtRLpSZG5CqcH3CVPJHgVw7XH3j6YRyayQP` | 0.12% | 1 other sampled token(s) ⚠ |
| 4 | `8N4QDR8m54PuV2KgHSu39QRHrNooNEK667hBeKVokZoc` | 0.08% | 0 other sampled token(s) |
| 5 | `27HFmP7ccLadGswvQfvea4o3juLw75cPF4V6jWpHM3MX` | 0.00% | 0 other sampled token(s) |
| 8 | `kiwiC4pg5mC4N5AhpXc4Av3V6oV7Sn2p3CqB7NeHbJJ` | 0.00% | 0 other sampled token(s) |
| 10 | `Fs9RN3wAsuJKPbTmtX5eek1bhW5krNH8RkQxkFAtgNfR` | 0.00% | 0 other sampled token(s) |
| 11 | `4xDsmeTWPNjgSVSS1VTfzFq3iHZhp77ffPkAmkZkdu71` | 0.00% | 0 other sampled token(s) |
| 12 | `6LXutJvKUw8Q5ue2gCgKHQdAN4suWW8awzFVC6XCguFx` | 0.00% | 0 other sampled token(s) |
| 13 | `3LoAYHuSd7Gh8d7RTFnhvYtiTiefdZ5ByamU42vkzd76` | 0.00% | 0 other sampled token(s) |
| 14 | `GGztQqQ6pCPaJQnNpXBgELr5cs3WwDakRbh1iEMzjgSJ` | 0.00% | 0 other sampled token(s) |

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
