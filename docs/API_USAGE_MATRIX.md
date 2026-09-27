# API usage matrix (specification section 65)

Generated from the source, not from memory. Re-run the audit script to
refresh it.

**The rule this obeys:** an endpoint with no frontend call is *not*
dead. Telegram commands, workers and other routes are callers too, so
backend call sites are searched as well and anything with no caller at
all is `UNKNOWN` -- never `UNUSED`. Do not delete on this file alone.

- **218 endpoints** across 7 routers
- **134 frontend call sites**, 108 distinct paths

| Classification | Count | Meaning |
|---|---|---|
| `USED_PRIMARY` | 105 | called from a page in primary navigation |
| `USED_ADVANCED` | 23 | called only from an advanced/deep page |
| `USED_BY_TELEGRAM_ONLY` | 1 | no frontend caller; reached from commands/audit |
| `USED_INTERNAL` | 16 | no frontend caller; another backend module calls it |
| `UNKNOWN` | 73 | no caller found anywhere -- investigate before touching |

## Per router

| Router | Endpoints | Primary | Advanced | Telegram | Internal | Unknown |
|---|---|---|---|---|---|---|
| `dashboard/agent_api.py` | 6 | 2 | 3 | 0 | 0 | 1 |
| `dashboard/api.py` | 119 | 79 | 3 | 0 | 5 | 32 |
| `dashboard/autonomous_api.py` | 14 | 4 | 4 | 0 | 1 | 5 |
| `dashboard/learning_api.py` | 39 | 7 | 9 | 0 | 2 | 21 |
| `dashboard/nansen_api.py` | 6 | 1 | 1 | 0 | 0 | 4 |
| `dashboard/ops_api.py` | 18 | 6 | 1 | 1 | 4 | 6 |
| `dashboard/patterns_api.py` | 16 | 6 | 2 | 0 | 4 | 4 |

## UNKNOWN (73)

| Method | Endpoint | Defined in |
|---|---|---|
| `GET` | `/admin/api/agent/tools` | `agent_api.py` |
| `GET` | `/admin/api/autonomous/engine` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/entities` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/watchers/{watcher_id}` | `autonomous_api.py` |
| `POST` | `/admin/api/autonomous/watchers/{watcher_id}/pause` | `autonomous_api.py` |
| `POST` | `/admin/api/autonomous/watchers/{watcher_id}/resume` | `autonomous_api.py` |
| `GET` | `/admin/api/deployments/deployer/{chain}/{address}` | `api.py` |
| `GET` | `/admin/api/deployments/export` | `api.py` |
| `GET` | `/admin/api/deployments/rich` | `api.py` |
| `GET` | `/admin/api/deployments/settings/{chat_id}` | `api.py` |
| `POST` | `/admin/api/deployments/settings/{chat_id}` | `api.py` |
| `GET` | `/admin/api/discovery/runs/{run_id}/wallets` | `api.py` |
| `GET` | `/admin/api/discovery/vocabulary` | `api.py` |
| `GET` | `/admin/api/discovery/wallets/{chain}/{address}/runs` | `api.py` |
| `GET` | `/admin/api/intel/alpha` | `api.py` |
| `POST` | `/admin/api/intel/compare` | `api.py` |
| `GET` | `/admin/api/intel/deployments/diagnose` | `api.py` |
| `GET` | `/admin/api/intel/dormant/highlights` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/capture` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/discovery` | `api.py` |
| `POST` | `/admin/api/intel/wallets/{chain}/{address}/label` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/observations` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/origin` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/performance` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/timeline` | `api.py` |
| `POST` | `/admin/api/jobs/refresh-profile` | `api.py` |
| `GET` | `/admin/api/learning/benchmark` | `learning_api.py` |
| `GET` | `/admin/api/learning/case` | `learning_api.py` |
| `GET` | `/admin/api/learning/case/benchmark` | `learning_api.py` |
| `POST` | `/admin/api/learning/cases/import` | `learning_api.py` |
| `POST` | `/admin/api/learning/cases/run` | `learning_api.py` |
| `GET` | `/admin/api/learning/example` | `learning_api.py` |
| `GET` | `/admin/api/learning/examples` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/approve` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/build-dataset` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/drift` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/drift` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/gates` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/readiness` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/reject` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/replay` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/replays` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/retire` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/rollback` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/shadow` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/step` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/validate` | `learning_api.py` |
| `GET` | `/admin/api/nansen/caselab/plan` | `nansen_api.py` |
| `POST` | `/admin/api/nansen/caselab/run` | `nansen_api.py` |
| `GET` | `/admin/api/nansen/reconciliations` | `nansen_api.py` |
| `GET` | `/admin/api/nansen/subject` | `nansen_api.py` |
| `GET` | `/admin/api/ops/incidents` | `ops_api.py` |
| `POST` | `/admin/api/ops/incidents/ack` | `ops_api.py` |
| `POST` | `/admin/api/ops/notifications/preset` | `ops_api.py` |
| `POST` | `/admin/api/ops/qa/run` | `ops_api.py` |
| `POST` | `/admin/api/ops/repairs/retry` | `ops_api.py` |
| `GET` | `/admin/api/ops/workers` | `ops_api.py` |
| `GET` | `/admin/api/patterns/archetypes` | `patterns_api.py` |
| `POST` | `/admin/api/patterns/repair/funding-flags` | `patterns_api.py` |
| `POST` | `/admin/api/patterns/repair/relationships` | `patterns_api.py` |
| `POST` | `/admin/api/patterns/validate` | `patterns_api.py` |
| `GET` | `/admin/api/tracking/vocabulary` | `api.py` |
| `POST` | `/admin/api/tracking/{tracking_id}/pause` | `api.py` |
| `POST` | `/admin/api/tracking/{tracking_id}/resume` | `api.py` |
| `POST` | `/admin/api/tracking/{tracking_id}/stop` | `api.py` |
| `POST` | `/admin/api/tracking/{tracking_id}/test` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence/activity` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence/replay` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence/tokens` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence/trades` | `api.py` |
| `POST` | `/admin/api/watches/stop` | `api.py` |
| `GET` | `/admin/api/watches/{mint}` | `api.py` |

