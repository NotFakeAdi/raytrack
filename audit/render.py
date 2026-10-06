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
import html
import re as _re
import time

from .classify import NOISE_TAGS
from . import chains
from . import worth as _worth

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
CALLBACK_LIMIT = 64


def cb(*parts) -> str | None:
    """Callback data from its parts, or None if it will not fit.

    None rather than a truncated string, and that is the whole point: a
    truncated address in a callback is a button that acts on the WRONG token,
    which is worse than a button that is not there. Callers drop the button
    and say so -- `watch_list_keyboard` already does exactly that.

    Every builder in this file goes through here so a prefix that grows later
    cannot silently push a keyboard over the limit; the test drives all five
    chains against every prefix.
    """
    data = ":".join(str(p) for p in parts if p not in (None, ""))
    return data if len(data.encode()) <= CALLBACK_LIMIT else None


def fits_callback(data: str) -> bool:
    """Whether one already-built callback string is within the limit."""
    return len(str(data).encode()) <= CALLBACK_LIMIT


def fit(lines, cap: int = CAP, note: str | None = None) -> str:
    """Join lines, and drop whole lines rather than cut one in half.

    Every card in this file used to end `"\\n".join(L)[:CAP]`, and that slice
    is a live bug rather than a safety net. Telegram parses the HTML it is
    sent, so a cut landing inside a tag makes it reject the WHOLE message --
    the card does not come back short, it does not come back at all.

    Reported live, and reproduced exactly: a dormant list with 94 buyers would
    not open, and one with 12 opened showing 7. Measured on the real renderer,
    twelve dormant rows come to 4,096 characters on the nose and the cut lands
    mid-sentence inside an `<i>`, leaving 74 opening tags against 73 closing
    ones. Nine rows came to 3,166 and worked perfectly. So the failure appeared
    at a row count nobody would think to test, looked like a broken button, and
    the button was fine.

    Dropping whole lines cannot leave a tag open, because every line here is
    balanced on its own. When something is dropped the reader is told, because
    a card that quietly ends early is the other half of this bug.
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
MAX_DORMANT_ROWS = 30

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


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def money(n) -> str:
    v = float(n or 0)
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1e9:
        return f"{sign}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.0f}M" if a >= 1e7 else f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.0f}k" if a >= 1e5 else f"{sign}${a / 1e3:.1f}k"
    # Something is not nothing. round() turns anything under fifty cents into
    # "$0", which is how a card came to read "Wallet holds at least $0" and how
    # a holdings list came to show four rows of "$0" that were really cents.
    # A true zero still prints as $0; a small amount says it is small.
    #
    # ESCAPED, because every card this returns into is HTML: a bare "<$1" is a
    # start tag named "$1" to Telegram's parser, which rejects the WHOLE
    # message -- seen live on .191 twice in five minutes ("Unsupported start
    # tag \"$1\" at byte offset 1672", 2,142 characters that never arrived).
    # It only bites a card carrying a sub-dollar row, which is why it sat here
    # unnoticed from the day it was added. Nothing esc()s money(), so this
    # cannot double-escape; the HTML guard test now walks every card for it.
    if a and round(a) == 0:
        return f"{sign}&lt;$1"
    return f"{sign}${round(a)}"



def _buy_size(hit: dict) -> str:
    """The dollar size of a buy, or an honest admission there is not one.

    `buyUsd` is None when neither what the wallet handed over nor what it
    received could be priced -- a routed swap paid in some third token, on a
    token whose own index would not answer. The old line rendered that as
    "Bought $0", which is a claim about a real purchase that the data does not
    support; the quantity on the next line is what the reader actually has.

    A floor is not a total: a run of top-ups where one clip could not be priced
    sums to less than what was spent, so it says "at least".
    """
    usd = hit.get("buyUsd")
    if usd is None:
        return "an unpriced amount"
    if hit.get("buyUsdIsFloor"):
        return f"at least {money(usd)}"
    return money(usd)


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


def signed(n) -> str:
    return ("+" if float(n or 0) >= 0 else "−") + money(abs(float(n or 0)))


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

    if wr is None and not g.get("statsKnown"):
        return "Win rate <i>— not enough data</i>"

    if wr is not None and wr <= 0 and not g.get("sells") and not (g.get("realisedUsd") or 0):
        return (f"Win rate <b>N/A</b> <i>— no closed trades yet"
                + (f" across {tokens} tokens" if tokens else "") + "</i>")

    if wr is None:
        return (f"Win rate <b>N/A</b> <i>— only {tokens} "
                f"token{'' if tokens == 1 else 's'} traded, too few to score</i>")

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
        f"<code>{_meter(score)}</code>  <b>{score}</b><i>/100</i>",
        "",
        "<i>Every wallet starts at 50. Each finding below moves it.</i>",
        "<i>65 and up worth weighing · 38 to 64 read with care · "
        "under 38 do not lean on it</i>",
    ]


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
        return f"{min(100, h['positionUsd'] / h['usdTotal'] * 100):.0f}% of wallet"
    return ""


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
    fast group nobody does it.
    """
    if buys is None or sells is None:
        return ""
    total = buys + sells
    if not total:
        return "no trades"
    share = buys / total * 100
    lean = "buys" if share >= 55 else "sells" if share <= 45 else "even"
    return f"🟢 {buys} · 🔴 {sells} · <b>{lean}</b>" if lean != "even" \
        else f"🟢 {buys} · 🔴 {sells} · even"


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
    """How many hold it, and how much the biggest few hold.

    Two separate reads, and each can fail without the other: the count comes
    from paging or from the index, the spread comes from the twenty largest
    accounts and is exact at any size. Pools are named separately rather than
    folded in -- on most tokens the largest account is the liquidity pool, and
    counting it would describe the DEX rather than anybody holding the token.
    """
    if not h:
        return ["👥 <b>Holders</b> <i>— could not read them</i>"]
    owners = h.get("owners")
    count = (f"{owners:,}+" if h.get("capped") else f"{owners:,}") if owners else None
    top = h.get("top") or []
    lead = f"👥 <b>{count} holders</b>" if count else "👥 <b>Holders</b>"
    out = []

    if top:
        # No verdict on the number: whether 40% in ten wallets is a treasury, a
        # locker or one person is what /scan reads, and this has not looked.
        out.append(lead + f" · top {len(top)} hold <b>{h['top10Pct']:.0f}%</b>")
        # Each with its own per cent sign and room around the separator.
        # "2.5·2.4·2.3·2.3·2.1%" was read as a single figure -- which it looks
        # exactly like -- rather than as five wallets.
        out.append("<i>biggest wallets: </i>"
                   + " <i>·</i> ".join(f"<b>{p:.1f}%</b>" for p in top[:5]))
        if (h.get("pooledPct") or 0) >= 1:
            out.append(f"<i>pools and vaults hold {h['pooledPct']:.0f}% more, "
                       "not counted above</i>")
    elif (h.get("pooledPct") or 0) >= 1:
        # Nothing failed: every one of the biggest accounts is a pool or a
        # vault, which is itself the answer.
        out.append(lead)
        out.append("<i>the largest accounts are all pools and vaults — "
                   f"{h['pooledPct']:.0f}% of supply</i>")
    elif count:
        out.append(lead)
        out.append("<i>too many accounts to weigh quickly</i>")
    else:
        return ["👥 <b>Holders</b> <i>— too many accounts to read quickly; "
                "/scan counts them properly</i>"]
    return out


def _authorities(t: dict, m: dict | None = None) -> str | None:
    # An ERC-20 first, because the Solana answer is actively wrong here.
    #
    # Below, an empty mintAuthority MEANS revoked and prints a padlock reading
    # "Mint and freeze revoked". An ERC-20 has neither authority to revoke, so
    # a token with no such fields would have collected that reassurance for
    # free -- a safety claim about a question the chain does not ask, on a
    # token that may well have an owner-only mint function.
    #
    # So this answers the questions that chain CAN answer instead.
    if (t or {}).get("authorityModel") == "erc20":
        warn = []
        if t.get("proxy"):
            warn.append("⚠️ <b>Upgradeable</b> — <i>the code behind this address "
                        "can be replaced</i>")
        # `is False`, not falsy. An unread flag arrives as None and means
        # nobody looked, which is not the same claim as "nobody published it".
        if t.get("verified") is False:
            warn.append("⚠️ <b>Source not published</b> — <i>nobody outside can "
                        "read what it does</i>")
        if warn:
            return "\n".join(warn)
        # The clean bill only where both flags were actually read. Blockscout
        # dropping the /addresses call left them both None, and the line below
        # would then hand a token a padlock on the strength of two reads that
        # never happened — the same mistake as printing "both revoked" over an
        # ERC-20, arrived at from the other direction.
        if t.get("verified") is None or t.get("proxy") is None:
            return ("<i>Contract flags could not be read — no word either way on "
                    "whether the source is published or the code upgradeable</i>")
        return ("📄 <b>Verified, not upgradeable</b> — <i>note this chain has no "
                "mint or freeze authority to revoke</i>")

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
        return "🔒 <b>Mint and freeze revoked</b>"
    what = " and ".join(live)
    return (f"⚠️ <b>{what.capitalize()} authority is still live</b> — "
            + ("<i>supply can still be printed</i>" if "mint" in live
               else "<i>your tokens can be frozen in place</i>"))


def price_card(q: dict) -> str:
    """What a token is, right now, in one read.

    Ordered by what somebody actually opens this for: market cap, which way it
    has moved, and whether anything is happening in it right now. Those three
    sit in the one quoted block, because Telegram draws a coloured rule beside
    a quote and that rule is the strongest mark on the card -- it had been
    marking the liquidity and the holder list, which is the wrong way round.
    Everything after it is supporting detail and now reads as such.

    Deliberately the shallow half of a scan. Everything here comes from three
    calls, and the things it does not say -- who the holders are, when they
    bought, how many wallets were made yesterday -- are said by /scan, which is
    a button away rather than a different command to remember.
    """
    if not q.get("found"):
        return ("❓ <b>Nothing found for that address</b>\n"
                f"<code>{esc(q['mint'])}</code>\n\n"
                "<i>No pool on DexScreener or Jupiter, and no mint account on "
                "Solana. Check the address — a token that has not launched yet "
                "looks exactly like this.</i>")

    m, t = q.get("market") or {}, q.get("token") or {}
    h = q.get("holders") or {}
    sym = q.get("symbol") or "?"
    price = m.get("priceUsd")
    mcap = m.get("marketCap") or m.get("fdv")
    chg = m.get("change24h")

    lead = "🐂" if (chg or 0) > 0 else "🐻" if (chg or 0) < 0 else "➖"
    head = f"{lead} <b>{esc(sym)}</b>"
    if q.get("name") and q["name"].strip().lower() != sym.strip().lower():
        head += f" · <i>{esc(q['name'])}</i>"
    L = [head]

    # The three things the card is opened for, and nothing else in here.
    lede = []
    first = []
    if mcap:
        first.append(f"💎 <b>{money(mcap)}</b> <i>mcap</i>")
    if chg is not None:
        first.append(f"<b>{_delta(chg, '24h')}</b>")
    if first:
        lede.append(" · ".join(first))

    now = []
    if m.get("change1h") is not None:
        now.append(f"<b>{_delta(m['change1h'])}</b>")
    said = _flow(m.get("buys1h"), m.get("sells1h"))
    if said:
        now.append(said)
    if now:
        lede.append("🕐 <b>1h</b> " + " · ".join(now))

    if price:
        # Sub-cent prices need their zeros; $0.00 is not a price. Last of the
        # three because it is the one nobody quotes each other.
        shown = token_price(price).lstrip("$")
        lede.append(f"💵 <i>${shown}</i>")
    if lede:
        L += ["", quoted(lede)]

    # Supporting detail, unmarked: read after the block above, not instead.
    body = []
    if m.get("liquidityUsd"):
        ratio = q.get("liqRatio")
        # Market cap over liquidity: how many times bigger the paper value is
        # than the money that would have to be there to realise it.
        body.append(f"💦 <b>Liquidity</b> {money(m['liquidityUsd'])}"
                    + (f" · <i>mcap is {ratio:.0f}x it</i>" if ratio and ratio >= 2 else "")
                    + (" · ⚠️ <i>thin</i>" if m["liquidityUsd"] < 15_000 else ""))
    if m.get("volume24h") is not None:
        vol = f"📊 <b>Volume</b> {_volume(m.get('volume24h'))} <i>24h</i>"
        if m.get("volume1h") is not None:
            vol += f" · {_volume(m['volume1h'])} <i>1h</i>"
        body.append(vol)
    if body:
        L += [""] + body

    # Jupiter counts holders too, and on a token too new for the chain read to
    # finish it is the only count there is.
    if not h.get("owners") and m.get("holderCount"):
        h = {**h, "owners": m["holderCount"], "capped": False}
    held = _concentration(h)
    if held:
        L += [""] + held

    tail = []
    auth = _authorities(t, m)
    if auth:
        tail.append(auth)
    venue = []
    if m.get("dex"):
        venue.append(esc(m["dex"]))
    if m.get("pairCount"):
        venue.append(f"{m['pairCount']} pool" + ("s" if m["pairCount"] != 1 else ""))
    if q.get("ageSeconds") is not None:
        venue.append(f"{_span(q['ageSeconds'])} old")
    links = [f'<a href="{esc(m[k])}">{name}</a>'
             for k, name in (("website", "Site"), ("twitter", "X"),
                             ("telegram", "TG")) if m.get(k)]
    if venue or links:
        tail.append("🏷 " + " · ".join(venue + links))
    if tail:
        L += [""] + tail

    L += ["", f"🪙 <b>CA</b> <code>{esc(q['mint'])}</code>",
          "<i>Price and pools only — /scan reads who is holding it.</i>"]
    return "\n".join(L)[:4096]


def _people(n) -> str:
    n = int(n or 0)
    return f"{n:,}"


def _holder_row(label: str, now: int, then: float, extra: str = "") -> str:
    """One window: what it was, what it is, and which way that is.

    The absolute change leads because that is the question -- "did people
    arrive or leave" -- and the percentage follows it in brackets for scale.
    Jupiter reports only the percentage; the count it implies is worked out
    here and marked as implied wherever it is shown.
    """
    delta = now - then
    arrow = "▲" if delta > 0 else "▼" if delta < 0 else "▬"
    pct = (delta / then * 100) if then else 0
    return (f"<b>{label}</b>  {arrow} <b>{delta:+,.0f}</b>"
            f"  <i>({pct:+.1f}%, was {_people(then)})</i>{extra}")


def holder_card(mint: str, symbol: str | None, now: int, windows: list,
                asked=None, measured=None, span: str | None = None,
                first_seen=None) -> str:
    """Holder count, and how it has moved.

    Two sources, never blended. Jupiter's rolling windows are what it reports
    for every token; the asked-for window is answered from this bot's own
    snapshots and only when one sits close enough to the moment in question.
    Each is labelled, because "down 200 in six hours" measured two different
    ways is two different claims.
    """
    tick = esc(_ticker(symbol)) if symbol else "this token"
    L = [f"👥 <b>HOLDERS</b> · {tick}", ""]

    if now:
        L.append(quoted([f"👥 <b>{_people(now)}</b> <i>holders right now</i>"]))
    else:
        L.append("<i>Could not read the holder count just now.</i>")

    # The window that was asked for, answered from what this bot recorded.
    if asked:
        L.append("")
        if measured:
            was, age = measured
            L.append(f"<b>Over the last {span}</b>")
            L.append(quoted([_holder_row(f"{span}", now, was)]))
            drift = abs(age - asked)
            if drift > 300:
                L.append(f"<i>Measured against my snapshot from "
                         f"{_left(age)} ago — the nearest I have to {span}.</i>")
        else:
            have = f"the oldest I have is {_left(first_seen[1])} ago" \
                if first_seen else "I have no earlier record of it"
            L.append(f"<i>I cannot answer {span} for this token yet: "
                     f"{have}. It is being recorded from now on, so ask again "
                     "later and it will be exact.</i>")

    if windows:
        L += ["", "<b>Jupiter's own windows</b>", quoted(windows)]

    L += ["", f"🪙 <b>CA</b> <code>{esc(mint)}</code>",
          "<i>A rising count is people arriving, not conviction — an airdrop "
          "and a bid look identical from here.</i>"]
    return "\n".join(L)[:4096]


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
ROW_BUDGET = 34
ROW_MAX = 4


def btn_width(text: str) -> int:
    """Roughly how wide a label renders, counting emoji as two.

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
    the rule Telegram actually applies, and it is why a fixed "two per
    row" produced both the unreadable six-up duration row and the
    truncated "Dormant / re-..." at two-up in the same keyboard.
    """
    rows, row, widest = [], [], 0
    for b in buttons:
        w = btn_width(b.get("text"))
        nxt = max(widest, w)
        if row and (len(row) >= cap or nxt * (len(row) + 1) > budget):
            rows.append(row)
            row, widest = [b], w
        else:
            row.append(b)
            widest = nxt
    if row:
        rows.append(row)
    return rows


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
    """The three things anyone does next after reading a quote.

    A scan is not started for them: it costs two minutes and a daily allowance,
    and a button that spends those without being asked is a button people learn
    to avoid.
    """
    rows = [[{"text": "🔬 Full scan", "callback_data": f"a:Q:s:{mint}"},
             {"text": "👀 Watch", "callback_data": f"a:Q:w:{mint}"}],
            [{"text": "🔄 Refresh", "callback_data": f"a:Q:r:{mint}"}]]
    url = (market or {}).get("url")
    if url:
        rows[1].append({"text": "📊 Chart", "url": url})
    return {"inline_keyboard": rows}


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
               "labelled", "score", "active")

_DIFF_HEAD = {
    "new": "🟢 <b>NEW</b>",
    "gone": "🔴 <b>GONE</b>",
    "upsized": "🟢 <b>UPSIZED</b>",
    "reduced": "🟠 <b>REDUCED</b>",
    "now_notable": "🟡 <b>NOW NOTABLE</b>",
    "worth_up": "🔵 <b>WORTH UP</b>",
    "labelled": "🟣 <b>NEWLY TAGGED</b>",
    "score": "🔷 <b>SCORE MOVED</b>",
    "active": "🟠 <b>STARTED TRADING</b>",
}

# How many rows per category. The point of the section is what changed, not an
# exhaustive ledger -- and render.fit() would drop the tail anyway, silently.
_DIFF_ROWS = 4


def scan_changes(diff: dict) -> list[str]:
    """CHANGES SINCE PREVIOUS SCAN, or an honest line about why there are none.

    Rendered from what services/scan_diff.compare returned and nothing else.
    An unavailable diff SAYS so -- "this is the first scan in this chat" and
    "nothing changed" are different sentences, and printing the second when the
    first is true is a claim the data does not support.
    """
    if not diff:
        return []
    if not diff.get("available"):
        reason = diff.get("reason")
        # Part 54: a first scan is a baseline, said as one -- not a blank
        # section a reader has to decode.
        if reason and "first scan" in reason:
            return ["🆕 <b>Baseline established</b> <i>— the first scan of this "
                    "token here; the next /scan shows what changed.</i>"]
        return [section("🔄", "SINCE YOUR LAST SCAN", [f"<i>{esc(reason)}</i>"])] \
            if reason else []

    changes = diff.get("changes") or []
    mkt = diff.get("market") or {}
    L = [sec("🔄", "SINCE YOUR LAST SCAN", f"{_ago_short(diff.get('gap_seconds'))} ago")]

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
            head.append(f"{d:+,} holders")
    if head:
        L.append(quoted([" · ".join(head)]))

    if not changes:
        L.append(quoted([f"<i>No new activity since then — no wallet moved "
                         f"enough to report. {esc(diff.get('note') or '')}</i>"]))
        return L

    # Part 58: the counts first, in one line, from the same categorised
    # changes the sections below list -- so the summary and the detail can
    # never disagree about how many there were.
    tally = []
    for kind, word in (("new", "new"), ("gone", "gone"), ("upsized", "added"),
                       ("reduced", "reduced"), ("now_notable", "now notable"),
                       ("active", "started trading")):
        n = sum(1 for c in changes if c["kind"] == kind)
        if n:
            tally.append(f"{'+' if kind != 'gone' else '−'}{n} {word}")
    if tally:
        L.append(quoted([" · ".join(tally)]))

    for kind in _DIFF_ORDER:
        rows = [c for c in changes if c["kind"] == kind]
        if not rows:
            continue
        lines = []
        for c in rows[:_DIFF_ROWS]:
            lines.append(_diff_row(kind, c))
        if len(rows) > _DIFF_ROWS:
            lines.append(f"<i>…and {len(rows) - _DIFF_ROWS} more</i>")
        L += [_DIFF_HEAD[kind], quoted(lines)]
    return L


