"""Re-derive every stored link under the funder rule, once per rule version.

THE REPORT (owner, 2026-10-14, LINKED WALLETS): a 25-wallet "operator" drawn
through shared funders of fan-out 15-16 -- "see if it's actually a real
wallet or a universal airdrop wallet, or a potential exchange wallet. Apply
these changes globally to all existing wallets and for future."

The future half is `intel/funder_kind.py` read by every derivation
(`relations.funder_strength` refuses any funder that is not a WALLET). This
module is the "all existing" half: links already stored were drawn under the
old rule, and an incremental pass only revisits funders with NEW edges, so
without it a distributor-made group drawn last week would stand for ever.

One pass, in a daemon thread with a time budget, while the stored pass is
from an older `funder_kind.RULE_VERSION` or stopped short:

  1. page through the shared-funder relationships, classifying each named
     funder (`funder_kind.Memo`, which stores the kind): delete each row
     whose funder is not a WALLET, re-stamp the survivors, and REDRAW the
     WALLET funders of the wallets that lost a row -- a pair has one row,
     and it may have named the distributor though a real wallet funded both;
  2. delete the funding-cluster snapshots of non-WALLET funders;
  3. force the operator pass (`operators.derive`), which re-asks every
     link's funder itself -- so it runs on EVERY pass, whatever 1 and 2
     managed (the review: a cut while classifying skipped the removal, for
     ever, on a large store);
  4. classify (and store) every other funder of two or more wallets, so the
     alert path, which only READS kinds, finds one.

Steps 1 and 4 keep a cursor in the stored document, so a pass that runs out
of budget says so (`complete` False) and the next kick carries on from
there rather than from zero.

Before and after are COUNTS (groups, grouped wallets, shared-funder
relationships, cluster snapshots) and the funders by kind, stored in
`schema_meta` and served on /health -- no address, ever. `before` is
measured and STORED at the start of the first attempt of this rule version,
so a crash, a restart or a resumed pass never measures "before" on a store
the new rule already changed. Idempotent: running it twice removes nothing
the second time.
"""
from __future__ import annotations

import json
import threading
import time

from data import engine

#: `schema_meta` key holding the last pass (counts only).
META_KEY = "linked_funders_rebuild"
#: Seconds one pass may spend on steps 1, 2 and 4 before it stops and says so
#: (step 3 always runs; it is bounded by the operator pass's own limits).
BUDGET_S = 300
#: After a pass that raised or ran out of budget, try again this much later.
RETRY_S = 900
#: Relationship rows read per page while re-checking them.
PAGE = 2000
#: Funders classified per page in step 4.
KIND_PAGE = 500


def _now() -> int:
    return int(time.time())


def counts() -> dict:
    """What the rebuild changes, as counts. A failed count is None, never 0."""
    def n(sql: str, args: tuple = ()):
        try:
            return int(engine.scalar(sql, args, default=0) or 0)
        except Exception:                                    # noqa: BLE001
            return None
    return {
        "groups": n("SELECT COUNT(*) AS n FROM (SELECT DISTINCT operator_id "
                    "FROM wallet_operators) q"),
        "grouped_wallets": n("SELECT COUNT(*) AS n FROM wallet_operators"),
        "shared_funder_relationships": n(
            "SELECT COUNT(*) AS n FROM wallet_relationships "
            "WHERE kind='shared_funder'"),
        "funding_clusters": n("SELECT COUNT(*) AS n FROM wallet_clusters "
                              "WHERE kind='funded_group'"),
    }


def stored_doc() -> dict | None:
    try:
        raw = engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                            (META_KEY,), default=None)
        got = json.loads(raw) if raw else None
        return got if isinstance(got, dict) else None
    except Exception:                                        # noqa: BLE001
        return None


def _store(doc: dict) -> None:
    try:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (META_KEY, json.dumps(doc, default=str), _now()), write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[funder rebuild] store", type(e).__name__, str(e)[:100])


