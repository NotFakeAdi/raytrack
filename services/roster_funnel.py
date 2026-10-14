"""WHY SO FEW WALLETS ARE GOOD: the good-wallet roster's funnel, as counts.

The owner (2026-10-14), looking at Good wallets showing 2: "so we got only 2
wallets out of those 2k wallets which we have from before? It doesnt seem
right, and I pointed this out last time". /health said 2 good beside 2,651
judged and 274 measured-or-better, and nobody could say WHICH rule took the
other 272 out: the production store is not readable from a laptop, and a
rule changed on a guess is the "fix" that ships twice. So before any rule
moves, this module measures the real funnel ON production and puts it on
/health as aggregate COUNTS -- never an address, never a key.

ONE PASS, STORED READS ONLY, NO PROVIDER CALL:
  * every stored verdict (`wallet_verdicts`) at or above the EARLY_EVIDENCE
    floor (graded positions >= its `positions`, or the stored rung), most
    evidence first, at most `ROSTER_FUNNEL_MAX` and inside
    `ROSTER_FUNNEL_BUDGET_S` -- a cut is SAID, with how many were left;
  * each book replayed through THE batched path `wallet_quality.iter_wallets`
    (one `wallet_ledger.ledgers` batch per chain, `coverage_for`,
    `contexts_for`, `assess`) -- the very inputs the verdict sweep stores;
  * every condition judged by the module's OWN `_check` over its OWN gate
    tables, one key at a time, and every verdict by its own
    `evidence_state` / `trader_quality` / `follow_verdict` and the roster's
    `judge`. Nothing here compares a number itself, so the funnel cannot
    drift from the rules; `self_check` counts any wallet whose replayed
    verdict differs from `assess`, and any wallet whose conditions and
    verdict disagree (both 0 or the funnel says so).

COUNTERFACTUALS are COPIES of the gate dicts (`_gates`), handed to
`evidence_state(gates=)` / `trader_quality(gates=)`. The real tables are
never touched: a test holds them byte-equal after a pass.

A failed ledger read is UNREAD -- counted apart, never a failed gate
("a failed lookup is not a finding").

Runs in a daemon thread (`kick`, from the wallet-alpha loop): once
`boot_delay_s()` after boot, then daily. Never on a request path. The
result is kept in this process and stored in `schema_meta` (`META_KEY`,
with `measured_at`); before this process's first pass /health says "not
measured yet in this process" -- never zeros -- beside the previous
process's stored result, labelled as such.
"""
from __future__ import annotations

import json
import threading
import time

import config
from data import engine
from data.models import norm_address
from services import wallet_quality as _wq
from services import wallet_roster as _wr

#: `schema_meta` key holding the last pass's JSON (counts only).
META_KEY = "roster_funnel"

#: Bumped when the document's shape changes, so a reader can tell an older
#: process's stored result apart.
DOC_VERSION = 1

#: The floor a stored verdict must reach to be examined: the first evidence
#: rung. Under it nothing is close to good, and replaying it is cost only.
FLOOR = "EARLY_EVIDENCE"

#: Daily, and the first pass this long after boot (the boot reclaim, the
#: first verdict sweep and the webhook sync go first).
EVERY_S = 86400

#: A breath between batches, so a long pass never holds the store's one
#: connection (or the GIL) for long stretches beside the webhook loop.
PAUSE_S = 0.1

#: Wallets per replay batch -- `wallet_quality.iter_wallets`' own size, so
#: each batch is exactly one `wallet_ledger.ledgers` read.
BATCH = _wq.BATCH

#: The order a funnel walks the conditions in. A gate key not listed here
#: still counts (appended after), so a rung added to a table can never be
#: silently left out of the funnel.
ORDER = ("evidence", "positions", "tokens", "days", "confidence",
         "expectancy_positive", "profit_factor", "profitable_tokens_pct",
         "outlier_max", "token_share_max", "drawdown_max", "form_positive",
         "form_not_negative")

#: The capping concerns as ONE condition ("not capped"): `trader_quality`
#: holds a one-trade or one-token record at PROMISING whatever the gates say.
NOT_CAPPED = "not_capped"

