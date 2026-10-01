# baton — baton

**CA** `Hg5Ja55T5wESq4vyFoiVCMeHXtGyVA69X2UHq8hgpump`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $1,187,660
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $158,726
- 24H VOLUME: $670,931  (organic $56,060, score medium)
- 24H BUYS/SELLS: 3802 / 3200 · traders 1382
- HOLDERS: 10600  (source: jupiter token api v2)
- AGE: 14 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **18**
- held by those wallets: **24.44%** of supply
- in program-owned accounts (pools, vaults): **8.54%**
- Jupiter's own top-holder figure: 15.63% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 2 | `ASTyfSima4LLAdDgoFGkgqoKowG1LZFDr9fAQrg7iaJZ` | 3.07% | 2 other sampled token(s) ⚠ |
| 3 | `2GtmuqG31LuuWQmKzeK72YjH5iALPkJycuQaEQGsFzLw` | 2.75% | 0 other sampled token(s) |
| 4 | `9dbcLC76Cr32kkSt2ayEzkYxxptwtkyAnSYNUsnnzK8A` | 2.03% | 0 other sampled token(s) |
| 5 | `7y4t9NKPcg6dN3uBgyaDmDHsfedEiNhaCEZZ2y7j5Dc5` | 1.99% | 0 other sampled token(s) |
| 6 | `ACTbvbNm5qTLuofNRPxFPMtHAAtdH1CtzhCZatYHy831` | 1.83% | 0 other sampled token(s) |
| 7 | `CLcWBYQR35ogPcpsLnXYEZZW2a75fqhFoxr6EWduWqcZ` | 1.31% | 0 other sampled token(s) |
| 8 | `MTWazEsbPPei3XPAcJzD1n3VpUeNinGYid4UVPx7FtY` | 1.26% | 0 other sampled token(s) |
| 9 | `6Fueu5M3YSMpTgwKhAs4fHHVi5rzkxTgtE9BxpRiCRNW` | 1.17% | 0 other sampled token(s) |
| 11 | `8deJ9xeUvXSJwicYptA9mHsU2rN2pDx37KWzkDkEXhU6` | 1.16% | 0 other sampled token(s) |
| 12 | `7FY2BV5CDivd1i3K86HbRXXzmyRArUZ2bjB9DZb7Vqq3` | 1.14% | 0 other sampled token(s) |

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
