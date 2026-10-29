"""Built dashboard pages kept across a restart.

The owner (2026-10-29): "slow", with All wallets on its skeleton right after
a release. The heavy pages (All wallets' list, Good wallets' win-rate
records) are built once and served from memory -- and memory is empty after
every deploy, so the first visitor after each release paid the whole build
(30-80 s on production) while the new process's boot passes held the disk.

A snapshot is the last built copy, gzipped JSON in `schema_meta`, written
off the request (by the build that made it) and read once per process. The
reader serves it as an OLD copy while one rebuild runs behind it -- never as
fresh. It lives in the store, not beside it, so a store only ever sees its
own pages (a test's fresh store has none).
"""
from __future__ import annotations

import base64
import gzip
import json
import time

from data import engine
from data.repo import safe

PREFIX = "page_snapshot:"


@safe(False)
def save(name: str, payload, built_at: float | None = None) -> bool:
    """Keep `payload` (JSON-able) as `name`'s snapshot, built at `built_at`.
    The encoding happens before the write, outside the store's lock."""
    blob = gzip.compress(json.dumps(
        {"built_at": float(built_at or time.time()), "payload": payload},
        default=str, separators=(",", ":")).encode("utf-8"), 6)
    return engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (PREFIX + name, base64.b64encode(blob).decode("ascii"),
         int(time.time())), write=True)


@safe(None)
def load(name: str) -> tuple[float, object] | None:
    """(built_at, payload) of `name`'s snapshot, or None when there is none
    or it will not decode."""
    raw = engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                        (PREFIX + name,), default=None)
    if not raw:
        return None
    doc = json.loads(gzip.decompress(base64.b64decode(raw)).decode("utf-8"))
    return float(doc["built_at"]), doc["payload"]