#: The evidence COUNTS (a sample too small, not a bad record).
COUNTS = ("positions", "tokens", "days")


def max_wallets() -> int:
    """`ROSTER_FUNNEL_MAX`, read at call time."""
    return max(1, int(getattr(config, "ROSTER_FUNNEL_MAX", 5000) or 5000))


def budget_seconds() -> float:
    """`ROSTER_FUNNEL_BUDGET_S`, read at call time."""
    return max(1.0, float(getattr(config, "ROSTER_FUNNEL_BUDGET_S", 900)
                          or 900))


def boot_delay_s() -> int:
    """`ROSTER_FUNNEL_BOOT_DELAY_S`: how long after boot the first pass."""
    return max(0, int(getattr(config, "ROSTER_FUNNEL_BOOT_DELAY_S", 600)
                      or 0))


# ----------------------------------------------------- counterfactuals --

def _gates(base: dict, patch: dict | None) -> dict:
    """A COPY of a gate table with `patch` ({rung: {key: value}}) applied.
    The real table is never mutated -- every rung dict is a new dict."""
    return {rung: {**req, **((patch or {}).get(rung) or {})}
            for rung, req in base.items()}


def _cf_words() -> dict:
    """Each counterfactual: what it moves (from -> to, the real values read
    from the tables) and how. Built per pass so a rule change shows."""
    qc, qp = _wq.QUALITY_GATES["CONSISTENT"], _wq.QUALITY_GATES["PROVEN"]
    ep = _wq.EVIDENCE_GATES["PROVEN"]
    a = {"quality": {"CONSISTENT": {"profitable_tokens_pct": 40.0},
                     "PROVEN": {"profitable_tokens_pct": 45.0}}}
    b = {"quiet_route": True}
    c = {"evidence": {"PROVEN": {"positions": 25, "tokens": 8, "days": 60,
                                 "confidence": "PARTIAL"}}}
    d = {"quality": {"CONSISTENT": {"profit_factor": 1.3}}}

    def both(*parts) -> dict:
        out: dict = {}
        for p in parts:
            for k, v in p.items():
                if isinstance(v, dict):
                    cur = out.setdefault(k, {})
                    for rung, req in v.items():
                        cur[rung] = {**cur.get(rung, {}), **req}
                else:
                    out[k] = v
        return out
    return {
        "A_profitable_tokens": (a, (
            f"profitable tokens {qc.get('profitable_tokens_pct')}% -> 40% "
            f"for CONSISTENT and {qp.get('profitable_tokens_pct')}% -> 45% "
            f"for PROVEN")),
        "B_quiet_lifetime_consistent": (b, (
            "a wallet whose 90-day form is silence (QUIET, or DORMANT with "
            "no readable 90 days) is judged on its lifetime ladder: lifetime "
            "CONSISTENT counts as CONSISTENT, no positive 90-day form needed")),
        "C_proven_evidence_lower": (c, (
            f"lifetime PROVEN evidence {ep.get('positions')}/{ep.get('tokens')}/"
            f"{ep.get('days')} (positions/tokens/days), confidence "
            f"{ep.get('confidence')} -> 25/8/60, confidence PARTIAL")),
        "D_profit_factor": (d, (
            f"profit factor {qc.get('profit_factor')} -> 1.3 for CONSISTENT")),
        "E1_A_and_B": (both(a, b), "A and B together"),
        "E2_A_B_and_C": (both(a, b, c), "A, B and C together"),
    }


def _scenario_tables(spec: dict) -> dict:
    return {"evidence_gates": (_gates(_wq.EVIDENCE_GATES, spec["evidence"])
                               if spec.get("evidence") else None),
            "quality_gates": (_gates(_wq.QUALITY_GATES, spec["quality"])
                              if spec.get("quality") else None),
            "quiet_route": bool(spec.get("quiet_route"))}


# ------------------------------------------------------- one wallet --

def _rank(state) -> int:
    return _wq.QUALITY_RANK.get(state, -1)


def _ev_rank(state) -> int:
    return _wq.EVIDENCE_RANK.get(state, -1)


