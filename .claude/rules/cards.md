---
paths:
  - "audit/render.py"
  - "audit/command.py"
  - "commands.py"
  - "alerts.py"
  - "broadcast.py"
  - "helpmenu.py"
  - "tracked.py"
  - "flaglist.py"
  - "intro.py"
  - "announce.py"
  - "discord_app.py"
  - "dcord/**/*.py"
---

# Cards, Telegram and Discord output

Every user-facing string, and how a card reaches Telegram intact.

**Never slice a card to fit.** `"\n".join(L)[:CAP]` looks like a safety net and
is a live bug. Telegram parses the HTML, so a cut landing inside a tag makes it
reject the **whole message** — the card does not arrive short, it does not
arrive at all, and from the outside that is a dead button. Reported as "$ZCAT
dormant list won't open" and "showed 12, didn't go forward after 7". Measured
2026-09-07: twelve dormant rows come to **4096 characters exactly**, leaving 74
opening tags against 73 closing ones; nine rows came to 3166 and were fine. So
it breaks at a row count nobody would think to test, and only for the busiest
tokens — the ones most worth opening. `render.fit()` is the only way a card may
end now, and it drops whole lines and says how many.

**`_span_short` already existed in render.py.** A second definition of that
name silently won at import and printed "25920m 0s" where the card wanted
"18d" — no error, no clue. The new one is `_gap_words`.

`audit/render.py` imports nothing from `intel/`, `ai/` or `data/`: the
payload carries everything a card needs (`MIN_GRADED` rides in
`quality["trading"]["min_graded"]`). See `.claude/rules/intel.md`.
The dormancy reclassification (RE-ENTRY / INFREQUENT TRADER / ACTIVE
ROTATOR) reads the assessment's own `headline`; the vocabulary lives in
`intel/dormancy.py`.

### Tracked wallets are per person (`.154`)

`personal.py` owns manual wallet tracking, keyed `chat_id:user_id`. Never read
`store.all()` (the old 89-wallet registry) to decide who tracks what, who is
alerted, or what the Helius webhook streams: `personal.tracked_addresses()` is
the webhook set and `personal.recipients(wallet, ts=)` is the audience. **A
group list lives in the group (`.176`, the owner's decision):** `/add`,
`/remove` and `/trackedwallets` answer in the chat they were typed in, the
list card is edited in place there, and a group list's alerts post to that
group (`deliver_to` = the chat). It is still ONE person's list: every `tw|`
button carries its owner (`tw|scope|action|arg|check|owner`), and a member
pressing someone else's card gets their own list as a new message -- the
owner's card is never edited by another member. Every wallet alert goes through
`alerts.deliver`, which claims `db.notifications` (dedup on event_id) and
records why anything was suppressed. `/list` and `/top` are admin-only.

### Coordination (`.155`)

`audit/coordination.py` is pure and reads scan holders only. VERIFIED is
always 0 with `verified_why` (no bundle-proof source is read); BUNDLE-LIKE
needs a shared non-service funder in the slot window; a bare same-slot group
is COORDINATED ACTIVITY; a funding cluster from one scan is at most POSSIBLE
CLUSTER. The service list is `audit/known_services.py` -- `intel/funding.py`
imports it; never add a second list, and never add an address from volume.

### The card format (`.181`)

Every card reads at a glance: sections open with `render.sec(icon, TITLE,
scope)`, every fact is one row -- label plain, VALUE bold (`render.kv`), a
missing value is a short italic reason (`render.miss`), never a bold label
beside an italic value (reported: "I have to read each and everything").
The event or the main number leads; the verdict closes in 2-3 terse lines.
`test_telegram_cards_read_at_a_glance` pins the holder card and dormant rows.

### Telegram's own pieces (`.184`)

Asked for: "the neatest way possible ... using the best things telegram
provides ... use it for all cards". A section is a QUOTE: `render.section(icon,
TITLE, rows, scope)` (one element for `fit()`, empty rows = no section); the
caveats fold into ONE expandable quote at the foot (`render.folded(notes)`);
a card of sections ends with `render.blocks(parts)`. The token line is
`render.token_title` (symbol links to its chart, `<code>` address below).
Buttons: `url` for the chart and `copy_text` for an address -- neither costs a
callback, and a keyboard may now hold buttons with NO `callback_data`, so
code iterating buttons must use `.get("callback_data")`.

The /scan chart is the message's LINK PREVIEW (`link_preview_options` url,
`prefer_large_media`, `show_above_text`), not a photo: a caption stops at
1,024 characters. `audit.command._scan_chart` draws it while the scan runs,
`audit.chart.keep_shot` keeps the PNG under a random key, and
`/chart/{key}.png` serves ONLY kept shots -- it never draws on request, or
anyone could make the server call GeckoTerminal. Needs `PUBLIC_URL`; a
refused preview is retried without it (`_safe_edit`).

**An alert is a glance (CARD STYLE v2; the owner: "I wont read a one pager
... at least let me copy the buyer", "any card we get").** At most ~8 short
lines, one fact a line, NO fold, no headings, no stacked quotes: (1) event --
icon, WHO bold (badge or good verdict name), verb, size bold, `$TICKER` chart
link; (2) market -- entry MC bold, Liq, 24h, "since you watched" only with
`mcapAtWatch`; (3) the wallet fact -- `worth_line` (exact / at least /
unknown) + "held before" / "N earlier txs" / "first buy" only when verified;
(4) the ONE strongest why (`_why_line`: DO NOT FOLLOW > dormancy > a top-up's
conviction > the judge's reasons); (5) record + scores, one line; then
`👤 <b>Buyer</b> <code>FULL</code>`, `🪙 <b>CA</b> <code>FULL</code>`,
Chart · Tx · Wallet (· Dashboard via the payload's `dashboardUrl`).
Intel breakdowns, the 30-day record, legs and holdings live on the dashboard
wallet page -- never in another fold. The same rules for tracking updates,
follow-ups, the roster card and ops cards. `track_offer` is one line.
`test_any_alert_card_is_short_precise_and_lets_you_copy_the_buyer` measures
the worst case (<= 9 lines, <= 900 visible chars).

