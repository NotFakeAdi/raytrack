"""Every card the bot sends, built from realistic payloads.

CARD SYSTEM v3 (owner 2026-10-10: "all these alert cards aren't looking
good, unorganised ... design it like a pro"). One registry, two readers:

  ALERT_FIXTURES  the cards already on `audit/cardkit.py`, with what the
                  skeleton test needs: the budget, the line-1 kind, the
                  traits, the wallet and mint the copy buttons must carry,
                  the room's tracking state. `tests.py::
                  test_every_alert_card_follows_the_one_skeleton` runs every
                  one under CARDKIT_STRICT=1 through `skeleton_problems`.
  GALLERY         every card in the inventory, converted or not, for
                  `tools/card_gallery.py`: a group, a name, a builder, and
                  the parent line a reply card quotes.

Pure: no network and no store writes. A builder that needs a service the
gallery does not run raises, and the gallery shows that card as NOT
RENDERED with the reason -- never a blank.
"""
from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, field
from typing import Callable

# ------------------------------------------------------------- fixtures ---

ASTEROID = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
BUYER = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"
HIGGS = "DoVAVzViX8Bjy3r15nwikSaSbzE6dV4ovd28aWpJpump"
DORMANT = "DVhgYJSUqyXQiwgNtNiuBvXqdR7w8yPqvreVfpaEb27c"
HEEHAW = "EEpng77ZPn9FbgbT4xsRjwuxNCcMBYq3HTwEscyTpump"
HEEHAW_BUYER = "922M9fBTzwGfC4Gqu3WxB8S89WHaTfVAUZKwK5PNtZpk"
BOCCA = "BoCCa7sW1pQm3n8FzD2yTqk9XvR4LcJhUe6GtYb5pump"
VENT = "VentQx3pL9rT2mN8kD4sW7yH6jF5gB1cZaXeRuYoPump"
UNCLE = "EhSeHYLmrU26EAPd43G4TtqoGUBQpByLijPxhembo7Wt"
CALID = "3Kq8vRtYw2NfLpZ6sHdJ9mXcB4gTuE7aQyV1oW5iPnMz"
OTHER = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
WHALE2 = "284f91FPn2xKGdxJ3MyKNEZW6mDAWisALL62KEnFMDXr"
FUNDER = "FXgjim2uZh7jNtQvycQ5ksFaTjVzTTqc6Y7kRk2jCCv4"
SIG = ("4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi"
       "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi")
PEPE = "0x6982508145454ce325ddbe47a25d4ec3d2311933"
EVM_BUYER = "0x28c6c06298d514db089934071355e5743bf21d60"
EVM_TX = "0x" + "9f3a" * 16
DASH = "https://raytrack.example"
# The owner's two screenshots (2026-10-14): our $Jandi sell and the other
# bot's $Tailing buy (`tracked_sell("jandi")`, the Tailing buy fixture).
JANDI = "Qb7fGETNkskcgJPNVqfbYz8H8SpNrNknH1B6faomXJG"
JANDI_W = "HBLvNQ7wDk3mPq9XzR2sYt5uVb8nC4eF6gH1jK2LrRJm"
TAILING = "HsrJz1Crk8cNWiFu9eRMYgvnVu8zzti3Rz7rWRNkpump"
MITCH = "7mtcHaLt9xQwErTyUiOpAsDfGhJkLzXcVbNm4321Qw8e"
NAMES = {UNCLE: "UncleWhale", CALID: "calid", MITCH: "mitchalt"}
# The owner's $FTR report (2026-10-20): a DFlow swap the buyer paid for in
# CASH, delivered to another wallet. The prefix is the report's; the rest
# stands in, on the ed25519 curve as any real wallet's key is.
FTR = "DFMt2FyLpB6ekPNAzVErLXgpSnJ9CRf1VnxBAkTLpump"
FTR_PAYER = "AuHRSvaexiR7CJHjDYhBgVfEcbpd4bJ1GbyEQfLkxCDE"
FTR_TO = "LWP6oArWpiuMEX4iwsY6A3MZE5GU6cFhjaEA43B8ppJ"
# The payer's OWN open ledger bag of $FTR, bought and kept before the
# delivered buy (100k at $0.001): what `wallet_ledger.bag_around` hands the
# card as the bag before -- and, the delivery taken back out, after.
FTR_OWN_BAG = {"qty": 100_000.0, "cost_usd": 100.0, "priced_qty": 100_000.0,
               "realised_usd": 0.0, "buys": 1,
               "opened_ts": int(time.time()) - 86400}


def _pool(size: int, mcap: float) -> dict:
    """A top-traders pool decision in `top_traders.pool_for`'s shape, from
    a CURRENT reading: 100 over a verified $50M cap, else 30."""
    words = (f"${mcap / 1e6:,.0f}M" if mcap >= 1e6 else f"${mcap / 1e3:,.0f}K")
    return {"size": size, "basis": "verified_mcap", "state": "CURRENT",
            "mcap_usd": float(mcap), "source": "dexscreener", "age_s": 4,
            "threshold_usd": 50_000_000.0, "large_size": 100,
            "why": (f"current market cap {words}, over $50M" if size > 30
                    else f"current market cap {words} (not over $50M)")}


@contextlib.contextmanager
def nicknames(names: dict | None = None):
    """The ONE nickname hook (`render.NICKNAME`), set for one card."""
    from audit import render
    saved = render.NICKNAME
    render.NICKNAME = (lambda a: (names or {}).get(a)) if names else None
    try:
        yield
    finally:
        render.NICKNAME = saved


@contextlib.contextmanager
def public_url(url: str = DASH):
    """`config.PUBLIC_URL` for the Dashboard links, restored after."""
    import config
    saved = getattr(config, "PUBLIC_URL", "")
    config.PUBLIC_URL = url
    try:
        yield
    finally:
        config.PUBLIC_URL = saved


@contextlib.contextmanager
def room_state(state: dict | None):
    """A tracked card's keyboard reads the room's tracking state from the
    store (`alerts._track_row`); a fixture hands it in instead."""
    import alerts
    from audit import cardkit
    saved = alerts._track_row

    def fake(chat_id, mint):
        btn = cardkit.track_button("solana", mint, state)
        return [btn] if btn else []
    alerts._track_row = fake
    try:
        yield
    finally:
        alerts._track_row = saved


#: What `repo.wallet_past` returns for M1's wallet: three earlier alerted
#: buys (one per watch event), two reached 2x, it woke twice before, and it
#: was an early buyer in one excavated winner.
WH_PAST_AGO = 120 * 86400
WH_CALLS = {"entries": 0, "priced": 0, "hit_2x": 0, "median_peak": None}


def wh_past(now: int | None = None, **over) -> dict:
    now = int(now or time.time())
    got = {"events": 3, "measured": 3, "hit_2x": 2, "best_pct": 340.0,
           "wakeups": 2, "last_wakeup_at": now - WH_PAST_AGO,
           "early_winners": 1}
    got.update(over)
    return got


def big(hit: dict) -> dict:
    """What `app._enrich_big` adds to a DETAILED or FULL watch card's
    payload, through the SAME pure builder (`ai.enrich.big_payload`) over
    the reads' results riding in the fixture's intel (`past`, `calls`) --
    so a fixture's 🧭 line is what production would print for its verdict,
    recomputed whenever a fixture swaps the verdict. A compact hit is
    returned as it is: production makes no hop for it."""
    from ai import enrich
    intel = dict(hit.get("intel") or {})
    for k in ("calls_line", "potential"):
        intel.pop(k, None)
    if enrich.watch_size(hit) in enrich.BIG_SIZES:
        intel.update(enrich.big_payload(hit, intel, intel.get("past"),
                                        intel.get("calls")))
    else:
        # A compact card makes no hop: none of the big reads' keys exist.
        intel.pop("past", None)
        intel.pop("calls", None)
    hit["intel"] = intel
    return hit


#: M1's silence before the buy (`watch.judge`'s `dormantGapSec`).
WH_GAP = 33 * 86400


def wh_recent(now: int) -> list[int]:
    """M1's visible history, as `watch.judge` carries it (`recentTs`): it
    woke 4 minutes before the buy after 33 days quiet; before that it
    traded every two hours for 30 sessions, and once paused 9 days -- its
    longest EARLIER gap, which is what the Activity row may say."""
    last = now - WH_GAP
    spells = [last - i * 7200 for i in range(30)]
    older = spells[-1] - 9 * 86400
    return [now - 240] + spells + [older - i * 7200 for i in range(9)]


def real_dormancy(hit: dict) -> dict:
    """The 💤 check exactly as `ai.enrich.for_alert` runs it over the hit's
    own `recentTs` (`enrich.dormancy_of`; the store recorded no trade in
    the gap). A hand-written assessment once paired a 33d silence with a
    9d "longest gap" production could not produce (the review)."""
    from ai import enrich
    return enrich.dormancy_of(hit, 0)


def watch_hit(**over) -> dict:
    """M1: a proven dormant whale's first buy, everything enriched -- the
    keys `watch.judge` returns, what `ai.enrich.for_alert` adds (its 💤
    check through the REAL `dormancy_of` over the hit's `recentTs`), and
    (a $4.2k dormant buy is a DETAIL card) what `for_big_buy` reads."""
    now = int(time.time())
    intel = {
        "verdict": {"trader_quality": "PROVEN", "concerns": [],
                    "evidence_state": "PROVEN", "data_confidence": "VERIFIED",
                    "realised_usd": 42600.0, "realised_state": "measured",
                    "lifetime_quality": "PROVEN", "recent_form": "STRONG",
                    "win_rate_pct": 61.0, "graded_positions": 44,
                    "why": "44 closed positions; profit factor 2.1"},
        "verdict_read": True,
        "signal": {"score": 87.0, "band": "strong"},
        "buy": {"score": 88.0, "band": "strong"},
        "past": wh_past(now),
        "calls": dict(WH_CALLS),
    }
    hit = {"kind": "major", "chain": "solana", "mint": ASTEROID,
           "owner": BUYER, "sig": SIG, "ts": now, "symbol": "ASTEROID",
           "labels": ["dormant_10d", "whale"],
           "reasons": ["silent for 33 days before this",
                       "woke 4 minutes before the buy and moved straight in",
                       "wallet holds $312k"],
           "buyUsd": 4200.0, "qty": 9_870_000.0, "mcap": 4_900_000.0,
           "mcapAtWatch": 4_500_000.0,
           "token": {"mcap": 4_900_000.0, "liquidity": 332_000.0,
                     "change24h": 45.0, "volume24h": 1_800_000.0},
           "usdKnown": True, "usdTotal": 312_000.0, "positionCount": 9,
           "positions": [], "unpricedCount": 0, "priorTxs": 0,
           "heldBefore": None, "position": None, "gmgn": None,
           "firstTxTs": now - 880 * 86400, "lastTxTs": now,
           "txCount": 412, "txCountExact": False, "historyUnknown": False,
           "recentTs": wh_recent(now), "dormantGapSec": WH_GAP,
           "wokeSec": 240,
           "intel": intel,
           "dashboardUrl": f"{DASH}/admin/wallets/solana/{BUYER}"}
    hit.update(over)
    # Only a dormant-labelled first buy is assessed (`for_alert` 2b): a
    # caller that swapped the labels or the intel gets what production
    # would, and an explicit `dormancy` in `over`'s intel is kept.
    hi = hit.get("intel") or {}
    if ("dormancy" not in hi and hit.get("kind") != "dca"
            and any(l in ("dormant_7d", "dormant_10d")
                    for l in hit.get("labels") or [])):
        hit["intel"] = {**hi, "dormancy": real_dormancy(hit)}
    return big(hit)


#: A GOOD-roster member's stored verdict row (`wallet_verdicts.for_alert`:
#: ALERT_COLUMNS + roster_label from the same join).
GOOD_VERDICT = {"trader_quality": "CONSISTENT", "concerns": [],
                "evidence_state": "PROVEN", "data_confidence": "VERIFIED",
                "realised_usd": 18_400.0, "realised_state": "measured",
                "coverage_mode": "full", "history_complete": True,
                "lifetime_quality": "CONSISTENT", "recent_form": "GOOD",
                "win_rate_pct": 58.0, "graded_positions": 31,
                "win_rate_90d_pct": 62.0, "graded_90d": 13,
                "follow_state": "FOLLOW", "roster_label": "CONSISTENT",
                "roster_lapsed_at": None, "roster_lapsed_why": None,
                "why": "31 closed positions; profit factor 1.8"}


#: `watch._market_at`'s rejection when no index has a cap that can hold the
#: buy ($Dacity, 2026-10-21): the hit's `marketMisread`, and its `token`.
MISREAD = {"source": "dexscreener", "cap": 3_500.0, "pairAddress": None,
           "quoteSide": None, "buyUsd": 5_000.0}


def tier_hit(usd, labels: list, *, verdict: dict | None = None,
             **over) -> dict:
    """A NON-dormant first buy of `usd` in `watch.judge`'s key set, with
    what `ai.enrich.for_alert` adds for it: no dormancy (it is assessed
    only for a dormant label), the verdict row when there is one, and --
    through `big` -- the big-buy keys only when the size earns them."""
    reasons = {"fresh": ["new wallet: 3 transactions before this buy"],
               "whale": ["wallet holds $312k",
                         "bought 2 of our last 5 winners"]}
    intel = {"verdict_read": True,
             "signal": {"score": 61.0, "band": "medium"},
             "buy": {"score": 58.0, "band": "medium"},
             "past": wh_past(), "calls": dict(WH_CALLS)}
    if verdict:
        intel["verdict"] = verdict
    hit = watch_hit(buyUsd=usd, labels=list(labels),
                    reasons=[r for l in labels for r in reasons.get(l, [])],
                    intel=intel)
    if "fresh" in labels:
        hit.update(usdTotal=2_900.0, positionCount=2, priorTxs=0,
                   txCount=3, txCountExact=True,
                   firstTxTs=int(time.time()) - 2 * 86400)
    hit.update(over)
    return big(hit)


def detailed_hit(**over) -> dict:
    """A $2.4k buy by a good-roster whale: its record, form and tracked
    calls (`calls_summary` of six tracked entries), its 30-day GMGN record
    beside -- the DETAIL card's Wallet box and a "Good wallet" 🧭."""
    hit = tier_hit(2_400.0, ["whale"], verdict=GOOD_VERDICT)
    hit["intel"]["calls"] = {"entries": 6, "priced": 5, "hit_2x": 3,
                             "median_peak": 2.4}
    hit["gmgn"] = {"statsKnown": True, "winRate": 64.0, "tokens": 22,
                   "realisedUsd": 9_100.0}
    hit.update(over)
    return big(hit)


#: `audit.evm_record`'s 30-day record for a Base wallet, as `judge_base`
#: carries it in `gmgn`: 22 tokens bought, 8 of them closed, 5 won -- the
#: rate is over the CLOSED trades, never the 22 (the review, 2026-10-21).
EVM_RECORD = {"source": "chain", "statsKnown": True, "tokens": 22,
              "closed": 8, "wins": 5, "losses": 3, "winRate": 62.5,
              "buys": 30, "sells": 11, "realisedUsd": 900.0,
              "netUsd": 900.0, "avgHoldSec": 7200, "openCount": 14}


def evm_detailed_hit(**over) -> dict:
    """A $2.4k Base whale buy, no stored verdict: the DETAIL card's Record
    row from the chain-built 30-day record, its rate WITH its own sample."""
    hit = tier_hit(2_400.0, ["whale"], chain="base", mint=PEPE,
                   owner=EVM_BUYER, sig=EVM_TX, symbol="PEPE", priorTxs=None,
                   nativeSymbol="ETH", mcapAtWatch=None,
                   gmgn=dict(EVM_RECORD),
                   dashboardUrl=f"{DASH}/admin/wallets/base/{EVM_BUYER}")
    hit.update(over)
    return big(hit)


#: `connections.for_wallet`'s answer at L3 ($5k+): two linked wallets, its
#: first funder a plain wallet the worker classified.
FULL_CONNECTIONS = {
    "available": True, "checked": True, "found": 2,
    "found_total": 2, "strong_total": 1,
    "related": [{"wallet": OTHER, "score": 82.0, "level": "strong",
                 "kinds": ["direct_funding", "shared_funder"],
                 "evidence": [{"kind": "direct_funding",
                               "text": "sent this wallet its funding"}]},
                {"wallet": WHALE2, "score": 41.0, "level": "possible",
                 "kinds": ["co_trading"],
                 "evidence": [{"kind": "co_trading",
                               "text": "entered 4 of the same tokens"}]}],
    # With the funding edge's own facts (`_first_with_kind`, 2026-10-28):
    # the card links the funder, its Tx and what it sent when.
    "funder": {"address": FUNDER, "kind": "WALLET", "usd": 1240.0,
               "ts": int(time.time()) - 33 * 86400,
               "tx": "3yQhZpYf8gWZ1nC5kq7sLx2Vt9Ue4RbJmD6aHcFwKiNo"},
    "reason": None,
    "note": "exchange funding is excluded"}


def full_hit(**over) -> dict:
    """A $12k whale buy with NO stored verdict (the read answered: nobody
    assessed it yet), early in two excavated winners and linked to two
    wallets: the FULL card -- Wallet and Signals boxes -- and a "Too early
    to judge" that says what IS known, never "bad"."""
    hit = tier_hit(12_000.0, ["whale"])
    hit["intel"]["connections"] = dict(FULL_CONNECTIONS)
    hit["intel"]["past"] = wh_past(events=0, measured=0, hit_2x=0,
                                   best_pct=None, wakeups=0,
                                   last_wakeup_at=None, early_winners=2)
    hit["gmgn"] = {"statsKnown": True, "winRate": None, "tokens": 3,
                   "realisedUsd": 1_250.0}
    hit.update(over)
    return big(hit)


def thin_dormant_hit(**over) -> dict:
    """A $600 dormant first buy whose history is too thin to judge: two
    earlier quiet spells visible. The dormancy is the REAL check over the
    judge's `recentTs` (`watch_hit`'s `real_dormancy`, as `for_alert` runs
    it) -- so the card's words are what production prints: "Dormancy
    unverified · thin history, 2 past gaps", never "not dormant for it"."""
    now = int(time.time())
    gap = 21 * 86400
    recent = [now - 240, now - gap, now - gap - 3 * 86400,
              now - gap - 6 * 86400]
    hit = watch_hit(owner=DORMANT, buyUsd=600.0, labels=["dormant_10d"],
                    reasons=["silent for 21 days before this",
                             "woke 4 minutes before the buy and moved "
                             "straight in"],
                    usdTotal=4_800.0, positionCount=3, recentTs=recent,
                    dormantGapSec=gap, txCount=9, txCountExact=True,
                    firstTxTs=recent[-1],
                    dashboardUrl=f"{DASH}/admin/wallets/solana/{DORMANT}",
                    intel={"verdict_read": True, "past": wh_past(
                        events=0, measured=0, hit_2x=0, best_pct=None,
                        wakeups=0, last_wakeup_at=None, early_winners=0),
                        "calls": dict(WH_CALLS)})
    hit.update(over)
    return big(hit)


def walked(buys: int, sells: int, open_usd: float, cost_usd: float,
           partial: bool = False) -> dict:
    """A position as `watch.token_position` returns it (the keys a card or
    the conviction metrics read). Only Solana walks one."""
    return {"buys": buys, "sells": sells, "boughtUsd": cost_usd,
            "soldUsd": 0.0, "realisedUsd": 0.0, "heldTokens": 1.0,
            "openUsd": open_usd, "openCostUsd": cost_usd,
            "unrealisedUsd": open_usd - cost_usd,
            "netUsd": open_usd - cost_usd, "txs": buys + sells,
            "partial": partial, "legs": []}


#: The wallet worth `watch._note` copies from the first buy's cache
#: (`store.get_wallet`) while it is fresh. An expired cache sends NONE of
#: these keys -- see `dca_hit(worth=None)`.
DCA_WORTH = {"usdKnown": True, "usdTotal": 48_000.0, "positionCount": 4,
             "solOnlyUsd": None, "priceError": None, "unpricedCount": 0,
             "pricedTokensUsd": None, "nativeSymbol": "SOL"}


def dca_hit(worth: dict | None = DCA_WORTH, **over) -> dict:
    """M2: a dormant wallet's light top-up of $HIGGS, in `watch._note`'s
    key set exactly, plus what `app._watch_card` adds (mcapAtWatch, intel,
    dashboardUrl). No reasons, priorTxs or positions: a top-up carries
    none, and a gallery card built from keys production never sends looks
    finished where the real one does not. The conviction metrics come from
    the walked position, so the two travel together."""
    now = int(time.time())
    hit = {"kind": "dca", "chain": "solana", "owner": DORMANT,
           "labels": ["dormant_10d"],
           "buyUsd": 548.0, "buys": 1, "clips": [{"usd": 548.0, "ts": now}],
           "buyUsdIsFloor": False, "qty": 512_000.0,
           "position": walked(23, 0, 12_900.0, 11_800.0),
           "mcap": 1_100_000.0,
           "token": {"mcap": 1_100_000.0, "price": 0.0011,
                     "liquidity": 96_000.0, "volume24h": 210_000.0,
                     "change24h": -12.0, "pairCreatedAt": None},
           **(worth or {}),
           "symbol": "HIGGS", "mint": HIGGS, "sig": SIG, "ts": now,
           "nth": 23,
           "mcapAtWatch": 4_230_000.0,
           "intel": {"conviction": {
               "score": 31.0, "band": "low", "headline": "➕ LIGHT TOP-UP",
               "metrics": {"position_usd": 12_900.0,
                           "previous_position_usd": 12_300.0,
                           "position_change_pct": 4.5, "buys": 23,
                           "sells": 0}},
               "verdict_read": True},
           "dashboardUrl": f"{DASH}/admin/wallets/solana/{DORMANT}"}
    hit.update(over)
    return big(hit)


#: A top-up whose position was not walked: off Solana always (no token
#: account to walk), on Solana when the walk failed. conviction.analyse
#: returns early -- no score, no metrics -- so nothing on the card can say
#: what the add did to the bag.
UNSCORED = {"conviction": {"classification": "unknown", "score": None,
                           "band": None, "metrics": {}}}


def ftr_delivered_dca(**over) -> dict:
    """The $FTR payer's top-up whose clips were all delivered to FTR_TO, as
    `watch._note` sends it: `recipient` set and `position` None -- the walk
    of the payer's own token account is skipped for a delivered window, and
    the real $FTR route's walk nets to nothing anyway (the release review:
    walked gross it was "Holds $3.9k"). So no conviction metrics either
    (UNSCORED). `test_owner_watchlist_a_pass_through_is_never_the_payers_
    bag` runs the real `_note` and holds these keys to its output."""
    return dca_hit(owner=FTR_PAYER, mint=FTR, symbol="FTR", labels=["whale"],
                   position=None, intel=UNSCORED, recipient=FTR_TO,
                   recipientMixed=False, mcapAtWatch=None,
                   dashboardUrl=f"{DASH}/admin/wallets/solana/{FTR_PAYER}",
                   **over)


def evm_dca_hit(**over) -> dict:
    """M2 on Base: `watch._note`'s key set for an 0x wallet -- the chain
    rides along (every link is Base's), the position is None (never walked
    off Solana), the worth is the first buy's cached EVM reading."""
    now = int(time.time())
    hit = dca_hit(
        worth={"usdKnown": True, "usdTotal": 9_275.0, "positionCount": 3,
               "solOnlyUsd": None, "priceError": None, "unpricedCount": 0,
               "pricedTokensUsd": None, "nativeSymbol": "ETH"},
        chain="base", owner=EVM_BUYER, mint=PEPE, sig=EVM_TX,
        symbol="PEPE", labels=["dormant_7d"], buyUsd=1_900.0, buys=1,
        clips=[{"usd": 1_900.0, "ts": now}], qty=152_000_000.0,
        position=None, nth=2, mcap=5_400_000.0, mcapAtWatch=None,
        token={"mcap": 5_400_000.0, "price": 0.0000124,
               "liquidity": 410_000.0, "volume24h": 2_600_000.0,
               "change24h": 8.0, "pairCreatedAt": None},
        intel=UNSCORED,
        dashboardUrl=f"{DASH}/admin/wallets/base/{EVM_BUYER}")
    hit.update(over)
    return big(hit)


_SAMPLE_OWNER = "7Ljp3RtYxnsBvS1xk9Yk7mqQPsK4jWPKk2w8rLqM9vTd"
_SAMPLE_MINT = "So11111111111111111111111111111111111111112"


def _testalert_hit() -> dict:
    """/testalert's payload, from `audit.sample_alert` -- the module the
    command itself reads -- with the gallery's dashboard host."""
    from audit import sample_alert
    return sample_alert.watch_alert_hit(
        f"{DASH}/admin/wallets/solana/{sample_alert.OWNER}")


#: What `enrich.token` returns -- and nothing it does not. It carried
#: "liquidity" too, so all five gallery buys showed "Liq $38.0k" while no
#: real BUY ever did (the owner: the real cards look "unfinished"). The
#: cached-reading case passes it explicitly (`LIQ_TOK`).
BOCCA_TOK = {"mint": BOCCA, "symbol": "BOCCA", "name": "bocca",
             "price_usd": 0.000109, "mcap": 109_000.0, "supply": 1e9,
             "decimals": 6}
#: The pool liquidity a reading the bot already took carried (`enrich`'s
#: DexScreener pair, else `app._leg_market`'s cached reading).
LIQ_TOK = {**BOCCA_TOK, "liquidity": 38_000.0}
DM_ROOM = {"deliver_to": 11, "chat_id": 11, "user_id": 11,
           "name": "UncleWhale"}
GROUP_ROOM = {"deliver_to": -100, "chat_id": -100, "user_id": 7,
              "name": "my whale"}
INCONSISTENT = {"trader_quality": "INCONSISTENT"}
#: The BOCCA bag M3 opened: 10.09M tokens for $1.1k (entry MC $109k).
BAG = {"qty": 10_090_000.0, "cost_usd": 1100.0, "realised_usd": 0.0,
       "priced_qty": 10_090_000.0, "buys": 1}
#: The SOL price `app.evaluate` read (`enrich.sol_price`).
SOL_PX = 150.0

# The owner's two screenshots (2026-10-14). JANDI: our tracked SELL, caught
# up 5h 53m late ("✂️ TRIM −$21 · $Jandi" over "Sold 99% for $288 · 0.9x on
# $309 cost", "MC $34.2k at sale · $36.6k avg entry · now $19.6k", "Kept 1% ·
# held 7m"). TAILING: the other bot's BUY the owner holds up as the model
# ("mitchalt swapped 2.96 SOL (+fee 0.02 SOL) for 23,332,355.09 ($318.3)
# Tailing @$0.0000136", "Holds: 23.33M (2.4%)", "MC: $13.26K").
JANDI_TOK = {"mint": JANDI, "symbol": "Jandi", "name": "jandi",
             "price_usd": 0.0000196, "mcap": 19_600.0, "supply": 1e9,
             "decimals": 6}
