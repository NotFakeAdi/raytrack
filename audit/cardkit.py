"""RAYTRACK CARD SYSTEM v3: one skeleton for every card the bot sends.

Owner, 2026-10-10, about every alert card: "aren't looking good,
unorganised, poor texting and formatting ... I want every one of them to look
perfect not scattered, if you gotta add more space do it. But design it like
a pro with 10 years of frontend experience." The cards had grown one at a
time: a dozen emoji per card, a bold label here and an italic value there,
the buyer's full address as a 44-character line, a row of links, a tracking
footer, scores out of 100 -- each card its own layout. This module is the
whole vocabulary now, and `card()` is the only way one is assembled:

    TOP    HEAD  {icon} <b>{TAG}[ {figure}]</b> · {ticker link | subject}
           WHO   {name | phrase} · <a href="{wallet}">{short}</a>[ · {quality}]
           SUB   {one summary sentence}   (instead of WHO on crowd/token cards)
           WHY   {why icon} {one sentence}                         (optional)

    PANEL  <blockquote>{label <b>value</b> · tail}…</blockquote>   (1 to 4 rows)

    FOOT   CA <code>{full CA}</code>
           <i>{Tx · Dashboard · chain · room · DYOR}</i>

One blank line between blocks and none inside one. Telegram has no font
sizes, so the hierarchy is built from what it does have: bold CAPS for the one
event tag (it never wraps at 40 wide), a quote for the one box of numbers,
`<code>` for what is meant to be copied, italic for context. The full spec and
the test contract are in `docs/CARD_SYSTEM_V3.md` and
`test_every_alert_card_follows_the_one_skeleton`.

ONE EXCEPTION, the owner's call (2026-10-14, "take reference from second
image"): a tracked wallet's own trade is `trade_card` -- the event, the 👤
wallet line, a sentence of what happened, ✊/💸/📊 lines, the links and the
CA, no quote box -- measured by `TRADE` (section "trade cards" below, and
section 10 of the doc).

SIZE TIERS (owner, 2026-10-21: "If a wallet aped 1k, it should pop a decent
alert with decent history"): `size_tier` is the ONE decider of how much card
a buy earns -- compact / standard / detailed / full at SIZE_STANDARD,
SIZE_DETAILED, SIZE_FULL -- and the bigger cards are measured by
`TRADE_DETAIL` (a trade card plus up to two titled sections and one 🧭
verdict line) and `DETAIL` (a v3 card plus the same). Below $500 nothing
changes.

IMPORTS: only the standard library and `audit.chains`, so `audit/` still
imports nothing from data/, intel/, ai/ or services/, and nothing top-level.
`render.py` imports this module and re-exports `esc`, `money`, `signed`,
`fit`, `cb`, `fit_rows`, `btn_width` and `copy_row` so existing call sites keep
working.

ESCAPING CONVENTION (the one rule that keeps every card Telegram-valid):
  * a parameter named `text`, `label`, `missing` or `*bits` is PLAIN text and
    is escaped here;
  * a parameter ending in `_html` (and `figure`, `value_html`, `tail`) is
    trusted HTML built by this module;
  * `money()` / `usd()` output is already escaped (`&lt;$1`) and must never be
    escaped again.
  * `link()` escapes the href itself (`&` -> `&amp;`): pass it a RAW url.
"""
from __future__ import annotations

import html
import os
import re
import time
import unicodedata
from dataclasses import dataclass

from . import chains

CAP = 4096
ZONE_GAP = "\n\n"
# The gap around a quote box. Telegram draws a quote with its own margin, so
# a blank line beside it doubled the space: the owner's phone showed a hole
# above and below every panel ("I dont think this is the updated card",
# 2026-10-10). No blank line on EITHER side of a <blockquote>; the box's own
# margin is the spacing.
QUOTE_GAP = "\n"
# Visible widths (emoji = 2). Line 1 never wraps at HEAD_MAX; TOP and PANEL
# lines aim for 36 and stop at LINE_MAX -- 50, not the 48 first drawn,
# because the longest FIXED honest phrase ("Record none yet, history before
# tracking not read") is 49 and a reader is owed it whole. `<code>` lines and
# the meta line are exempt (the meta may wrap).
HEAD_MAX, LINE_MAX, WHO_MAX = 40, 50, 44
PANEL_ROWS, ENTRIES, TICK_MAX = 4, 3, 12

# Telegram's Bot API limit on callback_data, in BYTES. Over it, the API
# rejects the WHOLE sendMessage (BUTTON_DATA_INVALID): the card never
# arrives. See `cb`.
CALLBACK_LIMIT = 64

# Button packing: a row fits while its WIDEST label times its button count
# stays inside this (`fit_rows`).
ROW_BUDGET = 34
ROW_MAX = 4


# ---------------------------------------------------------------- budgets --

@dataclass(frozen=True)
class Budget:
    """What one kind of card may spend. Lines are non-blank lines outside
    folds; chars are visible characters (tags stripped, entities unescaped).
    `exact` means the card carries exactly `quotes` panel quotes, no fewer."""
    name: str
    lines: int | None
    chars: int
    quotes: int
    folds: int
    exact: bool = False


ALERT = Budget("alert", 9, 700, 1, 0, True)
DIGEST = Budget("digest", 12, 1100, 1, 0, True)
OPS = Budget("ops", 10, 1200, 1, 1)
PANEL = Budget("panel", None, 3600, 6, 1)
# A LIST reply: PANEL's size, one box per entry plus a summary box (owner,
# 2026-10-16, /dormantlist: thirteen wallets in one quote "looks so packed
# up"). LIST_BOXES bounds the entries a renderer boxes; the rest are "and N
# more".
LIST_BOXES = 12
LIST = Budget("list", None, 3600, LIST_BOXES + 1, 1)
# A tracked wallet's own trade (owner 2026-10-14, `trade_card`): no quote
# box at all -- `exact` with zero quotes, so a panel creeping back fails.
TRADE = Budget("trade", 10, 900, 0, 0, True)
# The SIZE-TIERED cards (owner, 2026-10-21: "the cards. They are so small.
# so meaning less. If a wallet aped 1k, it should pop a decent alert with
# decent history ... 5k+ ... detailed analysis"). Below SIZE_STANDARD the
# cards stay TRADE / ALERT exactly; from it they are measured here:
#   TRADE_DETAIL  a tracked trade card at standard / detailed / full: the
#                 trade skeleton plus up to two titled sections (no emoji
#                 inside, `Label value` rows) and ONE 🧭 verdict line before
#                 the foot (`_trade_problems(detail=True)`);
#   DETAIL        a watch card at detailed / full (or a dormant first
#                 buy, `render.watch_tier`): TOP, the PANEL, up to two
#                 titled sections, the 🧭 line, FOOT (`_detail_problems`).
# Still no fold on an alert (the owner rejected folds, .185).
#
# TRADE_DETAIL's 22 lines are the largest card `buy_card` can build: a full
# BUY MORE (head, 👤, sentence, ✊, 📊, 💡) + a 5-row Wallet box and a
# 3-row Signals box, each with its title, + 🧭 + 💊, CA, Wallet, ⏱ late
# = 21 (review, 2026-10-21: 20 logged "[card budget] buy_card: 21 lines >
# 20" and raised under strict mode); one to spare, measured by the fixture
# "tracked buy more tier · full, late, with its 💡 note".
TRADE_DETAIL = Budget("trade_detail", 22, 1500, 2, 0)
DETAIL = Budget("detail", 20, 1500, 3, 0)

#: Every budget by its name -- the ONE map the fixtures' skeleton check and
#: the gallery read, so a budget added here is a budget they measure (each
#: kept its own dict, and a name missing from one raised KeyError there or,
#: worse, was measured by nothing).
BUDGETS: dict[str, Budget] = {b.name: b for b in (
    ALERT, DIGEST, OPS, PANEL, LIST, TRADE, TRADE_DETAIL, DETAIL)}

#: The titled boxes a DETAIL / TRADE_DETAIL card may add, and the rows each.
SECTIONS_MAX, SECTION_ROWS = 2, 5


# ------------------------------------------------------------- size tiers --
#
# ONE size decider for every alert card (owner, 2026-10-21: "if its 500, it
# should be okayish for now if its 1k-5k, a lot detailed, if its 5k+ any type
# of wallet i.e. whale dormant freshie. It should give detailed analysis").
# No second threshold anywhere: `ai/tiers.BIG_BUY_USD` READS `SIZE_FULL`.

SIZE_STANDARD, SIZE_DETAILED, SIZE_FULL = 500, 1000, 5000
# THE TOP TIER (owner, 2026-10-28: "every buy above 5k gets the best
# attention to details. above 10k even better"): "full" plus the line-1 word
# BIG BUY, the token's chart as the message's large preview (`app.
# _big_chart`) and the venue buttons. Every "full" reader takes it through
# `tier_at_least`, so a $10k buy never gets LESS than a $5k one.
SIZE_MAJOR = 10000
SIZE_TIERS = ("compact", "standard", "detailed", "full", "major")
_SIZE_RANK = {t: i for i, t in enumerate(SIZE_TIERS)}


def size_tier(usd, *, floor: bool = False, dormant: bool = False) -> str:
    """How much card a buy earns: "compact" (under SIZE_STANDARD, today's
    card exactly), "standard" ($500-999), "detailed" ($1k-4,999) or "full"
    ($5k+).

    The size must be KNOWN to earn a tier: an unpriced buy (None, never $0)
    and a FLOOR (`floor=True` -- `flows.usd_floor`: the SOL side unpriced,
    the stables summed alone; "at least $X" is not $X) are "compact".
    `dormant=True` (the stored verdict says DORMANT, `alerts.buy_tier`)
    lifts the tier to at least "detailed" -- the owner's "I want my dormant
    wallets to be handled with care" -- and never lowers one.

    ONE caller: the tracked buy card (`alerts.buy_tier`). No room setting
    moves these bars or turns the bigger cards off -- the `bars=` /
    `enabled=` parameters that claimed one were removed (review,
    2026-10-21: nothing passed them; the "tick the box" quote they cited
    is the Track modal's, .493). The watch cards are not tiered yet."""
    std, det, full = SIZE_STANDARD, SIZE_DETAILED, SIZE_FULL
    tier = "compact"
    try:
        v = None if usd is None or isinstance(usd, bool) else float(usd)
    except (TypeError, ValueError):
        v = None
    # NaN fails every comparison and inf is no size anybody paid: unknown.
    if v is not None and not floor and v == v and v != float("inf"):
        if v >= SIZE_MAJOR:
            tier = "major"
        elif v >= full:
            tier = "full"
        elif v >= det:
            tier = "detailed"
        elif v >= std:
            tier = "standard"
    if dormant and _SIZE_RANK[tier] < _SIZE_RANK["detailed"]:
        tier = "detailed"
    return tier


