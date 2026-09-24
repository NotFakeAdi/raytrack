"""Nansen's answers, in RayTrack's words -- and the ledger of what they cost.

Nothing downstream of this module sees a Nansen key name. A holder list
becomes counts with a sample; a net flow record becomes one fact per window;
a label becomes a row with its raw text kept beside the normalized flags.
The rule is the one `intel/` already follows: the provider's schema stops
at the adapter, and what travels is RayTrack vocabulary.

Two things here are load-bearing:

  * **The fact key IS the dedupe identity** (§5). Endpoint, chain, subject,
    fact name, timeframe and point-in-time anchor. The scan, the dashboard,
    the wallet page and the learning worker asking the same question find
    the same row, which is the difference between one request and four.
  * **Nothing found is UNKNOWN.** An empty holder list is not zero holders
    and an unlabelled wallet is not a wallet known to be ordinary. Every
    write goes through a data state and there is no path that stores a
    count of 0 for an answer nobody gave.
"""
from __future__ import annotations

import hashlib
import time

from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract as nc
from . import pit


def _now() -> int:
    return int(time.time())


def fact_key(endpoint: str, chain: str, subject: str, name: str, *,
             timeframe: str | None = None,
             as_of_date: str | None = None) -> str:
    """The identity of one enrichment question.

    The timeframe and the as-of are IN the key. Leaving either out is how
    a 1h net flow overwrites a 24h one and a reconstruction of March
    overwrites a reconstruction of April, both silently.
    """
    raw = "|".join((
        str(endpoint), str(chain or "").lower(), str(subject or ""),
        str(name), str(timeframe or ""), str(as_of_date or ""),
        str(nc.ENRICHMENT_SCHEMA_VERSION)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def request_hash(endpoint: str, body: dict) -> str:
    """Identity of one outbound request, for the call ledger."""
    try:
        flat = repr(sorted((k, repr(v)) for k, v in (body or {}).items()))
    except Exception:                                        # noqa: BLE001
        flat = repr(body)
    return hashlib.sha256(
        f"{endpoint}|{flat}".encode("utf-8")).hexdigest()[:40]


# ------------------------------------------------------------- the store ----

@safe(False)
def put(chain: str, subject_type: str, subject: str, name: str, *,
        endpoint: str, state: str, value=None, value_text: str | None = None,
        payload=None, sample: int | None = None, timeframe: str | None = None,
        as_of_date: str | None = None, requested_as_of_ts: int | None = None,
        provider_reference_ts: int | None = None,
        staleness_s: int | None = None, request_id: str | None = None,
        credits: float | None = None, now: int | None = None) -> bool:
    """One normalized fact. Upsert on identity; the clocks always move.

    `COALESCE(excluded.x, table.x)` on the provider-supplied columns, the
    house rule: a later answer that could not read the credit cost must not
    blank the one that could.
    """
    if state not in nc.STATES:
        return False
    now = int(now or _now())
    stamp = pit.stamp(endpoint, provider_reference_ts=provider_reference_ts,
                      staleness_s=staleness_s, now=now)
    subject = (norm_address(chain, subject) if subject_type == "address"
               else norm_address(chain, subject))
    key = fact_key(endpoint, chain, subject, name, timeframe=timeframe,
                   as_of_date=as_of_date)
    return bool(engine.execute(
        "INSERT INTO nansen_facts(fact_key,chain,subject_type,subject,name,"
        "timeframe,source,endpoint,value,value_text,payload,sample,"
        "data_state,point_in_time,as_of_date,requested_as_of_ts,"
        "provider_reference_ts,retrieved_at,knowledge_ts,staleness_s,"
        "request_id,credits,schema_version,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (fact_key) DO UPDATE SET "
        "value=excluded.value, value_text=excluded.value_text, "
        "payload=excluded.payload, sample=excluded.sample, "
        "data_state=excluded.data_state, "
        "provider_reference_ts=COALESCE(excluded.provider_reference_ts, "
        "nansen_facts.provider_reference_ts), "
        "retrieved_at=excluded.retrieved_at, "
        "knowledge_ts=excluded.knowledge_ts, "
        "staleness_s=COALESCE(excluded.staleness_s, "
        "nansen_facts.staleness_s), "
        "request_id=COALESCE(excluded.request_id, nansen_facts.request_id), "
        "credits=COALESCE(excluded.credits, nansen_facts.credits), "
        "updated_at=excluded.updated_at",
        (key, (chain or "").lower(), subject_type, subject, name, timeframe,
         nc.SOURCE, endpoint,
         (float(value) if value is not None else None), value_text,
         engine.encode(payload) if payload is not None else None,
         (int(sample) if sample is not None else None), state,
         1 if stamp["point_in_time_supported"] else 0, as_of_date,
         (int(requested_as_of_ts) if requested_as_of_ts else None),
         stamp["provider_reference_ts"], stamp["retrieved_at"],
         stamp["knowledge_ts"], stamp["staleness_s"], request_id,
         (float(credits) if credits is not None else None),
         nc.ENRICHMENT_SCHEMA_VERSION, now), write=True))


@safe(None)
def get(chain: str, subject: str, name: str, *, endpoint: str,
        timeframe: str | None = None, as_of_date: str | None = None):
    key = fact_key(endpoint, chain, norm_address(chain, subject), name,
                   timeframe=timeframe, as_of_date=as_of_date)
    row = engine.one("SELECT * FROM nansen_facts WHERE fact_key=?", (key,))
    if not row:
        return None
    out = dict(row)
    out["payload"] = engine.decode(out.get("payload"))
    return out


def fresh(row: dict | None, ttl: int) -> bool:
    """Is a stored fact still inside its window?

    A stale fact is not discarded -- `nansen.enrich` will serve it with its
    age and the STALE state rather than spending a request, which is the
    whole point of storing it.
    """
    if not row:
        return False
    if row.get("point_in_time"):
        return True          # a reconstructed past day cannot go stale
    return (_now() - int(row.get("retrieved_at") or 0)) < int(ttl)


@safe([])
def for_subject(chain: str, subject: str, limit: int = 60) -> list[dict]:
    """Everything Nansen has said about one subject, newest first."""
    rows = engine.query(
        "SELECT name, timeframe, value, value_text, sample, data_state, "
        "endpoint, point_in_time, as_of_date, provider_reference_ts, "
        "retrieved_at, knowledge_ts, staleness_s, credits "
        "FROM nansen_facts WHERE chain=? AND subject=? "
        "ORDER BY retrieved_at DESC LIMIT ?",
        ((chain or "").lower(), norm_address(chain, subject),
         int(limit))) or []
    return [dict(r) for r in rows]


# -------------------------------------------------------------- labels ------

def classify(label: str, category: str | None, kind) -> dict:
    """Normalize a label WITHOUT deciding what it is worth.

    The raw text is what is stored and what is shown; these flags are only
    a way to ask "is this in the Smart Money family" without every caller
    writing its own substring match. §18: no label makes a wallet good, and
    nothing downstream may read `is_smart_money` as a verdict.

    The hints are substrings rather than an enumeration on purpose. A
    hardcoded list of today's label names would silently stop matching the
    day Nansen renames one, and a wallet would quietly cease to be Smart
    Money with nothing in the logs.
    """
    text = " ".join(str(x or "").lower() for x in
                    ([label, category] + list(kind or []
                                              if isinstance(kind, (list, tuple))
                                              else [kind])))
    return {
        "is_smart_money": any(h in text for h in nc.SMART_MONEY_HINTS),
        "is_service": any(h in text for h in nc.SERVICE_HINTS),
    }


@safe(0)
def put_labels(chain: str, address: str, rows: list, *,
               endpoint: str = "labels_wallet", state: str = nc.AVAILABLE,
               provider_reference_ts: int | None = None,
               now: int | None = None) -> int:
    """Store the labels for one address. `first_observed` never moves.

    Written once and never rewritten, the same rule as `funding_edges`:
    when RayTrack first saw a label is a fact about RayTrack, and a
    re-fetch that moved it would erase the only stamp that answers "did we
    know this before the alert".
    """
    now = int(now or _now())
    addr = norm_address(chain, address)
    stamp = pit.stamp(endpoint, provider_reference_ts=provider_reference_ts,
                      now=now)
    n = 0
    for r in (rows or []):
        if not isinstance(r, dict):
            continue
        label = str(r.get("label") or "").strip()
        if not label:
            continue
        cat = r.get("category")
        kind = r.get("kind")
        flags = classify(label, cat, kind)
        n += 1 if engine.execute(
            "INSERT INTO nansen_labels(chain,address,label,category,kind,"
            "is_smart_money,is_service,source,endpoint,data_state,"
            "provider_reference_ts,retrieved_at,knowledge_ts,first_observed,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,address,label) DO UPDATE SET "
            "category=COALESCE(excluded.category, nansen_labels.category), "
            "kind=COALESCE(excluded.kind, nansen_labels.kind), "
            "is_smart_money=excluded.is_smart_money, "
            "is_service=excluded.is_service, "
            "data_state=excluded.data_state, "
            "retrieved_at=excluded.retrieved_at, "
            "knowledge_ts=excluded.knowledge_ts, "
            "updated_at=excluded.updated_at",
            ((chain or "").lower(), addr, label,
             (str(cat) if cat else None),
             engine.encode(kind) if kind is not None else None,
             1 if flags["is_smart_money"] else 0,
             1 if flags["is_service"] else 0,
             nc.SOURCE, endpoint, state, stamp["provider_reference_ts"],
             stamp["retrieved_at"], stamp["knowledge_ts"], now, now),
            write=True) else 0
    return n


@safe({})
def labels_for(chain: str, addresses: list, *, before: int | None = None
               ) -> dict:
    """Stored labels for a set of addresses. NO provider call.

    `before` bounds on `knowledge_ts`, which is what makes this usable from
    the point-in-time layer: a label retrieved after T0 is excluded rather
    than quietly included because it happens to be in the table now.
    """
    wanted = [norm_address(chain, a) for a in (addresses or []) if a]
    if not wanted:
        return {}
    out: dict[str, list] = {}
    # Chunked: an IN list of sixty is fine and an IN list of six hundred is
    # a parameter-limit failure on one backend and a slow scan on the other.
    for i in range(0, len(wanted), 60):
        part = wanted[i:i + 60]
        marks = ",".join("?" * len(part))
        where = f"chain=? AND address IN ({marks})"
        args: list = [(chain or "").lower(), *part]
        if before:
            where += " AND knowledge_ts <= ?"
            args.append(int(before))
        for r in (engine.query(
                f"SELECT address, label, category, is_smart_money, "
                f"is_service, data_state, retrieved_at, knowledge_ts, "
                f"first_observed FROM nansen_labels WHERE {where} "
                f"LIMIT 2000", tuple(args)) or []):
            out.setdefault(r["address"], []).append(dict(r))
    return out


# ------------------------------------------------------------ call ledger ---

# §2: what every call captures. The durable one -- `data.usage` counts calls
# for the cost page, and this keeps the detail that only matters for Nansen:
# which endpoint, what it was about, what it was quoted, and the provider's
# own request id for when support asks.

ERROR_CLASSES = {
    "unavailable": "not configured, switched off, or over budget",
    "rate_limited": "the provider refused for pace",
    "unsupported": "the plan or the chain does not serve this",
    "failed": "the provider errored or could not be reached",
    "ok": "answered",
}


@safe(False)
def record_call(endpoint: str, *, chain: str | None, subject: str | None,
                state: str, http_status: int | None = None,
                latency_ms: int | None = None, credits: float | None = None,
                request_id: str | None = None, cached: bool = False,
                why: str | None = None, body: dict | None = None,
                now: int | None = None) -> bool:
    return bool(engine.execute(
        "INSERT INTO nansen_calls(endpoint,chain,subject,request_hash,state,"
        "http_status,latency_ms,credits,request_id,ok,cached,error_class,"
        "why,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (endpoint, (chain or "").lower() or None, (subject or "")[:120] or None,
         request_hash(endpoint, body or {}), state,
         (int(http_status) if http_status else None),
         (int(latency_ms) if latency_ms is not None else None),
         (float(credits) if credits is not None else None),
         request_id, 1 if state == "ok" else 0, 1 if cached else 0,
         state if state in ERROR_CLASSES else "failed",
         (why or "")[:200] or None, int(now or _now())), write=True))


@safe({})
def call_summary(hours: int = 24) -> dict:
    """What the cost page reads. Requests and CREDITS -- never dollars."""
    since = _now() - int(hours) * 3600
    rows = engine.query(
        "SELECT endpoint, state, COUNT(*) AS n, SUM(cached) AS cached, "
        "SUM(credits) AS credits, AVG(latency_ms) AS ms "
        "FROM nansen_calls WHERE created_at >= ? GROUP BY endpoint, state",
        (since,)) or []
    by_endpoint: dict = {}
    totals = {"requests": 0, "cache_hits": 0, "ok": 0, "failed": 0,
              "rate_limited": 0, "unsupported": 0, "unavailable": 0}
    credits_seen = False
    credits_total = 0.0
    for r in rows:
        e = by_endpoint.setdefault(r["endpoint"], {
            "requests": 0, "cache_hits": 0, "credits": None, "by_state": {},
            "avg_latency_ms": None})
        n = int(r["n"] or 0)
        e["requests"] += n
        e["cache_hits"] += int(r["cached"] or 0)
        e["by_state"][r["state"]] = n
        if r["ms"] is not None:
            e["avg_latency_ms"] = round(float(r["ms"]), 1)
        if r["credits"] is not None:
            credits_seen = True
            credits_total += float(r["credits"])
            e["credits"] = round((e["credits"] or 0.0) + float(r["credits"]), 4)
        totals["requests"] += n
        totals["cache_hits"] += int(r["cached"] or 0)
        if r["state"] in totals:
            totals[r["state"]] += n
    chains = {r["chain"]: r["n"] for r in (engine.query(
        "SELECT chain, COUNT(*) AS n FROM nansen_calls WHERE created_at >= ? "
        "GROUP BY chain", (since,)) or []) if r["chain"]}
    return {
        "window_hours": int(hours),
        "totals": totals,
        "by_endpoint": by_endpoint,
        "by_chain": chains,
        # None, not 0.0. A credit total of zero across a hundred calls is a
        # claim that they were free; an absent one says nothing was quoted.
        "credits": round(credits_total, 4) if credits_seen else None,
        "credits_are_provider_quoted": True,
        "dollars": None,
        "why_no_dollars": (
            "Nansen bills in credits. The credit-to-dollar rate belongs to "
            "a plan this process cannot read, so a dollar figure here would "
            "be invented"),
        "error_classes": ERROR_CLASSES,
    }


@safe({})
def health() -> dict:
    """Counts the provider health block needs, from the durable ledger."""
    last = engine.one(
        "SELECT MAX(created_at) AS at FROM nansen_calls") or {}
    last_ok = engine.one(
        "SELECT MAX(created_at) AS at FROM nansen_calls WHERE ok=1") or {}
    last_err = engine.one(
        "SELECT created_at AS at, endpoint, state, why FROM nansen_calls "
        "WHERE ok=0 ORDER BY created_at DESC LIMIT 1") or {}
    return {
        "last_request": last.get("at"),
        "last_success": last_ok.get("at"),
        "last_error_at": last_err.get("at"),
        "last_error": ((f"{last_err.get('state')}: {last_err.get('why')}"
                        if last_err.get("at") else None)),
        "facts": engine.scalar("SELECT COUNT(*) AS n FROM nansen_facts",
                               default=0),
        "labels": engine.scalar("SELECT COUNT(*) AS n FROM nansen_labels",
                                default=0),
    }
