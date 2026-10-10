"""The only thing in this repo that spends a Nansen credit on its own.

Everything else reads what this bought. Bounded per pass, cursor-backed,
resumable, and wrapped so a failure is a counter rather than a crash.

Three properties are worth stating because they are what make this safe to
leave running:

  * **Off is off.** With `NANSEN_ENABLED` unset the pass returns immediately
    and opens no socket. A test asserts that by removing the socket
    constructor and running a full pass.
  * **A ceiling per pass.** `NANSEN_MAX_PER_PASS` requests, and the pass
    reports what it spent and what it refused. A pass that hit its ceiling
    says so rather than looking like a pass that found nothing.
  * **Selective.** It enriches scans that already look worth enriching --
    enough holders read, enough of them notable -- and it never walks the
    whole ledger. `should_enrich_token` owns that decision and reports it.
"""
from __future__ import annotations

import asyncio
import time

from data import engine
from data.repo import safe

from . import contract as nc
from . import enrich, facts, gate

# A pass looks back this far for scans worth enriching. Not a cursor over
# all history: the useful window for outside identity on a token somebody
# scanned is days, and re-walking a year of the ledger would spend the
# budget on contracts nobody has thought about since.
LOOKBACK_S = 3 * 86400

CADENCE = {
    "scans": 300,          # enrich recently scanned tokens
    "reconcile": 1800,     # free: compares what is already stored
}

# The whole pass. Nansen's own timeout is 20s, so this is sized to let two
# sequential requests finish rather than to fit the ceiling -- a pass that
# runs out of time resumes, and a pass that runs out of budget stops.
PASS_BUDGET_S = 25.0

_STATE = {"passes": 0, "started_at": 0, "errors": 0, "last_error": None,
          "last_pass": {}, "last_pass_ts": None, "last_pass_ms": None}


def _now() -> int:
    return int(time.time())


def _ledger():
    """The shared job-cursor store (`data/cursors.py`).

    It lived in the retired pattern layer; the `nansen:*` cadence stamps
    are rows in the same `pattern_cursors` table, which survived it.
    """
    from data import cursors
    return cursors


def _due(job: str, now: int) -> bool:
    got = _ledger().cursor(f"nansen:{job}") or {}
    return (now - int(got.get("cursor_ts") or 0)) >= CADENCE.get(job, 900)


def _touch(job: str, now: int, state=None) -> None:
    _ledger().advance(f"nansen:{job}", ts=now, state=state)


@safe({"state": "ERROR"})
def candidates(limit: int = 20, now: int | None = None) -> list[dict]:
    """Recent finished scans that have no Nansen fact for their token yet.

    The anti-join is the bound. Without it this would re-offer the same
    tokens every pass, and the ceiling would be spent re-buying answers
    already on disk -- which is the exact failure `nansen.enrich` exists to
    prevent, arriving from the other direction.

    HOLDER SCANS ONLY. A top-traders walk records its own run row with
    holders_read and notable NULL, and it finishes AFTER the scan that asked
    for it -- so it came first here, was refused as "the scan read 0
    holders", and the UNAVAILABLE marker it wrote then blocked the real
    scan's enrichment for good (the anti-join below never offers it again).
    A walk reads no holders; it is not a scan to enrich.
    """
    now = int(now or _now())
    rows = engine.query(
        "SELECT r.id, r.chain, r.token, r.holders_read, r.notable, "
        "r.finished_at FROM discovery_runs r "
        "LEFT JOIN nansen_facts f ON f.chain = r.chain "
        "  AND f.subject = r.token AND f.name = ? "
        "WHERE r.finished_at IS NOT NULL AND r.finished_at >= ? "
        "  AND COALESCE(r.source,'DASHBOARD')<>'TOPTRADERS' "
        "  AND f.id IS NULL "
        "ORDER BY r.finished_at DESC LIMIT ?",
        ("nansen_labeled_holder_share", now - LOOKBACK_S, int(limit))) or []
    return [dict(r) for r in rows]


async def _scans(budget: "gate.Budget", now: int, deadline: float) -> dict:
    """Enrich the tokens of recent scans worth enriching."""
    m = {"considered": 0, "enriched": 0, "skipped": 0, "failed": 0,
         "why_skipped": {}}
    for run in candidates(limit=max(1, budget.left() * 2), now=now):
        if budget.left() <= 0 or time.monotonic() > deadline:
            break
        m["considered"] += 1
        decision = enrich.should_enrich_token(run, [])
        if not decision["enrich"]:
            m["skipped"] += 1
            key = decision["why"][:60]
            m["why_skipped"][key] = m["why_skipped"].get(key, 0) + 1
            # A token refused for being too thin is refused for good, and
            # a marker fact records that so the next pass does not consider
            # it again. UNAVAILABLE with a reason, never a count of zero.
            facts.put(run["chain"], "token", run["token"],
                      "nansen_labeled_holder_share",
                      endpoint="token_holders", state=nc.UNAVAILABLE,
                      value_text=decision["why"], now=now)
            continue
        try:
            got = await enrich.token_holders(
                run["chain"], run["token"], budget=budget,
                reason=enrich.BY_SCAN)
            m["enriched"] += 1 if got.get("requested") else 0
        except Exception as e:                               # noqa: BLE001
            m["failed"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:100]}"
        await asyncio.sleep(0)
    return m


