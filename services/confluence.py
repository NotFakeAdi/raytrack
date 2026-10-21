"""Tracked-wallet confluence: several tracked wallets moving one token
together, as ONE fact (owner sections 44 and 45).

THE FACT. Inside one window (`CONFLUENCE_WINDOW_MIN`), at least N
INDEPENDENT tracked wallets each put a meaningful amount of USD into the
same token -- a BUY confluence -- or each took a meaningful amount out -- a
DISTRIBUTION, which is a warning. One detector decides both, from one query
on the durable `trades` table, and every surface that reports it (a room's
own card, the home group's copy, the single-wallet card it suppresses)
reads this module rather than a second idea of the same thing.

WHY IT REPLACED TWO DETECTORS. `app.evaluate`'s CONVICTION block and
`wallet_alpha_alerts.multiple_wallets` decided the same fact with different
rules and disagreed:

* CONVICTION counted ADDRESSES, so a pair one private funder set up was
  announced as two wallets agreeing; it sized in SOL from the legacy event
  log, where a buy paid in USDC (or in wSOL the wallet already held) is 0
  SOL -- so it fell under the floor or rendered as $0.
* MULTIPLE_WALLET_BUY had no window at all (a lifetime count per watch),
  counted wallets that had only SOLD, and re-announced at 2, 3, 4, 5...

So here: USD from `trades` (stablecoin-paid legs included, unpriced kept
UNPRICED), a window, a per-wallet floor, independence through
`token_intel.crowd` (wallets `services/operators` linked count ONCE and are
marked), and a TIER that is the independent count capped at five.

WHAT IS NOT COUNTED, and each was a way to spam or to lie:
* A wallet under the floor (`CONFLUENCE_MIN_USD`): a $12 nibble is not
  conviction, and five of them are not five opinions.
* An UNPRICED wallet: listed as "unpriced" on the card, never as $0, and
  never as evidence either -- its size is unknown, not small.
* A wallet that moved it all back inside the window (bought, then sold at
  least as much): its exposure did not increase, so it is not accumulating.
* What a wallet moved back PARTLY: it counts only what it KEPT (`kept`). A
  wallet that bought $1,000 and sold 90% of it back inside the window grew
  its position by about $100 -- under the floor -- and its full $1,000 in
  the combined size was a position increase that did not happen.
* A seller that trimmed a KNOWN bag by less than
  `data.followup.SIGNIFICANT['sold_pct']`: the follow-up card and the daily
  report already refuse to call that distribution, so this does too
  (`light`). A share RayTrack cannot measure always counts -- unknown is not
  small.
* With `CONFLUENCE_MIN_ADD_PCT` set, a buyer whose KNOWN bag grew less than
  that inside the window (a light top-up of a large bag). Off by default; a
  bag with no record always counts.
* A backfilled trade: only `source='helius_webhook'` rows count. A history
  backfill writes months-old trades into the same table, and a confluence
  built from them would announce wallets "accumulating" in a window they
  traded in last spring.
* A DCA by a member: it changes no tier, so the event key is the same and
  no second card is possible (`event_key`, `covering_keys`) -- and the same
  wallets buying on after that window are quiet for `CONFLUENCE_COOLDOWN_MIN`
  (`cooldown_keys`).

LIMITATION, stated: only the Solana webhook streams tracked wallets'
trades, so EVM tracked wallets never form a confluence today.

Never raises into a caller: a confluence that cannot be read is no
confluence, and the single-wallet cards behave exactly as before.
"""
from __future__ import annotations

import time

import config
from data import engine
from data.models import norm_address
from data.repo import safe

BUY, SELL = "buy", "sell"
SIDES = (BUY, SELL)

#: The webhook writer's `source` (`app._record_leg`). Live trades only.
LIVE_SOURCE = "helius_webhook"

#: The ladder stops at five: "5+ wallets" is its top rung, so a sixth wallet
#: escalates nothing and one confluence costs at most four cards.
MAX_TIER = 5

#: Rows shown on a card before "…and N more". A card that names forty
#: wallets is not read past the eighth.
CARD_ROWS = 8


def window_s() -> int:
    """The window in seconds, read at CALL time (a /set must take effect
    without a restart)."""
    return max(60, int(getattr(config, "CONFLUENCE_WINDOW_MIN", 60) or 60) * 60)