def _diff_row(kind: str, c: dict) -> str:
    who = f"<code>{esc((c.get('owner') or '')[:12])}…</code>"
    if kind == "new":
        bits = [money(c["usd"])] if c.get("usd") is not None else []
        if c.get("pct"):
            bits.append(f"{c['pct']:.2f}% of supply")
        if c.get("labels"):
            bits.append(esc(", ".join(c["labels"][:2])))
        return f"{who} — {' · '.join(bits)}" if bits else who
    if kind == "gone":
        return f"{who} — was {money(c.get('was') or 0)}, holds nothing now"
    if kind in ("upsized", "reduced"):
        arrow = f"{money(c.get('was') or 0)} → {money(c.get('usd') or 0)}"
        pct = f" ({_delta(c['pct'])})" if c.get("pct") is not None else ""
        return f"{who} — {arrow}{pct}"
    if kind == "now_notable":
        return f"{who} — {money(c.get('usd') or 0)}, crossed the notable line"
    if kind == "worth_up":
        return (f"{who} — worth {money(c.get('was') or 0)} → "
                f"{money(c.get('worth') or 0)}")
    if kind == "labelled":
        return f"{who} — now {esc(', '.join(c.get('labels') or []))}"
    if kind == "score":
        return (f"{who} — {esc((c.get('score') or '').replace('_', ' '))} "
                f"{c.get('was'):.0f} → {c.get('now'):.0f}")
    if kind == "active":
        return f"{who} — {c.get('was')} → {c.get('trades')} trades"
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
    if tops:
        out.append("Top: " + ", ".join(
            esc(str(t["symbol"])) + (f" {money(t['value_usd'])}"
                                     if t.get("value_usd") is not None else "")
            + (" <i>(cost unknown)</i>"
               if t.get("cost_state") == "not_measured" else "")
            for t in tops[:3]))
    for x in said[:2]:
        out.append(f"<i>{esc(str(x))}</i>")
    f = lg.get("first_funding")
    if isinstance(f, dict) and f.get("src"):
        amt = (money(f["usd"]) if f.get("usd") is not None
               else f"{float(f.get('amount') or 0):.3g} {esc(str(f.get('asset') or ''))}")
        out.append(f"First funded by <code>{esc(_short_addr(f['src']))}</code> "
                   f"({amt}{', exchange' if f.get('is_exchange') else ''})")
    if isinstance(lg.get("dormant"), dict) and lg["dormant"].get("gap_seconds"):
        out.append(f"Dormant {_gap_words(lg['dormant']['gap_seconds'])} before "
                   f"it woke")
    fr = lg.get("fresh")
    if isinstance(fr, dict) and fr.get("funding_to_first_trade_seconds") is not None:
        out.append(f"Fresh: first buy {_gap_words(fr['funding_to_first_trade_seconds'])}"
                   f" after its first funding")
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
    return data.get("chain") or t.get("chain") or "solana"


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
    """The scan's first card, built from Telegram's own pieces (.184).

    Reported with a screenshot: "format it in the neatest way possible ...
    using the best things telegram provides". The token line links to its
    chart and the address is tap-to-copy; TOKEN, TOP HOLDERS and
    COORDINATION are each one quote (`section`) of short bold-valued rows;
    every caveat that used to sit between the facts is folded into one
    expandable Notes quote at the foot. The chart itself is the message's
    link preview, above the text (`audit.command._scan_chart`).
    """
    t, m, s = data["token"], data.get("market") or {}, data["stats"]
    chain = _scan_chain(data)
    notes: list[str] = []
    L = [token_title(t, chain, m.get("marketCap")), f"<code>{esc(t['mint'])}</code>"]

    tok = []
    facts = []
    if t.get("mintedTs"):
        facts.append(f"Age <b>{_ago(t['mintedTs'])}</b>")
    facts.append(f"Holders <b>{s['uniqueOwners']:,}</b>")
    tok.append(" · ".join(facts))
    mk = []
    if m.get("liquidityUsd"):
        mk.append(f"Liquidity <b>{money(m['liquidityUsd'])}</b>")
    if m.get("volume24h"):
        mk.append(f"Vol 24h <b>{money(m['volume24h'])}</b>")
    if mk:
        tok.append(" · ".join(mk))
    tok.append(f"Pooled or burned <b>{s['pooledPct']:.1f}%</b>")
    # The two authorities are the first thing to check on any token -- on a
    # chain that has them. _authorities answers a different question on an
    # ERC-20, because "both revoked" over a token with no authorities at all is
    # a reassurance nobody earned.
    if t.get("authorityModel") == "erc20":
        tok.append(_authorities(t) or "")
    else:
        live = [n for n, v in (("mint", t.get("mintAuthority")),
                               ("freeze", t.get("freezeAuthority"))) if v]
        tok.append(f"⚠️ <b>{' and '.join(live)} authority still live</b>" if live
                   else "✅ Mint and freeze revoked")
    L.append(section("🪙", "TOKEN", tok))

    hold = [f"Notable <b>{s['notable']}</b> of {s['scanned']}"
            f" · hold <b>{s['notablePct']}%</b> of supply"]
    rows, more = _entry_rows(data.get("entry"))
    hold += rows
    notes += more
    # A green light only where somebody actually looked.
    #
    # "No wallets matched the insider or bundle flags" is a finding, and on a
    # chain where neither test can run it is a finding nobody made. Both are
    # slot-based on Solana and there is no equivalent on an EVM chain, so the
    # card says they were not checked rather than reporting a clean result --
    # a reader glancing at a green tick has no way to tell the two apart, and
    # the tick is the half they will remember.
    absent = data.get("absent") or {}
    if s["flaggedPct"] > 0:
        tone = "🔴" if s["flaggedPct"] >= 20 else "🟡" if s["flaggedPct"] >= 7 else "🟢"
        hold.append(f"{tone} Insider or bundled wallets hold <b>{s['flaggedPct']}%</b>")
    elif "insider" in absent or "bundle" in absent:
        hold.append("⚪ Insider and bundle checks <b>did not run</b>")
        notes.append("Insider and bundle checks are measured in Solana slots, "
                     "which this chain does not have. Not a clean result: an "
                     "unasked question.")
    else:
        hold.append("🟢 No insider or bundle flags")
    L.append(section("👥", "TOP HOLDERS", hold, scope=f"{s['scanned']} scanned"))

    # Bundle-like groups and funding clusters, compactly, with the status on
    # the section itself. The deep dive is a button (and /bundle, /cluster).
    from audit import coordination as _coord
    scope, rows, more = coordination_rows(_coord.summarize(
        data.get("holders") or [], _coord_chain(data), deployer=t.get("deployer")))
    L.append(section("⚡", "COORDINATION", rows, scope=scope))
    notes += more

    # And how much of the holder detail was readable, when some of it was not.
    unknown = s.get("entryUnknown") or 0
    if unknown:
        notes.append(f"{unknown} of {s['scanned']} wallets kept more transfer "
                     "history than could be read back, so no entry point — and "
                     "no dormancy — is claimed for those.")
    if data.get("gmgnStatus"):
        notes.append(f"Trader records unavailable: {esc(data['gmgnStatus'])}.")

    # What changed since this room last scanned this token. Reads the diff the
    # scan path attached and renders nothing at all without one, so a scan with
    # no durable store behind it is the card it has always been.
    L += scan_changes(data.get("diff"))
    L.append(folded(notes))
    return blocks(L)


# ---------------- coordination (bundle-like, clusters) ----------------

def _coord_chain(data: dict) -> str:
    absent = data.get("absent") or {}
    if "bundle" in absent:
        return "evm"
    return (data.get("chain") or (data.get("token") or {}).get("chain")
            or "solana")


