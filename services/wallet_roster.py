"""The GOOD-WALLET ROSTER: which wallets RayTrack calls good today, and what
changed (the owner's request, `.399`).

    "...then our system filters out good wallets accordingly, and sends log
    in Home group basically an update alert of what wallet was added to good
    category and what was removed etc."

ONE STORE, ONE CATEGORY. Wallets live in one place -- the registry
(`wallets`) with each sighting's provenance (`wallet_observations`) and each
wallet's stored verdict (`wallet_verdicts`). The roster is a CATEGORY over
that store, `wallet_roster`, one row per wallet PROMOTED to Good Wallets,
and never a second wallet list. Dormant wallets are never deleted by
anything here.

MEMBERSHIP IS PERMANENT (owner, 2026-10-14, master prompt 6.2: "NEVER
automatically remove a promoted wallet"). Membership is distinct from the
current quality metrics: once on the roster, no automated check -- the
verdict sweep, a rules wave, `build`, cleanup, retention, dormancy -- takes
a wallet off. When its verdict no longer meets the rule its row KEEPS its
place and carries a stored warning (`lapsed_at` / `lapsed_label` /
`lapsed_why`: "no longer meets the rule since <date>: <reason>"), cleared
when it meets the rule again (`warnings` is the one reading). Only the
OWNER removes a wallet (`remove`, a dashboard button behind a confirmation
naming the wallet): the roster row goes, `wallet_roster_manual` records who,
when and the note with the row it took away, and that wallet is never
re-added automatically -- only by the owner's explicit "Add back"
(`restore`). Its history, discovery records, verdict and trades are never
touched. ONE EXCEPTION, the owner's (2026-11-04): BOT BEHAVIOUR
(`BOT_CONCERNS`) takes a member off, silently, as a removal by
`BY_BOT_RULE` (`remove_bot`) -- the same record and Add back as the
owner's own; a wallet the owner added back is never removed by it again.

ONE DEFINITION OF GOOD (`judge` / `is_good`), read from STORED verdict
columns only -- never a ledger replay, never a provider:
  * GOOD     trader quality CONSISTENT, PROVEN or EXCEPTIONAL; or LIFETIME
             quality PROVEN or EXCEPTIONAL (a proven wallet in a weak
             quarter is still a proven wallet -- section 29 keeps the
             lifetime ladder apart from recent form for exactly this); or
             the QUIET ROUTE (`quiet_route`, 2026-10-14): a 90-day form
             that is silence (`is_silent`) with a lifetime CONSISTENT+
             record -- "consistent · dormant" when DORMANT, "consistent ·
             quiet" when its activity is QUIET, else "lifetime
             consistent". Silence only: a weak quarter never qualifies;
  * vetoed   by DO_NOT_FOLLOW on any basis, by a POOR concern, and above
             all by infrastructure / not-a-trader (`follow_basis`
             `not_a_trader`) -- an exchange is never a good trader;
  * UNKNOWN  no verdict, or a verdict carrying neither quality: unknown is
             not good AND NOT BAD. It never enters the roster and never
             puts a warning on a member.
`judge` decides PROMOTION and a member's warning -- never removal.

WHERE IT IS DECIDED. `wallet_evaluator.refresh_verdicts` -- the one place a
verdict is written -- calls `observe` after each write. `observe` compares
the new stored row against the ROSTER TABLE, not against the previous
verdict: the previous row may have been reached under an older rules
version, in an older vocabulary, and "changed since last time" must mean
"changed since the roster last said so". The roster row is the lock: the
INSERT that adds records its event only when it added a row, and it is
refused for a wallet the owner removed (`repo.roster_join`).

THE SILENT BASELINE -- why the first run does not flood the Home group.
A change is recorded `silent=1`, and never announced, while EITHER
  * a re-assessment wave is running: some stored verdict the sweep can
    reach still carries `quality_version` < `wallet_verdicts.VERSION`
    (a rules change re-assesses every wallet, and "re-graded under new
    rules" is not news about any wallet); or
  * the roster has not had its complete build at this VERSION. The table
    starts empty, so without this every wallet already good would be
    "added" the first time its verdict refreshed. `build` reconciles the
    roster against every stored verdict at once, silently, as soon as no
    wave is running, and stamps the version it built at (`schema_meta`
    `wallet_roster_baseline`). A later VERSION bump runs the same cycle.
`baseline()` says which state holds; /health reports it.

THE UPDATE (`digest_pass`, on the wallet-alpha clock). At most every
`ROSTER_DIGEST_MIN` minutes: the unannounced, non-silent changes, NETTED --
a wallet added and removed inside one window (or removed and re-added) said
nothing and is dropped -- become ONE card (`render.roster_update_card`) to
the Home group through ops delivery (`wallet_alpha_alerts.roster_update`,
category WALLET_ROSTER_UPDATE). Changes are marked announced ONLY once the
delivery layer accepted the card; with ops off or every send failing they
stay pending and /health says why.

PROMOTIONS AND MANUAL REMOVALS ONLY (master prompt 6.2), one card:
  * PROMOTED (🟢) an ADDED change, with where it was found (`found_from`)
    and its win rate beside the realised P&L -- or "added back", the
    owner's own re-addition (kind 'manual');
  * REMOVED  (🔴) the OWNER's manual removal (kind 'manual'), with the
    word it had and the note. Automatic DEMOTED / went-quiet removals are
    RETIRED: nothing writes one now, and an old one still pending is never
    carded (`ANNOUNCED_SQL`); the dashboard's change log still reads every
    old event as it was (`removed_as`, `legacy_quiet`);
  * NEW      (👁️) wallets FIRST judged since the last accepted card
    (`wallet_verdicts.first_assessed_at`) that a scan, a Discovery run, a
    top-traders walk or a winner's early buyers found (`DISCOVERY_KINDS`):
    a COUNT on the card's sub line, naming at most the top few worth
    watching -- never one card per wallet. Discoveries alone send a card
    only when one is worth watching; otherwise the count waits, the cursor
    unmoved, and rides the next card.
"""
from __future__ import annotations

import asyncio
import time

import config
from data import engine
from data.models import norm_address
from data.repo import safe
from services import wallet_quality as _wq

GOOD, NOT_GOOD, UNKNOWN = "GOOD", "NOT_GOOD", "UNKNOWN"
ADDED, REMOVED = "ADDED", "REMOVED"
#: `observe`'s answer for a member whose verdict just stopped meeting the
#: rule: it STAYS on the roster with its warning (no event, no card).
LAPSED = "LAPSED"

#: How a change is CLASSIFIED, stored on its event row (`kind`) when it is
#: written, so the card and the dashboard read what was decided then --
#: never a re-reading of today's verdict. An automatic change is only ever
#: PROMOTED now; MANUAL is the owner's removal or add-back (`actor` says
#: who). DEMOTED and QUIET are HISTORY: rows written before permanent
#: membership (QUIET read through `legacy_quiet` when `kind` is NULL).
KIND_PROMOTED, KIND_DEMOTED, KIND_QUIET = "promoted", "demoted", "quiet"
KIND_MANUAL = "manual"

#: The events the Home card may announce: every ADDED, and a REMOVED only
#: when the owner made it. An automatic removal pending from before
#: permanent membership is never carded (the retired demoted / went-quiet
#: announcements) -- it stays in the change log, unannounced.
ANNOUNCED_SQL = f"(change='{ADDED}' OR kind='{KIND_MANUAL}')"

#: Who a dashboard action is recorded as (the dashboard's own convention).
BY_DASHBOARD = "dashboard"

#: Manually removed wallets the Good page lists for "Add back".
REMOVED_LIST_MAX = 200

#: A member's stored warning, the roster columns `warnings` reads. Every
#: reader that hands `warnings` a row selects all four: a reader without
#: `lapsed_basis` printed "since <the add-back>" for a wallet whose start
#: under the rule nobody saw (the review).
LAPSE_COLS = ("lapsed_at", "lapsed_label", "lapsed_why", "lapsed_basis")
#: `lapsed_basis` of a wallet added back already under the rule.
LAPSED_ADDED_BACK = "added_back"

#: Removed by the OWNER and not added back, as SQL over alias `v`. Every
#: automatic list that is "not on the roster" reads it too: a removed
#: wallet is off the roster, so it became a promising wallet again --
#: Helius pages spent deepening a wallet the owner turned down -- and
#: Worth watching recommended it (the review).
REMOVED_SQL = ("EXISTS (SELECT 1 FROM wallet_roster_manual m0 WHERE "
               "m0.chain = v.chain AND m0.wallet = v.wallet AND m0.removed=1)")

#: What `remove` / `restore` answer when the store did not: `unavailable`
#: makes the route a 503 -- a refusal (409) is the wallet's state, this is
#: ours (the review: a store failure came back as 409).
_STORE_DOWN = {"ok": False, "unavailable": True,
               "reason": "the store did not answer; nothing was changed"}

#: The baseline's states: a re-assessment WAVE is running, the roster has not
#: been BUILDING at this verdict version yet, or LIVE (changes are announced).
WAVE, BUILDING, LIVE = "WAVE", "BUILDING", "LIVE"

#: `schema_meta` keys: the verdict VERSION the roster was last fully built
#: at, and when the last update card was accepted.
BASELINE_KEY = "wallet_roster_baseline"
DIGEST_KEY = "wallet_roster_digest_at"
#: The discovered section's cursor: verdicts first judged AFTER this time
#: and not yet on an accepted card. Moved only when delivery accepted one.
DISCOVERED_KEY = "wallet_roster_discovered_at"

#: Pending changes one update reads. Anything past it waits for the next.
PENDING_MAX = 5000

#: First verdicts one card's discovered section reads. A bulk re-scan can
#: judge thousands in one window: past this the count is a FLOOR ("at
#: least"), never a total.
DISCOVERED_MAX = 1000

#: Wallets the discovered section names (the rest are its count).
DISCOVERED_TOP = 3

