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

# Bumped in .212. Version 1 read `early_entry`, which is a wallet-level
# score needing three priced entries across tokens and is therefore NULL for
# almost every holder -- so EARLY_ENTRY was UNKNOWN on every scan while the
# per-holder entry timestamps sat unread in the row beside it. It also
# computed FUNDING and COORDINATION for the token's DEPLOYER while describing
# them as being about the holders.
#
# Version 2 reads the evidence those axes always claimed to read. Existing
# v1 rows are NOT rewritten: they are what was said at the time under the
# rules of the time, and an evaluation joined to them stays joined. A v2
# assessment is written alongside, and the two are never pooled -- every
# report groups by version.
# Version 3 adds OPTIONAL Nansen evidence (Phase 5). The verdict machinery
# is untouched: outside evidence is appended to an axis and never sets an
# axis state, so with `NANSEN_ENABLED` off a v3 reading of a run is the same
# verdict v2 gave it -- asserted by a test rather than assumed. The version
# still moves, because two readings with different evidence attached are two
# readings and a report that pooled them would describe neither.
ASSESSMENT_VERSION = 3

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

# WHERE AN AXIS GETS ITS EVIDENCE, which decides whether fixing it can
# improve a scan that has already been stored.
#
# This distinction cost a release to learn. Three axes read UNKNOWN on every
# scan and all three were fixed in the same pass, so it was natural to say
# "coverage is fixed" -- but only one of the fixes reaches the past. The
# entry evidence was written into the scan's own row and merely read from
# the wrong field, so re-assessing a stored scan recovers it. Funding and
# coordination read tables that are stamped only from `.212` onward, so no
# amount of re-assessment invents a stamp for a row written before then.
# A coverage figure that does not separate these two is a promise about
# next week presented as a measurement of today.
RECOVERY_RETROACTIVE = "RETROACTIVELY_RECOVERABLE"
RECOVERY_FUTURE_ONLY = "FUTURE_ONLY"

AXIS_RECOVERY = {
    # Recorded by the scan itself, into `discovery_runs` / `discovery_wallets`.
    # Contemporaneous by construction, so re-reading it is not invention.
    A_MARKET: RECOVERY_RETROACTIVE,
    A_LIQUIDITY: RECOVERY_RETROACTIVE,
    A_WALLETS: RECOVERY_RETROACTIVE,
    A_ENTRY: RECOVERY_RETROACTIVE,
    A_RISK: RECOVERY_RETROACTIVE,
    A_COVERAGE: RECOVERY_RETROACTIVE,
    # Read from tables outside the scan, which carry an observation stamp
    # only for rows written from `.212`. An older row is excluded rather
    # than dated from chain time, so these improve with new data and with
    # nothing else.
    A_DEPLOYER: RECOVERY_FUTURE_ONLY,
    A_FUNDING: RECOVERY_FUTURE_ONLY,
    A_CLUSTER: RECOVERY_FUTURE_ONLY,
}

RECOVERY_MEANING = {
    RECOVERY_RETROACTIVE: (
        "the evidence was written by the scan itself, so re-assessing a "
        "stored scan under improved rules recovers it"),
    RECOVERY_FUTURE_ONLY: (
        "the evidence lives in a table stamped only from .212 onward. "
        "Coverage here improves as new rows are observed and cannot be "
        "improved by re-reading old ones"),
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
             sample=None, provenance: str = "", figure=None, sources=None):
        return cls({
            "axis": name, "asks": AXIS_ASKS.get(name, ""), "state": state,
            "evidence": list(evidence or []), "missing": list(missing or []),
            "sample": sample, "provenance": provenance, "figure": figure,
            # Which sources contributed to this line of reasoning. Defaults
            # to RayTrack's own record, which is where every axis started
            # and where every axis STATE still comes from.
            "sources": list(sources or ["RAYTRACK"]),
        })


