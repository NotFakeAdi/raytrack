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
        "trigger_mcap, chat_id, watch_event_id, payload FROM alerts "
        "WHERE id=?", (alert_id,))
    if not a:
        return None
    own = engine.decode(a.get("payload"))
    own = own if isinstance(own, dict) else {}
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
        "SELECT tx_hash, side, qty, usd, ts, observed_ts FROM trades "
        "WHERE chain=? AND wallet=? AND token=? AND ts>? ORDER BY ts",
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
    # for one wallet): the buys an earlier checkpoint of THIS alert counted,
    # and the buys a LATER card in this room told -- its own swaps, and
    # everything after it, which its own follow-ups tell. Every other buy
    # since the alert is this alert's news, however it reached `trades`
    # (the backfill, a pool nobody watches, a clip under the top-up floor).
    told = _told(alert_id, a, wallet)
    why = {id(r): _was_told(r, told, chain) for r in buys}
    new_buys = [r for r in buys if why[id(r)] is None]
    added_new = sum(float(r["usd"] or 0) for r in new_buys) or None

    # How much the alert's OWN buy got -- from the alert (`_entry_qty`),
    # never from the trades near its time.
    entry_qty = _entry_qty(a, own, chain, wallet, token)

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
    # Unknown is not zero: with the alert's own quantity unknown, or an add
    # since it unsized, what it held going in is unknown -- and so is any
    # share of it (a missing add read as 0 only inflates the share). So are
    # swaps a later top-up held and stored no row for (`uncounted`): their
    # tokens are in the bag and in no `qty_in`, and "SOLD 80%" over a bag
    # counted short is a share the data cannot support.
    held_before = (float(entry_qty) + qty_in
                   if entry_qty and all(r["qty"] for r in buys)
                   and not told["uncounted"] else None)
    raw_share = ((100.0 * qty_out / held_before)
                 if (qty_out and held_before) else None)
    # Over 100% is not a share of anything this alert measured: the wallet
    # sold tokens it held BEFORE the alert, or a buy of it is missing from
    # `trades`. The card says "share unknown", never "SOLD 168%"; the sale
    # still counts (it took out more than the alert's buy and every add).
    sold_share = (raw_share if raw_share is not None and raw_share <= 100.0
                  else None)

    # Read AFTER the trades above, so the bag is never older than the
    # window it is compared with.
    pos = _settled_position(chain, wallet, token)
    if pos is _BEHIND:
        return None

    entry = w.get("buy_usd")
    state, basis = _classify(pos, buys, sells, chain)
    market_pct = _market_move(alert_id, horizon)

    counted = [_h(chain, r["tx_hash"]) for r in buys if r.get("tx_hash")]
    stamps = [int(r["observed_ts"]) for r in buys
              if r.get("observed_ts") is not None]
    detail = {
        "symbol": a.get("symbol"),
        "buys_since": len(buys),
        "sells_since": len(sells),
        # How many of `buys_since` nobody priced: `added_usd` is then a
        # floor, and the card says "at least".
        "unpriced_buys": unpriced_buys,
        # Swaps a top-up card held in this period and stored no trade for
        # (`record._window_clips`): `added_usd` is a floor then too.
        "uncounted_buys": told["uncounted"],
        # The NEWS: buys the room was not already told (`_told`). What
        # `significant` judges, and the card's headline when the room
        # heard the rest ("ADDED $150 MORE").
        "new_buys": len(new_buys),
        "added_new_usd": added_new,
        "new_unpriced": sum(1 for r in new_buys if not r["usd"]),
        "told_later": sum(1 for v in why.values() if v == "later"),
        # What THIS checkpoint's message counted, so a later checkpoint of
        # this alert leaves exactly those out. Signatures, not a time: a
        # trade stored in the second between the read and this row's stamp
        # was never in the message. Past TOLD_KEPT, a time floor instead.
        "told_buys": counted if len(counted) <= TOLD_KEPT else None,
        "told_through": max(stamps) if stamps else None,
        "closed": bool(pos and pos.get("closed_ts")),
        "realised_usd": (pos or {}).get("realised_usd"),
        # A share of the position, by quantity. None when either side was
        # unpriced or unsized, or when it came out over 100% -- never
        # estimated from dollars.
        "sold_share_pct": round(sold_share, 1) if sold_share is not None else None,
    }
    # Judged on the buys the room has NOT been told; `added_usd` stays the
    # whole since the alert -- what the card prints beside "since the
    # alert", and what the stored trades add up to.
    # A sale whose share is UNKNOWN (the alert's own quantity unread, an add
    # unsized, swaps a top-up stored no row for) is judged a sale, as one
    # nobody could size already is (`significant`): unknown is not "under
    # 20%", and making the share honest must not make the sale silent.
    sig = (significant(state, added_new, sold, entry, raw_share)
           or (state == "reduced" and bool(sells) and raw_share is None))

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


