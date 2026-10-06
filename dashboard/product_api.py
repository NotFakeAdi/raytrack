"""The product-facing read layer. One card, one request.

Specification section 44. The existing admin API has 218 endpoints across
seven routers and 73 of them have no caller at all (`API_USAGE_MATRIX.md`);
the frontend calls several of them to render one card. This router is the
answer to that: a small set of composed reads, each shaped like a screen
rather than like a table.

IT COMPOSES, IT DOES NOT COMPUTE. Every number here comes from
`data/universe.py` or a service that already owns that arithmetic. A second
implementation of "what is this wallet worth" living in a route handler is
the drift `audit/worth.py` exists to prevent, one layer further out -- and
section 81 requires Telegram and the dashboard to share one definition,
which is only true if neither of them does its own maths.

NOTHING HERE CALLS A PROVIDER. A dashboard GET that reaches a provider
turns opening a page into a bill, and `wallet-ledger.md` already records
that rule for the older routes.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Header

from data import universe as U

router = APIRouter(prefix="/admin/api/product", tags=["product"])


def _auth(authorization: str | None) -> None:
    from dashboard.api import _auth as parent
    parent(authorization)


@router.get("/command-centre")
def command_centre(hours: int = 24,
                   authorization: str | None = Header(default=None)):
    """Section 35: what happened, why it matters, is anything wrong.

    ONE request. The Command Centre previously needed several, and the
    dashboard rule about a new `useLive` being a new clock is the reason:
    four widgets polling four routes is four clocks and four chances to
    render a page assembled from four different instants.
    """
    _auth(authorization)
    from services import wallet_alpha_card
    s = wallet_alpha_card.summary(hours=hours)
    # `needs_you` is the section that must never be padded. An empty list
    # means nothing needs the operator, and that is a useful answer.
    return {"ok": True, **s}


@router.get("/wallets")
def wallets(status: str | None = None, chain: str | None = None,
            limit: int = 100, offset: int = 0,
            authorization: str | None = Header(default=None)):
    """The wallet universe, with each row's measured window attached."""
    _auth(authorization)
    rows = U.wallets(status=status, chain=chain, limit=limit, offset=offset)
    out = []
    for w in rows:
        m = U.metrics(w["chain"], w["address"], "all") or {}
        out.append({**w, "metrics": m or None})
    return {"ok": True, "rows": out, "counts": U.counts_by_status()}


@router.get("/wallets/{chain}/{address}")
def wallet(chain: str, address: str,
           authorization: str | None = Header(default=None)):
    """One wallet: who it is, what it did, and every window measured.

    All three windows, never substituted for one another. A 7-day figure
    presented as an all-time one is the `wallet-ledger.md` rule about 60D
    never being answered with 30D, wearing different clothes.
    """
    _auth(authorization)
    w = U.get_wallet(chain, address)
    if not w:
        return {"ok": False, "reason": "not in the universe"}
    return {"ok": True, "wallet": w,
            "metrics": {s: (U.metrics(chain, address, s) or None)
                        for s in ("7d", "30d", "all")},
            "lifecycle": U.lifecycle(chain, address, limit=50)}


@router.get("/watchlist")
def watchlist(status: str = "open", reason: str | None = None,
              limit: int = 100, offset: int = 0,
              authorization: str | None = Header(default=None)):
    """Section 13: the TOKEN watch list, with why each one is watched.

    `reason` is a first-class filter because the tabs in section 13 are
    reasons -- manual, wallet-triggered, radar -- and a list that cannot
    say why a token is on it is the thing section 8 forbids.
    """
    _auth(authorization)
    rows = U.watches(status=status, reason=reason, limit=limit, offset=offset)
    out = []
    for w in rows:
        base, latest, peak = w.get("first_mc"), w.get("latest_mc"), \
            w.get("peak_mc")
        out.append({
            **w,
            # None, never 1.0: a token with no baseline has not "not
            # moved", it has not been measured.
            "multiple": (latest / base) if (base and latest and base > 0)
            else None,
            "peak_multiple": (peak / base) if (base and peak and base > 0)
            else None,
        })
    # The figures over the WHOLE filtered set, not over this page. The
    # browser was reducing `rows` for them, so every one of them stopped
    # at the 200 it asked for.
    return {"ok": True, "rows": out, "limit": limit, "offset": offset,
            **(U.watch_totals(status=status, reason=reason) or {})}


