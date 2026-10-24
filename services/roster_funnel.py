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
    `ROSTER_FUNNEL_BUDGET_S` -- a cut is SAID, with every reason and how
    many were left;
  * each book replayed through THE batched path `wallet_quality.iter_wallets`
    (`wallet_ledger.ledgers`, `coverage_for`, `contexts_for`, `assess`) --
    the very inputs the verdict sweep stores -- in SAME-CHAIN batches of
    `ROSTER_FUNNEL_BATCH` (20) walked in global evidence order, so a time
    cut drops the thinnest wallets of EVERY chain, never a whole chain. A
    batch's trade fetch holds the store's one connection lock, which the
    webhook's synchronous writes wait on: 100 books in one fetchall was a
    stall, so batches are small, paused, and a book whose stored trade count
    is over `ROSTER_FUNNEL_MAX_TRADES` is never read (`too_large`);
  * every condition judged by the module's OWN `_check` over its OWN gate
    tables -- the WHOLE ladder up to the rung, as `trader_quality` and
    `evidence_state` walk it -- one key at a time, and every verdict by its
    own `evidence_state` / `trader_quality` / `follow_verdict` and the
    roster's `judge` and `veto`. Nothing here compares a number itself, so
    the funnel cannot drift from the rules; `self_check` counts any wallet
    whose replayed verdict differs from `assess`, and any wallet whose
    conditions and verdict disagree (both 0 or the funnel says so).

COUNTERFACTUALS are COPIES of the gate dicts (`_gates`), handed to
`evidence_state(gates=)` / `trader_quality(gates=)`, and the roster's own
`judge(quiet=False)` for the quiet route. The real tables are never touched:
a test holds them byte-equal after a pass. The first pass (2026-10-14)
measured A (profitable tokens 50/55 -> 40/45) +1 and B (the quiet route)
+4 with nobody lost, and both went LIVE; A and B are now "lost" checks --
the old line back, the quiet route off -- so the pass keeps saying how many
of today's good wallets each decision carries.

SET APART, never a failed gate ("a failed lookup is not a finding"): a
failed ledger read (`unread`), a failed coverage or context read
(`coverage_unread` / `context_unread`: the verdict was reached without it --
no context, no `not_a_trader` veto), a book `assess` refused as truncated
(`refused`), a book too large to read (`too_large`). Each is counted in
`timing` and left out of every tally.

Runs in a daemon thread (`kick`, from the wallet-alpha loop): once
`boot_delay_s()` after boot, then daily; a pass that raised tries again
after `RETRY_S`. Never on a request path. The result is kept in this
process and stored in `schema_meta` (`META_KEY`, with `measured_at`);
before this process's first pass /health says "not measured yet in this
process" -- never zeros -- beside the previous process's stored result,
labelled as such.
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
#: process's stored result apart. 2: A and B re-based as lost checks once
#: they went live, `good.by_route`, and the dormancy section counting the
#: quiet route's own verdicts.
DOC_VERSION = 2

#: The floor a stored verdict must reach to be examined: the first evidence
#: rung. Under it nothing is close to good, and replaying it is cost only.
FLOOR = "EARLY_EVIDENCE"

#: Daily, and the first pass this long after boot (the boot reclaim, the
#: first verdict sweep and the webhook sync go first).
EVERY_S = 86400

#: A pass that RAISED tries again this soon. `kick` stamps the try before
#: the pass runs, so a failure used to wait the full day.
RETRY_S = 3600

#: A breath between batches, so a long pass never holds the store's one
#: connection (or the GIL) for long stretches beside the webhook loop.
PAUSE_S = 0.1

