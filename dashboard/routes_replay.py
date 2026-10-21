"""The wallet page's REPLAY card: one route, included by `dashboard/api.py`
with one line (each next-level lane keeps its routes in its own module).

  GET /admin/api/wallets/{chain}/{address}/replay?token=&stake=
      the picker of the wallet's traded tokens, one token's STORED candles
      with the wallet's buys and sells as markers, and the follow simulator
      at `stake` dollars per priced buy

The build is `services/wallet_replay.build`, run in that module's own small
pool (`submit`): a GET never replays a ledger on the event loop and never
calls a provider. It waits at most `WAIT_S` for the build and otherwise
answers "computing" -- the page asks again -- while the build finishes into
the cache. The admin token is the Bearer header, checked by the one `_auth`.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Header, HTTPException, Query

from services import wallet_replay as WR

router = APIRouter(tags=["wallet-replay"])


def _auth(authorization: str | None) -> None:
    # The admin API's own check, read at call time (no module copy of the
    # token, and no circular import at load).
    from dashboard.api import _auth as parent
    parent(authorization)


@router.get("/wallets/{chain}/{address}/replay")
async def wallet_replay(chain: str, address: str, token: str | None = None,
                        stake: float = Query(WR.STAKE_DEFAULT, ge=WR.STAKE_MIN,
                                             le=WR.STAKE_MAX),
                        authorization: str | None = Header(default=None)):
    """The replay card's one read. `token` picks the chart (default: the
    token the wallet put the most money into); `stake` is the simulator's
    dollars per priced buy."""
    _auth(authorization)
    from audit import chains as _chains
    if chain not in _chains.BY_KEY:
        raise HTTPException(400, f"unknown chain {chain!r}")
    fut = WR.submit(chain, address, token, stake)
    try:
        # Shielded: a slow build keeps going into the cache after this GET
        # gives up waiting, and the page's next ask finds it there.
        return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(fut)),
                                      WR.WAIT_S)
    except asyncio.TimeoutError:
        return WR.computing(chain, address)