TAILING_TOK = {"mint": TAILING, "symbol": "Tailing", "name": "Tailing",
               "price_usd": 0.0000136, "mcap": 13_260.0,
               "supply": 975_000_000.0, "decimals": 6}
POOR_DNF = {"trader_quality": "UNPROVEN", "concerns": ["POOR"],
            "follow_state": "DO_NOT_FOLLOW", "follow_basis": "bad_record",
            "follow_why": "poor: lifetime realised -$2.1K over 31 positions"}


def watch_card(hit: dict, state: dict | None = "room",
               names: dict | None = None) -> tuple[str, dict]:
    """A watch alert as a room gets it: `render.alert_card` and
    `render.alert_keyboard` (the watching room's state, or none for the
    home copy)."""
    from audit import render
    with nicknames(names):
        text = render.alert_card(hit)
    st = None if state == "room" else state
    kb = render.alert_keyboard(hit.get("chain") or "solana", hit.get("mint"),
                               hit.get("owner"), st,
                               venues=render.watch_venues(hit))
    return text, kb


def home_copy(hit: dict) -> tuple[str, dict]:
    """The home room's copy (`ops.cards.wallet_alert`): no room mark, no
    tracking state, the copy row only."""
    from audit import render
    from ops import cards
    payload = {k: v for k, v in hit.items() if k != "dashboardUrl"}
    with public_url():
        text = cards.wallet_alert(payload)
    return text, render.alert_keyboard(hit.get("chain") or "solana",
                                       hit.get("mint"), hit.get("owner"),
                                       venues=render.watch_venues(hit))


def tracked_trade(body: str, *, wallet=UNCLE, mint=BOCCA, room=DM_ROOM,
                  track: bool = False) -> tuple[str, dict]:
    """A tracked TRADE card as `alerts.deliver` sends it (owner 2026-10-14):
    the body UNCHANGED in every room -- no "your list", no "group list as
    …", no DYOR -- and this room's keyboard (`alerts.alert_buttons`: the
    copy row, the venues, and the tracking control on a first card only)."""
    import alerts
    with nicknames(NAMES):
        kb = alerts.alert_buttons(room["deliver_to"], mint, wallet,
                                  track=track)
    return body, kb


def _bag_after_buy(before: dict | None, qty: float, usd, at: int) -> dict:
    """The ledger's bag after a buy, as `wallet_ledger.fold_bag` folds it:
    an unpriced buy adds quantity and no cost (`priced_qty` stays)."""
    b = dict(before or {"qty": 0.0, "cost_usd": 0.0, "priced_qty": 0.0,
                        "realised_usd": 0.0, "buys": 0, "opened_ts": at})
    return {**b, "qty": b["qty"] + qty,
            "cost_usd": b["cost_usd"] + (usd or 0.0),
            "priced_qty": b["priced_qty"] + (qty if usd else 0.0),
            "buys": b.get("buys", 0) + 1}


DAY_S = 86400


def verdict_row(wallet: str = UNCLE, **over) -> dict:
    """A stored verdict EXACTLY as the alert path reads it
    (`data.wallet_verdicts.for_alert`): every ALERT_COLUMN -- NULL unless
    set, the way a real row carries what was never measured -- plus the
    roster join's three keys. The size-tiered card reads Roster from those
    keys, so a hand-built dict without them would hide the row."""
    from data import wallet_verdicts as V
    row = {c: None for c in V.ALERT_COLUMNS}
    row.update(wallet=wallet, characteristics=[], concerns=[],
               roster_label=None, roster_lapsed_at=None,
               roster_lapsed_why=None)
    row.update(over)
    return row


#: A good wallet on the roster, awake: PROVEN over 44 closed trades, its 90
#: days good -- what `refresh_verdicts` stores and the roster join adds.
GOOD_ROW = verdict_row(
    evidence_state="PROVEN", trader_quality="PROVEN", signal_quality="USEFUL",
    data_confidence="VERIFIED", behaviour="SWING TRADER",
    realised_usd=42_600.0, realised_state="measured", graded_positions=44,
    coverage_mode="backfilled", history_complete=1, follow_state="FOLLOW",
    follow_basis="record", lifetime_quality="PROVEN", recent_form="GOOD",
    activity_state="ACTIVE", win_rate_pct=61.0, win_rate_90d_pct=55.0,
    graded_90d=12, roster_label="PROVEN")
#: Measured, profitable, not on the roster: the worth-watching rule.
WATCH_ROW = verdict_row(
    evidence_state="MEASURED", trader_quality="PROMISING",
    data_confidence="MEASURED", realised_usd=3_850.0,
    realised_state="measured", graded_positions=14, coverage_mode="tracked",
    follow_state="WATCH", follow_basis="record", lifetime_quality="PROMISING",
    recent_form="FLAT", activity_state="RECENT", win_rate_pct=50.0,
    graded_90d=4)
#: The wallet this product exists to catch waking: PROVEN for life, quiet
#: against its own rhythm now -- the roster's quiet route.
DORMANT_ROW = verdict_row(
    evidence_state="PROVEN", trader_quality="CONSISTENT",
    data_confidence="VERIFIED", characteristics=["DORMANT"],
    realised_usd=18_200.0, realised_state="measured", graded_positions=31,
    coverage_mode="backfilled", history_complete=1, follow_state="FOLLOW",
    follow_basis="record", lifetime_quality="PROVEN", recent_form="QUIET",
    activity_state="DORMANT", win_rate_pct=58.0,
    roster_label="PROVEN DORMANT")
#: A thin record: two closed trades, the follow verdict "not yet".
THIN_ROW = verdict_row(
    evidence_state="EARLY_EVIDENCE", trader_quality="UNPROVEN",
    data_confidence="PARTIAL", realised_usd=420.0, realised_state="measured",
    graded_positions=2, coverage_mode="tracked",
    follow_state="DO_NOT_FOLLOW", follow_basis="insufficient_evidence",
    follow_why="not yet: 2 closed positions", lifetime_quality="UNPROVEN",
    recent_form="UNKNOWN", activity_state="DORMANT")


def brief_raw(now: int, *, every_s: int = 2 * DAY_S, newest_s: int = 5 * 3600,
              trades: int = 30, entries=None, facts=None, intel=(),
              funder=None) -> dict:
    """What `services/alert_brief`'s five reads RETURN, in production's row
    shapes (`_read_trades`: trade times; `_read_entries`: entry rows;
    `_read_facts`: one row; `_read_intel`: rows per ROOM; `_read_funder`:
    one edge or None): a wallet trading every `every_s` with its newest
    trade `newest_s` before this buy. A key left out is a read that FAILED
    (`brief_from(failed=)`)."""
    out = {"trades": [now - newest_s - i * every_s for i in range(trades)],
           "entries": list(entries if entries is not None else [
               {"token": f"T{i}", "entry_ts": now - (i + 1) * 3 * DAY_S,
                "entry_mcap_usd": mc, "peak_multiple": pk}
               for i, (mc, pk) in enumerate((
                   (88_000.0, 3.1), (140_000.0, 1.2), (61_000.0, None),
                   (230_000.0, 2.4), (75_000.0, 0.8), (99_000.0, 1.6)))]),
           "facts": dict(facts if facts is not None else {
               "first_tx_ts": now - 400 * DAY_S, "tx_count": 3120,
               "tx_count_exact": 1, "early_winners": 0}),
           "intel": list(intel), "funder": funder}
    return out


def tracked_buy(*, state=None, wallet=UNCLE, tok=BOCCA_TOK, sol=7.3,
                usd=7.3 * SOL_PX, qty=10_090_000.0, held=None, verdict=None,
                before=None, venue="PumpSwap", stable=0.0, stable_sym=None,
                px=SOL_PX, names=None, recipient=None, pos=None, raw=None,
                market=None, verdict_read=True,
                late_s: int = 0) -> tuple[str, dict]:
    """M3 exactly as `app.evaluate` builds it: `buy_card(wallet, tok, sol,
    usd, qty, vname, pos, held, None, px, verdict=, note=alerts.trade_note(
    sigs), tier=, usd_floor=, brief=, verdict_read=, change=, sig=, stable=,
    stable_sym=)`, the change from the REAL `trackprefs.position_change`
    off the ledger's bag before and after the leg, then `deliver`'s
    keyboard. `held` is the chain balance read after the buy (None: the bag
    after; 0.0 is an unread balance). `pos` is `db.position` (the week's
    legs, this one included): given, the category note is the REAL
    `trackprefs.signals` -> `alerts.trade_note` pair app.evaluate computes
    from it ("Heavy DCA · 4th buy in 7d").

    SIZE TIERS (owner, 2026-10-21) the way app.evaluate decides them: the
    floor from the REAL `flows.value_leg` basis -> `flows.usd_floor`, the
    tier from `alerts.buy_tier`, and for detailed / full the brief the REAL
    `alert_brief.brief_from` derives from `raw` (`brief_raw`'s production
    row shapes, only the reads `alert_brief.plan` runs for that tier), the
    bag's buy count beside it, and -- full only -- the cached market
    reading's age and volume (`market`, as `app._leg_market` merges them).
    `late_s`: the leg happened that long before the card (a caught-up
    webhook): the change's `at`, so the card ends "⏱ … late"."""
    import alerts
    import flows
    import trackprefs
    from audit import cardkit as ck
    from services import alert_brief
    now = int(time.time()) - int(late_s or 0)
    after = _bag_after_buy(before, qty, usd, now)
    if recipient:
        # Delivered to another wallet: the ledger's replay takes the buy
        # straight back out (`intel.positions._with_deliveries`), so the
        # payer's bag after it is the bag before it -- or a closed one.
        after = (dict(before, buys=before.get("buys", 0) + 1) if before
                 else {"qty": 0.0, "cost_usd": 0.0, "priced_qty": 0.0,
                       "realised_usd": 0.0, "buys": 1, "opened_ts": now,
                       "closed_ts": now})
    held = after["qty"] if held is None else held
    ch = trackprefs.position_change("buy", qty=qty, usd=usd, held=held,
                                    before=before, after=after, at=now,
                                    recipient=recipient)
    note = None
    if pos is not None:
        sigs = trackprefs.signals("buy", qty=qty, held=held, pos=pos, usd=usd,
                                  sol=sol, sol_px=px, change=ch)
        note = alerts.trade_note(sigs)
    v = INCONSISTENT if verdict is None else verdict
    v = v or None
    leg = {"sol": sol, "usd_quote": stable or None}
    floor = flows.usd_floor(leg, flows.value_leg(leg, px)[1])
    tier = alerts.buy_tier(usd, floor=floor, verdict=v)
    brief = None
    if ck.tier_at_least(tier, "detailed"):
        dormant = alerts.verdict_dormant(v)
        got = brief_raw(now) if raw is None else raw
        names_run = alert_brief.plan(tier, dormant=dormant)
        brief = alert_brief.brief_from(
            {n: got[n] for n in names_run if n in got}, tier=tier, at=now,
            dormant=dormant, failed=[n for n in names_run if n not in got])
        brief["token_buys"] = after.get("buys")
        if ck.tier_at_least(tier, "full") and market:
            tok = {**tok, **{k: x for k, x in market.items() if x}}
    with nicknames(NAMES if names is None else names), public_url(), \
            room_state(state):
        body = alerts.buy_card(wallet, tok, sol, usd, qty, venue, pos or {},
                               held, None, px, verdict=v, change=ch,
                               sig=SIG, stable=stable, stable_sym=stable_sym,
                               note=note, tier=tier, usd_floor=floor,
                               brief=brief, verdict_read=verdict_read,
                               recipient=recipient)
        return tracked_trade(body, wallet=wallet, mint=tok["mint"],
                             track=True)


def tracked_add(*, scale: float = 1.0, **kw) -> tuple[str, dict]:
    """BUY MORE onto a bag held two days -- M3's buy and two more like it
    -- with the price up since: the change from the real
    `trackprefs.position_change`, the chain holding that bag plus this add,
    and a uPnL because the whole bag was priced. `scale` sizes the add
    against one M3 buy (a quarter of one is a $340 add: a compact card)."""
    now = int(time.time())
    qty, usd = BAG["qty"], BAG["cost_usd"]
    before = {"qty": 3 * qty, "cost_usd": 3 * usd, "realised_usd": 0.0,
              "priced_qty": 3 * qty, "buys": 3, "opened_ts": now - 2 * 86400}
    add = qty * scale
    # This add fills at today's price ($134k cap), above the bag's $109k.
    sol = round(add * 0.000134 / SOL_PX, 2)
    return tracked_buy(before=before, held=3 * qty + add, sol=sol, qty=add,
                       usd=round(sol * SOL_PX, 2),
                       tok={**BOCCA_TOK, "price_usd": 0.000134,
                            "mcap": 134_000.0}, **kw)


#: `db.position` for the BUY MORE above when all four buys fell inside the
#: week (`trackprefs.DCA_WINDOW_DAYS`): the legacy event log's running view,
#: THIS leg included, as app.evaluate reads it before `trackprefs.signals`.
#: Three 7.3 SOL buys and this 9.01 SOL add (`tracked_add`'s own fill).
def _dca_pos(scale: float = 1.0) -> dict:
    add = BAG["qty"] * scale
    sol = 3 * 7.3 + round(add * 0.000134 / SOL_PX, 2)
    return {"buy_sol": sol, "sell_sol": 0.0, "buy_qty": 3 * BAG["qty"] + add,
            "sell_qty": 0.0, "buys": 4, "sells": 0,
            "held_qty": 3 * BAG["qty"] + add,
            "avg_cost_sol": sol / (3 * BAG["qty"] + add),
            "sold_pct": 0.0, "realized_sol": 0.0}


DCA_POS = _dca_pos()
#: The same week with a quarter-size 4th buy (`tracked_add(scale=0.25)`).
DCA_POS_SMALL = _dca_pos(0.25)


def tracked_sell(kind: str, *, verdict=INCONSISTENT) -> tuple[str, dict]:
    """M4/M5 and their honest variants through `alerts.sell_card`, with the
    LIVE webhook's arguments (`app.evaluate`: the leg's SOL, the SOL price)
    -- or the CATCH-UP's (`tracked_outcomes._catch_up_sell`: no SOL, no
    price, the stored trade's dollars) for the late ones -- the change read
    by the real `trackprefs.position_change` off a ledger bag."""
    import alerts
    import trackprefs
    now = int(time.time())
    before = {**BAG, "opened_ts": now - 3 * 3600}
    at, late, live = now, False, True
    wallet, tok, venue = UNCLE, BOCCA_TOK, "PumpSwap"
    if kind == "take_profit":
        qty, usd, held = 3_531_500.0, 805.0, 6_558_500.0
        after = {"qty": held, "cost_usd": 715.0, "realised_usd": 420.0}
    elif kind == "trim":
        qty, usd, held = 2_018_000.0, 180.0, 8_072_000.0
        after = {"qty": held, "cost_usd": 880.0, "realised_usd": -40.0}
    elif kind == "exit":
        before["opened_ts"] = now - 28 * 3600
        qty, usd, held = 10_090_000.0, 2750.0, 0.0
        after = {"qty": 0.0, "cost_usd": 0.0, "realised_usd": 1650.0,
                 "closed_ts": now}
    elif kind == "unpriced":
        qty, usd, held = 4_036_000.0, None, 6_054_000.0
        after = {"qty": held, "cost_usd": 660.0, "realised_usd": 0.0}
    elif kind == "unread":
        qty, usd, held = 10_090_000.0, 1500.0, None
        after = {"qty": 0.0, "cost_usd": 0.0, "realised_usd": 400.0,
                 "closed_ts": now}
    elif kind == "late":
        at, late, live = now - 2 * 3600, True, False
        before["opened_ts"] = at - 3 * 60
        qty, usd, held = 7_063_000.0, 1610.0, None
        after = {"qty": 3_027_000.0, "cost_usd": 330.0, "realised_usd": 840.0}
    elif kind == "jandi":
        # The owner's screenshot, caught up (`_catch_up_sell`): the sale is
        # the pair's newest row, so the balance NOW stands in for after it.
        wallet, tok, venue, live = JANDI_W, JANDI_TOK, "Raydium", False
        at = now - (5 * 3600 + 53 * 60)
        b_qty = 288.0 / 0.0000342 / 0.99
        before = {"qty": b_qty, "cost_usd": 309.0 / 0.99,
                  "priced_qty": b_qty, "realised_usd": 0.0, "buys": 1,
                  "opened_ts": at - 7 * 60}
        qty, usd, held = 0.99 * b_qty, 288.0, 0.01 * b_qty
        after = {"qty": held, "cost_usd": 309.0 / 0.99 - 309.0,
                 "priced_qty": held, "realised_usd": -21.0}
    else:                                   # no OPEN bag on record
        before, after = None, None
        qty, usd, held = 2_844_000.0, 310.0, 5_281_000.0
    # "busy": a pair past the live fold's cap -- its bag is NOT READ live
    # (`app._ledger_bag`'s "busy"), said as that, never as a failed read.
    from services.wallet_ledger import LIVE_BAG_MAX_ROWS
    busy = LIVE_BAG_MAX_ROWS if kind == "busy" else None
    ch = trackprefs.position_change("sell", qty=qty, usd=usd, held=held,
                                    before=before, after=after, at=at,
                                    ledger_unread=bool(busy), ledger_busy=busy)
    if late:
        ch["traded_since"] = True
    sol = (usd / SOL_PX) if (live and usd) else 0.0
    with nicknames(NAMES), public_url():
        body = alerts.sell_card(wallet, tok, sol, usd, qty, venue, {},
                                held or 0.0, None, SOL_PX if live else 0.0,
                                verdict=verdict, change=ch, sig=SIG)
    return tracked_trade(body, wallet=wallet, mint=tok["mint"])


def tracked_transfer(dest: str) -> tuple[str, dict]:
    """M6 exactly as `alerts.deliver_transfer` builds it: to a known
    exchange with a fresh stored price, to a plain wallet with no price,
    the whole bag to a nicknamed wallet caught up late on a stale price,
    or -- live -- with the ledger's bag after it unread (`cost_unread`)."""
    import alerts
    now = int(time.time())
    kw = dict(sig=SIG, opened_ts=now - 6 * 3600, cost_out=440.0, at=now)
    if dest == "exchange":
        to, qty, share = BUYER, 4_036_000.0, 0.4
        kw["price"] = {"price_usd": 0.000273, "ts": now - 120}
    elif dest == "wallet":
        to, qty, share = OTHER, 4_036_000.0, 0.4
    elif dest == "unread":
        to, qty, share = OTHER, 4_036_000.0, 0.4
        kw.update(cost_out=None, cost_unread=True,
                  price={"price_usd": 0.000273, "ts": now - 120})
    else:
        to, qty, share = CALID, 10_090_000.0, 1.0
        kw.update(cost_out=BAG["cost_usd"], at=now - 2 * 3600,
                  opened_ts=now - 30 * 3600,
                  price={"price_usd": 0.000150, "ts": now - 3 * 3600})
    with nicknames(NAMES), public_url():
        body = alerts.transfer_card(UNCLE, BOCCA_TOK, qty, share, to,
                                    verdict=INCONSISTENT, **kw)
    return tracked_trade(body)


def tracked_received(case: str, *, room=DM_ROOM,
                     state=None) -> tuple[str, dict]:
    """🪂 AIRDROP / ✨ MINTED through `alerts.received_card` with exactly
    what `deliver_received` passes it -- `enrich.token`'s answer with the
    mint, the row's quantity, kind, sender and `recipients`
    (`flows.read`), the stored snapshot `inbound_price` returned (always
    under 24h old: an older or missing one never reaches a card), the
    signature and the chain time -- then this room's meta and the
    standalone keyboard (`alert_buttons(track=True)`), as `deliver` sends
    it. `verdict` stands in for the stored verdict row `received_card`
    reads."""
    import alerts
    now = int(time.time())
    tok = {**BOCCA_TOK, "mint": BOCCA}
    kw = dict(sig=SIG, at=now, verdict=INCONSISTENT)
    if case == "airdrop":
        kind, qty, sender, n = "airdrop", 4_036_000.0, CALID, 41
        kw["price"] = {"price_usd": 0.000273, "ts": now - 120}
    elif case == "airdrop_aged":
        kind, qty, sender, n = "airdrop", 9_100_000.0, OTHER, 6
        kw["price"] = {"price_usd": 0.000150, "ts": now - 5 * 3600}
    else:
        # A mint has no sender in the payload (`fromUserAccount` empty):
        # `flows.read` stores no counterparty and no recipient count.
        kind, qty, sender, n = "mint", 20_000_000.0, None, None
        kw["price"] = {"price_usd": 0.000109, "ts": now - 60}
    with nicknames(NAMES), public_url(), room_state(state):
        body = alerts.received_card(UNCLE, tok, qty, kind, sender,
                                    recipients=n, **kw)
        # `deliver` adds no room context to a single wallet's card any more
        # (the tracked trade cards, owner 2026-10-14): the body is the text.
        text = body
        kb = alerts.alert_buttons(room["deliver_to"], BOCCA, UNCLE,
                                  track=alerts.ck_kind_tracks(kind))
    return text, kb


def tracked_followup(state: str) -> tuple[str, dict]:
    """M8b through `alerts.followup_card` and its copy row
    (`alerts.followup_buttons`): up, rugged, no price at the alert, or no
    price readable now; a USDC-paid buy, a buy nobody could size, and the
    follow-up of a confluence card.

    The row is the one `app._schedule` writes from `app.evaluate`
    (`app._followup_sizes`): a SOL-paid buy stores its SOL AND its dollar
    size; a USDC buy stores sol_spent 0 and the dollars; an unpriced buy
    neither; a confluence no wallet and no size (`app._confluence`)."""
    import alerts
    f = {"created_ts": int(time.time()) - 3600, "price0": 0.000109,
         "mcap0": 109_000.0, "sol_spent": 7.3, "usd_spent": 7.3 * 150.0,
         "symbol": "BOCCA", "wallet": UNCLE, "mint": BOCCA, "kind": "buy"}
    tok = {**BOCCA_TOK, "price_usd": 0.000134, "mcap": 134_000.0}
    if state == "rugged":
        tok.update(price_usd=0.000003, mcap=3_300.0)
    elif state == "no baseline":
        f.update(price0=None, mcap0=None)
    elif state == "unread":
        tok.update(price_usd=0, mcap=None)
    elif state == "usdc":
        f.update(sol_spent=0.0, usd_spent=14_000.0)
    elif state == "unpriced":
        f.update(sol_spent=0.0, usd_spent=None)
    elif state == "confluence":
        f.update(wallet=None, sol_spent=0.0, usd_spent=None,
                 kind="confluence")
    with nicknames(NAMES), public_url():
        text = alerts.followup_card(f, tok, 150.0, verdict=INCONSISTENT)
    return text, alerts.followup_buttons(f)


def _crowd_conf(side: str, many: bool = False) -> dict:
    """A `services/confluence.evaluate` result, hand-written to its shape:
    `tier` = min(independent, 5) and `trades` = the members' `n` summed --
    the five-wallet fixture once kept tier 3 and 4 trades, so the gallery's
    card lacked the STRONG head and the "6 buys" production prints.

    Each member carries what `window_rows` + `attach_bags` + `evaluate`
    give it -- the net kept (`kept`), the share moved back, and the bag:
    a seller its `share` (None = never seen buying), a buyer its `growth`
    and `first_on_record` -- and `combined_usd` is the sum of what each
    KEPT, as `evaluate` sums it. The five-wallet crowd has one member that
    sold a quarter of its buy back inside the window."""
    from services import confluence as CF
    now = int(time.time())
    sell = side == "sell"

    def member(wallet, usd, n, ago, *, against=0.0, share=None, growth=None,
               first=False, linked=False, unpriced=0):
        m = {"wallet": wallet, "n": n, "usd": usd, "unpriced": unpriced,
             "qty": 1000.0, "against_qty": against,
             "first_ts": now - ago - 60 * (n - 1), "last_ts": now - ago}
        m["net_qty"], m["net_usd"] = CF.kept(m)
        m["moved_back"] = CF.moved_back(m)
        if sell:
            m["share"] = share
        else:
            m.update(growth=growth, first_on_record=first)
        m.update(linked=linked, group=0 if linked else None)
        return m

    ws = [member(UNCLE, 3100.0, 1, 60, share=0.6, growth=0.35),
          member(CALID, 2000.0, 2, 200, share=1.0, first=True),
          member(OTHER, 1100.0, 1, 400)]
    if many:
        ws += [member(WHALE2, 900.0, 1, 30, linked=True, unpriced=1),
               member(FUNDER, 700.0, 1, 20, against=250.0, linked=True,
                      growth=0.8)]
    first = min(m["first_ts"] for m in ws)
    last = max(m["last_ts"] for m in ws)
    conf = {"side": side, "chain": "solana", "token": BOCCA,
            "wallets": ws, "unpriced": [], "below": 0, "netted": 0,
            "light": 0, "independent": 3, "need": CF.floor_wallets(side),
            "tier": 3, "linked_groups": [], "linked_wallets": 0,
            "note": None,
            "combined_usd": round(sum(m["net_usd"] for m in ws), 2),
            "trades": sum(m["n"] for m in ws),
            "first_ts": first, "last_ts": last, "span_s": last - first,
            "window_s": 3600, "min_usd": 500,
            "sold_pct": (round(100.0 * CF.sold_share_bar(), 2) if sell
                         else None)}
    if many:
        conf.update(independent=4, tier=4, linked_wallets=2,
                    linked_groups=[{"wallets": [WHALE2, FUNDER],
                                    "evidence": "share a funder"}],
                    note="Probably one operator, from observable evidence.",
                    unpriced=[{"wallet": DORMANT, "n": 1, "usd": None,
                               "unpriced": 1, "qty": 1000.0,
                               "against_qty": 0.0, "first_ts": now - 10,
                               "last_ts": now - 10, "net_qty": 1000.0,
                               "net_usd": None, "moved_back": None}])
    return conf


_CROWD_VERDICTS = {UNCLE: INCONSISTENT, OTHER: {"trader_quality": "CONSISTENT"}}


def crowd(side: str, *, many: bool = False,
          state: dict | None = None) -> tuple[str, dict]:
    """M12/M13 through `alerts.confluence_card` as `alerts.deliver` sends a
    crowd card (DYOR alone in the meta; copy CA, venues, the track
    button). `many`: five members, a funder-linked pair counted once, and
    one unpriced wallet -- the "and N more" line."""
    import alerts
    from audit import cardkit
    conf = _crowd_conf(side, many)
    with nicknames(NAMES), public_url(), room_state(state or OFF):
        body = alerts.confluence_card(conf, BOCCA_TOK,
                                      verdicts=_CROWD_VERDICTS)
        kb = alerts.alert_buttons(-100, BOCCA, None)
    return cardkit.for_room(body, dyor=True), kb


