# RayTrack Solana sample intelligence report

Evaluation `20260924T192620Z` · 2026-09-24T19:26:20+00:00 → 2026-09-24T19:26:30+00:00

- CAs supplied: 14 (14 unique)
- VALID mints: **14** · invalid: 0
- provider calls: {"rpc": 1, "jupiter": 1, "market": 14, "nansen": 0, "cache_hit": 0} + {"helius": 42, "deployer": 14, "errors": 0}
- production data modified: **False**
- patterns promoted: 0 · models promoted: 0 · alerts created: 0

## Which layers answered

- **holder_discovery** (phase 3): AVAILABLE — HELIUS_API_KEY is set
- **wallet_intelligence** (phase 3): UNAVAILABLE — services.wallet_ledger turns trades into money and the trades table is empty; positions, PnL and ROI are derived from it
- **nansen** (phase 4): UNAVAILABLE — NANSEN_API_KEY is not set in this environment
- **funding** (phase 5): UNAVAILABLE — funding_edges is written by the Helius webhook on the running bot; this store has no rows
- **deployer** (phase 6): UNAVAILABLE — deployments is written by the chain-wide deploy watcher on the running bot; this store has no rows
- **relationships_clusters** (phase 7): UNAVAILABLE — relationships are derived from stored trades and funding, both empty here
- **dormant_freshie_whale** (phase 8): UNAVAILABLE — these are judgements over a wallet's own trade history, which this store does not have
- **patterns** (phase 10): UNAVAILABLE — the pattern engine mines stored observations; none exist here
- **autonomous** (phase 14): UNAVAILABLE — the engine's events and investigations live on the running bot
- **outcomes** (phase 13): UNAVAILABLE — outcomes mature against market readings this store never took

## Cross-token overlap

- distinct top-20 owners across the sample: **243**
- owners appearing on MORE THAN ONE sampled token: **6**
- deployers resolved: 0 · shared: 0

> two addresses appearing on two holder lists is COMMON ACTIVITY. Calling it shared ownership, a cluster or coordination needs funding edges, timing or co-trading, and none of those tables has a row in this store

| owner | tokens | detail |
|---|---|---|
| `GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL` | 5 | HYPERCAT 3.2643%, NEARKAT 2.4783%, JUPCAT 8.1379%, CYBERLEEK 31.6875%, STONK10 6.7829% |
| `ASTyfSima4LLAdDgoFGkgqoKowG1LZFDr9fAQrg7iaJZ` | 3 | baton 3.0667%, TOAD 1.7438%, pippin 0.6908% |
| `CUsUzbVnmoVcNRW6XDcP6KeZDjfdmMKyyMMLeBh1Rcks` | 2 | HYPERCAT 2.5615%, JUPCAT 1.25% |
| `7pdd6cw8L22W8y49CeeQvSWbvPhh84yMcrhro474PNVv` | 2 | HYPERCAT 1.2076%, Clude 1.8001% |
| `4hCM8eQKryMun1worXid3Hn4FR9i87pyQuyHi4ct7bQD` | 2 | WOJAK 1.7022%, TOAD 0.8821% |
| `mP4tnNkwAtRLpSZG5CqcH3CVPJHgVw7XH3j6YRyayQP` | 2 | CHONK 0.1243%, Clude 2.3217% |

## What this sample cannot show

- **No funding intelligence.** `funding_edges` has no rows in this store, so who funded these owners is unanswerable here.
- **No Smart Money.** Nansen is unconfigured in this environment; nothing was called and nothing is claimed.
- **No deployers.** All 14 returned the same honest reason: the resolver's signature walk does not reach creation on tokens this active.
- **No outcomes.** Nothing was measured forward; every horizon is NOT_COMPUTED rather than a failure.
- **Overlap is not ownership.** Two addresses on two holder lists is COMMON ACTIVITY. Calling it a cluster needs funding, timing or co-trading evidence, and none of those tables has a row here.