#: The order a funnel walks the conditions in. A gate key not listed here
#: still counts (appended after), so a rung added to a table can never be
#: silently left out of the funnel.
ORDER = ("evidence", "positions", "tokens", "days", "confidence",
         "expectancy_positive", "profit_factor", "profitable_tokens_pct",
         "outlier_max", "token_share_max", "ex_top1_nonnegative",
         "drawdown_max", "form_positive",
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


def batch_size() -> int:
    """`ROSTER_FUNNEL_BATCH`: books per replay batch, read at call time."""
    return max(1, int(getattr(config, "ROSTER_FUNNEL_BATCH", 20) or 20))


def max_trades() -> int:
    """`ROSTER_FUNNEL_MAX_TRADES`: a book with more stored trades is never
    read, and one batch reads at most this many (unless one book alone)."""
    return max(1, int(getattr(config, "ROSTER_FUNNEL_MAX_TRADES", 10000)
                      or 10000))


def _measured_rung() -> str:
    """The evidence CONSISTENT needs -- read from the gate table, never
    typed: the funnel's measured population and its evidence step."""
    return _wq.QUALITY_GATES["CONSISTENT"].get("evidence") or FLOOR


# ----------------------------------------------------- counterfactuals --

def _gates(base: dict, patch: dict | None) -> dict:
    """A COPY of a gate table with `patch` ({rung: {key: value}}) applied.
    The real table is never mutated -- every rung dict is a new dict."""
    return {rung: {**req, **((patch or {}).get(rung) or {})}
            for rung, req in base.items()}


def _cf_words() -> dict:
    """Each counterfactual: what it moves (from -> to, the real values read
    from the tables) and how. Built per pass so a rule change shows.

    A and B were measured as relaxations and went LIVE (2026-10-14); they
    are re-based as LOST checks -- the old line back, the quiet route off --
    whose `lost` is how many good wallets only that decision carries (their
    `added` stays 0 unless a rule moved again). C and D are still what-ifs."""
    qc, qp = _wq.QUALITY_GATES["CONSISTENT"], _wq.QUALITY_GATES["PROVEN"]
    ep = _wq.EVIDENCE_GATES["PROVEN"]
    a = {"quality": {"CONSISTENT": {"profitable_tokens_pct": 50.0},
                     "PROVEN": {"profitable_tokens_pct": 55.0}}}
    b = {"quiet_route": False}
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
        "A_profitable_tokens_back": (a, (
            f"profitable tokens back to the old line: "
            f"{qc.get('profitable_tokens_pct')}% -> 50% for CONSISTENT and "
            f"{qp.get('profitable_tokens_pct')}% -> 55% for PROVEN; lost = "
            f"good only by the lower line")),
        "B_without_quiet_route": (b, (
            "the quiet route off: a wallet whose 90-day form is silence "
            "(QUIET, or no readable 90 days while dormant now or lately) "
            "needs trader CONSISTENT or lifetime PROVEN again; lost = good "
            "only by the quiet route (consistent · dormant / quiet)")),
        "C_proven_evidence_lower": (c, (
            f"lifetime PROVEN evidence {ep.get('positions')}/{ep.get('tokens')}/"
            f"{ep.get('days')} (positions/tokens/days), confidence "
            f"{ep.get('confidence')} -> 25/8/60, confidence PARTIAL")),
        "D_profit_factor": (d, (
            f"profit factor {qc.get('profit_factor')} -> 1.3 for CONSISTENT")),
        "E1_without_A_and_B": (both(a, b), (
            "A and B undone together -- the rules before the quiet route and "
            "the 40%/45% line; lost = what the two decisions added")),
        "E2_C_and_D": (both(c, d), "C and D together"),
    }


def _scenario_tables(spec: dict) -> dict:
    return {"evidence_gates": (_gates(_wq.EVIDENCE_GATES, spec["evidence"])
                               if spec.get("evidence") else None),
            "quality_gates": (_gates(_wq.QUALITY_GATES, spec["quality"])
                              if spec.get("quality") else None),
            # The quiet route is LIVE: on unless a counterfactual turns it
            # off (B).
            "quiet_route": bool(spec.get("quiet_route", True))}


# ------------------------------------------------------- one wallet --

def _rank(state) -> int:
    return _wq.QUALITY_RANK.get(state, -1)


def _ev_rank(state) -> int:
    return _wq.EVIDENCE_RANK.get(state, -1)


def inputs(got: dict, stored: dict | None = None,
           at: int | None = None) -> dict:
    """What every verdict below reads, from one `iter_wallets` item -- the
    values `assess` itself used (its stored output and the ledger's own
    lifetime window), never a figure computed here -- plus the STORED
    verdict's sticky dormancy mark and the replay's time `at`, which the
    quiet route's unread-90-days half reads (`wallet_roster.
    recently_dormant`): a replay cannot see a wallet was dormant before."""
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
            "dormant_last_at": (stored or {}).get("dormant_last_at"),
            "at": at,
            "history_complete": bool(cov.get("history_complete")),
            "coverage_mode": cov.get("coverage_mode")}


