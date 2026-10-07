"""Named job cursors: where a bounded background pass got to.

Moved here from `autonomous/patterns/ledger.py` when the pattern layer was
retired. The table kept its old name, `pattern_cursors`, on purpose: it holds
the live `relations:funding` and `funding:flags` cursors that
`services/wallet_intel.py` resumes from, and the `nansen:*` cadence stamps.
Renaming or dropping it would reset both wallet-intelligence cursors to zero,
which means a full rebuild of the relationship graph and a re-read of every
funding edge on the next pass -- the retirement must not cost the jobs that
survived it.

One row per (job, chain). `chain` is '' for a job that is not per-chain.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe


@safe({"cursor_ts": 0, "cursor_id": 0})
def cursor(job: str, chain: str = "") -> dict:
    """The stored position of one job, or zeros when it has never run."""
    return engine.one("SELECT * FROM pattern_cursors WHERE job=? AND chain=?",
                      (str(job), str(chain or ""))) or {"cursor_ts": 0,
                                                        "cursor_id": 0}


@safe(False)
def advance(job: str, chain: str = "", *, ts: int = 0, row_id: int = 0,
            state=None, error: str | None = None) -> bool:
    """Move a job's cursor. Never backwards in time.

    `GREATEST` keeps a slow pass that finishes after a faster one from
    rewinding the cursor, and the id only moves with a timestamp that did
    not go back, so the pair always describes one position.
    """
    now = int(time.time())
    return engine.execute(
        "INSERT INTO pattern_cursors(job,chain,cursor_ts,cursor_id,state,"
        "runs,last_error,updated_at) VALUES(?,?,?,?,?,1,?,?) "
        "ON CONFLICT (job, chain) DO UPDATE SET "
        "cursor_ts=GREATEST(excluded.cursor_ts, pattern_cursors.cursor_ts), "
        "cursor_id=CASE WHEN excluded.cursor_ts>=pattern_cursors.cursor_ts "
        "THEN excluded.cursor_id ELSE pattern_cursors.cursor_id END, "
        "state=COALESCE(excluded.state, pattern_cursors.state), "
        "runs=pattern_cursors.runs+1, last_error=excluded.last_error, "
        "updated_at=excluded.updated_at",
        (str(job), str(chain or ""), int(ts), int(row_id),
         engine.encode(state) if state is not None else None,
         str(error)[:200] if error else None, now), write=True)
