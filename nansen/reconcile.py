"""Where the two sources overlap, and what to do when they differ: record it.

The temptation this module exists to resist is picking a winner. Nansen is
new, it is paid, and it is easy to assume the paid source is the right one --
which would quietly make every RayTrack figure it touches unfalsifiable,
because the two would never be seen to differ again.

So there is no winner column, no blended value and no "preferred source"
setting. There is a row saying both answers, the gap between them, and which
of six states describes the pair. A dashboard can show RayTrack, Nansen, the
difference and the two timestamps; a person decides what it means.

§19 is the sharp case, and it has two halves. RayTrack's canonical claim
that an ADDRESS is a service is the funding allowlist. `funding_edges.
is_exchange` is a different thing entirely -- an EDGE property meaning the
money came FROM a service -- and `repo.service_flags` was fixed once already
because one writer stamped it when either end matched, recording a wallet
cashing OUT to Binance as a wallet funded BY Binance.

So this module compares Nansen's label against the allowlist, records the
difference, and does not touch the edge flag at all. A label describes what
an address is; the flag describes where money went. Merging them would
re-introduce exactly the conflation that bug was.
"""
from __future__ import annotations

import hashlib
import time

from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract as nc
from . import facts

# How close two numbers have to be to AGREE. A relative tolerance, because
# a $40 gap on $50 and a $40 gap on $4,000,000 are not the same disagreement.
DEFAULT_TOLERANCE = 0.10

# Fields this layer knows how to compare. Named explicitly rather than
# discovered, for the same reason the calibration settings are: a sweep over
# "every field both sources have" would eventually compare two things that
# are not the same measurement and report a disagreement that is a category
# error.
FIELDS = {
    "wallet_identity": {
        "subject": "address",
        "asks": "what each source says this address IS",
        "kind": "claim",
    },
    "wallet_is_service": {
        "subject": "address",
        "asks": "whether this address is an exchange, custodian or bridge. "
                "RayTrack answers from its funding allowlist; the "
                "directional edge flag is a different question and is not "
                "compared, read or written here",
        "kind": "claim",
    },
    "token_holder_count": {
        "subject": "token",
        "asks": "how many holders each source read",
        "kind": "number",
    },
}


def _now() -> int:
    return int(time.time())


def _key(chain: str, subject: str, field: str) -> str:
    return hashlib.sha256(
        f"{(chain or '').lower()}|{subject}|{field}".encode("utf-8")
    ).hexdigest()[:40]


def compare_numbers(rt, nan, *, tolerance: float = DEFAULT_TOLERANCE) -> dict:
    """Two numbers, or the honest absence of one or both."""
    have_rt = rt is not None
    have_nan = nan is not None
    if not have_rt and not have_nan:
        return {"state": nc.RECON_UNAVAILABLE,
                "why": "neither source has a figure"}
    if have_rt and not have_nan:
        return {"state": nc.RAYTRACK_ONLY,
                "why": "Nansen has no figure for this"}
    if have_nan and not have_rt:
        return {"state": nc.NANSEN_ONLY,
                "why": "only Nansen has a figure, which makes it the only "
                       "answer and not the right one"}
    rt, nan = float(rt), float(nan)
    diff = nan - rt
    base = max(abs(rt), abs(nan))
    pct = (abs(diff) / base) if base else 0.0
    if pct <= tolerance:
        return {"state": nc.AGREE, "difference": diff, "difference_pct": pct,
                "why": f"within {round(tolerance * 100)}%"}
    return {"state": nc.DISAGREE, "difference": diff, "difference_pct": pct,
            "why": f"{round(pct * 100)}% apart, which is outside the "
                   f"{round(tolerance * 100)}% tolerance. Recorded, not "
                   f"resolved"}