@router.get("/tokens/{chain}/{token}")
def token(chain: str, token: str,
          authorization: str | None = Header(default=None)):
    """Section 14: the token watch detail, composed once.

    `wallet_alpha.describe` is the one definition, shared with `/scan` and
    the alert builder, so all three describe a token the same way.
    """
    _auth(authorization)
    from services import wallet_alpha
    d = wallet_alpha.describe(chain, token)
    if not d.get("watched"):
        return {"ok": False, "reason": "not watched"}
    return {"ok": True, **d, "buyers": U.buyers(chain, token, limit=50)}


@router.get("/candidates")
def candidates(state: str = "PENDING", limit: int = 100,
               authorization: str | None = Header(default=None)):
    """Section 38: where the wallets came from."""
    _auth(authorization)
    return {"ok": True, "rows": U.candidates(state, limit=limit)}


@router.get("/radar")
def radar(state: str = "SEEN", limit: int = 100, source: str | None = None,
          authorization: str | None = Header(default=None)):
    """Section 16's candidates, the presets, and the chain switchboard."""
    _auth(authorization)
    from services import radar as R
    return {"ok": True, "presets": R.presets(enabled_only=False),
            "chains": R.chains(),
            # THE BOUNDS THE EDITOR RENDERS, from the radar rather
            # than a second list in the browser: a control offering a
            # bound `passes()` does not read is a control that does
            # nothing, and it looks exactly like one that works.
            "groups": R.FILTER_GROUPS, "tabs": R.CONTROL_TABS,
            "active": R.active_filter(),
            "rows": R.candidates(state, limit=limit, source=source)}


# --------------------------------------------------------- radar edits ----
#
# THE ONLY WRITES IN THIS ROUTER, and each one is a thin call into
# `services/radar.py`. No bound is evaluated here, no address is normalised
# here and no state is decided here: a route handler that did any of that
# would be a second implementation of the radar, reachable only from the
# web, and Telegram would drift from it within a release.

#: Every bound a preset can carry, taken from the radar's own group list
#: so a bound added there is applied here without anyone remembering to.
def _preset_bound_names() -> tuple:
    from services import radar as R
    return tuple(dict.fromkeys(
        b[side] for g in R.FILTER_GROUPS for b in g["bounds"]
        for side in ("min", "max") if b[side]))


