"""What the WALLET did after the alert, and whether it is worth saying.

`performance.py` measures the market: the token is +84%. This measures the
buyer: the wallet sold 72% of its position while the token was +84%. Those are
different facts and the second one is the reason anybody opened the alert.

Three rules.

**Only meaningful changes are sent.** A follow-up that fires six times per
alert to say "still holding, token +3%" is a notification people mute, and a
muted channel loses the follow-ups that mattered. `significant()` decides, and
the checkpoint is always RECORDED even when it is not sent -- the history is
complete, the notifications are not.

**An unobserved change is `unknown`, never `holding`.** On EVM the sweep
watches buys across watched pools; a sell that never crossed one is invisible
here. Reporting that as "still holding" would be the card claiming it watched
something it did not. `basis` says what the reading was built from.

**Nothing here reads a chain.** Every figure comes from rows the bot already
wrote -- trades from the watch path, positions derived from them, the market
reading `performance.py` already took. A follow-up engine that fetched would
multiply the bot's API cost by six per alert, and CLAUDE.md already records
what `token_entry` costs on a large token.
"""
from __future__ import annotations

import time

from . import engine, repo
from .repo import safe

# The checkpoints, matching repo.HORIZONS so a follow-up and a performance
# reading for the same alert describe the same moment.
HORIZONS = repo.HORIZONS

# What is worth interrupting somebody for.
#
# A position that drifted 8% because the price moved is not the wallet doing
# anything. These are about the WALLET's own actions -- money it added, money
# it took out -- plus the two states that are events in themselves.
SIGNIFICANT = {
    "added_usd": 50.0,        # bought more, in dollars
    "sold_pct": 20.0,         # sold this share of what it held
    "position_pct": 40.0,     # position moved this far by the wallet's action
}


def _now() -> int:
    return int(time.time())


