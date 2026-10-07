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
    every = U.watch_wallets(watch.get("chain"), watch.get("token")) or []
    # Section 26: three wallets sharing a funder are not three opinions. The
    # count stays (it is the watch row's), the independent count rides
    # beside it, from ONE batched read over every participant -- this runs
    # on the wallet-alpha clock, never on the watch-alert path.
    crowd = _crowd(watch.get("chain"), [w.get("wallet") for w in every], n)
    # THE CROWD IS COUNTED IN OPINIONS, NOT ADDRESSES (section 26). Two
    # wallets one private funder set up are one operator, and a card
    # announcing that "multiple wallets" agree would be the exact claim the
    # brief forbids. The wording already said "1 independent"; the trigger
    # now agrees with it. Safe against a failed lookup: `_crowd` falls back
    # to every wallet independent, because no link evidence is not evidence
    # of a link.
    if (crowd.get("independent") or 0) < CROWD:
        return {"state": "SKIPPED",
                "why": f"{n} wallet(s), but {crowd.get('independent')} "
                       f"independent -- linked wallets are one operator, "
                       f"not a crowd"}
    lines = [f"<b>MULTIPLE TRACKED WALLETS</b> — {name}",
             "",
             f"{crowd['words']} · "
             f"{_usd(watch.get('tracked_capital_usd'))} in total"]
    if base:
        lines.append(f"First seen at {_usd(base)}"
                     + (f", now {_usd(latest)} ({mult})" if mult else ""))
    wallets = every[:6]
    for w in wallets:
        lines.append(f"· <code>{(w.get('wallet') or '')[:10]}…</code> "
                     f"{_usd(w.get('first_buy_usd'))} at "
                     f"{_usd(w.get('first_buy_mc'))}")
    ctx = _context(wallets)
    if ctx:
        lines += ["", f"<i>{ctx}</i>"]
    if crowd.get("note"):
        lines += ["", f"<i>Linked: {crowd['note']}</i>"]
    return await DEL.dispatch(
        c.MULTIPLE_WALLET_BUY, chain=watch.get("chain"),
        subject=watch.get("token"), event=f"multi:{watch.get('token')}:{n}",
        text="\n".join(lines),
        meta={"wallets": n, "independent": crowd["independent"],
              "capital": watch.get("tracked_capital_usd")})


def _crowd(chain, wallets: list, n: int, noun: str = "tracked wallet") -> dict:
    """`token_intel.crowd` with its words, bold for a card. Falls back to the
    bare count -- the card as it read before groups existed -- if the crowd
    cannot be read, and never claims independence it did not measure."""
    try:
        from services import token_intel as TI
        cr = TI.crowd(chain, wallets)
        # The watch row's count leads: it is what the event key and the
        # delivery ledger already use, so the card cannot disagree with it.
        # A participant the list did not return is unlinked as far as
        # anything here knows, so it is one more independent wallet.
        if n > cr["wallets"]:
            cr = {**cr, "wallets": n,
                  "independent": cr["independent"] + n - cr["wallets"]}
        return {**cr, "words": TI.crowd_words(cr, noun, bold=True)}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet-alpha crowd]", type(e).__name__, str(e)[:100])
        return {"wallets": n, "independent": n, "linked_groups": [],
                "note": None,
                "words": f"<b>{n}</b> {noun}{'' if n == 1 else 's'}"}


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


async def volume_surge(watch: dict, verdict: dict) -> dict:
    """§16E. Volume that held, with the evidence that it held.

    THE CARD IS THE REFUSALS. `intel/volume_regime` spends most of itself
    deciding this is not a spike, not wash and not one large buy, and a
    card that printed "volume up 7x" would throw all of that away and
    read exactly like the alert this one exists not to be. So it prints
    what the baseline was, how many readings held, and whether the buyer
    count broadened -- which is the sentence that separates more people
    arriving from the same people trading more.

    §18: every alert explains why it fired.
    """
    name = _name(watch)
    lines = [f"<b>[VOLUME SURGE]</b> — {name}", ""]
    base, now_ = verdict.get("baseline_usd"), verdict.get("recent_usd")
    if base is not None and now_ is not None:
        lines.append(f"24h volume {_usd(base)} → {_usd(now_)} "
                     f"({verdict.get('ratio')}x)")
    held = verdict.get("sustained")
    if held:
        lines.append(f"Held across {held} consecutive readings — "
                     f"not a single spike")
    if verdict.get("buyers_ratio"):
        lines.append(f"Unique buyers {verdict['buyers_ratio']}x — "
                     f"more people, not more trades")
    elif verdict.get("why_buyers"):
        # Stated, never implied. A surge we could not test for broadening
        # is a weaker claim than one we could, and the card says which.
        lines.append("Buyer counts unavailable, so the broadening test "
                     "could not run")
    if watch.get("latest_mc"):
        lines.append(f"Market cap {_usd(watch.get('latest_mc'))}")
    return await DEL.dispatch(
        c.VOLUME_SURGE, chain=watch.get("chain"), subject=watch.get("token"),
        # The RATIO BAND is in the key, not the ratio: keying on the exact
        # number would make 7.0x and 7.1x two conversations and send the
        # same surge twice an hour as it drifted.
        event=f"volsurge:{watch.get('token')}:{int(verdict.get('ratio') or 0)}",
        text="\n".join(lines), meta={"ratio": verdict.get("ratio"),
                                     "sustained": held})


