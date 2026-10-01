# HYPERCAT — HYPERCAT

**CA** `7Qy2cXpdj4Fu2DUPVWdN3oogM3JSwLUV2LZaKVgVcPZh`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $1,966,969
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $84,200
- 24H VOLUME: $1,547,081  (organic $223,071, score medium)
- 24H BUYS/SELLS: 5945 / 4839 · traders 2312
- HOLDERS: 1416  (source: jupiter token api v2)
- AGE: 1 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **20**
- held by those wallets: **68.95%** of supply
- in program-owned accounts (pools, vaults): **0.00%**
- Jupiter's own top-holder figure: 56.56% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `2akZGrwTDijzNaZEqshrFD1H1EDTQWsSJ9Q4PCGgTSpa` | 40.24% | 0 other sampled token(s) |
| 2 | `2ZUQNc6qNJce9quLZRuDEuUCsp6sD6mEt97stjKKXRtA` | 3.32% | 0 other sampled token(s) |
| 3 | `GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL` | 3.26% | 4 other sampled token(s) ⚠ |
| 4 | `CUsUzbVnmoVcNRW6XDcP6KeZDjfdmMKyyMMLeBh1Rcks` | 2.56% | 1 other sampled token(s) ⚠ |
| 5 | `GdSmhYHGFjb1QRDJ3dtpbA9TYNJaqEJsZHuUxpksEKNN` | 2.23% | 0 other sampled token(s) |
| 6 | `ECxza2T3uBB38kJ18CwnKgwm9Dg9iZFQxkKyJMoMtTQ6` | 1.61% | 0 other sampled token(s) |
| 7 | `53xyZ2NGJLnwpN8Cv1CsaYWVxh3k9RevPbzQS61wUKmu` | 1.54% | 0 other sampled token(s) |
| 8 | `6DoWvrcHSvdDq7XfufMb6BtcQHCYiquv6uWreRCaN1uU` | 1.35% | 0 other sampled token(s) |
| 9 | `Hhne4aQzae3NgUheime7SQDTvFczGtkdqvQ3TGKse2Bq` | 1.28% | 0 other sampled token(s) |
| 10 | `DyBKpVqM5GTXzd9w4V2xgHan5uurKbHzbUGduz2cxAha` | 1.22% | 0 other sampled token(s) |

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
