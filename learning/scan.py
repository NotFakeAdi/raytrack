"""A shadow reading of one scan, from what was knowable when it ran.

**It changes nothing.** No alert consults it, no threshold moves, and there is
no path from here to a card. It exists so that a question can be asked later:
"for scans that read CAUTION at the time, what actually happened?" -- and so
that the answer is measured against evidence frozen before the outcome
existed rather than reconstructed afterwards.

Three design rules, each of which is a way this could quietly become
dishonest:

**Nine axes, never one score.** A single number cannot say "the wallets look
strong and the deployer is unknown", and a reader handed one supplies the
missing half themselves. Each axis carries its own state, its evidence, what
it could not see, and the sample it rests on.

**Unknown is not adverse, and missing is not favourable.** A scan that could
not read the deployer has an UNKNOWN deployer axis. It does not become a
point against the token, and it does not quietly drop out of the average
either -- it lowers coverage, which is printed.

**A thin sample cannot produce a strong reading.** Three usable wallets is
three wallets. The headline is capped by coverage and by sample, so a scan
that saw almost nothing cannot come back confident in either direction.

The evidence itself is NOT recomputed here. `discovery_wallets` already
holds a per-wallet verdict stamped with its own `observed_at`, and
`discovery_runs` froze the market context and the cohort counts. This module
reads those and the point-in-time feature families; it owns no business
logic of its own, because a second implementation of "is this wallet any
good" would disagree with the first within a month.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe
from . import contract as c

ASSESSMENT_VERSION = 1

# ------------------------------------------------------------ the verdicts --
#
# Deliberately not "safe", "legit" or "rug-proof". Every one of those is a
# claim about the future or about a person, and this layer can make neither.
# What it can say is what the evidence it could see pointed at.
FAVOURABLE = "FAVORABLE_EVIDENCE"
CAUTION = "CAUTION"
ADVERSE = "AVOID_EVIDENCE"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
BLOCKED = "BLOCKED"
UNAVAILABLE = "UNAVAILABLE"

ASSESSMENTS = (FAVOURABLE, CAUTION, ADVERSE, INSUFFICIENT, BLOCKED,
               UNAVAILABLE)

ASSESSMENT_MEANING = {
    FAVOURABLE: "the evidence this scan could see pointed one way, on a "
                "sample big enough to say so. Not a recommendation, and not "
                "a claim about what happens next",
    CAUTION: "evidence on both sides, or enough missing that a confident "
             "reading would be an invention",
    ADVERSE: "the evidence this scan could see pointed against it. An "
             "on-chain characterisation, never a claim about anybody",
    INSUFFICIENT: "too little was readable to say anything either way",
    BLOCKED: "a rule stopped the scan before it could look",
    UNAVAILABLE: "the scan itself did not finish",
}

# ------------------------------------------------------------- the axes ----
A_MARKET = "TOKEN_MARKET"
A_LIQUIDITY = "LIQUIDITY"
A_WALLETS = "WALLET_QUALITY"
A_ENTRY = "EARLY_ENTRY"
A_DEPLOYER = "DEPLOYER"
A_FUNDING = "FUNDING"
A_CLUSTER = "COORDINATION"
A_RISK = "TRADEABILITY"
A_COVERAGE = "DATA_COVERAGE"

AXES = (A_MARKET, A_LIQUIDITY, A_WALLETS, A_ENTRY, A_DEPLOYER, A_FUNDING,
        A_CLUSTER, A_RISK, A_COVERAGE)

AXIS_ASKS = {
    A_MARKET: "what the market looked like when the scan ran",
    A_LIQUIDITY: "how much could be traded against, and how it sat against "
                 "the market cap",
    A_WALLETS: "what this bot already knew about the wallets holding it",
    A_ENTRY: "whether the notable holders got in early, by the scan's own "
             "entry methodology",
    A_DEPLOYER: "what had been shipped by this deployer before, as of the "
                "scan",
    A_FUNDING: "who had paid the holders, and how directly",
    A_CLUSTER: "whether the holders were connected to each other by "
               "evidence this bot had already drawn",
    A_RISK: "whether the token could be read and priced at all",
    A_COVERAGE: "how much of the above was actually answerable",
}

# States an axis can be in. UNKNOWN and NOT_APPLICABLE are separate on
# purpose: "we could not see" and "there is nothing here to see" are
# different facts, and averaging them together is how a coverage figure
# starts flattering itself.
AX_FAVOURABLE = "FAVORABLE"
AX_NEUTRAL = "NEUTRAL"
AX_ADVERSE = "ADVERSE"
AX_UNKNOWN = "UNKNOWN"
AX_NOT_APPLICABLE = "NOT_APPLICABLE"

# A reading needs this much of the picture and this many usable wallets
# before it may be anything but CAUTION or INSUFFICIENT.
MIN_COVERAGE_FOR_A_VERDICT = 0.55
MIN_WALLETS_FOR_A_VERDICT = 8
THIN_LIQUIDITY_USD = 10_000.0
DEEP_LIQUIDITY_USD = 60_000.0
# Liquidity under this share of market cap is thin whatever the dollar
# figure says -- a $40k pool under a $40m cap is not depth.
THIN_LIQ_RATIO = 0.02


def _now() -> int:
    return int(time.time())


class Axis(dict):
    """One line of reasoning, with what it could not see attached."""

    @classmethod
    def make(cls, name: str, state: str, *, evidence=None, missing=None,
             sample=None, provenance: str = "", figure=None):
        return cls({
            "axis": name, "asks": AXIS_ASKS.get(name, ""), "state": state,
            "evidence": list(evidence or []), "missing": list(missing or []),
            "sample": sample, "provenance": provenance, "figure": figure,
        })


# ------------------------------------------------------- the scan's record --

@safe({})
def scan_facts(run_id: int) -> dict:
    """What the scan itself recorded. No provider, no recomputation.

    Every number here was written while the scan was running, so it is
    contemporaneous by construction -- which is the only reason this layer
    can claim to be point-in-time about a moment that has already passed.
    """
    run = engine.one(
        "SELECT id, chain, token, symbol, source, status, started_at, "
        "finished_at, token_context, stages, holders_read, analysed, "
        "excluded, qualified, usable, notable, enriched, not_notable, "
        "needs_evidence, high_confidence, provider_calls, duration_ms, error "
        "FROM discovery_runs WHERE id=?", (int(run_id),))
    if not run:
        return {}
    out = dict(run)
    out["token_context"] = engine.decode(out.get("token_context")) or {}
    out["stages"] = engine.decode(out.get("stages")) or {}
    out["wallets"] = [dict(r) for r in (engine.query(
        "SELECT wallet, rank, discovery_score, alpha_quality, trust_score, "
        "early_entry, wallet_quality, bot_score, mm_score, excluded, "
        "exclusion_code, classification, label, sample_size, data_quality, "
        "observed_at FROM discovery_wallets WHERE run_id=? "
        "ORDER BY rank ASC LIMIT 200", (int(run_id),)) or [])]
    return out


def reference_ts(run: dict) -> int:
    """T0 for a scan: when it FINISHED.

    Not when it started. Everything the scan learned, it learned by the time
    it finished, and a feature bounded on the start time would exclude the
    scan's own findings from its own assessment.
    """
    return int(run.get("finished_at") or run.get("started_at") or 0)


# ------------------------------------------------------------- the axes -----

def _market_axis(ctx: dict) -> Axis:
    mcap, price = ctx.get("mcap"), ctx.get("price")
    missing = [k for k, v in (("market cap", mcap), ("price", price))
               if v is None]
    if mcap is None and price is None:
        return Axis.make(A_MARKET, AX_UNKNOWN, missing=missing,
                         provenance="discovery_runs.token_context")
    ev = []
    if mcap is not None:
        ev.append(f"market cap ${float(mcap):,.0f} when the scan ran")
    if ctx.get("holders") is not None:
        ev.append(f"{int(ctx['holders']):,} holders read")
    return Axis.make(A_MARKET, AX_NEUTRAL, evidence=ev, missing=missing,
                     figure=mcap, provenance="discovery_runs.token_context")


def _liquidity_axis(ctx: dict) -> Axis:
    liq, mcap = ctx.get("liquidity"), ctx.get("mcap")
    if liq is None:
        return Axis.make(A_LIQUIDITY, AX_UNKNOWN,
                         missing=["no liquidity reading at scan time"],
                         provenance="discovery_runs.token_context")
    liq = float(liq)
    ev, state = [f"${liq:,.0f} of liquidity when the scan ran"], AX_NEUTRAL
    ratio = (liq / float(mcap)) if mcap else None
    if ratio is not None:
        ev.append(f"{ratio * 100:.1f}% of the market cap")
    if liq < THIN_LIQUIDITY_USD or (ratio is not None
                                    and ratio < THIN_LIQ_RATIO):
        state = AX_ADVERSE
        ev.append("thin enough that a moderate exit moves the price")
    elif liq >= DEEP_LIQUIDITY_USD:
        state = AX_FAVOURABLE
    return Axis.make(A_LIQUIDITY, state, evidence=ev, figure=liq,
                     missing=[] if mcap else ["no market cap to measure it "
                                              "against"],
                     provenance="discovery_runs.token_context")


def _wallet_axis(run: dict) -> Axis:
    """Read from the scan's own per-wallet verdicts. Nothing recomputed."""
    rows = [w for w in (run.get("wallets") or []) if not w.get("excluded")]
    usable = len(rows)
    if not usable:
        return Axis.make(
            A_WALLETS, AX_UNKNOWN, sample=0,
            missing=["no wallet survived the scan's own exclusions"],
            provenance="discovery_wallets")
    # The run row's own count first. `analyse` stores `notable` as a frozen
    # summary (SS36: counts are stored, not derived later), and deriving it
    # again from `classification` disagreed with it -- the scan said 22 and
    # this said 0, because not every row carries the field. One number, from
    # the writer that owns it.
    stored_notable = run.get("notable")
    notable = ([None] * int(stored_notable) if stored_notable is not None
               else [w for w in rows
                     if (w.get("classification") or "").upper()
                     not in ("", "NOT_NOTABLE")])
    quality = [float(w["wallet_quality"]) for w in rows
               if w.get("wallet_quality") is not None]
    bots = [w for w in rows if (w.get("bot_score") or 0) >= 70]
    thin = [w for w in rows if (w.get("sample_size") or 0) < 5]

    ev = [f"{usable} wallets the scan could judge",
          f"{len(notable)} it called notable"]
    missing = []
    state = AX_NEUTRAL
    if quality:
        avg = sum(quality) / len(quality)
        ev.append(f"median quality {sorted(quality)[len(quality) // 2]:.0f} "
                  f"over {len(quality)} judged")
        if usable >= MIN_WALLETS_FOR_A_VERDICT:
            state = (AX_FAVOURABLE if avg >= 60 else
                     AX_ADVERSE if avg <= 25 else AX_NEUTRAL)
    else:
        missing.append("no wallet carried a quality score")
    if len(quality) < usable:
        missing.append(f"{usable - len(quality)} wallets were not scored")
    if bots:
        ev.append(f"{len(bots)} look automated by the scan's own measure")
    if thin:
        missing.append(f"{len(thin)} were judged on fewer than five trades")
    # A thin sample cannot carry a verdict, whichever way it points -- and
    # it has to SAY so whether or not there was a verdict to withdraw.
    # Guarding this on `state != NEUTRAL` meant the commonest case, too few
    # wallets to form an opinion at all, reported nothing missing.
    if usable < MIN_WALLETS_FOR_A_VERDICT:
        missing.append(f"{usable} usable wallets is under the "
                       f"{MIN_WALLETS_FOR_A_VERDICT} this layer will call a "
                       f"verdict on")
        state = AX_NEUTRAL
    return Axis.make(A_WALLETS, state, evidence=ev, missing=missing,
                     sample=usable, provenance="discovery_wallets")


