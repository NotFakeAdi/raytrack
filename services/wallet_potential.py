"""THE potential verdict on an alert's wallet: is this a wallet worth
following, from what RayTrack has STORED about it -- honest on thin history.

Owner, 2026-10-21, on the alert cards: "It should give detailed analysis of
that alert and simultaneosly use the wallet intellligence to judge if that
wallet is good potential wallet etc. even if it has less trading history. I
want my dormant wallets to be handled with care."

ONE PURE FUNCTION, `potential(verdict_row, calls, signals) -> (word,
reason)`. No store access, no provider, no ledger replay: the alert path
reads, never builds (intel.md), so every input is something the caller has
already read --
  * `verdict_row`: the stored verdict (`data.wallet_verdicts.for_alert`:
    ALERT_COLUMNS + `roster_label` + `roster_lapsed_at` /
    `roster_lapsed_why`), or None when the wallet was never assessed;
  * `calls`: the wallet's tracked buys, `tracked_performance.calls_summary`
    -- {entries, priced, hit_2x, median_peak} plus `capped` when the read
    stopped at its LIMIT (the newest N, a floor: "of its last 20");
    `tracked_performance.verdict` is the ONE judgement over them;
  * `signals`: optional stored facts -- `early_winners` (an early buyer in N
    excavated winners, `winner_buyers`), `realised_usd` + `trades` (a
    realised figure the caller read elsewhere), `dormant` (dormancy evidence
    for THIS buy: the STORED verdict, `alerts._waking`), `shown` (what a
    boxed card already prints, `SHOWN` -- left out of the reason).
ONE caller today: the size-tiered tracked BUY card (`alerts.buy_card`, its
🧠 / 🧭 line). The watch cards (`render.watch_alert`) are not tiered and do
not read it (review, 2026-10-21: this said `ai/enrich` called it; nothing
does). A watch card that grows reads it here, never a second verdict.

THE ORDER (spec section 4), first match wins:
  1. On Good wallets and meeting the rule -> "Good wallet" + its roster
     label. A member UNDER the rule (permanent membership keeps it with a
     warning) -> "Good wallet · under the rule now" + the warning.
  2. A follow VETO on the RECORD (`wallet_roster.hard_veto`): DO_NOT_FOLLOW
     on a bad record, a POOR concern -> "Poor record" + why; infrastructure
     / a non-trading wallet -> "Not a trader" (it has no trading record to
     be poor). `insufficient_evidence` is NOT a veto: thin data reads "not
     yet" (intel.md), so it falls to 4.
  3. Worth watching -- `wallet_roster.watch_sql`'s rule over the row:
     evidence MEASURED or better, a positive stored realised, no veto ->
     "Worth watching" + the strongest reasons.
  4. Thin history (no verdict row, evidence under MEASURED, or a "not yet"
     follow verdict) -> "Too early to judge" + what IS known that leans
     either way, each only when stored. NEVER "good" or "bad" from thin
     data, never from the buy's size, never a score.
  5. Otherwise the record's own word (`wallet_roster.judge`'s label) with
     its why.

The words are card-ready PLAIN text: Title-case word, the reason's parts
joined " · " in order of weight so `cardkit.verdict_line` keeps the most it
can and drops the rest whole. Stored vocabulary is lower-cased (a CAPS word
below line 1 is retired, F10) and money is the cards' own (`cardkit`, a
true minus -- "-$" is F7).
"""
from __future__ import annotations

import html
import re

from audit import cardkit as _ck
from services import tracked_performance as _tp
from services import wallet_quality as _wq
from services import wallet_roster as _wr

GOOD = "Good wallet"
GOOD_LAPSED = "Good wallet · under the rule now"
POOR = "Poor record"
NOT_A_TRADER = "Not a trader"
WATCH = "Worth watching"
TOO_EARLY = "Too early to judge"
#: Every word but step 5's, which is the record's own (`judge`'s label).
WORDS = (GOOD, GOOD_LAPSED, POOR, NOT_A_TRADER, WATCH, TOO_EARLY)
#: Why it is too early when no verdict row exists: the VERDICT is missing,
#: not RayTrack's record of the wallet (the card beside it may show its
#: recorded trades and tracked buys).
NOT_ASSESSED = "not assessed yet"
#: The facts a boxed card can already print above its 🧭 line
#: (`signals["shown"]`): the realised figure and the win rate (Record row),
#: the 90-day form (Form), the roster label (Roster), the tracked buys
#: (Calls) and the early-buyer count (Early).
SHOWN = frozenset({"record", "wins", "form", "roster", "calls", "early"})