def inputs(got: dict) -> dict:
    """What every verdict below reads, from one `iter_wallets` item -- the
    values `assess` itself used (its stored output and the ledger's own
    lifetime window), never a figure computed here."""
    q = got.get("quality") or {}
    life = dict((got.get("horizons") or {}).get("all") or {})
    cov = got.get("coverage") or {}
    return {"q": q, "life": life,
            "conf": q.get("data_confidence") or "INSUFFICIENT",
            "form": (q.get("form_90d") or {}).get("state") or "UNKNOWN",
            "flags": list(q.get("concern_detail") or []),
            # `assess`'s own refusal: a truncated book is INSUFFICIENT.
            "refused": life.get("why") if life.get("truncated") else None,
            "infra": q.get("infrastructure") or {},
            "recent": (q.get("recent_form") or {}).get("state"),
            "activity": (q.get("activity") or {}).get("state"),
            "history_complete": bool(cov.get("history_complete")),
            "coverage_mode": cov.get("coverage_mode")}


def scenario(x: dict, tables: dict | None = None) -> dict:
    """Every verdict the roster reads, for one wallet under one set of gate
    tables (None = the real rules), by the modules' OWN functions: evidence,
    trader quality (form-primary), lifetime quality, follow, and `judge`."""
    t = tables or {}
    life, conf, form, flags = x["life"], x["conf"], x["form"], x["flags"]
    ev = _wq.evidence_state(life, conf, refused=x["refused"],
                            gates=t.get("evidence_gates"))
    qg = t.get("quality_gates")
    tq = _wq.trader_quality(life, ev["state"], conf, form, flags,
                            gates=qg)["state"]
    lq = _wq.trader_quality(life, ev["state"], conf, form, flags,
                            lifetime=True, gates=qg)["state"]
    quality = tq
    if (t.get("quiet_route") and _wr.silent_form(x["recent"], x["activity"])
            and _rank(lq) > _rank(tq)):
        quality = lq
    follow = _wq.follow_verdict(
        quality=quality, lifetime=lq, recent=x["recent"],
        evidence=ev["state"], confidence=conf, flags=flags, infra=x["infra"],
        graded=life.get("graded_positions") or 0,
        closed=life.get("closed_positions") or 0, non_trader=None,
        evidence_missing=ev.get("why_not"))
    j = _wr.judge({"trader_quality": quality, "lifetime_quality": lq,
                   "concerns": [c["code"] for c in flags],
                   "follow_state": follow["state"],
                   "follow_basis": follow["basis"],
                   "recent_form": x["recent"]})
    return {"evidence": ev["state"], "quality": quality, "lifetime": lq,
            "follow": follow["state"], "basis": follow["basis"],
            "state": j["state"], "label": j["label"]}


def _ordered(keys) -> list:
    keys = list(dict.fromkeys(keys))
    return ([k for k in ORDER if k in keys]
            + [k for k in keys if k not in ORDER])


def _fails(reqs: list, x: dict, evidence: str) -> list:
    """The condition keys of `reqs` (rung dicts, merged by key) this wallet
    fails, each judged ALONE by `wallet_quality._check`. A key present in
    two rungs fails when either value fails."""
    keys = _ordered(k for r in reqs for k in r)
    out = []
    for k in keys:
        if any(_wq._check({k: r[k]}, x["life"], x["conf"], x["form"], evidence)
               for r in reqs if k in r):
            out.append(k)
    return out


def _capped(x: dict) -> bool:
    return any(c.get("code") in _wq.CAPPING_CONCERNS for c in x["flags"])


def _consistent_reqs() -> list:
    return [_wq.QUALITY_GATES["CONSISTENT"]]


def _lifetime_proven_reqs() -> list:
    """Lifetime PROVEN: the PROVEN quality rung without its form gates, with
    its evidence rung EXPANDED into that rung's own conditions (positions,
    tokens, days, confidence and the ratios), so a sample too small is told
    apart from a record too weak."""
    q = {k: v for k, v in _wq.QUALITY_GATES["PROVEN"].items()
         if not k.startswith("form_") and k != "evidence"}
    ev_rung = _wq.QUALITY_GATES["PROVEN"].get("evidence")
    return ([_wq.EVIDENCE_GATES[ev_rung]] if ev_rung else []) + [q]