def scenario(x: dict, tables: dict | None = None) -> dict:
    """Every verdict the roster reads, for one wallet under one set of gate
    tables (None = the real rules), by the modules' OWN functions: evidence,
    trader quality (form-primary), lifetime quality, follow, and `judge`
    (with its quiet route unless `quiet_route` is False)."""
    t = tables or {}
    life, conf, form, flags = x["life"], x["conf"], x["form"], x["flags"]
    ev = _wq.evidence_state(life, conf, refused=x["refused"],
                            gates=t.get("evidence_gates"))
    qg = t.get("quality_gates")
    tq = _wq.trader_quality(life, ev["state"], conf, form, flags,
                            gates=qg)["state"]
    lq = _wq.trader_quality(life, ev["state"], conf, form, flags,
                            lifetime=True, gates=qg)["state"]
    follow = _wq.follow_verdict(
        quality=tq, lifetime=lq, recent=x["recent"],
        evidence=ev["state"], confidence=conf, flags=flags, infra=x["infra"],
        graded=life.get("graded_positions") or 0,
        closed=life.get("closed_positions") or 0, non_trader=None,
        evidence_missing=ev.get("why_not"))
    # Every column `judge` reads, as `assess` stores them -- the activity
    # too, the quiet route's DORMANT half.
    row = {"trader_quality": tq, "lifetime_quality": lq,
           "concerns": [c["code"] for c in flags],
           "follow_state": follow["state"], "follow_basis": follow["basis"],
           "recent_form": x["recent"], "activity_state": x["activity"],
           "dormant_last_at": x.get("dormant_last_at"),
           "assessed_at": x.get("at")}
    j = _wr.judge(row, quiet=t.get("quiet_route", True))
    return {"evidence": ev["state"], "quality": tq, "lifetime": lq,
            "follow": follow["state"], "basis": follow["basis"],
            "state": j["state"], "label": j["label"], "route": j["route"],
            # The roster's ONE veto rule, never re-derived here.
            "veto": _wr.veto(row)}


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


def _quality_ladder(target: str, *, lifetime: bool = False) -> list:
    """Every quality rung up to and including `target`, in the order
    `trader_quality` walks them -- the WHOLE ladder, not the target rung
    alone: a wallet reaches CONSISTENT only past PROMISING, so a lower rung
    made stricter than the target must show in the funnel too.
    `lifetime=True` drops the form keys, as the lifetime quality does."""
    out = []
    for rung in _wq.QUALITY_RUNGS:
        req = dict(_wq.QUALITY_GATES[rung])
        if lifetime:
            req = {k: v for k, v in req.items() if not k.startswith("form_")}
        out.append(req)
        if rung == target:
            break
    return out


def _evidence_ladder(target: str) -> list:
    """Every evidence rung up to and including `target`, as
    `evidence_state` walks them."""
    out = []
    for rung in _wq.EVIDENCE_RUNGS:
        out.append(dict(_wq.EVIDENCE_GATES[rung]))
        if rung == target:
            break
    return out


def _need_evidence(reqs: list) -> str | None:
    """The highest evidence rung a ladder requires."""
    evs = [r["evidence"] for r in reqs if r.get("evidence")]
    return max(evs, key=_ev_rank) if evs else None


def _consistent_reqs() -> list:
    return _quality_ladder("CONSISTENT")


def _lifetime_proven_reqs() -> list:
    """Lifetime PROVEN: the quality ladder up to PROVEN without its form
    gates, with the evidence it requires EXPANDED into every evidence rung up
    to it (positions, tokens, days, confidence and the ratios), so a sample
    too small is told apart from a record too weak."""
    q = _quality_ladder("PROVEN", lifetime=True)
    need = _need_evidence(q)
    return ((_evidence_ladder(need) if need else [])
            + [{k: v for k, v in r.items() if k != "evidence"} for r in q])


def _form_only(fails: list) -> bool:
    """Fails only on the 90-day form keys (`form_positive`,
    `form_not_negative`): the record passes, the quarter does not."""
    return bool(fails) and all(str(k).startswith("form_") for k in fails)


