"""Which tracked wallets a chat wants to hear about, and whether it wants to.

The wallet list itself stays one shared registry: the stats, the tiers and the
Helius webhook are all built around a single set of addresses, and forking that
per chat would fork the whole tracker. What is per chat is the SUBSCRIPTION --
which of those wallets this room cares about, and whether it wants messages at
all.

That split keeps the expensive half shared and the opinionated half local. A
room can follow everything, follow a handful it picked, or follow nothing while
still using the audit side.

Nothing is delivered to a chat that has not opted in. A bot added to a group and
left alone stays quiet, which is the polite default and also the honest one:
nobody asked it to start talking.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "trackprefs.json"

ALL = "all"        # follow every wallet in the registry, including future ones
CUSTOM = "custom"  # follow only what this chat picked

_db: dict = {}


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f, indent=2)
        os.replace(tmp, FILE)
    except Exception:
        pass


_db = _load()


def _default(chat_id) -> dict:
    """What a chat looks like before anyone has chosen anything.

    The rooms named in TELEGRAM_CHAT_IDS are the ones this was built for and
    were receiving alerts before any of this existed, so they keep receiving
    them. Everywhere else starts silent and opted out.
    """
    grandfathered = bool(config.CHAT_IDS) and chat_id in config.CHAT_IDS
    return {"mode": ALL, "wallets": [], "alerts": grandfathered,
            "onboarded": grandfathered}


def prefs(chat_id) -> dict:
    return {**_default(chat_id), **_db.get(str(chat_id), {})}


def wants_alerts(chat_id) -> bool:
    p = prefs(chat_id)
    return bool(p.get("alerts")) and p.get("onboarded")


def follows(chat_id, wallet: str) -> bool:
    p = prefs(chat_id)
    if not (p.get("alerts") and p.get("onboarded")):
        return False
    if p.get("mode") == ALL:
        return True
    return wallet in (p.get("wallets") or [])


def followed(chat_id) -> list[str] | None:
    """The chat's own list, or None when it follows everything."""
    p = prefs(chat_id)
    return None if p.get("mode") == ALL else list(p.get("wallets") or [])


def set_prefs(chat_id, **fields) -> dict:
    row = {**_db.get(str(chat_id), {}), **fields}
    _db[str(chat_id)] = row
    _save()
    return prefs(chat_id)