def min_usd() -> float:
    return float(getattr(config, "CONFLUENCE_MIN_USD", 250) or 0.0)


def floor_wallets(side: str) -> int:
    """The fewest independent wallets that are a confluence AT ALL. Never
    below two: one wallet DCAing five times is one opinion."""
    if side == SELL:
        return max(2, int(getattr(config, "CONFLUENCE_MIN_SELLERS", 3) or 3))
    return max(2, int(getattr(config, "CLUSTER_MIN_WALLETS", 2) or 2))


def cooldown_s() -> int:
    """The cooldown in seconds, read at CALL time like `window_s`."""
    return max(0, int(getattr(config, "CONFLUENCE_COOLDOWN_MIN", 240) or 0)
               * 60)


def min_add_pct() -> float:
    """The bag-growth bar in percent; 0 is off."""
    return max(0.0, float(getattr(config, "CONFLUENCE_MIN_ADD_PCT", 0) or 0.0))


def sold_share_bar() -> float:
    """The share of a KNOWN bag (0..1) a seller must cut to count toward a
    distribution: `data.followup.SIGNIFICANT['sold_pct']`, the bar the
    follow-up card and the daily report use -- imported, never restated, or
    the three would disagree about what a material sell is. A failed import
    is no bar at all: our own failure never excludes a seller."""
    try:
        from data.followup import SIGNIFICANT
        return float(SIGNIFICANT["sold_pct"]) / 100.0
    except Exception as e:                                   # noqa: BLE001
        print("[confluence sold bar]", type(e).__name__)
        return 0.0


# ------------------------------------------------------------------ read --

@safe(list)
def window_rows(chain: str, token: str, side: str, *,
                now: int | None = None) -> list[dict]:
    """Per-wallet totals of LIVE trades on one token and side inside the
    window ending `now`. ONE indexed query (`ix_trades_token`), both sides
    at once.

    `usd` is the sum of the PRICED legs and None when none was priced:
    SQL's SUM over only NULLs is NULL, which is exactly "unknown", never 0.
    `unpriced` counts the legs that had no USD, so a partly priced wallet
    reads "at least $X". `against_qty` is what the wallet moved the OTHER
    way in the same window: a wallet that bought and sold it all back
    inside the window did not increase its position (`counts`), and one
    that moved part of it back counts only what it kept (`net_qty`,
    `net_usd`, `moved_back` -- the share of its move it reversed).
    """
    if side not in SIDES or not token:
        return []
    now = int(now or time.time())
    rows = engine.query(
        "SELECT wallet, side, COUNT(*) AS n, SUM(usd) AS usd, "
        "SUM(CASE WHEN usd IS NULL THEN 1 ELSE 0 END) AS unpriced, "
        "SUM(qty) AS qty, MIN(ts) AS first_ts, MAX(ts) AS last_ts "
        "FROM trades WHERE chain=? AND token=? AND ts>=? "
        "AND ts<=? AND source=? GROUP BY wallet, side",
        ((chain or "").lower(), norm_address(chain, token),
         now - window_s(), now, LIVE_SOURCE)) or []
    other = {r["wallet"]: r.get("qty") for r in rows if r["side"] != side}
    out = []
    for r in rows:
        if r["side"] != side:
            continue
        against = other.get(r["wallet"])
        row = {"wallet": r["wallet"], "n": int(r["n"] or 0),
               "usd": (float(r["usd"]) if r.get("usd") is not None
                       else None),
               "unpriced": int(r["unpriced"] or 0),
               "qty": (float(r["qty"]) if r.get("qty") is not None
                       else None),
               "against_qty": (float(against) if against is not None
                               else 0.0),
               "first_ts": int(r["first_ts"] or 0),
               "last_ts": int(r["last_ts"] or 0)}
        row["net_qty"], row["net_usd"] = kept(row)
        row["moved_back"] = moved_back(row)
        out.append(row)
    return out