def with_nansen(axis: "Axis", lines) -> "Axis":
    """Add outside evidence to an axis WITHOUT moving it.

    §15's rule, in one function so there is one place to check it. The
    state is untouched, the sample is untouched, and an axis that could see
    nothing of its own stays UNKNOWN however much Nansen has to say -- a
    verdict resting on one outside provider is that provider's verdict.

    What changes is what a reader can see: the evidence lines, each naming
    its source, and `sources` so a UI can offer them separately.
    """
    if not lines:
        return axis
    out = Axis(dict(axis))
    out["evidence"] = list(axis.get("evidence") or []) + list(lines)
    out["sources"] = sorted(set(axis.get("sources") or ["RAYTRACK"])
                            | {"NANSEN"})
    return out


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
    out["wallets"] = []
    for r in (engine.query(
            "SELECT wallet, rank, discovery_score, alpha_quality, "
            "trust_score, early_entry, wallet_quality, bot_score, mm_score, "
            "excluded, exclusion_code, classification, label, sample_size, "
            "data_quality, observed_at, token_metrics "
            "FROM discovery_wallets WHERE run_id=? "
            "ORDER BY rank ASC LIMIT 200", (int(run_id),)) or []):
        row = dict(r)
        # The entry the scan itself read for THIS token, which is the only
        # contemporaneous entry evidence there is. `early_entry` is a
        # wallet-level score needing three priced entries across tokens, so
        # it is NULL for almost every holder -- and reading only that made
        # the EARLY_ENTRY axis UNKNOWN on 100% of scans while the entry
        # timestamps sat unread in the row beside it.
        metrics = engine.decode(row.pop("token_metrics", None)) or {}
        row["entry"] = (metrics.get("scan") or {}) if isinstance(
            metrics, dict) else {}
        out["wallets"].append(row)
    return out


def reference_ts(run: dict) -> int:
    """T0 for a scan: when it FINISHED. 0 when it has not.

    Not when it started. Everything the scan learned, it learned by the time
    it finished, and a feature bounded on the start time would exclude the
    scan's own findings from its own assessment.

    And an unfinished scan has NO T0 at all. This used to fall back to
    `started_at`, which is the more dangerous of the two errors: a scan that
    crashed at minute nine would be dated from minute zero and then read as
    though everything it never managed to learn had been known all along.
    A run still in flight is not a moment that can be reconstructed, so the
    honest answer is no answer. Callers treat 0 as "cannot be placed in
    time" -- `store` below refuses to write one, so a caller cannot get
    round this by not checking.
    """
    return int(run.get("finished_at") or 0)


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