#: Where a wallet must have been FOUND to count as discovered
#: (`services.found_from` kinds): a /scan, a Discovery run, a top-traders
#: walk, a winner's early buyers. A wallet judged because an alert or a
#: person's tracking named it was not discovered by anything.
DISCOVERY_KINDS = ("scan", "discovery", "top_traders", "early_buyer")

#: Latest changes the dashboard lists.
RECENT_DEFAULT = 30


def _now() -> int:
    return int(time.time())


def _list(raw) -> list:
    got = engine.decode(raw) if isinstance(raw, str) else raw
    return [str(x) for x in (got or []) if x] if isinstance(got, list) else []


def _rank(state, floor: str) -> bool:
    return (state in _wq.QUALITY_RANK
            and _wq.QUALITY_RANK[state] >= _wq.QUALITY_RANK[floor])


# ------------------------------------------------------------- the rule --

#: The vetoes `judge` applies before any rung, in its order.
VETO_NOT_A_TRADER = "not_a_trader"
VETO_DO_NOT_FOLLOW = "do_not_follow"
VETO_POOR = "poor"
#: A record too fast to copy (`wallet_quality` SCALPER_FAST): never promoted
#: automatically. A member that becomes one is warned, never removed.
VETO_SCALPER = "scalper_fast"
#: A bot's record (`wallet_quality` BOT_LIKE: small fixed gains grinding a
#: high win rate). Never promoted, and a member is REMOVED (below).
VETO_BOT = "bot_like"

#: BOT BEHAVIOUR (owner, 2026-11-04: "eliminate all wallets which have a
#: bot behaviour" -- 5-7% gain wallets at an 80% win rate on Good). The
#: concerns that say a machine made the record, each a veto; unlike every
#: other veto a member carrying one is TAKEN OFF the roster -- the owner's
#: own exception to permanent membership -- recorded as a removal by
#: `BY_BOT_RULE` (Add back still works, and an added-back wallet is never
#: removed again by this).
BOT_CONCERNS = ("SCALPER_FAST", "BOT_LIKE", "HIGH_FREQUENCY")
BY_BOT_RULE = "bot rule"

#: THE GOOD-WALLET FILTERS (owner, 2026-11-12: "I don't need them either"):
#: apes under the size floor, open bags whose losses swamp the realised
#: profit, a wallet that is almost empty now (`wallet_quality`'s
#: SMALL_APES / OPEN_LOSSES / EMPTY_WALLET). Each a veto, and -- like bot
#: behaviour -- a member carrying one is TAKEN OFF, recorded as a removal by
#: `BY_FILTER_RULE` (Add back works; an added-back wallet is never removed
#: by a rule again). The trading-pace filter is bot behaviour (above).
FILTER_CONCERNS = ("SMALL_APES", "OPEN_LOSSES", "EMPTY_WALLET")
BY_FILTER_RULE = "filter rule"
#: Every concern that removes a member, and who the removal is recorded as.
RULE_CONCERNS = {**{c: BY_BOT_RULE for c in BOT_CONCERNS},
                 **{c: BY_FILTER_RULE for c in FILTER_CONCERNS}}

VETO_PACE = "high_frequency"
VETO_SMALL_APES = "small_apes"
VETO_OPEN_LOSSES = "open_losses"
VETO_EMPTY = "empty_wallet"


def bot_behaviour(v: dict | None) -> str | None:
    """The bot concern a STORED verdict row carries, or None. Read whatever
    other veto holds: a bot record with a DO NOT FOLLOW is still a bot."""
    got = _list((v or {}).get("concerns"))
    return next((c for c in BOT_CONCERNS if c in got), None)


def rule_concern(v: dict | None) -> str | None:
    """The first concern on a STORED verdict row that takes a member off
    the roster (bot behaviour or a filter), or None."""
    got = _list((v or {}).get("concerns"))
    return next((c for c in RULE_CONCERNS if c in got), None)


#: `judge`'s word and why for each filter veto -- the rule in words, since
#: the stored row keeps the concern's code (its numbers are on the page).
_FILTER_WORDS = {
    VETO_PACE: ("BOT-LIKE", "trades like a bot: more than "
                f"{_wq.PACE_MAX_TRADES_PER_DAY:.0f} trades a day on the days "
                "it trades"),
    VETO_SMALL_APES: ("SMALL APES", "apes too small: most of its buys under "
                      f"{_wq._fmt_usd(_wq.APE_MIN_EARLY_USD)} (a cap under "
                      f"{_wq._fmt_usd(_wq.APE_EARLY_MCAP_USD)}) or "
                      f"{_wq._fmt_usd(_wq.APE_MIN_LATE_USD)} (above)"),
    VETO_OPEN_LOSSES: ("OPEN LOSSES", "bags it still holds are down "
                       f"{_wq.OPEN_LOSS_SHARE_PCT:.0f}% or more of its "
                       "realised profit"),
    VETO_EMPTY: ("EMPTY WALLET", "holds under "
                 f"{_wq._fmt_usd(_wq.EMPTY_WALLET_USD)} now: no conviction "
                 "left in it"),
}


def veto(v: dict | None) -> str | None:
    """THE veto, ONE rule: which of `judge`'s vetoes holds for a verdict row
    -- not_a_trader (infrastructure or a non-trading wallet), do_not_follow
    (any basis), poor (a POOR concern) -- or None.

    `judge`, `legacy_quiet` and the roster funnel (`services/roster_funnel`)
    all call this. The funnel used to re-derive it (DO_NOT_FOLLOW or POOR,
    and no `not_a_trader`), so its "vetoed" count could drift from the rule
    that decides the roster. `VETO_SQL` is its SQL twin; the tier test holds
    the two together."""
    v = v or {}
    if v.get("follow_basis") == "not_a_trader":
        return VETO_NOT_A_TRADER
    if v.get("follow_state") == "DO_NOT_FOLLOW":
        return VETO_DO_NOT_FOLLOW
    if "POOR" in _list(v.get("concerns")):
        return VETO_POOR
    if "SCALPER_FAST" in _list(v.get("concerns")):
        return VETO_SCALPER
    if "BOT_LIKE" in _list(v.get("concerns")):
        return VETO_BOT
    if "HIGH_FREQUENCY" in _list(v.get("concerns")):
        return VETO_PACE
    if "SMALL_APES" in _list(v.get("concerns")):
        return VETO_SMALL_APES
    if "OPEN_LOSSES" in _list(v.get("concerns")):
        return VETO_OPEN_LOSSES
    if "EMPTY_WALLET" in _list(v.get("concerns")):
        return VETO_EMPTY
    return None


#: The follow basis of a "not yet" DO_NOT_FOLLOW: data too thin to trust,
#: one hit in a tiny sample -- missing history, not a bad record.
NOT_YET_BASIS = "insufficient_evidence"


def hard_veto(v: dict | None) -> str | None:
    """`veto` WITHOUT the "not yet" one: a DO_NOT_FOLLOW whose basis is
    NOT_YET_BASIS is not a hard veto, because a deeper read is exactly what
    answers it (the promising deep read, `wallet_backfill.promising_sql`).
    Still `judge`'s ONE rule -- this only names which of its answers is
    final; `HARD_VETO_SQL` is its SQL twin, and a test holds them together
    (the adversarial review of "more wallets": `promising_sql` wrote the
    vetoes out by hand, so a veto added to `judge` would not reach it)."""
    got = veto(v)
    if (got == VETO_DO_NOT_FOLLOW
            and (v or {}).get("follow_basis") == NOT_YET_BASIS):
        # The "not yet" is not final -- but every veto BEHIND it still is
        # (a thin record that is also a bot, or an empty wallet). Returning
        # None here dropped them all, and `HARD_VETO_SQL` (which ANDs every
        # part) disagreed (2026-11-12, the filters' test).
        return veto({**(v or {}), "follow_state": None})
    return got


#: How a GOOD verdict got there (`judge`'s `route`): trader quality
#: CONSISTENT+, lifetime PROVEN+, or the QUIET route -- a lifetime
#: CONSISTENT+ record whose 90-day form is silence (`quiet_route`).
ROUTE_QUALITY, ROUTE_LIFETIME, ROUTE_QUIET = "quality", "lifetime", "quiet"

#: The labels a DORMANT or quiet good wallet wears, each claiming only what
#: its record holds (the review: "PROVEN DORMANT" went to a lifetime
#: CONSISTENT wallet while a lifetime PROVEN dormant read "LIFETIME PROVEN",
#: and "consistent · quiet" landed on ACTIVE wallets):
#:   * PROVEN DORMANT        the LIFETIME route (lifetime PROVEN+), DORMANT;
#:   * CONSISTENT · DORMANT  the quiet route, DORMANT;
#:   * CONSISTENT · QUIET    the quiet route, activity QUIET (never ACTIVE);
#:   * LIFETIME <word>       either route otherwise (judged on its lifetime).
#: Card and dashboard lower-case them; the owner's page category names
#: ("Good / Proven Dormants") are not these.
LABEL_PROVEN_DORMANT = "PROVEN DORMANT"
LABEL_CONSISTENT_DORMANT = "CONSISTENT · DORMANT"
LABEL_CONSISTENT_QUIET = "CONSISTENT · QUIET"

#: How long the sticky dormancy mark (`wallet_verdicts.dormant_last_at`)
#: keeps an UNREAD 90 days counted as silence after the wallet woke: the
#: form's own window. A wallet dormant inside the last 90 days has no
#: 90-day form to have yet -- only the silence and the wake.
RECENT_DORMANCY_S = 90 * 86400


def recently_dormant(dormant_last_at, at) -> bool:
    """The verdict at `at` (its own `assessed_at`) was DORMANT at some
    assessment inside the form's window (`RECENT_DORMANCY_S`). Stored
    columns only, so `judge` stays a function of the row. Either missing is
    False: unknown is not claimed as silence."""
    try:
        return (dormant_last_at is not None and at is not None
                and 0 <= int(at) - int(dormant_last_at) <= RECENT_DORMANCY_S)
    except (TypeError, ValueError):
        return False