def examine(got: dict, scenarios: dict | None = None) -> dict:
    """One wallet's whole funnel record (internal; never on /health)."""
    x = inputs(got)
    real = scenario(x)
    q = x["q"]
    drift = (real["evidence"] != q.get("evidence_state")
             or real["quality"] != q.get("trader_quality")
             or real["lifetime"] != (q.get("lifetime_quality") or {}).get("state")
             or real["follow"] != (q.get("follow") or {}).get("state"))
    ev = real["evidence"]
    capped = _capped(x)
    cons = _fails(_consistent_reqs(), x, ev) + ([NOT_CAPPED] if capped else [])
    lp = _fails(_lifetime_proven_reqs(), x, ev) + ([NOT_CAPPED] if capped else [])
    meas = _fails([_wq.EVIDENCE_GATES["MEASURED"]], x, ev)
    return {"x": x, "real": real, "drift": drift, "capped": capped,
            "consistent_fails": cons, "lifetime_fails": lp,
            "measured_fails": meas,
            "cf": {name: scenario(x, tables)
                   for name, tables in (scenarios or {}).items()}}


# ------------------------------------------------------- aggregation --

def _inc(d: dict, key, n: int = 1) -> None:
    d[key] = d.get(key, 0) + n


class _Tally:
    """Counts only. Addresses go in `history_keys` for the one batched
    coverage read at the end and never leave this module."""

    def __init__(self, cf_names):
        self.examined = 0
        self.by_evidence: dict = {}
        self.cons_steps = self._steps(_consistent_reqs(), "CONSISTENT")
        self.lp_steps = self._steps(_lifetime_proven_reqs(),
                                    "lifetime PROVEN")
        self.cons_cum = {s: 0 for s in self.cons_steps}
        self.lp_cum = {s: 0 for s in self.lp_steps}
        self.measured = 0
        self.cond = {"consistent": {"fails": {}, "first_fail": {}, "passes": 0},
                     "lifetime_proven": {"fails": {}, "first_fail": {},
                                         "passes": 0}}
        self.verdict = {"consistent": 0, "lifetime_proven": 0}
        self.disagree = {"consistent": 0, "lifetime_proven": 0}
        self.vetoes = {"not_a_trader": 0, "do_not_follow": {}, "poor": 0,
                       "bad_record_concerns": {}}
        self.vetoed_passing = {}
        self.good = {"replayed": 0, "on_roster": 0, "stored": 0,
                     "replayed_not_on_roster": 0, "on_roster_not_replayed": 0}
        self.history = {"population": 0, "complete": 0, "incomplete": 0,
                        "by_mode": {}, "lifetime_proven_short_only_on_counts": 0,
                        "lifetime_proven_short_only_on_counts_or_confidence": 0,
                        "early_short_only_on_counts": 0}
        self.history_keys: list = []
        self.dormancy = {"fail_only_form": {}, "silent": 0,
                         "dormant_activity": 0, "already_good": 0,
                         "vetoed": 0}
        self.cf = {n: {"consistent": 0, "lifetime_proven": 0, "good": 0,
                       "added": 0, "lost": 0} for n in cf_names}
        self.drift = 0

    @staticmethod
    def _steps(reqs: list, rung: str) -> list:
        keys = [k for k in _ordered(k for r in reqs for k in r)
                if k != "evidence"]
        return (["examined", f"evidence>={FLOOR}", "evidence>=MEASURED"]
                + keys + [NOT_CAPPED, f"verdict {rung}"])

    def _walk(self, cum: dict, steps: list, ev: str, fails: list,
              verdict: bool) -> None:
        ok = True
        for s in steps:
            if s == "examined":
                pass
            elif s == f"evidence>={FLOOR}":
                ok = ok and _ev_rank(ev) >= _ev_rank(FLOOR)
            elif s == "evidence>=MEASURED":
                ok = ok and _ev_rank(ev) >= _ev_rank("MEASURED")
            elif s.startswith("verdict "):
                ok = verdict
            else:
                ok = ok and s not in fails
            if ok:
                cum[s] += 1

    def add(self, key: tuple, r: dict, stored: dict | None,
            on_roster: bool) -> None:
        self.examined += 1
        real, x = r["real"], r["x"]
        ev = real["evidence"]
        _inc(self.by_evidence, ev)
        self.drift += 1 if r["drift"] else 0
        cons_ok = _rank(real["quality"]) >= _rank("CONSISTENT")
        lp_ok = _rank(real["lifetime"]) >= _rank("PROVEN")
        self.verdict["consistent"] += cons_ok
        self.verdict["lifetime_proven"] += lp_ok
        self._walk(self.cons_cum, self.cons_steps, ev, r["consistent_fails"],
                   cons_ok)
        self._walk(self.lp_cum, self.lp_steps, ev, r["lifetime_fails"], lp_ok)
        good = real["state"] == _wr.GOOD

        # Vetoes, over every wallet examined.
        if real["basis"] == "not_a_trader":
            self.vetoes["not_a_trader"] += 1
        if real["follow"] == "DO_NOT_FOLLOW":
            _inc(self.vetoes["do_not_follow"], real["basis"])
            if real["basis"] == "bad_record":
                for c in x["flags"]:
                    if c.get("code") in _wq.DO_NOT_FOLLOW_CONCERNS:
                        _inc(self.vetoes["bad_record_concerns"], c["code"])
        if any(c.get("code") == "POOR" for c in x["flags"]):
            self.vetoes["poor"] += 1
        if (cons_ok or lp_ok) and not good:
            _inc(self.vetoed_passing, real["label"] or "unlabelled")

        # Good now: replayed, on the roster, stored.
        self.good["replayed"] += good
        self.good["on_roster"] += on_roster
        self.good["stored"] += _wr.judge(stored or {})["state"] == _wr.GOOD
        self.good["replayed_not_on_roster"] += good and not on_roster
        self.good["on_roster_not_replayed"] += on_roster and not good

        # Conditions among evidence >= MEASURED.
        measured = _ev_rank(ev) >= _ev_rank("MEASURED")
        if measured:
            self.measured += 1
            for name, fails, ok in (("consistent", r["consistent_fails"],
                                     cons_ok),
                                    ("lifetime_proven", r["lifetime_fails"],
                                     lp_ok)):
                c = self.cond[name]
                for k in fails:
                    _inc(c["fails"], k)
                if fails:
                    _inc(c["first_fail"], fails[0])
                else:
                    c["passes"] += 1
                if (not fails) != ok:
                    self.disagree[name] += 1

            if not good:
                h = self.history
                h["population"] += 1
                h["complete" if x["history_complete"] else "incomplete"] += 1
                _inc(h["by_mode"], x["coverage_mode"] or "unknown")
                self.history_keys.append(key)
                lpf = set(r["lifetime_fails"])
                if lpf and lpf <= set(COUNTS):
                    h["lifetime_proven_short_only_on_counts"] += 1
                if lpf and lpf <= set(COUNTS) | {"confidence"}:
                    h["lifetime_proven_short_only_on_counts_or_confidence"] += 1

            # Fails CONSISTENT only on its 90-day form.
            if r["consistent_fails"] == ["form_positive"]:
                d = self.dormancy
                _inc(d["fail_only_form"], x["form"])
                if _wr.silent_form(x["recent"], x["activity"]):
                    d["silent"] += 1
                if x["activity"] == "DORMANT":
                    d["dormant_activity"] += 1
                if good:
                    d["already_good"] += 1
                elif real["state"] == _wr.NOT_GOOD and (
                        real["follow"] == "DO_NOT_FOLLOW"
                        or any(c.get("code") == "POOR" for c in x["flags"])):
                    d["vetoed"] += 1
        elif ev == FLOOR:
            # One rung short of MEASURED only on the sample, while every
            # CONSISTENT ratio (form included) already passes.
            mf = set(r["measured_fails"])
            rest = [k for k in r["consistent_fails"] if k != "evidence"]
            if mf and mf <= set(COUNTS) and not rest:
                self.history["early_short_only_on_counts"] += 1

        for name, s in r["cf"].items():
            t = self.cf[name]
            t["consistent"] += _rank(s["quality"]) >= _rank("CONSISTENT")
            t["lifetime_proven"] += _rank(s["lifetime"]) >= _rank("PROVEN")
            cg = s["state"] == _wr.GOOD
            t["good"] += cg
            t["added"] += cg and not good
            t["lost"] += good and not cg