def kept(r: dict) -> tuple[float | None, float | None]:
    """(net quantity, net USD): what the wallet KEPT of its move inside the
    window -- bought minus sold back (or sold minus bought back).

    The USD is pro rata on quantity: the priced legs' dollars times the
    share of the quantity kept. A wallet that bought 1,000 tokens for $1,000
    and sold 900 back increased its position by about $100, not $1,000.
    None when the move was not priced (unknown is not $0); the gross USD when
    the quantity is unknown or nothing moved back."""
    qty, usd = r.get("qty"), r.get("usd")
    against = float(r.get("against_qty") or 0.0)
    if qty is None:
        return None, (None if usd is None else float(usd))
    qty = float(qty)
    net = max(0.0, qty - against)
    if usd is None:
        return net, None
    if qty <= 0 or against <= 0:
        return net, float(usd)
    return net, float(usd) * net / qty


def moved_back(r: dict) -> float | None:
    """The share (0..1) of its move the wallet reversed inside the window,
    or None when it reversed nothing (or the quantity is unknown)."""
    qty, against = r.get("qty"), float(r.get("against_qty") or 0.0)
    if not qty or qty <= 0 or against <= 0:
        return None
    return min(1.0, against / float(qty))


def light(r: dict) -> bool:
    """A move too small against the wallet's KNOWN bag to count:

    * a SELL row whose `share` of its recorded bag is under
      `sold_share_bar()` -- a 3% trim is not distribution;
    * a BUY row whose bag `growth` is under `CONFLUENCE_MIN_ADD_PCT` (when
      that is set) -- a light top-up of a large bag.

    Both only when the figure is KNOWN (`attach_bags`): a bag RayTrack has
    no record of is never "small", so an unknown share or growth counts."""
    share = r.get("share")
    if share is not None and float(share) < sold_share_bar():
        return True
    growth, bar = r.get("growth"), min_add_pct()
    return bool(bar > 0 and growth is not None and 100.0 * float(growth) < bar)


def counts(r: dict, floor: float | None = None) -> str:
    """Why a wallet's window does or does not count, in one word:

    * ``ok``       -- priced, over the floor on what it KEPT, and its
      position MOVED: the owner's "position increase" (or, for a sell,
      decrease).
    * ``unpriced`` -- no USD at all: listed, never $0, never evidence.
    * ``netted``   -- it moved at least as much back the other way inside
      the same window (bought and sold it all again), so its exposure did
      not change and it is not "accumulating" -- or "reducing".
    * ``below``    -- what it kept is under the per-wallet floor: a nibble
      is not conviction, and neither is a $1,000 buy sold 90% back.
    * ``light``    -- over the floor, but small against its KNOWN bag
      (`light`).
    """
    f = min_usd() if floor is None else float(floor)
    if r.get("usd") is None:
        return "unpriced"
    qty, against = r.get("qty"), r.get("against_qty") or 0.0
    if qty and against >= qty:
        return "netted"
    net = kept(r)[1]
    if (r["usd"] if net is None else net) < f:
        return "below"
    if light(r):
        return "light"
    return "ok"


def qualifying(rows: list[dict], floor: float | None = None) -> list[str]:
    """The wallets that count (`counts` == ok) -- the only ones a crowd read
    is worth spending on."""
    return [r["wallet"] for r in rows or [] if counts(r, floor) == "ok"]


def crowd(chain: str, wallets: list) -> dict:
    """`token_intel.crowd` over every qualifying wallet, read ONCE per leg;
    each room's subset is then counted from it without another query
    (`token_intel.independent_within`). A failed read counts every wallet
    as itself -- no link evidence is not evidence of a link."""
    try:
        from services import token_intel as TI
        return TI.crowd(chain, list(wallets or []))
    except Exception as e:                                   # noqa: BLE001
        print("[confluence crowd]", type(e).__name__, str(e)[:100])
        return {"wallets": len(wallets or []),
                "independent": len(wallets or []), "linked_groups": [],
                "linked_wallets": 0, "note": None}