@safe(None)
def observe(alert_id: int, horizon: str) -> dict | None:
    """Compare the wallet's state now against the alert-time snapshot.

    Returns the checkpoint, or None when there is nothing to compare -- an
    alert with no wallet, or no stored entry, has no behaviour to report and
    must not produce a card saying it held.
    """
    a = engine.one(
        "SELECT id, chain, token, symbol, triggered_at, trigger_price, "
        "trigger_mcap, chat_id FROM alerts WHERE id=?", (alert_id,))
    if not a:
        return None
    w = engine.one(
        "SELECT wallet, buy_usd FROM alert_wallets WHERE alert_id=? LIMIT 1",
        (alert_id,))
    if not w or not w.get("wallet"):
        return None

    chain, token, wallet = a["chain"], a["token"], w["wallet"]
    since = int(a["triggered_at"] or 0)

    # Everything this wallet did with this token AFTER the alert. Trades are
    # what the bot recorded; nothing is fetched.
    rows = engine.query(
        "SELECT side, qty, usd, ts, observed_ts FROM trades WHERE chain=? "
        "AND wallet=? AND token=? AND ts>? ORDER BY ts",
        (chain, wallet, token, since))
    buys = [r for r in rows if r["side"] == "buy"]
    sells = [r for r in rows if r["side"] == "sell"]
    added = sum(float(r["usd"] or 0) for r in buys) or None
    sold = sum(float(r["usd"] or 0) for r in sells) or None
    # A buy nobody priced adds nothing to `added`, which makes it a FLOOR:
    # "ADDED $5.0k · Buys 3" over two priced buys and an unpriced one read
    # as the whole of three ($Dacity, 2026-10-21). Counted, so the card can
    # say "at least". A stored 0 is the same unknown (no writer prices a
    # buy at nothing on purpose).
    unpriced_buys = sum(1 for r in buys if not r["usd"])

    # What the room has ALREADY been told, so a checkpoint is sent for news
    # and never re-counts it ($Dacity: "ADDED $12.5k" then "ADDED $10.0k"
    # for one wallet). Two ways a buy was told: a later card about this
    # wallet on this token reached this room (every top-up is its own card,
    # and its own follow-ups take the story on from there), or an earlier
    # checkpoint of THIS alert was sent and the buy was stored before it.
    told = _told(alert_id, a, wallet)
    new_buys = ([] if told["newer_card"] else
                [r for r in buys if told["sent_at"] is None
                 or int(r.get("observed_ts") or 0) > told["sent_at"]])
    added_new = sum(float(r["usd"] or 0) for r in new_buys) or None

    # How much it held going in, so a share can be a share. Read before the
    # arithmetic that uses it -- @safe would have swallowed the NameError and
    # returned None, which looks exactly like "no follow-up to report".
    entry_qty = engine.scalar(
        "SELECT qty AS q FROM trades WHERE chain=? AND wallet=? AND token=? "
        "AND side='buy' AND ts<=? ORDER BY ts DESC LIMIT 1",
        (chain, wallet, token, since + 5))

    # The SHARE sold is a quantity question, not a dollar one.
    #
    # Dividing sale proceeds by what the wallet put in gave "sold 240% of what
    # it put in" for a wallet that sold most of a position after the token
    # tripled -- which reads as selling more than it held. That figure is a
    # return, not a share. Tokens out over tokens in is the share, and it is
    # left None when either side is unpriced rather than being approximated
    # from dollars.
    qty_in = sum(float(r["qty"] or 0) for r in buys)
    qty_out = sum(float(r["qty"] or 0) for r in sells)
    held_before = float(entry_qty or 0) + qty_in
    sold_share = (100.0 * qty_out / held_before) if (qty_out and held_before) else None

    pos = engine.one(
        "SELECT qty, cost_usd, realised_usd, buys, sells, closed_ts FROM "
        "positions WHERE chain=? AND wallet=? AND token=?",
        (chain, wallet, token))

    entry = w.get("buy_usd")
    state, basis = _classify(pos, buys, sells, chain)
    market_pct = _market_move(alert_id, horizon)

    detail = {
        "symbol": a.get("symbol"),
        "buys_since": len(buys),
        "sells_since": len(sells),
        # How many of `buys_since` nobody priced: `added_usd` is then a
        # floor, and the card says "at least".
        "unpriced_buys": unpriced_buys,
        # The buys this checkpoint may send as news (see `_told`).
        "new_buys": len(new_buys),
        "newer_card": told["newer_card"],
        "closed": bool(pos and pos.get("closed_ts")),
        "realised_usd": (pos or {}).get("realised_usd"),
        # A share of the position, by quantity. None when either side was
        # unpriced or unsized -- never estimated from dollars.
        "sold_share_pct": round(sold_share, 1) if sold_share is not None else None,
    }
    # Judged on the buys the room has NOT been told; `added_usd` stays the
    # whole since the alert -- what the card prints beside "since the
    # alert", and what the stored trades add up to.
    sig = significant(state, added_new, sold, entry, sold_share)

    engine.execute(
        "INSERT INTO alert_followups(alert_id,horizon,chain,token,wallet,"
        "observed_at,state,basis,buys_since,sells_since,added_usd,sold_usd,"
        "position_usd,position_qty,entry_usd,market_pct,significant,notified,"
        "detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?) "
        "ON CONFLICT (chain,alert_id,horizon) DO NOTHING",
        (alert_id, horizon, chain, token, wallet, _now(), state, basis,
         len(buys), len(sells), added, sold,
         (pos or {}).get("cost_usd"), (pos or {}).get("qty"), entry,
         market_pct, 1 if sig else 0, engine.encode(detail)), write=True)

    return {"alert_id": alert_id, "horizon": horizon, "chain": chain,
            "token": token, "wallet": wallet, "symbol": a.get("symbol"),
            "state": state, "basis": basis, "added_usd": added,
            "sold_usd": sold, "entry_usd": entry, "market_pct": market_pct,
            "significant": sig, **detail}