# ------------------------------------------------------------- reads --

def _floor_where() -> tuple[str, list]:
    rungs = list(_wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[FLOOR]:])
    n = int(_wq.EVIDENCE_GATES[FLOOR].get("positions") or 0)
    return (f"(v.graded_positions >= ? OR v.evidence_state IN "
            f"({','.join('?' * len(rungs))}))", [n, *rungs])


def _stored() -> dict:
    """The stored side, in a handful of COUNTs: every verdict, those with a
    quality word, those at the floor (the examined set before any cut),
    per stored evidence rung, and the roster's own count."""
    where, args = _floor_where()
    by = {r["s"] or "none": int(r["n"] or 0) for r in engine.query(
        "SELECT evidence_state AS s, COUNT(*) AS n FROM wallet_verdicts "
        "GROUP BY evidence_state") or []}
    return {
        "judged": int(engine.scalar("SELECT COUNT(*) FROM wallet_verdicts",
                                    default=0) or 0),
        "with_quality": int(engine.scalar(
            "SELECT COUNT(*) FROM wallet_verdicts WHERE trader_quality IS NOT "
            "NULL OR lifetime_quality IS NOT NULL", default=0) or 0),
        "at_floor": int(engine.scalar(
            f"SELECT COUNT(*) FROM wallet_verdicts v WHERE {where}",
            tuple(args), default=0) or 0),
        "by_evidence": by,
        "roster_total": _wr.good_count(),
    }