def examine(got: dict, scenarios: dict | None = None, *,
            stored: dict | None = None, at: int | None = None) -> dict:
    """One wallet's whole funnel record (internal; never on /health)."""
    x = inputs(got, stored, at)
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
    meas = _fails(_evidence_ladder(_measured_rung()), x, ev)
    cf = {name: scenario(x, tables)
          for name, tables in (scenarios or {}).items()}
    return {"x": x, "real": real, "drift": drift, "capped": capped,
            "consistent_fails": cons, "lifetime_fails": lp,
            "measured_fails": meas, "cf": cf}


# ------------------------------------------------------- aggregation --

def _inc(d: dict, key, n: int = 1) -> None:
    d[key] = d.get(key, 0) + n


class _Tally:
    """Counts only. Addresses go in `history_keys` for the one batched
    coverage read at the end and never leave this module."""

    def __init__(self, cf_names):
        self.examined = 0
        # Read ONCE per pass, so the steps and the population agree.
        self.need = _measured_rung()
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
                       "bad_record_concerns": {},
                       # The veto `judge` applied (`wallet_roster.veto`).
                       "by_veto": {}}
        self.vetoed_passing = {}
        self.good = {"replayed": 0, "on_roster": 0, "stored": 0,
                     "replayed_not_on_roster": 0, "on_roster_not_replayed": 0,
                     # Good by the replay, off the roster because the OWNER
                     # removed it (`wallet_roster_manual`): the owner's
                     # decision working, never "a lasting gap is a bug"
                     # (the review), and never re-added by itself.
                     "held_out_by_owner": 0,
                     # How each replayed good wallet got there (`judge`'s
                     # route): trader quality, lifetime PROVEN, or quiet.
                     "by_route": {}}
        self.history = {"population": 0, "complete": 0, "incomplete": 0,
                        "by_mode": {}, "lifetime_proven_short_only_on_counts": 0,
                        "lifetime_proven_short_only_on_counts_or_confidence": 0,
                        "early_short_only_on_counts": 0}
        self.history_keys: list = []
        # Among the measured, failing the CONSISTENT ladder only on its
        # 90-day form -- a lifetime CONSISTENT+ record, so a silent one is
        # the quiet route's. `good_by_quiet_route` counts the silent ones
        # good by that route; `silent_vetoed` the silent ones a veto holds
        # out, by veto (a DO NOT FOLLOW with its basis: "not yet" on PARTIAL
        # data is `do_not_follow:insufficient_evidence`);
        # `silent_not_good_unvetoed` must be 0 -- the conditions say
        # lifetime CONSISTENT and quiet, no veto holds it, yet `judge` says
        # not good. `self_check` holds it at 0, and `quiet_outside` (good
        # by the quiet route OUTSIDE this subset) at 0.
        self.dormancy = {"fail_only_form": {}, "silent": 0,
                         "dormant_activity": 0, "already_good": 0,
                         "vetoed": 0, "good_by_quiet_route": 0,
                         "silent_vetoed": {},
                         "silent_not_good_unvetoed": 0}
        self.quiet_outside = 0
        self.cf = {n: {"consistent": 0, "lifetime_proven": 0, "good": 0,
                       "added": 0, "lost": 0} for n in cf_names}
        self.drift = 0

    def _steps(self, reqs: list, rung: str) -> list:
        keys = [k for k in _ordered(k for r in reqs for k in r)
                if k != "evidence"]
        # Deduped: were the measured rung ever the floor, two equal step
        # names would share one counter.
        return list(dict.fromkeys(
            ["examined", f"evidence>={FLOOR}", f"evidence>={self.need}"]
            + keys + [NOT_CAPPED, f"verdict {rung}"]))

    def _walk(self, cum: dict, steps: list, ev: str, fails: list,
              verdict: bool) -> None:
        ok = True
        for s in steps:
            if s == "examined":
                pass
            elif s.startswith("evidence>="):
                ok = ok and _ev_rank(ev) >= _ev_rank(s.split(">=", 1)[1])
            elif s.startswith("verdict "):
                ok = verdict
            else:
                ok = ok and s not in fails
            if ok:
                cum[s] += 1

    def add(self, key: tuple, r: dict, stored: dict | None,
            on_roster: bool, held_out: bool = False) -> None:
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
        if real["veto"]:
            _inc(self.vetoes["by_veto"], real["veto"])
        if (cons_ok or lp_ok) and not good:
            _inc(self.vetoed_passing, real["label"] or "unlabelled")

        # Good now: replayed, on the roster, stored.
        self.good["replayed"] += good
        self.good["on_roster"] += on_roster
        self.good["stored"] += _wr.judge(stored or {})["state"] == _wr.GOOD
        self.good["held_out_by_owner"] += good and not on_roster and held_out
        self.good["replayed_not_on_roster"] += (good and not on_roster
                                                and not held_out)
        self.good["on_roster_not_replayed"] += on_roster and not good
        if good:
            _inc(self.good["by_route"], real["route"] or "unknown")

        # Conditions among evidence >= the rung CONSISTENT requires.
        measured = _ev_rank(ev) >= _ev_rank(self.need)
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

            # Fails the CONSISTENT ladder only on its 90-day form.
            if _form_only(r["consistent_fails"]):
                d = self.dormancy
                _inc(d["fail_only_form"], x["form"])
                silent = _wr.silent_form(x["recent"], x["activity"],
                                         x.get("dormant_last_at"),
                                         x.get("at"))
                if silent:
                    d["silent"] += 1
                if x["activity"] == "DORMANT":
                    d["dormant_activity"] += 1
                if good:
                    d["already_good"] += 1
                elif real["veto"]:
                    d["vetoed"] += 1
                if silent and good and real["route"] == _wr.ROUTE_QUIET:
                    d["good_by_quiet_route"] += 1
                if silent and real["veto"]:
                    dnf = real["veto"] == _wr.VETO_DO_NOT_FOLLOW
                    _inc(d["silent_vetoed"],
                         real["veto"] + (f":{real['basis']}" if dnf else ""))
                if silent and not good and not real["veto"]:
                    d["silent_not_good_unvetoed"] += 1
            elif good and real["route"] == _wr.ROUTE_QUIET:
                self.quiet_outside += 1
        elif _ev_rank(ev) >= _ev_rank(FLOOR):
            # Short of the measured rung only on the sample, while every
            # CONSISTENT ratio (form included) already passes.
            mf = set(r["measured_fails"])
            rest = [k for k in r["consistent_fails"] if k != "evidence"]
            if mf and mf <= set(COUNTS) and not rest:
                self.history["early_short_only_on_counts"] += 1
        if (good and real["route"] == _wr.ROUTE_QUIET
                and _ev_rank(ev) < _ev_rank(self.need)):
            # The quiet route needs lifetime CONSISTENT, which needs the
            # measured rung: one under it is the funnel disagreeing.
            self.quiet_outside += 1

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
        # The members meeting the rule (what the replay is compared with);
        # `roster_lapsed` are kept by permanent membership, said apart.
        "roster_total": int(engine.scalar(
            "SELECT COUNT(*) FROM wallet_roster WHERE lapsed_at IS NULL",
            default=0) or 0),
        "roster_lapsed": _wr.lapsed_count(),
    }


