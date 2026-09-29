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

from fastapi import APIRouter, Header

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
    return {"ok": True, "rows": out}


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
def radar(state: str = "SEEN", limit: int = 100,
          authorization: str | None = Header(default=None)):
    """Section 16's candidates, and whether the presets can actually fire."""
    _auth(authorization)
    from services import radar as R
    return {"ok": True, "presets": R.presets(enabled_only=False),
            "rows": R.candidates(state, limit=limit)}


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