_VCOLS = ("v.chain AS chain, v.wallet AS wallet, v.evidence_state, "
          "v.trader_quality, v.lifetime_quality, v.follow_state, "
          "v.follow_basis, v.follow_why, v.concerns, v.recent_form, v.why")


def _selected(limit: int) -> list:
    where, args = _floor_where()
    rank = " ".join(f"WHEN '{s}' THEN {i}"
                    for s, i in _wq.EVIDENCE_RANK.items())
    return engine.query(
        f"SELECT {_VCOLS} FROM wallet_verdicts v WHERE {where} "
        f"ORDER BY CASE v.evidence_state {rank} ELSE -1 END DESC, "
        f"COALESCE(v.graded_positions, 0) DESC, v.chain, v.wallet LIMIT ?",
        tuple(args + [int(limit)])) or []


def _roster_keys() -> set:
    return {(r["chain"], r["wallet"]) for r in engine.query(
        "SELECT chain, wallet FROM wallet_roster") or []}


def _history_classes(keys: list) -> dict | None:
    """{coverage class: n} for the history population, from the backfill's
    ONE describer (`history_coverage` -> `coverage_class`), one read per
    200 wallets. None when it could not be read -- never "not read"."""
    try:
        from services import wallet_backfill as bf
        by_chain: dict = {}
        for ch, w in keys:
            by_chain.setdefault(ch, []).append(w)
        out: dict = {}
        for ch, ws in by_chain.items():
            for i in range(0, len(ws), 200):
                part = ws[i:i + 200]
                rows = {r["wallet"]: r for r in engine.query(
                    f"SELECT * FROM wallet_backfills WHERE chain=? AND wallet "
                    f"IN ({','.join('?' * len(part))})", (ch, *part)) or []}
                for w in part:
                    row = rows.get(w)
                    _inc(out, bf.coverage_class(bf.history_coverage(row))
                         if row else "not_read")
        return out
    except Exception as e:                                   # noqa: BLE001
        print("[roster funnel] history classes", type(e).__name__,
              str(e)[:100])
        return None


# --------------------------------------------------------------- pass --