def _entry_axis(run: dict) -> Axis:
    rows = [w for w in (run.get("wallets") or []) if not w.get("excluded")]
    scored = [float(w["early_entry"]) for w in rows
              if w.get("early_entry") is not None]
    if not scored:
        return Axis.make(
            A_ENTRY, AX_UNKNOWN, sample=0,
            missing=["no holder had a readable entry, so how early they were "
                     "is not a question this scan answered"],
            provenance="discovery_wallets.early_entry")
    early = sum(1 for v in scored if v >= 60)
    state = AX_NEUTRAL
    if len(scored) >= MIN_WALLETS_FOR_A_VERDICT:
        share = early / len(scored)
        state = AX_FAVOURABLE if share >= 0.5 else (
            AX_ADVERSE if share <= 0.1 else AX_NEUTRAL)
    return Axis.make(
        A_ENTRY, state, sample=len(scored),
        evidence=[f"{early} of {len(scored)} priced entries were early by "
                  f"the scan's own methodology"],
        missing=([] if len(scored) >= MIN_WALLETS_FOR_A_VERDICT else
                 [f"{len(scored)} priced entries is too few to read a "
                  f"pattern from"]),
        provenance="discovery_wallets.early_entry")


def _deployer_axis(fam: dict) -> Axis:
    p = (fam or {}).get("payload") or {}
    if not p.get("known"):
        return Axis.make(A_DEPLOYER, AX_UNKNOWN,
                         missing=[p.get("why") or "no deployer was resolved "
                                                  "by the time of the scan"],
                         provenance="learning/features.deployer")
    n = p.get("prior_deployments")
    ev = [f"{n} earlier deployment(s) on record by then"]
    if p.get("days_since_last") is not None:
        ev.append(f"the last was {p['days_since_last']:.0f} days before")
    # A repeat deployer is a FACT, not a verdict. Serial launching is what
    # a launchpad account does and also what a serial rugger does, and this
    # layer cannot tell those apart from a count.
    return Axis.make(
        A_DEPLOYER, AX_NEUTRAL, evidence=ev, sample=n,
        missing=[p.get("prior_outcomes_why")] if p.get("prior_outcomes")
        is None else [],
        figure=n, provenance="learning/features.deployer")