def _told(alert_id: int, a: dict, wallet: str) -> dict:
    """What this alert's room was already told about the wallet's buys.

    `sent_at`: when the latest checkpoint of THIS alert that was SENT was
    observed -- a buy stored before it (`trades.observed_ts`) was counted
    in that message. A 24h checkpoint re-sent the 1h one's "ADDED" for the
    same buys, as if the wallet had bought again.

    `newer_card`: a later alert about the same wallet on the same token
    went to the same room. Every top-up the watch sees is a card of its
    own ("ADD $5.0k"), and that card and its own follow-ups carry the
    wallet's buys from there; this alert's follow-up counting them too is
    the same buys told twice -- the $Dacity thread's "ADDED $12.5k" under
    the first buy and "ADDED $10.0k" under the top-up.

    Two indexed reads (the follow-up key; `ix_alerts_token`), in the
    follow-up sweep -- never the webhook path. A read that fails is
    "nothing told": the checkpoint is judged as before, never dropped."""
    out = {"sent_at": None, "newer_card": False}
    try:
        sent = engine.scalar(
            "SELECT MAX(observed_at) AS t FROM alert_followups WHERE chain=? "
            "AND alert_id=? AND notified=1", (a["chain"], alert_id))
        out["sent_at"] = int(sent) if sent is not None else None
        if a.get("chat_id") is not None:
            out["newer_card"] = engine.scalar(
                "SELECT 1 AS x FROM alerts a2 JOIN alert_wallets w2 "
                "ON w2.alert_id=a2.id AND w2.chain=a2.chain "
                "WHERE a2.chain=? AND a2.token=? AND a2.triggered_at>=? "
                "AND a2.id>? AND a2.chat_id=? AND w2.wallet=? LIMIT 1",
                (a["chain"], a["token"], int(a["triggered_at"] or 0),
                 alert_id, a["chat_id"], wallet)) is not None
    except Exception as e:                                   # noqa: BLE001
        print("[followup.told]", type(e).__name__, str(e)[:90])
    return out


def _classify(pos, buys, sells, chain: str) -> tuple[str, str]:
    """What the wallet did, and what that reading is built from.

    'unknown' is returned rather than 'holding' whenever the absence of a sell
    is not evidence that none happened. On Solana the watch path reads the
    token account's own history; on EVM the sweep sees buys crossing watched
    pools and nothing else, so silence there means silence, not holding.
    """
    observed = "trades recorded by the watcher"
    if sells:
        qty = (pos or {}).get("qty")
        if pos and (pos.get("closed_ts") or (qty is not None and qty <= 0)):
            return "exited", observed
        return "reduced", observed
    if buys:
        return "added", observed
    if chain == "solana":
        # The Solana path reads the token account's history, so no recorded
        # sell is real evidence of no sell.
        return "holding", observed
    # EVM: no news is not good news.
    return "unknown", ("no further trades crossed a watched pool — on this "
                       "chain that is not evidence the wallet still holds")


def significant(state: str, added, sold, entry, share=None) -> bool:
    """Is this worth a message, or only worth a row?"""
    if state == "exited":
        return True
    if added and added >= SIGNIFICANT["added_usd"]:
        return True
    if share is not None and share >= SIGNIFICANT["sold_pct"]:
        return True
    if sold and not entry:
        return True                 # a sale we cannot size is still a sale
    return False


def _market_move(alert_id: int, horizon: str) -> float | None:
    """The measured market move at this horizon, or None. Never 0 for absent."""
    row = engine.one(
        "SELECT pct_change, status FROM alert_performance WHERE alert_id=? "
        "AND horizon=?", (alert_id, horizon))
    if not row or row.get("status") != "ok":
        return None
    return row.get("pct_change")


@safe([])
def due(limit: int = 10) -> list[dict]:
    """Checkpoints worth sending, to rooms that ASKED to be sent them.

    The join against `tracking` is the change that makes the bot quiet by
    default, and it is a join rather than a check in the worker on purpose.
    Two things call this -- the worker and the tests -- and a filter the caller
    has to remember is a filter that is missing from one of them within a
    month. Here it is not expressible to send an unsubscribed follow-up.

    Observation is untouched: every checkpoint is still RECORDED by `observe`,
    so the history stays complete and the dashboard timeline still shows what
    happened. Only the interruption needs asking for.

    An alert whose room has no active subscription for that token yields
    nothing, which is the whole of SS5.
    """
    return engine.query(
        "SELECT f.*, a.chat_id, a.message_id, a.symbol, a.alert_type, "
        "a.trigger_mcap AS trigger_mcap, aw.worth_usd AS worth_usd, "
        "i.signal_score FROM alert_followups f "
        "JOIN alerts a ON a.id=f.alert_id "
        # The buyer's worth AT the alert, exact only (record.py stores NULL
        # for a floor): a follow-up calling it "Whale" must show the money.
        "LEFT JOIN alert_wallets aw ON aw.alert_id=f.alert_id "
        "  AND aw.chain=f.chain AND aw.wallet=f.wallet "
        "JOIN tracking t ON t.chat_id=a.chat_id AND t.chain=f.chain "
        "  AND t.token=f.token AND t.status='active' AND t.expires_at>? "
        "LEFT JOIN alert_intel i ON i.alert_id=f.alert_id AND i.chain=f.chain "
        "WHERE f.significant=1 AND f.notified=0 AND a.chat_id IS NOT NULL "
        "ORDER BY f.observed_at LIMIT ?", (_now(), limit))