def tier_at_least(tier: str | None, floor: str) -> bool:
    """Is `tier` this size or bigger -- the ONE way a card asks "full or
    more?" (a `tier == "full"` test would hand the $10k tier less)."""
    return _SIZE_RANK.get(tier or "", -1) >= _SIZE_RANK[floor]


#: Line 1's word for the top tier's buy.
BIG_BUY = "BIG BUY"


def venue_row(chain, mint) -> list[dict]:
    """The trading sites for a token as url buttons (`TRADE_SITES`, full
    names): a big buy's one-tap way to the token on GMGN / Photon /
    Birdeye. Never Chart or Dashboard -- the card's text links those
    (S9)."""
    names = {"PH": "Photon", "BE": "Birdeye"}
    if not mint:
        return []
    key = chains.get(chain).key if chain else "solana"
    return venue_buttons((names.get(label, label), template.format(mint))
                         for label, template in TRADE_SITES.get(key, ()))


class CardBudgetError(AssertionError):
    """A card broke its budget or the skeleton while CARDKIT_STRICT=1."""


def _strict() -> bool:
    # Read per call: the tests switch it on around the cards they measure.
    return os.environ.get("CARDKIT_STRICT") == "1"


# ------------------------------------------------------------- vocabulary --

#: The only source of line-1 icons, keyed by kind. One icon per event.
ICON: dict[str, str] = {
    # trading (ALERT)
    "buy": "🟢", "add": "➕", "sell": "🔴", "trim": "✂️",
    "take_profit": "💰", "exit": "🚪",
    "multiple": "🚀", "followup": "⏱", "followup_tracked": "⏱",
    "volume": "📊", "coordinated": "🕸",
    # digests
    "tracking": "🔔", "confluence": "🔥", "distribution": "🔻",
    "roster": "🧭",
    # ops
    "incident": "🚨", "repaired": "✅", "repair_failed": "❌",
    "degraded": "🟡", "qa": "🧪", "ops_signal": "📡", "digest": "🧾",
    "usage": "🔋", "notice": "ℹ️",
    # announcements and commands (PANEL)
    "release": "🆕", "note": "📣", "approve": "📝", "lockdown": "🔐",
    "leaving": "👋", "welcome": "🤝", "locked": "🔒", "daily_report": "🗞",
    "price": "💹", "holders": "👥", "scan": "🔬", "progress": "⏳",
    "wallet": "🪪", "record": "📒", "bundle": "🕸", "watching": "👀",
    "dormant": "💤", "top_wallets": "🏆", "top_traders": "📈",
    "settings": "⚙️", "tracked_wallets": "📌", "flags": "🚩", "chats": "🗂",
    "status": "🩺", "notifications": "📡", "wallet_alpha": "🧭",
    "help": "📖", "done": "✅", "error": "⚠️", "test": "🧪",
}

#: The tag a kind prints when the caller passes none. Bold CAPS on line 1.
TAGS: dict[str, str] = {
    "buy": "BUY", "add": "ADD", "sell": "SELL", "trim": "TRIM",
    "take_profit": "TAKE PROFIT", "exit": "FULL EXIT",
    "multiple": "SINCE BUY",
    "volume": "VOLUME", "coordinated": "COORDINATED",
    "confluence": "CONFLUENCE", "distribution": "DISTRIBUTION",
    "roster": "GOOD WALLETS", "incident": "INCIDENT",
    "repaired": "REPAIRED", "repair_failed": "REPAIR FAILED",
    "degraded": "DEGRADED", "qa": "QA", "digest": "OPS DIGEST",
    "usage": "USAGE", "release": "RELEASE", "note": "NOTE",
    "approve": "APPROVE", "lockdown": "LOCKDOWN", "leaving": "LEAVING",
    "welcome": "WELCOME", "locked": "LOCKED", "daily_report": "DAILY REPORT",
    "price": "PRICE", "holders": "HOLDERS", "scan": "SCAN",
    "progress": "SCANNING", "wallet": "WALLET", "record": "RECORD",
    "bundle": "BUNDLE-LIKE", "watching": "WATCHING", "dormant": "DORMANT",
    "top_wallets": "TOP WALLETS", "top_traders": "TOP TRADERS",
    "settings": "SETTINGS", "tracked_wallets": "TRACKED WALLETS",
    "flags": "FLAGS", "chats": "CHATS", "status": "STATUS",
    "notifications": "NOTIFICATIONS", "wallet_alpha": "WALLET ALPHA",
    "help": "HELP", "done": "DONE", "error": "CAN'T DO THAT",
    "test": "TEST ALERT",
}

#: The reason icons. At most one reason line per card.
WHY_ICON = {"dormancy": "💤", "caution": "⛔", "linked": "🔗",
            "reason": "💡"}

#: Digest entry markers: the first character of an entry line.
MARKER = {"buy": "🟢", "add": "➕", "sell": "🔴", "exit": "🚪",
          "moved": "📤", "milestone": "🏁",
          # A sighting that was not a trade (a scan holder, a top trader).
          "seen": "👁️",
          # A roster removal STORED as "went quiet" before the quiet route
          # (`wallet_roster.legacy_quiet`): kept, never worded as a
          # removal. Every newer removal is a demotion (🔴).
          "quiet": "💤"}

#: The labels a row on an ALERT or DIGEST card may start with.
LABELS: frozenset[str] = frozenset({
    "MC", "Liq", "Worth", "Holds", "Kept", "Buys", "Record", "Got", "Sold",
    "Sent", "Cost", "Realised", "Held", "Token", "Peak", "Followed",
    "Volume", "Buyers", "Basis", "Not known", "Last block",
    "Refusals", "Issue", "Action", "Check", "In", "Out", "Now", "Entry",
    "FDV", "Stablecoins",
    # The size-tiered cards' section rows (owner, 2026-10-21): the wallet's
    # record, form, roster place, activity, its calls; the signals.
    "Form", "Roster", "Activity", "Calls", "Age", "Silent", "Linked",
    "Early",
    # A wallet with no recent form: its lifetime word under its own label
    # (owner, 2026-10-28: "Form lifetime unproven" read as a form).
    "Lifetime",
})

#: CAPS words that may appear below line 1 (units and acronyms).
CAPS_OK = frozenset({"CA", "MC", "UTC", "DYOR", "KOL", "FDV", "SOL", "ETH",
                     "BNB", "USD", "USDC", "USDT", "EVM", "RPC", "QA", "TX",
                     "DCA", "PNL", "NFT", "LP",
                     # Phantom's stablecoin, a unit like USDC ($FTR report:
                     # "swapped 2.5k CASH for ...").
                     "CASH",
                     # The 30-day record's source, named beside it on a
                     # big buy's Record row ("+$1.2k in 30d · GMGN").
                     "GMGN"})


# --------------------------------------------------------------- escaping --

def esc(text) -> str:
    """Plain text made safe for Telegram HTML. None is empty; 0 is "0"."""
    return html.escape(str(text if text is not None else ""), quote=False)


_TAG = re.compile(r"<[^>]+>")


def visible(html_text) -> str:
    """What a reader sees: tags stripped, entities unescaped."""
    return html.unescape(_TAG.sub("", str(html_text or "")))


_VS16, _ZWJ = chr(0xFE0F), chr(0x200D)
# BMP code points Telegram draws as a colour emoji even without VS16.
_BMP_EMOJI = set(range(0x2600, 0x27C0)) | set(range(0x23E9, 0x23FB)) | {
    0x231A, 0x231B, 0x2139, 0x2B50, 0x2B55, 0x203C, 0x2049, 0x24C2, 0x2B06,
    0x2B07, 0x2B05, 0x27A1, 0x2934, 0x2935, 0x3030, 0x303D, 0x3297, 0x3299}


def _is_emoji(ch: str, nxt: str = "") -> bool:
    o = ord(ch)
    return o >= 0x1F000 or o in _BMP_EMOJI or nxt == _VS16


def width(html_text) -> int:
    """Visible width: an emoji counts two, VS16 and ZWJ nothing, a wide CJK
    character two, everything else one. `…`, `·`, `−`, `▲` are one: they
    render at text width (unlike `btn_width`, which is the button rule)."""
    s = visible(html_text)
    n = 0
    for i, ch in enumerate(s):
        if ch in (_VS16, _ZWJ):
            continue
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if _is_emoji(ch, nxt) or unicodedata.east_asian_width(ch) in ("W", "F"):
            n += 2
        else:
            n += 1
    return n


def emoji_count(html_text) -> int:
    """How many emoji a reader sees (a VS16 sequence is one)."""
    s = visible(html_text)
    return sum(1 for i, ch in enumerate(s)
               if ch not in (_VS16, _ZWJ)
               and _is_emoji(ch, s[i + 1] if i + 1 < len(s) else ""))


