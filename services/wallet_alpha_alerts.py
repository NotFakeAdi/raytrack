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
printed as a finding. And every card is a GLANCE (CARD STYLE v2, the owner:
"any card we get, I dont want too long info. Be precise"): no blank lines,
one fact a line, the token's CA and any wallet whole in <code> to copy.

IT NEVER RAISES. It is called from a worker that has already done the
useful work; an exception here would cost the pass to save a message.
"""
from __future__ import annotations

import html
import time

from data import universe as U
from ops import contract as c, delivery as DEL

def _now() -> int:
    return int(time.time())


# ----------------------------------------------------- tracked confluence --
#
# Owner sections 44-46. The detector is `services/confluence` -- ONE rule for
# the per-room cards and for this, the HOME GROUP's copy. It runs on the
# webhook path the moment the trade is recorded (`app._confluence`), not on
# this module's ten-minute clock: the old MULTIPLE_WALLET_BUY counted a
# watch's LIFETIME wallets, sellers included, and re-announced at every new
# count. Home gets it with no opt-in: the home room is seeded IMMEDIATE for
# the WALLET family (`routing.ensure_home_defaults`), and a FROM_ENV room is
# delivered to whatever OPS_ROUTING_ENABLED says (`delivery.dispatch`).

def home_chats() -> list[int]:
    """The home rooms as chat ids: TELEGRAM_CHAT_IDS, or the fallback group
    when it is empty -- the one list `ops/destinations` discovers, never a
    second reading of the environment."""
    from ops import destinations as D
    out = []
    for d in D.discovered():
        a = str(d.get("address") or "")
        if d.get("provenance") == c.FROM_ENV and a.lstrip("-").isdigit():
            out.append(int(a))
    return out


def _chat(address) -> int | None:
    a = str(address or "")
    return int(a) if a.lstrip("-").isdigit() else None


def _already_said(cat: str, conf: dict, now: int | None) -> list | None:
    """The home rooms an earlier card at this tier or higher reached, in this
    window or the last -- [] when one was routed and reached none -- or None
    when nothing was routed yet. A window boundary is not a reason to say
    the same confluence twice."""
    try:
        from data import engine
        from services import confluence as CF
        keys = [DEL.dedup_key(cat, conf["chain"], conf["token"], k)
                for k in CF.covering_keys(conf, now)]
        marks = ",".join("?" for _ in keys)
        rows = engine.query(
            f"SELECT d.state, n.address FROM ops_deliveries d LEFT JOIN "
            f"notification_destinations n ON n.id = d.destination_id "
            f"WHERE d.dedup_key IN ({marks}) AND d.state IN (?,?,?)",
            (*keys, DEL.SENT, DEL.COALESCED, DEL.DEFERRED)) or []
    except Exception as e:                                   # noqa: BLE001
        print("[confluence home]", type(e).__name__, str(e)[:100])
        return None
    if not rows:
        return None
    return [x for x in (_chat(r.get("address")) for r in rows
                        if r["state"] in (DEL.SENT, DEL.COALESCED)) if x]


def _reached(got: dict) -> list[int]:
    """The chat ids this dispatch delivered to, or found already holding it."""
    try:
        from ops import destinations as D
        by_id = {int(d["id"]): d.get("address") for d in D.all_rows()}
    except Exception:                                        # noqa: BLE001
        return []
    out = []
    for r in (got or {}).get("rows") or []:
        if r.get("state") in (DEL.SENT, DEL.COALESCED, "ALREADY"):
            chat = _chat(by_id.get(int(r.get("destination_id") or 0)))
            if chat is not None:
                out.append(chat)
    return out


def _home_routed() -> None:
    """Make sure the home room exists and carries its default routes BEFORE
    a confluence is dispatched to it.

    The confluence fires on the webhook, which can be the first thing to
    happen after a deploy onto a fresh volume -- before the operations pass
    has synced destinations and seeded the home room's routing table. A
    dispatch then finds no room, or a room with no rule (NOT_CONFIGURED),
    and the ledger claims the fact, so that tier's card is lost for good
    rather than late (owner section 46: no opt-in, no dashboard step).
    `ensure_home_defaults` never overrides a rule an operator set, and
    returns at once when the room is already routed."""
    try:
        from ops import destinations as D, routing as R
        if not c.enabled():
            return
        homes = [d for d in D.all_rows(include_unauthorized=False)
                 if d.get("provenance") == c.FROM_ENV]
        if not homes:
            D.sync()
        R.ensure_home_defaults()
    except Exception as e:                                   # noqa: BLE001
        print("[confluence home routes]", type(e).__name__, str(e)[:100])


async def _confluence_dispatch(cat: str, conf: dict, text: str,
                               now: int | None) -> dict:
    from services import confluence as CF
    if not conf or not text:
        return {"state": "SKIPPED", "why": "no confluence", "reached": []}
    _home_routed()
    prior = _already_said(cat, conf, now)
    if prior is not None:
        return {"state": "ALREADY", "reached": prior,
                "why": f"a card at tier {conf['tier']} or higher already went "
                       f"out for {conf['token']} in this window"}
    # A tier that rises inside the same three-minute burst is COALESCED by
    # the delivery layer into the card just sent (section 12) -- recorded,
    # not posted -- and counts as said; a later rise is a new card. Rooms
    # fed by `alerts.deliver` have no such fold and hear each tier.
    got = await DEL.dispatch(
        cat, chain=conf["chain"], subject=conf["token"],
        # The tier and the window bucket ARE the event: a member's top-up
        # is the same fact and folds into the card already sent.
        event=CF.key_for(conf, now), text=text,
        meta={"wallets": len(conf.get("wallets") or []),
              "independent": conf.get("independent"),
              "tier": conf.get("tier"), "side": conf.get("side"),
              "capital": conf.get("combined_usd")})
    got = dict(got or {})
    got["reached"] = _reached(got)
    return got


async def multiple_wallets(conf: dict, *, text: str,
                           now: int | None = None) -> dict:
    """Section 76 / owner section 44: the home group's ONE card when several
    INDEPENDENT tracked wallets buy one token inside the window.

    `conf` is `services/confluence.evaluate` over the wallets the home room
    can see; `text` is `alerts.confluence_card`, built by the caller with
    the home room's names. Linked wallets were counted once by the detector
    (section 26), so a funder-linked pair is never announced as a crowd.
    Returns the delivery result plus `reached`: the chat ids now holding the
    card, so the per-room path does not post the same card there again.
    """
    return await _confluence_dispatch(c.MULTIPLE_WALLET_BUY, conf, text, now)


async def distribution(conf: dict, *, text: str,
                       now: int | None = None) -> dict:
    """Owner section 45: the sell twin -- several independent tracked
    wallets cutting one token inside the window, as ONE warning card."""
    return await _confluence_dispatch(c.TRACKED_DISTRIBUTION, conf, text, now)


# ------------------------------------------------------ good-wallet roster --
#
# The owner's request (.399): tell the Home group which wallets were added to
# the good category and which were removed. `services/wallet_roster` decides
# and nets the changes and builds the card; this is only the delivery, kept
# here because this is the ONE services module that dispatches (and so
# `wallet_roster` never imports `ops`).

#: A row the delivery layer holds for a room: sent, folded into a card
#: already sent, already there, or held for that room's own digest.
_ROSTER_TAKEN = (DEL.SENT, DEL.COALESCED, "ALREADY")


async def roster_update(text: str, *, event: str,
                        meta: dict | None = None) -> dict:
    """ONE good-wallets update card to every room that routes INTELLIGENCE
    -- the Home group by default, with no route configured
    (`routing.ensure_home_defaults`, through `_home_routed`).

    Returns the delivery result plus `accepted`: True only when some room
    now HOLDS the card (sent, folded, already there, or held for a digest
    the room asked for). Observe mode, a refusal, ops switched off or every
    send failing is NOT accepted, so the caller keeps its changes pending
    for the next update rather than marking them announced unseen."""
    if not text or not event:
        return {"state": "SKIPPED", "accepted": False, "why": "nothing to send"}
    _home_routed()
    # The SUBJECT is this update's own window, not a constant: one shared
    # subject would let the delivery layer fold a second update sent inside
    # its three-minute coalescing bucket (or a room cooldown) into the
    # first card -- recorded as delivered, while its changes were never
    # shown. The roster's own interval already spaces the updates.
    got = dict(await DEL.dispatch(c.WALLET_ROSTER_UPDATE,
                                  subject=f"good-wallets {event}",
                                  event=event, text=text,
                                  meta=dict(meta or {})) or {})
    rows = got.get("rows") or []
    took = [r for r in rows if r.get("state") in _ROSTER_TAKEN
            or (r.get("state") == DEL.DEFERRED
                and r.get("why") != "observe mode")]
    got["accepted"] = bool(took)
    got["reached"] = _reached(got)
    if not took:
        whys = sorted({str(r.get("why") or r.get("state")) for r in rows})
        got["why"] = (got.get("why")
                      or ("no room took it: " + "; ".join(whys) if whys
                          else "no destination routes it"))
    return got


def _usd(v) -> str:
    if v is None:
        return "unknown"
    v = float(v)
    for cut, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= cut:
            return f"${v / cut:,.1f}{suf}"
    return f"${v:,.0f}"


def _nicknames(addrs) -> dict:
    """{address: nickname} from the ONE store (section 38), one lookup per
    card; {} when the store is not there, so a card is never lost to it."""
    try:
        from data import nicknames
        return nicknames.many([a for a in addrs if a])
    except Exception:                                        # noqa: BLE001
        return {}


def _name(w: dict) -> str:
    return w.get("symbol") or (w.get("token") or "")[:12]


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


def who(chain: str, wallet: str) -> str:
    """WHO for a home-group card (owner section 47): the wallet's canonical
    nickname -- or the name a HOME room's own list gives it, never a DM
    list's -- with the quality its stored verdict earns ("not assessed"
    without one). Two in-process/primary-key reads; never raises."""
    from audit import render
    name = verdict = None
    try:
        from data import nicknames
        name = nicknames.get(wallet)
        if not name:
            import personal
            name = personal.names_in(home_chats(), [wallet]).get(wallet)
    except Exception:                                        # noqa: BLE001
        name = None
    try:
        from data import wallet_verdicts as WV
        verdict = (WV.for_alert(chain, [wallet]) or {}).get(wallet)
    except Exception:                                        # noqa: BLE001
        verdict = None
    return render.who_tag(name or f"{wallet[:4]}…{wallet[-4:]}", verdict)


async def milestone(watch: dict, reached: str) -> dict:
    """Section 77. Once per milestone -- the watch row is the memory.

    WHO and WHY on the card (owner section 47): the first tracked wallet in,
    by name and quality rather than a cut address, and one line saying why
    the move matters."""
    name = _name(watch)
    base, latest = watch.get("first_mc"), watch.get("latest_mc")
    mult = f"{latest / base:.1f}x" if (base and latest and base > 0) else None
    head = f"🚀 <b>{reached.upper()} MILESTONE</b> · <b>{html.escape(name)}</b>"
    if base:
        head += f" · {_usd(base)} → {_usd(latest)}"
    lines = [head]
    seen = [f"{watch.get('tracked_wallets') or 0} tracked wallet(s) in it"]
    if watch.get("first_tracked_buy_ts"):
        hrs = max(0, (_now() - int(watch["first_tracked_buy_ts"])) // 3600)
        seen.append(f"watched for {hrs}h")
    lines.append(" · ".join(seen))
    first = watch.get("first_tracked_wallet")
    if first:
        lines.append(f"First tracked buyer: {who(watch.get('chain'), first)}")
    lines.append("💡 <b>Why:</b> "
                 + (f"{mult} since the first tracked buy" if mult
                    else f"reached {reached.upper()}")
                 + " — shows which wallets were early")
    if first:
        lines.append(f"👤 <code>{html.escape(first)}</code>")
    if watch.get("token"):
        lines.append(f"🪙 <b>CA</b> <code>{html.escape(watch['token'])}</code>")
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
    head = f"📊 <b>VOLUME SURGE</b> · <b>{html.escape(name)}</b>"
    if watch.get("latest_mc"):
        head += f" · MC {_usd(watch.get('latest_mc'))}"
    lines = [head]
    base, now_ = verdict.get("baseline_usd"), verdict.get("recent_usd")
    held = verdict.get("sustained")
    vol = []
    if base is not None and now_ is not None:
        vol.append(f"24h volume {_usd(base)} → {_usd(now_)} "
                   f"({verdict.get('ratio')}x)")
    if held:
        vol.append(f"held {held} readings in a row — not one spike")
    if vol:
        lines.append(" · ".join(vol))
    if verdict.get("buyers_ratio"):
        lines.append(f"Unique buyers {verdict['buyers_ratio']}x — "
                     f"more people, not more trades")
    elif verdict.get("why_buyers"):
        # Stated, never implied. A surge we could not test for broadening
        # is a weaker claim than one we could, and the card says which.
        lines.append("<i>Buyer counts unavailable — the broadening test "
                     "could not run</i>")
    if watch.get("token"):
        lines.append(f"🪙 <b>CA</b> <code>{html.escape(watch['token'])}</code>")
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
    head = (f"🧩 <b>{html.escape(str(group.get('kind', 'COORDINATED')))}</b>"
            f" · <b>{html.escape(name)}</b>")
    if watch.get("latest_mc"):
        head += f" · MC {_usd(watch.get('latest_mc'))}"
    lines = [head,
             f"{crowd['words']} · {_usd(group.get('usd'))} combined · "
             f"within <b>{group.get('span_seconds')}s</b>"]
    if group.get("shared_funder"):
        # Whole, in <code>: a cut address in a code tag is a paste that
        # fails silently.
        lines.append(f"{group.get('shared_funded')} funded by "
                     f"<code>{html.escape(str(group['shared_funder']))}</code>")
    # The limitation, every time, in the card itself.
    lines.append(f"<i>{group.get('basis')}. {group.get('verified_why')}.</i>")
    if crowd.get("note"):
        lines.append(f"<i>Linked: {crowd['note']}</i>")
    if watch.get("token"):
        lines.append(f"🪙 <b>CA</b> <code>{html.escape(watch['token'])}</code>")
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


async def lifecycle(chain: str, address: str, to_status: str,
                    why: str, evidence: dict | None = None) -> dict:
    """Promotion and retirement, once each (section 80)."""
    cat = (c.WALLET_PROMOTED if to_status == U.PROMOTED
           else c.WALLET_RETIRED if to_status == U.RETIRED else None)
    if cat is None:
        return {"state": "SKIPPED", "why": f"{to_status} is not announced"}
    verb = "PROMOTED" if cat == c.WALLET_PROMOTED else "RETIRED"
    nick = _nicknames([address]).get(address)
    lines = [f"<b>WALLET {verb}</b>"
             + (f" · 🏷 <b>{html.escape(nick)}</b>" if nick else ""),
             f"👤 <code>{address}</code>",
             f"Why: {why or 'criteria met'}"]
    facts = [f"{k.replace('_', ' ')}: {evidence[k]}"
             for k in ("sample", "winners", "hits_2x")
             if (evidence or {}).get(k) is not None]
    if facts:
        lines.append(" · ".join(facts))
    if cat == c.WALLET_RETIRED:
        lines.append("<i>Kept and searchable. It can be restored.</i>")
    return await DEL.dispatch(
        cat, chain=chain, subject=address,
        event=f"lifecycle:{address}:{to_status}", text="\n".join(lines),
        meta=evidence or {})


async def early_buyers(chain: str, token: str, found: int,
                       complete: bool) -> dict:
    """Section 21's result, with its own limits attached."""
    lines = [f"<b>EARLY BUYERS FOUND</b> · {found} buyer(s) recovered "
             f"from stored trades",
             f"🪙 <b>CA</b> <code>{html.escape(token)}</code>"]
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
    out = {"multi": 0, "milestones": 0, "sent": 0}
    # NO CANDIDATE CARDS. This posted one for every PENDING candidate on
    # every ten-minute pass, and once delivery worked (.393) the home group
    # read it as spam. Candidates are reviewed on the dashboard
    # (`wallet_import.inbox`, Track / Reject) and never sent to Telegram.
    #
    # NO CROWD CARDS EITHER. This pass used to post MULTIPLE_WALLET_BUY for
    # every open watch with two or more LIFETIME wallets -- no window,
    # sellers counted, a new card at every new count. The tracked
    # confluence is decided on the webhook path the moment the trade is
    # recorded (`app._confluence` -> `services/confluence`), which is the
    # one rule for the rooms and the home group alike.
    return out
