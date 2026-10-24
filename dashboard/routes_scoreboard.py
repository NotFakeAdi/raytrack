"""The Signal Scoreboard's one route (the next-level lane, 2026-10-21).

Included by `dashboard/api.py` with one line, like every next-level lane,
so two lanes never edit the same handler.

  GET /admin/api/scoreboard   hit rates (2x / 5x / 10x) by alert type, size,
                              wallet and week, for every window (7D / 30D /
                              90D) -- the page switches windows locally, so a
                              switch costs no request

The table is BUILT by `services/scoreboard.py` in a daemon thread every 30
minutes; this route copies the last one out, in a worker thread
(`asyncio.to_thread`), never on the event loop. Nothing here reads a ledger
or calls a provider. The admin token is the Bearer header, checked by the
admin API's own `_auth`.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Header

from services import scoreboard

router = APIRouter(tags=["scoreboard"])


def _auth(authorization: str | None) -> None:
    # The admin API's own check, read at call time (no module copy of the
    # token, and no circular import at load).
    from dashboard.api import _auth as parent
    parent(authorization)


@router.get("/scoreboard")
async def scoreboard_page(authorization: str | None = Header(default=None)):
    """The scoreboard as last built. The first read of a process waits for
    its first build (a few seconds at most, in the worker thread); after
    that a read never waits -- a due rebuild runs behind it."""
    _auth(authorization)
    return await asyncio.to_thread(scoreboard.page)
