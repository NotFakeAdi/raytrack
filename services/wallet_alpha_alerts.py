"""What the wallet-first engine says out loud.

Specification sections 29, 31, 75, 76 and 78. The producers for the
categories declared in `ops/contract.py`.

WHICH CATEGORIES, AND WHY NOT ALL OF THEM. `docs/ALERT_OWNERSHIP.md` names
one real overlap: `TRACKED_WALLET_BUY` and `WHALE_BUY` can describe the same
trade, and section 31 forbids two routes delivering one alert. That question
is not settled by a producer, it is settled by a parity test on real
traffic -- so `TRACKED_WALLET_BUY` stays DECLARED and silent, and the
categories with NO legacy equivalent are wired here.

The milestone (section 77), promotion/retirement (section 80) and
early-buyer cards and the end-of-pass `announce_pass` had no production
caller and were deleted on the 2026-10-09 brief; `ops/producers.NOT_WIRED`
says where each of those facts goes instead.

That is the safest of the three resolutions the ownership document offers:
disjoint by construction. Nothing here can duplicate a legacy card because
nothing legacy produces any of these.

EVERY CARD IS SELF-CONTAINED (section 75). What happened, the market state,
the wallet's record, why it matters, and the context that changes its
meaning. Unknowns appear only where material, and a failed lookup is never
printed as a finding. And every card is CARD SYSTEM v3 (owner 2026-10-10:
"design it like a pro"): drawn by `audit/render.py` on `audit/cardkit.py`,
the CA whole in <code>, the copy buttons in the dispatch meta.

IT NEVER RAISES. It is called from a worker that has already done the
useful work; an exception here would cost the pass to save a message.
"""
from __future__ import annotations

from ops import contract as c, delivery as DEL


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
    from services import confluence as CF
    return _routed_under(cat, conf, CF.covering_keys(conf, now))


def _cooling(cat: str, conf: dict, now: int | None) -> list | None:
    """The same question further back: a card at this tier or higher OLDER
    than the last window but inside `CONFLUENCE_COOLDOWN_MIN`
    (`confluence.cooldown_keys`). None when there was none -- or the
    cooldown is no longer than a window."""
    from services import confluence as CF
    return _routed_under(cat, conf, CF.cooldown_keys(conf, now))


def _routed_under(cat: str, conf: dict, event_keys: list) -> list | None:
    """The home rooms a card under any of these confluence keys reached ([]
    when one was routed and reached none), or None when none was routed --
    or the ledger could not be read: our own failure never silences a
    card."""
    try:
        from data import engine
        keys = [DEL.dedup_key(cat, conf["chain"], conf["token"], k)
                for k in event_keys or ()]
        if not keys:
            return None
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
                               now: int | None,
                               markup: dict | None = None) -> dict:
    from services import confluence as CF
    if not conf or not text:
        return {"state": "SKIPPED", "why": "no confluence", "reached": []}
    _home_routed()
    prior = _already_said(cat, conf, now)
    if prior is not None:
        return {"state": "ALREADY", "reached": prior,
                "why": f"a card at tier {conf['tier']} or higher already went "
                       f"out for {conf['token']} in this window"}
    # Older than the last window but inside CONFLUENCE_COOLDOWN_MIN: the same
    # wallets buying on is not news. Not `reached` -- that card does not
    # carry this trade -- but its rooms come back as `cooling`, so the
    # per-room path does not post the card in a home room either.
    cooling = _cooling(cat, conf, now)
    if cooling is not None:
        return {"state": "COOLDOWN", "reached": [], "cooling": cooling,
                "why": f"a card at tier {conf['tier']} or higher went out for "
                       f"{conf['token']} within CONFLUENCE_COOLDOWN_MIN"}
    # A tier that rises inside the same three-minute burst is COALESCED by
    # the delivery layer into the card just sent (section 12) -- recorded,
    # not posted -- and counts as said; a later rise is a new card. Rooms
    # fed by `alerts.deliver` have no such fold and hear each tier.
    meta = {"wallets": len(conf.get("wallets") or []),
            "independent": conf.get("independent"),
            "tier": conf.get("tier"), "side": conf.get("side"),
            "capital": conf.get("combined_usd")}
    # The home copy's keyboard rides in the meta: `app._ops_send` attaches
    # one ONLY from `reply_markup`, and the home group's crowd card arrived
    # bare -- no Copy CA, no venues -- while the gallery showed the per-room
    # keyboard, and the per-room card is skipped in every room it reached.
    if markup:
        meta["reply_markup"] = markup
    got = await DEL.dispatch(
        cat, chain=conf["chain"], subject=conf["token"],
        # The tier and the window bucket ARE the event: a member's top-up
        # is the same fact and folds into the card already sent.
        event=CF.key_for(conf, now), text=text, meta=meta)
    got = dict(got or {})
    got["reached"] = _reached(got)
    return got


