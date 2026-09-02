# RayTrack

Telegram alerts for 84 on-chain-verified Solana wallets (28 A-tier, 56 B-tier),
fed by Helius webhooks.

**Alert policy**

| Tier | Behaviour |
|------|-----------|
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
   TELEGRAM_CHAT_ID=<your chat id>
   WEBHOOK_AUTH=<any long random string>
   PUBLIC_URL=https://<your-app>.up.railway.app
   ```

3. **Settings → Networking → Generate Domain**, then paste that domain into
   `PUBLIC_URL` and redeploy.
4. Check `https://<domain>/health` → `{"ok":true,"wallets":84,"a_tier":28}`.

> Railway's free tier sleeps idle services. Enable a paid hobby plan or a
> keep-alive ping — a sleeping service silently drops webhooks.

## 4. Register the webhook

Locally, with `.env` filled in from `.env.example`:

```bash
python register_webhook.py
```

Prints the webhook id and address count. Re-run whenever `PUBLIC_URL` or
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

## Local development

```bash
pip install -r requirements.txt
cp .env.example .env      # fill it in
uvicorn app:app --reload --port 8000
```

Tests (no Telegram or public endpoint needed):

```bash
python test_parse.py    # parser vs. real Helius payloads
python test_policy.py   # cooldown, escalation, tier gating, dust filter
python test_e2e.py      # full webhook -> alert path, prints messages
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
| `wallets.json` | the 84 tracked wallets with their stats |
| `universe.json` | all 1,524 candidates, re-scanned weekly |

## Endpoints

- `GET /health` — liveness, wallet counts
- `GET /stats` — events and alerts in the last 24h, active policy
- `POST /helius` — webhook sink (auth via `WEBHOOK_AUTH` header)

## Notes

- Alerts carry **Jupiter / Photon / BullX / DexScreener** buttons. The bot holds
  no keys and never trades — you approve everything.
- Quote currencies (wSOL, USDC, USDT, mSOL, jitoSOL, JLP) are excluded from
  signals; otherwise every alert would be "someone bought SOL".
- Failed transactions are ignored.
- PnL shown per wallet is *realized* SOL from closed positions, measured at
  triage time.