@safe({})
def bag_shares(chain: str, token: str, sold: dict) -> dict:
    """{wallet: share of its bag sold in the window, 0..1, or None}.

    A QUANTITY ratio (`services.md`): proceeds over cost read "sold 240% of
    what it put in" about a wallet that sold most of a bag after the token
    tripled -- a return, not a share. Here: sold / (still held + sold),
    from the position the ledger rebuilt AFTER the sell was recorded.

    None -- "share unknown" -- when RayTrack never saw the wallet BUY this
    token: a bag opened before tracking has no recorded size, and "100% of
    its bag" about a wallet that may still hold most of it would be a claim
    from no data. ONE read for every seller.
    """
    addrs = [w for w, q in (sold or {}).items() if q]
    if not addrs:
        return {}
    have = _positions(chain, token, addrs)
    out = {}
    for w in addrs:
        pos = have.get(w)
        q = float(sold[w] or 0)
        if not pos or not int(pos.get("buys") or 0) or q <= 0:
            out[w] = None
            continue
        left = max(0.0, float(pos.get("qty") or 0.0))
        out[w] = min(1.0, q / (left + q))
    return out


def _positions(chain: str, token: str, addrs: list) -> dict:
    """{wallet: its stored `positions` row (qty, buys)} for this token, in
    ONE indexed read. Raises on a failed read: each caller is `@safe`, and
    a failure there leaves every figure unknown -- never small.

    A row marked `rebuild_due` is left out: a busy pair's position is
    rebuilt by the worker, not on this leg (`repo.LIVE_REBUILD_MAX_ROWS`),
    so it does not hold the leg just recorded -- its share or growth is
    unknown, as the live bag of such a pair already is (`LIVE_BAG_MAX_ROWS`)."""
    marks = ",".join("?" for _ in addrs)
    rows = engine.query(
        f"SELECT wallet, qty, buys, rebuild_due FROM positions WHERE chain=? "
        f"AND token=? AND wallet IN ({marks})",
        ((chain or "").lower(), norm_address(chain, token), *addrs)) or []
    return {r["wallet"]: r for r in rows if r.get("rebuild_due") is None}


@safe(dict)
def bag_growth(chain: str, token: str, moved: dict) -> dict:
    """{wallet: {"growth": ratio | None, "first_on_record": bool}} for
    buyers, where `moved` is {wallet: (net qty kept in the window, live buys
    in the window)}. ONE read for every buyer.

    `growth` is the net quantity over the bag BEFORE the window, both from
    the `positions` row the ledger rebuilt after the buy was recorded (the
    bag before = what it holds now - what it kept). "first_on_record" when
    every buy RayTrack has of this token is inside the window -- never "a
    new position": a bag opened before tracking has no recorded buy. Both
    unknown with no row, a bag before that was flat after an earlier buy (a
    re-entry), or a bag before that does not add up (it holds less than it
    kept: tokens moved out, which `positions` does not fold).
    """
    addrs = [w for w, v in (moved or {}).items() if v and v[0]]
    if not addrs:
        return {}
    try:
        from trackprefs import EXIT_DUST
    except Exception:                                        # noqa: BLE001
        EXIT_DUST = 0.001
    have = _positions(chain, token, addrs)
    out = {}
    for w in addrs:
        net, n = float(moved[w][0]), int(moved[w][1] or 0)
        pos = have.get(w)
        got = {"growth": None, "first_on_record": False}
        buys = int((pos or {}).get("buys") or 0)
        if buys:
            held = float(pos.get("qty") or 0.0)
            before = held - net
            if buys == n:
                got["first_on_record"] = True
            elif before > EXIT_DUST * max(held, net):
                got["growth"] = net / before
        out[w] = got
    return out


def attach_bags(rows: list[dict], chain: str, token: str, side: str,
                floor: float | None = None) -> None:
    """Give each window row that counts so far what its move did to its
    RECORDED bag, with ONE `positions` read: a seller its `share` of the
    bag cut (`bag_shares`, on what it KEPT of the sale), a buyer its
    `growth` and `first_on_record` (`bag_growth`). Called on the leg BEFORE
    `evaluate`, so a light trim -- or, with `CONFLUENCE_MIN_ADD_PCT` set, a
    light top-up -- never counts (`light`), and every card built for the leg
    carries the same figures. Never raises."""
    try:
        cand = [r for r in rows or [] if counts(r, floor) == "ok"]
        if not cand:
            return
        if side == SELL:
            shares = bag_shares(chain, token, {
                r["wallet"]: (r["net_qty"] if r.get("net_qty") is not None
                              else r.get("qty")) for r in cand}) or {}
            for r in cand:
                r["share"] = shares.get(r["wallet"])
            return
        grown = bag_growth(chain, token, {
            r["wallet"]: (r["net_qty"] if r.get("net_qty") is not None
                          else r.get("qty"), r.get("n")) for r in cand}) or {}
        for r in cand:
            r.update(grown.get(r["wallet"]) or {"growth": None,
                                                "first_on_record": False})
    except Exception as e:                                   # noqa: BLE001
        print("[confluence bags]", type(e).__name__, str(e)[:100])