def _entry_axis(run: dict, token_fam: dict | None = None) -> Axis:
    """How early the holders were, relative to what was knowable at T0.

    THREE DIFFERENT CLOCKS, and conflating any two of them is the whole
    difficulty:

      * when the token launched on chain (`deployments.deployed_at`)
      * when THIS BOT first recorded a trade in it
      * when the holder entered, as the scan read it

    A holder that entered before this bot had ever seen the token is early
    against the chain and unmeasurable against the record, so the basis is
    named on the axis rather than left for a reader to assume. When no
    launch reference exists at all the answer is UNKNOWN -- an entry with
    nothing to be early RELATIVE TO is not a percentile waiting to be
    computed.
    """
    rows = [w for w in (run.get("wallets") or []) if not w.get("excluded")]
    entries = [w for w in rows if (w.get("entry") or {}).get("entry_ts")]
    payload_ts = [int(w["entry"]["entry_ts"]) for w in entries]

    # The reference: the token's launch if it is known, else the first trade
    # this bot recorded. Named either way.
    fam = (token_fam or {}).get("payload") or {}
    launch = fam.get("launch_ts")
    basis = fam.get("age_basis") or "unknown"

    if not entries:
        # Fall back to the wallet-level score where the scan managed one.
        scored = [float(w["early_entry"]) for w in rows
                  if w.get("early_entry") is not None]
        if not scored:
            return Axis.make(
                A_ENTRY, AX_UNKNOWN, sample=0,
                missing=["no holder carried a readable entry, and no "
                         "wallet-level entry score was computed -- how early "
                         "they were is not a question this scan answered"],
                provenance="discovery_wallets.token_metrics / early_entry")
        early = sum(1 for v in scored if v >= 60)
        state = AX_NEUTRAL
        if len(scored) >= MIN_WALLETS_FOR_A_VERDICT:
            share = early / len(scored)
            state = (AX_FAVOURABLE if share >= 0.5 else
                     AX_ADVERSE if share <= 0.1 else AX_NEUTRAL)
        return Axis.make(
            A_ENTRY, state, sample=len(scored),
            evidence=[f"{early} of {len(scored)} holders scored early by the "
                      f"scan's own wallet-level methodology"],
            provenance="discovery_wallets.early_entry")

    if not launch:
        return Axis.make(
            A_ENTRY, AX_UNKNOWN, sample=len(entries),
            evidence=[f"{len(entries)} holders had a readable entry time"],
            missing=["no launch or first-trade reference for the token, so "
                     "there is nothing for those entries to be early "
                     "RELATIVE TO"],
            provenance="discovery_wallets.token_metrics")

    launch = int(launch)
    ages = [max(0, ts - launch) for ts in payload_ts]
    within_hour = sum(1 for a in ages if a <= 3600)
    within_day = sum(1 for a in ages if a <= 86400)
    median_age = sorted(ages)[len(ages) // 2]
    caps = [float(w["entry"]["entry_mcap"]) for w in entries
            if w["entry"].get("entry_mcap")]

    state = AX_NEUTRAL
    if len(entries) >= MIN_WALLETS_FOR_A_VERDICT:
        share = within_day / len(entries)
        state = (AX_FAVOURABLE if share >= 0.5 else
                 AX_ADVERSE if share <= 0.1 else AX_NEUTRAL)

    evidence = [
        f"{len(entries)} holders with a readable entry",
        f"{within_hour} entered within an hour of the reference, "
        f"{within_day} within a day",
        f"median entry {median_age // 3600}h after it",
    ]
    if caps:
        evidence.append(f"median entry market cap "
                        f"${sorted(caps)[len(caps) // 2]:,.0f} over "
                        f"{len(caps)} priced entries")
    return Axis.make(
        A_ENTRY, state, sample=len(entries), evidence=evidence,
        figure=median_age,
        missing=([] if len(entries) >= MIN_WALLETS_FOR_A_VERDICT else
                 [f"{len(entries)} readable entries is under the "
                  f"{MIN_WALLETS_FOR_A_VERDICT} this layer will read a "
                  f"pattern from"])
        + ([] if len(caps) == len(entries) else
           [f"{len(entries) - len(caps)} entries could not be priced"]),
        provenance=f"discovery_wallets.token_metrics, measured against "
                   f"{basis}")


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


def _funding_axis(holders: dict | None) -> Axis:
    """Who had paid the HOLDERS by T0, and how directly.

    Holders, not the deployer. The axis has always been described this way
    and was computed for the token's deployer instead -- which has no
    funding edge in most stores, so the axis read UNKNOWN on every scan
    while the holders' own edges sat there unread.
    """
    h = holders or {}
    if not h.get("checked"):
        return Axis.make(A_FUNDING, AX_UNKNOWN,
                         missing=["no holder could be checked for funding"],
                         provenance="funding_edges, bounded at T0")
    if not h.get("funded"):
        return Axis.make(
            A_FUNDING, AX_UNKNOWN, sample=h.get("checked"),
            missing=[f"none of the {h['checked']} holders checked had a "
                     f"funding edge recorded by scan time"],
            provenance="funding_edges, bounded at T0")
    ev = [f"{h['funded']} of {h['checked']} holders had a funding edge by "
          f"then",
          f"{h.get('from_a_wallet', 0)} funded by a wallet rather than a "
          f"venue"]
    state = AX_NEUTRAL
    if h.get("shared_funders"):
        ev.append(f"{h['shared_funders']} funder(s) paid more than one of "
                  f"them")
        state = AX_ADVERSE
    if h.get("funded_just_before"):
        ev.append(f"{h['funded_just_before']} funded within an hour before "
                  f"the scan")
        state = AX_ADVERSE
    return Axis.make(A_FUNDING, state, evidence=ev, sample=h.get("checked"),
                     missing=h.get("missing") or [],
                     provenance="funding_edges, bounded at T0")


def _cluster_axis(holders: dict | None, run: dict) -> Axis:
    """Connection between the HOLDERS, as EVIDENCE. Never an accusation.

    "Coordinated" here means edges this bot had already drawn between the
    addresses this scan found. It is not a claim about who operates them, it
    is not a claim that anything unlawful happened, and the wording stays on
    the evidence for that reason.
    """
    h = holders or {}
    if not h.get("checked"):
        return Axis.make(A_CLUSTER, AX_UNKNOWN,
                         missing=["no holder could be checked for links"],
                         provenance="wallet_relationships, bounded at T0")
    links = h.get("links") or 0
    if not links:
        return Axis.make(
            A_CLUSTER, AX_UNKNOWN, sample=h.get("checked"),
            missing=[f"no relationship had been drawn between any of the "
                     f"{h['checked']} holders by scan time"]
                    + (h.get("missing") or []),
            provenance="wallet_relationships, bounded at T0")
    ev = [f"{links} relationship(s) already drawn between these holders by "
          f"scan time"]
    if h.get("link_kinds"):
        ev.append(", ".join(f"{n} {k}" for k, n
                            in sorted(h["link_kinds"].items())))
    return Axis.make(
        A_CLUSTER, AX_ADVERSE if links >= 3 else AX_NEUTRAL,
        evidence=ev, sample=h.get("checked"),
        missing=h.get("missing") or [],
        provenance="wallet_relationships, bounded at T0")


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

def assess(run: dict, families: dict | None = None,
           holder_evidence: dict | None = None,
           nansen: dict | None = None) -> dict:
    """One shadow assessment. Deterministic over the same stored rows.

    Deterministic matters more than it sounds: an assessment that moves
    between two runs over identical inputs cannot be compared with the
    outcome that followed it, because there is no single thing that was
    said. Nothing here reads a clock except to stamp `computed_at`.
    """
    ctx = run.get("token_context") or {}
    fams = families or {}
    holders = (holder_evidence if holder_evidence is not None
               else {"checked": 0})
    axes = [
        _market_axis(ctx),
        _liquidity_axis(ctx),
        _wallet_axis(run),
        _entry_axis(run, fams.get(c.F_TOKEN)),
        _deployer_axis(fams.get(c.F_DEPLOYER)),
        _funding_axis(holders.get("funding")),
        _cluster_axis(holders.get("cluster"), run),
        _risk_axis(run, ctx),
    ]
    # Outside evidence, added to the axes it is about and to no others.
    # `nansen` is already-stored, already-knowledge-bounded evidence handed
    # in by the caller -- this module opens no socket and never has.
    if nansen:
        lines = nansen.get("by_axis") or {}
        axes = [with_nansen(a, lines.get(a["axis"])) for a in axes]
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
        # Whether outside evidence reached this reading, and how much. A
        # reader comparing two v3 assessments has to be able to tell which
        # of them had it, because "no Nansen evidence" and "Nansen evidence
        # that said nothing" are different readings.
        "enrichment": {
            "source": "NANSEN",
            "used": bool((nansen or {}).get("by_axis")),
            "lines": sum(len(v) for v in
                         ((nansen or {}).get("by_axis") or {}).values()),
            "state": (nansen or {}).get("state", "UNAVAILABLE"),
            "never_overrides": (
                "outside evidence is appended to an axis and never sets an "
                "axis state, so it cannot move a verdict by itself"),
        },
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

    A run with no T0 is refused here rather than written with a zero. The
    column is NOT NULL, so a substituted stamp would look like a real one
    to every reader downstream -- and it is this function, not the caller's
    diligence, that has to be the place the rule holds.
    """
    if not reference_ts(run):
        return False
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
def distribution(since: int = 0, version: int | None = ASSESSMENT_VERSION) -> dict:
    """How the assessments fall, and what they are NOT evidence of.

    ONE VERSION, which is what the table under these tiles shows. This
    pooled every version ever written while the History rows join
    `a.version = ASSESSMENT_VERSION` -- so the tiles counted assessments
    made under rules the page no longer applies, and a reader filtering
    by an assessment got fewer rows than the tile promised. A changed
    rule gets a new version precisely so the two are not mixed; this
    mixed them.

    `version=None` pools them deliberately, for a caller that wants the
    whole history and says so.
    """
    where, args = ["reference_ts>=?"], [int(since)]
    if version is not None:
        where.append("version=?")
        args.append(int(version))
    rows = engine.query(
        "SELECT assessment, COUNT(*) AS n, AVG(coverage) AS cov "
        "FROM scan_assessments WHERE " + " AND ".join(where)
        + " GROUP BY assessment", tuple(args)) or []
    return {
        "version": version,
        "version_note": ("counted over assessment version "
                         f"{version}, the rules in force — the table below "
                         f"shows the same version"
                         if version is not None
                         else "pooled over every assessment version"),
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