#: The evidence rungs a record must reach before it is judged at all -- the
#: worth-watching floor (`wallet_roster.WATCH_FLOOR`), read from the ladder
#: so a rung added to it is counted (EXCEPTIONAL went on the end).
_MEASURED = frozenset(
    _wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[_wr.WATCH_FLOOR]:])

#: CAPS that stay CAPS on a card (units and acronyms, `cardkit.CAPS_OK`).
_KEEP_CAPS = _ck.CAPS_OK
_CAPS_WORD = re.compile(r"\b[A-Z][A-Z_]{2,}\b")


def _plain(text) -> str | None:
    """Stored text made card-ready: the verdict vocabulary lower-cased
    ("lifetime PROVEN" -> "lifetime proven", ONE_HIT -> "one hit"), an
    ASCII minus before money made true ("-$2.1K" -> "−$2.1K", F7), spaces
    collapsed. None for nothing."""
    if text is None:
        return None
    s = _CAPS_WORD.sub(lambda m: m.group(0) if m.group(0) in _KEEP_CAPS
                       else m.group(0).lower().replace("_", " "), str(text))
    s = re.sub(r"(?<![\w−+])-\$", "−$", s).replace("~$", "≈$")
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def _label(word) -> str | None:
    """A stored label as a card word: "PROVEN DORMANT" -> "proven dormant"."""
    s = _plain(word)
    return s.lower() if s else None


def _cap(word: str | None) -> str | None:
    return (word[:1].upper() + word[1:]) if word else None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _signed(v) -> str | None:
    """"+$42.6k" / "−$2.1k", PLAIN (unescaped). None when unknown -- and a
    realised of exactly 0 is an unpriced sale, not a break-even
    (`cardkit.usd_signed`)."""
    got = _ck.usd_signed(_num(v)) if _num(v) is not None else None
    return html.unescape(got) if got else None


def _measured(v: dict) -> bool:
    return v.get("evidence_state") in _MEASURED


def _not_yet(v: dict) -> bool:
    return (v.get("follow_state") == "DO_NOT_FOLLOW"
            and v.get("follow_basis") == _wr.NOT_YET_BASIS)


def _realised_words(v: dict, *, lead: bool = False) -> str | None:
    """"+$42.6k realised" (or, leading a thin record, "realised +$420 on 3
    closed trades"). A partly priced record sums only the sells it could
    price, and says so -- it is not the wallet's realised P&L."""
    money = _signed(v.get("realised_usd"))
    if not money:
        return None
    part = (v.get("realised_state") or "") == "partial"
    n = v.get("graded_positions")
    if lead:
        tail = (" on priced sells" if part else
                f" on {int(n)} closed trade{'' if int(n) == 1 else 's'}"
                if isinstance(n, (int, float)) and n else "")
        return f"realised {money}{tail}"
    return f"{money} realised" + (" on priced sells" if part else "")


def _win_words(v: dict) -> str | None:
    """"61% of 44 won": the STORED lifetime win rate (refused or too few
    graded is NULL, never 0%) with the sample it is over."""
    pct = _num(v.get("win_rate_pct"))
    if pct is None:
        return None
    n = v.get("graded_positions")
    return (f"{pct:.0f}% of {int(n)} won" if isinstance(n, (int, float)) and n
            else f"{pct:.0f}% won")


