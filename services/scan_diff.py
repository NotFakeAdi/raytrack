"""What changed since the last time THIS ROOM scanned THIS TOKEN.

A scan answers "what is here now". Run twice, the interesting answer is the
other one -- who arrived, who doubled down, who left -- and until now the
second scan looked exactly like the first with different numbers, leaving the
reader to diff two cards by eye.

Three rules shape the whole module.

**Scoped by chat.** The key is (chat_id, chain, token). Two rooms watching the
same contract have looked at it at different times, and "changed since the last
scan" means nothing if the last scan was somebody else's.

**A difference is not a change.** Every holder moves a little between two reads
-- dust, rounding, one small trade -- and a diff that reports all of it is a
wall of noise that trains people to skip the section. `THRESHOLDS` is what
separates the two, and it takes BOTH a relative and an absolute test because
neither works alone: 25% of a $40 position is $10 and worth nobody's attention,
while 5% of a $2M position is $100k and worth everyone's.

**Nothing here can fail a scan.** Every entry point is wrapped and returns an
empty diff. The scan card has always rendered without this and still must --
persistence is a side effect of scanning, never a precondition.
"""
from __future__ import annotations
from audit.redact import redact

import time

try:
    from data import engine
    from data import repo as _repo
    from data import store as datastore
    from data.models import norm_address
except Exception:                                   # pragma: no cover
    engine = datastore = _repo = None

    def norm_address(chain, address):               # pragma: no cover
        return address

# What counts as worth telling somebody about.
#
# Both tests must pass for a position move: the percentage stops a large
# wallet's routine trimming filling the card, and the dollar floor stops a tiny
# holder's dust doubling and being reported as "+400%". Chosen against real
# scan output rather than picked for roundness -- a $25 floor is under one
# ordinary Solana buy, and 25% is well outside the drift two reads apart show.
THRESHOLDS = {
    "position_pct": 25.0,      # relative move in a position, either direction
    "position_usd": 25.0,      # ...and it must also clear this in dollars
    "new_usd": 25.0,           # a newly-notable wallet worth mentioning
    "exit_usd": 25.0,          # a position that left the scanned holders
    "worth_usd": 10_000.0,     # a wallet crossing into whale territory
    "min_seconds": 60,         # two scans closer together than this are one
}

# How many snapshots to keep per (chat, chain, token). Enough for a dashboard
# history view, bounded so the table cannot grow without limit -- the one
# retention policy in this schema besides raw api_usage.
SCAN_HISTORY_KEEP = 20


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