## USED_INTERNAL (16)

| Method | Endpoint | Defined in |
|---|---|---|
| `GET` | `/admin/api/autonomous/relationships` | `autonomous_api.py` |
| `POST` | `/admin/api/learning/lab/request-review` | `learning_api.py` |
| `POST` | `/admin/api/learning/lab/train` | `learning_api.py` |
| `POST` | `/admin/api/ops/notifications/sync` | `ops_api.py` |
| `GET` | `/admin/api/ops/qa` | `ops_api.py` |
| `GET` | `/admin/api/ops/qa/jobs` | `ops_api.py` |
| `POST` | `/admin/api/ops/qa/jobs/result` | `ops_api.py` |
| `POST` | `/admin/api/patterns/promote` | `patterns_api.py` |
| `POST` | `/admin/api/patterns/retire` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/similar` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/versions` | `patterns_api.py` |
| `GET` | `/admin/api/scans/history` | `api.py` |
| `GET` | `/admin/api/tracking/{tracking_id}/checks` | `api.py` |
| `GET` | `/admin/api/wallets` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}` | `api.py` |
| `POST` | `/admin/api/watches/stop-all` | `api.py` |

## USED_BY_TELEGRAM_ONLY (1)

| Method | Endpoint | Defined in |
|---|---|---|
| `POST` | `/admin/api/ops/notifications/destinations/pause` | `ops_api.py` |

## USED_ADVANCED (23)

| Method | Endpoint | Defined in |
|---|---|---|
| `POST` | `/admin/api/agent/investigate` | `agent_api.py` |
| `GET` | `/admin/api/agent/investigation` | `agent_api.py` |
| `GET` | `/admin/api/agent/investigations` | `agent_api.py` |
| `GET` | `/admin/api/autonomous/events` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/investigations` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/investigations/{investigation_id}` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/watchers` | `autonomous_api.py` |
| `GET` | `/admin/api/database` | `api.py` |
| `GET` | `/admin/api/intel/health` | `api.py` |
| `GET` | `/admin/api/learning/dataset` | `learning_api.py` |
| `GET` | `/admin/api/learning/datasets` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/model` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/promotions` | `learning_api.py` |
| `GET` | `/admin/api/learning/models` | `learning_api.py` |
| `GET` | `/admin/api/learning/predictions` | `learning_api.py` |
| `GET` | `/admin/api/learning/scan` | `learning_api.py` |
| `GET` | `/admin/api/learning/validation` | `learning_api.py` |
| `GET` | `/admin/api/nansen/usage` | `nansen_api.py` |
| `GET` | `/admin/api/ops/repairs` | `ops_api.py` |
| `GET` | `/admin/api/patterns/foundation` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/lab` | `patterns_api.py` |
| `GET` | `/admin/api/tracking/health` | `api.py` |

## USED_PRIMARY (105)

| Method | Endpoint | Defined in |
|---|---|---|
| `GET` | `/admin/api/activity` | `api.py` |
| `GET` | `/admin/api/agent/health` | `agent_api.py` |
| `GET` | `/admin/api/agent/outcomes` | `agent_api.py` |
| `GET` | `/admin/api/alerts` | `api.py` |
| `GET` | `/admin/api/alerts/series` | `api.py` |
| `GET` | `/admin/api/alerts/types` | `api.py` |
| `GET` | `/admin/api/alerts/{alert_id}` | `api.py` |
| `GET` | `/admin/api/alerts/{alert_id}/outcome` | `api.py` |
| `GET` | `/admin/api/api-usage` | `api.py` |
| `GET` | `/admin/api/auth/check` | `api.py` |
| `GET` | `/admin/api/autonomous/health` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/outcomes` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/overview` | `autonomous_api.py` |
| `GET` | `/admin/api/autonomous/signals` | `autonomous_api.py` |
| `GET` | `/admin/api/command` | `api.py` |
| `GET` | `/admin/api/deployments` | `api.py` |
| `GET` | `/admin/api/deployments/alerts` | `api.py` |
| `GET` | `/admin/api/deployments/detail/{chain}/{token}` | `api.py` |
| `GET` | `/admin/api/deployments/funnel` | `api.py` |
| `GET` | `/admin/api/deployments/launchpads` | `api.py` |
| `GET` | `/admin/api/deployments/launchpads/{key}` | `api.py` |
| `GET` | `/admin/api/deployments/rules` | `api.py` |
| `GET` | `/admin/api/deployments/stages` | `api.py` |
| `GET` | `/admin/api/deployments/vocabulary` | `api.py` |
| `GET` | `/admin/api/discovery/contracts` | `api.py` |
| `GET` | `/admin/api/discovery/runs` | `api.py` |
| `POST` | `/admin/api/discovery/runs` | `api.py` |
| `GET` | `/admin/api/discovery/runs/{run_id}` | `api.py` |
| `GET` | `/admin/api/discovery/runs/{run_id}/records` | `api.py` |
| `GET` | `/admin/api/discovery/wallets` | `api.py` |
| `GET` | `/admin/api/health` | `api.py` |
| `POST` | `/admin/api/intel/bulk/status` | `api.py` |
| `GET` | `/admin/api/intel/candidates` | `api.py` |
| `GET` | `/admin/api/intel/counts` | `api.py` |
| `GET` | `/admin/api/intel/coverage` | `api.py` |
| `GET` | `/admin/api/intel/deployments/queue` | `api.py` |
| `GET` | `/admin/api/intel/dormant` | `api.py` |
| `GET` | `/admin/api/intel/dormant/cohorts` | `api.py` |
| `GET` | `/admin/api/intel/dormant/export` | `api.py` |
| `GET` | `/admin/api/intel/export` | `api.py` |
| `GET` | `/admin/api/intel/rankings` | `api.py` |
| `GET` | `/admin/api/intel/rankings/{kind}` | `api.py` |
| `GET` | `/admin/api/intel/rankings/{kind}/export` | `api.py` |
| `GET` | `/admin/api/intel/tokens/{chain}/{token}/export` | `api.py` |
| `GET` | `/admin/api/intel/tokens/{chain}/{token}/wallets` | `api.py` |
| `GET` | `/admin/api/intel/top-wallets` | `api.py` |
| `GET` | `/admin/api/intel/tracking/health` | `api.py` |
| `GET` | `/admin/api/intel/tracking/vocabulary` | `api.py` |
| `GET` | `/admin/api/intel/wallets` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/coverage` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/export` | `api.py` |
| `POST` | `/admin/api/intel/wallets/{chain}/{address}/status` | `api.py` |
| `GET` | `/admin/api/intel/wallets/{chain}/{address}/tracking` | `api.py` |
| `POST` | `/admin/api/intel/wallets/{chain}/{address}/tracking` | `api.py` |
| `POST` | `/admin/api/intel/wallets/{chain}/{address}/watcher` | `api.py` |
| `GET` | `/admin/api/intel/watchers` | `api.py` |
| `GET` | `/admin/api/intelligence` | `api.py` |
| `GET` | `/admin/api/learning/axes` | `learning_api.py` |
| `GET` | `/admin/api/learning/cases` | `learning_api.py` |
| `GET` | `/admin/api/learning/coverage` | `learning_api.py` |
| `GET` | `/admin/api/learning/lab/candidates` | `learning_api.py` |
| `GET` | `/admin/api/learning/outcomes` | `learning_api.py` |
| `GET` | `/admin/api/learning/overview` | `learning_api.py` |
| `GET` | `/admin/api/learning/scans` | `learning_api.py` |
| `GET` | `/admin/api/nansen/health` | `nansen_api.py` |
| `GET` | `/admin/api/ops/coverage` | `ops_api.py` |
| `GET` | `/admin/api/ops/notifications` | `ops_api.py` |
| `GET` | `/admin/api/ops/notifications/deliveries` | `ops_api.py` |
| `GET` | `/admin/api/ops/notifications/preview` | `ops_api.py` |
| `POST` | `/admin/api/ops/notifications/routes` | `ops_api.py` |
| `GET` | `/admin/api/ops/overview` | `ops_api.py` |
| `GET` | `/admin/api/overview` | `api.py` |
| `GET` | `/admin/api/patterns/anomalies` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/candidates` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/cases` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/detail` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/health` | `patterns_api.py` |
| `GET` | `/admin/api/patterns/overview` | `patterns_api.py` |
| `GET` | `/admin/api/performance` | `api.py` |
| `GET` | `/admin/api/performance/score` | `api.py` |
| `GET` | `/admin/api/providers` | `api.py` |
| `GET` | `/admin/api/rooms` | `api.py` |
| `GET` | `/admin/api/scans` | `api.py` |
| `GET` | `/admin/api/scans/detail` | `api.py` |
| `GET` | `/admin/api/search` | `api.py` |
| `GET` | `/admin/api/signals` | `api.py` |
| `GET` | `/admin/api/signals/recent` | `api.py` |
| `GET` | `/admin/api/tokens` | `api.py` |
| `GET` | `/admin/api/tokens/{chain}/{token}` | `api.py` |
| `DELETE` | `/admin/api/tokens/{chain}/{token}/tracking` | `api.py` |
| `GET` | `/admin/api/tokens/{chain}/{token}/tracking` | `api.py` |
| `PATCH` | `/admin/api/tokens/{chain}/{token}/tracking` | `api.py` |
| `POST` | `/admin/api/tokens/{chain}/{token}/tracking` | `api.py` |
| `GET` | `/admin/api/tracking` | `api.py` |
| `GET` | `/admin/api/users` | `api.py` |
| `GET` | `/admin/api/users/{telegram_id}` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/backfill` | `api.py` |
| `POST` | `/admin/api/wallets/{chain}/{address}/backfill` | `api.py` |
| `POST` | `/admin/api/wallets/{chain}/{address}/holdings/refresh` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/intelligence/outcomes` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/outcomes` | `api.py` |
| `GET` | `/admin/api/wallets/{chain}/{address}/pnl` | `api.py` |
| `GET` | `/admin/api/watches` | `api.py` |
| `POST` | `/admin/api/watches/start` | `api.py` |