def is_silent(v: dict | None) -> bool:
    """`silent_form` over one stored verdict row -- the form, the activity,
    the sticky dormancy mark and the time it was assessed."""
    v = v or {}
    return silent_form(v.get("recent_form"), v.get("activity_state"),
                       v.get("dormant_last_at"), v.get("assessed_at"))


def quiet_route(v: dict | None) -> bool:
    """THE QUIET ROUTE (owner, 2026-10-14, decided from the roster funnel's
    counterfactual B): a wallet whose 90-day form is SILENCE (`is_silent`:
    QUIET, or no readable 90 days on a wallet DORMANT now or inside the
    form's window) is judged on its LIFETIME ladder -- lifetime CONSISTENT
    or better qualifies, no positive 90-day form needed. CONSISTENT trader
    quality needs a POSITIVE 90-day form, and a wallet with no recent
    closes has none, so before this every good wallet that went quiet fell
    off the roster and a proven dormant -- the wallet this product exists
    to catch waking up -- could never be on it. Silence only: a WEAK or
    FLAT quarter is a record and never qualifies. Vetoes are `judge`'s and
    apply first; a lucky one-trade record is capped below CONSISTENT on
    both ladders, so it never gets here.

    So a good wallet that LEAVES while silent and unvetoed has had its
    lifetime fall: `judge` names the lifetime, and the card says demoted."""
    v = v or {}
    return is_silent(v) and _rank(v.get("lifetime_quality"), "CONSISTENT")


def judge(v: dict | None, *, quiet: bool = True) -> dict:
    """{state: GOOD | NOT_GOOD | UNKNOWN, label, why, route} for one STORED
    verdict row. `label` is the quality word a card prints (the verdict's
    own vocabulary); `why` one short reason, never invented; `route` how a
    GOOD verdict got there (ROUTE_*), None otherwise.

    GOOD = trader quality CONSISTENT+ OR lifetime PROVEN+ OR the quiet
    route (`quiet_route`), after the vetoes (`veto`). `quiet=False` turns
    the quiet route off for the roster funnel's counterfactual only
    (`services/roster_funnel.py`); every real caller passes nothing."""
    v = v or {}
    tq, lq = v.get("trader_quality"), v.get("lifetime_quality")
    if not tq and not lq:
        return {"state": UNKNOWN, "label": None, "why": "not assessed yet",
                "route": None}
    concerns = _list(v.get("concerns"))
    follow_why = v.get("follow_why")
    vetoed = veto(v)
    if vetoed == VETO_NOT_A_TRADER:
        return {"state": NOT_GOOD, "label": "NOT A TRADER", "route": None,
                "why": follow_why or "infrastructure or a non-trading wallet"}
    if vetoed == VETO_DO_NOT_FOLLOW:
        if v.get("follow_basis") == NOT_YET_BASIS:
            # Thin data, worded "not yet": missing history is not a bad
            # record, and the card must not say it is one.
            label = "NOT YET"
        else:
            label = next((c for c in _wq.DO_NOT_FOLLOW_CONCERNS
                          if c in concerns), "DO NOT FOLLOW")
        return {"state": NOT_GOOD, "label": label, "route": None,
                "why": follow_why or "do not follow"}
    if vetoed == VETO_POOR:
        return {"state": NOT_GOOD, "label": "POOR", "route": None,
                "why": follow_why or "a poor record"}
    if vetoed == VETO_SCALPER:
        return {"state": NOT_GOOD, "label": "SCALPER", "route": None,
                "why": "trades too fast to copy: median hold under "
                       f"{_wq.SCALPER_HOLD_S // 60} minutes"}
    if vetoed == VETO_BOT:
        return {"state": NOT_GOOD, "label": "BOT-LIKE", "route": None,
                "why": "bot-like record: half its winning trades made under "
                       f"+{_wq.BOT_MEDIAN_WIN_PCT:.0f}%"}
    if vetoed in _FILTER_WORDS:
        label, why = _FILTER_WORDS[vetoed]
        return {"state": NOT_GOOD, "label": label, "route": None, "why": why}
    if _rank(tq, "CONSISTENT"):
        return {"state": GOOD, "label": tq, "route": ROUTE_QUALITY,
                "why": v.get("why") or follow_why or f"trader quality {tq}"}
    form = v.get("recent_form")
    act = v.get("activity_state")
    if _rank(lq, "PROVEN"):
        bits = [f"lifetime {lq}"
                + (f", recent form {form}" if form else "")]
        if v.get("why"):
            bits.append(v["why"])
        return {"state": GOOD, "route": ROUTE_LIFETIME,
                "label": (LABEL_PROVEN_DORMANT if act == "DORMANT"
                          else f"LIFETIME {lq}"),
                "why": "; ".join(bits)}
    if quiet and quiet_route(v):
        # The reason names the LIFETIME record it is judged on and the
        # silence that put it there -- never a recent form it does not have.
        how = ("dormant" if act == "DORMANT" else "quiet" if act == "QUIET"
               else "few recent closes" if form != "UNKNOWN"
               else "woke from dormancy" if act in ("ACTIVE", "RECENT")
               else "lately dormant")
        bits = [f"lifetime {lq} record, {how} (recent form {form})"]
        if v.get("why"):
            bits.append(v["why"])
        return {"state": GOOD, "route": ROUTE_QUIET,
                "label": (LABEL_CONSISTENT_DORMANT if act == "DORMANT"
                          else LABEL_CONSISTENT_QUIET if act == "QUIET"
                          else f"LIFETIME {lq}"),
                "why": "; ".join(bits)}
    if lq and is_silent(v) and not _rank(lq, "CONSISTENT"):
        # Silent and unvetoed yet not good: silence keeps a CONSISTENT+
        # lifetime good, so the LIFETIME is what fell -- a demotion by
        # record, said as one (the review of the quiet route: these were
        # announced as "went quiet", a removal by silence they are not).
        # The word is the LIFETIME's -- what fell -- so a card line too
        # narrow for the reason still says it ("now lifetime promising");
        # a silent wallet's trader quality is capped by the form it lacks.
        return {"state": NOT_GOOD, "label": f"LIFETIME {lq}",
                "route": None,
                "why": (f"lifetime {lq}, under CONSISTENT, "
                        + ("recent form unread" if form == "UNKNOWN"
                           else "no recent form"))}
    return {"state": NOT_GOOD, "label": tq or f"LIFETIME {lq}", "route": None,
            "why": follow_why or (f"trader quality {tq} — CONSISTENT or "
                                  f"better is the line" if tq else
                                  f"lifetime {lq}, below PROVEN")}


def is_good(v: dict | None) -> tuple[bool, str]:
    """(good?, why) -- THE definition of a good wallet. Unknown is False
    here and is still not bad: `observe` leaves the roster alone for it."""
    j = judge(v)
    return j["state"] == GOOD, j["why"]


def legacy_quiet(v: dict | None) -> bool:
    """How a REMOVED event stored WITHOUT a classification (`kind` NULL --
    written before the column, by the `.429` rules) is read, from the
    wallet's current stored verdict `v`: quiet (💤) when its form is silence
    (`is_silent`) and no veto holds it, and it is either not good or good BY
    the quiet route. That is what `.429` announced as "went quiet" plus the
    wallets the quiet route has since taken back -- so a pending or
    announced 💤 is never re-labelled "now promising · was consistent" (the
    review: the wave re-adds such a wallet silently while the card called
    it demoted). Never for a vetoed wallet (a verdict, not silence), a WEAK
    / FLAT quarter (a record), a wallet good by its trader quality or its
    lifetime PROVEN record (good under `.429` too, so never removed by
    silence), or a row without form and activity -- unknown is not quiet.

    NEW removals never come here: `observe` stores `kind`, and every one is
    demoted (`judge` names the lifetime that fell)."""
    v = v or {}
    if veto(v) or not is_silent(v):
        return False
    return judge(v)["route"] in (None, ROUTE_QUIET)


def silent_form(form: str | None, activity: str | None,
                dormant_last_at=None, at=None) -> bool:
    """The 90-day form is SILENCE, not a record: QUIET (fewer than
    FORM_MIN_POSITIONS closes in 90 days), or an UNREAD 90 days (UNKNOWN)
    on a wallet that is DORMANT now OR was at an assessment inside the
    form's window (`recently_dormant`, the sticky `dormant_last_at` against
    the verdict's `assessed_at`). The second half used to read the CURRENT
    activity only, so a proven dormant whose 90 days were unread lost its
    place the moment it woke -- one trade turned DORMANT into ACTIVE before
    any 90-day form existed (the review). A WEAK or FLAT quarter is a
    record and never silence; a real 90-day form decides on its own. The
    ONE rule for the quiet route (`quiet_route`, so `judge`), the demoted
    reason, `legacy_quiet` and the roster funnel's dormancy section."""
    if form == "QUIET":
        return True
    return form == "UNKNOWN" and (activity == "DORMANT"
                                  or recently_dormant(dormant_last_at, at))


# ------------------------------------------------------- worth watching --
#
# THE SECOND TIER (owner, 2026-10-10: "out of 2.4k wallets from discovery it
# shows only one? earlier it was showing 50 ish"). The roster above is strict
# -- 3 CONSISTENT and 4 PROVEN of 2,649 judged wallets on production -- and
# .406 took away the MEASURED-based "Who is good" table the owner had been
# reading, so the Good wallets page fell from ~50 rows to one. WORTH WATCHING
# gives those wallets back WITHOUT a second meaning of good: it is never
# announced, never on the roster, never counted as good anywhere.
#
#   * evidence MEASURED or better (the ranking gate: enough graded positions
#     that the record is a record), AND
#   * a POSITIVE stored realised P&L (unknown is not a profit), AND
#   * not vetoed -- the SAME vetoes `judge` applies: DO_NOT_FOLLOW on any
#     basis, a POOR concern, infrastructure (`follow_basis` not_a_trader),
#   * and not already on the roster (the tiers never overlap).
#
# SQL over the STORED verdict columns, alias `v`, because the lists and
# their counts are one indexed read each; `test_worth_watching_...` holds
# its vetoes to `judge`'s, so the two cannot drift apart. The rungs `judge`
# promotes on (trader / lifetime / the quiet route) have NO SQL twin, on
# purpose: the tier excludes the roster ROW (`ON_ROSTER_SQL`), so a wallet
# good by any route -- the quiet route included -- is never worth watching,
# and a route added to `judge` needs no second copy here.