@safe({"state": "ERROR"})
def _reconcile(now: int, limit: int = 40) -> dict:
    """Compare what both sources already hold. Costs nothing.

    Reads only, so it runs whatever the budget says -- a reconciliation is
    an observation about two stored answers and never a reason to buy a
    third.
    """
    from . import reconcile as rec

    rows = engine.query(
        "SELECT DISTINCT chain, address FROM nansen_labels "
        "ORDER BY updated_at DESC LIMIT ?", (int(limit),)) or []
    n = 0
    for r in rows:
        if rec.wallet(r["chain"], r["address"], now=now):
            n += 1
    return {"reconciled": n}


async def pass_once(now: int | None = None) -> dict:
    """Run whatever is due, inside the budget. Returns what it did."""
    if not gate.enabled():
        return {"state": "OFF", "why": gate.REFUSALS["OFF"],
                "requests": 0}
    if not gate.configured():
        return {"state": "OFF", "why": gate.REFUSALS["NO_KEY"],
                "requests": 0}
    started = time.monotonic()
    deadline = started + PASS_BUDGET_S
    now = int(now or _now())
    if not _STATE["started_at"]:
        _STATE["started_at"] = now
    budget = gate.Budget(why="worker pass")
    m: dict = {"state": "RAN", "jobs": {}}

    if _due("scans", now):
        try:
            m["jobs"]["scans"] = await _scans(budget, now, deadline)
            _touch("scans", now, state=m["jobs"]["scans"])
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            m["jobs"]["scans"] = {"error": _STATE["last_error"]}
            # The cursor still moves. A job that raises every pass would
            # otherwise take the whole budget for ever.
            _touch("scans", now)

    if _due("reconcile", now):
        try:
            m["jobs"]["reconcile"] = _reconcile(now)
            _touch("reconcile", now, state=m["jobs"]["reconcile"])
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            m["jobs"]["reconcile"] = {"error": _STATE["last_error"]}
            _touch("reconcile", now)

    m["budget"] = budget.report()
    _STATE["passes"] += 1
    _STATE["last_pass"] = m
    _STATE["last_pass_ts"] = now
    _STATE["last_pass_ms"] = round((time.monotonic() - started) * 1000, 1)
    m["ms"] = _STATE["last_pass_ms"]
    return m


POLL_S = 120.0
OFF_POLL_S = 600.0


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S) -> None:
    """The loop. Polls slowly when switched off, and never crashes out."""
    while True:
        if stop is not None and stop.is_set():
            return
        try:
            got = await pass_once()
            wait = OFF_POLL_S if got.get("state") == "OFF" else poll
        except asyncio.CancelledError:
            raise
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            wait = OFF_POLL_S
        if stop is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait)
                return
            except asyncio.TimeoutError:
                continue
        await asyncio.sleep(wait)


@safe({})
def health() -> dict:
    """What `/health` and the provider page both read. No key, ever."""
    from providers import nansen as api

    now = _now()
    st = api.status()
    return {
        "enabled": gate.enabled(),
        "configured": gate.configured(),
        "state": st["state"],
        "why": st.get("why"),
        "env": st.get("env"),
        "passes": _STATE["passes"],
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "last_pass": _STATE["last_pass"],
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"] or st.get("last_error"),
        "cooldown_s": st.get("cooldown_s"),
        "allowlist": st.get("allowlist"),
        "chains": st.get("chains"),
        "next_due": {job: max(0, CADENCE[job] - (now - int(
            (_ledger().cursor(f"nansen:{job}") or {}).get("cursor_ts") or 0)))
            for job in CADENCE},
        "counters": gate.counters(),
        "spent_today": gate.spend_today(),
        "ledger": facts.health(),
        "schema_version": nc.ENRICHMENT_SCHEMA_VERSION,
        "note": nc.NOTE,
    }


def reset_for_tests() -> None:
    _STATE.update({"passes": 0, "started_at": 0, "errors": 0,
                   "last_error": None, "last_pass": {}, "last_pass_ts": None,
                   "last_pass_ms": None})
