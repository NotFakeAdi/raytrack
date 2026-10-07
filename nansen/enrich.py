"""When to ask Nansen, and when the answer is already in the building.

§6 is the whole module: canonical RayTrack data, then existing providers,
then the stored fact, and only then a request. "Never call Nansen simply
because it is available" is easy to write and hard to keep, because the
natural shape of an enrichment function is `fetch(); return`, and that
shape spends a credit on every page load.

So every entry point here returns a decision as well as data. A caller can
always see whether a request happened, and if it did not, which rung of the
ladder answered -- which is also what makes "we are not spending anything"
provable rather than asserted.

NOTHING HERE RUNS ON THE SCAN PATH. A scan writes its rows and returns; the
enrichment worker reads them afterwards on its own budget. A Telegram card has never waited on Nansen and cannot
start to: §24 says a Nansen failure must not break `/scan`, and the only
way to guarantee that is for `/scan` not to call it.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address

from . import contract as nc
from . import facts, gate, pit

# How many holders of one token may be labelled individually. The holder
# endpoint returns labels for the whole page in ONE request, so this is only
# the fallback path; sixty individual label calls for one scan would be the
# most expensive thing this bot does and would look, from the outside, like
# a single scan getting slower.
MAX_INDIVIDUAL_LABELS = 8

# A token has to be worth a request. These are deliberately about what the
# SCAN already found rather than about the market: a token nobody looked at
# closely is not one to spend a credit on.
MIN_HOLDERS_FOR_TOKEN_ENRICHMENT = 8
MIN_NOTABLE_FOR_HOLDER_ENRICHMENT = 2

# Why an enrichment happened, kept on the result so a cost page can group by
# it. "What is the Nansen bill going on" is the question this answers.
#
# LEARNING and CASE were reasons too, for the learning layer's training
# examples and its case lab. Both went with that layer; a stored call row
# carrying either is still a true record of why that credit was spent.
BY_SCAN = "SCAN"
BY_INVESTIGATION = "INVESTIGATION"     # a person opened something
REASONS = (BY_SCAN, BY_INVESTIGATION)

# Priorities in `providers.core` terms. An operator's own investigation
# outranks a background pass, the same rule the v35 providers follow.
PRIORITY = {BY_INVESTIGATION: 1, BY_SCAN: 4}


def _now() -> int:
    return int(time.time())


def _skip(why: str, rung: str, **extra) -> dict:
    """A rung of the ladder answered. No request was made, and it says so."""
    return {"state": nc.UNAVAILABLE if rung == "refused" else nc.AVAILABLE,
            "requested": False, "answered_by": rung, "why": why, **extra}


# ----------------------------------------------------------- the ladder -----

def _stored(chain: str, subject: str, name: str, endpoint: str, *,
            timeframe: str | None = None, as_of_date: str | None = None):
    """Rung 3: what this layer already bought. Serves STALE rather than
    re-buying -- an old answer with its age attached is more useful than a
    blank, and far more useful than an identical answer bought twice."""
    row = facts.get(chain, subject, name, endpoint=endpoint,
                    timeframe=timeframe, as_of_date=as_of_date)
    if not row:
        return None, False
    return row, facts.fresh(row, gate.ttl_for(endpoint))


def _raytrack_knows_wallet(chain: str, address: str) -> dict:
    """Rungs 1 and 2 for a wallet: what RayTrack's own record already says.

    Deliberately conservative about what counts as "known". A row existing
    is not knowledge; a row with an identity on it is. Treating the first as
    the second would mean the layer never enriched anything, which is the
    failure mode that looks like it is working.
    """
    addr = norm_address(chain, address)
    # `wallet_classifications`, not a column on `wallets` -- a label in this
    # repo is a row with a SOURCE on it, because "gmgn said so" and "a
    # person said so" are different kinds of evidence and one column could
    # not hold the difference.
    row = engine.one(
        "SELECT label, source, confidence FROM wallet_classifications "
        "WHERE chain=? AND wallet=? ORDER BY confidence DESC, last_seen DESC "
        "LIMIT 1", ((chain or "").lower(), addr)) or {}
    label = (row.get("label") or "").strip()
    # The canonical service test is the allowlist, which is an ADDRESS-level
    # claim. `funding_edges.is_exchange` is a different thing -- an edge
    # property meaning the money came FROM a service -- and is never read
    # or written here.
    try:
        from audit.known_services import is_known_funding_service as known
        service = bool(known(chain, addr))
    except Exception:                                        # noqa: BLE001
        service = False
    return {
        "has_identity": bool(label),
        "label": label or None,
        "label_source": row.get("source"),
        "is_known_service": service,
        # A service already on the allowlist needs no outside identity: it
        # is the one case where the canonical answer is complete and an
        # enrichment would be a credit spent on a fact this bot holds.
        "settled": service,
    }


# ------------------------------------------------------------- wallets ------

async def wallet_labels(chain: str, address: str, *, budget=None,
                        reason: str = BY_SCAN, force: bool = False) -> dict:
    """Nansen's labels for one address, or the reason none were fetched.

    Returns a result whose `state` is a `nansen.contract` data state. An
    address Nansen has never labelled comes back UNKNOWN with an empty list
    -- not an empty list on its own, which would read as "no labels" and
    then as "ordinary wallet".
    """
    addr = norm_address(chain, address)
    ep = "labels_wallet"

    known = _raytrack_knows_wallet(chain, addr)
    if known["settled"] and not force:
        return _skip("RayTrack already identifies this as a service, which "
                     "is the fact an outside label would have supplied",
                     "canonical", labels=[], raytrack=known)

    stored = facts.labels_for(chain, [addr])
    row, is_fresh = _stored(chain, addr, "nansen_wallet_label_count", ep)
    if row and (is_fresh or not force):
        return {
            "state": (row["data_state"] if is_fresh else nc.STALE),
            "requested": False, "answered_by": "stored",
            "labels": stored.get(addr, []),
            "count": row.get("value"),
            "retrieved_at": row.get("retrieved_at"),
            "age_s": _now() - int(row.get("retrieved_at") or 0),
            "why": ("a stored answer inside its window" if is_fresh else
                    "a stored answer past its window, served with its age "
                    "rather than re-bought"),
        }

    refused = gate.may_spend(ep, chain, budget)
    if refused:
        return {**refused, "requested": False, "answered_by": "refused",
                "labels": stored.get(addr, [])}

    from providers import nansen as api
    t0 = time.time()
    res = await api.labels_wallet(chain, addr,
                                  priority=PRIORITY.get(reason, 5))
    ms = int((time.time() - t0) * 1000)
    return _finish_labels(chain, addr, res, ms, budget, ep, reason)


def _finish_labels(chain, addr, res, ms, budget, ep, reason) -> dict:
    from providers import nansen as api

    meta = res.meta or {}
    credits = meta.get("credits")
    facts.record_call(ep, chain=chain, subject=addr, state=res.state,
                      http_status=res.status, latency_ms=ms, credits=credits,
                      request_id=meta.get("request_id"), cached=res.cached,
                      why=res.why)
    if budget is not None and not res.cached:
        budget.note_spend(ep, credits)
    elif budget is not None:
        budget.note_cache_hit(ep)

    if not res.ok:
        # A provider failure is a fact about the provider. It is never
        # written as "this wallet has no labels".
        state = (nc.ERROR if res.state == "failed" else nc.UNAVAILABLE)
        facts.put(chain, "address", addr, "nansen_wallet_label_count",
                  endpoint=ep, state=state, credits=credits,
                  request_id=meta.get("request_id"))
        return {"state": state, "requested": True, "answered_by": "provider",
                "labels": [], "why": res.why, "reason": reason}

    rows = api.rows(res)
    facts.put_labels(chain, addr, rows, endpoint=ep,
                     state=nc.AVAILABLE if rows else nc.UNKNOWN)
    smart = any(facts.classify(r.get("label"), r.get("category"),
                               r.get("kind"))["is_smart_money"]
                for r in rows if isinstance(r, dict))
    facts.put(chain, "address", addr, "nansen_wallet_label_count",
              endpoint=ep, state=nc.AVAILABLE if rows else nc.UNKNOWN,
              value=len(rows), sample=len(rows), payload=rows[:20],
              credits=credits, request_id=meta.get("request_id"))
    facts.put(chain, "address", addr, "nansen_wallet_is_smart_money",
              endpoint=ep, state=nc.AVAILABLE if rows else nc.UNKNOWN,
              value=1.0 if smart else 0.0, sample=len(rows),
              credits=None)
    return {
        # An empty answer is UNKNOWN. Nansen not having labelled a wallet is
        # not evidence that the wallet is ordinary.
        "state": nc.AVAILABLE if rows else nc.UNKNOWN,
        "requested": True, "answered_by": "provider", "reason": reason,
        "labels": rows, "count": len(rows), "is_smart_money": smart,
        "why": (nc.NOTHING_FOUND_IS_NOT_A_FINDING if not rows
                else f"{len(rows)} label(s) from {ep}"),
    }


# --------------------------------------------------------------- tokens -----

def should_enrich_token(run: dict, holders: list) -> dict:
    """§10's trigger, as a decision with a reason attached.

    Selective by default. The expensive mistake this prevents is enriching
    on every scan: somebody pastes forty contracts into Telegram in an
    afternoon and the bill is forty times what anybody expected.
    """
    read = int((run or {}).get("holders_read") or 0)
    notable = int((run or {}).get("notable") or 0)
    if read < MIN_HOLDERS_FOR_TOKEN_ENRICHMENT:
        return {"enrich": False,
                "why": f"the scan read {read} holders, under the {
                    MIN_HOLDERS_FOR_TOKEN_ENRICHMENT} needed to be worth a "
                       f"request"}
    if notable < MIN_NOTABLE_FOR_HOLDER_ENRICHMENT:
        return {"enrich": False,
                "why": f"the scan found {notable} notable wallets, under "
                       f"the {MIN_NOTABLE_FOR_HOLDER_ENRICHMENT} that make "
                       f"outside identity worth buying"}
    return {"enrich": True,
            "why": f"{read} holders read and {notable} notable, so outside "
                   f"identity on them is worth one request"}


async def token_holders(chain: str, token: str, *, budget=None,
                        reason: str = BY_SCAN, limit: int = 100) -> dict:
    """Labelled holders in ONE request, which is the whole reason to prefer
    this call over labelling holders individually."""
    tok = norm_address(chain, token)
    ep = "token_holders"
    name = "nansen_labeled_holder_share"

    row, is_fresh = _stored(chain, tok, name, ep)
    if row and is_fresh:
        return {"state": row["data_state"], "requested": False,
                "answered_by": "stored", "payload": row.get("payload"),
                "why": "a stored answer inside its window"}

    refused = gate.may_spend(ep, chain, budget)
    if refused:
        return {**refused, "requested": False, "answered_by": "refused"}

    from providers import nansen as api
    t0 = time.time()
    res = await api.token_holders(chain, tok, limit=limit,
                                  priority=PRIORITY.get(reason, 5))
    ms = int((time.time() - t0) * 1000)
    meta = res.meta or {}
    credits = meta.get("credits")
    facts.record_call(ep, chain=chain, subject=tok, state=res.state,
                      http_status=res.status, latency_ms=ms, credits=credits,
                      request_id=meta.get("request_id"), cached=res.cached,
                      why=res.why)
    if budget is not None:
        (budget.note_cache_hit(ep) if res.cached
         else budget.note_spend(ep, credits))

    if not res.ok:
        state = nc.ERROR if res.state == "failed" else nc.UNAVAILABLE
        for n in (name, "nansen_smart_money_holders", "nansen_label_diversity"):
            facts.put(chain, "token", tok, n, endpoint=ep, state=state,
                      request_id=meta.get("request_id"))
        return {"state": state, "requested": True, "answered_by": "provider",
                "why": res.why}

    rows = [r for r in api.rows(res) if isinstance(r, dict)]
    got = summarise_holders(chain, rows)
    state = nc.AVAILABLE if rows else nc.UNKNOWN
    for n, v in (("nansen_labeled_holder_share", got["labeled_share"]),
                 ("nansen_smart_money_holders", got["smart_money"]),
                 ("nansen_label_diversity", got["label_diversity"])):
        facts.put(chain, "token", tok, n, endpoint=ep, state=state,
                  value=v, sample=got["sample"],
                  payload=got["labels"] if n == "nansen_labeled_holder_share"
                  else None,
                  credits=credits if n == "nansen_labeled_holder_share"
                  else None,
                  request_id=meta.get("request_id"))
    # The labels arrive on the holder rows, so they are stored per address
    # too -- one request that answers "who are these" for a whole page.
    for r in rows:
        addr = r.get("address")
        lab = (r.get("address_label") or "").strip()
        if addr and lab:
            facts.put_labels(chain, addr, [{"label": lab}],
                             endpoint=ep, state=nc.AVAILABLE)
    return {"state": state, "requested": True, "answered_by": "provider",
            "reason": reason, **got,
            "why": (nc.NOTHING_FOUND_IS_NOT_A_FINDING if not rows
                    else f"{got['sample']} holders read from {ep}")}


def summarise_holders(chain: str, rows: list) -> dict:
    """Holder rows -> RayTrack counts. No Nansen key names escape this."""
    sample = len(rows)
    labels: list[str] = []
    smart = 0
    cats: set = set()
    for r in rows:
        lab = (r.get("address_label") or "").strip()
        if not lab:
            continue
        labels.append(lab)
        flags = facts.classify(lab, None, None)
        if flags["is_smart_money"]:
            smart += 1
        cats.add(lab.lower())
    return {
        "sample": sample,
        "labeled": len(labels),
        # A share needs a denominator, and an empty page has none -- None,
        # never 0.0, which would read as "none of them were labelled".
        "labeled_share": (len(labels) / sample) if sample else None,
        "smart_money": float(smart) if sample else None,
        "label_diversity": float(len(cats)) if sample else None,
        "labels": sorted(set(labels))[:40],
    }


async def smart_money_netflow(chain: str, token: str, *, budget=None,
                              reason: str = BY_SCAN) -> dict:
    """Net flow by Smart Money. FOUR windows, stored as four facts.

    §11: a flow figure without its window is not a figure. The endpoint
    returns all four on one record, so this is one request that becomes
    four facts -- never one averaged one.
    """
    tok = norm_address(chain, token)
    ep = "smart_money_netflow"
    name = "nansen_smart_money_netflow_usd"

    windows = nc.ENDPOINTS[ep]["timeframes"]
    stored = {w: _stored(chain, tok, name, ep, timeframe=w) for w in windows}
    if all(row and ok for row, ok in stored.values()):
        return {"state": nc.AVAILABLE, "requested": False,
                "answered_by": "stored",
                "by_timeframe": {w: stored[w][0].get("value")
                                 for w in windows},
                "why": "every window is stored and inside its window"}

    refused = gate.may_spend(ep, chain, budget)
    if refused:
        return {**refused, "requested": False, "answered_by": "refused"}

    from providers import nansen as api
    t0 = time.time()
    res = await api.smart_money_netflow(chain, token=tok,
                                        priority=PRIORITY.get(reason, 5))
    ms = int((time.time() - t0) * 1000)
    meta = res.meta or {}
    credits = meta.get("credits")
    facts.record_call(ep, chain=chain, subject=tok, state=res.state,
                      http_status=res.status, latency_ms=ms, credits=credits,
                      request_id=meta.get("request_id"), cached=res.cached,
                      why=res.why)
    if budget is not None:
        (budget.note_cache_hit(ep) if res.cached
         else budget.note_spend(ep, credits))

    if not res.ok:
        state = nc.ERROR if res.state == "failed" else nc.UNAVAILABLE
        for w in windows:
            facts.put(chain, "token", tok, name, endpoint=ep, state=state,
                      timeframe=w, request_id=meta.get("request_id"))
        return {"state": state, "requested": True, "answered_by": "provider",
                "why": res.why}

    mine = None
    for r in api.rows(res):
        if not isinstance(r, dict):
            continue
        if norm_address(chain, r.get("token_address") or "") == tok:
            mine = r
            break
    by_tf: dict = {}
    for w in windows:
        v = (mine or {}).get(f"net_flow_{w}_usd")
        by_tf[w] = float(v) if v is not None else None
        facts.put(chain, "token", tok, name, endpoint=ep, timeframe=w,
                  state=nc.AVAILABLE if v is not None else nc.UNKNOWN,
                  value=by_tf[w],
                  sample=(int(mine.get("trader_count"))
                          if mine and mine.get("trader_count") is not None
                          else None),
                  credits=credits if w == windows[0] else None,
                  request_id=meta.get("request_id"))
    return {
        "state": nc.AVAILABLE if mine else nc.UNKNOWN,
        "requested": True, "answered_by": "provider", "reason": reason,
        "by_timeframe": by_tf,
        "trader_count": (mine or {}).get("trader_count"),
        "timeframe_note": nc.TIMEFRAME_IS_IDENTITY,
        "why": (nc.NOTHING_FOUND_IS_NOT_A_FINDING if not mine
                else "Smart Money net flow over four rolling windows"),
    }


async def token_flow(chain: str, token: str, *, timeframe: str = "1d",
                     budget=None, reason: str = BY_SCAN) -> dict:
    """Flow by wallet category over ONE explicit window."""
    tok = norm_address(chain, token)
    ep = "token_flow"
    name = "nansen_token_flow"

    row, is_fresh = _stored(chain, tok, name, ep, timeframe=timeframe)
    if row and is_fresh:
        return {"state": row["data_state"], "requested": False,
                "answered_by": "stored", "timeframe": timeframe,
                "payload": row.get("payload"),
                "why": "a stored answer inside its window"}

    refused = gate.may_spend(ep, chain, budget)
    if refused:
        return {**refused, "requested": False, "answered_by": "refused"}

    from providers import nansen as api
    t0 = time.time()
    res = await api.token_flow(chain, tok, timeframe=timeframe,
                               priority=PRIORITY.get(reason, 5))
    ms = int((time.time() - t0) * 1000)
    meta = res.meta or {}
    credits = meta.get("credits")
    facts.record_call(ep, chain=chain, subject=tok, state=res.state,
                      http_status=res.status, latency_ms=ms, credits=credits,
                      request_id=meta.get("request_id"), cached=res.cached,
                      why=res.why)
    if budget is not None:
        (budget.note_cache_hit(ep) if res.cached
         else budget.note_spend(ep, credits))
    if not res.ok:
        state = nc.ERROR if res.state == "failed" else nc.UNAVAILABLE
        facts.put(chain, "token", tok, name, endpoint=ep, state=state,
                  timeframe=timeframe, request_id=meta.get("request_id"))
        return {"state": state, "requested": True, "answered_by": "provider",
                "why": res.why}
    rows = api.rows(res)
    facts.put(chain, "token", tok, name, endpoint=ep, timeframe=timeframe,
              state=nc.AVAILABLE if rows else nc.UNKNOWN,
              payload=rows[:20], sample=len(rows), credits=credits,
              request_id=meta.get("request_id"))
    return {"state": nc.AVAILABLE if rows else nc.UNKNOWN, "requested": True,
            "answered_by": "provider", "timeframe": timeframe,
            "rows": rows[:20], "reason": reason,
            "timeframe_note": nc.TIMEFRAME_IS_IDENTITY,
            "why": (nc.NOTHING_FOUND_IS_NOT_A_FINDING if not rows
                    else f"flow by category over {timeframe}")}


# ---------------------------------------------------------- historical ------

async def historical_holders(chain: str, token: str, t0: int, *, budget=None,
                             reason: str = BY_INVESTIGATION,
                             limit: int = 100) -> dict:
    """Top holders as of a past day, anchored STRICTLY BEFORE T0's day.

    The anchor is chosen by `nansen.pit`, never here and never by the
    caller. A transport or a call site picking an as-of date is how a
    day-granular provider silently hands a second-granular dataset the
    rest of T0's day.
    """
    tok = norm_address(chain, token)
    ep = "historical_top_holders"
    name = "nansen_historical_labeled_holder_share"

    anchor = pit.as_of_for(t0)
    if anchor.get("state") != nc.AVAILABLE:
        return {"state": nc.UNAVAILABLE, "requested": False,
                "answered_by": "refused", "why": anchor.get("why")}
    as_of = anchor["as_of_date"]
    if not pit.covered(chain, as_of):
        return {"state": nc.UNAVAILABLE, "requested": False,
                "answered_by": "refused",
                "why": f"Nansen has no {chain} data on {as_of} (coverage "
                       f"begins {nc.COVERAGE_FROM.get(chain)}), and an empty "
                       f"answer would read as nobody holding it"}

    row, is_fresh = _stored(chain, tok, name, ep, as_of_date=as_of)
    if row and is_fresh:
        return {"state": row["data_state"], "requested": False,
                "answered_by": "stored", "as_of_date": as_of,
                "value": row.get("value"), "sample": row.get("sample"),
                "staleness_s": row.get("staleness_s"),
                "why": "a reconstructed past day, which cannot change"}

    refused = gate.may_spend(ep, chain, budget)
    if refused:
        return {**refused, "requested": False, "answered_by": "refused"}

    from providers import nansen as api
    t = time.time()
    res = await api.historical_top_holders(chain, tok, as_of, limit=limit,
                                           priority=PRIORITY.get(reason, 6))
    ms = int((time.time() - t) * 1000)
    meta = res.meta or {}
    credits = meta.get("credits")
    facts.record_call(ep, chain=chain, subject=tok, state=res.state,
                      http_status=res.status, latency_ms=ms, credits=credits,
                      request_id=meta.get("request_id"), cached=res.cached,
                      why=res.why)
    if budget is not None:
        (budget.note_cache_hit(ep) if res.cached
         else budget.note_spend(ep, credits))
    if not res.ok:
        return {"state": nc.ERROR if res.state == "failed" else nc.UNAVAILABLE,
                "requested": True, "answered_by": "provider", "why": res.why}

    rows = [r for r in api.rows(res) if isinstance(r, dict)]
    got = summarise_holders(chain, rows)
    facts.put(chain, "token", tok, name, endpoint=ep,
              state=nc.AVAILABLE if rows else nc.UNKNOWN,
              value=got["labeled_share"], sample=got["sample"],
              payload=got["labels"], as_of_date=as_of,
              requested_as_of_ts=int(t0),
              provider_reference_ts=anchor["anchor_end_ts"],
              staleness_s=anchor["staleness_s"], credits=credits,
              request_id=meta.get("request_id"))
    return {"state": nc.AVAILABLE if rows else nc.UNKNOWN, "requested": True,
            "answered_by": "provider", "as_of_date": as_of, **got,
            "staleness_s": anchor["staleness_s"],
            "anchor_note": nc.PIT_DAY_GRANULARITY_NOTE,
            "why": (nc.NOTHING_FOUND_IS_NOT_A_FINDING if not rows
                    else f"holders reconstructed as of {as_of}")}