#: The veto `judge` applies before any rung, as SQL. NULL-safe: a verdict
#: with no follow verdict or no concerns is not vetoed by its absence.
#: Built from ONE set of parts with `HARD_VETO_SQL`, so a veto added to
#: `veto` is added once here and reaches both.
_NOT_A_TRADER_SQL = "COALESCE(v.follow_basis, '') <> 'not_a_trader'"
_NOT_POOR_SQL = ("COALESCE(CAST(v.concerns AS TEXT), '') "
                 "NOT LIKE '%\"POOR\"%'")
_NOT_SCALPER_SQL = ("COALESCE(CAST(v.concerns AS TEXT), '') "
                    "NOT LIKE '%\"SCALPER_FAST\"%'")
_NOT_BOT_SQL = ("COALESCE(CAST(v.concerns AS TEXT), '') "
                "NOT LIKE '%\"BOT_LIKE\"%'")
#: The owner's filters (2026-11-12), one NOT LIKE each -- `veto`'s order.
_NOT_FILTERED_SQL = " AND ".join(
    f"COALESCE(CAST(v.concerns AS TEXT), '') NOT LIKE '%\"{c}\"%'"
    for c in ("HIGH_FREQUENCY",) + FILTER_CONCERNS)


def veto_sql(*, not_yet: bool = True) -> str:
    """`veto` as SQL over alias `v` (True = no veto holds). `not_yet=False`
    is `hard_veto`'s twin: a DO_NOT_FOLLOW on NOT_YET_BASIS does not veto."""
    dnf = ("COALESCE(v.follow_state, '') <> 'DO_NOT_FOLLOW'" if not_yet else
           "NOT (COALESCE(v.follow_state, '') = 'DO_NOT_FOLLOW' AND "
           f"COALESCE(v.follow_basis, '') <> '{NOT_YET_BASIS}')")
    return (f"{dnf} AND {_NOT_A_TRADER_SQL} AND {_NOT_POOR_SQL} "
            f"AND {_NOT_SCALPER_SQL} AND {_NOT_BOT_SQL} "
            f"AND {_NOT_FILTERED_SQL}")


VETO_SQL = veto_sql()
#: `hard_veto` as SQL: what the promising deep read excludes.
HARD_VETO_SQL = veto_sql(not_yet=False)

#: On the roster, as SQL over alias `v` (the roster ROW, never a re-reading).
ON_ROSTER_SQL = ("EXISTS (SELECT 1 FROM wallet_roster r0 WHERE "
                 "r0.chain = v.chain AND r0.wallet = v.wallet)")

#: The evidence floor of the worth-watching tier.
WATCH_FLOOR = "MEASURED"


def watch_sql() -> tuple[str, list]:
    """(where, args): worth watching, over the stored verdicts aliased `v`."""
    rungs = list(_wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[WATCH_FLOOR]:])
    return (f"v.evidence_state IN ({','.join('?' * len(rungs))}) "
            f"AND v.realised_usd > 0 AND {VETO_SQL} "
            f"AND NOT {ON_ROSTER_SQL} AND NOT {REMOVED_SQL}", rungs)


def watch_why(v: dict) -> str:
    """Why a wallet is worth watching, in the stored verdict's own words:
    its evidence rung, its realised P&L and its trader quality."""
    bits = [f"{v.get('evidence_state')} evidence"]
    if v.get("realised_usd") is not None:
        # A partly priced record sums only the sells it could price (review):
        # say so rather than present it as the wallet's realised P&L.
        part = (v.get("realised_state") or "") == "partial"
        bits.append(f"{_wq._fmt_usd(float(v['realised_usd']))} realised"
                    + (" on the sells it could price" if part else ""))
    if v.get("trader_quality"):
        bits.append(f"trader {v['trader_quality']}")
    return " · ".join(bits)


# ------------------------------------------------------------ baseline --

#: An older-version verdict the sweep will reach: a registry wallet with a
#: recorded trade (`wallet_evaluator.sweep_verdicts`' own predicate). One
#: it can never reach must not hold the roster silent for ever.
_WAVE_SQL = ("FROM wallet_verdicts v WHERE v.quality_version < ? "
             "AND EXISTS (SELECT 1 FROM wallets w WHERE w.chain=v.chain "
             "AND w.address=v.wallet) "
             "AND EXISTS (SELECT 1 FROM trades t WHERE t.chain=v.chain "
             "AND t.wallet=v.wallet)")


def _meta(key: str):
    return engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                         (key,), default=None)


@safe(None)
def _set_meta(key: str, value: str, now: int) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at", (key, value, int(now)), write=True)


@safe({"state": BUILDING, "older": None, "built_version": None,
       "built_at": None})
def baseline(count: bool = False) -> dict:
    """Which baseline state holds now (module docstring). `count` adds how
    many reachable verdicts are still on an older version (for /health);
    otherwise one existence read. A store that will not answer is
    BUILDING -- silent -- never LIVE."""
    from data import wallet_verdicts as V
    if count:
        older = int(engine.scalar(f"SELECT COUNT(*) AS n {_WAVE_SQL}",
                                  (V.VERSION,), default=0) or 0)
    else:
        older = 1 if engine.one(f"SELECT 1 AS x {_WAVE_SQL} LIMIT 1",
                                (V.VERSION,)) else 0
    raw = str(_meta(BASELINE_KEY) or "")
    ver, _, at = raw.partition(":")
    built_version = int(ver) if ver.isdigit() else None
    built_at = int(at) if at.isdigit() else None
    state = (WAVE if older else
             LIVE if built_version == V.VERSION else BUILDING)
    return {"state": state, "older": older if count else None,
            "built_version": built_version, "built_at": built_at}


def silent_now() -> bool:
    """True while changes must be recorded and NOT announced."""
    return (baseline() or {}).get("state") != LIVE


# ------------------------------------------------------------- writing --

def _event(chain: str, wallet: str, change: str, before, after, why,
           silent: bool, now: int) -> None:
    """An automatic change, CLASSIFIED as it is written: it is only ever a
    promotion now (membership is permanent; removal is the owner's,
    `remove`). Through the store's one writer."""
    from data import repo
    repo.record_roster_event(chain, wallet, change, now, before, after, why,
                             silent, KIND_PROMOTED)


@safe(None)
def observe(chain: str, wallet: str, row: dict | None, *,
            previous: dict | None = None, silent: bool | None = None,
            now: int | None = None) -> str | None:
    """Bring one wallet's roster row in line with its STORED verdict `row`.
    Returns ADDED (promoted), LAPSED (a member that just stopped meeting the
    rule) or None (nothing new).

    NEVER REMOVES (master prompt 6.2): a member whose verdict collapses
    keeps its place and gets the stored warning (`repo.roster_lapse`: since
    when, `judge`'s word and why), cleared once it meets the rule again. A
    wallet the OWNER removed is never re-added here (`repo.roster_join`
    refuses it) -- only `restore` brings it back.

    Compared against the ROSTER TABLE, never the previous verdict;
    `previous` (the verdict this write replaced) only supplies the word an
    ADDED change prints as "before". `silent` None reads the baseline."""
    from data import repo
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    if not ch or not addr:
        return None
    j = judge(row)
    if j["state"] == UNKNOWN:
        return None
    t = int(now or _now())
    if j["state"] == GOOD:
        if repo.roster_join(ch, addr, t, j["label"], j["why"]):
            if silent is None:
                silent = silent_now()
            before = judge(previous)["label"] if previous else None
            _event(ch, addr, ADDED, before, j["label"], j["why"], silent, t)
            return ADDED
        # A member meeting the rule: the word kept current (so a later
        # warning says what it WAS) and any warning cleared. A wallet the
        # owner removed has no row, so this touches nothing.
        repo.roster_meets(ch, addr, t, j["label"], j["why"])
        return None
    # Not good: a member is KEPT, with its warning. One indexed read first,
    # so the thousands of not-good non-members cost no write.
    if not engine.one("SELECT 1 AS x FROM wallet_roster WHERE chain=? AND "
                      "wallet=?", (ch, addr)):
        return None
    if remove_by_rule(ch, addr, row, now=t):
        return REMOVED
    return LAPSED if repo.roster_lapse(ch, addr, t, j["label"],
                                       j["why"]) else None


#: The removal note per rule concern: what the Good page's removed list and
#: the change log say.
_RULE_NOTES = {
    "BOT_LIKE": ("bot behaviour: half its winning trades made under "
                 f"+{_wq.BOT_MEDIAN_WIN_PCT:.0f}%"),
    "SCALPER_FAST": ("bot behaviour: median hold under "
                     f"{_wq.SCALPER_HOLD_S // 60} minutes"),
    "HIGH_FREQUENCY": ("bot behaviour: more than "
                       f"{_wq.PACE_MAX_TRADES_PER_DAY:.0f} trades a day on "
                       "the days it trades"),
    "SMALL_APES": _FILTER_WORDS[VETO_SMALL_APES][1],
    "OPEN_LOSSES": _FILTER_WORDS[VETO_OPEN_LOSSES][1],
    "EMPTY_WALLET": _FILTER_WORDS[VETO_EMPTY][1],
}


def remove_by_rule(chain: str, wallet: str, row: dict | None, *,
                   now: int | None = None) -> bool:
    """BOT BEHAVIOUR (owner, 2026-11-04) and THE FILTERS (2026-11-12): take a
    MEMBER whose stored verdict carries a `RULE_CONCERNS` concern off the
    roster, as a removal by its rule (`BY_BOT_RULE` / `BY_FILTER_RULE`)
    through the owner's own transaction (`repo.roster_remove_manually`:
    the row it took is kept, the rule never re-adds it, Add back works).
    SILENT: a cleanup the owner ordered, not news for the Home card. Never
    a wallet the owner ADDED BACK -- that was the owner's answer to the
    rule. True when it removed one."""
    from data import repo
    code = rule_concern(row)
    if not code:
        return False
    if engine.one("SELECT 1 AS x FROM wallet_roster_manual WHERE chain=? "
                  "AND wallet=? AND removed=0 AND restored_at IS NOT NULL",
                  (chain, wallet)):
        return False
    got = repo.roster_remove_manually(chain, wallet, int(now or _now()),
                                      RULE_CONCERNS[code], _RULE_NOTES[code],
                                      silent=True)
    return bool(got and got.get("removed"))