def _safe(default):
    def wrap(fn):
        import functools

        @functools.wraps(fn)
        def inner(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                print(f"[scan_diff.{fn.__name__}]", type(e).__name__, redact(e)[:120])
                return default() if callable(default) else default
        return inner
    return wrap


# --------------------------------------------------------------- capturing --

def _holders(result: dict) -> list[dict]:
    """The comparable slice of a scan result.

    Deliberately narrow. The full result carries trade histories, labels,
    excluded accounts and a market block, and none of it is compared -- storing
    it would put a megabyte per scan into the database for fields nothing
    reads.
    """
    out = []
    for h in (result.get("holders") or []):
        owner = h.get("owner") or h.get("address")
        if not owner:
            continue
        # THE KEYS A SCAN ACTUALLY WRITES. This read `usd`/`valueUsd`,
        # `scores` and `tradeCount` -- none of which `scan.one()` or
        # `scan_evm.one()` puts on a holder row -- so in production every
        # position was None, "Added to"/"Reduced" never fired, "New" had no
        # dollar figure and every notable "Gone" read "was unpriced". The
        # tests seeded `usd` by hand and passed. Each key still falls back to
        # its own stored name, so normalising twice stays normalising once.
        trades = h.get("tradeCount")
        if trades is None:
            trades = h.get("trades")
        if trades is None and h.get("buys") is not None \
                and h.get("sells") is not None:
            trades = h["buys"] + h["sells"]
        if h.get("historyPartial"):
            # A count read from part of the history is a floor, and "0 → 3
            # trades" between a partial read and a full one is the read
            # changing, not the wallet starting to trade.
            trades = None
        out.append({
            "owner": owner,
            "usd": next((v for v in (h.get("usd"), h.get("valueUsd"),
                                     h.get("positionUsd")) if v is not None),
                        None),
            # The balance itself, so a move is decided from what the wallet
            # DID (tokens in or out), never from dollars that also move with
            # the price.
            "qty": h.get("uiAmount") if h.get("uiAmount") is not None
                   else h.get("qty"),
            # IDEMPOTENT, AND IT HAD TO BE. `capture()` normalises a
            # scan's holders through here and STORES the result; then
            # `scan_detail` feeds those stored rows back through
            # `compare()`, which normalises them again -- and the
            # second pass looked for `pctCirculating` and `worthUsd`,
            # which a normalised row does not have. So `pct` and
            # `worth` came back None for every stored holder, and the
            # "Worth up" change could never fire on a scan diff.
            #
            # Each now falls back to its OWN output key, so normalising
            # twice is the same as normalising once.
            "pct": h.get("pctCirculating") if h.get("pctCirculating") is not None
                   else h.get("pct"),
            "notable": bool(h.get("notable")),
            "labels": sorted(h.get("labels") or []),
            # `usdTotal` only where it was read: a scan row carries it as 0
            # beside `usdKnown: False`, and "worth $0 → $15k" between a failed
            # read and a good one is a claim about a lookup, not the wallet.
            "worth": next((v for v in (h.get("worthUsd"),
                                       h.get("usdTotal")
                                       if h.get("usdKnown") is not False else None,
                                       h.get("worth")) if v is not None), None),
            # No `scores`: nothing on a scan row is a score this could diff,
            # and `rating.score` is a ranking that claims a precision it does
            # not have (audit/rating.py) -- "score 41 → 52" would be noise
            # dressed as a finding.
            "trades": trades,
        })
    return out


@_safe(None)
def capture(result: dict, *, chat_id, chain: str, token: str,
            telegram_id: int | None = None) -> int | None:
    """Store this scan so the NEXT one has something to compare against."""
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    if _repo is not None:
        chain = _repo.filed(chain, token, "scan_diff.capture")
    if not _ready() or not result:
        return None
    m = result.get("market") or {}
    s = result.get("stats") or {}
    row_id = engine.returning_id(
        "INSERT INTO scan_snapshots(chat_id,chain,token,telegram_id,ts,"
        "mcap_usd,liquidity_usd,volume24h_usd,price_usd,holder_count,scanned,"
        "notable,notable_pct,holders,summary) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(chat_id), chain, norm_address(chain, token), telegram_id,
         int(time.time()),
         m.get("marketCap") or m.get("fdv"), m.get("liquidityUsd"),
         m.get("volume24h"), m.get("priceUsd"),
         s.get("uniqueOwners"), s.get("scanned"), s.get("notable"),
         s.get("notablePct"),
         engine.encode(_holders(result)),
         engine.encode({"symbol": (result.get("token") or {}).get("symbol"),
                        "topNPct": s.get("topNPct"),
                        "flaggedPct": s.get("flaggedPct"),
                        # Whether holder_count is a floor (a paging cap, or
                        # an EVM explorer with no count). Two floors differ
                        # by where the cap fell, not by who arrived.
                        "ownersCapped": s.get("ownersCapped")})))
    _prune(chat_id, chain, token)
    return row_id


@_safe(None)
def _prune(chat_id, chain: str, token: str) -> None:
    """Keep the most recent SCAN_HISTORY_KEEP for this key and drop the rest.

    Written as "delete the ids not in the newest N" rather than OFFSET, because
    LIMIT/OFFSET inside DELETE is spelled differently on the two backends and
    this has to run on both.
    """
    keep = engine.query(
        "SELECT id FROM scan_snapshots WHERE chat_id=? AND chain=? AND token=? "
        "ORDER BY ts DESC LIMIT ?",
        (str(chat_id), chain, norm_address(chain, token), SCAN_HISTORY_KEEP))
    if len(keep) < SCAN_HISTORY_KEEP:
        return
    ids = [r["id"] for r in keep]
    marks = ",".join("?" for _ in ids)
    engine.execute(
        f"DELETE FROM scan_snapshots WHERE chat_id=? AND chain=? AND token=? "
        f"AND id NOT IN ({marks})",
        (str(chat_id), chain, norm_address(chain, token), *ids), write=True)


@_safe(None)
def previous(chat_id, chain: str, token: str, *, before: int | None = None) -> dict | None:
    """The last snapshot this room took of this token."""
    if not _ready():
        return None
    args = [str(chat_id), chain, norm_address(chain, token)]
    clause = ""
    if before:
        clause = " AND ts < ?"
        args.append(int(before))
    row = engine.one(
        f"SELECT * FROM scan_snapshots WHERE chat_id=? AND chain=? AND token=?"
        f"{clause} ORDER BY ts DESC LIMIT 1", tuple(args))
    if row:
        row["holders"] = engine.decode(row.get("holders")) or []
        row["summary"] = engine.decode(row.get("summary")) or {}
    return row


