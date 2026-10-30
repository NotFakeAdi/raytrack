---
paths:
  - "audit/cardkit.py"
  - "audit/render.py"
  - "audit/command.py"
  - "ops/cards.py"
  - "services/wallet_alpha_alerts.py"
  - "tools/card_*.py"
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
"18d" — no error, no clue. The new one is `_gap_words`. It happened again
merging the v3 families: two `_token_slot`s, the later one putting a Solana
chart on an unknown-chain 0x token. Grep for the name before adding a
helper; `test_one_token_slot_...` pins the one definition.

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
needs a shared non-service funder in the slot window (read live by the
scan, never stored); a bare same-slot group is COORDINATED ACTIVITY; a
funding cluster from one scan is at most POSSIBLE CLUSTER. The live
coordinated-buy card (`intel/coordination_live.py`) is COORDINATED only:
it has no funding evidence since the funding tables went (2026-10-30). The
service list is `audit/known_services.py`; never add a second list, and
never add an address from volume.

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

**CARD STYLE v3 (owner 2026-10-10, "design it like a pro").** Every card
is `cardkit.card` (`audit/cardkit.py`) -- HEAD (icon, bold CAPS tag +
figure, ticker link; at most 40 wide) / WHO or SUB / one WHY; ONE blockquote
panel of label-value rows (at most 4; digests at most 3 entries of row +
`<code>`); FOOT `CA <code>` + italic meta (Tx · Dashboard · room · DYOR).
One blank line between blocks, none inside, and NONE beside a quote
(`QUOTE_GAP` "\n": the box's own margin is the gap; owner 2026-10-10). Budgets ALERT 9/700, DIGEST
12/1100, OPS 10/1200 + 1 fold, PANEL 3600; over budget raises under
`CARDKIT_STRICT=1` (the tests) and only logs in production. Copy = 📋
buttons for one wallet, `<code>` for several. No scores on alerts. The room
(whose list, lateness, DYOR) goes into the meta via `cardkit.for_room`; the
body is the same in every room. The full system -- vocabulary, number
words, honest phrases, buttons, the S1-S10 contract, the porting order and
what is still on v2 -- is `docs/CARD_SYSTEM_V3.md`.
`test_every_alert_card_follows_the_one_skeleton` measures every card in
`tools/card_fixtures.ALERT_FIXTURES` with the shared `skeleton_problems`;
`python tools/card_gallery.py` draws every card as Telegram does and flags
refusals in red. A new card goes in the registry or it has not shipped.

**TRACKED TRADE CARDS (owner 2026-10-14, "this alerting is bad, and I cant'
understand when I look at it ... take reference from second image").** A
tracked single wallet's own trade -- `alerts.buy_card` / `sell_card`,
live and caught up -- is `cardkit.trade_card`, NOT the v3
panel: line 1 `{🟢|🔴} <b>{BUY|BUY MORE|SELL n%|SOLD ALL}</b>
{ticker}[ on {venue}]`, `👤 {wallet link}[ · ONE quality word]`, a SENTENCE
("… swapped 2.98 SOL ($318) for 23.3M $X @ $0.0000136"), ✊/💸/📊 lines, then
`💊 $X | DS | GMGN | PH | BE | Tx`, `<code>CA</code>`, `Wallet <code>{full
wallet}</code>` (owner 2026-10-21: "Cant even copy buyers address" --
`copy_text` fails on some clients, `<code>` never) and `<i>⏱ 5h 53m
late</i>` only when late. No quote box, no record line, no "⛔ Do not
follow" line (it is the 👤 word), and `deliver` adds NOTHING to it -- no
room, no DYOR; the Dashboard is the last link on the 💊 line (crowd cards keep v3 + DYOR). TAKE PROFIT /
TRIM are not headline words ("✂️ TRIM −$21" read as a $21 trade for a 99%
sale). Budget `cardkit.TRADE`, contract `_trade_problems` + fixtures'
`_trade_skeleton`; fixtures carry `budget="trade"`. Full spec:
`docs/CARD_SYSTEM_V3.md` section 10.

**Tracked trade card figures (owner 2026-10-20, "not accuracy in market
cap bought, sold, held").** Every cap on a trade card is on ONE supply:
the fill's is `_mc_at` (price x the supply on record) and "now" is
`_now_cap` (the reading's PRICE on that supply) -- never `tok["mcap"]`,
which `enrich.token` takes from an index on a CIRCULATING supply ("MC
$1.8M · now $720k" on a token that had not moved). `_live_reading` is the
`.479` rule for BOTH `buy_card` and `sell_card`. The ✊ uPnL is the
ledger's bag and is dropped when the chain balance it sits beside differs
from that bag past `wallet_ledger.QTY_TOLERANCE` (tokens from before
tracking). A follow-up of a tracked buy counts from `alerts.
followup_basis`: the MC its buy card PRINTED. On a live card that refused
the reading (`_reading_refused`, past MARKET_DISAGREE -- the predicate
`_live_reading` applies) that is the fill's cap, and the reading rides as
read0 only; otherwise `tracked_outcomes.credible_base` (the multiples' ONE
rule, `credible_cap` for a reading too) -- a reading 1.5-2x above the fill
is the base, printed on the card as "now". The review's rules
(`test_owner_a_*`, 2026-10-21):
- The reading at the alert rides beside the base (`followups.read0`); a
  fill it disagreed with is measured an hour later only within
  MARKET_DISAGREE of the fill AND on the far side of the fill from read0
  (both bases agree on the direction; the fill's figure the smaller).
  Otherwise NO move -- "Basis no reading matches the buy's fill" -- never
  fill against another pool ("RUGGED ▼ 63%", "▼ 49%" while the source rose
  39%, "+150%" off a thin fill under a flat market).
- `confluence_card`'s MC is `_now_cap`, the figure its follow-up stores.
- `flows.value_leg` never hands a floor as the whole: a real SOL side
  with no SOL price leaves a SOL+stable leg UNPRICED. Beside stables the
  SOL side is a payment only from `FEE_CEILING_SOL` (0.02; rent + priority
  fee + tip below it), alone from `MIN_TRADE_SOL` -- both defined in
  `audit.watch`, whose `_leg_usd` leaves a SOL side with no SOL price
  unsized too (token-side value, else unknown), and `_money_words` prints
  by the same pair.
- A sale the chain READ as leaving nothing prints NO headline share
  ("SELL" over "✊ Holds none now"); the ledger's share stays on the record.
- `_holding_bigger` is ONE rule for a move's cost ("Cost partly not on
  record") and a sale's realised ("Realised +$X · cost partly not on
  record", `detail.cost_partial`): the balance read after the event plus
  what left, past `QTY_TOLERANCE` over the ledger's bag.
- A token's quantity is where the wallet ENDED UP (`flows._ended_up`,
  `watch.buys`): a Token-2022 transfer fee is withheld at the recipient.
- A trade's recorded cap is the cached reading's only while its price is
  within `app.LEG_MARKET_PRICE_TOL` of the fill (`_leg_market`).
- A sale the chain READ as leaving nothing says "Holds none now", never
  the ledger's "Kept N%"; a transfer from a holding bigger than the
  ledger's bag says "Cost partly not on record", never the bag's cost.
- `enrich.sol_price` keeps ONE read in flight (`_sol_inflight`) and holds a
  failure SOL_RETRY_S = TTL: the webhook path never asks Helius more often
  than before the last-good-price fix.
- USD1 and Phantom's CASH are in every stablecoin list; CASH by ADDRESS
  only (a memecoin's name).

**SIZE-TIERED CARDS (owner 2026-10-21, "the cards. They are so small. so
meaning less").** `cardkit.size_tier(usd, floor=, dormant=)` is the ONE size
decider -- compact < `SIZE_STANDARD` 500 <= standard < `SIZE_DETAILED` 1000
<= detailed < `SIZE_FULL` 5000 <= full; unpriced or a floor is compact, a
dormant buy at least detailed (`flows.usd_floor` reads `value_leg`'s own
`FEE_CEILING_SOL` line -- at MIN_TRADE_SOL a USDC buy's rent + priority
fee was a "floor" again; `value_leg` now leaves an unpriced SOL side
unpriced whole, so a tracked leg is unpriced, never a floor); `ai/tiers.BIG_BUY_USD` READS `SIZE_FULL`.
Bigger cards are `TRADE_DETAIL` (trade card + up to 2 titled sections +
ONE `🧭` verdict line, 🧠 body line) and `DETAIL` (v3 card + the same);
every checker reads `cardkit.BUDGETS` (fixtures, gallery), so a new budget
is measured or raises. The verdict is `services/wallet_potential.potential`
(pure; thin history is "Too early to judge", never weak/bad). `💡` is a
trade body icon: a BUY MORE's `trade_note` logged a budget breach until
2026-10-21 because no fixture passed `note=`. The tracked BUY card's tiers
(`alerts.buy_card`, doc section 10.1): `app.evaluate` reads the verdict
ONCE (`alerts.read_verdict`: a failed read is not "no row") and runs
`services/alert_brief.gather` in ONE `asyncio.to_thread` hop for detailed /
full only -- never per room, never on the loop; a fixture builds the brief
through `alert_brief.brief_from` over production row shapes. The review's
rules (2026-10-21, `test_review_tiered_*`): the brief's gap is RECORDED
trades only, so it never makes a waking alone -- `alerts._waking` needs the
STORED verdict DORMANT and a recorded silence that agrees (a stale DORMANT
led "Silent 12m"); a LIMITed read is a floor ("last 20 tracked buys",
"woke at least 3x"); no verdict row is "not assessed yet"; the 🧭 reason
drops what the box shows (`_box_facts` -> `potential(shown=)`); a floor has no avg entry either.
The watch cards are tiered too (below).

WATCH cards at those sizes: `render.watch_tier` (size_tier over `buyUsd`,
a dormant FIRST buy lifted; a top-up never, it carries no gap) is read by
the card AND `ai.enrich.watch_size` -- one decision. DETAIL = TOP + PANEL
(the record moves to the box) + "Wallet" box + at $5k "Signals" + 🧭.
`for_alert` runs ON the event loop and gained NO read: a big card's two
reads (`repo.wallet_past`, `entry_outcomes.for_wallets`) are
`enrich.for_big_buy`, run by `app._enrich_big` in ONE `asyncio.to_thread`
hop per alert before the rooms; fixtures build its keys through the same
pure `enrich.big_payload`. Alert rows are PER ROOM and `watch_event_id` is
NULL on the 2nd room's row (ON CONFLICT DO NOTHING; `engine.returning_id`
no longer hands SQLite's stale lastrowid), so `wallet_past` counts TOKENS
-- never the carded token, never this wake-up (`token=`, `before=`), newest
first on `ix_alertwallets_wallet_id`. Every watch card's foot is
`_watch_foot`: CA, the buyer's `Wallet <code>`, meta. A vetoed record shows
a loss, never a profit. Thin dormancy history is "Dormancy unverified",
never refuted; its words are stored (`alert_intel.dormancy_thin`) for the
top-up. The Activity row's gap is `prior_max_gap_sec` (`enrich.dormancy_of`,
gaps BEFORE this silence), never `stats.max_gap_sec`, which counts it. A
win rate is printed WITH its sample (`render._won`; EVM: its `closed`);
"Linked N" is `found_total`, the count before the cut to five.

Traps from the v3 port: `cardkit.url()` is RAW and `cardkit.link()` escapes
the href (one escaping point -- never pre-escape a dashboard URL). A local
named `ck` in `alerts.deliver` is the card KIND: the module is `kit` there.
LINE_MAX is 50 because the longest fixed honest phrase is 49; a row tail is
added only while it fits (`render._with_tails`), so a long one is dropped,
never wrapped. Bash heredocs read by Python's `sys.stdin.read()` are decoded
as cp1252 on Windows -- emoji arrive as mojibake; write such scripts with
the Write tool. `alerts._track_row` returns ROWS (a list of button lists):
splat it into `cardkit.keyboard`, or the keyboard falls back to the copy row
alone. Every tracked card's room context is `deliver`'s `for_room` -- never
add a header line or TESTING_NOTICE back (a crowd card: DYOR only).
Telegram cannot NEST a `<blockquote>` (it refuses the whole message): a card
that quotes another card -- `broadcast.card`, the approval preview -- opens
the inner quotes up (`broadcast._quoted`).

PANEL cards (command replies, family 8a): titled boxes are
`render._kit_section` (an empty one is None, never an empty quote), the
meta from trusted parts is `render._kit_meta`. A LIST box is ONE `fit()`
element -- bound it with `render._bounded(entries, room, total=)` before
boxing, or an over-long list is dropped whole along with everything after
it. A token slot with no known chain on an 0x address stays unlinked
(`_token_slot(None, …)`): a Solana chart for a Base token is a dead link.
`card_fixtures.empty_space` (in S3) rejects a line showing nothing, an
empty tag, a double or edge space ("also see empty spaces").

