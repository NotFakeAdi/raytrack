"""What the wallet-first engine says out loud.

Specification sections 29, 31, 75, 76, 77, 78 and 80. The producers for the
categories declared in `ops/contract.py`.

WHICH CATEGORIES, AND WHY NOT ALL OF THEM. `docs/ALERT_OWNERSHIP.md` names
one real overlap: `TRACKED_WALLET_BUY` and `WHALE_BUY` can describe the same
trade, and section 31 forbids two routes delivering one alert. That question
is not settled by a producer, it is settled by a parity test on real
traffic -- so `TRACKED_WALLET_BUY` stays DECLARED and silent, and the six
categories with NO legacy equivalent are wired here.

That is the safest of the three resolutions the ownership document offers:
disjoint by construction. Nothing here can duplicate a legacy card because
nothing legacy produces any of these.

EVERY CARD IS SELF-CONTAINED (section 75). What happened, the market state,
the wallet's record, why it matters, and the context that changes its
meaning. Unknowns appear only where material, and a failed lookup is never
printed as a finding.

IT NEVER RAISES. It is called from a worker that has already done the
useful work; an exception here would cost the pass to save a message.
"""
from __future__ import annotations

import time

from data import universe as U
from ops import contract as c, delivery as DEL

#: A milestone is announced ONCE (section 80). The watch row carries the
#: highest one reached, so "has this already been said" is a stored fact
#: rather than a memory this module has to keep.
#: A token needs at least this many tracked wallets to be a crowd.
CROWD = 2


def _now() -> int:
    return int(time.time())


def _usd(v) -> str:
    if v is None:
        return "unknown"
    v = float(v)
    for cut, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= cut:
            return f"${v / cut:,.1f}{suf}"
    return f"${v:,.0f}"


def _name(w: dict) -> str:
    return w.get("symbol") or (w.get("token") or "")[:12]


async def multiple_wallets(watch: dict) -> dict:
    """Section 76: ONE card for a token several tracked wallets are in.

    Not one per wallet. Five buys is five deliveries only if nobody decided
    what the operator actually wants to know, which is that five wallets
    they chose are in the same thing and how much they put in.

    The count is in `event`, so the delivery ledger coalesces a sixth wallet
    into the same group rather than starting a new conversation.
    """
    n = watch.get("tracked_wallets") or 0
    if n < CROWD:
        return {"state": "SKIPPED", "why": f"{n} wallet(s), not a crowd"}
    name = _name(watch)
    base, latest = watch.get("first_mc"), watch.get("latest_mc")
    mult = f"{latest / base:.1f}x" if (base and latest and base > 0) else None
    lines = [f"<b>MULTIPLE TRACKED WALLETS</b> — {name}",
             "",
             f"<b>{n}</b> tracked wallets · "
             f"{_usd(watch.get('tracked_capital_usd'))} in total"]
    if base:
        lines.append(f"First seen at {_usd(base)}"
                     + (f", now {_usd(latest)} ({mult})" if mult else ""))
    wallets = U.watch_wallets(watch.get("chain"), watch.get("token"))[:6]
    for w in wallets:
        lines.append(f"· <code>{(w.get('wallet') or '')[:10]}…</code> "
                     f"{_usd(w.get('first_buy_usd'))} at "
                     f"{_usd(w.get('first_buy_mc'))}")
    ctx = _context(wallets)
    if ctx:
        lines += ["", f"<i>{ctx}</i>"]
    return await DEL.dispatch(
        c.MULTIPLE_WALLET_BUY, chain=watch.get("chain"),
        subject=watch.get("token"), event=f"multi:{watch.get('token')}:{n}",
        text="\n".join(lines),
        meta={"wallets": n, "capital": watch.get("tracked_capital_usd")})


def _context(wallets: list) -> str:
    """Section 11's judges, counted. Silent when there is nothing to say."""
    from data import engine
    counts: dict = {}
    for w in wallets or []:
        for t in engine.decode(w.get("tags")) or []:
            counts[t] = counts.get(t, 0) + 1
    if not counts:
        return ""
    return "also " + ", ".join(f"{v} {k.replace('_', ' ')}"
                               for k, v in sorted(counts.items()))


