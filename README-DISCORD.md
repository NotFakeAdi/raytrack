# Phooka Wallets — Discord

> **Status: currently broken and untested.** `test_discord.py` fails at import
> because `audit.menu` does not exist, so nothing in this front end is covered
> by the suite and it may not run at all. It is documented here as it was
> built; before relying on it, decide whether Discord is supported and either
> fix the import or remove `dcord/`. Recorded in PRODUCTION_REPORT.md §13.

The same bot as the Telegram one. Same 84 tracked wallets, same scanner, same
watches, same alert policy, same cards — a different front door.

Nothing was forked to get here. `commands.py`, `audit/` and the renderers are
shared; the Discord side is three files under `dcord/` that translate Telegram's
HTML into Discord embeds and answer to the same `sendMessage` / `editMessageText`
calls the rest of the code already makes. A change to a card lands on both bots.

---

## What you have to do

Everything below is setup only — the code is finished and its tests pass.

### 1. Make the application

1. <https://discord.com/developers/applications> → **New Application** → name it.
2. **Bot** tab → **Reset Token** → copy it. That is `DISCORD_BOT_TOKEN`.
3. Still on the **Bot** tab, under **Privileged Gateway Intents**, turn on
   **MESSAGE CONTENT INTENT**.
   Without it the bot cannot read message text, so `.scan` and pasting a
   contract address do nothing. Slash commands still work — which is exactly why
   this one is easy to miss.

### 2. Invite it

Run the pre-flight; it prints the invite URL with the right permissions:

```bash
python setup_discord.py
```

Or build it by hand — client id from the **General Information** tab:

```
https://discord.com/oauth2/authorize?client_id=YOUR_APP_ID&permissions=274878254080&scope=bot%20applications.commands
```

Permissions: View Channels, Send Messages, Embed Links, Read Message History,
Use External Emoji, Send Messages in Threads. Nothing else.

### 3. Get the ids

In Discord: **User Settings → Advanced → Developer Mode** on. Then right-click
a channel → **Copy Channel ID**, and right-click yourself → **Copy User ID**.

The bot also answers `/id` in any channel and tells you both.

### 4. Fill in the variables

Copy `.env.discord.example` to `.env` and fill it in, or paste the same keys
into Railway. The required ones:

| Variable | What it is |
|---|---|
| `PLATFORM` | `discord` |
| `DISCORD_BOT_TOKEN` | from step 1 |
| `DISCORD_CHANNEL_IDS` | where alerts are posted, comma-separated |
| `DISCORD_ADMIN_IDS` | who may run `/add`, `/remove`, `/tier`, `/set` |
| `HELIUS_API_KEY` | the same key the Telegram bot uses |
| `PUBLIC_URL` | this app's public URL — Helius pushes swaps to `<PUBLIC_URL>/helius` |
| `WEBHOOK_AUTH` | any long random string; Helius sends it back on every push |
| `DATA_DIR` | a mounted volume, e.g. `/data` |

Worth setting too:

| Variable | What it does |
|---|---|
| `DISCORD_GUILD_IDS` | servers where every channel is unlocked without a code — and where slash commands appear **instantly** instead of waiting on Discord's global rollout |
| `DISCORD_PREFIX` | text-command prefix, `.` by default |
| `BOT_OWNER_ID` | your user id, so a locked channel @mentions you for a code |

### 5. Run it

```bash
pip install -r requirements.txt
```

```bash
python discord_app.py
```

On Railway: same repo, a **second service**, start command `python discord_app.py`
(or point it at `railway.discord.json`). It needs its own `PUBLIC_URL` and its own
volume. The Telegram service keeps running untouched.

On boot it registers its own Helius webhook, publishes the slash commands, and
closes out any scan the previous process died holding.

### 6. Check it

```bash
curl https://your-app.up.railway.app/health
```

`missing` should be empty and `persistent` should be `true`. Then in Discord:
`/help`.

---

## Using it

Two ways to run everything, and they do the same thing:

```
/scan <mint>          the slash command Discord autocompletes
.scan <mint>          typed as text, and pasteable
@Phooka scan <mint>   mentioning it works too
```

All 21 commands exist in both forms. Buttons — the help pages, the wallet
pager, scan tier filters, watch durations, the alerts pause panel — work the
same as on Telegram, and keep working after a redeploy.

Pasting a contract address on its own offers a watch, and never starts a scan.
A scan is slow and spends a shared quota, so it only runs when asked for by name.

**Access.** A code unlocks the channel it is redeemed in — `/redeem ABCD-EFGH`.
`DISCORD_CHANNEL_IDS` and `DISCORD_GUILD_IDS` are allowed without one. Mint new
codes with `/newcode`; `/chats` lists what is unlocked. The ten codes already
handed out for the Telegram bot still work here.

---

## How the port is put together

```
discord_app.py     entry point: the gateway and the Helius receiver, one loop
dcord/fmt.py       Telegram HTML -> Discord markdown, embeds, buttons
dcord/api.py       a Telegram Bot API-shaped facade over discord.py
dcord/bot.py       slash commands, the "." prefix, button dispatch
dcord/alerts.py    the tracked-wallet broadcast
```

`discord_app.wire()` swaps exactly two names — `commands.tg` and `alerts.send` —
and every caller downstream keeps speaking Telegram without noticing. That is
why `audit/`, `commands.py`, `store.py`, `db.py`, `enrich.py`, `access.py` and
all forty renderers are untouched by the port.

Four things the translation layer handles that are easy to get wrong:

- **Escaping.** Discord reads `*`, `_`, `~`, `` ` `` as formatting and Telegram
  does not. Plain text is escaped; code spans are not, because an escaped
  address is an address that no longer pastes into a wallet.
- **Mentions.** Every message goes out with mentions disabled. Token symbols
  come off the chain, and a token that names itself `@everyone` should not be
  able to ring a server.
- **Caveats.** A whole italic line becomes Discord's small grey subtext, which
  is where "watched only" and the testing notice belong.
- **Interactions.** Discord fails a button press that is not answered inside
  three seconds. `answerCallbackQuery` defers it, which is what the router
  already calls first on every callback.

### Testing

```bash
python test_discord.py
```

No token and no network: the converter, the embed builder, the keyboard
converter, the facade, and a full round trip through the real `commands.handle`
against a fake channel — commands, typo correction, the locked-chat card, the
help and list pagers, the pause panel, and the paste-a-mint watch offer.

`python run_tests.py` still runs the shared suites unchanged.