@router.get("/radar/scan")
def radar_scan(chain: str | None = None, preset_id: int | None = None,
               limit: int = 200, since_hours: int | None = None,
               unfiltered: int = 0, skip_unanswerable: int = 1,
               ignore_mc: int = 0,
               min_mc: float | None = None, max_mc: float | None = None,
               min_liquidity: float | None = None,
               max_liquidity: float | None = None,
               min_age_sec: int | None = None, max_age_sec: int | None = None,
               min_holders: int | None = None, max_holders: int | None = None,
               min_volume: float | None = None, max_volume: float | None = None,
               min_change_24h: float | None = None,
               max_change_24h: float | None = None,
               dev_sold: int | None = None, dex: str | None = None,
               authorization: str | None = Header(default=None)):
    """§3: the SCANNER. The whole universe judged, with why each failed.

    Ad-hoc bounds or a saved preset, same shape either way -- a preset is
    a saved set of conditions (§3F), not a different kind of thing. Nothing
    is written: rejections are recomputed, because a stored table of what
    failed yesterday's threshold is a table nobody can use.
    """
    _auth(authorization)
    from services import radar as R
    bounds: dict = {}
    if preset_id:
        row = next((p for p in R.presets(enabled_only=False)
                    if int(p["id"]) == int(preset_id)), None)
        if not row:
            return {"ok": False, "why": "no such preset"}
        # FROM `FILTER_GROUPS`, NEVER A SECOND LIST. This was a
        # hand-written tuple of eleven names and the radar had grown to
        # twenty-five bounds, so running a SAVED preset from the panel
        # silently dropped fourteen of them -- every activity bound, the
        # dev-holding ceiling and both new market ones. The preset
        # "Wallets we track bought it" therefore scanned with no bound at
        # all and qualified the entire feed, which looks exactly like the
        # radar working. Two lists deciding one fact drift, and the
        # second list is the one nobody updates.
        bounds = {k: row.get(k) for k in _preset_bound_names()
                  if row.get(k) is not None}
        chain = chain or row.get("chain")
    else:
        for k, v in (("min_mc", min_mc), ("max_mc", max_mc),
                     ("min_liquidity", min_liquidity),
                     ("max_liquidity", max_liquidity),
                     ("min_age_sec", min_age_sec),
                     ("max_age_sec", max_age_sec),
                     ("min_holders", min_holders),
                     ("max_holders", max_holders),
                     ("min_volume", min_volume), ("max_volume", max_volume),
                     ("min_change_24h", min_change_24h),
                     ("max_change_24h", max_change_24h),
                     ("dev_sold", dev_sold), ("dex", dex)):
            if v is not None:
                bounds[k] = v
    # NO PRESET AND NO BOUNDS means THE RADAR'S OWN FILTER -- the one
    # set of conditions the controls edit. It used to mean "the OR of
    # every preset switched on", which is what made eleven presets
    # eleven things to configure. There is one filter; a preset is a
    # saved copy of it. The raw feed stays reachable with
    # `unfiltered=1`, because what the universe looks like is a real
    # question -- just not the default on a panel headed QUALIFYING
    # TOKENS.
    if not preset_id and not bounds and not unfiltered:
        bounds = R.filter_bounds(R.active_filter())
    # A BAND IS A MARKET-CAP QUESTION, SO IT REPLACES ONE.
    #
    # The size bands and the market-cap bounds were fighting each other.
    # A filter with a $500k ceiling made the "500k-1M" chip permanently
    # empty -- pressing it asked for tokens over $500k that also pass a
    # under-$500k ceiling -- and a $100k floor did the same to "under
    # 100k", which is where 1,942 of 2,017 launches live. Reported as
    # "so what about this?" over a band reading "0 shown of 5
    # considered", and before that as "if I click under 250, I still
    # see 5m, 10m market cap coins".
    #
    # With the market-cap bounds dropped, a chip means what somebody
    # pressing it expects: how many launches THAT SIZE meet the rest of
    # your conditions. Everything else you set still applies, and
    # nothing saved is changed -- the page says so.
    # WHICH CHIPS EXIST IS A DIFFERENT QUESTION FROM WHAT PASSES.
    #
    # The band list is built from your market-cap range -- a band wholly
    # outside it cannot mean anything and is not offered. But pressing a
    # band DROPS that range, because the band is then the size question.
    # So the stripped bounds were being used for both, the band list saw
    # no floor, and "under 100k" came back the moment anybody pressed a
    # chip. Reported twice with the same screenshot.
    #
    # The range therefore travels separately: `band_bounds` decides the
    # chips, `bounds` decides what passes.
    band_bounds = {k: bounds.get(k) for k in ("min_mc", "max_mc")}
    if ignore_mc:
        bounds = {k: v for k, v in bounds.items()
                  if k not in ("min_mc", "max_mc")}
    # THE SCANNER IS NOT THE SWEEP AND MUST NOT BORROW ITS BOUND.
    # `PER_PASS` is 200 because the sweep runs every ten minutes and
    # walks the window with a cursor -- it gets through the month by
    # repetition. The PAGE has no second chance: it judged the newest
    # 200 launches of a thirty-day window and called that the
    # universe, so a band held one token and the owner was told that
    # was all there was. Reported as "there's only one coin ... IT's
    # fucking not working".
    got = R.evaluate_universe(bounds, chain=chain, band_bounds=band_bounds,
                              limit=min(int(limit), 3000),
                              since_hours=int(
                                  since_hours if since_hours is not None
                                  else R.UNIVERSE_DAYS * 24),
                              # DEFAULT ON. A condition the launch feed
                              # cannot answer rejects every launch, so
                              # one of them mutes the radar completely
                              # -- and a holder floor did exactly that
                              # while a $4.76M launch went past. The
                              # page warned and offered a button;
                              # nobody presses a button they have not
                              # read, and the cost of not pressing it
                              # is a missed play. Applying what CAN be
                              # applied and saying loudly what was set
                              # aside is the safer default; `0` puts
                              # them back.
                              skip_unanswerable=bool(skip_unanswerable))
    return {"ok": True, "chain": chain, "bounds": bounds,
            # WHAT IS APPLIED, for the count. `bounds` keeps a zero floor
            # so the editor can show it, and the page counted those as
            # conditions -- "5 conditions" over a filter applying four.
            "conditions": sorted(R.effective_bounds(bounds)),
            "groups": R.FILTER_GROUPS, "tabs": R.CONTROL_TABS,
            "active": R.active_filter(), "chains": R.chains(),
            # THE WATCHLIST, ON THE RADAR. Asked for twice: the scanner
            # is where watched pairs belong, beside the tokens being
            # judged -- and the chip has to agree with the status bar,
            # which reads the other of the two watch records.
            "watching": R.watching(chain),
            "presets": R.presets(enabled_only=False), **got}


