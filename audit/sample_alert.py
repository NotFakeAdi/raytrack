"""The /testalert SAMPLE: one watch alert, in the shape a real one has.

The preview the owner judges card quality from. It was a hand-written dict
in commands.py with keys no judge returns and without keys every judge
returns: label "dormant_41d" (the judge's are dormant_7d / dormant_10d, so
the WHO line lost "dormant" and read "Whale"), a reason worded "holds $612K
across 23 tokens" (the judge writes "wallet holds $…", which the why line
drops -- so the sample's why line restated its own Worth row), and no
token, quantity, history, intel or dashboard link. Sparser than production
in some places, wrong in others.

One builder now, in `watch.judge`'s key set plus what `app._watch_card`
adds (`mcapAtWatch`, `intel`, `dashboardUrl`), read by the command AND the
card gallery (`tools/card_fixtures`), so the preview and the gallery cannot
drift apart. Pure: no network, no store, no config -- the caller hands in
the dashboard URL (`render.dashboard_wallet_url(config.PUBLIC_URL, …)`).
Every reason is in the judge's own words (`watch.judge`).
"""
from __future__ import annotations

import time

MINT = "So11111111111111111111111111111111111111112"
OWNER = "7Ljp3RtYxnsBvS1xk9Yk7mqQPsK4jWPKk2w8rLqM9vTd"
SIG = "0" * 64
GAP_SEC = 41 * 86400
WOKE_SEC = 4 * 60
WORTH_USD = 612_000.0


def watch_alert_hit(dashboard_url: str | None = None,
                    now: int | None = None) -> dict:
    """A dormant whale's first buy, as `watch.judge` returns it and
    `app._watch_card` completes it. `now` pins the clock for a test."""
    now = int(now or time.time())
    last = time.gmtime(now - GAP_SEC)
    return {
        "kind": "major", "chain": "solana", "heldBefore": None,
        "priorTxs": 0,
        # An ordinary buy: the tokens are the buyer's own (no "Sent to").
        "recipient": None, "recipientPriorTxs": None,
        "labels": ["dormant_10d", "whale"],
        "reasons": [
            "silent for 41 days before this — last active "
            + time.strftime("%b %d %Y, %H:%M UTC", last),
            "woke up 4 minutes before the buy and moved straight into it",
            f"wallet holds ${round(WORTH_USD):,} across everything"],
        "buyUsd": 18_400.0, "qty": 96_300_000.0, "mcap": 2_340_000.0,
        "token": {"mcap": 2_340_000.0, "price": 0.0000234,
                  "liquidity": 186_000.0, "volume24h": 1_240_000.0,
                  "change24h": 38.0, "pairCreatedAt": None},
        "position": None,
        # No index row was rejected for this reading (watch._market_reading).
        "marketMisread": None,
        "mcapAtWatch": 1_980_000.0, "gmgn": None,
        "owner": OWNER,
        "usdKnown": True, "usdTotal": WORTH_USD, "stableUsd": 0.0,
        "positionCount": 23,
        "positions": [], "solOnlyUsd": None, "priceError": None,
        "firstTxTs": now - 700 * 86400, "lastTxTs": now,
        "dormantGapSec": GAP_SEC, "wokeSec": WOKE_SEC,
        "txCount": 412, "txCountExact": False,
        "recentTs": [now - WOKE_SEC] + [now - GAP_SEC - i * 2 * 86400
                                        for i in range(31)],
        "historyUnknown": False, "gmgnError": None,
        "symbol": "SAMPLE", "mint": MINT, "sig": SIG, "ts": now,
        # What `ai.enrich.for_alert` adds that a card reads: the dormancy
        # check against the wallet's own rhythm (`intel.dormancy.assess`).
        # No stored verdict: nobody assessed a sample wallet, so it earns no
        # good word and no Record row, exactly as an unassessed real one --
        # the read ANSWERED (`verdict_read`), it found no row.
        #
        # An $18.4k dormant buy is a FULL card (owner, 2026-10-21), so it
        # also carries what `ai.enrich.for_big_buy` reads and builds: no
        # earlier alert, wake-up or early win on record (`repo.wallet_past`)
        # and the potential verdict `big_payload` makes of that -- pinned
        # equal to it by test_owner_watch_cards_grow_with_the_buy_size.
        #
        # The dormancy is what `ai.enrich.dormancy_of` makes of this very
        # `recentTs` (audit/ may not import intel/, so it is written out;
        # test_owner_the_activity_gap_is_never_the_silence_it_follows holds
        # the two equal). `prior_max_gap_sec` is the longest gap BEFORE the
        # 41d one -- 2d, never the 41d silence itself (the review).
        "intel": {"dormancy": {
            "classification": "dormant", "confidence": 98.0,
            "verdict": "verified", "gap_sec": GAP_SEC,
            "stats": {"median_gap_sec": 2 * 86400, "episodes": 32},
            "prior_max_gap_sec": 2 * 86400,
            "headline": "😴 DORMANT"},
            "verdict_read": True,
            "past": {"events": 0, "measured": 0, "hit_2x": 0,
                     "best_pct": None, "wakeups": 0, "last_wakeup_at": None,
                     "early_winners": 0},
            "potential": {"word": "Too early to judge",
                          "reason": "not assessed yet"}},
        "dashboardUrl": dashboard_url,
    }