#: The name it had while bot behaviour was the only rule.
remove_bot = remove_by_rule


#: Every column `judge` reads. `activity_state` is the quiet route's
#: DORMANT half: without it the build would judge a dormant wallet with an
#: unread 90 days not good and take it off the roster the sweep put it on;
#: `dormant_last_at` + `assessed_at` keep one that just woke there
#: (`recently_dormant`).
_VERDICT_COLS = ("chain, wallet, trader_quality, lifetime_quality, "
                 "recent_form, activity_state, dormant_last_at, assessed_at, "
                 "follow_state, follow_basis, follow_why, concerns, why")


@safe({"ok": False, "why": "the store did not answer"})
def build(now: int | None = None) -> dict:
    """The roster's COMPLETE build: every stored verdict judged at once,
    every wallet good by the rule PROMOTED (recorded SILENT) unless the
    owner removed it by hand, every member's warning brought up to date,
    then the baseline stamped at this verdict VERSION. Stored reads only
    (one read of the verdicts, one of the roster, one of the manual
    removals); writes only the differences.

    NEVER REMOVES (master prompt 6.2): `removed` is always 0 -- a member
    under the rule is `lapsed`, kept with its warning -- except BOT
    BEHAVIOUR and THE FILTERS, the owner's exceptions (`remove_by_rule`,
    `removed_bot` -- every rule removal, filters included). `held_out` counts
    wallets good by the rule that the owner removed (never re-added).
    Refused while a re-assessment wave is running: a build over verdicts
    from two rule versions is not complete."""
    from data import wallet_verdicts as V
    t = int(now or _now())
    b = baseline()
    if b["state"] == WAVE:
        return {"ok": False, "why": "verdicts are still being re-assessed "
                                    "under the current rules"}
    have = {(r["chain"], r["wallet"]): r for r in engine.query(
        "SELECT chain, wallet, label, lapsed_at, lapsed_label, lapsed_why "
        "FROM wallet_roster") or []}
    manual = {(r["chain"], r["wallet"]) for r in engine.query(
        "SELECT chain, wallet FROM wallet_roster_manual WHERE removed=1")
        or []}
    out = {"ok": True, "added": 0, "removed": 0, "kept": 0, "lapsed": 0,
           "held_out": 0, "unknown": 0, "removed_bot": 0}
    for v in engine.query(f"SELECT {_VERDICT_COLS} FROM wallet_verdicts") or []:
        j = judge(v)
        key = (v["chain"], v["wallet"])
        if j["state"] == UNKNOWN:
            out["unknown"] += 1
        elif j["state"] == GOOD and key not in have:
            if key in manual:
                out["held_out"] += 1
                # Never re-added (roster_join refuses it); observe only
                # ends the warning its removal kept (repo.roster_meets).
                observe(v["chain"], v["wallet"], v, silent=True, now=t)
            elif observe(v["chain"], v["wallet"], v, silent=True,
                         now=t) == ADDED:
                out["added"] += 1
        elif j["state"] == GOOD:
            out["kept"] += 1
            m = have[key]
            if m.get("label") != j["label"] or m.get("lapsed_at") is not None:
                observe(v["chain"], v["wallet"], v, silent=True, now=t)
        elif key in have and remove_by_rule(v["chain"], v["wallet"], v,
                                            now=t):
            # The owner's exceptions to permanent membership: bot behaviour
            # and the filters (2026-11-12).
            out["removed_bot"] += 1
        elif key in have:
            # Kept, with its warning -- written only when it changed.
            out["kept"] += 1
            out["lapsed"] += 1
            m = have[key]
            why = str(j["why"])[:300] if j["why"] else None
            if (m.get("lapsed_at") is None or m.get("lapsed_label")
                    != j["label"] or m.get("lapsed_why") != why):
                observe(v["chain"], v["wallet"], v, silent=True, now=t)
    _set_meta(BASELINE_KEY, f"{V.VERSION}:{t}", t)
    # A roster starting from nothing (a fresh store) starts its discovered
    # count here too: the build announces no wallet already good, and the
    # first card must not call every verdict on the volume "new". A store
    # that already had a cursor keeps it.
    if not str(_meta(DISCOVERED_KEY) or "").isdigit():
        _set_meta(DISCOVERED_KEY, str(t), t)
    out["version"] = V.VERSION
    return out


# --------------------------------------------------------------- update --

def interval_s() -> int:
    """`ROSTER_DIGEST_MIN` in seconds, read at CALL time (a /set must take
    effect without a restart)."""
    return max(1, int(getattr(config, "ROSTER_DIGEST_MIN", 60) or 60)) * 60


@safe(None)
def last_digest_at() -> int | None:
    raw = str(_meta(DIGEST_KEY) or "")
    return int(raw) if raw.isdigit() else None


@safe(list)
def pending(limit: int = PENDING_MAX) -> list[dict]:
    """Unannounced, non-silent changes the card may announce
    (`ANNOUNCED_SQL`: promotions and the owner's manual changes), oldest
    first. An automatic removal left pending from before permanent
    membership is never read here: those announcements are retired."""
    return engine.query(
        "SELECT id, chain, wallet, change, ts, before_label, after_label, "
        "why, kind, actor FROM wallet_roster_events WHERE announced_at IS NULL "
        f"AND silent=0 AND {ANNOUNCED_SQL} ORDER BY id ASC LIMIT ?",
        (int(limit),)) or []


def net(events: list[dict]) -> list[dict]:
    """The window's NET changes, one per wallet. A wallet whose membership
    is the same at the end of the window as at its start -- added then
    removed, or removed then re-added -- said nothing and is dropped.
    Otherwise its change is the last one, with the word it had BEFORE the
    window and the word it has now."""
    by: dict = {}
    for e in sorted(events or [], key=lambda x: int(x["id"])):
        by.setdefault((e["chain"], e["wallet"]), []).append(e)
    out = []
    for (chain, wallet), evs in by.items():
        was_in = evs[0]["change"] == REMOVED
        now_in = evs[-1]["change"] == ADDED
        if was_in == now_in:
            continue
        last = evs[-1]
        out.append({"chain": chain, "wallet": wallet,
                    "change": last["change"], "at": int(last["ts"]),
                    "before": evs[0].get("before_label"),
                    "after": last.get("after_label"),
                    "why": last.get("why"), "kind": last.get("kind"),
                    "actor": last.get("actor")})
    return out


def against_roster(changes: list[dict]) -> list[dict] | None:
    """The netted changes the roster STILL agrees with: an ADDED whose
    wallet is on the roster now, a REMOVED whose wallet is not. A pending
    removal whose wallet came back by a SILENT change -- a rules wave, the
    build -- is no news any more: carded, it named a good wallet "demoted"
    (the review: a pre-deploy 💤 read "now promising · was consistent"
    while the wave re-added it silently). One read per chain per 500. None
    when the roster could not be read: the caller then cards the changes
    as they are rather than inventing a membership."""
    by: dict = {}
    for c in changes:
        by.setdefault(c["chain"], []).append(c["wallet"])
    on: set = set()
    try:
        for ch, ws in by.items():
            ws = list(dict.fromkeys(ws))
            for i in range(0, len(ws), 500):
                part = ws[i:i + 500]
                rows = engine.query(
                    f"SELECT wallet FROM wallet_roster WHERE chain=? AND "
                    f"wallet IN ({','.join('?' for _ in part)})", (ch, *part))
                if rows is None:
                    return None
                on |= {(ch, r["wallet"]) for r in rows}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster against]", type(e).__name__, str(e)[:100])
        return None
    return [c for c in changes
            if (c["change"] == ADDED) == ((c["chain"], c["wallet"]) in on)]


#: The 90-day forms a member meeting the rule is warned about: a record
#: turning, said before it costs the wallet the rule (never QUIET -- silence
#: is not a weak record -- and never an unread form).
WEAK_FORMS = ("WEAK", "FLAT")


def warnings(m: dict | None) -> list[dict]:
    """A member's warnings, ONE reading for the Good table and the wallet
    page, from STORED columns only -- the roster row's lapse and the
    verdict's 90-day form (`recent_form`, joined by the caller):
      * {"kind": "lapsed", "text": "no longer meets the rule", "since",
         "label", "why"} while its verdict is under the rule (since the
         first pass that found it so; `judge`'s word and why);
      * {"kind": "form", "text": "recent form weak" | "recent form flat"}
         for a member still meeting the rule in a weak quarter (a lifetime
         PROVEN wallet, say) -- not beside a lapse, whose why says more.
    Nothing is invented: no lapse stored, no lapse warning; an unread form,
    no form warning. Membership is not touched by any of it."""
    m = m or {}
    if m.get("lapsed_at") is not None:
        if m.get("lapsed_basis") == LAPSED_ADDED_BACK:
            # Added back already under the rule: WHEN it fell under is not
            # known, so no "since" -- the add-back is not its start (the
            # review). `at` is when it was found so.
            return [{"kind": "lapsed", "text": "under the rule when added back",
                     "since": None, "at": int(m["lapsed_at"]),
                     "label": m.get("lapsed_label"),
                     "why": m.get("lapsed_why")}]
        return [{"kind": "lapsed", "text": "no longer meets the rule",
                 "since": int(m["lapsed_at"]), "at": int(m["lapsed_at"]),
                 "label": m.get("lapsed_label"), "why": m.get("lapsed_why")}]
    form = str(m.get("recent_form") or "").upper()
    if form in WEAK_FORMS:
        return [{"kind": "form", "text": f"recent form {form.lower()}",
                 "since": None, "label": form, "why": None}]
    return []