def crowd_home(side: str = "buy") -> tuple[str, dict]:
    """M12/M13, the HOME GROUP's copy, through the production path: the card
    and the keyboard `app._confluence` builds (`alert_buttons(...,
    track=False)`: Copy CA and the venues, no Track button -- one dispatch
    can reach several home rooms) handed to `wallet_alpha_alerts.
    multiple_wallets` / `distribution`, and read back from the dispatch
    the way `app._ops_send` reads it (`meta['reply_markup']`). The gallery
    showed the per-room keyboard while the home group got none."""
    import asyncio
    import alerts
    import services.wallet_alpha_alerts as wa
    conf = _crowd_conf(side)
    send = wa.distribution if side == "sell" else wa.multiple_wallets
    # No store here: nothing was said before (nor inside the cooldown), the
    # home room is routed.
    saved = wa._already_said, wa._cooling, wa._home_routed, wa._reached
    wa._already_said = lambda *a, **k: None
    wa._cooling = lambda *a, **k: None
    wa._home_routed = lambda: None
    wa._reached = lambda got: []
    try:
        with nicknames(NAMES), public_url():
            text = alerts.confluence_card(conf, BOCCA_TOK,
                                          verdicts=_CROWD_VERDICTS)
            return asyncio.run(_capture_alpha(
                send, conf, text=text,
                markup=alerts.alert_buttons(0, BOCCA, None, track=False)))
    finally:
        (wa._already_said, wa._cooling, wa._home_routed,
         wa._reached) = saved


# ------------------------------------------------------------- registry ---

@dataclass
class Fixture:
    name: str
    build: Callable[[], tuple]
    budget: str = "alert"
    kind: str | None = None
    traits: frozenset = field(default_factory=frozenset)
    wallet: str | None = None
    mint: str | None = None
    state: dict | None = None
    reply_to: str | None = None
    group: str = ""
    v3: bool = True
    renderer: str = ""
    note: str = ""


def _f(name, build, **kw) -> Fixture:
    kw.setdefault("traits", frozenset())
    if isinstance(kw["traits"], (set, list, tuple)):
        kw["traits"] = frozenset(kw["traits"])
    return Fixture(name, build, **kw)


OFF, ON, PAUSED = {"tracking": False}, {"tracking": True, "expires_in": 32100}, \
    {"tracking": False, "status": "paused"}
DNF = {"trader_quality": "UNPROVEN", "concerns": ["DETERIORATING"],
       "follow_state": "DO_NOT_FOLLOW", "follow_basis": "bad_record",
       "follow_why": "deteriorating: lifetime expectancy +$149/position, "
                     "but the last 90 days realised -$2.0K",
       "lifetime_quality": "PROVEN", "recent_form": "WEAK"}
#: A tracked card continuing a position (sell, move, follow-up): no track
#: button. A crowd card: DYOR in its meta, the track button last.
_REPLY = {"token", "single_wallet", "tracked", "reply"}
_CROWD = {"token", "crowd", "tracked", "unsolicited"}
#: A tracked TRADE card (owner 2026-10-14, `cardkit.trade_card`): no
#: room context and no DYOR; a buy carries the track button, a reply not.
_TRADE_BUY = {"token", "single_wallet", "trade", "unsolicited"}
_TRADE_REPLY = {"token", "single_wallet", "trade", "reply"}

#: Binance's hot wallet (`audit/known_services`): a first funder whose
#: STORED kind is an exchange.
FUNDER_CEX = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"


def _full_raw() -> dict:
    """A full-tier buy's five reads for a good wallet: its rhythm, six
    tracked buys, an early buyer in two excavated winners, its worth as its
    own watch alert stored it three days ago (in two ROOMS -- one event),
    and its first funder with the kind the worker stored."""
    from intel import funder_kind as FK
    now = int(time.time())
    return brief_raw(
        now, facts={"first_tx_ts": now - 400 * DAY_S, "tx_count": 3120,
                    "tx_count_exact": 1, "early_winners": 2},
        intel=[{"token": "W1", "computed_at": now - 3 * DAY_S,
                "worth_usd": 84_000.0, "worth_kind": "exact",
                "dormancy_class": None, "event": 11},
               {"token": "W1", "computed_at": now - 3 * DAY_S,
                "worth_usd": 84_000.0, "worth_kind": "exact",
                "dormancy_class": None, "event": 11}],
        funder={"src": FUNDER_CEX, "ts": now - 200 * DAY_S, "is_exchange": 1,
                "kind": FK.EXCHANGE, "rule_version": FK.RULE_VERSION})


def _dormant_raw() -> dict:
    """A wallet that traded every 3 days for three months, then went quiet
    45 days before this buy; its own watch alerts stored two earlier
    wake-ups -- one alerted in TWO rooms (two rows, one event) -- and this
    waking's own watch row minutes ago, which is not a prior one."""
    now = int(time.time())
    wake = {"worth_usd": None, "worth_kind": None, "dormancy_class": "dormant"}
    return brief_raw(
        now, every_s=3 * DAY_S, newest_s=45 * DAY_S,
        intel=[{**wake, "token": "NOW", "computed_at": now - 600,
                "event": 30},
               {**wake, "token": "A", "computed_at": now - 120 * DAY_S,
                "event": 21},
               {**wake, "token": "A", "computed_at": now - 120 * DAY_S,
                "event": 21},
               {**wake, "token": "B", "computed_at": now - 200 * DAY_S,
                "event": 12}])


def _young_raw() -> dict:
    """A wallet RayTrack has two trades of, three days old by its first
    transaction: no rhythm yet, no tracked buy."""
    now = int(time.time())
    return brief_raw(now, every_s=DAY_S, newest_s=6 * 3600, trades=2,
                     entries=[], facts={"first_tx_ts": now - 3 * DAY_S,
                                        "tx_count": 41, "tx_count_exact": 1,
                                        "early_winners": 0})


def _thin_dormant_raw() -> dict:
    """Two trades two days apart, then quiet for 60 days: a silence with no
    rhythm to measure it against (one prior gap)."""
    now = int(time.time())
    return brief_raw(now, every_s=2 * DAY_S, newest_s=60 * DAY_S, trades=2,
                     entries=[], facts={"first_tx_ts": now - 90 * DAY_S,
                                        "tx_count": 41, "tx_count_exact": 1,
                                        "early_winners": 0})


def _tier(name, build, *, budget="trade_detail", note="", **kw):
    return _f(name, build, budget=budget, kind="buy", traits=_TRADE_BUY,
              wallet=kw.pop("wallet", UNCLE), mint=BOCCA, state=OFF,
              group="5A Tracked wallets · size tiers",
              renderer="alerts.buy_card", note=note, **kw)


TIER_FIXTURES: list[Fixture] = [
    _tier("tracked buy tier · compact, $420 (today's card exactly)",
          lambda: tracked_buy(state=OFF, sol=2.8, usd=2.8 * SOL_PX,
                              verdict=GOOD_ROW),
          budget="trade", note="under $500: no 🧠, no figure"),
    _tier("tracked buy tier · standard, $750 by a good wallet",
          lambda: tracked_buy(state=OFF, sol=5.0, usd=5.0 * SOL_PX,
                              verdict=GOOD_ROW), note="🧠 line"),
    _tier("tracked buy tier · standard, $750 with no record yet",
          lambda: tracked_buy(state=OFF, sol=5.0, usd=5.0 * SOL_PX,
                              verdict={}), note="never 'bad'"),
    _tier("tracked buy tier · detailed, $2.2k worth watching",
          lambda: tracked_buy(state=OFF, sol=14.6, usd=14.6 * SOL_PX,
                              verdict=WATCH_ROW), note="Wallet box + 🧭"),
    _tier("tracked buy tier · full, $7.5k by a good wallet with signals",
          lambda: tracked_buy(state=OFF, sol=50.0, usd=50.0 * SOL_PX,
                              verdict=GOOD_ROW, tok=LIQ_TOK, raw=_full_raw(),
                              market={"volume24h": 1_240_000.0,
                                      "created_ts": int(time.time())
                                      - 3 * DAY_S}),
          note="Signals box, market context"),
    # THE TOP TIER (owner, 2026-10-28: "above 10k even better"): BIG BUY on
    # line 1; the chart rides as the message's preview, outside the text.
    _tier("tracked buy tier · major, $15k BIG BUY by a good wallet",
          lambda: tracked_buy(state=OFF, sol=100.0, usd=100.0 * SOL_PX,
                              verdict=GOOD_ROW, tok=LIQ_TOK, raw=_full_raw(),
                              market={"volume24h": 1_240_000.0,
                                      "created_ts": int(time.time())
                                      - 3 * DAY_S}),
          note="BIG BUY, Signals box, chart preview"),
    # The LARGEST card buy_card can build (review, 2026-10-21: no fixture
    # built it, and it was 21 lines against a 20-line budget): a full BUY
    # MORE with its 💡 note, a 5-row Wallet box, a 3-row Signals box, the
    # 🧭 line and a late line.
    _tier("tracked buy more tier · full, late, with its 💡 note",
          lambda: tracked_add(state=OFF, scale=4.0, pos=_dca_pos(4.0),
                              verdict=GOOD_ROW, raw=_full_raw(),
                              market={"volume24h": 1_240_000.0,
                                      "created_ts": int(time.time())
                                      - 3 * DAY_S},
                              late_s=2 * 3600),
          note="the largest tiered card: TRADE_DETAIL's 22 lines"),
    _tier("tracked buy tier · dormant wallet at $700, lifted to detailed",
          lambda: tracked_buy(state=OFF, sol=round(700 / SOL_PX, 2),
                              usd=round(700 / SOL_PX, 2) * SOL_PX,
                              verdict=DORMANT_ROW, raw=_dormant_raw()),
          note="dormant care: Activity leads"),
    _tier("tracked buy tier · dormant on thin history: unverified, not refuted",
          lambda: tracked_buy(state=OFF, sol=8.0, usd=8.0 * SOL_PX,
                              verdict=THIN_ROW, raw=_thin_dormant_raw()),
          note="never 'not dormant for it'"),
    _tier("tracked buy tier · thin history, no record: too early to judge",
          lambda: tracked_buy(state=OFF, sol=10.0, usd=10.0 * SOL_PX,
                              verdict={}, raw=_young_raw()),
          note="never weak or bad"),
    _tier("tracked buy tier · every read failed: not judged, says less",
          lambda: tracked_buy(state=OFF, sol=10.0, usd=10.0 * SOL_PX,
                              verdict={}, verdict_read=False, raw={}),
          note="a failed read is not a finding"),
    _tier("tracked buy tier · unpriced stays compact",
          lambda: tracked_buy(state=OFF, usd=None, px=0.0, verdict=GOOD_ROW),
          budget="trade", note="size unknown: no tier"),
    # Was "a floor ... usd=600.0": since the accuracy lane, `flows.value_leg`
    # leaves a SOL side it cannot price UNPRICED whole beside stables -- it
    # never hands the stables as a floor -- so `app.evaluate` passes usd None
    # here (wf/integrate-3: the fixture mirrors that production payload).
    _tier("tracked buy tier · SOL side unpriced beside stables stays compact",
          lambda: tracked_buy(state=OFF, sol=3.0, usd=None, px=0.0,
                              stable=600.0, stable_sym="USDC",
                              qty=5_500_000.0, verdict=GOOD_ROW),
          budget="trade", note="no SOL price: the whole buy is unpriced"),
]