def _funding_axis(fam: dict) -> Axis:
    p = (fam or {}).get("payload") or {}
    if not p.get("funded"):
        return Axis.make(A_FUNDING, AX_UNKNOWN,
                         missing=["no funding edge was recorded for the "
                                  "subject by scan time"],
                         provenance="learning/features.funding")
    ev = [f"{p.get('edges')} funding edge(s) by then",
          f"{p.get('from_a_wallet')} from a wallet rather than a venue"]
    state = AX_NEUTRAL
    since = p.get("seconds_since_wallet_funding")
    if since is not None and since <= 3600:
        ev.append("funded by a wallet within the hour before")
        state = AX_ADVERSE
    return Axis.make(A_FUNDING, state, evidence=ev,
                     sample=p.get("edges"),
                     missing=["funding carries no observation time, so this "
                              "is bounded on chain time and may include an "
                              "edge the bot learned later"],
                     provenance="learning/features.funding")


def _cluster_axis(fam: dict, run: dict) -> Axis:
    """Connection between holders, as EVIDENCE. Never an accusation.

    "Coordinated" here means edges this bot had already drawn between
    addresses. It is not a claim about who operates them, it is not a claim
    that anything unlawful happened, and the wording stays on the evidence
    for that reason.
    """
    p = (fam or {}).get("payload") or {}
    links = p.get("relationships")
    if not links:
        return Axis.make(
            A_CLUSTER, AX_UNKNOWN,
            missing=[p.get("relationship_basis")
                     or "no relationship had been drawn by scan time",
                     p.get("in_a_cluster_why") or ""],
            provenance="learning/features.cluster")
    ev = [f"{links} relationship(s) already drawn by scan time"]
    if p.get("shared_funder_links"):
        ev.append(f"{p['shared_funder_links']} from a shared funder")
    return Axis.make(
        A_CLUSTER, AX_NEUTRAL, evidence=ev, sample=links,
        missing=["membership of a cluster AS OF a past moment is not "
                 "answerable for rows written before .210"],
        provenance="learning/features.cluster")


