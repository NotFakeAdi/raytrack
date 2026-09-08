# RayTrack

A Telegram bot that watches tokens on **Solana, Ethereum, Base, BNB Chain and
Robinhood Chain**, alerts on three kinds of buyer (dormant, freshie, whale),
audits tokens and wallets on demand, and tracks a set of known wallets
continuously.

Since Phase 5 it also keeps a durable history of every alert and grades its own
signals, computes deterministic wallet intelligence, and ships an admin
dashboard. Full detail is in **[PRODUCTION_REPORT.md](PRODUCTION_REPORT.md)**;
the working notes a contributor needs are in
**[CLAUDE.md](CLAUDE.md)**.

## What runs where

| | |
|---|---|
| Bot | FastAPI on Railway, deployed from `main` |
| Store | PostgreSQL when `DATABASE_URL` is set, SQLite otherwise |
| Dashboard | React + TypeScript + Vite, `dashboard/web`, talks only to FastAPI |
| Health | `GET /health` — release, store, explorers, indexes, API usage |

## Chain support, honestly

| | Prices | Buys | Dormant | Freshie | Whale | `/scan` |
|---|---|---|---|---|---|---|
| Solana | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Ethereum | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Base | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| BNB Chain | ✅ | ✅ | ❌ | ❌ | ⚠️ floor | ❌ |
| Robinhood | ✅ | ✅ | ❌ | ❌ | ⚠️ floor | ❌ |

BNB and Robinhood have no free indexed explorer, so wallet history cannot be
read there. Those signals are **not offered** rather than guessed at, and the
cards say so. Run `PYTHONPATH=. python validate_chains.py` to see what every
chain can do right now.

## Environment

Required: `TELEGRAM_BOT_TOKEN`, `HELIUS_API_KEY`, `TELEGRAM_ADMIN_ID`,
`TELEGRAM_CHAT_IDS`, `PUBLIC_URL`.
Optional: `GMGN_API_KEY` (Solana trader records), `DATABASE_URL` (Postgres;
falls back to SQLite), `ANTHROPIC_API_KEY` (alert explanations; entirely
optional), `ADMIN_API_TOKEN` (**dashboard is off without it**),
`BLOCKSCOUT_API_KEY`, `DATA_DIR` (mount a volume, or state is lost on deploy).

Per-chain overrides: `<CHAIN>_RPC_URL`, `<CHAIN>_SCAN_URL`.

## Running the tests

```bash
python tests.py            # 178 tests, 2035 checks, no network, no keys
PYTHONPATH=. python validate_chains.py   # live capability probe
```

## Dashboard

```bash
cd dashboard/web && npm install && npm run dev
```

Set `ADMIN_API_TOKEN` on the bot, open `/admin`, paste the same token. It is
held for the tab only; the server checks it on every request and refuses with
503 when the variable is unset.

---

------|-----------|
| A (28) | every buy at or above `MIN_BUY_SOL` (default 1.0 SOL) |
| B (56) | silent alone — surfaces only inside a conviction cluster |
| Cluster | ≥2 distinct wallets buying one mint within 30 min |
| Escalation | a cluster re-alerts once when it reaches 4 wallets |
| Cooldown | 45 min per token, so one runner can't spam the channel |

Expected volume at defaults: **~180–200 alerts/day**. Raise `MIN_BUY_SOL` to
2.0 for ~100/day, or set `CLUSTER_MIN_WALLETS=3` and lower `MIN_BUY_SOL` if you
want conviction-only.

---

## 1. Telegram bot (2 min)