@_safe(lambda: {"available": False, "reason": "history unavailable"})
def history(chat_id, chain: str, token: str, limit: int = 10) -> dict:
    """Every stored scan of this token by this room, newest first."""
    if not _ready():
        return {"available": False, "reason": "no durable store", "scans": []}
    rows = engine.query(
        "SELECT id, ts, mcap_usd, liquidity_usd, volume24h_usd, price_usd, "
        "holder_count, scanned, notable, notable_pct FROM scan_snapshots "
        "WHERE chat_id=? AND chain=? AND token=? ORDER BY ts DESC LIMIT ?",
        (str(chat_id), chain, norm_address(chain, token), limit))
    return {"available": True, "scans": rows, "kept": SCAN_HISTORY_KEEP}


# ---------------------------------------------------------------- diffing --

def _moved(now_qty, then_qty, price) -> tuple[bool, float | None]:
    """Did a position move enough to be worth a line? Relative AND absolute.

    Either test alone is wrong in a way that shows up immediately on real
    tokens: percentage alone reports a $12 dust position tripling, and dollars
    alone reports a whale trimming 2% of a large bag as though something
    happened.

    Decided from the QUANTITY, never from the dollar value. A position's
    dollars are balance x price, so a token up 30% between two scans would
    have marked every bag over $25 "Added to" -- a claim that the wallet
    acted when only the chart moved. The share is the token change; the
    dollar floor is that change priced now. Either balance unread, or no
    price to size the change with, is no move: unknown, never a change.
    Returns (moved, quantity change in %).
    """
    if now_qty is None or then_qty is None or not price:
        return False, None
    delta = now_qty - then_qty
    if not delta or abs(delta) * price < THRESHOLDS["position_usd"]:
        return False, None
    if not then_qty:
        return True, None
    pct = 100.0 * delta / then_qty
    return abs(pct) >= THRESHOLDS["position_pct"], pct