def compare_claims(rt_claim, nan_claim, *, incompatible=False) -> dict:
    """Two assertions about what something IS.

    `CONFLICT` rather than `DISAGREE` when the two cannot both be true.
    Averaging is not available here, which is the point: a number can be
    split the difference and a claim cannot.
    """
    if rt_claim is None and nan_claim is None:
        return {"state": nc.RECON_UNAVAILABLE,
                "why": "neither source makes a claim"}
    if nan_claim is None:
        return {"state": nc.RAYTRACK_ONLY, "why": "Nansen makes no claim"}
    if rt_claim is None:
        return {"state": nc.NANSEN_ONLY,
                "why": "only Nansen makes a claim, which is evidence and "
                       "not a RayTrack truth assertion"}
    if str(rt_claim).strip().lower() == str(nan_claim).strip().lower():
        return {"state": nc.AGREE, "why": "the two claims match"}
    if incompatible:
        return {"state": nc.CONFLICT,
                "why": "the two sources make claims that cannot both be "
                       "true. This needs a person, not an average"}
    return {"state": nc.DISAGREE,
            "why": "the two describe it differently. Both are kept"}


@safe(False)
def record(chain: str, subject_type: str, subject: str, field: str, *,
           raytrack_value=None, raytrack_text=None,
           raytrack_state: str = nc.UNKNOWN,
           nansen_value=None, nansen_text=None,
           nansen_state: str = nc.UNKNOWN,
           verdict: dict | None = None, tolerance: float | None = None,
           nansen_endpoint: str | None = None,
           nansen_retrieved_at: int | None = None,
           now: int | None = None) -> bool:
    """One reconciliation row. Upserted on identity; nothing is resolved."""
    v = verdict or {}
    if v.get("state") not in nc.RECONCILIATION:
        return False
    now = int(now or _now())
    subj = norm_address(chain, subject)
    return bool(engine.execute(
        "INSERT INTO nansen_reconciliations(recon_key,chain,subject_type,"
        "subject,field,raytrack_value,raytrack_text,raytrack_state,"
        "nansen_value,nansen_text,nansen_state,difference,difference_pct,"
        "tolerance,state,why,nansen_endpoint,nansen_retrieved_at,"
        "computed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (recon_key) DO UPDATE SET "
        "raytrack_value=excluded.raytrack_value, "
        "raytrack_text=excluded.raytrack_text, "
        "raytrack_state=excluded.raytrack_state, "
        "nansen_value=excluded.nansen_value, "
        "nansen_text=excluded.nansen_text, "
        "nansen_state=excluded.nansen_state, "
        "difference=excluded.difference, "
        "difference_pct=excluded.difference_pct, "
        "state=excluded.state, why=excluded.why, "
        "nansen_endpoint=COALESCE(excluded.nansen_endpoint, "
        "nansen_reconciliations.nansen_endpoint), "
        "nansen_retrieved_at=COALESCE(excluded.nansen_retrieved_at, "
        "nansen_reconciliations.nansen_retrieved_at), "
        "computed_at=excluded.computed_at",
        (_key(chain, subj, field), (chain or "").lower(), subject_type, subj,
         field,
         (float(raytrack_value) if raytrack_value is not None else None),
         raytrack_text, raytrack_state,
         (float(nansen_value) if nansen_value is not None else None),
         nansen_text, nansen_state,
         (float(v["difference"]) if v.get("difference") is not None else None),
         (float(v["difference_pct"])
          if v.get("difference_pct") is not None else None),
         (float(tolerance) if tolerance is not None else None),
         v["state"], (v.get("why") or "")[:200] or None,
         nansen_endpoint,
         (int(nansen_retrieved_at) if nansen_retrieved_at else None),
         now), write=True))