#: `_settled_position`'s answer when a busy pair's row could not be brought
#: up to date: no checkpoint this pass.
_BEHIND = object()

_POSITION_SQL = (
    "SELECT qty, cost_usd, realised_usd, buys, sells, closed_ts, rebuild_due "
    "FROM positions WHERE chain=? AND wallet=? AND token=?")


def _settled_position(chain, wallet, token):
    """The stored position, rebuilt first when a busy pair's row is marked
    (`positions.rebuild_due`, `repo.LIVE_REBUILD_MAX_ROWS`).

    The review (2026-10-21): a marked row is the bag as of the worker's last
    rebuild, and this checkpoint is INSERT-ONCE -- a wallet that had fully
    exited since was recorded "reduced" with its old quantity and cost, and
    nothing ever corrected it (on main every leg rebuilt the row). This runs
    in the sweep's thread (`app._followup_sweep_due`, `offloop`), never on
    the event loop, so it may take `repo._due_lock` and rebuild the pair
    itself, paged, by the same arithmetic as the worker. The rebuild starts
    after the trades this checkpoint compares were read, so the bag it
    writes covers every one of them; a leg landing during it is after the
    checkpoint's moment either way. A rebuild that fails returns
    `_BEHIND` and NOTHING is recorded: the sweep's `f.alert_id IS NULL`
    takes the horizon again next pass, where a row written as unknown
    would have lost it for good."""
    pos = engine.one(_POSITION_SQL, (chain, wallet, token))
    if not pos or pos.get("rebuild_due") is None:
        return pos
    if not repo.rebuild_position(chain, wallet, token):
        return _BEHIND
    return engine.one(_POSITION_SQL, (chain, wallet, token)) or _BEHIND


# How many buy signatures one checkpoint keeps as "told" (`told_buys`); a
# wallet past it in one alert's period is a program, and a time floor
# (`told_through`) stands in for the list.
TOLD_KEPT = 500

# How many later alerts about the same wallet on the same token `_told`
# reads. Every top-up card is one; a program topping up all day is bounded.
LATER_MAX = 200


def _h(chain: str, tx_hash) -> str:
    """A signature as the store compares it: an EVM hash is hex, whatever
    case a writer used; a Solana signature is base58, which case decides."""
    s = str(tx_hash or "")
    return s if chain == "solana" else s.lower()


def _entry_qty(a: dict, own: dict, chain: str, wallet: str, token: str):
    """The alert's OWN buy's quantity, read from the alert itself.

    `buy_qty` rides on the alert (`record._own_buy`): a first buy's swap, a
    top-up's whole window. This read "the latest buy stamped at or before
    the alert", which was the window's sum while a top-up was one row and
    is only its LAST clip now that each clip is its own trade at its chain
    time -- a 300k sell after a three-clip top-up read "SOLD 168%" where
    56% was true; and a clip held while the first buy was being judged
    (chain time before that card) was read as the first buy's.

    An alert recorded before the field: the trade under its OWN signature
    (its watch event's `tx_hash` -- a summed top-up row was stored under
    that one too). Nothing found is None: the share is unknown, never a
    share of some other buy."""
    if "buy_qty" in own:
        q = own.get("buy_qty")
        return float(q) if q else None
    if not a.get("watch_event_id"):
        return None
    sig = engine.scalar("SELECT tx_hash AS t FROM watch_events WHERE id=?",
                        (a["watch_event_id"],))
    if not sig:
        return None
    return engine.scalar(
        "SELECT qty AS q FROM trades WHERE chain=? AND tx_hash=? AND "
        "wallet=? AND token=? AND side='buy'", (chain, sig, wallet, token))


def _was_told(r: dict, told: dict, chain: str) -> str | None:
    """Why the room already knows this buy -- "sent" (an earlier checkpoint
    of this alert counted it) or "later" (a later card in this room told
    it) -- or None: it is news."""
    h = _h(chain, r.get("tx_hash"))
    if h in told["sent"]:
        return "sent"
    if (told["through"] is not None
            and int(r.get("observed_ts") or 0) <= told["through"]):
        return "sent"
    if h in told["later"]:
        return "later"
    if told["after"] is not None and int(r.get("ts") or 0) > told["after"]:
        return "later"
    return None


