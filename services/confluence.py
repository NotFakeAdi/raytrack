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
* A backfilled trade: only `source='helius_webhook'` rows count. A history
  backfill writes months-old trades into the same table, and a confluence
  built from them would announce wallets "accumulating" in a window they
  traded in last spring.
* A DCA by a member: it changes no tier, so the event key is the same and
  no second card is possible (`event_key`, `covering_keys`).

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
    inside the window did not increase its position (`counts`).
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
        out.append({"wallet": r["wallet"], "n": int(r["n"] or 0),
                    "usd": (float(r["usd"]) if r.get("usd") is not None
                            else None),
                    "unpriced": int(r["unpriced"] or 0),
                    "qty": (float(r["qty"]) if r.get("qty") is not None
                            else None),
                    "against_qty": (float(against) if against is not None
                                    else 0.0),
                    "first_ts": int(r["first_ts"] or 0),
                    "last_ts": int(r["last_ts"] or 0)})
    return out


def counts(r: dict, floor: float | None = None) -> str:
    """Why a wallet's window does or does not count, in one word:

    * ``ok``       -- priced, over the floor, and its position MOVED: the
      owner's "position increase" (or, for a sell, decrease).
    * ``unpriced`` -- no USD at all: listed, never $0, never evidence.
    * ``below``    -- under the per-wallet floor: a nibble is not conviction.
    * ``netted``   -- it moved at least as much back the other way inside
      the same window (bought and sold it all again), so its exposure did
      not change and it is not "accumulating" -- or "reducing".
    """
    f = min_usd() if floor is None else float(floor)
    if r.get("usd") is None:
        return "unpriced"
    if r["usd"] < f:
        return "below"
    qty, against = r.get("qty"), r.get("against_qty") or 0.0
    if qty and against >= qty:
        return "netted"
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
    marks = ",".join("?" for _ in addrs)
    rows = engine.query(
        f"SELECT wallet, qty, buys FROM positions WHERE chain=? AND token=? "
        f"AND wallet IN ({marks})",
        ((chain or "").lower(), norm_address(chain, token), *addrs)) or []
    have = {r["wallet"]: r for r in rows}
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
    """
    floor = min_usd() if floor is None else float(floor)
    need = max(floor_wallets(side), int(need or 0))
    keep = None if wallets is None else set(wallets)
    counted, unpriced, below, netted = [], [], 0, 0
    for r in rows or []:
        if keep is not None and r["wallet"] not in keep:
            continue
        why = counts(r, floor)
        if why == "unpriced":
            unpriced.append(dict(r))
        elif why == "ok":
            counted.append(dict(r))
        elif why == "netted":
            netted += 1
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
    if min_combined is not None and sum(m["usd"] for m in counted) < float(
            min_combined):
        return None
    counted.sort(key=lambda m: (-(m["usd"] or 0), m["first_ts"]))
    first = min(m["first_ts"] for m in counted)
    last = max(m["last_ts"] for m in counted)
    return {
        "side": side, "chain": (chain or "").lower(), "token": token,
        "wallets": counted, "unpriced": unpriced, "below": below,
        "netted": netted,
        "independent": independent, "need": need,
        "tier": min(independent, MAX_TIER),
        "linked_groups": groups,
        "linked_wallets": sum(len(g["wallets"]) for g in groups),
        # The limit of the evidence, printed with the link every time
        # (`operators.NOTE`): "probably one operator", never proof.
        "note": (cr.get("note") if groups else None),
        "combined_usd": round(sum(m["usd"] for m in counted), 2),
        "trades": sum(m["n"] for m in counted),
        "first_ts": first, "last_ts": last, "span_s": max(0, last - first),
        "window_s": window_s(), "min_usd": floor,
    }


def member(conf: dict | None, wallet: str) -> bool:
    """Is `wallet` one of the COUNTED wallets of this confluence?"""
    return bool(conf) and any(m["wallet"] == wallet
                              for m in conf.get("wallets") or [])


def attach_shares(confs, chain: str, token: str) -> None:
    """Give every counted seller its `share` of the bag sold (`bag_shares`),
    with ONE read across every card built for this leg."""
    confs = [x for x in confs or [] if x]
    sold: dict = {}
    for conf in confs:
        for m in conf.get("wallets") or []:
            sold[m["wallet"]] = m.get("qty")
    shares = bag_shares(chain, token, sold) if sold else {}
    for conf in confs:
        for m in conf.get("wallets") or []:
            m["share"] = (shares or {}).get(m["wallet"])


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
#     this window or the one before already said it.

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
