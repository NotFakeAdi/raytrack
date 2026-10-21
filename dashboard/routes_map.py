"""The smart-money map's route: who that matters is in one token.

Included by `dashboard/api.py` with one line (each next-level lane keeps its
routes in its own module, so lanes never edit the same handler).

  GET /admin/api/tokens/{chain}/{token}/smart-money
      the good-roster, tracked and dormant wallets that traded or hold the
      token, each with its ledger book on it, and the funders they share
      (`services/token_map.py`)

Nothing here runs on the event loop: the build is in a worker thread
(`asyncio.to_thread`) and cached per token (`token_map.CACHE_TTL_S`), so the
page's clock costs one build per token per TTL. Stored reads only -- no
provider is called and nothing is queued.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Header

from services import token_map

router = APIRouter(tags=["smart-money-map"])


def _auth(authorization: str | None) -> None:
    # The admin API's own check, read at call time (no module copy of the
    # token, and no circular import at load).
    from dashboard.api import _auth as parent
    parent(authorization)


@router.get("/tokens/{chain}/{token}/smart-money")
async def token_smart_money(chain: str, token: str,
                            authorization: str | None = Header(default=None)):
    """The token page's smart-money map, from the cache or a build in a
    worker thread."""
    _auth(authorization)
    return await asyncio.to_thread(token_map.get, chain, token)