def follow(chat_id, wallet: str) -> bool:
    """Add one wallet to this chat's list, switching it off "everything" if
    needed -- picking a wallet is how somebody says they want a subset."""
    p = prefs(chat_id)
    wallets = list(p.get("wallets") or [])
    if p.get("mode") == ALL:
        return False  # already following it, by definition
    if wallet in wallets:
        return False
    wallets.append(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def unfollow(chat_id, wallet: str, everything: list[str]) -> bool:
    """Drop one wallet here only.

    A chat following everything that removes one is really saying "everything
    except this", so the list is materialised at that moment and the wallet
    taken out of it. Otherwise the next wallet added globally would silently
    re-add the one they just removed.
    """
    p = prefs(chat_id)
    wallets = list(everything) if p.get("mode") == ALL else list(p.get("wallets") or [])
    if wallet not in wallets:
        return False
    wallets.remove(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def touched(chat_id) -> float:
    return float(_db.get(str(chat_id), {}).get("at") or 0)


def stamp(chat_id) -> None:
    set_prefs(chat_id, at=time.time())


# ---------------------------------------------------------- per-chat tuning --
#
# The thresholds decide when a room is interrupted, and rooms disagree about
# that: one wants every two-SOL buy, another only wants conviction clusters.
# They used to be one global set, so tuning for one chat retuned everybody.
#
# Only the knobs that can be applied when the message is about to be sent live
# here. Cluster formation and the per-token cooldown are computed once for
# everyone before any chat is considered, and making those per chat would mean
# running the whole pipeline once per room.
PER_CHAT_KEYS = ("min_buy_sol", "min_sell_sol", "alert_a_sells",
                 "min_buy_usd", "min_sell_usd", "min_new_usd", "min_dca_usd",
                 "min_change_usd", "min_exit_usd",
                 "min_airdrop_usd", "min_mint_usd",
                 "cluster_min_wallets", "cluster_min_usd")


def setting(chat_id, key: str):
    """This chat's value, or the global default it has not overridden."""
    import config as _c
    attr, _ = _c.TUNABLE[key]
    own = (prefs(chat_id).get("settings") or {})
    return own[key] if key in own else getattr(_c, attr)


def overrides(chat_id) -> dict:
    return dict(prefs(chat_id).get("settings") or {})


def set_setting(chat_id, key: str, raw: str) -> tuple[bool, str]:
    """Set one threshold for this chat only."""
    import config as _c
    key = key.lower()
    if key not in _c.TUNABLE:
        return False, f"unknown setting. try: {', '.join(PER_CHAT_KEYS)}"
    if key not in PER_CHAT_KEYS:
        return False, (f"<b>{key}</b> is the same for everybody — it decides how "
                       "clusters form and how often a token may alert at all, "
                       "which happens once before any chat is considered.")
    _, caster = _c.TUNABLE[key]
    try:
        val = raw.strip().lower() in ("true", "1", "yes", "on") if caster is bool             else caster(raw)
    except ValueError:
        return False, f"'{raw}' is not a valid {caster.__name__}"

    own = dict(prefs(chat_id).get("settings") or {})
    own[key] = val
    set_prefs(chat_id, settings=own)
    return True, f"<b>{key}</b> is now <b>{val}</b> here."


def clear_setting(chat_id, key: str) -> bool:
    own = dict(prefs(chat_id).get("settings") or {})
    if key not in own:
        return False
    del own[key]
    set_prefs(chat_id, settings=own)
    return True


def passes(chat_id, leg: dict | None, cluster_n: int = 0,
           cluster_usd: float | None = None) -> bool:
    """Does this alert clear the bar THIS chat set?

    Applied at the send, so one pipeline run can serve rooms that disagree.

    A confluence (`cluster_n` = its INDEPENDENT wallet count) is judged on
    combined USD, not SOL: the SOL figure came from the legacy event log,
    where a USDC-paid buy reads 0. `cluster_usd` None means nothing in it
    could be priced, which does not clear a dollar bar -- unknown is not a
    size.
    """
    if not leg:
        return True
    if cluster_n:
        return (cluster_n >= setting(chat_id, "cluster_min_wallets")
                and cluster_usd is not None
                and cluster_usd >= setting(chat_id, "cluster_min_usd"))
    side, sol = leg.get("side"), leg.get("sol") or 0
    if side == "sell":
        return bool(setting(chat_id, "alert_a_sells")) and sol >= setting(chat_id, "min_sell_sol")
    return sol >= setting(chat_id, "min_buy_sol")


# ------------------------------------------- tracked-wallet alert categories --
#
# Owner sections 39-40: a tracked wallet alerts by CATEGORY, each measured in
# DOLLARS against its own bar, and only a category that can actually fire is
# offered anywhere (`services/tracked_wallets.vocabulary` reads this table).
# Every trade category is decided in `app.evaluate` from facts it already
# reads for the card -- the leg, the legacy `db.position` running view, the
# balance read after the trade and the ledger's position before and after
# (`position_change`) -- so the alert path gains no provider call.
#
# Mints and airdrops are deliberately absent: an inbound token carries no
# price and no decision. A transfer OUT is a follow-up (`transfer_out`),
# offered only while the second Helius webhook streams tracked wallets'
# transactions -- every type (`commands.sync_transfers_webhook`); the main
# one is SWAP-only, so without it the box could not fire.

#: Buys of one token inside the window that make it "heavy DCA".
DCA_MIN_BUYS = 3
#: `db.prune` keeps the legacy events table this many days, which is the
#: window `db.position` -- and therefore the DCA count -- covers.
DCA_WINDOW_DAYS = 7
#: A trade that moves a position by at least this share of it.
LARGE_CHANGE_PCT = 50.0
#: Held before a buy at or under this share of what it bought = held none.
NEW_POSITION_DUST = 0.01
#: `app.evaluate`'s cheap pre-filter for a leg paid in stablecoins, which
#: moves no SOL and used to be dropped at the SOL floor before it was sized.
MIN_LEG_USD = 10.0


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(
        n % 10, "th")
    return f"{n}{suffix}"


ALERT_KINDS: dict[str, dict] = {
    "buy": {"label": "Important buys", "usd_key": "min_buy_usd",
            "sol_key": "min_buy_sol",
            "what": "a buy at or over its number (blank: every size)"},
    "sell": {"label": "Important sells", "usd_key": "min_sell_usd",
             "sol_key": "min_sell_sol",
             "what": "a sell at or over its number (blank: every size)"},
    "new_position": {"label": "New meaningful token position",
                     "usd_key": "min_new_usd", "sol_key": "min_buy_sol",
                     "what": "a buy into a token it held none of before -- "
                             "read from its balance after the trade, never "
                             "assumed from history RayTrack did not see"},
    "dca": {"label": "Heavy DCA", "usd_key": "min_dca_usd",
            "sol_key": "min_buy_sol",
            "what": f"its {_ordinal(DCA_MIN_BUYS)} or later buy of one token inside "
                    f"the last {DCA_WINDOW_DAYS} days RayTrack streamed, "
                    "with at least its number bought across them (blank: any)"},
    "large_change": {"label": "Large position change",
                     "usd_key": "min_change_usd", "sol_key": None,
                     "what": f"one trade moving a position by "
                             f"{LARGE_CHANGE_PCT:.0f}% or more, at or over "
                             "its number (blank: any)"},
    # The FOLLOW-UPS: what became of a buy this room was told about, as a
    # reply to that buy's card. Reported with a tracked buy at $338k that
    # went ~12x: "the bot didn't alert about it being 2-3x up even, or the
    # wallet position if wallet sold any, or it took profits, or
    # transferred". The POSITION UPDATES (exit, transfer_out) go wherever
    # the wallet is tracked (owner, 2026-10-10: "send the update where its
    # being tracked as well in form of reply cards") -- a reply to the
    # room's entry card for this position, else a standalone card that
    # clears the exit bar (`clears_position`). The rungs (multiples) go
    # only to a room that got the buy card (`services/tracked_outcomes`).
    "exit": {"label": "Take profit / exit", "usd_key": "min_exit_usd",
             "sol_key": "min_sell_sol",
             "what": "a sell that takes profit, trims at a loss or closes "
                     "the position, read from RayTrack's own ledger of the "
                     "position -- with the share sold and what it realised"},
    "multiples": {"label": "Price multiples after its buy", "usd_key": None,
                  "sol_key": None,
                  "what": "the token reaching 2x, 3x, 5x, 10x and up of its "
                          "price at this wallet's buy, as a reply to the "
                          "buy card"},
    "transfer_out": {"label": "Tokens moved out", "usd_key": None,
                     "sol_key": None, "streamed": "transfers",
                     "what": "the wallet moving a held token to another "
                             "address -- not a sale; offered only while "
                             "RayTrack streams this wallet's transfers"},
    # A token ARRIVING (owner's Track list: "token mints ... airdrops").
    # Classified by `flows.read` on the tracked wallets' own webhook, which
    # carries every transaction type -- so, like a transfer out, offered
    # only while it streams. Valued ONLY at RayTrack's last stored price
    # under 24h old (`app._received`): an inbound token has no trade to
    # size it, and a provider call per dust airdrop would be a bill nobody
    # chose. A token with no stored price is recorded, not alerted.
    "airdrop": {"label": "Airdrops received", "usd_key": "min_airdrop_usd",
                "sol_key": None, "streamed": "transfers",
                "what": "a token one transaction handed to this wallet and "
                        "others at once (likely an airdrop), worth at least "
                        "its number (blank: $10 and up) at RayTrack's last stored price "
                        "under 24h old -- a token with no stored price is "
                        "recorded, not alerted; never trading profit"},
    "mint": {"label": "Token mints", "usd_key": "min_mint_usd",
             "sol_key": None, "streamed": "transfers",
             "what": "tokens minted to this wallet (Helius types the "
                     "transaction as a mint), worth at least its number (blank: $10 and up) at "
                     "RayTrack's last stored price under 24h old -- a token "
                     "with no stored price is recorded, not alerted; not a "
                     "trade"},
}

#: The categories about a token ARRIVING rather than a trade. Opt-in: never
#: in `DEFAULT_ALERTS`, never a follow-up, so a list that never ticked one
#: has it off. Inbound tokens are the commonest spam a tracked wallet gets
#: (a scam airdrop to every active wallet), and a default-on box would page
#: every room for each one that happens to have a price.
INBOUND_KINDS = ("airdrop", "mint")

#: The follow-up categories. An entry saved before they existed was never
#: SHOWN them, so it has them on (`kinds_on`); one saved since has whatever
#: its person ticked.
FOLLOWUP_KINDS = ("exit", "multiples", "transfer_out")

#: The POSITION UPDATES -- take profit, trim at a loss, full exit (the
#: "exit" category) and tokens moved out: what became of a bag RayTrack saw
#: the wallet open. One rule for both, from either trigger (the live
#: webhook in `app.evaluate` / `app._transfer_out`, or the catch-up in
#: `services/tracked_outcomes.position_pass`), judged by `clears_position`.
POSITION_KINDS = ("exit", "transfer_out")

#: What every list saved before the follow-ups existed was offered.
LEGACY_OFFERED = ("buy", "sell", "new_position", "dca", "large_change")

#: What a new Track starts with: every category behind its bar, except the
#: inbound ones (`INBOUND_KINDS`), which somebody must tick.
DEFAULT_ALERTS = [k for k in ALERT_KINDS if k not in INBOUND_KINDS]

#: The USD settings a per-wallet override may name.
USD_KEYS = tuple(dict.fromkeys(k["usd_key"] for k in ALERT_KINDS.values()
                               if k["usd_key"]))


#: A ledger bag at or under this share of what it held before the sell is
#: flat -- selling "everything" routinely leaves a rounding remainder.
EXIT_DUST = 0.001

#: A transfer out of under this share of the bag is dust, not a card.
TRANSFER_MIN_SHARE = 0.05

#: Minutes one room waits, after a sell card for a wallet and token, before
#: the next one about the same pair (`app.evaluate`). Reported (release
#: review): once sells left the buy cooldown nothing limited them, so a
#: wallet unwinding in eight swaps sent eight "TOOK PROFIT · sold 12%" replies
#: to every room in ninety seconds. A FULL EXIT always goes; a buy is never
#: held back by a sell.
SELL_COOLDOWN_MIN = 10


def _num(v) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _is_open(p: dict | None) -> bool:
    """A `positions` row that holds something and was not closed."""
    return bool(p) and _num(p.get("qty")) > 0 and not p.get("closed_ts")


def position_change(side: str, *, qty, usd, held=None, before: dict | None = None,
                    after: dict | None = None, at: int | None = None,
                    ledger_unread: bool = False,
                    recipient: str | None = None,
                    ledger_busy: int | None = None) -> dict:
    """What ONE leg did to the position, read from RayTrack's own ledger:
    the bag just before the leg and just after it, transfers out included
    (`app._ledger_bag`, one read, `positions`-shaped).

    Reported with a tracked wallet that took profit on a ~12x and was never
    told about: "or the wallet position if wallet sold any, or it took
    profits". The sell card read the legacy `db.position`, which forgets a
    buy after seven days (a sell a week later printed "opened before
    tracking") and counted cost in SOL only (a USDC-paid buy had no cost, so
    the whole sale read as profit at +0.0%). The ledger has neither hole.

    Returns {"kind", "share", "realised", "multiple", "cost_known",
    "held_before", "held_after", "after_unread", "opened_ts", "at"}:

    * a buy is "add" when the ledger already held an open bag, else "buy";
    * a sell is "exit" when the bag was open before and is flat after (and
      the chain was READ and does not hold more -- `held` > 0 means part of
      its bag predates what RayTrack saw), "take_profit" / "trim" when part
      of a bag with a known cost went at a profit / a loss, and plain
      "sell" when the cost is unknown -- realised UNKNOWN, never $0.

    `held` is the chain balance after the leg: None when the read FAILED
    (`enrich.holdings`), 0.0 only when the chain said none. Reported
    (release review): a failed read came back 0.0, and a wallet that sold
    the bag RayTrack saw while still holding tokens from before tracking got
    "🚪 FULL EXIT ... Bag closed" -- unknown printed as zero. A flat ledger
    bag with an unread balance is never an exit: it is classified from what
    it realised, flagged `balance_unread`.

    `at` is when the leg happened (chain time): the card measures "held"
    to it, never to when the card is built -- reported (review of the
    position catch-up): a 3-minute flip caught up two hours later read
    "Bag closed · held 2h". `after_unread` is a bag before with no bag after
    (the ledger did not answer for this leg): realised is then unknown
    because of the read, not because no cost is on record.

    `share` is a QUANTITY ratio of the bag sold (None when no bag is known);
    `realised` is what THIS sell realised (after minus before); `multiple`
    is the exit against the average cost of what left the bag:
    (realised + cost out) / cost out -- exact even for a bag that is part
    priced, part not, because the ledger realises only the priced share.
    `backed_share` is that priced share of THIS sale's quantity (cost out /
    average entry / quantity): under 1 the multiple and the realised are
    the priced part's, never the whole proceeds' -- a half-priced bag
    printed "Sold 35% for $805 · 1.0x on $385 cost" ($805 / $385 is 2.1x).

    `ledger_unread` is the ledger's bag read FAILING (`app._ledger_bag`
    returned None): no bag before is then a failed read, never a fact
    about the bag (the sell card says which). `ledger_busy` (the cap) is a
    bag NOT READ on purpose: the pair holds more trades than the live path
    folds (`wallet_ledger.LIVE_BAG_MAX_ROWS`) -- said as that, never as a
    read that failed (the loop-stalls review). An add carries what it added
    to: `cost_before` (the bag's cost on record, None when none) and
    `priced_share_before` (the share of the bag that cost covers: the
    ledger costs only its PRICED part).

    `recipient` is the wallet a buy was DELIVERED to (`flows.destination_
    buy`): never an "add", and no bag-after figures -- the payer's ledger
    bag is the same before and after it (`intel.positions._with_deliveries`),
    so "BUY MORE", "was N before" and an average entry would describe a bag
    this buy never touched (the release review). Carried as `delivered_to`
    so `card_kind` says BUY too.
    """
    qty = _num(qty)
    b_qty = _num((before or {}).get("qty"))
    a_qty = _num((after or {}).get("qty")) if after else None
    held_known = held is not None
    held = _num(held)
    out = {"kind": side, "share": None, "realised": None, "multiple": None,
           "cost_known": False, "cost_out": None, "avg_entry_usd": None,
           "backed_share": None,
           "held_before": b_qty if before else None,
           "held_after": a_qty,
           "after_unread": before is not None and after is None,
           "balance_unread": not held_known,
           "ledger_unread": bool(ledger_unread),
           "ledger_busy": int(ledger_busy) if ledger_busy else None,
           "opened_ts": (before or after or {}).get("opened_ts"),
           "at": int(at) if at else None}
    if side == "buy":
        if recipient:
            out["kind"] = "buy"
            out["delivered_to"] = recipient
            return out
        out["kind"] = "add" if _is_open(before) else "buy"
        if out["kind"] == "add":
            b_cost = _num((before or {}).get("cost_usd"))
            out["cost_before"] = round(b_cost, 2) if b_cost > 0 else None
            out["priced_share_before"] = (
                min(1.0, _num((before or {}).get("priced_qty")) / b_qty)
                if b_qty > 0 else None)
        # The bag AFTER the buy, for the trade card's uPnL and average entry
        # (owner 2026-10-14): its cost, the share of it that cost covers,
        # and the average over that priced part only. A uPnL is printed
        # only for a bag priced whole -- part of it bought unpriced has no
        # cost, and value over a partial cost is not a profit.
        if after and a_qty:
            a_cost = _num(after.get("cost_usd"))
            a_pq = _num(after.get("priced_qty"))
            out["cost_after"] = round(a_cost, 2) if a_cost > 0 else None
            out["priced_share_after"] = min(1.0, a_pq / a_qty)
            out["avg_entry_after"] = (a_cost / a_pq
                                      if a_cost > 0 and a_pq > 0 else None)
        return out
    out["kind"] = "sell"
    if not _is_open(before) or qty <= 0:
        # RayTrack never saw this bag open: no cost, and no share from the
        # ledger. The chain's balance after the trade still sizes the sale.
        if held > 0 and qty > 0:
            out["share"] = qty / (held + qty)
        return out
    flat = after is not None and (a_qty <= b_qty * EXIT_DUST
                                  or bool((after or {}).get("closed_ts")))
    # The chain holding more than dust after a "flat" ledger bag: the wallet
    # sold what RayTrack saw it buy plus some, and still has tokens. None
    # when the balance could not be read: then nobody knows, and a FULL
    # EXIT is a claim this card cannot make.
    chain_holds = (held > max(qty, b_qty) * EXIT_DUST) if held_known else None
    out["ledger_flat"] = flat
    # The chain READ and holds nothing after this sale while the ledger's
    # bag is not flat: the ledger missed part of the bag leaving (or the
    # balance was read after a later sale). The share stays the ledger's (the
    # record and the large-change gate); the card's headline prints NO share
    # and what is KEPT is the chain's to say (`alerts.sell_card`: "SELL" over
    # "Holds none now" -- never "SELL 50%" beside it, the second review).
    out["chain_holds"] = chain_holds
    if flat and chain_holds is False:
        out["share"] = 1.0
    elif held > 0:
        out["share"] = min(1.0, qty / (held + qty))
    else:
        out["share"] = min(1.0, qty / b_qty) if b_qty > 0 else None
    b_cost = _num((before or {}).get("cost_usd"))
    a_cost = _num((after or {}).get("cost_usd"))
    cost_out = b_cost - a_cost
    # What the part that left COST, known even when the sale was not priced
    # (the ledger takes an unpriced sell's cost out too). Owner, 2026-10-10:
    # an exit "realised -$146" on $22 of proceeds is not a small event, so a
    # position update is sized by the larger of this and the proceeds
    # (`position_size`). And the bag's average entry, over the PRICED part
    # of it only, for the card's entry MC.
    if after is not None and b_cost > 0 and cost_out > 0:
        out["cost_out"] = round(cost_out, 2)
    pq = _num((before or {}).get("priced_qty"))
    if b_cost > 0 and pq > 0:
        out["avg_entry_usd"] = b_cost / pq
        # The replay realises `usd x priced_out / qty - avg x priced_out`
        # (intel.positions): the priced quantity that left is the cost out
        # over the average entry. Covers a part-priced bag AND a sale
        # larger than the ledger's bag (its excess is unbacked).
        # Unrounded: a cent of rounding on a $0.55 cost is 1% of the share.
        if out["cost_out"] and qty > 0:
            out["backed_share"] = min(
                1.0, cost_out / out["avg_entry_usd"] / qty)
    if usd is not None and after is not None and b_cost > 0 and cost_out > 0:
        realised = (_num((after or {}).get("realised_usd"))
                    - _num((before or {}).get("realised_usd")))
        # The ledger realises nothing on a sale IT stored unpriced (its SOL
        # price was older than half an hour) even when this card could price
        # it, and the cost still leaves the bag. Not moving at all is that,
        # not a break-even to the cent: unknown, never "$0".
        if abs(realised) > 1e-9:
            out.update(cost_known=True, realised=round(realised, 2),
                       multiple=round((realised + cost_out) / cost_out, 3))
    if flat and chain_holds is False:
        out["kind"] = "exit"
    elif out["realised"] is not None and out["realised"] > 0:
        out["kind"] = "take_profit"
    elif out["realised"] is not None and out["realised"] < 0:
        out["kind"] = "trim"
    return out


#: The sell classifications the "exit" category fires on.
EXIT_CHANGES = ("exit", "take_profit", "trim")


def alert_floor() -> float:
    """The SOL floor under which a tracked leg is dust (`under_floor`)."""
    return min(config.MIN_BUY_SOL, config.MIN_SELL_SOL, 0.1)


def under_floor(sol, usd_quote, floor_sol: float,
                change: dict | None = None) -> bool:
    """Is a leg under the alert floor -- dust no room ever hears about,
    and for which NOTHING is written (`app.evaluate`)? Under `floor_sol`
    SOL and under MIN_LEG_USD in stables (a USDC-paid leg moves no SOL) --
    unless it is a sell taking at least MIN_LEG_USD of COST out of a bag
    the ledger saw open (`change["cost_out"]`). Owner, 2026-10-10: an exit
    at 0.1x on $168 of cost fetched $22, which is under 0.1 SOL once SOL
    is over $220, and the room told of the buy never heard it close.

    ONE rule, both triggers, with the SAME inputs: the live leg's SOL and
    its stablecoin part. The position catch-up stores no SOL figure, so it
    rebuilds them from the stored trade (`tracked_outcomes._floor_inputs`):
    a stable-paid sale's proceeds as `usd_quote`, a SOL-paid one's as SOL
    at the SOL price. Reported (review): it passed the whole proceeds as
    `usd_quote`, so a SOL-paid $15 trim the live path calls dust got a card
    from the catch-up."""
    if float(sol or 0.0) >= floor_sol:
        return False
    if float(usd_quote or 0.0) >= MIN_LEG_USD:
        return False
    cost = (change or {}).get("cost_out")
    return not (cost is not None and float(cost) >= MIN_LEG_USD)


def position_size(proceeds, cost_out) -> float | None:
    """What a position update is measured by: the larger of what the part
    that left fetched (or is worth) and what it COST. None when neither is
    known -- unknown is not a size.

    Owner, 2026-10-10, with an exit "realised -$146" on $168 of cost: its
    $22 of proceeds read as a $22 event and fell under every bar. A bag
    closed at 0.1x is the size of what was put in it."""
    known = [float(v) for v in (proceeds, cost_out) if v is not None]
    return max(known) if known else None


def transfer_share(qty, held, before: dict | None) -> float | None:
    """The share of the bag a transfer out moved, or None when it cannot be
    known. `held` is the chain's balance AFTER the move (None when the read
    failed): qty / (held + qty). Unread, it is known only when the move
    took the WHOLE bag the ledger held (earlier transfers already out of
    it). One rule for the live reply (`app._transfer_out`) and the catch-up
    (`services/tracked_outcomes.position_pass`)."""
    qty = _num(qty)
    if qty <= 0:
        return None
    if held is not None:
        return qty / (_num(held) + qty)
    bag = _num((before or {}).get("qty"))
    return 1.0 if bag > 0 and qty >= bag * (1 - EXIT_DUST) else None


def card_kind(side: str, change: dict | None, fired) -> str:
    """The kind of card ONE room gets for this leg (`data.tracked_alerts`):
    a sell is what the ledger says it was (exit / take_profit / trim /
    sell); a buy is the most specific category that fired for THIS room
    (dca, large_change, new_position), else "add" when the ledger already
    held a bag, else "buy"."""
    ch = change or {}
    if side == "sell":
        k = ch.get("kind")
        return k if k in EXIT_CHANGES else "sell"
    for k in ("dca", "large_change", "new_position"):
        if k in (fired or ()):
            return k
    # A buy delivered to another wallet did not grow the payer's bag: never
    # an "add", whatever the ledger held before (the release review).
    if ch.get("delivered_to"):
        return "buy"
    return "add" if ch.get("kind") == "add" else "buy"


def signals(side: str, *, qty, held, pos: dict | None, usd, sol,
            sol_px=None, change: dict | None = None) -> dict:
    """The categories ONE leg belongs to, each with the size its bar is
    measured against: {kind: {"usd", "sol", "note"}}.

    `held` is the on-chain balance read AFTER the trade; `enrich.holdings`
    answers 0.0 when it could not read, so a buy leaving a balance of 0 is
    an unread balance and no position fact is claimed from it. `pos` is
    `db.position`, which counts the legs streamed in the last week and
    includes this one. `usd` is None for an unpriced leg -- never 0.
    `change` is `position_change(...)` from the ledger: a sell it reads as
    an exit, a take profit or a trim is also the "exit" category, carrying
    the share sold, what it realised and its multiple.
    """
    qty = float(qty or 0.0)
    held = float(held or 0.0)
    pos = pos or {}
    sol = float(sol or 0.0)
    base = {"usd": usd, "sol": sol}
    out: dict = {}
    ch = change or {}
    if side == "buy":
        out["buy"] = {**base, "note": None}
        if held > 0 and qty > 0:
            before = held - qty
            if before <= qty * NEW_POSITION_DUST:
                out["new_position"] = {**base, "note": "new position"}
            else:
                pct = 100.0 * qty / before
                if pct >= LARGE_CHANGE_PCT:
                    out["large_change"] = {**base, "pct": round(pct, 1),
                                           "note": f"position +{pct:.0f}%"}
        n = int(pos.get("buys") or 0)
        if n >= DCA_MIN_BUYS and "new_position" not in out:
            window_sol = float(pos.get("buy_sol") or 0.0)
            total = (window_sol * float(sol_px)
                     if (sol_px and window_sol) else None)
            # A leg paid in stables moved no SOL, so the running view does
            # not hold it; add its own dollars. Still a floor: earlier
            # stable-paid adds are missing from the SOL sum too.
            if not sol and usd is not None:
                total = (total or 0.0) + float(usd)
            out["dca"] = {"usd": total, "sol": window_sol, "buys": n,
                          "note": f"heavy DCA: {_ordinal(n)} buy in "
                                  f"{DCA_WINDOW_DAYS}d"}
        return out
    out["sell"] = {**base, "note": None}
    if ch.get("kind") in EXIT_CHANGES:
        # No header note: the sell card's own headline already says TOOK
        # PROFIT / FULL EXIT / TRIMMED, and saying it twice is the length
        # the owner asked to lose. Sized by `position_size` -- the larger of
        # the proceeds and the cost of what left (owner, 2026-10-10).
        out["exit"] = {"usd": position_size(usd, ch.get("cost_out")),
                       "sol": sol, "proceeds": usd,
                       "cost_out": ch.get("cost_out"),
                       "note": None, "change": ch["kind"],
                       "share": ch.get("share"),
                       "realised": ch.get("realised"),
                       "multiple": ch.get("multiple")}
    if qty > 0:
        pct = None
        if held > 0:
            pct = 100.0 * qty / (held + qty)
        elif ch.get("share") is not None:
            # The ledger's own bag, when the balance read said nothing.
            pct = 100.0 * float(ch["share"])
        elif (float(pos.get("buy_qty") or 0) > 0
              and float(pos.get("held_qty") or 0)
              <= float(pos.get("buy_qty") or 0) * 0.001):
            # The balance read says nothing, and the position RayTrack watched
            # it open is flat: that much is known, and only that much.
            pct = 100.0
        if pct is not None and pct >= LARGE_CHANGE_PCT:
            # The sell card's headline already says the share when the
            # ledger knows it ("SOLD 60%"); the header does not repeat it.
            out["large_change"] = {
                **base, "pct": -round(pct, 1),
                "note": (None if ch.get("share") is not None
                         else f"sold {pct:.0f}% of the position")}
    return out


def legacy_alerts(chat_id) -> list[str]:
    """What an entry saved before categories existed alerts on: its buys,
    and its sells where this chat switched sells on -- exactly as before."""
    out = ["buy"]
    if setting(chat_id, "alert_a_sells"):
        out.append("sell")
    return out


def kinds_on(chat_id, alerts_on, offered=None) -> list[str]:
    """The categories this entry alerts on.

    `alerts_on` None is a list from before categories (`legacy_alerts`).
    The follow-ups (`FOLLOWUP_KINDS`) are ON for any entry that was never
    SHOWN them -- `offered` is what its person saw when they last chose,
    and an entry with none saw `LEGACY_OFFERED` -- and otherwise exactly
    what was ticked. So a box somebody unticked stays off, and a category
    added after they chose does not read as one they declined.

    CHANGED on purpose (owner, 2026-10-10: "there was no alert sent about
    position update when this wallet exited, or tp'd etc. only was on
    dashboard, send the update where its being tracked as well"). `exit`
    was defaulted on only where sells were on -- a release review had a
    sells-off room paged TOOK PROFIT at $100 -- so a legacy list with sells
    off never heard its wallet close a bag it was told about. A position
    update is now on wherever the wallet is tracked, unless its person was
    SHOWN the box and left it unticked; `clears_position` sizes it."""
    on = legacy_alerts(chat_id) if alerts_on is None else list(alerts_on)
    if alerts_on is None:
        seen = set()
    elif offered is not None:
        seen = set(offered)
    else:
        seen = set(LEGACY_OFFERED)
    on += [k for k in FOLLOWUP_KINDS if k not in seen and k not in on]
    return [k for k in on if k in ALERT_KINDS]


def defaulted(kind: str, alerts_on) -> bool:
    """Is `kind` on for this entry only because `kinds_on` switched a
    follow-up on unasked (nobody ticked it)? A defaulted EXIT standing
    alone (no entry card in the room) answers to an explicit sell bar the
    entry chose (`_exit_bar_kind`)."""
    return kind in FOLLOWUP_KINDS and kind not in (alerts_on or [])


def _exit_bar_kind(chat_id, wallet_bars: dict | None) -> str:
    """The bar a DEFAULTED exit is measured against when it stands alone
    (no entry card in the room; `clears_position`). Its own when somebody
    set one (the wallet's or the room's `min_exit_usd`); else an explicit
    SELL bar this wallet or room chose -- reported (release review): a room
    with a $5,000 sell bar was paged at $100 for every take profit, because
    the defaulted exit read only the exit default; else the exit default."""
    own = overrides(chat_id)
    mine = wallet_bars or {}
    if mine.get("min_exit_usd") is not None or "min_exit_usd" in own:
        return "exit"
    if (mine.get("min_sell_usd") is not None or "min_sell_usd" in own
            or "min_sell_sol" in own):
        return "sell"
    return "exit"


def clears(chat_id, kind: str, sig: dict, wallet_bars: dict | None = None,
           side: str = "buy", custom: bool = False) -> bool:
    """Does this category's size clear its bar for this recipient?

    `custom` -- the category was TICKED on this wallet's own list (owner,
    2026-10-21: "make it tick dependent. If I tick the box it does as
    directed ... Remove the lower cap ... It should be all custom"): the
    wallet's own number is the ONLY bar, and a blank box is every size (the
    dust floor, `under_floor`, still keeps 0.1 SOL swaps out). No room bar
    and no default stands between a tick and its alert.

    Otherwise (a list from before categories, a follow-up nobody ticked),
    in order: the wallet's own USD bar, this room's USD bar, this room's
    explicit SOL bar (somebody chose it), the USD default. An UNPRICED leg is
    never measured as $0: it falls back to the SOL bar on the SOL it moved,
    and a leg with neither a price nor any SOL cannot be shown to matter.
    """
    spec = ALERT_KINDS[kind]
    usd_key = spec["usd_key"]
    if usd_key is None:
        # A follow-up with no size bar (a price rung, a transfer): its own
        # rule decided it matters, and dollars are not that rule.
        return True
    sol_key = spec["sol_key"] or ("min_sell_sol" if side == "sell"
                                  else "min_buy_sol")
    own = overrides(chat_id)
    usd = sig.get("usd")
    sol = float(sig.get("sol") or 0.0)
    mine = (wallet_bars or {}).get(usd_key)
    if custom:
        if mine is None or float(mine) <= 0:
            return True
        if usd is not None:
            return float(usd) >= float(mine)
        # An unpriced leg against a typed dollar bar: still never $0 -- the
        # SOL bar on the SOL it moved, below, exactly as before.
    if usd is not None:
        if mine is not None:
            return float(usd) >= float(mine)
        if usd_key in own:
            return float(usd) >= float(own[usd_key])
        if sol_key in own and sol > 0:
            return sol >= float(own[sol_key])
        return float(usd) >= float(setting(chat_id, usd_key))
    return sol > 0 and sol >= float(setting(chat_id, sol_key))


def _explicit_exit_bar(chat_id, wallet_bars: dict | None) -> bool:
    """Did somebody SET an exit bar -- this wallet's or this room's own
    `min_exit_usd` -- rather than leave the default?"""
    return ((wallet_bars or {}).get("min_exit_usd") is not None
            or "min_exit_usd" in overrides(chat_id))


def clears_position(chat_id, kind: str, sig: dict,
                    wallet_bars: dict | None = None, alerts_on=None,
                    entry_card: bool = False, side: str = "sell",
                    custom: bool = False) -> bool:
    """Does a POSITION UPDATE (`POSITION_KINDS`) reach this room?

    Owner, 2026-10-10: "there was no alert sent about position update when
    this wallet exited, or tp'd etc. ... send the update where its being
    tracked as well in form of reply cards". The screenshot: an exit at
    0.1x realised -$146 on $168 of cost, for $22 of proceeds -- under every
    dollar bar there is.

    * The room got THIS position's entry card (`entry_card`): the story it
      was told is finishing, and no dollar bar holds it back -- except an
      exit bar somebody explicitly SET (the wallet's or the room's
      `min_exit_usd`), which still holds an exit back.
    * It did not: a standalone card, measured against the exit bar (a
      defaulted exit against an explicit sell bar the entry chose, as
      before) by `sig["usd"]` -- `position_size`, the larger of the cost
      of what left and its proceeds / value. Unknown is not a size.
    * TICKED on this wallet's list (`custom`, 2026-10-21): the wallet's own
      exit number is the only bar, reply or standalone; blank is every size."""
    if custom:
        mine = (wallet_bars or {}).get("min_exit_usd")
        if kind != "exit" or mine is None or float(mine) <= 0:
            return True
        return clears(chat_id, "exit", sig, wallet_bars, side, custom=True)
    explicit = _explicit_exit_bar(chat_id, wallet_bars)
    if entry_card and (kind != "exit" or not explicit):
        return True
    bar = "exit"
    if not entry_card and kind == "exit" and defaulted(kind, alerts_on):
        bar = _exit_bar_kind(chat_id, wallet_bars)
    return clears(chat_id, bar, sig, wallet_bars, side)


def significant(chat_id, sigs: dict, alerts_on, wallet_bars: dict | None = None,
                side: str = "buy", offered=None,
                entry_card: bool = False) -> tuple[list[str], str]:
    """(categories that fire for this recipient, why none did).

    `alerts_on` None is a list from before categories (`legacy_alerts`). A
    category nobody ticked never fires, whatever its size; a follow-up
    nobody was shown is on (`kinds_on`). A position update is judged by
    `clears_position`, which needs to know whether this room got this
    position's entry card (`entry_card`, read by `alerts.deliver`)."""
    on = kinds_on(chat_id, alerts_on, offered)
    wanted = [k for k in sigs if k in on and k in ALERT_KINDS]
    if not wanted:
        return [], "not a category this wallet alerts on"
    # TICKED = as directed: the wallet's own number or no bar at all -- for
    # a box its person was SHOWN and ticked (`offered`: the Track modal
    # stores what it showed). A list from before categories, an /add that
    # saved the defaults nobody saw, or a follow-up nobody was shown keeps
    # the room's bars and the defaults (review, 2026-10-21).
    ticked = set(alerts_on or []) & set(offered or [])
    fired = [k for k in wanted
             if (clears_position(chat_id, k, sigs[k], wallet_bars, alerts_on,
                                 entry_card, side, custom=k in ticked)
                 if k in POSITION_KINDS
                 else clears(chat_id, k, sigs[k], wallet_bars, side,
                             custom=k in ticked))]
    if not fired:
        return [], "below this chat's threshold"
    return fired, ""