# ---------------------------------------------------------------- decide --

def evaluate(rows: list[dict], *, side: str, chain: str = "solana",
             token: str = "", wallets=None, crowd_read: dict | None = None,
             need: int | None = None, floor: float | None = None,
             min_combined: float | None = None) -> dict | None:
    """The confluence among `wallets` (None = every wallet in `rows`), or
    None when there is none. Pure apart from what the caller read.

    `need` is how many INDEPENDENT wallets this audience requires -- never
    below `floor_wallets(side)`, so a room can ask for more than the
    product floor and never for less. `min_combined` is the audience's
    combined-USD bar: the room's own `cluster_min_usd`, or the global one
    for the home copy.

    The bar is applied HERE, before anything is claimed, and not only at
    the send. Applied at the send alone, a confluence under a room's bar
    was recorded as skipped under its event key -- so when a member's
    meaningful top-up later lifted it over the bar, the same key was
    already claimed and the card could never be sent in that window.

    Sized on what each wallet KEPT (`kept`): the per-wallet floor, the
    combined size and the combined bar all read the net USD, so a partial
    seller counts only the position it actually added. Each member keeps
    its gross `usd` (what it bought) beside `net_usd` and `moved_back`, so
    the card can say both.
    """
    floor = min_usd() if floor is None else float(floor)
    need = max(floor_wallets(side), int(need or 0))
    keep = None if wallets is None else set(wallets)
    counted, unpriced, below, netted, small = [], [], 0, 0, 0
    for r in rows or []:
        if keep is not None and r["wallet"] not in keep:
            continue
        why = counts(r, floor)
        if why == "unpriced":
            unpriced.append(dict(r))
        elif why == "ok":
            m = dict(r)
            m["net_qty"], m["net_usd"] = kept(r)
            m["moved_back"] = moved_back(r)
            counted.append(m)
        elif why == "netted":
            netted += 1
        elif why == "light":
            small += 1
        else:
            below += 1
    if len(counted) < need:
        return None
    addrs = [m["wallet"] for m in counted]
    cr = crowd_read or {}
    try:
        from services import token_intel as TI
        independent = (TI.independent_within(chain, addrs, cr) if cr
                       else len(addrs))
    except Exception:                                        # noqa: BLE001
        independent = len(addrs)
    # Which wallets in THIS card share a linked group with another wallet in
    # this card. A group with one member here links nobody on this card.
    groups = []
    for g in cr.get("linked_groups") or []:
        members = {norm_address(chain, w) for w in g.get("wallets") or []}
        present = [a for a in addrs if norm_address(chain, a) in members]
        if len(present) >= 2:
            groups.append({"wallets": present,
                           "evidence": g.get("evidence") or "are linked"})
    linked = {a: i for i, g in enumerate(groups) for a in g["wallets"]}
    for m in counted:
        m["linked"] = m["wallet"] in linked
        m["group"] = linked.get(m["wallet"])
    if independent < need:
        return None
    if min_combined is not None and sum(m["net_usd"] for m in counted) < float(
            min_combined):
        return None
    counted.sort(key=lambda m: (-(m["net_usd"] or 0), m["first_ts"]))
    first = min(m["first_ts"] for m in counted)
    last = max(m["last_ts"] for m in counted)
    return {
        "side": side, "chain": (chain or "").lower(), "token": token,
        "wallets": counted, "unpriced": unpriced, "below": below,
        "netted": netted, "light": small,
        "independent": independent, "need": need,
        "tier": min(independent, MAX_TIER),
        "linked_groups": groups,
        "linked_wallets": sum(len(g["wallets"]) for g in groups),
        # The limit of the evidence, printed with the link every time
        # (`operators.NOTE`): "probably one operator", never proof.
        "note": (cr.get("note") if groups else None),
        "combined_usd": round(sum(m["net_usd"] for m in counted), 2),
        "trades": sum(m["n"] for m in counted),
        "first_ts": first, "last_ts": last, "span_s": max(0, last - first),
        "window_s": window_s(), "min_usd": floor,
        # The material-sell bar the sellers' shares were held to, carried for
        # the card (`alerts` never reads `data.followup` itself).
        "sold_pct": (round(100.0 * sold_share_bar(), 2) if side == SELL
                     else None),
    }


