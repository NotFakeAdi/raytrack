# TOAD — The Toad Pepe

**CA** `A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump`

**VALIDATION** VALID MINT · Token-2022 · decimals 6 · verified by Solana RPC getMultipleAccounts

## Market

- CURRENT MC: $2,667,522
- ATH MC: **UNAVAILABLE** — no canonical supply-aware ATH method exists in this repository, and inferring market cap from an ATH price needs the supply AT that moment
- CURRENT / ATH: **UNAVAILABLE**
- LIQUIDITY: $207,353
- 24H VOLUME: $198,156  (organic $42,436, score medium)
- 24H BUYS/SELLS: 1187 / 1064 · traders 632
- HOLDERS: 19231  (source: jupiter token api v2)
- AGE: 47 days · first pool UNKNOWN
- MINT AUTHORITY: null/revoked · FREEZE: null/revoked (source: solana rpc getMultipleAccounts)

## Holders (top-20 token accounts, owners resolved)

- wallet holders in the top 20: **16**
- held by those wallets: **31.03%** of supply
- in program-owned accounts (pools, vaults): **11.27%**
- Jupiter's own top-holder figure: 24.87% — a DIFFERENT measure; where it disagrees with the line above, both are shown rather than one chosen

| # | owner | % of supply | also holds |
|---|---|---|---|
| 1 | `FuP8dYQytaThMh9Fg2XNd1Z1eNHxMHW92kVUfWf3TnmD` | 13.12% | 0 other sampled token(s) |
| 4 | `iPL8pmLV5pazCdpXPaXskhwGAPBY6WdqAG12jWMeDw6` | 1.76% | 0 other sampled token(s) |
| 5 | `ASTyfSima4LLAdDgoFGkgqoKowG1LZFDr9fAQrg7iaJZ` | 1.74% | 2 other sampled token(s) ⚠ |
| 6 | `CTqTnVXfvaf11i9rKL1aLF4qxCMiadcUvqqjh5SsPHG8` | 1.70% | 0 other sampled token(s) |
| 7 | `FZ8pXNZLxGNiyhMXgzS2ZeMzkxiFYse16WVS8XoJeBeZ` | 1.57% | 0 other sampled token(s) |
| 8 | `81udE5bwnLWve8GNj7bcHVqp8Ga9wbWJPpHWfB3zEmmz` | 1.25% | 0 other sampled token(s) |
| 10 | `A45Jt4C5MgLBJxHePLNBV1SwsCPXoS9vUxohEHLkFZMd` | 1.10% | 0 other sampled token(s) |
| 11 | `CzfAiLneZznC1BYJbExkqFdDPG174mHpdVwjvUgPBhPY` | 1.09% | 0 other sampled token(s) |
| 12 | `S3jxksrmTCpCXqPVwEwzrURoBEjz3hRQS98FxMHD5ju` | 1.06% | 0 other sampled token(s) |
| 13 | `HgqoySvmEQApUvynwZ5zL8oHi8seZnFqFLsc2EVWXFeH` | 1.04% | 0 other sampled token(s) |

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