async def milestone(watch: dict, reached: str) -> dict:
    """Section 77. Once per milestone -- the watch row is the memory."""
    name = _name(watch)
    base, latest = watch.get("first_mc"), watch.get("latest_mc")
    lines = [f"<b>[{reached.upper()} MILESTONE]</b> — {name}", ""]
    if base:
        lines.append(f"Tracked from {_usd(base)} → {_usd(latest)}")
    lines.append(f"{watch.get('tracked_wallets') or 0} tracked wallet(s) in it")
    if watch.get("first_tracked_wallet"):
        lines.append(f"First in: "
                     f"<code>{watch['first_tracked_wallet'][:10]}…</code>")
    if watch.get("first_tracked_buy_ts"):
        hrs = max(0, (_now() - int(watch["first_tracked_buy_ts"])) // 3600)
        lines.append(f"Watched for {hrs}h")
    cat = c.WINNER_DISCOVERED if reached in ("10x", "20x") else c.TOKEN_MILESTONE
    return await DEL.dispatch(
        cat, chain=watch.get("chain"), subject=watch.get("token"),
        # The milestone is IN the event key, so 5x and 10x are different
        # conversations and neither can coalesce the other away.
        event=f"milestone:{watch.get('token')}:{reached}",
        text="\n".join(lines), meta={"milestone": reached})


async def candidate(row: dict) -> dict:
    """Section 78: a wallet the system found, with why.

    The evidence IS the card. A candidate with no reason to look at it is
    noise with provenance attached, which is the thing section 22 refuses.
    """
    addr = row.get("address") or ""
    lines = [f"<b>NEW WALLET CANDIDATE</b>", "",
             f"<code>{addr}</code>",
             f"Why: {row.get('found_reason') or 'proposed'}"]
    if row.get("early_entries"):
        lines.append(f"Early in {row['early_entries']} winner(s)")
    if row.get("win_rate") is not None:
        lines.append(f"Win rate {float(row['win_rate']) * 100:.0f}% "
                     f"over a sample of {row.get('sample') or 0}")
    else:
        # Unknown, said once, because a blank line reads as zero.
        lines.append(f"Win rate not yet measured "
                     f"(sample {row.get('sample') or 0})")
    if row.get("trader_type") and row["trader_type"] != "UNKNOWN":
        lines.append(f"Looks like: {row['trader_type'].replace('_', ' ').lower()}")
    lines += ["", "<i>Proposed, not tracked. Promote it to start "
                  "following.</i>"]
    return await DEL.dispatch(
        c.NEW_WALLET_CANDIDATE, chain=row.get("chain"), subject=addr,
        event=f"candidate:{addr}", text="\n".join(lines),
        meta={"sample": row.get("sample")})


async def lifecycle(chain: str, address: str, to_status: str,
                    why: str, evidence: dict | None = None) -> dict:
    """Promotion and retirement, once each (section 80)."""
    cat = (c.WALLET_PROMOTED if to_status == U.PROMOTED
           else c.WALLET_RETIRED if to_status == U.RETIRED else None)
    if cat is None:
        return {"state": "SKIPPED", "why": f"{to_status} is not announced"}
    verb = "PROMOTED" if cat == c.WALLET_PROMOTED else "RETIRED"
    lines = [f"<b>WALLET {verb}</b>", "", f"<code>{address}</code>",
             f"Why: {why or 'criteria met'}"]
    for k in ("sample", "winners", "hits_2x"):
        if (evidence or {}).get(k) is not None:
            lines.append(f"{k.replace('_', ' ')}: {evidence[k]}")
    if cat == c.WALLET_RETIRED:
        lines += ["", "<i>Kept and searchable. It can be restored.</i>"]
    return await DEL.dispatch(
        cat, chain=chain, subject=address,
        event=f"lifecycle:{address}:{to_status}", text="\n".join(lines),
        meta=evidence or {})


async def early_buyers(chain: str, token: str, found: int,
                       complete: bool) -> dict:
    """Section 21's result, with its own limits attached."""
    lines = [f"<b>EARLY BUYERS FOUND</b> — <code>{token[:12]}…</code>", "",
             f"{found} buyer(s) recovered from stored trades"]
    if not complete:
        # The honest half. "The first fifty" from our own table is a
        # different claim from the same phrase after a full chain read.
        lines.append("<i>From what RayTrack already had — not a full "
                     "chain read, so this is a floor, not the whole list.</i>")
    return await DEL.dispatch(
        c.EARLY_BUYER_DISCOVERED, chain=chain, subject=token,
        event=f"buyers:{token}", text="\n".join(lines),
        meta={"found": found, "complete": complete})


async def announce_pass(result: dict) -> dict:
    """Everything one worker pass earned, in the order it happened.

    Called by the worker. Returns counts so a pass that sent nothing and a
    pass that did not run stay distinguishable.
    """
    out = {"multi": 0, "milestones": 0, "candidates": 0, "sent": 0}
    try:
        for w in U.watches(status="open", limit=200):
            if (w.get("tracked_wallets") or 0) >= CROWD:
                r = await multiple_wallets(w)
                out["multi"] += 1
                out["sent"] += (r or {}).get("sent", 0)
        for row in U.candidates("PENDING", limit=20):
            r = await candidate(row)
            out["candidates"] += 1
            out["sent"] += (r or {}).get("sent", 0)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet-alpha alerts]", type(e).__name__, str(e)[:140])
        out["error"] = type(e).__name__
    return out