def _relationships(memo, progress: dict, over, out: dict) -> str | None:
    """Step 1, from `progress["rel_after"]`. Returns the cut, or None."""
    from intel import funder_kind, relations
    from services import wallet_intel
    last = tuple(progress.get("rel_after") or ("", "", ""))
    while True:
        if over():
            progress["rel_after"] = list(last)
            return "time budget reached while re-checking relationships"
        c, a, b = last
        rows = engine.query(
            "SELECT chain, wallet_a, wallet_b, evidence, derivation_version "
            "FROM wallet_relationships WHERE kind='shared_funder' AND "
            "(chain > ? OR (chain = ? AND (wallet_a > ? OR "
            "(wallet_a = ? AND wallet_b > ?)))) "
            "ORDER BY chain, wallet_a, wallet_b LIMIT ?",
            (c, c, a, a, b, PAGE)) or []
        if not rows:
            break
        last = (rows[-1]["chain"], rows[-1]["wallet_a"], rows[-1]["wallet_b"])
        page: dict = {}
        for r in rows:
            f = (engine.decode(r.get("evidence")) or {}).get("funder")
            page.setdefault(r["chain"], []).append((r, f))
        for chain, items in page.items():
            kinds = memo.kinds(chain, [f for _r, f in items if f])
            gone, keep = [], []
            for r, f in items:
                if not f:
                    continue          # no funder named: nothing to re-ask
                k = (kinds.get(f) or {}).get("kind")
                if k != funder_kind.WALLET:
                    gone.append((r["wallet_a"], r["wallet_b"]))
                elif int(r.get("derivation_version") or 0) \
                        < relations.DERIVATION_VERSION:
                    keep.append((r["wallet_a"], r["wallet_b"]))
            out["rel_removed"] += relations.forget_pairs(chain, gone)
            out["rel_kept"] += relations.restamp(chain, keep)
            if gone:
                # The pair's one row may have named the distributor though a
                # real wallet funded both: relate those wallets again
                # through their WALLET funders (the review).
                out["rel_redrawn"] += wallet_intel.redraw_funders_of(
                    chain, [w for p in gone for w in p], memo)
        if len(rows) < PAGE:
            break
    progress["rel_after"] = None
    progress["rel_done"] = True
    return None


def _clusters(memo, out: dict) -> None:
    """Step 2: the funding-cluster snapshots of non-WALLET funders."""
    from intel import funder_kind, relations
    drop = []
    cl = engine.query("SELECT id, chain, evidence FROM wallet_clusters "
                      "WHERE kind='funded_group'") or []
    per: dict = {}
    for c in cl:
        f = (engine.decode(c.get("evidence")) or {}).get("funder")
        if f:
            per.setdefault(c["chain"], []).append((c["id"], f))
    for chain, items in per.items():
        kinds = memo.kinds(chain, [f for _i, f in items])
        drop += [i for i, f in items
                 if (kinds.get(f) or {}).get("kind") != funder_kind.WALLET]
    out["clusters_removed"] += relations.drop_clusters(drop)


def _kinds(memo, progress: dict, over) -> str | None:
    """Step 4, from `progress["kind_after"]`: every funder of 2+ wallets
    classified and stored (the alert path reads, never classifies)."""
    last = tuple(progress.get("kind_after") or ("", ""))
    while True:
        if over():
            progress["kind_after"] = list(last)
            return "time budget reached while classifying funders"
        c, s = last
        rows = engine.query(
            "SELECT chain, src FROM funding_edges WHERE (chain > ? OR "
            "(chain = ? AND src > ?)) GROUP BY chain, src "
            "HAVING COUNT(DISTINCT dst) >= 2 ORDER BY chain, src LIMIT ?",
            (c, c, s, KIND_PAGE)) or []
        if not rows:
            break
        last = (rows[-1]["chain"], rows[-1]["src"])
        by_chain: dict = {}
        for r in rows:
            by_chain.setdefault(r["chain"], []).append(r["src"])
        for chain, srcs in by_chain.items():
            memo.kinds(chain, srcs)
        if len(rows) < KIND_PAGE:
            break
    progress["kind_after"] = None
    progress["kinds_done"] = True
    return None