@_safe(lambda: {"available": False, "reason": "diff unavailable", "changes": []})
def compare(result: dict, prev: dict | None,
            *, at: int | None = None) -> dict:
    """What is different between this scan and the previous one.

    Returns categories rather than a flat list, because the reader's question
    is "did anyone new arrive" or "did anyone leave", not "list every delta".
    """
    if not prev:
        return {"available": False,
                "reason": "this is the first scan of this token in this chat, "
                          "so there is nothing to compare it against",
                "changes": [], "counts": {}}

    # THE GAP BETWEEN THE TWO SCANS, not between the older one and NOW.
    #
    # `now - prev.ts` is right for a live scan, because the scan being
    # compared IS happening now. It is wrong for two STORED scans, which is
    # what `query_service.scan_detail` compares: the gap grows every second
    # the page is not opened, so a pair taken forty seconds apart was "too
    # close together" on the day and a valid comparison the next morning --
    # the same two rows, two verdicts, depending on when somebody looked.
    #
    # `at` is the current scan's own time where the caller knows it. The
    # live path passes none and `now` is correct there.
    gap = int(at or time.time()) - int(prev.get("ts") or 0)
    if gap < THRESHOLDS["min_seconds"]:
        # Two scans a few seconds apart are one scan. Everything that moved is
        # the market moving, not anybody deciding anything.
        return {"available": False,
                "reason": f"the two scans are {gap}s apart — too close "
                          f"together to tell a change from noise",
                "changes": [], "counts": {}, "since": prev.get("ts")}

    now = {h["owner"]: h for h in _holders(result)}
    then = {h["owner"]: h for h in (prev.get("holders") or [])}

    changes: list[dict] = []
    spot = (result.get("market") or {}).get("priceUsd")

    def add(kind, owner, **kw):
        changes.append({"kind": kind, "owner": owner, **kw})

    for owner, cur in now.items():
        old = then.get(owner)
        if old is None:
            # New to the scan. Only worth a line if it is notable or holds
            # something -- fifty new dust accounts is not news.
            usd = cur.get("usd")
            if cur.get("notable") or (usd or 0) >= THRESHOLDS["new_usd"]:
                # `worth` rides along so a "whale" label is printed beside
                # the money it claims, never beside the position alone.
                add("new", owner, usd=usd, pct=cur.get("pct"),
                    labels=cur.get("labels"), notable=cur.get("notable"),
                    worth=cur.get("worth"))
            continue

        # The price to size a quantity change with: this scan's, else the
        # holder's own (its dollars over its balance, the same multiplication
        # read backwards).
        price = spot
        if not price and cur.get("usd") and cur.get("qty"):
            price = cur["usd"] / cur["qty"]
        big, qty_pct = _moved(cur.get("qty"), old.get("qty"), price)
        if big:
            # `pct` stays the DOLLAR change, beside the dollar arrow it
            # describes (the dashboard prints them together); `qty_pct` is
            # what the wallet did, and what decided the line.
            add("upsized" if cur["qty"] > old["qty"] else "reduced",
                owner, usd=cur.get("usd"), was=old.get("usd"),
                pct=_pct_change(cur.get("usd"), old.get("usd")),
                qty_pct=None if qty_pct is None else round(qty_pct, 1),
                labels=cur.get("labels"))

        # Newly notable, without having moved enough to be "upsized".
        if cur.get("notable") and not old.get("notable"):
            add("now_notable", owner, usd=cur.get("usd"),
                labels=cur.get("labels"))

        # A wallet that crossed into whale territory since last time.
        # A stored worth of exactly 0 is a snapshot written before `usdKnown`
        # was honoured (an unread wallet stored as $0), not a wallet worth
        # nothing that holds a top position: unknown, so never "worth up".
        cw, ow = cur.get("worth"), old.get("worth")
        if cw is not None and ow and cw - ow >= THRESHOLDS["worth_usd"]:
            add("worth_up", owner, worth=cw, was=ow)

        # Labels gained. "smart money" appearing is the interesting one, and it
        # is reported as a label change rather than as a claim about the wallet.
        gained = sorted(set(cur.get("labels") or []) - set(old.get("labels") or []))
        if gained:
            add("labelled", owner, labels=gained, usd=cur.get("usd"),
                worth=cur.get("worth"))

        # Trading that started where there was none -- exactly that, because
        # the card heads it "Started trading": a wallet going from 3 trades
        # to 5 did not start anything.
        ct, ot = cur.get("trades"), old.get("trades")
        if ct is not None and ot == 0 and ct > 0:
            add("active", owner, trades=ct, was=ot)

    for owner, old in then.items():
        if owner in now:
            continue
        usd = old.get("usd")
        if old.get("notable") or (usd or 0) >= THRESHOLDS["exit_usd"]:
            add("gone", owner, was=usd, labels=old.get("labels"))

    counts: dict[str, int] = {}
    for c in changes:
        counts[c["kind"]] = counts.get(c["kind"], 0) + 1

    m = result.get("market") or {}
    # Holder counts compared only when BOTH are exact. A Solana scan pages
    # at most 30,000 accounts and an EVM explorer with no count falls back to
    # the rows it listed, so either side may be a floor -- and "+412
    # holders" between two floors is where the cap fell, not who arrived.
    # A snapshot stored before the flag existed says nothing either way,
    # which is unknown, not exact.
    exact = ((result.get("stats") or {}).get("ownersCapped") is False
             and (prev.get("summary") or {}).get("ownersCapped") is False)
    return {
        "available": True,
        "since": prev.get("ts"),
        "gap_seconds": gap,
        "changes": changes,
        "counts": counts,
        # The token's own movement between the two reads, so a reader can tell
        # a wallet doubling down from a wallet's position rising because the
        # price did. Left as None when either read is missing, never as 0.
        "market": {
            "mcap_now": m.get("marketCap") or m.get("fdv"),
            "mcap_then": prev.get("mcap_usd"),
            "mcap_pct": _pct_change(m.get("marketCap") or m.get("fdv"),
                                    prev.get("mcap_usd")),
            "liquidity_now": m.get("liquidityUsd"),
            "liquidity_then": prev.get("liquidity_usd"),
            "liquidity_pct": _pct_change(m.get("liquidityUsd"),
                                         prev.get("liquidity_usd")),
            "holders_now": ((result.get("stats") or {}).get("uniqueOwners")
                            if exact else None),
            "holders_then": prev.get("holder_count") if exact else None,
        },
        "thresholds": dict(THRESHOLDS),
        "note": "a position that moved less than "
                f"{THRESHOLDS['position_pct']:.0f}% or "
                f"${THRESHOLDS['position_usd']:.0f} is not reported — two "
                "reads always differ a little, and reporting all of it is "
                "noise",
    }


def _pct_change(now, then) -> float | None:
    if now is None or then is None or not then:
        return None
    return round(100.0 * (now - then) / then, 1)


@_safe(lambda: {"available": False, "changes": []})
def for_scan(result: dict, *, chat_id, chain: str, token: str,
             telegram_id: int | None = None) -> dict:
    """Compare, then capture. One call for the scan path.

    Order matters: the comparison reads the PREVIOUS snapshot, so capturing
    first would diff this scan against itself and report nothing, every time.
    That is a silent failure -- the section renders, says "no changes", and is
    wrong rather than absent.
    """
    prev = previous(chat_id, chain, token)
    diff = compare(result, prev)
    capture(result, chat_id=chat_id, chain=chain, token=token,
            telegram_id=telegram_id)
    return diff