def warning_text(warns) -> str | None:
    """`warnings` as ONE flat sentence for a file's cell or a hover line:
    "no longer meets the rule since 2026-10-04 (UTC): <why>". None when
    there is none -- an empty cell, never "ok"."""
    out = []
    for w in warns or []:
        if not isinstance(w, dict):
            continue
        since = w.get("since")
        day = (time.strftime("%Y-%m-%d", time.gmtime(int(since))) + " (UTC)"
               if since else None)
        out.append(f"{w.get('text') or ''}"
                   + (f" since {day}" if day else "")
                   + (f": {w['why']}" if w.get("why") else ""))
    return "; ".join(x for x in out if x) or None


@safe(None)
def manual_of(chain: str, wallet: str) -> dict | None:
    """The owner's manual-removal row for one wallet ({} when it has none),
    None when the read failed."""
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    row = engine.one(
        "SELECT removed, removed_at, removed_by, removed_note, restored_at, "
        "restored_by, restored_note, label, reason, entered_at "
        "FROM wallet_roster_manual WHERE chain=? AND wallet=?", (ch, addr))
    if not row:
        return {}
    out = dict(row)
    out["removed"] = bool(int(out.get("removed") or 0))
    return out


@safe(None)
def membership(chain: str, wallet: str) -> dict | None:
    """ONE wallet's roster row, for its page header: {"good": True, "label",
    "reason", "since", "warnings"} on the roster (`warnings`: a member
    under the rule is still a member, said beside it), {"good": False,
    "removed": {at, by, note, label} | None} off it -- `removed` when the
    OWNER took it off (the page then offers "Add back") -- None when the
    read raised. Read, never judged: the TABLE is what "good" means on
    every surface, so the page header says what the Good wallets tab says.
    A caller shows the trader-quality word when this is not GOOD -- never
    "not good", which a failed or empty read could not support."""
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    row = engine.one(
        "SELECT r.label AS label, r.reason AS reason, r.entered_at AS "
        "entered_at, r.lapsed_at AS lapsed_at, r.lapsed_label AS lapsed_label, "
        "r.lapsed_why AS lapsed_why, r.lapsed_basis AS lapsed_basis, "
        "v.recent_form AS recent_form "
        "FROM wallet_roster r LEFT JOIN wallet_verdicts v ON v.chain = r.chain "
        "AND v.wallet = r.wallet WHERE r.chain=? AND r.wallet=?", (ch, addr))
    if not row:
        man = manual_of(ch, addr)
        removed = None
        if man and man.get("removed"):
            removed = {"at": man.get("removed_at"), "by": man.get("removed_by"),
                       "note": man.get("removed_note"),
                       "label": man.get("label")}
        return {"good": False, "label": None, "reason": None,
                "removed": removed,
                # None when the manual table did not answer: the page then
                # offers neither action rather than guess.
                "removed_known": man is not None}
    return {"good": True, "label": row.get("label"),
            "reason": row.get("reason"), "since": row.get("entered_at"),
            "warnings": warnings(row)}


def _verdict_of(chain: str, wallet: str) -> dict | None:
    """The wallet's STORED verdict row (`V.for_alert`, one indexed read), or
    None when it has none or the read failed -- unknown, never not good."""
    try:
        from data import wallet_verdicts as V
        return (V.for_alert(chain, [wallet]) or {}).get(wallet)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster verdict]", type(e).__name__, str(e)[:100])
        return None


def _known_chain(chain: str) -> bool:
    """One of the five chains (`audit.chains.BY_KEY`) -- a typed chain is
    never stored as a manual action."""
    from audit import chains as _chains
    return chain in _chains.BY_KEY


@safe(_STORE_DOWN)
def remove(chain: str, wallet: str, *, by: str | None = BY_DASHBOARD,
           note: str | None = None, now: int | None = None) -> dict:
    """The owner's MANUAL "Remove from Good Wallets" (master prompt 6.2):
    the ONE implementation the dashboard's buttons call. Through
    `repo.roster_remove_manually` -- one transaction: the roster row goes,
    the manual row records who / when / note (and keeps the row it took),
    a REMOVED event (kind manual) is the change log and the Home card's
    entry. Persists across every scan and recalculation: `observe` and
    `build` never re-add the wallet; only `restore` does. Its history,
    discovery records, verdict and trades stay."""
    from data import repo
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    if not ch or not addr or not _known_chain(ch):
        return {"ok": False, "reason": "unknown chain or address"}
    t = int(now or _now())
    got = repo.roster_remove_manually(ch, addr, t, by, note)
    if got is None:
        return dict(_STORE_DOWN)
    if not got.get("removed"):
        man = manual_of(ch, addr) or {}
        return {"ok": False, "reason": (
            "already removed from Good Wallets" if man.get("removed")
            else "not on the Good Wallets roster")}
    return {"ok": True, "chain": ch, "wallet": addr, "removed_at": t,
            "label": got.get("label"), "by": by}


@safe(_STORE_DOWN)
def restore(chain: str, wallet: str, *, by: str | None = BY_DASHBOARD,
            note: str | None = None, now: int | None = None) -> dict:
    """The owner's explicit "Add back to Good Wallets": only a wallet the
    owner REMOVED. Judged NOW from its stored verdict: good -> its current
    word and reason; under the rule -> the word it had, with its warning
    from the start -- since the warning the removal kept, or "under the
    rule when added back" with no start date when none was kept (the
    review: "since <now>" for a wallet ten days under it); no verdict ->
    the word it had and no warning (unknown is not bad). An ADDED event
    (kind manual) is written, and the card says "added back"."""
    from data import repo
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    if not ch or not addr or not _known_chain(ch):
        return {"ok": False, "reason": "unknown chain or address"}
    t = int(now or _now())
    j = judge(_verdict_of(ch, addr))
    label = reason = lapsed = None
    if j["state"] == GOOD:
        label, reason = j["label"], j["why"]
    elif j["state"] == NOT_GOOD:
        lapsed = {"label": j["label"], "why": j["why"]}
    got = repo.roster_restore_manually(ch, addr, t, by, note, label=label,
                                       reason=reason, lapsed=lapsed)
    if got is None:
        return dict(_STORE_DOWN)
    if not got.get("restored"):
        return {"ok": False, "reason": (
            "already on the Good Wallets roster" if good_member(ch, addr)
            else "only a wallet removed by hand can be added back; "
                 "the rule adds the others")}
    return {"ok": True, "chain": ch, "wallet": addr, "restored_at": t,
            "label": got.get("label"), "by": by,
            "meets_rule": j["state"] == GOOD if j["state"] != UNKNOWN else None,
            # The warning the row was written with, in `warnings`' words.
            "warnings": warnings({"lapsed_at": got.get("lapsed_at"),
                                  "lapsed_basis": got.get("lapsed_basis"),
                                  "lapsed_label": (lapsed or {}).get("label"),
                                  "lapsed_why": (lapsed or {}).get("why")})}


@safe(None)
def good_member(chain: str, wallet: str) -> bool | None:
    ch = (chain or "").strip().lower()
    return bool(engine.one("SELECT 1 AS x FROM wallet_roster WHERE chain=? "
                           "AND wallet=?", (ch, norm_address(ch, wallet))))


@safe(None)
def removed_manually(chain: str | None = None,
                     limit: int = REMOVED_LIST_MAX) -> dict | None:
    """The wallets the owner removed and has not added back, newest first,
    each with who / when / note and the word it had, and their nicknames:
    the Good page's "Removed by you" list (its Add back buttons). {rows,
    total}; None when the read failed -- never an empty list."""
    ch = (chain or "").strip().lower() or None
    where, args = ("AND chain=? ", (ch,)) if ch else ("", ())
    total = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM wallet_roster_manual WHERE removed=1 "
        f"{where}", args, default=0) or 0)
    rows = engine.query(
        f"SELECT chain, wallet, removed_at, removed_by, removed_note, label, "
        f"reason, entered_at FROM wallet_roster_manual WHERE removed=1 "
        f"{where}ORDER BY removed_at DESC LIMIT ?",
        (*args, max(1, min(int(limit or REMOVED_LIST_MAX), 500))))
    if rows is None:
        return None
    rows = [dict(r) for r in rows]
    names = _names([r["wallet"] for r in rows])
    for r in rows:
        r["nickname"] = names.get(r["wallet"])
    return {"rows": rows, "total": total}


@safe(None)
def lapsed_count(chain: str | None = None) -> int | None:
    """Members whose verdict no longer meets the rule (kept, warned)."""
    where, args = ("AND chain=?", ((chain or "").lower(),)) if chain else ("", ())
    return int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster WHERE "
                             f"lapsed_at IS NOT NULL {where}", args,
                             default=0) or 0)


@safe(None)
def opened(chain: str, wallet: str, *, now: int | None = None) -> dict:
    """The owner opened a good wallet's page: its "New" badge on Good
    wallets goes (owner, 2026-10-27: "it should last until those wallets
    have been opened and checked. after that auto removal"). The ONE
    implementation the wallet page's call reaches. `changed` is 1 on the
    first open, 0 when not a member or already opened."""
    from data import repo
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    if not ch or not addr or not _known_chain(ch):
        return {"ok": False, "reason": "unknown chain or address"}
    got = repo.roster_opened(ch, addr, int(now or _now()))
    if got is None:
        return dict(_STORE_DOWN)
    return {"ok": True, "changed": int(got)}


def all_opened(chain: str | None = None, *, now: int | None = None) -> dict:
    """"Mark all as seen" on Good wallets: every member still new."""
    from data import repo
    ch = (chain or "").strip().lower() or None
    if ch and not _known_chain(ch):
        return {"ok": False, "reason": "unknown chain"}
    got = repo.roster_all_opened(int(now or _now()), ch)
    if got is None:
        return dict(_STORE_DOWN)
    return {"ok": True, "changed": int(got)}


def unopened_count(chain: str | None = None) -> int | None:
    """Members never opened since they joined -- the page's "N new". None
    when the store did not answer, never 0."""
    from data import repo
    got = repo.roster_unopened((chain or "").strip().lower() or None)
    return None if got is None else int(got)