def run(*, budget_s: float = BUDGET_S, now: int | None = None) -> dict:
    """One pass. Returns (and stores) the counts document."""
    from intel import funder_kind
    from services import operators
    t0 = time.monotonic()
    started = int(now or _now())
    prev = stored_doc() or {}
    same_rule = prev.get("rule_version") == funder_kind.RULE_VERSION
    resumed = same_rule and not prev.get("complete")
    # `before` is the store before the FIRST attempt of this rule version,
    # and it is STORED before any work: a first pass that crashed used to
    # leave no document, the worker then re-derived under the new rule, and
    # the retry measured "before" on the changed store (the review).
    if same_rule and prev.get("before"):
        before = prev["before"]
    else:
        before = counts()
        _store({"rule_version": funder_kind.RULE_VERSION, "complete": False,
                "cut": "started, not finished", "ran_at": started,
                "before": before, "progress": {}})
    # A resumed pass carries on from the stored cursors; a repeated one (the
    # last pass completed) re-checks from the start.
    progress = dict(prev.get("progress") or {}) if resumed else {}
    memo = funder_kind.Memo()
    cuts: list = []
    out = {"rel_removed": 0, "rel_kept": 0, "rel_redrawn": 0,
           "clusters_removed": 0}

    def over() -> bool:
        return time.monotonic() - t0 > budget_s

    # 1. Shared-funder relationships (resumable).
    if not progress.get("rel_done"):
        cut = _relationships(memo, progress, over, out)
        if cut:
            cuts.append(cut)
    # 2. Funding-cluster snapshots (one read; skipped only when out of time,
    #    and then owed to the next pass).
    if not progress.get("clusters_done"):
        if over():
            cuts.append("time budget reached before the clusters")
        else:
            _clusters(memo, out)
            progress["clusters_done"] = True
    # 3. The operator groups, every link re-asked under the new rule -- on
    #    EVERY pass, cut or not: it is what removes a distributor-made group,
    #    and it reads the funding edges itself.
    groups = operators.derive(force=True, now=started, memo=memo) or {}
    if not groups:
        cuts.append("the operator pass failed (see the log)")
    # 4. Every other funder's kind, stored for the alert path (resumable).
    if not progress.get("kinds_done"):
        cut = _kinds(memo, progress, over)
        if cut:
            cuts.append(cut)

    after = counts()
    removed = {k: (before.get(k) - after[k])
               if before.get(k) is not None and after.get(k) is not None
               else None for k in after}
    complete = not cuts
    doc = {
        "rule_version": funder_kind.RULE_VERSION,
        "complete": complete,
        "cut": "; ".join(cuts) or None,
        "ran_at": started,
        "seconds": round(time.monotonic() - t0, 2),
        "resumed": resumed,
        "before": before,
        "after": after,
        "removed": removed,
        "relationships_removed_this_pass": out["rel_removed"],
        "relationships_restamped": out["rel_kept"],
        "relationships_redrawn": out["rel_redrawn"],
        "clusters_removed_this_pass": out["clusters_removed"],
        "funders_classified": len(memo.got),
        "funders_by_kind": memo.counts(),
        "operator_pass": {k: groups.get(k) for k in (
            "groups", "wallets", "written", "unlinked")} if groups else None,
        # Where the next pass carries on; empty once complete.
        "progress": {} if complete else progress,
    }
    _STATE["last"] = doc
    _store(doc)
    return doc


# ---------------------------------------------------------- schedule --

_STATE: dict = {"running": False, "tried_at": None, "error": None,
                "last": None}
_guard = threading.Lock()


def pending() -> bool:
    """A pass is owed: none stored at this rule version, or the stored one
    stopped short."""
    from intel import funder_kind
    doc = stored_doc() or {}
    return doc.get("rule_version") != funder_kind.RULE_VERSION \
        or not doc.get("complete")