_VCOLS = ("v.chain AS chain, v.wallet AS wallet, v.evidence_state, "
          "v.trader_quality, v.lifetime_quality, v.follow_state, "
          "v.follow_basis, v.follow_why, v.concerns, v.recent_form, "
          "v.activity_state, v.dormant_last_at, v.assessed_at, v.why, "
          "v.evidence_mark")


def _trade_count(row: dict) -> int | None:
    """The stored trade count a verdict was reached over (`evidence_mark`
    is "count:newest_ts"), or None when the row carries none -- unknown is
    read, never assumed small or large."""
    try:
        return int(str(row.get("evidence_mark") or "").split(":", 1)[0])
    except (TypeError, ValueError):
        return None


def _batches(rows: list, size: int, trades_cap: int) -> list:
    """[(chain, rows)]: SAME-CHAIN batches of at most `size` books (and at
    most `trades_cap` stored trades, unless one book alone), ordered by the
    global rank of each batch's first row. `rows` arrive most evidence
    first across every chain; walked chain by chain, a time cut dropped the
    whole of the second chain however strong its wallets. Interleaved by
    rank, a cut drops the thinnest wallets of EVERY chain."""
    per: dict = {}
    for i, r in enumerate(rows):
        per.setdefault((r.get("chain") or "").lower(), []).append((i, r))
    out = []
    for ch, items in per.items():
        part: list = []
        n = 0
        for i, r in items:
            c = _trade_count(r) or 0
            if part and (len(part) >= size or n + c > trades_cap):
                out.append((part[0][0], ch, [p for _, p in part]))
                part, n = [], 0
            part.append((i, r))
            n += c
        if part:
            out.append((part[0][0], ch, [p for _, p in part]))
    out.sort(key=lambda b: b[0])
    return [(ch, part) for _, ch, part in out]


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
    """The members MEETING the rule today: membership is permanent (master
    prompt 6.2), so a member under the rule (`lapsed_at`) stays on the
    roster by design -- compared with the replay it would read as a lasting
    gap ("a bug") when it is the owner's rule working."""
    return {(r["chain"], r["wallet"]) for r in engine.query(
        "SELECT chain, wallet FROM wallet_roster WHERE lapsed_at IS NULL")
        or []}