def _rules() -> dict:
    """The thresholds this pass measured against -- numbers only."""
    try:
        from data import wallet_verdicts as V
        version = V.VERSION
    except Exception:                                        # noqa: BLE001
        version = None
    return {"evidence": {r: dict(_wq.EVIDENCE_GATES[r])
                         for r in (FLOOR, "MEASURED", "PROVEN")},
            "quality": {r: dict(_wq.QUALITY_GATES[r])
                        for r in ("CONSISTENT", "PROVEN")},
            "capping_concerns": list(_wq.CAPPING_CONCERNS),
            "verdicts_version": version}


def run(now: int | None = None, *, max_n: int | None = None,
        budget_s: float | None = None, pause_s: float = PAUSE_S) -> dict:
    """ONE pass: every stored verdict at the floor, replayed and judged by
    the real rules and by each counterfactual. Returns the document (counts
    only), keeps it in this process and stores it in `schema_meta`."""
    started = time.monotonic()
    t = int(now or time.time())
    cap = max_wallets() if max_n is None else max(1, int(max_n))
    budget = budget_seconds() if budget_s is None else float(budget_s)
    words = _cf_words()
    tables = {n: _scenario_tables(spec) for n, (spec, _) in words.items()}
    stored = _stored()
    rows = _selected(cap + 1)
    cut = None
    if len(rows) > cap:
        rows = rows[:cap]
        cut = {"by": "max", "why": f"ROSTER_FUNNEL_MAX ({cap:,}) reached; "
                                   f"the thinnest records were left out"}
    roster = _roster_keys()
    by_chain: dict = {}
    for r in rows:
        ch = (r.get("chain") or "").lower()
        by_chain.setdefault(ch, []).append(r)
    tally = _Tally(list(tables))
    batches = unread = failed_batches = 0
    for ch, items in by_chain.items():
        if cut and cut["by"] == "time":
            break
        for i in range(0, len(items), BATCH):
            if time.monotonic() - started > budget:
                cut = {"by": "time", "why": (
                    f"ROSTER_FUNNEL_BUDGET_S ({budget:.0f}s) ran out")}
                break
            part = items[i:i + BATCH]
            stored_by = {norm_address(ch, r["wallet"]): r for r in part}
            seen: set = set()
            batches += 1
            try:
                for addr, got in _wq.iter_wallets(ch, list(stored_by), now=t):
                    seen.add(addr)
                    rec = examine(got, tables)
                    tally.add((ch, addr), rec, stored_by.get(addr),
                              (ch, addr) in roster)
            except Exception as e:                           # noqa: BLE001
                # A failed batch is UNREAD -- never a failed gate.
                failed_batches += 1
                print("[roster funnel] batch", type(e).__name__, str(e)[:100])
            unread += len(set(stored_by) - seen)
            if pause_s:
                time.sleep(pause_s)
    read_n = tally.examined + unread
    left = len(rows) - read_n
    if cut:
        cut["left"] = max(0, stored["at_floor"] - read_n)
    hist = dict(tally.history)
    hist["by_class"] = _history_classes(tally.history_keys)
    g = dict(tally.good)
    g["roster_total"] = stored["roster_total"]
    g["roster_not_examined"] = (None if stored["roster_total"] is None else
                                max(0, stored["roster_total"] - g["on_roster"]))
    g["agrees"] = g["replayed"] == g["on_roster"] and not (
        g["replayed_not_on_roster"] or g["on_roster_not_replayed"])
    g["why"] = None if g["agrees"] else (
        "the replay and the roster disagree: a stored verdict older than the "
        "wallet's newest trades (or its TTL) is re-judged by the 10-minute "
        "verdict sweep, which moves the roster; a lasting gap is a bug")
    doc = {
        "version": DOC_VERSION,
        "measured_at": t,
        "rules": _rules(),
        "timing": {"seconds": round(time.monotonic() - started, 2),
                   "selected": len(rows), "examined": tally.examined,
                   "unread": unread, "failed_batches": failed_batches,
                   "not_reached": max(0, left), "batches": batches,
                   "max": cap, "budget_s": budget, "cut": cut},
        "stored": stored,
        "funnel": {
            "consistent": [{"step": s, "n": tally.cons_cum[s]}
                           for s in tally.cons_steps],
            "lifetime_proven": [{"step": s, "n": tally.lp_cum[s]}
                                for s in tally.lp_steps],
            "evidence": tally.by_evidence,
        },
        "conditions": {"population": tally.measured,
                       "note": ("among wallets whose REPLAYED evidence is "
                                "MEASURED or better; a wallet can fail "
                                "several"), **tally.cond},
        "vetoes": {**tally.vetoes, "passing_quality_but_vetoed":
                   tally.vetoed_passing},
        "good": g,
        "history": hist,
        "dormancy": {**tally.dormancy, "would_be_proven_dormant":
                     tally.dormancy["silent"]},
        "counterfactuals": {n: {"change": words[n][1], **tally.cf[n]}
                            for n in tally.cf},
        "self_check": {"drift": tally.drift,
                       "conditions_disagree": tally.disagree,
                       "verdicts": tally.verdict,
                       "ok": not tally.drift and not any(
                           tally.disagree.values())},
    }
    _STATE["last"] = doc
    _store(doc, t)
    return doc