def _risk_axis(run: dict, ctx: dict) -> Axis:
    status = (run.get("status") or "").lower()
    if status not in ("done", "ok", "complete", "completed"):
        return Axis.make(A_RISK, AX_ADVERSE,
                         evidence=[f"the scan ended {status or 'unfinished'}"],
                         missing=[run.get("error") or ""],
                         provenance="discovery_runs.status")
    read = run.get("holders_read")
    if not read:
        return Axis.make(
            A_RISK, AX_UNKNOWN,
            missing=["the holder list could not be read, which is a fact "
                     "about the explorer as much as about the token"],
            provenance="discovery_runs.holders_read")
    return Axis.make(A_RISK, AX_NEUTRAL,
                     evidence=[f"{read} holders readable",
                               f"priced at ${ctx['price']}"
                               if ctx.get("price") else "no price was read"],
                     sample=read, provenance="discovery_runs")


# ----------------------------------------------------------- the assembly --

def assess(run: dict, families: dict | None = None) -> dict:
    """One shadow assessment. Deterministic over the same stored rows.

    Deterministic matters more than it sounds: an assessment that moves
    between two runs over identical inputs cannot be compared with the
    outcome that followed it, because there is no single thing that was
    said. Nothing here reads a clock except to stamp `computed_at`.
    """
    ctx = run.get("token_context") or {}
    fams = families or {}
    axes = [
        _market_axis(ctx),
        _liquidity_axis(ctx),
        _wallet_axis(run),
        _entry_axis(run),
        _deployer_axis(fams.get(c.F_DEPLOYER)),
        _funding_axis(fams.get(c.F_FUNDING)),
        _cluster_axis(fams.get(c.F_CLUSTER), run),
        _risk_axis(run, ctx),
    ]
    answered = [a for a in axes if a["state"] != AX_UNKNOWN]
    coverage = len(answered) / float(len(axes)) if axes else 0.0
    axes.append(Axis.make(
        A_COVERAGE,
        AX_FAVOURABLE if coverage >= MIN_COVERAGE_FOR_A_VERDICT
        else AX_NEUTRAL,
        evidence=[f"{len(answered)} of {len(axes)} axes could be answered"],
        missing=[a["axis"] for a in axes if a["state"] == AX_UNKNOWN],
        figure=round(coverage, 3), provenance="derived"))

    good = [a for a in axes if a["state"] == AX_FAVOURABLE
            and a["axis"] != A_COVERAGE]
    bad = [a for a in axes if a["state"] == AX_ADVERSE]
    usable_wallets = next((a["sample"] for a in axes
                           if a["axis"] == A_WALLETS), 0) or 0

    status = (run.get("status") or "").lower()
    if status in ("failed", "error"):
        verdict = UNAVAILABLE
    elif status in ("blocked", "skipped"):
        verdict = BLOCKED
    elif coverage < MIN_COVERAGE_FOR_A_VERDICT or \
            usable_wallets < MIN_WALLETS_FOR_A_VERDICT:
        # THE GUARD THAT MATTERS. A scan that saw almost nothing cannot come
        # back confident in either direction, however the few axes it did
        # answer happened to fall.
        verdict = INSUFFICIENT if not (good or bad) else CAUTION
    elif bad and not good:
        verdict = ADVERSE
    elif good and not bad:
        verdict = FAVOURABLE
    else:
        verdict = CAUTION

    return {
        "assessment": verdict,
        "headline": _headline(verdict, good, bad, coverage, usable_wallets),
        "axes": axes,
        "favourable": [e for a in good for e in a["evidence"]],
        "adverse": [e for a in bad for e in a["evidence"]],
        "unknown": [f"{a['axis']}: {'; '.join(x for x in a['missing'] if x)}"
                    for a in axes if a["missing"]],
        "coverage": round(coverage, 3),
        "sample": {
            "usable_wallets": usable_wallets,
            "holders_read": run.get("holders_read"),
            "notable": run.get("notable"),
            "axes_answered": len(answered),
            "axes_total": len(axes),
        },
        "data_state": (c.AVAILABLE if coverage >= MIN_COVERAGE_FOR_A_VERDICT
                       else c.PARTIAL if answered else c.UNAVAILABLE),
        "version": ASSESSMENT_VERSION,
    }