def _removed_keys() -> set:
    """The wallets the OWNER removed from Good Wallets and has not added
    back: good by the replay and off the roster on purpose, so they are
    counted as `held_out_by_owner` -- compared as a gap, every manual
    removal of a still-good wallet read as "a bug" (the review)."""
    return {(r["chain"], r["wallet"]) for r in engine.query(
        "SELECT chain, wallet FROM wallet_roster_manual WHERE removed=1")
        or []}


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
    need = _measured_rung()
    life = _need_evidence(_quality_ladder("PROVEN", lifetime=True))
    rungs = [r for r in dict.fromkeys((FLOOR, need, life)) if r]
    return {"evidence": {r: dict(_wq.EVIDENCE_GATES[r]) for r in rungs},
            "quality": {r: dict(_wq.QUALITY_GATES[r])
                        for r in ("CONSISTENT", "PROVEN")},
            "measured_rung": need,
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
    size, big = batch_size(), max_trades()
    stored = _stored()
    rows = _selected(cap + 1)
    # EVERY reason a pass stopped short: a time cut used to overwrite the
    # max cut, so a pass cut both ways said only "time".
    cut_by: list = []
    cut_why: list = []
    if len(rows) > cap:
        rows = rows[:cap]
        cut_by.append("max")
        cut_why.append(f"ROSTER_FUNNEL_MAX ({cap:,}) reached; the thinnest "
                       f"records were left out")
    roster = _roster_keys()
    removed = _removed_keys()
    # Too large to read: decided from the STORED count, before any read.
    keep = []
    too_large = 0
    for r in rows:
        n = _trade_count(r)
        if n is not None and n > big:
            too_large += 1
        else:
            keep.append(r)
    tally = _Tally(list(tables))
    batches = unread = failed_batches = 0
    apart = {"coverage_unread": 0, "context_unread": 0, "refused": 0}
    reached = too_large
    for ch, part in _batches(keep, size, big):
        if time.monotonic() - started > budget:
            cut_by.append("time")
            cut_why.append(f"ROSTER_FUNNEL_BUDGET_S ({budget:.0f}s) ran out")
            break
        stored_by = {norm_address(ch, r["wallet"]): r for r in part}
        seen: set = set()
        batches += 1
        reached += len(part)
        try:
            for addr, got in _wq.iter_wallets(ch, list(stored_by), now=t):
                seen.add(addr)
                read = got.get("read") or {}
                # A verdict reached without its coverage or its context is
                # built on a failed read: set apart, in no tally.
                if read.get("coverage") is False:
                    apart["coverage_unread"] += 1
                    continue
                if read.get("contexts") is False:
                    apart["context_unread"] += 1
                    continue
                rec = examine(got, tables, stored=stored_by.get(addr), at=t)
                if rec["x"]["refused"]:
                    # `assess` refused a truncated book: INSUFFICIENT by
                    # refusal, never a wallet that "fell at" a gate.
                    apart["refused"] += 1
                    continue
                tally.add((ch, addr), rec, stored_by.get(addr),
                          (ch, addr) in roster, (ch, addr) in removed)
        except Exception as e:                               # noqa: BLE001
            # A failed batch is UNREAD -- never a failed gate.
            failed_batches += 1
            print("[roster funnel] batch", type(e).__name__, str(e)[:100])
        unread += len(set(stored_by) - seen)
        if pause_s:
            time.sleep(pause_s)
    left = len(rows) - reached
    cut = ({"by": cut_by, "why": "; ".join(cut_why),
            "left": max(0, stored["at_floor"] - reached)} if cut_by else None)
    hist = dict(tally.history)
    hist["by_class"] = _history_classes(tally.history_keys)
    g = dict(tally.good)
    g["roster_total"] = stored["roster_total"]
    g["roster_lapsed"] = stored.get("roster_lapsed")
    g["roster_not_examined"] = (None if stored["roster_total"] is None else
                                max(0, stored["roster_total"] - g["on_roster"]))
    # The owner's removals are good by the replay and off the roster by
    # design: out of the comparison, said apart.
    g["agrees"] = ((g["replayed"] - g["held_out_by_owner"]) == g["on_roster"]
                   and not (g["replayed_not_on_roster"]
                            or g["on_roster_not_replayed"]))
    g["why"] = None if g["agrees"] else (
        "the replay and the roster disagree: a stored verdict older than the "
        "wallet's newest trades (or its TTL) is re-judged by the 10-minute "
        "verdict sweep, which moves the roster; a lasting gap is a bug")
    # The dormancy conditions against the quiet route's own verdicts: inside
    # the form-only subset a silent, unvetoed wallet IS good, and outside it
    # the route makes nobody good. Any count is the funnel disagreeing with
    # `judge`.
    d = tally.dormancy
    dormancy_gap = {"in_subset": d["silent_not_good_unvetoed"],
                    "outside_subset": tally.quiet_outside}
    doc = {
        "version": DOC_VERSION,
        "measured_at": t,
        "rules": _rules(),
        "timing": {"seconds": round(time.monotonic() - started, 2),
                   "selected": len(rows), "examined": tally.examined,
                   # Set apart, each in no tally and no funnel step.
                   "unread": unread, **apart, "too_large": too_large,
                   "failed_batches": failed_batches,
                   "not_reached": max(0, left), "batches": batches,
                   "batch": size, "max_trades": big,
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
                       "note": (f"among wallets whose REPLAYED evidence is "
                                f"{tally.need} or better (what CONSISTENT "
                                f"requires); a wallet can fail several"),
                       **tally.cond},
        "vetoes": {**tally.vetoes, "passing_quality_but_vetoed":
                   tally.vetoed_passing},
        "good": g,
        "history": hist,
        "dormancy": dict(tally.dormancy),
        "counterfactuals": {n: {"change": words[n][1], **tally.cf[n]}
                            for n in tally.cf},
        "self_check": {"drift": tally.drift,
                       "conditions_disagree": tally.disagree,
                       "verdicts": tally.verdict,
                       "dormancy_vs_quiet_route": dormancy_gap,
                       "ok": not tally.drift and not any(
                           tally.disagree.values()) and not any(
                           dormancy_gap.values())},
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
                "due_at": None, "last": None, "error": None}
_guard = threading.Lock()


def due(now: float | None = None) -> bool:
    """Not running, and either this process has not tried yet and the boot
    delay has passed, or the next pass is due: a day after a try, or
    `RETRY_S` after a try that raised."""
    t = time.time() if now is None else float(now)
    if _STATE["running"]:
        return False
    tried = _STATE["tried_at"]
    if tried is None:
        return t - _BOOT >= boot_delay_s()
    nxt = _STATE.get("due_at")
    return t >= (float(nxt) if nxt is not None else float(tried) + EVERY_S)


def kick(now: float | None = None) -> bool:
    """Start one pass in a daemon thread when due. Never blocks, never
    raises: True when a pass was started."""
    with _guard:
        if not due(now):
            return False
        t = time.time() if now is None else float(now)
        _STATE.update(running=True, started_at=int(time.time()),
                      tried_at=t, due_at=t + EVERY_S, error=None)

    def work():
        try:
            run()
        except Exception as e:                               # noqa: BLE001
            # The try was stamped BEFORE the pass, so a failure waited the
            # whole day; it tries again in about an hour. /health carries
            # the exception's NAME only -- its text can quote a row or a
            # path -- and the log has the detail.
            _STATE["due_at"] = t + RETRY_S
            _STATE["error"] = type(e).__name__
            print("[roster funnel] pass failed", type(e).__name__,
                  str(e)[:200])
        finally:
            _STATE["running"] = False

    try:
        threading.Thread(target=work, name="roster-funnel",
                         daemon=True).start()
    except Exception as e:                                   # noqa: BLE001
        _STATE.update(running=False, due_at=t + RETRY_S,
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