def member(conf: dict | None, wallet: str) -> bool:
    """Is `wallet` one of the COUNTED wallets of this confluence?"""
    return bool(conf) and any(m["wallet"] == wallet
                              for m in conf.get("wallets") or [])


def home_wallets(chats, chain: str = "solana") -> set[str]:
    """The wallets the HOME group's copy may name: tracked in a list kept in
    a home room -- which the room can already see -- and the engine's live
    universe. Never a wallet only somebody's DM or another group tracks:
    the home copy must not tell the home group what a private list holds."""
    out: set = set()
    try:
        import personal
        out |= set(personal.tracking_in(chats, chain))
    except Exception as e:                                   # noqa: BLE001
        print("[confluence home set]", type(e).__name__, str(e)[:80])
    try:
        from data import universe as U
        out |= set(U.tracked_addresses(chain) or [])
    except Exception as e:                                   # noqa: BLE001
        print("[confluence universe]", type(e).__name__, str(e)[:80])
    return out


# ----------------------------------------------------------------- dedup --
#
# One card per TIER per window. The key names the side, chain, token, the
# window bucket and the tier, so:
#   * a redelivered webhook, or a member topping up (a DCA), produces the
#     SAME key and the delivery ledger refuses the second send;
#   * a third independent wallet raises the tier, which is a new key and one
#     new card -- the escalation the owner asked for, and only that;
#   * `covering_keys` is checked before a send so a window boundary is not a
#     reason to say the same thing again: a card at this tier OR HIGHER in
#     this window or the one before already said it -- and CARRIES this
#     trade, so a member's single card is suppressed under it;
#   * `cooldown_keys` reach further back, to `CONFLUENCE_COOLDOWN_MIN`: two
#     members who keep buying every 20 minutes made a fresh tier-2 card every
#     second window, the same fact again. A card that old does NOT carry
#     this trade (the member's single-card rules still apply); it only means
#     the confluence itself is not news yet.

def bucket(now: int | None = None) -> int:
    return int(now or time.time()) // window_s()


def event_key(side: str, chain: str, token: str, tier: int,
              bkt: int) -> str:
    return f"conf:{side}:{(chain or '').lower()}:{token}:{int(bkt)}:{int(tier)}"


def key_for(conf: dict, now: int | None = None) -> str:
    return event_key(conf["side"], conf["chain"], conf["token"],
                     conf["tier"], bucket(now))


def covering_keys(conf: dict, now: int | None = None) -> list[str]:
    """Every key whose card already said at least this much: this tier or
    higher, in this window or the previous one."""
    b = bucket(now)
    return [event_key(conf["side"], conf["chain"], conf["token"], t, bb)
            for bb in (b, b - 1) for t in range(int(conf["tier"]),
                                                MAX_TIER + 1)]


def cooldown_keys(conf: dict, now: int | None = None) -> list[str]:
    """The keys of a card at this tier or higher OLDER than the previous
    window but inside `CONFLUENCE_COOLDOWN_MIN`: buckets b-2 .. b-N, N =
    ceil(cooldown / window), [] when the cooldown is no longer than a window
    (`covering_keys` already reaches that far). In buckets, so the quiet
    lasts at least the cooldown and less than two windows more; a changed
    window moves the buckets, which costs one repeat at most."""
    n = -(-cooldown_s() // window_s())
    if n < 2:
        return []
    b = bucket(now)
    return [event_key(conf["side"], conf["chain"], conf["token"], t, bb)
            for bb in range(b - 2, b - n - 1, -1)
            for t in range(int(conf["tier"]), MAX_TIER + 1)]
