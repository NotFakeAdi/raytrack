"""Scan results as Telegram messages.

No <pre> anywhere. Telegram renders it as a full code widget with a copy button
and a guessed language label, so a six-line table of holder facts arrived
captioned "powershell" and dominated the message. Without it there is no
monospace and no column alignment, so none is attempted: bold label, value after
it, one fact per line.

HTML parse mode, matching the rest of RayTrack. MarkdownV2 needs fifteen
characters escaped where HTML needs three, and addresses, dollar amounts and
percentages contain most of the fifteen.
"""
import math
import re as _re
import time

from .classify import DEFAULTS, NOISE_TAGS, is_notable
from . import cardkit
from . import chains
from . import worth as _worth
# The primitives every card shares live in cardkit (CARD SYSTEM v3) and are
# re-exported here so the existing call sites -- and every caller outside
# audit/ that imports them from render -- keep working unchanged.
from .cardkit import (btn_width, cb, esc, fit, fit_rows,  # noqa: F401
                      money, signed)
from .cardkit import copy_buttons as copy_row  # noqa: F401

CAP = 4096

# Telegram's Bot API limit on callback_data, in BYTES rather than characters.
#
# It fails the same way `fit()` exists for: over the limit, the API rejects
# the WHOLE sendMessage with BUTTON_DATA_INVALID, so the symptom is a card
# that never arrives rather than a button that misbehaves. And it only
# happens at the longest addresses -- a 44-character Solana mint under the
# longest chain name -- so it passes every test written with a short one.
#
# Measured 2026-09-11 across every callback this bot can emit: the worst is
# `a:tk:ed:robinhood:` plus a 42-byte EVM address at 60, and
# `a:tk:ed:solana:` plus a 44-character mint at 59. Nothing is over today.
# Four bytes of headroom is not a margin anybody should rely on by accident,
# which is what `cb()` is for.
CALLBACK_LIMIT = cardkit.CALLBACK_LIMIT


def fits_callback(data: str) -> bool:
    """Whether one already-built callback string is within the limit."""
    return len(str(data).encode()) <= CALLBACK_LIMIT


# The day-by-day trade list is off by default: it was the densest block on a card
# and pushed everything else below the fold on a phone.
SHOW_TRADES = False

# How much of a card the rows of a list may use. The rest is the heading, the
# "and N more" line and the margin fit() keeps -- a card that spends every byte
# on rows has nowhere to say what it left out.
ROOM = CAP - 400

# A ceiling on the dormant rows regardless of size, so a token with 94 sleepers
# does not spend a second building rows the card has no room to print. The real
# limit is ROOM; this only stops the work.
# Every sleeper is on SOME page (owner, 2026-10-20: "I dont have arrow or
# any navigation button to go to second page"); this only bounds the work.
MAX_DORMANT_ROWS = 300

TIER = {
    # The fallback when a badge is withdrawn for want of evidence: the alert
    # still happened, and something has to name it.
    "buyer": "BUYER",
    "whale": "WHALE", "rich": "RICH", "exchange": "MAYBE EXCHANGE", "kol": "KOL",
    "smart_money": "SMART MONEY", "bot": "BOT", "arb": "ARB", "mm": "MARKET MAKER", "scam": "SCAM",
    "fresh": "FRESH",
    "dormant_7d": "DORMANT", "dormant_10d": "DORMANT",
    "team": "TEAM", "bundle": "BUNDLE", "sniper": "SNIPER",
    "insider_linked": "INSIDER", "shrimp": "SHRIMP", "fish": "FISH",
}

# Hidden means filtered out, not merely unmapped: removing a label from TIER was
# not enough, because the lookup fell back to the raw key and new_holder came
# back as "NEW_HOLDER" on every card.
HIDDEN = {"new_holder", "normal"}

BAND = {"solid": "✅ Worth weighing", "mixed": "🟡 Read with care",
        "thin": "🔴 Do not lean on it"}

# Idle time is only reported for the wallets it says something about. Every
# wallet has some gap before it buys; on an ordinary holder that is just the last
# time they did anything, not a finding.
TIMING = {"fresh", "dormant_7d", "dormant_10d"}


def token_price(v) -> str:
    """A token price, at a readable number of digits.

    Extracted from price_card, which had it inline. money() is wrong for this:
    it renders anything under a dollar as "<$1", which is true of almost every
    token anybody scans and tells the reader nothing. Shared so the entry
    average and the price card cannot disagree about how a price looks.
    """
    v = float(v or 0)
    if v <= 0:
        return "$0"
    if v < 0.01:
        return "$" + (f"{v:.10f}".rstrip("0") or "0")
    return f"${v:,.4f}" if v < 1 else f"${v:,.2f}"


def moved(pct) -> str:
    """Past ten-fold a percentage stops being readable: 481x lands, +48,000%
    does not."""
    if pct is None:
        return "—"
    mult = 1 + pct / 100
    if mult >= 10:
        return f"{round(mult)}x" if mult >= 100 else f"{mult:.1f}x"
    return f"{'+' if pct >= 0 else ''}{pct:.1f}%" if abs(pct) < 10 else f"{'+' if pct >= 0 else ''}{pct:.0f}%"


def quoted(lines: list[str], expandable: bool = False) -> str:
    """A block Telegram draws a rule beside.

    <blockquote> is the only real container in Telegram's HTML — <pre> renders
    as a code widget with a guessed language label, which is why it is not used
    anywhere here. It takes inline formatting and newlines but no block tags, so
    it is built from finished lines and emitted as one string.

    `expandable` folds it to its first lines behind Telegram's own "show
    more" -- for the caveats and methodology a reader wants available, not
    in the way (.184).
    """
    tag = "<blockquote expandable>" if expandable else "<blockquote>"
    return tag + '\n'.join(l for l in lines if l is not None) + "</blockquote>"


def section(icon: str, title: str, rows: list, scope: str | None = None,
            expandable: bool = False) -> str:
    """One card section as a quote: the `sec` header, then its rows (.184).

    Asked for with a screenshot of the /scan card: "format it in the neatest
    way possible ... using the best things telegram provides". A quote is
    Telegram's only box: each section reads as one block with a rule beside
    it instead of a run of lines, and it stays ONE element for `fit()`, which
    can drop a whole section but never cut into one. Nothing to say, no
    section: an empty box is noise.
    """
    rows = [r for r in rows if r]
    return quoted([sec(icon, title, scope), *rows], expandable) if rows else ""


def folded(rows: list, title: str = "Notes") -> str:
    """The card's caveats, folded into ONE expandable quote at its foot.

    Every "priced for 10 of 11", "no bundle-proof source is read" and
    "exchange funder left out" used to be an italic paragraph between the
    facts, so the numbers had to be dug out from between the disclaimers.
    They are still on the card -- a claim keeps its limits -- one tap away.
    """
    rows = [r for r in rows if r]
    return quoted([f"ℹ️ <b>{esc(title)}</b>", *rows], expandable=True) if rows else ""


def blocks(parts: list, note: str | None = None) -> str:
    """A card made of sections: empty parts dropped, then `fit()`."""
    return fit([p for p in parts if p], note=note)


# Badges that lead, in this order, whatever order the labels arrived in.
#
# Ordered by what the alert is actually hunting rather than by size. Dormancy
# and freshness are the signal: a wallet that has been silent for weeks and
# wakes up for one token, or one made days ago, is the event. Being a whale on
# top of that makes it louder, but a dormant wallet is worth reporting whatever
# it is worth -- and reading "WHALE · DORMANT" put the amplifier where the
# signal belongs.
#
# KOL stays first. It is the one that changes what happens next, because the
# entry stops being private the moment they post it.
# Flagged kinds lead: somebody recognised this wallet, which outranks
# anything measured about it.
LEADS = ("scam", "mm", "kol", "dormant_10d", "dormant_7d", "fresh",
         "smart_money", "whale")


def _ticker(symbol) -> str:
    """A token symbol, marked as one.

    The header used to read "fone · WHALE", which puts a ticker and a wallet
    category either side of the same separator and so implies they are the same
    kind of thing. The $ prefix is the convention that says "this is what the
    token is called" without needing a word to explain it.
    """
    sym = str(symbol or "?").strip().lstrip("$") or "?"
    return "$" + sym


def _winrate(g: dict) -> str:
    """The win-rate line, or an honest account of why there is not one.

    Three different absences, told apart, because they mean different things:

      N/A   the record was read and cannot support a win rate -- too few tokens,
            or nothing closed yet. There is data; it does not answer this.
      no data  the lookup did not land at all, so nothing is known either way.

    GMGN reports a wallet that has never sold as 0%, which reads exactly like a
    wallet that lost every trade. Beside "realised +$0" that is not a bad record,
    it is an absent one.
    """
    wr, tokens = g.get("winRate"), g.get("tokens") or 0
    # The chain-built EVM record (`evm_record.build`) counts `tokens` as
    # every token BOUGHT and takes its win rate over the CLOSED ones, so
    # "80% over 12 tokens" was 4 of 5 closed, and "only 12 tokens traded,
    # too few" was 3 closed. When the record says how many closed, that is
    # the denominator. GMGN's records carry no `closed` and read as before.
    closed = g.get("closed")

    if wr is None and not g.get("statsKnown"):
        return "Win rate <i>— not enough data</i>"

    if wr is not None and wr <= 0 and not g.get("sells") and not (g.get("realisedUsd") or 0):
        return ("Win rate <b>N/A</b> <i>— no closed trades yet"
                + (f" across {tokens} tokens" if tokens else "") + "</i>")

    if wr is None and closed is not None:
        return (f"Win rate <b>N/A</b> <i>— only {closed} of {tokens} "
                f"token{'' if tokens == 1 else 's'} closed, too few to score</i>")

    if wr is None:
        return (f"Win rate <b>N/A</b> <i>— only {tokens} "
                f"token{'' if tokens == 1 else 's'} traded, too few to score</i>")

    if closed is not None:
        return (f"Win rate <b>{round(wr)}%</b> over {closed} closed "
                f"token{'' if closed == 1 else 's'}")
    return f"Win rate <b>{round(wr)}%</b> over {tokens} tokens"


def _meter(score: int, width: int = 10) -> str:
    """A ten-block bar. Blocks rather than a percentage sign, because the bar is
    doing the comparing: two wallets in the same band are told apart at a glance
    by where their bars stop, which a bare number makes you work out."""
    filled = max(0, min(width, round(score / 100 * width)))
    return "█" * filled + "░" * (width - filled)


def verdict(rating: dict | None, wide: bool = False) -> list[str]:
    """The band, the number behind it, and — where there is room — the scale.

    The score was computed all along and never shown. A band alone cannot
    separate a wallet that scraped into "read with care" from one that nearly
    cleared it, and those are different wallets.

    It is deliberately not presented as a percentage or a rating out of five.
    Every wallet starts at 50 and each finding moves it; the number is a summary
    of the reasons listed underneath, and it means nothing apart from them.
    """
    if not rating:
        return ["<b>No verdict</b> <i>— not enough about this wallet to weigh</i>"]

    band = BAND.get(rating.get("band"), rating.get("band") or "No verdict")
    score = int(rating.get("score") or 0)
    if not wide:
        return [f"<b>{band}</b> · <b>{score}</b><i>/100</i>"]

    return [
        f"<b>{band}</b>",
        # One space: two showed as a gap on the phone (`empty_space`), and
        # the gallery never caught it because its score page had no rating.
        f"<code>{_meter(score)}</code> <b>{score}</b><i>/100</i>",
        "",
        "<i>Every wallet starts at 50. Each finding below moves it.</i>",
        "<i>65 and up worth weighing · 38 to 64 read with care · "
        "under 38 do not lean on it</i>",
    ]


def _score_row(rating: dict) -> str:
    """/walletcheck's heuristic rating (`rate_holder`, from THIS read's age,
    spread and stables) as a LABELLED row. It was the panel's first line
    with no label at all -- "🟡 Read with care · 52/100" -- on the same card
    as the stored "RayTrack verdict" box, so a reader saw two verdicts and
    nothing saying they were different things. "Verdict" means the stored
    row only; this is a score, and it says where it came from."""
    band = BAND.get(rating.get("band"), rating.get("band") or "No band")
    score = int(rating.get("score") or 0)
    return cardkit.row("Wallet score", f"{esc(band)} · {score}/100",
                       "<i>from this read</i>")


def _badges(labels) -> list[str]:
    out = []
    labels = ([l for l in LEADS if l in labels]
              + [l for l in labels if l not in LEADS])
    for l in labels:
        if l in HIDDEN:
            continue
        name = TIER.get(l, l.replace("_", " ").upper())
        if name not in out:
            out.append(name)
    return out


def _stamp(ts) -> str:
    """UTC, because everything else here is a chain timestamp and a local reading
    invites comparison against explorers that all show UTC."""
    t = time.gmtime(int(ts))
    m = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
         "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][t.tm_mon - 1]
    return f"{m} {t.tm_mday} {t.tm_year}, {t.tm_hour:02d}:{t.tm_min:02d} UTC"


def _day(ts) -> str:
    t = time.gmtime(int(ts))
    m = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
         "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][t.tm_mon - 1]
    return f"{m} {t.tm_mday}"


def _ago(ts) -> str:
    s = max(0, time.time() - ts)
    if s >= 86400:
        return f"{int(s // 86400)}d"
    if s >= 3600:
        return f"{int(s // 3600)}h"
    return f"{int(s // 60)}m"


def _idle_for(sec) -> str:
    """Reads down to minutes: 'idle 40 minutes' and 'idle 40 days' are opposite
    findings, and flooring to whole days hid the first entirely."""
    s = max(0, int(sec or 0))
    d = s // 86400
    if d >= 1:
        return f"{d} day{'' if d == 1 else 's'}"
    h = s // 3600
    if h >= 1:
        return f"{h} hour{'' if h == 1 else 's'}"
    m = s // 60
    return f"{max(1, m)} minute{'' if m == 1 else 's'}"


def _hold(sec) -> str:
    if sec >= 86400:
        return f"{round(sec / 86400)}d"
    if sec >= 3600:
        return f"{round(sec / 3600)}h"
    return f"{max(1, round(sec / 60))}m"


def _shown_tags(g) -> list[str]:
    """GMGN returns which trading terminal a wallet uses in the same list as its
    behavioural tags. "padre, axiom" beside a holding reads as a finding and is
    not one."""
    return [t.replace("_", " ") for t in (g.get("tags") or [])
            if str(t).lower() not in NOISE_TAGS]


def _pct_of_wallet(h) -> str:
    # Capped at 100: the numerator is the balance at the DexScreener price and
    # the denominator is Helius pricing the same position, and on a thin token
    # they disagree enough to print "104% of wallet".
    if (h.get("usdTotal") or 0) > 0 and h.get("positionUsd") is not None:
        share = min(100, h["positionUsd"] / h["usdTotal"] * 100)
        # `:.0f` printed $1.5k of a $312k wallet as "0% of wallet" -- a zero
        # for a share that is not zero. HTML: both callers put it in a card.
        return "&lt;1% of wallet" if 0 < share < 1 else f"{share:.0f}% of wallet"
    return ""


def _pnl_rows(p: dict) -> list[str]:
    """A scanned holder's money on this token, each row on ONE base.

    Floating is the bag still held against what THAT bag cost. Once it has
    sold, Net is the whole round trip -- everything paid, everything taken
    out (gross proceeds, which is not profit), and what that leaves with the
    bag at today's price -- so the three figures on it add up. With nothing
    sold the Floating row is the whole story."""
    mv = "" if p.get("floatingPct") is None else f" ({moved(p['floatingPct'])})"
    out = [cardkit.row("Floating", f"{signed(p['floatingUsd'])}{mv}",
                       f"on {money(p['openCostUsd'])} still held")]
    if p.get("hasSold") and p.get("netUsd") is not None:
        net = ("" if p.get("netPct") is None else f" ({moved(p['netPct'])})")
        out.append(cardkit.row("Net", f"{signed(p['netUsd'])}{net}",
                               f"paid {money(p['costUsd'])} in all"
                               if p.get("costUsd") is not None else None,
                               f"took out {money(p['realisedUsd'])}"
                               if p.get("realisedUsd") is not None else None))
    return out


# ---------------- the quick quote ----------------

def _span(seconds) -> str:
    """Age, at the resolution the age is interesting at.

    A token minted this morning is measured in minutes and a year-old one in
    months, and printing "525600m" for the second is how a card stops being
    read.
    """
    if seconds is None:
        return "unknown"
    if seconds < 3600:
        return f"{max(1, seconds // 60)}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    d = seconds // 86400
    return f"{d}d" if d < 365 else f"{d // 365}y {(d % 365) // 30}mo"


def _volume(n) -> str:
    return money(n) if n is not None else "—"


def _flow(buys, sells) -> str:
    """Buys against sells, with the side that is winning said out loud.

    The two counts alone make you do the arithmetic; on a card being read in a
    fast group nobody does it. Words, not 🟢/🔴: CARD SYSTEM v3 keeps emoji
    off the rows (the icon on line 1 is the card's one mark).
    """
    if buys is None or sells is None:
        return ""
    total = buys + sells
    if not total:
        return "no trades"
    share = buys / total * 100
    lean = ("buys lead" if share >= 55 else "sells lead" if share <= 45
            else "even")
    return f"{buys} buys · {sells} sells · {lean}"


def _delta(pct, window: str | None = None) -> str | None:
    """A price move, said so it cannot be read as anything else.

    "-28% 24h" was reported as confusing, and fairly: the minus is a hyphen at
    small sizes, and the number and the window run together into what looks
    like two figures. An arrow says the direction before the digits are read,
    and the window gets a word.
    """
    if pct is None:
        return None
    arrow = "▲" if pct >= 0 else "▼"
    # The window is dropped where the label already carries it: "Last hour
    # ▲ 17% in 1h" says the same thing twice.
    return (f"{arrow} {moved(pct).lstrip('+-−')}"
            + (f" in {window}" if window else ""))


def _concentration(h: dict | None) -> list[str]:
    """How many hold it, and how much the biggest few hold -- as the price
    card's Holders rows.

    Two separate reads, and each can fail without the other: the count comes
    from paging or from the index, the spread comes from the twenty largest
    accounts and is exact at any size. Pools are named separately rather than
    folded in -- on most tokens the largest account is the liquidity pool, and
    counting it would describe the DEX rather than anybody holding the token.
    """
    if not h:
        return [cardkit.row("Holders", missing="could not read them")]
    owners = h.get("owners")
    count = (f"{owners:,}+" if h.get("capped") else f"{owners:,}") if owners else None
    top = h.get("top") or []
    out = []
    if top:
        # No verdict on the number: whether 40% in ten wallets is a treasury, a
        # locker or one person is what /scan reads, and this has not looked.
        spread = f"top {len(top)} hold <b>{h['top10Pct']:.0f}%</b>"
        out.append(cardkit.row("Holders", count, spread) if count
                   else spread[:1].upper() + spread[1:])
        # Each with its own per cent sign and room around the separator.
        # "2.5·2.4·2.3·2.3·2.1%" was read as a single figure -- which it looks
        # exactly like -- rather than as five wallets.
        out.append("Biggest wallets "
                   + " · ".join(f"<b>{p:.1f}%</b>" for p in top[:5]))
        if (h.get("pooledPct") or 0) >= 1:
            out.append(f"<i>pools, vaults and burns hold {h['pooledPct']:.0f}% more, "
                       "not counted above</i>")
    elif (h.get("pooledPct") or 0) >= 1:
        # Nothing failed: every one of the biggest accounts is a pool or a
        # vault, which is itself the answer.
        out.append(cardkit.row("Holders", count) if count else None)
        out.append("<i>the largest accounts are all pools, vaults and burns, "
                   f"{h['pooledPct']:.0f}% of supply</i>")
    elif count:
        out.append(cardkit.row("Holders", count))
        # A refusal is not a size. The biggest-holders read failing (an
        # explorer 500, an RPC error) printed "too many accounts to weigh",
        # a verdict on the token drawn from our own failed call.
        out.append("<i>biggest holders could not be read just now</i>"
                   if h.get("topFailed") else
                   "<i>too many accounts to weigh quickly</i>")
    elif h.get("countFailed"):
        return [cardkit.row("Holders", missing="could not read them just now"
                            if h.get("topFailed") else
                            "count could not be read just now")]
    else:
        # Only the real budget timeout reaches here: paging that ran out of
        # time IS a large token. No "/scan counts them properly" -- a scan
        # pages a capped number of accounts too, and says "+" when it does.
        return [cardkit.row("Holders", missing="too many accounts to read "
                            "quickly")]
    return [x for x in out if x]


# ---------------------------------------------------------------------------
# CARD SYSTEM v3 -- command replies and panels (PANEL budget).
#
# Owner, 2026-10-10: "all these alert cards aren't looking good, unorganised,
# poor texting and formatting ... design it like a pro". The replies a person
# ASKS for (/price, /holders, /scan, a holder, /walletcheck, the watch and
# dormant screens, the tracking panel) keep the alerts' one skeleton: line 1
# the event in bold CAPS and the ticker linked to its chart, a short TOP, the
# numbers in ONE untitled box, then titled boxes (`_kit_section`, at most six
# quotes in all), one expandable fold for the caveats, and the FOOT -- the CA
# or the wallet in <code> to copy, and one italic meta line. One blank line
# between blocks and none inside one: no empty boxes, no stray gaps (asked
# for alongside: "also see empty spaces").
# ---------------------------------------------------------------------------

def _kit_section(title: str, rows, scope: str | None = None) -> str | None:
    """A PANEL card's titled box: the bold title, an italic scope after it,
    then its rows. Nothing to say, no box -- an empty quote is a gap on the
    phone that reads as a card that failed to render."""
    rows = [r for r in (rows or []) if r]
    if not rows:
        return None
    head = f"<b>{esc(title)}</b>" + (f" · <i>{esc(scope)}</i>" if scope else "")
    return "<blockquote>" + "\n".join([head, *rows]) + "</blockquote>"


def _kit_meta(*parts_html) -> str | None:
    """The italic last line from TRUSTED html parts (callers escape what is
    dynamic), empty parts dropped. Never an <i> inside: `cardkit.for_room`
    reads this line back."""
    parts = [p for p in parts_html if p]
    return f"<i>{' · '.join(parts)}</i>" if parts else None


def _token_slot(chain, mint, symbol) -> str | None:
    """Line 1's slot for a token: $TICK linked to its chart, or -- with no
    symbol -- the short address linked to the same chart (never the words
    "this token", which name nothing). A blank symbol ("", "$") is no
    symbol: never a bare "$" -- the CA line below still says exactly which
    token it is.

    `chain` None means the caller does not know it: a base58 mint is Solana,
    but an 0x address is any of four EVM chains, and a Solana chart for a
    Base token is a dead link on a correct card -- so it is left unlinked.

    ONE definition: the follow-ups (family 2) and the panels (family 4) each
    wrote a `_token_slot`, and the later one silently won at import, putting
    a Solana chart on an unknown-chain 0x token (the `_span_short` trap)."""
    if symbol is not None and not str(symbol).strip().lstrip("$"):
        symbol = None
    # An 0x token "on Solana" is a stray the old writers filed (CUBE, the
    # owner's 2026-10-15 report): no chain at all, as far as a link goes.
    if (str(mint or "").lower().startswith("0x")
            and str(chain or "").lower() in ("", "solana")):
        return cardkit.tick(symbol) if symbol else (
            esc(cardkit.short(mint)) if mint else None)
    chain = chains.chain_for(mint, chain)
    if symbol:
        return cardkit.ticker_link(chain, mint, symbol)
    if mint:
        return cardkit.link(cardkit.url(chain, "chart", mint),
                            cardkit.short(mint))
    return None


def _when(ts) -> str:
    """'9 Oct 14:00 UTC' -- a date and a clock in the system's words."""
    return f"{cardkit.day(ts)} {cardkit.clock(ts)}"


def _left_words(seconds) -> str:
    """Time REMAINING in `cardkit.dur`'s words ("8h 55m", "21h", "2d 4h"),
    and "under 1m" for the last minute: "0s left" reads as already over.
    A watch with no end is "no end" (`cardkit.endless`), never "36500d"."""
    s = int(seconds or 0)
    if cardkit.endless(s):
        return "no end"
    return cardkit.dur(s) if s >= 60 else "under 1m"


def _bounded(entries: list, room: int, more_word: str = "more",
             total: int | None = None) -> list:
    """List entries (each a list of lines) kept whole while their raw size
    fits `room`, then 'and N more'. One quote is ONE element for `fit()`: a
    box that outgrew the card would be dropped whole, so the list is
    measured before it is boxed and says honestly what it left out."""
    out, used, shown = [], 0, 0
    for e in entries:
        cost = sum(len(x) + 1 for x in e)
        if out and used + cost > room:
            break
        out.extend(e)
        used += cost
        shown += 1
    # Counted against everything there was (`total`), not the entries a
    # caller capped before building them: "and 7 more" of 94 is a lie.
    whole = len(entries) if total is None else max(total, len(entries))
    if whole > shown:
        out.append(f"<i>and {whole - shown} {more_word}</i>")
    return out


def _authorities(t: dict, m: dict | None = None) -> str | None:
    """The contract's own answers as panel rows, one per line (CARD SYSTEM
    v3: no emoji in a row -- the warning is the bold words).

    An ERC-20 first, because the Solana answer is actively wrong there.
    Below, an empty mintAuthority MEANS revoked. An ERC-20 has neither
    authority to revoke, so a token with no such fields would have collected
    that reassurance for free -- a safety claim about a question the chain
    does not ask, on a token that may well have an owner-only mint function.
    So this answers the questions that chain CAN answer instead."""
    if (t or {}).get("authorityModel") == "erc20":
        warn = []
        if t.get("proxy"):
            warn.append("<b>Upgradeable</b> · the code behind this address "
                        "can be replaced")
        # `is False`, not falsy. An unread flag arrives as None and means
        # nobody looked, which is not the same claim as "nobody published it".
        if t.get("verified") is False:
            warn.append("<b>Source not published</b> · nobody outside can "
                        "read what it does")
        if warn:
            return "\n".join(warn)
        # The clean bill only where both flags were actually read. Blockscout
        # dropping the /addresses call left them both None, and the line below
        # would then hand a token a clean bill on the strength of two reads
        # that never happened.
        if t.get("verified") is None or t.get("proxy") is None:
            return ("<i>Contract flags could not be read: no word either way "
                    "on a published source or an upgradeable contract</i>")
        return ("<b>Verified, not upgradeable</b> · this chain has no mint "
                "or freeze authority to revoke")

    # Jupiter states both as disabled or not; used when the mint account could
    # not be read, so a card built from the index alone still answers the first
    # question anybody asks about a new token.
    if not t and m and m.get("mintAuthorityDisabled") is not None:
        t = {"mintAuthority": None if m.get("mintAuthorityDisabled") else "live",
             "freezeAuthority": None if m.get("freezeAuthorityDisabled") else "live"}
    if not t:
        return None
    live = []
    if t.get("mintAuthority"):
        live.append("mint")
    if t.get("freezeAuthority"):
        live.append("freeze")
    if not live:
        return "<b>Mint and freeze revoked</b>"
    what = " and ".join(live)
    return (f"<b>{what.capitalize()} authority is still live</b> · "
            + ("supply can still be printed" if "mint" in live
               else "your tokens can be frozen in place"))


def price_card(q: dict) -> str:
    """What a token is, right now, in one read (CARD SYSTEM v3).

    Ordered by what somebody actually opens this for -- reported: "the mc,
    price change, movement etc. these all should be marked like my eye goes
    there first". Line 1 names the token and links its chart; the FIRST box
    is the numbers -- the cap and the day's move, the hour, the price, the
    liquidity and volume behind them; then titled boxes for the holders and
    the contract; the CA closes it, tap to copy.

    Deliberately the shallow half of a scan. Everything here comes from three
    calls, and the things it does not say -- who the holders are, when they
    bought, how many wallets were made yesterday -- are said by /scan, which is
    a button away rather than a different command to remember.
    """
    # The chain `quote` resolved, never a Solana default: an 0x address with
    # no chain named (None) is left unlinked by `_token_slot`, where
    # `or "solana"` linked a Base token to a Solana chart.
    evm = str(q.get("mint") or "").lower().startswith("0x")
    chain = q.get("chain") or (None if evm else "solana")
    if not q.get("found"):
        return cardkit.card(
            cardkit.head("error", tag="NOTHING FOUND"),
            # Said per family: "no mint account on Solana" about an 0x
            # address names a read nobody made.
            top=["No pool on any index and no explorer record of this "
                 "contract" if evm else
                 "No pool on DexScreener or Jupiter, and no mint account "
                 "on Solana"],
            foot=[cardkit.ca(q.get("mint")),
                  _kit_meta("check the address: a token that has not "
                            "launched yet looks exactly like this")],
            budget=cardkit.PANEL, name="price_card")

    m, t = q.get("market") or {}, q.get("token") or {}
    h = q.get("holders") or {}
    sym = q.get("symbol") or "?"
    price = m.get("priceUsd")
    mcap = m.get("marketCap") or m.get("fdv")
    chg = m.get("change24h")

    about = []
    if q.get("name") and q["name"].strip().lower() != sym.strip().lower():
        about.append(cardkit.clip(q["name"], 28))
    if m.get("dex"):
        about.append(m["dex"])
    if m.get("pairCount"):
        about.append(f"{m['pairCount']} pool" + ("s" if m["pairCount"] != 1 else ""))
    if q.get("ageSeconds") is not None:
        about.append(f"{_span(q['ageSeconds'])} old")

    # The numbers, in ONE box, in the order the card is opened for.
    rows = [cardkit.row("MC", money(mcap) if mcap else None,
                        f"24h {cardkit.move(chg)}" if chg is not None else None,
                        missing="not read")]
    said = _flow(m.get("buys1h"), m.get("sells1h"))
    if m.get("change1h") is not None:
        rows.append(cardkit.row("1h", cardkit.move(m["change1h"]), said))
    elif said:
        rows.append(f"1h {said}")
    if price:
        # Sub-cent prices need their zeros; $0.00 is not a price.
        rows.append(cardkit.row("Price", token_price(price)))
    if m.get("liquidityUsd"):
        ratio = q.get("liqRatio")
        # Market cap over liquidity: how many times bigger the paper value is
        # than the money that would have to be there to realise it.
        rows.append(cardkit.row(
            "Liq", money(m["liquidityUsd"]),
            f"MC is {ratio:.0f}x it" if ratio and ratio >= 2 else None,
            "<i>thin</i>" if m["liquidityUsd"] < 15_000 else None))
    if m.get("volume24h") is not None:
        rows.append(cardkit.row(
            "Volume", _volume(m.get("volume24h")),
            f"{_volume(m['volume1h'])} in 1h" if m.get("volume1h") is not None
            else None, qualifier="24h"))

    # Jupiter counts holders too, and on a token too new for the chain read to
    # finish it is the only count there is.
    if not h.get("owners") and m.get("holderCount"):
        h = {**h, "owners": m["holderCount"], "capped": False}
    auth = _authorities(t, m)

    links = [cardkit.link(m[k], name)
             for k, name in (("website", "Site"), ("twitter", "X"),
                             ("telegram", "TG")) if m.get(k)]
    return cardkit.card(
        cardkit.head("price", slot_html=_token_slot(chain, q.get("mint"), sym)),
        top=[cardkit.sub(*about)],
        panel_html=cardkit.panel(*rows),
        sections=[_kit_section("Who holds it", _concentration(h)),
                  _kit_section("Contract", auth.split("\n") if auth else [])],
        foot=[cardkit.ca(q["mint"]),
              _kit_meta(*links, "price and pools only, /scan reads who "
                                "holds it")],
        budget=cardkit.PANEL, name="price_card")


def _people(n) -> str:
    n = int(n or 0)
    return f"{n:,}"


def _holder_row(label: str, now: int, then: float, extra: str = "") -> str:
    """One window: which way the count went and by how many, then the share
    and what it was (CARD SYSTEM v3 row: `24h <b>▼ 193</b> · 16.9% · was
    1,142`).

    The absolute change leads because that is the question -- "did people
    arrive or leave" -- and the percentage follows it for scale. Jupiter
    reports only the percentage; the count it implies is worked out here and
    marked as implied wherever it is shown. The arrow carries the sign, so no
    ASCII minus is left to read as a hyphen.
    """
    delta = now - then
    arrow = "▲" if delta > 0 else "▼" if delta < 0 else "▬"
    pct = (abs(delta) / then * 100) if then else 0
    return (f"{esc(label)} <b>{arrow} {abs(delta):,.0f}</b>"
            f" · {pct:.1f}% · was {_people(then)}{extra}")


def holder_card(mint: str, symbol: str | None, now: int, windows: list,
                asked=None, measured=None, span: str | None = None,
                first_seen=None, chain=None) -> str:
    """Holder count, and how it has moved (CARD SYSTEM v3: the count on
    line 1, one titled box per source, the CA to copy).

    Two sources, never blended. Jupiter's rolling windows are what it reports
    for every token; the asked-for window is answered from this bot's own
    snapshots and only when one sits close enough to the moment in question.
    Each is labelled, because "down 200 in six hours" measured two different
    ways is two different claims.

    `chain` is the one the caller resolved. It was hard-coded Solana, so an
    EVM token's ticker opened a Solana chart; None on an 0x address leaves
    it unlinked (`_token_slot`), a base58 mint is Solana either way.
    """
    top = [] if now else ["Could not read the holder count just now"]
    asked_rows: list = []
    if asked:
        if measured:
            was, age = measured
            asked_rows.append(_holder_row(f"{span}", now, was))
            if abs(age - asked) > 300:
                asked_rows.append(f"<i>against my snapshot from {cardkit.dur(age)} "
                                  f"ago, the nearest I have to {esc(span)}</i>")
        else:
            have = (f"the oldest I have is {cardkit.dur(first_seen[1])} ago"
                    if first_seen else "I have no earlier record of it")
            asked_rows += [f"<i>I cannot answer {esc(span)} for this token yet: "
                           f"{have}</i>",
                           "<i>it is recorded from now on, so ask again later "
                           "and it will be exact</i>"]
    return cardkit.card(
        cardkit.head("holders", _people(now) if now else None,
                     slot_html=_token_slot(chain, mint, symbol)),
        top=top,
        sections=[_kit_section(f"Over the last {span}", asked_rows,
                               scope="my own snapshots"),
                  _kit_section("Jupiter's own windows", windows)],
        foot=[cardkit.ca(mint),
              _kit_meta("a rising count is people arriving, not conviction: "
                        "an airdrop and a bid look identical from here")],
        budget=cardkit.PANEL, name="holder_card")


#: How much label a single keyboard ROW can show on a phone, in rough
#: character widths, and the most buttons one may hold.
#:
#: TELEGRAM GIVES EVERY BUTTON IN A ROW THE SAME WIDTH, so the longest
#: label decides whether ANY of them truncate -- a row is only as
#: readable as its worst member. Reported three times with a screenshot:
#: six duration buttons on one row rendered as "1h ... ... ... ... ...",
#: five of six unreadable, and "Dormant / re-entry" came out as
#: "Dormant / re-..." two-to-a-row.
#:
#: 34 and 4 are measured against that screenshot rather than guessed:
#: the intervals row shows FOUR short labels and renders correctly, so
#: four is the ceiling; "Fresh wallet" fits two-up at ~15 width and
#: "Dormant / re-entry" does not at ~21, which puts the row budget
#: between 30 and 42.
ROW_BUDGET, ROW_MAX = cardkit.ROW_BUDGET, cardkit.ROW_MAX


def holder_keyboard(mint: str) -> dict:
    """The windows worth one tap, and the way back to the price card."""
    return {"inline_keyboard": [
        [{"text": "6h", "callback_data": f"a:H:6h:{mint}"},
         {"text": "12h", "callback_data": f"a:H:12h:{mint}"},
         {"text": "24h", "callback_data": f"a:H:24h:{mint}"},
         {"text": "3d", "callback_data": f"a:H:3d:{mint}"}],
        [{"text": "🔄 Refresh", "callback_data": f"a:H:-:{mint}"},
         {"text": "💰 Price", "callback_data": f"a:Q:r:{mint}"}]]}


def price_keyboard(mint: str, market: dict | None = None) -> dict:
    """The things anyone does next after reading a quote.

    A scan is not started for them: it costs two minutes and a daily allowance,
    and a button that spends those without being asked is a button people learn
    to avoid. No Chart button (CARD SYSTEM v3, P5): the ticker on line 1 IS
    the chart link, and a button that repeats a link is a second place to
    look for one thing.
    """
    return {"inline_keyboard": [
        [{"text": "🔬 Full scan", "callback_data": f"a:Q:s:{mint}"},
         {"text": "👀 Watch", "callback_data": f"a:Q:w:{mint}"}],
        [{"text": "🔄 Refresh", "callback_data": f"a:Q:r:{mint}"}]]}


# ---------------- the scan summary ----------------


def _entry_rows(e: dict | None) -> tuple[list[str], list[str]]:
    """The average entry as card rows, and its coverage as notes.

    Nothing at all is the common case on an old token and it is not a failure:
    GeckoTerminal keeps about 190 days of candles, so a holder who bought a
    year ago has no price to look up and never will. A block that printed
    "average entry unknown" on every mature token would be noise; a block that
    printed a number over two holders out of forty would be worse -- so the
    coverage always goes with it, in the notes.
    """
    if not e or not e.get("priced"):
        return [], []
    lead = (f"Avg entry <b>{money(e['avgMcap'])}</b> MC" if e.get("avgMcap")
            else f"Avg entry <b>{token_price(e['avgPriceUsd'])}</b>")
    if e.get("sinceAvgPct") is not None:
        lead += f" → now <b>{moved(e['sinceAvgPct'])}</b>"
    notes = []
    # Weighted against plain. They only diverge when one large holder is
    # dragging the average, and that divergence is the interesting part.
    if e.get("meanPriceUsd") and e.get("avgPriceUsd"):
        gap = abs(e["meanPriceUsd"] / e["avgPriceUsd"] - 1)
        if gap >= 0.25:
            notes.append("Average entry is weighted by size; unweighted it is "
                         + (f"{money(e['meanPriceUsd'] * (e['avgMcap'] / e['avgPriceUsd']))} MC"
                            if e.get("avgMcap") else token_price(e["meanPriceUsd"])) + ".")
    # The coverage, always. This is the line that stops the average being read
    # as a statement about everybody.
    cover = f"Entry priced across {e['priced']} of {e['of']} notable holders"
    if e.get("missing"):
        cover += f" — {e['missing']} had no price: {esc(e['missReason'])}"
    notes.append(cover + ".")
    return [lead], notes


def _entry_block(e: dict | None) -> list[str]:
    """The average entry and its coverage as plain lines (the EVM scan and
    older callers); the scan card itself uses `_entry_rows`."""
    rows, notes = _entry_rows(e)
    if not rows:
        return []
    return ["", *rows, *[f"<i>{n}</i>" for n in notes]]

# The order changes are read in: arrivals and departures first, because they
# answer "is this a different set of people", then size, then everything that
# is a change of description rather than of money.
_DIFF_ORDER = ("new", "gone", "upsized", "reduced", "now_notable", "worth_up",
               "labelled", "active")

# The word each change opens with, inside the one SINCE YOUR LAST SCAN box
# (CARD SYSTEM v3): words, not a coloured dot per kind -- nine dots in five
# colours were a legend nobody had been given.
_DIFF_HEAD = {
    "new": "New",
    "gone": "Gone",
    "upsized": "Added to",
    "reduced": "Reduced",
    "now_notable": "Now notable",
    "worth_up": "Worth up",
    "labelled": "Newly tagged",
    "active": "Started trading",
}

# How many rows per category. The point of the section is what changed, not an
# exhaustive ledger -- and render.fit() would drop the tail anyway, silently.
_DIFF_ROWS = 4
# And how many rows in all: the box is ONE element for `fit()`, so it is
# bounded here, with the rest counted, rather than dropped whole there.
_DIFF_TOTAL = 10


def scan_changes(diff: dict) -> list[str]:
    """SINCE YOUR LAST SCAN as ONE titled box (CARD SYSTEM v3), or an honest
    line about why there is nothing to compare.

    Rendered from what services/scan_diff.compare returned and nothing else.
    An unavailable diff SAYS so -- "this is the first scan in this chat" and
    "nothing changed" are different sentences, and printing the second when the
    first is true is a claim the data does not support. Returned as a list of
    at most one section so `summary` adds it with its other boxes.
    """
    if not diff:
        return []
    title = "Since your last scan"
    if not diff.get("available"):
        reason = diff.get("reason")
        # Part 54: a first scan is a baseline, said as one -- not a blank
        # section a reader has to decode.
        if reason and "first scan" in reason:
            return [_kit_section(title, [
                "Baseline established <i>· the first scan of this token "
                "here; the next /scan shows what changed</i>"])]
        return [_kit_section(title, [f"<i>{esc(reason)}</i>"])] if reason else []

    changes = diff.get("changes") or []
    mkt = diff.get("market") or {}
    scope = f"{_ago_short(diff.get('gap_seconds'))} ago"
    rows = []
    # The token's own move first. A position that grew 30% while the token grew
    # 30% is a wallet that did nothing, and without this line every row below
    # reads as a decision somebody made.
    head = []
    if mkt.get("mcap_pct") is not None:
        head.append(f"token {_delta(mkt['mcap_pct'])}")
    if mkt.get("liquidity_pct") is not None:
        head.append(f"liquidity {_delta(mkt['liquidity_pct'])}")
    if mkt.get("holders_now") is not None and mkt.get("holders_then") is not None:
        d = mkt["holders_now"] - mkt["holders_then"]
        if d:
            head.append(f"{d:+,} holders".replace("-", "−"))
    if head:
        line = " · ".join(head)
        rows.append(line[:1].upper() + line[1:])

    if not changes:
        rows.append(f"<i>No new activity since then: no wallet moved enough "
                    f"to report. {esc(diff.get('note') or '')}</i>"
                    .replace(" </i>", "</i>"))
        return [_kit_section(title, rows, scope=scope)]

    # Part 58: the counts first, in one line, from the same categorised
    # changes the rows below list -- so the summary and the detail can never
    # disagree about how many there were.
    tally = []
    for kind, word in (("new", "new"), ("gone", "gone"), ("upsized", "added"),
                       ("reduced", "reduced"), ("now_notable", "now notable"),
                       ("active", "started trading")):
        n = sum(1 for c in changes if c["kind"] == kind)
        if n:
            tally.append(f"{'+' if kind != 'gone' else '−'}{n} {word}")
    if tally:
        rows.append(" · ".join(tally))

    listed = 0
    for kind in _DIFF_ORDER:
        these = [c for c in changes if c["kind"] == kind]
        if not these:
            continue
        for c in these[:_DIFF_ROWS]:
            if listed >= _DIFF_TOTAL:
                break
            rows.append(f"{_DIFF_HEAD[kind]} {_diff_row(kind, c)}")
            listed += 1
        extra = len(these) - min(len(these), _DIFF_ROWS)
        if extra and listed < _DIFF_TOTAL:
            rows.append(f"<i>and {extra} more</i>")
    if listed < len(changes) and listed >= _DIFF_TOTAL:
        rows.append(f"<i>and {len(changes) - listed} more changes</i>")
    return [_kit_section(title, rows, scope=scope)]


#: Labels that are claims about a wallet's MONEY (its worth, not this bag).
_SIZE_LABELS = ("whale", "rich")


def _diff_labels(c: dict) -> list[str]:
    """A change's labels, readable, with the worth beside any that claim
    money: "whale" next to a $1.2k position read as the position being a
    whale's. A size label with no worth to show is left out, never shown
    bare."""
    worth = c.get("worth")
    labels = [str(lb) for lb in (c.get("labels") or [])
              if str(lb) not in _SIZE_LABELS or worth is not None][:2]
    out = [esc(", ".join(lb.replace("_", " ") for lb in labels))] if labels else []
    if worth is not None and any(lb in _SIZE_LABELS for lb in labels):
        out.append(f"worth {money(worth)}")
    return out


def _diff_row(kind: str, c: dict) -> str:
    """One change, after its kind word: the wallet (named, short -- never a
    shortened address inside <code>, which copies as a broken one) and what
    moved. An amount nobody priced says so; it is never "$0"."""
    def amt(v):
        return money(v) if v is not None else "unpriced"
    who = _who(c.get("owner"))
    if kind == "new":
        bits = [money(c["usd"])] if c.get("usd") is not None else []
        if c.get("pct"):
            # A holder's `pct` is its share of the CIRCULATING supply (pools
            # and burns taken out), the same figure the deep dive prints as
            # "of float" -- "of supply" called one number two things.
            bits.append(f"{c['pct']:.2f}% of float")
        bits += _diff_labels(c)
        return " · ".join([who, *bits])
    if kind == "gone":
        # Out of the scanned top holders is all a scan can see: a wallet
        # that slipped to rank 51 is "gone" here and may hold plenty.
        return f"{who} · was {amt(c.get('was'))}, not among the holders scanned now"
    if kind in ("upsized", "reduced"):
        # The dollars both ways, then what decided the line: the change in
        # TOKENS. A dollar change alone moves with the price, and the box
        # already leads with the token's own move.
        arrow = f"{amt(c.get('was'))} → <b>{amt(c.get('usd'))}</b>"
        q = c.get("qty_pct")
        tokens = f" · {_delta(q)} tokens" if q is not None else ""
        return f"{who} · {arrow}{tokens}"
    if kind == "now_notable":
        return f"{who} · {amt(c.get('usd'))}, crossed the notable line"
    if kind == "worth_up":
        return f"{who} · worth {amt(c.get('was'))} → <b>{amt(c.get('worth'))}</b>"
    if kind == "labelled":
        bits = _diff_labels(c)
        return f"{who} · now {' · '.join(bits)}" if bits else who
    if kind == "active":
        return f"{who} · {c.get('was')} → {c.get('trades')} trades"
    return who


def _gap_words(seconds) -> str:
    """A duration in the units a person would use, for the activity block.

    NOT called _span_short: this file already has one of those further down,
    formatting mm:ss for the scan-busy notice, and a second definition of the
    same name silently wins at import. That printed "25920m 0s" where the card
    wanted "18d" -- a collision with no error and no clue.
    """
    v = int(seconds or 0)
    if v >= 2 * 86400:
        return f"{v // 86400}d"
    if v >= 2 * 3600:
        return f"{v // 3600}h"
    if v >= 120:
        return f"{v // 60}m"
    return f"{v}s"


def _ledger_lines(lg) -> list:
    """/walletcheck's money lines, from the wallet ledger (v35).

    Every figure is the ledger's own, with its state: a period RayTrack cannot
    cover says INSUFFICIENT and how many days it has, and unrealised on a
    wallet whose holdings were not reconciled is "if still held". Nothing is
    printed as $0 because it is unknown.
    """
    if not isinstance(lg, dict):
        return []
    out = []
    bf = lg.get("backfill") or {}
    state = str(bf.get("state") or "")
    # What the store can see of this wallet (`coverage_mode`), in the words
    # /wallet prints (COVERAGE_WORDS). On `alerted_buys_only` the trades
    # table holds the buys RayTrack alerted on and nothing else, so a
    # horizon with 0 sells is not "no sells": sells are not visible.
    mode = lg.get("mode")
    blind_sells = mode == "alerted_buys_only"
    if lg.get("trades"):
        head = [f"{lg['trades']} trades"]
        if lg.get("realised_usd") is not None:
            head.append(f"realised <b>{money(lg['realised_usd'])}</b>")
        if lg.get("unrealised_usd") is not None:
            head.append(("unrealised " if lg.get("holding_verified")
                         else "if still held ")
                        + money(lg["unrealised_usd"]))
        out += ["", "<b>💰 LEDGER</b>", " · ".join(head)]
        for name, key in (("30D", "h30"), ("60D", "h60")):
            h = lg.get(key) or {}
            if h.get("state") == "insufficient":
                out.append(f"{name} <i>insufficient — {h.get('days_covered') or 0:.0f}"
                           f" days of history seen</i>")
            elif h.get("state") == "measured":
                bits = [f"{name} realised " + (
                    money(h["realised_usd"]) if h.get("realised_usd") is not None
                    else "<i>sells not visible</i>" if blind_sells
                    else "— no sells" if h.get("sells") == 0 else "unknown")]
                if h.get("win_rate") is not None:
                    bits.append(f"win {h['win_rate']:.0f}%")
                bits.append(f"{h.get('trades') or 0} trades")
                out.append(" · ".join(bits))
            else:
                out.append(f"{name} <i>no trade recorded</i>")
    # The holdings and the sentence that reconciles them with the ledger print
    # whether or not the ledger has trades (v36). A wallet holding $148K with
    # no recorded trades is exactly the case that must say WHY, not the case
    # that may skip the section.
    tops = [t for t in lg.get("top") or [] if t.get("symbol")]
    said = [x for x in lg.get("statements") or [] if x]
    if (tops or said) and not lg.get("trades"):
        out += ["", "<b>💰 LEDGER</b>"]
    if mode in COVERAGE_WORDS and (lg.get("trades") or tops or said):
        word, why = COVERAGE_WORDS[mode]
        out.append(cardkit.row("Coverage", esc(word), f"<i>{esc(why)}</i>"))
    if tops:
        out.append("Top: " + ", ".join(
            esc(str(t["symbol"])) + (f" {money(t['value_usd'])}"
                                     if t.get("value_usd") is not None else "")
            + (" <i>(cost unknown)</i>"
               if t.get("cost_state") == "not_measured" else "")
            for t in tops[:3]))
    for x in said[:2]:
        out.append(f"<i>{esc(str(x))}</i>")
    if isinstance(lg.get("dormant"), dict) and lg["dormant"].get("gap_seconds"):
        out.append(f"Dormant {_gap_words(lg['dormant']['gap_seconds'])} before "
                   f"it woke")
    if state in ("QUEUED", "RUNNING") and bf.get("tx_seen"):
        out.append(f"<i>{bf['tx_seen']} transactions read so far; more of this "
                   f"wallet's history is being read — /walletcheck again later "
                   f"for a fuller picture.</i>")
    elif state in ("QUEUED", "RUNNING"):
        out.append("<i>Reading this wallet's history now — /walletcheck again "
                   "in a minute for trades, PnL and 30/60D.</i>")
    elif state in ("PARTIAL", "COMPLETE") and bf.get("tx_seen"):
        out.append(f"<i>History: {bf['tx_seen']} transactions read"
                   + (f" from {esc(str(bf['provider']))}" if bf.get("provider") else "")
                   + (" (more exists)" if state == "PARTIAL" else "") + "</i>")
    elif state in ("FAILED", "RATE_LIMITED"):
        out.append("<i>History could not be read right now"
                   + (" (provider rate limit)" if state == "RATE_LIMITED" else "")
                   + " — the ledger shows what RayTrack already held.</i>")
    return out


def _ago_short(seconds) -> str:
    s = int(seconds or 0)
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{round(s / 60)}m"
    if s < 172800:
        return f"{round(s / 3600)}h"
    return f"{round(s / 86400)}d"


def _scan_chain(data: dict) -> str:
    t = data.get("token") or {}
    # The scanner's own chain first; an 0x token is never Solana.
    return chains.chain_for(t.get("mint"), data.get("chain"), t.get("chain"))


def token_link(t: dict, chain: str) -> str:
    """The token's symbol, bold, opening its chart."""
    sym = esc(t.get("symbol") or "unknown")
    url = _link(chain, "chart", t.get("mint") or t.get("address") or "")
    return f'<a href="{url}"><b>{sym}</b></a>'


def token_title(t: dict, chain: str, mcap=None, icon: str = "🪙") -> str:
    """The first line of a token card: the symbol linking to its chart, the
    market cap bold, the chain small. One definition, every token card."""
    cap = f"<b>{money(mcap)}</b> MC" if mcap else miss("no market")
    return f"{icon} {token_link(t, chain)} · {cap} · <i>{esc(chains.get(chain).name)}</i>"


def summary(data: dict) -> str:
    """The scan's first card (CARD SYSTEM v3).

    Reported with a screenshot: "format it in the neatest way possible ...
    using the best things telegram provides", then the owner's 2026-10-10
    "design it like a pro". Line 1 is the token linked to its chart; line 2
    its age and holder count; the first box is the market and the contract;
    then TOP HOLDERS, COORDINATION and what changed since this room's last
    scan, each one titled box of short bold-valued rows; every caveat folded
    into one expandable Notes quote; the CA last, tap to copy. The chart
    itself is the message's link preview, above the text
    (`audit.command._scan_chart`).
    """
    t, m, s = data["token"], data.get("market") or {}, data["stats"]
    chain = _scan_chain(data)
    notes: list[str] = []
    about = []
    if t.get("mintedTs"):
        about.append(f"{_ago(t['mintedTs'])} old")
    # A floor says so, as /price's does: a Solana scan pages at most 30,000
    # accounts, and an EVM explorer with no count leaves only the rows it
    # listed -- printed bare, /price and /scan gave two "exact" counts.
    about.append(f"{s['uniqueOwners']:,}{'+' if s.get('ownersCapped') else ''}"
                 " holders")

    tails = []
    if m.get("liquidityUsd"):
        tails.append(f"Liq {money(m['liquidityUsd'])}")
    if m.get("volume24h"):
        tails.append(f"Vol 24h {money(m['volume24h'])}")
    tok = [cardkit.row("MC", money(m["marketCap"]) if m.get("marketCap") else None,
                       *tails, missing="no market"),
           f"Pooled or burned <b>{s['pooledPct']:.1f}%</b>"]
    # The two authorities are the first thing to check on any token -- on a
    # chain that has them. _authorities answers a different question on an
    # ERC-20, because "both revoked" over a token with no authorities at all
    # is a reassurance nobody earned.
    auth = _authorities(t)
    if auth:
        tok += auth.split("\n")

    # Of FLOAT: `notablePct` sums the holders' share of the circulating
    # supply (pools and burns out), and it sat one line under "Pooled or
    # burned X%", which really is of total supply.
    hold = [f"Notable <b>{s['notable']}</b> of {s['scanned']}"
            f" · hold <b>{s['notablePct']}%</b> of float"]
    rows, more = _entry_rows(data.get("entry"))
    hold += rows
    notes += more
    # A green light only where somebody actually looked.
    #
    # "No wallets matched the insider or bundle flags" is a finding, and on a
    # chain where neither test can run it is a finding nobody made. Both are
    # slot-based on Solana and there is no equivalent on an EVM chain, so the
    # card says they were not checked rather than reporting a clean result.
    absent = data.get("absent") or {}
    if s["flaggedPct"] > 0:
        tone = ("high" if s["flaggedPct"] >= 20 else "watch it"
                if s["flaggedPct"] >= 7 else "low")
        hold.append(f"Insider or bundled wallets hold <b>{s['flaggedPct']}%</b>"
                    f" · {tone}")
    elif "insider" in absent or "bundle" in absent:
        hold.append("Insider and bundle checks <b>did not run</b>")
        notes.append("Insider and bundle checks are measured in Solana slots, "
                     "which this chain does not have. Not a clean result: an "
                     "unasked question.")
    else:
        hold.append("Insider or bundle flags <b>none</b>")
    hold.append(scan_top_traders_line(data.get("topTraders")))

    # Bundle-like groups and funding clusters, compactly, with the status on
    # the section itself. The deep dive is a button (and /bundle, /cluster).
    from audit import coordination as _coord
    scope, crows, more = coordination_rows(_coord.summarize(
        data.get("holders") or [], _coord_chain(data), deployer=t.get("deployer")))
    notes += more

    # And how much of the holder detail was readable, when some of it was not.
    unknown = s.get("entryUnknown") or 0
    if unknown:
        notes.append(f"{unknown} of {s['scanned']} wallets kept more transfer "
                     "history than could be read back, so no entry point, and "
                     "no dormancy, is claimed for those.")
    if data.get("gmgnStatus"):
        notes.append(f"Trader records unavailable: {esc(data['gmgnStatus'])}.")

    # What changed since this room last scanned this token. Reads the diff the
    # scan path attached and renders nothing at all without one, so a scan with
    # no durable store behind it is the card it has always been.
    return cardkit.card(
        cardkit.head("scan", chain=chain, mint=t.get("mint"),
                     symbol=t.get("symbol") or "unknown"),
        top=[cardkit.sub(*about)],
        panel_html=cardkit.panel(*tok),
        sections=[_kit_section("Top holders", hold,
                               scope=f"{s['scanned']} scanned"),
                  _kit_section("Coordination", crows, scope=scope),
                  *scan_changes(data.get("diff"))],
        fold_html=cardkit.fold("Notes", *notes),
        foot=[cardkit.ca(t.get("mint")), cardkit.meta(chain=chain)],
        budget=cardkit.PANEL, name="summary")


def scan_top_traders_line(tt: dict | None) -> str:
    """---- scantraders ---- The /scan card's ONE row about its token's
    top-30 historical traders (.399): read in the background after the card
    is sent, never another message. Empty -- no row at all -- when the scan
    will not ask for a walk (an EVM chain, or switched off): a promise of a
    read nobody makes is a claim the data does not support."""
    if not tt:
        return ""
    # "in the background", not "now": the walk may wait its turn behind
    # another one (one at a time), and the card cannot know how long.
    when = ("were read in the last half hour" if tt.get("recent")
            else "are being read in the background")
    # The pool the walk will use: 30, or 100 when the scan's own reading
    # verified a current market cap over $50M (`top_traders.pool_for`). The
    # card names the number the walk uses -- byte-identical to before at 30.
    try:
        size = int(((tt.get("pool") or {}).get("size")) or 30)
    except (TypeError, ValueError, AttributeError):
        size = 30
    scope = tt.get("scope") if isinstance(tt.get("scope"), dict) else None
    if tt.get("recent") and scope and scope.get("complete") is False:
        # THE RECENT WALK READ PART OF THE HISTORY (the 2026-10-15 Cali
        # report): its ranking is the most profitable in what was read,
        # never the token's "top 30" -- said with the service's own count
        # (`top_traders.scope_of`). A complete walk keeps the line above.
        try:
            read, seen = int(scope.get("read") or 0), int(scope.get("seen") or 0)
        except (TypeError, ValueError):
            read = seen = 0
        of = f"at least {seen:,}" if scope.get("seen_floor") else f"{seen:,}"
        return (f"Its <b>most profitable traders</b> in {read:,} of {of} "
                f"transactions were read in the last half hour (a partial "
                f"read) · good wallets are reported in the home group")
    return (f"Its <b>top {size} traders</b> {when} · good wallets are "
            f"reported in the home group")


# ---------------- coordination (bundle-like, clusters) ----------------

def _coord_chain(data: dict) -> str:
    absent = data.get("absent") or {}
    if "bundle" in absent:
        return "evm"
    t = data.get("token") or {}
    return chains.chain_for(t.get("mint"), data.get("chain"), t.get("chain"))


def coordination_rows(c: dict | None) -> tuple[str | None, list[str], list[str]]:
    """The scan card's COORDINATION section: (scope, rows, notes).

    Counts first, then the largest cluster with its share of the float and
    the largest group, and the status on the section itself: this is a
    heuristic under test, and a count of "bundle-like" groups read without
    that word is a verdict nobody made.
    """
    if not c:
        return None, [], []
    if not c.get("measured"):
        return "not measured", [f"<i>{esc(c.get('why') or 'unavailable')}</i>"], []
    # "of float": `coordination` sums the holders' `pct`, which is their
    # share of the circulating supply, not of the total.
    rows = [f"Bundles <b>0</b> verified · <b>{c['bundle_like']}</b> bundle-like"
            f" · <b>{c['coordinated']}</b> coordinated",
            f"Funding clusters <b>{c['clusters']}</b>"
            + (f" · holding <b>{c['cluster_pct']:.2f}%</b> of float combined"
               if c.get("cluster_pct") and c["clusters"] > 1 else "")]
    k = (c.get("cluster_rows") or [None])[0]
    if k:
        bits = [f"<b>{len(k['wallets'])}</b> wallets"]
        if k.get("pct"):
            bits.append(f"<b>{k['pct']:.2f}%</b>")
        if k.get("funded_sol"):
            bits.append(f"funded <b>{k['funded_sol']:,.2f} SOL</b>")
        rows.append("Largest cluster: " + " · ".join(bits)
                    + (" — <i>funded by the deployer</i>" if k.get("funder_is_deployer") else ""))
    g = c.get("largest")
    if g:
        bits = [f"{len(g['wallets'])} wallets"]
        if g.get("capital_usd"):
            bits.append(f"{money(g['capital_usd'])} in"
                        + ("" if g["capital_known"] == len(g["wallets"])
                           else f" (cost known for {g['capital_known']})"))
        bits.append("same slot" if g["same_slot"]
                    else f"{len(g['slots'])} slots")
        rows.append(f"Largest group: {' · '.join(bits)} — <i>{esc(g['kind'].lower())}</i>")
    elif not c["clusters"]:
        rows.append(f"<i>No same-slot groups or shared funders among "
                    f"{c['scanned']} scanned holders.</i>")
    notes = [f"Verified bundles are 0: {esc(c['verified_why'])}."]
    if c.get("services_excluded"):
        notes.append(f"{c['services_excluded']} known exchange/service funder"
                     f"{'' if c['services_excluded'] == 1 else 's'} left out of "
                     "clusters.")
    return str(c.get("status") or "").lower() or None, rows, notes


def coordination_block(c: dict | None) -> list[str]:
    """The COORDINATION section and its notes, as card parts."""
    scope, rows, notes = coordination_rows(c)
    return [p for p in (section("⚡", "COORDINATION", rows, scope=scope),
                        folded(notes)) if p]


# Section 38: a wallet's ONE nickname (`data/nicknames`), installed here by
# commands.py at import as `data.nicknames.get`, for the reason
# `audit.command.stored_record` is: `audit/` imports nothing from `data/`.
# The store's map is held in process, so a card on the alert path costs no
# query. Left None (tests, a store that will not open), every card prints
# exactly what it printed before names existed -- an absent name is never
# "Unnamed" and never a guess.
NICKNAME = None


def nickname(address) -> str | None:
    """The wallet's nickname, or None. Never raises into a card."""
    fn = NICKNAME
    if fn is None or not address:
        return None
    try:
        n = fn(str(address))
    except Exception:                                        # noqa: BLE001
        return None
    n = " ".join(str(n or "").split())
    return n or None


def _who(a) -> str:
    """A wallet in running text: 'Name (7xKXtg…sAsU)' when it has a
    nickname -- the short address stays, because the address is the
    identity and a name is only a label -- else the short address."""
    short_ = esc(_short_addr(a))
    name = nickname(a)
    return f"<b>{esc(name)}</b> ({short_})" if name else short_


def _name_line(a) -> str | None:
    """'🏷 Name' on a line of its own above a full address, or None."""
    name = nickname(a)
    return f"🏷 <b>{esc(name)}</b>" if name else None


def _addr_link(chain: str, a: str) -> str:
    """A short address that opens the wallet's page: the full 44 characters
    wrapped onto two lines on a phone and a card of them was mostly address.

    Named, it leads with the nickname and keeps the short address as the
    link (section 38); unnamed, it is exactly the link it always was."""
    link = f'<a href="{_link(chain, "address", a)}">{esc(_short_addr(a))}</a>'
    name = nickname(a)
    return f"<b>{esc(name)}</b> ({link})" if name else link


def coordination_card(c: dict, token: dict, which: str, i: int) -> str:
    """One bundle-like group (`which`="B") or one cluster ("K"), deep dive
    (CARD SYSTEM v3: line 1 the kind and which one of how many; the size in
    the first box; the funder, the evidence and the wallets in titled
    boxes; every full address folded at the foot, tap to copy).

    A cluster shows its share of the float (the circulating supply, pools
    and burns out: the holders' `pct` it sums) and its COMMON FUNDING SOURCE --
    who funded the wallets, how much SOL, when, and whether that address is
    the deployer or a holder itself (asked with a screenshot: "format it
    properly, add cluster percentage and common funding source"). Addresses
    in the boxes are short links. Never "verified": no bundle-proof source is
    read, and the meta says it is a heuristic.
    """
    token = token or {}
    mint = token.get("mint") or token.get("address")
    chain = chains.chain_for(mint, token.get("chain"))
    slot = _token_slot(chain, mint, token.get("symbol"))
    tag = "BUNDLE-LIKE" if which == "B" else "CLUSTER"
    rows = c.get("groups" if which == "B" else "cluster_rows") or []
    status = str(c.get("status") or "").lower()
    foot = [cardkit.ca(mint),
            cardkit.meta(chain=chain, bits=("a heuristic under test, not proof",))]

    def done(figure, top, panel=None, sections=(), fold_html=None):
        return cardkit.card(
            cardkit.head("bundle", figure, slot_html=slot, tag=tag),
            top=top, panel_html=panel, sections=sections, fold_html=fold_html,
            foot=foot, budget=cardkit.PANEL, name="coordination_card")

    if not c.get("measured"):
        return done(None, [cardkit.sub("Not measured", c.get("why") or "unavailable")])
    if not rows:
        return done(None, [cardkit.sub(status, "none found")],
                    cardkit.panel(
                        "No same-slot groups among the scanned holders."
                        if which == "B" else
                        "No two scanned holders share a funder (known "
                        "exchanges and services are left out)."),
                    fold_html=cardkit.fold("Notes", esc(c.get("disclaimer") or "")))
    i = max(0, min(int(i), len(rows) - 1))
    r = rows[i]
    notes = []

    def members_block(members):
        out = []
        for n, mm in enumerate(members[:8], 1):
            bits = [_addr_link(chain, mm["wallet"])]
            if mm.get("pct") is not None:
                bits.append(f"<b>{mm['pct']:.2f}%</b>")
            if mm.get("usd"):
                bits.append(money(mm["usd"]))
            if mm.get("sol"):
                bits.append(f"{mm['sol']:,.2f} SOL in")
            out.append(f"{n}. " + " · ".join(bits))
        if len(members) > 8:
            out.append(f"<i>and {len(members) - 8} more</i>")
        return out

    sections = []
    if which == "B":
        kind = cardkit.sub(str(r.get("kind") or "").capitalize(), status)
        when = (f" · {_ago_short(int(time.time()) - r['entry_ts'])} ago"
                if r.get("entry_ts") else "")
        size = [f"Wallets <b>{len(r['wallets'])}</b>"
                + (f" · hold <b>{r['pct']:.2f}%</b> of float" if r.get("pct") else ""),
                "Slot " + (f"<code>{r['slots'][0]}</code> · same slot" if r["same_slot"]
                           else f"<code>{r['slots'][0]}</code>–<code>{r['slots'][-1]}</code>")
                + when]
        if r.get("capital_usd") is None:
            cap = "Entry capital <i>unknown</i>"
        else:
            cap = (f"Entry capital <b>{money(r['capital_usd'])}</b>"
                   + ("" if r["capital_known"] == len(r["wallets"])
                      else f" · cost known for {r['capital_known']} of "
                           f"{len(r['wallets'])}"))
        size.append(cap + (f" · holding <b>{money(r['holding_usd'])}</b>"
                           if r.get("holding_usd") is not None else ""))
        if r.get("shared_funders"):
            sections.append(_kit_section("Shared funder", [
                _addr_link(chain, f) for f in r["shared_funders"][:3]]))
        members = r.get("members") or [{"wallet": w} for w in r["wallets"]]
    else:
        k = r
        kind = cardkit.sub(str(k.get("type") or "").lower(),
                           str(k.get("state") or "").lower(), status)
        size = [f"Wallets <b>{len(k['wallets'])}</b>"
                + (f" · hold <b>{k['pct']:.2f}%</b> of float" if k.get("pct") is not None
                   else " · " + miss("share not read"))]
        money_bits = []
        if k.get("holding_usd"):
            money_bits.append(f"Worth now <b>{money(k['holding_usd'])}</b>")
        if k.get("capital_usd") is not None:
            money_bits.append(f"entry capital <b>{money(k['capital_usd'])}</b>"
                              + ("" if k["capital_known"] == len(k["wallets"])
                                 else f" · cost known for {k['capital_known']}"))
        if money_bits:
            size.append(" · ".join(money_bits))
        src = [_addr_link(chain, k["funder"])]
        if k.get("funded_sol"):
            line = f"Sent <b>{k['funded_sol']:,.2f} SOL</b> to these wallets"
            if k["funded_known"] < len(k["wallets"]):
                line += f" · {k['funded_known']} of {len(k['wallets'])} read"
            src.append(line)
        else:
            src.append(miss("amounts not read on this scan"))
        if k.get("funded_first_ts"):
            first = _ago_short(int(time.time()) - k["funded_first_ts"])
            last = _ago_short(int(time.time()) - (k.get("funded_last_ts") or k["funded_first_ts"]))
            src.append(f"Funded <b>{first}</b> ago" + (f" → <b>{last}</b> ago" if last != first else ""))
        if k.get("funder_is_deployer"):
            src.append("<b>The token's deployer</b>")
        fh = k.get("funder_holder")
        if fh:
            src.append("Holds this token itself"
                       + (f": #{fh['rank']}" if fh.get("rank") else "")
                       + (f" · <b>{fh['pct']:.2f}%</b>" if fh.get("pct") is not None else ""))
        sections.append(_kit_section("Common funding source", src))
        members = k.get("members") or [{"wallet": w} for w in k["wallets"]]
        if k.get("why_not_stronger"):
            notes.append(f"<i>Why not stronger: {esc(k['why_not_stronger'])}.</i>")

    sections.append(_kit_section("Evidence", [esc(e) for e in r.get("evidence") or []]))
    sections.append(_kit_section("Wallets", members_block(members)))
    addrs = [f"<code>{esc(mm['wallet'])}</code>" for mm in members[:12]]
    if which == "K":
        addrs = [f"Funder <code>{esc(r['funder'])}</code>"] + addrs
    if c.get("disclaimer"):
        notes.append(f"<i>{esc(c['disclaimer'])}</i>")
    return done(f"{i + 1}/{len(rows)}", [kind], cardkit.panel(*size), sections,
                cardkit.fold("Addresses · tap to copy", *addrs, *notes))


# ---------------- one wallet ----------------

TG_TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a",
           "code", "pre", "blockquote", "tg-spoiler", "span", "tg-emoji"}
_TG_TOKEN = _re.compile(
    r"<(/?)([a-zA-Z][\w-]*)([^<>]*)>"
    r"|&(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);"
    r"|[<>&]")


def repair_html(text: str) -> str:
    """The card, made into HTML Telegram will accept -- formatting kept.

    Reported: a /walletcheck arrived with no bold, no code and no sections.
    Telegram had refused the HTML and the fallback resent the card as plain
    text, dropping every tag. Now a refusal is repaired first: a stray `<`,
    `>` or `&` is escaped, a tag Telegram does not know is shown as text,
    a close with no open is dropped, and every open tag is closed in order.
    Plain text is the last resort, not the first.
    """
    out, stack, pos = [], [], 0
    for m in _TG_TOKEN.finditer(text or ""):
        out.append(text[pos:m.start()])
        pos = m.end()
        tok = m.group(0)
        if m.group(2):
            close, name = m.group(1), m.group(2).lower()
            if name not in TG_TAGS:
                out.append(tok.replace("&", "&amp;").replace("<", "&lt;")
                           .replace(">", "&gt;"))
            elif not close:
                stack.append(name)
                out.append(tok)
            elif name in stack:
                while stack:
                    t = stack.pop()
                    out.append(f"</{t}>")
                    if t == name:
                        break
            # a close with nothing open is dropped
        elif len(tok) > 1:
            out.append(tok)                      # a valid entity
        else:
            out.append({"<": "&lt;", ">": "&gt;", "&": "&amp;"}[tok])
    out.append((text or "")[pos:])
    while stack:
        out.append(f"</{stack.pop()}>")
    return "".join(out)


def sec(icon: str, title: str, scope: str | None = None) -> str:
    """A section header every card shares: icon, BOLD CAPS, italic scope.

    Reported with a screenshot of a /scan holder card: "I have to read each
    and everything, it's not visible as distinguished". Labels were bold and
    values italic, so the eye landed on the words and had to hunt for the
    numbers. Sections now open with an icon and a caps title, and every fact
    is one `kv` row.
    """
    return f"{icon} <b>{esc(title)}</b>" + (f" <i>· {esc(scope)}</i>" if scope else "")


def kv(label: str, value: str, tail: str = "") -> str:
    """One fact per row: `label — VALUE`, context after in italic.

    THE SEPARATOR IS THE POINT. Reported with a screenshot, third time on
    this card: "layout and formatting is also the problem apart from the
    numbers". Rows rendered as `Label <b>value</b>` -- one space, nothing
    else -- so "Trades" and "Bought 2 times, never sold" arrived as one
    run-on line, and on a phone the longer ones wrap into a paragraph with
    no way to find where the label ends and the number starts.

    An em dash rather than a colon: several of these rows are sentences
    ("Woke 9 minutes before the buy") and a colon makes those read as
    broken. A dash separates without claiming the two halves are a pair.

    `value` and `tail` are already-escaped HTML.
    """
    return f"{esc(label)} — <b>{value}</b>" + (f" <i>{tail}</i>" if tail else "")


def miss(why: str) -> str:
    """A value that is not known, said as its reason -- short and italic,
    so it never reads as a number."""
    return f"<i>{esc(why)}</i>"


def wallet(h: dict, index: int, total: int, *, details: bool = True) -> str:
    """Overview or detailed breakdown of one holder of the scanned token."""
    chain = chains.chain_for(h.get("mint") or h.get("owner"), h.get("chain"))
    owner = h.get("owner")
    labels = h.get("labels") or []
    tiers = _badges(labels)
    _w = _worth.reading(h)
    phrase = cardkit.subject(badges=tiers,
                             money_shown=_w["kind"] in ("exact", "floor"))
    # Every one of these was a hard subscript, and any of them missing
    # threw out of the button press that drew the card -- which is a
    # Next button that does nothing rather than a card with a gap in it.
    rank = h.get("rank")
    top = [cardkit.who(chain=chain, wallet=owner, name=nickname(owner),
                       phrase=None if (phrase == "Wallet" and nickname(owner))
                       else phrase) if owner
           else "Wallet · <i>address not recorded</i>"]
    if "scam" in labels:
        top.append(cardkit.why("caution", "Flagged as a scam wallet"))

    sym = h.get("symbol")
    explorer = _explorer_line({"chain": chain, "address": owner or ""},
                              gmgn_on_solana=True)
    footer = [cardkit.wallet_line(owner),
              _kit_meta(explorer, f"wallet {index + 1} of {total}")]

    # ---- ON THIS TOKEN ------------------------------------------------------
    T: list[str] = []
    fl = (f"<b>{h['pct']:.2f}%</b> of float"
          if isinstance(h.get("pct"), (int, float)) else None)
    if h.get("positionUsd") is None:
        # A bare dash reads as a bug. It means the token has no market price to
        # multiply the balance by, which is a fact about the token -- and the
        # share of the float is still known.
        T.append(cardkit.row("Holds", None, fl,
                             missing="no market price for this token"))
    else:
        T.append(cardkit.row("Holds", money(h["positionUsd"]),
                             _pct_of_wallet(h) or None, fl))
    buys, sells = h.get("buys"), h.get("sells")
    if not details:
        # Lead with the observed action. A transfer is an entry method, so
        # it can sit alongside subsequent buys and sells on the same token.
        signals: list[str] = []
        nonbuy_entry = h.get("entryHow") in ("airdrop", "transfer")
        if nonbuy_entry:
            entry = ("Initially airdropped" if h["entryHow"] == "airdrop"
                     else "Initially received by transfer")
            signals.append(f"<b>{entry}</b>")
        trades = [f"{count} {action}{'' if count == 1 else 's'}"
                  for count, action in ((buys, "buy"), (sells, "sell"))
                  if count is not None]
        if trades:
            trade_line = " · ".join(trades)
            if h.get("historyPartial"):
                trade_line += " · partial history"
            signals.append(f"<b>{trade_line}</b>")
        snapshot = T[:]
        if h.get("entryMcap") and not nonbuy_entry:
            snapshot.append(cardkit.row("Entry market cap", money(h["entryMcap"])))
        pnl = h.get("pnl") or {}
        if pnl.get("hasSold") and pnl.get("netUsd") is not None:
            snapshot.append(cardkit.row("Net PnL", signed(pnl["netUsd"])))
        elif pnl.get("floatingUsd") is not None:
            snapshot.append(cardkit.row("Floating PnL", signed(pnl["floatingUsd"])))
        if any(label in TIMING for label in labels) and h.get("dormantGapSec"):
            snapshot.append(cardkit.row("Idle before buying", _idle_for(h["dormantGapSec"])))
        holder = f"Holder #{rank}" if rank is not None else "Holder"
        title = f"{cardkit.tick(sym)} · {holder}" if sym else holder
        return cardkit.card(
            f"<b>{title}</b>",
            top=[*signals, *top],
            foot=snapshot,
            budget=cardkit.PANEL, name="wallet_overview")
    # First entry, and what everything after it averaged out to. A wallet
    # that bought 34 times has one first entry, which says little about what
    # the position cost; the average (every buy at its own price) says that.
    avg = (h.get("pnl") or {}).get("avgMcap")
    if h.get("entryMcap"):
        first = (h.get("buys") or 1) > 1
        since = h.get("pnlPct")
        # The move only when there is one: moved(None) printed a dash in the
        # middle of the sentence.
        T.append(cardkit.row("First entry" if first else "Entry",
                             money(h["entryMcap"]),
                             f"<b>{moved(since)}</b> since" if since is not None
                             else None, qualifier="MC"))
    elif h.get("entryHow") in ("airdrop", "transfer"):
        # Not a buy, so there is no entry price to miss (.189): an airdropped
        # freshie is a different thing from one that paid, and says so.
        src = f", from {esc(_short_addr(h['entryFrom']))}" if h.get("entryFrom") else ""
        T.append(cardkit.row("Entry", "airdropped" if h["entryHow"] == "airdrop"
                             else "received by transfer", f"not bought{src}"))
    else:
        T.append(cardkit.row("Entry", missing=h.get("entryPriceMiss") or "not priced"))
    if avg and (h.get("buys") or 1) > 1:
        since = (h.get("pnl") or {}).get("floatingPct")
        T.append(cardkit.row("Avg entry", money(avg), f"over {h['buys']} buys",
                             f"<b>{moved(since)}</b> on what it still holds"
                             if since is not None else None, qualifier="MC"))
    if buys is not None or sells is not None:
        bought = ("buys unknown" if buys is None else "bought once" if buys == 1
                  else f"bought {buys} times")
        sold = ("sells unknown" if sells is None else "no sells recorded" if sells == 0
                else "sold once" if sells == 1 else f"sold {sells} times")
        T.append(cardkit.row("Trades", f"{bought}, {sold}",
                             "partial history" if h.get("historyPartial") else None))
    if any(l in TIMING for l in labels):
        if h.get("dormantGapSec"):
            T.append(cardkit.row(
                "Idle", _idle_for(h["dormantGapSec"]),
                f"last active {_when(h['lastActiveBeforeTs'])}"
                if h.get("lastActiveBeforeTs") else None,
                qualifier="before buying"))
            if (h.get("wokeSec") or 0) >= 60:
                # The gap is measured to before the wallet woke; say what it
                # did once awake, or "idle 15 days" sits beside activity twenty
                # minutes before the buy and reads as a contradiction.
                T.append(cardkit.row("Woke", _idle_for(h["wokeSec"]),
                                     qualifier="before the buy"))
        elif h.get("firstEverAction"):
            T.append(cardkit.row("Idle", missing="this token was the first "
                                 "thing the wallet ever did"))
    # Floating profit on this token, at the price this scan ran at -- each
    # row on ONE base. This printed "paid $1.0k · banked $12.0k" beside the
    # floating figure: the cost of the bag still held next to the gross
    # proceeds of every sale, two bases no reader could add up (the .415
    # follow-up's error). `realisedUsd` is proceeds, not profit, so it is
    # never "banked"; the whole round trip is the Net row, whose three
    # figures agree (net = proceeds + holding - cost).
    p = h.get("pnl")
    if p:
        T += _pnl_rows(p)

    # ---- EVERY TOKEN, LAST 30 DAYS ------------------------------------------
    g = h.get("gmgn")
    Q: list[str] = []
    if not g and chain != "solana":
        # GMGN covers Solana alone; an EVM holder was never looked up, and
        # "no record" about it is a finding nobody made.
        Q.append(cardkit.row("Record", missing=f"not read on {chains.get(chain).name}"))
    elif not g and h.get("gmgnStatus"):
        # The scan's lookup failed or never ran (no key, unreachable): a
        # failed read is not an empty record.
        Q.append(cardkit.row("Record", missing=f"not read: {h['gmgnStatus']}"))
    elif g:
        Q.append(_winrate(g))
        if g.get("netUsd") is not None:
            pct = f" ({moved(g['netUsd'] / g['costUsd'] * 100)})" if g.get("costUsd") else ""
            # A side reported as exactly 0 is a side with nothing in it
            # (never sold, nothing open): no "+$0" is printed for it.
            parts = [f"{word} {cardkit.usd_signed(g.get(key))}"
                     for word, key in (("realised", "realisedUsd"),
                                       ("unrealised", "unrealisedUsd"))
                     if cardkit.usd_signed(g.get(key))]
            Q.append(cardkit.row("Net", f"{signed(g['netUsd'])}{pct}", *parts))
        elif g.get("realisedUsd") is not None or g.get("unrealisedUsd") is not None:
            # One side read, the other not: the unread side is said as
            # unread, never as +$0.
            Q.append(cardkit.row(
                "Realised", signed(g["realisedUsd"]) if g.get("realisedUsd") is not None
                else None,
                f"unrealised {signed(g['unrealisedUsd'])}"
                if g.get("unrealisedUsd") is not None else "unrealised not read",
                missing="not read"))
        if g.get("statsKnown") and g.get("avgHoldSec"):
            Q.append(cardkit.row("Avg hold", _hold(g["avgHoldSec"])))
        if _shown_tags(g):
            Q.append(f"Tagged <i>{esc(', '.join(_shown_tags(g)))}</i>")
        if g.get("twitter"):
            Q.append(f'<a href="https://x.com/{esc(g["twitter"])}">@{esc(g["twitter"])}</a>'
                     f' · {g.get("followers") or 0:,} followers')
    else:
        Q.append(miss("No cross-token record for this wallet."))

    # ---- WALLET -------------------------------------------------------------
    # Priced from the wallet's own holdings, so this still reads when the
    # scanned token has no pool and every token-relative number is missing.
    W: list[str] = []
    if _w["kind"] == "exact":
        _n = h.get("positionCount") or 0
        W.append(cardkit.row("Worth", money(h.get("usdTotal") or 0),
                             f"{_n} priced position{'' if _n == 1 else 's'}"))
        if (h.get("stableUsd") or 0) > 0 and (h.get("usdTotal") or 0) > 0:
            pct = round(h["stableUsd"] / h["usdTotal"] * 100)
            W.append(cardkit.row("In stables", money(h["stableUsd"]),
                                 f"{pct}% of it" if pct else None))
    else:
        # Five readings, as on an alert card: sold out is not unreadable.
        W.append(worth_line(_w))
    held, hidden = _holdings(h.get("positions"), h.get("usdTotal"),
                             h.get("positionCount"))
    if held:
        W.append("Holds " + " · ".join(
            f"{esc(p['symbol'].strip() or '?')} <b>{money(p['usd'])}</b>" for p in held)
            + (f" · <i>and {hidden} smaller</i>" if hidden > 0 else ""))

    # ---- VERDICT --------------------------------------------------------------
    V: list[str] = []
    if h.get("rating"):
        V = verdict(h["rating"])
        for n in h["rating"]["notes"][:3]:
            note = n["text"].replace("has never sold", "had no sells with a known cost basis")
            V.append(f"{'+' if n['points'] >= 0 else '-'} {esc(note)}")

    return cardkit.card(
        cardkit.head("wallet", f"#{rank}" if rank is not None else None,
                     tag="HOLDER",
                     slot_html=cardkit.tick(sym) if sym else None),
        top=top,
        panel_html=None,
        sections=[_kit_section(f"On {cardkit.visible(cardkit.tick(sym))}"
                               if sym else "On this token", T),
                  _kit_section("Last 30 days", Q, scope="every token"),
                  _kit_section("Wallet", W),
                  _kit_section("Verdict", V)],
        foot=footer,
        budget=cardkit.PANEL, name="wallet")


# ---------------- progress ----------------

# Roughly what share of a scan each stage costs, measured rather than guessed:
# enrichment and the trade histories are one call per wallet, the trader records
# are one throttled call per shown wallet, and the rest are a handful of calls
# between them. The weights only have to be about right — they exist so the bar
# moves at a believable rate instead of sitting at one number for a minute.
STAGES = [
    ("Reading the mint account", 2),
    ("Finding the deploy", 5),
    ("Paging every token account", 8),
    ("Resolving the mint date", 2),
    ("Enriching", 32),
    ("Tracing funding graph", 1),
    ("Classifying", 1),
    ("Reading trades", 26),
    ("Looking up trader records", 20),
    ("Pricing entries", 3),
]

_TOTAL_WEIGHT = sum(w for _, w in STAGES)


def _band(stage: str) -> tuple[float, float]:
    """Where this stage sits in the whole scan, as (start, width) percentages.

    Matched on prefix because most stage names carry a count that changes as the
    scan runs — "Enriching 50 wallets" and "Reading trades for 18 notable
    wallets of 50 scanned" both have to land on their own band.
    """
    at = 0.0
    for name, weight in STAGES:
        width = weight / _TOTAL_WEIGHT * 100
        if stage.startswith(name):
            return at, width
        at += width
    # An unknown stage is at the beginning, not the end. Falling through this
    # loop used to return the accumulated total, so "Starting" — which matches
    # nothing — rendered as a full bar at 100% before any work had happened.
    return 0.0, 0.0


def _bar(pct: float, width: int = 18) -> str:
    filled = max(0, min(width, round(pct / 100 * width)))
    return "█" * filled + "░" * (width - filled)


def progress(mint: str, stage: str, done: int = 0, total: int = 0,
             elapsed: int = 0) -> str:
    start, width = _band(stage)
    # Within a stage, sub-progress moves the bar across that stage's own slice,
    # so a wallet finishing nudges the overall number rather than only the
    # sub-count.
    overall = start + (width * (done / total) if total else 0.0)

    L = [f"<code>{esc(mint)}</code>", ""]
    L.append(f"<code>{_bar(overall)}</code> <b>{overall:.0f}%</b>")
    L.append("")
    L.append(f"⏳ {esc(stage)}")
    if total:
        L.append(f"<i>{done} of {total}</i>")

    # Elapsed time, so a stage that takes a minute reads as working rather than
    # stuck. The trader-record lookup alone is two seconds a wallet by design.
    if elapsed >= 5:
        L.append(f"<i>{elapsed // 60}m {elapsed % 60:02d}s elapsed</i>"
                 if elapsed >= 60 else f"<i>{elapsed}s elapsed</i>")
    return "\n".join(L)


# ---------------- the full list ----------------

CHUNK = 3400


def _condensed(h: dict) -> str:
    L = []
    tiers = _badges(h.get("labels") or [])
    _r = h.get("rank")
    L.append((f"<b>#{_r}</b>  " if _r is not None else "")
             + esc(" · ".join(tiers)))
    if named := _name_line(h.get("owner")):
        L.append(named)
    L.append(f"<code>{esc(h.get('owner') or '?')}</code>")

    # Said, not dashed: a bare "—" read as "holds nothing" when it meant
    # the position was never priced.
    held = "not priced" if h.get("positionUsd") is None else money(h["positionUsd"])
    share = _pct_of_wallet(h)
    _pct = f" · {h['pct']:.2f}% of float" if isinstance(h.get("pct"), (int, float)) else ""
    L.append(f"holds {held}" + (f" ({share.replace(' of wallet', '')})" if share else "")
             + _pct)
    # The deep dive's three entries, in its words. This printed "entry
    # unknown · — since" for every holder without an entry cap: an airdrop
    # and a transfer are not unknown buys, and moved(None) is the dash the
    # deep dive's own comment records as a bug.
    if h.get("entryMcap"):
        L.append(f"in at {money(h['entryMcap'])} mc"
                 + (f" · {moved(h['pnlPct'])} since"
                    if h.get("pnlPct") is not None else ""))
    elif h.get("entryHow") in ("airdrop", "transfer"):
        src = f", from {esc(_short_addr(h['entryFrom']))}" if h.get("entryFrom") else ""
        L.append(("airdropped, not bought" if h["entryHow"] == "airdrop"
                  else "received by transfer, not bought") + src)
    else:
        L.append("entry " + esc(h.get("entryPriceMiss") or "not priced"))

    if h.get("buys") is not None:
        L.append(f"{h['buys']} buy{'' if h['buys'] == 1 else 's'}, "
                 + ("never sold" if h.get("sells") == 0 else f"{h.get('sells')} sells"))
    if any(l in TIMING for l in (h.get("labels") or [])) and (h.get("dormantGapSec") or 0) >= 86400:
        L.append(f"idle {_idle_for(h['dormantGapSec'])} first")
    if h.get("usdKnown"):
        L.append(f"wallet worth {money(h.get('usdTotal') or 0)} over "
                 f"{h.get('positionCount') or 0} positions")
    if h.get("pnl"):
        # The deep dive's two bases: the bag held against what it cost, then
        # (once it has sold) the whole round trip.
        p = h["pnl"]
        m = "" if p.get("floatingPct") is None else f" ({moved(p['floatingPct'])})"
        L.append(f"floating {signed(p['floatingUsd'])}{m}"
                 f" on {money(p['openCostUsd'])} still held")
        if p.get("hasSold") and p.get("netUsd") is not None:
            n = "" if p.get("netPct") is None else f" ({moved(p['netPct'])})"
            L.append(f"net {signed(p['netUsd'])}{n} · paid "
                     f"{money(p['costUsd'])}, took out {money(p['realisedUsd'])}")

    g = h.get("gmgn")
    if g:
        wr = ("win rate n/a" if g.get("winRate") is None
              else f"{round(g['winRate'])}% wr over {g['tokens']} tokens")
        net = "" if g.get("netUsd") is None else f" · net {signed(g['netUsd'])}"
        L.append(f"<i>30d: {wr}{net}</i>")
    if (wl := _window_line(h.get("windows"))):
        L.append(wl)
    if h.get("rating"):
        L += verdict(h["rating"])
    return "\n".join(x for x in L if x)


def _window_line(windows: dict | None) -> str | None:
    """RayTrack's own position win rate over 30D / 60D / 90D (the Good
    list's records) for the notable list. None when it was not read --
    nothing is said rather than a zero; a window the ledger cannot answer
    is a dash."""
    if not windows:
        return None

    def pct(k):
        # The full window when measured, else what the read span showed,
        # labelled with its days -- never the full window's name alone.
        r = windows.get(k) or {}
        if r.get("state") == "measured" and r.get("win_rate") is not None:
            return f"<b>{round(r['win_rate'])}%</b>"
        p = r.get("partial") or {}
        if p.get("win_rate") is not None and p.get("days"):
            return f"<b>{round(p['win_rate'])}%</b> ({p['days']}d read)"
        return None
    vals = {k: pct(k) for k in ("30d", "60d", "90d")}
    if all(v is None for v in vals.values()):
        return "<i>win rate: no closed position measured yet</i>"
    return "win rate " + " · ".join(
        f"{k} {v}" if v is not None else f"{k} —" for k, v in vals.items())


def full_list(data: dict) -> list[str]:
    """Every notable wallet, condensed, split across as many messages as it takes."""
    shown = [h for h in data["holders"] if h["notable"]]
    if not shown:
        return ["No holder cleared the reporting floor."]

    out, buf = [], f"<b>{len(shown)} notable wallets</b> · {esc(data['token'].get('symbol') or 'token')}\n"
    for h in shown:
        block = _condensed(h)
        if len(buf) + len(block) + 2 > CHUNK:
            out.append(buf.rstrip())
            buf = ""
        buf += f"\n{block}\n"
    if buf.strip():
        out.append(buf.rstrip())
    return out
# ---------------- /walletcheck ----------------
#
# Four pages behind one message. The single card had grown to forty lines
# answering four unrelated questions — what this wallet is, whether to trust it,
# how it has done across every token, and what it traded recently — and any one
# of them cost a scroll past the other three.
#
# Every page repeats the header and a one-line brief, so a page reached by
# button still says who it is about. That costs three lines and saves paging
# back to find out.

# "Score", not "Verdict": the page shows `rate_holder`'s heuristic, and
# "verdict" is the STORED wallet_verdicts row the overview boxes as
# "RayTrack verdict" -- one word for two different things read as one.
CHECK_PAGES = (("o", "🪪 Wallet"), ("v", "⚖️ Score"),
               ("r", "📊 Record"), ("p", "🎯 Performance"))


def check_keyboard(sid: str, page: str) -> dict:
    """The three pages you are not on, two to a row.

    Never a button back to the page you are already reading: it would do
    nothing, and Telegram gives no feedback for a no-op tap, so it reads as the
    bot having missed the press.
    """
    others = [{"text": name, "callback_data": f"a:w:{sid}:{key}"}
              for key, name in CHECK_PAGES if key != page]
    return {"inline_keyboard": [others[:2], others[2:]]}


CATEGORY_WORDS = {"whale": "🐋 WHALE", "rich": "💰 RICH",
                  "dormant": "🛌 DORMANT", "freshie": "🌱 FRESHIE"}


def _category_tag(cat: dict | None) -> str | None:
    """The owner's category for this wallet, as the card says it (.200).

    Asked for with a screenshot: "add the tag of category ... Like we have on
    dashboard and telegram". The DECISION is not made here -- `audit/` may not
    import `services/`, and the bands belong to `services/wallet_discovery.py`
    where Discovery and the dashboard already read them. The payload carries
    the answer; this only spells it.

    A combination is spelled out in full, in the group order the Discovery
    page uses, so "dormant_whale" reads DORMANT · WHALE rather than inventing
    a ninth word for it -- the owner rejected the combinations as tiles and
    these are the four groups that survived.
    """
    if not isinstance(cat, dict) or not cat.get("category"):
        return None
    groups = cat.get("groups") or [cat["category"]]
    words = [CATEGORY_WORDS.get(g, g.upper()) for g in groups]
    return " · ".join(w for w in words if w) or None


def _check_head(r: dict, brief: bool = True, tag: str = "WALLET") -> list[str]:
    """Who this is, on every /walletcheck page (CARD SYSTEM v3): line 1 the
    page and the owner's category, line 2 the wallet -- its nickname or what
    it is, linked by its short address -- and, on the brief pages, line 3 its
    style and worth. The full address is the FOOT's `Wallet <code>`."""
    chain = chains.chain_for(r.get("address"), r.get("chain"))
    addr = r.get("address")
    cat = _category_tag(r.get("category"))
    # The owner's category first, because it is the answer to "what kind of
    # wallet is this" -- and evidenced below (the money, the silence).
    L = [cardkit.head("wallet", tag=tag, slot_html=esc(cat) if cat else None)]
    # ONE reading of the worth for the whole card (`worth.reading`, as the
    # overview's Worth row): the head printed `usdTotal` whenever usdKnown,
    # so a wallet of six unpriced tokens read "Worth $0" on three pages and
    # "Worth unknown" on the fourth, and a floor was dropped from the head.
    _w = _worth.reading(r)
    phrase = cardkit.subject(badges=_badges(r.get("labels") or []),
                             money_shown=_w["kind"] in ("exact", "floor"))
    L.append(cardkit.who(chain=chain, wallet=addr, name=nickname(addr),
                         phrase=None if (phrase == "Wallet" and nickname(addr))
                         else phrase) if addr
             else "Wallet · <i>address not recorded</i>")
    if not brief:
        return L
    # Identity only. Every figure that was on this line is also the headline of
    # one of the four pages, so each number appears in exactly one place.
    # Only the parts that exist: `style` comes from a trading record, which
    # covers Solana wallets, so on an EVM one a bare separator was printed.
    bits = [esc(r["style"])] if r.get("style") else []
    if _w["kind"] == "exact":
        bits.append(f"worth {money(_w['usd'])}")
    elif _w["kind"] == "floor":
        bits.append(f"worth at least {money(_w['usd'])}")
    elif _w["kind"] == "unpriced":
        bits.append("worth unknown")
    if bits:
        line = " · ".join(bits)
        L.append(line[:1].upper() + line[1:])
    return L


def _explorer_line(r: dict, gmgn_on_solana: bool = False) -> str:
    """The wallet's page, per chain, as the meta's link. Hardcoded Solscan
    links offered a Solana page for Base and Ethereum wallets once
    /walletcheck accepted them."""
    _chain = r.get("chain")
    url = cardkit.url(_chain, "address", r.get("address") or "")
    if gmgn_on_solana and chains.get(_chain).key == "solana":
        return cardkit.link(url, "Open in GMGN")
    # Named from the host the link opens (`_explorer_host`, the same string
    # the url comes from): Solana's address page IS gmgn.ai, and "Open in
    # Solana explorer" sent the tap somewhere the label did not say.
    return cardkit.link(url, f"Open on {_explorer_host(_chain)}")


_EXC_REASON = _re.compile(r"^([A-Z][A-Za-z]*(?:Error|Exception|Timeout|Refused))\b")


def _clip_reason(why) -> str:
    """A read's miss text, said for a phone: an exception recorded as
    "ReadTimeout: <90 chars of url>" (`check_wallet_evm._took`) becomes
    "the read failed (ReadTimeout)"; a sentence the wallet path wrote is
    kept as it is."""
    s = str(why or "").strip()
    m = _EXC_REASON.match(s)
    return f"the read failed ({m.group(1)})" if m else s


def wallet_check(r: dict, page: str = "o") -> str:
    if page == "v":
        return _check_verdict(r)
    if page == "r":
        return _check_record(r)
    if page == "p":
        return _check_performance(r)
    return _check_main(r)


def _check_foot(r: dict, *extra, gmgn: bool = False) -> list:
    """Every /walletcheck page closes the same way: the full address in
    <code> (tap to copy), then the explorer link and any page note."""
    return [cardkit.wallet_line(r.get("address")),
            _kit_meta(_explorer_line(r, gmgn_on_solana=gmgn), *extra)]


def _kit_verdict_section(v: dict | None) -> str | None:
    """The stored verdict as a v3 box: the facts `_verdict_parts` decides for
    /wallet too, spelled as `cardkit.row`s (`Label <b>VALUE</b>`). This was
    a string replace of the v2 section's title, which left every row in the
    v2 `Label — VALUE` form inside a v3 card."""
    v = v or {}
    if not v.get("trader_quality"):
        return _kit_section("RayTrack verdict", [miss(NOT_ASSESSED)])
    p = _verdict_parts(v)
    rows = [*p["lead"],
            *(cardkit.row(label, value, f"<i>{tail}</i>" if tail else None)
              for label, value, tail in p["rows"])]
    if p["why_line"]:
        rows.append(p["why_line"])
    elif p["why_text"]:
        rows.append(f"<i>{esc(p['why_text'])}</i>")
    if p["assessed"]:
        rows.append(p["assessed"])
    return _kit_section("RayTrack verdict", rows)


def _check_main(r: dict) -> str:
    """Page one: what this wallet is (CARD SYSTEM v3). Present state only --
    worth and holdings in the first box, then how far back the chain data
    actually goes, what RayTrack holds, its ledger and its stored verdict,
    each a titled box."""
    top = _check_head(r, brief=False)
    # Only when there is a style to name. It is derived from a trading record,
    # which covers Solana only, so on an EVM wallet this printed a bare
    # em-dash with nothing on either side of it.
    if r.get("style"):
        style = str(r["style"])
        style = style[:1].upper() + style[1:]
        top.append(f"{esc(style)} · {esc(r['styleWhy'])}"
                   if r.get("styleWhy") else esc(style))

    M: list[str] = []
    if r.get("rating"):
        M.append(_score_row(r["rating"]))
    _w = _worth.reading(r)
    if _w["kind"] == "exact":
        n = r.get("positionCount") or 0
        M.append(cardkit.row("Worth", money(r.get("usdTotal") or 0),
                             f"{n} priced position{'' if n == 1 else 's'}"))
        if (r.get("stableUsd") or 0) > 0:
            pct = (round((r.get("stableUsd") or 0) / r["usdTotal"] * 100)
                   if r.get("usdTotal") else 0)
            M.append(cardkit.row("In stables", money(r.get("stableUsd") or 0),
                                 f"{pct}% of it" if pct else None))
    else:
        M.append(worth_line(_w))
    held, hidden = _holdings(r.get("positions"), r.get("usdTotal"),
                             r.get("positionCount"))
    if held:
        M.append("Holds " + " · ".join(
            f"{esc(p['symbol'].strip() or '?')} <b>{money(p['usd'])}</b>" for p in held)
            + (f" · <i>and {hidden} smaller</i>" if hidden > 0 else ""))

    A: list[str] = []
    if r.get("firstTxTs"):
        A.append(cardkit.row("First seen", _stamp(r["firstTxTs"])) if r.get("txExact")
                 else cardkit.row("Active since", f"at least {_stamp(r['firstTxTs'])}"))
    if r.get("lastTxTs"):
        A.append(cardkit.row("Last active", _stamp(r["lastTxTs"])))
    if r.get("txCount") is not None:
        _exact = r.get("txExact") is not False
        A.append(cardkit.row("Transactions",
                             f"{r['txCount']:,}{'' if _exact else '+'}",
                             None if _exact else "<i>older history not read</i>"))
    # The evidence for the tag at the top (.200). A badge that claims the
    # wallet has gone quiet has to be able to show the silence, the same rule
    # as "if a badge claims money, the card must show the money".
    _cat = r.get("category") if isinstance(r.get("category"), dict) else {}
    if _cat.get("quiet_days") and "dormant" in (_cat.get("groups") or []):
        A.append(cardkit.row("Quiet for", _gap_words(_cat["quiet_days"] * 86400),
                             "<i>why it reads as dormant</i>"))
    elif _cat.get("fresh") and "freshie" in (_cat.get("groups") or []):
        A.append("<i>Whole history is this short: why it reads as a freshie</i>")
    # Why a figure above is missing, said where it would have been. A
    # history read that raised used to arrive as txCount 0 / exact and print
    # "Transactions 0" -- a failed read worded as a finding. The wallet
    # paths now send None plus the reason in `misses`.
    _miss = r.get("misses") if isinstance(r.get("misses"), dict) else {}
    _why = _miss.get("history") or _miss.get("age")
    if _why:
        A.append(cardkit.row("History", missing=_clip_reason(_why)))
    elif not A:
        A.append(cardkit.row("History", missing="not read on this check"))

    sections = [_kit_section("Activity", A)]
    # Part 41: what RayTrack itself holds. Absent (None) when the store could
    # not be read -- then there is no section, because "not in RayTrack" would
    # be a claim about the wallet made from a failure of ours.
    rec = r.get("raytrack")
    if isinstance(rec, dict):
        R: list[str] = []
        if not rec.get("known"):
            R.append("<i>Not in RayTrack's records yet.</i>")
        else:
            # The dashboard calls REVIEWED "approved"; one word for one state.
            shown = {"REVIEWED": "APPROVED"}.get(str(rec.get("status") or ""),
                                                 str(rec.get("status") or "OBSERVED"))
            head = [f"Status <b>{esc(shown)}</b>"]
            if rec.get("tracked"):
                head.append("tracked" + (f" · tier {esc(str(rec['tier']))}"
                                         if rec.get("tier") else ""))
            if rec.get("watcher"):
                head.append(f"watcher {esc(str(rec['watcher']))}")
            R.append(" · ".join(head))
            facts = []
            n_tok = rec.get("tokens")
            if n_tok is not None:
                facts.append(f"seen in {n_tok} token{'' if n_tok == 1 else 's'}")
            n_al = rec.get("alerts")
            if n_al:
                facts.append(f"{n_al} alert{'' if n_al == 1 else 's'}")
            if rec.get("discovery_value") is not None:
                facts.append(f"discovery {float(rec['discovery_value']):.0f}")
            if facts:
                R.append(" · ".join(facts))
            if rec.get("last_observed_ts"):
                R.append(cardkit.row("Last observed", _stamp(rec["last_observed_ts"])))
        sections.append(_kit_section("In RayTrack", R))
        # The ledger's own lines, boxed: its header comes off, the rows stay.
        led = [x for x in _ledger_lines(rec.get("ledger"))
               if x and x != "<b>💰 LEDGER</b>"]
        sections.append(_kit_section("Ledger", led))
        # Section 46: the stored verdict, only when the record read asked for
        # one (the key is present). Absent key: no section -- never "not
        # assessed" said on behalf of a read nobody made.
        if "verdict" in rec:
            sections.append(_kit_verdict_section(rec.get("verdict")))

    return cardkit.card(top[0], top=top[1:4], panel_html=cardkit.panel(*M),
                        sections=sections, foot=_check_foot(r),
                        budget=cardkit.PANEL, name="wallet_check")


def _check_verdict(r: dict) -> str:
    """Page two: whether to trust it, and on what grounds (CARD SYSTEM v3).

    Every reason, not the top four the main card had room for -- this is the
    page that exists to show the working, so truncating it here would leave
    the working nowhere. The band, its meter and its score in the first box
    (a PANEL card may show a score); against and in favour each a titled box;
    the scale and the method in the fold.
    """
    # SCORE, the button's word: "verdict" is the stored row (overview box).
    top = _check_head(r, tag="SCORE")
    rating = r.get("rating") or {}
    wide = verdict(rating, wide=True)
    plus = [n for n in rating.get("notes", []) if n["points"] >= 0]
    minus = [n for n in rating.get("notes", []) if n["points"] < 0]
    box = [x for x in wide if x and not x.startswith("<i>")]
    # Only when there IS a rating but nothing moved it. With no rating at all,
    # the verdict box has already said so and saying it twice reads as a bug.
    if rating and not rating.get("notes"):
        box.append("<i>Nothing found that moves it either way, so it sits at "
                   "the starting 50.</i>")
    notes = [x for x in wide if x.startswith("<i>") and x.endswith("</i>")]
    # Say what was weighed, per chain. The rating is handed a record only on
    # Solana, and only when GMGN answered (`check_wallet` passes gmgn=gmgn;
    # `check_wallet_evm` passes None), so "and the cross-token record" was
    # false on every EVM wallet, whose chain-built record is on page three.
    on_solana = chains.chain_for(r.get("address"), r.get("chain")) == "solana"
    if on_solana and r.get("gmgn"):
        notes.append("<i>A score of the wallet, not of any one token. It weighs "
                     "age, what the money is spread across, and the "
                     "cross-token record.</i>")
    elif on_solana:
        notes.append("<i>A score of the wallet, not of any one token. It weighs "
                     "age and what the money is spread across; no cross-token "
                     "record was read, so none is weighed.</i>")
    else:
        notes.append("<i>A score of the wallet, not of any one token. It weighs "
                     "age and what the money is spread across; the chain-built "
                     "record on the Record page is not part of this score.</i>")
    return cardkit.card(
        top[0], top=top[1:4], panel_html=cardkit.panel(*box),
        sections=[_kit_section("Against", [f"− {esc(n['text'])}" for n in minus]),
                  _kit_section("In favour", [f"+ {esc(n['text'])}" for n in plus])],
        fold_html=cardkit.fold("How it is scored", *notes),
        foot=_check_foot(r), budget=cardkit.PANEL, name="wallet_check")


def _check_record(r: dict) -> str:
    """Page three: the cross-token record (CARD SYSTEM v3). A different
    subject from everything on page one -- every token this wallet has
    touched, not its present state."""
    g = r.get("gmgn") or {}
    top = _check_head(r, tag="RECORD")

    Q: list[str] = []
    if not g:
        # The reason, when there is one. "No cross-token record" covers a
        # wallet that has never traded, a wallet whose trades could not be
        # valued, and a service that was down -- three different facts a reader
        # would act on differently, printed identically.
        why = r.get("gmgnStatus")
        Q.append(f"<i>No record to show: {esc(why)}.</i>" if why
                 else "<i>No cross-token record for this wallet.</i>")
    else:
        Q.append(_winrate(g))
        parts = []
        if g.get("realisedUsd") is not None:
            parts.append(f"Realised <b>{signed(g['realisedUsd'])}</b>")
        if g.get("unrealisedUsd") is not None:
            parts.append(f"unrealised <b>{signed(g['unrealisedUsd'])}</b>")
        if parts:
            Q.append(" · ".join(parts))
        # Net is realised + unrealised, so it says something only beside an
        # unrealised figure. The chain-built EVM record has none and sets
        # netUsd = realised, which printed "Realised +$1.2k" then "Net +$1.2k"
        # -- the same number twice, the second implying an open book of $0.
        if g.get("netUsd") is not None and g.get("unrealisedUsd") is not None:
            Q.append(cardkit.row("Net", signed(g["netUsd"])))
        # What the chain-built record (`evm_record.build`) was made from:
        # every field it passes and the card never read until now.
        if g.get("closed") is not None and g.get("tokens") is not None:
            bit = (f"{g['closed']} of {g['tokens']} tokens closed · "
                   f"{g.get('openCount') or 0} still open")
            if g.get("skipped"):
                bit += f" · {g['skipped']} swaps left out"
            if g.get("approximate"):
                bit += f" · priced at today's {esc(r.get('nativeSymbol') or 'native coin')}"
            Q.append(f"<i>{bit}</i>")
    sections = [_kit_section("Track record", Q, scope="last 30 days, every token")]
    # Its own box, because the one above is headed "last 30 days" and this
    # is not.
    if g.get("allTimeRealisedUsd") is not None:
        sections.append(_kit_section("All time", [cardkit.row(
            "Realised", signed(g["allTimeRealisedUsd"]),
            "since the wallet began")]))

    if g.get("statsKnown"):
        rows = []
        if g.get("avgHoldSec"):
            rows.append(cardkit.row("Average hold", _hold(g["avgHoldSec"])))
        graded = sum(g.get(k) or 0 for k in ("rugged", "losers", "small", "good", "moon"))
        if graded:
            rows += ["<i>How its positions ended</i>",
                     f"Over 5x <b>{g.get('moon') or 0}</b> · 2x–5x <b>{g.get('good') or 0}</b>"
                     f" · flat–2x <b>{g.get('small') or 0}</b>",
                     f"Down, not wiped <b>{g.get('losers') or 0}</b>"
                     f" · below −50% <b>{g.get('rugged') or 0}</b>"]
        sections.append(_kit_section("How it trades", rows))

    who = []
    if _shown_tags(g):
        who.append(f"Tagged <b>{esc(', '.join(_shown_tags(g)))}</b>")
    if g.get("twitter"):
        who.append(f'<a href="https://x.com/{esc(g["twitter"])}">@{esc(g["twitter"])}</a>'
                   f' · {g.get("followers") or 0:,} followers')
    if g.get("createdTokens"):
        who.append(f"Deployed <b>{g['createdTokens']}</b> token"
                   f"{'' if g['createdTokens'] == 1 else 's'} of its own")
    sections.append(_kit_section("Who it is", who))

    # GMGN is where a Solana record comes from, so it is the right place to
    # send somebody looking at one -- and it indexes no other chain, so on an
    # EVM wallet the link goes to that chain's explorer instead.
    return cardkit.card(top[0], top=top[1:4], sections=sections,
                        foot=_check_foot(r, gmgn=True),
                        budget=cardkit.PANEL, name="wallet_check")


def _check_performance(r: dict) -> str:
    """Page four: the individual trades behind the record (CARD SYSTEM v3).

    Recent, not all-time, and labelled that way -- pulling a wallet's whole
    history would be dozens of throttled calls.
    """
    top = _check_head(r, tag="PERFORMANCE")
    seen = r.get("tradesSeen") or 0
    if not (r.get("wins") or r.get("losses")):
        # Three different facts, told apart. `tradesSeen` None means the
        # recent activity was never read -- no free source rebuilds it on an
        # EVM chain, or GMGN had no key / refused the first page on Solana
        # (`tradesWhy`). "No closed trades in the recent activity read" is a
        # finding, and it was printed for wallets nobody read at all.
        if r.get("tradesSeen") is None:
            if r.get("tradesWhy"):
                said = (f"<i>Recent trades could not be read: "
                        f"{esc(r['tradesWhy'])}.</i>")
            else:
                name = r.get("chainName") or chains.get(r.get("chain")).name
                said = (f"<i>Recent trades are not read on {esc(name)}: no free "
                        "source rebuilds them.</i>")
        else:
            said = ("<i>No closed trades in the recent activity read. A wallet "
                    "that has only been buying has nothing realised to show.</i>")
        return cardkit.card(
            top[0], top=top[1:4],
            sections=[_kit_section("Recent trades", [said],
                                   scope="profit actually taken")],
            foot=_check_foot(r), budget=cardkit.PANEL, name="wallet_check")

    sections = [
        _kit_section("Best", [
            f"{esc(t['symbol'].strip() or '?')} <b>{signed(t['pnl'])}</b>"
            for t in (r.get("wins") or [])[:5]] or ["<i>none in the trades seen</i>"],
            scope="profit actually taken"),
        _kit_section("Worst", [
            f"{esc(t['symbol'].strip() or '?')} <b>{signed(t['pnl'])}</b>"
            for t in (r.get("losses") or [])[:5]] or ["<i>none in the trades seen</i>"])]
    c = r.get("cycle") or {}
    if c.get("known"):
        # The evidence behind the bot call, shown rather than asserted. Buys per
        # token is the whole distinction: a person adds to a position, a script
        # buys once and moves on.
        sections.append(_kit_section("Trading pattern", [
            f"<b>{c['buysPerToken']:.1f}</b> buys per token · {c['buys']} buys, {c['sells']} sells",
            f"Averages in on <b>{round(c['dcaShare'] * 100)}%</b> of positions",
            "<i>Buys once and sells once: a repeating cycle</i>" if c.get("cycling")
            else "<i>Adds to positions, so it is not running a fixed cycle</i>",
        ]))
    # `tradesSeen` counts the tokens it SOLD (the trades are grouped from
    # sell events only), and `cycle["tokens"]` the tokens it BOUGHT in the
    # same read: "the 3 tokens in its recent activity" implied the read held
    # three tokens when it held thirty.
    bought = c.get("tokens")
    foot_note = (f"from the {seen} token{'' if seen == 1 else 's'} it sold in "
                 "its recent activity"
                 + (f" (it bought {bought})" if bought else "")
                 + ", not its whole history")
    return cardkit.card(
        top[0], top=top[1:4], sections=sections,
        foot=_check_foot(r, foot_note),
        budget=cardkit.PANEL, name="wallet_check")


# ---------------- /watch ----------------

def watch_offer(mint: str, symbol: str | None = None) -> str:
    """What comes back when someone drops an address in the chat (CARD
    SYSTEM v3: the question on line 1, the token linked, the CA to copy).

    Deliberately not a scan. Pasting a contract is not asking for two minutes of
    work and forty wallets -- it is usually just sharing it. This offers, and
    costs nothing if ignored.
    """
    return cardkit.card(
        cardkit.head("watching", tag="WATCH THIS?",
                     slot_html=_token_slot(None, mint, symbol)),
        top=["I post when a whale, a dormant wallet or a fresh one buys it",
             "Pick how long to keep looking"],
        foot=[cardkit.ca(mint)], budget=cardkit.PANEL, name="watch_offer")


def wallet_offer(address: str) -> str:
    """What comes back when the pasted address turns out to be a wallet.

    Somebody sharing a wallet is usually saying "this is so-and-so", so the
    useful reply is to offer to find out who, rather than to guess they meant a
    token and ask how long to watch it.
    """
    return ("🔍 Look up this wallet?" + '\n'
            + f"<code>{esc(address)}</code>" + '\n\n'
            + "<i>What it is worth, how it trades, its record across every token, "
              "and whether any of that is worth leaning on.</i>")


def wallet_offer_keyboard(address: str) -> dict:
    return {"inline_keyboard": [[
        {"text": "🔍 Check wallet", "callback_data": f"a:C:{address}"},
        {"text": "✕ No thanks", "callback_data": "a:W:x:-"},
    ]]}


def watch_offer_keyboard(mint: str, offers) -> dict:
    """Durations as buttons. The mint rides in the callback, which is why the
    labels are short: 64 bytes total, and the address alone is 44 of them."""
    row = [{"text": label, "callback_data": f"a:W:{label}:{mint}"} for label, _ in offers]
    return {"inline_keyboard": [
        row[:3],
        row[3:] + [{"text": "⏱ Custom", "callback_data": f"a:W:c:{mint}"}],
        # The address is already in hand and a quote costs one call, so the
        # cheap answer to "what is this" is offered beside the watch rather
        # than as a second message nobody asked for.
        [{"text": "💰 Price", "callback_data": f"a:Q:r:{mint}"},
         {"text": "✕ No thanks", "callback_data": "a:W:x:-"}]]}


def watch_ask_custom(symbol: str | None = None) -> str:
    """The force_reply prompt behind the Custom button (CARD SYSTEM v3).

    Reply-to rather than "just send it next": in a group two people can be
    setting up watches at once, and a bare next-message rule would give one of
    them the other's answer.
    """
    return cardkit.card(
        cardkit.head("watching", tag="HOW LONG?",
                     slot_html=cardkit.tick(symbol) if symbol else None),
        top=["Reply with <code>90m</code>, <code>6h</code>, <code>300d</code> "
             "or <code>forever</code>"],
        budget=cardkit.PANEL, name="watch_ask_custom")


def _sweeps_for_buys(chain: str | None) -> bool | None:
    """Does any poller read this chain for buys? None when unknown.

    None rather than False for an unrecognised chain: "we do not sweep
    it" and "we do not know what this is" are different sentences, and
    only one of them belongs on a card as a warning.
    """
    if not chain:
        return None
    ch = str(chain).strip().lower()
    if ch == "solana":
        return True
    try:
        from audit import chains as _c
        if not any(c.key == ch for c in _c.ALL):
            return None
        return any(c.key == ch for c in _c.EVM_CHAINS)
    except Exception:                                        # noqa: BLE001
        return None


def watch_started(mint: str, symbol: str, until: int, extended: bool = False,
                  mcap: float | None = None, chain: str | None = None,
                  tracking: dict | None = None) -> str:
    """What was just set up, the valuation it starts from, and -- on a
    chain nothing sweeps -- what it will never be able to tell you.

    The cap is here because every alert afterwards measures against it: "up 87%
    since you started watching" means nothing if nobody was ever shown the
    number it is 87% above.

    THE CHAIN CAVEAT IS NOT DECORATION. `poll_evm_all` iterates
    `chains.EVM_CHAINS`, which is the EVM chains carrying WALLET_HISTORY
    -- ethereum and base. BNB and Robinhood are RPC_ONLY, so a watch on
    one of them is placed, listed, counted, expires on schedule and can
    never produce a single buy alert. Without this line the silence
    afterwards reads as "nobody bought", which is a finding, rather
    than "nothing was ever looking", which is the truth.
    """
    left = max(0, int(until) - int(time.time()))
    if _sweeps_for_buys(chain) is False:
        activity = f"Price watch only · no wallet buy alerts on {esc(_chain_name(chain))}"
    else:
        activity = "Alerts on whale, dormant and fresh-wallet buys"
    duration = ("Until you stop it" if cardkit.endless(left)
                else f"Until {_when(until)} · {_left_words(left)} left")
    return cardkit.card(
        cardkit.head("watching", tag="WATCH EXTENDED" if extended else "WATCH ACTIVE",
                     slot_html=_token_slot(chain, mint, symbol)),
        top=[activity, cardkit.row("Starting market cap", money(mcap)) if mcap else None,
             _watch_tracking_row(tracking)],
        foot=[f"{duration} · <code>/unwatch</code>"],
        budget=cardkit.PANEL, name="watch_started")


def watch_started_keyboard(mint: str) -> dict:
    return cardkit.keyboard(cardkit.copy_buttons(ca=mint))


def _watch_tracking_row(tr: dict | None) -> str | None:
    """Whether tracking came on with the watch (owner 2026-11-06: "after I
    do /watch the notifications are off, keep them on"). None -- the hook
    unset, a test or no store -- prints nothing rather than a guess."""
    if tr is None:
        return None
    if tr.get("tracking"):
        iv = list(tr.get("intervals") or [])
        every = ", ".join(iv[:3]) + (" …" if len(iv) > 3 else "")
        return cardkit.row("Follow-up checks", esc(every) if iv else "on events only")
    status = (tr.get("status") or "").lower()
    if status in ("paused", "stopped"):
        return cardkit.row("Tracking", missing=f"{status}, as you set it")
    if tr.get("error") == "too many":
        return cardkit.row("Tracking", missing="off: too many tracked here")
    return cardkit.row("Tracking", missing="could not be switched on")


def watch_already(mint: str, symbol: str | None, until: int,
                  mcap_now=None, mcap_at=None) -> str:
    """Asking to watch something already being watched (CARD SYSTEM v3).

    It used to extend the watch silently, on the reasoning that asking again is
    how somebody says "keep going". Which is true sometimes and wrong the rest
    of the time -- often it is somebody who has forgotten it is running, and
    quietly resetting the clock tells them nothing and takes the decision away.
    So it says what is already set and offers the choices.
    """
    left = max(0, until - int(time.time()))
    rows = [cardkit.row("Left", _left_words(left),
                        "until /unwatch" if cardkit.endless(left)
                        else f"until {_when(until)}")]
    if mcap_now:
        rows.append(cardkit.row("MC", money(mcap_now),
                                f"watch began at {money(mcap_at)}" if mcap_at
                                else None, qualifier="now"))
    return cardkit.card(
        cardkit.head("watching", tag="ALREADY WATCHING",
                     slot_html=_token_slot(None, mint, symbol)),
        top=["Nothing has changed: add time, stop it, or leave it as it is"],
        panel_html=cardkit.panel(*rows),
        foot=[cardkit.ca(mint)], budget=cardkit.PANEL, name="watch_already")


def watch_already_keyboard(mint: str) -> dict:
    """Add time, set a length by hand, leave it -- and stop, alone and last.

    The additions are additions rather than replacements: somebody pressing +1d
    on a watch with four days left means five days, which is what "add time"
    reads as everywhere else. Stop sits on its own row (CARD SYSTEM v3: the
    destructive button alone, last), a thumb's width from nothing.
    """
    return {"inline_keyboard": [
        [{"text": "+6h", "callback_data": f"a:E:6h:{mint}"},
         {"text": "+1d", "callback_data": f"a:E:1d:{mint}"},
         {"text": "+3d", "callback_data": f"a:E:3d:{mint}"}],
        [{"text": "⏱ Custom", "callback_data": f"a:E:c:{mint}"},
         {"text": "✕ Leave as is", "callback_data": f"a:E:n:{mint}"}],
        [{"text": "🛑 Stop watching", "callback_data": f"a:E:x:{mint}"}]]}


def watch_list(rows: list[dict], cap: int = 10,
               engine: list | None = None) -> str:
    """What this chat is watching, whatever lapses soonest first (CARD
    SYSTEM v3: one box, one numbered entry per watch -- the token linked and
    how long is left, the market and its alerts, tracking, the CA to copy).

    Carries the market cap now against the cap when the watch was set, because
    the first question about a token you started watching yesterday is whether
    anything happened to it while you were not looking.
    """
    if not rows:
        # REACHABLE FROM THE EMPTY BRANCH TOO. This returned early, so a
        # room that had never typed /watch would read "nothing is being
        # watched here" while the engine was watching nine things -- which
        # is the exact split §4 exists to close, printed as a fact.
        return cardkit.card(
            cardkit.head("watching", tag="WATCHLIST"),
            top=["Nothing is being watched here"],
            sections=[_engine_watches(engine, set())],
            foot=[_kit_meta("paste a contract address, or send "
                            "<code>/watch &lt;mint&gt; 6h</code>")],
            budget=cardkit.PANEL, name="watch_list")

    entries = []
    for n, t in enumerate(rows, 1):
        chain = t.get("chain")
        left = max(0, (t.get("until") or 0) - int(time.time()))
        # The chain on the first line, because this list spans five of them
        # and a row that does not say which one leaves the reader to guess
        # from the address shape -- which does not tell Ethereum from Base.
        e = [f"{n}. {_token_slot(chain, t.get('mint'), t.get('symbol') or '?')}"
             f" · <b>{_left_words(left)}</b>"
             + ("" if cardkit.endless(left) else " left")
             + f" · {esc(_chain_name(chain))}"]
        line = []
        if t.get("mcap"):
            bit = f"MC <b>{money(t['mcap'])}</b>"
            # How old the reading is, once it is old enough to matter: the
            # list reuses a stored snapshot or the sweep's cache up to ten
            # minutes old (commands.py sends `mcap_age` with the row), and
            # printed bare it read as this second's cap.
            if (t.get("mcap_age") or 0) >= 120:
                bit += f" <i>{cardkit.dur(t['mcap_age'])} ago</i>"
            # Only when it has actually moved. "+0.0% since watched" on a watch
            # set four minutes ago is a line that says nothing. Per chat:
            # watching() puts this room's own starting cap on the row.
            started = t.get("mcapAtWatch")
            if started:
                delta = (t["mcap"] / started - 1) * 100
                if abs(delta) >= 1:
                    bit += f" · {cardkit.move(delta)} since watched"
            line.append(bit)
        hits = t.get("alerts") or 0
        line.append(f"<b>{hits}</b> alert{'' if hits == 1 else 's'}" if hits
                    else "no alerts yet")
        e.append(" · ".join(line))
        # Watching and tracking are different things and the list has to say
        # which is which (SS19). A row that showed only one of them would let
        # somebody believe the bot is doing work it is not.
        if (tr := t.get("tracking")) is not None:
            if tr.get("tracking"):
                # `_expiry_words` returns "expired" at or below zero; a
                # subscription with no recorded expiry must not read as ended.
                left = _tracking_left(tr.get("expires_in"))
                bits = ["Tracking <b>on</b>"]
                if left == "until you stop it":
                    left = "no end"
                if left:
                    bits.append(esc(left))
                if tr.get("intervals"):
                    bits.append(esc(" · ".join(tr["intervals"])))
                e.append(" · ".join(bits))
            else:
                e.append("Tracking <b>off</b>")
        e.append(f"<code>{esc(t.get('mint') or '')}</code>")
        entries.append(e)

    return cardkit.card(
        cardkit.head("watching", f"{len(rows)} OF {cap}", tag="WATCHING"),
        panel_html=cardkit.panel(*_bounded(entries, ROOM - 900,
                                           "more, open one below")),
        sections=[_engine_watches(engine, {str(t.get("mint") or "") for t in rows})],
        foot=[_kit_meta("tap a token below to set alerts, or stop one with "
                        "<code>/unwatch &lt;mint&gt;</code>")],
        budget=cardkit.PANEL, name="watch_list")


#: `token_watches.reason` is an enum, and this section printed it at the
#: owner -- RADAR_DISCOVERY, in capitals, as a sentence -- whenever the
#: watch had no note on it yet.
#:
#: RADAR_DISCOVERY OUTLIVED THE RADAR. Nothing writes it any more, and
#: the watches it opened are still open: a retired source is not a blank
#: one, and dropping the word would print the enum at the owner again.
_WATCH_REASON_WORDS = {
    "RADAR_DISCOVERY": "the retired radar found it",
    "TRACKED_WALLET_BUY": "a tracked wallet bought it",
    "MANUAL_WATCH": "added by hand",
    "SCAN": "scanned here",
}


def _engine_watches(engine, already: set) -> str | None:
    """Tokens the ENGINE is watching that this room did not ask for, as one
    titled box (CARD SYSTEM v3), or None.

    §4: the engine's watchlist and /watchlist are one watch system seen
    two ways. They were not -- `/watchlist` read `watch_targets` (what a
    room typed in) and the product escalated into `token_watches` (what
    it found), and neither had ever heard of the other.
    `watch_service.start` already syncs the first into the second, so
    this closes the other direction: what the product found, shown where
    the operator looks.

    SEPARATE SECTION, not merged into the list above. A token this room
    chose and a token the engine opened are different claims, and the
    buttons underneath only apply to the first -- a merged list would
    offer an Unwatch that does nothing to half of it.
    """
    # Folded like the service folds a seat key: a checksummed /watch here
    # and the engine's lower-cased row are one token.
    def _key(a) -> str:
        a = str(a or "")
        return a.lower() if a[:2].lower() == "0x" else a

    mine = {_key(a) for a in already}
    rows = [r for r in (engine or []) if _key(r.get("token")) not in mine]
    if not rows:
        return None
    out = []
    for r in rows[:6]:
        sym = esc(r.get("symbol") or _short_addr(r.get("token")))
        # AN ENUM IS NOT A SENTENCE. With no note yet on the watch this
        # fell through to `reason` and printed RADAR_DISCOVERY at the
        # owner.
        why = (r.get("why") or "").strip()
        if why in _WATCH_REASON_WORDS or not why:
            why = _WATCH_REASON_WORDS.get(
                why or str(r.get("reason") or ""), "")
        line = f"{sym} · <i>{esc(why[:44])}</i>" if why else sym
        # A row another room holds a live, alerting seat on IS sending
        # buyer alerts -- there. Said on the row, so the note below is
        # never false about it (the watchlist review, 2026-10-21).
        if r.get("alerting_elsewhere"):
            line += f" · <i>{ENGINE_ALERTING_ELSEWHERE}</i>"
        out.append(line)
    if len(rows) > 6:
        out.append(f"<i>and {len(rows) - 6} more on the dashboard "
                   f"watchlist</i>")
    # WHAT THEY DO, not only whose they are (the owner, 2026-10-21: "it
    # feels like the watchlist is rigged"). "Watched by the engine, not by
    # this room" read as a watch that alerts somewhere else; these are never
    # on the webhook and never judged. The words are
    # `services.watch_service.ENGINE_NOTE`'s (render imports no services; a
    # test holds the two equal). Scoped when some row alerts in another
    # room, hidden past the six or not: the note is about the REST.
    if any(r.get("alerting_elsewhere") for r in rows):
        out.append(f"<i>{ENGINE_WATCH_NOTE}, except where "
                   f"{ENGINE_ALERTING_ELSEWHERE}</i>")
    else:
        out.append(f"<i>{ENGINE_WATCH_NOTE}</i>")
    return _kit_section("Watched by the engine", out)


#: `services.watch_service.ENGINE_NOTE`, the one sentence every surface says
#: about an engine watch.
ENGINE_WATCH_NOTE = "engine · measures outcomes, no buyer alerts"
#: An engine row whose token holds a live seat that can alert in a room
#: other than this one (`watch_service.seat_keys(alerting_only=True)`).
ENGINE_ALERTING_ELSEWHERE = "alerting in another room"


# One button per watched token. Tracks audit/watch.MAX_PER_CHAT (10) rather
# than importing it -- render.py takes its caps as arguments everywhere else --
# with headroom, so raising the watch cap does not silently start dropping
# buttons again. Telegram allows 100 keyboard rows, so this is nowhere near it.
BUTTON_ROWS = 12


def watch_list_keyboard(rows: list[dict]) -> dict | None:
    """A button per token, and the unwatch-all only when there is more than one.

    The per-token buttons are the route into tracking (SS2): the watchlist is
    where somebody already goes to think about a token, so that is where the
    "set alerts" control belongs rather than on the alert that interrupted them.

    Offering "unwatch all" over a list of one is /unwatch with extra steps, and
    a button that does what the line above it already says is how a card stops
    being read.

    EVERY row gets one. It was `rows[:8]` and the watchlist holds ten, so a
    room with nine watches saw nine rows in the card and eight buttons --
    reported as "I can't access ASTEROID on button", which reads as a broken
    bot and was an arbitrary number. The list is already capped at
    `watch.MAX_PER_CHAT`, so the cap here is a sanity bound rather than a
    layout choice, and anything it drops is SAID rather than silently missing,
    which is the same rule fit() follows for lines.

    callback_data has 64 bytes. "a:tk:ed:" plus a chain name plus a colon plus
    a 44-character Solana mint is 61 at worst, so a row is dropped rather than
    truncated if a longer address ever appears -- a truncated address in a
    callback is a button that acts on the wrong token.
    """
    rows = rows or []
    n = len(rows)
    kb = []
    for t in rows[:BUTTON_ROWS]:
        mint = t.get("mint") or ""
        chain = chains.chain_for(mint, t.get("chain"))
        data = cb("a", "tk", "ed", chain, mint)
        if not mint or not data:
            continue
        on = bool((t.get("tracking") or {}).get("tracking"))
        # The label is the SYMBOL and a bell, and nothing else.
        #
        # It was "🔕 SUPERLONGTICKERNAME — set alerts", 34 characters, which
        # Telegram truncates on a narrow phone -- so the part that identifies
        # the row is the part that gets cut. "— set alerts" was repeated on
        # every button in a keyboard where every button sets alerts, which is
        # a word count nobody reads twice. Capped, because a symbol is
        # attacker-controlled text and a token can call itself anything.
        sym = str(t.get("symbol") or mint[:6])[:18]
        kb.append([{"text": f"{'🔔' if on else '🔕'} {sym}",
                    "callback_data": data}])
    # If the sanity bound trimmed anything, say so on the keyboard itself.
    # A row in the card with no button and no explanation is exactly the
    # "quietly ends early" failure fit() exists to prevent.
    if len(rows) > BUTTON_ROWS:
        kb.append([{"text": f"…{len(rows) - BUTTON_ROWS} more — "
                            f"open one with /watchlist",
                    "callback_data": "a:noop"}])
    if n >= 2:
        kb.append([{"text": f"🛑 Unwatch all {n}", "callback_data": "a:W:ask"}])
    return {"inline_keyboard": kb} if kb else None


def watch_list_confirm(rows: list[dict], who: str) -> tuple[str, dict]:
    """Asked before it happens, because it cannot be taken back.

    Stopping eight watches loses eight starting market caps and eight alert
    counts, and in a group anybody can press it. Naming what goes and who is
    asking costs one tap and turns a misfire into something the room can see.
    """
    names = ", ".join(esc(t.get("symbol") or "?") for t in rows[:12])
    if len(rows) > 12:
        names += f" and {len(rows) - 12} more"
    text = "\n".join([
        f"🛑 <b>Stop watching all {len(rows)}?</b>", "",
        quoted([names]), "",
        "<i>Their starting market caps and alert counts go with them. Nothing "
        "brings those back — you would be setting each watch again from "
        "today's price.</i>",
        "", f"<i>Asked by {esc(who)}.</i>"])
    kb = {"inline_keyboard": [
        [{"text": f"✅ Stop all {len(rows)}", "callback_data": "a:W:all"},
         {"text": "✕ Keep them", "callback_data": "a:W:no"}]]}
    return text, kb


def watch_list_stopped(symbols: list[str], who: str) -> str:
    names = ", ".join(esc(s) for s in symbols[:12])
    if len(symbols) > 12:
        names += f" and {len(symbols) - 12} more"
    return "\n".join([
        f"🛑 <b>Stopped watching {len(symbols)} "
        f"token{'' if len(symbols) == 1 else 's'}</b>", "",
        quoted([names]), "",
        f"<i>Stopped by {esc(who)}. Start again with</i> "
        "<code>/watch &lt;mint&gt;</code>"])


def dormant_picker(rows: list[dict], counts: dict) -> tuple[str, dict | None]:
    """Which watched token to look at, with the count on the button itself
    (CARD SYSTEM v3: the count on line 2, the buttons packed so none
    truncates).

    The count belongs on the button, not behind it. Half the value of this list
    is seeing at a glance which token the sleepers went for, and a picker that
    makes you open six cards to find that out is a worse version of scrolling
    the chat.
    """
    if not rows:
        return cardkit.card(
            cardkit.head("dormant", tag="DORMANT BUYERS"),
            top=["Nothing is being watched here"],
            foot=[_kit_meta("start with <code>/watch &lt;mint&gt;</code>")],
            budget=cardkit.PANEL, name="dormant_picker"), None

    total = sum(counts.get(t["mint"], 0) for t in rows)
    top = [f"{total} re-entr{'y' if total == 1 else 'ies'} · {len(rows)} "
           f"watched token{'' if len(rows) == 1 else 's'}"]
    if total:
        top.append("Wallets silent a week or more that woke for one of "
                   "these. Pick one to see who, longest asleep first")
    else:
        top.append("No dormant wallet has bought any of these since you "
                   "started watching. That is a real answer, not a missing one")

    # Most re-entries first. A bare "—" for zero read as "unknown"; zero is a
    # measured answer here (the alerts this room received), so it says 0.
    buttons = []
    for t in sorted(rows, key=lambda t: -counts.get(t["mint"], 0)):
        n = counts.get(t["mint"], 0)
        sym = _ticker(t.get("symbol")) if t.get("symbol") else t["mint"][:4]
        buttons.append({"text": f"{sym} · {n} wallet{'' if n == 1 else 's'}",
                        "callback_data": f"a:D:{t['mint']}"})
    return (cardkit.card(cardkit.head("dormant", tag="DORMANT RE-ENTRIES"),
                         top=top, budget=cardkit.PANEL, name="dormant_picker"),
            {"inline_keyboard": fit_rows(buttons)})


# ----------------------------------------------------------- bulk scan --
#
# ONE status card per bulk scan (owner, 2026-10-17: "do NOT spam the chat
# with N separate full scan cards"). Sent when the paste is queued, then
# EDITED in place as the batch moves and once when it ends -- the figures
# from `discovery_queue.bulk_report`, counted from the job's rows.

BULK_LINES = 12


def _bulk_token_line(t: dict) -> str:
    sym = t.get("symbol")
    name = f"${esc(sym)}" if sym else f"<code>{esc(cardkit.short(t['token']))}</code>"
    chain = esc(chains.get(t.get("chain")).name if t.get("chain") else "?")
    st = str(t.get("state") or "")
    if st in ("QUEUED", "RUNNING"):
        tail = "scanning now" if st == "RUNNING" else "waiting"
    elif st == "FAILED":
        tail = "failed"
    elif st == "CANCELLED":
        tail = "cancelled"
    elif (t.get("mode") or "both") == "traders":
        tail = "top traders walked"
    elif t.get("notable") is not None:
        n = int(t["notable"])
        tail = f"{n} notable wallet{'' if n == 1 else 's'}"
    else:
        tail = "notable not counted"
    return f"{name} · {chain} · {tail}"


def bulk_scan_card(rep: dict, *, dashboard: str | None = None) -> str:
    """The bulk scan's status: queued / scanning N of M / complete, the
    figures, and one line per token (at most BULK_LINES; the rest counted).
    Unknown is said, never 0: a candidates count that could not be read is
    left out."""
    total = int(rep.get("total") or 0)
    done = int(rep.get("processed") or 0)
    skipped = int(rep.get("skipped") or 0)
    failed = int(rep.get("failed") or 0)
    final = rep.get("state") in ("completed", "partial", "failed", "cancelled")
    mode = rep.get("mode_words") or "Holders + Top Traders"
    if final:
        head = cardkit.head("scan", f"{done}/{total}", tag="BULK SCAN COMPLETE")
        top = [f"Tokens scanned: <b>{done}</b>"
               + (f" ({failed + skipped} skipped, failed or invalid)"
                  if failed + skipped else "")]
    else:
        head = cardkit.head("scan", str(total), tag="BULK SCAN QUEUED")
        cur = rep.get("current") or {}
        now_line = (f"Scanning {min(done + 1, total)} of {total}"
                    + (f": ${esc(cur['symbol'])}" if cur.get("symbol") else "")
                    if cur else f"{done} of {total} scanned")
        top = [f"<b>{total}</b> token{'' if total == 1 else 's'} queued · "
               f"{esc(mode)} · one by one in the background",
               now_line + (f" ({skipped} skipped)" if skipped else "")]
    rows = [f"Notable wallets recorded: <b>{int(rep.get('holders') or 0)}</b>"]
    if (rep.get("mode") or "both") != "notable":
        trad = int(rep.get("traders") or 0)
        pend = int(rep.get("walks_pending") or 0)
        rows.append(f"Top traders ranked: <b>{trad}</b>"
                    + (f" · {pend} walk{'' if pend == 1 else 's'} still running"
                       if pend else ""))
    if rep.get("candidates") is not None:
        rows.append(f"New wallet candidates since it began: "
                    f"<b>{int(rep['candidates'])}</b>")
    toks = rep.get("tokens") or []
    lines = [_bulk_token_line(t) for t in toks[:BULK_LINES]]
    more = len(toks) - len(lines) + int(rep.get("tokens_more") or 0)
    if more > 0:
        lines.append(f"<i>and {more} more</i>")
    meta = _kit_meta("Discovery: " + cardkit.link(dashboard, "open")
                     if dashboard else None,
                     "the whole list is on the dashboard" if more > 0 else None)
    return cardkit.card(head, top=top, panel_html=cardkit.panel(*rows),
                        sections=[cardkit.panel(*lines)] if lines else (),
                        foot=[meta] if meta else [], budget=cardkit.PANEL,
                        name="bulk_scan_card")


def bulk_alpha_ping(hit: dict, *, names_max: int = 3) -> str:
    """THE INSTANT PING of a bulk scan (owner, 2026-10-25): a token in the
    paste that a Good-wallet member or a tracked wallet holds, said as soon
    as its scan lands. Counts first, then up to `names_max` names a kind
    (the rest counted), the CA last. Holding = among the holders the scan
    read; never a claim about size or entry it did not read."""
    def who(rows):
        shown = [esc(r.get("name") or (r["wallet"][:4] + "…" + r["wallet"][-4:]))
                 for r in rows[:names_max]]
        more = len(rows) - len(shown)
        return ", ".join(shown) + (f" and {more} more" if more > 0 else "")
    good, tracked = hit.get("good") or [], hit.get("tracked") or []
    sym = f"${esc(hit['symbol'])}" if hit.get("symbol") else "This token"
    rows = []
    if good:
        rows.append(f"Good wallets holding: <b>{len(good)}</b> · {who(good)}")
    if tracked:
        rows.append(f"Tracked wallets holding: <b>{len(tracked)}</b> · {who(tracked)}")
    return cardkit.card(
        cardkit.head("scan", f"#{int(hit.get('batch_id') or 0)}", tag="BULK SCAN HIT"),
        top=[f"{sym} is held by wallets you follow"],
        panel_html=cardkit.panel(*rows), foot=[cardkit.ca(hit.get("token"))],
        budget=cardkit.PANEL, name="bulk_alpha_ping")


def bulk_scan_refused(out: dict) -> str:
    """A paste with nothing to queue: every address skipped, by reason."""
    why = out.get("skipped_by_reason") or {}
    rows = [f"{esc(k)}: <b>{v}</b>" for k, v in why.items()] or [
        "no contract address could be read"]
    return cardkit.card(cardkit.head("scan", "0", tag="BULK SCAN"),
                        top=["Nothing new to scan in that paste"],
                        panel_html=cardkit.panel(*rows), budget=cardkit.PANEL,
                        name="bulk_scan_refused")


def dormant_card(symbol, mint: str, rows: list[dict],
                 since: int | None = None,
                 chain: str | None = None, page: int = 1) -> tuple[str, dict]:
    """Who slept, how long, and what they did when they woke up (CARD
    SYSTEM v3: the count on line 1, one box of numbered entries -- the sleep
    and the buy, the times, the position, the address to copy).

    Ordered by the sleep rather than by the buy, because that is the question:
    the wallet that had been quiet for fourteen months is the one to look at
    first even if it spent less than the one that woke after eight days.

    `chain` is taken so the card can SAY that positions are not read on an EVM
    chain. Without it the position line is simply absent there, and an absent
    line is indistinguishable from a wallet that was read and holds nothing --
    the omission this codebase has the most rules about.
    """
    # Imported here rather than at the top: watch reads its file on import, and
    # render is imported by things that have no business loading a watch db.
    # WOKE_MIN_SEC comes from there too rather than being restated, so the
    # summary line below and the judge's quote cannot drift apart again.
    from .watch import WOKE_MIN_SEC, _span_words

    slot = _token_slot(chain, mint, symbol)
    since_line = (f"Since you started watching, {_when(since)}" if since else None)
    if not rows:
        return cardkit.card(
            cardkit.head("dormant", tag="DORMANT BUYERS", slot_html=slot),
            top=[since_line, "No dormant wallet has bought this since you "
                             "started watching"],
            foot=[cardkit.ca(mint),
                  _kit_meta("every buyer so far was active recently or did "
                            "not clear the size floor")],
            budget=cardkit.PANEL, name="dormant_card"), dormant_keyboard(mint)

    # Only the ones nothing has been spent on yet. A wallet the chain has
    # already been read for and had no gap to give is answered, not pending,
    # and offering to go and read it again is offering to buy the same nothing.
    blank = sum(1 for r in rows if not r["gapSec"] and not r.get("checked"))
    # THE SUMMARY (owner, 2026-10-16, /dormantlist: "it looks so packed up
    # ... a proper format of cards, better designing and interpretation of
    # the information"). What the sleepers did, as counts in ONE box before
    # the list (the top block stays the head and the count: S5). Each count
    # takes only the rows that carry its fact: an unread sleep or an unread
    # bag is left out of it, never counted as a no.
    total_in = sum(r.get("buyUsd") or 0 for r in rows)
    top = [f"<b>{len(rows)}</b> woke up for this"
           + (f" · <b>{money(total_in)}</b> bought" if total_in else "")]
    summary = []
    year = sum(1 for r in rows if (r.get("gapSec") or 0) >= 365 * 86400)
    month = sum(1 for r in rows
                if 30 * 86400 <= (r.get("gapSec") or 0) < 365 * 86400)
    if year or month:
        summary.append(" · ".join(p for p in (
            f"<b>{year}</b> asleep over a year" if year else "",
            (f"<b>{month}</b> over a month" if year else
             f"<b>{month}</b> asleep over a month") if month else "") if p))
    # "moved N before buying": its first move after the sleep came minutes
    # before the buy -- it woke up FOR this token. Under the judge's own
    # threshold the buy was the first move, which says nothing extra.
    quick = sum(1 for r in rows
                if WOKE_MIN_SEC <= (r.get("wokeSec") or 0) <= 3600)
    if quick:
        summary.append(f"<b>{quick}</b> moved within the hour before buying")
    again = sum(1 for r in rows if (r.get("buys") or 1) > 1)
    if again:
        summary.append(f"<b>{again}</b> bought again since")
    # Over the bags READ, and said so: "1 holding" of 13 would read as
    # twelve that sold.
    held = [r for r in rows if r.get("posAt") and r.get("bagUsd") is not None]
    if held:
        holding = sum(1 for r in held if r["bagUsd"] > 0)
        summary.append(f"Of <b>{len(held)}</b> bag{'' if len(held) == 1 else 's'} "
                   f"read: <b>{holding}</b> holding · "
                   f"<b>{len(held) - holding}</b> sold out")
    if blank:
        # Say what happened, rather than printing a blank at somebody twenty
        # seven times. The sleep length is still readable off the chain, and
        # opening this card starts reading it.
        top.append(cardkit.why("reason", f"{blank} of them alerted before the "
                               "sleep length was being kept. Reading those off "
                               "the chain now: this card fills itself in "
                               "within a minute"))
    # Said once, not implied thirty times by an absent line on every row.
    if (ch := chains.get(chain)) and ch.is_evm:
        top.append(f"Positions are not read on {esc(ch.name)} yet: these "
                   "rows say who woke up, not what they did with it")

    entries = []
    for i, r in enumerate(rows[:MAX_DORMANT_ROWS], 1):
        # The sleep is the headline of every entry, so it leads the line.
        slept = (f"<b>{_span_words(r['gapSec'])}</b> asleep" if r["gapSec"]
                 else ("<b>asleep</b> <i>· length not recorded, and the chain "
                       "no longer shows a gap</i>" if r.get("checked")
                       else "<b>asleep</b> <i>· length not yet read back</i>"))
        e = [f"{i}. {slept}"
             + (f" · bought <b>{money(r['buyUsd'])}</b>" if r.get("buyUsd") else "")]
        # WHEN: last active (a date -- the clock of a two-year-old trade is
        # noise; the buy, less the wake delay, less the gap, which is
        # measured to before it woke), then when it bought.
        when = []
        if r.get("at") and r.get("gapSec"):
            when.append("last active " + cardkit.day(
                r["at"] - (r.get("wokeSec") or 0) - r["gapSec"]))
        if r.get("at"):
            when.append(f"bought {_when(r['at']).replace(' UTC', '')}")
        if when:
            e.append("<i>" + " · ".join(when) + "</i>")
        # WHAT IT DID: the funding hop, gated on the judge's own threshold
        # and worded in the judge's own units, because this line and the
        # judge's quote are the same claim (`_left` floored everything under
        # two minutes to "1m", and 57 of 58 $ASTEROID rows claimed "moved 1m
        # before buying"); and the buys since.
        did = []
        if (r.get("wokeSec") or 0) >= WOKE_MIN_SEC:
            did.append(f"moved {_span_words(r['wokeSec'])} before buying")
        if (r.get("buys") or 1) > 1:
            did.append(f"{r['buys']} buys since")
        if did:
            e.append("<i>" + " · ".join(did) + "</i>")
        # Where the wallet stands on this token: what it paid, what the bag is
        # worth now, and everything realised and on paper added together. The
        # sleep says who woke up; this says whether they were right.
        if pos := _dormant_position(r):
            e.append(pos)
        # What the alert itself said, when it adds something -- not the size
        # line the bag already says, not "silent for N ... last active" and
        # not "woke up N before the buy": the lines above say those (the
        # quote's clock disagreed with them by minutes, 14:07 vs 14:21).
        for why in (r.get("why") or [])[:3]:
            if why and not why.startswith(("wallet holds", "silent for",
                                           "woke up")):
                e.append(f"<i>“{esc(why)}”</i>")
                break
        name = nickname(r["wallet"])
        e.append((f"{esc(name)} " if name else "") + f"<code>{esc(r['wallet'])}</code>")
        entries.append(e)
    # ONE BOX PER WALLET: thirteen wallets in one quote read as one wall of
    # text; two boxes keep a blank line between them (`cardkit.card`).
    # Measured before it is boxed, not trimmed after: `fit` is the safety net
    # that stops a broken card reaching Telegram; counting here is what lets
    # the card say honestly how many wallets it left out (twelve rows once
    # came to 4,096 characters exactly, and the cut card was refused whole).
    # PAGES, not "and 12 more" (owner, 2026-10-20): every wallet is on one
    # page, the arrows under the card move between them
    # (`cardkit.pages_of` / `pager_row`). A page past the end is the last.
    pages = cardkit.pages_of(entries, ROOM - 900, cardkit.LIST_BOXES) or [[]]
    page = max(1, min(int(page or 1), len(pages)))
    kept = pages[page - 1]
    unshown = max(0, len(rows) - len(entries))
    return (cardkit.card(
        cardkit.head("dormant", str(len(rows)), tag="DORMANT BUYERS",
                     slot_html=slot),
        top=top,
        panel_html=cardkit.panel(*summary),
        sections=[cardkit.panel(*e) for e in kept],
        foot=([f"<i>and {unshown} more beyond the newest {len(entries)}</i>"]
              if unshown else []) + [cardkit.ca(mint)]
             + [_kit_meta(f"page {page} of {len(pages)}" if len(pages) > 1 else None,
                          f"since {_when(since)}" if since else None,
                          "longest asleep first")],
        budget=cardkit.LIST, name="dormant_card"),
        dormant_keyboard(mint, blank, page=page, pages=len(pages)))


def _dormant_position(r: dict) -> str:
    """Average entry, what the bag is worth now, and cumulative P&L.

    One line, in that order, because that is the order the questions come in:
    what did they pay, what is it worth, are they up. Anything not known is
    left out rather than printed as a zero -- a wallet whose position has not
    been read yet has no P&L, and "$0" is a claim.
    """
    if (to := r.get("sentTo")):
        # The alerted buy was delivered to ANOTHER wallet: this wallet's
        # own token account never held it, so it has no bag here to price
        # (the release review: the real $FTR route's pass-through read as
        # a $3.9k bag). Where the tokens went, said once, never a money line.
        return (f"▸ {esc(SENT_TO)} {cardkit.wallet_link(chains.chain_for(to), to)}"
                " <i>· not this wallet's bag</i>")
    if not r.get("posAt"):
        return ""
    # A walk that came back with nothing in it is not a round trip.
    #
    # "sold out" asserts they held this and got out of it, so it needs at least
    # one leg behind it. A successful walk that found no parseable trades has
    # heldTokens 0 and cost 0, which renders identically to a wallet that
    # genuinely exited at breakeven -- the same confusion posAt caused one
    # layer down, arriving by a different route.
    #
    # heldTokens counts as evidence in its own right: a wallet that received
    # the token rather than buying it has a real bag and no cost basis, and
    # requiring a buy would hide a position that is sitting right there.
    if not (r.get("posBuys") or r.get("posSells") or r.get("heldTokens")
            or r.get("costUsd") or r.get("boughtUsd")):
        return ""
    bits = []
    if r.get("avgEntryMc"):
        bits.append(f"in at <b>{money(r['avgEntryMc'])}</b> mc")
    elif r.get("costUsd"):
        bits.append(f"paid <b>{money(r['costUsd'])}</b>")
    if r.get("bagUsd") is not None:
        # Sold out reads differently from still being in, and both read
        # differently from a position nobody has read yet.
        bits.append(f"bag <b>{money(r['bagUsd'])}</b>" if r["bagUsd"] > 0
                    else "<b>sold out</b>")
    if r.get("pnlUsd") is not None:
        bits.append(f"P&amp;L <b>{signed(r['pnlUsd'])}</b>")
    elif r.get("realisedUsd"):
        bits.append(f"{signed(r['realisedUsd'])} realised")
    if r.get("posSells"):
        bits.append(f"{r['posSells']} sell{'' if r['posSells'] == 1 else 's'}")
    if not bits:
        return ""
    tail = " <i>· last 100 txs</i>" if r.get("posPartial") else ""
    return "▸ " + " · ".join(bits) + tail


def dormant_keyboard(mint: str, missing: int = 0, *, page: int = 1,
                     pages: int = 1) -> dict:
    """Two buttons, and no "go and read it" button among them.

    There was one. It sat under twelve rows of wallet addresses, which is a
    long way to scroll to be told that the thing you asked for needs asking
    for again -- so the reading happens on open instead, and Refresh (which
    re-opens) is what picks up anything a first pass did not reach.
    """
    # Packed rather than paired: "🔄 Refresh (3 left)" is nineteen wide
    # and will not sit beside anything on a phone, so it takes its own
    # row when it has a count and shares one when it does not.
    # The page rides the callback ("a:D:p:2:<mint>", 53 bytes for a 44-char
    # mint), so Refresh re-reads the page being looked at.
    here = f"a:D:p:{page}:{mint}" if page > 1 else f"a:D:{mint}"
    rows = fit_rows([
        {"text": "↩ All tokens", "callback_data": "a:D:-"},
        {"text": "🔄 Refresh" if not missing else f"🔄 Refresh ({missing} left)",
         "callback_data": here}])
    nav = cardkit.pager_row(page, pages, lambda n: f"a:D:p:{n}:{mint}")
    return {"inline_keyboard": ([nav] if nav else []) + rows}


def _left(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds >= 86400:
        return f"{seconds // 86400}d {seconds % 86400 // 3600}h"
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m"
    return f"{max(1, seconds // 60)}m"


# ---------------------------------------------------------------------------
# CARD SYSTEM v3 -- the two watch-alert cards, built with `audit/cardkit.py`.
#
# Owner, 2026-10-10, with screenshots of these cards: "all these alert cards
# aren't looking good, unorganised, poor texting and formatting ... I want
# every one of them to look perfect not scattered, if you gotta add more
# space do it". v2 had made them short, but every line was its own layout --
# a bold badge string, an italic aside, five emoji, the buyer's 44-character
# address, a row of four links and a tracking footer. v3 is one skeleton:
#
#   🟢 <b>BUY $4.2k</b> · $ASTEROID            the event, bold CAPS, 40 wide
#   Proven dormant whale · 5tzFki…uAi9       who (linked to its wallet page)
#   💤 Silent 33d (usually 2h) · verified    the ONE strongest why
#
#   | MC $4.9M · ▲ 9% since you watched      ONE quote of label/value rows,
#   | Liq $332k · 24h ▲ 45%                  at most four, by priority
#   | Worth $312k · first buy
#   | Record +$42.6k verified · strong form
#
#   CA <code>7GCihg…W2hr</code>              the CA, whole, to copy
#   Tx · Dashboard                           italic meta, always last
#
# The buyer's full address is the 📋 Copy wallet button (`alert_keyboard`)
# and the WHO link; the scores, the conviction number and the dormancy
# confidence number are on the dashboard wallet page. Every honesty rule of
# v2 stands: unpriced is never $0, a floor says "at least", "first buy" only
# when verified, and a whale only beside the money it claims.
# ---------------------------------------------------------------------------

#: How many of the judge's reasons the why line carries: ONE (v3). The rest
#: are on the dashboard.
WHY_GLANCE_MAX = 1


def _buy_figure(hit: dict) -> str | None:
    """Line 1's figure: the buy's dollars, "AT LEAST" for a floor (a run of
    clips with one unpriced sums to less than was spent), or None -- no
    figure at all -- when nothing could be priced. Never "$0": a zero is a
    size nobody measured, and the Got row says what the card does know."""
    v = hit.get("buyUsd")
    if not v:
        return None
    return f"AT LEAST {money(v)}" if hit.get("buyUsdIsFloor") else money(v)


def _bought_row(hit: dict) -> str | None:
    """A DETAIL card's `Got 9.87M $X · 0.24% of MC` for a PRICED buy (owner,
    2026-10-28, of a $10k card: "It should contain more info as its a 10k
    buy"): what the wallet received, and the buy against the cap the card
    printed -- a ratio of two dollar figures, never a share of supply,
    which a circulating-supply cap would misstate. Only when the cap fits
    the buy (`cap_fits`, the MC row's own test); an unpriced buy keeps
    `_got_row`."""
    usd, q, mc = hit.get("buyUsd"), hit.get("qty"), hit.get("mcap")
    if not (usd and q) or hit.get("buyUsdIsFloor"):
        return None
    row = cardkit.row("Got", cardkit.qty(q, hit.get("symbol")))
    share = None
    if mc and not hit.get("marketMisread") and cardkit.cap_fits(mc, usd):
        pct = usd / mc * 100
        share = (f"{pct:.2f}% of MC" if pct >= 0.01 else "under 0.01% of MC")
    return _with_tails(row, share)


def _got_row(hit: dict) -> str | None:
    """An unpriced buy's only measure: the quantity it got, never "$0"."""
    if hit.get("buyUsd"):
        return None
    if hit.get("qty"):
        return cardkit.row("Got", cardkit.qty(hit["qty"], hit.get("symbol")),
                           "<i>unpriced</i>")
    return cardkit.row("Got", missing="unpriced")


#: A buy whose tokens were delivered to ANOTHER wallet (owner's report,
#: 2026-10-20, $FTR: DFlow `Swap2WithDestination`; `flows.destination_buy`
#: decides it). The buyer is the wallet that paid; the card must also say
#: where the tokens went, or it reads as the buyer holding them -- and its
#: balance will never show this buy. ONE phrase for the watch card's row and
#: the tracked trade card's line, so the two cannot word it apart.
SENT_TO = "Sent to"


def _sent_row(hit: dict) -> str | None:
    """`Sent to LWP6oA…k9Qz · new holder`: the recipient's short address,
    linked, and what its token account showed before this buy -- "new
    holder" when it had no earlier transaction, a floor ("3+ earlier txs",
    a first page of signatures) when it had some, nothing when unread.
    None for an ordinary buy."""
    to = hit.get("recipient")
    if not to:
        return None
    chain = chains.chain_for(hit.get("mint") or to, hit.get("chain"))
    n = hit.get("recipientPriorTxs")
    tail = "new holder" if n == 0 else (f"{n}+ earlier txs" if n else None)
    return cardkit.row(SENT_TO, cardkit.wallet_link(chain, to), tail)


def sent_to_line(chain, recipient, held_html: str | None = None) -> str | None:
    """The tracked trade card's ✊ line for a buy delivered elsewhere:
    `✊ Sent to LWP6oA…k9Qz`, with what the BUYER itself holds as a tail
    only when its balance was read above zero (`held_html`) -- the bag this
    buy made is the recipient's, so "Holds" alone would be about the wrong
    wallet. None for an ordinary buy."""
    if not recipient:
        return None
    line = f"✊ {esc(SENT_TO)} {cardkit.wallet_link(chain, recipient)}"
    return cardkit.with_tails(line, f"buyer holds {held_html}"
                              if held_html else None)


def _market_rows(hit: dict, vol: bool = False) -> list:
    """The market as one row -- `MC $4.9M · Liq $332k · 24h ▲ 45%` -- or two
    when THIS room has a "since you watched" move of 5% or more.

    The cap is the ENTRY MC, what the market was worth when this wallet
    paid; "$4k in" reads differently at $200k than at $40m. "Since you
    watched" is the room's own mark (`mcapAtWatch`, per chat): the home copy
    never has one, and a move under 5% is not news."""
    t = hit.get("token") or {}
    mc, liq = hit.get("mcap"), t.get("liquidity")
    # A reading whose cap cannot be this token's at this buy is not shown
    # at all -- not its cap, not the liquidity or the 24h move off the same
    # row, and no "since you watched" from it ($Dacity, 2026-10-21: "BUY
    # $1.6k · MC $2.8k · ▼ 100% since you watched · Liq $706k" was a child
    # token's cap). The judge drops such a reading (`marketMisread`); the
    # check here holds any hit that reaches a card without that judge.
    # Worded as what the data shows -- the cap and the buy DISAGREE -- never
    # which side is wrong: the buy can be the mis-sized one (the review). A
    # cap under the floor is said as that, not as a misfit with the buy.
    bad = hit.get("marketMisread") or {}
    if bad or not cardkit.cap_fits(mc, hit.get("buyUsd")):
        cap = bad.get("cap") if isinstance(bad, dict) and bad else mc
        return [cardkit.row("MC", missing=(
            "not shown · does not fit the buy" if cardkit.cap_fits(cap)
            else f"under {money(cardkit.MIN_CREDIBLE_CAP_USD)}, not shown"))]
    day = (f"24h {cardkit.move(t['change24h'])}"
           if t.get("change24h") is not None else None)
    since = None
    started = hit.get("mcapAtWatch")
    if started and mc and cardkit.cap_fits(started):
        delta = (mc / started - 1) * 100
        if abs(delta) >= 5:
            since = f"{cardkit.move(delta)} since you watched"
    value = money(mc) if mc else None
    # A detail card's 24h volume (owner, 2026-10-28, of a $10k card: "It
    # should contain more info"), from the reading the card already has.
    traded = (f"Vol {money(t['volume24h'])}"
              if vol and t.get("volume24h") else None)
    if since and liq:
        return [cardkit.row("MC", value, since, missing="unavailable"),
                _with_tails(cardkit.row("Liq", money(liq), day), traded)]
    tails = [x for x in (f"Liq {money(liq)}" if liq else None, since, day) if x]
    return [_with_tails(cardkit.row("MC", value, *tails[:2], missing="unavailable"),
                        traded)]


def _history_bits(hit: dict) -> list[str]:
    """What the wallet already had in this token, said only when verified.

    Three statements, and only one is a claim about history: 0 prior
    transactions is a first buy; N is "N earlier txs here"; unknown (the
    lookup failed) is nothing at all -- not "first buy", not a hedged one.
    Counting the token account's own history settles it: comparing position
    value read an unpriced wallet as empty and empty as new, and announced a
    wallet with a hundred prior transactions as a first buyer, over and
    over. The exact count when the position was walked back to its first
    transaction, the capped "100+" only when it was not. (What it held
    before is on the dashboard: v3 keeps one tail.)"""
    prior = hit.get("priorTxs")
    if prior:
        pos = hit.get("position") or {}
        exact = ((pos.get("txs") - 1)
                 if (pos.get("txs") and not pos.get("partial")) else None)
        return [f"{exact if exact is not None else f'{prior}+'} earlier txs here"]
    if prior == 0:
        return ["first buy"]
    return []


def _with_tails(row_html: str | None, *tails) -> str | None:
    """A row with each tail added only while it still fits LINE_MAX: a tail
    that would wrap the row onto a second phone line is left for the
    dashboard rather than breaking the panel's one-fact-a-line. A tail may
    be a tuple of ALTERNATIVES, longest first: the first that fits is
    added ("62% of 13 won in 90d", then "61% won")."""
    if not row_html:
        return row_html
    for t in tails:
        for alt in (t if isinstance(t, (tuple, list)) else (t,)):
            if alt and cardkit.width(f"{row_html} · {alt}") <= cardkit.LINE_MAX:
                row_html = f"{row_html} · {alt}"
                break
    return row_html


def _worth_row(hit: dict, read: dict) -> str:
    """Always a worth row -- an absent one is indistinguishable from a card
    that rendered wrong, and it is the field a reader checks first -- with
    the verified history as its tail."""
    if "buyContext" in hit:
        return worth_line(read)
    return _with_tails(worth_line(read), *_history_bits(hit))


def _watch_buy_row(hit: dict) -> str | None:
    context = hit.get("buyContext")
    if context is None:
        return None
    wording = {
        "first": "First token buy on record",
        "no_prior_activity": "No earlier token activity found",
        "add": "DCA · added to its position",
        "reentry": "Re-entry on record",
        "repeat": "Repeat token buy",
        "sent": "Sent to another wallet",
        "unknown": "Earlier token buys unverified",
    }
    kind = context["kind"]
    watched = context.get("watched_buys") or 0
    tails = []
    if context.get("before_watch"):
        tails.append(("pre-watch buy",) if watched else ("bought before watch",))
    if watched:
        tails.append(("first buy seen on watch", "first on watch")
                     if watched == 1 else (f"{watched}+ buys on watch",
                                          f"{watched}+ on watch"))
    short = {"add": "DCA", "first": "First token buy on record",
             "reentry": "Re-entry", "repeat": "Repeat buy"}
    label = short.get(kind, wording[kind]) if tails else wording[kind]
    return _with_tails(cardkit.row("Entry", label), *tails)


def _record_row(verdict: dict | None) -> str | None:
    """A GOOD verdict's realised PnL, in the word its coverage earns:
    "verified" only when the ledger's coverage supports it (`_pnl_verified`),
    else what it covers ("since tracking", "some sells unpriced"); then the
    recent form, because a lifetime figure alone misleads about a wallet in a
    bad quarter. None when nothing was measured -- unknown is not zero -- and
    for every verdict that is not good: a DO NOT FOLLOW card never carries a
    record that reads like an endorsement."""
    v = verdict or {}
    if not _verdict_good(v):
        return None
    amt = cardkit.usd_signed(v.get("realised_usd"))
    if amt is None:
        return None
    form = (f"{str(v['recent_form']).lower()} form"
            if v.get("recent_form") else None)
    if _pnl_verified(v):
        return _with_tails(cardkit.row("Record", amt, qualifier="verified"),
                           form)
    cover = _PNL_COVER_SHORT.get(v.get("coverage_mode") or "",
                                 "coverage not recorded")
    if v.get("realised_state") != "measured":
        cover += ", some sells unpriced"
    return _with_tails(cardkit.row("Record", amt), cover, form)


def _dormancy_line(intel: dict) -> str | None:
    """'💤 Silent 47d (usually 2d) · verified' -- the gap against the
    wallet's OWN rhythm, which is what makes a dormancy claim checkable:
    "silent 14 days" is enormous for one wallet and a Tuesday for another.
    Its own confidence as ONE word -- the assessment's `verdict`, which
    `intel.dormancy.verdict_for` wrote (verified / probable / weak /
    contradicted): ONE vocabulary. This line used its own 70/40 cut
    ("likely"), so the card and the dashboard said different words about
    the same number (owner, 2026-10-21). A check that could not run -- or
    one with too thin a history to judge (`thin_history`: fewer than its
    MIN_GAPS past gaps, or under a week visible) -- says so, "unverified"
    with why, and never reads as a refutation. A gap the check called
    ordinary for this wallet ON EVIDENCE (re-entry, infrequent) is not a
    dormancy claim: it reads "· not dormant for it" under 💡, and the WHO
    line says what the evidence supports."""
    d = (intel or {}).get("dormancy") or {}
    conf = d.get("confidence")
    cls = d.get("classification")
    thin = d.get("thin_history")
    if thin or conf is None or cls == "unknown":
        # Thin history read "Silent 33d · not dormant for it" and the WHO
        # turned Re-entry: missing evidence printed as a finding against a
        # wallet the owner wants "handled with care" (2026-10-21).
        why_ = str(thin or d.get("reason_missing") or "")
        if not why_:
            return None
        lead = "Dormancy unverified · "
        return cardkit.why("dormancy", esc(lead + cardkit.clip(
            why_.split(", so ")[0], cardkit.LINE_MAX - 3 - len(lead))))
    word = d.get("verdict")
    word = str(word) if word and word != "unknown" else None
    if d.get("gap_sec"):
        silent = f"Silent {cardkit.dur(d['gap_sec'])}"
        median = (d.get("stats") or {}).get("median_gap_sec")
        if median:
            silent += f" (usually {cardkit.dur(median)})"
    else:
        silent = "Dormant"
    if cls not in (None, "dormant"):
        # Refuted, and said rather than hidden -- but not under 💤: the gap
        # is ordinary FOR THIS WALLET, and the WHO line says what it is.
        return cardkit.why("reason", esc(f"{silent} · not dormant for it"))
    return cardkit.why("dormancy", esc(f"{silent} · {word}" if word else silent))


def _conviction_line(intel: dict) -> str | None:
    """'💡 Heavy accumulation · high conviction' -- what the add was and how
    much it commits, in words (a big add from a huge bag is low conviction,
    most of a small wallet is high; the score is on the dashboard). None
    when unmeasured: absence makes no claim."""
    c = (intel or {}).get("conviction") or {}
    if c.get("score") is None:
        return None
    # The intel vocabulary in card words: "DCA / ADD" read as a category
    # label, not a sentence, and a bare "ADD" repeats line 1's tag.
    name = cardkit.sentence(c.get("headline"))
    what = {"DCA / add": "DCA top-up", "Add": "Top-up"}.get(name, name) or "Top-up"
    band = (c.get("band") or "").lower()
    text = what + (f" · {band} conviction" if band else "")
    return cardkit.why("reason", esc(cardkit.clip(text, cardkit.LINE_MAX - 3)))


def _why_glance(hit: dict) -> str | None:
    """The judge's top reason as ONE line. The size reason ("wallet holds
    $...") says what the worth row and the badge already said, so it goes, as
    does "silent for N days" (the WHO line's "dormant") -- unless it is the
    ONLY reason, when dropping it would leave the card not
    saying why it fired. None when there are none: never a made-up reason.
    Clipped at a word to fit a phone line (the full list is on the
    dashboard); a reason is plain text, so a clip can never cut a tag."""
    reasons = hit.get("reasons") or []
    # "silent for N days" is what the WHO line's "dormant" (and the 💤 line,
    # when the check ran) already says: the next reason is the news.
    why_ = [r for r in reasons
            if not r.startswith(("wallet holds $", "silent for"))] or reasons
    if not why_:
        return None
    text = " · ".join(why_[:WHY_GLANCE_MAX])
    text = text[:1].upper() + text[1:]
    return cardkit.why("reason", esc(cardkit.clip(text, cardkit.LINE_MAX - 3)))


def _do_not_follow_line(v: dict) -> str:
    """'⛔ Do not follow · deteriorating' (section 25): one line, and the
    alert still goes. The finding's label, not its paragraph -- the full
    reason is on the wallet page."""
    reason = str(v.get("follow_why") or "").strip()
    label = reason.split(":", 1)[0].strip() if reason else ""
    text = "Do not follow" + (f" · {label}" if label else "")
    return cardkit.why("caution", esc(cardkit.clip(text, cardkit.LINE_MAX - 3)))


def _why_line(hit: dict, intel: dict, verdict: dict | None,
              conviction: bool = False) -> str | None:
    """The single strongest WHY. A DO NOT FOLLOW found on the record or the
    address takes the line (section 25: one line, the alert still goes); a
    scam flag is a caution, never a kind; then a top-up's conviction, then
    the dormancy check, then the judge's own top reason -- never a made-up
    one."""
    if _follow_finding(verdict):
        return _do_not_follow_line(verdict or {})
    if "scam" in (hit.get("labels") or []):
        return cardkit.why("caution", "Flagged as a scam wallet")
    if conviction and (line := _conviction_line(intel)):
        return line
    return _dormancy_line(intel) or _why_glance(hit)


def _trim_rows(rows: list, drop_order: tuple) -> list[str]:
    """At most PANEL_ROWS rows: `rows` is [(key, row)] in display order, and
    the keys in `drop_order` go first, lowest priority first."""
    keep = [(k, r) for k, r in rows if r]
    for key in drop_order:
        if len(keep) <= cardkit.PANEL_ROWS:
            break
        keep = [(k, r) for k, r in keep if k != key]
    return [r for _, r in keep[:cardkit.PANEL_ROWS]]


def dashboard_wallet_url(base, chain, wallet) -> str | None:
    """The dashboard wallet page for an alert's buyer, or None. `base` is
    `config.PUBLIC_URL`, handed in by the caller: audit/ does not import
    config."""
    if not (base and wallet):
        return None
    return (f"{str(base).rstrip('/')}/admin/wallets/"
            f"{chains.chain_for(wallet, chain)}/{wallet}")


def _watch_meta(hit: dict) -> str | None:
    """Tx · Dashboard (· the chain when it is not Solana), per chain: a Base
    alert offering Solscan was a dead link on a correct card."""
    return cardkit.meta(chain=chains.chain_for(hit.get("mint"), hit.get("chain")),
                        tx=hit.get("sig"),
                        dashboard=hit.get("dashboardUrl"))


def _good_word(verdict: dict | None) -> str | None:
    """The stored GOOD verdict's word ("Proven"), only when it is good: its
    trader quality when that is CONSISTENT+, else -- for a wallet on the
    good roster by its lifetime or the quiet route (`_roster_good`) -- its
    LIFETIME word, the record it is good on ("Consistent dormant wallet"
    for a lifetime CONSISTENT dormant that woke). Never the trader quality
    of a roster wallet: "Promising" is not why it is good."""
    if _verdict_good(verdict):
        return str(verdict["trader_quality"]).capitalize()
    if _roster_good(verdict):
        return str(verdict["lifetime_quality"]).capitalize()
    return None


# ---------------------------------------------------------------------------
# SIZE-TIERED WATCH CARDS (owner, 2026-10-21: "the alerts which I get on
# telegram, the cards. They are so small. so meaning less. If a wallet aped
# 1k, it should pop a decent alert with decent history ... if its 1k-5k, a
# lot detailed, if its 5k+ ... detailed analysis of that alert and
# simultaneosly use the wallet intellligence to judge if that wallet is good
# potential wallet etc. even if it has less trading history. I want my
# dormant wallets to be handled with care.")
#
# Under $1k the watch card is exactly the v3 card above. From $1k -- and
# for ANY first buy the judge called dormant -- it is a DETAIL card: the
# same TOP and PANEL (market and money; the record moves into the box
# below, beside its win rate), then a "Wallet" box of what the enrichment
# already read and the card never printed (the dormancy evidence, the
# stored record and form, our earlier calls on it, its age), at $5k a
# "Signals" box (linked wallets, early in winners), and ONE 🧭 line: the potential verdict
# (`services/wallet_potential`, carried in the payload). Every row is only
# a value that is KNOWN -- unknown is left out, never "0" -- and every row
# is bounded before it is built (`_with_tails`), so `fit` never reaches
# the CA.
# ---------------------------------------------------------------------------

_DORMANT_LABELS = ("dormant_7d", "dormant_10d")
#: The card sizes that are DETAIL cards.
DETAIL_TIERS = ("detailed", "full", "major")


def watch_tier(hit: dict) -> str:
    """How much card a watch alert earns: `cardkit.size_tier`, the ONE size
    decider, over the buy's own dollars -- unpriced or a floor is compact
    ("at least $X" is not $X). A FIRST buy the judge labelled dormant is at
    least "detailed" ("I want my dormant wallets to be handled with care"); a
    top-up carries no dormancy of its own (`watch._note` has no gap -- its
    first buy's card said it), so its size alone decides. Read by this card
    AND by `ai.enrich.watch_size`, which pays for a big card's reads only
    when this says so -- one decision, two readers, no second threshold."""
    labels = hit.get("labels") or []
    dormant = (hit.get("kind") != "dca"
               and any(l in _DORMANT_LABELS for l in labels))
    return cardkit.size_tier(hit.get("buyUsd"),
                             floor=bool(hit.get("buyUsdIsFloor")),
                             dormant=dormant)


def _wallet_age_words(seconds) -> str | None:
    """"33d" / "2.4y": how long a wallet has existed, in the unit a person
    would say (a year and up in years)."""
    if seconds is None or seconds < 0:
        return None
    if seconds >= 365 * 86400:
        y = seconds / (365 * 86400)
        return f"{y:.0f}y" if y >= 10 else f"{y:.1f}y".replace(".0y", "y")
    return cardkit.dur(seconds)


def _age_row(hit: dict) -> str | None:
    """`Age 2.4y · 412 txs`: since its first transaction, at this buy, with
    the count it had. Both are FLOORS unless the history walk reached the
    wallet's first transaction (`txCountExact` True): a capped walk's
    `firstTxTs` is only the oldest one seen, so the age is "at least" and
    so is the count. None when the history was not read (unknown is not
    new)."""
    first, ts = hit.get("firstTxTs"), hit.get("ts")
    if hit.get("historyUnknown") or not first or not ts:
        return None
    age = _wallet_age_words(int(ts) - int(first))
    if not age:
        return None
    exact = hit.get("txCountExact") is True
    n = hit.get("txCount")
    txs = None
    if isinstance(n, (int, float)) and n > 0:
        txs = (f"{int(n):,} tx{'' if n == 1 else 's'}"
               if exact else f"{int(n):,}+ txs")
    return _with_tails(cardkit.row("Age", esc(age if exact
                                              else f"at least {age}")),
                       esc(txs) if txs else None)


def _activity_row(hit: dict, intel: dict, dormancy_shown: bool) -> str | None:
    """A dormant buyer's lead row (spec 5, "handled with care").

    A top-up says where its dormancy is -- its FIRST buy's card -- and never
    re-derives one (`watch._note` carries no gap). A first buy says what the
    top line does not: the times RayTrack saw it wake before (`past`,
    DISTINCT watch events, never rooms), its longest earlier quiet and how
    many active sessions its history shows. When the top line is NOT the
    dormancy line (a DO NOT FOLLOW or a scam flag took it), this row
    carries the gap, its usual and the check's own word instead. Nothing
    here comes from `trades_in_gap`: it counts RECORDED trades only, and
    "no trades during the gap" is not a thing the store can say."""
    if hit.get("kind") == "dca":
        return cardkit.row("Activity", "top-up",
                           "dormancy: see its first alert")
    d = intel.get("dormancy") or {}
    st = d.get("stats") or {}
    past = intel.get("past") or {}
    if not dormancy_shown and d.get("gap_sec"):
        word = d.get("verdict")
        word = ("unverified" if d.get("thin_history") or not word
                or word == "unknown" else str(word))
        usual = st.get("median_gap_sec")
        return _with_tails(
            cardkit.row("Activity", f"silent {esc(cardkit.dur(d['gap_sec']))}"),
            f"usually {esc(cardkit.dur(usual))}" if usual else None,
            esc(word))
    woke = int(past.get("wakeups") or 0)
    sessions = st.get("episodes")
    # The longest gap BEFORE this silence (`dormancy.longest_before`), never
    # `stats.max_gap_sec`: that counts the current one, and "💤 Silent 41d
    # · verified" over "longest gap 40d" told the reader it had been this
    # quiet before (the review, 2026-10-21).
    longest = d.get("prior_max_gap_sec")
    gap = (f"longest earlier gap {esc(cardkit.dur(longest))}" if longest
           else None)
    seen = (f"{int(sessions)} active spell{'' if sessions == 1 else 's'} seen"
            if sessions else None)
    if woke > 0:
        # Our own alerts whose check said DORMANT (`repo.wallet_past`): the
        # times RayTrack saw it wake, never the times it was carded in rooms.
        last = past.get("last_wakeup_at")
        return _with_tails(
            cardkit.row("Activity", f"woke {woke}x before"),
            f"last {esc(cardkit.day(last))}" if last else None, gap)
    if longest:
        return _with_tails(cardkit.row("Activity", gap), seen)
    if seen:
        return cardkit.row("Activity", seen)
    return None


def _detail_record_row(hit: dict, v: dict) -> str | None:
    """The wallet's record on a DETAIL card: the STORED verdict's realised
    with the word its coverage earns (`_pnl_verified`, as the panel's row)
    and its lifetime win rate WITH its sample; for any verdict, not only a
    good one -- the 🧭 line beneath names what it adds up to. With no stored
    figure, the 30-day record the judge read (GMGN on Solana, chain-built
    on EVM), labelled as that -- never merged into ours. A record read that
    failed (`statsKnown` False) prints nothing: a failed lookup is not a
    finding.

    A vetoed record (a DO NOT FOLLOW finding, or POOR) shows a LOSS but
    never a profit: "+$42.6k verified" under "⛔ Do not follow" reads like
    an endorsement -- the compact card's own rule (`_record_row`), kept on
    the bigger card. The 🧭 line says why it is poor."""
    vetoed = _follow_finding(v) or "POOR" in (v.get("concerns") or [])

    def endorses(x) -> bool:
        try:
            return vetoed and float(x) > 0
        except (TypeError, ValueError):
            return False
    amt = cardkit.usd_signed(v.get("realised_usd"))
    if amt is not None and endorses(v.get("realised_usd")):
        return None
    if amt is not None:
        if _pnl_verified(v):
            row = cardkit.row("Record", amt, qualifier="verified")
            cover = None
        else:
            row = cardkit.row("Record", amt)
            cover = _PNL_COVER_SHORT.get(v.get("coverage_mode") or "",
                                         "coverage not recorded")
            if v.get("realised_state") != "measured":
                cover += ", some sells unpriced"
        win = _won(v.get("win_rate_pct"), v.get("graded_positions"))
        return _with_tails(row, win, esc(cover) if cover else None)
    if hit.get("kind") == "dca":
        return None
    g = hit.get("gmgn") or {}
    if not g or g.get("statsKnown") is False:
        return None
    amt = cardkit.usd_signed(g.get("realisedUsd"))
    if amt is None or endorses(g.get("realisedUsd")):
        return None
    on_solana = chains.chain_for(hit.get("mint") or hit.get("owner"),
                                 hit.get("chain")) == "solana"
    # The rate's OWN sample: a chain-built record (`evm_record`) is wins over
    # its CLOSED trades, while `tokens` counts the open ones too -- "62% of
    # 22 won" was 5 of 8 closed (the review, 2026-10-21). GMGN's rate is
    # over its tokens, so `tokens` stays its sample.
    win = _won(g.get("winRate"), g.get("closed") if g.get("closed")
               is not None else g.get("tokens"))
    return _with_tails(cardkit.row("Record", amt, qualifier="in 30d"),
                       "GMGN" if on_solana else "chain-built", win)


_FORM_WORDS = ("STRONG", "GOOD", "FLAT", "WEAK", "QUIET")


def _won(rate, n) -> str | None:
    """"62% of 13 won": a win rate WITH its sample, or nothing. There is no
    bare "62% won" fallback: one row under "Record ... 58% of 31 won" it
    read as a second lifetime rate with no sample (the review, 2026-10-21),
    so a row too narrow for the sample drops the rate whole."""
    try:
        return (f"{float(rate):.0f}% of {int(n)} won"
                if rate is not None and n else None)
    except (TypeError, ValueError):
        return None


def _form_row(v: dict) -> str | None:
    """`Form strong in 90d · 62% of 13 won · lifetime proven`: the recent
    form, ITS 90-day rate beside it (after the lifetime word it read as a
    lifetime rate -- the review), then the lifetime ladder, because either
    alone misleads (a proven wallet in a bad quarter, a promising one in a
    hot streak). Only stored words; an unread form says nothing."""
    rf, lq = v.get("recent_form"), v.get("lifetime_quality")
    life = (f"lifetime {str(lq).lower().replace('_', ' ')}" if lq else None)
    if rf in _FORM_WORDS:
        win = _won(v.get("win_rate_90d_pct"), v.get("graded_90d"))
        return _with_tails(cardkit.row("Form", f"{rf.lower()} in 90d"),
                           win, esc(life) if life else None)
    if life and lq:
        # No recent form: the lifetime word under its own label. "Form
        # lifetime unproven" read as a form (owner, 2026-10-28: "improper
        # formatting of this alert").
        return cardkit.row("Lifetime", esc(str(lq).lower().replace("_", " ")))
    return None


def _calls_row(intel: dict) -> str | None:
    """Our calls on this wallet. Its TRACKED entries when it has any
    (`calls_line` from `services/wallet_potential`, riding in the payload:
    "12 tracked buys · 5 reached 2x · median peak 1.8x"); else the tokens
    we ALERTED it on before (`past`, one per token, never per room) and how
    each ran after -- the best SAMPLED reading, so "hit 2x" is what a sample
    saw, out of the MEASURED ones. Unmeasured is said, never counted as a
    miss; none before is left unsaid (alerts are a record of ours, not its
    life)."""
    line = intel.get("calls_line")
    if line:
        parts = [p for p in str(line).split(" · ") if p]
        return _with_tails(cardkit.row("Calls", esc(parts[0])),
                           *[esc(p) for p in parts[1:]])
    past = intel.get("past") or {}
    n = int(past.get("events") or 0)
    if n < 1:
        return None
    value = f"alerted on {n} token{'' if n == 1 else 's'}"
    measured = int(past.get("measured") or 0)
    if not measured:
        return _with_tails(cardkit.row("Calls", value), "not measured yet")
    hits = int(past.get("hit_2x") or 0)
    best = past.get("best_pct")
    return _with_tails(cardkit.row("Calls", value),
                       f"{hits} hit 2x" if measured == n
                       else f"{hits} of {measured} hit 2x",
                       f"best {esc(cardkit.move(best))}" if best is not None
                       else None)


def _wallet_section(hit: dict, intel: dict, dormancy_shown: bool) -> str | None:
    """The DETAIL card's "Wallet" box: at most five KNOWN rows, the
    dormancy first for a dormant buyer (spec 5) and the age first for a
    fresh one, then the record, the form, our calls, and the age."""
    v = intel.get("verdict") or {}
    labels = hit.get("labels") or []
    lead = []
    if any(l in _DORMANT_LABELS for l in labels):
        lead.append(_activity_row(hit, intel, dormancy_shown))
    fresh_first = "fresh" in labels
    if fresh_first:
        lead.append(_age_row(hit))
    return cardkit.detail_section(
        "Wallet", *lead, _detail_record_row(hit, v), _form_row(v),
        _calls_row(intel), None if fresh_first else _age_row(hit))


#: How many related wallets `intel.connections.for_wallet` hands a card (its
#: `limit`); render.py may not import intel, so the number travels here.
_LINKED_SHOWN = 5


def _signals_section(intel: dict, chain=None, now=None) -> str | None:
    """The FULL card's "Signals" box ($5k+): the wallets it is linked to
    (possible / likely / strong -- never "same owner") and the excavated
    winners it was early in. Each only when stored; none known, no box."""
    conn = intel.get("connections") or {}
    rows = []
    related = conn.get("related") or []
    if related:
        # The count from BEFORE `for_wallet` cut its list to five
        # (`found_total`): "Linked 5 wallets" off the five rows it was
        # handed was a floor said as a total (the review, 2026-10-21). An
        # answer without it is a floor once the list is full: "5+".
        total = conn.get("found_total")
        if isinstance(total, int) and total >= len(related):
            value = f"{total} wallet{'' if total == 1 else 's'}"
            strong = int(conn.get("strong_total") or 0)
        else:
            n = len(related)
            full = n >= _LINKED_SHOWN
            value = (f"{n}+ wallets" if full
                     else f"{n} wallet{'' if n == 1 else 's'}")
            # Over a cut list a strong count is a floor too: unsaid.
            strong = 0 if full else sum(1 for r in related
                                        if r.get("level") == "strong")
        rows.append(_with_tails(cardkit.row("Linked", value),
                                f"{strong} strong" if strong else None))
    early = int((intel.get("past") or {}).get("early_winners") or 0)
    if early > 0:
        rows.append(cardkit.row("Early", f"buyer in {early} winner"
                                         f"{'' if early == 1 else 's'}"))
    return cardkit.detail_section("Signals", *rows)


def _potential_line(intel: dict, said: str = "") -> str | None:
    """The ONE 🧭 line: the potential verdict the enrichment computed
    (`services/wallet_potential.potential`, pure, from stored rows only),
    its reason's parts kept only while the line fits a phone line -- less
    any part the boxes above (`said`, their visible text) already print.
    None when it was not computed (no store, or the verdict read failed)."""
    p = intel.get("potential") or {}
    reason = p.get("reason")
    if reason and said:
        # The box above already printed it: "+$42.6k realised" under
        # "Record +$42.6k verified" is the same fact twice, and the line has
        # room for one more -- "proven before it went quiet".
        reason = " · ".join(x for x in str(reason).split(" · ")
                            if x and not _already_said(x, said)) or None
    return cardkit.verdict_line(p.get("word"), reason,
                                limit=cardkit.LINE_MAX)


def _already_said(part: str, said: str) -> bool:
    """Is this reason part on the card already -- a phrase of two or more
    words verbatim (any case: "early buyer in 2 winners" under "Early
    buyer in 2 winners"), or its money figure ("+$42.6k realised" beside a
    Record row of +$42.6k)? A single word ("consistent") is a label, not a
    fact restated, and stays."""
    if " " in part.strip() and part.lower() in said.lower():
        return True
    lead = part.split(" ", 1)[0]
    return lead[:1] in ("+", "−", "$") and "$" in lead and lead in said


def _watch_foot(hit: dict, addr: str | None) -> list:
    """Every watch card's FOOT: the CA whole, the BUYER whole, the meta.

    The buyer's `Wallet <code>{full}</code>` line (owner, 2026-10-21, on a
    watch card: "Cant even copy buyers address but only meme ca"): the 📋
    Copy wallet button's `copy_text` does nothing on some Telegram clients,
    while a <code> line copies on every one -- the CA always did. The button
    stays; this is the copy that always works. `cardkit.violations` lets
    exactly this one foot line ride outside the line and character budgets
    (`_foot_wallet`), and S7 checks it is the buyer's."""
    return [cardkit.ca(hit.get("mint")), cardkit.wallet_line(addr),
            _watch_meta(hit)]


def _fresh_wallet_snapshot(hit: dict) -> str | None:
    if "fresh" not in (hit.get("labels") or []):
        return None
    if "stableUsd" not in hit and hit.get("buyContext") is None:
        return None

    read = _worth.reading(hit, hit.get("position"), hit.get("symbol"))
    notable = "Notable holder" if is_notable(hit, DEFAULTS) else None
    if notable and hit.get("freshAtFirstAlert"):
        notable = "Notable at first alert"
    if read["kind"] == "exact":
        worth = cardkit.row("Worth", money(read["usd"]), qualifier="in priced assets")
    else:
        worth = worth_line(read)
    rows = [_with_tails(worth, notable)]
    stable = hit.get("stableUsd")
    if stable is not None and stable > 0:
        rows.append(cardkit.row("Stablecoins", money(stable)))
    positions = sorted(
        (p for p in hit.get("positions") or [] if (p.get("usd") or 0) > 0),
        key=lambda p: p["usd"], reverse=True,
    )[:5]
    holdings = [f"{esc(_re.sub(r'[^\w.\-]', '', str(p.get('symbol') or ''))[:10] or 'Unknown')} "
                f"{money(p['usd'])}" for p in positions]
    rows.extend(cardkit.row("Holds", " · ".join(holdings[i:i + 2]))
                for i in range(0, len(holdings), 2))
    return cardkit.detail_section("Portfolio", *rows)


def _detail_card(head_html: str, top: list, rows: list, hit: dict,
                 intel: dict, tier: str, addr: str | None,
                 dormancy_shown: bool, name: str, snapshot: str | None = None) -> str:
    """A DETAIL watch card (owner, 2026-10-21): the TOP and PANEL the
    compact card has, the "Wallet" box, at $5k+ the "Signals" box, the ONE
    🧭 potential line, the FOOT. Every box is bounded before it is built
    (`detail_section`, `_with_tails`) and `cardkit.card` sheds the last box
    whole before `fit` could reach the CA."""
    sections = [snapshot or _wallet_section(hit, intel, dormancy_shown)]
    if cardkit.tier_at_least(tier, "full"):
        sections.append(_signals_section(
            intel, chains.chain_for(hit.get("mint") or addr, hit.get("chain")),
            hit.get("ts")))
    sections = [s for s in sections if s]
    # The top's why line counts as said too: "⛔ Do not follow · poor"
    # over "🧭 Poor record — inconsistent" said the verdict twice.
    said = cardkit.visible("\n".join([*(x for x in top if x), *sections, *rows]))
    return cardkit.card(
        head_html, top=top, panel_html=cardkit.panel(*rows),
        sections=sections,
        verdict_html=_potential_line(intel, said),
        foot=_watch_foot(hit, addr), budget=cardkit.DETAIL, name=name)


def watch_alert(hit: dict) -> str:
    """One buyer, worth interrupting a group for (CARD SYSTEM v3, above):
    the buy and its size, who bought, the one reason this buy passed the
    filter when the hundred around it did not, then the numbers in one box.
    An alert that does not say why it fired trains people to ignore it; one
    that says everything is not read at all.
    """
    addr = hit.get("owner") or hit.get("address")
    chain = chains.chain_for(hit.get("mint") or addr, hit.get("chain"))
    # A whale badge is a claim about money, so it stands exactly as long as the
    # card can show money (`hit_tiers`, below).
    read = _worth.reading(hit, hit.get("position"), hit.get("symbol"))
    # The WHO follows the EVIDENCE, not the label: a dormant label whose
    # historical check says the gap is ordinary FOR THIS WALLET must not say
    # dormant. The alert still fires and the judge is untouched. ONE rule
    # (`hit_tiers`), read by the dashboard's Pulse too.
    intel = hit.get("intel") or {}
    tiers = hit_tiers(hit, topup=False)
    verdict = intel.get("verdict") or None
    shown = read["kind"] in ("exact", "floor")
    phrase = cardkit.subject(badges=tiers, verdict_word=_good_word(verdict),
                             money_shown=shown)
    # How much card this buy earns (owner, 2026-10-21): under $1k the v3
    # card exactly; $1k+ or a dormant first buy, a DETAIL card -- whose
    # record moves into its "Wallet" box beside its win rate.
    tier = watch_tier(hit)
    detail = tier in DETAIL_TIERS
    snapshot = _fresh_wallet_snapshot(hit)
    entry = _watch_buy_row(hit)
    rows = _trim_rows(
        [("entry", entry),
         *(("mc" if i == 0 else "liq", r)
           for i, r in enumerate(_market_rows(hit, vol=detail))),
         ("got", _got_row(hit)),
         ("bought", _bought_row(hit) if detail else None),
         ("sent", _sent_row(hit)),
         ("holds", _holds_row(hit, {})[0]
          if hit.get("buyContext") and (hit.get("position") or {}).get("openUsd")
          is not None and not (hit.get("position") or {}).get("partial") else None),
         ("worth", None if snapshot and (entry or hit.get("mcap")) else _worth_row(hit, read)),
         ("record", None if detail and not snapshot else _record_row(verdict))],
        ("bought", "liq", "record", "got"))
    # $10k+: line 1 says BIG BUY (owner, 2026-10-28: "above 10k even
    # better"); the chart rides as the message's preview (`app._big_chart`).
    head = cardkit.head("buy", _buy_figure(hit), chain=chain,
                        mint=hit.get("mint"), symbol=hit.get("symbol"),
                        tag=cardkit.BIG_BUY if tier == "major" else None)
    why_line = _why_line(hit, intel, verdict)
    top = [cardkit.who(chain=chain, wallet=addr, name=nickname(addr),
                       phrase=phrase, money_shown=shown), why_line]
    if detail:
        shown_dormancy = bool(why_line) and why_line == _dormancy_line(intel)
        return _detail_card(head, top, rows, hit, intel, tier, addr,
                            shown_dormancy, "watch_alert", snapshot)
    return cardkit.card(
        head, top=top, panel_html=cardkit.panel(*rows), sections=[snapshot],
        foot=_watch_foot(hit, addr), budget=cardkit.DETAIL if snapshot else cardkit.ALERT,
        name="watch_alert")


def _holds_row(hit: dict, intel: dict) -> tuple[str | None, bool]:
    """A top-up's position fact, and whether it shows the wallet's WORTH:
    what the add did to the bag (`Holds $12.9k · was $12.3k, ▲ 4.5%`) when
    the conviction metrics ran; the walked position's open value without
    them; the wallet's worth with neither.

    The flag is the money a "whale" word may stand beside, so it is True
    only on the worth branch, and only for a figure ('exact' or 'floor'). A
    position is not worth: "Dormant whale" over "Holds $12.9k" claimed a
    $100k+ wallet on a card whose only money was a $12.9k bag.

    A top-up re-reads no worth; it carries the first buy's cached reading
    (`watch._note`) while that is fresh. Expired, the payload has no worth
    keys at all, and "could not be read just now" would report a failed read
    that never happened -- so it says it was not re-read instead."""
    m = ((intel or {}).get("conviction") or {}).get("metrics") or {}
    if m.get("position_usd") is not None:
        was = []
        if m.get("previous_position_usd") is not None:
            was.append(f"was {money(m['previous_position_usd'])}")
        if m.get("position_change_pct") is not None:
            was.append(cardkit.move(m["position_change_pct"]))
        return (cardkit.row("Holds", money(m["position_usd"]),
                            ", ".join(was) or None), False)
    p = hit.get("position") or {}
    if (p.get("buys") or p.get("sells")) and p.get("openUsd") is not None:
        return cardkit.row("Holds", money(p["openUsd"])), False
    read = _worth.reading(hit, hit.get("position"), hit.get("symbol"))
    if read["kind"] == "unknown" and not ("usdKnown" in hit
                                          or hit.get("priceError")):
        return cardkit.row("Worth", missing="not re-read for a top-up"), False
    return worth_line(read), read["kind"] in ("exact", "floor")


def _buys_row(hit: dict, intel: dict) -> str | None:
    """'Buys 37 · 2 summed here · 3 sells': six buys and no sells is
    accumulation, six buys and five sells is a wallet trading, and a card
    that only counts prints the same "6" for both. "at least" when the
    history walk hit its ceiling; "summed here" when one alert covers
    several buys inside the quiet window (they are summed, not dropped).

    Without a walked position the count is `nth`: the buys THIS watch saw
    since it first judged the wallet -- not earlier trades, not adds under
    the top-up floor. Printed bare it read as the wallet's total, the thing
    the same label means from a walk; "at least" is what the watch knows."""
    m = ((intel or {}).get("conviction") or {}).get("metrics") or {}
    p = hit.get("position") or {}
    if m.get("buys") is not None:
        n, floor, sells = m["buys"], m.get("partial_history"), m.get("sells") or 0
    elif p.get("buys") or p.get("sells"):
        n, floor, sells = p.get("buys") or 0, p.get("partial"), p.get("sells") or 0
    else:
        n, floor, sells = hit.get("nth"), True, None
    if n is None:
        return None
    tails = []
    if (hit.get("buys") or 1) > 1:
        tails.append(f"{hit['buys']} summed here")
    if sells is not None:
        tails.append("no sells" if not sells
                     else f"{sells} sell{'' if sells == 1 else 's'}")
    return cardkit.row("Buys", f"at least {n}" if floor else str(n), *tails)


def watch_dca(hit: dict) -> str:
    """A wallet adding to a position already reported (CARD SYSTEM v3): the
    add and its size, who, the kind of add and its conviction in words, then
    what the add did to the bag and the buy/sell counts. With no enrichment
    it is still the whole card: the event, the market, the position and the
    CA, with the buyer one tap away (📋 Copy wallet).
    """
    intel = hit.get("intel") or {}
    chain = chains.chain_for(hit.get("mint") or hit.get("owner"), hit.get("chain"))
    addr = hit.get("owner")
    # The badge is a claim about money, gated exactly as on the first-buy
    # card, and the WHO follows the first buy's own dormancy check -- both
    # in `hit_tiers` (the ONE rule; the Pulse reads it too).
    tiers = hit_tiers(hit, topup=True)
    if hit.get("freshAtFirstAlert") and hit.get("buyContext"):
        tiers = [tier for tier in tiers if tier != "fresh"]
    verdict = intel.get("verdict") or None
    holds, shown = _holds_row(hit, intel)
    phrase = cardkit.subject(badges=tiers, verdict_word=_good_word(verdict),
                             money_shown=shown)
    # A top-up's size alone decides its card (`watch_tier`: it carries no
    # dormancy of its own -- its first buy's card said it).
    tier = watch_tier(hit)
    detail = tier in DETAIL_TIERS
    snapshot = _fresh_wallet_snapshot(hit)
    entry = _watch_buy_row(hit)
    if snapshot and (entry or hit.get("mcap")) and not cardkit.visible(holds or "").startswith("Holds "):
        holds = None
    rows = _trim_rows(
        [("entry", entry),
         *(("mc" if i == 0 else "liq", r)
           for i, r in enumerate(_market_rows(hit))),
         ("got", _got_row(hit)), ("sent", _sent_row(hit)), ("holds", holds),
         ("buys", _buys_row(hit, intel)),
         ("record", None if detail and not snapshot else _record_row(verdict))],
        ("liq", "record", "buys", "got"))
    buy_kind = (hit.get("buyContext") or {}).get("kind")
    head = cardkit.head("add" if buy_kind in (None, "add") else "buy",
                        _buy_figure(hit), chain=chain,
                        mint=hit.get("mint"), symbol=hit.get("symbol"))
    top = [cardkit.who(chain=chain, wallet=addr, name=nickname(addr),
                       phrase=phrase, money_shown=shown),
           ("<i>Wallet was fresh at its first alert</i>"
            if hit.get("freshAtFirstAlert") and hit.get("buyContext")
            else _why_line(hit, intel, verdict, conviction=True))]
    if detail:
        return _detail_card(head, top, rows, hit, intel, tier, addr, False,
                            "watch_dca", snapshot)
    return cardkit.card(
        head, top=top, panel_html=cardkit.panel(*rows), sections=[snapshot],
        foot=_watch_foot(hit, addr), budget=cardkit.DETAIL if snapshot else cardkit.ALERT,
        name="watch_dca")


def alert_card(hit: dict) -> str:
    """The card for what judge() returned: a top-up (`kind` "dca") gets
    `watch_dca`, anything else the first-buy card.

    ONE place decides, because two rooms render the same hit: the room
    watching the token (`app._watch_card`) and the home room's copy
    (`ops.cards.wallet_alert`). The home copy used to be a skeleton of its
    own -- "[REPEAT BUYING]", a size, "whale, arb", a bare address -- and
    was reported as "context isn't clear ... looks so bland" beside the
    card this function draws."""
    return watch_dca(hit) if hit.get("kind") == "dca" else watch_alert(hit)


# The bar drawn between sections of the non-alert cards. One string, so a
# card cannot end up with three different rules in it.
RULE = "━━━━━━━━━━━━━━"


# ---------------------------------------------------------------------------
# The wallet's stored quality verdict on its alert (section 46).
#
# The verdict arrives in the payload (`intel["verdict"]` for a watch alert,
# an argument for a tracked wallet's buy/sell), read from
# `data.wallet_verdicts` in one primary-key lookup; the wallet-alpha clock
# built it off the alert path. This file never decides quality: it only
# chooses words for what `services/wallet_quality` already decided.
#
# THREE RULES:
#   * No verdict -> nothing changes. A quality word for a wallet nobody
#     assessed is a claim from no data.
#   * Only a GOOD trader quality names the event. UNPROVEN and PROMISING are
#     verdicts, but "PROMISING WALLET BUY" on every five-trade wallet is the
#     spam that gets a group muted; they stay off the alert (the
#     dashboard wallet page has them).
#   * Characteristics never imply quality. DORMANT here is the alert's own
#     dormancy badge (after the historical check), and it only says WHEN the
#     wallet woke -- "GOOD" comes from trader_quality, or from the GOOD
#     ROSTER's membership (`roster_label`, joined into the verdict by its
#     one read) for a wallet good by its lifetime or the quiet route, said
#     in its LIFETIME word -- so a dormant wallet with a poor record is
#     never called good, and a whale is not good for being a whale.
#   * DO NOT FOLLOW (section 25) found on the record or the address earns
#     the alert's why line and vetoes a good name; the thin-data kind is
#     "not yet" on /wallet and never on an alert. Neither ever holds an
#     alert back.
# ---------------------------------------------------------------------------

_GOOD_QUALITY = ("CONSISTENT", "PROVEN", "EXCEPTIONAL")

#: The DO NOT FOLLOW bases that earn the alert's why line: a finding about
#: the RECORD (poor, inconsistent, deteriorating, one-hit) or about the
#: ADDRESS (infrastructure, not a trader). The thin-data kind
#: (`insufficient_evidence`) stays off the alert and reads "not yet" where
#: it is shown: it is most alerted wallets, and a caution on every card is a
#: caution nobody reads -- and missing history is not a bad record.
_FOLLOW_GLANCE_BASES = ("bad_record", "not_a_trader")


def _follow_finding(v: dict | None) -> bool:
    v = v or {}
    return (v.get("follow_state") == "DO_NOT_FOLLOW"
            and v.get("follow_basis") in _FOLLOW_GLANCE_BASES)


def _verdict_good(v: dict | None) -> bool:
    v = v or {}
    # POOR vetoes even a good rung: the ladder and the concerns are separate
    # verdicts, and a card naming a wallet good over a POOR flag would be
    # printing the one that agrees with the headline. A DO NOT FOLLOW found
    # on the record (inconsistent, say) vetoes it for the same reason --
    # "CONSISTENT WALLET BUY" above "DO NOT FOLLOW" is two verdicts arguing.
    return (v.get("trader_quality") in _GOOD_QUALITY
            and "POOR" not in (v.get("concerns") or [])
            and not _follow_finding(v))


def _roster_good(v: dict | None) -> bool:
    """On the GOOD ROSTER (`roster_label`, joined into the payload's verdict
    by `data.wallet_verdicts.for_alert` -- this file reads no store) but not
    good by its trader quality: good by its LIFETIME record (PROVEN+) or by
    the quiet route (lifetime CONSISTENT+, silent). Such a wallet waking up
    got no good headline, because `_verdict_good` needs a form-based
    CONSISTENT+ (the review). The same vetoes as `_verdict_good`, and a
    lifetime word to say -- the roster's good routes are all decided on it."""
    v = v or {}
    return (bool(v.get("roster_label"))
            and v.get("lifetime_quality") in _GOOD_QUALITY
            and "POOR" not in (v.get("concerns") or [])
            and not _follow_finding(v))


def verdict_form_line(v: dict | None) -> str | None:
    """'Lifetime PROVEN · recent form WEAK' (section 29): the lifetime ladder
    and the current form side by side, because either alone misleads -- a
    proven wallet in a bad quarter, or a promising one in a hot streak.
    Plain text (escape it where it is placed). None when neither is stored:
    a row written before they existed says nothing rather than "unknown"."""
    v = v or {}
    bits = []
    if v.get("lifetime_quality"):
        bits.append(f"Lifetime {v['lifetime_quality']}")
    if v.get("recent_form"):
        bits.append(f"recent form {v['recent_form']}")
    return " · ".join(bits) or None


def verdict_follow_line(v: dict | None) -> str | None:
    """'⛔ DO NOT FOLLOW: <reason>' for a do-not-follow found on the record or
    the address; the thin-data kind as "Follow — not yet: ...", never as a
    bad record. None for every other follow state."""
    v = v or {}
    if v.get("follow_state") != "DO_NOT_FOLLOW":
        return None
    reason = v.get("follow_why")
    if v.get("follow_basis") not in _FOLLOW_GLANCE_BASES:
        return (f"Follow — <i>{esc(reason or 'not yet: too little evidence')}"
                f"</i>")
    return "⛔ <b>DO NOT FOLLOW</b>" + (f": {esc(reason)}" if reason else "")


def verdict_name(v: dict | None, *, dormant: bool, event: str = "BUY") -> str | None:
    """The event headline a verdict earns, or None to leave it as it was.

    GOOD DORMANT BUY -- a dormant wallet whose record is CONSISTENT or better
    woke up and bought. PROVEN WALLET BUY (or CONSISTENT / EXCEPTIONAL) -- the
    same quality, not dormant. A wallet on the good roster by its lifetime
    or the quiet route (`_roster_good`) is good too: GOOD DORMANT BUY when it
    wakes, else LIFETIME PROVEN WALLET BUY -- its lifetime word, never a
    trader quality it does not have. Anything else: None."""
    if _verdict_good(v):
        word = v["trader_quality"]
    elif _roster_good(v):
        word = f"LIFETIME {v['lifetime_quality']}"
    else:
        return None
    if dormant and event in ("BUY", "ADD"):
        return f"GOOD DORMANT {event}"
    return f"{word} WALLET {event}"


def verdict_pnl_line(v: dict | None) -> str | None:
    """Its lifetime realised PnL, with the word the coverage earns.

    "Verified" only when the ledger's coverage supports it: data confidence
    VERIFIED, or MEASURED over a history read back to the wallet's first
    transaction -- AND every sell in it priced. Otherwise it is the PnL
    RayTrack RECORDED, with what that covers beside it. None when no figure
    was measured: unknown is not zero, and is not printed as $0."""
    v = v or {}
    r = v.get("realised_usd")
    if r is None:
        return None
    amt = f"{'+' if r >= 0 else '−'}{money(abs(r))}"
    conf = v.get("data_confidence")
    complete = v.get("realised_state") == "measured"
    if _pnl_verified(v):
        return f"Verified historical PnL: <b>{amt}</b>"
    cover = []
    if conf:
        cover.append(f"{conf.lower()} data")
    cover.append({"tracked": "since tracking began",
                  "backfilled": "over the backfilled window",
                  "alerted_buys_only": "alerted buys only, sells unseen"}.get(
        v.get("coverage_mode") or "", "coverage not recorded"))
    if v.get("graded_positions"):
        n = int(v["graded_positions"])
        cover.append(f"{n} closed position{'' if n == 1 else 's'}")
    if not complete:
        cover.append("some sells unpriced")
    return f"Recorded PnL: <b>{amt}</b> <i>({esc(', '.join(cover))})</i>"


def _pnl_verified(v: dict) -> bool:
    """Whether a realised PnL may be called verified. ONE rule for the long
    line and the alert's short one, so the two cannot drift: data confidence
    VERIFIED, or MEASURED over the whole history, and every sell priced."""
    conf = v.get("data_confidence")
    return (v.get("realised_state") == "measured"
            and (conf == "VERIFIED"
                 or (conf == "MEASURED" and bool(v.get("history_complete")))))


#: The coverage a recorded (not verified) PnL rests on, in the alert's words.
_PNL_COVER_SHORT = {"tracked": "since tracking", "backfilled": "backfilled",
                    "alerted_buys_only": "alerted buys only"}


def verdict_why(v: dict | None, *, dormant: bool, action: str,
                with_form: bool = True) -> str | None:
    """WHY, in one line: "Proven dormant wallet re-entered a watched token."
    plus the checkable figures the verdict rests on, and the lifetime
    quality beside the recent form ('Lifetime PROVEN · recent form STRONG')
    unless the caller prints those on a row of their own. None unless
    good."""
    if not _verdict_good(v):
        return None
    who = f"{v['trader_quality'].capitalize()} {'dormant ' if dormant else ''}wallet"
    # Not 💡: the glance's own "Why" (the judge's reasons) already wears it,
    # and this line is a different statement -- the wallet's record.
    line = f"🏅 {esc(who)} {esc(action)}."
    if v.get("why"):
        line += f" <i>{esc(v['why'])}</i>"
    if with_form and (form := verdict_form_line(v)):
        line += f" · {esc(form)}"
    return line


def verdict_glance(v: dict | None, *, dormant: bool, action: str) -> list[str]:
    """The glance rows a verdict adds: a GOOD one its PnL and WHY; a DO NOT
    FOLLOW found on the record or the address ONE line saying so, with the
    lifetime and recent form beside it (section 25). [] otherwise, so an
    alert without either is exactly as short as it was. Never a reason to
    hold an alert back: the caution rides on a card that still goes out."""
    if _verdict_good(v):
        return [x for x in (verdict_pnl_line(v),
                            verdict_why(v, dormant=dormant, action=action))
                if x]
    if _follow_finding(v):
        form = verdict_form_line(v)
        return [verdict_follow_line(v)
                + (f" <i>({esc(form)})</i>" if form else "")]
    return []


#: What /wallet and /walletcheck say for a wallet with no stored verdict.
#: Not "unproven": that is a verdict, and nobody reached one.
NOT_ASSESSED = ("not assessed yet — RayTrack's quality pass has not "
                "reached this wallet")


def wallet_verdict_section(v: dict | None) -> str:
    """/wallet and /walletcheck: the STORED verdict (section 46), as one
    section, in the alert cards' own words.

    The verdict is `data.wallet_verdicts`' row, read by the command in one
    primary-key lookup and handed in -- never `assess` run on a Telegram
    command. No row: the section says it has not been assessed and prints
    no quality word at all. A GOOD verdict leads with the alert's headline
    (`verdict_name`) and closes with the alert's why line (`verdict_why`);
    anything else names its rung and closes with its own figures.
    """
    v = v or {}
    if not v.get("trader_quality"):
        return section("🧾", "RAYTRACK VERDICT", [miss(NOT_ASSESSED)])
    p = _verdict_parts(v)
    rows = [*p["lead"], *(kv(label, value, tail) for label, value, tail in p["rows"])]
    if p["why_line"]:
        rows.append(p["why_line"])
    elif p["why_text"]:
        rows.append(f"Why — <i>{esc(p['why_text'])}</i>")
    if p["assessed"]:
        rows.append(p["assessed"])
    return section("🧾", "RAYTRACK VERDICT", rows)


def _verdict_parts(v: dict) -> dict:
    """The stored verdict's facts, decided ONCE for both spellings: /wallet's
    v2 section (`wallet_verdict_section`, `kv` rows) and /walletcheck's v3
    box (`_kit_verdict_section`, `cardkit.row` rows). The v3 box used to be
    a string replace over the v2 section's output, so it kept the v2 rows
    ("Label — VALUE") under a v3 title; two copies of the row list would
    drift instead, which is why the facts live here and only the spelling
    differs. Rows are (label, value_html, tail_html)."""
    chars = list(v.get("characteristics") or [])
    dormant = "DORMANT" in chars
    lead = []
    name = verdict_name(v, dormant=dormant, event="RECORD")
    if name:
        lead.append(f"<b>{esc(name)}</b>")
    rows = [("Trader quality", esc(v["trader_quality"]),
             f"evidence {esc(v.get('evidence_state') or 'not recorded')}")]
    if v.get("lifetime_quality"):
        rows.append(("Lifetime", esc(v["lifetime_quality"]),
                     f"recent form {esc(v['recent_form'])}"
                     if v.get("recent_form") else ""))
    if v.get("follow_state"):
        # The thin-data kind is worded "not yet", never as a bad record.
        word = ("NOT YET" if v["follow_state"] == "DO_NOT_FOLLOW"
                and not _follow_finding(v)
                else v["follow_state"].replace("_", " "))
        rows.append(("Follow?", esc(word), esc(v.get("follow_why") or "")))
    if v.get("activity_state"):
        rows.append(("Activity", esc(v["activity_state"]), ""))
    if v.get("signal_quality"):
        rows.append(("Signal quality", esc(v["signal_quality"]),
                     "how its alerts went on"))
    if v.get("data_confidence"):
        rows.append(("Data confidence", esc(v["data_confidence"]), ""))
    if v.get("concerns"):
        rows.append(("Concerns", esc(", ".join(v["concerns"])), ""))
    if chars:
        rows.append(("Characteristics", esc(", ".join(chars)),
                     "what the wallet is, not how good"))
    # No PnL line here, unlike the alert glance: both cards already print the
    # ledger's realised figure, read now, and the verdict's copy is up to a
    # TTL old -- two numbers for one fact on one card is the drift CLAUDE.md
    # warns about.
    why = verdict_why(v, dormant=dormant,
                      action="— judged on its recorded trades",
                      with_form=False)
    assessed = None
    if v.get("assessed_at"):
        age = max(0, time.time() - int(v["assessed_at"]))
        assessed = f"<i>Assessed {_left(age)} ago</i>"
    return {"lead": lead, "rows": rows, "why_line": why or None,
            "why_text": None if why else (v.get("why") or None),
            "assessed": assessed}


# ---------------------------------------------------------------------------
# The good-wallet roster's Home-group update (.399). Pure: the caller
# (`services/wallet_roster.digest_pass`) decided which wallets entered and
# left the good category, netted the window, and read each wallet's nickname
# and stored verdict; this only chooses the words. The quality words are the
# verdict's own (PROVEN, CONSISTENT, INCONSISTENT, DO NOT FOLLOW ...), never
# a new vocabulary.
# ---------------------------------------------------------------------------

#: Wallets the card names before "and N more on the dashboard": the DIGEST
#: budget's entries, each a line and its address to copy (CARD SYSTEM v3).
#: Both sides share them, and a side with changes always keeps one -- a
#: removal nobody sees is the half of the update that matters most.
ROSTER_CARD_ROWS = cardkit.ENTRIES


def _roster_who(r: dict) -> str:
    """The wallet's nickname (or its short form), linked to its page on its
    own chain."""
    chain = chains.chain_for(r.get("wallet") or r.get("address"), r.get("chain"))
    name = cardkit.clip(r["name"], 16) if r.get("name") else None
    return cardkit.wallet_link(chain, str(r.get("wallet") or ""), name)


def _roster_word(label) -> str:
    """The verdict's own word in card case ("PROVEN" -> "proven"), escaped;
    never a new vocabulary."""
    return esc(str(label or "").replace("_", " ").lower()) if label else ""


def _roster_realised(r: dict) -> str | None:
    """The verdict's lifetime realised P&L, or None when none was measured:
    unknown is not zero. A partial ledger says what it covers ("on priced
    sells") rather than imply a total."""
    amt = cardkit.usd_signed(r.get("realised_usd"))
    if amt is None:
        return None
    if r.get("realised_state") == "measured":
        return f"{amt} realised"
    return f"{amt} on priced sells"


def _roster_why(why, word: str = "") -> str:
    """The stored reason's first whole bullet -- never a cut one: a
    half-sentence is a claim nobody made -- without a leading label that
    repeats the quality word beside it ("inconsistent: 9 losses in a row"
    beside "inconsistent"). Plain text, escaped where placed."""
    bits = [b.strip() for b in str(why or "").split("; ") if b.strip()]
    first = bits[0] if bits else ""
    if word and first.lower().startswith(word.lower() + ": "):
        first = first[len(word) + 2:]
    return first


#: The quality judge's own line for a wallet under the good rung
#: (`wallet_quality.follow_verdict` / `wallet_roster.judge`): verdict
#: vocabulary, not words, on a Home-group card.
_ROSTER_QUALITY_LINE = _re.compile(
    r"^trader quality [A-Z_]+ — CONSISTENT or better is the line"
    r"(?: for FOLLOW)?$")
#: A CAPS verdict word inside a stored reason (never a $TICKER).
_ROSTER_CAPS = _re.compile(r"(?<![$\w])[A-Z][A-Z_]{2,}\b")


def _roster_reason(why, word: str = "", form=None) -> str:
    """A demotion's (or a promotion's) stored reason in WORDS: its first
    whole bullet (`_roster_why`), the verdict vocabulary lower-cased, and
    the judge's bare "trader quality PROMISING — CONSISTENT or better is the
    line for FOLLOW" said as what moved -- "recent form weak" / "recent
    form flat" when the 90-day form is the gate that failed (CONSISTENT
    needs a positive one), else nothing -- "now promising" already says it
    is under the line, and a GOOD form beside a demotion is never named as
    its reason."""
    first = _roster_why(why, word)
    if _ROSTER_QUALITY_LINE.match(first):
        f = str(form or "").upper()
        return f"recent form {f.lower()}" if f in ("WEAK", "FLAT") else ""
    return _ROSTER_CAPS.sub(
        lambda m: (m.group(0) if m.group(0) in cardkit.CAPS_OK
                   else m.group(0).replace("_", " ").lower()), first)


#: `wallet_roster.judge`'s reason for a wallet that left SILENT and
#: unvetoed: silence keeps a CONSISTENT+ lifetime good, so its lifetime
#: fell -- a demotion by record, never "went quiet" (the review).
_ROSTER_LIFETIME_FELL = _re.compile(
    r"^lifetime ([A-Z_]+), under CONSISTENT, "
    r"(no recent form|recent form unread)$")


def _roster_reasons(why, word: str = "", form=None) -> tuple:
    """A demotion's reason as `_with_tails` ALTERNATIVES, longest first,
    escaped. The lifetime-fell reason is too long for a phone line beside
    a name, so it shortens -- 'under consistent, no recent form' / 'no
    recent form' beside its word "lifetime promising" (`judge` gives that
    demotion the lifetime's word, so even a line with room for no tail says
    what fell); with any other word the lifetime is named in the tail.
    Any other reason is `_roster_reason`'s one."""
    m = _ROSTER_LIFETIME_FELL.match(_roster_why(why, word))
    if m:
        lq = m.group(1).replace("_", " ").lower()
        tail = m.group(2)
        alts = (f"under consistent, {tail}", tail)
        if str(word or "").lower() != f"lifetime {lq}":
            alts = (f"lifetime {lq}, under consistent, {tail}",
                    f"lifetime {lq}, {tail}", f"lifetime {lq}")
        return tuple(esc(a) for a in alts)
    r = _roster_reason(why, word, form)
    return (esc(r),) if r else ()


def _roster_record(r: dict) -> tuple:
    """The stored POSITION win rate as `_with_tails` alternatives, longest
    first: '62% of 13 won in 90d' / '62% won in 90d' from the 90-day pair,
    then '61% of 44 won' / '61% won' over the recorded lifetime (the
    unqualified figure is the lifetime one, like 'realised'). Empty when
    neither was measured -- never 0% for unknown (a measured 0% is a record
    and prints)."""
    out = []
    rate, n = r.get("win_rate_90d_pct"), r.get("graded_90d")
    if rate is not None and n:
        out += [f"{float(rate):.0f}% of {int(n)} won in 90d",
                f"{float(rate):.0f}% won in 90d"]
    rate, n = r.get("win_rate_pct"), r.get("graded_positions")
    if rate is not None and n:
        out += [f"{float(rate):.0f}% of {int(n)} won",
                f"{float(rate):.0f}% won"]
    return tuple(out)


def _roster_source(s: dict | None) -> tuple:
    """Where a scan or a play found the wallet, from the structured source
    the service attached (`wallet_roster._sources`), as `_with_tails`
    alternatives, longest first: 'via /scan $BONK #4' / 'via /scan $BONK',
    'via Discovery $WIF', '#3 trader on $WIF', '#2 buyer of $POPCAT' /
    'early in $POPCAT'. "via", never "first found by": the
    source is the play (or the newest scan), not necessarily the first
    sighting. Empty for any other kind (an alert is not a discovery)."""
    if not s:
        return ()
    sym, tok, rank = s.get("symbol"), s.get("token"), s.get("rank")
    name = (cardkit.tick(sym) if sym else
            esc(cardkit.short(tok)) if tok else None)
    kind = s.get("kind")
    if kind in ("scan", "discovery"):
        out = "via /scan" if kind == "scan" else "via Discovery"
        if not name:
            return (out,)
        return ((f"{out} {name} #{int(rank)}", f"{out} {name}")
                if rank is not None else (f"{out} {name}",))
    if kind == "top_traders":
        if s.get("walk_complete") is False:
            # A PARTIAL walk's rank is within what it read, never the
            # token's (the Cali review, D2: this card goes to the home group
            # unasked, and said "#3 trader on $CALI" for a rank inside 1,000
            # of at least 10,000 transactions). Where the qualified rank
            # does not fit, the rank is DROPPED -- "trader on $X" is true of
            # any walk -- never printed bare, and never "top".
            if not name:
                return ("a trader in a partial read",)
            return ((f"#{int(rank)} in a partial read of {name}",
                     f"trader on {name}")
                    if rank is not None else (f"trader on {name}",))
        if not name:
            return ("a top trader",)
        return ((f"#{int(rank)} trader on {name}",) if rank is not None
                else (f"top trader on {name}",))
    if kind == "early_buyer":
        if not name:
            return ("early in a winner",)
        return ((f"#{int(rank)} buyer of {name}", f"early in {name}")
                if rank is not None else (f"early in {name}",))
    return ()


def _roster_entry(r: dict, kind: str) -> list[str]:
    """One wallet, then its address whole:
      🟢 promoted  `{name} proven · +$12.0k realised · via /scan $BONK` (or
                   `· 61% won` when the source does not fit)
      🟢 added back `{name} added back · proven · +$12.0k realised · {note}`
                   -- the owner's own re-addition (`manual`); one whose
                   record fails the rule (`under_rule`) is `{name} added
                   back · under the rule · was proven`
      🔴 removed   `{name} removed manually · was proven · {note}` -- the
                   OWNER's removal (`manual`), the only removal since
                   permanent membership (master prompt 6.2)
      🔴 demoted   `{name} now promising · recent form weak · was consistent`
                   -- an event from BEFORE permanent membership; never
                   announced now, kept so such a row still renders
      💤 quiet     `{name} went quiet · was consistent · dormant` -- the same,
                   a removal STORED as quiet before the quiet route
      👁️ new       `{name} · +$4.1k realised · #3 trader on $WIF`
    A tail is added only while the line fits a phone (`_with_tails`); the
    rest is on the dashboard page."""
    chain = chains.chain_for(r.get("wallet") or r.get("address"), r.get("chain"))
    where = esc(_chain_name(chain)) if chain != "solana" else None
    word = _roster_word(r.get("after"))
    before = _roster_word(r.get("before")) or "good"
    why = esc(_roster_reason(r.get("why"), str(r.get("after") or "")
                             .replace("_", " "), r.get("recent_form"))) or None
    who = _roster_who(r)
    # The owner's note on a manual change, as typed (escaped) -- a tail
    # like any other, so a long one is dropped whole, never cut.
    note = (esc(" ".join(str(r["why"]).split())) if r.get("manual")
            and r.get("why") else None)
    if kind == "added" and r.get("under_rule"):
        # On the roster but its record no longer meets the rule (the
        # service's stored warning, `under_rule`): its old word is what it
        # WAS, never its word now -- "added back · proven" was printed for
        # a wallet failing the rule (the review). In the line, not a tail,
        # so a long name cannot drop it.
        marker = "buy"
        line = (f"{who} <b>added back</b> · under the rule" if r.get("manual")
                else f"{who} <b>promoted</b> · under the rule now")
        tails = (where, f"was {word}" if word else None, _roster_realised(r),
                 _roster_record(r), note)
    elif kind == "added" and r.get("manual"):
        marker = "buy"
        line = f"{who} <b>added back</b>"
        tails = (where, word or None, _roster_realised(r), _roster_record(r),
                 note)
    elif kind == "removed" and r.get("manual"):
        marker = "sell"
        line = f"{who} <b>removed</b> manually"
        tails = (where, f"was {before}", note)
    elif kind == "added":
        # Realised first (the money), then where it was found -- the one
        # fact nothing else on the card says -- then its win rate, whose
        # short form fits beside a long name when the source does not.
        marker = "buy"
        line = f"{who} <b>{word or 'good'}</b>"
        tails = (where, _roster_realised(r), _roster_source(r.get("source")),
                 _roster_record(r), why)
    elif kind == "quiet":
        marker = "quiet"
        line = f"{who} went <b>quiet</b>"
        tails = (where, f"was {before}",
                 "dormant" if r.get("activity_state") == "DORMANT" else None)
    elif kind == "new":
        # Worth watching is the sub line's word for all of them; the line
        # spends its width on what makes THIS one worth it -- its realised
        # P&L and where it was found -- and its verdict word last.
        marker = "seen"
        line = who
        tails = (where, _roster_realised(r), _roster_source(r.get("source")),
                 _roster_record(r), word or None)
    else:
        marker = "sell"
        line = f"{who} now <b>{word or 'not good'}</b>"
        tails = (where, _roster_reasons(r.get("why"), str(r.get("after") or "")
                                        .replace("_", " "),
                                        r.get("recent_form")),
                 f"was {before}")
    prefix = f"{cardkit.MARKER[marker]} "
    line = _with_tails(prefix + line, *tails)[len(prefix):]
    return cardkit.entry(marker, line, r.get("wallet"))


def _roster_since(disc: dict) -> str | None:
    """When the NEW count starts, for the meta: '01:07 UTC' inside a day,
    '9 Oct 01:07 UTC' past one; None with no cursor (the count then runs
    from this release, and no time is invented for it)."""
    since, until = disc.get("since"), disc.get("until")
    if not since:
        return None
    if until and int(until) - int(since) < 86400:
        return cardkit.clock(since)
    return f"{cardkit.day(since)} {cardkit.clock(since)}"


def _roster_sub(quiet: list, disc: dict | None) -> str | None:
    """The one summary line under the head, only when there is something
    the head's '+a −b' does not count: wallets newly judged (a floor said
    "at least"), how many of them are worth watching, and good wallets
    that went quiet. Parts are added while the line fits LINE_MAX."""
    parts = []
    total = int((disc or {}).get("total") or 0)
    if total:
        parts.append(f"{'at least ' if disc.get('at_least') else ''}"
                     f"{total:,} newly judged")
        watch = int(disc.get("watch") or 0)
        if watch:
            parts.append(f"{'at least ' if disc.get('watch_at_least') else ''}"
                         f"{watch:,} worth watching")
    if quiet:
        parts.append(f"{len(quiet):,} went quiet")
    line = None
    for p in parts:
        cand = p if line is None else f"{line} · {p}"
        if line is None or cardkit.width(esc(cand)) <= cardkit.LINE_MAX:
            line = cand
    return cardkit.sub(line) if line else None


def roster_update_card(added: list, removed: list, *,
                       good: int | None, dashboard: str | None = None,
                       quiet=(), discovered: dict | None = None,
                       lapsed: int | None = 0) -> str:
    """'🧭 GOOD WALLETS +2 −1' (CARD SYSTEM v3, DIGEST): what changed in the
    good category since the last card -- promoted (🟢, or added back by the
    owner), removed (🔴: since permanent membership only the OWNER's manual
    removal; `wallet_roster` never hands this card an automatic one), and
    wallets newly judged from scans and plays (a COUNT on the sub line,
    naming the best worth watching 👁️). `quiet` (💤) and a demoted row
    render only for events from before permanent membership, which the
    service no longer announces. Each entry is its linked
    name, the verdict's own word and the facts that say why, then its
    address whole to copy. At most ROSTER_CARD_ROWS entries: one first to
    each kind that has any (a demotion nobody sees is the half that matters
    most), then the rest in the same order; the changes past them are
    counted for the dashboard. The meta says how many are good now --
    `good` None is "could not be read", never 0 -- and that a wallet that
    left keeps its record (it is not deleted). `lapsed` is how many of the
    `good` members are kept UNDER the rule (permanent membership): then the
    meta says "N on Good Wallets, M under the rule" -- "N good now" counted
    them as good (the review); None (unread) never claims all N are good."""
    added, removed = list(added or []), list(removed or [])
    quiet = list(quiet or [])
    disc = discovered or None
    sides = [("added", added), ("removed", removed), ("quiet", quiet),
             ("new", list((disc or {}).get("top") or []))]
    take = {k: 0 for k, _ in sides}
    room = ROSTER_CARD_ROWS
    for k, rows in sides:
        if rows and room:
            take[k], room = 1, room - 1
    for k, rows in sides:
        more = min(len(rows) - take[k], room)
        take[k], room = take[k] + more, room - more
    entries = [_roster_entry(r, k) for k, rows in sides for r in rows[:take[k]]]
    # The NEW section's rest is its count on the sub line, not "more".
    left = sum(len(rows) - take[k] for k, rows in sides if k != "new")
    figure = " ".join(x for x in (f"+{len(added)}" if added else "",
                                  f"−{len(removed)}" if removed else "") if x)
    if good is None:
        count = "the good-wallet count could not be read"
    elif lapsed is None:
        count = f"{good:,} on Good Wallets"
    elif lapsed:
        count = f"{good:,} on Good Wallets, {lapsed:,} under the rule"
    else:
        count = f"{good:,} good now"
    kept = ("removed and quiet wallets keep their record" if removed and quiet
            else "removed wallets keep their record" if removed
            else "quiet wallets keep their record" if quiet else None)
    new = None
    if disc and disc.get("total"):
        when = _roster_since(disc)
        new = ("judged" + (f" since {when}" if when else "")
               + ", found by scans and plays")
    return cardkit.card(
        cardkit.head("roster", figure or None),
        top=[_roster_sub(quiet, disc)],
        panel_html=cardkit.panel(*entries, cardkit.more(left)),
        foot=[cardkit.meta(dashboard=dashboard, bits=(count, kept, new))],
        budget=cardkit.DIGEST, name="roster_update_card")


# ---------------------------------------------------------------------------
# "3x since calid good's buy": the reply under a tracked buy card when the
# token crosses a rung (services/tracked_outcomes). Reported with a tracked
# buy at $338k that went ~12x with no word at any multiple, nor about what
# the wallet itself did. CARD SYSTEM v3: the event, who, one box.
# ---------------------------------------------------------------------------

def _multiple_market_rows(p: dict) -> list:
    """The market against the wallet's own buy, two rows at most:
    `MC $327k · $109k at its buy` -- an FDV labelled FDV, a cap the last
    reading did not carry left unprinted (`MC not read now`) -- then the
    multiple: the peak is "at least" what a sample SAW, and "at the last
    reading" is exactly that reading, never "now"."""
    em, nm = p.get("entry_mcap"), p.get("now_mcap")
    # On the cap now's own supply when the payload could put it there
    # (`entry_mcap_derived`, "≈"): then it is on the same basis as the cap
    # now, FDV included. A recorded cap beside an FDV is said to be an MC.
    derived = bool(p.get("entry_mcap_derived"))
    basis = _multiple_basis(p)
    em_txt = cardkit.usd(em, approx=derived) if em is not None else None
    at_buy = f"{em_txt} at {basis}" if em is not None else None
    if nm is not None and p.get("now_is_fdv"):
        cap = cardkit.row("Now", money(nm),
                          (at_buy if derived else f"{em_txt} MC at {basis}")
                          if em is not None else None, qualifier="FDV")
    elif nm is not None:
        cap = cardkit.row("MC", money(nm), at_buy)
    elif em is not None:
        cap = cardkit.row("MC", None, at_buy, missing="not read now")
    else:
        cap = None
    mult, peak = p.get("multiple_now"), p.get("peak_multiple")
    last = (f"{cardkit.mult(mult)} at the last reading" if mult is not None
            else None)
    if peak is not None and (mult is None or peak > mult * 1.005):
        times = _with_tails(cardkit.row("Peak", f"at least {cardkit.mult(peak)}"),
                            last)
    elif mult is not None:
        times = cardkit.row("Token", cardkit.mult(mult),
                            qualifier="at the last reading")
    else:
        times = None
    return [cap, times]


def _multiple_wallet_rows(p: dict) -> list:
    """What the wallet itself did since its buy, from RayTrack's ledger of
    the trades it saw. No sell seen is said as exactly that -- transfers are
    not streamed for every wallet, so "still holds all of it" would be a
    claim. A bag moved out is a transfer, not a sale. Realised money unknown
    is "unknown", never $0; a figure covering only the priced sells says so."""
    state = p.get("state")
    sold = (p.get("sold_share") or 0) > 0
    several = (p.get("buys") or 0) > 1
    money_row = None
    if sold or state == "EXITED":
        amt = cardkit.usd_signed(p.get("realised_usd"))
        money_row = (cardkit.row("Realised", missing="unknown") if amt is None
                     else cardkit.row("Realised", amt,
                                      "priced sells only"
                                      if p.get("realised_partial") else None))
        if amt is not None and several:
            # Realised is on the AVERAGE cost of every buy, the multiples on
            # the first fill: say what it is over, as a tail (dropped, never
            # wrapped -- the EXITED panel has no room for a Cost row).
            cost = p.get("cost_usd")
            over = f"over {int(p['buys'])} buys"
            money_row = _with_tails(
                money_row, f"on {money(cost)} {over}"
                if cost and not p.get("cost_partial") else over)
    if state == "EXITED":
        ex = p.get("exit_multiple")
        return [cardkit.row("Sold", "all",
                            f"exited at {cardkit.mult(ex)}"
                            + (f" {_multiple_basis(p)}" if several else "")
                            if ex is not None else "exit price unknown"),
                money_row]
    if state == "TRANSFERRED":
        return [cardkit.row("Sent", "all", "a transfer, not a sale")]
    moved = (p.get("moved_share") or 0) > 0
    moved_pct = (cardkit.share(min(100.0, 100.0 * float(p["moved_share"])))
                 if moved else None)
    if sold:
        return [cardkit.row("Sold", cardkit.share(
                    min(100.0, 100.0 * float(p["sold_share"]))),
                    f"{moved_pct} moved out, not a sale" if moved else None),
                money_row]
    if moved:
        return [cardkit.row("Sent", moved_pct, "a transfer, not a sale")]
    return [cardkit.row("Sold",
                        missing=f"no sell seen since {_multiple_basis(p)}")]


def _multiple_basis(p: dict) -> str:
    """What every multiple on a rung reply is measured against: the
    wallet's FIRST fill (`tracked_outcomes._entry_row`). "its buy" when it
    bought once; "its first buy" when it bought more -- the reply can
    thread under an ADD card (`rooms_for` keeps the newest entry card), and
    "at its buy" there named the wrong buy."""
    return "its first buy" if (p.get("buys") or 0) > 1 else "its buy"


def tracked_multiple(p: dict) -> str:
    """'🚀 3x SINCE BUY · $BOCCA' (CARD SYSTEM v3), as a reply to that buy:
    who, then the market against its buy, the peak, and what the wallet did.

    Every multiple is a PRICE ratio against the wallet's own fill, read
    from stored samples: the rung is the highest one a sample SAW (a spike
    between two samples is not claimed), "at the last reading" is exactly
    that reading, and the peak is "at least" what was sampled. The caps
    beside it are shown only when the reading carried one; an FDV is
    labelled FDV. `p` comes from `tracked_outcomes.payload`; the dashboard
    link is passed in (`audit/` never reads config). The buyer and the CA
    are the 📋 copy row the sender attaches (`multiples_pass`)."""
    token, wallet = p.get("token") or "", p.get("wallet") or ""
    chain = chains.chain_for(token or wallet, p.get("chain"))
    rung = p.get("rung")
    rows = [r for r in (*_multiple_market_rows(p), *_multiple_wallet_rows(p))
            if r]
    return cardkit.card(
        cardkit.head("multiple", tag=f"{rung}x SINCE BUY" if rung
                     else "SINCE BUY",
                     slot_html=_token_slot(chain, token, p.get("symbol"))),
        top=[cardkit.who(chain=chain, wallet=wallet,
                         name=p.get("who") or nickname(wallet))],
        panel_html=cardkit.panel(*rows[:cardkit.PANEL_ROWS]),
        foot=[cardkit.ca(token),
              cardkit.meta(chain=chain, tx=p.get("entry_tx"),
                           tx_label="Buy tx", dashboard=p.get("dashboard_url"),
                           dyor=True)],
        budget=cardkit.ALERT, name="tracked_multiple")


# The badge text a dormant label produces today. Swapped for the assessment's
# own headline when the evidence does not support it -- intel/dormancy.py owns
# the vocabulary, this only performs the substitution.
_DORMANT_BADGES = {"DORMANT"}


def _reclassify(tiers: list[str], intel: dict) -> list[str]:
    """Swap a dormant badge for the one the historical check supports."""
    d = (intel or {}).get("dormancy") or {}
    head = d.get("headline")
    # Nothing to do when the check agrees, or when it could not run at all --
    # an unverified gap keeps the badge the judge gave it rather than being
    # downgraded by an absence of evidence. A THIN history is that absence
    # too (owner, 2026-10-21): too few past gaps to know its rhythm is not a
    # rhythm that makes this gap ordinary, so the WHO stays "Dormant".
    if not head or d.get("thin_history") \
            or d.get("classification") in (None, "dormant", "unknown"):
        return tiers
    swapped = [head if t.upper() in _DORMANT_BADGES else t for t in tiers]
    return swapped or [head]


def who_tiers(labels, *, whale_ok: bool, dormancy: dict | None,
              topup: bool) -> list[str]:
    """THE badges a watch card's WHO wears, from the judge's labels, whether
    the card can stand behind a whale's money, and the dormancy check the
    card reads. ONE rule for the first-buy card, the top-up card and the
    dashboard's Pulse: the Pulse decided "Dormant wallet woke" from the raw
    labels while the card for the same hit said Re-entry, and a top-up note
    (carrying the first buy's labels) woke the same wallet twice.

    A whale badge is a claim about money, so it stands exactly as long as
    the card can show money -- not "as long as the index answered": a wallet
    whose index lookup failed but which demonstrably holds $92k is a whale.
    Withdrawn from a first buy with nothing left, something still names the
    alert (BUYER); a top-up with nothing left is NOTABLE."""
    labels = list(labels or [])
    if "whale" in labels and not whale_ok:
        labels.remove("whale")
        if not labels and not topup:
            labels = ["buyer"]
    tiers = _reclassify(_badges(labels), {"dormancy": dormancy})
    return (tiers or ["NOTABLE"]) if topup else tiers


def hit_tiers(hit: dict, *, topup: bool | None = None) -> list[str]:
    """`who_tiers` for a judged hit, from exactly what its card is drawn
    from (`hit["intel"]` is the enrichment). A top-up (`kind` "dca", the
    `alert_card` dispatch) follows the FIRST buy's own dormancy check
    (`ai.enrich` hands it in as `first_buy_dormancy`): a parent card
    reclassified to Re-entry was followed, in the same thread, by "Dormant
    wallet". Not `dormancy`: a top-up has no gap of its own, and that key
    is the 💤 line's."""
    intel = hit.get("intel") or {}
    if topup is None:
        topup = hit.get("kind") == "dca"
    labels = hit.get("labels") or []
    whale_ok = ("whale" not in labels
                or _worth.is_whale(hit, hit.get("position")))
    return who_tiers(labels, whale_ok=whale_ok, topup=topup,
                     dormancy=intel.get("first_buy_dormancy" if topup
                                        else "dormancy"))


# ---------------------------------------------------------------------------
# WHO on a tracked-wallet alert (owner sections 47/48): the wallet's label
# and the quality word its STORED verdict earns, on one line. Pure: the
# caller reads the name (data.nicknames, the room's own list) and the
# verdict (data.wallet_verdicts.for_alert) and hands both in.
# ---------------------------------------------------------------------------

#: What a wallet with no stored verdict is called beside its name. Cut from
#: NOT_ASSESSED so the two cannot drift: never "unproven" -- UNPROVEN is a
#: verdict, and nobody reached one.
NOT_ASSESSED_SHORT = NOT_ASSESSED.split(" yet")[0]


def quality_word(v: dict | None, *, entry: bool = True) -> str | None:
    """The word(s) a stored verdict earns beside a wallet's name: "Good
    Dormant", "Proven", "Promising" -- or None when there is no verdict.

    The same rules as `verdict_name`: only a GOOD rung is called good, POOR
    vetoes it, and DORMANT (a characteristic) only says when the wallet
    woke, so it is said of an ENTRY alone -- a sell is never "Good
    Dormant"."""
    v = v or {}
    q = v.get("trader_quality")
    if not q:
        return None
    if _verdict_good(v):
        dormant = entry and "DORMANT" in (v.get("characteristics") or [])
        return "Good Dormant" if dormant else str(q).capitalize()
    word = str(q).replace("_", " ").capitalize()
    if "POOR" in (v.get("concerns") or []):
        word += ", poor record"
    return word


def who_tag(name, verdict: dict | None, *, entry: bool = True,
            href: str | None = None) -> str:
    """'<b>UncleWhale</b> · Good Dormant', '<b>UncleWhale</b> · Proven',
    '<b>UncleWhale</b> · <i>not assessed</i>' -- or the quality alone when
    the wallet has no name. Escaped here; `href` links the name."""
    label = None
    if name:
        label = (f'<a href="{esc(href)}">{esc(name)}</a>' if href
                 else f"<b>{esc(name)}</b>")
    q = quality_word(verdict, entry=entry)
    tag = esc(q) if q else f"<i>{NOT_ASSESSED_SHORT}</i>"
    return f"{label} · {tag}" if label else tag


def _short_addr(a) -> str:
    a = str(a or "")
    return f"{a[:6]}…{a[-4:]}" if len(a) > 14 else a


def followup(step: dict) -> str:
    """One checkpoint (CARD SYSTEM v3: '⏱ 1h · SOLD 93% · $HeeHaw'), saying
    what CHANGED rather than repeating a price.

    "Token +23%" is a fact about a chart that anybody can read off a chart.
    "The wallet sold 93% of its position while the token was +84%" is a fact
    about the buyer the alert was about, and it is the only reason to send a
    second message at all. So line 1 is what the wallet did, the panel the
    money behind it, and the token's move comes last, tied to the alert it
    grades.

    Reads what data/followup.observe recorded and invents nothing: a state of
    "unknown" is NOTHING SEEN with its basis, never holding; a sale nobody
    could price is "unpriced" and its realised "unknown", never $0. It
    replies to the alert but may land without it, so the buyer and the CA
    are the 📋 copy row (`followup_worker`) and the CA line below.
    """
    chain = chains.chain_for(step.get("token") or step.get("mint")
                             or step.get("wallet"), step.get("chain"))
    hz = str(step.get("horizon") or "").strip()
    state = step.get("state") or "unknown"
    detail = step.get("detail") if isinstance(step.get("detail"), dict) else None

    def fact(key):
        return detail.get(key) if detail is not None else step.get(key)

    share_pct = fact("sold_share_pct")
    # A share is at most the whole: over 100% the wallet sold tokens the
    # alert never measured, and "SOLD 168%" is a figure the data cannot
    # support ($Dacity top-up, 2026-10-21). `observe` stores None for it;
    # a row stored before that is said "share unknown" here too.
    if share_pct is not None and float(share_pct) > 100.0:
        share_pct = None
    sold, added = step.get("sold_usd"), step.get("added_usd")
    buys = step.get("buys_since") or fact("buys_since")
    sells = step.get("sells_since") or fact("sells_since")
    # Buys nobody priced add nothing to `added`: it is then a FLOOR, said
    # "AT LEAST" like a top-up's own figure (`_buy_figure`). "ADDED $5.0k ·
    # Buys 3" over two priced buys read as the whole of three ($Dacity,
    # 2026-10-21). So are swaps a top-up held and stored no trade for.
    unpriced = int(fact("unpriced_buys") or 0)
    uncounted = int(fact("uncounted_buys") or 0)
    floor = bool(unpriced or uncounted)
    floor_tail = (f"<i>{unpriced} unpriced</i>" if unpriced else
                  f"<i>{uncounted} more not recorded</i>" if uncounted
                  else None)
    # The NEWS, when the room already heard part of it: a 24h checkpoint
    # printed the whole since the alert, "ADDED $7.65k", over $150 of new
    # buys -- read as $7.65k bought again (the same thread). Line 1 names
    # what is new; the panel keeps the whole since the alert.
    new_usd, new_n = fact("added_new_usd"), fact("new_buys")
    told_some = (state == "added" and bool(added) and new_n is not None
                 and int(new_n) < int(buys or 0))
    new_floor = bool(int(fact("new_unpriced") or 0) or uncounted)
    if told_some and new_usd:
        added_fig = (f"AT LEAST {money(new_usd)} MORE" if new_floor
                     else f"{money(new_usd)} MORE")
    else:
        added_fig = (f"AT LEAST {money(added)}" if floor else money(added)
                     ) if added else None

    # Line 1's event. The SHARE sold is by quantity: proceeds over cost is a
    # return, not a share, and printing it as one produced "sold 240% of
    # what it put in" about a wallet that sold most of a position after the
    # token tripled.
    tag, figure = {"added": ("ADDED", added_fig),
                   "reduced": ("SOLD", cardkit.share(share_pct)
                               if share_pct is not None
                               else money(sold) if sold else None),
                   "exited": ("EXITED", None), "holding": ("HOLDING", None),
                   "unknown": ("NOTHING SEEN", None)}.get(
        state, (str(state).upper(), None))

    rows = []
    # What the alert was, first: the reply can land without its alert, and
    # "ADDED $25.8k" means nothing without the buy it is measured from. The
    # alert's own buy and its cap, both stored on the alert.
    entry, trig = step.get("entry_usd"), step.get("trigger_mcap")
    # A cap that cannot hold its own buy is a bad reading, and every figure
    # measured from it (the "since the alert" multiple) is fiction: neither
    # is printed ($Dacity, 2026-10-21: "$5.0k at $3.5k MC ... ▲ 3,919x").
    bad_cap = bool(trig) and not cardkit.cap_fits(trig, entry)
    if bad_cap:
        trig = None
    if entry:
        rows.append(cardkit.row("Entry", money(entry),
                                f"at {money(trig)} MC" if trig else None))
    if state == "added":
        if not added:
            rows.append(cardkit.row("Buys", str(buys), "<i>unpriced</i>",
                                    qualifier="since the alert") if buys
                        else cardkit.row("Buys", missing="unpriced"))
        elif told_some:
            # Line 1 is the news; this is the whole the stored trades add
            # up to since the alert, so the two never read as one figure.
            # The floor rides in the total itself ("at least"), so it is
            # said even when the unpriced count does not fit the line.
            rows.append(_with_tails(
                cardkit.row("Buys", str(buys), qualifier="since the alert"),
                (f"at least {money(added)} in all" if floor
                 else f"{money(added)} in all"), floor_tail))
        elif (buys or 0) > 1 or floor:
            rows.append(cardkit.row("Buys", str(buys), floor_tail,
                                    qualifier="since the alert"))
    if state in ("reduced", "exited"):
        n = f"{sells} sells" if (sells or 0) > 1 else None
        if not sold:
            rows.append(cardkit.row("Sold", None, n, missing="unpriced"))
        elif state == "reduced" and share_pct is None:
            rows.append(cardkit.row("Sold", money(sold), "share unknown", n))
        else:
            rows.append(cardkit.row("Sold", money(sold), n))
        amt = cardkit.usd_signed(fact("realised_usd"))
        rows.append(cardkit.row("Realised", amt) if amt else cardkit.row(
            "Realised", missing="unknown" if sold
            else "unknown, the sale was not priced"))
    if state == "holding":
        rows.append(cardkit.row("Sold", missing="no sell seen since the alert"))
    # No "Position" row. .414 printed the stored `positions.cost_usd` as
    # "Position $551 · was $1.1k at the alert" under "ADDED $25.8k" (owner,
    # 2026-10-10, "mehh"): a cost basis read as a value, beside the alert's
    # ONE buy read as the position then -- three numbers that cannot all be
    # true. The card shows what the trades since the alert say, nothing else.
    # The market, last and clearly separate. §23: a call that went +200%
    # while the buyer sold at +12% is not a good call for whoever followed
    # it, and one number cannot say that. A move nobody measured is said so,
    # never printed flat. The cap now is the alert's cap moved by the same
    # measured move -- never invented when either is missing.
    mp = step.get("market_pct")
    if bad_cap:
        rows.append(cardkit.row("Token", missing="not measured · the alert's cap "
                                "misread"))
    elif mp is not None and trig:
        rows.append(cardkit.row("MC", money(float(trig) * (1 + float(mp) / 100)),
                                f"{cardkit.move(mp)} since the alert"))
    else:
        rows.append(cardkit.row("Token", cardkit.move(mp),
                                qualifier="since the alert") if mp is not None
                    else cardkit.row("Token",
                                     missing="move not measured at this checkpoint"))
    if state == "unknown" and step.get("basis"):
        rows.append(cardkit.row("Basis", missing=cardkit.clip(
            step["basis"], cardkit.LINE_MAX - len("Basis "))))

    wallet = step.get("wallet")
    # Who it is, in the alert's own word ("Whale"), not a bare "Wallet". A
    # whale is a claim about the WALLET's worth (H4), so the word stays only
    # beside the worth the alert measured, and only while the panel has room
    # for it; otherwise `who` drops the money noun ("Dormant wallet").
    phrase = _FOLLOWUP_WHO.get(str(step.get("alert_type") or "").lower())
    worth = step.get("worth_usd")
    worth_shown = False
    if worth and len(rows) < cardkit.PANEL_ROWS:
        rows.insert(1 if entry else 0, cardkit.row(
            "Worth", money(worth), qualifier="at the alert"))
        worth_shown = True
    slot = _token_slot(chain, step.get("token"), step.get("symbol"))
    head = cardkit.head("followup", figure, tag=f"{hz} · {tag}" if hz else tag,
                        slot_html=slot)
    if (figure and figure.endswith(" MORE")
            and cardkit.width(head) > cardkit.HEAD_MAX):
        # Line 1 never wraps: the word goes, never the floor. The panel's
        # "Added ... since the alert" row still says this is not the whole.
        head = cardkit.head("followup", figure[:-len(" MORE")],
                            tag=f"{hz} · {tag}" if hz else tag,
                            slot_html=slot)
    return cardkit.card(
        head,
        top=[cardkit.who(chain=chain, wallet=wallet, name=nickname(wallet),
                         phrase=phrase, money_shown=worth_shown)],
        panel_html=cardkit.panel(*rows[:cardkit.PANEL_ROWS]),
        foot=[cardkit.ca(step.get("token")),
              cardkit.meta(chain=chain, chart=step.get("token"),
                           dashboard=step.get("dashboardUrl"))],
        budget=cardkit.ALERT, name="followup")


#: The alert's own word for its buyer, on the follow-up's who line.
_FOLLOWUP_WHO = {"whale": "Whale", "dormant_whale": "Dormant whale",
                 "dormant": "Dormant wallet", "fresh": "Fresh wallet",
                 "dormant_fresh": "Dormant fresh wallet"}


def worth_line(read: dict) -> str:
    """The one statement about what the wallet is worth, as a CARD SYSTEM v3
    panel row. Always exactly one: an absent worth is indistinguishable from
    a card that rendered wrong, and it is the field a reader checks first.
    Five states, never fewer:

      exact     'Worth $312k'
      floor     'Worth at least $41 · SOL alone' -- a floor read as a total
                is the mistake this wording exists to stop
      unpriced  'Worth unknown, 6 tokens none priced': NOT empty -- the
                explorer answered and has no rate; "empty" told the reader to
                stop looking at a wallet holding six tokens
      empty     'Worth empty · nothing priced now' -- a finding, not a failure
      unknown   'Worth could not be read just now' -- a failed read, and a
                rate limit is not a reading of zero
    """
    kind = read["kind"]
    if kind == "exact":
        return cardkit.row("Worth", money(read["usd"]))
    if kind == "empty":
        return cardkit.row("Worth", "empty", "nothing priced now")
    if kind == "unpriced":
        n = read.get("unpriced") or 0
        return cardkit.row("Worth", missing=f"unknown, {n} token"
                           f"{'' if n == 1 else 's'} none priced")
    if kind == "floor":
        held = " and ".join(read.get("parts") or []) or "what it holds"
        return cardkit.row("Worth", f"at least {money(read['usd'])}",
                           f"{esc(held)} alone")
    return cardkit.row("Worth", missing="could not be read just now")


def _link(chain, kind: str, value) -> str:
    """A chain and an id in, a URL out.

    The table this used to hold moved into audit/chains.py, where the RPCs and
    the explorer APIs already lived. Two tables of per-chain strings is the
    drift trap with extra steps: adding Ethereum would have meant remembering
    this one, and the way you find out you forgot is a reader tapping a link
    that opens the wrong chain's explorer.

    An unrecognised chain resolves to Solana rather than raising -- chains.get
    handles that, and it is what every card was before Base existed. A wrong
    link beats an exception in the alert path.
    """
    c = chains.get(chain)
    url = {"chart": c.chart_url, "tx": c.tx_url, "address": c.address_url}[kind]
    return url.format(esc(value or ""))


# A section head: an icon, a space, then a bold capitalised phrase.
_SECTION_HEAD = _re.compile(r"^\S{1,3} <b>[A-Z]")
# A heading that is one bold phrase and nothing else ("<b>🔥 Top accumulation</b>").
_BOLD_HEAD = _re.compile(r"^<b>[^<]+</b>:?$")


def _boxed(lines: list, bold_heads: bool = False) -> list:
    """A card written as blank-line paragraphs, with every paragraph that
    opens on a section head (icon + bold CAPS) made one quote (.190), and
    the blank lines between them dropped. Everything else stays as it
    was."""
    paras, cur = [], []
    for line in lines:
        if line == "":
            if cur:
                paras.append(cur)
                cur = []
        else:
            cur.append(line)
    if cur:
        paras.append(cur)
    out = []
    for para in paras:
        if len(para) > 1 and (_SECTION_HEAD.match(para[0])
                              or (bold_heads and _BOLD_HEAD.match(para[0]))):
            out.append(quoted(para))
        else:
            out.extend(para)
    return out


def _chain_name(chain) -> str:
    """The chain's display name, falling back to whatever it was called.

    Never raises and never returns empty: a row that omits the chain is a row
    the reader has to guess about, and an EVM address looks identical on
    Ethereum, Base, BNB and Robinhood.
    """
    try:
        return chains.get(chain).name
    except Exception:                                        # noqa: BLE001
        return str(chain).title() if chain else chains.DEFAULT.name


def _explorer_host(chain) -> str:
    """What to CALL the link, taken from the URL rather than a second table.

    Solana's address link is GMGN rather than an explorer -- deliberately,
    because on Solana it is the wallet page that carries the trading record
    the cards quote -- so a hard-coded "explorer" would be wrong there and
    "Etherscan" wrong everywhere but Ethereum. The host is the one label
    that is always true, and it comes off the same string the link does, so
    it cannot drift from where the tap actually goes.
    """
    host = chains.get(chain).address_url.split("//", 1)[-1].split("/", 1)[0]
    host = host.lower()
    return host[4:] if host.startswith("www.") else host


def _amount(n) -> str:
    v = float(n or 0)
    if v >= 1e9:
        return f"{v / 1e9:.1f}B"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}k"
    return f"{v:,.0f}"


# What each ledger coverage mode lets a card claim (wallet-ledger.md). Said on
# the card because "0 sells" from a wallet whose sells RayTrack cannot see is
# not the same fact as "0 sells" from one it streams.
COVERAGE_WORDS = {
    "tracked": ("tracked", "buys and sells streamed live"),
    "backfilled": ("backfilled", "history read from a provider; sells "
                                 "visible inside that window"),
    "alerted_buys_only": ("alerted buys only", "only the buys RayTrack "
                          "alerted on — sells are not visible, so an open "
                          "bag is value if still held"),
}


def _money_row(label: str, v, why: str, tail: str = "") -> str:
    """A signed USD row, or the reason there is no figure -- never $0 for
    a value nobody measured."""
    if v is None:
        return f"{esc(label)} — {miss(why)}"
    return kv(label, signed(v), tail)


def _period_row(label: str, h: dict | None) -> str:
    """One horizon from `wallet_ledger.horizons`, as one row. An insufficient
    period says so; it is never answered from a shorter one (60D is not 30D)."""
    h = h or {}
    state = h.get("state")
    if state == "insufficient":
        days = h.get("days_covered")
        return (f"{esc(label)} — "
                + miss(f"unavailable: only {days:.0f} days of this wallet seen"
                       if days is not None else "not enough history seen"))
    if state != "measured":
        return f"{esc(label)} — {miss(h.get('why') or 'not measured')}"
    trades = (h.get("buys") or 0) + (h.get("sells") or 0)
    bits = []
    if h.get("win_rate") is not None:
        bits.append(f"{h['win_rate']:.0f}% wins of {h.get('graded_sells') or 0} "
                    "graded sells")
    bits.append(f"{trades} trade{'' if trades == 1 else 's'}")
    tail = esc(" · ".join(bits))
    if h.get("total_pnl_usd") is None:
        return f"{esc(label)} — {miss('no priced result')} <i>· {tail}</i>"
    return kv(label, signed(h["total_pnl_usd"]), f"P&amp;L · {tail}")


def wallet_record_card(q: dict | None, address: str, *, chain: str | None = None,
                       name: str | None = None, searched=(), others=(),
                       reason: str | None = None,
                       verdict: dict | None = None,
                       verdict_read: bool = False) -> str:
    """/wallet: one wallet's RECORDED money, from the ledger, in USD.

    `q` is `wallet_terminal.quick` -- the same book, horizons and coverage the
    dashboard's wallet page and /walletcheck read -- handed in, because this
    file imports nothing from services. None means the read failed, which is
    said as a failed read: "could not read its record" and "it has no record"
    are different sentences.

    `name` is the INVOKER's own name for the wallet, from their own list.

    `verdict` is its stored `data.wallet_verdicts` row; `verdict_read` says
    the command asked for one, so "not assessed yet" is printed only after
    a read that answered -- a caller that never asked shows no section.
    """
    # The address decides when no chain is handed in: an 0x wallet is never
    # headed "Solana" (`chains.chain_for`).
    chain = chains.chain_for(address, chain)
    cname = chains.get(chain).name
    head = f"👛 <b>WALLET</b> · {esc(cname)}"
    if name:
        head += f" · <b>{esc(name)}</b> <i>(on your list)</i>"
    L = [head, f"<code>{esc(address)}</code>"]
    live = (f"<code>/walletcheck {esc(address)}</code> "
            "<i>reads it live from the chain.</i>")
    if q is None:
        L += ["", miss(f"RayTrack's record could not be read: "
                       f"{reason or 'the store did not answer'}. "
                       "That is a failed read, not an empty record."),
              "", live]
        return fit(L)
    fin = q.get("financials") or {}
    prof = q.get("profile") or {}
    trades = fin.get("trades") or 0
    if not trades:
        where = (" or ".join(chains.get(c).name for c in searched)
                 if len(searched) > 1 else cname)
        L += ["", f"<i>RayTrack has recorded no trades for this wallet on "
                  f"{esc(where)}. Not seen trading is not a losing record.</i>",
              "", live]
        return fit(L)

    verified = fin.get("holding_verified")
    cov = q.get("coverage") or {}
    priced = cov.get("priced")
    money_rows = [
        _money_row("Total P&L", fin.get("total_pnl_usd"), "no priced result yet"),
        _money_row("Realised", fin.get("realised_usd"),
                   "no sell with a known cost yet"),
        _money_row("Unrealised", fin.get("unrealised_usd"),
                   "no open bag could be priced"),
        (kv("Open value", money(fin["value_usd"]),
            "" if verified else "value if still held")
         if fin.get("value_usd") is not None else ""),
        (kv("Open positions", str(fin["open_positions"]))
         if fin.get("open_positions") is not None else ""),
        kv("Trades", str(trades),
           f"{priced} priced" if priced is not None else ""),
    ]
    periods = [_period_row("30D", q.get("pnl_30d")),
               _period_row("60D", q.get("pnl_60d"))]
    mode = prof.get("coverage_mode")
    word, why = COVERAGE_WORDS.get(mode, (mode or "unknown", ""))
    cover_rows = [kv("Coverage", esc(word), esc(why)),
                  kv("Holdings", "verified" if verified else "not verified",
                     "against a balance read" if verified
                     else "no complete balance read stored")]
    held = [h for h in (q.get("holdings") or []) if h.get("value_usd")][:3]
    if held:
        cover_rows.append(kv("Top holdings", " · ".join(
            f"{esc(_ticker(h.get('symbol')))} {money(h['value_usd'])}"
            for h in held)))
    parts = [head, f"<code>{esc(address)}</code>",
             section("💰", "RECORDED P&L", money_rows, "all recorded trades, USD"),
             section("📅", "PERIODS", periods),
             section("🔍", "WHAT RAYTRACK CAN SEE", cover_rows)]
    if verdict_read or verdict:
        parts.append(wallet_verdict_section(verdict))
    if others:
        parts.append("<i>Also has trades on "
                     + ", ".join(esc(chains.get(c).name) for c in others)
                     + ": add the chain, e.g. </i><code>/wallet "
                     + f"{esc(address)} {esc(others[0])}</code>")
    parts.append(live)
    return blocks(parts)


def _quality_word(r: dict) -> str | None:
    """An evidence or quality word for a /topwallets row, ONLY when the row
    carries one. top_wallets is being extended with quality fields elsewhere,
    so each name is read defensively; a row without one shows nothing rather
    than a word nobody measured.

    THE ENGINE'S OWN NAMES FIRST. `services/wallet_quality` emits
    `trader_quality` and `evidence_state`; the guessed names below were
    written before it existed and matched none of them, so every row
    printed no verdict at all. Quality leads when it has been earned;
    an UNPROVEN wallet says how far its evidence got instead, because
    "unproven" alone does not tell a new wallet from a measured one.

    POOR IS A CONCERN, NOT A QUALITY (`wallet_quality`), so the word above
    never showed it: a POOR wallet's /toptraders row read "strong play ·
    measured" while the card's own fold says a play is proposed only when
    the record is "measured and not poor". It is said beside the word --
    POOR only, the one concern the card's own rule names."""
    word = _quality_base_word(r)
    if "POOR" in (r.get("concerns") or []):
        return f"{word} · poor" if word else "poor"
    return word


def _quality_base_word(r: dict) -> str | None:
    tq = r.get("trader_quality")
    ev = r.get("evidence_state")
    if isinstance(tq, str) and tq and tq != "UNPROVEN":
        return esc(tq.replace("_", " ").lower())
    if isinstance(ev, str) and ev:
        return esc(ev.replace("_", " ").lower())
    for k in ("evidence", "evidence_label", "evidence_level", "quality",
              "quality_label", "quality_band", "confidence"):
        v = r.get(k)
        if isinstance(v, dict):
            v = v.get("label") or v.get("band") or v.get("level")
        if isinstance(v, str) and v.strip() and len(v.strip()) <= 24:
            return esc(v.strip().lower())
    v = r.get("quality_score")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"quality {v:.0f}/100"
    return None


def top_wallets_card(res: dict) -> str:
    """/topwallets: `services.top_wallets.top_wallets(...)` as a card.

    Every figure is a field the service returned; a missing one is absent or
    said as missing, never filled. The universe note travels with the list,
    because a wallet outside the examined set is "not examined", not "not a
    top wallet".
    """
    res = res or {}
    period = str(res.get("period") or "30d")
    rows = res.get("rows") or []
    # THE ORDER IS SAID AS IT IS. `top_wallets` stable-sorts the wallets
    # past the evidence gate first (`evidence_gate` applied by default), so
    # "Ranked by measured P&L" sat over a list that was not in P&L order.
    gate = res.get("evidence_gate") if isinstance(res.get("evidence_gate"),
                                                 dict) else {}
    L = [f"🏆 <b>TOP WALLETS</b> · {esc(period.upper())}",
         ("<i>Tested wallets first, then by total P&amp;L from trades "
          "RayTrack recorded, USD</i>" if gate.get("applied") else
          "<i>Ranked by total P&amp;L from trades RayTrack recorded, USD</i>")]
    if not rows:
        L += ["", miss("No wallet has a measured result for this period yet.")]
    for i, r in enumerate(rows, 1):
        chain = chains.chain_for(r.get("wallet"), r.get("chain"))
        pnl = r.get("total_pnl_usd")
        line = (f"{i}. {_addr_link(chain, r.get('wallet') or '')} · "
                + (f"<b>{signed(pnl)}</b>" if pnl is not None
                   else miss("P&L not measured")))
        # The total is realised + the open bag (`wallet_ledger`), said apart
        # as `_tt_row` does: on `alerted_buys_only` the open half is value
        # IF STILL HELD -- RayTrack cannot see the sells.
        # Only when there is an open half to say: a total that IS its
        # realised figure needs no "= the same number realised" beside it.
        if pnl is not None and r.get("unrealised_usd") is not None:
            held_word = (" if still held"
                         if r.get("coverage_mode") == "alerted_buys_only"
                         else "")
            first = (f"{signed(r['realised_usd'])} realised"
                     if r.get("realised_usd") is not None
                     else "realised unknown"
                     if r.get("realised_state") == "unknown" else None)
            line += (" <i>= " + ", ".join(
                x for x in (first, f"{signed(r['unrealised_usd'])} open"
                                   f"{held_word}") if x) + "</i>")
        bits = []
        if r.get("win_rate") is not None:
            gs = r.get("graded_sells")
            bits.append(f"{r['win_rate']:.0f}% wins"
                        + (f" of {gs} sells" if gs else ""))
        if r.get("trades") is not None:
            bits.append(f"{r['trades']} trades")
        if r.get("tokens") is not None:
            bits.append(f"{r['tokens']} tokens")
        if chain != "solana":
            bits.append(esc(chains.get(chain).name))
        word = _quality_word(r)
        if word:
            bits.append(word)
        # A DO NOT FOLLOW found on the record or the address is said; the
        # thin-data kind stays unsaid here (missing history is not a bad
        # record), as on the alerts (`_follow_finding`).
        if _follow_finding(r):
            bits.append("do not follow")
        # One element per wallet, so fit() drops a whole entry, never half.
        L.append(line + ("\n    <i>" + " · ".join(bits) + "</i>" if bits else ""))
    notes = [esc(n) for n in (gate.get("note"),
                              (res.get("universe") or {}).get("note")) if n]
    if notes:
        L.append(folded(notes, "How this is ranked"))
    return fit(L)


def top_wallets_keyboard(periods, current: str) -> dict:
    """The periods top_wallets actually offers, one tap each. Rows packed by
    `fit_rows`, so every button in a row gets the same width."""
    btns = []
    for p in periods or ():
        data = cb("tpw", p)
        if data:
            btns.append({"text": ("✅ " if p == current else "") + str(p).upper(),
                         "callback_data": data.replace(":", "|", 1)})
    return {"inline_keyboard": fit_rows(btns)}


# /toptraders: rows per page. The service stores up to 30; a card shows ten.
TOP_TRADERS_PAGE = 10


def _tt_chain(res: dict) -> str | None:
    """The chain a top-traders card may NAME and link, or None.

    `guess=False`: an 0x token whose walk named no EVM chain -- the
    service's family placeholder "evm", or none -- is headed with no chain
    at all. `chain_for`'s Base default here headed `/toptraders 0x<an
    Ethereum token>` "· Base" with a dexscreener.com/base chart above "Not
    available on this chain" (the review): a wrong-chain claim and a dead
    link, the owner's report in miniature."""
    return chains.chain_for(res.get("token"), res.get("chain"), guess=False)


def _tt_head(res: dict) -> list[str]:
    chain = _tt_chain(res)
    token = res.get("token") or ""
    if chain not in chains.BY_KEY:
        return ["🏅 <b>TOP TRADERS</b>", f"<code>{esc(token)}</code>"]
    sym = res.get("symbol") or _short_addr(token)
    return [f"🏅 <b>TOP TRADERS</b> · "
            f"{token_link({'symbol': sym, 'mint': token}, chain)} · "
            f"<i>{esc(chains.get(chain).name)}</i>",
            f"<code>{esc(token)}</code>"]


def top_traders_progress(token: str, chain: str, budget: dict | None = None) -> str:
    """What /toptraders says at once, before the walk (edited when done)."""
    b = budget or {}
    pages = (b.get("newest_pages") or 0) + (b.get("earliest_pages") or 0)
    block = b.get("signature_block") or 1000
    # The launch search (the Cali report): more signatures only while the
    # newest ones have not reached the token's first transaction.
    launch = (f" ({(b['signature_calls'] + b['launch_signature_calls']) * block:,}"
              " to find the launch)"
              if b.get("signature_calls") and b.get("launch_signature_calls")
              else "")
    return "\n".join(_tt_head({"token": token, "chain": chain}) + [
        "",
        "⏳ <b>Reading this token's trade history…</b>",
        "<i>Up to "
        + (f"{b['signature_calls'] * block:,} "
           if b.get("signature_calls") else "")
        + "signatures" + launch + ", then the newest and the earliest "
          "transactions"
        + (f" ({pages * (b.get('page') or 100):,} at most)" if pages else "")
        + ". This message updates when it is done — usually under a "
          "minute.</i>"])


def _tt_coverage(cov: dict) -> list[str]:
    """The walk's coverage, said as what was read -- never as the token's
    whole history unless the walk reached its first trade."""
    if not cov:
        return []
    rows = []
    seen = cov.get("signatures_seen") or 0
    read = cov.get("transactions_read") or 0
    # A walk that did not reach the first signature saw a FLOOR of the
    # token's transactions (the Cali report): "at least", never a total.
    floor = not cov.get("complete") and (cov.get("more_history")
                                         or cov.get("reached_start") is False)
    rows.append(kv("Read", (f"{read:,} of {'at least ' if floor else ''}"
                            f"{seen:,}") if seen else "0", "transactions"))
    if cov.get("oldest_ts") and cov.get("newest_ts"):
        rows.append(kv("Span", f"{_day(cov['oldest_ts'])} → "
                               f"{_day(cov['newest_ts'])}",
                       "of the signatures walked"))
    if cov.get("complete"):
        rows.append(kv("Walk", "complete",
                       "reached the first trade; every transaction read"))
    else:
        bits = []
        if cov.get("more_history"):
            bits.append("older history not reached")
        if cov.get("unread_transactions"):
            bits.append(f"{cov['unread_transactions']:,} in between not read")
        if cov.get("stopped"):
            bits.append("stopped: " + esc(str(cov["stopped"])[:80]))
        rows.append(kv("Walk", "partial", "; ".join(bits)))
    if cov.get("trades") is not None:
        tail = (f"{cov['unpriced_trades']:,} unpriced"
                if cov.get("unpriced_trades") else "all priced")
        rows.append(kv("Trades", f"{cov['trades']:,} by "
                                 f"{cov.get('traders') or 0:,} wallets", tail))
    return rows


def _tt_px(v) -> str:
    """A per-token price to three significant figures, never in exponent
    form: a memecoin's $0.0000123 is not "$1.23e-05"."""
    v = float(v)
    if v >= 1:
        return f"${v:,.2f}"
    if v <= 0:
        return "$0"
    d = min(12, max(2, 2 - math.floor(math.log10(v))))
    return f"${v:.{d}f}"


def _tt_mark_note(mk: dict) -> str:
    """What the open bags were valued at, and when (the review: one dust
    trade's implied price re-marked every bag, unsaid). A walk stored
    before the median names its newest priced trade, as it did."""
    if not mk or mk.get("usd") is None:
        return "at the walk's price"
    n = mk.get("trades")
    floor = (f" of ${mk['min_usd']:,.0f}+" if mk.get("min_usd") else "")
    how = (f"median of the newest {n} trades{floor}"
           if n and n > 1 else f"the newest priced trade{floor}")
    return (f"valued at {_tt_px(mk['usd'])}: {how}"
            + (f", {_day(mk['ts'])}" if mk.get("ts") else ""))


def _tt_total_rank(r: dict) -> bool:
    """Whether a row was ranked by TOTAL P&L (realised + the open bag at
    the walk's price). A walk stored before that carries no basis and was
    ranked by realised alone -- its card says realised, as it did."""
    return r.get("pnl_basis") is not None or r.get("total_usd") is not None


#: The longest `unrealised_why` said inline on a /toptraders row.
_TT_WHY_MAX = 40


def _tt_row(r: dict, chain: str) -> str:
    """One trader: P&L on this token leads, then return, then the facts.
    One element, so fit() drops a whole trader and never half of one.

    THE RANK'S P&L IS SAID APART (the 2026-10-10 report). The lead is the
    total the rank used, and right beside it what it is made of -- realised
    exits, the open bag marked at the walk's price, or both. An
    unrealised-only trader is never shown a realised figure. A trader that
    sold out says nothing extra: its total IS its realised. Kept to a few
    words -- a longer row pushed the card's notes past Telegram's cap."""
    total_rank = _tt_total_rank(r)
    pnl = r.get("total_usd") if total_rank else r.get("realised_usd")
    line = (f"{r.get('rank')}. {_addr_link(chain, r.get('wallet') or '')} · "
            + (f"<b>{signed(pnl)}</b>" if pnl is not None
               else miss("not measured")))
    rl, ur = r.get("realised_usd"), r.get("unrealised_usd")
    split = total_rank and pnl is not None and (ur is not None
                                                or r.get("open_unmarked"))
    if split:
        if rl is not None and ur is not None:
            line += f" <i>= {signed(rl)} realised, {signed(ur)} open</i>"
        elif ur is not None:
            # No realised figure is "never sold" or UNKNOWN (it sold, and
            # no sale could be priced) -- the review: unknown is not zero.
            line += (" <i>unrealised; realised unknown</i>"
                     if (r.get("realised_state") == "unknown"
                         or (r.get("realised_state") is None
                             and (r.get("sells") or 0) > 0))
                     else " <i>unrealised</i>")
        else:
            # WHY it is not marked, when the walk said and it is short: a
            # bare "open bag not marked" left the reader guessing whether
            # the price, the cost or the read was missing. A long reason
            # goes to the card's fold instead (`top_traders_card`).
            why = r.get("unrealised_why")
            line += (f" <i>realised; open bag not marked: {esc(why)}</i>"
                     if why and len(str(why)) <= _TT_WHY_MAX
                     else " <i>realised; open bag not marked</i>")
    if r.get("return_pct") is not None:
        line += f" · {moved(r['return_pct'])}" + (" realised" if split
                                                  else "")
    if r.get("strong"):
        # The play cleared the strong rule; the WALLET's quality is still
        # its own ledger's word, below.
        line += " · <b>strong play</b>"
    bits = [f"{r.get('trades') or 0} trades "
            f"({r.get('buys') or 0}b/{r.get('sells') or 0}s)"]
    # Entry and exit quality against the whole read; each only when known.
    if r.get("entry_rank") is not None:
        bits.append(f"buyer #{r['entry_rank']}")
    if r.get("entry_vs_low") is not None:
        bits.append(f"entry {r['entry_vs_low']:.1f}x the low")
    if r.get("exit_capture") is not None:
        bits.append(f"exit at {r['exit_capture']:.0f}% of the high")
    if r.get("graded_sales"):
        bits.append(f"{r.get('profitable_sales') or 0}/{r['graded_sales']} "
                    f"sales in profit")
    # Tokens it moved out without selling left the bag (`legs_of`): what
    # they fetched happened in another wallet, so it is said, not priced.
    gone = ("sold, sent the rest away" if r.get("transfers_out")
            else "sold out")
    if r.get("still_holding"):
        bits.append("still holding" + (", sent some away"
                                       if r.get("transfers_out") else ""))
    elif r.get("hold_seconds") is not None:
        bits.append(f"held {_hold(r['hold_seconds'])} · {gone}")
    elif r.get("status") == "sold_out":
        bits.append(gone)
    if r.get("confidence") and r["confidence"] != "all_priced":
        bits.append(f"{r.get('priced_trades') or 0} of {r.get('trades') or 0} "
                    f"priced")
    if r.get("unbacked_sells"):
        bits.append("bought before the window read")
    word = _quality_word(r) if r.get("in_ledger") else None
    if word:
        bits.append(word)
    return line + "\n    <i>" + " · ".join(bits) + "</i>"


def top_traders_card(res: dict, page: int = 0) -> str:
    """/toptraders: `services.top_traders.result(...)` as a card.

    Ranked by TOTAL P&L ON THIS TOKEN (realised + the open bag at the
    walk's price; a walk stored before that, by realised), and said so on
    the card: the ranking is not the wallet's quality, and the 30 are a
    candidate pool,
    not thirty good wallets. A wallet's evidence word appears only when its
    own ledger has one. Every figure is a field the service returned.
    """
    res = res or {}
    # Rows exist only for a walk on a chain this bot walks, which names it;
    # the fallback is for a row-less card's wallet links, never its head.
    chain = _tt_chain(res) or chains.chain_for(res.get("token"),
                                               res.get("chain"))
    L = _tt_head(res)
    state = res.get("state")
    rows = res.get("rows") or []
    if state in ("UNSUPPORTED", "BUSY", "FAILED", "UNAVAILABLE",
                 "RATE_LIMITED") and not rows:
        word = {"UNSUPPORTED": "Not available on this chain",
                "BUSY": "Another walk is running",
                "UNAVAILABLE": "History provider not configured",
                "RATE_LIMITED": "History provider is rate-limiting"}.get(
                    state, "The walk failed")
        L += ["", f"⚠️ <b>{esc(word)}</b>",
              miss(str(res.get("why") or "no reason was recorded")),
              miss("A failed read is not a finding: nothing is said about "
                   "who traded this token.")]
        return fit(L)
    if res.get("status") in ("running", "stalled") and not rows:
        L += ["", miss("Still reading — this card updates when it is done."
                       if res["status"] == "running" else
                       "This walk stopped without finishing; ask again.")]
        return fit(L)
    cov = section("📜", "COVERAGE", _tt_coverage(res.get("coverage") or {}))
    if cov:
        L.append(cov)
    # WHAT THE RANKING IS OVER (the 2026-10-15 Cali report): a walk that
    # read part of the token's history ranks the most profitable IN WHAT
    # WAS READ -- never the token's top 30 -- and says so above the rows,
    # in the service's words (`top_traders.scope_of`). A complete walk's
    # card is unchanged.
    scope = res.get("scope") if isinstance(res.get("scope"), dict) else None
    partial = bool(scope and scope.get("complete") is False
                   and scope.get("headline"))
    if partial:
        L += ["", f"⚠️ <b>{esc(str(scope['headline']))}</b>"
              + (f" — <i>{esc(str(scope['caveat']))}</i>"
                 if scope.get("caveat") else "")]
    total = len(rows)
    pages = max(1, -(-total // TOP_TRADERS_PAGE))
    page = max(0, min(int(page or 0), pages - 1))
    part = rows[page * TOP_TRADERS_PAGE:(page + 1) * TOP_TRADERS_PAGE]
    by_total = (res.get("rank_basis") == "total"
                or any(_tt_total_rank(r) for r in rows))
    # Raw: `sec` escapes its scope.
    where = "in what was read" if partial else "on this token"
    basis = (f"total P&L {where}, USD" if by_total
             else f"realised P&L {where}, USD")
    mk = (res.get("mark") or (res.get("coverage") or {}).get("mark") or {})
    floor_usd = res.get("rank_min_size_usd")
    dust = int(res.get("dust") or 0)
    if not part:
        L += ["", miss(("No wallet has a realised result or a priced open "
                        "bag on this token in what was read" if by_total else
                        "No wallet has a realised result on this token in "
                        "what was read") + (
                           f" ({res['unmeasured']} traded without a priced "
                           f"{'cost' if by_total else 'sale'})"
                           if res.get("unmeasured") else "") + ".")
              if not dust else
              miss(f"No wallet traded it on a real size in what was read: "
                   f"{dust:,} with a P&L, every one under the "
                   f"${float(floor_usd or 0):,.0f} size floor (counted, not "
                   f"ranked).")]
    else:
        a = page * TOP_TRADERS_PAGE + 1
        L += ["", sec("🏅", f"RANKED {a}–{a + len(part) - 1} OF {total}",
                      basis)]
        L += [_tt_row(r, chain) for r in part]
    cap = res.get("candidate_cap") or 30
    rcap = res.get("realised_cap") or cap
    # HOW THE POOL WAS FILLED, for THIS walk (master prompt 2026-10-14,
    # section 5): an "interleaved" walk is exactly `cap` unique wallets in
    # turn from total / realised / return %; an older walk (`by_total`
    # stored, no rule) was the union of those cuts and keeps its words.
    interleaved = res.get("pool_rule") == "interleaved"
    # THE COUNT, NOT THE CAP (the review): "30 in turn" sat under "RANKED
    # 1–3 OF 3". An interleaved walk holds min(cap, ranked) wallets.
    held = min(int(cap), total)
    floor = f"{float(res.get('return_min_cost_usd') or 0):,.0f}"
    # Kept SHORT: the notes are one element, and a card of ten long rows
    # leaves them about 800 characters before fit() drops the whole block.
    notes = [
        ("Ranked by total P&amp;L on <b>this token only</b> — realised + "
         "open bag (unrealised, " + _tt_mark_note(mk) + ")"
         + (f"; {held} in turn by total, realised, return %"
            + (f" (up to {cap})." if held < int(cap) else ".")
            if interleaved else
            # Only a walk ranked over the union says so (`by_total` stored).
            (f"; the top {rcap} by realised stay in too"
             + (f", and the best returns on ${floor}+ cost."
                if res.get("return_extra") else ".")
             if res.get("by_total") is not None else "."))
         if by_total else
         "Ranked by realised P&amp;L on <b>this token only</b>.")
        + " Candidates, not good wallets: quality is the wallet's own "
          "ledger's.",
        "A trade is its fee payer's; exchanges, routers and pools are left "
        "out"
        + (f" ({res['excluded_count']})" if res.get("excluded_count") else "")
        + ".",
        "Realised counts priced trades only: an unpriced payment is never "
        "$0. Holding or sold out is within what was read.",
        "A strong play made money by a margin on a real size; it is proposed"
        " only if the wallet's own record is measured and not poor. Entry "
        "and exit are against the low and the high read.",
    ]
    # The pool's basis, once (owner, 2026-10-11): 100 only above a verified
    # $50M market cap -- more candidates, never 100 good wallets -- and a
    # fallback to 30 says why. The common case (a verified cap under the
    # line) says nothing: the notes are one element near its budget, and a
    # walk from before the rule has no reason to give.
    pool = res.get("pool") if isinstance(res.get("pool"), dict) else {}
    if pool.get("why") and (pool.get("basis") == "fallback"
                            or int(cap or 30) > 30):
        notes.append(f"Top {cap}: {esc(str(pool['why']))}.")
    cv = res.get("coverage") or {}
    if cv and not cv.get("complete"):
        notes.append("Partial walk: a wallet whose trades fell outside what "
                     "was read is absent, not unprofitable.")
    if floor_usd is not None and dust:
        # The size floor (the Cali report: "$2.52 on $19.86" ranked #3).
        notes.append(f"{dust:,} with a P&amp;L on a position under "
                     f"${float(floor_usd):,.0f} priced: counted, not ranked.")
    if res.get("queued") is not None and total:
        notes.append(f"{res['queued']} of {total} queued for a full history "
                     "read.")
    # The reasons too long for a row (`_tt_row`), once each.
    long_why = list(dict.fromkeys(
        str(r["unrealised_why"]) for r in part
        if r.get("open_unmarked") and r.get("unrealised_why")
        and len(str(r["unrealised_why"])) > _TT_WHY_MAX))[:2]
    notes += [f"An open bag not marked: {esc(w)}." for w in long_why]
    L.append(folded(notes, "How this is ranked"))
    return fit(L)


def top_traders_keyboard(run_id, page: int, total: int) -> dict | None:
    """Page through the stored candidates. The run id travels, not the
    token: the page is read from the stored run, never walked again."""
    pages = -(-int(total or 0) // TOP_TRADERS_PAGE)
    if pages <= 1 or run_id is None:
        return None
    btns = []
    for p in range(pages):
        data = f"ttr|{run_id}|{p}"
        if not fits_callback(data):
            continue
        a = p * TOP_TRADERS_PAGE + 1
        b = min(total, (p + 1) * TOP_TRADERS_PAGE)
        btns.append({"text": ("✅ " if p == page else "") + f"{a}–{b}",
                     "callback_data": data})
    return {"inline_keyboard": fit_rows(btns)} if btns else None


def wallet_chain_ask(address: str) -> str:
    """Which chain did you mean? Asked, never guessed.

    A token address can be looked up -- an index will say where it trades. A
    WALLET cannot: the same forty hex digits exist on Ethereum and on Base at
    the same moment, usually holding different things and with different
    histories. There is no lookup that resolves it, only a choice.

    Answering it silently was the tempting option and the wrong one. A card
    headed with the right address and filled with the other chain's balances is
    worse than a question, because nothing on it looks wrong.
    """
    return "\n".join([
        "🔗 <b>Which chain?</b>", "",
        f"<code>{esc(address)}</code>", "",
        "<i>This address is valid on every EVM chain at once, and holds "
        "different things on each. I will not guess which one you meant.</i>",
    ])


def wallet_chain_keyboard(address: str) -> dict:
    """One button per EVM chain, keyed by chain rather than by index.

    The address does not travel in the callback: Telegram allows 64 bytes and
    the prefix plus a 42-character address leaves no room to grow. The chat
    already has the address on screen in the message this replies to, and the
    handler reads it from there.
    """
    return {"inline_keyboard": [[
        {"text": c.name, "callback_data": f"a:wc:{c.key}:{address}"}
        for c in chains.EVM_CHAINS
    ]]}


def _span_short(secs: int) -> str:
    m, s = divmod(max(0, int(secs)), 60)
    return f"{m}m {s}s" if m else f"{s}s"


def scan_busy(running_ca: str | None, wanted_ca: str, running_for: int) -> str:
    """One scan at a time, with a way out of the one.

    Reported live: a scan stalled on an explorer that would not answer, and
    every attempt for the next several minutes replied "You already have a scan
    running. One at a time." -- true, unhelpful, and with nothing on it the
    reader could press. A rule that cannot be escaped is a hang with better
    manners.

    Says WHAT is running and for how long, because the answer to "should I
    cancel this" is completely different when the thing in the way is the same
    token you just asked about, or has been going twenty seconds rather than
    six minutes.
    """
    same = (running_ca or "").lower() == (wanted_ca or "").lower()
    L = ["⏳ <b>A scan is already running here</b>", ""]
    if running_ca:
        L.append(f"<code>{esc(running_ca)}</code>")
        L.append(f"<i>running for {_span_short(running_for)}"
                 + (" — the same token you just asked for" if same else "")
                 + "</i>")
    else:
        L.append(f"<i>started {_span_short(running_for)} ago</i>")
    L += ["", "<i>One at a time, because they share the same rate limits. You "
              "can stop that one and start this one instead.</i>"]
    return fit(L)


def scan_busy_keyboard(wanted_ca: str, top_n: int = 50) -> dict:
    """Stop the running scan and start this one, or leave it alone.

    The address rides in the callback: "a:sx:" plus a Solana mint is fifty
    bytes of Telegram's sixty-four, so it fits on every chain this reads.
    """
    return {"inline_keyboard": [
        [{"text": "🛑 Cancel it and scan this", "callback_data": f"a:sx:{wanted_ca}"}],
        [{"text": "Leave it running", "callback_data": "a:sk"}],
    ]}


def scan_cancelled(ca: str | None, because: str = "you cancelled it") -> str:
    """What the abandoned progress message becomes.

    Left saying what happened rather than deleted. A progress bar that simply
    vanishes reads as a crash, and this one stopped for a reason somebody chose.
    """
    head = "🛑 <b>Scan stopped</b>"
    if ca:
        head += f" — <code>{esc(ca)}</code>"
    return f"{head}\n\n<i>{esc(because)}. Nothing was changed.</i>"


# The largest few are always worth printing, whatever they are worth.
MIN_HOLDINGS_SHOWN = 5
MAX_HOLDINGS_SHOWN = 8


def _holdings(positions, usd_total, position_count=None):
    """Which holdings to print, and how many were left out.

    A holding worth less than a thousandth of the wallet is an airdrop rather
    than a position, and that rule is why a $625k wallet stopped listing five
    rows of $1-to-$143 dust under the one position that mattered.

    But it is a rule about the TAIL, and it was deciding the whole list. On a
    $60.7k wallet the line lands at $60.70, so a real portfolio of eight
    positions printed as one row and "and 7 smaller" -- which is a footnote,
    not a holdings list, and the reader cannot tell a wallet holding one thing
    from a wallet holding eight.

    So the largest few are always shown, and the dust line only decides how far
    past them to go. Both cards read this, because two blocks that "should"
    agree about what a holding is are the drift this file keeps being fixed for.
    """
    rows = sorted(positions or [], key=lambda p: -(p.get("usd") or 0))
    floor = max(50, (usd_total or 0) * 0.001)
    keep = [p for p in rows if (p.get("usd") or 0) >= floor]
    if len(keep) < MIN_HOLDINGS_SHOWN:
        # Padded up to the largest few, but never with dust. Filling the list
        # out of whatever is left produced four rows reading "$0" under the one
        # holding that mattered -- which is worse than a short list, because a
        # row that shows nothing still looks like a finding.
        keep = [p for p in rows if (p.get("usd") or 0) >= 1][:MIN_HOLDINGS_SHOWN] or keep
    keep = keep[:MAX_HOLDINGS_SHOWN]
    # Counted against what the wallet actually holds, not against the rows that
    # happened to be carried: a scan trims the list before it reaches a card.
    total = max(int(position_count or 0), len(rows))
    return keep, max(0, total - len(keep))


# ------------------------------------------------------------- tracking --
#
# Tracking is the answer to a bot that used to reply to its own alerts six
# times. An alert is a signal; a subscription is somebody saying they want the
# recurring work done. These cards are the second half, and they follow the
# same rule as every other card here: nothing is printed that the payload does
# not actually carry.
#
# The event NAMES arrive on the events themselves (`label`), written by
# services/tracking_service.py. This file does not know the vocabulary and must
# not learn it -- a second copy here is exactly the drift audit/worth.py
# exists to make inexpressible.


def _tracking_left(raw) -> str | None:
    """Time left on a tracking subscription, for every card that prints it.

    Three readings used to be two: no expiry recorded (None, never "ended"),
    at or past it ("expiring now"), else the words. And now a fourth: "Until
    I stop" (owner 2026-11-06) is a clock a century out, which printed
    "36500d left". `cardkit.endless` is the one test."""
    if raw is None:
        return None
    if cardkit.endless(raw):
        return "until you stop it"
    if int(raw) <= 0:
        return "expiring now"
    return f"{_expiry_words(raw)} left"


def _expiry_words(seconds) -> str:
    """How long is left, in the units somebody glancing at a phone reads."""
    s = int(seconds or 0)
    if s <= 0:
        return "expired"
    if s < 3600:
        return f"{max(1, s // 60)}m"
    if s < 86400:
        return f"{s // 3600}h {(s % 3600) // 60}m".replace(" 0m", "")
    return f"{s // 86400}d {(s % 86400) // 3600}h".replace(" 0h", "")


def tracking_line(state: dict | None) -> str:
    """The one line every card that mentions a token carries.

    SS9: there is never hidden tracking. A token nobody subscribed to says OFF
    rather than saying nothing, because an absent line reads as "not
    applicable" and this has to read as "not happening".
    """
    st = state or {}
    if not st.get("tracking"):
        status = (st.get("status") or "").lower()
        if status in ("paused", "expired", "stopped"):
            return f"🔕 <b>Tracking:</b> <i>{esc(status)}</i>"
        return "🔕 <b>Tracking:</b> <i>off</i>"
    # Three cases, and two of them used to print the same nonsense.
    #
    # `_expiry_words` answers "how long is left" and returns "expired" for
    # anything at or below zero, which this line then wrapped as "expires in
    # expired". Worse, a subscription with NO expiry recorded took the same
    # path -- so "we do not know when this ends" and "this has already ended"
    # rendered identically, and neither of them was what the line said.
    raw = st.get("expires_in")
    if raw is None:
        return "🔔 <b>Tracking:</b> active"
    if cardkit.endless(raw):
        return "🔔 <b>Tracking:</b> active · <i>until you stop it</i>"
    if int(raw) <= 0:
        return "🔔 <b>Tracking:</b> active · <i>expiring now</i>"
    return (f"🔔 <b>Tracking:</b> active · "
            f"<i>expires in {esc(_expiry_words(raw))}</i>")


def track_keyboard(chain: str, token: str, state: dict | None = None) -> dict:
    """The tracking PANEL's buttons (`cardkit.track_controls`).

    callback_data must stay under Telegram's 64 bytes, so every button goes
    through `cb()`: a prefix that grows later drops the button rather than
    making Telegram reject the whole card.

    Two buttons a row, and STOP on its own. Three controls across a phone puts
    "🛑 Stop" a thumb's width from "⏸ Pause", and those are not equivalent
    mistakes -- one is recoverable in a tap and the other ends the
    subscription. The same reason `Confirm` exists for unwatch-all.

    Off, the first button is "Track this token" and it STARTS tracking
    (`a:tk:on`), not the form. Reported: "It keeps on looping between images
    I sent. It doesn't actually start the tracking for a token." -- the form's
    commit sat at the bottom of thirty buttons. A button that says Track now
    tracks; the form is for CHANGING a subscription that exists.

    An ALERT does not carry these: it carries ONE `cardkit.track_button`
    whose label is the room's state (CARD SYSTEM v3), and that button opens
    this panel.
    """
    return {"inline_keyboard": cardkit.track_controls(chain, token, state)}


def watch_venues(hit: dict) -> bool:
    """Does this watch buy's card carry the venue row: a DETAIL card ($1k+
    or a dormant first buy, `watch_tier`) -- the ONE decision the room's
    send and the home copy both read."""
    return watch_tier(hit) in DETAIL_TIERS


def alert_keyboard(chain: str, token: str, wallet: str | None,
                   state: dict | None = None, venues: bool = False) -> dict:
    """A wallet alert's buttons (CARD SYSTEM v3): the copy row first --
    "if a wallet buys, at least let me copy it" -- then ONE tracking button
    whose label is this room's state ("🔔 Track token" / "⚙️ Tracking on" /
    "▶️ Resume tracking"; SS9, tracking is never hidden). With no state --
    the home room's copy of an alert raised in another room -- the copy row
    alone: tracking is a fact about a room, and a card routed from elsewhere
    does not know this room's.

    `venues` (a $1k+ watch buy, `watch_tier`; owner, 2026-10-28: "use the
    best formatting that tg can provide"): the token's trading sites as one
    row of url buttons between the copy row and the tracking button -- one
    tap from a big buy to a place to act on it."""
    return cardkit.keyboard(cardkit.copy_buttons(wallet, token),
                            cardkit.venue_row(chain, token) if venues else [],
                            cardkit.track_button(chain, token, state))


# ---------------------------------------------------------------------------
# Market signals on a watched token (CARD SYSTEM v3, ALERT budget): the
# volume surge and the coordinated buy, sent by `services/wallet_alpha_alerts`
# to the home room. Pure: the service hands over the watch row, the verdict,
# the crowd it read and the dashboard url.
# ---------------------------------------------------------------------------

def volume_surge_card(watch: dict, verdict: dict,
                      dashboard: str | None = None) -> str:
    """'📊 VOLUME 7.1x · $HIGGS'. THE CARD IS THE REFUSALS:
    `intel/volume_regime` spends most of itself deciding this is not a
    spike, not wash and not one large buy, so the card says how many
    readings held and whether the buyer count broadened -- the sentence
    that separates more people arriving from the same people trading
    more. A broadening test that could not run is said, never implied."""
    token = watch.get("token")
    chain = chains.chain_for(token, watch.get("chain"))
    ratio = verdict.get("ratio")
    held = verdict.get("sustained")
    # `sustained` counts the recent readings at or over the bar, NOT a run:
    # [over, under, over] passes with 2, and "in a row" claimed a streak.
    of = verdict.get("recent_n") or held
    # `recent_usd` is the PEAK of the recent readings (what the head's
    # ratio divides) and `baseline_usd` the AVERAGE of the earlier ones:
    # "Volume $1.9M 24h · was $268k" passed a peak off as the volume now and
    # an average as one earlier reading.
    base, peak = verdict.get("baseline_usd"), verdict.get("recent_usd")
    if verdict.get("buyers_ratio"):
        buyers = cardkit.row("Buyers", cardkit.mult(verdict["buyers_ratio"]),
                             "more people, not more trades")
    elif verdict.get("why_buyers"):
        buyers = cardkit.row(
            "Buyers", missing="counts unavailable, broadening not tested")
    else:
        buyers = None
    return cardkit.card(
        # No symbol on the watch is the short CA linked to its chart, never
        # "$?" (the ONE `_token_slot`).
        cardkit.head("volume", cardkit.mult(ratio) if ratio else None,
                     tag=None if ratio else "VOLUME SURGE",
                     slot_html=_token_slot(chain, token, watch.get("symbol"))),
        top=[cardkit.sub(f"Held {held} of the last {of} readings",
                         "not one spike") if held else None],
        panel_html=cardkit.panel(
            cardkit.row("Volume", money(peak),
                        f"avg before {money(base)}" if base is not None
                        else None, qualifier="24h peak")
            if peak is not None else None,
            buyers,
            cardkit.row("MC", money(watch["latest_mc"]))
            if watch.get("latest_mc") else None),
        foot=[cardkit.ca(token), cardkit.meta(chain=chain,
                                              dashboard=dashboard)],
        budget=cardkit.ALERT, name="volume_surge_card")


#: The coordination kinds as line-1 words. Never VERIFIED: no bundle-proof
#: source is read, so a group is at most BUNDLE-LIKE.
_COORD_TAG = {"BUNDLE-LIKE": "BUNDLE-LIKE", "COORDINATED ACTIVITY": "COORDINATED",
              "COORDINATED": "COORDINATED",
              "POSSIBLE CLUSTER": "POSSIBLE CLUSTER"}

#: A coordinated group older than this when its card is built says how long
#: ago it bought: the pass looks back 6h, so a card can be hours late.
COORD_LATE_S = 15 * 60


def coordinated_card(watch: dict, group: dict, crowd: dict | None = None,
                     dashboard: str | None = None) -> str:
    """'🕸 BUNDLE-LIKE · 4 WALLETS · $HIGGS'. THE CARD'S JOB IS THE
    QUALIFIER: "six wallets, $31k, within eleven seconds" reads as proof of
    a bundle and is not one -- a tight window is a PATTERN, nothing here says who controls a wallet, and no bundle-proof
    source is read. So the evidence leads, the reason line says it is not
    proof and never verified, the basis is a row, and the word verified
    never stands as a claim. `crowd` is `token_intel.crowd` with its words:
    linked wallets counted once."""
    token = watch.get("token")
    chain = chains.chain_for(token, watch.get("chain"))
    n = int(group.get("wallets") or 0)
    tag = _COORD_TAG.get(str(group.get("kind") or "").upper(), "COORDINATED")
    crowd = crowd or {}
    words = crowd.get("words") or f"<b>{n}</b> wallet{'' if n == 1 else 's'}"
    if cardkit.width(words) > cardkit.LINE_MAX:
        ind = crowd.get("independent")
        words = (f"<b>{n}</b> wallets · <b>{int(ind)}</b> independent"
                 if ind is not None else f"<b>{n}</b> wallets")
    why = (cardkit.why("linked", "Not proof of common ownership · never verified")
           if crowd.get("note") else
           cardkit.why("reason", "Not proof of a bundle · never verified"))
    span = group.get("span_seconds")
    basis = group.get("basis")
    # The sum skips an unpriced buy (it adds nothing), so with any unpriced
    # member trade the figure is a FLOOR: "at least $X", never the total.
    usd = group.get("usd")
    floor = bool(group.get("unpriced"))
    in_row = cardkit.row("In", cardkit.usd(usd, floor=floor) if usd else None,
                         qualifier="combined", missing="unpriced")
    # A group can be found hours after it bought (a watch opened later, rows
    # landing late, the per-pass cap): with no time, the card read as
    # happening at send time. The age goes on a LATE card only (`ago`), and
    # it outranks the span when only one of them fits.
    first = group.get("first_ts")
    late = (cardkit.ago(first)
            if first and time.time() - float(first) > COORD_LATE_S else None)
    span_t = f"within {cardkit.dur(span)}" if span is not None else None
    both = _with_tails(in_row, span_t, late)
    in_row = (_with_tails(in_row, late) if late and not both.endswith(late)
              else both)
    return cardkit.card(
        cardkit.head("coordinated", None, tag=f"{tag} · {n} WALLETS",
                     slot_html=_token_slot(chain, token, watch.get("symbol"))),
        top=[words, why],
        panel_html=cardkit.panel(
            in_row,
            cardkit.row("MC", money(watch["latest_mc"]))
            if watch.get("latest_mc") else None,
            cardkit.row("Basis", missing=cardkit.clip(basis, 44))
            if basis else None),
        foot=[cardkit.ca(token), cardkit.meta(chain=chain,
                                              dashboard=dashboard)],
        budget=cardkit.ALERT, name="coordinated_card")


def coordinated_keyboard(group: dict, token: str | None) -> dict:
    """[📋 Copy CA]: the token's address, whole."""
    return cardkit.keyboard(cardkit.copy_buttons(None, token))


def tracking_panel(state: dict, token: str, symbol=None,
                   vocab: dict | None = None) -> str:
    """The configuration screen: what is on, what it costs, how to change it
    (CARD SYSTEM v3: the state on line 1, what it checks in the box, the
    cost in the meta, the CA to copy).

    `vocab` carries the interval and event names from the service, for the same
    reason the events carry their own labels. When it is absent the panel still
    renders -- it prints the raw keys rather than pretending to know them.

    The cost line is the point of the whole feature and is stated rather than
    implied: a subscription that reads only rows the bot already wrote costs
    nothing, and the card says so, because "quiet" and "free" are different
    promises and somebody choosing between them deserves both.
    """
    vocab = vocab or {}
    names = vocab.get("events") or {}
    state = state or {}
    # The ticker, from the argument or from the state the caller read -- and
    # the SHORTENED address (linked) rather than the words "this token" when
    # neither has one. Reported: a panel headed "Track this token" over a
    # bare 44-character mint; "this token" names nothing.
    sym = symbol or state.get("symbol")
    slot = _token_slot(state.get("chain"), token, sym)

    if not state.get("tracking"):
        status = (state.get("status") or "").lower()
        word = status.upper() if status in ("paused", "expired", "stopped") else "OFF"
        return cardkit.card(
            cardkit.head("settings", tag=f"TRACKING {word}", slot_html=slot),
            top=["Nothing is being checked and nothing is being spent on "
                 "this token",
                 "Alerts still arrive when a wallet trips one: tracking is "
                 "what tells you the rest"],
            foot=[cardkit.ca(token)], budget=cardkit.PANEL,
            name="tracking_panel")

    # Three cases for the time left, and two of them used to print the same
    # nonsense: `_expiry_words` returns "expired" at or below zero, and a
    # subscription with NO expiry recorded took the same path -- so "we do
    # not know when this ends" and "this has already ended" rendered
    # identically.
    left = _tracking_left(state.get("expires_in"))
    if left == "until you stop it":
        left = "Until you stop it"
    ivals = state.get("intervals") or []
    evs = state.get("events") or []
    rows = [cardkit.row("Checks", f"every {esc(' · '.join(ivals))}" if ivals
                        else None, missing="no interval set")]
    # Display names, and the raw key only when the service did not supply
    # one -- `price_move, mcap_move, liquidity_drop, volume_spike,
    # wallet_buy` was 79 characters of internal identifiers on a screen 36
    # wide.
    shown = [names.get(e, e.replace("_", " ")) for e in evs]
    shown = [x[:1].upper() + x[1:] for x in shown]
    # One per line past three: a comma list this long wraps into an
    # unreadable block on a phone, and the whole point of the panel is to
    # see at a glance what is switched on.
    events_box = None
    if not shown:
        rows.append(cardkit.row("Tells you about", missing="nothing selected"))
    elif len(shown) > 3:
        events_box = _kit_section("Tells you about", [esc(x) for x in shown])
    else:
        rows.append(cardkit.row("Tells you about", esc(", ".join(shown))))

    th = state.get("thresholds") or {}
    bands = []
    if "price_move" in evs and th.get("price_pct"):
        bands.append(f"price ±{th['price_pct']:.0f}%")
    if "mcap_move" in evs and th.get("mcap_pct"):
        bands.append(f"mcap ±{th['mcap_pct']:.0f}%")
    if "liquidity_move" in evs and th.get("liquidity_pct"):
        bands.append(f"liquidity ±{th['liquidity_pct']:.0f}%")
    if "volume_spike" in evs and th.get("volume_x"):
        bands.append(f"volume {th['volume_x']:.1f}×")
    if "wallet_add" in evs and th.get("add_usd"):
        bands.append(f"adds over {money(th['add_usd'])}")
    if "wallet_reduce" in evs and th.get("reduce_pct"):
        bands.append(f"reduces over {th['reduce_pct']:.0f}%")
    if "position_cross" in evs and th.get("position_usd"):
        bands.append(f"position over {money(th['position_usd'])}")
    if bands:
        # money() is already escaped; escaping the joined string again
        # printed "&amp;lt;$1".
        rows.append(f"Thresholds <b>{' · '.join(bands)}</b>")

    # What it has actually done, which is also what it has actually cost.
    # Printed only once there is something to report: "0 checks, 0 calls"
    # on a subscription one minute old says nothing and looks like a fault.
    if state.get("checks"):
        rows.append(cardkit.row(
            "So far", f"{state['checks']} checks",
            f"{state.get('events_fired') or 0} told you · "
            f"{state.get('no_change') or 0} quiet",
            f"{state.get('provider_calls') or 0} lookups"))
    if not state.get("costs_provider_calls"):
        cost = "reads only what the bot already recorded, no lookups"
    elif state.get("market_paced"):
        # Said rather than done quietly. The wallet half runs at the chosen
        # cadence; the price half is slower, and a form that accepted 5m
        # and then read a market every 30 without saying so would be doing
        # something other than what it showed.
        mins = int(state.get("market_min_interval") or 0) // 60
        cost = (f"wallet events every {esc(ivals[0] if ivals else '—')}; "
                f"price and liquidity at most every {mins}m")
    else:
        cost = None
    return cardkit.card(
        cardkit.head("settings", tag="TRACKING ON", slot_html=slot),
        top=[cardkit.sub(left or "no end time recorded")],
        panel_html=cardkit.panel(*rows),
        sections=[events_box],
        foot=[cardkit.ca(token), _kit_meta(cost)],
        budget=cardkit.PANEL, name="tracking_panel")


# The wallet events a tracking card can show, in the card's words. Written
# here rather than taken from the service so `audit/` keeps importing nothing
# from `services/` -- the architectural rule this package exists under. A
# score is never one of them: a digest says scores moved, in words, and the
# numbers are on the dashboard (CARD SYSTEM v3, P7).
_WALLET_BUY_KINDS = ("buy", "dca", "new_token", "alert", "large_position")


def _ends_bit(expires_at) -> str | None:
    """"ends in 8h 59m" / "ending now" -- never "expires in expired", which
    the three-state `_expiry_words` once produced -- or None with no end."""
    if not expires_at:
        return None
    secs = int(expires_at) - int(time.time())
    return f"ends in {cardkit.dur(secs)}" if secs > 0 else "ending now"


def _since_window(sub: dict, keys=("last_check_ts", "starts_at")) -> list:
    """A digest's window for its meta line: "since 00:52 UTC" (what this
    check covered) and when tracking ends."""
    since = max(int(sub.get(k) or 0) for k in keys)
    return [f"since {cardkit.clock(since)}" if since else None,
            _ends_bit(sub.get("expires_at"))]


def _wallet_entries(events: list) -> list[dict]:
    """The wallet's events as ONE entry per trade.

    One observation satisfies several ticked events at once -- a buy, a new
    token, a DCA, a named alert, a large position -- and three lines about
    one buy is noise wearing a checkbox. So they merge on (token, side, ts):
    the side says what happened, the extras become words beside it, and a
    large position's figure (what the WALLET is worth) never stands in for
    what the trade cost.

    An event `wallet_tracking.evaluate` marks `trade` False is a SIGHTING
    (a scan holder, a top trader, an early buyer): side "seen", never a
    buy -- "Bought $TOK · unpriced" for a wallet a scan merely listed was a
    buy that never happened. An event with no `trade` key (older callers)
    keeps the old reading."""
    merged: dict = {}
    for e in events or []:
        kind = e.get("kind") or "?"
        if kind not in _WALLET_BUY_KINDS and kind != "sell":
            continue
        side = ("sell" if kind == "sell"
                else "seen" if "trade" in e and not e.get("trade") else "buy")
        m = merged.setdefault((e.get("token"), side, e.get("ts")),
                              {"token": e.get("token"), "side": side,
                               "symbol": e.get("symbol"), "kinds": set(),
                               "ts": e.get("ts"),
                               "seen_as": e.get("seen_as")})
        m["kinds"].add(kind)
        m["symbol"] = m.get("symbol") or e.get("symbol")
        if kind == "large_position":
            m["worth"] = e.get("usd")
        elif e.get("usd"):
            m["usd"] = max(m.get("usd") or 0, float(e["usd"]))
        if e.get("tx_hash"):
            m["sig"] = e["tx_hash"]
    return sorted(merged.values(), key=lambda x: x.get("ts") or 0)


#: How a sighting was made, from the observation's event type or source
#: (`wallet_tracking.evaluate`'s `seen_as`). Never "holding": a top trader's
#: or an early buyer's bag may be closed.
_SEEN_AS = {"WALLET_DISCOVERY": "scan holder", "SCAN": "scan holder",
            "TOP_TRADER": "top trader", "TOP_TRADERS": "top trader",
            "EARLY_BUYER": "early buyer", "WINNER_EXCAVATION": "early buyer",
            "WATCH_ALERT": "watch alert"}


def _wallet_entry_lines(e: dict, chain: str) -> list[str]:
    """🟢 `Bought $BOCCA $1.1k · first seen on it`, then the CA whole. A
    sighting is 👁 `Seen on $BOCCA · scan holder`: no verb of trading and
    no price, because nothing was bought."""
    slot = _token_slot(chain, e.get("token"), e.get("symbol")) or "a token"
    if e["side"] == "seen":
        marker, line = "seen", f"Seen on {slot}"
        how = _SEEN_AS.get(str(e.get("seen_as") or "").upper())
        if how:
            line += f" · {how}"
    else:
        marker = ("sell" if e["side"] == "sell"
                  else "add" if "dca" in e["kinds"] else "buy")
        verb = {"sell": "Sold", "add": "Added", "buy": "Bought"}[marker]
        line = f"{verb} {slot}"
        line += (f" <b>{money(e['usd'])}</b>" if e.get("usd")
                 else " · <i>unpriced</i>")
    tails = []
    if "new_token" in e["kinds"]:
        # RayTrack's FIRST SIGHTING, decided from the tokens it holds
        # observations for (watched and alerted tokens only) -- not the
        # wallet's first trade, which "first time on it" claimed.
        tails.append("first seen on it")
    if e.get("worth"):
        tails.append(f"wallet worth {money(e['worth'])}")
    if e.get("sig"):
        tails.append(cardkit.link(cardkit.url(chain, "tx", e["sig"]), "tx"))
    prefix = f"{cardkit.MARKER[marker]} "
    line = _with_tails(prefix + line, *tails)[len(prefix):]
    return cardkit.entry(marker, line, e.get("token"))


def _net_figure(entries: list, side_of) -> str | None:
    """The net flow of the trades shown, "+$166" / "−$1.2k" -- or None when
    any one of them is unpriced or only a floor (`usd_floor`: a sum over a
    floor is neither a total nor, across a buy and a sell, a floor) or it
    nets to nothing (never "$0")."""
    if not entries or any(not e.get("usd") or e.get("usd_floor")
                          for e in entries):
        return None
    return cardkit.usd_signed(sum(float(e["usd"]) * (1 if side_of(e) == "buy"
                                                      else -1)
                                  for e in entries))


def _count_tag(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 'S'}"


def wallet_track_update(sub: dict, events: list,
                        dashboard: str | None = None) -> str:
    """What a WALLET tracking check found (CARD SYSTEM v3, DIGEST): '🔔 2
    TRADES · NET −$1.2k', the wallet, then each trade as its line and the
    token's address whole. Sent only when something happened.

    Same rule as `tracking_update` and for the same reason: there is no
    "nothing changed" version of this card. A quiet check is recorded and stays
    quiet, because a subscription that speaks every hour to say nothing is one
    somebody mutes, and a muted subscription reports nothing at all.

    The coverage words in the meta are not decoration. This tracker reads
    stored rows, so it sees the wallet on tokens RayTrack watches and nowhere
    else -- and a card that let somebody believe otherwise would make the bot
    look broken exactly when it was working as built.
    """
    addr = str(sub.get("wallet") or "")
    chain = chains.chain_for(addr, sub.get("chain"))
    entries = _wallet_entries(events)
    # A sighting is listed but never counted as a TRADE and never netted:
    # the head counts what the wallet did, not where RayTrack saw it.
    trades = [e for e in entries if e["side"] != "seen"]
    sightings = len(entries) - len(trades)
    scores = [e for e in events or [] if e.get("kind") == "score_change"]
    if trades:
        net = _net_figure(trades, lambda e: e["side"])
        tag = _count_tag(len(trades), "TRADE") + (" · NET" if net else "")
    elif sightings:
        net, tag = None, _count_tag(sightings, "SIGHTING")
    elif scores:
        net, tag = None, _count_tag(len(scores), "SCORE") + " MOVED"
    else:
        net, tag = None, "NOTHING NEW"
    lines: list = []
    for e in entries[:cardkit.ENTRIES]:
        lines += _wallet_entry_lines(e, chain)
    if len(entries) > cardkit.ENTRIES:
        lines.append(cardkit.more(len(entries) - cardkit.ENTRIES))
    elif scores:
        # The score in words, never the number: P7.
        lines.append(cardkit.row("Check", _count_tag(len(scores), "score")
                                 .lower() + " moved", "on the dashboard"))
    if not lines:
        lines.append(cardkit.row("Check", missing="nothing new since the last check"))
    return cardkit.card(
        cardkit.head("tracking", net, tag=tag),
        top=[cardkit.who(chain=chain, wallet=addr, name=nickname(addr))],
        panel_html=cardkit.panel(*lines),
        foot=[cardkit.wallet_line(addr),
              cardkit.meta(chain=chain, dashboard=dashboard, bits=(
                  *_since_window(sub, ("last_checked", "starts_at")),
                  "watched tokens only" if sub.get("coverage") else None))],
        budget=cardkit.DIGEST, name="wallet_track_update")


def dashboard_token_url(base, chain, token) -> str | None:
    """The dashboard token page for a tracking update, or None. `base` is
    `config.PUBLIC_URL`, handed in by the caller: audit/ does not import
    config."""
    if not (base and token):
        return None
    return (f"{str(base).rstrip('/')}/admin/tokens/"
            f"{chains.chain_for(token, chain)}/{token}")


def tracking_update_keyboard(chain: str, token: str,
                             state: dict | None) -> dict:
    """A tracking update's buttons (CARD SYSTEM v3): 📋 Copy CA first, then
    the tracking panel's own controls -- Edit and Pause together, 🛑 Stop
    alone on its own row ("need something to cut it manually"). The same
    `track_controls` the panel uses, so Stop here is the identical action
    rather than a second path to it."""
    return cardkit.keyboard(cardkit.copy_buttons(None, token),
                            *cardkit.track_controls(chain, token, state),
                            max_rows=4)


#: Wallet events a tracking update shows before "and N more on the
#: dashboard": the DIGEST budget's entries, each two lines (what it did; its
#: address to copy).
TRACK_ROWS = cardkit.ENTRIES

_MARKET_KINDS = ("price_move", "mcap_move", "liquidity_move", "volume_spike")

# What a tracked wallet is called on its entry when it has no nickname: the
# first event that says what kind of wallet it is. A wallet nobody has
# classified is "Wallet" -- never a guess.
_ENTRY_NOUN = (("whale_buy", "Whale"), ("smart_money", "Smart money"),
               ("dormant", "Dormant wallet"), ("fresh", "Fresh wallet"))


def _move_bits(moves: list) -> dict:
    """Each market move since tracking began, keyed by what it measured,
    with the reading it moved to (the event's own `now` when this check's
    reading did not carry the field)."""
    out = {}
    for e in moves:
        kind = e.get("event")
        if kind == "volume_spike" and e.get("ratio") is not None:
            out[kind] = (cardkit.mult(e["ratio"]), None)
        elif e.get("pct") is not None:
            out[kind] = (cardkit.move(e["pct"]), e.get("now"))
    return out


def _cap_shown(market: dict, cap_event: dict | None) -> tuple:
    """(cap, label, approx) for a tracking card's cap: the live reading's
    own cap -- "FDV" when that index's cap was the FDV (`capIsFdv`) -- or,
    when the move was measured on the BASELINE's supply because the index
    changed (`_market_events`, `derived`), that derived cap, "≈" and on the
    baseline's basis, so the figure and its move are one measurement."""
    ce = cap_event or {}
    if ce.get("derived") and ce.get("now"):
        return ce["now"], "FDV" if ce.get("capIsFdv") else "MC", True
    if market.get("marketCap"):
        return (market["marketCap"],
                "FDV" if market.get("capIsFdv") else "MC", False)
    if ce.get("now"):
        return ce["now"], "FDV" if ce.get("capIsFdv") else "MC", False
    return None, "MC", False


def _tracking_market_rows(moves: dict, market: dict,
                          cap_event: dict | None = None) -> list:
    """A market-only update's panel: the cap, the token, the pool and the
    volume, each with its move since tracking began. A reading that was not
    taken is not printed -- a failed lookup is not a finding, and this card
    must not show a flat price it never read."""
    since = "since tracking began"
    mc, label, approx = _cap_shown(market, cap_event)
    liq = market.get("liquidityUsd")
    if liq is None:
        liq = (moves.get("liquidity_move") or (None, None))[1]
    rows = []
    if mc or "mcap_move" in moves:
        rows.append(cardkit.row(label, cardkit.usd(mc, approx=approx)
                                if mc else None,
                                f"{moves['mcap_move'][0]} {since}"
                                if "mcap_move" in moves else None,
                                missing="not read"))
    if "price_move" in moves:
        rows.append(cardkit.row("Token", moves["price_move"][0], qualifier=since))
    if liq is not None or "liquidity_move" in moves:
        rows.append(cardkit.row("Liq", money(liq) if liq is not None else None,
                                f"{moves['liquidity_move'][0]} {since}"
                                if "liquidity_move" in moves else None,
                                missing="not read"))
    if "volume_spike" in moves:
        rows.append(cardkit.row("Volume", moves["volume_spike"][0],
                                qualifier=since))
    return rows


def _entry_lines(e: dict, chain) -> list[str]:
    """One wallet event: `➕ Whale added $586 · at ≈$1.2M MC · tx`, then its
    FULL address in <code>.

    The address stays copyable (reported: "when I click on the wallets I can
    copy") and the wallet's word links to its page on its own chain
    (reported: "I can't click on the wallets and see on etherscan") --
    Telegram cannot make one element both, so each has its own. The tx only
    where ONE transaction is what happened: `_tracking_entries` blanks the
    hash when a row merged two, and a crossing never had one.

    "Whale" only beside the money it claims (CARD_SYSTEM_V3 3.3): the
    worth the alert stood behind is the FIRST tail ("worth $2.3M", or
    "worth at least $X" for a floor), and the noun is "Whale" only when
    that tail made it onto the line -- `_with_tails` drops a tail that does
    not fit, and "Whale bought $586" with no worth anywhere was the bug."""
    kind = e["kind"]
    w = e.get("wallet")
    nick = nickname(w)
    noun = nick or next((n for k, n in _ENTRY_NOUN
                         if k in e["events"]), "Wallet")
    worth = None
    if e.get("worth_usd") and e.get("worth_kind") in ("exact", "floor"):
        worth = "worth " + cardkit.usd(e["worth_usd"],
                                       floor=e["worth_kind"] == "floor")
    # NOT "holds". A crossing has no purchase behind it, and `position_usd`
    # is the stored `positions` row -- the trades RayTrack SAW, no transfer
    # out, and for an untracked wallet its alerted buys only -- at this
    # reading's price. A wallet that sold or moved everything still crossed
    # by it, so the card says what the figure is: a bag by its seen trades.
    verb, amount = {"exit": ("exited for", e.get("usd")),
                    "sell": ("sold", e.get("usd")),
                    "add": ("added", e.get("usd"))}.get(
        kind, ("bought", e.get("usd")))
    tails = []
    if kind == "cross" and e.get("limit"):
        tails.append(f"over {money(e['limit'])}")
    if kind == "sell" and e.get("share") is not None:
        tails.append(f"{cardkit.share(e['share'])} of the bag")
    if e.get("mcap"):
        tails.append(f"at {cardkit.usd(e['mcap'], approx=bool(e.get('mcap_derived')))} MC")
    if e.get("sig"):
        tails.append(cardkit.link(cardkit.url(chain, "tx", e["sig"]), "tx"))
    marker = "milestone" if kind == "cross" else kind
    prefix = f"{cardkit.MARKER[marker]} "

    def build(name: str) -> str:
        who = (cardkit.wallet_link(chain, w, cardkit.clip(name, 16)) if w
               else esc(name))
        if kind == "cross":
            pos = e.get("position_usd")
            line = (f"{who} bag <b>{cardkit.usd(pos, approx=True)}</b> by its "
                    f"seen trades" if pos else f"{who} bag · <i>unpriced</i>")
        elif amount:
            # A floor -- some of the trades summed were unpriced -- is "at
            # least", never the total (`_trade_events`, `usd_floor`).
            line = (f"{who} {verb} <b>"
                    f"{cardkit.usd(amount, floor=bool(e.get('usd_floor')))}</b>")
        else:
            line = f"{who} {verb.replace(' for', '')} · <i>unpriced</i>"
        return _with_tails(prefix + line, worth, *tails)[len(prefix):]

    line = build(noun)
    if noun == "Whale" and not nick and (worth is None or worth not in line):
        line = build(next((n for k, n in _ENTRY_NOUN
                           if k in e["events"] and k != "whale_buy"),
                          "Wallet"))
    return cardkit.entry(marker, line, w)


def tracking_update(sub: dict, events: list, market: dict | None = None,
                    dashboard: str | None = None) -> str:
    """What a tracking check found (CARD SYSTEM v3, DIGEST). Sent ONLY when
    something happened.

    There is no "nothing changed" version of this card and there must not be:
    a NO_CHANGE check is recorded and stays silent (SS22, SS23). If this
    renders at all, something below is a real event.

    Line 1 counts what happened -- '🔔 2 TRADES · NET +$166 · $HIGGS', '1
    BAG OVER $10k', or the market move itself, 'MC ▲ 25%' -- then one line
    of the market now; the panel holds each wallet event as its line and its
    FULL address (at most TRACK_ROWS, the rest counted), or, when only the
    market moved, the market rows. The CA closes it, and the meta says the
    window and when tracking ends; the buttons (Copy CA, Edit, Pause, Stop)
    are the sender's. Events are grouped by wallet and side so one trade
    from two feeds is one entry.
    """
    # WHICH token. The old fallback was the literal word "token", so a
    # subscription saved without a symbol produced "token — tracking update"
    # and the card never said what it was about. The contract address is
    # always known -- it is the key the subscription is stored under -- so it
    # is the honest fallback and the CA line carries it either way, because
    # the address is the thing somebody pastes somewhere else.
    ca = str(sub.get("token") or "")
    chain = chains.chain_for(ca, sub.get("chain"))
    m = market or {}
    # The MARKET reading this check already took is the third place to look.
    # Reported live: a card headed "EygStH…pump — tracking update" for a token
    # the reading in the same function knew was called PUMP -- the
    # subscription and the `tokens` table can both be empty for a token
    # somebody pasted, which is most of them.
    sym = sub.get("symbol") or m.get("symbol")
    name = m.get("name")
    moves = _move_bits([e for e in events or []
                        if e.get("event") in _MARKET_KINDS])
    cap_event = next((e for e in events or []
                      if e.get("event") == "mcap_move"), None)
    entries = _tracking_entries([e for e in events or []
                                 if e.get("event") not in _MARKET_KINDS])
    # A CROSSING IS NOT MONEY MOVING, so it is neither counted as a trade
    # nor added to the flow. Reported live: "12 new buys · net +$606k" over
    # twelve position crossings, where +$606k was the total value of twelve
    # bags rather than anything anybody spent.
    trades = [e for e in entries if e["kind"] != "cross"]
    crosses = [e for e in entries if e["kind"] == "cross"]
    net = _net_figure(trades, lambda e: e["side"])
    if trades:
        tag = _count_tag(len(trades), "TRADE") + (" · NET" if net else "")
        figure = net
    elif crosses:
        # BAGS, not wallets holding: the figure is the bag by the trades
        # RayTrack saw (`_entry_lines`), not a balance anybody read.
        limit = crosses[0].get("limit")
        tag = (_count_tag(len(crosses), "BAG") + " OVER" if limit
               else _count_tag(len(crosses), "MILESTONE"))
        figure = money(limit) if limit else None
    else:
        key = next((k for k in ("mcap_move", "price_move", "liquidity_move",
                                "volume_spike") if k in moves), None)
        tag = {"mcap_move": _cap_shown(m, cap_event)[1], "price_move": "PRICE",
               "liquidity_move": "LIQUIDITY", "volume_spike": "VOLUME",
               None: "TRACKING"}[key]
        figure = moves[key][0] if key else None
    slot = _token_slot(chain, ca, sym)
    head = cardkit.head("tracking", figure, tag=tag, slot_html=slot)
    net_below = None
    if net and cardkit.width(head) > cardkit.HEAD_MAX:
        # A long ticker would wrap line 1: the net moves to the line below.
        head = cardkit.head("tracking", tag=_count_tag(len(trades), "TRADE"),
                            slot_html=slot)
        net_below = net
    # The line below line 1: the full name when it adds something ("$PUMP"
    # and "Pump" say the same thing twice; "$PUMP · Pump Science" does not),
    # then -- when wallets moved -- the market now and its biggest move. No
    # esc() on money(): it escapes itself ('&lt;$1'), and escaping again
    # showed a drained pool as the literal text "&lt;$1".
    bits = []
    if name and str(name).strip().lower() not in (str(sym or "").lower(),
                                                  ca.lower()):
        bits.append(esc(cardkit.clip(name, 24)))
    if net_below:
        bits.append(f"net {net_below}")
    if entries:
        cap, cap_label, approx = _cap_shown(m, cap_event)
        if cap and (m.get("marketCap") or approx):
            bits.append(f"{cap_label} {cardkit.usd(cap, approx=approx)}")
        first = next(((k, v) for k, v in moves.items()), None)
        if first:
            word = {"mcap_move": "", "price_move": "price ",
                    "liquidity_move": "liq ", "volume_spike": "volume "}[first[0]]
            bits.append(f"{word}{first[1][0]} since tracking began")
        if m.get("liquidityUsd") is not None:
            bits.append(f"Liq {money(m['liquidityUsd'])}")
    sub_line = None
    for b in bits:
        nxt = f"{sub_line} · {b}" if sub_line else b
        if cardkit.width(nxt) <= cardkit.LINE_MAX:
            sub_line = nxt
    if entries:
        lines: list = []
        for e in entries[:TRACK_ROWS]:
            lines += _entry_lines(e, chain)
        lines.append(cardkit.more(len(entries) - TRACK_ROWS))
    else:
        lines = _tracking_market_rows(moves, m, cap_event)
    return cardkit.card(
        head, top=[sub_line], panel_html=cardkit.panel(*lines),
        foot=[cardkit.ca(ca),
              cardkit.meta(chain=chain, dashboard=dashboard,
                           bits=_since_window(sub))],
        budget=cardkit.DIGEST, name="tracking_update")


def _tracking_entries(events: list) -> list[dict]:
    """Wallet events merged into one entry per (wallet, side).

    The same buy arrives from two places -- the alert path (whale, fresh,
    dormant) and the trade rows (DCA, wallet adds) -- and one sell is both
    a "Partial sell" and a "Wallet reduces". Printed per event they looked
    like duplicate trades; merged, they are one trade with two labels, and
    its amount is taken once (the larger reading), never summed.
    """
    merged: dict = {}
    sells = ("sell", "exit", "wallet_reduce", "wallet_exit")
    for e in events:
        side = e.get("side") or ("sell" if e.get("event") in sells else "buy")
        m = merged.setdefault((e.get("wallet"), side),
                              {"wallet": e.get("wallet"), "side": side,
                               "labels": [], "events": set()})
        lab = e.get("label") or e.get("event") or "?"
        if lab not in m["labels"]:
            m["labels"].append(lab)
        m["events"].add(e.get("event"))
        for k in ("mcap", "mcap_derived", "why", "qty_before", "qty_after",
                  "value_before", "value_after", "share", "position_usd",
                  "limit", "worth_usd", "worth_kind", "basis"):
            if m.get(k) is None and e.get(k) is not None:
                m[k] = e[k]
        # The transaction, only while there is exactly ONE of them. Two
        # sources describing the same trade agree; two different hashes
        # mean this row is more than one transaction and none of them is
        # "the" one.
        if e.get("sig"):
            m["sig"] = e["sig"] if m.get("sig") in (None, e["sig"]) else ""
        if e.get("mcap") is not None and not e.get("mcap_derived"):
            m["mcap"], m["mcap_derived"] = e["mcap"], False   # recorded wins
        # The larger reading, and whether THAT reading was a floor
        # (`usd_floor`, some of its trades unpriced): a max taken without
        # the flag printed a floor as the total. An exact reading of the
        # same amount is not a floor.
        u, cur = float(e.get("usd") or 0), float(m.get("usd") or 0)
        if u > cur:
            m["usd"], m["usd_floor"] = u, bool(e.get("usd_floor"))
        elif u and u == cur and not e.get("usd_floor"):
            m["usd_floor"] = False
        m["usd"] = m.get("usd") or None
        m["ts"] = max(m.get("ts") or 0, e.get("ts") or 0) or None
    out = []
    for m in merged.values():
        if m["side"] == "sell":
            m["kind"] = ("exit" if m["events"] & {"exit", "wallet_exit"}
                         else "sell")
        elif m["events"] == {"position_cross"}:
            # A holding going over a line is not a purchase. This pass may
            # have seen the wallet do nothing whatever; the position simply
            # became worth more. Its own kind so that nothing downstream
            # can count it as a buy or add its value to a flow.
            m["kind"] = "cross"
        else:
            m["kind"] = ("add" if ("dca" in m["events"]
                                   or (m.get("qty_before") or 0) > 0)
                         else "buy")
        out.append(m)
    return sorted(out, key=lambda x: x.get("ts") or 0)


# --- the 24h wallet intelligence report ------------------------------------
#
# Built from the payload services/daily_report.py produced and nothing else.
# render.py imports none of data/, intel/ or services/ -- that direction is what
# makes those packages deletable -- so the decision's icon and wording travel ON
# the verdict rather than being looked up from intel/daily_decision.py here.

# What each wallet class is called on the card. Drawn from TIER above rather than
# spelled again: the report and an alert badge must not call the same label two
# different things, and "FRESHIES" is the product's own word for the plural.
REPORT_CLASSES = (("fresh", "Freshies"), ("dormant", "Dormant reactivated"),
                  ("whale", "Whales"), ("smart_money", "Smart money"),
                  ("kol", "KOLs"), ("other", "Other tracked wallets"))

# A token with nothing in it still gets a line in the quiet list, but not a whole
# section -- twelve sections of "nothing happened" is how a daily report becomes
# a thing people stop opening.
QUIET_DECISION = "no_signal"

# How many tickers get a full section. The rest are named in the quiet
# list or counted, never dropped without saying so.
MAX_REPORT_SECTIONS = 12

# How many people one report may name. A mention list longer than this is
# most of the message on a phone, and Telegram stops raising a separate
# notification per mention well before it.
MAX_MENTIONS = 12


def _report_window(snap: dict) -> str:
    return f"{_stamp(snap.get('since'))} → {_stamp(snap.get('until'))}"


def _class_rows(counts: dict, usd: dict | None = None) -> list[str]:
    """The per-class lines, in one fixed order so two tokens read the same way.

    The money beside a class is THAT class's money. Carried per class rather
    than reusing the token total, which printed the whole $80.1k next to two
    dormant wallets that had put in $8.4k.
    """
    out = []
    for key, name in REPORT_CLASSES:
        n = int((counts or {}).get(key) or 0)
        if not n:
            continue
        spent = (usd or {}).get(key)
        out.append(f"{name}: <b>{n}</b>"
                   + (f" · {money(spent)}" if spent else ""))
    return out


def _matrix(tally: dict) -> list[str]:
    """§5's added/reduced matrix, as aligned text inside <pre>.

    <pre> rather than spaces in a normal line: Telegram's body font is
    proportional, so columns built with spaces do not line up on a phone and the
    "matrix" reads as a smear. Only rendered when there is a reduction side to
    compare against -- two columns, one of which cannot be read, is a table that
    invites the reader to treat a blank as a zero.
    """
    if not tally.get("exits_known"):
        return []
    adds, cuts = tally.get("adds") or {}, tally.get("reductions") or {}
    rows = [(name, int(adds.get(k) or 0), int(cuts.get(k) or 0))
            for k, name in REPORT_CLASSES
            if adds.get(k) or cuts.get(k)]
    if not rows:
        return []
    width = max(len(r[0]) for r in rows)
    body = [f"{'':<{width}}  Added  Reduced"]
    body += [f"{n:<{width}}  {a:>5}  {c:>7}" for n, a, c in rows]
    return ["<pre>" + esc("\n".join(body)) + "</pre>"]


def _exit_block(tally: dict) -> list[str]:
    """What is known about the selling side, including that nothing is.

    The whole reason this is a block rather than a number: "Significant exits:
    NO" and "nobody could see whether anything was sold" are different claims,
    and printing the first where the second is true is the mistake this codebase
    is most organised around. Nothing writes a sell into the store today --
    data/record.py ingests `side="buy"` only -- so on most tokens this says so.
    """
    if not tally.get("exits_known"):
        return ["Significant exits: <i>not observable — no sell has been "
                "recorded for this token, so the selling side is unread "
                "rather than empty</i>"]
    cuts = sum(int(v or 0) for v in (tally.get("reductions") or {}).values())
    full = int(tally.get("full_exits") or 0)
    out = [f"Significant exits: <b>{'YES' if (cuts or full) else 'NO'}</b>"]
    if cuts:
        out.append(f"Wallets reducing: <b>{cuts}</b>")
    if full:
        out.append(f"Full exits: <b>{full}</b>")
    small = int(tally.get("small_reductions") or 0)
    if small:
        # Named and not weighed. "5 wallets trimmed a little" is true and is not
        # distribution, and omitting it would make "no reductions" the reading.
        out.append(f"<i>Plus {small} small reduction"
                   f"{'' if small == 1 else 's'}, too minor to weigh.</i>")
    big = tally.get("biggest_reduction")
    if big and big.get("share_pct") is not None:
        who = TIER.get(big.get("class")) or str(big.get("class", "")).upper()
        line = f"Largest reduction: <b>{big['share_pct']:.0f}%</b> of position"
        if who:
            line += f" · {who}"
        if big.get("sold_usd"):
            line += f" · {money(big['sold_usd'])}"
        out.append(line)
    return out


def _token_section(t: dict) -> list[str]:
    """One ticker's complete section. Never split across messages."""
    ta, v = t.get("tally") or {}, t.get("verdict") or {}
    name = _ticker(t.get("symbol")) if t.get("symbol") else (t.get("token") or "")[:10]
    L = ["", f"{v.get('icon', '⚪')} <b>{esc(name)}</b> <i>· {_chain_name(t.get('chain'))}</i>",
         "", "<b>24H WALLET ACTIVITY</b>"]

    rows = _class_rows(ta.get("adds"), ta.get("add_usd_by_class"))
    L += rows or ["<i>No tracked wallet bought this in the window.</i>"]
    if ta.get("add_usd") is not None:
        L.append(f"Add value: <b>{money(ta['add_usd'])}</b>")
    elif ta.get("adds"):
        # Said, not omitted: an absent value line reads as "they added nothing".
        L.append("Add value: <i>not priced</i>")

    # Which of the adds were wallets arriving versus wallets already in. The two
    # are different events and §"fresh whale adds" asks for them apart.
    fw = int(ta.get("fresh_whales") or 0)
    if fw:
        # §"INCLUDE WHALES" asks for this apart: a whale three days old is not
        # the same event as a whale that has traded for a year.
        L.append("<i>Of the whales, "
                 + (f"{fw} is a brand-new wallet" if fw == 1
                    else f"{fw} are brand-new wallets") + ".</i>")

    new = ta.get("new_entries") or {}
    if new:
        bits = [f"{name} {int(new.get(k) or 0)}" for k, name in REPORT_CLASSES
                if new.get(k)]
        L.append("<i>First entries: " + " · ".join(bits) + "</i>")

    # One blank between blocks, not one per block -- the matrix is absent on
    # every chain whose sell side cannot be read, which left two blank lines
    # above the exit block on most tokens.
    for block in (_matrix(ta), _exit_block(ta)):
        if block:
            L += [""] + block

    net = ta.get("net_usd")
    if net is not None:
        L.append(f"Net flow: <b>{signed(net)}</b>")
    L += ["", f"<b>DECISION: {esc(v.get('label', 'NO CLEAR SIGNAL'))}</b>",
          f"Confidence: <b>{esc(v.get('confidence', 'LOW'))}</b>"]
    if v.get("reasons"):
        L += ["", "<b>Why:</b>"] + [f"• {esc(r)}" for r in v["reasons"][:5]]
    return L


def _report_summary(snap: dict) -> list[str]:
    """§1's executive summary, and it goes out as its own message first."""
    s = snap.get("summary") or {}
    cls = s.get("classes") or {}
    L = ["📊 <b>RAYTRACK — 24H WALLET INTELLIGENCE</b>",
         f"<i>{_report_window(snap)}</i>"]
    # Whoever the bot can actually name. Telegram's Bot API has no call that
    # lists a group's members, so "@everyone" is not expressible -- the PIN on
    # this message is what notifies all of them, and this line is what somebody
    # scrolling the group sees. Rendered as tg://user links rather than
    # @handles because a member without a username has no handle to write.
    if snap.get("mentions"):
        L += ["", " ".join(
            f'<a href="tg://user?id={int(m["id"])}">{esc(m.get("name") or "member")}</a>'
            for m in snap["mentions"][:MAX_MENTIONS] if m.get("id"))]
    L += ["",
         f"<b>Tracked tokens:</b> {s.get('tokens', 0)}", "",
         f"🟢 Accumulating: <b>{s.get('accumulating', 0)}</b>",
         f"🟡 Mixed: <b>{s.get('mixed', 0)}</b>",
         f"🔴 Distributing: <b>{s.get('distributing', 0)}</b>",
         f"⚪ Quiet: <b>{s.get('quiet', 0)}</b>"]

    rows = _class_rows(cls)
    if rows:
        L += ["", "<b>Wallet activity</b>"] + rows
        if s.get("add_usd") is not None:
            L.append(f"Total adds: <b>{money(s['add_usd'])}</b>")
        # Counted per token, so one wallet active in two tracked tokens is two.
        # Said out loud because "Freshies: 27" otherwise reads as 27 addresses.
        L.append("<i>Counted once per token, not once per wallet.</i>")
    else:
        L += ["", "<i>No tracked wallet bought any tracked token in this "
              "window.</i>"]

    blind = int(s.get("exit_blind_tokens") or 0)
    if blind:
        L += ["", f"<i>⚠️ On {blind} of these the selling side cannot be read "
              f"at all — no sell is recorded anywhere in the store, so "
              f"\"no exits\" is not a finding and is not claimed.</i>"]

    top = [t for t in (snap.get("tokens") or [])
           if t["verdict"]["decision"] in ("add_conviction", "hold_accumulation")]
    if top:
        L += ["", "<b>🔥 Top accumulation</b>"]
        for t in top[:3]:
            L.append(f"{_ticker(t.get('symbol') or t['token'][:6])} · "
                     + esc((t["verdict"].get("reasons") or ["—"])[0]))
    down = [t for t in (snap.get("tokens") or [])
            if t["verdict"]["decision"] in ("reduce", "caution")]
    if down:
        L += ["", "<b>🚨 Top distribution</b>"]
        for t in down[:3]:
            L.append(f"{_ticker(t.get('symbol') or t['token'][:6])} · "
                     + esc((t["verdict"].get("reasons") or ["—"])[0]))
    return L


def _leaderboard_block(snap: dict) -> list[str]:
    """§10. Boards with nothing in them are omitted, not printed empty."""
    boards = snap.get("leaderboards") or {}
    titles = (("fresh", "🌱 Top fresh-wallet inflow"),
              ("dormant", "😴 Top dormant reactivation"),
              ("whale", "🐋 Top whale accumulation"),
              ("smart_money", "🧠 Top smart-money accumulation"),
              ("exits", "📉 Largest reductions"))
    L = []
    for key, title in titles:
        rows = boards.get(key) or []
        if not rows:
            continue
        L += ["", f"<b>{title}</b>"]
        for r in rows:
            name = _ticker(r.get("symbol") or (r.get("token") or "")[:6])
            if key == "exits":
                bit = f"{r.get('share_pct', 0):.0f}% of position"
                if r.get("sold_usd"):
                    bit += f" · {money(r['sold_usd'])}"
                L.append(f"{name} — {bit}")
            else:
                bit = f"{r.get('n', 0)}"
                if r.get("usd"):
                    bit += f" · {money(r['usd'])}"
                L.append(f"{name} — {bit}")
    return L


def daily_report(snap: dict) -> list[str]:
    """The whole report, as a LIST of Telegram messages.

    Split rather than trimmed, and split only between ticker sections. §15 asks
    for the summary first and for no token to be silently dropped, and those two
    together rule out `fit()` here: fit drops lines, which on this card would
    mean dropping half of a ticker's evidence and leaving its DECISION line
    standing -- a verdict with its reasoning cut off is worse than a second
    message.

    Each part is still built line-by-line and measured before a section is added,
    so no single message can exceed the cap and no tag can be cut in half.
    """
    if not snap.get("ready"):
        return [fit(["📊 <b>RAYTRACK — 24H WALLET INTELLIGENCE</b>", "",
                     f"<i>Nothing to report: {esc(snap.get('note') or 'unavailable')}.</i>"])]
    if not snap.get("tracked"):
        return [fit(["📊 <b>RAYTRACK — 24H WALLET INTELLIGENCE</b>",
                     f"<i>{_report_window(snap)}</i>", "",
                     "<i>No token is being tracked in this room, so there is "
                     "nothing to report on.</i>", "",
                     "<i>Tracking is off by default. Turn it on for a token "
                     "from its card or the watchlist.</i>"])]

    # Each section one quote, the one card format (.190).
    parts: list[str] = ["\n".join(_boxed(_report_summary(snap), bold_heads=True))]

    loud = [t for t in (snap.get("tokens") or [])
            if t["verdict"]["decision"] != QUIET_DECISION]
    quiet = [t for t in (snap.get("tokens") or [])
             if t["verdict"]["decision"] == QUIET_DECISION]

    cur: list[str] = []
    used = 0
    for t in loud[:MAX_REPORT_SECTIONS]:
        sec = _boxed(_token_section(t), bold_heads=True)
        cost = sum(len(x) + 1 for x in sec)
        if cur and used + cost > ROOM:
            parts.append("\n".join(cur))
            cur, used = [], 0
        cur += sec
        used += cost
    if cur:
        parts.append("\n".join(cur))

    tail: list[str] = []
    if quiet:
        # Named, never omitted. A tracked token missing from the report is
        # indistinguishable from one that stopped being tracked.
        tail += ["", "<b>⚪ Quiet — no meaningful wallet movement</b>",
                 " · ".join(_ticker(t.get("symbol") or t["token"][:6])
                            for t in quiet[:20])]
    if len(loud) > MAX_REPORT_SECTIONS:
        tail += ["", f"<i>{len(loud) - MAX_REPORT_SECTIONS} more active token"
                 f"{'' if len(loud) - MAX_REPORT_SECTIONS == 1 else 's'} not "
                 f"detailed here.</i>"]
    tail += _leaderboard_block(snap)
    if tail:
        parts.append(fit(_boxed([l for l in tail if l is not None], bold_heads=True)))
    return [p for p in parts if p.strip()]


def daily_report_status(state: dict, chat_id, *, enabled: bool,
                        hour: int) -> str:
    """The schedule, for /dailyreport. Five facts and no verdict.

    Says whether the feature is on separately from whether a report is owed,
    because "nothing was sent" has those two causes and they need different
    actions -- one is a config line and the other is a delivery failure.
    """
    L = ["🗓 <b>24H WALLET INTELLIGENCE — SCHEDULE</b>", "",
         f"Room: <code>{esc(chat_id)}</code>",
         f"Feature: <b>{'on' if enabled else 'off'}</b>"
         + ("" if enabled else " <i>— set DAILY_REPORT=true to enable</i>"),
         f"Boundary: <b>{hour:02d}:00 UTC</b>", ""]
    L += [f"Current period: <i>{_stamp(state.get('period_start'))}</i> → "
          f"<i>{_stamp(state.get('period_end'))}</i>",
          f"Status: <b>{esc(state.get('status', 'unknown'))}</b>"]
    if state.get("attempts"):
        L.append(f"Attempts: <b>{state['attempts']}</b>")
    if state.get("error"):
        L.append(f"Last error: <i>{esc(str(state['error'])[:180])}</i>")
    L.append("Delivered this period: "
             f"<b>{'yes' if state.get('delivered_this_period') else 'no'}</b>")
    if state.get("last_sent_ts"):
        L.append(f"Last sent: <i>{_stamp(state['last_sent_ts'])}</i>")
    else:
        L.append("Last sent: <i>never</i>")
    L += ["", f"Next due: <i>{_stamp(state.get('next_due_ts'))}</i>", "",
          "<i>Read it now with</i> <code>/dailyreport</code><i>, or send it to "
          "the room with</i> <code>/dailyreport now</code><i>.</i>"]
    return fit(L)


def daily_report_sent(out: dict, chat_id) -> str:
    """What a forced send actually did, named rather than implied.

    'already delivered' is the answer that matters most: it is what restart
    safety looks like from the outside, and reporting it as a failure would send
    somebody looking for a bug in the thing that just worked.
    """
    if out.get("sent"):
        return (f"✅ <b>Sent</b> to <code>{esc(chat_id)}</code> — "
                f"{out.get('parts', 1)} message"
                f"{'' if out.get('parts', 1) == 1 else 's'}, "
                f"{out.get('tokens', 0)} token"
                f"{'' if out.get('tokens', 0) == 1 else 's'}.")
    reason = out.get("reason") or "unknown"
    extra = ""
    if reason == "already delivered":
        extra = ("\n\n<i>This period has already gone out. That is the "
                 "duplicate guard working, not a failure — it is a stored row "
                 "per period, so a restart cannot send it twice.</i>")
    elif out.get("error"):
        extra = f"\n\n<i>{esc(str(out['error'])[:200])}</i>"
    return f"⚠️ <b>Not sent</b> — {esc(reason)}.{extra}"


def daily_report_footer(state: dict, *, enabled: bool) -> str:
    """The schedule, as one line under the report.

    It was a card of its own, which made the ordinary case four messages in a
    group to answer one command. Everything an operator needs from it is when
    the next one lands and whether this period already went out; the full card
    is still there behind `/dailyreport status`.
    """
    if not enabled:
        return ("<i>⚠️ The daily report is switched off, so this was built on "
                "demand and nothing is scheduled. Set "
                "<code>DAILY_REPORT=true</code> to have it arrive by itself.</i>")
    bits = [f"next {_stamp(state.get('next_due_ts'))}"]
    if state.get("delivered_this_period"):
        bits.append("this period already went out")
    elif state.get("error"):
        # Named rather than hidden: a report that failed to deliver looks
        # identical to one that was never due, and only one of those is a
        # problem somebody should act on.
        bits.append(f"last attempt failed — {esc(str(state['error'])[:90])}")
    elif state.get("status") not in (None, "not opened"):
        bits.append(f"status {esc(state.get('status'))}")
    return "<i>🗓 " + " · ".join(bits) + " · <code>/dailyreport status</code></i>"