def good_count(chain: str | None = None) -> int | None:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster "
                                 "WHERE chain=?", ((chain or "").lower(),),
                                 default=0) or 0)
    return int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster",
                             default=0) or 0)


def _names(addrs) -> dict:
    """{address: nickname} from the ONE nickname store; {} if it will not
    answer, so a card is never lost to a name."""
    try:
        from data import nicknames
        return nicknames.many([a for a in addrs if a]) or {}
    except Exception:                                        # noqa: BLE001
        return {}


#: The stored verdict fields a card row carries: the realised P&L, the win
#: rate (lifetime and 90 days) and its sample, and the form and activity
#: the 💤 line and the demotion reason read.
_ROW_FIELDS = ("realised_usd", "realised_state", "graded_positions",
               "win_rate_pct", "win_rate_90d_pct", "graded_90d",
               "recent_form", "activity_state")


def _sources(chain: str, wallets: list) -> dict:
    """{wallet: source} -- where a scan or a play FOUND each wallet, the
    first `found_from` entry of a DISCOVERY kind (plays first, then the
    newest), as structured fields; the card builds the words. A wallet
    found only by an alert or a person's tracking gets no key. Never
    raises: a card is not lost to its provenance."""
    try:
        from services import found_from
        got = found_from.for_wallets(chain, wallets) or {}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster sources]", type(e).__name__, str(e)[:100])
        return {}
    out: dict = {}
    for w, f in got.items():
        e = next((x for x in f.get("entries") or []
                  if x.get("kind") in DISCOVERY_KINDS), None)
        if e:
            # `walk_complete`: a top-traders rank from a PARTIAL walk is
            # within what it read, and the card says so (the Cali review).
            out[w] = {k: e.get(k) for k in ("kind", "label", "symbol",
                                             "token", "rank",
                                             "walk_complete")}
    return out


def _discovery_since() -> int:
    """The discovered cursor. Unset reads 0, which is honest: only this
    release writes `first_assessed_at`, so 0 means "since the column
    existed" and no wallet judged before it is ever counted (its column is
    NULL). A fresh store's `build` seeds it."""
    raw = str(_meta(DISCOVERED_KEY) or "")
    return int(raw) if raw.isdigit() else 0


@safe(None)
def discovered(since: int, until: int) -> dict | None:
    """The card's NEW section: wallets FIRST judged in (since, until] that a
    scan or a play found (`DISCOVERY_KINDS`). ONE read of the verdicts
    (tiered against the roster table and `watch_sql`, best first), then
    `found_from` per chain -- stored reads only, no provider.

    {since, until, total, at_least, good, watch, watch_at_least, top}:
    `at_least` when DISCOVERED_MAX was hit (the total is then a floor);
    `top` the best DISCOVERED_TOP worth watching by realised P&L, each with
    its name, verdict word, record and source. None when a read failed --
    the card then omits the section, never "0 new"."""
    w_sql, w_args = watch_sql()
    cols = ("chain", "wallet", "trader_quality", "lifetime_quality",
            "recent_form", "follow_state", "follow_basis", "follow_why",
            "concerns", "why", "dormant_last_at", "assessed_at",
            *(f for f in _ROW_FIELDS if f != "recent_form"))
    sel = ", ".join(f"v.{c} AS {c}" for c in cols)
    # The CASE's placeholders come BEFORE the WHERE's in the text, so its
    # args go first.
    rows = engine.query(
        f"SELECT {sel}, CASE WHEN r.wallet IS NOT NULL THEN 0 "
        f"WHEN {w_sql} THEN 1 ELSE 2 END AS tier "
        f"FROM wallet_verdicts v LEFT JOIN wallet_roster r "
        f"ON r.chain = v.chain AND r.wallet = v.wallet "
        f"WHERE v.first_assessed_at > ? AND v.first_assessed_at <= ? "
        f"ORDER BY tier, CASE WHEN v.realised_usd IS NULL THEN 1 ELSE 0 END, "
        f"v.realised_usd DESC LIMIT ?",
        (*w_args, int(since), int(until), DISCOVERED_MAX))
    if rows is None:
        return None
    rows = list(rows)
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(r["wallet"])
    src: dict = {}
    for ch, ws in by_chain.items():
        for w, s in _sources(ch, ws).items():
            src[(ch, w)] = s
    kept = [r for r in rows if (r["chain"], r["wallet"]) in src]
    tier = {0: 0, 1: 0, 2: 0}
    for r in kept:
        tier[int(r.get("tier") or 0)] += 1
    hit = len(rows) >= DISCOVERED_MAX
    top = [r for r in kept if int(r.get("tier") or 0) == 1][:DISCOVERED_TOP]
    names = _names([r["wallet"] for r in top])
    return {
        "since": int(since), "until": int(until), "total": len(kept),
        "at_least": hit, "good": tier[0], "watch": tier[1],
        # The tiers are read best first: the watch count is exact unless
        # the limit cut inside it (no not-good row made the read).
        "watch_at_least": hit and not any(int(r.get("tier") or 0) == 2
                                          for r in rows),
        "top": [{"chain": r["chain"], "wallet": r["wallet"],
                 "name": names.get(r["wallet"]),
                 "after": judge(r)["label"],
                 **{f: r.get(f) for f in _ROW_FIELDS},
                 "source": src[(r["chain"], r["wallet"])]} for r in top],
    }


def removed_as(change: dict, v: dict | None) -> str:
    """A REMOVED change's kind for the dashboard's change log: the
    classification STORED on its event (`kind`) -- manual since permanent
    membership, demoted before it -- and, for an event written before the
    column (NULL), `legacy_quiet` over the current verdict, so a 💤 the
    `.429` card announced or left pending stays one."""
    kind = change.get("kind")
    if kind in (KIND_QUIET, KIND_DEMOTED, KIND_MANUAL):
        return kind
    return KIND_QUIET if legacy_quiet(v) else KIND_DEMOTED


def _card_rows(changes: list[dict]) -> tuple[list, list]:
    """The netted changes as the card's two change sections -- added
    (promoted, or added back by the owner: `manual`) and the owner's MANUAL
    removals -- each row with its nickname, its stored record
    (`_ROW_FIELDS`) and, for an added wallet, where it was found. An
    automatic removal never reaches here (`pending` reads
    `ANNOUNCED_SQL`); one that somehow did is left off the card, never
    announced as a demotion. One verdict read per chain, one nickname
    read, `found_from` once per chain for the added."""
    from data import wallet_verdicts as V
    by_chain: dict = {}
    for c in changes:
        by_chain.setdefault(c["chain"], []).append(c["wallet"])
    verdicts: dict = {}
    for ch, ws in by_chain.items():
        for w, v in (V.for_alert(ch, ws) or {}).items():
            verdicts[(ch, w)] = v
    src: dict = {}
    under: dict = {}
    for ch in by_chain:
        ins = [c["wallet"] for c in changes
               if c["chain"] == ch and c["change"] == ADDED]
        for w, s in (_sources(ch, ins) if ins else {}).items():
            src[(ch, w)] = s
        # An added wallet's stored warning NOW: one added back (or promoted
        # and then fallen) under the rule was carded "added back · proven"
        # (the review). A failed read is no warning -- the card then says
        # what the event says, as before.
        try:
            for i in range(0, len(ins), 500):
                part = ins[i:i + 500]
                for r in engine.query(
                        f"SELECT wallet, {', '.join(LAPSE_COLS)} FROM "
                        f"wallet_roster WHERE chain=? AND wallet IN "
                        f"({','.join('?' * len(part))}) AND lapsed_at IS "
                        f"NOT NULL", (ch, *part)) or []:
                    under[(ch, r["wallet"])] = warnings(r)
        except Exception as e:                               # noqa: BLE001
            print("[wallet roster card warnings]", type(e).__name__,
                  str(e)[:100])
    names = _names([c["wallet"] for c in changes])
    added, removed = [], []
    for c in changes:
        key = (c["chain"], c["wallet"])
        v = verdicts.get(key) or {}
        row = {**c, "name": names.get(c["wallet"]),
               "manual": c.get("kind") == KIND_MANUAL,
               **{f: v.get(f) for f in _ROW_FIELDS}}
        if c["change"] == ADDED:
            row["source"] = src.get(key)
            row["under_rule"] = bool(under.get(key))
            added.append(row)
        elif row["manual"]:
            removed.append(row)
    added.sort(key=lambda r: (r["realised_usd"] is None,
                              -(r["realised_usd"] or 0.0)))
    removed.sort(key=lambda r: r["at"])
    return added, removed


@safe(None)
def mark_announced(ids: list, now: int) -> None:
    ids = [int(i) for i in ids or []]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" for _ in part)
        engine.execute(
            f"UPDATE wallet_roster_events SET announced_at=? "
            f"WHERE id IN ({marks}) AND announced_at IS NULL",
            (int(now), *part), write=True)