def clip(text, limit: int) -> str:
    """PLAIN text cut at a word to fit `limit` visible width, with "…".

    Only ever plain text: a cut inside HTML is the bug `fit()` exists for.
    Used for free-text reasons and names, whose whole form is on the
    dashboard; never for a number."""
    s = " ".join(str(text or "").split())
    if width(esc(s)) <= limit:
        return s
    # A whole clause reads as a finished sentence; a word cut needs "…".
    # "Woke 4 minutes before the buy" beats "Woke 4 minutes before the
    # buy and moved…" -- both true, one of them designed.
    for sep in (" — ", "; ", ", ", " and ", " but ", " · "):
        head = s
        while sep in head:
            head = head.rsplit(sep, 1)[0]
            if width(esc(head)) <= limit and len(head) >= limit // 2:
                return head.rstrip(" ,;:·-")
    out = ""
    for word in s.split(" "):
        nxt = (out + " " + word) if out else word
        if width(esc(nxt)) + 1 > limit:
            break
        out = nxt
    if not out:                       # one long word: cut by characters
        out = s
        while out and width(esc(out)) + 1 > limit:
            out = out[:-1]
    return out.rstrip(" ,;:·-") + "…"


# ---------------------------------------------------------------- numbers --

def money(n) -> str:
    """$586 · $2.3k · $12.9k · $332k · $1.2M · $12M · $1.20B, ESCAPED.

    Something is not nothing: under fifty cents is "&lt;$1", never "$0" (a
    bare "<$1" is a start tag to Telegram's parser, which refuses the WHOLE
    message -- seen live on .191). Nothing may esc() this again."""
    v = float(n or 0)
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.0f}M" if a >= 1e7 else f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.0f}k" if a >= 1e5 else f"{sign}${a / 1e3:.1f}k"
    if a and round(a) == 0:
        return f"{sign}&lt;$1"
    return f"{sign}${round(a)}"


def signed(n) -> str:
    """+$420 / −$50.7k with a true minus (U+2212). 0 is "+$0": callers that
    must not print a zero use `usd_signed`."""
    return ("+" if float(n or 0) >= 0 else "−") + money(abs(float(n or 0)))


def usd(v, *, floor: bool = False, approx: bool = False) -> str:
    """A dollar figure in the system's words: None is "unpriced" (never $0),
    a floor "at least $41", a derived figure "≈$1.2M"."""
    if v is None:
        return "unpriced"
    if floor:
        return f"at least {money(v)}"
    if approx:
        return f"≈{money(v)}"
    return money(v)


