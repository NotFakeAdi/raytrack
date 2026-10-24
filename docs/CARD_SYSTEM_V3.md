# RAYTRACK CARD SYSTEM v3

Owner, 2026-10-10: "all these alert cards aren't looking good, unorganised,
poor texting and formatting ... I want every one of them to look perfect not
scattered, if you gotta add more space do it. But design it like a pro with
10 years of frontend experience."

This is the one design system for every message RayTrack sends to Telegram.
The code is `audit/cardkit.py`; the contract is measured by
`tests.py::test_every_alert_card_follows_the_one_skeleton`; the gallery
(`python tools/card_gallery.py`) draws every card as Telegram draws it.

Status at the time of writing (branch `wt-card`):

| | Cards |
|---|---|
| ON v3 | `render.watch_alert`, `render.watch_dca`, `render.alert_card`, `render.alert_keyboard`, `ops.cards.wallet_alert` (home copy), `alerts.received_card` (airdrop / minted, standalone), `alerts.confluence_card` (confluence and distribution), `alerts.followup_card` (+ `followup_buttons`), `alerts.deliver` (no 📌 header, no TESTING_NOTICE; DYOR in a crowd card's meta), `alerts.alert_buttons` (through `cardkit.keyboard`) |
| TRADE (section 10, owner 2026-10-14) | `alerts.buy_card` (BUY / BUY MORE), `alerts.sell_card` (SELL n% / SOLD ALL), `alerts.transfer_card` (MOVED OUT n%) -- `cardkit.trade_card`, measured by `cardkit.TRADE`, no quote box, no room meta |
| ON v3 (follow-ups, digests) | `render.tracked_multiple`, `render.followup` (+ the copy row from `followup_worker`), `render.tracking_update` (+ `render.tracking_update_keyboard`), `render.wallet_track_update` (+ the copy row from `run_wallet_tracking`), `render.roster_update_card` (+ `wallet_roster._dashboard` for its Dashboard link); `render.outcome_card` deleted (never wired) |
| ON v3 (ops and announcements) | `render.volume_surge_card`, `render.coordinated_card` + `coordinated_keyboard` (sent by `wallet_alpha_alerts`, with their copy buttons); `ops.cards.card` (its one production use is `producers.generic_text`, emit's fallback), `incident_card`, `repaired` (✅ / 🟡 REPAIR DEGRADED), `repair_failed`, `qa_card` (OPS; `ops.telegram.qa_reply` is /qa through it); `ops.digest.backlog_card` (DIGEST); `changelog.card`, `announce.post`, `broadcast.card` + `recipients`, `intro.greeting` / `page` / `NUDGE` / `addressing_card` (the group hint is `intro.hint_section`, a section INSIDE the card), `access.locked_message`, `commands.LOCKDOWN_NOTICE` / `LOCKDOWN_LIFTED`, `helpmenu.panel` (all pages) (PANEL) |
| ON v3 (PANEL, family 8a: command replies) | `render.price_card` (+ `price_keyboard`, no Chart button), `render.holder_card` (+ `_holder_row`), `render.summary` (/scan, with `scan_changes` as one box and `scan_top_traders_line` as a row), `render.coordination_card` (bundle / cluster deep dive), `render.wallet` (scan holder), `render.wallet_check` (all four pages), `render.dormant_picker`, `render.dormant_card`, `render.watch_offer`, `render.watch_ask_custom`, `render.watch_started`, `render.watch_already` (+ keyboard: Stop alone, last), `render.watch_list` (+ `_engine_watches` as one box), `render.tracking_panel`, `commands._settings_card` -- registered in `tools/card_fixtures.COMMAND_FIXTURES` (measured with ALERT_FIXTURES) |
| STILL ON v2 (ops family) | `ops.digest.summary`, `ops/telegram.py` (/opsstatus, /notifications replies), the usage alerts, `ops/notify` |
| STILL ON v2 (group replies, in the gallery as PENDING) | `tracked.panel` / `tracked.detail` / `tracked.added_card` (/trackedwallets, /add: plain `fit(L)` lines), `render.wallet_record_card` (/wallet: `section`/`kv` with "—"; when ported, print `reconciliation["statements"][:2]` and the backfill state as /walletcheck's Ledger box does), the /status reply (`commands._status_lines`), `render.top_wallets_card`, `render.top_traders_card` |
| PENDING | everything else, in the porting order of section 8 |

---

## 1. Principles

**P1. Line 1 is the whole story.** Icon, the event in bold CAPS with its key
figure, then the `$TICKER` linked to its chart. At most 40 visible columns
(emoji = 2), so it never wraps on a phone. It is also what a notification, a
Telegram reply-quote and a fast scroll show.

**P2. Four blocks, always in the same order.** TOP (what happened, who, why),
PANEL (the numbers), FOOT (the CA and the meta line). One blank line between
blocks, none inside one. More space is welcome; scattered space is not.

**P3. One box for the numbers.** Every figure sits inside ONE `<blockquote>`.
Each row: a label (plain), the value (bold), a short tail (plain). At most 4
rows on an alert; a digest holds at most 3 entries of 2 lines.

**P4. Two emoji in the text, at most.** The line-1 icon and one reason icon.
Digest entries may start with one marker each. Rows, labels and the foot carry
none. Buttons have their own small icon set.

**P5. Every destination is linked once, on its own word.** Ticker -> chart.
Short address -> wallet page. "Tx" -> transaction. "Dashboard" -> dashboard.
No row of links, and no button that repeats a link.

**P6. Every address on a trade card can be copied.** One wallet: the
`📋 Copy wallet` button, first in the keyboard -- and, on a tracked trade
card, `Wallet <code>{full}</code>` under the CA (owner, 2026-10-21: "Cant
even copy buyers address but only meme ca": `copy_text` does not work on
every client, `<code>` does). Several wallets: each in
`<code>` on its own line. The CA: a `CA <code>` line on every token card,
plus `📋 Copy CA`. A shortened address is never inside `<code>` (copying it
would give a broken address).

**P7. Words, not scores.** Alerts, replies and digests never show x/100,
internal names or methodology. Those are on the dashboard.

**P8. An honest word for every gap.** "at least", "≈", "unpriced", "unknown",
"balance unread", "no sell seen", "not proceeds", "not assessed", "could not
be read just now". Never $0 for something not measured. Never "first buy"
unless verified.

**P9. The body is the same in every room; the meta line is per room.** Whose
list, "DYOR" and lateness are added to the last line only, by
`cardkit.for_room`.

**P10. One skeleton for everything.** Alerts, replies, digests, ops cards and
command panels share it; only the budget differs. Panels may stack sections
and add one expandable fold. Alerts may not.

---

## 2. The skeleton

```
TOP    HEAD  {icon} <b>{TAG}[ {figure}]</b> · {ticker link | subject}     always, 1 line
       WHO   {name|phrase} · <a href="{wallet}">{short}</a>[ · {quality}] single-wallet cards
       SUB   {one summary sentence}                                      token / crowd / ops cards
       WHY   {why icon} {one sentence}                                   optional
PANEL  <blockquote>{row}\n{row}…</blockquote>                            1-4 rows; digest: 3 entries + "and N more"
[SECTIONS / FOLD]                                                        PANEL budget only (FOLD also on OPS)
       (blank line)
FOOT   CA <code>{full CA}</code>                                         every single-token card
       (Wallet <code>{full}</code> instead on wallet-subject cards)
       <i>{links} · {context}</i>                                        META, always the last line
```

**Spacing** (`cardkit.card` builds it; `cardkit.violations` checks it):
blocks joined by one blank line (`ZONE_GAP`); never `\n\n\n`; never a leading
or trailing newline; inside a quote no blank lines and no `\n` against its
tags; never two quotes in a row. NO blank line on either side of a quote:
`QUOTE_GAP` is `"\n"` because Telegram draws the box with its own margin, and
a blank line beside it showed as a hole above and below every panel on the
owner's phone ("I dont think this is the updated card", 2026-10-10).

**Widths** (visible columns, emoji = 2, `…` `·` `−` `▲` = 1):

| Constant | Value | Applies to |
|---|---|---|
| `HEAD_MAX` | 40 | line 1 |
| `LINE_MAX` | 50 | TOP and PANEL lines (aim for 36). 50, not 48: the longest fixed honest phrases, "Record none before this buy, older history unread" (49) and its sell form (50), are owed whole |
| `WHO_MAX` | 44 | the WHO line; the phrase drops first, a long name is clipped, the short link never |
| exempt | | `<code>` lines and the meta line (the meta may wrap) |

**Budgets** (lines = non-blank lines outside folds; chars = visible chars):

| Budget | Used for | Lines | Chars | Quotes | Folds |
|---|---|---|---|---|---|
| ALERT | every first card and every reply | 9 | 700 | exactly 1 | 0 |
| DIGEST | tracking update, wallet tracking update, confluence, distribution, roster | 12 | 1100 | exactly 1 | 0 |
| OPS | incident, repaired, repair failed, degraded, QA, ops signal, usage | 10 | 1200 | 1 | 1 (8 lines) |
| PANEL | command replies, panels, announcements, release, daily report | none | 3600 | up to 6 | 1 |

Over budget: with `CARDKIT_STRICT=1` (the tests) `card()` raises
`CardBudgetError`; in production it prints `[card budget] {name} …` and the
card still goes. A style breach never holds back an alert.

---

## 3. Vocabulary

### 3.1 Line-1 icons and tags (`cardkit.ICON`, `cardkit.TAGS`)

The tag is bold CAPS; numbers inside keep their own format ($4.2k, 1h, 3x).

| kind | Icon | Tag |
|---|---|---|
| buy | 🟢 | `BUY {usd}` / `BUY AT LEAST {usd}` / `BUY` (unpriced) |
| add | ➕ | `ADD {usd}` (same three forms) |
| sell | 🔴 | `SELL {share}`, or `SELL {usd}` when the share is unknown |
| trim | ✂️ | `TRIM {−realised}` |
| take_profit | 💰 | `TAKE PROFIT {+realised}` |
| exit | 🚪 | `FULL EXIT {±realised}` / `FULL EXIT` (realised unknown) |
| transfer_out | 📤 | `MOVED OUT {share}` |
| airdrop | 🪂 | `AIRDROP ≈{usd}` (its value at RayTrack's last STORED price under 24h old -- never proceeds, never a trade) |
| mint | ✨ | `MINTED ≈{usd}` (the same stored-price value) |
| multiple | 🚀 | `{rung}x SINCE BUY` |
| followup | ⏱ | `{h} · ADDED {usd}` / `SOLD {share}` / `EXITED` / `HOLDING` / `NOTHING SEEN` |
| followup_tracked | ⏱ | `1h · ▲ 23%` / `1h · RUGGED ▼ 97%` (from ▼ 50%) / `1h LATER` (no price then, or none now) |
| volume | 📊 | `VOLUME {ratio}x` |
| coordinated | 🕸 | `{BUNDLE-LIKE / COORDINATED / POSSIBLE CLUSTER} · {n} WALLETS` (never VERIFIED) |
| tracking | 🔔 | `{n} TRADES · NET {±usd}` (NET only when every trade is priced and it is not zero) / `{n} WALLETS OVER {usd}` (a position crossing; `{n} MILESTONES` without a line) / `MC ▲ 25%` · `PRICE ▲ 18%` · `LIQUIDITY ▼ 50%` · `VOLUME 7.1x` / wallet card: `{n} SCORES MOVED` |
| confluence | 🔥 | `CONFLUENCE {usd}` / `CONFLUENCE AT LEAST {usd}` (a member partly unpriced) / `STRONG CONFLUENCE {usd}` (4+ independent; dropped first when line 1 would pass 40) |
| distribution | 🔻 | `DISTRIBUTION {usd}` (same three forms) |
| roster | 🧭 | `GOOD WALLETS +{a} −{b}` (+ promoted, − demoted; a wallet that went QUIET is never in the −; no figure when neither) |
| incident / repaired / repair_failed / degraded | 🚨 / ✅ / ❌ / 🟡 | `INCIDENT` … · subject |
| qa / ops_signal / digest / usage / notice | 🧪 / 📡 / 🧾 / 🔋 / ℹ️ | `QA 2 FAILED`, `{CATEGORY}`, `OPS DIGEST`, `USAGE 82%`, `{EVENT}` |

Panels and announcements: 🆕 RELEASE · 📣 NOTE · 📝 APPROVE · 🔐 LOCKDOWN ·
👋 LEAVING · 🤝 WELCOME · 🔒 LOCKED / NOT FOR YOU · 🗞 DAILY REPORT ·
💹 PRICE · 👥 HOLDERS · 🔬 SCAN · ⏳ SCANNING · 🪪 WALLET · 📒 RECORD ·
👀 WATCHING · 💤 DORMANT · 🏆 TOP WALLETS · 📈 TOP TRADERS · ⚙️ TRACKING /
SETTINGS · 📌 TRACKED WALLETS · 🚩 FLAGS · 🗂 CHATS · 🩺 STATUS ·
📖 HELP · ✅ DONE · ⚠️ CAN'T DO THAT · 🧪 TEST ALERT.

### 3.2 Reason icons, digest markers, button icons

Reason icons (`WHY_ICON`, one reason line at most): 💤 dormancy · ⛔ do not
follow / scam flag · 🔗 linked or independent wallets · 💡 any other reason
(conviction, the judge's reason, a refuted dormancy, an exchange deposit, a
tracked category's note).

Digest markers (`MARKER`): 🟢 buy · ➕ add · 🔴 sell · 🚪 exit · 📤 moved
out · 🏁 milestone · 👁️ seen (a sighting that was not a trade: a scan
holder, a top trader, an early buyer -- never counted as a trade; on the
roster card a wallet newly judged and worth watching) · 💤 quiet (a good
wallet out of the roster by silence -- no 90-day form, or dormant -- kept,
never worded as a removal). Crowd lists use "1." "2." "3.".

Buttons: 📋 copy · 🔔 start tracking · ⚙️ tracking on / edit · ⏸ pause ·
▶️ resume · 🛑 stop or destructive. Paging: "‹ Prev", "Next ›", "‹ Back".
Venues and navigation: words only.

### 3.3 The WHO line (`cardkit.who`, `cardkit.subject`)

`{name_part} · <a href="{wallet}">{short}</a>[ · {quality}]`.
`name_part` is the canonical nickname (`render.nickname`), else the subject
phrase, else "Wallet". A nickname and a phrase together are kept only while
the line fits `WHO_MAX`.

Subject phrase: up to 2 adjectives -- the stored GOOD verdict word (Exceptional
/ Proven / Consistent, only when good), then dormancy ("dormant", or the
reclassification "re-entry" / "infrequent"), then "fresh" -- and one noun, the
first that applies: whale, KOL, smart money, sniper, insider, team wallet,
bundle wallet, market maker, arb bot, bot, possible exchange, rich wallet,
active rotator; else "wallet". Sentence case. NOTABLE / BUYER are "Wallet". A
scam label is never a kind: it is a ⛔ reason line. A reclassified badge
arrives as the intel headline with its emoji ("🐢 INFREQUENT TRADER"); only
its words are matched.

Honesty: "whale" and "rich wallet" stand only while the panel shows a Worth or
Holds value (`money_shown=False` removes them). A DO NOT FOLLOW wallet never
gets a good adjective. Quality tail (tracked cards only): the stored verdict
word lower-cased ("proven", "inconsistent"; "poor record" under the POOR
concern); with no verdict `<i>not assessed</i>` -- never "unproven" unless
that is the stored word. Watch alerts carry no tail. A tracked wallet's
"dormant" is its stored DORMANT characteristic, said of an entry only.

### 3.4 Panel rows

`{Label} <b>{value}</b>[ {qualifier}][ · {tail}][ · {tail}]`. The qualifier
is one honesty word straight after the value ("at entry", "verified", "now").
At most 2 tails, each added only while the row fits (`render._with_tails`).
A missing value is `{Label} <i>{short reason}</i>` -- never a bold label
beside an italic value.

Labels allowed on ALERT/DIGEST rows (`cardkit.LABELS`): MC, Liq, Worth,
Holds, Kept, Buys, Record, Got, Sold, Sent, Cost, Realised, Held, Token, Peak,
Followed, Volume, Buyers, Funded, Basis, Not known, Last block, Refusals,
Issue, Action, Check, In, Out, Now, Entry (the alert's own buy and cap, on a
follow-up), FDV (a tracking card's cap when the index's cap was the FDV),
Before (a tracked ADD: the ledger's bag it added to), From (who sent a
received token: an airdrop or a mint card).

Row priority when there are more than 4: watch first buy MC, Got, Worth,
Record, Liq; watch add MC, Got, Holds, Buys, Record, Liq. The market is one
row (`MC $4.9M · Liq $332k · 24h ▲ 45%`) or, when this room has a "since you
watched" move of 5% or more, two (`MC $4.9M · ▲ 9% since you watched` /
`Liq $332k · 24h ▲ 45%`).

### 3.5 Numbers (one formatter each)

| What | Format | Function |
|---|---|---|
| USD | `&lt;$1` · $586 · $2.3k · $12.9k · $332k · $1.2M · $12M · $1.20B | `money` / `usd` (already escaped; never `esc()` again) |
| USD unknown / floor / derived | "unpriced" / "at least $41" / "≈$1.2M" | `usd(None)`, `usd(v, floor=True)`, `usd(v, approx=True)` |
| Signed | +$420 / −$50.7k (true minus) | `usd_signed`; None or a ledger 0 -> None (a missing-row) |
| Moves | ▲ 45% · ▼ 10% · ▲ 4.5% · ▲ 12x | `move` |
| Share | 35% · &lt;1% | `share` |
| Multiples | 2.1x · 12x · 1,240x | `mult` |
| Durations | 45s · 12m · 8h 55m · 21h · 1d 4h · 33d | `dur`; `ago` only on late cards |
| Clock / date | 01:07 UTC / 9 Oct (year only if not this one) | `clock`, `day` |
| Quantities | 13.7M $BOCCA / 5 tokens | `qty` (always a unit) |
| Scores | 58/100 | PANEL cards only |

### 3.6 Addresses and links

Short form `short()`: first 6 … last 4 ("EhSeHY…o7Wt"), always a link, never
`<code>`. Full `<code>` only in: the CA line, each wallet of a multi-wallet
list, the subject of a wallet panel, ops context, the Discord Wallet line.
EVM addresses as stored (lower-cased); Solana never re-cased. `tick()`: "$" +
symbol, escaped, cut at 12 characters + "…".

`cardkit.url(chain, kind, value)` returns the RAW chain URL (chart / tx /
address from `audit/chains.py` -- GMGN on Solana, the explorer elsewhere);
`cardkit.link(href, text)` escapes the href (`&` -> `&amp;`). One escaping
point: never pre-escape a URL. Dashboard targets: watch alert -> wallet page;
tracked single-wallet card -> `tracked-alerts?chain=&wallet=`; crowd ->
`tracked-alerts?chain=&token=`; tracking update / volume / coordinated ->
token page; roster -> good-wallets; ops -> ops pages. No `PUBLIC_URL`, no
Dashboard link.

### 3.7 The meta line (`cardkit.meta` + `cardkit.for_room`)

`<i>{Tx} · {Dashboard} · {chain} · {room} · {late} · {window} · DYOR</i>`,
empty bits dropped. Tx only when one transaction is what the card reports
("Buy tx" on a rung reply). The chain only when not Solana. Room (tracked
cards): "your list" (DM) or "group list", plus " as {name}" when the person's
own name differs from the WHO name -- this replaces the 📌 header line. Late:
"sold 2h ago" (10+ minutes late), "traded again since". Window (digests):
"since 00:52 UTC" · "ends in 8h 59m" / "ending now". DYOR on tracked and
crowd cards, once (`for_room` de-duplicates) -- this replaces TESTING_NOTICE.

### 3.8 Fixed honest phrases (tests grep them)

"at least" · "≈" · "unpriced" (`<i>unpriced, not counted</i>` for a crowd
member) · "Realised <i>unknown, the sale was not priced</i>" · "Kept
<i>balance unread</i>" (never FULL EXIT) · "≈$1.1k now, not proceeds" · "a
transfer, not a sale" · "Record <i>none before this buy, older history
unread</i>" (the card's own trade never counted; "whole history read" / no
tail from the stored verdict's coverage) · "{w} of {n} graded sells won"
(some sells ungraded) · "Record <i>could not be read just now</i>" · "Worth <i>could not
be read just now</i>" · "Holds <i>balance unread</i>" · "Sold <i>no sell seen
since its buy</i>" · "Basis <i>{observe basis}</i>" · "first buy" (priorTxs ==
0 only) · "{n} earlier txs here" / "{n}+ earlier txs here" · "and {n} more on
the dashboard" · "not assessed" · "Not known <i>…</i>" · "· not dormant for
it" (a refuted dormancy, under 💡) · "Realised <i>unknown, the bag after it
was not read</i>" / "<i>unknown, no cost on record for this bag</i>" /
"<i>unknown, the ledger stored it unpriced</i>" · "Cost <i>not known, no open
bag on record</i>" / "<i>not known, the ledger could not be read</i>" (a sell
out of a bag RayTrack never saw open: no P&L) · "Cost <i>not read just
now</i>" (moved out, the bag after unread) · "Sold
<b>all RayTrack saw</b>" (flat ledger bag, balance unread) · "{m} on {$} cost"
/ "{m} on priced part" (part of the sale had no cost on record)
· "Kept <b>{n}%</b> after this sale" + "traded again since" (meta) · "sold /
moved {dur} ago" (meta, 10+ minutes late) · "links are not proof of common
ownership" (meta, with every 🔗 line) · "Basis <i>no price was recorded at
the alert</i>" · "Token <i>price could not be read just now</i>".

### 3.9 Buttons

Row order: copy -> venues -> room control -> destructive (alone, last).

| Card | Rows |
|---|---|
| Watch alert, watching room | [📋 Copy wallet][📋 Copy CA] / [track button] |
| Watch alert, home copy | [📋 Copy wallet][📋 Copy CA] |
| Tracked first card (buy/add) | copy / [⚡ Jupiter][🔫 Photon][🐂 BullX] / [track button] |
| Tracked reply (sell, trim, take profit, exit, moved out) | copy / venues |
| Multiple, follow-ups | copy row only |
| Confluence / distribution | [📋 Copy CA] / venues / [track button] |
| Volume surge | [📋 Copy CA] / [track button] |
| Coordinated buy | [📋 Copy funder][📋 Copy CA] |
| Tracking update | [📋 Copy CA] / [⚙️ Edit alerts][⏸ Pause] / [🛑 Stop tracking] |
| Wallet tracking update | [📋 Copy wallet] |
| Roster | none |

Track button (`cardkit.track_button`, one button, label = this room's state;
SS9 "tracking is never hidden"):

| State | Label | Callback |
|---|---|---|
| off / expired / stopped | 🔔 Track token | `a:tk:on:{chain}:{token}` (starts tracking) |
| tracking | ⚙️ Tracking on | `a:tk:ed:{chain}:{token}` (opens the tracking form in place) |
| paused | ▶️ Resume tracking | `a:tk:re:{chain}:{token}` |

Pause and Stop never sit on an alert. ALERT keyboards at most 3 rows, DIGEST
4. Packed by `fit_rows` (ROW_BUDGET 34, ROW_MAX 4). Callbacks through `cb()`
(64 bytes or the button is dropped). Chart and Dashboard are never buttons.

---

## 4. The helper API (`audit/cardkit.py`)

Imports only the standard library and `audit.chains` (so `audit/` imports
nothing from data/, intel/, ai/ or services/). `render.py` re-exports `esc`,
`money`, `signed`, `fit`, `cb`, `fit_rows`, `btn_width`, `copy_row`.

Escaping convention: `text`, `label`, `missing`, `*bits` are plain text and
escaped inside; `*_html`, `figure`, `value_html`, `tail` are trusted
cardkit-built HTML; `money()` / `usd()` output is already escaped; `link()`
escapes its href.

```python
CAP, ZONE_GAP, QUOTE_GAP                    # 4096, "\n\n", "\n"
HEAD_MAX, LINE_MAX, WHO_MAX = 40, 50, 44
PANEL_ROWS, ENTRIES, TICK_MAX = 4, 3, 12
Budget(name, lines, chars, quotes, folds, exact=False); ALERT, DIGEST, OPS, PANEL
ICON, TAGS, WHY_ICON, MARKER, LABELS, CAPS_OK; CardBudgetError

# words and numbers
esc  visible  width  emoji_count  clip(text, limit)  sentence(text)
money  signed  usd  usd_signed  mult  move  share  dur  ago  clock  day  qty
short  tick  subject(badges=, verdict_word=, dormancy_word=, money_shown=)
# links
url(chain, kind, value)  link(href, text=None, text_html=None)
ticker_link(chain, mint, symbol)  wallet_link(chain, addr, text=None)
# zones (each returns balanced HTML or None)
head(kind, figure=None, chain=, mint=, symbol=, slot_html=, tag=)
who(chain=, wallet=, name=, phrase=, quality=, assessed=, money_shown=)
sub(*bits)  sub_html(*bits)  why(kind, text_html)
row(label, value_html=None, *tail, qualifier=None, missing=None)
entry(marker, line_html, address=None)  more(n, where=)
panel(*items)  section(title, *items)  fold(title, *items)
ca(mint)  wallet_line(addr)  meta(chain=, tx=, tx_label=, dashboard=, bits=, dyor=)
# assembly
fit(lines, cap, note)                       # drops whole elements, never cuts a tag
card(head_html, top=(), panel_html=None, sections=(), fold_html=None,
     foot=(), budget=ALERT, cap=CAP, name="")
for_room(text, *bits, dyor=False)          # the room's context into the meta
shape(text) -> dict                        # lines, chars, quotes, folds, blocks, head, widths, emoji, meta, ca_lines
violations(text, budget) -> list[str]      # what card() raises on in strict mode
# keyboards
cb(*parts)  btn_width  fit_rows  copy_buttons(wallet, ca)  venue_buttons(pairs)
track_button(chain, token, state)  track_controls(chain, token, state)
keyboard(*rows, max_rows=3)
```

`clip` cuts plain text at a whole clause first ("Woke 4 minutes before the
buy"), else at a word with "…" -- only ever plain text, so it can never cut a
tag. `sentence` turns an intel headline into card words ("🔥 HEAVY
ACCUMULATION" -> "Heavy accumulation").

---

## 5. Mockups (exact HTML as sent)

Hrefs: `{chart}`, `{wallet}`, `{tx}`, `{dash}` per section 3.6.

**M1. Watch first buy, dormant whale, watching room** (`render.watch_alert`)
```
🟢 <b>BUY $4.2k</b> · <a href="{chart}">$ASTEROID</a>
Proven dormant whale · <a href="{wallet}">5tzFki…uAi9</a>
💤 Silent 33d (usually 2h) · verified

<blockquote>MC <b>$4.9M</b> · ▲ 9% since you watched
Liq <b>$332k</b> · 24h ▲ 45%
Worth <b>$312k</b> · first buy
Record <b>+$42.6k</b> verified · strong form</blockquote>

CA <code>7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr</code>
<i><a href="{tx}">Tx</a> · <a href="{dash}">Dashboard</a></i>
```
Keyboard: [📋 Copy wallet][📋 Copy CA] / [🔔 Track token]

Variants: home copy -- one market row, copy row only. DO NOT FOLLOW -- line 3
`⛔ Do not follow · deteriorating`, no good word, no Record row. Dormancy
confidence is a word: 70+ verified, 40-69 likely, under 40 weak; unchecked
`💤 Dormancy unverified · {reason}`; refuted `💡 Silent 11d (usually 9d) ·
not dormant for it` with the WHO saying what it is ("Infrequent whale").
Unverified history: no Worth tail; prior trades `· 36 earlier txs here`.
Worth floor `Worth <b>at least $41</b> · ETH alone`; unreadable `Worth
<i>could not be read just now</i>` (and no whale). Unpriced: `🟢 <b>BUY</b>`
and `Got <b>1.2M $ASTEROID</b> · <i>unpriced</i>`. (A first buy is never a
floor: only a top-up sums held clips, see M2.) Base: meta `Tx · Dashboard ·
Base`, every link Base's. `/testalert` renders `audit.sample_alert`'s
payload (the judge's own key set, minus `mcapAtWatch`) as the home rooms
get it: `ops.cards.wallet_alert`, which draws with `render.alert_card`.

**M2. Watch top-up** (`render.watch_dca`)
```
➕ <b>ADD $548</b> · <a href="{chart}">$HIGGS</a>
Dormant wallet · <a href="{wallet}">DVhgYJ…b27c</a>
💡 Light top-up · low conviction

<blockquote>MC <b>$1.1M</b> · ▼ 74% since you watched
Liq <b>$96.0k</b> · 24h ▼ 12%
Holds <b>$12.9k</b> · was $12.3k, ▲ 4.5%
Buys <b>23</b> · no sells</blockquote>

CA <code>DoVAVzViX8Bjy3r15nwikSaSbzE6dV4ovd28aWpJpump</code>
<i><a href="{tx}">Tx</a> · <a href="{dash}">Dashboard</a></i>
```
Keyboard: [📋 Copy wallet][📋 Copy CA] / [⚙️ Tracking on]. The conviction
headline in words (`DCA / ADD` -> "DCA top-up", bare `ADD` -> "Top-up"), the
band, "conviction" -- no number. Partial walk `Buys <b>at least 23</b>`;
summed clips `Buys <b>37</b> · 2 summed here · 3 sells`; a good verdict's
Record replaces Liq. The payload is `watch._note`'s and carries the chain,
the token snapshot (Liq / 24h), the summed clip quantity and the first
buy's CACHED worth -- nothing else is re-read. No walked position (always
off Solana): `Buys <b>at least 3</b>` (the watch's own count), and the
worth row instead of Holds -- `Worth <i>not re-read for a top-up</i>` when
the cache expired (no read was attempted, so never "could not be read").
"whale" only beside a printed WORTH over the line: a Holds row is a bag,
so `Dormant wallet` over `Holds <b>$12.9k</b>`. The WHO follows the first
buy's stored dormancy check (`intel.first_buy_dormancy`: `Re-entry
wallet`); a top-up is never re-assessed, so no 💤 line of its own. A held
clip nobody priced: `➕ <b>ADD AT LEAST $548</b>`; all unpriced: `Got
<b>1M $HIGGS</b> · <i>unpriced</i>`.

**M3. Tracked wallet buy** (`alerts.buy_card` + `alerts.deliver`) --
SUPERSEDED 2026-10-14: the tracked buy, sell and moved-out cards are the
TRADE cards of section 10 (no panel, no record, no room meta, no
`trade_note` line). Kept as the record of the v3 port.
```
🟢 <b>BUY $1.1k</b> · <a href="{chart}">$BOCCA</a>
UncleWhale · <a href="{wallet}">EhSeHY…o7Wt</a> · inconsistent

<blockquote>MC <b>$109k</b> at entry
Holds <b>$1.1k</b> · 1.01% of supply
Record <b>−$50.7k</b> · 9 of 55 sells won</blockquote>

CA <code>BoCCa7sW1pQm3n8FzD2yTqk9XvR4LcJhUe6GtYb5pump</code>
<i><a href="{tx}">Tx</a> · <a href="{dash}">Dashboard</a> · your list · DYOR</i>
```
Keyboard: [📋 Copy wallet][📋 Copy CA] / [⚡ Jupiter][🔫 Photon][🐂 BullX] /
[🔔 Track token]. ADD: `➕ <b>ADD $1.1k</b>` and, when a category note fired,
`💡 Heavy DCA · 4th buy in 7d` (`alerts.trade_note`: a fact about the trade,
in the body every room reads; "new position" is never one), and what it
added to: `Before <b>30.3M $BOCCA</b> · $3.3k cost · held 2d` (the ledger's
bag; the cost only when the whole bag was priced; the first row to go when
the panel is full). `Liq` only when a reading the bot already took carried
it (`enrich`'s index reading, else the market cache) -- never defaulted.
Record from the LEDGER, never counting the card's own trade: `Record
<i>none before this buy, older history unread</i>` / `Record <i>could not
be read just now</i>`. Balance unread: `Holds <i>balance unread</i>`; a
held share under 0.005% is `&lt;0.01% of supply`. Unpriced: no figure,
`Got <b>10.1M $BOCCA</b> · <i>unpriced</i> · paid 7.3 SOL`, `MC <b>$109k</b>
now · entry not priced` (a priced buy with no supply: `MC <b>$109k</b> now`
alone). An unnamed token: `$?` and "N tokens", never the address's first
characters. DO NOT FOLLOW: the ⛔ line, no Record row. Group list:
`… · group list as my whale · DYOR`.

M4 take profit, M5 full exit, M6 moved out, M8b the tracked follow-up and
the confluence / distribution digests are LIVE as below (a tracked reply has
the WHO line too, and the Sold row carries the cost: `Sold <b>35%</b> for
$805 · 2.1x on $385 cost`); `tools/card_fixtures.ALERT_FIXTURES` renders
every variant. The rest -- M7 3x, M8 watch follow-ups, M9 volume, M10
coordinated, the other digests, M16 ops, M17-M25 panels -- are the targets
of the pending ports and follow the same grammar:

```
💰 <b>TAKE PROFIT +$420</b> · $BOCCA       🚪 <b>FULL EXIT +$100</b> · $Vent
UncleWhale · EhSeHY…o7Wt · inconsistent    (only when the balance was READ empty)
| Sold <b>35%</b> for $805 · 2.1x on cost  | Sold <b>all</b> for $165 · 2.5x on cost
| MC <b>$231k</b> at sale · $109k avg entry| MC <b>$100k</b> at sale · $40k avg entry
| Kept <b>65%</b> · held 3h                | Held <b>1d 4h</b> · bag closed

📤 <b>MOVED OUT 40%</b> · $BOCCA           🚀 <b>3x SINCE BUY</b> · $BOCCA
💡 To a known exchange · likely a cash-out | MC <b>$327k</b> · $109k at its buy
| Sent <b>1.2M $BOCCA</b> · 60% kept       | Peak <b>at least 3.4x</b>
| Cost <b>$440</b> · ≈$1.1k now, not proceeds | Sold <i>no sell seen since its buy</i>

⏱ <b>1h · ADDED $2.3k</b> · $HeeHaw        📊 <b>VOLUME 7.1x</b> · $HIGGS
| Token <b>▼ 10%</b> since the alert       Held 4 readings in a row · not one spike
(unknown: NOTHING SEEN + Basis row)        | Volume <b>$1.9M</b> 24h · was $268k

🔔 <b>2 TRADES · NET +$166</b> · $HIGGS     🔥 <b>CONFLUENCE $6.2k</b> · $BOCCA
MC $1.1M · ▼ 12% since tracking began      3 tracked wallets within 8m · MC $109k
| ➕ <a>Whale</a> added <b>$586</b> · tx    | 1. <a>UncleWhale</a> <b>$3.1k</b> · inconsistent
| <code>284f91…full…</code>                | <code>EhSeHY…full…</code>
<i>Dashboard · since 00:52 UTC · ends in 8h 59m</i>

🚨 <b>INCIDENT</b> · Base poller stalled   🔬 <b>SCAN</b> · $HIGGS  (PANEL: titled sections)
High severity · seen 4 times · since 03:12 UTC  <blockquote><b>Market</b> …</blockquote>
| Last block <b>21,404,113</b> · 14m behind  <blockquote><b>Top wallets</b> …</blockquote>
<blockquote expandable><b>Repair packet</b> …</blockquote>
```

---

## 6. What left the alert cards, and where it went

| What | Where |
|---|---|
| Buy score, Signal score, "(not a wallet rating)", "🏅 Verified PnL" icon | Dashboard alert row and wallet page; the Record row keeps the PnL |
| Conviction number | Words in the 💡 line ("Light top-up · low conviction") |
| Dormancy confidence number | One word in the 💤 line (verified / likely / weak / unverified) |
| Lifetime / recent-form sentence | The good word on WHO, "strong form" on Record |
| "held ~$158 before", "net ≈ −$66.9k", "last 32 txs" | Dashboard; the Buys row says "at least" for a partial walk |
| Token quantities, venue (PumpSwap), full token name | Dashboard; a quantity stays only when unpriced (the Got row) |
| 👤 Buyer `<code>` line | 📋 Copy wallet button + the linked short form on WHO |
| "Chart · Tx · Wallet · Dashboard" row | Ticker link, WHO link, Tx and Dashboard in the meta |
| "🔔 Tracking: active · expires in …", "one-off" | The track button's label |
| 📌 recipient header, TESTING_NOTICE | The meta: "your list" / "group list as X" · DYOR |
| Second judge reason | WHY_GLANCE_MAX = 1; "silent for N days" (restates "dormant") and "wallet holds $" (restates Worth) are skipped unless they are the only reason |
| Chart / 📊 Dashboard buttons on tracked cards | Text links only |

---

## 7. The test contract

Registry: `tools/card_fixtures.py` -- `ALERT_FIXTURES` (every card on cardkit,
each a `Fixture(name, build, budget, kind, traits, wallet, mint, state)`
built through its real renderer, keyboard and room meta) and `GALLERY`
(ALERT_FIXTURES + every pending card). `skeleton_problems(text, keyboard,
fixture)` is the one checker the tests and the gallery share.

`test_every_alert_card_follows_the_one_skeleton` (CARDKIT_STRICT=1):

- S1 Telegram accepts it (tag set, nesting, no bare `<`/`&`, <= 4096).
- S2 budget lines / chars / quotes (exactly 1 on ALERT/DIGEST) / folds.
- S3 blocks: no `\n\n\n`, no edge newlines, quote spacing, 3 blocks.
- S4 line 1 `^{icon} <b>{TAG}</b>( · …)?$`, the kind's icon, the tag CAPS
  once money/durations/multiples/percents/arrows are removed, <= 40 wide.
- S5 TOP 1-4 lines, 1-2 emoji (the second a reason icon at a line start),
  line 2 links the wallet's short address on single-wallet cards.
- S6 PANEL rows start with a LABEL, an entry marker / "1.", or are `<code>`
  only or "and N more"; <= LINE_MAX; no emoji inside rows; <= 4 rows.
- S7 the CA line once, in the FOOT; the meta last, no emoji; DYOR once and
  last on tracked / crowd cards. A watch card (first buy, top-up, home
  copy) also prints the buyer once as `Wallet <code>{full}</code>` under
  the CA (owner 2026-10-21: "Cant even copy buyers address but only meme
  ca" -- the copy button fails on some clients); that one line rides
  outside the line and character budgets, and any other is refused.
- S8 keyboard row 0 copies the wallet (single-wallet) and the CA (token).
- S9 <= 3 rows; no row truncates; callbacks <= 64 bytes; no Chart/Dashboard
  url button; 🛑 only on a tracking update, alone; the watching room's /
  tracked card's last row is the track button matching the state; none on a
  home copy or a reply.
- S10 forbidden: x/100, methodology words, retired vocabulary ("topped up",
  "DCA / add", NOTABLE, "[CATEGORY]"), retired emoji 📌👤🪙🎯◆🏅🔵🟠⚪⚫❔,
  "Tracking:", "one-off", "expires in", TESTING_NOTICE, `<b>Buyer</b>`,
  `<b>CA</b>`, `~$`, an ASCII minus before money, `$0`, a row of 3+ links,
  a CAPS word below line 1 outside `CAPS_OK` / `$TICKER` / `<code>` / `<a>`,
  "expires in expired".

Honesty variants asserted on the fixtures: H1 unpriced (no figure, "unpriced",
no $0) · H2 floor (AT LEAST) · H3 history unread / 0 / 36 · H4 whale only
beside money · H12 ledger unreadable / empty · H13 DO NOT FOLLOW.

Also: `test_cardkit_formats` (the number words), `test_every_card_piece_is_
telegram_html_and_unknown_is_never_zero` (every helper with hostile input),
`test_a_tracked_card_is_one_body_in_every_room_with_the_room_in_its_meta`
(the call through `alerts.deliver`), and the owner's pinned
`test_any_alert_card_is_short_precise_and_lets_you_copy_the_buyer`
(S1-S10 on the glance fixture through `app._watch_card` and the home copy,
plus the copy_text of row 0).

A new card is not shipped until it is in `ALERT_FIXTURES` (or `GALLERY` for
a panel) and keeps the contract.

---

## 8. Migration

Porting order, one family per commit, the full suite each time:

1. DONE `audit/cardkit.py` and its tests; render re-exports.
2. DONE `alert_card` (`watch_alert`, `watch_dca`), `app._watch_card` (no
   footer), `alert_keyboard`, `track_button`. `track_offer` deleted.
3. DONE `alerts.buy_card`, `sell_card`, `transfer_card`, `confluence_card`,
   `alert_buttons` (`cardkit.keyboard`; `_track_row` is a list of ROWS), and
   `deliver`: every tracked card gets this room's meta (`KIT_KINDS` and the
   📌 `_header` / `with_header` are gone); a crowd card gets DYOR alone and
   keeps its tracking button (a distribution's kind is "sell" but it is a
   first card). A sell's category note ("sold 100% of the position") is its
   💡 line (`trade_note`, passed by `app._on_leg`) -- all of this step
   superseded for the tracked trade cards by section 10 (2026-10-14:
   `deliver` adds nothing to them, `trade_note` is gone). PENDING
   `dcord/alerts.send` (drop TESTING_NOTICE, add `cardkit.wallet_line` --
   Discord has no copy buttons); `TESTING_NOTICE` stays defined for it.
4. DONE `alerts.followup_card` (DYOR in its own meta) and
   `followup_buttons`, sent by `followup_worker` for TRACKED follow-ups (its
   TESTING_NOTICE append deleted); `render.followup` (the copy row and the
   wallet's Dashboard link from `followup_worker`, for WATCH follow-ups),
   `tracked_multiple` (`multiples_pass` already sent the copy row).
5. DONE `tracking_update` (copy CA + the panel's controls,
   `render.tracking_update_keyboard`; the token page as Dashboard),
   `wallet_track_update` (copy wallet; `Wallet <code>` in the foot),
   `roster_update_card` (three wallets between promoted 🟢, demoted 🔴,
   went quiet 💤 and newly judged 👁️ -- one first to each kind that has
   any, so a removal always keeps one; a sub line "{N} newly judged · {W}
   worth watching · {Q} went quiet" (a floor says "at least"); tails
   while they fit: realised, where it was found ("via /scan $BONK", "#3
   trader on $WIF"), the position win rate ("62% of 13 won in 90d" /
   "61% won"), a demotion's reason in words ("recent form weak", never
   the judge's CAPS line); the count, who keeps their record and "judged since
   {time}, found by scans and plays" in the meta; the good-wallets page as
   Dashboard, `wallet_roster._dashboard`).
6. DONE `render.volume_surge_card`, `render.coordinated_card` (pure, called
   from `wallet_alpha_alerts`, keyboards in the dispatch meta: [📋 Copy CA] /
   [📋 Copy funder][📋 Copy CA]).
7. DONE `ops/cards` (card, incident, repaired, repair_failed, qa; OPS
   budget, the caveats in ONE fold as "Against" / "Not known");
   `setup_needed` deleted (no caller). `ops.cards.card` does NOT refuse
   wallet-event categories: it is the home room's card for a sell, which
   has no `wallet_alert` card -- a wallet category borrows its kind's icon
   (🔴 LARGE SELL). PENDING `ops/digest`, usage alerts, `notify`,
   `ops/telegram` replies. (`outcome_card`: DONE, deleted with step 5.)
8. PARTLY DONE panels and command replies (`render.sec` -> titled boxes).
   DONE the announcements and screens: `changelog.card`, `announce.post`,
   `broadcast.card` / `recipients`, `intro` (greeting, setup pages, nudge,
   addressing card), `helpmenu.panel`.
   DONE (8a) the command replies in the table above. The PANEL grammar they
   share: line 1 `{icon} <b>{TAG}[ figure]</b> · {ticker | scope}`; TOP at
   most 4 lines (the WHO line on wallet panels); the numbers in ONE untitled
   box; then titled boxes, `render._kit_section(title, rows, scope)` =
   `<blockquote><b>Title</b> · <i>scope</i>` then the rows, at most six
   quotes in all; one fold for caveats or full addresses; FOOT `CA <code>` (token panels)
   or `Wallet <code>` (wallet panels) + the italic meta (`render._kit_meta`,
   trusted parts: links, `<code>/command</code>`). A LIST (watchlist,
   dormant buyers) is one box of numbered entries -- `1. …` / detail /
   `<code>{full}</code>` -- bounded by `render._bounded(entries, room,
   total=)` BEFORE it is boxed (one quote is one `fit()` element) and
   counted against every row, "and N more". A destructive button sits alone
   on the last row of a panel. `card_fixtures.empty_space` (S3) rejects a
   line showing nothing, an empty tag, a double or edge space.
   PENDING (8b) `top_traders_card` / `top_wallets_card`, `progress`,
   `scan_busy`, `scan_cancelled`, `wallet_chain_ask`, `wallet_offer`,
   `watch_list_confirm` / `watch_list_stopped`, `daily_report`
   (`access.locked_message` is on v3 now, with the group hint inside).

   Trap from this port: Telegram cannot nest a `<blockquote>`, and a v3
   card has quotes of its own -- so `broadcast.card` (which quotes the
   proposed message) opens the inner quotes up, every word kept. A card
   that quotes another card must do the same, or Telegram refuses it whole.

Before rollout: /testalert on the owner's phone (iOS, Android, Desktop) to
check the gap after `</blockquote>` (`QUOTE_GAP`), that `copy_text` buttons
render for group members, and that line 1 and WHO stay on one line at 360px.
Then bump `changelog.py` (user-visible) and ship.

Risks: Telegram clients older than late 2024 may not draw `copy_text`
buttons; the buyer is then one tap away through the WHO link (the wallet page
shows the full address) but not copyable in one tap -- the fallback is
`cardkit.wallet_line(wallet)` in the FOOT (+1 line, still within 9). The
DIGEST budget assumes ENTRIES = 3. The "⚙️ Tracking on" button opens the
existing tracking form in place of the alert (the `a:tk:ed` handler); a
read-only panel callback would keep the alert visible and is a follow-up.

---

## 9. The gallery

```
python tools/card_gallery.py [--out PATH] [--only NAME]
```

One self-contained HTML file (default `E:/dev/rt-design/gallery.html`):
every card in `GALLERY` in Telegram's dark theme on a 390px phone -- the
bubble, `<b> <i> <u> <s> <code> <pre> <a> <blockquote>` (expandable quotes
folded behind "show more"), the inline keyboard (copy / url / callback,
truncated where Telegram truncates), the parent's quote above a reply, a
title naming the renderer and state, lines / chars / line-1 width. Each card
is validated: Telegram refusal risk (red), the v3 contract on converted cards
(red), the gap to v3 on pending ones (amber). Offline: sockets are refused
before anything is imported and the store is a temp directory. Exit status 1
when any card would be refused or could not be rendered.

---

## 10. Tracked trade cards (owner 2026-10-14)

Owner, with our tracked SELL card beside another bot's BUY card: "this
alerting is bad, and I cant' understand when I look at it. Fix it, take
reference from second image". The v3 sell read `✂️ TRIM −$21 · $Jandi` -- a
$21 trade at a glance, for a 99% sale -- said its verdict twice (`poor
record`, then `⛔ Do not follow · poor`), boxed ratios with no sentence of
what happened, and hid the one meta fact that mattered (`sold 5h 53m ago`)
between `Dashboard` and `group list as … · DYOR`. The owner's call overrides
the v3 panel rule for these cards ONLY: a tracked single wallet's own trade
-- `alerts.buy_card`, `alerts.sell_card`, `alerts.transfer_card`, live
(`app.evaluate`, `app._transfer_out`) and caught up
(`tracked_outcomes.position_pass`) -- is `cardkit.trade_card`:

```
🔴 SELL 99% · $Jandi on Raydium              line 1: icon, bold EVENT[ n%], ticker linked, venue
👤 HBLvNQ…rRJm · poor record                 the wallet linked; ONE quality word, none if unassessed

HBLvNQ…rRJm sold 8.4M $Jandi for $288        the SENTENCE, before any number
💸 Realised −$21 · 0.9x on $309 cost · held 7m
✊ Kept 1%
📊 MC $34.2k at the sale · avg entry $36.7k · now $19.6k

💊 $Jandi | DS | GMGN | PH | BE | Tx          each a link; only the sites the chain has
Qb7fGETNkskcgJPNVqfbYz8H8SpNrNknH1B6faomXJG   the CA in <code>
Wallet HBLvNQ7wDk3mPq9XzR2sYt5uVb8nC4eF6gH1jK2LrRJm   the wallet in <code> (2026-10-21)
⏱ 5h 53m late                                italic, only when >= 10 min after the trade
```

```
🟢 BUY $Tailing on PumpSwap
👤 mitchalt

mitchalt swapped 2.98 SOL ($318) for 23.3M $Tailing @ $0.0000136
✊ Holds 23.3M $Tailing (2.39% of supply) · uPnL −$1
📊 MC $13.3k

💊 $Tailing | DS | GMGN | PH | BE | Tx
HsrJz1Crk8cNWiFu9eRMYgvnVu8zzti3Rz7rWRNkpump
Wallet 7mtcHaLt9xQwErTyUiOpAsDfGhJkLzXcVbNm4321Qw8e
```

**Event words.** 🟢 `BUY` (a new position) / `BUY MORE` (the chain read
after it, or RayTrack's open ledger bag, says it held the token before:
"was N before"); 🔴 `SELL n%` (partial -- TAKE PROFIT and TRIM are no
headline words, the 💸 line says profit or loss) / `SOLD ALL` (the ledger's
verified exit only; a flat bag with an unread balance is a plain `SELL`,
"(all RayTrack saw)", "✊ Kept balance unread"); 📤 `MOVED OUT n%`. " · "
sits between a share and the ticker, and only there. The venue is the
transaction's own (`enrich.venue` of Helius' `source`; "System Program" and
UNKNOWN are no venue), dropped when line 1 would pass 40.

**The sentence.** `{name} swapped {paid} for {got}[ @ {price}]` /
`{name} sold {qty} for {proceeds}` / `{name} sent {qty} to {dest}`. Paid
and proceeds are where the wallet ENDED UP (`flows`, net, fee in): "2.98
SOL ($318)", "14k USDC" (the leg's `quote_stable`), "$288" when only the
stored dollars are known (the catch-up), "7.3 SOL (USD unpriced)" when no
SOL price was read, "an unpriced amount" for a sale nobody could price --
never $0. The price is the trade's own (3 significant figures), dropped
before the line passes 72. A destination is named only from evidence (a
known exchange, "likely a cash-out"; a nickname; else the short address).
No fee is printed: the parsed leg does not carry it apart.

**The lines** (2-4 body lines, each opening with its icon): ✊ what it
holds (`Holds q (s% of supply)[ · was q before][ · uPnL ±$]` -- uPnL on the
ledger's bag after the buy, only when that bag was priced WHOLE and a price
is known) or what it kept (`Kept n%[ after this sale · traded again since]`,
nothing on a full exit, `Moved its whole bag` for a whole move -- with
"not a sale, no proceeds"); 💸 the money (`Realised ±$ · m x on $cost cost
· held d`, "on priced part" for a part-priced bag, `Realised unknown, …`
with the reason -- never $0); 📊 the market (`MC $ · Liq $ · avg entry MC
$` for a buy at its own price, "now" only when it is today's; `MC $ at the
sale · avg entry $ · now $` for a sale; `Cost $ · ≈$ now, not proceeds` for
a move).

**No room context.** `alerts.deliver` sends these bodies exactly as built:
no "your list", no "group list as …", no DYOR (the Dashboard is the 💊 line's last link), no
TESTING_NOTICE. Crowd cards (confluence / distribution) keep v3 and DYOR.
No record line: the wallet's standing is its ONE stored word ("poor
record", "do not follow", the rung) and its dashboard page.

**Contract.** `cardkit.TRADE` (10 non-blank lines, 900 visible chars,
exactly 0 quotes, no fold) and `cardkit._trade_problems`: 3 blocks (head +
👤 line / 2-4 body lines / links + CA + optional late line), one icon per
line, the sentence without emoji (it may wrap, to 96), other body lines <= 72, the foot exactly
links, CA, `Wallet <code>…</code>` (2026-10-21; T6 requires it once), and
"⏱ … late" when late. `tools/card_fixtures._trade_skeleton`
(T1-T8) adds the event words, the wallet link, the sentence's verb, no room
clutter and the v3 keyboard rules; every TRADE fixture is in
`ALERT_FIXTURES` with `budget="trade"`. Tests:
`test_a_tracked_sell_reads_like_the_owners_reference_not_a_ratio_wall`,
`test_a_tracked_buy_reads_like_the_owners_reference_with_venue_and_upnl_only_when_known`.

### 10.1 Size tiers on the tracked BUY card (owner 2026-10-21)

Owner: "the cards. They are so small. so meaning less. If a wallet aped 1k,
it should pop a decent alert with decent history, if its 500, it should be
okayish for now if its 1k-5k, a lot detailed, if its 5k+ ... detailed
analysis ... I want my dormant wallets to be handled with care."
`alerts.buy_tier` -> `cardkit.size_tier` (the one decider) picks the card;
`app.evaluate` reads the verdict once and, for detailed / full, runs
`services/alert_brief.gather` in ONE `asyncio.to_thread` hop before the
per-room loop (3 reads detailed, +1 for a dormant wallet's prior wake-ups,
5 full; none below). The judgement is `services/wallet_potential.potential`.

```
compact  < $500, unpriced, or a floor    the card above, exactly
standard $500-999                        BUY $750 · $X on line 1, + 🧠 {potential}
detailed $1k-4,999, or a DORMANT wallet  + a Wallet box (<= 5 known rows:
                                           Silent (a waking leads) / Record /
                                           Form / Roster / Calls / Activity /
                                           Token / Age) + ONE 🧭 {potential}
full     $5k+                            + token age and 24h vol on 📊
                                           + a Signals box (Funded / Early /
                                           Worth)
```

```
🟢 BUY $700 · $BOCCA on PumpSwap
👤 UncleWhale · consistent

UncleWhale swapped 4.67 SOL ($700) for 10.1M $BOCCA @ $0.0000694
✊ Holds 10.1M $BOCCA (1.01% of supply) · uPnL +$399
📊 MC $69.4k · now $109k
▌Wallet
▌Silent 45d · usually 3d · verified · woke 2x
▌Record +$18.2k realised · 58% of 31 won
▌Form quiet over 90d · lifetime proven
▌Roster on Good wallets · proven dormant
▌Calls 6 tracked buys · 2 reached 2x
🧭 Good wallet

💊 $BOCCA | DS | GMGN | PH | BE | Tx | Dashboard
BoCCa7sW1pQm3n8FzD2yTqk9XvR4LcJhUe6GtYb5pump
Wallet EhSeHYLmrU26EAPd43G4TtqoGUBQpByLijPxhembo7Wt
```

Honesty: every row only when its value was READ (a failed read is named in
the brief and leaves its row out); a failed verdict read is "🧭 Not judged",
never "no record"; thin history is "Too early to judge" / "dormancy
unverified · thin history", never weak, bad or refuted; the dormancy word is
`intel.dormancy.verdict_for`'s; prior wake-ups count watch EVENTS, never
rooms, "at least" when the read of them hit its LIMIT; "1st buy on
record", never "first buy"; a floor is "at least $X", no figure on line
1, no uPnL, no avg entry. The review's rules (2026-10-21): a waking (the
`Silent` row leading, dormancy handed to the verdict) needs the STORED
verdict DORMANT and a recorded silence that agrees (`alerts._waking`:
longer than `ACTIVE_DAYS`, dormant against a rhythm long enough to
judge) -- RayTrack's recorded trades alone have holes, and a stale
DORMANT outlives the waking; the 🧭 reason leaves out what the box
above shows (`alerts._box_facts` -> `potential(shown=)`), so the example's line is the word
alone; the Calls read is the newest 20, "last 20 tracked buys" when
full; no verdict row is "not assessed yet", never "no record".
Contract `cardkit.TRADE_DETAIL` (22 lines: the largest full BUY MORE is
21) with
`_trade_problems(detail=True)`; fixtures `5A Tracked wallets · size tiers`.
Tests: `test_owner_tracked_buy_cards_grow_with_the_size_they_know`,
`test_owner_tracked_buy_path_store_round_trips_per_tier`,
`test_owner_dormant_tracked_buy_is_handled_with_care`,
`test_owner_a_failed_read_is_never_a_finding_on_a_tiered_card`,
`test_owner_the_buyer_address_is_tap_to_copy`.