def _headline(verdict: str, good: list, bad: list, coverage: float,
              wallets: int) -> str:
    if verdict == UNAVAILABLE:
        return "the scan did not finish, so there is nothing to read"
    if verdict == BLOCKED:
        return "a rule stopped this before it could be looked at"
    if verdict == INSUFFICIENT:
        return (f"{round(coverage * 100)}% of the picture and {wallets} "
                f"usable wallets -- too little to say anything either way")
    parts = []
    if good:
        parts.append(f"{len(good)} axis/axes pointed favourably")
    if bad:
        parts.append(f"{len(bad)} pointed against")
    return (f"{'; '.join(parts)} on {round(coverage * 100)}% coverage and "
            f"{wallets} usable wallets. Evidence about what was visible, "
            f"not a forecast")


# ------------------------------------------------------------- persisting --

@safe(False)
def store(run: dict, got: dict) -> bool:
    """Write the assessment. Idempotent per (run, version).

    Never rewritten for the same version: an assessment that moved after the
    outcome arrived could not be evidence about what was said beforehand.
    A changed rule gets a new `ASSESSMENT_VERSION`, and both remain.
    """
    return bool(engine.execute(
        "INSERT INTO scan_assessments(run_id,chain,token,version,"
        "reference_ts,assessment,headline,axes,favourable,adverse,unknown,"
        "coverage,sample,data_state,source,computed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, run_id, version) DO NOTHING",
        (int(run["id"]), run["chain"], norm_address(run["chain"],
                                                   run["token"]),
         int(got["version"]), reference_ts(run), got["assessment"],
         got["headline"], engine.encode(got["axes"]),
         engine.encode(got["favourable"]), engine.encode(got["adverse"]),
         engine.encode(got["unknown"]), got["coverage"],
         engine.encode(got["sample"]), got["data_state"], run.get("source"),
         _now()), write=True))