async def multiple_wallets(conf: dict, *, text: str,
                           now: int | None = None,
                           markup: dict | None = None) -> dict:
    """Section 76 / owner section 44: the home group's ONE card when several
    INDEPENDENT tracked wallets buy one token inside the window.

    `conf` is `services/confluence.evaluate` over the wallets the home room
    can see; `text` is `alerts.confluence_card`, built by the caller with
    the home room's names. Linked wallets were counted once by the detector
    (section 26), so a funder-linked pair is never announced as a crowd.
    Returns the delivery result plus `reached`: the chat ids now holding the
    card, so the per-room path does not post the same card there again.
    `markup` is the home copy's keyboard (`alerts.alert_buttons(...,
    track=False)`): Copy CA and the venues, never a Track button -- one
    dispatch can reach several home rooms, and a tracking state is one
    room's.
    """
    return await _confluence_dispatch(c.MULTIPLE_WALLET_BUY, conf, text, now,
                                      markup)


async def distribution(conf: dict, *, text: str,
                       now: int | None = None,
                       markup: dict | None = None) -> dict:
    """Owner section 45: the sell twin -- several independent tracked
    wallets cutting one token inside the window, as ONE warning card."""
    return await _confluence_dispatch(c.TRACKED_DISTRIBUTION, conf, text, now,
                                      markup)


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


def _token_page(watch: dict) -> str | None:
    """The dashboard's token page for a market-signal card, or None without
    `PUBLIC_URL` -- a link to nowhere is worse than none."""
    try:
        import config
        base = (config.PUBLIC_URL or "").rstrip("/")
    except Exception:                                        # noqa: BLE001
        return None
    if not (base and watch.get("token")):
        return None
    from audit.chains import chain_for
    return (f"{base}/admin/tokens/{chain_for(watch['token'], watch.get('chain'))}/"
            f"{watch['token']}")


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


async def volume_surge(watch: dict, verdict: dict) -> dict:
    """§16E. Volume that held, with the evidence that it held.

    THE CARD IS THE REFUSALS (`render.volume_surge_card`, CARD SYSTEM v3):
    what the baseline was, how many readings held, and whether the buyer
    count broadened. §18: every alert explains why it fired. The CA rides
    as a 📋 Copy CA button beside it.
    """
    from audit import render
    return await DEL.dispatch(
        c.VOLUME_SURGE, chain=watch.get("chain"), subject=watch.get("token"),
        # The RATIO BAND is in the key, not the ratio: keying on the exact
        # number would make 7.0x and 7.1x two conversations and send the
        # same surge twice an hour as it drifted.
        event=f"volsurge:{watch.get('token')}:{int(verdict.get('ratio') or 0)}",
        text=render.volume_surge_card(watch, verdict,
                                      dashboard=_token_page(watch)),
        meta={"ratio": verdict.get("ratio"), "sustained": verdict.get("sustained"),
              "reply_markup": render.cardkit.keyboard(
                  render.cardkit.copy_buttons(None, watch.get("token")))})


async def coordinated_buy(watch: dict, group: dict) -> dict:
    """§16C/§18. Wallets that bought together, and how sure that is.

    THE CARD'S JOB IS THE QUALIFIER (`render.coordinated_card`): the
    evidence leads, the reason line says it is not proof and never
    verified, and the basis is printed every time.
    """
    from audit import render
    n = int(group.get("wallets") or 0)
    # Section 26: the operator pass's stored links, counted once, from ONE
    # read over the group's members. The coordination itself is this pass's
    # finding; the links are older evidence, and both are printed as what
    # they are.
    crowd = _crowd(watch.get("chain"), list(group.get("members") or []), n,
                   noun="wallet")
    return await DEL.dispatch(
        c.BUNDLE_LIKE, chain=watch.get("chain"), subject=watch.get("token"),
        # Keyed on the group's FIRST trade, so the same group found again
        # on the next pass is the same conversation rather than a second
        # alert about one event.
        event=f"coord:{watch.get('token')}:{group.get('first_ts')}",
        text=render.coordinated_card(watch, group, crowd,
                                     dashboard=_token_page(watch)),
        meta={"wallets": group.get("wallets"),
              "independent": crowd["independent"], "usd": group.get("usd"),
              "verified": 0,
              "reply_markup": render.coordinated_keyboard(
                  group, watch.get("token"))})