@safe()
def mark_sent(alert_id: int, horizon: str, chain: str) -> None:
    engine.execute(
        "UPDATE alert_followups SET notified=1 WHERE alert_id=? AND horizon=? "
        "AND chain=?", (alert_id, horizon, chain), write=True)


@safe([])
def timeline(alert_id: int) -> list[dict]:
    """Every checkpoint for one alert, for the dashboard and the outcome card."""
    rows = engine.query(
        "SELECT horizon, observed_at, state, basis, buys_since, sells_since, "
        "added_usd, sold_usd, position_usd, entry_usd, market_pct, "
        "significant, notified, detail FROM alert_followups WHERE alert_id=? "
        "ORDER BY observed_at", (alert_id,))
    for r in rows:
        r["detail"] = engine.decode(r.get("detail"))
    return rows


@safe({"observed": 0})
def sweep(limit: int = 20) -> dict:
    """Take every checkpoint whose horizon has come due.

    Driven off `alert_performance`, which already knows when each horizon falls
    due and is already measured by the same worker -- so a follow-up and its
    market reading describe the same moment rather than drifting apart.
    """
    rows = engine.query(
        "SELECT p.alert_id, p.horizon FROM alert_performance p "
        "LEFT JOIN alert_followups f ON f.alert_id=p.alert_id "
        "  AND f.horizon=p.horizon "
        "WHERE p.measured_at IS NOT NULL AND f.alert_id IS NULL "
        "ORDER BY p.due_ts LIMIT ?", (limit,))
    n = 0
    for r in rows:
        if observe(r["alert_id"], r["horizon"]):
            n += 1
    return {"observed": n, "due": len(rows)}


@safe(None)
def outcome(alert_id: int) -> dict | None:
    """The whole story of one alert: what the market did AND what the wallet did.

    §23 keeps the two apart. A call that went +200% while the buyer sold at
    +12% is not a good call for the person who followed it, and one number
    cannot say that.
    """
    perf = engine.query(
        "SELECT horizon, pct_change, status, measured_at FROM "
        "alert_performance WHERE alert_id=? ORDER BY due_ts", (alert_id,))
    a = engine.one("SELECT peak_roi_pct, max_drawdown_pct FROM alerts "
                   "WHERE id=?", (alert_id,))
    steps = timeline(alert_id)
    last = steps[-1] if steps else None
    return {
        "market": {
            # Only the measured ones. An unread horizon stays absent rather
            # than becoming a flat reading.
            "by_horizon": {p["horizon"]: (p["pct_change"]
                                          if p["status"] == "ok" else None)
                           for p in perf},
            "peak_sampled_roi": (a or {}).get("peak_roi_pct"),
            "max_drawdown": (a or {}).get("max_drawdown_pct"),
            # Counted, not asserted. This read "the six sampled horizons" as a
            # literal, and the passive schedule is two now -- a sentence that
            # names a sample size it no longer has is exactly the kind of claim
            # the data does not support. It says how many were actually
            # measured for THIS alert, which is also right when a horizon was
            # unreadable or when tracking bought extra ones.
            "samples": sum(1 for p in perf if p["status"] == "ok"),
            "basis": (f"extremes of the "
                      f"{sum(1 for p in perf if p['status'] == 'ok')} measured "
                      f"horizons, not a continuous high"),
        },
        "wallet": {
            "final_state": (last or {}).get("state"),
            "basis": (last or {}).get("basis"),
            "added_usd": (last or {}).get("added_usd"),
            "sold_usd": (last or {}).get("sold_usd"),
            "realised_usd": ((last or {}).get("detail") or {}).get("realised_usd"),
            "checkpoints": len(steps),
        },
        "timeline": steps,
    }