@safe(None)
def stored(run_id: int, version: int = ASSESSMENT_VERSION):
    row = engine.one("SELECT * FROM scan_assessments WHERE run_id=? AND "
                     "version=?", (int(run_id), int(version)))
    if not row:
        return None
    out = dict(row)
    for k in ("axes", "favourable", "adverse", "unknown", "sample"):
        out[k] = engine.decode(out.get(k))
    return out


@safe({})
def distribution(since: int = 0) -> dict:
    """How the assessments fall, and what they are NOT evidence of."""
    rows = engine.query(
        "SELECT assessment, COUNT(*) AS n, AVG(coverage) AS cov "
        "FROM scan_assessments WHERE reference_ts>=? GROUP BY assessment",
        (int(since),)) or []
    return {
        "by_assessment": {r["assessment"]: r["n"] for r in rows},
        "coverage_by_assessment": {r["assessment"]: r["cov"] for r in rows},
        "meaning": ASSESSMENT_MEANING,
        "axes": {a: AXIS_ASKS[a] for a in AXES},
        "total": sum(r["n"] for r in rows),
        "not_a_score": (
            "a count of assessments says how often the evidence looked a "
            "certain way, and nothing at all about whether those readings "
            "were right. That needs matured outcomes, an explicit "
            "denominator and a population -- and is not computed here"),
    }