def ready() -> bool:
    """May the worker's own derivations run? Not while the first pass of
    this rule version is owed or running -- they would rewrite the store
    under the rebuild's feet and blur its before/after -- but never held
    for ever: once this process has tried (and failed, or ran out of
    budget), or a pass of this version has stored its `before`, the
    derivations go on under the new rule regardless."""
    if _STATE["running"]:
        return False
    from intel import funder_kind
    doc = stored_doc() or {}
    return doc.get("rule_version") == funder_kind.RULE_VERSION \
        or _STATE["tried_at"] is not None


def kick(now: float | None = None) -> bool:
    """Start one pass in a daemon thread when owed. Never blocks, never
    raises: True when a pass was started."""
    t = time.time() if now is None else float(now)
    with _guard:
        if _STATE["running"] or not pending():
            return False
        tried = _STATE["tried_at"]
        if tried is not None and t - float(tried) < RETRY_S:
            return False
        _STATE.update(running=True, tried_at=t, error=None)

    def work():
        try:
            run()
        except Exception as e:                               # noqa: BLE001
            # The NAME only on /health: the text can quote a row.
            _STATE["error"] = type(e).__name__
            print("[funder rebuild] failed", type(e).__name__, str(e)[:200])
        finally:
            _STATE["running"] = False

    try:
        threading.Thread(target=work, name="funder-rebuild",
                         daemon=True).start()
    except Exception as e:                                   # noqa: BLE001
        _STATE.update(running=False, error=f"could not start: "
                                           f"{type(e).__name__}")
        return False
    return True


def links_pass() -> dict:
    """The worker's link derivations, in order, under the funder rule: kick
    the rebuild when owed, and -- only once it is `ready()` -- the
    incremental shared-funder relationships, the funding clusters and the
    operator groups. Each step's failure is caught and named, never raised.

    The worker runs this in a THREAD (`asyncio.to_thread`): the operator
    pass alone measured 1.32 s of synchronous store time for 2,000 funders
    with the kind reads, on the event loop that answers webhooks (the
    review). Returns what happened, for the worker's log and the tests."""
    out: dict = {"rebuild_started": False, "ready": True, "relationships":
                 None, "clusters": None, "operators": None, "errors": {}}
    try:
        out["rebuild_started"] = kick()
        out["ready"] = ready()
    except Exception as e:                                   # noqa: BLE001
        out["errors"]["rebuild"] = type(e).__name__
    if not out["ready"]:
        return out
    from services import operators, wallet_intel
    for key, fn in (("relationships",
                     wallet_intel.derive_funding_relationships),
                    ("clusters", wallet_intel.derive_clusters),
                    ("operators", operators.derive)):
        try:
            out[key] = fn()
        except Exception as e:                               # noqa: BLE001
            out["errors"][key] = f"{type(e).__name__}: {str(e)[:90]}"
    return out


def health() -> dict:
    """/health `state.linked_funders`: counts only -- the rebuild's before /
    after and funders by kind, and the latest operator pass's -- never an
    address."""
    from intel import funder_kind
    from services import operators
    doc = dict(_STATE.get("last") or stored_doc() or {}) or None
    if doc:
        doc.pop("progress", None)       # cursors hold addresses
    lp = operators.last_pass() or {}
    if doc and doc.get("rule_version") == funder_kind.RULE_VERSION:
        state = "DONE" if doc.get("complete") else "PARTIAL"
    else:
        state = "NOT_RUN"
    if _STATE["running"]:
        state = "RUNNING"
    return {
        "state": state,
        "rule_version": funder_kind.RULE_VERSION,
        "error": _STATE.get("error"),
        "rebuild": doc,
        "last_operator_pass": {k: lp.get(k) for k in (
            "ran_at", "groups", "wallets", "funders_by_kind",
            "funders_not_counted")},
        "kinds": list(funder_kind.KINDS),
    }