def _calls_words(calls: dict | None) -> list[str]:
    """What the wallet's TRACKED buys did, leaning either way: "3 of 4
    tracked buys reached 2x", and the median peak once `tracked_performance.
    verdict` has enough priced buys to judge (fewer is TOO_FEW -- the count
    is still a stored fact, the median is not yet a pattern)."""
    c = calls or {}
    priced = int(c.get("priced") or 0)
    if priced < 1:
        return []
    hits = int(c.get("hit_2x") or 0)
    n = int(c.get("entries") or 0)
    if c.get("capped") and n:
        # Only the newest `n` were read: a floor, never "of 20" as if it
        # were every tracked buy (review, 2026-10-21).
        out = [f"{hits} of its last {n} tracked buys reached 2x"
               if priced == n else
               f"{hits} of {priced} priced in its last {n} tracked buys "
               f"reached 2x"]
    else:
        out = [f"{hits} of {priced} tracked buy{'' if priced == 1 else 's'} "
               f"reached 2x"]
    med = _num(c.get("median_peak"))
    word, _ = _tp.verdict(priced, hits, med)
    if word != "TOO_FEW" and med is not None:
        out.append(f"median peak {med:.1f}x")
    return out


def calls_line(calls: dict | None) -> str | None:
    """The card's Calls row text, "12 tracked buys · 5 reached 2x · median
    peak 1.8x", from `tracked_performance.calls_summary`. None with no
    tracked buy. The 2x count and the peak are over PRICED buys only (an
    unpriced entry has no multiple, ever); a peak is "at least" (sampled).
    A read that stopped at its LIMIT (`capped`) is "last 20 tracked buys":
    the newest 20, a floor, never the wallet's total."""
    c = calls or {}
    n = int(c.get("entries") or 0)
    if n < 1:
        return None
    bits = [f"last {n} tracked buys" if c.get("capped")
            else f"{n} tracked buy{'' if n == 1 else 's'}"]
    priced = int(c.get("priced") or 0)
    if priced:
        bits.append(f"{int(c.get('hit_2x') or 0)} reached 2x")
        med = _num(c.get("median_peak"))
        if med is not None:
            bits.append(f"median peak {med:.1f}x")
    else:
        bits.append("none priced")
    return " · ".join(bits)


def _silent(v: dict, sig: dict) -> bool:
    """Dormant or quiet by the STORED verdict (`wallet_roster.is_silent`,
    activity DORMANT) or by dormancy evidence for this buy."""
    return bool(sig.get("dormant") or v.get("activity_state") == "DORMANT"
                or _wr.is_silent(v))


def _quiet_record(v: dict, sig: dict) -> str | None:
    """"proven before it went quiet": a dormant wallet's LIFETIME word,
    said only when it leans positive (PROMISING or better) -- the wallet
    this product exists to catch waking up, handled with care."""
    lq = v.get("lifetime_quality")
    if not _silent(v, sig) or lq not in _wq.QUALITY_RANK:
        return None
    if _wq.QUALITY_RANK[lq] < _wq.QUALITY_RANK["PROMISING"]:
        return None
    return f"{lq.lower()} before it went quiet"


def _reason(*bits) -> str | None:
    seen, out = set(), []
    for b in bits:
        for p in (b if isinstance(b, (list, tuple)) else [b]):
            p = _plain(p)
            if p and p not in seen:
                seen.add(p)
                out.append(p)
    return " · ".join(out) or None