def _told(alert_id: int, a: dict, wallet: str) -> dict:
    """What this alert's room was already told about the wallet's buys.

    `sent`: the buys an earlier checkpoint of THIS alert counted, when that
    checkpoint was sent or is queued to be (`significant=1`): a 24h
    checkpoint re-sent the 1h one's "ADDED" for the same buys, as if the
    wallet had bought again -- and after a backlog the 1h and 24h are
    observed in one sweep, before either is marked sent. Read from each
    checkpoint's own `told_buys`. `through`: a time floor where a
    checkpoint kept none (past `TOLD_KEPT`, or written before the field:
    the trades stored by the moment it was observed).

    `later` and `after`: a LATER card about the same wallet on the same
    token reached this room. It told its own swaps (`told_sigs` on that
    alert: a first buy's signature, a top-up's clips'), and its own
    follow-ups tell what the wallet buys after it (`after`, the earliest
    such card that HAS follow-ups -- one with no market baseline has none,
    and its later buys stay this alert's). Exactly those, never every buy
    since: a $20k add the backfill stored is still news when a small
    top-up card came later.

    `uncounted`: swaps a later top-up card (any room -- `trades` is not per
    room) held and stored no trade for; this alert's ADDED is a floor.

    Two indexed reads (the follow-up key; `ix_alerts_token` with the alert
    wallet key), in the follow-up sweep -- never the webhook path. A read
    that fails is "nothing told": the checkpoint is judged as before,
    never dropped."""
    out = {"sent": set(), "through": None, "later": set(), "after": None,
           "uncounted": 0}
    chain = a["chain"]
    try:
        for r in engine.query(
                "SELECT observed_at, detail FROM alert_followups WHERE "
                "chain=? AND alert_id=? AND (significant=1 OR notified=1)",
                (chain, alert_id)):
            d = engine.decode(r.get("detail"))
            d = d if isinstance(d, dict) else {}
            if isinstance(d.get("told_buys"), list):
                out["sent"].update(_h(chain, h) for h in d["told_buys"])
                continue
            floor = d.get("told_through") if "told_buys" in d else \
                r.get("observed_at")
            if floor is not None:
                out["through"] = max(int(floor), out["through"] or 0)
        windows = {}
        for r in engine.query(
                "SELECT a2.id, a2.chat_id, a2.triggered_at, a2.payload, "
                "CASE WHEN EXISTS (SELECT 1 FROM alert_performance p "
                "WHERE p.alert_id=a2.id) THEN 1 ELSE 0 END AS followed "
                "FROM alerts a2 JOIN alert_wallets w2 "
                "ON w2.alert_id=a2.id AND w2.chain=a2.chain "
                "WHERE a2.chain=? AND a2.token=? AND a2.triggered_at>=? "
                "AND a2.id>? AND w2.wallet=? "
                "ORDER BY a2.triggered_at, a2.id LIMIT ?",
                (chain, a["token"], int(a["triggered_at"] or 0), alert_id,
                 wallet, LATER_MAX)):
            p = engine.decode(r.get("payload"))
            p = p if isinstance(p, dict) else {}
            sigs = [_h(chain, s) for s in (p.get("told_sigs") or []) if s]
            if p.get("clips_unstored"):
                # One window, however many rooms its card reached.
                windows[tuple(sorted(sigs)) or r["id"]] = int(
                    p["clips_unstored"])
            if a.get("chat_id") is None or r.get("chat_id") != a["chat_id"]:
                continue
            out["later"].update(sigs)
            if int(r.get("followed") or 0) and out["after"] is None:
                out["after"] = int(r["triggered_at"] or 0)
        out["uncounted"] = sum(windows.values())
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
    qty = (pos or {}).get("qty")
    if pos and (pos.get("closed_ts") or (qty is not None and qty <= 0)):
        # No sell, and the position on record holds none: the bought tokens
        # left without a sale -- delivered to another wallet by the swap
        # itself (`intel.positions._with_deliveries`) or moved out. The
        # release review: this said 'holding' beside position_qty 0 on
        # every follow-up of a delivered buy. Not held is not 'holding',
        # and with no sale it is not 'exited' either.
        return "unknown", ("the position on record holds none of it and no "
                           "sell was seen: the tokens left without a sale "
                           "(delivered to another wallet, or moved out)")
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
    """The measured market move at this horizon, or None. Never 0 for absent.

    'ok' only: a `bad_baseline` row (the trigger cap could not hold the
    alert's buy -- $Dacity's "▲ 3,919x since the alert", owner 2026-10-21)
    has no move, and neither has an unreadable one."""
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


def _floor(step) -> bool:
    """Whether a checkpoint's `added_usd` is a floor -- the card's own test
    (`render.followup`), so the dashboard and the card never disagree."""
    d = (step or {}).get("detail")
    d = d if isinstance(d, dict) else {}
    return bool(int(d.get("unpriced_buys") or 0)
                or int(d.get("uncounted_buys") or 0))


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
        # Bookkeeping for `_told` (up to TOLD_KEPT signatures), not a fact
        # a reader shows: kept out of the dashboard's outcome payload.
        if isinstance(r["detail"], dict):
            r["detail"].pop("told_buys", None)
        r["added_floor"] = _floor(r)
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
            # A floor, like the card's "AT LEAST": buys nobody priced, or
            # swaps a top-up stored no trade for. The page says "at least".
            "added_floor": _floor(last),
            "sold_usd": (last or {}).get("sold_usd"),
            "realised_usd": ((last or {}).get("detail") or {}).get("realised_usd"),
            "checkpoints": len(steps),
        },
        "timeline": steps,
    }