async def coordinated_buy(watch: dict, group: dict) -> dict:
    """§16C/§18. Wallets that bought together, and how sure that is.

    THE CARD'S JOB IS THE QUALIFIER. "Six wallets, $31k, within eleven
    seconds" reads as proof of a bundle and is not one -- a tight window
    beside a shared funder is a PATTERN, nothing here says who controls
    a wallet, and no bundle-proof source is read. So the evidence leads,
    the basis is printed, and the word verified never appears.
    """
    name = _name(watch)
    n = int(group.get("wallets") or 0)
    # Section 26: the operator pass's stored links, counted once, from ONE
    # read over the group's members. The coordination itself is this pass's
    # finding; the links are older evidence, and both are printed as what
    # they are.
    crowd = _crowd(watch.get("chain"), list(group.get("members") or []), n,
                   noun="wallet")
    lines = [f"<b>[{group.get('kind', 'COORDINATED')}]</b> — {name}", "",
             f"{crowd['words']} · "
             f"{_usd(group.get('usd'))} combined",
             f"Within <b>{group.get('span_seconds')}s</b> of each other"]
    if group.get("shared_funder"):
        lines.append(f"{group.get('shared_funded')} funded by "
                     f"<code>{str(group['shared_funder'])[:10]}…</code>")
    if watch.get("latest_mc"):
        lines.append(f"Market cap {_usd(watch.get('latest_mc'))}")
    # The limitation, every time, in the card itself.
    lines += ["", f"<i>{group.get('basis')}. "
                  f"{group.get('verified_why')}.</i>"]
    if crowd.get("note"):
        lines.append(f"<i>Linked: {crowd['note']}</i>")
    return await DEL.dispatch(
        c.BUNDLE_LIKE, chain=watch.get("chain"), subject=watch.get("token"),
        # Keyed on the group's FIRST trade, so the same group found again
        # on the next pass is the same conversation rather than a second
        # alert about one event.
        event=f"coord:{watch.get('token')}:{group.get('first_ts')}",
        text="\n".join(lines),
        meta={"wallets": group.get("wallets"),
              "independent": crowd["independent"], "usd": group.get("usd"),
              "verified": 0})


async def candidate(row: dict, verdict: dict | None = None,
                    winners: list | None = None) -> dict:
    """Section 78: a wallet the system found, with why -- and a button.

    The evidence IS the card. A candidate with no reason to look at it is
    noise with provenance attached, which is the thing section 22 refuses.
    So it leads with the WINNERS the wallet was early in, then the stored
    verdict on its whole record (`data.wallet_verdicts`, never assessed
    here), and offers [➕ Track Wallet] rather than tracking anything itself.
    """
    from html import escape as esc
    addr = row.get("address") or ""
    v = verdict or {}
    lines = ["🆕 <b>WALLET CANDIDATE</b>", "", f"<code>{esc(addr)}</code>"]
    if winners:
        lines.append(f"Early in <b>{len(winners)}</b> winners:")
        for w in winners[:5]:
            lines.append(f"  • {esc(str(w.get('symbol') or w.get('token', '')[:8]))}"
                         f" — buyer #{w.get('rank')}, reached "
                         f"{esc(str(w.get('milestone') or 'a milestone'))}")
    elif row.get("early_entries"):
        lines.append(f"Early in {row['early_entries']} winner(s)")
    if v:
        lines.append(f"Evidence: <b>{esc(str(v.get('evidence_state') or '?'))}</b>"
                     f" · trading {esc(str(v.get('trader_quality') or '?'))}"
                     f" · signal {esc(str(v.get('signal_quality') or '?'))}")
        if v.get("realised_usd") is not None:
            # "Verified" only on a complete history -- the same rule the
            # GOOD DORMANT BUY card follows.
            basis = ("verified, full history" if v.get("history_complete")
                     else "on the trades RayTrack has read")
            lines.append(f"Realised P&L {_usd(v['realised_usd'])} over "
                         f"{v.get('graded_positions') or 0} closed positions "
                         f"({basis})")
        if v.get("why"):
            lines.append(f"Why: {esc(str(v['why']))[:200]}")
    else:
        # Unknown, said once, because a blank line reads as zero.
        lines.append("Its record has not been assessed yet.")
    lines += ["", "<i>Proposed, not tracked. Press Track to add it to your "
                  "list here.</i>"]
    kb = ({"inline_keyboard": [[{"text": "➕ Track Wallet",
                                 "callback_data": f"wc|t|{int(row['id'])}"}]]}
          if row.get("id") else None)
    return await DEL.dispatch(
        c.NEW_WALLET_CANDIDATE, chain=row.get("chain"), subject=addr,
        # Once a day at most: a card that failed to deliver is offered again
        # tomorrow, never twice in one day.
        event=f"candidate:{addr}:{_now() // 86400}", text="\n".join(lines),
        meta={"sample": row.get("sample"),
              **({"reply_markup": kb} if kb else {})})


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