def potential(verdict_row: dict | None, calls: dict | None = None,
              signals: dict | None = None) -> tuple[str, str | None]:
    """(word, reason) -- see the module docstring for the order. PURE.

    `signals["shown"]` names the facts a boxed card already PRINTS above
    the 🧭 line (`SHOWN`, decided by `alerts._box_facts` from the rows it
    shows): the reason then leaves them out and keeps the word plus what
    the box does not say -- or the word alone (review, 2026-10-21: "Record
    +$42.6k realised · 61% of 44 won" sat directly above "🧭 Good wallet —
    proven · +$42.6k realised · 61% of 44 won"). It never changes the
    WORD: what the card shows is not evidence."""
    v = verdict_row if isinstance(verdict_row, dict) else {}
    sig = signals if isinstance(signals, dict) else {}
    shown = frozenset(sig.get("shown") or ())

    def money(**kw):
        return None if "record" in shown else _realised_words(v, **kw)

    def wins():
        return None if "wins" in shown else _win_words(v)

    def called():
        return [] if "calls" in shown else _calls_words(calls)

    # 1. Good wallets. `roster_label` is set only for a member MEETING the
    # rule (`for_alert`); a lapsed member keeps its place with a warning.
    if v.get("roster_label"):
        return GOOD, _reason(None if "roster" in shown
                             else _label(v["roster_label"]), money(), wins())
    if v.get("roster_lapsed_at") is not None:
        return GOOD_LAPSED, _reason(v.get("roster_lapsed_why")
                                    or "no longer meets the rule")

    # 2. A veto on the RECORD -- never the "not yet" one.
    hard = _wr.hard_veto(v) if v else None
    if hard == _wr.VETO_NOT_A_TRADER:
        return NOT_A_TRADER, _reason(v.get("follow_why")
                                     or "infrastructure or a non-trading "
                                        "wallet")
    if hard in (_wr.VETO_DO_NOT_FOLLOW, _wr.VETO_POOR):
        have = _wr._list(v.get("concerns"))
        concerns = [c for c in _wq.DO_NOT_FOLLOW_CONCERNS
                    if c in have and c != "POOR"]
        cols = [_realised_words(v), _win_words(v)]
        if any(cols):
            said = [money(), wins()]
        else:
            # The follow verdict's own sentence carries the money when the
            # row's columns do not: "poor: lifetime realised -$2.1K over 31
            # positions" -> its clause after the concern word. (No column,
            # no Record row: the box cannot have shown it.)
            why = str(v.get("follow_why") or "")
            said = [why.split(": ", 1)[1] if ": " in why else why or None]
        return POOR, _reason([c.lower() for c in concerns], said)

    # 3. Worth watching -- `watch_sql`'s rule over the stored row.
    realised = _num(v.get("realised_usd"))
    if v and _measured(v) and realised is not None and realised > 0 \
            and not _wr.veto(v):
        return WATCH, _reason(money(), wins(), called(),
                              _quiet_record(v, sig))

    # 4. Thin history: too early, and what IS known, each only when stored.
    if not v or not _measured(v) or _not_yet(v):
        lean = [_quiet_record(v, sig), *called()]
        early = int(_num(sig.get("early_winners")) or 0)
        if early > 0 and "early" not in shown:
            lean.append(f"early buyer in {early} winner"
                        f"{'' if early == 1 else 's'}")
        had = _realised_words(v, lead=True) if v else None
        mine = money(lead=True) if v else None
        lean.append(mine)
        if not had:
            money = _signed(sig.get("realised_usd"))
            n = int(_num(sig.get("trades")) or 0)
            if money:
                lean.append(f"realised {money}"
                            + (f" on {n} trade{'' if n == 1 else 's'}"
                               if n else ""))
        # Last, why it is too early: how thin the record is (unless the
        # realised clause already counted its trades) -- or that it was
        # never assessed. NOT "no record in RayTrack yet" (review,
        # 2026-10-21): the same card shows RayTrack's own records (its
        # recorded trades, its tracked buys); what is missing is the
        # verdict. Tails drop it first when the line is full.
        if not v:
            lean.append(NOT_ASSESSED)
        elif not mine:
            n = v.get("graded_positions")
            if isinstance(n, (int, float)) and n:
                lean.append(f"{int(n)} closed trade{'' if int(n) == 1 else 's'}"
                            f" so far")
            elif not had:
                # Only when the record has NO realised figure: beside a
                # Record row's "+$420 realised" it would contradict the box.
                lean.append("no closed trade on record yet")
        return TOO_EARLY, _reason(lean)

    # 5. The record's own word, with its why.
    j = _wr.judge(v)
    word = _cap(_label(j.get("label")))
    if not word:
        # Measured, yet carrying neither quality: unknown is not bad.
        return TOO_EARLY, _reason(NOT_ASSESSED)
    form = v.get("recent_form")
    # A record `judge` calls good with no roster row (between a rules change
    # and the next pass, or one the owner removed) wears its own label --
    # "Proven dormant" already says the lifetime the quiet clause would.
    quiet = None if j.get("state") == _wr.GOOD else _quiet_record(v, sig)
    return word, _reason(
        quiet, money(), wins(),
        f"recent form {form.lower()}" if form in ("STRONG", "GOOD", "FLAT",
                                                  "WEAK")
        and "form" not in shown else None,
        called())