ALERT_FIXTURES: list[Fixture] = [
    # 5A M1 -- watch first buy
    _f("watch first buy · proven dormant whale · watching room",
       lambda: watch_card(watch_hit(), OFF), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert"),
    _f("watch first buy · this room is tracking it",
       lambda: watch_card(watch_hit(), ON), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=ON, group="5A Watch alerts",
       renderer="render.watch_alert"),
    _f("watch first buy · tracking paused",
       lambda: watch_card(watch_hit(), PAUSED), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=PAUSED, group="5A Watch alerts",
       renderer="render.watch_alert"),
    _f("watch first buy · home copy (no room mark, copy row only)",
       lambda: home_copy(watch_hit()), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=BUYER, mint=ASTEROID, group="5A Watch alerts",
       renderer="ops.cards.wallet_alert"),
    _f("watch first buy · DO NOT FOLLOW",
       lambda: watch_card(watch_hit(intel={**watch_hit()["intel"],
                                           "verdict": DNF}), OFF),
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="H13"),
    _f("watch first buy · unpriced (no figure, Got row)",
       lambda: watch_card(watch_hit(buyUsd=None), OFF), kind="buy",
       budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="H1"),
    # The card /testalert sends (commands.py prefixes a SAMPLE line above
    # it), from the one payload builder the command reads, as the home
    # rooms get it (`commands.sample_alert_card` -> ops.cards.wallet_alert:
    # no "since you watched", the copy row only).
    _f("watch first buy · /testalert sample",
       lambda: home_copy(_testalert_hit()), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=_SAMPLE_OWNER, mint=_SAMPLE_MINT,
       group="5A Watch alerts", renderer="ops.cards.wallet_alert"),
    _f("watch first buy · Base, history unread, worth a floor",
       lambda: watch_card(watch_hit(
           chain="base", mint=PEPE, owner=EVM_BUYER, sig=EVM_TX,
           symbol="PEPE", priorTxs=None, usdKnown=False, solOnlyUsd=41.2,
           nativeSymbol="ETH", labels=["fresh"], intel={},
           mcapAtWatch=None,
           # judge_base's history for a fresh 0x wallet: under 50 rows, so
           # its first transaction is read and the count is exact.
           firstTxTs=int(time.time()) - 2 * 86400, txCount=3,
           txCountExact=True,
           dashboardUrl=f"{DASH}/admin/wallets/base/{EVM_BUYER}"), OFF),
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=EVM_BUYER, mint=PEPE, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="H3 None, EVM"),
    _f("watch first buy · 36 earlier txs here, nicknamed buyer",
       lambda: watch_card(watch_hit(
           priorTxs=36, position={"txs": 37, "partial": False},
           intel={}, labels=["whale"]), OFF,
           names={BUYER: "Bonk Season Rotation Desk"}),
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="H3 36, long nickname"),
    _f("watch first buy · worth unread (whale withdrawn)",
       lambda: watch_card(watch_hit(usdKnown=False, usdTotal=0,
                                    priceError="HeliusError",
                                    labels=["whale"], intel={}), OFF),
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="H4"),
    # The $FTR report (2026-10-20): the buyer paid, the tokens went to
    # another wallet. The buyer's own history is unknown (no "first buy");
    # the recipient's account had none before, said on the Sent to row.
    _f("watch first buy · delivered to another wallet (Sent to row)",
       lambda: watch_card(watch_hit(
           owner=FTR_PAYER, mint=FTR, symbol="FTR", buyUsd=2500.45,
           qty=6_412_885.44, priorTxs=None, recipient=FTR_TO,
           recipientPriorTxs=0, labels=["whale"], intel={},
           reasons=["wallet holds $312,000 across everything"],
           mcapAtWatch=None,
           dashboardUrl=f"{DASH}/admin/wallets/solana/{FTR_PAYER}"), OFF),
       # A $2.5k buy is a DETAIL card (`render.watch_tier`, 2026-10-21).
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=FTR_PAYER, mint=FTR, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="$FTR, Sent to"),
    # 5A M2 -- watch top-up
    _f("watch top-up · light top-up of $HIGGS (reply)",
       lambda: watch_card(dca_hit(), ON), kind="add",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=ON, group="5A Watch alerts",
       renderer="render.watch_dca",
       reply_to="🟢 BUY $9.1k · $HIGGS"),
    # The $FTR shape again, as a top-up: every summed clip went to the one
    # wallet (`watch._hold`'s pendingSentTo). `ftr_delivered_dca` carries
    # what `watch._note` really sends for it (a test holds the two together).
    _f("watch top-up · delivered to another wallet (Sent to row)",
       lambda: watch_card(ftr_delivered_dca(), ON),
       kind="add",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=FTR_PAYER, mint=FTR, state=ON, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $2.5k · $FTR",
       note="$FTR, Sent to"),
    # A whale's top-up with a walked position: the card's money is the BAG
    # ("Holds $7.1k"), not the wallet's worth, so the WHO says "wallet" --
    # "Proven dormant whale" over $7.1k claimed a $312k it never printed.
    _f("watch top-up · heavy accumulation, 2 clips summed, proven",
       lambda: watch_card(dca_hit(
           worth={**DCA_WORTH, "usdTotal": 312_000.0, "positionCount": 9},
           owner=BUYER, mint=ASTEROID, symbol="ASTEROID",
           labels=["dormant_10d", "whale"], buys=2, nth=37, buyUsd=1000.0,
           clips=[{"usd": 500.0, "ts": int(time.time()) - 60},
                  {"usd": 500.0, "ts": int(time.time())}],
           qty=2_350_000.0, position=walked(37, 3, 7100.0, 6100.0),
           mcap=4_900_000.0, mcapAtWatch=4_500_000.0,
           token={"mcap": 4_900_000.0, "price": 0.0049,
                  "liquidity": 332_000.0, "volume24h": 1_800_000.0,
                  "change24h": 45.0, "pairCreatedAt": None},
           intel={"verdict": watch_hit()["intel"]["verdict"],
                  "verdict_read": True,
                  "first_buy_dormancy": {
                      "classification": "dormant", "confidence": 93.0,
                      "verdict": "verified", "gap_sec": 33 * 86400,
                      "headline": "😴 DORMANT"},
                  "conviction": {"score": 81.0, "band": "high",
                                 "headline": "🔥 HEAVY ACCUMULATION",
                                 "metrics": {"position_usd": 7100.0,
                                             "previous_position_usd": 6100.0,
                                             "position_change_pct": 16.4,
                                             "buys": 37, "sells": 3}}},
           dashboardUrl=f"{DASH}/admin/wallets/solana/{BUYER}"), OFF),
       kind="add", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $4.2k · $ASTEROID",
       note="whale only beside worth"),
    # The first buy's check refuted dormancy (its card said Re-entry): the
    # top-up in the same thread says the same, from what alert_intel stored.
    _f("watch top-up · first buy's check said re-entry",
       lambda: watch_card(dca_hit(intel={
           **dca_hit()["intel"],
           "first_buy_dormancy": {"classification": "re_entry",
                                  "confidence": 64.0, "verdict": "likely",
                                  "gap_sec": 11 * 86400,
                                  "headline": "↩️ RE-ENTRY"}}), ON),
       kind="add", traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=ON, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $9.1k · $HIGGS"),
    # Floors happen HERE: only `_note` sets buyUsdIsFloor (a held clip
    # nobody could price), never a first buy.
    _f("watch top-up · clips summed, one unpriced (a floor)",
       lambda: watch_card(dca_hit(
           buyUsdIsFloor=True, buys=2,
           clips=[{"usd": 548.0, "ts": int(time.time()) - 120},
                  {"usd": 0.0, "ts": int(time.time()), "unpriced": True}]),
           OFF),
       kind="add", traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=OFF, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $9.1k · $HIGGS",
       note="H2"),
    # Position unread (no walk, so no conviction metrics) and the first
    # buy's worth cache expired: no worth was read for this add, and the
    # card says so rather than "could not be read just now".
    _f("watch top-up · position unread, worth not re-read",
       lambda: watch_card(dca_hit(
           worth=None, position=None, intel=UNSCORED, nth=3, buys=2,
           buyUsd=1_640.0,
           clips=[{"usd": 900.0, "ts": int(time.time()) - 300},
                  {"usd": 740.0, "ts": int(time.time())}]), OFF),
       kind="add", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=OFF, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $9.1k · $HIGGS"),
    # Fully unpriced: no figure, and the summed quantity of the clips.
    _f("watch top-up · fully unpriced (Got row)",
       lambda: watch_card(dca_hit(
           buyUsd=0.0, buyUsdIsFloor=True, buys=2, qty=1_024_000.0,
           clips=[{"usd": 0.0, "ts": int(time.time()) - 60,
                   "unpriced": True},
                  {"usd": 0.0, "ts": int(time.time()), "unpriced": True}]),
           OFF),
       kind="add", traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=OFF, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $9.1k · $HIGGS",
       note="H1"),
    # Base: the chain rides in `_note`'s payload, so every link is Base's.
    _f("watch top-up · Base (chain carried, position not walked)",
       lambda: watch_card(evm_dca_hit(), OFF),
       kind="add", budget="detail",
       traits={"token", "single_wallet", "unsolicited",
                           "watching_room"},
       wallet=EVM_BUYER, mint=PEPE, state=OFF, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $4.1k · $PEPE",
       note="EVM"),
    _f("watch top-up · home copy",
       lambda: home_copy(dca_hit()), kind="add",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=DORMANT, mint=HIGGS, group="5A Watch alerts",
       renderer="ops.cards.wallet_alert"),
    # SIZE TIERS (owner, 2026-10-21: "If a wallet aped 1k, it should pop a
    # decent alert with decent history, if its 500, it should be okayish
    # ... if its 1k-5k, a lot detailed, if its 5k+ ... detailed analysis
    # ... I want my dormant wallets to be handled with care"). Under $1k
    # the v3 card exactly; $1k+ or any dormant first buy, a DETAIL card.
    _f("watch tier · compact $320 freshie (the v3 card, exactly)",
       lambda: watch_card(tier_hit(320.0, ["fresh"]), OFF), kind="buy",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier compact"),
    _f("watch tier · standard $780 proven whale (still the v3 card)",
       lambda: watch_card(tier_hit(780.0, ["whale"],
                                   verdict=GOOD_VERDICT), OFF),
       kind="buy",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier standard"),
    _f("watch tier · unpriced, not dormant (stays compact)",
       lambda: watch_card(tier_hit(None, ["whale"]), OFF), kind="buy",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier compact, unpriced"),
    # The judge's own shape for a cap that cannot hold its buy (.493,
    # `watch._market_at`): the WHOLE reading dropped, only the rejection
    # kept -- so the card says the two disagree, never which is wrong.
    _f("watch tier · full $5.0k, the cap does not fit the buy",
       lambda: watch_card(detailed_hit(
           buyUsd=5_000.0, mcap=None, token={"misread": MISREAD},
           marketMisread=MISREAD), OFF),
       kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="cap_fits, marketMisread"),
    _f("watch tier · detailed $2.4k good wallet (Wallet box, 🧭)",
       lambda: watch_card(detailed_hit(), OFF), kind="buy",
       budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier detailed"),
    _f("watch tier · detailed $2.4k Base buy (chain-built record)",
       lambda: watch_card(evm_detailed_hit(), OFF), kind="buy",
       budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=EVM_BUYER, mint=PEPE, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier detailed, EVM record"),
    _f("watch tier · full $7k whale, no record yet (Wallet + Signals)",
       lambda: watch_card(full_hit(buyUsd=7000.0), OFF), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier full"),
    # $10k+ (owner, 2026-10-28): BIG BUY, the venue row, the chart preview.
    _f("watch tier · BIG BUY $12k whale, no record yet (Wallet + Signals)",
       lambda: watch_card(full_hit(), OFF), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=BUYER, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="tier major"),
    _f("watch tier · BIG BUY $12k whale · home copy",
       lambda: home_copy(full_hit()), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=BUYER, mint=ASTEROID, group="5A Watch alerts",
       renderer="ops.cards.wallet_alert", note="tier full, home"),
    _f("watch tier · $600 dormant, thin history (unverified, too early)",
       lambda: watch_card(thin_dormant_hit(), OFF), kind="buy",
       budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=DORMANT, mint=ASTEROID, state=OFF, group="5A Watch alerts",
       renderer="render.watch_alert", note="dormant lift, spec 5"),
    _f("watch tier · $600 dormant, thin history · home copy",
       lambda: home_copy(thin_dormant_hit()), kind="buy", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=DORMANT, mint=ASTEROID, group="5A Watch alerts",
       renderer="ops.cards.wallet_alert", note="dormant lift, home"),
    _f("watch tier · detailed $2.6k top-up of a dormant wallet",
       lambda: watch_card(dca_hit(
           buyUsd=2_600.0, clips=[{"usd": 2_600.0, "ts": int(time.time())}],
           intel={**dca_hit()["intel"], "verdict": GOOD_VERDICT,
                  "past": wh_past(), "calls": dict(WH_CALLS)}), ON),
       kind="add", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "watching_room"},
       wallet=DORMANT, mint=HIGGS, state=ON, group="5A Watch alerts",
       renderer="render.watch_dca", reply_to="🟢 BUY $9.1k · $HIGGS",
       note="tier detailed, top-up"),
    _f("watch tier · detailed $2.6k top-up · home copy",
       lambda: home_copy(dca_hit(
           buyUsd=2_600.0, clips=[{"usd": 2_600.0, "ts": int(time.time())}],
           intel={**dca_hit()["intel"], "verdict": GOOD_VERDICT,
                  "past": wh_past(), "calls": dict(WH_CALLS)})),
       kind="add", budget="detail",
       traits={"token", "single_wallet", "unsolicited", "home_copy"},
       wallet=DORMANT, mint=HIGGS, group="5A Watch alerts",
       renderer="ops.cards.wallet_alert", note="tier detailed, home"),
    # 5A M3-M6 -- the tracked TRADE cards (owner 2026-10-14: "take
    # reference from second image"), measured by the TRADE budget: a buy is
    # a first card (the tracking button), a sell or a move a reply.
    _f("tracked buy · $Tailing first buy on PumpSwap (the owner's reference)",
       lambda: tracked_buy(state=OFF, wallet=MITCH, tok=TAILING_TOK,
                           sol=2.98, usd=round(2.98 * 106.8, 2),
                           qty=23_332_355.09, px=106.8, verdict={}),
       budget="trade", kind="buy", traits=_TRADE_BUY, wallet=MITCH,
       mint=TAILING, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card", note="owner's model, not assessed"),
    # CHANGED (owner, 2026-10-21: "If a wallet aped 1k, it should pop a
    # decent alert with decent history"): M3 is a $1.1k buy, so production
    # sends it as the DETAILED card now -- measured by TRADE_DETAIL, built
    # by the same tier decision and brief app.evaluate uses.
    _f("tracked buy · UncleWhale, paid in SOL",
       lambda: tracked_buy(state=OFF), budget="trade_detail", kind="buy",
       traits=_TRADE_BUY, wallet=UNCLE, mint=BOCCA, state=OFF,
       group="5A Tracked wallets", renderer="alerts.buy_card"),
    _f("tracked buy · liquidity from a reading already taken",
       lambda: tracked_buy(state=OFF, tok=LIQ_TOK), budget="trade_detail",
       kind="buy", traits=_TRADE_BUY, wallet=UNCLE, mint=BOCCA, state=OFF,
       group="5A Tracked wallets", renderer="alerts.buy_card"),
    # A USDC buy moves no SOL: the leg's native side is the fee (under the
    # trade floor, never printed as the payment) and `usd_quote` the USDC.
    # $14k: the FULL card (no cached market reading here: no age, no vol).
    _f("tracked buy · paid in USDC",
       lambda: tracked_buy(state=OFF, sol=0.00204, usd=14_000.0,
                           qty=128_440_000.0, stable=14_000.0,
                           stable_sym="USDC"),
       budget="trade_detail", kind="buy", traits=_TRADE_BUY, wallet=UNCLE,
       mint=BOCCA, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card", note="never the fee"),
    # The $FTR report (2026-10-20): paid in CASH, delivered to another
    # wallet. `app.evaluate` reads no balance for such a buy (0.0, unread),
    # and the ✊ line says where the tokens went instead of "Holds".
    _f("tracked buy · paid in CASH, delivered to another wallet",
       lambda: tracked_buy(state=OFF, wallet=FTR_PAYER,
                           tok={**BOCCA_TOK, "mint": FTR, "symbol": "FTR",
                                "price_usd": 0.00039, "mcap": 390_000.0},
                           sol=0.00215, usd=2500.0, qty=6_412_885.44,
                           stable=2500.0, stable_sym="CASH", held=0.0,
                           venue="DFlow", verdict={}, names={},
                           recipient=FTR_TO),
       # $2.5k: the DETAILED card since the size tiers (wf/integrate-3), as
       # production sends it -- measured by TRADE_DETAIL like M3.
       budget="trade_detail", kind="buy", traits=_TRADE_BUY, wallet=FTR_PAYER,
       mint=FTR, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card", note="$FTR, Sent to"),
    # The same delivered buy by a payer whose ledger already held an open
    # bag of the token (the release review): still BUY, never BUY MORE --
    # the payer's bag did not grow -- and no "was N before" / average entry
    # of a bag this buy never touched.
    _f("tracked buy · delivered to another wallet, payer holds a bag",
       lambda: tracked_buy(state=OFF, wallet=FTR_PAYER,
                           tok={**BOCCA_TOK, "mint": FTR, "symbol": "FTR",
                                "price_usd": 0.00039, "mcap": 390_000.0},
                           sol=0.00215, usd=2500.0, qty=6_412_885.44,
                           stable=2500.0, stable_sym="CASH", held=0.0,
                           venue="Jupiter", verdict={}, names={},
                           before=FTR_OWN_BAG, recipient=FTR_TO),
       budget="trade_detail", kind="buy", traits=_TRADE_BUY, wallet=FTR_PAYER,
       mint=FTR, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card", note="$FTR, Sent to, held bag"),
    # Unpriced as it reaches a card: SOL paid with no SOL price read (a
    # third-token payment moves no SOL and is under the alert floor).
    _f("tracked buy · unpriced, balance unread",
       lambda: tracked_buy(state=OFF, usd=None, px=0.0, held=0.0,
                           verdict={}, names={}),
       budget="trade", kind="buy", traits=_TRADE_BUY, wallet=UNCLE,
       mint=BOCCA, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card", note="H1, H12"),
    _f("tracked buy more · onto a held bag, with uPnL",
       lambda: tracked_add(state=ON), budget="trade_detail", kind="buy",
       traits=_TRADE_BUY, wallet=UNCLE, mint=BOCCA, state=ON,
       group="5A Tracked wallets", renderer="alerts.buy_card",
       reply_to="🟢 BUY $BOCCA on PumpSwap"),
    # The 💡 category note app.evaluate passes on every buy (`note=alerts.
    # trade_note(sigs)`): no fixture passed it, so the TRADE contract never
    # saw 💡 and production logged "[card budget] buy_card: body line
    # without one known icon" on every BUY MORE with a note (2026-10-21).
    # The $1.4k add is a detailed card now; the small add keeps 💡 on the
    # compact TRADE contract, where the live bug was.
    _f("tracked buy more · 4th buy in a week, with its 💡 note",
       lambda: tracked_add(state=ON, pos=DCA_POS), budget="trade_detail",
       kind="buy", traits=_TRADE_BUY, wallet=UNCLE, mint=BOCCA, state=ON,
       group="5A Tracked wallets", renderer="alerts.buy_card",
       reply_to="🟢 BUY $BOCCA on PumpSwap", note="💡 trade_note"),
    _f("tracked buy more · a small 4th buy, with its 💡 note (compact)",
       lambda: tracked_add(state=ON, scale=0.25, pos=DCA_POS_SMALL),
       budget="trade", kind="buy", traits=_TRADE_BUY, wallet=UNCLE,
       mint=BOCCA, state=ON, group="5A Tracked wallets",
       renderer="alerts.buy_card", reply_to="🟢 BUY $BOCCA on PumpSwap",
       note="💡 trade_note on TRADE"),
    _f("tracked buy · a token no source names",
       lambda: tracked_buy(state=OFF, tok={**BOCCA_TOK, "symbol": ""}),
       budget="trade_detail", kind="buy", traits=_TRADE_BUY, wallet=UNCLE,
       mint=BOCCA, state=OFF, group="5A Tracked wallets",
       renderer="alerts.buy_card"),
    _f("tracked buy · DO NOT FOLLOW (one word, no ⛔ line)",
       lambda: tracked_buy(state=OFF, verdict=DNF), budget="trade_detail",
       kind="buy", traits=_TRADE_BUY, wallet=UNCLE, mint=BOCCA, state=OFF,
       group="5A Tracked wallets", renderer="alerts.buy_card", note="H13"),
    # SIZE TIERS (owner, 2026-10-21: "if its 500, it should be okayish for
    # now if its 1k-5k, a lot detailed, if its 5k+ ... detailed analysis
    # ... I want my dormant wallets to be handled with care"). One card per
    # tier and per honesty case, each through the REAL tier decision,
    # `alert_brief.brief_from` over production row shapes, and buy_card.
    *TIER_FIXTURES,
    # The sells reply under the buy card. The first is the owner's
    # screenshot, caught up 5h 53m late.
    _f("tracked sell 99% · $Jandi caught up 5h 53m late (the owner's report)",
       lambda: tracked_sell("jandi", verdict=POOR_DNF), budget="trade",
       kind="sell", traits=_TRADE_REPLY, wallet=JANDI_W, mint=JANDI,
       group="5A Tracked wallets", renderer="alerts.sell_card",
       reply_to="🟢 BUY $Jandi", note="was ✂️ TRIM −$21"),
    *[_f(f"tracked {name} (reply)", (lambda k=k: tracked_sell(k)),
         budget="trade", kind="sell", traits=_TRADE_REPLY, wallet=UNCLE,
         mint=BOCCA, group="5A Tracked wallets", renderer="alerts.sell_card",
         reply_to="🟢 BUY $BOCCA on PumpSwap", note=note)
      for name, k, note in (
          ("sell 35% · a profit", "take_profit", ""),
          ("sell 20% · a loss", "trim", ""),
          ("sold all · full exit with profit", "exit", ""),
          ("sell · unpriced, realised unknown", "unpriced", "H1"),
          ("sale · balance unread, never sold all", "unread", "H12"),
          ("sell · caught up late, traded again since", "late", ""),
          ("sell · no open bag on record", "plain", ""),
          ("sell · a busy pair, its bag not read live", "busy", ""))],
    _f("tracked sell · no open bag on record · DO NOT FOLLOW (reply)",
       lambda: tracked_sell("plain", verdict=DNF), budget="trade",
       kind="sell", traits=_TRADE_REPLY, wallet=UNCLE, mint=BOCCA,
       group="5A Tracked wallets", renderer="alerts.sell_card",
       reply_to="🟢 BUY $BOCCA on PumpSwap", note="H13"),
    *[_f(f"moved out · {name} (reply)", (lambda d=d: tracked_transfer(d)),
         budget="trade", kind="moved", traits=_TRADE_REPLY, wallet=UNCLE,
         mint=BOCCA, group="5A Tracked wallets",
         renderer="alerts.transfer_card",
         reply_to="🟢 BUY $BOCCA on PumpSwap")
      for name, d in (("to a known exchange", "exchange"),
                      ("to a wallet, no stored price", "wallet"),
                      ("whole bag to a named wallet, late, stale price",
                       "named"),
                      ("the bag after it not read", "unread"))],
    # 5A -- a token arriving (airdrop / mint): standalone, Track button
    *[_f(name, (lambda c=c: tracked_received(c, state=OFF)), kind=kind,
         traits={"token", "single_wallet", "unsolicited", "tracked"},
         wallet=UNCLE, mint=BOCCA, state=OFF, group="5A Tracked wallets",
         renderer="alerts.received_card")
      for name, c, kind in (
          ("airdrop · fresh stored price · from a nicknamed sender",
           "airdrop", "airdrop"),
          ("airdrop · stored price 5h old (age said)", "airdrop_aged",
           "airdrop"),
          ("mint · priced, sender unknown", "mint", "mint"))],
    # 5A M8b -- the tracked follow-up
    *[_f(f"tracked follow-up 1h · {s} (reply)",
         (lambda s=s: tracked_followup(s)), kind="followup_tracked",
         traits=_REPLY, wallet=UNCLE, mint=BOCCA, group="5A Follow-ups",
         renderer="alerts.followup_card", reply_to="🟢 BUY $1.1k · $BOCCA")
      for s in ("up", "rugged", "no baseline", "unread", "unpriced")],
    _f("tracked follow-up 1h · usdc (reply)",
       lambda: tracked_followup("usdc"), kind="followup_tracked",
       traits=_REPLY, wallet=UNCLE, mint=BOCCA, group="5A Follow-ups",
       renderer="alerts.followup_card", reply_to="🟢 BUY $14.0k · $BOCCA",
       note="sized in dollars, never the fee"),
    _f("tracked follow-up 1h · confluence (reply)",
       lambda: tracked_followup("confluence"), kind="followup_tracked",
       traits={"token", "tracked", "reply"}, mint=BOCCA,
       group="5A Follow-ups", renderer="alerts.followup_card",
       reply_to="🔥 CONFLUENCE $6.2k · $BOCCA",
       note="no single buy followed"),
    # 5B M12/M13 -- tracked confluence and distribution
    _f("tracked confluence · 3 wallets", lambda: crowd("buy"),
       budget="digest", kind="confluence", traits=_CROWD, mint=BOCCA,
       state=OFF, group="5B Digests", renderer="alerts.confluence_card"),
    _f("tracked distribution · 3 wallets", lambda: crowd("sell"),
       budget="digest", kind="distribution", traits=_CROWD, mint=BOCCA,
       state=OFF, group="5B Digests", renderer="alerts.confluence_card"),
    _f("tracked confluence · 5 wallets, a linked pair, one unpriced",
       lambda: crowd("buy", many=True, state=ON), budget="digest",
       kind="confluence", traits=_CROWD, mint=BOCCA, state=ON,
       group="5B Digests", renderer="alerts.confluence_card",
       note="H2, H1"),
    _f("crowd · home copy", lambda: crowd_home("buy"), budget="digest",
       kind="confluence", traits=_CROWD - {"tracked"} | {"home_copy"},
       mint=BOCCA, group="5B Digests", renderer="alerts.confluence_card"),
]

# 5A M7/M8 and 5B M11/M12/M15 -- the follow-ups and the digests, on cardkit.
#: A watch follow-up replies under a watch card: no "tracked" trait (no
#: room meta from `alerts.deliver`).
_WATCH_REPLY = _REPLY - {"tracked"}
ALERT_FIXTURES += [
    _f("3x since buy · no sell seen (reply)", lambda: _multiple(),
       kind="multiple", traits=_REPLY, wallet=UNCLE,
       mint=BOCCA, group="5A Follow-ups", renderer="render.tracked_multiple",
       reply_to="🟢 BUY $1.1k · $BOCCA"),
    _f("10x since buy · exited at 8.2x, realised (reply)",
       lambda: _multiple(rung=10, now_mcap=1_090_000.0, multiple_now=10.0,
                         peak_multiple=12.4, state="EXITED", sold_share=1.0,
                         realised_usd=8100.0, exit_multiple=8.2),
       kind="multiple", traits=_REPLY, wallet=UNCLE,
       mint=BOCCA, group="5A Follow-ups", renderer="render.tracked_multiple",
       reply_to="🟢 BUY $1.1k · $BOCCA"),
    _f("10x since first buy · 3 buys, exited at a loss (reply)",
       lambda: _multiple(rung=10, buys=3, cost_usd=21_500.0,
                         now_mcap=708_500.0, multiple_now=6.5,
                         peak_multiple=10.4, state="EXITED", sold_share=1.0,
                         realised_usd=-500.0, exit_multiple=7.0),
       kind="multiple", traits=_REPLY, wallet=UNCLE,
       mint=BOCCA, group="5A Follow-ups", renderer="render.tracked_multiple",
       reply_to="➕ ADD $20.0k · $BOCCA",
       note="every multiple on the first fill; realised on average cost"),
    _f("2x since buy · sold 40%, realised unknown, FDV (reply)",
       lambda: _multiple(rung=2, now_is_fdv=True, now_mcap=228_900.0,
                         multiple_now=2.1, peak_multiple=2.1, sold_share=0.4,
                         moved_share=0.1, realised_usd=None, who=None,
                         symbol=None),
       kind="multiple", traits=_REPLY, wallet=UNCLE,
       mint=BOCCA, group="5A Follow-ups", renderer="render.tracked_multiple",
       reply_to="🟢 BUY $1.1k · $BOCCA", note="H1, no symbol"),
    _f("3x since buy · bag moved out (reply)",
       lambda: _multiple(state="TRANSFERRED", now_mcap=None),
       kind="multiple", traits=_REPLY, wallet=UNCLE,
       mint=BOCCA, group="5A Follow-ups", renderer="render.tracked_multiple",
       reply_to="🟢 BUY $1.1k · $BOCCA"),
    _f("watch follow-up 1h · added (reply)", lambda: _followup("added"),
       kind="followup", traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw"),
    # $Dacity (owner, 2026-10-21): buys nobody priced make ADDED a floor --
    # "AT LEAST", and the Buys row says how many were unpriced.
    _f("watch follow-up 1h · added, one buy unpriced (reply)",
       lambda: _followup("added", added_usd=5_000.0, buys_since=3,
                         detail={"buys_since": 3, "unpriced_buys": 1}),
       kind="followup", traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw", note="a floor says at least"),
    _f("watch follow-up 1h · sold 93% (reply)", lambda: _followup("reduced"),
       kind="followup", traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw"),
    _f("watch follow-up 6h · exited (reply)",
       lambda: _followup("exited", horizon="6h"), kind="followup",
       traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw"),
    _f("watch follow-up 1h · a sale nobody could price (reply)",
       lambda: _followup("reduced", sold_usd=None, market_pct=None,
                         detail={"sold_share_pct": None,
                                 "realised_usd": None}),
       kind="followup", traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw", note="H1"),
    _f("watch follow-up 1h · holding (reply)", lambda: _followup("holding"),
       kind="followup", traits=_WATCH_REPLY, wallet=HEEHAW_BUYER, mint=HEEHAW,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $HeeHaw"),
    _f("watch follow-up 1h · Base, nothing seen (reply)",
       lambda: _followup(
           "unknown", chain="base", wallet=EVM_BUYER, token=PEPE,
           symbol="PEPE", dashboardUrl=f"{DASH}/admin/wallets/base/"
                                       f"{EVM_BUYER}",
           basis="no further trades crossed a watched pool — on this chain "
                 "that is not evidence the wallet still holds"),
       kind="followup", traits=_WATCH_REPLY, wallet=EVM_BUYER, mint=PEPE,
       group="5A Follow-ups", renderer="render.followup",
       reply_to="🟢 BUY $4.2k · $PEPE", note="unknown is not holding"),
    _f("token tracking update · 2 trades", lambda: _tracking_update("trades"),
       budget="digest", kind="tracking", traits={"token"}, mint=HIGGS,
       group="5B Digests", renderer="render.tracking_update"),
    _f("token tracking update · a whale buy with no stored worth",
       lambda: _tracking_update("no worth"), budget="digest",
       kind="tracking", traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update",
       note="default subscription: no market read; Wallet, not Whale"),
    _f("token tracking update · 5 adds (3 shown)",
       lambda: _tracking_update("many"), budget="digest", kind="tracking",
       traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update",
       note="default subscription: no market read"),
    _f("token tracking update · an add partly unpriced, one unpriced",
       lambda: _tracking_update("unpriced"), budget="digest",
       kind="tracking", traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update", note="H1, H2"),
    _f("token tracking update · a wallet over the line",
       lambda: _tracking_update("milestone"), budget="digest",
       kind="tracking", traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update"),
    _f("token tracking update · market only",
       lambda: _tracking_update("market"), budget="digest", kind="tracking",
       traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update"),
    _f("token tracking update · market only, the index changed (FDV)",
       lambda: _tracking_update("switched"), budget="digest",
       kind="tracking", traits={"token"}, mint=HIGGS, group="5B Digests",
       renderer="render.tracking_update",
       note="cap move on the baseline's supply; no liquidity move"),
    _f("wallet tracking update", lambda: _wallet_update(), budget="digest",
       kind="tracking", traits={"single_wallet"}, wallet=UNCLE,
       group="5B Digests", renderer="render.wallet_track_update"),
    _f("wallet tracking update · a scan sighting, not a buy",
       lambda: _wallet_update(sighting=True), budget="digest",
       kind="tracking", traits={"single_wallet"}, wallet=UNCLE,
       group="5B Digests", renderer="render.wallet_track_update"),
    _f("good wallets roster", lambda: _roster(), budget="digest",
       kind="roster", group="5B Digests",
       renderer="render.roster_update_card"),
    _f("good wallets roster · count unread, only removals",
       lambda: _roster(added=False, good=None), budget="digest",
       kind="roster", group="5B Digests",
       renderer="render.roster_update_card"),
    _f("good wallets roster · 30 out, the rest counted",
       lambda: _roster(added=False, many=True), budget="digest",
       kind="roster", group="5B Digests",
       renderer="render.roster_update_card"),
    _f("good wallets roster · added back by the owner",
       lambda: _roster(added=False, demoted=False, back=True),
       budget="digest", kind="roster", group="5B Digests",
       renderer="render.roster_update_card",
       note="membership is permanent: a removal is only ever the owner's, "
            "and so is an add-back"),
    _f("good wallets roster · added back under the rule",
       lambda: _roster(added=False, demoted=False, back=True, under=True),
       budget="digest", kind="roster", group="5B Digests",
       renderer="render.roster_update_card",
       note="its old word is what it WAS; the meta counts it apart"),
    _f("good wallets roster · new wallets judged from scans",
       lambda: _roster(added=False, demoted=False, good=58,
                       new=_roster_new()),
       budget="digest", kind="roster", group="5B Digests",
       renderer="render.roster_update_card",
       note="discoveries alone send only when one is worth watching"),
    _f("good wallets roster · every section",
       lambda: _roster(new=_roster_new()), budget="digest",
       kind="roster", group="5B Digests",
       renderer="render.roster_update_card"),
    _f("good wallets roster · new count is a floor",
       lambda: _roster(added=False, demoted=False, new=_roster_new(
           1000, watch=12, at_least=True, top=1)), budget="digest",
       kind="roster", group="5B Digests",
       renderer="render.roster_update_card"),
]


# ------------------------------------------------ the skeleton contract ---

_TAG_NOISE = re.compile(
    r"&lt;\$1|[+−-]?\$[\d.,]+[kMB]?|\b\d[\d.,]*(?:%|x|h|m|d|s)?\b"
    r"|[▲▼≈]")
F_PATTERNS = {
    "F1 score": re.compile(r"\b\d{1,3}/100\b"),
    "F2 methodology": re.compile(
        r"(?i)not a wallet rating|original signal|\bbuy score\b"
        r"|conviction\s*(<b>)?\d"),
    "F3 vocabulary": re.compile(
        r"(?im)\bupdate\b|tracking update|topped up|DCA / add|\bNOTABLE\b"
        r"|^\[[A-Z ]+\]"),
    "F4 retired emoji": re.compile("[📌👤🪙🎯◆🏅🔵🟠⚪⚫❔]"),
    "F5 retired words": re.compile(
        r"Tracking:|one-off|expires in|What a wallet did|<b>Buyer</b>"
        r"|<b>CA</b>"),
    "F6 tilde money": re.compile(r"~\$"),
    "F7 ascii minus": re.compile(r"(?<![\w−+])-\$"),
    "F8 zero dollars": re.compile(r"[+−]?\$0(?![.\d])"),
}
_LINK_ROW = re.compile(r"^(<a [^>]+>[^<]+</a>( · )?){3,}$")
_TRACK_LABEL = {"on": "🔔 Track token", "ed": "⚙️ Tracking on",
                "re": "▶️ Resume tracking"}


def expected_track_label(state: dict | None) -> str | None:
    if state is None:
        return None
    if state.get("tracking"):
        return "⚙️ Tracking on"
    if (state.get("status") or "") == "paused":
        return "▶️ Resume tracking"
    return "🔔 Track token"


def tg_html_errors(text: str) -> list[str]:
    """What Telegram's HTML parser would refuse: unknown tags, unbalanced
    nesting, a bare < or &. (The same rule as tests.py's guard.)"""
    from html.parser import HTMLParser
    allowed = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
               "a", "code", "pre", "blockquote", "tg-spoiler", "span",
               "tg-emoji"}
    errs, stack = [], []

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag not in allowed:
                errs.append(f"<{tag}> is not a Telegram tag")
            stack.append(tag)

        def handle_endtag(self, tag):
            if not stack or stack[-1] != tag:
                errs.append(f"</{tag}> unbalanced")
            elif stack:
                stack.pop()
    errs += [f"bare & near {m.start()}" for m in re.finditer(
        r"&(?!(lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);)", text)]
    errs += [f"bare < near {m.start()}"
             for m in re.finditer(r"<(?![/a-zA-Z])", text)]
    P(convert_charrefs=False).feed(text)
    if stack:
        errs.append(f"unclosed {stack}")
    if len(text) > 4096:
        errs.append(f"{len(text)} characters > 4096")
    return errs


#: Line 1 of a tracked TRADE card: the icon, the bold event (and its share),
#: the ticker linked to its chart, the venue when the transaction named one.
_TRADE_HEAD = re.compile(
    r'^(?P<i>\S+) <b>(?P<t>[^<]+)</b>(?P<sep> · | )<a href="[^"]+">[^<]+</a>'
    r'(?: on [^<]+)?$')
_TRADE_EVENTS = {"buy": ("BUY", "BUY MORE", "BIG BUY"), "sell": ("SELL", "SOLD ALL"),
                 "moved": ("MOVED OUT",)}
_TRADE_VERB = {"buy": " swapped ", "sell": " sold ", "moved": " sent "}
#: F4 without 👤: the trade card's wallet line is the owner's call.
_TRADE_F = {**F_PATTERNS,
            "F4 retired emoji": re.compile("[📌🪙🎯◆🏅🔵🟠⚪⚫❔]")}


def _trade_skeleton(text: str, keyboard: dict | None, fx: Fixture) -> list:
    """Every way a tracked TRADE card breaks its own contract (owner
    2026-10-14, docs/CARD_SYSTEM_V3.md "Tracked trade cards"): T1 Telegram
    HTML, T2 the TRADE budget and skeleton (`cardkit.violations`), T3 line 1
    (icon, event word, " · " only beside a share), T4 the 👤 line links the
    wallet, T5 the sentence says what happened, T6 the CA once, the
    wallet's full address once in `Wallet <code>` under it, and NOTHING
    about the room (no DYOR, no Dashboard, no "your list" / "group list"),
    T7 the keyboard (the v3 S8/S9 rules), T8 the retired words and figures
    (F1-F11, minus 👤) and empty space.

    A size-tiered trade card (`budget="trade_detail"`, owner 2026-10-21) is
    measured by TRADE_DETAIL in T2, and its line 1 MAY carry the buy's
    dollar figure ("🟢 BUY $1.1k · $BOCCA on PumpSwap") -- the " · " then
    sits beside the figure as it sits beside a share."""
    from audit import cardkit as ck
    budget = ck.BUDGETS[fx.budget]
    out = [f"T1 {e}" for e in tg_html_errors(text)]
    out += [f"T2 {v}" for v in ck.violations(text, budget)]
    lines = text.split("\n")
    blocks = ck.shape(text)["blocks"]
    m = _TRADE_HEAD.match(lines[0])
    if not m:
        out.append("T3 line 1 is not `{icon} <b>{EVENT}</b> {ticker}[ on …]`")
    else:
        if m.group("i") != ck.TRADE_ICON.get(fx.kind or ""):
            out.append(f"T3 icon {m.group('i')} is not {fx.kind}'s")
        tag = m.group("t")
        word = re.sub(r"\s+(?:&lt;)?\d+%$", "", tag)
        if budget is ck.TRADE_DETAIL:
            word = re.sub(r"\s+\$[\d.,]+[kMB]?$", "", word)
        if word not in _TRADE_EVENTS.get(fx.kind or "", ()):
            out.append(f"T3 event {tag!r} is not a {fx.kind} word")
        if (m.group("sep") == " · ") != (word != tag):
            out.append("T3 ' · ' must sit beside a share or a figure, and "
                       "only there")
    if fx.wallet:
        href = ck.url("solana", "address", fx.wallet)
        if len(lines) < 2 or not lines[1].startswith(ck.WHO_ICON + " ") \
                or f'href="{href}"' not in lines[1]:
            out.append("T4 line 2 does not link the wallet")
    body = blocks[1] if len(blocks) > 1 else []
    if not body or _TRADE_VERB.get(fx.kind or "", "?") not in ck.visible(
            body[0]):
        out.append("T5 the body does not open with the sentence")
    foot = blocks[-1] if blocks else []
    if fx.mint and (text.count(f"<code>{fx.mint}</code>") != 1
                    or f"<code>{fx.mint}</code>" not in foot):
        out.append("T6 the CA is not once, in the foot")
    # The trader's FULL address, tap to copy, under the CA (owner,
    # 2026-10-21: "Cant even copy buyers address but only meme ca" -- the
    # 📋 copy_text button does not work on every client; <code> does).
    if fx.wallet and (text.count(f"<code>{fx.wallet}</code>") != 1
                      or f"Wallet <code>{fx.wallet}</code>" not in foot):
        out.append("T6 the wallet's full address is not once, in the foot")
    for word in ("DYOR", "your list", "group list"):
        if word in text:
            out.append(f"T6 room clutter on a trade card: {word!r}")
    # The Dashboard is a LINK on the 💊 line (the owner's "I couldn't
    # navigate"), never a meta-line word.
    if any("Dashboard" in ln and not ln.startswith("💊 ")
           for ln in text.splitlines()):
        out.append("T6 Dashboard outside the 💊 links line")
    rows = (keyboard or {}).get("inline_keyboard") or []
    copy = [b.get("copy_text", {}).get("text") for b in (rows[0] if rows
                                                         else [])]
    if fx.wallet and fx.wallet not in copy:
        out.append("T7 row 0 does not copy the wallet")
    if fx.mint and fx.mint not in copy:
        out.append("T7 row 0 does not copy the CA")
    if len(rows) > 3:
        out.append(f"T7 {len(rows)} keyboard rows > 3")
    for r in rows:
        if r and max(ck.btn_width(b.get("text")) for b in r) * len(r) > 34:
            out.append(f"T7 a row truncates: {[b.get('text') for b in r]}")
        for b in r:
            if len(str(b.get("callback_data") or "").encode()) > 64:
                out.append("T7 a callback over 64 bytes")
            if b.get("url") and any(w in b.get("text", "")
                                    for w in ("Chart", "Dashboard")):
                out.append(f"T7 a {b['text']} button repeats a link")
            if "🛑" in b.get("text", ""):
                out.append("T7 a destructive button on an alert")
    labels = [b.get("text") for b in (rows[-1] if rows else [])]
    want = expected_track_label(fx.state)
    if "unsolicited" in fx.traits and want and labels != [want]:
        out.append(f"T7 last row {labels}, want [{want!r}]")
    if "reply" in fx.traits and any(t in _TRACK_LABEL.values()
                                    for t in labels):
        out.append("T7 a track button on a reply")
    for name, rx in _TRADE_F.items():
        if rx.search(text):
            out.append(f"T8 {name}: {rx.search(text).group(0)!r}")
    for line in lines[1:]:
        bare = re.sub(r"<code>.*?</code>|<a [^>]*>.*?</a>", "", line)
        for w in re.findall(r"(?<!\$)\b[A-Z]{3,}\b", ck.visible(bare)):
            if w not in ck.CAPS_OK:
                out.append(f"T8 F10 CAPS word below line 1: {w}")
    out += [f"T8 empty space: {p}" for p in empty_space(text)]
    return out


#: The renderers whose single-wallet card closes with the buyer's
#: `Wallet <code>` line (S7; owner, 2026-10-21: "Cant even copy buyers
#: address but only meme ca"): the watch alert, its top-up and the home
#: room's copy of either.
BUYER_LINE = frozenset({"render.watch_alert", "render.watch_dca",
                        "ops.cards.wallet_alert"})


def skeleton_problems(text: str, keyboard: dict | None, fx: Fixture) -> list:
    """Every way one card breaks the v3 contract (S1-S10 in
    docs/CARD_SYSTEM_V3.md); [] when it keeps it. A tracked TRADE card is
    measured by its own contract (`_trade_skeleton`), never by v3's."""
    from audit import cardkit as ck
    from audit import chains
    if fx.budget in ("trade", "trade_detail"):
        return _trade_skeleton(text, keyboard, fx)
    # ONE map (`cardkit.BUDGETS`): an unknown name still raises KeyError
    # here, and a budget added to cardkit is one this check knows.
    budget = ck.BUDGETS[fx.budget]
    alertish = fx.budget in ("alert", "detail")
    out = [f"S1 {e}" for e in tg_html_errors(text)]
    out += [f"S2/S3 {v}" for v in ck.violations(text, budget)]
    s = ck.shape(text)
    blocks = s["blocks"]
    if fx.budget in ("alert", "digest") and len(blocks) != 3:
        out.append(f"S3 {len(blocks)} blocks, want 3 (top, panel, foot)")
    # A DETAIL card (owner, 2026-10-21): top, panel, up to two sections, at
    # most one 🧭 line, foot -- the order is `cardkit._detail_problems`'.
    if fx.budget == "detail" and not 3 <= len(blocks) <= 3 + ck.SECTIONS_MAX + 1:
        out.append(f"S3 {len(blocks)} blocks, want 3 to "
                   f"{3 + ck.SECTIONS_MAX + 1} (top, panel, sections, "
                   f"verdict, foot)")
    lines = text.split("\n")
    m = re.match(r"^(?P<i>\S+) <b>(?P<t>[^<]+)</b>( · .+)?$", lines[0])
    if not m:
        out.append("S4 line 1 is not `{icon} <b>{TAG}</b> · {slot}`")
    else:
        if fx.kind and m.group("i") != ck.ICON.get(fx.kind):
            out.append(f"S4 icon {m.group('i')} is not {fx.kind}'s")
        tag = _TAG_NOISE.sub("", m.group("t"))
        if tag != tag.upper():
            out.append(f"S4 tag not CAPS: {m.group('t')!r}")
    top = blocks[0] if blocks else []
    if not 1 <= len(top) <= 4:
        out.append(f"S5 top block has {len(top)} lines")
    if fx.budget != "panel":
        n = ck.emoji_count("\n".join(top))
        if not 1 <= n <= 2:
            out.append(f"S5 {n} emoji in the top block")
        if n == 2 and not any(l.startswith(tuple(ck.WHY_ICON.values()))
                              for l in top[1:]):
            out.append("S5 the second emoji is not a reason icon")
    if "single_wallet" in fx.traits and fx.wallet:
        want = ck.wallet_link(fx.mint and chains.get(_chain_of(text)).key,
                              fx.wallet)
        if len(top) < 2 or ck.short(fx.wallet) not in top[1] or \
                want.split('">')[0] not in top[1]:
            out.append("S5 line 2 does not link the wallet's short address")
    foot = blocks[-1] if blocks else []
    if "token" in fx.traits and fx.mint:
        ca = f"CA <code>{fx.mint}</code>"
        if s["ca_lines"] != 1 or ca not in foot:
            out.append("S7 the CA line is not once, in the foot")
    # The buyer whole, in <code>, under the CA (owner, 2026-10-21, on a
    # watch card: "Cant even copy buyers address but only meme ca" -- the
    # 📋 Copy wallet button does nothing on some clients): every single-
    # wallet alert card on a token prints `Wallet <code>{buyer}</code>`
    # once, in its foot -- exactly that line, and it is the BUYER's. The
    # watch cards (`BUYER_LINE`, or the "buyer_line" trait) must carry it;
    # any other card that prints one is held to the same shape.
    if alertish and {"token", "single_wallet"} <= fx.traits and fx.wallet \
            and (fx.renderer in BUYER_LINE or "buyer_line" in fx.traits
                 or s["wallet_lines"]):
        line = f"Wallet <code>{fx.wallet}</code>"
        if s["wallet_lines"] != 1 or s["foot_wallet"] != line:
            out.append("S7 the buyer's Wallet <code> line is not once, in "
                       "the foot, under the CA")
    if s["meta"] is not None and ck.emoji_count(s["meta"]):
        out.append("S7 emoji in the meta line")
    # DYOR rides on a CROWD card's meta. A single wallet's card gets no room
    # context from `deliver` any more (the tracked trade cards, owner
    # 2026-10-14), so the airdrop / mint card carries none either.
    if "crowd" in fx.traits or ("tracked" in fx.traits
                                and "single_wallet" not in fx.traits):
        if text.count("DYOR") != 1 or "DYOR" not in lines[-1]:
            out.append("S7 DYOR is not once, in the last line")
    rows = (keyboard or {}).get("inline_keyboard") or []
    if alertish:
        copy = [b.get("copy_text", {}).get("text") for b in (rows[0] if rows
                                                             else [])]
        if "single_wallet" in fx.traits and fx.wallet not in copy:
            out.append("S8 row 0 does not copy the wallet")
        if "token" in fx.traits and fx.mint not in copy:
            out.append("S8 row 0 does not copy the CA")
        if len(rows) > 3:
            out.append(f"S9 {len(rows)} keyboard rows > 3")
    for r in rows:
        if r and max(ck.btn_width(b.get("text")) for b in r) * len(r) > 34:
            out.append(f"S9 a row truncates: {[b.get('text') for b in r]}")
        for b in r:
            if len(str(b.get("callback_data") or "").encode()) > 64:
                out.append("S9 a callback over 64 bytes")
            if b.get("url") and any(w in b.get("text", "")
                                    for w in ("Chart", "Dashboard")):
                out.append(f"S9 a {b['text']} button repeats a link")
            # Destructive: alone on its row -- on a tracking update, or on a
            # PANEL a person opened to manage it (section 3.9); never on an
            # alert.
            if "🛑" in b.get("text", "") and (
                    len(r) != 1 or (fx.kind != "tracking"
                                    and fx.budget != "panel")):
                out.append("S9 a destructive button on an alert")
    want = expected_track_label(fx.state)
    labels = [b.get("text") for b in (rows[-1] if rows else [])]
    if "watching_room" in fx.traits or "tracked" in fx.traits:
        if want and labels != [want]:
            out.append(f"S9 last row {labels}, want [{want!r}]")
    if {"home_copy", "reply"} & fx.traits and \
            any(t in _TRACK_LABEL.values() for t in labels):
        out.append("S9 a track button on a home copy or a reply")
    if alertish or fx.budget == "digest":
        for name, rx in F_PATTERNS.items():
            if rx.search(text):
                out.append(f"S10 {name}: {rx.search(text).group(0)!r}")
        for l in lines:
            if _LINK_ROW.match(l):
                out.append("S10 F9 a row of links")
        for l in lines[1:]:
            bare = re.sub(r"<code>.*?</code>|<a [^>]*>.*?</a>", "", l)
            for w in re.findall(r"(?<!\$)\b[A-Z]{3,}\b", ck.visible(bare)):
                if w not in ck.CAPS_OK:
                    out.append(f"S10 F10 CAPS word below line 1: {w}")
    if "expires in expired" in text:
        out.append("S10 F11 'expires in expired'")
    out += [f"S3 empty space: {p}" for p in empty_space(text)]
    return out


_EMPTY_TAG = re.compile(r"<(b|i|code|a)(?: [^>]*)?>\s*</\1>")


def empty_space(text: str) -> list[str]:
    """The gaps a phone shows as a card that rendered wrong (asked for with
    the v3 port: "also see empty spaces"): a line with nothing visible on it
    that is not the one blank line between blocks, an empty tag, a double
    space or an edge space on a line. Blank lines themselves are S3's."""
    from audit import cardkit as ck
    out = []
    for n, line in enumerate(str(text or "").split("\n"), 1):
        if line == "":
            continue
        shown = ck.visible(re.sub(r"<code>.*?</code>", "x", line))
        if not shown.strip():
            out.append(f"line {n} shows nothing: {line[:30]!r}")
            continue
        if "  " in shown:
            out.append(f"line {n} has a double space: {shown[:30]!r}")
        if shown != shown.strip():
            out.append(f"line {n} starts or ends with a space: {shown[:30]!r}")
    out += [f"empty tag {m.group(0)[:20]!r}" for m in _EMPTY_TAG.finditer(text)]
    return out


def _chain_of(text: str) -> str:
    """The chain a card's links point at (for the WHO link check)."""
    for key, host in (("base", "basescan.org"), ("ethereum", "etherscan.io"),
                      ("bnb", "bscscan.com"), ("robinhood", "robinscan.io")):
        if host in text:
            return key
    return "solana"


# ------------------------------------------- the rest of the inventory ---
# Cards not yet on cardkit (the porting order in docs/CARD_SYSTEM_V3.md):
# rendered by their CURRENT functions so the gallery shows where each
# stands. `v3=False`: the gallery measures them against the budget they
# will have, and flags the gap rather than hiding it.

def _multiple(**over):
    """M7 through the real sender's pieces: `render.tracked_multiple` on
    what `tracked_outcomes.payload` builds from a `tracked_entry_outcomes`
    row, and the copy row `multiples_pass` attaches.

    `over` speaks the card's words (now_mcap, multiple_now, moved_share,
    realised_partial ...); they are written back into the ROW the way the
    passes store them, so the payload -- the cap at its buy put on the cap
    now's supply, the buys, the cost -- is production's, not hand-made."""
    from audit import render
    from services import tracked_outcomes as TO
    o = {"rung": 3, "who": "UncleWhale", "symbol": "BOCCA",
         "entry_mcap": 109_000.0, "now_mcap": 327_000.0, "now_is_fdv": False,
         "multiple_now": 3.0, "peak_multiple": 3.4, "state": "HOLDING",
         "sold_share": 0, "moved_share": None, "realised_usd": None,
         "realised_partial": False, "exit_multiple": None, "buys": 1,
         "cost_usd": 1100.0}
    o.update(over)
    entry_px, bought = 0.000109, 10_000_000.0
    unknown = {}
    if o["now_mcap"] is None:
        unknown["last_mcap"] = "the last reading carried no market cap"
    elif o["now_is_fdv"]:
        unknown["last_mcap"] = TO.FDV_NOTE
    if o["realised_partial"]:
        unknown["realised"] = "1 of 2 sells could not be valued"
    row = {"chain": "solana", "token": BOCCA, "wallet": UNCLE,
           "symbol": o["symbol"], "entry_tx": SIG, "entry_price_usd": entry_px,
           "entry_mcap_usd": o["entry_mcap"],
           "last_price_usd": (entry_px * o["multiple_now"]
                              if o["multiple_now"] else None),
           # An older reading's cap stays stored when the newest had none;
           # the `unknown` note is what keeps it off the card.
           "last_mcap_usd": o["now_mcap"] or 300_000.0,
           "multiple_now": o["multiple_now"],
           "peak_multiple": o["peak_multiple"], "state": o["state"],
           "sold_share": o["sold_share"], "qty_bought": bought,
           "qty_transferred_out": bought * (o["moved_share"] or 0),
           "realised_usd": o["realised_usd"],
           "exit_multiple": o["exit_multiple"], "buys": o["buys"],
           "cost_usd": o["cost_usd"], "unknown": unknown}
    p = TO.payload(row, o["rung"], o["who"],
                   dashboard_url=f"{DASH}/admin/tracked-alerts?chain=solana"
                                 f"&wallet={UNCLE}&token={BOCCA}")
    return render.tracked_multiple(p), {"inline_keyboard": render.fit_rows(
        render.copy_row(p["wallet"], p["token"]))}


def _followup(state: str, **over):
    """M8 through the real sender's pieces: `render.followup` on the row
    `data.followup.due` returns (detail decoded), and the copy row
    `followup_worker` attaches."""
    from audit import render
    step = {"symbol": "HeeHaw", "horizon": "1h", "state": state,
            "wallet": HEEHAW_BUYER, "token": HEEHAW, "chain": "solana",
            "market_pct": -10.0, "signal_score": 72.0, "buys_since": 0,
            "sells_since": 0, "basis": "trades recorded by the watcher",
            "alert_type": "whale", "entry_usd": 1100.0, "worth_usd": 2_300_000.0,
            "trigger_mcap": 4_100_000.0, "position_usd": 551.0,
            "dashboardUrl": f"{DASH}/admin/wallets/solana/{HEEHAW_BUYER}"}
    if state == "added":
        step.update(added_usd=25_800.0, buys_since=23)
    if state in ("reduced", "exited"):
        step.update(sold_usd=2400.0, market_pct=84.0, sells_since=2,
                    detail={"sold_share_pct": 93.0 if state == "reduced"
                            else 100.0, "realised_usd": 1400.0})
    step.update(over)
    return render.followup(step), {"inline_keyboard": render.fit_rows(
        render.copy_row(step["wallet"], step["token"]))}


def _tracking_update(kind: str):
    """M11 through the real sender's pieces: `render.tracking_update` on the
    events `tracking_service.evaluate` returns (labels attached), and the
    keyboard `app.run_tracking` sends (`render.tracking_update_keyboard`)."""
    from audit import render
    from services import tracking_service as ts
    now = int(time.time())
    # The DEFAULT subscription selects wallet events only, so
    # `app.run_tracking` reads NO market for it and the card gets
    # market=None (`wants_token_data`): no line of the market under the
    # title. Only a subscription with a market event (or a crossing, which
    # prices the bag) carries a reading.
    sub = {"token": HIGGS, "symbol": "HIGGS", "chain": "solana",
           "expires_at": now + 32340, "starts_at": now - 3 * 3600,
           "last_check_ts": now - 900,
           "events": list(ts.DEFAULTS["events"])}
    mk = None
    if kind == "trades":
        # A custom subscription with a market event. The whale buy as
        # `_wallet_events` builds it: the RECORDED cap (alerts.trigger_mcap,
        # no `mcap_derived`), the exact worth the alert row stored, and the
        # reason about being a whale.
        sub["events"] = sub["events"] + ["mcap_move"]
        ev = [{"event": "whale_buy", "label": "Whale buy", "wallet": WHALE2,
               "usd": 586.0, "ts": now - 600, "side": "buy",
               "mcap": 1_200_000.0, "worth_usd": 2_300_000.0,
               "worth_kind": "exact",
               "why": "wallet holds $2,300,000 across everything",
               "sig": SIG},
              {"event": "sell", "label": "Partial sell", "wallet": OTHER,
               "usd": 420.0, "ts": now - 300, "side": "sell", "share": 30.0,
               "sig": SIG},
              {"event": "mcap_move", "label": "Market cap move",
               "pct": -12.0, "was": 1.25e6, "now": 1.1e6}]
        mk = {"marketCap": 1.1e6, "liquidityUsd": 96_000.0,
              "source": "dexscreener"}
    elif kind == "no worth":
        # A whale buy whose alert stored no worth it can print (a floor
        # reading the reason did not keep): "Wallet", never "Whale".
        ev = [{"event": "whale_buy", "label": "Whale buy", "wallet": WHALE2,
               "usd": 586.0, "ts": now - 600, "side": "buy",
               "mcap": 1_200_000.0, "worth_usd": None, "worth_kind": None,
               "why": None, "sig": SIG}]
    elif kind == "many":
        ev = [{"event": "dca", "label": "DCA / add", "wallet": w,
               "usd": 1500.0 + 100 * i, "ts": now - 600 + i, "side": "buy",
               "qty_before": 1e6, "mcap": 1_100_000.0, "mcap_derived": True,
               "sig": SIG}
              for i, w in enumerate((WHALE2, OTHER, DORMANT, CALID, UNCLE))]
    elif kind == "unpriced":
        # `_trade_events` over a window where one wallet's buys were partly
        # unpriced (a floor, "at least") and another's all were (no figure).
        ev = [{"event": "dca", "label": "DCA / add", "wallet": OTHER,
               "usd": 1500.0, "usd_floor": True, "ts": now - 600,
               "side": "buy", "qty_before": 1e6, "sig": None},
              {"event": "dca", "label": "DCA / add", "wallet": CALID,
               "usd": None, "ts": now - 500, "side": "buy",
               "qty_before": 1e6, "sig": SIG}]
    elif kind == "milestone":
        # A crossing prices the bag, so this subscription reads a market.
        sub["events"] = ["position_cross"]
        ev = [{"event": "position_cross", "label": "Position crosses",
               "wallet": DORMANT, "position_usd": 25_000.0,
               "limit": 20_000.0, "basis": "seen_trades"}]
        mk = {"marketCap": 1.1e6, "priceUsd": 0.0011,
              "source": "dexscreener"}
    elif kind == "switched":
        # The baseline was read on DexScreener, this check on GeckoTerminal
        # whose cap is the FDV: the cap move is put on the BASELINE's supply
        # (`_market_events`, derived, ≈) and liquidity is not compared.
        sub["events"] = ["mcap_move", "price_move", "liquidity_move"]
        ev = [{"event": "mcap_move", "label": "Market cap move", "pct": 25.0,
               "was": 1.12e6, "now": 1.4e6, "derived": True},
              {"event": "price_move", "label": "Price move", "pct": 25.0,
               "was": 0.0011, "now": 0.001375}]
        mk = {"marketCap": 1.9e6, "capIsFdv": True, "priceUsd": 0.001375,
              "liquidityUsd": 180_000.0, "source": "geckoterminal"}
    else:
        sub["events"] = ["mcap_move", "price_move"]
        ev = [{"event": "mcap_move", "label": "Market cap move", "pct": 25.0,
               "was": 1.12e6, "now": 1.4e6},
              {"event": "price_move", "label": "Price move", "pct": 25.0,
               "was": 0.0011, "now": 0.001375}]
        mk = {"marketCap": 1.4e6, "liquidityUsd": 210_000.0,
              "source": "dexscreener"}
    text = render.tracking_update(
        sub, ev, mk, dashboard=render.dashboard_token_url(DASH, "solana",
                                                          HIGGS))
    kb = render.tracking_update_keyboard(
        "solana", HIGGS, {"tracking": True, "status": "active"})
    return text, kb


def _wallet_update(**over):
    """M12 through the real sender's pieces: `render.wallet_track_update`
    on `wallet_tracking.describe` and `evaluate`'s events, and the copy row
    `app.run_wallet_tracking` attaches."""
    from audit import render
    now = int(time.time())
    sub = {"wallet": UNCLE, "chain": "solana", "expires_at": now + 86400 * 2,
           "last_checked": now - 3600,
           "coverage": "Reads rows the bot already holds ..."}
    # `evaluate`'s shape: every observation event carries `trade` and
    # `seen_as`; a sell carries the ticker `tokens` holds (None when no
    # writer named it -- the short address then).
    ev = [{"kind": "buy", "token": BOCCA, "symbol": "BOCCA", "usd": 1100,
           "score": 64, "ts": now - 1800, "detail": "bought 1,100",
           "trade": True, "seen_as": "BUY"},
          {"kind": "new_token", "token": BOCCA, "symbol": "BOCCA",
           "usd": 1100, "score": 64, "ts": now - 1800,
           "detail": "first time we have seen this wallet on this token",
           "trade": True, "seen_as": "BUY"},
          {"kind": "sell", "token": HEEHAW, "symbol": "HeeHaw", "usd": 2300,
           "ts": now - 600, "tx_hash": SIG, "detail": "sold", "trade": True},
          {"kind": "score_change", "ts": now, "score": 71,
           "detail": "signal score moved 52 to 71"}]
    if over.pop("sighting", False):
        # A scan listed the wallet as a holder (WALLET_DISCOVERY): no buy
        # size, no event type, and `large_position` fires from the WALLET's
        # worth -- a sighting, never "Bought $HIGGS · unpriced".
        seen = {"token": HIGGS, "symbol": "HIGGS", "score": None,
                "ts": now - 900, "trade": False,
                "seen_as": "WALLET_DISCOVERY"}
        over["events"] = [
            {**seen, "kind": "new_token", "usd": None,
             "detail": "first time we have seen this wallet on this token"},
            {**seen, "kind": "large_position", "usd": 80_000.0,
             "detail": "wallet worth 80,000"}]
    sub.update(over.pop("sub", {}))
    with nicknames(NAMES):
        text = render.wallet_track_update(
            sub, over.get("events", ev),
            dashboard=render.dashboard_wallet_url(DASH, "solana", UNCLE))
    return text, {"inline_keyboard": render.fit_rows(
        render.copy_row(sub["wallet"]))}


#: Mints a roster source names (a /scan of BONK, a top-traders walk of WIF).
_BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
_WIF = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
#: When the roster's NEW count starts (2026-10-14 01:07 UTC).
_ROSTER_SINCE = 1791940020


def _roster_row(chain, wallet, change, before, after, why, *, name=None,
                realised=None, state="measured", graded=None, wr=None,
                wr90=None, graded90=None, form=None, activity=None,
                source=None, at=_ROSTER_SINCE + 1800, kind=False):
    """One row with exactly the keys `wallet_roster._card_rows` builds: the
    netted change (`net`: chain, wallet, change, at, before, after, why,
    kind -- the classification `observe` stored: promoted / demoted, or
    None on an event written before the column), the nickname, the stored
    record (`_ROW_FIELDS`) and, for an ADDED one, `source` -- the
    structured `found_from` entry (`_sources`)."""
    if kind is False:
        kind = "promoted" if change == "ADDED" else "demoted"
    row = {"chain": chain, "wallet": wallet, "change": change, "at": at,
           "before": before, "after": after, "why": why, "kind": kind,
           "name": name,
           "realised_usd": realised,
           "realised_state": state if realised is not None else "not_measured",
           "graded_positions": graded, "win_rate_pct": wr,
           "win_rate_90d_pct": wr90, "graded_90d": graded90,
           "recent_form": form, "activity_state": activity}
    if change == "ADDED":
        row["source"] = source
    return row


def _roster_src(kind, token, symbol, rank):
    """`wallet_roster._sources`' shape: the first DISCOVERY-kind entry of
    `found_from.for_wallets`, its label from `found_from.LABELS`."""
    labels = {"scan": "/scan", "discovery": "Discovery",
              "top_traders": "Top traders", "early_buyer": "Early in a winner"}
    return {"kind": kind, "label": labels[kind], "symbol": symbol,
            "token": token, "rank": rank}


def _roster_new(total=37, *, watch=4, at_least=False, top=2):
    """`wallet_roster.discovered`'s shape: the count of wallets first judged
    since the cursor that a scan or a play found, the worth-watching
    count, and the top few worth watching with the same row keys."""
    rows = [{"chain": "solana", "wallet": CALID, "name": "calid",
             "after": "PROMISING", "realised_usd": 4_100.0,
             "realised_state": "measured", "graded_positions": 21,
             "win_rate_pct": 57.1, "win_rate_90d_pct": 60.0,
             "graded_90d": 10, "recent_form": "GOOD",
             "activity_state": "ACTIVE",
             "source": _roster_src("top_traders", _WIF, "WIF", 3)},
            {"chain": "solana", "wallet": FUNDER, "name": None,
             "after": "INCONSISTENT", "realised_usd": 1_250.0,
             "realised_state": "partial", "graded_positions": 14,
             "win_rate_pct": 42.9, "win_rate_90d_pct": None,
             "graded_90d": None, "recent_form": "FLAT",
             "activity_state": "RECENT",
             "source": _roster_src("scan", _BONK, "BONK", 7)}]
    return {"since": _ROSTER_SINCE, "until": _ROSTER_SINCE + 5400,
            "total": total, "at_least": at_least, "good": 0, "watch": watch,
            "watch_at_least": False, "top": rows[:top]}


def _roster(added=True, good=57, many=False, new=None, demoted=True,
            back=False, under=False):
    """M15 through `render.roster_update_card` on the rows
    `wallet_roster._card_rows` and `discovered` build. Since permanent
    membership (master prompt 6.2) a removal is only ever the OWNER's
    (`kind` manual, `manual` True, the note in `why`): `demoted` False
    means nobody removed one in the window. `many`: thirty removals, the
    busiest window -- three shown, the rest counted for the dashboard.
    `back`: a wallet the owner added back; `under`: its record no longer
    meets the rule (`under_rule`, one member kept under it). `new`: the
    NEW section (`_roster_new`)."""
    from audit import render
    ins = [_roster_row("solana", UNCLE, "ADDED", None, "PROVEN",
                       "44 closed positions; profit factor 2.1",
                       name="UncleWhale", realised=12_000.0, graded=44,
                       wr=61.4, wr90=62.0, graded90=13, form="STRONG",
                       activity="ACTIVE",
                       source=_roster_src("scan", _BONK, "BONK", 4)),
           _roster_row("base", EVM_BUYER, "ADDED", "PROMISING", "CONSISTENT",
                       "52 closed positions; profit factor 1.7",
                       realised=2_300.0, state="partial", graded=52, wr=61.5,
                       form="GOOD", activity="ACTIVE",
                       source=_roster_src("top_traders", PEPE, "PEPE", 3)),
           _roster_row("solana", WHALE2, "ADDED", None, "CONSISTENT",
                       "61 closed positions; profit factor 1.9",
                       realised=5_100.0, graded=61, wr=57.4, form="GOOD",
                       activity="RECENT")]
    if back:
        ins = [dict(_roster_row("solana", CALID, "ADDED", None,
                                "LIFETIME PROVEN", "keeps its record",
                                name="calid", realised=8_800.0, graded=48,
                                wr=58.3, form="WEAK", activity="ACTIVE",
                                kind="manual"), manual=True,
                    under_rule=under)] + ins[:1]
    removed = [dict(_roster_row("solana", OTHER, "REMOVED", "CONSISTENT",
                                None, "copy-trades a bot", realised=3_100.0,
                                graded=40, wr=52.5, form="WEAK",
                                activity="ACTIVE", kind="manual"),
                    manual=True, actor="dashboard")]
    if many:
        removed = [dict(removed[0], wallet=f"Gone{k:02d}" + "g" * 36
                        + f"{k:04d}") for k in range(30)]
    # `prepare`'s link: the good-wallets page, or the worth-watching list
    # on a card that is only wallets newly judged.
    page = "good-wallets" if (added or demoted or back) else "worth-watching"
    return render.roster_update_card(
        ins if (added or back) else [], removed if demoted else [],
        good=good, dashboard=f"{DASH}/admin/{page}", discovered=new,
        lapsed=1 if under else 0), None


async def _capture_alpha(fn, *args, **kwargs):
    import services.wallet_alpha_alerts as wa
    got = {}
    saved = wa.DEL.dispatch

    async def grab(category, **kw):
        got.update(kw)
        return {"ok": True}
    wa.DEL.dispatch = grab
    try:
        await fn(*args, **kwargs)
    finally:
        wa.DEL.dispatch = saved
    return got.get("text") or "", (got.get("meta") or {}).get("reply_markup")


HIGGS_WATCH = {"token": HIGGS, "chain": "solana", "symbol": "HIGGS",
               "latest_mc": 1_400_000.0}


def _volume(**over):
    """M9 on the verdict `intel/volume_regime.assess` returns IN PRODUCTION:
    `watch_passes.volume_pass` reads only `volume24h, ts` (the snapshots
    hold no buyer counts), so every real card takes the why_buyers branch
    -- the fixture once drew a "Buyers 3.2x" row production cannot -- and
    `sustained` counts at most RECENT (3) readings, never 4."""
    import asyncio
    import services.wallet_alpha_alerts as wa
    verdict = {"baseline_usd": 268_000.0, "recent_usd": 1_900_000.0,
               "ratio": 7.1, "sustained": 3, "recent_n": 3,
               "buyers_ratio": None,
               "why_buyers": "no buyer counts on these readings, so the "
                             "broadening test could not run", **over}
    with public_url():
        return asyncio.run(_capture_alpha(wa.volume_surge, HIGGS_WATCH,
                                          verdict))


def _coordinated(linked: bool = True, **over):
    """The crowd read is stubbed (no store here): `linked` is the operator
    pass having found three of the four sharing a funder."""
    import asyncio
    import services.wallet_alpha_alerts as wa
    crowd = ({"wallets": 4, "independent": 2, "linked_wallets": 3,
              "linked_groups": [{"evidence": "share a funder"}],
              "note": "Probably one operator, from observable evidence. Not "
                      "proof of common ownership, and never verified.",
              "words": "<b>4</b> wallets (<b>2</b> independent — 3 share a "
                       "funder)"} if linked else
             {"wallets": 4, "independent": 4, "linked_groups": [],
              "note": None, "words": "<b>4</b> wallets"})
    group = {"kind": "BUNDLE-LIKE", "wallets": 4, "usd": 31_000.0,
             "span_seconds": 11, "shared_funder": FUNDER,
             "shared_funded": 3, "unpriced": 0,
             "members": [UNCLE, CALID, OTHER, WHALE2],
             "basis": "tracked wallets only, bucketed by timestamp rather "
                      "than slot -- a weaker reading than a holder scan's",
             "verified_why": "no bundle-proof source (block-engine bundle "
                             "ids) is read, so nothing is marked verified",
             "first_ts": int(time.time()) - 60, **over}
    saved = wa._crowd
    wa._crowd = lambda *a, **k: crowd
    try:
        with public_url():
            return asyncio.run(_capture_alpha(wa.coordinated_buy,
                                              HIGGS_WATCH, group))
    finally:
        wa._crowd = saved


def _ops(which: str):
    """The ops cards from PRODUCTION-SHAPED inputs: the incident's packet
    is built by `supervisor._packet_for` from a real finding, the repair
    rows are the ones `playbooks.run` writes, and the generic card is
    `producers.generic_text` on a real signal. Hand-written payloads drew
    cards production never sends ("seen 4 times" 14 minutes after the
    first sighting, "Now not recorded", a LARGE SELL nothing produces)."""
    from ops import cards, contract as c
    now = int(time.time())
    if which == "incident":
        from ops import supervisor as SUP
        f = SUP._observe_disk({"state": "LOW", "free_mb": 412,
                               "total_mb": 5000, "used_pct": 91.8,
                               "wal_mb": 38, "wal_limit_mb": 256})[0]
        # First occurrence: the card goes out the pass it is detected
        # (`incidents._should_notify`), so seen once, just now.
        return cards.incident_card({
            "id": 182, "subsystem": f["subsystem"], "kind": f["kind"],
            "title": f["title"], "severity": f["severity"],
            "occurrences": 1, "detected_at": now - 20, "needs_human": True,
            "repair_packet": SUP._packet_for(f)}), None
    rv = c.REPAIR_VERSION
    if which == "repaired":
        # settle_stranded_deliveries, verified: the one repair with a real
        # state change to show.
        return cards.repaired({
            "playbook": "settle_stranded_deliveries",
            "subsystem": "notification_delivery", "verified": 1,
            "status": c.VERIFIED, "created_at": now - 120,
            "issue": "delivery rows were claimed and never settled",
            "action": "settle the stranded rows so the keys are usable again",
            "previous_state": "stranded=3", "new_state": "stranded=0",
            "verification_result": "no delivery row is stranded",
            "repair_version": rv, "attempts": 1}), None
    if which == "repair_degraded":
        # WORKER_STALLED -> restart_worker: the check passes, but
        # last_pass_ts has not advanced yet, so nothing changed.
        return cards.repaired({
            "playbook": "restart_worker", "subsystem": "backfill_worker",
            "verified": 0, "status": c.DEGRADED, "created_at": now - 120,
            "issue": "a worker task is not running",
            "action": "restart the worker task",
            "previous_state": "DEGRADED/RUNNING",
            "new_state": "DEGRADED/RUNNING",
            "verification_result":
                "nothing changed: DEGRADED/RUNNING before and after",
            "repair_version": rv, "attempts": 1}), None
    if which in ("repair_failed", "repair_failed_final"):
        n = 1 if which == "repair_failed" else c.repair_max_attempts()
        return cards.repair_failed(
            {"playbook": "restart_worker", "subsystem": "backfill_worker",
             "status": c.FAILED, "created_at": now - 300,
             "issue": "a worker task is not running",
             "action": "restart the worker task",
             "previous_state": "BLOCKED/CRASHED",
             "new_state": "BLOCKED/CRASHED",
             "verification_result":
                 "the task is still CRASHED: RuntimeError: the loop raised",
             "attempts": n, "repair_version": rv},
            # The repair path raises its incident with needs_human False.
            {"title": "backfill_worker is not running (CRASHED)",
             "needs_human": 0}), None
    if which in ("qa", "qa_reply"):
        import changelog
        run = {"id": 41, "kind": c.SEMANTIC,
               "release": changelog.RELEASES[0]["version"],
               "trigger": ("RELEASE" if which == "qa"
                           else "TELEGRAM:5359526260"),
               "state": c.QA_FAIL, "routes_total": 41, "routes_checked": 41,
               "passed": 38, "warned": 1, "failed": 2,
               "created_at": now - 70, "finished_at": now - 60}
        # The run's OWN findings, as `qa.semantic` words them: two P1s (the
        # head's "2 FAILED") and one warning.
        findings = [
            {"run_id": 41, "route": "/admin/tokens", "severity": "P1",
             "kind": "API", "viewport": None,
             "problem": "reads /tokens/top, which no mounted admin route "
                        "serves"},
            {"run_id": 41, "route": "/admin/ops/qa", "severity": "P1",
             "kind": "ROUTING", "viewport": None,
             "problem": "this page is in the navigation and the router will "
                        "not render it: the link leads to the not-found page"},
            {"run_id": 41, "route": "(navigation)", "severity": "P2",
             "kind": "UI", "viewport": None,
             "problem": 'two pages are both called "Wallets", so the palette '
                        'and the breadcrumbs cannot tell them apart'}]
        if which == "qa":
            return cards.qa_card(run, findings), None
        from ops import telegram as OT
        return OT.qa_reply({"consistency": {"ok": True}, "resolved": 1},
                           run, findings,
                           {"available": False, "state": c.QA_UNAVAILABLE,
                            "why": "OPS_QA_BROWSER_ENABLED is not 1"}), None
    if which == "generic_fallback":
        # What `producers.emit` sends when the wallet card cannot be drawn:
        # the generic card from the REAL signal of a real `major` hit.
        from ops import producers as P
        hit = {"kind": "major", "chain": "solana", "mint": HIGGS,
               "owner": UNCLE, "symbol": "HIGGS",
               "labels": ["dormant_10d", "whale"], "buyUsd": 18_400.0,
               "usdKnown": True, "usdTotal": 612_000.0, "positionCount": 23,
               "sig": "5" * 64, "ts": now - 30,
               "reasons": ["silent for 41 days before this",
                           "holds $612K across 23 tokens"],
               "token": {"mcap": 2_340_000.0, "price": 0.00234,
                         "liquidity": 186_000.0, "volume24h": 912_000.0,
                         "change24h": 18.0, "pairCreatedAt": None}}
        with public_url():
            return P.generic_text(P.wallet_alert(hit, 1)), None
    if which in ("helius_quota_out", "helius_quota_back"):
        # The Home-group notice for a Helius key's allowance flipping
        # (2026-10-14, "max usage reached"): the event is built by
        # `helius_quota._event` itself, from the state a flip leaves.
        from audit import helius_quota as HQ
        from ops import producers as P
        if which == "helius_quota_out":
            s = {**HQ._blank(), "state": HQ.EXHAUSTED, "since": now - 60,
                 "next_probe_at": now + 3540, "why": "max usage reached"}
            ev = HQ._event(HQ.ALERT, s, now - 60)
        else:
            s = {**HQ._blank(), "state": HQ.OK, "since": now - 3900,
                 "calls_skipped": 2748, "why": "max usage reached"}
            ev = HQ._event(HQ.ALERT, s, now)
        return P.generic_text(P.helius_quota(ev)), None
    raise KeyError(which)


def _backlog(which: str):
    """The digest of held signals, from rows shaped like `ops_deliveries`
    (`delivery._claim`: category, subject, chain, thread, actor,
    created_at)."""
    from ops import digest
    now = int(time.time())
    rows = [
        {"id": 1, "category": "WHALE_BUY", "subject": "HIGGS",
         "chain": "solana", "thread": f"solana:{HIGGS}", "actor": UNCLE,
         "mode": "DIGEST", "created_at": now - 3600},
        {"id": 2, "category": "FRESHIE_BUY", "subject": "BOCCA",
         "chain": "solana", "thread": f"solana:{BOCCA}", "actor": CALID,
         "mode": "DIGEST", "created_at": now - 2400},
        {"id": 3, "category": "CONVICTION", "subject": "HIGGS",
         "chain": "solana", "thread": f"solana:{HIGGS}", "actor": UNCLE,
         "mode": "DIGEST", "created_at": now - 1200},
        {"id": 4, "category": "WHALE_BUY", "subject": "BOCCA",
         "chain": "solana", "thread": f"solana:{BOCCA}", "actor": OTHER,
         "mode": "DIGEST", "created_at": now - 600},
        # wallet_alpha_alerts.volume_surge: the subject IS the token
        # address, and there is no thread or actor.
        {"id": 5, "category": "VOLUME_SURGE", "subject": HIGGS,
         "chain": "solana", "thread": None, "actor": None,
         "mode": "DIGEST", "created_at": now - 300},
    ]
    with public_url():
        return digest.backlog_card({"name": "Alpha room",
                                    "address": "-1001"}, rows), None


def _notes(which: str):
    """The announcements and the approval gate (PANEL)."""
    import os
    import tempfile
    if which == "announce":
        import announce
        return announce.post(), None
    if which in ("approve", "going_to"):
        import importlib
        import config
        import broadcast
        saved = os.environ.get("DATA_DIR")
        os.environ["DATA_DIR"] = tempfile.mkdtemp()
        try:
            importlib.reload(config)
            importlib.reload(broadcast)
            import announce
            # The note /announce passes (`announce.preview_note`), which
            # the card prints as its SUB -- not a placeholder.
            bid = broadcast.propose("announcement", announce.post(),
                                    [-1001, -1002, 5359526260],
                                    announce.preview_note(3))
            row = broadcast.get(bid)
            if which == "approve":
                return broadcast.card(bid, row), broadcast.keyboard(bid, 3)
            return broadcast.recipients(row, {"-1001": "Alpha room"}), None
        finally:
            if saved is None:
                os.environ.pop("DATA_DIR", None)
            else:
                os.environ["DATA_DIR"] = saved
            importlib.reload(config)
            importlib.reload(broadcast)
    if which.startswith("setup:"):
        import intro
        i = int(which.split(":", 1)[1])
        return intro.page(i), intro.keyboard(i)
    if which in ("lockdown", "lockdown_lifted"):
        import commands
        return (commands.LOCKDOWN_NOTICE if which == "lockdown"
                else commands.LOCKDOWN_LIFTED), None
    raise KeyError(which)


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def scan_holders(n: int = 50, *, notable: int = 17, price: float = 0.0011,
                 circulating: float = 902_000_000.0) -> list[dict]:
    """`n` holder rows in `audit.scan.one()`'s shape (the keys the scan card,
    the coordination pass and the scan diff read): distinct owners, entry
    slots and no shared funder, so nothing is coordinated. `pct` is the
    share of the float, `positionUsd` that share at `price`."""
    rows = []
    for i in range(n):
        pct = round(2.5 * 0.93 ** i, 3)
        qty = pct / 100 * circulating
        rows.append({
            "rank": i + 1,
            "owner": "".join(_B58[(i * 7 + k * 13) % 58] for k in range(44)),
            "uiAmount": qty, "pct": pct, "pctSupply": round(pct * 0.902, 3),
            "label": "rich" if i < notable else "holder",
            "labels": ["rich"] if i < notable else [],
            "notable": i < notable, "entrySlot": 301_400_000 + i * 37,
            "entryTs": int(time.time()) - 6 * 86400 + i * 600,
            "funder": None, "positionUsd": round(qty * price),
            "buys": None, "sells": None, "usdKnown": False, "usdTotal": 0})
    return rows


def _panel(which: str):
    """Command replies and panels (PANEL budget), current renderers."""
    from audit import render
    now = int(time.time())
    if which == "price":
        # The keys `quote.quote` returns: the market's change24h/change1h
        # (not a `change` dict nothing reads) and `holders.owners` in
        # `quote._chain`'s shape (not `count`, which printed "too many
        # accounts to read quickly" in the gallery).
        return render.price_card({
            "mint": HIGGS, "chain": "solana", "found": True, "symbol": "HIGGS",
            "market": {"priceUsd": 0.000421, "marketCap": 1_100_000,
                       "liquidityUsd": 96_000, "volume24h": 1_900_000,
                       "change24h": 12.0, "change1h": -2.1},
            "token": {"mintAuthority": None, "freezeAuthority": None},
            "holders": {"owners": 1284, "capped": False, "topFailed": False,
                        "countFailed": False,
                        "top": [2.5, 2.4, 2.3, 2.3, 2.1, 2.0, 2.0, 1.9,
                                1.8, 1.7], "top10Pct": 21.0,
                        "pooledPct": 9.8}}), render.price_keyboard(HIGGS)
    if which == "holders":
        return render.holder_card(
            HIGGS, "HIGGS", 1284,
            [render._holder_row("1h", 1284, 1272),
             render._holder_row("6h", 1284, 1199),
             render._holder_row("24h", 1284, 974)],
            asked=86400, measured=(974, 86400), span="24h"), \
            render.holder_keyboard(HIGGS)
    if which == "scan":
        # Fifty holder rows in `scan.one()`'s shape, so the Coordination box
        # counts the 50 the Top holders box says were scanned (it read "among
        # 0 scanned holders" under "50 scanned"), and the stats are what
        # `_serialise` sums from them.
        holders = scan_holders(50, notable=17)
        notable = [h for h in holders if h["notable"]]
        data = {"token": {"mint": HIGGS, "symbol": "HIGGS",
                          "mintedTs": now - 9 * 86400,
                          "mintAuthority": None, "freezeAuthority": None},
                "market": {"marketCap": 1_100_000, "liquidityUsd": 96_000,
                           "volume24h": 1_900_000, "priceUsd": 0.0011},
                "stats": {"uniqueOwners": 1284, "ownersCapped": False,
                          "pooledPct": 9.8, "scanned": len(holders),
                          "notable": len(notable),
                          "notablePct": round(sum(h["pct"] for h in notable), 2),
                          "flaggedPct": 0, "entryUnknown": 2},
                "entry": {"priced": 48, "of": 50, "missing": 2,
                          "missReason": "older than price history",
                          "avgMcap": 277_000, "avgPriceUsd": 0.000277,
                          "meanPriceUsd": 0.000382, "sinceAvgPct": 37},
                "holders": holders}
        return render.summary(data), None
    if which == "dormant":
        rows = [{"wallet": DORMANT, "gapSec": 47 * 86400, "wokeSec": 900,
                 "at": now - 3600, "buyUsd": 548, "buys": 1,
                 "buyTs": now - 3600, "checked": 1, "labels": ["dormant_10d"],
                 "posAt": now - 3600, "why": ["silent for 47 days"],
                 "costUsd": 548, "heldTokens": 512_000, "soldUsd": 0},
                {"wallet": HEEHAW_BUYER, "gapSec": 33 * 86400,
                 "wokeSec": 600, "at": now - 7200, "buyUsd": 4200, "buys": 2,
                 "buyTs": now - 7200, "checked": 1,
                 "labels": ["dormant_10d", "whale"], "posAt": now - 7200,
                 "why": ["silent for 33 days"], "costUsd": 4200,
                 "heldTokens": 9_000_000, "soldUsd": 1700}]
        return render.dormant_card("HIGGS", HIGGS, rows)
    if which == "watchlist":
        rows = [{"mint": HIGGS, "chain": "solana", "symbol": "HIGGS",
                 "until": now + 32100, "alerts": 3, "mcap": 1.1e6,
                 "mcapAtWatch": 4.2e6, "tracking": {"tracking": True,
                                                "expires_in": 32100}},
                {"mint": BOCCA, "chain": "solana", "symbol": "BOCCA",
                 "until": now + 21 * 3600, "alerts": 0, "mcap": 122_000,
                 "mcap_age": 480, "mcapAtWatch": 109_000,
                 "tracking": {"tracking": False}},
                {"mint": PEPE, "chain": "base", "symbol": "PEPE",
                 "until": now + 2 * 86400 + 4 * 3600, "alerts": 1,
                 "mcap": 3.1e9, "tracking": {"tracking": False}}]
        return render.watch_list(rows, 10), render.watch_list_keyboard(rows)
    if which == "tracking_panel":
        # Production's shape: every caller passes `commands._track_vocab()`
        # (so "Partial sell" / "Full exit", not the raw keys), the state
        # carries its chain, and every threshold is a real
        # `tracking_service.THRESHOLDS` key the selected events use.
        st = {"tracking": True, "status": "active", "expires_in": 32100,
              "chain": "solana",
              "events": ["whale_buy", "sell", "exit", "price_move",
                         "wallet_add"],
              "intervals": ["15m"], "thresholds": {"add_usd": 500,
                                                   "price_pct": 20}}
        return render.tracking_panel(st, HIGGS, "HIGGS", _track_vocab()), \
            render.track_keyboard("solana", HIGGS, st)
    if which == "walletcheck":
        # Production's overview: `check_wallet` ALWAYS sends `rating`
        # (rate_holder), and `commands._walletcheck_record` attaches the
        # stored record -- ledger (with its backfill state) and the stored
        # verdict -- under `raytrack`. Without them the gallery showed a
        # card thinner than the one Telegram gets, and hid that the score
        # and the verdict sit on one card.
        wc = {"chain": "solana", "address": UNCLE, "labels": ["smart_money"],
              "style": "momentum",
              "styleWhy": "buys strength, sells within hours",
              "usdKnown": True, "usdTotal": 29_800, "stableUsd": 300,
              "positionCount": 7,
              "positions": [{"symbol": "holyshit", "usd": 1800},
                            {"symbol": "BOCCA", "usd": 1100}],
              "txCount": 1284, "txExact": True, "misses": {},
              "firstTxTs": now - 210 * 86400, "lastTxTs": now - 540,
              "rating": WALLETCHECK_RATING,
              "raytrack": {"known": True, "status": "OBSERVED", "tokens": 21,
                           "last_observed_ts": now,
                           "ledger": {"mode": "backfilled",
                                      "holding_verified": True,
                                      "trades": 55, "realised_usd": -50_700.0,
                                      "unrealised_usd": 1_400.0,
                                      "h30": {"state": "measured",
                                              "realised_usd": -1200.0,
                                              "trades": 9, "sells": 4},
                                      "h60": {"state": "insufficient",
                                              "days_covered": 41},
                                      "top": [{"symbol": "BOCCA",
                                               "value_usd": 1100}],
                                      "statements": ["9 of 55 sells won"],
                                      "backfill": {"state": "PARTIAL",
                                                   "tx_seen": 400,
                                                   "provider": "helius"}},
                           "verdict": {"trader_quality": "PROMISING",
                                       "evidence_state": "MEASURED",
                                       "concerns": ["INCONSISTENT"],
                                       "data_confidence": "PARTIAL",
                                       "why": "9 of 55 sells won",
                                       "assessed_at": now - 3 * 3600}}}
        return render.wallet_check(wc, "o"), render.check_keyboard("s1", "o")
    if which == "watch_started":
        return render.watch_started(HIGGS, "HIGGS", now + 86400,
                                    mcap=1_100_000), None
    if which == "top_traders":
        # `services.top_traders.result()`'s shape: state OK (the module's
        # own vocabulary -- "COMPLETE" is not one), ranked by TOTAL, a
        # coverage block carrying the mark, and rows with the total split.
        mark = {"usd": 0.000421, "ts": now - 1200, "trades": 5,
                "min_usd": 5.0}
        with nicknames(NAMES):
            return render.top_traders_card({
                "run_id": 7, "chain": "solana", "token": HIGGS,
                "symbol": "HIGGS", "state": "OK", "status": "done",
                # An interleaved pool (up to 30 unique wallets in turn, the
                # 2026-10-14 master prompt): what a walk stores now. This
                # token held only 3 -- the card says 3, never "30 in turn".
                "rank_basis": "total", "candidate_cap": 30, "by_total": 3,
                "realised_extra": 0, "return_extra": 0,
                "pool_rule": "interleaved", "return_min_cost_usd": 250.0,
                "pool": _pool(30, 1_100_000),
                "excluded_count": 2, "queued": 1, "mark": mark,
                "coverage": {"signatures_seen": 4_812,
                             "transactions_read": 4_790,
                             "oldest_ts": now - 9 * 86400,
                             "newest_ts": now - 600, "complete": True,
                             "trades": 3_950, "traders": 1_204,
                             "unpriced_trades": 41, "mark": mark},
                "rows": [{"rank": 1, "wallet": UNCLE, "total_usd": 15_900.0,
                          "realised_usd": 12_400.0, "unrealised_usd": 3_500.0,
                          "pnl_basis": "realised+unrealised",
                          "realised_state": "measured", "return_pct": 212.0,
                          "trades": 9, "buys": 5, "sells": 4, "strong": True,
                          "entry_rank": 14, "still_holding": True,
                          "in_ledger": True, "trader_quality": "CONSISTENT",
                          "evidence_state": "MEASURED", "concerns": []},
                         {"rank": 2, "wallet": WHALE2, "total_usd": 8_100.0,
                          "realised_usd": 8_100.0, "unrealised_usd": None,
                          "pnl_basis": "realised", "open_unmarked": True,
                          "unrealised_why": "no buy of it carried a price",
                          "realised_state": "measured", "trades": 4,
                          "buys": 2, "sells": 2, "entry_rank": 40,
                          "still_holding": True, "in_ledger": True,
                          "trader_quality": "UNPROVEN",
                          "evidence_state": "MEASURED",
                          "concerns": ["POOR"]},
                         {"rank": 3, "wallet": OTHER, "total_usd": -900.0,
                          "realised_usd": -900.0, "unrealised_usd": None,
                          "pnl_basis": "realised",
                          "realised_state": "measured", "trades": 6,
                          "buys": 3, "sells": 3, "status": "sold_out",
                          "hold_seconds": 7200, "in_ledger": False}]}), None
    if which == "top_traders_partial":
        # The 2026-10-15 Cali report: a walk that read the NEWEST 1,000 of
        # at least 10,000 transactions -- `result()` carries `scope`
        # (`top_traders.scope_of`), dust under the size floor is counted.
        mark = {"usd": 0.000268, "ts": now - 600, "trades": 5,
                "min_usd": 5.0}
        with nicknames(NAMES):
            return render.top_traders_card({
                "run_id": 637, "chain": "solana", "token": HIGGS,
                "symbol": "CALI", "state": "OK", "status": "done",
                "rank_basis": "total", "candidate_cap": 30, "by_total": 2,
                "realised_extra": 1, "return_extra": 0,
                "pool_rule": "interleaved", "return_min_cost_usd": 250.0,
                "pool": _pool(30, 268_000), "excluded_count": 1,
                "queued": 3, "mark": mark, "dust": 39,
                "rank_min_size_usd": 100.0,
                "scope": {"complete": False, "read": 1_000, "seen": 10_000,
                          "seen_floor": True, "launch": False,
                          "short": "partial read",
                          "headline": "Most profitable in 1,000 of at least "
                                      "10,000 transactions read (the newest "
                                      "600 and 400 older ones)",
                          "caveat": "the token's biggest (often earliest) "
                                    "traders may be in the part not read: "
                                    "absent, not unprofitable"},
                "coverage": {"signatures_seen": 10_000,
                             "transactions_read": 1_000,
                             "oldest_ts": now - 2 * 86400,
                             "newest_ts": now - 600, "complete": False,
                             "more_history": True,
                             "unread_transactions": 9_000,
                             "trades": 640, "traders": 134,
                             "unpriced_trades": 12, "mark": mark},
                "rows": [{"rank": 1, "wallet": UNCLE, "total_usd": 8_000.0,
                          "realised_usd": None, "unrealised_usd": 8_000.0,
                          "pnl_basis": "unrealised", "realised_state": "none",
                          "trades": 1, "buys": 1, "sells": 0,
                          "still_holding": True, "in_ledger": True,
                          "trader_quality": "CONSISTENT",
                          "evidence_state": "MEASURED", "concerns": []},
                         {"rank": 2, "wallet": WHALE2, "total_usd": 240.0,
                          "realised_usd": 240.0, "unrealised_usd": None,
                          "pnl_basis": "realised",
                          "realised_state": "measured", "return_pct": 60.0,
                          "trades": 2, "buys": 1, "sells": 1,
                          "status": "sold_out", "hold_seconds": 1380,
                          "in_ledger": False},
                         {"rank": 3, "wallet": OTHER, "total_usd": 22.32,
                          "realised_usd": 22.32, "unrealised_usd": None,
                          "pnl_basis": "realised",
                          "realised_state": "measured", "return_pct": 3.0,
                          "trades": 2, "buys": 1, "sells": 1,
                          "status": "sold_out", "hold_seconds": 7200,
                          "in_ledger": False}]}), None
    if which == "top_wallets":
        # `services.top_wallets.top_wallets(period, limit=10)`'s row shape,
        # as `commands._topwallets_card` calls it -- the evidence gate on.
        def tw_row(chain, wallet, realised, unrealised, mode, **kw):
            total = (None if realised is None and unrealised is None
                     else (realised or 0) + (unrealised or 0))
            return {"chain": chain, "wallet": wallet, "state": "measured",
                    "realised_usd": realised, "unrealised_usd": unrealised,
                    "unrealised_state": ("measured" if unrealised is not None
                                         else "not_measured"),
                    "total_pnl_usd": total, "coverage_mode": mode, **kw}
        with nicknames(NAMES):
            return render.top_wallets_card({
                "period": "30d",
                "evidence_gate": {"applied": True, "gate": "MEASURED",
                                  "passed": 2,
                                  "note": "Wallets at evidence MEASURED or "
                                          "above are listed first, so a tiny "
                                          "sample cannot outrank a tested "
                                          "one."},
                "rows": [
                    tw_row("solana", UNCLE, 9_800.0, 2_200.0, "tracked",
                           win_rate=58.0, graded_sells=19, trades=44,
                           tokens=12, trader_quality="CONSISTENT",
                           evidence_state="CONSISTENT",
                           ranking_gate_passed=True, concerns=[]),
                    tw_row("solana", WHALE2, 1_100.0, 7_000.0,
                           "alerted_buys_only", win_rate=None,
                           graded_sells=0, trades=9, tokens=6,
                           trader_quality="UNPROVEN",
                           evidence_state="MEASURED",
                           ranking_gate_passed=True, concerns=["POOR"],
                           follow_state="DO_NOT_FOLLOW",
                           follow_basis="bad_record"),
                    tw_row("base", EVM_BUYER, 14_400.0, None, "backfilled",
                           win_rate=71.0, graded_sells=7, trades=12,
                           tokens=5, trader_quality="UNPROVEN",
                           evidence_state="EARLY_EVIDENCE",
                           ranking_gate_passed=False, concerns=[])]}), None
    if which.startswith("help"):
        import helpmenu
        topic = which.split(":", 1)[1] if ":" in which else "home"
        return (helpmenu.panel(topic, is_admin=True),
                helpmenu.keyboard(topic, is_admin=True))
    if which == "release":
        import changelog
        entries = [v for v in vars(changelog).values()
                   if isinstance(v, list) and v and isinstance(v[0], dict)
                   and "version" in v[0]]
        return changelog.card(entries[0][0]), None
    if which.startswith("walletcheck:"):
        page = which.split(":", 1)[1]
        # The score, record and performance pages read `rating`, `gmgn`,
        # `wins`/`losses`/`cycle`/`tradesSeen` -- every one of which
        # `check_wallet` sends -- and never `raytrack` (the overview's; it
        # lives on the "walletcheck" fixture). Without them these pages
        # rendered "No verdict" and "No cross-token record" in the gallery.
        r = {"chain": "solana", "address": UNCLE, "labels": ["smart_money"],
             "style": "momentum", "styleWhy": "buys strength",
             "usdKnown": True, "usdTotal": 29_800,
             "stableUsd": 300, "positionCount": 7,
             "positions": [{"symbol": "holyshit", "usd": 1800}],
             "txCount": 1284, "txExact": True, "firstTxTs": now - 210 * 86400,
             "lastTxTs": now - 540, "misses": {}, "gmgnStatus": None,
             "rating": WALLETCHECK_RATING,
             "gmgn": {"period": "30d", "statsKnown": True, "winRate": 41.0,
                      "tokens": 22, "realisedUsd": 11_900.0,
                      "unrealisedUsd": 2_300.0, "netUsd": 14_200.0,
                      "allTimeRealisedUsd": 88_000.0, "buys": 61, "sells": 38,
                      "rugged": 11, "losers": 3, "small": 4, "good": 3,
                      "moon": 1, "avgHoldSec": 5 * 3600, "tags": [],
                      "createdTokens": 0, "twitter": None, "followers": 0},
             "wins": [{"symbol": "holyshit", "pnl": 4_100.0, "sells": 3},
                      {"symbol": "BOCCA", "pnl": 1_250.0, "sells": 2}],
             "losses": [{"symbol": "VENT", "pnl": -2_800.0, "sells": 4},
                        {"symbol": "PEPE", "pnl": -410.0, "sells": 1}],
             "tradesSeen": 9,
             "cycle": {"known": True, "tokens": 30, "buys": 52, "sells": 38,
                       "buysPerToken": 1.7, "dcaShare": 0.4, "dca": True,
                       "cycling": False, "sampleDepth": 3.0}}
        if page == "p_unread":
            # No GMGN key: the activity was never read (`_recent_trades`).
            r = {**r, "wins": [], "losses": [], "tradesSeen": None,
                 "tradesWhy": "no GMGN key",
                 "cycle": {"known": False, "read": False,
                           "why": "no GMGN key"}}
            page = "p"
        return render.wallet_check(r, page), render.check_keyboard("s1", page)
    if which == "walletcheck_evm_record":
        # `check_wallet_evm`'s Record page: the chain-built record in
        # `evm_record.build`'s shape -- `tokens` is every token bought,
        # `winRate` is over the CLOSED ones, no unrealised figure.
        r = {"chain": "base", "chainName": "Base", "address": EVM_BUYER,
             "labels": [], "style": None, "styleWhy": None,
             "usdKnown": True, "usdTotal": 41_000, "positionCount": 6,
             "positions": [{"symbol": "USDC", "usd": 30_000}],
             "stableUsd": 0, "txCount": 812, "txExact": True,
             "firstTxTs": None, "lastTxTs": now - 3600,
             "misses": {"age": "the wallet has more than one page of "
                               "history, so its first transaction was not "
                               "read back"},
             "nativeSymbol": "ETH", "gmgnStatus": None, "wins": [],
             "losses": [], "tradesSeen": None, "cycle": None,
             "unpricedCount": 3, "rating": WALLETCHECK_RATING,
             "gmgn": {"source": "chain", "statsKnown": True, "tokens": 12,
                      "closed": 5, "wins": 4, "losses": 1, "winRate": 80.0,
                      "buys": 19, "sells": 7, "realisedUsd": 1_200.0,
                      "netUsd": 1_200.0, "avgHoldSec": 2 * 86400,
                      "openCount": 7, "swaps": 26, "skipped": 2,
                      "approximate": True, "rugged": 0, "losers": 1,
                      "small": 2, "good": 2, "moon": 0}}
        return render.wallet_check(r, "r"), render.check_keyboard("s1", "r")
    if which == "deep_dive":
        from audit import command as _cmd
        # A Solana holder row as `scan.one()` writes it (no symbol, no chain:
        # those come from the scan, through `holder_view`, as the pager does).
        # The money agrees with itself the way `value_activity` makes it:
        # floating = holding - open cost, net = proceeds + holding - cost,
        # and the first entry, the average and the move since all sit on one
        # supply ($2.1M first, $3.0M average, ~$8.3M now).
        row = {"owner": BUYER, "rank": 3, "labels": ["dormant_10d", "whale"],
               "pct": 1.2, "positionUsd": 25_400.0, "entryMcap": 2_100_000,
               "pnlPct": 294.0, "buys": 26, "sells": 14, "usdKnown": True,
               "usdTotal": 312_000, "positionCount": 9,
               "positions": [{"symbol": "HIGGS", "usd": 25_400}],
               "dormantGapSec": 33 * 86400,
               "lastActiveBeforeTs": now - 33 * 86400,
               "pnl": {"costUsd": 18_000, "openCostUsd": 9_200,
                       "floatingUsd": 16_200, "floatingPct": 176.1,
                       "realisedUsd": 14_600, "holdingUsd": 25_400,
                       "netUsd": 22_000, "netPct": 122.2,
                       "avgMcap": 3_000_000, "hasSold": True},
               "gmgn": {"statsKnown": True, "winRate": 41.0, "tokens": 22,
                        "realisedUsd": 11_900, "netUsd": 23_200,
                        "avgHoldSec": 86400}}
        result = {"token": {"mint": HIGGS, "symbol": "HIGGS"},
                  "gmgnStatus": None, "holders": [row]}
        return render.wallet(_cmd.holder_view(result, row), 2, 50), None
    if which == "progress":
        return render.progress(HIGGS, "wallets", 31, 50, 42), None
    if which == "scan_busy":
        return (render.scan_busy(HIGGS, BOCCA, 95),
                render.scan_busy_keyboard(BOCCA))
    if which == "scan_cancelled":
        return render.scan_cancelled(HIGGS), None
    if which == "chain_ask":
        return (render.wallet_chain_ask(EVM_BUYER),
                render.wallet_chain_keyboard(EVM_BUYER))
    if which == "wallet_offer":
        return render.wallet_offer(UNCLE), render.wallet_offer_keyboard(UNCLE)
    if which == "watch_offer":
        return (render.watch_offer(HIGGS, "HIGGS"),
                render.watch_offer_keyboard(
                    HIGGS, [("1h", 3600), ("6h", 21600), ("24h", 86400),
                            ("3d", 259200)]))
    if which == "watch_already":
        return (render.watch_already(HIGGS, "HIGGS", now + 32100,
                                     mcap_now=1_100_000, mcap_at=4_230_000),
                render.watch_already_keyboard(HIGGS))
    if which == "unwatch_confirm":
        rows = [{"mint": HIGGS, "chain": "solana", "symbol": "HIGGS"},
                {"mint": BOCCA, "chain": "solana", "symbol": "BOCCA"}]
        return render.watch_list_confirm(rows, "this chat")
    if which == "unwatch_done":
        return render.watch_list_stopped(["HIGGS", "BOCCA"], "this chat"), None
    if which == "dormant_picker":
        rows = [{"mint": HIGGS, "chain": "solana", "symbol": "HIGGS"},
                {"mint": HEEHAW, "chain": "solana", "symbol": "HeeHaw"},
                {"mint": BOCCA, "chain": "solana", "symbol": "BOCCA"}]
        return render.dormant_picker(rows, {HIGGS: 12, HEEHAW: 3, BOCCA: 0})
    if which == "daily":
        def tok(i, sym):
            return {"chain": "solana", "token": f"Token{i}" + "t" * 38,
                    "symbol": sym,
                    "tally": {"adds": {"fresh": 9, "whale": 3}, "wallets": 12,
                              "adds_primary": {"fresh": 9, "whale": 3},
                              "add_usd": 81000,
                              "add_usd_by_class": {"fresh": 21000,
                                                   "whale": 60000},
                              "new_entries": {"fresh": 9}, "fresh_whales": 1,
                              "exits_known": False, "full_exits": 0,
                              "reductions": {}, "small_reductions": 0,
                              "biggest_reduction": None, "net_usd": None},
                    "verdict": {"decision": "hold_accumulation",
                                "icon": "\U0001F7E2",
                                "label": "HOLD / ACCUMULATION",
                                "confidence": "MEDIUM",
                                "reasons": ["12 wallets added, 3 whale, "
                                            "9 fresh",
                                            "$81,000 of adds recorded"],
                                "missing": ["reductions"], "net": 40.0}}
        snap = {"ready": True, "tracked": 2, "since": now - 86400,
                "until": now, "tokens": [tok(1, "HIGGS"), tok(2, "BOCCA")],
                "summary": {"tokens": 2, "accumulating": 2, "mixed": 0,
                            "distributing": 0, "quiet": 0,
                            "classes": {"fresh": 18, "whale": 6},
                            "add_usd": 162000, "reductions": 0,
                            "full_exits": 0, "exit_blind_tokens": 2},
                "leaderboards": {}}
        return render.daily_report(snap)[0], None
    if which.startswith("intro:"):
        import intro
        part = which.split(":", 1)[1]
        if part == "greeting":
            # As a GROUP gets it: the "addressed to me" hint is a section
            # of the card there, which the gallery never drew.
            return intro.greeting("owner", "group"), None
        if part == "nudge":
            return intro.NUDGE, intro.nudge_keyboard()
        return intro.addressing_card(), None
    if which == "locked":
        import access
        return access.locked_message({"id": -100, "type": "group",
                                      "title": "Alpha room"}, "owner"), None
    raise KeyError(which)


def _g(group, name, build, renderer, *, budget="alert", kind=None,
       reply_to=None, note="", v3=False) -> Fixture:
    return Fixture(name, build, budget=budget, kind=kind, group=group,
                   v3=v3, renderer=renderer, reply_to=reply_to, note=note)


PENDING: list[Fixture] = [
    _g("5E Commands", "/toptraders", lambda: _panel("top_traders"),
       "render.top_traders_card", budget="panel", kind="top_traders"),
    _g("5E Commands", "/toptraders · a partial walk (Cali)",
       lambda: _panel("top_traders_partial"),
       "render.top_traders_card", budget="panel", kind="top_traders"),
    _g("5E Commands", "/topwallets", lambda: _panel("top_wallets"),
       "render.top_wallets_card", budget="panel", kind="top_wallets"),
    _g("5E Commands", "scan progress", lambda: _panel("progress"),
       "render.progress", budget="panel", kind="progress"),
    _g("5E Commands", "scan busy", lambda: _panel("scan_busy"),
       "render.scan_busy", budget="panel", kind="progress"),
    _g("5E Commands", "scan cancelled", lambda: _panel("scan_cancelled"),
       "render.scan_cancelled", budget="panel", kind="error"),
    _g("5E Commands", "which chain?", lambda: _panel("chain_ask"),
       "render.wallet_chain_ask", budget="panel", kind="wallet"),
    _g("5E Commands", "wallet offer", lambda: _panel("wallet_offer"),
       "render.wallet_offer", budget="panel", kind="wallet"),
    _g("5E Commands", "unwatch all? (confirm)",
       lambda: _panel("unwatch_confirm"), "render.watch_list_confirm",
       budget="panel", kind="done"),
    _g("5E Commands", "unwatched", lambda: _panel("unwatch_done"),
       "render.watch_list_stopped", budget="panel", kind="done"),
    _g("5E Announcements", "daily report (first message)",
       lambda: _panel("daily"), "render.daily_report", budget="panel",
       kind="daily_report"),
    # Pending, not in COMMAND_FIXTURES: `full_list` is still v2 (no cardkit
    # head), so the skeleton test would refuse it until it is ported. Drawn
    # here so the gallery shows the real a:L pages; its honesty is pinned
    # by tests.py's test_the_full_list_says_what_each_entry_was.
    _g("5E Commands", "📋 list them all at once (a:L)",
       lambda: _command("full_list"), "render.full_list", budget="panel",
       kind="scan"),
    # Group replies still on v2 (tracked.py's plain `fit(L)` lines,
    # wallet_record_card's section/kv), drawn through the real functions
    # so the gap is visible (docs/CARD_SYSTEM_V3.md, "STILL ON v2").
    _g("5E Commands", "/trackedwallets (a group list)",
       lambda: _command("tracked_panel"), "tracked.panel", budget="panel",
       kind="wallet"),
    _g("5E Commands", "/trackedwallets · a wallet with its own bars",
       lambda: _command("tracked_detail_bars"), "tracked.detail",
       budget="panel", kind="wallet"),
    _g("5E Commands", "/trackedwallets · unticked before the follow-ups",
       lambda: _command("tracked_detail_unticked"), "tracked.detail",
       budget="panel", kind="wallet"),
    _g("5E Commands", "/add · already saved", lambda: _command("tracked_added"),
       "tracked.added_card", budget="panel", kind="wallet"),
    _g("5E Commands", "/wallet · alerted buys only",
       lambda: _command("wallet_record"), "render.wallet_record_card",
       budget="panel", kind="wallet"),
    _g("5E Commands", "/wallet · backfilled",
       lambda: _command("wallet_record_backfilled"),
       "render.wallet_record_card", budget="panel", kind="wallet"),
    _g("5E Commands", "/status", lambda: _command("status"),
       "commands._status_lines", budget="panel", kind="status"),
]

#: CARD SYSTEM v3, family 7 (ops) and the announcements: on cardkit, so in
#: the registry the skeleton test measures under CARDKIT_STRICT=1.
_TOK = frozenset({"token", "unsolicited"})
OPS_AND_NOTES: list[Fixture] = [
    _f("volume surge · held", _volume, kind="volume",
       traits=_TOK, mint=HIGGS, group="5A Market signals",
       renderer="render.volume_surge_card"),
    _f("volume surge · held 2 of the last 3, not in a row",
       lambda: _volume(sustained=2), kind="volume", traits=_TOK, mint=HIGGS,
       group="5A Market signals", renderer="render.volume_surge_card"),
    _f("coordinated buy · bundle-like, shared funder", _coordinated,
       kind="coordinated", traits=_TOK, mint=HIGGS,
       group="5A Market signals", renderer="render.coordinated_card"),
    _f("coordinated buy · no funder, partly priced",
       lambda: _coordinated(False, kind="COORDINATED ACTIVITY", usd=2400.0,
                            unpriced=2, shared_funder=None, shared_funded=0),
       kind="coordinated", traits=_TOK, mint=HIGGS,
       group="5A Market signals", renderer="render.coordinated_card",
       note="H2"),
    _f("coordinated buy · found 5h after it bought",
       lambda: _coordinated(first_ts=int(time.time()) - 5 * 3600),
       kind="coordinated", traits=_TOK, mint=HIGGS,
       group="5A Market signals", renderer="render.coordinated_card"),
    _f("incident", lambda: _ops("incident"), budget="ops", kind="incident",
       group="5C Ops", renderer="ops.cards.incident_card"),
    _f("repaired and verified", lambda: _ops("repaired"), budget="ops",
       kind="repaired", group="5C Ops", renderer="ops.cards.repaired"),
    _f("repair ran, not verified", lambda: _ops("repair_degraded"),
       budget="ops", kind="degraded", group="5C Ops",
       renderer="ops.cards.repaired"),
    _f("repair failed", lambda: _ops("repair_failed"), budget="ops",
       kind="repair_failed", group="5C Ops",
       renderer="ops.cards.repair_failed"),
    _f("repair failed · last automatic attempt",
       lambda: _ops("repair_failed_final"), budget="ops",
       kind="repair_failed", group="5C Ops",
       renderer="ops.cards.repair_failed"),
    # No "QA unavailable" card: nothing sends one (worker.py notifies only
    # on a FAILED run, and /qa answers with the reply below).
    _f("QA failed", lambda: _ops("qa"), budget="ops", kind="qa",
       group="5C Ops", renderer="ops.cards.qa_card"),
    _f("/qa reply", lambda: _ops("qa_reply"), budget="ops", kind="qa",
       group="5C Ops", renderer="ops.telegram.qa_reply"),
    # The generic card's ONE production use: `producers.emit`'s fallback
    # when the wallet card cannot be drawn. (The LARGE SELL and the
    # PROVIDER_COOLDOWN fixtures drew cards nothing sends: no judge makes a
    # sell hit, and a cooldown is observe-only.)
    _f("wallet alert · the generic card's fallback",
       lambda: _ops("generic_fallback"), budget="ops", kind="buy",
       group="5C Ops", renderer="ops.cards.card"),
    _f("Helius credits used up", lambda: _ops("helius_quota_out"),
       budget="ops", kind="degraded", group="5C Ops",
       renderer="ops.cards.card"),
    _f("Helius key serving again", lambda: _ops("helius_quota_back"),
       budget="ops", kind="degraded", group="5C Ops",
       renderer="ops.cards.card"),
    _f("digest of held signals", lambda: _backlog("backlog"),
       budget="digest", kind="digest", group="5C Ops",
       renderer="ops.digest.backlog_card"),
    _f("release card", lambda: _panel("release"), budget="panel",
       kind="release", group="5E Announcements", renderer="changelog.card"),
    _f("what's new (public note)", lambda: _notes("announce"),
       budget="panel", kind="note", group="5E Announcements",
       renderer="announce.post"),
    _f("approve a broadcast", lambda: _notes("approve"), budget="panel",
       kind="approve", group="5E Announcements",
       renderer="broadcast.card"),
    _f("where a broadcast goes", lambda: _notes("going_to"),
       budget="panel", kind="chats", group="5E Announcements",
       renderer="broadcast.recipients"),
    _f("lockdown notice", lambda: _notes("lockdown"), budget="panel",
       kind="lockdown", group="5E Announcements",
       renderer="commands.LOCKDOWN_NOTICE"),
    _f("lockdown lifted", lambda: _notes("lockdown_lifted"),
       budget="panel", kind="done", group="5E Announcements",
       renderer="commands.LOCKDOWN_LIFTED"),
    _f("welcome (in a group)", lambda: _panel("intro:greeting"),
       budget="panel", kind="welcome", group="5E Announcements",
       renderer="intro.greeting"),
    _f("locked room (in a group)", lambda: _panel("locked"),
       budget="panel", kind="locked", group="5E Announcements",
       renderer="access.locked_message"),
    *[_f(f"setup page {i + 1}/3", lambda i=i: _notes(f"setup:{i}"),
         budget="panel", kind="welcome", group="5E Announcements",
         renderer="intro.page") for i in range(3)],
    _f("nudge", lambda: _panel("intro:nudge"), budget="panel",
       kind="settings", group="5E Announcements", renderer="intro.NUDGE"),
    _f("how to reach me", lambda: _panel("intro:addressing"),
       budget="panel", kind="notice", group="5E Announcements",
       renderer="intro.addressing_card"),
    *[_f(f"/help {p}", lambda p=p: _panel(f"help:{p}"), budget="panel",
         kind="help", group="5D Commands", renderer="helpmenu.panel")
      for p in ("home", "track", "wallets", "audit", "watch", "commands",
                "admin")],
]
ALERT_FIXTURES += OPS_AND_NOTES


# ------------------------------------------- command replies and panels ---
#
# CARD SYSTEM v3, family 8 (docs/CARD_SYSTEM_V3.md section 8): the replies a
# person ASKS for, on the PANEL budget. Built through the real renderers and
# keyboards; `test_every_alert_card_follows_the_one_skeleton` measures each
# one (they ride in ALERT_FIXTURES below) and the gallery draws them.

def _command(which: str):
    """The panel variants `_panel` does not draw: the honest edge cases."""
    from audit import render
    now = int(time.time())
    if which == "price_missing":
        return render.price_card({"mint": HIGGS, "found": False}), None
    if which == "price_full":
        return render.price_card({
            "mint": HIGGS, "found": True, "symbol": "HIGGS",
            "name": "Higgs Boson", "ageSeconds": 9 * 86400, "liqRatio": 11.5,
            "market": {"priceUsd": 0.000421, "marketCap": 1_100_000,
                       "liquidityUsd": 96_000, "volume24h": 1_900_000,
                       "volume1h": 80_000, "change24h": 12.0,
                       "change1h": -2.1, "buys1h": 41, "sells1h": 30,
                       "dex": "pumpswap", "pairCount": 3,
                       "website": "https://higgs.example",
                       "twitter": "https://x.com/higgs"},
            "token": {"mintAuthority": None, "freezeAuthority": None},
            "holders": {"owners": 1284, "capped": False,
                        "top": [2.5, 2.4, 2.3, 2.3, 2.1, 2.0, 2.0, 1.9,
                                1.8, 1.7], "top10Pct": 21.0,
                        "pooledPct": 9.8}}), render.price_keyboard(HIGGS)
    if which == "holders_unanswered":
        return render.holder_card(
            HIGGS, "HIGGS", 1284, [render._holder_row("1h", 1284, 1272)],
            asked=6 * 3600, measured=None, span="6h",
            first_seen=(1200, 3 * 3600)), render.holder_keyboard(HIGGS)
    if which == "holders_first_ask":
        # A token nobody here has counted before: `holder_report` reads the
        # series BEFORE writing this count, so there is no earlier record.
        return render.holder_card(
            HIGGS, "HIGGS", 1284, [render._holder_row("1h", 1284, 1272)],
            asked=6 * 3600, measured=None, span="6h", first_seen=None,
            chain="solana"), render.holder_keyboard(HIGGS)
    if which == "full_list":
        # 📋 "List them all at once" (a:L): `full_list` on a scan result,
        # holders as `scan.one()` writes them -- one bought (entry cap, move
        # since, money on both bases), one airdropped, one never priced.
        rows = scan_holders(3, notable=3)
        rows[0].update({"owner": BUYER, "labels": ["dormant_10d", "whale"],
                        "entryMcap": 2_100_000, "pnlPct": 294.0, "buys": 26,
                        "sells": 14, "usdKnown": True, "usdTotal": 312_000,
                        "positionCount": 9, "positionUsd": 25_400,
                        "dormantGapSec": 33 * 86400,
                        "pnl": {"costUsd": 18_000, "openCostUsd": 9_200,
                                "floatingUsd": 16_200, "floatingPct": 176.1,
                                "realisedUsd": 14_600, "holdingUsd": 25_400,
                                "netUsd": 22_000, "netPct": 122.2,
                                "avgMcap": 3_000_000, "hasSold": True}})
        rows[1].update({"owner": UNCLE, "labels": ["fresh"],
                        "entryHow": "airdrop", "entryFrom": FUNDER,
                        "buys": 0, "sells": 0})
        rows[2].update({"owner": DORMANT, "labels": ["rich"],
                        "entryPriceMiss": "older than price history",
                        "buys": 3, "sells": 0, "usdKnown": True,
                        "usdTotal": 48_000, "positionCount": 4})
        with nicknames(NAMES):
            return render.full_list({"token": {"mint": HIGGS,
                                               "symbol": "HIGGS"},
                                     "holders": rows})[0], None
    if which == "scan_evm_diff":
        data = {"chain": "base",
                "token": {"mint": PEPE, "symbol": "PEPE", "chain": "base",
                          "mintedTs": now - 400 * 86400,
                          "authorityModel": "erc20", "verified": True,
                          "proxy": False},
                "market": {"marketCap": 3.1e9, "liquidityUsd": 42_000_000,
                           "volume24h": 310_000_000},
                # Blockscout gave a count, so it is exact (not a floor).
                "stats": {"uniqueOwners": 412_000, "ownersCapped": False,
                          "pooledPct": 21.4,
                          "scanned": 40, "notable": 9, "notablePct": 4.1,
                          "flaggedPct": 0},
                "absent": {"insider": True, "bundle": True},
                "holders": [],
                # What `scan_diff.compare` returns: an "upsized" row is a
                # QUANTITY move (`qty_pct`; the token rose 12%, so $1.0k ->
                # $2.0k is +78.6% tokens), `pct` the dollar change beside it.
                "diff": {"available": True, "gap_seconds": 3 * 3600,
                         "market": {"mcap_pct": 12.0, "liquidity_pct": -3.0,
                                    "holders_now": 412_040,
                                    "holders_then": 412_000},
                         "changes": [
                             {"kind": "new", "owner": EVM_BUYER, "usd": 1200.0,
                              "pct": 0.12, "labels": ["whale"],
                              "worth": 1_840_000.0},
                             {"kind": "gone", "owner": OTHER, "was": 900.0},
                             {"kind": "upsized", "owner": UNCLE, "was": 1000.0,
                              "usd": 2000.0, "pct": 100.0, "qty_pct": 78.6}]}}
        with nicknames(NAMES):
            return render.summary(data), None
    if which == "scan_first":
        data = {"token": {"mint": HIGGS, "symbol": "HIGGS",
                          "mintedTs": now - 9 * 86400, "mintAuthority": "live",
                          "freezeAuthority": None},
                "market": {"marketCap": 1_100_000, "liquidityUsd": 96_000},
                "stats": {"uniqueOwners": 1284, "pooledPct": 9.8,
                          "scanned": 50, "notable": 17, "notablePct": 13.2,
                          "flaggedPct": 23, "entryUnknown": 2},
                "holders": [],
                # `wallet_discovery.scan_top_traders`' answer: recent, and
                # the pool decided from this scan's own market reading.
                "topTraders": {"recent": False, "pool": _pool(30, 1_100_000)},
                "diff": {"available": False,
                         "reason": "first scan of this token in this chat"}}
        return render.summary(data), None
    if which == "scan_large_cap":
        # Owner, 2026-10-11: a VERIFIED current cap over $50M walks the
        # top 100 -- the card names the pool the walk will use.
        data = {"token": {"mint": HIGGS, "symbol": "HIGGS",
                          "mintedTs": now - 90 * 86400, "mintAuthority": None,
                          "freezeAuthority": None},
                "market": {"marketCap": 72_000_000, "liquidityUsd": 2_400_000,
                           "priceUsd": 0.072, "source": "dexscreener"},
                "stats": {"uniqueOwners": 18_402, "pooledPct": 21.0,
                          "scanned": 50, "notable": 22, "notablePct": 31.0,
                          "flaggedPct": 4, "entryUnknown": 5},
                "holders": [],
                "topTraders": {"recent": False,
                               "pool": _pool(100, 72_000_000)},
                "diff": {"available": False,
                         "reason": "first scan of this token in this chat"}}
        return render.summary(data), None
    if which == "scan_recent_partial":
        # The 2026-10-15 Cali report: a /scan inside the half hour whose
        # recent walk read PART of the history -- the line says so, never
        # "top 30" (`wallet_discovery.scan_top_traders` carries the walk's
        # `top_traders.scope_of`).
        data = {"token": {"mint": HIGGS, "symbol": "CALI",
                          "mintedTs": now - 2 * 86400, "mintAuthority": None,
                          "freezeAuthority": None},
                "market": {"marketCap": 268_000, "liquidityUsd": 41_000},
                "stats": {"uniqueOwners": 1_904, "pooledPct": 12.0,
                          "scanned": 50, "notable": 3, "notablePct": 2.1,
                          "flaggedPct": 9, "entryUnknown": 4},
                "holders": [],
                "topTraders": {"recent": True, "pool": _pool(30, 268_000),
                               "scope": {"complete": False, "read": 1_000,
                                         "seen": 10_000, "seen_floor": True,
                                         "launch": False}},
                "diff": {"available": False,
                         "reason": "first scan of this token in this chat"}}
        return render.summary(data), None
    if which in ("bundle", "cluster"):
        members = [{"wallet": w, "pct": p, "usd": u, "sol": s}
                   for w, p, u, s in ((BUYER, 1.2, 1400.0, 2.5),
                                      (DORMANT, 0.9, 1100.0, 2.0),
                                      (HEEHAW_BUYER, 0.6, 600.0, 1.5))]
        wallets = [m["wallet"] for m in members]
        token = {"chain": "solana", "symbol": "HIGGS", "mint": HIGGS}
        if which == "bundle":
            c = {"measured": True, "status": "HEURISTIC",
                 "disclaimer": "Same-slot buying is a pattern, not proof of "
                               "one owner.",
                 "groups": [{"kind": "BUNDLE-LIKE", "wallets": wallets,
                             "pct": 2.7, "slots": [301_442_118],
                             "same_slot": True, "entry_ts": now - 3 * 3600,
                             "capital_usd": 3100.0, "capital_known": 3,
                             "holding_usd": 2900.0,
                             "shared_funders": [FUNDER], "members": members,
                             "evidence": ["3 wallets bought in one slot",
                                          "one funder sent SOL to all 3"]}]}
            return render.coordination_card(c, token, "B", 0), None
        c = {"measured": True, "status": "HEURISTIC",
             "disclaimer": "A shared funder is a link, not proof of one owner.",
             "cluster_rows": [{"type": "FUNDING", "state": "POSSIBLE CLUSTER",
                               "wallets": wallets, "pct": 2.7,
                               "holding_usd": 2900.0, "capital_usd": 3100.0,
                               "capital_known": 2, "funder": FUNDER,
                               "funded_sol": 6.0, "funded_known": 3,
                               "funded_first_ts": now - 2 * 86400,
                               "funded_last_ts": now - 86400,
                               "funder_is_deployer": False,
                               "funder_holder": {"rank": 12, "pct": 0.4},
                               "members": members,
                               "evidence": ["one funder sent SOL to 3 holders"],
                               "why_not_stronger": "the funder is busy"}]}
        return render.coordination_card(c, token, "K", 0), None
    if which == "deep_dive_named":
        h = {"owner": UNCLE, "rank": 1, "labels": ["smart_money", "scam"],
             "pct": 2.4, "positionUsd": None, "entryHow": "airdrop",
             "entryFrom": FUNDER, "buys": 0, "sells": 0, "usdKnown": False,
             "chain": "solana", "gmgn": {"statsKnown": False},
             "rating": {"band": "thin", "score": 22,
                        "notes": [{"points": -20, "text": "funded by a "
                                   "flagged wallet"}]}}
        with nicknames(NAMES):
            return render.wallet(h, 0, 50), None
    if which == "walletcheck_category":
        # Labels as production makes them on Solana (`apply_trader_tags`:
        # kol, smart_money, bot, arb -- never "whale"; the category carries
        # the size). An unknown wallet still gets the stored-record stack
        # `stored_record` always builds: a ledger whose backfill was just
        # queued, and a verdict read that found no row.
        r = {"chain": "solana", "address": BUYER, "usdKnown": True,
             "txCount": 39, "txExact": True, "labels": [], "misses": {},
             "firstTxTs": now - 580 * 86400, "lastTxTs": now - 28 * 86400,
             "usdTotal": 250_000.0, "positions": [{"symbol": "X",
                                                   "usd": 250_000.0}],
             "positionCount": 1, "rating": WALLETCHECK_RATING,
             "category": {"category": "dormant_whale",
                          "groups": ["whale", "dormant"], "quiet_days": 28},
             "raytrack": {"known": False,
                          "ledger": {"mode": "alerted_buys_only",
                                     "holding_verified": False, "trades": 0,
                                     "top": [], "statements": [],
                                     "backfill": {"state": "QUEUED"}},
                          "verdict": None}}
        return render.wallet_check(r, "o"), render.check_keyboard("s1", "o")
    if which == "watchlist_engine":
        rows = [{"mint": HIGGS, "chain": "solana", "symbol": "HIGGS",
                 "until": now + 32100, "alerts": 3, "mcap": 1.1e6,
                 "mcapAtWatch": 4.2e6,
                 "tracking": {"tracking": True, "expires_in": 0,
                              "intervals": ["15m"]}}]
        # The rows `commands.py` builds: `alerting_elsewhere` is whether
        # another room holds a live, alerting seat on the token.
        engine = [{"token": BOCCA, "symbol": "BOCCA",
                   "reason": "TRACKED_WALLET_BUY", "alerting_elsewhere": False},
                  {"token": PEPE, "symbol": "PEPE", "reason": "RADAR_DISCOVERY",
                   "alerting_elsewhere": True}]
        return render.watch_list(rows, 10, engine), \
            render.watch_list_keyboard(rows)
    if which == "watchlist_empty":
        return render.watch_list([], 10, [{"token": BOCCA, "symbol": "BOCCA",
                                           "why": "a tracked wallet bought it"}]), None
    if which == "watch_started_bnb":
        return render.watch_started("0x" + "b" * 40, "CAKE", now + 6 * 3600,
                                    chain="bnb"), None
    if which == "watch_ask_custom":
        return render.watch_ask_custom("HIGGS"), None
    if which == "dormant_empty":
        return render.dormant_card("HIGGS", HIGGS, [], since=now - 86400)
    if which == "dormant_evm_blank":
        rows = [{"wallet": EVM_BUYER, "gapSec": 0, "wokeSec": 0,
                 "at": now - 600, "buyUsd": 900, "buys": 1, "checked": 0,
                 "labels": ["dormant_10d"]}]
        return render.dormant_card("PEPE", PEPE, rows, since=now - 86400,
                                   chain="base")
    if which == "tracking_off":
        st = {"tracking": False, "status": "paused", "chain": "solana"}
        return render.tracking_panel(st, HIGGS, "HIGGS", _track_vocab()), \
            render.track_keyboard("solana", HIGGS, st)
    if which == "tracking_many":
        st = {"tracking": True, "status": "active", "expires_in": None,
              "chain": "solana",
              "events": ["whale_buy", "sell", "exit", "price_move",
                         "volume_spike"],
              "intervals": ["5m"], "thresholds": {"price_pct": 20,
                                                  "volume_x": 3},
              "checks": 12, "events_fired": 3, "no_change": 9,
              "provider_calls": 4, "costs_provider_calls": True,
              "market_paced": True, "market_min_interval": 1800}
        return render.tracking_panel(st, HIGGS, None, _track_vocab()), \
            render.track_keyboard("solana", HIGGS, st)
    if which.startswith("tracked_"):
        import tracked
        with _personal_list() as (scope, user):
            if which == "tracked_panel":
                return tracked.panel(scope, user, where="the test group")
            if which == "tracked_detail_unticked":
                return tracked.detail(scope, user, 2, CALID[:6])
            if which == "tracked_detail_bars":
                return tracked.detail(scope, user, 0, UNCLE[:6])
            if which == "tracked_added":
                import personal
                e = personal.get(scope, user, UNCLE)
                return tracked.added_card(e, UNCLE, "unchanged", scope, user)
    if which == "status":
        import commands
        with _personal_list() as (scope, user):
            return commands.audit_render.fit(
                commands._status_lines(scope, user)), None
    if which.startswith("wallet_record"):
        q = {"ok": True, "chain": "solana", "address": UNCLE,
             "profile": {"coverage_mode": "alerted_buys_only"},
             "financials": {"value_usd": 7_000.0, "realised_usd": 1_100.0,
                            "unrealised_usd": 2_400.0,
                            "total_pnl_usd": 3_500.0, "open_positions": 2,
                            "trades": 9, "holding_verified": False},
             "backfill": {"state": "QUEUED"},
             "reconciliation": {"statements": [
                 {"text": "RayTrack holds only the buys it alerted on; the "
                          "sells are not visible."}]},
             "pnl_30d": {"state": "measured", "total_pnl_usd": 3_500.0,
                         "buys": 9, "sells": 0, "win_rate": None,
                         "graded_sells": 0},
             "pnl_60d": {"state": "insufficient", "days_covered": 33},
             "holdings": [{"symbol": "BOCCA", "value_usd": 4_100.0},
                          {"symbol": "holyshit", "value_usd": 2_900.0}],
             "coverage": {"trades": 9, "priced": 9, "sells_visible": False}}
        if which == "wallet_record_backfilled":
            q = {**q, "profile": {"coverage_mode": "backfilled"},
                 "financials": {**q["financials"], "holding_verified": True,
                                "trades": 55, "realised_usd": -50_700.0,
                                "total_pnl_usd": -48_300.0},
                 "backfill": {"state": "COMPLETE", "tx_seen": 1_900},
                 "coverage": {"trades": 55, "priced": 52,
                              "sells_visible": False},
                 "pnl_30d": {"state": "measured", "total_pnl_usd": -1_200.0,
                             "buys": 5, "sells": 4, "win_rate": 25.0,
                             "graded_sells": 4},
                 "pnl_60d": {"state": "measured", "total_pnl_usd": -3_100.0,
                             "buys": 9, "sells": 8, "win_rate": 37.5,
                             "graded_sells": 8}}
        with nicknames(NAMES):
            return render.wallet_record_card(
                q, UNCLE, chain="solana", name="UncleWhale",
                verdict={"trader_quality": "PROMISING",
                         "evidence_state": "MEASURED",
                         "concerns": ["INCONSISTENT"],
                         "assessed_at": now - 3 * 3600},
                verdict_read=True), None
    if which == "settings":
        import commands
        return commands._settings_card(-100), commands._settings_keyboard(False)
    if which == "settings_advanced":
        import commands
        return (commands._settings_card(-100, advanced=True),
                commands._settings_keyboard(True))
    raise KeyError(which)


@contextlib.contextmanager
def _personal_list():
    """A throwaway `personal` store holding one person's group list, built
    through the real writers (add / set_state / set_prefs), restored after:
    a Solana wallet with its own bars, an EVM one (save-only), one whose
    boxes were all unticked before the follow-ups existed (so they still
    send), and one with every box unticked out of everything offered (so
    nothing sends). Yields (scope, user)."""
    import pathlib
    import tempfile

    import personal
    import trackprefs
    offered = list(trackprefs.ALERT_KINDS)
    saved = (personal.FILE, personal._db)
    personal.FILE = pathlib.Path(tempfile.mkdtemp()) / "personal_wallets.json"
    personal._db = {}
    scope, user = -100, 7
    try:
        personal.add(scope, user, UNCLE, "UncleWhale")
        personal.set_state(scope, user, UNCLE, alerts=True)
        personal.set_prefs(scope, user, UNCLE,
                           alerts_on=["buy", "sell", "exit"],
                           alerts_offered=offered,
                           thresholds={"min_buy_usd": 1000.0})
        personal.add(scope, user, EVM_BUYER, "base whale")
        personal.add(scope, user, CALID, "calid")
        personal.set_state(scope, user, CALID, alerts=True)
        personal.set_prefs(scope, user, CALID, alerts_on=[],
                           alerts_offered=list(trackprefs.LEGACY_OFFERED))
        personal.add(scope, user, OTHER, "muted one")
        personal.set_state(scope, user, OTHER, alerts=True)
        personal.set_prefs(scope, user, OTHER, alerts_on=[],
                           alerts_offered=offered)
        # Saved in this order, an hour apart in `added`, so the panel and
        # the detail indexes are stable.
        order = (UNCLE, personal.norm(EVM_BUYER), CALID, OTHER)
        for i, addr in enumerate(order):
            personal._db[personal.key(scope, user)][addr]["added"] = \
                int(time.time()) - 3600 * (len(order) - i)
        yield scope, user
    finally:
        personal.FILE, personal._db = saved


def _track_vocab() -> dict:
    """The vocabulary every production `tracking_panel` call passes: the
    same function, not a copy of it."""
    import commands
    return commands._track_vocab()


#: `rate_holder`'s shape ({score, band, notes[{points, text}]}), with notes on
#: both sides, worded as rating.py words them.
WALLETCHECK_RATING = {
    "score": 61, "band": "mixed",
    "notes": [{"points": 7, "text": "wallet is over six months old"},
              {"points": 8, "text": "holds 7 priced positions"},
              {"points": 6, "text": "41% win rate across 22 tokens"},
              {"points": -10, "text": "half its positions went below −50%"}]}


def _bulk(final: bool):
    """A bulk scan's ONE status card (owner, 2026-10-17), mid-batch or done."""
    from audit import render
    toks = [{"chain": "solana", "token": HIGGS, "symbol": "HIGGS", "state": "DONE",
             "notable": 7, "mode": "both"},
            {"chain": "base", "token": PEPE, "symbol": "PEPE",
             "state": "DONE" if final else "RUNNING", "notable": 3 if final else None,
             "mode": "both"},
            {"chain": "solana", "token": "So1" + "q" * 41, "symbol": None,
             "state": "FAILED" if final else "QUEUED", "notable": None, "mode": "both"}]
    rep = {"state": "completed" if final else "running", "total": 3,
           "processed": 3 if final else 1, "skipped": 1, "failed": 1 if final else 0,
           "holders": 10 if final else 7, "traders": 24 if final else 11,
           "walks_pending": 0 if final else 1, "candidates": 2, "mode": "both",
           "mode_words": "Holders + Top Traders",
           "current": None if final else {"symbol": "PEPE"}, "tokens": toks,
           "tokens_more": 0}
    return render.bulk_scan_card(rep, dashboard="https://example.test/admin/discovery"), None


def _bulk_hit() -> tuple[str, None]:
    """A bulk-scanned token Good and tracked wallets hold (owner,
    2026-10-25: the instant ping), in the payload `bulk_alpha_hit` returns:
    four Good (one shown by address, one past the cap) and one tracked."""
    from audit import render
    hit = {"batch_id": 12, "chain": "solana", "token": HIGGS, "symbol": "HIGGS",
           "good": [{"wallet": UNCLE, "name": "Uncle", "label": "CONSISTENT"},
                    {"wallet": "Gd2" + "g" * 41, "name": None, "label": "PROVEN"},
                    {"wallet": "Gd3" + "h" * 41, "name": "Sniper K", "label": "CONSISTENT"},
                    {"wallet": "Gd4" + "k" * 41, "name": "Early Bird", "label": "PROVEN"}],
           "tracked": [{"wallet": UNCLE, "name": "Uncle"}], "chat_id": None}
    return render.bulk_alpha_ping(hit), None


def _c(name, build, renderer, kind, *, group="5D Commands", traits=(),
       wallet=None, mint=None, note="") -> Fixture:
    return _f(name, build, budget="panel", kind=kind, traits=set(traits),
              wallet=wallet, mint=mint, group=group, renderer=renderer,
              note=note)


TOKEN = ("token",)
ONE_WALLET = ("single_wallet",)

COMMAND_FIXTURES: list[Fixture] = [
    _c("/price", lambda: _panel("price"), "render.price_card", "price",
       traits=TOKEN, mint=HIGGS),
    _c("/price · every field, links, holders and contract",
       lambda: _command("price_full"), "render.price_card", "price",
       traits=TOKEN, mint=HIGGS),
    _c("/price · nothing found", lambda: _command("price_missing"),
       "render.price_card", "error", traits=TOKEN, mint=HIGGS),
    _c("/holders", lambda: _panel("holders"), "render.holder_card",
       "holders", traits=TOKEN, mint=HIGGS),
    _c("/holders · a window it cannot answer yet",
       lambda: _command("holders_unanswered"), "render.holder_card",
       "holders", traits=TOKEN, mint=HIGGS),
    _c("/holders · first ask, no earlier record",
       lambda: _command("holders_first_ask"), "render.holder_card",
       "holders", traits=TOKEN, mint=HIGGS),
    _c("/scan summary", lambda: _panel("scan"), "render.summary", "scan",
       traits=TOKEN, mint=HIGGS),
    _c("/scan · Base ERC-20, checks not run, since your last scan",
       lambda: _command("scan_evm_diff"), "render.summary", "scan",
       traits=TOKEN, mint=PEPE),
    _c("/scan · first scan here, live mint, flagged holders",
       lambda: _command("scan_first"), "render.summary", "scan",
       traits=TOKEN, mint=HIGGS),
    _c("/scan · verified cap over $50M: its top 100 traders",
       lambda: _command("scan_large_cap"), "render.summary", "scan",
       traits=TOKEN, mint=HIGGS),
    _c("/scan · the recent walk read part of the history (Cali)",
       lambda: _command("scan_recent_partial"), "render.summary", "scan",
       traits=TOKEN, mint=HIGGS),
    _c("bundle-like group (deep dive)", lambda: _command("bundle"),
       "render.coordination_card", "bundle", traits=TOKEN, mint=HIGGS),
    _c("funding cluster (deep dive)", lambda: _command("cluster"),
       "render.coordination_card", "bundle", traits=TOKEN, mint=HIGGS),
    _c("scan deep dive (one holder)", lambda: _panel("deep_dive"),
       "render.wallet", "wallet", traits=ONE_WALLET, wallet=BUYER),
    _c("scan deep dive · named, airdropped, scam flag",
       lambda: _command("deep_dive_named"), "render.wallet", "wallet",
       traits=ONE_WALLET, wallet=UNCLE),
    _c("/walletcheck overview", lambda: _panel("walletcheck"),
       "render.wallet_check", "wallet", traits=ONE_WALLET, wallet=UNCLE),
    _c("/walletcheck overview · dormant whale category",
       lambda: _command("walletcheck_category"), "render.wallet_check",
       "wallet", traits=ONE_WALLET, wallet=BUYER),
    _c("/walletcheck score", lambda: _panel("walletcheck:v"),
       "render.wallet_check", "wallet", traits=ONE_WALLET, wallet=UNCLE),
    _c("/walletcheck record", lambda: _panel("walletcheck:r"),
       "render.wallet_check", "wallet", traits=ONE_WALLET, wallet=UNCLE),
    _c("/walletcheck performance", lambda: _panel("walletcheck:p"),
       "render.wallet_check", "wallet", traits=ONE_WALLET, wallet=UNCLE),
    _c("/walletcheck performance · recent trades not read",
       lambda: _panel("walletcheck:p_unread"), "render.wallet_check",
       "wallet", traits=ONE_WALLET, wallet=UNCLE),
    # No ONE_WALLET trait: the S5 link check resolves a chain only through
    # a mint, and this card has none -- its WHO link is basescan's.
    _c("/walletcheck record · Base, built from the chain",
       lambda: _panel("walletcheck_evm_record"), "render.wallet_check",
       "wallet"),
    _c("bulk scan · queued, scanning 2 of 3", lambda: _bulk(False),
       "render.bulk_scan_card", "scan"),
    _c("bulk scan · complete", lambda: _bulk(True), "render.bulk_scan_card",
       "scan"),
    _c("bulk scan · a token Good and tracked wallets hold", _bulk_hit,
       "render.bulk_alpha_ping", "scan", traits=TOKEN, mint=HIGGS),
    _c("dormant picker", lambda: _panel("dormant_picker"),
       "render.dormant_picker", "dormant"),
    _c("dormant buyers", lambda: _panel("dormant"), "render.dormant_card",
       "dormant", traits=TOKEN, mint=HIGGS),
    _c("dormant buyers · none yet", lambda: _command("dormant_empty"),
       "render.dormant_card", "dormant", traits=TOKEN, mint=HIGGS),
    _c("dormant buyers · Base, sleep length still being read",
       lambda: _command("dormant_evm_blank"), "render.dormant_card",
       "dormant", traits=TOKEN, mint=PEPE),
    _c("watch offer", lambda: _panel("watch_offer"), "render.watch_offer",
       "watching", group="5E Commands", traits=TOKEN, mint=HIGGS),
    _c("watch · how long? (custom)", lambda: _command("watch_ask_custom"),
       "render.watch_ask_custom", "watching", group="5E Commands"),
    _c("watch started", lambda: _panel("watch_started"),
       "render.watch_started", "watching", group="5E Commands",
       traits=TOKEN, mint=HIGGS),
    _c("watch started · BNB, nothing sweeps it",
       lambda: _command("watch_started_bnb"), "render.watch_started",
       "watching", group="5E Commands", traits=TOKEN, mint="0x" + "b" * 40),
    _c("already watching", lambda: _panel("watch_already"),
       "render.watch_already", "watching", group="5E Commands",
       traits=TOKEN, mint=HIGGS),
    _c("/watchlist", lambda: _panel("watchlist"), "render.watch_list",
       "watching"),
    _c("/watchlist · tracking expiring, engine watches",
       lambda: _command("watchlist_engine"), "render.watch_list", "watching"),
    _c("/watchlist · empty here, the engine watching",
       lambda: _command("watchlist_empty"), "render.watch_list", "watching"),
    _c("token tracking panel", lambda: _panel("tracking_panel"),
       "render.tracking_panel", "settings", traits=TOKEN, mint=HIGGS),
    _c("token tracking panel · paused", lambda: _command("tracking_off"),
       "render.tracking_panel", "settings", traits=TOKEN, mint=HIGGS),
    _c("token tracking panel · five events, market paced",
       lambda: _command("tracking_many"), "render.tracking_panel", "settings",
       traits=TOKEN, mint=HIGGS),
    _c("/settings", lambda: _command("settings"), "commands._settings_card",
       "settings"),
    _c("/settings advanced", lambda: _command("settings_advanced"),
       "commands._settings_card", "settings"),
]
ALERT_FIXTURES += COMMAND_FIXTURES


GALLERY: list[Fixture] = ALERT_FIXTURES + PENDING
