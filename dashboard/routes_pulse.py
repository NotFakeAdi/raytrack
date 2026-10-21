"""The Pulse's two routes: the ring as JSON, and the ring as a live stream.

Included by `dashboard/api.py` with one line (each next-level lane keeps
its routes in its own module, so lanes never edit the same handler).

  GET /admin/api/pulse          the ring, presented, each event's outcome
                                since folded from the newest STORED price
                                (first paint, the slow refresh that ticks
                                the outcomes, a reconnect's catch-up)
  GET /admin/api/pulse/stream   newline-delimited JSON: hello, the backlog,
                                each new event as it is published, a beat
                                every 15s of quiet, bye after 10 minutes

The admin token is the Bearer HEADER on both, checked by the one `_auth`
every admin route uses. The stream is read with `fetch` + a ReadableStream
so the header goes with it -- an EventSource cannot send a header, and a
token in a query string is a token in every proxy log. No `token=`
parameter exists here on purpose.

Nothing here reads on the event loop: the GET builds in a worker thread
(`asyncio.to_thread`), and the stream reads nothing at all
(`services/pulse.py`). Nothing calls a provider.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from services import pulse

router = APIRouter(tags=["pulse"])


def _auth(authorization: str | None) -> None:
    # The admin API's own check, read at call time (no module copy of the
    # token, and no circular import at load).
    from dashboard.api import _auth as parent
    parent(authorization)


@router.get("/pulse")
async def pulse_page(cat: str = "all", limit: int = Query(100, ge=1, le=200),
                     after: int | None = None,
                     tz: int = Query(0, ge=-840, le=840),
                     authorization: str | None = Header(default=None)):
    """The ring for the Pulse page. `cat` is one of the page's segments
    (all / dormant / good / confluence / win); `after` returns only live
    events newer than that id (a stream that reconnected); `tz` is the
    viewer's offset in minutes east of UTC, so "today" is their day."""
    _auth(authorization)
    return await asyncio.to_thread(pulse.page, cat, limit, after, None, tz)


@router.get("/pulse/stream")
async def pulse_stream(request: Request, after: int | None = None,
                       boot: int | None = None,
                       authorization: str | None = Header(default=None)):
    """Live events as newline-delimited JSON, until the stream recycles.
    `boot` is the process the page's `after` came from: ids restart with
    every process, so an `after` from another boot is ignored. A 429 past
    `STREAM_MAX` open streams: the page then keeps its slow refresh and
    says it is not live."""
    _auth(authorization)
    if not pulse.capacity():
        raise HTTPException(status_code=429,
                            detail="too many live streams are open")

    async def gone() -> bool:
        return await request.is_disconnected()

    return StreamingResponse(
        pulse.stream(after, boot=boot, is_gone=gone),
        media_type="application/x-ndjson",
        # `Content-Encoding: identity` keeps app.py's GZipMiddleware out:
        # it buffers a streamed body inside its compressor, so a beat or an
        # event would sit unseen until kilobytes had piled up behind it.
        headers={"Cache-Control": "no-store", "Content-Encoding": "identity",
                 "X-Accel-Buffering": "no"})