def coordination_rows(c: dict | None) -> tuple[str | None, list[str], list[str]]:
    """The scan card's COORDINATION section: (scope, rows, notes).

    Counts first, then the largest cluster with its share of the supply and
    the largest group, and the status on the section itself: this is a
    heuristic under test, and a count of "bundle-like" groups read without
    that word is a verdict nobody made.
    """
    if not c:
        return None, [], []
    if not c.get("measured"):
        return "not measured", [f"<i>{esc(c.get('why') or 'unavailable')}</i>"], []
    rows = [f"Bundles <b>0</b> verified · <b>{c['bundle_like']}</b> bundle-like"
            f" · <b>{c['coordinated']}</b> coordinated",
            f"Funding clusters <b>{c['clusters']}</b>"
            + (f" · holding <b>{c['cluster_pct']:.2f}%</b> of supply combined"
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


def _wallet_lines(wallets: list[str], cap: int = 8) -> list[str]:
    out = [f"<code>{esc(w)}</code>" for w in wallets[:cap]]
    if len(wallets) > cap:
        out.append(f"<i>…and {len(wallets) - cap} more</i>")
    return out


def _addr_link(chain: str, a: str) -> str:
    """A short address that opens the wallet's page: the full 44 characters
    wrapped onto two lines on a phone and a card of them was mostly address."""
    return f'<a href="{_link(chain, "address", a)}">{esc(_short_addr(a))}</a>'


def coordination_card(c: dict, token: dict, which: str, i: int) -> str:
    """One bundle-like group (`which`="B") or one cluster ("K"), deep dive.

    Sections as quotes (.184). A cluster shows its share of the supply and
    its COMMON FUNDING SOURCE -- who funded the wallets, how much SOL, when,
    and whether that address is the deployer or a holder itself (asked with
    a screenshot: "format it properly, add cluster percentage and common
    funding source"). Addresses are short links; the full ones are folded
    at the foot, tap to copy.
    """
    token = token or {}
    chain = token.get("chain") or "solana"
    sym = token_link(token, chain)
    rows = c.get("groups" if which == "B" else "cluster_rows") or []
    title = "⚡ <b>BUNDLE-LIKE GROUPS</b>" if which == "B" else "🔗 <b>FUNDING CLUSTERS</b>"
    status = esc(str(c.get("status") or "").lower())
    if not c.get("measured"):
        return blocks([f"{title} · {sym}",
                       section("⚪", "NOT MEASURED", [esc(c.get("why") or "unavailable")])])
    if not rows:
        return blocks([f"{title} · {sym}", f"<i>{status}</i>",
                       section("✅", "NONE FOUND", [
                           "No same-slot groups among the scanned holders."
                           if which == "B" else
                           "No two scanned holders share a funder (known "
                           "exchanges and services are left out)."]),
                       folded([esc(c.get("disclaimer") or "")])])
    i = max(0, min(int(i), len(rows) - 1))
    r = rows[i]
    L = [f"{title} · {sym}", f"<i>{i + 1} of {len(rows)} · {status}</i>"]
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
            out.append(f"<i>…and {len(members) - 8} more</i>")
        return out

    if which == "B":
        when = (f" · {_ago_short(int(time.time()) - r['entry_ts'])} ago"
                if r.get("entry_ts") else "")
        size = [f"Wallets <b>{len(r['wallets'])}</b>"
                + (f" · hold <b>{r['pct']:.2f}%</b> of supply" if r.get("pct") else ""),
                "Slot " + (f"<code>{r['slots'][0]}</code> <i>(same slot)</i>" if r["same_slot"]
                           else f"<code>{r['slots'][0]}</code>–<code>{r['slots'][-1]}</code>")
                + when]
        cap = ("unknown" if r.get("capital_usd") is None else money(r["capital_usd"]))
        size.append(f"Entry capital <b>{cap}</b>"
                    + ("" if r.get("capital_usd") is None
                       or r["capital_known"] == len(r["wallets"])
                       else f" <i>(cost known for {r['capital_known']} of "
                            f"{len(r['wallets'])})</i>")
                    + (f" · holding <b>{money(r['holding_usd'])}</b>"
                       if r.get("holding_usd") is not None else ""))
        L.append(section("📦", r["kind"], size))
        if r.get("shared_funders"):
            L.append(section("🏦", "SHARED FUNDER",
                             [_addr_link(chain, f) for f in r["shared_funders"][:3]]))
        members = r.get("members") or [{"wallet": w} for w in r["wallets"]]
    else:
        k = r
        size = [f"Wallets <b>{len(k['wallets'])}</b>"
                + (f" · hold <b>{k['pct']:.2f}%</b> of supply" if k.get("pct") is not None
                   else " · " + miss("share not read"))]
        money_bits = []
        if k.get("holding_usd"):
            money_bits.append(f"Worth now <b>{money(k['holding_usd'])}</b>")
        if k.get("capital_usd") is not None:
            money_bits.append(f"entry capital <b>{money(k['capital_usd'])}</b>"
                              + ("" if k["capital_known"] == len(k["wallets"])
                                 else f" <i>(cost known for {k['capital_known']})</i>"))
        if money_bits:
            size.append(" · ".join(money_bits))
        L.append(section("📦", "CLUSTER", size, scope=f"{k['type'].lower()} · "
                                                        f"{k['state'].lower()}"))
        src = [_addr_link(chain, k["funder"])]
        if k.get("funded_sol"):
            line = f"Sent <b>{k['funded_sol']:,.2f} SOL</b> to these wallets"
            if k["funded_known"] < len(k["wallets"]):
                line += f" <i>({k['funded_known']} of {len(k['wallets'])} read)</i>"
            src.append(line)
        else:
            src.append(miss("amounts not read on this scan"))
        if k.get("funded_first_ts"):
            first = _ago_short(int(time.time()) - k["funded_first_ts"])
            last = _ago_short(int(time.time()) - (k.get("funded_last_ts") or k["funded_first_ts"]))
            src.append(f"Funded <b>{first}</b> ago" + (f" → <b>{last}</b> ago" if last != first else ""))
        if k.get("funder_is_deployer"):
            src.append("⚠️ <b>The token's deployer</b>")
        fh = k.get("funder_holder")
        if fh:
            src.append("👤 Holds this token itself"
                       + (f": #{fh['rank']}" if fh.get("rank") else "")
                       + (f" · <b>{fh['pct']:.2f}%</b>" if fh.get("pct") is not None else ""))
        L.append(section("🏦", "COMMON FUNDING SOURCE", src))
        members = k.get("members") or [{"wallet": w} for w in k["wallets"]]
        if k.get("why_not_stronger"):
            notes.append(f"Why not stronger: {esc(k['why_not_stronger'])}.")

    L.append(section("🧾", "EVIDENCE", [f"• {esc(e)}" for e in r.get("evidence") or []]))
    L.append(section("👛", "WALLETS", members_block(members)))
    addrs = [f"<code>{esc(mm['wallet'])}</code>" for mm in members[:12]]
    if which == "K":
        addrs = [f"Funder <code>{esc(r['funder'])}</code>"] + addrs
    L.append(quoted(["📋 <b>Addresses</b> <i>· tap to copy</i>", *addrs], expandable=True))
    notes.append(esc(c.get("disclaimer") or ""))
    L.append(folded(notes))
    return blocks(L)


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


def wallet(h: dict, index: int, total: int) -> str:
    """One holder of a scanned token: who, what it holds here, how it trades
    everywhere, what it is worth, and whether to trust it -- four labelled
    sections of one-line facts, values in bold, so it reads at a glance.
    Each section is a Telegram quote (`section`, .184), like every card."""
    L = []
    tiers = _badges(h.get("labels") or [])
    # Every one of these was a hard subscript, and any of them missing
    # threw out of the button press that drew the card -- which is a
    # Next button that does nothing rather than a card with a gap in it.
    rank = h.get("rank")
    head = f"<b>#{rank}</b>" if rank is not None else "<b>This wallet</b>"
    L.append(f"{head} · <b>{esc(' · '.join(tiers))}</b>" if tiers else head)
    # Full address, alone, in a code span. Telegram makes those tap-to-copy, and
    # a truncated one copies as "FZ8p…eBeZ" — useless the moment you paste it.
    L += [f"<code>{esc(h.get('owner') or 'address not recorded')}</code>"]

    # ---- ON THIS TOKEN ------------------------------------------------------
    T: list[str] = []
    if h.get("positionUsd") is None:
        # A bare dash reads as a bug. It means the token has no market price to
        # multiply the balance by, which is a fact about the token.
        holds = miss("no market price for this token")
    else:
        share = _pct_of_wallet(h)
        holds = f"<b>{money(h['positionUsd'])}</b>" + (f" <i>({share})</i>" if share else "")
    fl = (f" · <b>{h['pct']:.2f}%</b> of float"
          if isinstance(h.get("pct"), (int, float)) else "")
    T.append(f"Holds — {holds}{fl}")
    # First entry, and what everything after it averaged out to. A wallet
    # that bought 34 times has one first entry, which says little about what
    # the position cost; the average (every buy at its own price) says that.
    avg = (h.get("pnl") or {}).get("avgMcap")
    if h.get("entryMcap"):
        first = (h.get("buys") or 1) > 1
        since = h.get("pnlPct")
        # The move only when there is one: moved(None) printed a dash in the
        # middle of the sentence.
        T.append(("First entry — " if first else "Entry — ")
                 + f"<b>{money(h['entryMcap'])}</b> MC"
                 + (f" · <b>{moved(since)}</b> since" if since is not None else ""))
    elif h.get("entryHow") in ("airdrop", "transfer"):
        # Not a buy, so there is no entry price to miss (.189): an airdropped
        # freshie is a different thing from one that paid, and says so.
        src = f", from {esc(_short_addr(h['entryFrom']))}" if h.get("entryFrom") else ""
        T.append("Entry " + ("🪂 <b>airdropped</b>" if h["entryHow"] == "airdrop"
                             else "<b>received by transfer</b>")
                 + f" <i>— not bought{src}</i>")
    else:
        T.append("Entry " + miss(h.get("entryPriceMiss") or "not priced"))
    if avg and (h.get("buys") or 1) > 1:
        since = (h.get("pnl") or {}).get("floatingPct")
        T.append(f"Avg entry — <b>{money(avg)}</b> MC"
                 f" <i>over {h['buys']} buys</i>"
                 + (f" · <b>{moved(since)}</b> on what it still holds"
                    if since is not None else ""))
    if h.get("buys") is not None:
        bought = "Bought once" if h["buys"] == 1 else f"Bought {h['buys']} times"
        sold = ("never sold" if h.get("sells") == 0
                else "sold once" if h.get("sells") == 1
                else f"sold {h.get('sells')} times")
        T.append(f"Trades — <b>{bought}, {sold}</b>")
    if any(l in TIMING for l in (h.get("labels") or [])):
        if h.get("dormantGapSec"):
            idle = f"Idle — <b>{_idle_for(h['dormantGapSec'])}</b> before buying"
            if h.get("lastActiveBeforeTs"):
                idle += f" <i>· last active {_stamp(h['lastActiveBeforeTs'])}</i>"
            T.append(idle)
            if (h.get("wokeSec") or 0) >= 60:
                # The gap is measured to before the wallet woke; say what it
                # did once awake, or "idle 15 days" sits beside activity twenty
                # minutes before the buy and reads as a contradiction.
                T.append(f"Woke — <b>{_idle_for(h['wokeSec'])}</b> before the buy")
        elif h.get("firstEverAction"):
            T.append("Idle " + miss("this token was the first thing the wallet ever did"))
    # Floating profit on this token, at the price this scan ran at.
    p = h.get("pnl")
    if p:
        move = "" if p.get("floatingPct") is None else f" ({moved(p['floatingPct'])})"
        line = (f"Floating — <b>{signed(p['floatingUsd'])}{move}</b>"
                f" <i>· paid {money(p['openCostUsd'])}</i>")
        if p.get("hasSold"):
            line += f" <i>· banked {money(p['realisedUsd'])}</i>"
        T.append(line)
    L.append(section("📍", "ON THIS TOKEN", T))

    # ---- EVERY TOKEN, LAST 30 DAYS ------------------------------------------
    # Boxed: a report on a different subject -- every token the wallet has
    # touched, in USD, from its trading record -- apart from this token's rows.
    g = h.get("gmgn")
    Q: list[str] = []
    if g:
        Q.append(_winrate(g))
        if g.get("netUsd") is not None:
            pct = f" ({moved(g['netUsd'] / g['costUsd'] * 100)})" if g.get("costUsd") else ""
            parts = []
            if g.get("realisedUsd") is not None:
                parts.append(f"realised {signed(g['realisedUsd'])}")
            if g.get("unrealisedUsd") is not None:
                parts.append(f"unrealised {signed(g['unrealisedUsd'])}")
            Q.append(f"Net — <b>{signed(g['netUsd'])}{pct}</b>"
                     + (f" <i>· {' · '.join(parts)}</i>" if parts else ""))
        elif g.get("realisedUsd") is not None or g.get("unrealisedUsd") is not None:
            Q.append(f"Realised — <b>{signed(g.get('realisedUsd') or 0)}</b>"
                     f" <i>· unrealised {signed(g.get('unrealisedUsd') or 0)}</i>")
        if g.get("statsKnown") and g.get("avgHoldSec"):
            Q.append(f"Avg hold — <b>{_hold(g['avgHoldSec'])}</b>")
        if _shown_tags(g):
            Q.append(f"Tagged — <i>{esc(', '.join(_shown_tags(g)))}</i>")
        if g.get("twitter"):
            Q.append(f'<a href="https://x.com/{esc(g["twitter"])}">@{esc(g["twitter"])}</a>'
                     f' · {g.get("followers") or 0:,} followers')
    else:
        Q.append(miss("No cross-token record for this wallet."))
    L.append(section("📊", "LAST 30 DAYS", Q, scope="every token"))

    if SHOW_TRADES and h.get("tradeDays"):
        D: list[str] = []
        for d in h["tradeDays"][:5]:
            what = ", ".join(x for x in [
                f"bought {money(d['boughtUsd'])}" if d["boughtUsd"] > 0 else "",
                f"sold {money(d['soldUsd'])}" if d["soldUsd"] > 0 else "",
            ] if x)
            D.append(f"{_day(d['day'])} — <b>{what}</b>"
                     + (f" <i>at {money(d['mcap'])} mc</i>" if d.get("mcap") else ""))
        L.append(section("🧾", "WHAT THEY DID", D))

    # ---- WALLET -------------------------------------------------------------
    # Priced from the wallet's own holdings, so this still reads when the
    # scanned token has no pool and every token-relative number is missing.
    W: list[str] = []
    _w = _worth.reading(h)
    if _w["kind"] == "exact":
        _n = h.get("positionCount") or 0
        W.append(f"Net worth — <b>{money(h.get('usdTotal') or 0)}</b>"
                 f" <i>· {_n} priced position{'' if _n == 1 else 's'}</i>")
        if (h.get("stableUsd") or 0) > 0 and (h.get("usdTotal") or 0) > 0:
            pct = round(h["stableUsd"] / h["usdTotal"] * 100)
            W.append(f"In stables — <b>{money(h['stableUsd'])}</b>"
                     + (f" <i>· {pct}% of it</i>" if pct else ""))
    else:
        # Three readings, as on an alert card: sold out is not unreadable.
        W.append("Net worth — " + _worth_tail(_w))
    held, hidden = _holdings(h.get("positions"), h.get("usdTotal"),
                             h.get("positionCount"))
    if held:
        top = " · ".join(f"<b>{esc(p['symbol'].strip() or '?')} {money(p['usd'])}</b>"
                         for p in held)
        W.append(f"Holds — {top}" + (f" <i>· and {hidden} smaller</i>" if hidden > 0 else ""))
    L.append(section("💰", "WALLET", W))

    # ---- VERDICT --------------------------------------------------------------
    if h.get("rating"):
        V = verdict(h["rating"])
        for n in h["rating"]["notes"][:3]:
            V.append(f"{'+' if n['points'] >= 0 else '−'} {esc(n['text'])}")
        L.append(section("⚖️", "VERDICT", V))

    # Per chain: a scan of an Ethereum token once offered a Solscan page for
    # every holder, because the link was right only for its old caller.
    _chain = h.get("chain")
    L.append(f'<a href="{_link(_chain, "address", h.get("owner") or "")}">'
             f'Open in {esc(chains.get(_chain).name)} explorer</a>'
             f' · wallet {index + 1} of {total}')
    return blocks(L)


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
    L.append(f"<code>{esc(h.get('owner') or '?')}</code>")

    # Said, not dashed: a bare "—" read as "holds nothing" when it meant
    # the position was never priced.
    held = "not priced" if h.get("positionUsd") is None else money(h["positionUsd"])
    share = _pct_of_wallet(h)
    _pct = f" · {h['pct']:.2f}% of float" if isinstance(h.get("pct"), (int, float)) else ""
    L.append(f"holds {held}" + (f" ({share.replace(' of wallet', '')})" if share else "")
             + _pct)
    L.append((f"in at {money(h['entryMcap'])} mc" if h.get("entryMcap") else "entry unknown")
             + f" · {moved(h.get('pnlPct'))} since")

    if h.get("buys") is not None:
        L.append(f"{h['buys']} buy{'' if h['buys'] == 1 else 's'}, "
                 + ("never sold" if h.get("sells") == 0 else f"{h.get('sells')} sells"))
    if any(l in TIMING for l in (h.get("labels") or [])) and (h.get("dormantGapSec") or 0) >= 86400:
        L.append(f"idle {_idle_for(h['dormantGapSec'])} first")
    if h.get("usdKnown"):
        L.append(f"wallet worth {money(h.get('usdTotal') or 0)} over "
                 f"{h.get('positionCount') or 0} positions")
    if h.get("pnl"):
        m = "" if h["pnl"].get("floatingPct") is None else f" ({moved(h['pnl']['floatingPct'])})"
        L.append(f"floating {signed(h['pnl']['floatingUsd'])}{m}")

    g = h.get("gmgn")
    if g:
        wr = ("win rate n/a" if g.get("winRate") is None
              else f"{round(g['winRate'])}% wr over {g['tokens']} tokens")
        net = "" if g.get("netUsd") is None else f" · net {signed(g['netUsd'])}"
        L.append(f"<i>30d: {wr}{net}</i>")
    if h.get("rating"):
        L += verdict(h["rating"])
    return "\n".join(x for x in L if x)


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

CHECK_PAGES = (("o", "🪪 Wallet"), ("v", "⚖️ Verdict"),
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


def _check_head(r: dict, brief: bool = True) -> list[str]:
    """Who this is, in two or three lines, on every page."""
    tiers = _badges(r.get("labels") or [])
    tag = _category_tag(r.get("category"))
    if tag:
        # First, because it is the answer to "what kind of wallet is this".
        tiers = [tag] + [t for t in tiers if t not in tag]
    L = [f"🪪 <b>WALLET</b> · {esc(' · '.join(tiers))}" if tiers else "🪪 <b>WALLET</b>",
         f"<code>{esc(r.get('address') or 'address not recorded')}</code>"]
    if not brief:
        return L
    # Identity only. Every figure that was on this line is also the headline of
    # one of the four pages, so the brief was repeating whichever page you were
    # about to read. Each number now appears in exactly one place.
    # Only the parts that exist. `style` comes from a trading record, which
    # covers Solana wallets, so on an EVM one this built [None, "worth $9.3k"]
    # and joined it into " · worth $9.3k" -- a separator with nothing on the
    # left of it, on every page of the card.
    bits = [esc(r["style"])] if r.get("style") else []
    if r.get("usdKnown"):
        bits.append(f"worth {money(r.get('usdTotal') or 0)}")
    if not bits:
        return L
    return L + ["<i>" + " · ".join(bits) + "</i>"]


def _explorer_line(r: dict, gmgn_on_solana: bool = False) -> str:
    """The wallet's page, per chain. Hardcoded Solscan links offered a Solana
    page for Base and Ethereum wallets once /walletcheck accepted them."""
    _chain = r.get("chain")
    url = _link(_chain, "address", r.get("address") or "")
    if gmgn_on_solana and chains.get(_chain).key == "solana":
        return f'<a href="{url}">Open in GMGN</a>'
    return f'<a href="{url}">Open in {esc(chains.get(_chain).name)} explorer</a>'


def wallet_check(r: dict, page: str = "o") -> str:
    if page == "v":
        return _check_verdict(r)
    if page == "r":
        return _check_record(r)
    if page == "p":
        return _check_performance(r)
    return _check_main(r)


def _check_main(r: dict) -> str:
    """Page one: what this wallet is. Present state only — worth, holdings, and
    how far back the chain data actually goes. Sections are quotes (.184)."""
    L = _check_head(r, brief=False)

    who = verdict(r["rating"]) if r.get("rating") else []
    # Only when there is a style to name. It is derived from a trading record,
    # which covers Solana only, so on an EVM wallet this printed a bare
    # em-dash with nothing on either side of it.
    if r.get("style"):
        who.append(f"{esc(r['style'])} — <i>{esc(r['styleWhy'])}</i>"
                   if r.get("styleWhy") else esc(r["style"]))
    L.append(quoted(who) if who else "")

    M: list[str] = []
    _w = _worth.reading(r)
    if _w["kind"] == "exact":
        M.append(f"Net worth <b>{money(r.get('usdTotal') or 0)}</b> <i>· "
                 f"{r.get('positionCount') or 0} priced position"
                 f"{'' if (r.get('positionCount') or 0) == 1 else 's'}</i>")
        if (r.get("stableUsd") or 0) > 0:
            pct = (round((r.get("stableUsd") or 0) / r["usdTotal"] * 100)
                   if r.get("usdTotal") else 0)
            M.append(f"In stables <b>{money(r.get('stableUsd') or 0)}</b>"
                     + (f" <i>· {pct}% of it</i>" if pct else ""))
    else:
        M.append("Net worth " + _worth_tail(_w))
    held, hidden = _holdings(r.get("positions"), r.get("usdTotal"),
                             r.get("positionCount"))
    if held:
        M.append("Holds " + " · ".join(
            f"{esc(p['symbol'].strip() or '?')} <b>{money(p['usd'])}</b>" for p in held)
            + (f" <i>· and {hidden} smaller</i>" if hidden > 0 else ""))
    L.append(section("💰", "MONEY", M))

    A: list[str] = []
    if r.get("firstTxTs"):
        A.append(f"First seen <b>{_stamp(r['firstTxTs'])}</b>" if r.get("txExact")
                 else f"Active since at least <b>{_stamp(r['firstTxTs'])}</b>")
    if r.get("lastTxTs"):
        A.append(f"Last active <b>{_stamp(r['lastTxTs'])}</b>")
    if r.get("txCount") is not None:
        _exact = r.get("txExact") is not False
        A.append(f"Transactions <b>{r['txCount']:,}{'' if _exact else '+'}</b>"
                 + ("" if _exact else " <i>— older history not read</i>"))
    # The evidence for the tag at the top (.200). A badge that claims the
    # wallet has gone quiet has to be able to show the silence, the same rule
    # as "if a badge claims money, the card must show the money" -- and the
    # money for WHALE/RICH is the MONEY section directly above.
    _cat = r.get("category") if isinstance(r.get("category"), dict) else {}
    if _cat.get("quiet_days") and "dormant" in (_cat.get("groups") or []):
        A.append(f"Quiet for <b>{_gap_words(_cat['quiet_days'] * 86400)}</b>"
                 " <i>— why it reads as dormant</i>")
    elif _cat.get("fresh") and "freshie" in (_cat.get("groups") or []):
        A.append("<i>Whole history is this short — why it reads as a "
                 "freshie</i>")
    L.append(section("🕐", "ACTIVITY", A))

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
                R.append(f"Last observed <b>{_stamp(rec['last_observed_ts'])}</b>")
        L.append(section("🗂", "IN RAYTRACK", R))
        # The ledger's own lines, boxed: its header comes off, the rows stay.
        led = [x for x in _ledger_lines(rec.get("ledger"))
               if x and x != "<b>💰 LEDGER</b>"]
        L.append(section("📒", "LEDGER", led))

    L.append(_explorer_line(r))
    return blocks(L)


def _check_verdict(r: dict) -> str:
    """Page two: whether to trust it, and on what grounds.

    Every reason, not the top four the main card had room for — this is the page
    that exists to show the working, so truncating it here would leave the
    working nowhere.
    """
    L = _check_head(r)
    rating = r.get("rating") or {}
    # The band and its reasons, and nothing else -- what kind of trader it is
    # is page one's job. The meter's scale goes to the notes.
    wide = verdict(rating, wide=True)
    L.append(quoted(["⚖️ <b>VERDICT</b>"] + [x for x in wide if x and not x.startswith("<i>")]))
    plus = [n for n in rating.get("notes", []) if n["points"] >= 0]
    minus = [n for n in rating.get("notes", []) if n["points"] < 0]
    L.append(section("🔻", "AGAINST", [f"− {esc(n['text'])}" for n in minus]))
    L.append(section("🔺", "IN FAVOUR", [f"+ {esc(n['text'])}" for n in plus]))
    notes = [x[3:-4] for x in wide if x.startswith("<i>") and x.endswith("</i>")]
    # Only when there IS a rating but nothing moved it. With no rating at all,
    # the verdict block has already said so and saying it twice reads as a bug.
    if rating and not rating.get("notes"):
        L.append("<i>Nothing found that moves it either way, so it sits at the "
                 "starting 50.</i>")
    notes.append("A verdict on the wallet, not on any one token. It weighs age, "
                 "what the money is spread across, and the cross-token record.")
    L.append(folded(notes))
    return blocks(L)


def _check_record(r: dict) -> str:
    """Page three: the cross-token record. A different subject from everything
    on page one — every token this wallet has touched, not its present state."""
    g = r.get("gmgn") or {}
    L = _check_head(r)

    Q: list[str] = []
    if not g:
        # The reason, when there is one. "No cross-token record" covers a
        # wallet that has never traded, a wallet whose trades could not be
        # valued, and a service that was down -- three different facts a reader
        # would act on differently, printed identically.
        why = r.get("gmgnStatus")
        Q.append(f"<i>No record to show — {esc(why)}.</i>" if why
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
        if g.get("netUsd") is not None:
            Q.append(f"Net <b>{signed(g['netUsd'])}</b>")
    L.append(section("📊", "TRACK RECORD", Q, scope="last 30 days, every token"))
    # Outside the box, because the box is headed "last 30 days" and this is not.
    if g.get("allTimeRealisedUsd") is not None:
        L.append(f"<i>All time, since the wallet began: "
                 f"<b>{signed(g['allTimeRealisedUsd'])}</b> realised</i>")

    if g.get("statsKnown"):
        rows = []
        if g.get("avgHoldSec"):
            rows.append(f"Average hold <b>{_hold(g['avgHoldSec'])}</b>")
        graded = sum(g.get(k) or 0 for k in ("rugged", "losers", "small", "good", "moon"))
        if graded:
            rows += ["<i>How its positions ended</i>",
                     f"Over 5x <b>{g.get('moon') or 0}</b> · 2x–5x <b>{g.get('good') or 0}</b>"
                     f" · flat–2x <b>{g.get('small') or 0}</b>",
                     f"Down, not wiped <b>{g.get('losers') or 0}</b>"
                     f" · below −50% <b>{g.get('rugged') or 0}</b>"]
        L.append(section("🧭", "HOW IT TRADES", rows))

    who = []
    if _shown_tags(g):
        who.append(f"Tagged <b>{esc(', '.join(_shown_tags(g)))}</b>")
    if g.get("twitter"):
        who.append(f'<a href="https://x.com/{esc(g["twitter"])}">@{esc(g["twitter"])}</a>'
                   f' · {g.get("followers") or 0:,} followers')
    if g.get("createdTokens"):
        who.append(f"Deployed <b>{g['createdTokens']}</b> token"
                   f"{'' if g['createdTokens'] == 1 else 's'} of its own")
    L.append(section("👤", "WHO IT IS", who))

    # GMGN is where a Solana record comes from, so it is the right place to
    # send somebody looking at one -- and it indexes no other chain, so on an
    # EVM wallet the link goes to that chain's explorer instead.
    L.append(_explorer_line(r, gmgn_on_solana=True))
    return blocks(L)


def _check_performance(r: dict) -> str:
    """Page four: the individual trades behind the record.

    Recent, not all-time, and labelled that way — pulling a wallet's whole
    history would be dozens of throttled calls.
    """
    L = _check_head(r)
    seen = r.get("tradesSeen") or 0
    if not (r.get("wins") or r.get("losses")):
        L.append(section("🎯", "RECENT TRADES", [
            "<i>No closed trades in the recent activity read. A wallet that "
            "has only been buying has nothing realised to show.</i>"],
            scope="profit actually taken"))
        return blocks(L)

    L.append(section("🟢", "BEST", [
        f"{esc(t['symbol'].strip() or '?')} <b>{signed(t['pnl'])}</b>"
        for t in (r.get("wins") or [])[:5]] or ["<i>none in the trades seen</i>"],
        scope="profit actually taken"))
    L.append(section("🔴", "WORST", [
        f"{esc(t['symbol'].strip() or '?')} <b>{signed(t['pnl'])}</b>"
        for t in (r.get("losses") or [])[:5]] or ["<i>none in the trades seen</i>"]))

    c = r.get("cycle") or {}
    if c.get("known"):
        # The evidence behind the bot call, shown rather than asserted. Buys per
        # token is the whole distinction: a person adds to a position, a script
        # buys once and moves on.
        L.append(section("🔁", "TRADING PATTERN", [
            f"<b>{c['buysPerToken']:.1f}</b> buys per token · {c['buys']} buys, {c['sells']} sells",
            f"Averages in on <b>{round(c['dcaShare'] * 100)}%</b> of positions",
            "<i>Buys once and sells once — a repeating cycle</i>" if c.get("cycling")
            else "<i>Adds to positions, so it is not running a fixed cycle</i>",
        ]))
    L.append(f"<i>From the {seen} token{'' if seen == 1 else 's'} in its recent "
             "activity, not its whole history.</i>")
    return blocks(L)


# ---------------- /watch ----------------

def watch_offer(mint: str, symbol: str | None = None) -> str:
    """What comes back when someone drops an address in the chat.

    Deliberately not a scan. Pasting a contract is not asking for two minutes of
    work and forty wallets — it is usually just sharing it. This offers, and
    costs nothing if ignored.
    """
    what = f"<b>{esc(symbol)}</b>" if symbol else "this token"
    return (f"👀 Watch {what}?\n"
            f"<code>{esc(mint)}</code>\n\n"
            "<i>I will say something when a whale, a dormant wallet or a "
            "freshly made one buys it. Pick how long to keep looking.</i>")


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
    """The force_reply prompt behind the Custom button.

    Reply-to rather than "just send it next": in a group two people can be
    setting up watches at once, and a bare next-message rule would give one of
    them the other's answer.
    """
    what = f"<b>{esc(symbol)}</b>" if symbol else "that token"
    return (f"⏱ How long should I watch {what}?" + '\n\n' + "<i>Reply with something like</i> <code>90m</code>, <code>6h</code> "
            "<i>or</i> <code>3d</code> — <i>up to 14 days.</i>")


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
                  mcap: float | None = None, chain: str | None = None) -> str:
    """What was just set up, the valuation it starts from, and -- on a
    chain nothing sweeps -- what it will never be able to tell you.

    The cap is here because every alert afterwards measures against it: "up 87%
    since you started watching" means nothing if nobody was ever shown the
    number it is 87% above. It was not on this card at all.

    THE CHAIN CAVEAT IS NOT DECORATION. `poll_evm_all` iterates
    `chains.EVM_CHAINS`, which is the EVM chains carrying WALLET_HISTORY
    -- ethereum and base. BNB and Robinhood are RPC_ONLY, so a watch on
    one of them is placed, listed, counted, expires on schedule and can
    never produce a single buy alert. Without this line the silence
    afterwards reads as "nobody bought", which is a finding, rather
    than "nothing was ever looking", which is the truth.
    """
    out = [f"👀 {'Extended' if extended else 'Watching'} <b>{esc(symbol)}</b> "
           f"until {_stamp(until)}"]
    if mcap:
        out.append(f"💎 <b>{money(mcap)}</b> <i>mcap now — alerts measure from "
                   "here</i>")
    out += [f"🪙 <b>CA</b> <code>{esc(mint)}</code>", ""]
    if _sweeps_for_buys(chain) is False:
        out += [f"⚠️ <i>No wallet history is available on "
                f"<b>{esc(chain or 'this chain')}</b>, so nothing sweeps it "
                "for buys. Price and the watchlist work; a buy alert "
                "cannot fire here.</i>", "",
                "<i>Stop early with</i> <code>/unwatch</code>"]
    else:
        out += ["<i>Whales, dormant wallets and fresh ones only. "
                "Stop early with</i> <code>/unwatch</code>"]
    return "\n".join(out)


def watch_already(mint: str, symbol: str | None, until: int,
                  mcap_now=None, mcap_at=None) -> str:
    """Asking to watch something already being watched.

    It used to extend the watch silently, on the reasoning that asking again is
    how somebody says "keep going". Which is true sometimes and wrong the rest
    of the time -- often it is somebody who has forgotten it is running, and
    quietly resetting the clock tells them nothing and takes the decision away.
    So it says what is already set and offers the choices.
    """
    left = max(0, until - int(time.time()))
    L = [f"👀 <b>Already watching {esc(_ticker(symbol)) if symbol else 'this token'}</b>",
         "",
         quoted([f"⏳ <b>{_left(left)} left</b> · <i>until {_stamp(until)}</i>"]
                + ([f"💎 <b>{money(mcap_now)}</b> <i>mcap now</i>"
                    + (f" · <i>watch began at {money(mcap_at)}</i>"
                       if mcap_at else "")] if mcap_now else []))]
    L += ["", f"🪙 <b>CA</b> <code>{esc(mint)}</code>", "",
          "<i>Nothing has changed. Add time, stop it, or leave it as it is.</i>"]
    return "\n".join(L)


def watch_already_keyboard(mint: str) -> dict:
    """Add time, set a length by hand, stop, or walk away.

    The additions are additions rather than replacements: somebody pressing +1d
    on a watch with four days left means five days, which is what "add time"
    reads as everywhere else.
    """
    return {"inline_keyboard": fit_rows([
        {"text": "+6h", "callback_data": f"a:E:6h:{mint}"},
        {"text": "+1d", "callback_data": f"a:E:1d:{mint}"},
        {"text": "+3d", "callback_data": f"a:E:3d:{mint}"},
        {"text": "⏱ Custom", "callback_data": f"a:E:c:{mint}"}]) + [
        [{"text": "🛑 Stop watching", "callback_data": f"a:E:x:{mint}"},
         {"text": "✕ Leave as is", "callback_data": f"a:E:n:{mint}"}]]}


def watch_list(rows: list[dict], cap: int = 10,
               radar: list | None = None) -> str:
    """What this chat is watching. Ordered by whatever lapses soonest.

    Carries the market cap now against the cap when the watch was set, because
    the first question about a token you started watching yesterday is whether
    anything happened to it while you were not looking.
    """
    if not rows:
        empty = [
            "<b>👀 WATCHLIST</b>",
            "",
            "Nothing is being watched here.",
            "",
            "<i>Paste a contract address, or send</i> <code>/watch &lt;mint&gt; 6h</code>",
        ]
        # REACHABLE FROM THE EMPTY BRANCH TOO. This returned early, so a
        # room that had never typed /watch would read "nothing is being
        # watched here" while the engine was watching nine things — which
        # is the exact split §4 exists to close, printed as a fact.
        return fit(empty + _radar_watches(radar, set()))

    # One quote per watch (.190, the one card format): the token, how long is
    # left and its chain on the first row, the market and alerts under it,
    # tracking, then the tap-to-copy address -- values bold.
    L = [f"👀 <b>WATCHLIST</b> <i>· {len(rows)} of {cap}</i>"]
    for t in rows:
        left = max(0, (t.get("until") or 0) - int(time.time()))
        # The chain, on the first row, because this list spans five of them
        # and a row that does not say which one leaves the reader to guess
        # from the address shape -- which does not tell Ethereum from Base.
        Q = [f"<b>{esc(t.get('symbol') or '?')}</b> · {_chain_name(t.get('chain'))}"
             f" · <b>{_left(left)}</b> left"]
        line = []
        if t.get("mcap"):
            bit = f"MC <b>{money(t['mcap'])}</b>"
            # Only when it has actually moved. "+0.0% since watched" on a watch
            # set four minutes ago is a line that says nothing. Per chat:
            # watching() puts this room's own starting cap on the row.
            started = t.get("mcapAtWatch")
            if started:
                delta = (t["mcap"] / started - 1) * 100
                if abs(delta) >= 1:
                    bit += f" · {moved(delta)} since watched"
            line.append(bit)
        hits = t.get("alerts") or 0
        line.append(f"<b>{hits}</b> alert{'' if hits == 1 else 's'}" if hits else "nothing yet")
        Q.append(" · ".join(line))
        # Watching and tracking are different things and the list has to say
        # which is which (SS19). A row that showed only one of them would let
        # somebody believe the bot is doing work it is not.
        if (tr := t.get("tracking")) is not None:
            if tr.get("tracking"):
                # `_expiry_words` returns "expired" at or below zero; a
                # subscription with no recorded expiry must not read as ended.
                raw = tr.get("expires_in")
                if raw is None:
                    when = ""
                elif int(raw) <= 0:
                    when = " · expiring now"
                else:
                    when = f" · {esc(_expiry_words(raw))} left"
                Q.append(f"🔔 tracking{when}"
                         + (f" · {esc(' · '.join(tr.get('intervals') or []))}"
                            if tr.get("intervals") else ""))
            else:
                Q.append("🔕 tracking off")
        Q.append(f"<code>{esc(t['mint'])}</code>")
        L.append(quoted(Q))

    L += _radar_watches(radar, {str(t.get("mint") or "") for t in rows})
    L.append("<i>Tap a token below to set alerts, or stop one with</i> "
             "<code>/unwatch &lt;mint&gt;</code>")
    return fit(L)


#: `token_watches.reason` is an enum, and this section printed it at the
#: owner -- RADAR_DISCOVERY, in capitals, as a sentence -- whenever the
#: watch had no note on it yet.
_WATCH_REASON_WORDS = {
    "RADAR_DISCOVERY": "the radar found it",
    "TRACKED_WALLET_BUY": "a tracked wallet bought it",
    "MANUAL_WATCH": "added by hand",
    "SCAN": "scanned here",
}


def _radar_watches(radar, already: set) -> list:
    """Tokens the ENGINE is watching that this room did not ask for.

    §4: the radar and /watchlist are one watch system seen two ways. They
    were not -- `/watchlist` read `watch_targets` (what a room typed in)
    and the radar escalated into `token_watches` (what the product found),
    and neither had ever heard of the other. `watch_service.start` already
    syncs the first into the second, so this closes the other direction:
    what the product found, shown where the operator looks.

    SEPARATE SECTION, not merged into the list above. A token this room
    chose and a token the radar promoted are different claims, and the
    buttons underneath only apply to the first -- a merged list would
    offer an Unwatch that does nothing to half of it.
    """
    rows = [r for r in (radar or [])
            if str(r.get("token") or "") not in already]
    if not rows:
        return []
    # NOT "FOUND BY THE RADAR" any more. A contract put on the radar by
    # hand is recorded as one now, and it belongs in this section --
    # it is the engine's watch rather than this room's -- but the radar
    # did not find it, and the heading said it had.
    out = ["", "<b>📡 WATCHED BY THE ENGINE</b>"]
    for r in rows[:6]:
        sym = esc(r.get("symbol") or _short_addr(r.get("token")))
        # AN ENUM IS NOT A SENTENCE. With no note yet on the watch this
        # fell through to `reason` and printed RADAR_DISCOVERY at the
        # owner.
        why = (r.get("why") or "").strip()
        if why in _WATCH_REASON_WORDS or not why:
            why = _WATCH_REASON_WORDS.get(
                why or str(r.get("reason") or ""), "")
        out.append(f"• {sym} — <i>{esc(why[:44])}</i>" if why
                   else f"• {sym}")
    if len(rows) > 6:
        out.append(f"<i>and {len(rows) - 6} more — /dexradar</i>")
    out.append("<i>These are watched by the engine, not by this room. "
               "/dexradar shows why.</i>")
    return out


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
        chain = t.get("chain") or "solana"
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
    """Which watched token to look at, with the count on the button itself.

    The count belongs on the button, not behind it. Half the value of this list
    is seeing at a glance which token the sleepers went for, and a picker that
    makes you open six cards to find that out is a worse version of scrolling
    the chat.
    """
    if not rows:
        return ("<b>😴 DORMANT BUYERS</b>\n\n"
                "Nothing is being watched here.\n\n"
                "<i>Start with</i> <code>/watch &lt;mint&gt;</code>", None)

    total = sum(counts.get(t["mint"], 0) for t in rows)
    L = ["<b>😴 DORMANT RE-ENTRIES</b>",
         f"{total} re-entr{'y' if total == 1 else 'ies'} · {len(rows)} "
         f"watched token{'' if len(rows) == 1 else 's'}", ""]
    if total:
        L.append("<i>Wallets that had been silent for a week or more, then "
                 "woke up for one of these. Pick one to see who, longest "
                 "asleep first.</i>")
    else:
        L.append("<i>No dormant wallet has bought any of these since you "
                 "started watching. That is a real answer, not a missing "
                 "one.</i>")

    # Most re-entries first. A bare "—" for zero read as "unknown"; zero is a
    # measured answer here (the alerts this room received), so it says 0.
    buttons = []
    for t in sorted(rows, key=lambda t: -counts.get(t["mint"], 0)):
        n = counts.get(t["mint"], 0)
        sym = _ticker(t.get("symbol")) if t.get("symbol") else t["mint"][:4]
        buttons.append({"text": f"{sym} · {n} wallet{'' if n == 1 else 's'}",
                        "callback_data": f"a:D:{t['mint']}"})
    kb = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return fit(L), {"inline_keyboard": kb}


def dormant_card(symbol, mint: str, rows: list[dict],
                 since: int | None = None,
                 chain: str | None = None) -> tuple[str, dict]:
    """Who slept, how long, and what they did when they woke up.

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

    name = _ticker(symbol) if symbol else mint[:6]
    head = [f"<b>😴 DORMANT BUYERS</b> <i>— {esc(name)}</i>"]
    if since:
        head.append(f"<i>Since you started watching, {_stamp(since)}</i>")

    if not rows:
        head += ["", "No dormant wallet has bought this since you started "
                 "watching.", "",
                 "<i>Every buyer so far was either active recently or did not "
                 "clear the size floor.</i>"]
        return "\n".join(head), dormant_keyboard(mint)

    # Only the ones nothing has been spent on yet. A wallet the chain has
    # already been read for and had no gap to give is answered, not pending,
    # and offering to go and read it again is offering to buy the same nothing.
    blank = sum(1 for r in rows if not r["gapSec"] and not r.get("checked"))
    head += ["", f"<b>{len(rows)}</b> woke up for this, longest sleep first."]
    if blank:
        # Say what happened, rather than printing a blank at somebody twenty
        # seven times. The alert DID say how long each had slept -- the record
        # kept the label and dropped the sentence, so the number went to the
        # chat and nowhere else. It is still readable off the chain, and
        # opening this card starts reading it.
        head.append(f"<i>🔍 {blank} of them alerted before the sleep length "
                    "was being kept. Reading those off the chain now — this "
                    "card fills itself in when they land, in under a "
                    "minute.</i>")
    # Said once, not implied thirty times by an absent line on every row.
    if (ch := chains.get(chain)) and ch.is_evm:
        head.append(f"<i>Positions are not read on {esc(ch.name)} yet, so "
                    "these rows say who woke up and not what they did with "
                    "it.</i>")
    head.append("")

    # Twelve was the cap and twelve does not fit. Measured on the real
    # renderer: twelve dormant rows come to 4,096 characters exactly, so the
    # card was cut mid-tag and Telegram refused the message -- which is why a
    # list of 94 would not open at all while a list of nine was fine. The rows
    # are built here and `fit` decides how many survive, so the limit is the
    # space a row actually takes rather than a number that was right once.
    shown = 0
    used = sum(len(x) + 1 for x in head)
    for i, r in enumerate(rows[:MAX_DORMANT_ROWS], 1):
        # The sleep is the headline of every row, so it leads the line.
        slept = (f"<b>{_span_words(r['gapSec'])}</b> asleep" if r["gapSec"]
                 else ("<b>asleep</b> <i>— length not recorded, and the chain "
                       "no longer shows a gap</i>" if r.get("checked")
                       else "<b>asleep</b> <i>— length not yet read back</i>"))
        # The sleep and the size on the first line, both bold: the two facts
        # this list is read for. The rest is context, in italic, after.
        line = [f"{i}. 💤 {slept}"
                + (f" · bought <b>{money(r['buyUsd'])}</b>" if r.get("buyUsd") else "")]
        bits = []
        if (r.get("buys") or 1) > 1:
            bits.append(f"{r['buys']} buys since")
        if (r.get("wokeSec") or 0) >= WOKE_MIN_SEC:
            # The funding hop. A wallet funded twenty minutes before it bought
            # is the more interesting kind of dormant, not the less.
            #
            # Gated on the judge's own threshold, and worded in the judge's own
            # units, because this line and the quote under it are the same claim
            # and were disagreeing. It read `_left(wokeSec)`, which floors
            # everything under two minutes to "1m" -- correct where _left is
            # used for time REMAINING, where "0m left" would be wrong, and a
            # fabricated minute here. On EVM an approve() lands seconds before
            # the swap, so 57 of 58 $ASTEROID rows claimed "moved 1m before
            # buying" over a reasons block that had said nothing of the kind.
            bits.append(f"moved {_span_words(r['wokeSec'])} before buying")
        if r.get("at"):
            bits.append(f"bought {_stamp(r['at'])}")
        # The four times a dormant row is about, each named (.190): when it
        # was last active, how long it slept (the headline), when it moved
        # again, and when it bought. "Last active" is the buy, less the wake
        # delay, less the gap -- the gap is measured to before it woke.
        if r.get("at") and r.get("gapSec"):
            bits.insert(0, "last active " + _stamp(r["at"] - (r.get("wokeSec") or 0)
                                                   - r["gapSec"]))
        # In time order: last active, woke, bought -- then how many buys since.
        bits.sort(key=lambda b: b.endswith("buys since"))
        if bits:
            line.append("<i>" + " · ".join(bits) + "</i>")
        # Where the wallet stands on this token: what it paid, what the bag is
        # worth now, and everything realised and on paper added together. The
        # sleep says who woke up; this says whether they were right.
        if pos := _dormant_position(r):
            line.append(pos)
        # What the alert itself said, when it was kept. The bot already wrote
        # this sentence once; rebuilding a worse one from the parts was the
        # bug, not the missing number.
        for why in (r.get("why") or [])[:2]:
            if why and not why.startswith("wallet holds"):
                line.append(f"<i>“{esc(why)}”</i>")
        line.append(f"<code>{esc(r['wallet'])}</code>")
        # Measured before it is added, not trimmed after. `fit` is the safety
        # net that stops a broken card reaching Telegram; counting here is what
        # lets the card say honestly how many wallets it left out, because by
        # the time fit() drops a line it is counting lines and the reader is
        # asking about wallets.
        cost = sum(len(x) + 1 for x in line) + 26       # + the quote's tags
        if used + cost > ROOM:
            break
        head.append(quoted(line))       # one quote per wallet, the one card format
        used += cost
        shown += 1

    if len(rows) > shown:
        left = len(rows) - shown
        head.append(f"<i>and {left} more — the longest asleep are shown "
                    "first</i>")
    return fit(head), dormant_keyboard(mint, blank)


def _dormant_position(r: dict) -> str:
    """Average entry, what the bag is worth now, and cumulative P&L.

    One line, in that order, because that is the order the questions come in:
    what did they pay, what is it worth, are they up. Anything not known is
    left out rather than printed as a zero -- a wallet whose position has not
    been read yet has no P&L, and "$0" is a claim.
    """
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


def dormant_keyboard(mint: str, missing: int = 0) -> dict:
    """Two buttons, and no "go and read it" button among them.

    There was one. It sat under twelve rows of wallet addresses, which is a
    long way to scroll to be told that the thing you asked for needs asking
    for again -- so the reading happens on open instead, and Refresh (which
    re-opens) is what picks up anything a first pass did not reach.
    """
    # Packed rather than paired: "🔄 Refresh (3 left)" is nineteen wide
    # and will not sit beside anything on a phone, so it takes its own
    # row when it has a count and shares one when it does not.
    return {"inline_keyboard": fit_rows([
        {"text": "↩ All tokens", "callback_data": "a:D:-"},
        {"text": "🔄 Refresh" if not missing else f"🔄 Refresh ({missing} left)",
         "callback_data": f"a:D:{mint}"}])}


def _left(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds >= 86400:
        return f"{seconds // 86400}d {seconds % 86400 // 3600}h"
    if seconds >= 3600:
        return f"{seconds // 3600}h {seconds % 3600 // 60}m"
    return f"{max(1, seconds // 60)}m"


def _clips(clips: list) -> str:
    """The individual buys behind a top-up, and how long they took."""
    shown = clips[:6]
    line = " · ".join(money(c["usd"]) for c in shown)
    if len(clips) > len(shown):
        line += f" · <i>+{len(clips) - len(shown)} more</i>"
    span = (clips[-1]["ts"] or 0) - (clips[0]["ts"] or 0)
    if span >= 60:
        line += f" <i>over {_left(span)}</i>"
    return line


def _since_watched(hit: dict) -> str:
    """How far the cap has moved since THIS room started watching.

    On the full card it leads; here it rides on the market cap it modifies.
    A top-up at $94M means one thing on a watch that began at $20M and quite
    another on one that began at $120M, and the short card was dropping the
    difference entirely.
    """
    started, now = hit.get("mcapAtWatch"), hit.get("mcap")
    if not (started and now):
        return ""
    delta = (now / started - 1) * 100
    if abs(delta) < 5:
        return ""
    return f" <i>({_delta(delta)} since you started watching)</i>"


def watch_dca(hit: dict) -> str:
    """A wallet adding to a position already reported.

    This was four lines: "Topped up $723 — 6 buys, now 7 in total". Every
    number in it was true and none of them answered the question, which is
    whether somebody is building a position or fidgeting. Six buys and no sells
    is accumulation; six buys and five sells is a wallet trading, and a card
    that only counts prints the same "6" for both.

    Now it leads with what the add DID to the position and what that is worth,
    and it degrades exactly like the first-buy card: with no enrichment it
    falls back to the four lines it always was, so nothing is lost when the
    intelligence layer is absent.
    """
    intel = hit.get("intel") or {}
    conv = intel.get("conviction") or {}
    tiers = _badges(hit.get("labels") or []) or ["NOTABLE"]
    nth = hit.get("nth") or 2

    # The headline names what happened to the position, not just that a buy
    # happened. "LIGHT TOP-UP" and "HEAVY ACCUMULATION" are different events
    # and both used to render as "added to".
    head = conv.get("headline") or "➕ ADD"
    chain = hit.get("chain")
    L = [f"{head} · <b>{esc(' · '.join(tiers))}</b> · "
         f'<a href="{_link(chain, "chart", hit.get("mint"))}">'
         f"<b>{esc(_ticker(hit.get('symbol')))}</b></a>"]

    # The EVENT first (hardening brief, Part 3): how much was added and at
    # what cap, on the line under the headline. Then who and which token --
    # the full addresses are for copying, not reading first -- and then the
    # conviction banner, which says what the add did to the position.
    L.append(f"<b>Topped up {_buy_size(hit)}</b>"
             + (f" at <b>{money(hit['mcap'])}</b> entry MC" + _since_watched(hit)
                if hit.get("mcap") else " — <i>entry MC unavailable</i>")
             # One line can cover several buys: buys inside the quiet window
             # are summed rather than dropped. Say how many, so the figure is
             # not mistaken for a single order.
             + (f" — <i>{hit['buys']} buys, now {nth} in total</i>"
                if (hit.get("buys") or 1) > 1 else f" — <i>buy {nth}</i>"))
    # The CA is what gets copied, so it is the full address; the buyer is a
    # short link here and its full address closes the folded details (.185).
    L += [f"👤 <b>Buyer</b> {_addr_link(chain, hit.get('owner') or '')}",
          f"🪙 <b>CA</b> <code>{esc(hit.get('mint') or '')}</code>"]
    conv_banner = _conviction_banner(intel)
    if conv_banner:
        L.append(quoted(conv_banner))
    glance = []
    if line := _token_line(hit):
        glance.append(line)
    if len(hit.get("clips") or []) > 1:
        glance.append(_clips(hit["clips"]))
    glance.append(_score_glance(intel))
    L.append(quoted([g for g in glance if g]) if any(glance) else "")

    detail = (_position_change_block(intel) + _significance_block(intel)
              + _wallet_block(intel) + _secondary_score(intel)
              + _why_conviction(intel) + _legs_block(hit, intel)
              + _connections_block(intel) + _history_block(intel))
    # The old position block, only when the new one did not run -- otherwise
    # the same position is stated twice in two shapes.
    if not (conv.get("metrics") or {}):
        detail += _position_block(hit)
    L.append(_alert_details("Details", detail, hit.get("owner")))

    L.append(f'<a href="{_link(chain, "chart", hit.get("mint"))}">Chart</a>'
             f' · <a href="{_link(chain, "address", hit.get("owner") or "")}">Wallet</a>')
    return blocks(L)


def _token_line(hit: dict) -> str | None:
    """The token itself, in one line.

    A buy reads completely differently against forty thousand dollars of
    liquidity than against two million, and an alert that names a size without
    naming what it was spent into is asking the reader to go and look it up.
    """
    t = hit.get("token") or {}
    bits = []
    if t.get("liquidity"):
        bits.append(f"{money(t['liquidity'])} liquidity")
    if t.get("volume24h"):
        bits.append(f"{money(t['volume24h'])} traded today")
    if t.get("change24h") is not None:
        bits.append(f"{_delta(t['change24h'])} today")
    if t.get("pairCreatedAt"):
        age = (time.time() - t["pairCreatedAt"] / 1000)
        if age > 0:
            bits.append(("pool " + _left(age) + " old") if age < 86400
                        else f"pool {round(age / 86400)}d old")
    return " · ".join(bits) if bits else None


# ---------------------------------------------------------------------------
# The intelligence blocks.
#
# Everything here reads `hit["intel"]`, which is what ai/enrich.for_alert
# returned, and renders NOTHING when it is absent. That is the contract: an
# enrichment that failed, or a deploy with no store, leaves a card identical to
# the one this bot has always sent -- the blocks are additive and cannot take a
# sentence away.
#
# The ordering is the point of the redesign. The old card opened with badges
# and a market cap and made a reader work out for themselves whether $254 was a
# lot, which is the one question it had all the numbers to answer and never
# did. The signal score leads now, the ratios that produced it come next, and
# the wallet's own history follows -- most-decisive first.
#
# This file imports nothing from intel/, ai/ or data/. Everything it needs
# arrives in the payload, which is what keeps the whole intelligence layer
# deletable.
# ---------------------------------------------------------------------------

# The bar drawn between sections. One string, so the card cannot end up with
# three different rules in it.
RULE = "━━━━━━━━━━━━━━"

_QUOTE_TAG = _re.compile(r"</?blockquote(?: expandable)?>")


def _flat(lines: list) -> list[str]:
    """Card lines with their quotes and spacing taken out, for the folded
    details. Telegram cannot put a quote inside a quote, so every block the
    alert used to stack becomes plain rows under its own bold heading."""
    out = []
    for line in lines or []:
        if not line or line == RULE:
            continue
        for part in _QUOTE_TAG.sub("\n", line).split("\n"):
            if part.strip():
                out.append(part)
    return out


def _score_glance(intel: dict) -> str | None:
    """The two scores in one line for the top of an alert; their working is
    in the details."""
    bits = []
    buy = (intel or {}).get("buy") or {}
    if buy.get("score") is not None:
        bits.append(f"🎯 Buy <b>{buy['score']:.0f}</b>/100"
                    + (f" <i>{esc(buy.get('band') or '')}</i>" if buy.get("band") else ""))
    sig = (intel or {}).get("signal") or {}
    if sig.get("score") is not None:
        bits.append(f"◆ Signal <b>{sig['score']:.0f}</b>/100"
                    + (f" <i>{esc((sig.get('band') or '').lower())}</i>" if sig.get("band") else ""))
    return " · ".join(bits) or None


def _alert_details(title: str, blocks_: list, buyer: str | None) -> str:
    """Everything below the glance, folded behind Telegram's "show more"
    (.185). Reported with a screenshot of a whale top-up alert: "They look
    ugly and too big for an alert card" -- eleven stacked sections, a phone
    screen and a half. Nothing is dropped: the why, the score's working, the
    30-day record, the position and the other holdings are one tap away, and
    the buyer's full address is at the end, tap to copy."""
    rows, used, cut = [], 0, 0
    # One element for fit(), so it is budgeted here: whole rows, and the count
    # of any left out, rather than the card losing the whole fold at the cap.
    for r in _flat(blocks_):
        if cut or used + len(r) > ALERT_DETAIL_ROOM:
            cut += 1
            continue
        rows.append(r)
        used += len(r) + 1
    if cut:
        rows.append(f"<i>…and {cut} more on the wallet page</i>")
    if buyer:
        rows.append(f"Buyer <code>{esc(buyer)}</code>")
    return quoted([f"🔎 <b>{esc(title)}</b>", *rows], expandable=True) if rows else ""


ALERT_DETAIL_ROOM = 2600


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
    # downgraded by an absence of evidence.
    if not head or d.get("classification") in (None, "dormant", "unknown"):
        return tiers
    swapped = [head if t.upper() in _DORMANT_BADGES else t for t in tiers]
    return swapped or [head]


def _connections_block(intel: dict) -> list[str]:
    """Other wallets this one is connected to, exchanges excluded.

    §15. An empty section is never printed as an empty list: "no non-exchange
    relationship found" and "we did not look" are different sentences, and an
    empty box reads as neither.

    Nothing here says two wallets have the same owner. The levels stop at
    "strong" because nothing available can establish ownership, and a card
    that claimed it would be asserting something no provider knows.
    """
    c = (intel or {}).get("connections") or {}
    if not c.get("available"):
        return []
    related = c.get("related") or []
    if not related:
        return ["", f"🔗 <b>CONNECTIONS</b> · "
                    f"<i>{esc(c.get('reason') or 'none found')}.</i>"]
    rows = []
    for r in related[:3]:
        why = "; ".join(e["text"] for e in (r.get("evidence") or [])[:2])
        # Full address: a related wallet is one somebody goes and looks at,
        # and a truncated code block cannot be pasted anywhere.
        rows.append(f"<b>{esc(r.get('level') or '')}</b> "
                    f"{r['score']:.0f}/100")
        rows.append(f"<code>{esc(r['wallet'])}</code>")
        if why:
            rows.append(f"<i>  {esc(why)}</i>")
    found = c.get("found")
    if found is not None and found > len(related):
        rows.append(f"<i>…and {found - len(related)} more</i>")
    n = found if found is not None else len(related)
    return ["", f"🔗 <b>CONNECTIONS</b> <i>— {n} non-exchange "
                f"relationship{'' if n == 1 else 's'}</i>",
            quoted(rows)]


def _freshness_block(intel: dict) -> list[str]:
    """Where a NEW wallet's money came from. §16.

    "Recently created" is not a signal -- thousands of wallets are created
    every hour. Where the money came from is, and exchange funding is the
    ABSENCE of that signal rather than a mark against the wallet: most people
    fund from an exchange.
    """
    f = (intel or {}).get("freshness") or {}
    if not f.get("available"):
        return []
    conf = f.get("confidence")
    head = ("🌱 <b>NEW WALLET</b>" if conf is None else
            f"🌱 <b>NEW WALLET {conf:.0f}/100</b> · "
            f"<i>{esc(f.get('verdict') or '')}</i>")
    rows = [f"{r['sign']} {esc(r['text'])}" for r in (f.get("reasons") or [])[:4]]
    return ["", head, quoted(rows)] if rows else []


def _short_addr(a) -> str:
    a = str(a or "")
    return f"{a[:6]}…{a[-4:]}" if len(a) > 14 else a


def _conviction_banner(intel: dict) -> list[str]:
    """CONVICTION 86/100 · HIGH, or the honest alternative.

    Its own axis, like dormancy. A wallet can make a significant buy with low
    conviction (a trivial top-up from a large position) and an insignificant
    one with high conviction (most of a small wallet), and one number cannot
    carry both.
    """
    c = (intel or {}).get("conviction") or {}
    score = c.get("score")
    if score is None:
        if c.get("reason_missing"):
            return [f"🔥 <b>CONVICTION</b> — <i>{esc(c['reason_missing'])}</i>"]
        return []
    icon = "🔥" if score >= 70 else "◆" if score >= 50 else "◇"
    return [f"{icon} <b>CONVICTION {score:.0f}/100</b> · "
            f"<b>{esc((c.get('band') or '').upper())}</b>"]


def _position_change_block(intel: dict) -> list[str]:
    """What the add did: before, after, and by how much.

    The old card printed the add and the resulting position and left the
    reader to subtract. The change is the event.
    """
    c = (intel or {}).get("conviction") or {}
    m = c.get("metrics") or {}
    if not m:
        return []
    rows = []
    if m.get("add_usd") is not None:
        rows.append(f"Added         <b>{money(m['add_usd'])}</b>")
    if m.get("previous_position_usd") is not None:
        rows.append(f"Previous      {money(m['previous_position_usd'])}")
    if m.get("position_usd") is not None:
        rows.append(f"Now           <b>{money(m['position_usd'])}</b>")
    if m.get("position_change_pct") is not None:
        rows.append(f"Change        <b>{_delta(m['position_change_pct'])}</b>")
    if not rows:
        return []
    out = ["", "⚡ <b>THE ADD</b>", quoted(rows)]

    behaviour = []
    if m.get("buys") is not None:
        behaviour.append(f"{m['buys']} buys · {m.get('sells', 0)} sells")
    if m.get("invested_usd") is not None:
        behaviour.append(f"Invested {money(m['invested_usd'])}")
    if m.get("position_roi_pct") is not None:
        behaviour.append(f"Position ROI <b>{_delta(m['position_roi_pct'])}</b>")
    if m.get("realised_usd"):
        behaviour.append(f"Realised {signed(m['realised_usd'])}")
    if m.get("move_since_first_entry_pct") is not None:
        behaviour.append(f"Token {_delta(m['move_since_first_entry_pct'])} "
                         f"since its first entry")
    elif m.get("move_since_avg_entry_pct") is not None:
        behaviour.append(f"Token {_delta(m['move_since_avg_entry_pct'])} "
                         f"since its average entry")
    if m.get("held_for_sec"):
        behaviour.append(f"Holding for {_gap_words(m['held_for_sec'])}")
    if behaviour:
        out += ["", "🧠 <b>POSITION BEHAVIOUR</b>", quoted(behaviour)]

    # A walk that hit the paging ceiling has not seen the first buy, so every
    # count and entry price above is a floor. Never printed as a total.
    if m.get("partial_history"):
        out.append("<i>Its history with this token is longer than could be "
                   "read, so the counts above are at least this many.</i>")
    return out


def _why_conviction(intel: dict) -> list[str]:
    """The reasoning, in the reader's terms rather than as weights."""
    c = (intel or {}).get("conviction") or {}
    reasons = [r for r in (c.get("reasons") or []) if r.get("sign") in "+−?"]
    if not reasons:
        return []
    return ["", "🧠 <b>WHY THIS ADD MATTERS</b>",
            quoted([f"{r['sign']} {esc(r['text'])}" for r in reasons[:5]])]


def _legs_block(hit: dict, intel: dict) -> list[str]:
    """Every buy in the position, so the shape of the accumulation is visible.

    A total says a wallet is averaging in; the legs say how. Five even clips a
    minute apart is a program; one large entry and four small adds is somebody
    working an order, and the sum cannot tell those apart.
    """
    legs = ((hit.get("position") or {}).get("legs")) or []
    if len(legs) < 2:
        return []
    rows = []
    for i, leg in enumerate(legs[-6:], 1):
        side = "Bought" if leg.get("side") == "buy" else "Sold"
        rows.append(f"{i}. {side} {money(leg.get('usd') or 0)}")
    return ["", "📚 <b>POSITION HISTORY</b>", quoted(rows)]


def _dormancy_banner(intel: dict) -> list[str]:
    """DORMANCY 93/100 · VERIFIED, or the honest alternative.

    §5 and §22: this is its OWN confidence, separate from the signal score. A
    card can carry a strong signal and a weak dormancy, and collapsing them
    would hide exactly the disagreement a reader needs to see.
    """
    d = (intel or {}).get("dormancy") or {}
    conf, verdict = d.get("confidence"), d.get("verdict")
    if conf is None:
        if d.get("reason_missing"):
            return [f"❔ <b>DORMANCY UNVERIFIED</b> — <i>{esc(d['reason_missing'])}</i>"]
        return []
    icon = "😴" if conf >= 70 else "↩️" if conf >= 40 else "🐢"
    return [f"{icon} <b>DORMANCY {conf:.0f}/100</b> · "
            f"<b>{esc((verdict or '').upper())}</b>"]


def _activity_block(intel: dict) -> list[str]:
    """How this wallet normally spends its time, next to what it did now.

    The numbers that make a dormancy claim checkable rather than assertable:
    the current gap against the wallet's own median and maximum. Without them
    "silent for 14 days" is a fact with no meaning attached -- it is enormous
    for one wallet and a Tuesday for another.
    """
    d = (intel or {}).get("dormancy") or {}
    s = d.get("stats") or {}
    if not s.get("episodes"):
        return []
    rows = []
    if d.get("gap_sec"):
        rows.append(f"Current gap      <b>{_gap_words(d['gap_sec'])}</b>")
    if s.get("median_gap_sec"):
        rows.append(f"Its typical gap  <b>{_gap_words(s['median_gap_sec'])}</b>"
                    + (f" · {d['ratio']:.1f}x" if d.get("ratio") else ""))
    if s.get("max_gap_sec"):
        rows.append(f"Longest ever     <b>{_gap_words(s['max_gap_sec'])}</b>")
    if s.get("active_days_90d"):
        rows.append(f"Active days 90d  <b>{s['active_days_90d']}</b>"
                    f" over {s.get('episodes_90d', 0)} sessions")
    if not rows:
        return []
    out = ["", "🕒 <b>ACTIVITY</b>", quoted(rows)]

    # The verdict in a sentence, because four numbers do not interpret
    # themselves for somebody glancing at a phone.
    reasons = [r for r in (d.get("reasons") or []) if r.get("sign") in "+−?"]
    if reasons:
        out.append(quoted([f"{r['sign']} {esc(r['text'])}" for r in reasons[:3]]))
    return out


def _signal_banner(intel: dict) -> list[str]:
    """SIGNAL 82/100 · STRONG. The line the whole card is arranged around."""
    sig = (intel or {}).get("signal") or {}
    score = sig.get("score")
    if score is None:
        return []
    band = (sig.get("band") or "").upper()
    icon = ("🔥" if score >= 80 else "⭐" if score >= 70
            else "◆" if score >= 55 else "◇")
    conf = sig.get("confidence") or "low"
    line = (f"{icon} <b>SIGNAL {score:.0f}/100</b> · <b>{esc(band)}</b>"
            f" · <i>{esc(conf)} confidence</i>")
    # A weak score is never allowed to read as a verdict on the wallet. It is a
    # statement about how much this BUY moves relative to the token, and a $200
    # buy from an excellent wallet lands here.
    #
    # And with no wallet profile at all, the score says only that. Reported:
    # "weak score" followed by "No profile computed" read as a low opinion of
    # the wallet, when nothing about the wallet had been measured.
    profiled = bool(((intel or {}).get("quality") or {}).get("available"))
    # Unprofiled: the label above the banner already says it scores the buy
    # against the token only, so the banner does not repeat it.
    if profiled and score < 55:
        line += ("\n<i>Low significance buy — the alert still fired on its "
                 "own merits</i>")
    axes = sig.get("axes_missing") or []
    if axes:
        line += (f"\n<i>Scored without {esc(', '.join(axes))} — "
                 "not enough was readable</i>")
    return [line]


def _secondary_score(intel: dict) -> list[str]:
    """The signal score, labelled as what it is: a summary, after the facts.

    Named for what it measures. With no wallet profile it is a score of the
    BUY against the token, and "Summary score" above a wallet section saying
    "no profile computed" read as a rating of a wallet nobody measured."""
    banner = _signal_banner(intel)
    if not banner:
        return []
    profiled = bool(((intel or {}).get("quality") or {}).get("available"))
    label = ("Summary score" if profiled
             else "Buy score — token-relative, not a wallet rating")
    return ["", f"<i>{label}</i>", quoted(banner)]


def _why_this_one(hit: dict) -> list[str]:
    """WHY THIS ONE: the evidence each label was given, as a list."""
    # The size reason says exactly what the "Wallet worth" line already said,
    # and the badge said before that. What belongs here is the detail a badge
    # cannot carry: how long it slept, how old it is, who it is.
    reasons = hit.get("reasons") or []
    why = [r for r in reasons if not r.startswith("wallet holds $")]
    # ...unless that leaves nothing. Dropping the size reason is right when
    # something else explains the alert; when it is the ONLY reason, dropping it
    # removes the whole section and the card stops saying why it fired.
    why = why or reasons
    if not why:
        return []
    return ["", "<b>WHY THIS ONE</b>", quoted([f"• {esc(r)}" for r in why])]


def _significance_block(intel: dict) -> list[str]:
    """How big this buy is against the token, the market and the wallet."""
    buy = (intel or {}).get("buy") or {}
    if buy.get("score") is None:
        if buy.get("reason_missing"):
            return ["", "🎯 <b>BUY SIGNIFICANCE</b>",
                    quoted([f"<i>{esc(buy['reason_missing'])}</i>"])]
        return []
    rows = []
    r = buy.get("ratios") or {}
    if r.get("mcap") is not None:
        rows.append(f"of market cap   <b>{esc(_ratio_pct(r['mcap']))}</b>")
    if r.get("liquidity") is not None:
        rows.append(f"of liquidity    <b>{esc(_ratio_pct(r['liquidity']))}</b>")
    if r.get("volume") is not None:
        rows.append(f"of 24h volume   <b>{esc(_ratio_pct(r['volume']))}</b>")
    if r.get("wallet") is not None:
        # The basis travels with the number. A floor understates the wallet and
        # so overstates this ratio, and a reader has to be able to tell.
        floor = "" if buy.get("worth_exact") else " <i>(worth is a floor)</i>"
        rows.append(f"of this wallet  <b>{esc(_ratio_pct(r['wallet']))}</b>{floor}")
    if buy.get("first_entry") is True:
        rows.append("<i>a first position in this token</i>")
    elif buy.get("first_entry") is False:
        rows.append("<i>adding to a position already held</i>")

    missing = buy.get("inputs_missing") or []
    if missing:
        rows.append(f"<i>not read: {esc(', '.join(missing))}</i>")
    if not rows:
        return []
    head = (f"🎯 <b>BUY SIGNIFICANCE {buy['score']:.0f}/100</b>"
            f" · <i>{esc(buy.get('band') or '')}</i>")
    return ["", head, quoted(rows)]


def _ratio_pct(r: float) -> str:
    """A ratio as a percentage nobody has to count zeros in."""
    p = r * 100
    if p >= 10:
        return f"{p:.0f}%"
    if p >= 1:
        return f"{p:.1f}%"
    if p >= 0.01:
        return f"{p:.2f}%"
    return f"{p:.4f}".rstrip("0").rstrip(".") + "%"


# The scores worth a line on a card. The engine computes ten; a card that
# printed all of them would bury the three that change how the buy reads.
CARD_SCORES = (("smart_money", "Smart money"), ("trader", "Trader"),
               ("bot", "Bot"), ("whale", "Whale"), ("kol_like", "KOL-like"),
               ("sniper", "Sniper"))


def _wallet_block(intel: dict) -> list[str]:
    """What is known about the buyer, and what plainly is not.

    A score of None is printed as "not enough history", never as 0 and never
    omitted. Omitting it is how a reader concludes the bot checked and found
    nothing, when it did not check.
    """
    q = (intel or {}).get("quality") or {}
    if not q.get("available"):
        # One line. It was a three-line section saying nothing was measured,
        # which cost a phone screen of scrolling to learn an absence.
        reason = q.get("reason") or "no profile computed for this wallet yet"
        return ["", f"🧠 <b>WALLET INTELLIGENCE</b> · <i>{esc(reason)} — "
                    f"not a finding about the wallet.</i>"]

    scores = q.get("scores") or {}
    named, unscored = [], []
    for key, label in CARD_SCORES:
        s = (scores.get(key) or {})
        if s.get("score") is None:
            unscored.append(label.lower())
        else:
            named.append(f"{label} <b>{s['score']:.0f}</b>")
    rows = []
    if named:
        rows.append(" · ".join(named))
    if unscored:
        rows.append(f"<i>not enough history to score: "
                    f"{esc(', '.join(unscored))}</i>")

    t = q.get("trading") or {}
    pnl = q.get("pnl") or {}
    stats = []
    if t.get("win_rate") is not None:
        # The denominator, always. A win rate over four positions and one over
        # four hundred are the same number and different facts.
        stats.append(f"Win rate <b>{t['win_rate']:.0f}%</b> over "
                     f"{t.get('graded_positions')} closed positions")
    elif t.get("win_rate_withheld"):
        # The threshold travels in the payload rather than being imported.
        # audit/ imports nothing from intel/ -- that direction is what makes
        # "the bot still works without all of this" structural rather than a
        # promise, and one integer is not worth spending it.
        need = t.get("min_graded")
        stats.append(f"<i>Win rate withheld — only {t.get('graded_positions')} "
                     f"closed priced position"
                     f"{'' if t.get('graded_positions') == 1 else 's'}"
                     + (f", {need} needed" if need else "") + "</i>")
    if t.get("trade_count"):
        stats.append(f"{t['trade_count']} trades recorded")
    if pnl.get("realised_usd") is not None:
        cover = ""
        if pnl.get("priced_positions") is not None and pnl.get("positions"):
            cover = (f" <i>(over {pnl['priced_positions']} of "
                     f"{pnl['positions']} positions)</i>")
        stats.append(f"Realised {signed(pnl['realised_usd'])}{cover}")
    if t.get("median_hold_seconds"):
        stats.append(f"Holds {_hold(t['median_hold_seconds'])} on average")
    if t.get("early_entry_rate") is not None and t.get("early_entry_samples"):
        stats.append(f"Early in {t['early_entry_rate']:.0f}% of "
                     f"{t['early_entry_samples']} tokens")
    rows += stats

    dq = (q.get("data_quality") or {}).get("level")
    if dq in ("thin", "none"):
        rows.append("<i>Thin history — read the above lightly</i>")
    if not rows:
        return []
    return ["", "🧠 <b>WALLET INTELLIGENCE</b>", quoted(rows)]


def _why_scored(intel: dict) -> list[str]:
    """The arithmetic, in words. §13: the reader must see WHY the score exists."""
    sig = (intel or {}).get("signal") or {}
    reasons = sig.get("reasons") or []
    if not reasons or sig.get("score") is None:
        return []
    out = []
    # The buy-size ratios are already printed, with their basis, in BUY
    # SIGNIFICANCE a few lines up. Repeating all four here made the same four
    # percentages the longest part of the card.
    shown = ((intel or {}).get("buy") or {}).get("score") is not None
    ratio = ("of market cap", "of liquidity", "of 24h volume",
             "of what the wallet holds")
    if shown:
        reasons = [r for r in reasons
                   if not any(k in (r.get("text") or "") for k in ratio)]
    if not reasons:
        return []
    for r in reasons[:6]:
        sign = r.get("sign") or "·"
        text = esc(r.get("text") or "")
        basis = r.get("basis")
        out.append(f"{sign} {text}" + (f" <i>({esc(basis)})</i>" if basis else ""))
    return ["", "<b>WHY THIS SCORE</b>", quoted(out)]


def followup(step: dict) -> str:
    """One checkpoint, saying what CHANGED rather than repeating a price.

    "Token +23%" is a fact about a chart that anybody can read off a chart.
    "The wallet sold 72% of its position while the token was +84%" is a fact
    about the buyer the alert was about, and it is the only reason to send a
    second message at all.

    Reads what data/followup.observe recorded and invents nothing: a state of
    "unknown" is printed as unknown, with the reason, rather than as holding.
    """
    sym = _ticker(step.get("symbol") or "")
    hz = esc(step.get("horizon") or "")
    state = step.get("state") or "unknown"

    icon, headline = {
        "added": ("🟢", "added to the position"),
        "reduced": ("🟠", "sold part of the position"),
        "exited": ("🔴", "exited"),
        "holding": ("⚪", "still holding"),
        "unknown": ("⚫", "no further activity seen"),
    }.get(state, ("⚪", state))

    L = [f"{icon} <b>{hz} UPDATE</b> · <b>{esc(sym)}</b> — {headline}"]

    body = []
    if step.get("added_usd"):
        body.append(f"Added <b>{money(step['added_usd'])}</b>"
                    + (f" over {step['buys_since']} buys"
                       if (step.get("buys_since") or 0) > 1 else ""))
    if step.get("sold_usd"):
        # The SHARE sold, by quantity. Proceeds over cost is a return, not a
        # share, and printing it as one produced "sold 240% of what it put in"
        # about a wallet that sold most of a position after the token tripled.
        pctq = (step.get("detail") or {}).get("sold_share_pct")             if isinstance(step.get("detail"), dict) else step.get("sold_share_pct")
        share = f" — <b>{pctq:.0f}%</b> of what it held" if pctq is not None else ""
        body.append(f"Sold <b>{money(step['sold_usd'])}</b>{share}")
    realised = (step.get("detail") or {}).get("realised_usd") \
        if isinstance(step.get("detail"), dict) else step.get("realised_usd")
    if realised:
        body.append(f"Realised <b>{signed(realised)}</b>")

    # The market, second and clearly separate. §23: a call that went +200%
    # while the buyer sold at +12% is not a good call for whoever followed it,
    # and one number cannot say that.
    if step.get("market_pct") is not None:
        body.append(f"Token <b>{_delta(step['market_pct'])}</b> since the alert")
    else:
        body.append("<i>Token move not measurable at this checkpoint</i>")

    if state == "unknown" and step.get("basis"):
        body.append(f"<i>{esc(step['basis'])}</i>")

    L.append(quoted(body))

    if step.get("signal_score") is not None:
        # Tied back to the call it is grading, which is the whole point of
        # keeping the alert-time snapshot.
        L += ["", f"<i>Original signal: {step['signal_score']:.0f}/100</i>"]
    return fit(L)


def outcome_card(alert_id: int, out: dict, symbol: str | None = None) -> str:
    """The final word on one alert: market outcome and wallet outcome, apart."""
    m, w = out.get("market") or {}, out.get("wallet") or {}
    L = [f"📊 <b>OUTCOME</b> · <b>{esc(_ticker(symbol or ''))}</b>", ""]

    rows = []
    for hz in ("5m", "15m", "30m", "1h", "6h", "24h"):
        v = (m.get("by_horizon") or {}).get(hz)
        # A horizon nobody could read prints as unavailable, never as flat.
        rows.append(f"{hz:>4}  " + (_delta(v) if v is not None else "<i>n/a</i>"))
    L += ["<b>MARKET</b>", quoted(rows)]

    extremes = []
    if m.get("peak_sampled_roi") is not None:
        extremes.append(f"Peak sampled <b>{_delta(m['peak_sampled_roi'])}</b>")
    if m.get("max_drawdown") is not None:
        extremes.append(f"Max drawdown <b>{_delta(m['max_drawdown'])}</b>")
    if extremes:
        L.append(quoted(extremes + [f"<i>{esc(m.get('basis') or '')}</i>"]))

    wl = []
    if w.get("final_state"):
        wl.append(f"Final state <b>{esc(w['final_state'])}</b>")
    if w.get("added_usd"):
        wl.append(f"Added {money(w['added_usd'])}")
    if w.get("sold_usd"):
        wl.append(f"Sold {money(w['sold_usd'])}")
    if w.get("realised_usd"):
        wl.append(f"Realised {signed(w['realised_usd'])}")
    if w.get("basis") and w.get("final_state") == "unknown":
        wl.append(f"<i>{esc(w['basis'])}</i>")
    if wl:
        L += ["", "<b>WALLET</b>", quoted(wl)]
    return fit(L)


def _history_block(intel: dict) -> list[str]:
    """This wallet's last few signals, and what came of them.

    §13. Alert-time and outcome are printed as separate columns because they
    are separate claims: the score is what was known when the call was made,
    the ROI is what happened afterwards, and a history that blends them is one
    nobody can learn from.

    An alert with no measured outcome yet prints "pending", never 0% -- an
    unmeasured call is not a flat call.
    """
    rows = (intel or {}).get("history") or []
    if not rows:
        return []
    lines = []
    for r in rows:
        when = _ago(r.get("triggered_at")) if r.get("triggered_at") else "?"
        sym = esc((r.get("symbol") or (r.get("token") or "")[:8]) or "?")
        kind = esc((r.get("alert_type") or "").replace("_", "+"))
        score = (f"{r['signal_score']:.0f}" if r.get("signal_score") is not None
                 else "—")
        peak = r.get("peak_roi_pct")
        got = _delta(peak) if peak is not None else "<i>pending</i>"
        lines.append(f"{when} · <b>{sym}</b> · {kind} · signal {score} → {got}")
    return ["", f"<b>ITS LAST {len(lines)} SIGNAL"
                f"{'' if len(lines) == 1 else 'S'}</b> "
                "<i>— score when called, result after</i>",
            quoted(lines)]


def _worth_tail(read: dict) -> str:
    """The non-exact half of a worth statement, for cards that print their own
    label in front of it ("Net worth ...")."""
    if read["kind"] == "empty":
        return "<b>nothing</b> — <i>it holds no priced position right now</i>"
    if read["kind"] == "unpriced":
        n = read.get("unpriced") or 0
        return (f"<i>unknown — it holds {n} token{'' if n == 1 else 's'} and "
                "the explorer has a price for none of them</i>")
    if read["kind"] == "floor":
        held = " and ".join(read.get("parts") or []) or "what it holds"
        return (f"<b>at least {money(read['usd'])}</b> <i>— {held} alone; "
                "the price index would not value the rest</i>")
    return ("<i>could not be priced</i>"
            + (" <i>— the price index did not answer, not a reading of "
               "zero</i>" if read.get("error") else ""))


def worth_line(read: dict) -> str:
    """The one line about what the wallet is worth. Always exactly one.

    An absent line is indistinguishable from a card that rendered wrong, and
    this is the field a reader checks first.
    """
    kind = read["kind"]
    if kind == "exact":
        return (f"Wallet worth <b>{money(read['usd'])}</b> across "
                f"{read.get('positions') or 0} positions")
    if kind == "empty":
        return "Wallet is <b>empty</b> — <i>nothing priced in it right now</i>"
    if kind == "unpriced":
        # Not "empty". The explorer answered and the wallet holds things; what
        # is missing is a rate for any of them, which is a statement about the
        # index rather than about the wallet. Saying "empty" here told the
        # reader to stop looking at a wallet holding six tokens.
        n = read.get("unpriced") or 0
        return (f"Wallet holds <b>{n} token{'' if n == 1 else 's'}</b> "
                "<i>— none of them priced, so what it is worth is unknown "
                "rather than nothing</i>")
    if kind == "floor":
        # "At least", and then what that at-least is made of. A floor read as a
        # total is the mistake this wording exists to stop.
        held = " and ".join(read.get("parts") or []) or "what it holds"
        return (f"Wallet holds <b>at least {money(read['usd'])}</b> "
                f"<i>— {held} alone; the price index would not value the "
                "rest</i>")
    # Named, not shrugged at. A pricing call that was rate-limited is a
    # different fact from a wallet holding nothing priceable, and the reader
    # can act on the difference: one is worth re-checking.
    return ("Wallet worth <i>could not be priced</i>"
            + (" <i>— the price index did not answer, not a reading of "
               "zero</i>" if read.get("error") else ""))


def _position_block(hit: dict) -> list[str]:
    """Everything this wallet has done with this token, and where it stands.

    Only on a card that is not a first buy — on a first buy there is nothing to
    summarise, and the buy line already says so.

    The window is named. A hundred transactions is the most that can be read in
    one pass, so a wallet past that gets "its last 100 transactions" rather than
    "since its first buy", because the difference changes what the totals mean.
    """
    p = hit.get("position") or {}
    if not p or not (p.get("buys") or p.get("sells")):
        return []

    scope = (f"its last {p.get('txs') or 0} transactions" if p.get("partial")
             else "since its first buy")
    L = ["", f"<b>ITS POSITION</b> <i>— {scope}</i>"]
    rows = [f"{p['buys']} buys · {p['sells']} sells",
            f"Put in {money(p['boughtUsd'])} · took out {money(p['soldUsd'])}"]
    if p.get("openUsd") is not None:
        rows.append(f"Still holding {money(p['openUsd'])}"
                    f" against {money(p['openCostUsd'])} of cost")
    net = p.get("netUsd")
    if net is not None:
        parts = [f"Net <b>{signed(net)}</b>"]
        if p.get("realisedUsd") is not None and p.get("unrealisedUsd") is not None:
            parts.append(f"{signed(p['realisedUsd'])} realised, "
                         f"{signed(p['unrealisedUsd'])} on paper")
        rows.append(" — ".join(parts))
    L.append(quoted(rows))
    # SOL is priced at today's rate for every leg, which is close over the hours
    # a position like this lives but is not exact, and saying so costs one line.
    L.append("<i>Approximate: SOL valued at today's price throughout.</i>")
    return L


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


def dexradar(state: dict) -> str:
    """The radar, as a card. PURE: `state` is handed in already read.

    `audit/` imports nothing from `services/`, so this cannot go and ask
    the radar anything -- which is the rule that lets the watcher run with
    `services/` deleted, and is why every number here arrives as an
    argument.

    IT REPORTS THE FUNNEL, not a token list. A list of candidates is what
    the dashboard is for; the question this answers in a phone is "is the
    thing running, and is it finding anything", and those are two numbers
    and a reason, not a table.

    WHAT THE RADAR FOUND AND WHAT SOMEBODY TYPED IN ARE TWO CLAIMS. One
    "promoted" number counted both, so a radar holding one discovery and
    seventeen hand-typed contracts reported eighteen, and four of the
    five "Latest" rows said "chosen by hand" -- the card answering its
    own question with the owner's work.

    "ON" IS A CONDITION BEING SET, which is what the sweep tests. Asked
    of the saved presets instead, this printed "No filter is switched
    on" above the list of conditions that could not match.
    """
    on = [c for c in (state.get("chains") or []) if c.get("enabled")]
    off = [c for c in (state.get("chains") or []) if not c.get("enabled")]
    conditions = int(state.get("conditions") or 0)
    filter_on = bool(state.get("filter_on"))
    saved = int(state.get("saved") or 0)
    L = ["\U0001f4e1 <b>DEX Radar</b>"]
    if not filter_on:
        L += ["", "<i>No condition is set, so nothing is being "
                  "looked for.</i>"]
    elif not on:
        # A chain being off is filtered at the universe, not inside
        # `passes`, so with none on the sweep reads an empty table
        # however many conditions are set. "7 conditions" alone would be
        # true and would hide the switch that is actually stopping it.
        L += ["", f"{conditions} condition{'' if conditions == 1 else 's'} "
                  f"set, but <b>no chain is switched on</b> — nothing is "
                  f"being read."]
    else:
        L += ["", f"{conditions} condition{'' if conditions == 1 else 's'} · "
                  f"{len(on)} chain{'' if len(on) == 1 else 's'}"
                  + (f" · {saved} saved" if saved else "")]
        if off:
            L.append("<i>off: " + esc(", ".join(c["chain"] for c in off))
                     + "</i>")
    L.append(RULE)

    seen = int(state.get("seen") or 0)
    waiting = int(state.get("waiting") or 0)
    found = int(state.get("found") or 0)
    by_hand = int(state.get("by_hand") or 0)
    relinked = int(state.get("relinked") or 0)
    L.append(f"\U0001f50e <b>Considering</b> — {seen:,}")
    if waiting:
        # NOT COUNTED ABOVE. A hand-added contract skips the filter by
        # design, so calling it something the radar is considering
        # credited the radar with a judgement it never made.
        L.append(f"<i>and {waiting:,} added by hand, waiting out the "
                 f"settle window</i>")
    L.append(f"\U0001f440 <b>Promoted to a watch</b> — "
             f"{found + by_hand + relinked:,}")
    parts = [f"{found:,} the radar found"] if found else []
    if by_hand:
        parts.append(f"{by_hand:,} added by hand")
    if relinked:
        # ALREADY WATCHED BEFORE THE RADAR SAW THEM. `link_watchlist`
        # mirrors the live watchlist into the funnel; nothing promoted
        # these, and counting them as finds or as hand-adds claimed a
        # decision that was made somewhere else entirely.
        parts.append(f"{relinked:,} already on the watchlist")
    if len(parts) > 1:
        L.append("<i>" + " · ".join(parts) + "</i>")
    # A FLOOR, NOT A TOTAL, and said as one: this counts what the last
    # sweep looked at, not every token on the chain.
    looked = state.get("last_seen")
    if looked:
        L.append(f"<i>the last sweep read {int(looked):,} "
                 f"launch{'' if int(looked) == 1 else 'es'}</i>")
        top = state.get("top_reject") or {}
        if not seen and top.get("n"):
            # WHAT A ZERO MEANS. "Considering — 0" over a sweep that read
            # two hundred launches reads as a dead radar, and it is
            # usually one bound doing all the rejecting. Said as a count
            # of what was read, never as a count of the chain.
            L.append(f"<i>of the {int(top.get('of') or 0):,} newest, "
                     f"{int(top['n']):,} fail on: "
                     f"{esc(str(top.get('why') or ''))}</i>")
    elif state.get("last_run_ts"):
        # A SWEEP THAT READ NOTHING RAN. Asked of the COUNT, a pass over
        # an empty window answered "never run" and pointed the owner at
        # a dead worker when the window was simply empty -- every chain
        # off, or nothing launched inside it.
        L.append("<i>the last sweep read no launches — nothing is "
                 "landing in the window it looks at</i>")
    elif filter_on:
        L.append("<i>no sweep has recorded a pass yet</i>")

    recent = state.get("recent") or []
    hand = state.get("recent_hand") or []
    if recent:
        L += ["", "<b>Latest finds</b>"]
        L += [_radar_row(r) for r in recent[:5]]
    elif filter_on:
        # NOT "no results". An empty funnel and a broken one look the same
        # from here, and the difference is the whole point of saying which.
        L += ["", "<i>The radar has not found one yet. A candidate is "
                  "promoted when a tracked wallet buys it or its market "
                  "moves.</i>"]
    if hand:
        L += ["", "<b>Added by hand</b>"]
        L += [_radar_row(r, plain="chosen by hand") for r in hand[:3]]

    unfireable = state.get("unfireable") or []
    if unfireable:
        # "SET ASIDE", NOT "CANNOT MATCH", because that stopped being
        # true. The sweep now drops a bound no launch in the window can
        # answer and runs without it -- the screen had always done so,
        # and the two disagreeing is what listed a token as qualifying
        # on the page while the sweep recorded nothing. A condition that
        # IS being skipped must not be described as one that is failing.
        L += ["", "⚠️ <b>Conditions set aside</b>",
              "<i>nothing in the window can answer these, so the sweep "
              "ran without them</i>"]
        for u in unfireable[:3]:
            L.append(f"• {esc(u.get('preset'))} — "
                     f"<i>{esc(u.get('why'))}</i>")
        if len(unfireable) > 3:
            # NOT SILENTLY CUT. Three of nine set-aside conditions
            # printed as three under-reports what this block exists for.
            L.append(f"<i>…and {len(unfireable) - 3} more</i>")
    # APPLIED AND IMPOSSIBLE, which is the opposite of set aside: the
    # filter asks for something the source gate never lets in.
    for c in state.get("conflicts") or []:
        L += ["", "⛔ <b>Nothing can match</b>", f"<i>{esc(c)}</i>"]

    L += ["", "<i>Conditions and chains are edited on the dashboard — "
              "Radar → Controls. /watchlist shows what is being "
              "watched.</i>"]
    return fit(L)


def _radar_row(r: dict, plain: str | None = None) -> str:
    """One promoted candidate. The symbol if we have one, the address if not.

    `COALESCE(c.symbol, t.symbol)` upstream is why this usually has a
    name now: three of five rows were truncated contract addresses
    because `add_manual` writes no symbol -- nobody types one -- while
    the `tokens` table held it the whole time.

    `plain` is the reason this row's heading already states, dropped so
    "Added by hand" is not followed by four rows saying "chosen by hand".
    """
    sym = esc(r.get("symbol") or _short_addr(r.get("token")))
    why = (r.get("escalate_why") or "").strip()
    if plain and why.lower() == plain.lower():
        why = ""
    return f"• {sym} — <i>{esc(why[:48])}</i>" if why else f"• {sym}"


def dexradar_elsewhere() -> str:
    """Why this room has no radar. A refusal that reads as a sentence."""
    return fit([
        "\U0001f4e1 <b>DEX Radar</b>",
        "",
        "The radar runs in the home room. Nothing about it is configured "
        "per chat, so there is nothing here to show you.",
        "",
        "<i>/scan a contract works anywhere.</i>",
    ])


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


AUTONOMOUS_REASONS = {
    "NEW_POOL": "a new pool",
    "NEW_DEPLOYMENT": "a new deployment",
    "INTERESTING_DEPLOYER": "the deployer",
    "KNOWN_WHALE": "a whale",
    "KNOWN_FRESHIE": "a fresh wallet",
    "DORMANT_REENTRY": "a dormant wallet came back",
    "UNUSUAL_FUNDING": "how it was funded",
    "CLUSTER_FORMATION": "wallets moving together",
    "BEHAVIOR_CHANGE": "a change of behaviour",
    "LIQUIDITY_ANOMALY": "a liquidity move",
    "EARLY_BUYER_PATTERN": "who bought early",
    "SMART_MONEY_LIKE_ACTIVITY": "smart-money-like activity",
    "HISTORICAL_PATTERN_MATCH": "a pattern we have seen before",
    "OUTCOME_CHANGE": "a signal of ours moving",
}


def _auto_amount(usd) -> str:
    """The size of what happened, or an honest blank.

    A missing amount is NOT $0. A funding edge whose value nobody could price
    still happened, and printing a zero would turn an unpriced event into a
    worthless one -- which is the badge-claims-money rule with the money
    missing.
    """
    try:
        return money(float(usd))
    except (TypeError, ValueError):
        return ""


def _auto_worth(who: dict) -> str | None:
    """The wallet's worth, said the way the store stored it.

    A FLOOR IS NOT A TOTAL. `worth_kind` says which was stored, and a floor
    is printed with "at least" rather than as a figure the reader will take
    for the whole balance.
    """
    v = who.get("worth_usd")
    if v is None:
        return None
    lead = "at least " if (who.get("worth_kind") or "").lower() in (
        "floor", "partial", "at_least") else ""
    basis = who.get("size_basis")
    return f"worth {lead}{money(v)}" + (f" {esc(basis)}" if basis else "")


def autonomous(payload: dict) -> str:
    """One autonomous finding, event first.

    The order is the whole point and it is the order the brief asked for:
    WHO, the TOKEN, what they DID, how MUCH, at what CAP, and WHY -- before a
    single line of intelligence. The engine's reasoning is worth reading
    second; a card that opens with five sections of wallet profile makes a
    reader hunt for the thing that actually happened, and the thing that
    actually happened is the message.

    Nothing here decides anything. The payload carries the facts and their
    states, `audit/` imports nothing from the autonomous package, and every
    figure that could be missing is printed as missing rather than as zero.
    """
    p = payload or {}
    head = p.get("headline") or {}
    who = head.get("who_is") or {}
    L = []

    reason = str(head.get("reason") or p.get("reason") or "")
    words = AUTONOMOUS_REASONS.get(reason) or reason.replace("_", " ").lower()
    L.append(f"🤖 <b>AUTONOMOUS</b> — {esc(words)}")

    # WHO did WHAT, to WHICH token, for HOW MUCH -- on one line, with the
    # category attached to the wallet it describes. On its own line above,
    # "WHALE" floated free and read as a claim about whoever the card was
    # about next; beside the address it can only mean that address.
    actor = head.get("who")
    action = esc(head.get("action") or "was seen")
    amount = _auto_amount(head.get("amount_usd"))
    symbol = str(head.get("symbol") or "").strip()
    token = head.get("token")
    named = esc(symbol or _short_addr(token)) if token else ""
    tag = _category_tag(who)

    if actor:
        piece = f"<b>{esc(_short_addr(actor))}</b> {action}"
        if amount:
            # "bought $60K of ALRT" -- the "of" belongs to the amount, and
            # without one it produced "deployed of ALRT".
            piece += f" {esc(amount)}" + (f" of <b>{named}</b>" if named else "")
        elif named:
            piece += f" <b>{named}</b>"
    else:
        piece = f"<b>{named or '?'}</b> {action}"
        if amount:
            piece += f" {esc(amount)}"
    L.append(f"{tag} {piece}" if tag else piece)
    if token:
        L.append(f"<code>{esc(token)}</code>")

    # The caps, side by side, each on its own basis -- and each absence said
    # rather than dropped. A line reading "now $2.0M" with nothing beside it
    # looks like a cap that has not moved; "entry not recorded" is what
    # actually happened, and the two are not the same sentence. The pool feed
    # carries a fully diluted valuation and no market cap, so an entry MC is
    # genuinely unknown for most launches and must never be filled in from
    # the FDV sitting next to it.
    entry = head.get("entry_mcap_usd")
    now_mc = head.get("current_mcap_usd")
    if entry is not None or now_mc is not None:
        left = f"entry MC {money(entry)}" if entry is not None \
            else "entry MC not recorded"
        right = f"MC now {money(now_mc)}" if now_mc is not None else (
            "MC now " + str(head.get("current_mcap_state") or "UNKNOWN").lower())
        L.append(esc(f"{left} · {right}"))

    why = head.get("why") or p.get("why")
    if why:
        L.append(f"<i>{esc(why)}</i>")

    # THEN the intelligence.
    axes = p.get("axes") or {}
    parts = [f"{k} {int(v)}" for k, v in (
        ("interest", axes.get("interest")), ("risk", axes.get("risk")),
        ("evidence", axes.get("evidence")),
        ("confidence", axes.get("confidence")))
        if isinstance(v, (int, float))]
    if parts:
        L.append("")
        # Five axes, never one number: a candidate can be interesting AND
        # risky, and a single score cannot say both.
        L.append("📊 " + esc(" · ".join(parts)))

    worth = _auto_worth(who)
    quiet = who.get("quiet_days")
    wallet_bits = [b for b in (worth,
                               f"quiet {_gap_words(int(quiet) * 86400)}"
                               if quiet else None) if b]
    if wallet_bits:
        L.append("👤 " + esc(" · ".join(wallet_bits)))

    ev = p.get("evidence") or {}
    fund = (ev.get("funding") or {})
    if fund.get("funder"):
        L.append(f"💸 funded by {esc(_short_addr(fund.get('funder')))}")
    clus = (ev.get("cluster") or {})
    if clus.get("size"):
        L.append(f"🕸 in a cluster of {int(clus['size'])}")

    missing = p.get("missing") or []
    if missing:
        # What was NOT read, named. A verdict over four dimensions must not
        # be mistaken for one over six.
        L.append("◦ not read: " + esc(", ".join(str(m) for m in missing[:4])))

    if token:
        L.append(f'<a href="{_link(p.get("chain"), "chart", token)}">chart</a>')
    note = p.get("not_proof")
    if note:
        L.append(f"<i>{esc(note)}</i>")
    return fit(L)


def watch_alert(hit: dict) -> str:
    """One buyer, worth interrupting a group for.

    Ordered by what someone glancing at a phone needs: who, what kind, how much,
    at what valuation. The reasons underneath are why this wallet passed the
    filter when the hundred buys around it did not — an alert that does not say
    why it fired trains people to ignore it.
    """
    g = hit.get("gmgn") or {}
    addr = hit.get("owner") or hit.get("address")
    labels = list(hit.get("labels") or [])
    # A whale badge is a claim about money, so it stands exactly as long as the
    # card can show money. Not "as long as the index answered": a wallet whose
    # index lookup failed but which demonstrably holds $92k is a whale, and the
    # card can say so and show the $92k. What it may not do is wear the badge
    # over a line that says nothing is known -- that is two statements with one
    # of them false and no way for the reader to tell which.
    read = _worth.reading(hit, hit.get("position"), hit.get("symbol"))
    if "whale" in labels and not _worth.is_whale(hit, hit.get("position")):
        labels.remove("whale")
        if not labels:
            labels = ["buyer"]
    tiers = _badges(labels)

    # The headline follows the EVIDENCE, not the label.
    #
    # A dormant label whose historical check says the gap is ordinary FOR THIS
    # WALLET must not print DORMANT. That is the false positive this release
    # exists to end, and printing it anyway above numbers that contradict it is
    # worse than either alone. The alert still fires and the judge is untouched
    # -- only the name changes, to one the evidence supports.
    intel = hit.get("intel") or {}
    tiers = _reclassify(tiers, intel)

    # "added to" ONLY when the history says there was something to add to.
    #
    # This read `"bought" if priorTxs == 0 else "added to"`, so an unknown
    # history -- which is every EVM alert, because it is not read there -- was
    # headed "DORMANT added to $ASTEROID". judge_base sets priorTxs to None
    # under a comment saying that stops the card "announcing a first entry it
    # has no way to know is one", and the headline then went and announced a
    # top-up it equally could not know. The body has always got this right:
    # "First buy —" when verified, "Added" when verified, a plain "Bought" when
    # not. The headline was the half still making a claim.
    #
    # "bought" is the neutral of the two, not the stronger one. It is true of a
    # first buy and true of a top-up; "added to" is FALSE of a first buy. So
    # unknown reads as "bought" and the body carries the distinction when there
    # is one to carry.
    verb = "added to" if (hit.get("priorTxs") or 0) > 0 else "bought"
    # One icon per kind of buyer, so a scrolling reader can tell a whale from a
    # dormant wallet before reading a word. First matching tier wins.
    joined = " ".join(tiers).upper()
    icon = ("💤" if any(k in joined for k in ("DORMANT", "RE-ENTRY", "INFREQUENT"))
            else "🐋" if "WHALE" in joined
            else "🟢" if "FRESH" in joined else "🚨")
    chain = hit.get("chain")
    L = [f"{icon} <b>{esc(' · '.join(tiers))}</b> {verb} "
         f'<a href="{_link(chain, "chart", hit.get("mint"))}">'
         f"<b>{esc(_ticker(hit.get('symbol')))}</b></a>"]

    # The headline: how much, at what market cap. Both, because "$4k in" reads
    # very differently at a $200k cap than at $40m.
    # Said outright rather than left to be inferred. This card only ever fires
    # on a wallet's first buy of a watched token -- a top-up gets the one-line
    # notice instead -- and that distinction is the whole point of the alert,
    # so it goes in words.
    # "First buy" alone claims more than was checked: a watch sees only what has
    # happened since it started, and the wallet may have been trading this token
    # all morning.
    # Three different statements, and only one of them is a claim about history.
    #
    #   0 prior transactions   this really is the first buy — say so plainly
    #   N prior transactions   it has been trading this token; a top-up
    #   unknown                the lookup failed; claim only what was seen
    #
    # Counting the token account's own history is what settles it. The old test
    # compared position value, which reads an unpriced wallet as empty and empty
    # as new -- and announced a wallet with a hundred prior transactions as a
    # first buyer, over and over.
    prior = hit.get("priorTxs")
    if prior:
        # The exact figure when the position was walked back to its first
        # transaction; the capped one only when it was not. "100+" was an
        # artefact of the first page, not a fact about the wallet.
        pos = hit.get("position") or {}
        exact = (pos.get("txs") - 1) if (pos.get("txs") and not pos.get("partial")) else None
        count = f"{exact}" if exact is not None else f"{prior}+"
        bought = (f"<b>Added {_buy_size(hit)}</b>"
                  f" — <i>already {count} transactions on this token</i>")
    elif prior == 0:
        bought = f"<b>First buy — {_buy_size(hit)}</b>"
    else:
        # priorTxs is None: the history lookup did not answer. It is NOT zero,
        # and it is not "the first buy I saw" either -- both of those are claims
        # about a history nobody read. Say only what is certain: a buy happened.
        #
        # Said plainly because the wrong version of this line survived three
        # reports: a wallet with a hundred prior transactions kept being
        # announced as a first buyer, and every fix so far addressed why the
        # lookup failed rather than what to print when it does.
        bought = f"<b>Bought {_buy_size(hit)}</b>"
    # The EVENT, straight under the headline (the hard rule: who, token,
    # action, amount, entry MC before anything else). The size and the cap it
    # was paid at are one fact -- "$4k in" reads very differently at a $200k
    # cap than at $40m -- so they share a line, and the cap is named ENTRY MC:
    # it is what the market was worth when this wallet bought, not now.
    if hit.get("mcap"):
        bought += f" at <b>{money(hit['mcap'])}</b> entry MC"
    else:
        bought += " <i>· entry MC unavailable</i>"
    L.append(bought)
    # The CA is what a reader copies, so it stays whole and tap-to-copy; the
    # buyer is a short link to its page here, and its full address closes the
    # folded details (.185: "too big for an alert card").
    L.append(f"👤 <b>Buyer</b> {_addr_link(chain, addr or '')}")
    L.append(f"🪙 <b>CA</b> <code>{esc(hit.get('mint') or '')}</code>")
    banner = _dormancy_banner(intel)
    if banner:
        L.append(quoted(banner))

    # At a glance: the few lines that decide whether to open anything else.
    glance = []
    if hit.get("mcapAtWatch") and hit.get("mcap"):
        delta = (hit["mcap"] / hit["mcapAtWatch"] - 1) * 100
        if abs(delta) >= 5:
            glance.append(f"{_delta(delta)} since you started watching "
                          f"({money(hit['mcapAtWatch'])})")
    if line := _token_line(hit):
        glance.append(line)
    if hit.get("qty"):
        glance.append(f"Got {_amount(hit['qty'])} {esc(hit.get('symbol') or 'tokens')}"
                      + (f" — {hit['supplyPct']:.2f}% of supply" if hit.get("supplyPct") else ""))
    if hit.get("heldBefore"):
        glance.append(f"<i>Already held about {money(hit['heldBefore'])} of it before "
                      f"this — not a new position</i>")
    # Always a line here. An absent one is indistinguishable from a card that
    # rendered wrong, and this is the field a reader checks first. Three
    # states, not two: a wallet that holds nothing is not one that could not
    # be read, and one that sold out an hour ago is the most interesting.
    glance.append(worth_line(read))
    glance.append(_score_glance(intel))
    L.append(quoted([g for g in glance if g]))

    # Everything else, folded (see _alert_details): why RayTrack alerted --
    # the evidence that made this buy pass the filter -- then how the wallet
    # normally spends its time, how significant the buy is, who the buyer is,
    # the score's working, its 30-day record, its position here and what else
    # it holds. Each block renders nothing when its data did not arrive.
    detail = (_why_this_one(hit) + _activity_block(intel) + _significance_block(intel)
              + _wallet_block(intel) + _freshness_block(intel)
              + _connections_block(intel) + _history_block(intel)
              + _secondary_score(intel) + _why_scored(intel))

    # Whether this wallet has ever been right. Cached where possible, and simply
    # absent when it is not — a missing record is never dressed up as a finding.
    if not g:
        # "No record" and "I could not read the record" are different claims,
        # and printing the first when the second is true says something false
        # about a wallet nobody managed to look up. The wallet in the report
        # had six buys and two sells on GMGN; the lookup had timed out behind
        # a throttle.
        err = hit.get("gmgnError")
        why = hit.get("gmgnWhy")
        if err == "not on this chain":
            # Kept for records written before the EVM record builder existed:
            # an alert already on screen re-renders through here. New alerts on
            # Ethereum and Base carry a real reason now, below.
            said = ("<i>Not available on this chain — the trading record "
                    "covers Solana wallets only.</i>")
        elif why:
            # An answer, not a failure. The wallet was read and this is what
            # the reading said -- "no swaps in the last 30 days", "2 tokens
            # bought and none sold yet". Printing it through the "could not
            # read" branch would turn a finding into a broken lookup, which is
            # the same mistake in the opposite direction.
            said = f"<i>{esc(why[0].upper() + why[1:])}</i>"
        elif err:
            said = ("<i>Could not read its trading record — "
                    + ("no GMGN key configured" if err == "no key"
                       else "the lookup timed out" if err == "timed out"
                       else f"the lookup failed ({esc(err)})")
                    + ". This is not the same as having none.</i>")
        else:
            said = "<i>No trading record found for this wallet</i>"
        detail += ["<b>ITS LAST 30 DAYS</b> <i>— every token, not just this one</i>", said]
    if g:
        # Always, never conditionally. Skipping the line when there is no win
        # rate left a record block that opened on "Net -$172" with no hint that
        # a win rate had been looked for at all -- _winrate says why there is
        # not one, which is the useful half of the answer for a day-old wallet.
        rec = [_winrate(g)]
        if g.get("netUsd") is not None:
            rec.append(f"Net {signed(g['netUsd'])}")
        if g.get("avgHoldSec"):
            rec.append(f"Holds {_hold(g['avgHoldSec'])} on average")
        # Only tags that did not already become a badge. "Tagged top followed"
        # under a KOL badge is the same fact for the third time.
        spare = [t for t in _shown_tags(g)
                 if t.replace(" ", "_") not in ("top_followed", "top_copytraded", "kol")]
        if spare:
            rec.append(f"Tagged <b>{esc(', '.join(spare))}</b>")
        detail += ["<b>ITS LAST 30 DAYS</b> <i>— every token, not just this one</i>",
                   " · ".join(rec)]

    detail += _position_block(hit)
    # "Also" means other than this one. The token just bought is the subject of
    # the alert, and listing it here read as a second, separate position.
    this = (hit.get("symbol") or "").strip().lower()
    held = [p for p in (hit.get("positions") or [])
            if p["usd"] >= 1000 and p["symbol"].strip().lower() != this][:3]
    if held:
        detail += ["<b>ALSO HOLDS</b>",
                   " · ".join(f"{esc(p['symbol'].strip() or '?')} — {money(p['usd'])}"
                              for p in held)]
    L.append(_alert_details("Details", detail, addr))

    # Per chain, not per hope. All three of these were hardcoded to Solana, so
    # every Base alert offered a Solscan page for a transaction Solscan has
    # never heard of, a DexScreener path under /solana/, and a GMGN wallet page
    # for a chain it does not index -- three dead links on a card that was
    # otherwise correct, and judge_base had been setting "chain" all along.
    L.append(f'<a href="{_link(chain, "chart", hit.get("mint"))}">Chart</a>'
             f' · <a href="{_link(chain, "tx", hit.get("sig") or "")}">Transaction</a>'
             f' · <a href="{_link(chain, "address", addr)}">Wallet</a>')
    return blocks(L)


def _amount(n) -> str:
    v = float(n or 0)
    if v >= 1e9:
        return f"{v / 1e9:.1f}B"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}k"
    return f"{v:,.0f}"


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
    if int(raw) <= 0:
        return "🔔 <b>Tracking:</b> active · <i>expiring now</i>"
    return (f"🔔 <b>Tracking:</b> active · "
            f"<i>expires in {esc(_expiry_words(raw))}</i>")


def track_offer(state: dict | None = None) -> list[str]:
    """The footer an ALERT carries. An offer, never a subscription.

    SS17. The alert has already been sent by the time this renders and nothing
    here creates anything -- pressing the button is what does, and the button
    opens a form rather than switching something on.
    """
    st = state or {}
    # One line (.185, "too big for an alert card"): it was a rule, the state
    # and a sentence -- three lines to say on or off.
    if st.get("tracking"):
        return [tracking_line(st) + " · <i>follow-ups come here</i>"]
    return [tracking_line(st) + " · <i>a one-off — turn tracking on to follow it</i>"]


def track_keyboard(chain: str, token: str, state: dict | None = None) -> dict:
    """Buttons for an alert card or a token detail.

    callback_data must stay under Telegram's 64 bytes. "a:tk:on:solana:" is
    sixteen and a Solana mint is up to 44, which fits; the chain is spelled in
    full rather than abbreviated because a one-letter code is the kind of thing
    that means `base` in one file and `bnb` in another. Built through `cb()`
    so a prefix that grows later drops the button rather than making Telegram
    reject the whole card.

    Two buttons a row, and STOP on its own. Three controls across a phone puts
    "🛑 Stop" a thumb's width from "⏸ Pause", and those are not equivalent
    mistakes -- one is recoverable in a tap and the other ends the
    subscription. The same reason `Confirm` exists for unwatch-all.
    """
    st = state or {}

    def row(*specs):
        """A row of (text, *parts), dropping any button that will not fit."""
        out = []
        for text, *parts in specs:
            data = cb(*parts)
            if data:
                out.append({"text": text, "callback_data": data})
        return out

    if st.get("tracking"):
        rows = [row(("⚙️ Edit alerts", "a", "tk", "ed", chain, token),
                    ("⏸ Pause", "a", "tk", "pa", chain, token)),
                row(("🛑 Stop tracking", "a", "tk", "st", chain, token))]
        return {"inline_keyboard": [r for r in rows if r]}
    if (st.get("status") or "") in ("paused",):
        return {"inline_keyboard": [row(
            ("▶️ Resume", "a", "tk", "re", chain, token),
            ("⚙️ Edit alerts", "a", "tk", "ed", chain, token))]}
    # "on", NOT "ed". Reported: "It keeps on looping between images I sent.
    # It doesn't actually start the tracking for a token."
    #
    # This button opened the FORM, whose commit is a "Save tracking" row at
    # the bottom of about thirty buttons. So the sequence was: press Track,
    # read a panel that still says TRACKING: OFF, configure, never reach the
    # save, press Track again -- a loop between two screens, neither of
    # which ever started anything.
    #
    # A button that says "Track this token" now tracks the token. The form
    # is for CHANGING a subscription that already exists, which is the only
    # thing a form should ever be doing.
    return {"inline_keyboard": [
        row(("🔔 Track this token", "a", "tk", "on", chain, token)),
        row(("⚙️ Choose alerts first", "a", "tk", "ed", chain, token))]}


def tracking_panel(state: dict, token: str, symbol=None,
                   vocab: dict | None = None) -> str:
    """The configuration screen: what is on, what it costs, how to change it.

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
    # The ticker, from the argument or from the state the caller read -- and
    # the SHORTENED address rather than the words "this token" when neither
    # has one.
    #
    # Reported: a panel headed "Track this token" over a bare 44-character
    # mint. "this token" names nothing, and the reader is looking at a screen
    # with two tokens' worth of hex on it. The full address is still printed
    # underneath because that is what gets pasted elsewhere; the heading only
    # has to say WHICH one.
    sym = symbol or (state or {}).get("symbol")
    head = (f"Track ${esc(sym)}" if sym
            else f"Track {esc(_short_addr(token)) or 'this token'}")
    L = [f"🔔 <b>{head}</b>",
         f"<code>{esc(token)}</code>", "", RULE, tracking_line(state), RULE]

    if state.get("tracking"):
        ivals = state.get("intervals") or []
        evs = state.get("events") or []
        L += ["", f"<b>Checks every</b> {esc(' · '.join(ivals)) if ivals else '—'}"]
        if evs:
            # Display names, and the raw key only when the service did not
            # supply one -- `price_move, mcap_move, liquidity_drop,
            # volume_spike, wallet_buy` was 79 characters of internal
            # identifiers on a screen 36 wide.
            shown = [names.get(e, e.replace("_", " ")) for e in evs]
            # One per line past three: a comma list this long wraps into an
            # unreadable block on a phone, and the whole point of the panel
            # is to see at a glance what is switched on.
            if len(shown) > 3:
                L += ["<b>Tells you about</b>"]
                L += [f"• {esc(x)}" for x in shown]
            else:
                L += [f"<b>Tells you about</b> {esc(', '.join(shown))}"]
        else:
            L += ["<b>Tells you about</b> <i>nothing selected</i>"]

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
            L += [f"<b>Thresholds</b> {esc(' · '.join(bands))}"]

        # What it has actually done, which is also what it has actually cost.
        # Printed only once there is something to report: "0 checks, 0 calls"
        # on a subscription one minute old says nothing and looks like a fault.
        if state.get("checks"):
            L += ["", f"<i>{state['checks']} checks · "
                      f"{state.get('events_fired') or 0} told you · "
                      f"{state.get('no_change') or 0} quiet · "
                      f"{state.get('provider_calls') or 0} lookups</i>"]
        if not state.get("costs_provider_calls"):
            L += ["<i>Reads only what the bot already recorded — no lookups.</i>"]
        elif state.get("market_paced"):
            # Said rather than done quietly. The wallet half runs at the chosen
            # cadence; the price half is slower, and a form that accepted 5m
            # and then read a market every 30 without saying so would be doing
            # something other than what it showed.
            mins = int(state.get("market_min_interval") or 0) // 60
            L += [f"<i>Wallet events every {esc(ivals[0] if ivals else '—')}; "
                  f"price and liquidity at most every {mins}m.</i>"]
    else:
        L += ["", "<i>Nothing is being checked and nothing is being spent on "
                  "this token. Alerts still arrive when a wallet trips one — "
                  "tracking is what tells you the rest.</i>"]

    return fit(L)


# What each wallet-tracking event is called on a card. Written here rather than
# taken from the service so `audit/` keeps importing nothing from `services/` --
# the architectural rule this package exists under. A key with no entry prints
# the key, which is ugly and honest, rather than being dropped silently.
_WALLET_EVENT_LABELS = {
    "buy": "Bought",
    "sell": "Sold",
    "dca": "Added to a position",
    "new_token": "New token",
    "large_position": "Large position",
    "score_change": "Score moved",
    "alert": "Named on an alert",
}


def wallet_track_update(sub: dict, events: list) -> str:
    """What a WALLET tracking check found. Sent only when something happened.

    Same rule as `tracking_update` and for the same reason: there is no
    "nothing changed" version of this card. A quiet check is recorded and stays
    quiet, because a subscription that speaks every hour to say nothing is one
    somebody mutes, and a muted subscription reports nothing at all.

    The coverage line is not decoration. This tracker reads stored rows, so it
    sees the wallet on tokens RayTrack watches and nowhere else -- and a card
    that let somebody believe otherwise would make the bot look broken exactly
    when it was working as built.
    """
    addr = str(sub.get("wallet") or "")
    L = [f"👤 <b>{esc(_short_addr(addr))}</b> — wallet update"]
    if addr:
        L.append(f"<code>{esc(addr)}</code>")
    L.append(RULE)

    by_kind: dict = {}
    for e in events or []:
        by_kind.setdefault(e.get("kind") or "?", []).append(e)

    for kind, rows in by_kind.items():
        label = esc(_WALLET_EVENT_LABELS.get(kind, kind.replace("_", " ")))
        for r in rows[:4]:
            bits = [f"<b>{label}</b>"]
            sym = r.get("symbol")
            if sym:
                bits.append(f"<b>${esc(sym)}</b>")
            if r.get("usd"):
                bits.append(money(r["usd"]))
            if r.get("score") is not None and kind != "score_change":
                bits.append(f"<i>signal {float(r['score']):.0f}</i>")
            if r.get("detail") and kind in ("score_change", "new_token"):
                bits.append(f"<i>{esc(r['detail'])}</i>")
            L.append("• " + " ".join(bits))
            # Same rule as the token card: the whole contract, copyable. A
            # shortened address in a code tag is a paste that fails silently.
            if r.get("token"):
                L.append(f"  <code>{esc(r['token'])}</code>")
        if len(rows) > 4:
            L.append(f"<i>and {len(rows) - 4} more</i>")

    left = sub.get("expires_at")
    tail = []
    if left:
        tail.append(f"Tracking expires in "
                    f"{_expiry_words(int(left) - int(time.time()))}.")
    tail.append(sub.get("coverage") or "")
    L += ["", RULE, f"<i>{esc(' '.join(t for t in tail if t))}</i>"]
    return fit(L)


def tracking_update(sub: dict, events: list, market: dict | None = None) -> str:
    """What a tracking check found. Sent ONLY when something happened.

    There is no "nothing changed" version of this card and there must not be:
    a NO_CHANGE check is recorded and stays silent (SS22, SS23). If this
    renders at all, something in the list below is a real event.

    Events are grouped by kind so three wallets adding reads as one thing that
    happened rather than three separate interruptions.
    """
    # WHICH token. The old fallback was the literal word "token", so a
    # subscription saved without a symbol produced "token — tracking update"
    # and the card never said what it was about. The contract address is
    # always known -- it is the key the subscription is stored under -- so it
    # is the honest fallback and it goes on the card either way, because the
    # address is the thing somebody pastes somewhere else.
    ca = str(sub.get("token") or "")
    _chain = sub.get("chain")
    # The MARKET reading this check already took is the third place to look,
    # and it was not being looked at.
    #
    # Reported live: a card headed "EygStH…pump — tracking update" for a token
    # the reading in the same function knew was called PUMP. The subscription
    # stores a symbol only if one was known when it was saved, and `due()`
    # fills it from the `tokens` table -- which has no row for a mint this bot
    # has never audited. Both can be empty for a token somebody pasted, which
    # is most of them.
    #
    # `market` is already an argument. It cost nothing to ask, and the answer
    # was sitting in it.
    sym = sub.get("symbol") or (market or {}).get("symbol")
    name = (market or {}).get("name")
    title = f"${esc(sym)}" if sym else (esc(_short_addr(ca)) or "a token")
    L = [f"🔔 <b>{title}</b> — tracking update"]
    # The full name beside it when it adds something. "$PUMP" and "Pump" say
    # the same thing twice; "$PUMP · Pump Science" does not.
    if name and str(name).strip().lower() not in (str(sym or "").lower(),
                                                  str(ca).lower()):
        L.append(f"<i>{esc(str(name)[:48])}</i>")
    if ca:
        L.append(f"🪙 <b>CA</b> <code>{esc(ca)}</code>")
    L.append(RULE)

    market_kinds = ("price_move", "mcap_move", "liquidity_move", "volume_spike")
    moves = [e for e in events or [] if e.get("event") in market_kinds]
    entries = _tracking_entries([e for e in events or []
                                 if e.get("event") not in market_kinds])

    # The summary first: what happened, counted, before any one wallet.
    if entries:
        n = {"buy": 0, "add": 0, "sell": 0, "exit": 0, "cross": 0}
        flow = 0.0
        for e in entries:
            n[e["kind"]] += 1
            # A CROSSING IS NOT MONEY MOVING, so it is neither counted as a
            # buy nor added to the flow. Reported live: "12 new buys · net
            # +$606k" over twelve position crossings, where +$606k was the
            # total value of twelve bags rather than anything anybody spent.
            if e["kind"] == "cross":
                continue
            flow += (e.get("usd") or 0) * (1 if e["side"] == "buy" else -1)
        said = [f"{v} {k}{'s' if v != 1 else ''}" for k, v in
                (("new buy", n["buy"]), ("add", n["add"]), ("sell", n["sell"]),
                 ("exit", n["exit"]), ("position crossing", n["cross"])) if v]
        # `net` only where something actually moved. A card of nothing but
        # crossings would otherwise end "net +$0", which reads as a day of
        # balanced trading rather than as no trade seen at all.
        moved = n["buy"] + n["add"] + n["sell"] + n["exit"]
        L.append(" · ".join(said)
                 + (f" · net <b>{signed(flow)}</b>" if moved else ""))

    for r in moves:
        label = esc(r.get("label") or r.get("event"))
        if r.get("event") == "volume_spike":
            L.append(f"📊 <b>{label}</b> {r.get('ratio', 0):.1f}× "
                     f"<i>the volume when tracking started</i>")
            continue
        pct = r.get("pct") or 0
        L.append(f"{'📈' if pct > 0 else '📉'} <b>{label}</b> {pct:+.1f}% "
                 f"<i>since tracking started</i>")

    # Each wallet event on its own, self-contained: time, what kind, who,
    # what it did and for how much, at what cap, the position before and
    # after, and why it was flagged. It was "• Whale buy $2.5k" over a bare
    # address, which left the reader to work out what $2.5k was.
    for e in entries[:6]:
        icon = {"buy": "🟢", "add": "➕", "sell": "🟠", "exit": "🔴",
                "cross": "🔵"}[e["kind"]]
        L.append("")
        L.append(f"{icon} <b>{esc(' · '.join(e['labels']))}</b>"
                 + (f" <i>· {_clock_utc(e['ts'])}</i>" if e.get("ts") else ""))
        # HOLDS, not bought. The crossing row has no purchase behind it and
        # `position_usd` is what the bag is worth, so it gets its own verb
        # and its own number rather than borrowing the buy row's.
        if e["kind"] == "cross":
            verb, amount = "now holds", e.get("position_usd")
        else:
            verb = "bought" if e["side"] == "buy" else (
                "exited" if e["kind"] == "exit" else "sold")
            amount = e.get("usd")
        act = f"{esc(_short_addr(e.get('wallet')))} {verb}"
        if amount:
            act += f" <b>{money(amount)}</b>"
        if e["kind"] == "cross" and e.get("limit"):
            act += f" <i>(over {money(e['limit'])})</i>"
        if e["side"] == "sell" and e.get("share") is not None and e["kind"] != "exit":
            act += f" ({e['share']:.0f}% of the position)"
        if e.get("mcap"):
            act += (f" at <b>{'~' if e.get('mcap_derived') else ''}"
                    f"{money(e['mcap'])}</b> MC")
        L.append(act)
        if e.get("qty_after") is not None and e.get("qty_before") is not None:
            pos = f"position {_amount(e['qty_before'])} → {_amount(e['qty_after'])}"
            if e.get("value_after") is not None:
                pos += f" <i>(≈{money(e['value_after'])} at that price)</i>"
            L.append(pos)
        if e.get("why"):
            L.append(f"<i>why: {esc(e['why'])}</i>")
        # The FULL address in <code>, and somewhere to GO beside it.
        #
        # Reported: "I can't click on the wallets and see on etherscan...
        # when I click on the wallets I can copy". Exactly right -- the copy
        # worked and there was nowhere to go. Telegram cannot make one
        # element both tap-to-copy and tappable-as-a-link, so the address
        # stays in <code> for the copy and the link sits next to it.
        if e.get("wallet"):
            bits = [f"<code>{esc(e['wallet'])}</code>",
                    f'<a href="{_link(_chain, "address", e["wallet"])}">'
                    f'{esc(_explorer_host(_chain))}</a>']
            # The transaction, ONLY where one transaction is what happened.
            # `_tracking_entries` blanks the hash when a row merged two, and
            # a crossing never had one to begin with.
            if e.get("sig"):
                bits.append(
                    f'<a href="{_link(_chain, "tx", e["sig"])}">the tx</a>')
            L.append(" · ".join(bits))
    if len(entries) > 6:
        L.append(f"<i>and {len(entries) - 6} more on the token page</i>")

    # The market reading, when one was taken. Absent rather than zero when it
    # was not -- a failed lookup is not a finding, and this card must not print
    # a flat price it never read.
    m = market or {}
    if m.get("marketCap") or m.get("priceUsd"):
        parts = []
        if m.get("marketCap"):
            parts.append(f"{money(m['marketCap'])} mc")
        if m.get("liquidityUsd"):
            parts.append(f"{money(m['liquidityUsd'])} liq")
        if parts:
            L += ["", f"<i>{esc(' · '.join(parts))}</i>"]

    # The expiry, and nothing about how to change it -- the card carries the
    # buttons now. It used to end "Open the token to change or stop it",
    # which was an instruction to go and find the token because there was no
    # other way; reported as "need something to cut it manually". Leaving the
    # sentence beside a Stop button would be telling somebody to walk when
    # they are already holding the handle.
    #
    # The same three states `tracking_line` distinguishes, for the same
    # reason: "expires in expired" was this function's helper too.
    left = sub.get("expires_at")
    if left:
        secs = int(left) - int(time.time())
        L += ["", RULE,
              f"<i>Tracking expires in {esc(_expiry_words(secs))}.</i>"
              if secs > 0 else "<i>Tracking is expiring now.</i>"]
    return fit(L)


def _clock_utc(ts) -> str:
    t = time.gmtime(int(ts))
    return f"{t.tm_hour:02d}:{t.tm_min:02d} UTC"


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
                  "limit"):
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
        m["usd"] = max(m.get("usd") or 0, e.get("usd") or 0) or None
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


# ------------------------------------------------------ deployment intel --
#
# A SEPARATE card family. §24 and §51 both say the Dormant/Freshie/Whale
# cards must not change, so nothing here touches `watch_alert` -- these are
# new functions with their own callback prefixes, and the only shared code is
# `fit`, `esc`, `money` and `_link`, all of which are formatting rather than
# vocabulary.
#
# §24 also asks for concise rather than a dossier: the deep investigation is
# the dashboard's job, and a card that scrolls is a card nobody reads on a
# phone during a launch.

# The trigger's own headline, keyed by the name the settings module owns, so
# a new trigger needs a row here and nothing else.
_DEPLOY_HEADS = {
    "dormant_deploy": ("\U0001f6cc", "RICH DORMANT DEPLOY"),
    "first_deploy": ("\U0001f4b0", "RICH FIRST DEPLOY"),
    "funded_deploy": ("\U0001f4b0", "RICH WALLET → DEPLOY"),
    "rich_deploy": ("\U0001f4b0", "RICH DEPLOY"),
    "funded_buy": ("\U0001f4b0", "RICH WALLET → EARLY BUY"),
}

_DEPLOY_RULE = "━" * 22


def _age_words(seconds) -> str:
    """How long ago, in the compact form the card header wants."""
    if seconds is None:
        return "—"
    s = max(0, int(seconds))
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60}m"
    if s < 172800:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def _gap_words_deploy(days) -> str:
    if days is None:
        return "—"
    d = float(days)
    if d < 60:
        return f"{d:.0f} days ago"
    if d < 730:
        return f"{d / 30.0:.0f} months ago"
    return f"{d / 365.0:.1f} years ago"


def _chain_name(chain) -> str:
    """The chain's display name, falling back to whatever it was called.

    Never raises and never returns empty: a row that omits the chain is a row
    the reader has to guess about, and an EVM address looks identical on
    Ethereum, Base, BNB and Robinhood.
    """
    try:
        return chains.get(chain).name
    except Exception:                                        # noqa: BLE001
        return str(chain or "solana").title()


def _chain_reads_wallets(chain) -> bool:
    """Whether this chain can value a wallet at all.

    render.py deliberately imports nothing from intel/, data/ or services/.
    audit/chains.py is the one module it may reach for, because the
    capability table is exactly what a card is supposed to consult before
    claiming a signal nobody could have looked up.
    """
    try:
        from . import chains as _chains
        return _chains.get(chain).can(_chains.PORTFOLIO)
    except Exception:
        return True


def _deployer_caveat(res: dict) -> str:
    """One sentence saying why the deployer is not fully trusted."""
    if res.get("quality") == "partial":
        return res.get("reason") or "sources disagree on the deployer"
    return res.get("reason") or "deployer could not be fully verified"



def _deploy_validation_block(a: dict) -> list[str]:
    """TRADEABILITY, TOKEN, LP and WHAT WAS NOT CHECKED. §12.

    Reads `a["validation_view"]` -- a flat dict of strings prepared by
    `intel/token_validation.card_view` -- and imports nothing to do it.
    `audit/` importing `intel/` is the one layering rule this package has, and
    an earlier draft of this function broke it; the test that enforces the
    direction is what caught it.

    Compact on purpose: the deep detail belongs in the dashboard. Every line
    is something that was actually established, and a check that did NOT run
    says so in the last block rather than being quietly omitted -- a reader
    who cannot tell an absent check from a passed one has been told nothing.

    §17: nothing here says SAFE, LEGIT or NOT A RUG. The words are
    verified / refused / unknown, because that is what the evidence supports.
    """
    v = a.get("validation_view")
    if not v:
        return []
    L: list[str] = []

    # §7. What RayTrack is TELLING you, first, so the 98 above it can never be
    # read on its own. `SIGNAL 98 · TRADEABLE: not checked` was accurate in
    # every field and left the operator to guess what to do with it.
    act = a.get("actionability") or {}
    if act.get("label"):
        L.append(f"<b>ALERT: {esc(str(act['label']))}</b>")
        if act.get("why"):
            L.append(f"<i>{esc(str(act['why']))}</i>")
        L.append("")

    icon = ("✅" if v.get("verified") else
            "⛔" if v.get("confirmed_untradeable") else "⚠️")
    # §8: its own heading, so the WHY block above -- which is about the
    # DEPLOYER -- can never be read as a statement about the token.
    # §4. The four lines together, so SIGNAL cannot be read on its own.
    # §3: the WORD, not the internal state name -- a card saying "not checked"
    # and nothing else tells a reader less than saying nothing.
    L.append("📈 <b>TRADE / RISK</b>")
    word = str(v.get("headline") or "UNKNOWN")
    tail = ({"ACTIONABLE": "", "INTELLIGENCE_ONLY": " — INTELLIGENCE ONLY",
             "BLOCKED": " — BLOCKED"}
            .get(str((a.get("actionability") or {}).get("mode") or ""), ""))
    L.append(f"{icon} TRADEABILITY: <b>{esc(word)}</b>{esc(tail)}")
    L.append(f"<i>{esc(str(v.get('state_meaning') or ''))}</i>")
    L.append(f"Buy route: {esc(str(v.get('buy')))} · "
             f"Sell route: {esc(str(v.get('sell')))}")
    if v.get("round_trip_pct") is not None:
        L.append(f"Round trip: {float(v['round_trip_pct']):.1f}% of the buy")
    # §17. "Jupiter route verified", never "Axiom tradable" -- the evidence is
    # about an aggregator's routing, not about any particular venue's UI.
    if v.get("route_source") and v.get("verified"):
        L.append(f"<i>{esc(str(v['route_source']))} verified</i>")
    bits = []
    if v.get("venue"):
        bits.append(f"Venue: {esc(str(v['venue']))}")
    if v.get("liquidity_usd") is not None:
        bits.append(f"Liquidity: {money(v['liquidity_usd'])}")
    if bits:
        L.append(" · ".join(bits))
    L.append("")

    # NOT_APPLICABLE prints as a sentence rather than a tick: an ERC-20 having
    # no mint authority is not a clean bill of health, and rendering it like
    # one is the overpromise this file exists to avoid.
    model = v.get("authority_model")
    if model == "spl":
        L.append("🔐 <b>TOKEN</b>")
        L.append(f"Mint authority: {esc(v.get('mint_authority') or 'unknown')}")
        L.append(f"Freeze authority: {esc(v.get('freeze_authority') or 'unknown')}")
        L.append("")
    elif model == "erc20":
        L.append("🔐 <b>TOKEN</b>")
        ver = v.get("verified_source")
        L.append("Source: " + ("published" if ver is True else
                               "not published" if ver is False else "unknown"))
        if v.get("proxy") is not None:
            L.append("Proxy: " + ("yes — it can be swapped out under whoever "
                                  "holds it" if v["proxy"] else "no"))
        L.append("<i>an ERC-20 has no mint or freeze authority to revoke</i>")
        L.append("")

    # §7. "unknown" and "unlocked" are different sentences, and keeping them
    # apart is the entire reason this block is printed at all.
    L.append("💧 <b>LP</b>")
    L.append(f"Status: {esc(str(v.get('lp_status', 'UNKNOWN')).lower())}"
             + (" — no lock registry is available to this build"
                if v.get("lp_unknown") else ""))
    L.append("")

    if v.get("top10_pct") is not None:
        line = f"👥 Top 10 wallets: {float(v['top10_pct']):.1f}%"
        if v.get("pooled_pct") is not None:
            line += f" · pooled {float(v['pooled_pct']):.1f}% (excluded)"
        L.append(line)
        L.append("")

    if v.get("warnings"):
        L.append(f"⚠️ <b>RISK: {esc(str(v.get('risk_level') or ''))}</b>")
        L += [f"• {esc(w)}" for w in v["warnings"]]
        L.append("")

    if v.get("not_checked"):
        L.append("❓ <b>WHAT WAS NOT CHECKED</b>")
        L += [f"• {esc(w)}" for w in v["not_checked"]]
        L.append("")
    return L


def deploy_alert(a: dict) -> str:
    """The card for one deployment intelligence event.

    `a` is an assessment from `services/deploy_intel.assess` plus the trigger
    it fired on. Everything printed here is something that was actually read:
    a section whose input is missing is omitted or says it is missing, and is
    never filled in with a zero.
    """
    ev = a.get("event") or {}
    res = a.get("resolution") or {}
    hist = a.get("history") or {}
    fund = a.get("funding") or {}
    sc = a.get("score") or {}
    trigger = a.get("trigger") or "rich_deploy"
    chain = ev.get("chain") or "solana"
    emoji, head = _DEPLOY_HEADS.get(trigger, _DEPLOY_HEADS["rich_deploy"])

    # The headline may not say RICH about a wallet whose worth we never read.
    # Caught by rendering the BNB case: the card led with "RICH FIRST DEPLOY"
    # and then said "Worth: not readable on this chain" four lines down --
    # the badge claiming money the card itself could not show, which is the
    # one rule this file exists to keep. The triggers all require a measured
    # worth today, so this cannot fire from the worker; it is here so that a
    # trigger added later cannot quietly reintroduce it.
    if a.get("worth") is None and head.startswith("RICH"):
        head = head[len("RICH "):].strip() or "DEPLOY"

    # One header line, not a rule above and below it (.190, the one card
    # format): three lines of chrome before the token was a phone line lost.
    L = [f"{emoji} <b>{esc(head)}</b>", ""]      # its own line, outside any quote

    # --- the token ---------------------------------------------------------
    sym = ev.get("symbol")
    L.append(f"\U0001fa99 <b>${esc(sym)}</b>" if sym
             else "\U0001fa99 <b>New deployment</b>")
    facts = []
    # FDV, and labelled as FDV: the launch feed reports fully diluted value,
    # which for a fresh launch can sit far above its circulating market cap.
    if ev.get("fdv_usd"):
        facts.append(f"FDV: {money(ev['fdv_usd'])}")
    if ev.get("liq_usd"):
        facts.append(f"LIQ: {money(ev['liq_usd'])}")
    facts.append(f"AGE: {_age_words(ev.get('age_seconds'))}")
    L.append(esc(" · ".join(facts)))
    # The launch platform, only where the chain or an index established it
    # (see services/deploy_intel.launchpad_view). A line that is absent says
    # nothing; a guessed platform would say something false.
    lp = a.get("launchpad_view") or {}
    if lp.get("name"):
        L.append(f"LAUNCHPAD: <b>{esc(lp['name'])}</b> · "
                 f"<i>{esc(lp.get('confidence') or '')}</i>")
    L.append("")

    # --- the deployer ------------------------------------------------------
    dep = res.get("deployer")
    if dep:
        L.append("\U0001f680 <b>DEPLOYER</b>")
        L.append(f"<code>{esc(_short_addr(dep))}</code>")
        worth = a.get("worth")
        if worth is not None:
            L.append(f"Worth: {money(worth)}")
        elif not _chain_reads_wallets(chain):
            # Permanent on BNB and Robinhood: those chains can name a
            # deployer (the RPC route needs no index) and cannot read its
            # wallet at all. "$0" here would be a claim nobody checked.
            L.append("Worth: not readable on this chain")
        else:
            L.append("Worth: unknown")
        if res.get("quality") in ("partial", "unknown"):
            L.append(f"<i>{esc(_deployer_caveat(res))}</i>")
        L.append("")

    # --- what kind of deployment this is -----------------------------------
    kind = hist.get("classification")
    if kind:
        L.append(f"\U0001f4cc <b>{esc(hist.get('headline') or kind.upper())}</b>")
        if kind == "dormant":
            L.append(esc("Last deploy: "
                         + _gap_words_deploy(hist.get("gap_days"))))
            if hist.get("median_gap_days"):
                L.append(esc(f"Usually every {hist['median_gap_days']:.0f}d "
                             f"· {hist.get('prior_deploys')} prior"))
            conf = hist.get("confidence")
            if conf is not None:
                L.append(esc(f"Dormancy confidence: {conf:.0f}/100"))
        elif kind == "first_observed":
            # §7: the sentence that must NOT say "first-ever". A wallet whose
            # earlier launches predate our feed is a wallet we have no
            # history for, not a first-time deployer.
            L.append("<i>No earlier deployment on record — our history "
                     "for this wallet is short</i>")
        elif kind == "first_verified":
            L.append("<i>Verified: no earlier deployment</i>")
        L.append("")

    # --- funding -----------------------------------------------------------
    if fund.get("funder"):
        if fund.get("is_exchange"):
            # §17. Printed rather than hidden, because "came from an
            # exchange" is a real answer -- it is simply not a relationship.
            L.append("\U0001f4b8 <b>FUNDED FROM AN EXCHANGE</b>")
            L.append("<i>Not counted as a wallet relationship</i>")
        else:
            L.append("\U0001f4b8 <b>FUNDED BY</b>")
            L.append(f"<code>{esc(_short_addr(fund['funder']))}</code>")
            bits = []
            if fund.get("usd"):
                bits.append(money(fund["usd"]))
            elif fund.get("amount"):
                bits.append(f"{fund['amount']:.4g} "
                            f"{esc(fund.get('asset') or '')}".strip())
            if fund.get("gap_seconds") is not None:
                bits.append("deployed "
                            + _age_words(fund["gap_seconds"]) + " later")
            if bits:
                L.append(esc(" · ".join(bits)))
            if fund.get("funder_worth"):
                L.append(f"Funder worth: {money(fund['funder_worth'])}")
        L.append("")
    elif fund.get("reason"):
        # §37: a failed or impossible trace is stated, not left blank. An
        # empty funding section reads as "nobody funded it", which is a much
        # stronger claim than "we could not look".
        L.append(f"\U0001f4b8 <i>Funding: {esc(fund['reason'])}</i>")
        L.append("")

    # --- the signal ------------------------------------------------------
    #
    # §11: named DEPLOYMENT SIGNAL, not SIGNAL. It measures how interesting
    # the WALLET is, and it was being read as "good trade" -- a 98/100 sat
    # over a token with no sell route and the card gave a reader no way to
    # tell those two things apart. The block after it is the other two
    # questions, printed separately because they are separate answers.
    if sc.get("value") is not None:
        L.append(f"🎯 <b>DEPLOYMENT SIGNAL: {sc['value']:.0f}/100</b> · "
                 f"{esc(sc.get('band') or '')}")
        L.append("<i>how interesting the deployer is — not a trade rating</i>")
        L.append("")

    # --- why (§39: 3-5 lines, no paragraphs) -------------------------------
    why = (sc.get("why") or [])[:5]
    if why:
        L.append("\U0001f9e0 <b>WHY</b>")
        L += [f"• {esc(w)}" for w in why]
        L.append("")

    # What could not be checked. §38: a reader who cannot tell an absent axis
    # from a zero one cannot judge the score above it.
    missing = sc.get("missing") or []
    if missing:
        L.append(f"<i>Not checked: {esc(', '.join(missing[:4]))}</i>")
        L.append("")

    # §8. WHY is about the DEPLOYER. Everything below is about the TOKEN, and
    # printing it above the WHY made the trade evidence read as the reasoning
    # for the deployer verdict.
    L += _deploy_validation_block(a)

    # --- the contract, in full ---------------------------------------------
    # In a <code> block as well as on a copy button: tap-to-copy on a code
    # block is what works on desktop clients, and §27 wants the raw address
    # reachable rather than only the shortened form.
    L.append("CA:")
    L.append(f"<code>{esc(ev.get('token'))}</code>")

    # And the DEPLOYER in full, for the same reason the contract is: the
    # copy button is a Telegram 7.11 feature that older or third-party
    # clients silently ignore, and reported live -- "can't copy the deployer
    # ca directly". A tap-to-copy code block works everywhere, and the
    # shortened form above stays because that is what makes the card
    # readable.
    if dep:
        L.append("")
        L.append("DEPLOYER:")
        L.append(f"<code>{esc(dep)}</code>")
    fnd = fund.get("funder")
    if fnd and not fund.get("is_exchange"):
        L.append("")
        L.append("FUNDER:")
        L.append(f"<code>{esc(fnd)}</code>")

    # Where the claim came from, in one line. The feed sees new POOLS rather
    # than every contract creation, and a reader should be able to tell those
    # apart instead of assuming full coverage.
    L.append("")
    L.append(f"<i>via {esc(ev.get('source') or 'unknown source')}</i>")
    return fit(_boxed(L))


# A section head the cards share: an icon, then a bold CAPS title.
_SECTION_HEAD = _re.compile(r"^\S{1,3} <b>[A-Z]")
# A heading that is one bold phrase and nothing else ("<b>🔥 Top accumulation</b>").
_BOLD_HEAD = _re.compile(r"^<b>[^<]+</b>:?$")


def _boxed(lines: list, bold_heads: bool = False) -> list:
    """A card written as blank-line paragraphs, with every paragraph that
    opens on a section head (icon + bold CAPS) made one quote (.190) -- the
    deployment card's DEPLOYER, history, FUNDED BY, SIGNAL and WHY -- and the
    blank lines between them dropped. Everything else stays as it was."""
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


def deploy_keyboard(a: dict) -> dict:
    """§27's copy buttons -- the raw address, and nothing but.

    These are `copy_text` buttons, not `callback_data` ones, and that
    distinction is the whole requirement. A callback button cannot put
    anything on a clipboard; it can only send a signal back to the bot. Every
    "COPY" button built that way is decorative, which is what §27 means by
    "do not just render decorative buttons".

    `copy_text` is a Bot API 7.11 button that copies its payload client-side.
    Verified against THIS bot's API on 2026-09-10 by posting a keyboard to a
    chat id that cannot exist: the `copy_text` keyboard came back "chat not
    found", meaning the markup parsed, while a deliberately invalid button
    type came back "can't parse InlineKeyboardButton". So the API accepts it
    and these buttons are real rather than assumed.

    Every button carries the FULL address -- never the shortened form the
    card prints, never a label, never a URL. A button that copies
    "8x...91a" is worse than no button, because it looks like it worked.
    """
    ev = a.get("event") or {}
    res = a.get("resolution") or {}
    fund = a.get("funding") or {}
    rows: list = []

    token = ev.get("token")
    if token:
        rows.append([{"text": "\U0001f4cb COPY CA",
                      "copy_text": {"text": str(token)}}])

    pair = []
    if res.get("deployer"):
        pair.append({"text": "\U0001f4cb COPY DEPLOYER",
                     "copy_text": {"text": str(res["deployer"])}})
    # An exchange is not a counterparty worth copying (§17), so this button
    # is offered only for a real relationship.
    if fund.get("funder") and not fund.get("is_exchange"):
        pair.append({"text": "\U0001f4cb COPY FUNDER",
                     "copy_text": {"text": str(fund["funder"])}})
    if pair:
        rows.append(pair)

    links = []
    if token:
        links.append({"text": "\U0001f4c8 OPEN TOKEN",
                      "url": _link(ev.get("chain"), "chart", token)})
    if res.get("deployer"):
        links.append({"text": "\U0001f578 DEPLOYER",
                      "url": _link(ev.get("chain"), "address",
                                   res["deployer"])})
    if links:
        rows.append(links)
    return {"inline_keyboard": rows}


# ----------------------------------------------- /deployerstatus (§10-§14) --

def _count(n) -> str:
    """A plain integer with thousands separators, and a dash for unknown.

    `render.py` had no `num` -- the dashboard's `num` lives in TypeScript and
    the cards here format inline. Kept local and tiny rather than imported
    from anywhere, because this module deliberately imports nothing outside
    `audit/`.

    A dash for None, never a zero: an unread count and a count of nothing are
    different facts, which is the oldest rule in this file.
    """
    return "—" if n is None else f"{int(n):,}"


def _lag_words(seconds) -> str:
    """An age, short. None is "never", which is not the same as "just now"."""
    if seconds is None:
        return "never"
    s = max(0, int(seconds))
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60}m"
    if s < 172800:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


# One short phrase per launchpad state, for the status card. The full reason
# is on the dashboard's Launchpads tab; a phone gets the gist.
_LP_STATE = {
    "VERIFIED": "verified on-chain",
    "PROVIDER_CONFIRMED": "named by a provider label",
    "PARTIAL": "venue only",
    "NOT_DETECTED": "none this hour",
    "UNVERIFIED": "can't tell — nothing to read",
    "UNSUPPORTED": "not a launch platform",
    "ERROR": "feed not answering — can't tell",
}


def deployer_status(snap: dict, page: str = "home",
                    alerts: dict | None = None,
                    enabled: bool | None = None) -> str:
    """Is the surveillance feed alive? Four pages, one message.

    §12 is the whole design: DETECTED, STORED, ENRICHED and ALERTED are four
    numbers and never one. A collector catching four hundred launches an hour
    and alerting on none is working exactly as configured, and an operator
    reading only the alert count cannot tell that from a feed that has
    stopped.

    §13's two lags are the headline for the same reason. Detection lag is the
    age of the newest thing SEEN -- large means the feed is broken. Enrichment
    lag is how long the oldest waiting row has waited -- large means the feed
    is fine and the budget is behind. They are the two failure modes and they
    call for opposite responses.

    Built for a phone: short lines, one fact per line, no line depending on
    horizontal space.
    """
    s = snap or {}
    L = [f"{s.get('overall_dot', '⚪')} <b>DEPLOY INTEL — "
         f"{esc(str(s.get('overall') or 'UNKNOWN'))}</b>"]

    # DETECTION, ENRICHMENT and ALERTING are three sections, never one line.
    # They fail independently -- a live feed with a stalled enricher, or a
    # healthy enricher that alerts on nothing -- and a card that merged them
    # read "0 alerted" as "the bot is down". Every page carries all three.
    t = s.get("totals") or {}
    q = s.get("queue") or {}
    mins = max(1.0, float(s.get("window") or 3600) / 60)
    new = s.get("newest") or {}
    L += ["", "📡 <b>DETECTION</b>"]
    # A token with no symbol yet is named by its address, never "$?".
    tok = str(new.get("token") or "")
    name = (f"${esc(new['symbol'])}" if new.get("symbol")
            else esc(f"{tok[:4]}…{tok[-4:]}") if len(tok) > 8 else "a token")
    seen = (f" · newest {name} on {esc(new.get('chain') or '?')}"
            if new else "")
    L.append(f"Detection lag {esc(_lag_words(s.get('detection_lag')))}{seen}")
    if t:
        L.append(f"Detected <b>{_count(t.get('detected'))}</b> in the last "
                 f"hour · {float(t.get('detected') or 0) / mins:.1f}/min")
    L += ["", "⚙️ <b>ENRICHMENT</b>"]
    if t:
        L.append(f"Enriched <b>{_count(t.get('enriched'))}</b> · "
                 f"resolved <b>{_count(t.get('resolved'))}</b> in the last hour")
    arr, enr = q.get("arrivals_per_min"), q.get("enriched_per_min")
    if arr is not None and enr is not None:
        L.append(f"<i>{arr}/min arriving · {enr}/min enriched</i>")
    L.append(f"{_count(q.get('waiting'))} waiting · enrichment lag "
             f"{esc(_lag_words(s.get('enrichment_lag')))}")
    L += ["", "🔔 <b>ALERTING</b>"]
    if t:
        L.append(f"alerted <b>{_count(t.get('alerted'))}</b> in the last hour")
    if s.get("send_failures"):
        L.append(f"⚠️ <b>{_count(s['send_failures'])}</b> card(s) Telegram "
                 f"refused this hour")
    la = s.get("last_alert")
    if la:
        L.append(f"<i>Last alert: ${esc(la.get('symbol') or '?')} · "
                 f"{esc(la.get('protocol') or 'unknown')} · "
                 f"{esc(_lag_words(la.get('age')))} ago</i>")
    else:
        L.append("<i>No deployment alert yet. The counts above say whether "
                 "anything was seen, which is a different question.</i>")

    if page == "home" or page == "chains":
        L += ["", "⛓ <b>CHAINS</b>"]
        for c in s.get("chains") or []:
            feeds = []
            if c.get("pool_feed"):
                feeds.append("pools")
            if c.get("creation_feed"):
                feeds.append("creations")
            L.append(f"{c['dot']} <b>{esc(c['name'])}</b> · "
                     f"{esc(' + '.join(feeds) or 'no feed')}")
            if c["state"] == "UNSUPPORTED":
                L.append(f"<i>{esc(c.get('creation_note') or 'not collected here')}</i>")
                continue
            L.append(f"<i>{_count(c['detected'])} seen · {c['per_min']}/min · "
                     f"newest {esc(_lag_words(c.get('detection_lag')))}</i>")
            if page == "chains":
                L.append(f"<i>resolved {_count(c['resolved'])} · "
                         f"enriched {_count(c['enriched'])} · "
                         f"alerted {_count(c['alerted'])}</i>")
                if c.get("waiting") is not None:
                    L.append(f"<i>{c.get('enriched_per_min', 0)}/min enriched · "
                             f"{_count(c['waiting'])} waiting · lag "
                             f"{esc(_lag_words(c.get('enrichment_lag')))}</i>")

    if page == "home" or page == "launchpads":
        L += ["", "🚀 <b>LAUNCHPADS</b>"]
        rows = s.get("protocols") or []
        shown = rows if page == "launchpads" else [
            p for p in rows if p["detected"] or p["state"] == "LIVE"][:6]
        # `alerts` is THIS chat's mute state, handed in by the caller:
        # `audit/` imports no service, and the snapshot is the same for
        # every chat while what each one mutes is not.
        on = alerts or {}
        for p in shown:
            # Muted is said on the line itself, not only on a button: a
            # button label is the first thing a phone truncates.
            mute = ("" if alerts is None or on.get(p["key"], True)
                    else " · 🔕 muted")
            L.append(f"{p['dot']} <b>{esc(p['name'])}</b> · "
                     f"{_count(p['detected'])} seen · "
                     f"{_count(p['alerts'])} alerts{mute}")
            if page == "launchpads":
                # §14: the state comes from the detector, so a protocol
                # nothing has attributed says so rather than showing green.
                # One short line -- the long reason is on the dashboard.
                bits = [_LP_STATE.get(p["state"]) or p["state"]]
                # Part 31: how many of the launches were PROVEN to be this
                # platform (creation program or provider label), beside how
                # many were seen -- a venue match alone is not attribution.
                conf = p.get("by_confidence") or {}
                proven = int(conf.get("verified") or 0) + int(conf.get("provider") or 0)
                if p.get("detected"):
                    bits.append(f"{_count(proven)} of {_count(p['detected'])} attributed")
                if p.get("last_seen_age") is not None:
                    bits.append(f"last {_lag_words(p['last_seen_age'])} ago")
                L.append(f"<i>{esc(' · '.join(bits))}</i>")
        if page == "launchpads" and alerts is not None:
            mute = "" if on.get("unattributed", True) else " · 🔕 muted"
            L.append(f"❓ <b>No platform found</b>{mute}")
            L.append("<i>every EVM launch, and Solana ones nothing named</i>")
        if not shown:
            L.append("<i>Nothing attributed to a launch platform in this "
                     "window. That is an attribution result, not an outage — "
                     "the chains above say whether anything was seen.</i>")
        # A provider named a platform the registry does not know. Said out
        # loud, because a label discarded silently is how the largest group
        # in the feed went unnoticed.
        miss = s.get("unmatched_labels") or {}
        if page == "launchpads" and miss:
            top = sorted(miss.items(), key=lambda kv: -kv[1])[:3]
            L.append("<i>Unrecognised labels: " + esc(", ".join(
                f"{k} ×{v}" for k, v in top)) + "</i>")
        if page == "launchpads" and alerts is not None:
            L.append("")
            if enabled is False:
                L.append("<i>Deploy alerts are OFF in this chat — "
                         "/deployintel turns them on. Mutes are kept.</i>")
            L.append("<i>Tap a launchpad below to mute or unmute its alerts "
                     "here.</i>")
            if sum(1 for v in on.values() if v) == 1:
                L.append("<i>One has to stay on — /deployintel → Disable "
                         "stops them all.</i>")

    if page == "health":
        L += ["", "🔌 <b>PROVIDERS</b>"]
        for name, p in (s.get("providers") or {}).items():
            if name.endswith("_cooldown") or not isinstance(p, dict):
                continue
            L.append(f"{p.get('dot', '⚪')} {esc(name)} · "
                     f"<i>{esc(str(p.get('why') or ''))}</i>")
        cd = (s.get("providers") or {}).get("dexscreener_cooldown") or {}
        if cd.get("cooling_for"):
            L.append(f"<i>DexScreener cooling {cd['cooling_for']:.0f}s — "
                     f"fallbacks in use</i>")

    if page == "recent":
        L += ["", "🧭 <b>WHERE THEY CAME FROM</b>"]
        for src, d in (s.get("sources") or {}).items():
            L.append(f"• {esc(src)} · {_count(d.get('detected'))} · "
                     f"newest {esc(_lag_words(d.get('lag')))}")

    # The queue and the last alert now live in the ENRICHMENT and ALERTING
    # sections at the top, on every page, instead of trailing at the bottom.
    return fit(_boxed(L))    # each section one quote (.190)


def deployer_status_keyboard(page: str = "home", snap: dict | None = None,
                             alerts: dict | None = None) -> dict:
    """§11's buttons. Two a row, because this is read on a phone.

    On the Launchpads page, one button per launchpad mutes or unmutes its
    alerts for THIS chat -- 🔔 on, 🔕 muted -- plus the launches no platform
    was found for. The page redraws in place, so what the tap did is what
    the next screen shows.
    """
    rows, cur = [], []
    if page == "launchpads" and alerts is not None:
        items = [(p["key"], p["name"])
                 for p in (snap or {}).get("protocols") or []]
        items.append(("unattributed", "No platform"))
        for key, name in items:
            data = cb("a", "ds", "m", key)
            if not data:
                continue
            # The short name: "Bonk.fun / LaunchLab" is twenty characters
            # before the bell, and the half after the slash is not the one
            # anybody recognises first.
            label = name.split(" / ")[0][:16]
            cur.append({"text": f"{'🔔' if alerts.get(key, True) else '🔕'} "
                                f"{label}", "callback_data": data})
            if len(cur) == 2:
                rows.append(cur)
                cur = []
        if cur:
            rows.append(cur)
            cur = []
        # Always there, so the keyboard keeps its height. Telegram holds the
        # newest message by its bottom edge: a row that came and went moved
        # every button one row, and a second tap on the same spot toggled the
        # launchpad next to the one just muted. Seen on a real client.
        muted = sum(1 for v in alerts.values() if not v)
        rows.append([{"text": (f"🔔 Unmute all ({muted})" if muted
                               else "🔔 Nothing muted"),
                      "callback_data": cb("a", "ds", "m", "all")}])
    # §B's labels: Chains, Launchpads, Recent, Health, Refresh.
    tabs = (("home", "🏠 Overview"), ("chains", "⛓ Chains"),
            ("launchpads", "🚀 Launchpads"), ("health", "🩺 Health"),
            ("recent", "📡 Recent"))
    for key, label in tabs:
        if key == page:
            continue
        cur.append({"text": label, "callback_data": cb("a", "ds", key)})
        if len(cur) == 2:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    rows.append([{"text": "🔄 Refresh", "callback_data": cb("a", "ds", page)}])
    return {"inline_keyboard": [r for r in rows if r]}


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