def usd_signed(v, *, zero_ok: bool = False) -> str | None:
    """"+$420" / "−$50.7k", or None when unknown. A realised of exactly 0
    from the ledger is UNKNOWN (an unpriced sale), never "+$0", unless the
    caller says a zero is real (`zero_ok`)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f == 0 and not zero_ok:
        return None
    return signed(f)


def mult(m) -> str | None:
    """2.1x · 7.1x · 12x · 1,240x: one decimal under 10."""
    if m is None:
        return None
    m = float(m)
    if m < 10:
        return f"{m:.1f}x"
    return f"{m:,.0f}x"


#: A market reading whose cap is under this many times the buy it was read
#: for cannot be that token's cap at that buy: a $5.0k buy "at $3.5k MC"
#: (owner, 2026-10-21, $Dacity: "▲ 3,919x since the alert") was a reading
#: off by thousands. One rule for every card that prints a cap beside a buy.
CAP_MIN_BUY_MULTIPLE = 2.0
#: And no reading under this is ANY token's market cap: even a pump.fun
#: launch curve starts at several thousand dollars, so a cap of a few
#: dollars is a dust-priced leg or another token's row (owner, 2026-10-20:
#: "Best peak 213371x $SAPLING" -- this was `tracked_outcomes`'
#: MIN_CREDIBLE_ENTRY_MC, absorbed here so there is ONE rule, not two).
MIN_CREDIBLE_CAP_USD = 1000.0


def cap_fits(cap, buy_usd=None) -> bool:
    """Can `cap` be the token's market cap at a buy of `buy_usd`? A known
    cap under MIN_CREDIBLE_CAP_USD never can; with a known buy, a cap under
    CAP_MIN_BUY_MULTIPLE x the buy cannot either. Unknown cap (None, 0,
    unreadable): True (nothing to contradict) -- a missing cap is handled
    by its own caller as missing, never invented. Unknown buy: the floor
    alone. Every place a multiple is measured from a stored cap asks this
    ($Dacity, 2026-10-21: a child token's $3.5k cap became a 3,919x)."""
    try:
        c = float(cap)
    except (TypeError, ValueError):
        return True
    if c <= 0:
        return True
    if c < MIN_CREDIBLE_CAP_USD:
        return False
    try:
        b = float(buy_usd)
    except (TypeError, ValueError):
        return True
    if b <= 0:
        return True
    return c >= CAP_MIN_BUY_MULTIPLE * b


def move(pct, window: str | None = None) -> str | None:
    """"▲ 45%" / "▼ 10%" / "▲ 4.5%" / "▲ 12x": the arrow says the direction
    before the digits are read; one decimal under 10%, none above, a
    multiple from 10x up."""
    if pct is None:
        return None
    pct = float(pct)
    arrow = "▲" if pct >= 0 else "▼"
    times = 1 + pct / 100
    if times >= 10:
        body = mult(times)
    else:
        a = abs(pct)
        body = f"{a:.1f}%" if a < 10 else f"{a:.0f}%"
    return f"{arrow} {body}" + (f" in {window}" if window else "")


def share(pct) -> str | None:
    """35% · &lt;1%. A quantity ratio, never proceeds over cost."""
    if pct is None:
        return None
    pct = float(pct)
    if 0 < pct < 1:
        return "&lt;1%"
    return f"{pct:.0f}%"


#: A watch with NO END (owner, 2026-11-06: "if I do /watch ca, it puts
#: infinite time, means the alert will continue until I stop it"): its clock
#: is set this far ahead, so every `until > now` check keeps it live with no
#: special case. `endless` is the ONE reading of it: a span left past half of
#: it is "no end" on every card and the dashboard (`Countdown`), never
#: "36500d".
NO_END_S = 100 * 365 * 86400


def endless(seconds_left) -> bool:
    return seconds_left is not None and float(seconds_left) >= NO_END_S // 2


def dur(seconds) -> str | None:
    """45s · 12m · 8h 55m · 21h · 1d 4h · 33d. Two units only while the
    first is under 10; always lowercase."""
    if seconds is None:
        return None
    s = int(float(seconds))
    if s < 0:
        return None
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        h, m = s // 3600, (s % 3600) // 60
        return f"{h}h {m}m" if (h < 10 and m) else f"{h}h"
    d, h = s // 86400, (s % 86400) // 3600
    return f"{d}d {h}h" if (d < 10 and h) else f"{d}d"


def ago(ts, now=None) -> str | None:
    """"2h ago" -- late (caught-up) cards only: Telegram stamps every
    message, and a relative time on a live card goes stale."""
    if ts is None:
        return None
    gap = (now if now is not None else time.time()) - float(ts)
    words = dur(max(0, gap))
    return f"{words} ago" if words else None


def clock(ts) -> str:
    """"01:07 UTC" -- a digest's window in its meta line."""
    return time.strftime("%H:%M UTC", time.gmtime(float(ts or 0)))


def day(ts) -> str:
    """"9 Oct", or "9 Oct 2025" when it is not this year."""
    t = time.gmtime(float(ts or 0))
    out = f"{t.tm_mday} {time.strftime('%b', t)}"
    if t.tm_year != time.gmtime().tm_year:
        out += f" {t.tm_year}"
    return out


def _compact(n) -> str:
    a = abs(float(n or 0))
    sign = "-" if float(n or 0) < 0 else ""
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if a >= div:
            v = a / div
            s = f"{v:.1f}" if v < 100 else f"{v:,.0f}"
            return sign + (s[:-2] if s.endswith(".0") else s) + suf
    if a >= 100:
        return f"{sign}{a:.0f}"
    if a >= 1:
        s = f"{a:.2f}".rstrip("0").rstrip(".")
        return sign + s
    return sign + (f"{a:.3g}" if a else "0")


def amount(n) -> str:
    """"13.7M" / "2.96" / "1,274": a bare quantity, for where the unit is
    already said beside it ("was 30.3M before", "2.96 SOL")."""
    return _compact(n)


def qty(n, symbol=None) -> str:
    """"13.7M $BOCCA" / "13.7M tokens": a quantity always has a unit."""
    unit = tick(symbol) if (symbol and str(symbol).strip().lstrip("$")) else "tokens"
    return f"{_compact(n)} {unit}"


def short(addr) -> str:
    """"EhSeHY…o7Wt": first 6, last 4 -- the dashboard's form. Always a
    link, never inside <code> (copying it would give a broken address)."""
    a = str(addr or "")
    return f"{a[:6]}…{a[-4:]}" if len(a) > 14 else a


def tick(symbol) -> str:
    """"$BOCCA", escaped, cut at TICK_MAX characters plus "…". The symbol is
    display only; the CA is the identity."""
    sym = str(symbol or "?").strip().lstrip("$") or "?"
    if len(sym) > TICK_MAX:
        sym = sym[:TICK_MAX] + "…"
    return "$" + esc(sym)


def sentence(text) -> str:
    """"HEAVY ACCUMULATION" -> "Heavy accumulation": a headline from the
    intel layer, leading emoji and punctuation dropped, sentence case."""
    s = str(text or "")
    i = 0
    while i < len(s) and not s[i].isalnum():
        i += 1
    s = " ".join(s[i:].split())
    if not s:
        return ""
    words = []
    for j, w in enumerate(s.split(" ")):
        keep = w in CAPS_OK
        w = w if keep else w.lower()
        words.append(w[:1].upper() + w[1:] if (j == 0 and not keep) else w)
    return " ".join(words)


# ---------------------------------------------------------------- subject --

# Noun order: the first that applies names the wallet.
_NOUNS = (("WHALE", "whale"), ("KOL", "KOL"), ("SMART MONEY", "smart money"),
          ("SNIPER", "sniper"), ("INSIDER", "insider"),
          ("INSIDER LINKED", "insider"), ("TEAM", "team wallet"),
          ("BUNDLE", "bundle wallet"), ("MARKET MAKER", "market maker"),
          ("MM", "market maker"), ("ARB", "arb bot"), ("BOT", "bot"),
          ("MAYBE EXCHANGE", "possible exchange"),
          ("EXCHANGE", "possible exchange"), ("RICH", "rich wallet"),
          ("ACTIVE ROTATOR", "active rotator"))
_MONEY_NOUNS = {"whale", "rich wallet"}
_DORMANCY = {"DORMANT": "dormant", "DORMANT 7D": "dormant",
             "DORMANT 10D": "dormant", "RE-ENTRY": "re-entry",
             "INFREQUENT TRADER": "infrequent", "INFREQUENT": "infrequent"}


def subject(*, badges, verdict_word: str | None = None,
            dormancy_word: str | None = None,
            money_shown: bool = True) -> str:
    """The wallet in words: up to two adjectives, then one noun, sentence
    case -- "Proven dormant whale", "Fresh wallet", "Dormant KOL".

    `badges` are the judge's labels or their TIER names. `verdict_word` is
    the stored GOOD verdict word ("Proven"); the caller passes it only when
    the verdict is good, so a DO NOT FOLLOW wallet never gets one. "whale"
    and "rich wallet" are claims about money and stand only while the card
    shows money (`money_shown`). A scam label is never a kind (the caller
    makes it a ⛔ reason line), and the fallback badges NOTABLE / BUYER are
    plain "Wallet"."""
    # A reclassified badge arrives as the intel headline, emoji and all
    # ("🐢 INFREQUENT TRADER"): only its words are matched.
    norm = [" ".join(re.sub(r"[^A-Z0-9 \-]", " ",
                            str(b or "").upper().replace("_", " ")).split())
            for b in badges or []]
    adjs: list[str] = []
    if verdict_word:
        adjs.append(str(verdict_word).strip().lower())
    dw = dormancy_word or next((_DORMANCY[b] for b in norm if b in _DORMANCY),
                               None)
    if dw:
        adjs.append(dw.lower())
    if "FRESH" in norm:
        adjs.append("fresh")
    noun = "wallet"
    for key, word in _NOUNS:
        if key in norm and (money_shown or word not in _MONEY_NOUNS):
            noun = word
            break
    words = adjs[:2] + [noun]
    first = words[0]
    if first not in CAPS_OK:
        words[0] = first[:1].upper() + first[1:]
    return " ".join(words)


def _drop_money_noun(phrase: str) -> str:
    for word in ("rich wallet", "whale", "Rich wallet", "Whale"):
        if phrase.endswith(word):
            head = phrase[: -len(word)]
            return head + ("Wallet" if not head else "wallet")
    return phrase


# ------------------------------------------------------------------ links --

def url(chain, kind: str, value) -> str:
    """The RAW explorer / chart url for one chain (`kind` chart|tx|address).
    `link()` escapes it; pass it there, not into a string by hand. Every
    link is built per chain: a Base card offering Solscan is a dead link on
    a correct card."""
    c = chains.get(chain)
    template = {"chart": c.chart_url, "tx": c.tx_url,
                "address": c.address_url}[kind]
    return template.format(str(value or ""))


def link(href: str, text=None, *, text_html: str | None = None) -> str:
    """<a href="…">text</a>, the href escaped here (`&` -> `&amp;`)."""
    inner = text_html if text_html is not None else esc(text)
    return f'<a href="{html.escape(str(href or ""), quote=True)}">{inner}</a>'


def ticker_link(chain, mint, symbol) -> str:
    """$TICK linked to its chart; plain $TICK without a mint. No symbol is
    the short CA linked to the same chart: an address, never a made-up
    ticker ("$BoCCa7") and never "$?". The tracked cards printed "$?" while
    the crowd cards printed the short CA for the same unnamed token; one
    style now, decided here, where every head's slot is drawn."""
    named = symbol is not None and str(symbol).strip().lstrip("$")
    if not mint:
        return tick(symbol)
    if not named:
        return link(url(chain, "chart", mint), short(mint))
    return link(url(chain, "chart", mint), text_html=tick(symbol))


def wallet_link(chain, addr, text=None) -> str:
    """The wallet's page, its visible text the name given or the short form."""
    return link(url(chain, "address", addr), text if text else short(addr))


# ------------------------------------------------------------------ zones --

def head(kind: str, figure: str | None = None, *, chain=None, mint=None,
         symbol=None, slot_html: str | None = None,
         tag: str | None = None) -> str:
    """Line 1: `{icon} <b>{TAG}[ {figure}]</b> · {slot}`.

    The tag is bold CAPS -- Telegram's only heading -- and short enough
    never to wrap (HEAD_MAX, checked by `card`). `figure` is cardkit-built
    HTML (a `money()` figure is already escaped). The slot is the ticker
    linked to its chart, or `slot_html` (a wallet link, a subject)."""
    t = esc(tag if tag is not None else TAGS.get(kind, kind.upper()))
    inner = t + (f" {figure}" if figure else "")
    slot = (ticker_link(chain, mint, symbol) if (mint or symbol)
            else slot_html)
    return f"{ICON[kind]} <b>{inner}</b>" + (f" · {slot}" if slot else "")


def who(*, chain, wallet, name=None, phrase=None, quality=None,
        assessed: bool = False, money_shown: bool = True) -> str | None:
    """Line 2 of a single-wallet card:
    `{name | phrase} · <a href="{wallet}">{short}</a>[ · {quality}]`.

    A nickname and a phrase together are kept only while the line fits
    WHO_MAX; otherwise the phrase goes. The short link and the name are
    never dropped (a long name is clipped, never the link). `quality` is the
    stored verdict word, lower-cased; with none and `assessed=True` (tracked
    cards, which always say where the wallet stands) it is "not assessed" --
    never "unproven", which is a verdict nobody reached."""
    if not wallet:
        return None
    if phrase and not money_shown:
        phrase = _drop_money_noun(phrase)
    tail = (f" · {esc(str(quality).lower())}" if quality
            else " · <i>not assessed</i>" if assessed else "")
    link_html = wallet_link(chain, wallet)
    fixed = width(f" · {short(wallet)}{tail}")
    if name and phrase:
        both = f"{name} · {phrase}"
        if width(esc(both)) + fixed <= WHO_MAX:
            return f"{esc(both)} · {link_html}{tail}"
    part = name or phrase or "Wallet"
    part = clip(part, max(8, WHO_MAX - fixed))
    return f"{esc(part)} · {link_html}{tail}"


def sub(*bits) -> str | None:
    """A summary line of PLAIN bits joined " · " (escaped here)."""
    out = [esc(b) for b in bits if b not in (None, "")]
    return " · ".join(out) or None


def sub_html(*bits) -> str | None:
    """A summary line of trusted HTML bits (money figures, links)."""
    out = [str(b) for b in bits if b not in (None, "")]
    return " · ".join(out) or None


def why(kind: str, text_html: str | None) -> str | None:
    """The one reason line: `{icon} {sentence}`."""
    if not text_html:
        return None
    return f"{WHY_ICON[kind]} {text_html}"


def row(label: str, value_html: str | None = None, *tail: str | None,
        qualifier: str | None = None, missing: str | None = None) -> str | None:
    """One panel row: `{Label} <b>{value}</b>[ {qualifier}][ · tail][ · tail]`.

    A missing value is `{Label} <i>{short reason}</i>` -- never a bold label
    beside an italic value, and never $0. Both None leaves the row out. At
    most two tails: a third is a sentence, and a sentence is a dashboard."""
    tails = [t for t in tail if t][:2]
    if value_html is not None and value_html != "":
        out = f"{esc(label)} <b>{value_html}</b>"
        if qualifier:
            out += f" {qualifier}"
    elif missing:
        out = f"{esc(label)} <i>{esc(missing)}</i>"
    else:
        return None
    return out + "".join(f" · {t}" for t in tails)


def entry(marker: str, line_html: str, address: str | None = None) -> list[str]:
    """A digest entry: the event line, then the full address alone in <code>
    so it copies whole."""
    out = [f"{MARKER.get(marker, marker)} {line_html}"]
    if address:
        out.append(f"<code>{esc(address)}</code>")
    return out


def more(n: int, where: str = "on the dashboard") -> str | None:
    """"<i>and 2 more on the dashboard</i>", or None for none."""
    return f"<i>and {int(n)} more {esc(where)}</i>" if n and n > 0 else None


def _flat(items) -> list[str]:
    out: list[str] = []
    for it in items:
        if not it:
            continue
        if isinstance(it, (list, tuple)):
            out.extend(x for x in it if x)
        else:
            out.append(it)
    return out


def pages_of(entries: list, room: int, max_items: int) -> list[list]:
    """A long list as PAGES (owner, 2026-10-20, /dormantlist: "I dont have
    arrow or any navigation button to go to second page. fix it universally
    if it's a multi pager"). Each entry (a list of lines, one box) is kept
    whole; a page holds at most `max_items` entries and `room` characters.
    Every entry is on exactly one page, in order -- "and N more" with no way
    to reach them is never the end of a list again. [] for no entries."""
    pages: list[list] = []
    cur: list = []
    used = 0
    for e in entries:
        cost = sum(len(x) + 1 for x in e) + len("<blockquote></blockquote>") + 1
        if cur and (used + cost > room or len(cur) >= max_items):
            pages.append(cur)
            cur, used = [], 0
        cur.append(e)
        used += cost
    if cur:
        pages.append(cur)
    return pages


def pager_row(page: int, pages: int, cb) -> list | None:
    """THE page arrows under any card that splits a list into pages:
    ◀ · "page / pages" · ▶, the arrows only where there is somewhere to go.
    `cb(n)` is the callback data that opens page n (under CALLBACK_LIMIT
    bytes); the middle button does nothing. None for a single page."""
    if pages < 2:
        return None
    row = []
    if page > 1:
        row.append({"text": "◀", "callback_data": cb(page - 1)})
    row.append({"text": f"{page} / {pages}", "callback_data": "a:noop"})
    if page < pages:
        row.append({"text": "▶", "callback_data": cb(page + 1)})
    return row


def panel(*items) -> str | None:
    """THE box of numbers: rows and entries in ONE quote, no blank lines."""
    lines = _flat(items)
    return ("<blockquote>" + "\n".join(lines) + "</blockquote>") if lines else None


def section(title: str, *items) -> str | None:
    """A PANEL card's section: a quote headed by one bold Title-case word."""
    lines = _flat(items)
    if not lines:
        return None
    return "<blockquote>" + "\n".join([f"<b>{esc(title)}</b>", *lines]) + "</blockquote>"


def fold(title: str, *items) -> str | None:
    """The one expandable quote, at the foot (OPS and PANEL only)."""
    lines = _flat(items)
    if not lines:
        return None
    return ("<blockquote expandable>"
            + "\n".join([f"<b>{esc(title)}</b>", *lines]) + "</blockquote>")


def ca(mint) -> str | None:
    """`CA <code>{full}</code>`: every single-token card closes with it."""
    return f"CA <code>{esc(mint)}</code>" if mint else None


def wallet_line(addr) -> str | None:
    """`Wallet <code>{full}</code>`: wallet-subject cards, and Discord (no
    copy buttons there)."""
    return f"Wallet <code>{esc(addr)}</code>" if addr else None


def meta(*, chain=None, tx=None, tx_label: str = "Tx", dashboard=None,
         bits=(), dyor: bool = False, chart=None) -> str | None:
    """The italic last line: `Tx · Dashboard · {chain} · {bits} · DYOR`.

    Tx only when one transaction is what the card reports. The chain only
    when it is not Solana. Empty bits are dropped; nothing left, no line."""
    parts = []
    if chart:
        parts.append(link(url(chain, "chart", chart), "Chart"))
    if tx:
        parts.append(link(url(chain, "tx", tx), tx_label))
    if dashboard:
        parts.append(link(dashboard, "Dashboard"))
    c = chains.get(chain) if chain else None
    if c is not None and c.key != "solana":
        parts.append(esc(c.name))
    parts += [esc(b) for b in bits if b]
    if dyor:
        parts.append("DYOR")
    return f"<i>{' · '.join(parts)}</i>" if parts else None


# --------------------------------------------------------------- assembly --

def fit(lines, cap: int = CAP, note: str | None = None) -> str:
    """Join lines, and drop whole lines rather than cut one in half.

    Every card used to end `"\\n".join(L)[:CAP]`, and that slice is a live
    bug rather than a safety net. Telegram parses the HTML it is sent, so a
    cut landing inside a tag makes it reject the WHOLE message -- the card
    does not come back short, it does not come back at all.

    Reported live, and reproduced exactly: a dormant list with 94 buyers would
    not open, and one with 12 opened showing 7. Measured on the real renderer,
    twelve dormant rows come to 4,096 characters on the nose and the cut lands
    mid-sentence inside an `<i>`, leaving 74 opening tags against 73 closing
    ones. Nine rows came to 3,166 and worked perfectly.

    Dropping whole lines cannot leave a tag open, because every line here is
    balanced on its own. When something is dropped the reader is told,
    because a card that quietly ends early is the other half of this bug.
    """
    out, used, dropped = [], 0, 0
    room = cap - (len(note) + 1 if note else 0) - 40
    for line in lines:
        n = len(line) + 1
        if dropped or used + n > room:
            dropped += 1
            continue
        out.append(line)
        used += n
    if dropped:
        out.append(note or f"<i>… and {dropped} more line"
                           f"{'' if dropped == 1 else 's'} that did not fit</i>")
    return "\n".join(out)[:cap]


def card(head_html: str, *, top=(), panel_html: str | None = None,
         sections=(), fold_html: str | None = None,
         verdict_html: str | None = None, foot=(),
         budget: Budget = ALERT, cap: int = CAP, name: str = "") -> str:
    """The ONE way a card is assembled: TOP, PANEL, SECTIONS, FOLD, FOOT,
    one blank line between blocks and none inside, joined by `fit()` (every
    element is balanced, so it can drop but never cut).

    Then measured against `budget`: with CARDKIT_STRICT=1 (the tests) a
    breach raises CardBudgetError; in production it prints "[card budget]"
    and the card still goes. A style breach never holds back an alert.
    PANEL renderers pre-trim their lists ("and N more"): fit drops from the
    end. A DETAIL card over `cap` loses its LAST section whole first
    (`_shed`), so the foot -- the CA -- is never what `fit` drops."""
    blocks: list[list[str]] = []
    top_lines = [x for x in [head_html, *top] if x]
    if top_lines:
        blocks.append(top_lines)
    for q in [panel_html, *sections, fold_html]:
        if q:
            blocks.append([q])
    # A DETAIL card's one 🧭 line (`verdict_line`): its own block, the last
    # before the foot -- straight under the box above it, a blank line
    # before the foot.
    if verdict_html:
        blocks.append([verdict_html])
    foot_lines = [x for x in foot if x]
    if foot_lines:
        blocks.append(foot_lines)
    if budget.name == DETAIL.name:
        blocks = _shed(blocks, cap)
    text = fit(_join_blocks(blocks), cap)
    problems = violations(text, budget)
    if problems:
        msg = f"[card budget] {name or budget.name}: " + "; ".join(problems)
        if _strict():
            raise CardBudgetError(msg)
        print(msg)
    return text


def _join_blocks(blocks: list[list[str]]) -> list[str]:
    """The elements `fit` joins: one blank line between blocks, none inside
    one -- and none between text and a box (the box's margin is the gap);
    two boxes keep one, or Telegram stacks them into what reads as one long
    box. Empty blocks are skipped."""
    elements: list[str] = []
    prev = None
    for blk in blocks:
        if not blk:
            continue
        if prev is not None:
            beside_quote = (prev.endswith("</blockquote>")
                            != blk[0].startswith("<blockquote"))
            if not (beside_quote and QUOTE_GAP == "\n"):
                elements.append("")
        elements.extend(blk)
        prev = blk[-1]
    return elements


def _shed(blocks: list[list[str]], cap: int) -> list[list[str]]:
    """The size-tiered cards' guard (spec 2026-10-21: "an oversized section
    takes the CA line with it"): `fit` drops whole lines from the END, so a
    card over `cap` would lose its foot -- the CA, the links -- before the
    section that pushed it over. While the joined card would not fit, the
    LAST titled section (a single-element quote block, never the first
    quote: that is the panel on a DETAIL card) is dropped whole. Renderers
    still bound every section before building it; this only keeps a miss
    from costing the CA."""
    out = [list(b) for b in blocks if b]
    room = cap - 40          # `fit`'s own margin for its note

    def size(bs):
        return sum(len(x) + 1 for x in _join_blocks(bs))

    while size(out) > room:
        quotes = [i for i, b in enumerate(out)
                  if len(b) == 1 and b[0].startswith("<blockquote>")
                  and b[0].split("\n", 1)[0].startswith("<blockquote><b>")]
        if not quotes:
            break
        out.pop(quotes[-1])
    return out


def for_room(text: str, *bits, dyor: bool = False) -> str:
    """The card with this ROOM's context in its META line: whose list
    ("your list", "group list as calid"), lateness, and "DYOR" once.

    The body stays the same for every room; only the last line differs.
    Plain bits, escaped here, duplicates dropped. If the card has no italic
    last line one is appended to the FOOT (no blank line). Replaces the v2
    "📌" header line and TESTING_NOTICE."""
    body = str(text or "").rstrip("\n")
    lines = body.split("\n")
    last = lines[-1] if lines else ""
    have: list[str] = []
    is_meta = bool(re.fullmatch(r"<i>.*</i>", last)) and "<i>" not in last[3:]
    if is_meta:
        have = last[3:-4].split(" · ")
    add = [esc(b) for b in bits if b]
    if dyor:
        add.append("DYOR")
    seen = set(have)
    new = []
    for b in add:
        if b not in seen:
            seen.add(b)
            new.append(b)
    if not new:
        return body
    if is_meta:
        lines[-1] = "<i>" + " · ".join([*have, *new]) + "</i>"
        return "\n".join(lines)
    gap = "" if not last.endswith("</blockquote>") or QUOTE_GAP == "\n" else "\n"
    return body + "\n" + gap + "<i>" + " · ".join(new) + "</i>"


# ------------------------------------------------------------ trade cards --
#
# Owner, 2026-10-14, with a tracked SELL card beside another bot's BUY card:
# "this alerting is bad, and I cant' understand when I look at it. Fix it,
# take reference from second image". The v3 card read "✂️ TRIM −$21" for a
# 99% sale (a $21 trade, to anyone glancing), said its verdict twice ("poor
# record", then "⛔ Do not follow · poor"), had no plain sentence of what
# happened, and buried the one meta fact that mattered (5h 53m late) under
# "group list as … · DYOR". A tracked wallet's OWN trade is now this, and the
# owner's call overrides the v3 panel rule for it -- no quote box:
#
#     HEAD   {icon} <b>{EVENT}[ {pct}]</b>[ ·] {ticker link}[ on {venue}]
#     WHO    👤 {wallet link: nickname | short}[ · {ONE quality word}]
#
#     BODY   {name} swapped 2.96 SOL ($318) for 23.3M $X @ $0.0000136
#            ✊ / 💸 / 📊 lines: the position, the money, the market (2-4)
#
#     FOOT   💊 $X | DS | GMGN | PH | BE | Tx
#            <code>{full CA}</code>
#            Wallet <code>{full wallet}</code>           (tap to copy, 2026-10-21)
#            <i>⏱ 5h 53m late</i>                      (only when it is)
#
# Nothing about the room: the body is the same everywhere and `alerts.
# deliver` adds no "your list" / "group list as …" / DYOR to it.

TRADE_LINE_MAX = 72
# The sentence may run past a line and wrap -- the owner's reference does
# ("mitchalt swapped 2.96 SOL (+fee 0.02 SOL) for 23,332,355.09 ($318.3)
# Tailing @$0.0000136") -- but never cut: its optional price goes first at
# TRADE_LINE_MAX, and only a pathological one (two payments, a long name, a
# 12-letter ticker) wraps, up to this.
TRADE_SENTENCE_MAX = 96
TRADE_ICON = {"buy": "🟢", "sell": "🔴", "moved": "📤"}
WHO_ICON, LINKS_ICON, LATE_ICON = "👤", "💊", "⏱"
#: The only icons a body line may open with: what it holds, the money the
#: event made (or did not), the market -- and 💡, why a buy alerted when the
#: event word cannot say it (`alerts.trade_note`, "Heavy DCA · 4th buy in
#: 7d"). 💡 was missing here while `buy_card` printed it, so every BUY MORE
#: with a category note logged "[card budget] buy_card: body line without
#: one known icon" in production (and would have raised under the tests,
#: had a fixture passed `note=`).
#: ⚠️ is the cold 14-day form (`alerts.cold_line`, owner 2026-10-25): a
#: warning a copier must see on every tier, so it is one more line, never a
#: tail another line could drop.
BODY_ICONS = ("✊", "💸", "📊", "💡", "⚠️")
#: A size-tiered trade card's body adds the 🧠 line: the wallet's record in
#: words, from the stored verdict (owner, 2026-10-21).
DETAIL_BODY_ICONS = (*BODY_ICONS, "🧠")
#: The one verdict line of a size-tiered card, the last line before the
#: foot: `🧭 {Word} — {reason}` (`verdict_line`). Not 🎯 (retired, F4).
VERDICT_ICON = "🧭"
TRADE_BODY_MAX, DETAIL_TRADE_BODY_MAX = 4, 5
#: The ⚠️ cold-form warning (`alerts.cold_line`) is the one line allowed
#: past those: never in the count, so a fifth ordinary line still breaches.
COLD_ICON = "⚠️"
#: The trading sites a trade card links per chain beyond the chain's own
#: chart and explorer (`url`). A chain with no row gets DS and Tx only:
#: a link that does not exist for a chain is a dead link on a true card.
TRADE_SITES: dict[str, tuple] = {
    "solana": (("GMGN", "https://gmgn.ai/sol/token/{}"),
               ("PH", "https://photon-sol.tinyastro.io/en/lp/{}"),
               ("BE", "https://birdeye.so/token/{}?chain=solana")),
}


def trade_head(side: str, event: str, figure: str | None = None, *, chain,
               mint, symbol, venue: str | None = None) -> str:
    """Line 1 of a trade card: `🔴 <b>SELL 99%</b> · $JANDI on Raydium`,
    `🟢 <b>BUY</b> $TAILING on PumpSwap`. The " · " separates a figure from
    the ticker; with no figure the event reads straight into it. `venue`
    (the transaction's own, never a guess) is added only while the line
    stays inside HEAD_MAX -- dropped, never wrapped."""
    tag = esc(event) + (f" {figure}" if figure else "")
    out = (f"{TRADE_ICON[side]} <b>{tag}</b>{' · ' if figure else ' '}"
           f"{ticker_link(chain, mint, symbol)}")
    if venue and str(venue).strip():
        longer = f"{out} on {esc(str(venue).strip())}"
        if width(longer) <= HEAD_MAX:
            out = longer
    return out


def trade_who(*, chain, wallet, name=None, quality=None) -> str | None:
    """`👤 {wallet link}[ · {quality}]`: the nickname (else the short
    address) linked to the wallet's page, and at most ONE quality word --
    none when nothing is assessed (no "not assessed": an absent word is
    the absence)."""
    if not wallet:
        return None
    tail = f" · {esc(str(quality).lower())}" if quality else ""
    text = (clip(name, max(8, WHO_MAX - 3 - width(tail))) if name
            else short(wallet))
    return f"{WHO_ICON} {wallet_link(chain, wallet, text)}{tail}"


def with_tails(line_html: str | None, *tails, limit: int = TRADE_LINE_MAX
               ) -> str | None:
    """`line · tail · tail`, each tail added only while the line stays
    inside `limit`, in order, stopping at the first that would not fit --
    so a later tail never outlives an earlier one."""
    if not line_html:
        return None
    out = line_html
    for t in tails:
        if not t:
            continue
        nxt = f"{out} · {t}"
        if width(nxt) > limit:
            break
        out = nxt
    return out


def trade_links(chain, mint, symbol=None, tx=None,
                dashboard=None) -> str | None:
    """`💊 $X | DS | GMGN | PH | BE | Tx | Dashboard`: the ticker (plain --
    line 1 already links it; an unnamed token is its short CA, never "$?"),
    every site this chain has, the transaction on its explorer, and the
    wallet on RayTrack's dashboard -- the way in the owner asked for ("I
    couldn't navigate", 2026-10-10), kept when the meta line went."""
    if not mint:
        return None
    named = symbol is not None and str(symbol).strip().lstrip("$")
    parts = [tick(symbol) if named else esc(short(mint)),
             link(url(chain, "chart", mint), "DS")]
    for label, template in TRADE_SITES.get(chains.get(chain).key, ()):
        parts.append(link(template.format(mint), label))
    if tx:
        parts.append(link(url(chain, "tx", tx), "Tx"))
    if dashboard:
        parts.append(link(dashboard, "Dashboard"))
    return f"{LINKS_ICON} " + " | ".join(parts)


def late_line(seconds) -> str | None:
    """`<i>⏱ 5h 53m late</i>`: the only meta a trade card has. The caller
    decides when a card is late enough to say so."""
    words = dur(seconds) if seconds is not None else None
    return f"<i>{LATE_ICON} {words} late</i>" if words else None


def verdict_line(word: str | None, reason: str | None = None, *,
                 limit: int = TRADE_LINE_MAX) -> str | None:
    """`🧭 {Word} — {reason}`: a size-tiered card's ONE verdict line (the
    potential verdict, `services/wallet_potential.potential`). PLAIN text,
    escaped here. The reason's " · " parts are added in order only while
    the line stays inside `limit` and stop at the first that would not fit
    -- dropped whole, never cut, never wrapped. No word, no line."""
    if not word or not str(word).strip():
        return None
    out = f"{VERDICT_ICON} {esc(str(word).strip())}"
    parts = [p.strip() for p in str(reason or "").split(" · ") if p.strip()]
    for i, p in enumerate(parts):
        nxt = f"{out}{' — ' if i == 0 else ' · '}{esc(p)}"
        if width(nxt) > limit:
            break
        out = nxt
    return out


def detail_section(title: str, *rows) -> str | None:
    """A size-tiered card's titled box: `section` over at most SECTION_ROWS
    rows, the known ones in the caller's order (a None row is a value not
    known -- left out, never printed as nothing). No rows, no box."""
    kept = [r for r in _flat(rows) if r][:SECTION_ROWS]
    return section(title, *kept) if kept else None


def trade_card(head_html: str, who_html: str | None, body=(), *,
               sections=(), verdict_html: str | None = None,
               links_html: str | None = None, mint=None, wallet=None,
               late_html: str | None = None, cap: int = CAP,
               name: str = "", budget: Budget = TRADE) -> str:
    """The ONE way a tracked trade card is assembled: HEAD + WHO, a blank
    line, the BODY (2-4 lines), a blank line, the FOOT (links, the CA in
    <code>, `Wallet <code>{full address}</code>`, the late line when there
    is one). Joined by `fit()` -- every line is balanced on its own, so it
    can drop but never cut -- and measured against `budget` (TRADE) exactly
    as `card` measures the v3 budgets.

    `wallet` is the trading wallet's FULL address, on its own `<code>` line
    under the CA (owner, 2026-10-21, on a live card: "Cant even copy buyers
    address but only meme ca"): the 📋 Copy wallet button is `copy_text`,
    which not every Telegram client supports, while a `<code>` span copies
    on a tap everywhere -- the CA already did.

    A size-tiered card (owner, 2026-10-21; `budget=TRADE_DETAIL`) adds up
    to SECTIONS_MAX titled boxes (`detail_section`) straight after the body
    -- no blank line beside a box, as `card` -- and ONE verdict line
    (`verdict_line`) before the foot. Over `cap`, the last section goes
    whole before `fit` could reach the CA (`_shed`). With neither, the card
    is byte-for-byte the TRADE card."""
    blocks = [[x for x in (head_html, who_html) if x],
              [x for x in body if x],
              *[[q] for q in sections if q],
              [verdict_html] if verdict_html else [],
              [x for x in (links_html,
                           f"<code>{esc(mint)}</code>" if mint else None,
                           wallet_line(wallet), late_html) if x]]
    blocks = _shed(blocks, cap)
    text = fit(_join_blocks(blocks), cap)
    problems = violations(text, budget)
    if problems:
        msg = f"[card budget] {name or budget.name}: " + "; ".join(problems)
        if _strict():
            raise CardBudgetError(msg)
        print(msg)
    return text


_TRADE_CODE = re.compile(r"^<code>[^<]+</code>$")
#: The trading wallet's full address under the CA (`wallet_line`), the one
#: other line a trade card's foot may carry (owner, 2026-10-21).
_TRADE_WALLET = re.compile(r"^Wallet <code>[^<]+</code>$")
_TRADE_LATE = re.compile(r"^<i>" + re.escape(LATE_ICON) + r" [^<]+ late</i>$")


def _is_quote_block(blk: list[str]) -> bool:
    return bool(blk) and blk[0].startswith("<blockquote>")


def _is_verdict_block(blk: list[str]) -> bool:
    return len(blk) == 1 and blk[0].startswith(VERDICT_ICON + " ")


def _section_problems(blk: list[str], *, label: str = "section") -> list[str]:
    """One titled box of a size-tiered card: `<b>{Title}</b>` -- ONE
    Title-case word -- then 1 to SECTION_ROWS rows, each opening with a
    known LABEL, inside LINE_MAX, no emoji anywhere in the box, no box
    inside it (Telegram refuses a nested quote, the WHOLE message)."""
    out: list[str] = []
    body = "\n".join(blk)
    inner = body[len("<blockquote>"):]
    if inner.endswith("</blockquote>"):
        inner = inner[:-len("</blockquote>")]
    if "<blockquote" in inner or "</blockquote>" in inner:
        return [f"{label}: a quote inside a quote"]
    lines = inner.split("\n")
    m = re.fullmatch(r"<b>([A-Z][a-z]+)</b>", lines[0])
    if not m:
        out.append(f"{label} does not open with one bold Title-case word: "
                   f"{visible(lines[0])[:24]!r}")
    title = m.group(1) if m else visible(lines[0])[:16]
    rows = lines[1:]
    if not 1 <= len(rows) <= SECTION_ROWS:
        out.append(f"{label} {title!r} has {len(rows)} rows, want 1 to "
                   f"{SECTION_ROWS}")
    if emoji_count(body):
        out.append(f"emoji inside the {title!r} {label}")
    for r in rows:
        lab = visible(r)
        if not any(lab.startswith(x + " ") for x in LABELS):
            out.append(f"{title!r} row without a known label: {lab[:24]!r}")
        if width(r) > LINE_MAX:
            out.append(f"{title!r} row {width(r)} wide > {LINE_MAX}: "
                       f"{lab[:30]}")
    return out


def _verdict_problems(blk: list[str], limit: int) -> list[str]:
    """The one 🧭 line: its icon and nothing else of the kind."""
    line = blk[0]
    out = []
    if emoji_count(line) != 1:
        out.append(f"{emoji_count(line)} emoji on the verdict line, want 1")
    if width(line) > limit:
        out.append(f"verdict line {width(line)} wide > {limit}")
    return out


def _detail_problems(s: dict) -> list[str]:
    """A DETAIL watch card (owner, 2026-10-21): TOP / PANEL / up to
    SECTIONS_MAX titled sections / at most ONE 🧭 verdict line / FOOT --
    in that order. The panel rows are `violations`' own checks."""
    out: list[str] = []
    blocks = s["blocks"]
    if len(blocks) < 3:
        return [f"{len(blocks)} blocks, want top, panel, [sections, "
                f"verdict,] foot"]
    top, rest, foot = blocks[0], blocks[1:-1], blocks[-1]
    if _is_quote_block(top) or _is_quote_block(foot):
        out.append("the card does not open with its top and close with "
                   "its foot")
    if not _is_quote_block(rest[0]):
        out.append("the panel is not the box after the top")
    middle = rest[1:]
    verdicts = [b for b in middle if _is_verdict_block(b)]
    sections = [b for b in middle if _is_quote_block(b)]
    if len(verdicts) > 1:
        out.append(f"{len(verdicts)} verdict lines, want at most 1")
    if verdicts and middle[-1] is not verdicts[-1]:
        out.append("the verdict line is not the last line before the foot")
    if len(sections) > SECTIONS_MAX:
        out.append(f"{len(sections)} sections > {SECTIONS_MAX}")
    for b in middle:
        if not (_is_verdict_block(b) or _is_quote_block(b)):
            out.append(f"a stray block between the panel and the foot: "
                       f"{visible(b[0])[:24]!r}")
    for b in sections:
        out += _section_problems(b)
    for b in verdicts[:1]:
        out += _verdict_problems(b, LINE_MAX)
    return out


def _trade_problems(s: dict, detail: bool = False) -> list[str]:
    """The trade skeleton's own rules (the v3 panel rules do not apply).
    `detail` is TRADE_DETAIL's variant (owner, 2026-10-21): head 2 / body 2
    to DETAIL_TRADE_BODY_MAX lines (✊ 💸 📊 💡 🧠) / up to SECTIONS_MAX
    titled sections / ONE 🧭 verdict line (required beside a section, never
    in a quote) / the same foot."""
    out: list[str] = []
    blocks = s["blocks"]
    if not detail and len(blocks) != 3:
        return [f"{len(blocks)} blocks, want 3 (head, body, foot)"]
    if detail:
        if len(blocks) < 3:
            return [f"{len(blocks)} blocks, want head, body, [sections, "
                    f"verdict,] foot"]
        middle = blocks[2:-1]
        sections = [b for b in middle if _is_quote_block(b)]
        verdicts = [b for b in middle if _is_verdict_block(b)]
        for b in middle:
            if not (_is_verdict_block(b) or _is_quote_block(b)):
                out.append(f"a stray block between the body and the foot: "
                           f"{visible(b[0])[:24]!r}")
        if len(sections) > SECTIONS_MAX:
            out.append(f"{len(sections)} sections > {SECTIONS_MAX}")
        if len(verdicts) > 1:
            out.append(f"{len(verdicts)} verdict lines, want at most 1")
        if sections and not verdicts:
            out.append("sections without the verdict line")
        if verdicts and middle[-1] is not verdicts[-1]:
            out.append("the verdict line is not the last line before the "
                       "foot")
        for b in sections:
            out += _section_problems(b)
        for b in verdicts[:1]:
            out += _verdict_problems(b, TRADE_LINE_MAX)
        blocks = [blocks[0], blocks[1], blocks[-1]]
    top, body, foot = blocks
    icons = DETAIL_BODY_ICONS if detail else BODY_ICONS
    body_max = ((DETAIL_TRADE_BODY_MAX if detail else TRADE_BODY_MAX)
                + sum(1 for ln in body if ln.startswith(f"{COLD_ICON} ")))
    if len(top) != 2:
        out.append(f"head block has {len(top)} lines, want 2")
    if not top[0].startswith(tuple(f"{i} <b>" for i in TRADE_ICON.values())):
        out.append("line 1 does not open with a trade icon and a bold event")
    if emoji_count(top[0]) != 1:
        out.append(f"{emoji_count(top[0])} emoji on line 1, want 1")
    if len(top) > 1:
        if not top[1].startswith(WHO_ICON + " "):
            out.append("line 2 is not the 👤 wallet line")
        if emoji_count(top[1]) != 1:
            out.append(f"{emoji_count(top[1])} emoji on the wallet line")
        if width(top[1]) > LINE_MAX:
            out.append(f"wallet line {width(top[1])} wide > {LINE_MAX}")
    if _is_quote_block(body):
        out.append("a box where the body should be")
    if not 2 <= len(body) <= body_max:
        out.append(f"{len(body)} body lines, want 2 to {body_max}")
    for i, line in enumerate(body):
        cap = TRADE_SENTENCE_MAX if i == 0 else TRADE_LINE_MAX
        if width(line) > cap:
            out.append(f"body line {width(line)} wide > {cap}: "
                       f"{visible(line)[:30]}")
        n = emoji_count(line)
        if i == 0:
            if n:
                out.append("emoji in the sentence")
        elif not line.startswith(tuple(f"{b} " for b in icons)) or n != 1:
            out.append(f"body line without one known icon: {visible(line)[:24]!r}")
    # Exactly: the links, the CA, the wallet's full address in <code> (owner,
    # 2026-10-21: "Cant even copy buyers address"), and the late line only
    # when it is late -- "group list as …", "Dashboard" and "DYOR" were the
    # clutter that hid it. Nothing else, and each at most once.
    rest = foot[2:]
    if rest and _TRADE_WALLET.match(rest[0]):
        rest = rest[1:]
    if not (2 <= len(foot) <= 4 and foot[0].startswith(LINKS_ICON + " ")
            and emoji_count(foot[0]) == 1 and _TRADE_CODE.match(foot[1])
            and (not rest or (len(rest) == 1 and _TRADE_LATE.match(rest[0])))):
        out.append("the foot is not the links, the CA, the wallet, and ⏱ "
                   "late when late")
    return out


_ROW_START = re.compile(r"^(?:\d+\.|" + "|".join(
    re.escape(m) for m in MARKER.values()) + r")\s")
_CODE_ONLY = re.compile(r"^<code>[^<]*</code>$")
#: The buyer's full address in an alert card's foot (`wallet_line`).
_WALLET_CODE = re.compile(r"^Wallet <code>[^<]+</code>$")
_MORE = re.compile(r"^<i>and \d+ more .*</i>$")


def _blocks(text: str) -> list[list[str]]:
    """The card's blocks: split at a blank line AND at a quote box's edges.
    A quote is its own block with or without a blank line beside it --
    QUOTE_GAP is "\n" now, so the box's margin is the only gap."""
    out: list[list[str]] = []
    cur: list[str] = []
    in_quote = False
    for line in (text.split("\n") if text else []):
        if not in_quote and line == "":
            if cur:
                out.append(cur)
                cur = []
            continue
        if not in_quote and line.startswith("<blockquote"):
            if cur:
                out.append(cur)
            cur = [line]
            in_quote = not line.endswith("</blockquote>")
            if not in_quote:
                out.append(cur)
                cur = []
            continue
        cur.append(line)
        if in_quote and line.endswith("</blockquote>"):
            in_quote = False
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _outside_folds(text: str) -> str:
    return re.sub(r"<blockquote expandable>.*?</blockquote>", "", text,
                  flags=re.S)


def shape(text: str) -> dict:
    """The measurements the budget, the tests and /qa read."""
    text = str(text or "")
    blocks = _blocks(text)
    outside = _outside_folds(text)
    lines = [l for l in outside.split("\n") if visible(l).strip()]
    all_lines = text.split("\n")
    top = blocks[0] if blocks else []
    panel_blk = next((b for b in blocks if b and b[0].startswith("<blockquote>")),
                     [])
    panel_lines = "\n".join(panel_blk)
    panel_lines = re.sub(r"</?blockquote>", "", panel_lines).split("\n") if panel_blk else []
    starts = 0
    for l in panel_lines:
        s = visible(l)
        if s and _is_emoji(s[0], s[1:2]):
            starts += 1
    total = emoji_count(_outside_folds(text))
    top_n = emoji_count("\n".join(top))
    panel_n = emoji_count("\n".join(panel_lines))
    last = all_lines[-1] if all_lines else ""
    return {
        "lines": len(lines),
        "chars": len(visible(text)),
        "quotes": text.count("<blockquote>"),
        "folds": text.count("<blockquote expandable>"),
        "blocks": blocks,
        "head": all_lines[0] if all_lines else "",
        "widths": [width(l) for l in all_lines],
        "emoji": {"top": top_n, "panel_starts": starts,
                  "panel": panel_n, "elsewhere": total - top_n - panel_n},
        "meta": last if re.fullmatch(r"<i>.*</i>", last) else None,
        "ca_lines": sum(1 for l in all_lines if l.startswith("CA <code>")),
        "wallet_lines": sum(1 for l in all_lines if _WALLET_CODE.match(l)),
        "foot_wallet": _foot_wallet(blocks),
        "panel_lines": [l for l in panel_lines if l],
    }


def _foot_wallet(blocks: list[list[str]]) -> str | None:
    """The ONE `Wallet <code>{full}</code>` line in a card's foot (the last
    block, after its CA line), or None. An alert card's buyer copy (owner,
    2026-10-21: "Cant even copy buyers address but only meme ca" -- the 📋
    Copy wallet button's copy_text does not work on every Telegram client;
    a <code> line copies on all of them)."""
    foot = blocks[-1] if blocks else []
    got = [l for l in foot if _WALLET_CODE.match(l)]
    if len(got) != 1:
        return None
    at = foot.index(got[0])
    if not any(l.startswith("CA <code>") for l in foot[:at]):
        return None
    return got[0]


def violations(text: str, budget: Budget) -> list[str]:
    """Every way `text` breaks its budget or the skeleton; [] when clean.
    `card` raises on these in strict mode; the gallery prints them."""
    s = shape(text)
    out = []
    # An alert's buyer copy line rides OUTSIDE the line and character
    # budgets -- exactly that one line, in the foot under the CA (owner,
    # 2026-10-21): it is the address a person copies, not a fact to read,
    # and nine lines of content stay nine.
    spare_lines = spare_chars = 0
    if budget.name in (ALERT.name, DETAIL.name) and s["foot_wallet"]:
        spare_lines, spare_chars = 1, len(visible(s["foot_wallet"])) + 1
    if budget.lines is not None and s["lines"] > budget.lines + spare_lines:
        out.append(f"{s['lines'] - spare_lines} lines > {budget.lines}")
    if s["chars"] - spare_chars > budget.chars:
        out.append(f"{s['chars'] - spare_chars} chars > {budget.chars}")
    if budget.name in (ALERT.name, DETAIL.name) and s["wallet_lines"] \
            and not s["foot_wallet"]:
        out.append("a Wallet <code> line that is not once, in the foot, "
                   "under the CA")
    if budget.exact and s["quotes"] != budget.quotes:
        out.append(f"{s['quotes']} panel quotes, want exactly {budget.quotes}")
    elif s["quotes"] > budget.quotes:
        out.append(f"{s['quotes']} quotes > {budget.quotes}")
    if s["folds"] > budget.folds:
        out.append(f"{s['folds']} folds > {budget.folds}")
    if "\n\n\n" in text or text.startswith("\n") or text.endswith("\n"):
        out.append("stray blank lines")
    for bad in ("<blockquote>\n", "\n</blockquote>", "<blockquote></blockquote>",
                "</blockquote>\n<blockquote"):
        if bad in text:
            out.append(f"quote spacing: {bad!r}")
    if width(s["head"]) > HEAD_MAX:
        out.append(f"line 1 is {width(s['head'])} wide > {HEAD_MAX}")
    if budget.name == TRADE.name:
        out += _trade_problems(s)
    if budget.name == TRADE_DETAIL.name:
        out += _trade_problems(s, detail=True)
    if budget.name in ("alert", "digest", "ops", DETAIL.name):
        top = s["blocks"][0] if s["blocks"] else []
        if budget.name == DETAIL.name and len(top) > 4:
            out.append(f"top block has {len(top)} lines > 4")
        for l in top[1:]:
            if width(l) > LINE_MAX:
                out.append(f"top line {width(l)} wide > {LINE_MAX}: {visible(l)[:30]}")
        if s["emoji"]["top"] > 2:
            out.append(f"{s['emoji']['top']} emoji in the top block > 2")
    if budget.name == DETAIL.name:
        out += _detail_problems(s)
    if budget.name in ("alert", "digest", DETAIL.name):
        rows = s["panel_lines"]
        if budget.name in ("alert", DETAIL.name) and len(rows) > PANEL_ROWS:
            out.append(f"{len(rows)} panel rows > {PANEL_ROWS}")
        if budget.name == "digest" and len(rows) > 2 * ENTRIES + 1:
            out.append(f"{len(rows)} panel lines > {2 * ENTRIES + 1}")
        for l in rows:
            if _CODE_ONLY.match(l) or _MORE.match(l):
                continue
            if _ROW_START.match(visible(l)):
                if width(l) > LINE_MAX:
                    out.append(f"entry {width(l)} wide > {LINE_MAX}")
                continue
            lab = visible(l)
            if not any(lab.startswith(x + " ") for x in LABELS):
                out.append(f"panel row without a known label: {lab[:24]!r}")
            if width(l) > LINE_MAX:
                out.append(f"panel row {width(l)} wide > {LINE_MAX}: {lab[:30]}")
            if emoji_count(l):
                out.append(f"emoji inside a panel row: {lab[:24]!r}")
        stray = s["emoji"]["elsewhere"]
        if budget.name == DETAIL.name:
            # The one 🧭 line is the DETAIL card's own; its emoji is its icon.
            # A section's emoji is `_section_problems`' to name.
            stray -= sum(emoji_count(b[0]) for b in s["blocks"][1:]
                         if _is_verdict_block(b))
            stray -= sum(emoji_count("\n".join(b)) for b in s["blocks"][2:]
                         if _is_quote_block(b))
        if stray:
            out.append(f"{stray} emoji outside the top/panel")
    return out


# -------------------------------------------------------------- keyboards --

def cb(*parts) -> str | None:
    """Callback data from its parts, or None if it will not fit.

    None rather than a truncated string, and that is the whole point: a
    truncated address in a callback is a button that acts on the WRONG token,
    which is worse than a button that is not there. Callers drop the button.
    """
    data = ":".join(str(p) for p in parts if p not in (None, ""))
    return data if len(data.encode()) <= CALLBACK_LIMIT else None


def btn_width(text: str) -> int:
    """Roughly how wide a button label renders, counting emoji as two.

    A tick prefix is an emoji and a space, so it costs three -- which is
    most of the difference between a label that fits two-up and one that
    does not, and was invisible to a plain `len()`.
    """
    n = 0
    for ch in str(text or ""):
        n += 2 if ord(ch) > 0x2000 else 1
    return n


def fit_rows(buttons: list, budget: int = ROW_BUDGET,
             cap: int = ROW_MAX) -> list:
    """Pack buttons into rows none of which will truncate.

    Greedy and width-aware: a button joins the current row only while the
    WIDEST label in it, times the number of buttons, still fits. That is
    the rule Telegram actually applies.
    """
    rows, cur, widest = [], [], 0
    for b in buttons:
        w = btn_width(b.get("text"))
        nxt = max(widest, w)
        if cur and (len(cur) >= cap or nxt * (len(cur) + 1) > budget):
            rows.append(cur)
            cur, widest = [b], w
        else:
            cur.append(b)
            widest = nxt
    if cur:
        rows.append(cur)
    return rows


def copy_buttons(wallet=None, ca=None) -> list[dict]:
    """'📋 Copy wallet' and '📋 Copy CA', as Telegram `copy_text` buttons.

    Reported with a repeat-buy card: "if a wallet buys, at least let me copy
    it". A `copy_text` button costs no callback and copies in one tap."""
    out = []
    if wallet:
        out.append({"text": "📋 Copy wallet", "copy_text": {"text": str(wallet)}})
    if ca:
        out.append({"text": "📋 Copy CA", "copy_text": {"text": str(ca)}})
    return out


def venue_buttons(pairs) -> list[dict]:
    """Trade venues as url buttons, at most three, labels as given."""
    return [{"text": str(t), "url": str(u)} for t, u in list(pairs or [])[:3]
            if t and u]


def track_button(chain, token, state: dict | None) -> list[dict]:
    """ONE button whose label is this room's tracking state (SS9: tracking is
    never hidden): off -> "🔔 Track token" (starts it, `a:tk:on`), on ->
    "⚙️ Tracking on" (opens the panel), paused -> "▶️ Resume tracking".
    [] with no state: a card routed from another room does not know this
    room's. Pause and Stop never sit on an alert -- they are one tap away."""
    if state is None or not token:
        return []
    st = state or {}
    if st.get("tracking"):
        text, what = "⚙️ Tracking on", "ed"
    elif (st.get("status") or "") == "paused":
        text, what = "▶️ Resume tracking", "re"
    else:
        text, what = "🔔 Track token", "on"
    data = cb("a", "tk", what, chains.chain_for(token, chain), token)
    return [{"text": text, "callback_data": data}] if data else []


def track_controls(chain, token, state) -> list[list[dict]]:
    """The tracking PANEL's controls (`render.track_keyboard`): Edit and
    Pause together, STOP alone on its own row -- a thumb's width from Pause
    is not where a destructive button goes."""
    st = state or {}

    def mk(*specs):
        out = []
        for text, *parts in specs:
            data = cb(*parts)
            if data:
                out.append({"text": text, "callback_data": data})
        return out

    if st.get("tracking"):
        rows = [mk(("⚙️ Edit alerts", "a", "tk", "ed", chain, token),
                   ("⏸ Pause", "a", "tk", "pa", chain, token)),
                mk(("🛑 Stop tracking", "a", "tk", "st", chain, token))]
    elif (st.get("status") or "") in ("paused",):
        rows = [mk(("▶️ Resume", "a", "tk", "re", chain, token),
                   ("⚙️ Edit alerts", "a", "tk", "ed", chain, token))]
    else:
        # "on", NOT "ed": a button that says Track tracks (reported: "It
        # keeps on looping between images ... doesn't actually start").
        rows = [mk(("🔔 Track this token", "a", "tk", "on", chain, token)),
                mk(("⚙️ Choose alerts first", "a", "tk", "ed", chain, token))]
    return [r for r in rows if r]


def keyboard(*rows, max_rows: int = 3) -> dict:
    """The card's keyboard: empty rows dropped, each packed by `fit_rows` so
    no label truncates, order kept. Copy first, then venues, then the room's
    control, destructive alone and last."""
    out: list = []
    for r in rows:
        if r:
            out.extend(fit_rows(list(r)))
    if len(out) > max_rows:
        msg = f"[card budget] keyboard has {len(out)} rows > {max_rows}"
        if _strict():
            raise CardBudgetError(msg)
        print(msg)
    return {"inline_keyboard": out}
