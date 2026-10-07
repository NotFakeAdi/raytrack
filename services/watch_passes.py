"""Periodic checks over the WATCHED tokens. Reads only; no provider call.

These two passes lived in `services/radar.py` for three releases, and only
because that is where they happened to be written. Neither has ever read a
radar candidate: both walk `token_watches` -- the wallet-first watchlist,
which is the product -- and both alert through
`services/wallet_alpha_alerts.py`. When the radar was retired they moved
here intact rather than going with it.

WHY THEY ARE IN ONE MODULE. They are the same shape: take the open watches,
ask one indexed question per token about rows the bot already wrote, and
hand anything worth saying to the alert layer. Neither spends a provider
call, which is the only reason either can run on a clock rather than on
request.

A DETECTOR NOTHING CALLS IS THE FAILURE THIS REPO KEEPS HAVING. `usage.prune`
existed, was tested and was never called; the alert pipeline dispatched and
never delivered. So each detector ships with the pass that runs it, and the
pass is wired into the clock that already turns (`app.py`'s alpha worker).
"""
from __future__ import annotations

from data import engine, universe as U
from data.repo import _now

#: How many readings back the volume check looks, per token.
#:
#: Twelve: `volume_regime` needs four and compares the newest three
#: against the rest, so twelve gives a baseline of nine -- enough that one
#: unusual hour cannot move it much, and small enough that a token's
#: volume from last week is not being called its normal.
VOLUME_HISTORY = 12

#: Tokens examined per pass. A ceiling, not a target: this is one indexed
#: read per token and the pass already has work to do.
VOLUME_PER_PASS = 40

#: How far back a coordination check looks, per watched token.
#:
#: Six hours: a group that bought together this morning is still the
#: thing worth saying, and a window much wider starts finding "groups"
#: that are just a busy day.
COORD_LOOKBACK = 6 * 3600

#: Watched tokens examined per pass. One indexed read each.
COORD_PER_PASS = 40


async def coordination_pass(limit: int = COORD_PER_PASS) -> dict:
    """§16C. Wallets that bought a watched token together.

    THE DETECTION EXISTED AND COULD ONLY BE REACHED ONE WAY.
    `audit/coordination.py` finds exactly this and reads scan HOLDERS,
    so it runs only inside a `/scan` somebody asked for -- a watched
    token was never examined for it unless a person typed the contract
    in. `intel/coordination_live` answers the same question from
    `trades`, which the webhook already writes, so this costs one
    indexed read per watched token and no provider call.

    Weaker evidence, and it says so: tracked wallets only, bucketed by
    timestamp rather than slot. The verdict carries that basis rather
    than letting a card imply the stronger reading.
    """
    out = {"looked": 0, "groups": 0, "sent": 0}
    try:
        from intel import coordination_live as CO
        from services import wallet_alpha_alerts as A
        from audit.known_services import is_service as _svc
    except Exception as e:                                   # noqa: BLE001
        print("[watch] coordination unavailable", type(e).__name__, str(e)[:90])
        return out
    since = int(_now()) - COORD_LOOKBACK
    for w in (U.watches(status="open", limit=int(limit)) or []):
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        trades = engine.query(
            "SELECT wallet, ts, usd FROM trades "
            "WHERE chain=? AND token=? AND side='buy' AND ts >= ? "
            "ORDER BY ts", (chain, token, since)) or []
        if len(trades) < CO.MIN_GROUP:
            continue
        # Who funded each of them, in ONE read rather than one per
        # wallet -- the N+1 this file keeps being warned about.
        wallets = sorted({r["wallet"] for r in trades})
        funders = {}
        if wallets:
            marks = ",".join("?" for _ in wallets)
            for f in engine.query(
                    f"SELECT dst, src FROM funding_edges "
                    f"WHERE chain=? AND dst IN ({marks}) "
                    f"AND is_exchange=0", (chain, *wallets)) or []:
                funders.setdefault(f["dst"], f["src"])
        found = CO.groups(trades, funders=funders,
                          is_service=lambda a: _svc(chain, a))
        if not found:
            continue
        out["groups"] += len(found)
        try:
            got = await A.coordinated_buy(w, found[0])
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[watch] coordination alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out


async def volume_pass(limit: int = VOLUME_PER_PASS) -> dict:
    """§16E. Check watched tokens for volume that is genuinely holding.

    Reads only. `token_performance_snapshots` is written by the pricing
    passes this bot already runs, so the whole check costs one indexed
    query per watched token and no provider call at all.
    """
    out = {"looked": 0, "surging": 0, "sent": 0, "unknown": 0}
    try:
        from intel import volume_regime as VR
        from services import wallet_alpha_alerts as A
    except Exception as e:                                   # noqa: BLE001
        print("[watch] volume pass unavailable", type(e).__name__, str(e)[:90])
        return out
    # "open", not a single status: `_watch_filter` expands it to
    # `OPEN_WATCH_STATES`, so this follows whatever the store currently
    # calls a live watch instead of pinning one spelling here. Naming
    # DISCOVERED or WATCHING would quietly skip the other.
    rows = U.watches(status="open", limit=int(limit))
    for w in (rows or [])[:int(limit)]:
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        hist = engine.query(
            "SELECT volume24h, ts FROM token_performance_snapshots "
            "WHERE chain=? AND token=? AND volume24h IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?",
            (chain, token, VOLUME_HISTORY)) or []
        # OLDEST FIRST, because `assess` compares the END of the list
        # against the start and a reversed series would read a collapse
        # as a surge. The query is newest-first because that is what the
        # index serves.
        verdict = VR.assess(list(reversed(hist)))
        if verdict.get("state") == VR.UNKNOWN:
            out["unknown"] += 1
            continue
        if verdict.get("state") != VR.SURGING:
            continue
        out["surging"] += 1
        try:
            got = await A.volume_surge(w, verdict)
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[watch] volume alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out
