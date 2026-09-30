# What the radar can filter on, and what it cannot

Every bound a preset offers, what answers it, and what it would cost to
add the ones that are missing. Written because the obvious next request is
a field this bot does not hold, and "why is that not there" deserves an
answer better than silence.

**The rule this table exists to keep:** a filter on a number nothing can
supply matches nothing for ever while looking like a screen that works.
That is the "checkbox that cannot fire must not exist" rule from
`services.md`, and the radar has already paid for it once — the first
three presets in the Phase 8 brief all set a holder floor, the feed had no
holder count, and all three matched nothing while looking like a radar
that was running and finding nothing interesting.

## The universe

`from_deployments()` reads `deployments` — the launches the deployment
watcher already wrote, chain-wide, **for free**, because they are our own
rows. That is the single most important cost decision in the module: the
first stage of the funnel is an indexed read of our own table, not a
provider listing per pass.

Two fields are enriched from other tables we already own, batched once per
pass rather than once per candidate:

| Enrichment | From | Query cost |
|---|---|---|
| `holders` | `tokens.holder_count` | one `IN (...)` per pass |
| `dev_sold` | `deployments.deployer` + `trades` | one `IN (...)` per pass |

## What a preset can bound today

| Bound | Reads | Fires? |
|---|---|---|
| `min_age_sec` / `max_age_sec` | `deployed_at`, else `detected_at` | **yes**, always |
| `min_mc` / `max_mc` | `fdv_usd` | **yes**, where the feed priced it |
| `min_liquidity` / `max_liquidity` | `liq_usd` | **yes**, where the feed priced it |
| `min_holders` / `max_holders` | `tokens.holder_count` | **partly** — only for tokens this bot has audited; NULL for the rest, and a missing field is a reject |
| `dev_sold` | a sell by `deployer` in `trades` | **partly** — only where we have seen the deployer's trades |
| `chain` | `deployments.chain` | **yes** |
| `dex` (launchpad) | `factory`, else `source` | **yes** |
| `min_volume` | nothing | **no** — see below |

`fdv_usd` is fully diluted value, which is **not** the same number as a
market cap. It is mapped to `mc` because that is the bound's name; a
threshold set on one is being applied to the other, and that is worth
knowing before trusting it.

## What it cannot bound, and why

### Fees paid
Not stored, anywhere, on any chain. It is not on the deployment row and
not derivable from `trades` — a trade records what the wallet paid for the
token, not the protocol or priority fee paid to land it.

**To add it:** a per-token provider read, which is exactly the
provider-spray the funnel exists to prevent. It would have to run *after*
the cheap filter, on the handful of candidates that survive, as a second
stage — not as a bound in the filter itself.

### CTO (community takeover)
Not stored and not derivable. "The dev abandoned it and the community took
it over" is a social fact — it lives in a Telegram channel or a site
banner, not in chain data. The nearest thing this bot can actually see is
`dev_sold`, which answers a narrower question honestly: did the deployer
sell.

**To add it:** a labelling source, and then it would be somebody else's
claim rather than an observation — which makes it a label to display, not
a filter to trust.

### 24h volume
`market_for` returns `volume24h`, so the number exists — but it costs one
provider call per token, and the universe is the whole day's launches.
`min_volume` stays on the preset because it is correct the moment a free
source carries it, and `run_once` names any preset that rejected
everything for want of it.

**To add it:** the same second-stage shape as fees — enrich the survivors,
not the universe.

## The shape any of these would take

    universe (free)  ->  cheap filter  ->  survivors  ->  [enrich here]  ->  escalate

Anything needing a provider call belongs in the fourth box, bounded by how
many candidates survived the third. Putting it in the second turns opening
the radar into a bill.