def prepare(now: int | None = None) -> dict:
    """Everything the update needs from the store, synchronously (the
    caller runs it in a thread): the baseline build when due, the interval
    check, the pending changes netted and split (promoted / removed by the
    owner), the wallets newly judged since the cursor (`discovered`), and
    the card. Sends nothing."""
    from audit import render
    t = int(now or _now())
    b = baseline()
    built = None
    if b["state"] == BUILDING:
        built = build(now=t)
        b = baseline()
    every = interval_s()
    last = last_digest_at()
    if last and t - last < every:
        return {"state": "WAITING", "baseline": b["state"], "built": built,
                "next_at": last + every}
    events = pending()
    # Discoveries are read only on a LIVE roster: while a wave or the first
    # build runs, the count waits (the cursor unmoved) like the changes do.
    since = _discovery_since()
    disc = discovered(since, t) if b["state"] == LIVE else None
    # Discoveries alone are worth a card only when one is worth watching;
    # a count of not-good wallets waits for the next card instead.
    worth = bool(disc and disc.get("watch"))
    if not events and not worth:
        return {"state": "NOTHING", "baseline": b["state"], "built": built}
    ids = [int(e["id"]) for e in events]
    changes = net(events)
    # Netted against the roster as it is NOW: a change a later silent one
    # undid (a rules wave re-adding a wallet a pending event removed) is
    # no news, and carded it named a good wallet demoted.
    still = against_roster(changes)
    if still is not None:
        changes = still
    if not changes and not worth:
        # Every wallet that moved came back inside the window (or since,
        # silently): there is nothing to say, and nothing left to say it
        # about later either.
        mark_announced(ids, t)
        return {"state": "NETTED", "netted": len(ids),
                "baseline": b["state"], "built": built}
    added, removed = _card_rows(changes)
    if not added and not removed and not worth:
        # Nothing the card may say (a change it does not announce): marked
        # said, so it is never read again.
        mark_announced(ids, t)
        return {"state": "NETTED", "netted": len(ids),
                "baseline": b["state"], "built": built}
    if disc:
        # A wallet promoted in this window is named once, as promoted.
        shown = {(r["chain"], r["wallet"]) for r in added}
        disc = {**disc, "top": [r for r in disc.get("top") or []
                                if (r["chain"], r["wallet"]) not in shown]}
    # The card's Dashboard link (CARD SYSTEM v3 meta): the good-wallets
    # page, where every wallet past the card's three is listed -- or, on a
    # card that is ONLY wallets newly judged, the worth-watching list they
    # are on.
    page = "good-wallets" if (added or removed) else "worth-watching"
    # The members kept under the rule are counted apart: "N good now"
    # counted a wallet the card itself had just called under the rule.
    text = render.roster_update_card(added, removed, good=good_count(),
                                     lapsed=lapsed_count(),
                                     dashboard=_dashboard(page),
                                     discovered=disc)
    return {"state": "READY", "baseline": b["state"], "built": built,
            "ids": ids, "added": len(added), "removed": len(removed),
            "discovered": disc.get("total") if disc else None,
            # The cursor moves to THIS read's end, and only once delivery
            # accepted the card that carried its count (`digest_pass`).
            "discovered_until": t if disc is not None else None,
            "netted": len(ids) - len(changes), "text": text,
            # The fact is THIS window's changes; the time makes a retry
            # after a failed send a new delivery rather than "already".
            "event": (f"roster:{ids[0]}-{ids[-1]}:{t}" if ids
                      else f"roster:new:{since}-{t}:{t}")}


def _dashboard(page: str = "good-wallets") -> str | None:
    """The dashboard's good-wallets page (or `page`) for the card's meta
    line, or None without `PUBLIC_URL` -- a link to nowhere is worse than
    none."""
    try:
        import config
        base = (config.PUBLIC_URL or "").rstrip("/")
    except Exception:                                        # noqa: BLE001
        return None
    return f"{base}/admin/{page}" if base else None


#: The last update's outcome, for /health. In memory: a restart forgets the
#: sentence, and the next pass writes it again.
_STATE: dict = {"at": None, "state": None, "why": None, "sent": None}


async def digest_pass(now: int | None = None, *, send=None) -> dict:
    """The wallet-alpha clock's step: at most one Good-wallets update card.

    `send(text, event=, meta=)` delivers it and says whether it was
    `accepted`; by default `wallet_alpha_alerts.roster_update`, the ONE
    services module that dispatches. Store work runs in a thread."""
    t = int(now or _now())
    prep = await asyncio.to_thread(prepare, t)
    if prep.get("state") != "READY":
        if prep.get("state") == "NETTED":
            _STATE.update(at=t, state="NETTED", why=None, sent=None)
        return prep
    if send is None:
        from services import wallet_alpha_alerts as A
        send = A.roster_update
    counts = {k: prep.get(k) for k in ("added", "removed", "discovered")}
    try:
        got = dict(await send(prep["text"], event=prep["event"],
                              meta=dict(counts)) or {})
    except Exception as e:                                   # noqa: BLE001
        got = {"accepted": False, "why": f"{type(e).__name__}: {str(e)[:80]}"}
    out = {k: v for k, v in prep.items() if k != "text"}
    if got.get("accepted"):
        if prep["ids"]:
            await asyncio.to_thread(mark_announced, prep["ids"], t)
        await asyncio.to_thread(_set_meta, DIGEST_KEY, str(t), t)
        if prep.get("discovered_until") is not None:
            # The count the card carried is said: the next card counts from
            # here. A card that was not accepted moves nothing.
            await asyncio.to_thread(_set_meta, DISCOVERED_KEY,
                                    str(prep["discovered_until"]), t)
        _STATE.update(at=t, state="SENT", why=None, sent=counts)
        out["state"] = "SENT"
    else:
        # Kept PENDING: the next pass tries again, and /health says why.
        why = got.get("why") or got.get("state") or "not accepted"
        _STATE.update(at=t, state="PENDING", why=str(why)[:200], sent=None)
        out.update(state="PENDING", why=_STATE["why"])
    out.pop("ids", None)
    return out


# ---------------------------------------------------------------- reads --

@safe({"ok": False, "reason": "the roster could not be read"})
def recent(chain: str | None = None, limit: int = RECENT_DEFAULT) -> dict:
    """The dashboard's read: how many wallets are good now and the latest
    changes. Stored reads only -- no provider, no ledger."""
    ch = (chain or "").strip().lower() or None
    n = max(1, min(int(limit or RECENT_DEFAULT), 100))
    where, args = ("WHERE chain=? ", (ch,)) if ch else ("", ())
    rows = engine.query(
        f"SELECT id, chain, wallet, change, ts, before_label, after_label, "
        f"why, silent, announced_at, kind, actor FROM wallet_roster_events "
        f"{where}ORDER BY ts DESC, id DESC LIMIT ?", (*args, n)) or []
    names = _names([r["wallet"] for r in rows])
    legacy = _legacy_verdicts([r for r in rows if r["change"] == REMOVED
                               and not r.get("kind")])
    b = baseline()
    return {
        "ok": True,
        "good": good_count(ch),
        # Members whose verdict is under the rule today: still members,
        # each with its warning on the list. None when unreadable.
        "lapsed": lapsed_count(ch),
        "baseline": b.get("state"),
        "last_digest_at": last_digest_at(),
        "interval_min": interval_s() // 60,
        # The wallets the OWNER removed (the page's "Add back" list); None
        # when it could not be read -- never "nobody was removed".
        "removed_manually": removed_manually(ch),
        "events": [{"id": int(r["id"]), "chain": r["chain"],
                    "wallet": r["wallet"],
                    "nickname": names.get(r["wallet"]),
                    "change": r["change"], "at": int(r["ts"]),
                    "before": r.get("before_label"),
                    "after": r.get("after_label"), "why": r.get("why"),
                    "silent": bool(r.get("silent")),
                    "kind": r.get("kind"),
                    "manual": r.get("kind") == KIND_MANUAL,
                    "actor": r.get("actor"),
                    # The card's reading (`removed_as`: the stored
                    # classification, or `legacy_quiet` for an older row),
                    # so the page never says "Removed" where the Home group
                    # read "went quiet", nor the other way round.
                    "quiet": (r["change"] == REMOVED and removed_as(
                        r, legacy.get((r["chain"], r["wallet"])))
                        == KIND_QUIET),
                    "announced_at": r.get("announced_at")}
                   for r in rows],
    }


def _legacy_verdicts(rows: list) -> dict:
    """{(chain, wallet): current stored verdict} for the REMOVED rows with
    no stored classification (written before `kind`) -- the only rows
    `legacy_quiet` reads; one verdict read per chain. A failed read is {}:
    the page then says "Removed", which the event is."""
    from data import wallet_verdicts as V
    by: dict = {}
    for r in rows:
        by.setdefault(r["chain"], set()).add(r["wallet"])
    out: dict = {}
    for ch, ws in by.items():
        for w, v in (V.for_alert(ch, list(ws)) or {}).items():
            out[(ch, w)] = v
    return out


@safe({"error": "the roster could not be read"})
def _conviction_status() -> dict | None:
    """The balance-read pass's last result, or None before it ran."""
    try:
        from services import wallet_conviction as _wc
        return _wc.status()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def health(now: int | None = None) -> dict:
    """/health: counts only."""
    t = int(now or _now())
    day = t - 86400
    by = {r["change"]: int(r["n"] or 0) for r in engine.query(
        "SELECT change, COUNT(*) AS n FROM wallet_roster_events "
        "WHERE ts>=? GROUP BY change", (day,)) or []}
    b = baseline(count=True)
    out = {
        "good": good_count(),
        "added_24h": by.get(ADDED, 0),
        # Only the owner removes a wallet now: these are manual removals.
        "removed_24h": by.get(REMOVED, 0),
        "lapsed": lapsed_count(),
        "removed_manually": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster_manual WHERE removed=1",
            default=0) or 0),
        # Of those, taken off by the bot-behaviour rule (owner, 2026-11-04).
        "removed_as_bots": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster_manual WHERE removed=1 "
            "AND removed_by=?", (BY_BOT_RULE,), default=0) or 0),
        # And by the filters: small apes, open losses, an empty wallet
        # (owner, 2026-11-12).
        "removed_by_filters": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster_manual WHERE removed=1 "
            "AND removed_by=?", (BY_FILTER_RULE,), default=0) or 0),
        # The balance reads the filters judge from (`wallet_conviction`).
        "conviction": _conviction_status(),
        "pending": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster_events "
            f"WHERE announced_at IS NULL AND silent=0 AND {ANNOUNCED_SQL}",
            default=0) or 0),
        "last_digest_at": last_digest_at(),
        "baseline": b.get("state"),
        "older_verdicts": b.get("older"),
        # Wallets FIRST judged since the last accepted card -- before the
        # scan/play filter the card's NEW section applies, so a ceiling on
        # that section's count, not the count itself.
        "new_verdicts_since_card": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_verdicts "
            "WHERE first_assessed_at > ?", (_discovery_since(),),
            default=0) or 0),
    }
    if _STATE.get("state") == "PENDING" and out["pending"]:
        out["why_pending"] = _STATE.get("why")
    return out
