---
paths:
  - "intel/deploy*.py"
  - "intel/launchpads.py"
  - "services/deploy_*.py"
  - "data/deploy_store.py"
  - "deployintel_menu.py"
  - "dashboard/web/src/pages/Deployments.tsx"
  - "dashboard/web/src/pages/DeploymentDetail.tsx"
  - "dashboard/web/src/pages/LaunchpadDetail.tsx"
---

# Deployment intelligence

New launches on all five chains, their deployer, and whether to alert.
The pipeline's own design notes are the docstrings of
`services/deploy_intel.py` and `services/deploy_mints.py`. Read those first.

- **Cheap stages come before expensive ones.** DETECT → FILTER (free) →
  RESOLVE → ENRICH → SIGNAL. Solana alone produces about 55,000 new pools a
  day, and only a handful may ever reach an enrichment call. Filtering runs
  BEFORE deployer resolution on purpose. The per-poll enrichment ceiling is
  a budget, so don't raise it without cutting the per-candidate cost.
- **Neither detection source covers every deployment.** `deploy_feed`
  watches new POOLS (`source="gt_new_pools"`). `deploy_mints` watches first
  mints (`source="rpc_first_mint"`), which catches a token with no pool but
  misses a contract that never mints. `source` travels on every row, so
  never describe either as complete coverage.
- **The deployer comes from the chain, not an explorer.** The route is the
  token's oldest log, then that transaction's `from`. Measured 2026-09-10,
  it resolved 15 of 15 tokens across all five chains. Blockscout's creator
  field resolved 1 of 10 on Base: factory deploys return 200 with null.
- **BNB and Robinhood can name a deployer but can never read its wallet.**
  They have no explorer, so there is no worth, dormancy or funding trace, and
  wealth triggers cannot fire there. The card says so. Don't default those
  fields to zero.
- **Deferred work is reported as pending,** never fabricated and never
  shown as absent. The alert goes out on cheap evidence.
- **Copy buttons are Telegram `copy_text`** (Bot API 7.11). `callback_data`
  cannot reach a clipboard.