def _store(doc: dict, t: int) -> None:
    """Into `schema_meta` (one key). Never raises: a pass whose result
    could not be stored still answers /health from this process."""
    try:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (META_KEY, json.dumps(doc, default=str), int(t)), write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[roster funnel] store", type(e).__name__, str(e)[:100])


def stored_doc() -> dict | None:
    """The last stored pass (possibly an earlier process's), or None."""
    try:
        raw = engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                            (META_KEY,), default=None)
        got = json.loads(raw) if raw else None
        return got if isinstance(got, dict) else None
    except Exception:                                        # noqa: BLE001
        return None


# ---------------------------------------------------------- schedule --

_BOOT = time.time()
_STATE: dict = {"running": False, "started_at": None, "tried_at": None,
                "last": None, "error": None}
_guard = threading.Lock()


def due(now: float | None = None) -> bool:
    """Not running, and either this process has not tried yet and the boot
    delay has passed, or the last try was a day ago."""
    t = time.time() if now is None else float(now)
    if _STATE["running"]:
        return False
    tried = _STATE["tried_at"]
    if tried is None:
        return t - _BOOT >= boot_delay_s()
    return t - float(tried) >= EVERY_S


def kick(now: float | None = None) -> bool:
    """Start one pass in a daemon thread when due. Never blocks, never
    raises: True when a pass was started."""
    with _guard:
        if not due(now):
            return False
        _STATE.update(running=True, started_at=int(time.time()),
                      tried_at=time.time() if now is None else float(now),
                      error=None)

    def work():
        try:
            run()
        except Exception as e:                               # noqa: BLE001
            _STATE["error"] = f"{type(e).__name__}: {str(e)[:120]}"
            print("[roster funnel] pass failed", _STATE["error"])
        finally:
            _STATE["running"] = False

    try:
        threading.Thread(target=work, name="roster-funnel",
                         daemon=True).start()
    except Exception as e:                                   # noqa: BLE001
        _STATE.update(running=False,
                      error=f"could not start: {type(e).__name__}")
        return False
    return True


def health() -> dict:
    """/health `state.roster_funnel`: this process's last pass (counts
    only), or "not measured yet in this process" with the previous
    process's stored pass beside it -- never zeros."""
    last = _STATE.get("last")
    if last:
        return {"state": "MEASURED", "running": bool(_STATE["running"]),
                "error": _STATE.get("error"), **last}
    running = bool(_STATE["running"])
    return {"state": "RUNNING" if running else "NOT_MEASURED",
            "why": "not measured yet in this process" + (
                "; the first pass is running" if running else
                f"; the first pass starts about {boot_delay_s()}s after "
                f"boot, then every {EVERY_S // 3600}h"),
            "started_at": _STATE.get("started_at"),
            "error": _STATE.get("error"),
            # An EARLIER process's pass, with its own measured_at and rules:
            # labelled, never presented as this process's measurement.
            "previous": stored_doc()}


report = health