1. Message [@BotFather](https://t.me/BotFather) → `/newbot` → copy the token.
2. Send your new bot any message.
3. Get your chat id:
   `https://api.telegram.org/bot<TOKEN>/getUpdates` → read `result[0].message.chat.id`.

Keep the token out of git. It goes in Railway's env vars (step 3).

## 2. Push to GitHub

```bash
cd raytrack
git init && git add . && git commit -m "RayTrack"
gh repo create raytrack --private --source=. --push
```

`.gitignore` already excludes `.env` and `*.db`.

## 3. Deploy on Railway

1. [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub repo**.
2. **Variables** → add:

   ```
   HELIUS_API_KEY=<your helius key>
   TELEGRAM_BOT_TOKEN=<botfather token>
   TELEGRAM_CHAT_IDS=<group id>,<your dm id>
   TELEGRAM_ADMIN_IDS=<your user id>
   TELEGRAM_WEBHOOK_SECRET=<random string>
   WEBHOOK_AUTH=<another random string>
   PUBLIC_URL=https://<your-app>.up.railway.app
   DATA_DIR=/data
   ```

3. **Settings → Networking → Generate Domain**, then paste that domain into
   `PUBLIC_URL` and redeploy.
4. Check `https://<domain>/health` → `{"ok":true,"wallets":84,"a_tier":28}`.

> Railway's free tier sleeps idle services. Enable a paid hobby plan or a
> keep-alive ping — a sleeping service silently drops webhooks.

## 4. Register the webhook

Locally, with `.env` filled in from `.env.example`:

```bash
python register_webhook.py   # Helius -> /helius  (transaction stream)
python setup_telegram.py     # Telegram -> /telegram + publishes the command menu
```

`register_webhook.py` prints the webhook id and address count;
`setup_telegram.py` registers the command menu (it works even before deploying,
though commands only respond once the app is live). Re-run whenever `PUBLIC_URL` or
`wallets.json` changes. If Helius rejects the address count, your plan caps
below 84 — shard across two webhooks or track A-tier only (28).

## 5. Weekly re-score

The tier list is a snapshot. Wallets go dormant, get drained, stop performing.
`rescore.py` re-runs the full grading over all 1,524 addresses in
`universe.json`, rewrites `wallets.json`, refreshes the webhook, and Telegrams
you a diff of what changed.

Dry run first (changes nothing):

```bash
python rescore.py --dry-run
```

On Railway: **New Service → same repo → Settings → Cron Schedule**
`0 6 * * 1` (Mondays 06:00 UTC), start command:

```
python rescore.py
```

Takes ~20–40 min for 1,524 wallets.

---

## Bot commands

Alerts broadcast to every chat in `TELEGRAM_CHAT_IDS` (your supergroup and your
DM). Read-only commands work for anyone in those chats; managing the wallet list
requires being listed in `TELEGRAM_ADMIN_IDS`.

| Command | What it does |
|---|---|
| `/status` | tracked counts, 24h swaps and alerts, mute state |
| `/list [a\|b]` | tracked wallets, 12 per page with ◀ ▶ buttons |
| `/top [a\|b]` | most profitable tracked wallets, same paging |
| `/wallet <address>` | stats for a tracked wallet |
| `/check <address>` | grade **any** wallet live from chain, then offers `/add` |
| `/settings` | current thresholds |
| `/id` | this chat's id and your user id |
| `/help` | command reference |

Admin only:

| Command | What it does |
|---|---|
| `/add <address> [A\|B]` | track a wallet and re-sync the Helius webhook |
| `/remove <address>` | stop tracking and re-sync |
| `/tier <address> <A\|B>` | move between tiers |
| `/set <key> <value>` | tune a threshold live, no redeploy |
| `/mute [minutes]` | pause alerts (default 60) |
| `/unmute` | resume |

`/set` keys: `min_buy_sol`, `min_sell_sol`, `alert_a_sells`,
`cluster_window_min`, `cluster_min_wallets`, `cluster_min_sol`,
`token_cooldown_min`, `cluster_escalate_at`. Changes persist in
`settings.json` and survive restarts.

**Reading the numbers:** `profit` is realised SOL (buys vs sells on positions
already closed), `wins` is the share of completed trades that made money, and
`trades` counts completed round trips. Open positions are excluded, so a wallet
still holding a winner reads low.

Addresses are always printed in full on their own line — Telegram copies exactly
what is inside a code span, so a shortened address would copy the ellipsis.

`/check` is the useful one day to day — paste any address you see mentioned and
it grades it against the same rules used for the original triage: realized SOL
PnL, win rate over closed positions, airdrop share, dormancy.

## Persistence — read this before deploying

Railway's filesystem is **ephemeral**. Without a volume, anything `/add` or
`/set` writes is lost on the next redeploy and the bot silently reverts to the
wallet list baked into the repo.

Fix it in Railway: **Settings → Volumes → New Volume**, mount path `/data`, then
set `DATA_DIR=/data`. On first boot the seed `wallets.json` is copied there, and
every later edit persists.

The SQLite alert state (`raytrack.db`) also lives in `DATA_DIR`. Losing it is
harmless — it only holds dedup and cluster windows and rebuilds in ~30 minutes.

## Local development

```bash
pip install -r requirements.txt
cp .env.example .env      # fill it in
uvicorn app:app --reload --port 8000
```

Tests (no Telegram or public endpoint needed):

```bash
python run_tests.py
```

Or individually:

```bash
python test_parse.py     # parser vs. real Helius payloads
python test_policy.py    # cooldown, escalation, tier gating, dust filter
python test_commands.py  # commands, auth, persistence, mute
python test_e2e.py       # full webhook -> alert path, prints messages
```

`test_parse.py` and `test_e2e.py` need `HELIUS_API_KEY` set.

## Files

| File | Purpose |
|------|---------|
| `app.py` | webhook receiver, parsing, alert decisions |
| `config.py` | env-driven settings and thresholds |
| `db.py` | SQLite: dedup, cluster windows, cooldowns |
| `alerts.py` | Telegram formatting and delivery |
| `enrich.py` | token metadata, price, trade deeplinks |
| `register_webhook.py` | create/update the Helius webhook |
| `rescore.py` | weekly re-triage + diff notification |
| `store.py` | wallet CRUD, persisted to `DATA_DIR` |
| `commands.py` | Telegram command handling |
| `setup_telegram.py` | Telegram webhook + command menu |
| `run_tests.py` | runs every suite |
| `wallets.json` | seed list of tracked wallets |
| `universe.json` | all 1,524 candidates, re-scanned weekly |

## Endpoints

- `GET /health` — liveness, wallet counts
- `GET /stats` — events and alerts in the last 24h, active policy
- `POST /helius` — transaction sink (auth via `WEBHOOK_AUTH` header)
- `POST /telegram` — command and button sink (auth via `TELEGRAM_WEBHOOK_SECRET`)

Page buttons edit the message in place. Telegram only delivers button presses
when `callback_query` is in `allowed_updates`, which `setup_telegram.py` sets —
re-run it if buttons ever stop responding.

## Notes

- Alerts carry **Jupiter / Photon / BullX / DexScreener** buttons. The bot holds
  no keys and never trades — you approve everything.
- Quote currencies (wSOL, USDC, USDT, mSOL, jitoSOL, JLP) are excluded from
  signals; otherwise every alert would be "someone bought SOL".
- Failed transactions are ignored.
- PnL shown per wallet is *realized* SOL from closed positions, measured at
  triage time.