@router.post("/radar/preset")
def radar_preset(body: dict = Body(...),
                 authorization: str | None = Header(default=None)):
    """Create a preset, or edit one by id.

    `id` present means EDIT -- including a rename, which `put_preset`
    cannot do because it keys on the name and would leave the old preset
    behind, sweeping twice under two names.
    """
    _auth(authorization)
    from services import radar as R
    fields = {k: v for k, v in (body or {}).items() if k != "id"}
    if (body or {}).get("id"):
        return {"ok": bool(R.update_preset(int(body["id"]), **fields))}
    name = (fields.pop("name", "") or "").strip()
    if not name:
        return {"ok": False, "why": "a preset needs a name"}
    R.put_preset(name, **fields)
    return {"ok": True, "name": name}


@router.post("/radar/preset/{preset_id}/enabled")
def radar_preset_enabled(preset_id: int, body: dict = Body(default={}),
                         authorization: str | None = Header(default=None)):
    _auth(authorization)
    from services import radar as R
    return {"ok": bool(R.set_preset_enabled(preset_id,
                                            bool((body or {}).get("on"))))}


@router.delete("/radar/preset/{preset_id}")
def radar_preset_delete(preset_id: int,
                        authorization: str | None = Header(default=None)):
    _auth(authorization)
    from services import radar as R
    return {"ok": bool(R.delete_preset(preset_id))}


@router.post("/radar/chain")
def radar_chain(body: dict = Body(...),
                authorization: str | None = Header(default=None)):
    """Switch one chain's sweep on or off. Outranks every preset."""
    _auth(authorization)
    from services import radar as R
    return {"ok": bool(R.set_chain((body or {}).get("chain") or "",
                                   bool((body or {}).get("on")))),
            "chains": R.chains()}


@router.post("/radar/candidate")
def radar_candidate(body: dict = Body(...),
                    authorization: str | None = Header(default=None)):
    """Put one contract address on the radar by hand.

    It lands as a CANDIDATE, not as a watch. `escalate` remains the only
    door onto the watchlist and it still takes a reason -- typing an
    address is a strong reason to look and not a reason to skip the funnel.
    """
    _auth(authorization)
    from services import radar as R
    return R.add_manual((body or {}).get("chain") or "",
                        (body or {}).get("token") or "",
                        (body or {}).get("why"))


@router.post("/radar/remove")
def radar_remove(body: dict = Body(...),
                 authorization: str | None = Header(default=None)):
    """Take one token off the radar's own list.

    It does not delete the deployment record and does not stop a watch
    -- both are said in the answer, because a button that quietly did
    either would be destroying something nobody asked it to.
    """
    _auth(authorization)
    from services import radar as R
    return R.remove((body or {}).get("chain") or "",
                    (body or {}).get("token") or "")


@router.post("/radar/link-watchlist")
def radar_link_watchlist(body: dict = Body(default={}),
                         authorization: str | None = Header(default=None)):
    """Mirror the live watchlist onto the radar as its own category."""
    _auth(authorization)
    from services import radar as R
    return {"ok": True, **R.link_watchlist(int((body or {}).get("limit")
                                               or 100))}


@router.get("/system")
def system(authorization: str | None = Header(default=None)):
    """Section 41: is the system healthy, and did it repair anything.

    Reads the same store health `/health` reports rather than recomputing
    it, so the page and the unauthenticated window cannot disagree.
    """
    _auth(authorization)
    from data import store as datastore
    from ops import producers
    reg = producers.registry()
    return {"ok": True, "store": datastore.health(),
            "categories": {"live": sum(1 for v in reg.values()
                                       if v["state"] == "LIVE"),
                            "declared": sum(1 for v in reg.values()
                                            if v["state"] != "LIVE")}}