@safe({})
def wallet(chain: str, address: str, *, now: int | None = None) -> dict:
    """Reconcile what both sources say one address IS. Reads only.

    No provider call: this compares what is already stored on each side, so
    it is free and can run on any page. A subject Nansen has never been
    asked about comes back RAYTRACK_ONLY, which is a true statement about
    the pair and not a gap.
    """
    addr = norm_address(chain, address)
    rt = engine.one(
        "SELECT label, source FROM wallet_classifications "
        "WHERE chain=? AND wallet=? ORDER BY confidence DESC, last_seen DESC "
        "LIMIT 1", ((chain or "").lower(), addr)) or {}
    try:
        from audit.known_services import is_known_funding_service as known
        rt_service = bool(known(chain, addr))
        rt_service_known = True
    except Exception:                                        # noqa: BLE001
        rt_service, rt_service_known = False, False
    stored = (facts.labels_for(chain, [addr]) or {}).get(addr, [])

    nan_label = stored[0]["label"] if stored else None
    nan_service = any(r.get("is_service") for r in stored) if stored else None
    retrieved = max((int(r.get("retrieved_at") or 0) for r in stored),
                    default=0) or None

    out = {"chain": (chain or "").lower(), "address": addr, "fields": {}}

    ident = compare_claims((rt.get("label") or "").strip() or None, nan_label)
    record(chain, "address", addr, "wallet_identity",
           raytrack_text=(rt.get("label") or None),
           raytrack_state=nc.AVAILABLE if rt.get("label") else nc.UNKNOWN,
           nansen_text=nan_label,
           nansen_state=nc.AVAILABLE if stored else nc.UNKNOWN,
           verdict=ident, nansen_endpoint="labels_wallet",
           nansen_retrieved_at=retrieved, now=now)
    out["fields"]["wallet_identity"] = {
        **ident, "raytrack": (rt.get("label") or None), "nansen": nan_label,
        "asks": FIELDS["wallet_identity"]["asks"]}

    # THE §19 CASE. RayTrack's canonical service claim is the allowlist,
    # which is about the ADDRESS. `funding_edges.is_exchange` is a
    # DIFFERENT and directional thing -- it means the money came FROM a
    # service -- and nothing here reads or writes it. A Nansen label
    # cannot set either one: a label describes what an address is, and the
    # edge flag describes where money went, and merging them is the exact
    # conflation `repo.service_flags` was fixed to stop.
    svc = compare_claims(
        ("service" if rt_service else "ordinary") if rt_service_known
        else None,
        None if nan_service is None else ("service" if nan_service
                                          else "ordinary"))
    if svc["state"] == nc.DISAGREE:
        svc = {**svc, "why": "RayTrack's allowlist and Nansen's label are "
                             "two sources on the same question and they "
                             "differ. Recorded; neither is changed, and "
                             "the directional edge flag is not touched at "
                             "all"}
    record(chain, "address", addr, "wallet_is_service",
           raytrack_text=("service" if rt_service else "ordinary")
           if rt_service_known else None,
           raytrack_state=nc.AVAILABLE if rt_service_known else nc.UNKNOWN,
           nansen_text=(None if nan_service is None
                        else ("service" if nan_service else "ordinary")),
           nansen_state=nc.AVAILABLE if stored else nc.UNKNOWN,
           verdict=svc, nansen_endpoint="labels_wallet",
           nansen_retrieved_at=retrieved, now=now)
    out["fields"]["wallet_is_service"] = {
        **svc, "raytrack": rt_service, "nansen": nan_service,
        "asks": FIELDS["wallet_is_service"]["asks"],
        "raytrack_flag_is_directional": True}

    out["never_blended"] = nc.NEVER_BLENDED
    out["meaning"] = nc.RECONCILIATION_MEANING
    return out


@safe({})
def report(limit: int = 100, state: str | None = None) -> dict:
    """What disagrees, for the dashboard. Never resolved here either."""
    where, args = ["1=1"], []
    if state:
        where.append("state=?")
        args.append(state)
    rows = engine.query(
        f"SELECT chain, subject_type, subject, field, raytrack_value, "
        f"raytrack_text, raytrack_state, nansen_value, nansen_text, "
        f"nansen_state, difference, difference_pct, state, why, "
        f"nansen_endpoint, nansen_retrieved_at, computed_at "
        f"FROM nansen_reconciliations WHERE {' AND '.join(where)} "
        f"ORDER BY computed_at DESC LIMIT ?", (*args, int(limit))) or []
    counts = {r["state"]: r["n"] for r in (engine.query(
        "SELECT state, COUNT(*) AS n FROM nansen_reconciliations "
        "GROUP BY state") or [])}
    return {
        "rows": [dict(r) for r in rows],
        "by_state": counts,
        "states": list(nc.RECONCILIATION),
        "meaning": nc.RECONCILIATION_MEANING,
        "fields": FIELDS,
        "never_blended": nc.NEVER_BLENDED,
        "tolerance": DEFAULT_TOLERANCE,
    }
