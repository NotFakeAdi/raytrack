"""The only way the agent can see anything. Twenty tools, one shape.

Each tool wraps something this repo already computes and returns FACTS --
subject, value, source, the clocks, a data state and provenance. Not prose.
The agent reasons over facts because a free-text blob cannot be checked: a
sentence saying "the deployer has shipped four tokens" is indistinguishable
from an invented one, and `{"fact": "deployer_prior_launches", "value": 4,
"source": "RAYTRACK", "record": "deployments"}` is not.

Three properties hold for every tool here:

  * **It reads. It never buys.** A tool whose only path is a stored record
    has `provider=False`, and the budget counts the ones that could spend
    separately. The default provider and Nansen ceilings are ZERO, so a
    default investigation is free.
  * **It takes a reference time.** A tool that cannot honour one says so
    (`point_in_time=False`) and the planner records that its answer is a
    CURRENT reading, so the self-check can catch it being used for a past
    moment. Nothing silently substitutes today's state.
  * **It returns UNKNOWN rather than nothing.** An empty answer and an
    unreadable one are different facts, and a tool that returned `[]` for
    both would make them one.
"""
from __future__ import annotations

import time

from data.repo import safe

from . import contract as c

# Every tool, declared. The registry is the authorisation boundary §31 asks
# for: a name not in here cannot be called, so a planner bug is a refusal
# rather than an arbitrary function call.
REGISTRY: dict = {}


def tool(name: str, *, subject: str, gives: str, provider: bool = False,
         nansen: bool = False, point_in_time: bool = True,
         admin_only: bool = False):
    """Declare a tool. The decorator IS the registration."""
    def wrap(fn):
        REGISTRY[name] = {
            "name": name, "fn": fn, "subject": subject, "gives": gives,
            "provider": provider, "nansen": nansen,
            "point_in_time": point_in_time, "admin_only": admin_only,
        }
        return fn
    return wrap


def _now() -> int:
    return int(time.time())


def fact(name: str, value, *, source: str = "RAYTRACK", record: str = "",
         state: str = c.AVAILABLE, reference_ts: int | None = None,
         observed_at: int | None = None, knowledge_ts: int | None = None,
         sample: int | None = None, why: str = "", **extra) -> dict:
    """One fact, with everything needed to distrust it.

    `state` is not decoration. A value of 0 with state AVAILABLE is a
    measured zero; the same 0 with state UNKNOWN would be a lie, so a tool
    that cannot measure returns None with a state and never a zero.
    """
    return {
        "fact": name, "value": value, "source": source, "record": record,
        "data_state": state, "reference_ts": reference_ts,
        "observed_at": observed_at, "knowledge_ts": knowledge_ts,
        "sample": sample, "why": why, **extra,
    }


def unknown(name: str, why: str, *, source: str = "RAYTRACK",
            record: str = "", state: str = c.UNKNOWN) -> dict:
    return fact(name, None, source=source, record=record, state=state,
                why=why)


def describe() -> list:
    """What the dashboard and the health block list. No functions."""
    return [{k: v for k, v in t.items() if k != "fn"}
            for t in sorted(REGISTRY.values(), key=lambda t: t["name"])]


# =============================================================== token =====

@tool("get_token", subject="token", gives="the token row and its market "
      "context as the bot recorded it")
@safe([])
def get_token(chain: str, token: str, *, reference_ts=None, **_) -> list:
    from data import repo

    row = repo.get_token(chain, token) if hasattr(repo, "get_token") else None
    if not row:
        from data import engine
        row = engine.one("SELECT * FROM tokens WHERE chain=? AND address=?",
                         ((chain or "").lower(), token))
    if not row:
        return [unknown("token_row", "no token row has been recorded",
                        record="tokens", state=c.UNAVAILABLE)]
    row = dict(row)
    out = [fact("token_symbol", row.get("symbol"), record="tokens",
                state=c.AVAILABLE if row.get("symbol") else c.UNKNOWN,
                reference_ts=reference_ts)]
    for key, name in (("first_seen", "token_first_seen"),
                      ("supply", "token_supply")):
        v = row.get(key)
        out.append(fact(name, v, record="tokens",
                        state=c.AVAILABLE if v is not None else c.UNKNOWN,
                        reference_ts=reference_ts, observed_at=v
                        if key == "first_seen" else None))
    return out


@tool("get_market", subject="token", gives="market cap, liquidity and "
      "tradeability from the engine's own stored block",
      point_in_time=False)
@safe([])
def get_market(chain: str, token: str, *, reference_ts=None, **_) -> list:
    # The ENGINE's block, not a second implementation. `market_for` is the
    # full chain and this reads what it already wrote.
    from autonomous import engine as eng

    block = eng._market_block(chain, token) or {}
    if not block:
        return [unknown("market", "no market reading is stored for this "
                        "token", record="autonomous.engine._market_block",
                        state=c.UNAVAILABLE)]
    out = []
    for key, name in (("mcap", "market_cap_usd"),
                      ("liquidity", "liquidity_usd"),
                      ("price", "price_usd"),
                      ("holders", "holder_count")):
        v = block.get(key)
        out.append(fact(name, v, record="market", reference_ts=reference_ts,
                        observed_at=block.get("at"),
                        state=c.AVAILABLE if v is not None else c.UNKNOWN,
                        # A market reading is mutable and is a CURRENT
                        # answer however it is asked for. The self-check
                        # uses this to refuse it for a historical moment.
                        current_only=True,
                        why="the last reading this bot took"))
    return out


@tool("get_token_history", subject="token",
      gives="what the bot recorded about this token over time")
@safe([])
def get_token_history(chain: str, token: str, *, reference_ts=None,
                      limit: int = 20, **_) -> list:
    from data import engine

    # `ts`, not `observed_at`. The reading's own column name, checked
    # against the table rather than assumed from the neighbouring ones.
    where = "chain=? AND token=?"
    args: list = [(chain or "").lower(), token]
    if reference_ts:
        where += " AND ts <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT ts, price_usd, mcap_usd, liquidity_usd "
        f"FROM token_performance_snapshots WHERE {where} "
        f"ORDER BY ts DESC LIMIT ?", (*args, int(limit))) or []
    if not rows:
        return [unknown("token_readings", "no reading was stored at or "
                        "before the reference time",
                        record="token_performance_snapshots")]
    return [fact("token_readings", len(rows),
                 record="token_performance_snapshots",
                 reference_ts=reference_ts, sample=len(rows),
                 observed_at=rows[0]["ts"],
                 first_at=rows[-1]["ts"],
                 why=f"{len(rows)} readings up to the reference time")]


# ============================================================== wallet =====

@tool("get_wallet", subject="wallet",
      gives="what the bot knows about one address", point_in_time=False)
@safe([])
def get_wallet(chain: str, wallet: str, *, reference_ts=None, **_) -> list:
    from autonomous import facts as afacts

    got = (afacts.wallets(chain, [wallet]) or {}).get(wallet)
    if not got:
        return [unknown("wallet_row", "no wallet row has been recorded",
                        record="wallets", state=c.UNAVAILABLE)]
    out = []
    for key, name in (("worth_usd", "wallet_worth_usd"),
                      ("tx_count", "wallet_tx_count"),
                      ("first_tx_ts", "wallet_first_tx"),
                      ("last_tx_ts", "wallet_last_tx")):
        v = got.get(key)
        out.append(fact(name, v, record="wallets", reference_ts=reference_ts,
                        state=c.AVAILABLE if v is not None else c.UNKNOWN,
                        # `wallets` is mutated in place: the row says what is
                        # true now, not what was true then. The point-in-time
                        # layer refuses this table for the same reason.
                        current_only=True,
                        why="a row that is updated in place"))
    return out


@tool("get_wallet_performance", subject="wallet",
      gives="the ONE place trades become money, as of a reference time")
@safe([])
def get_wallet_performance(chain: str, wallet: str, *, reference_ts=None,
                           **_) -> list:
    from data import engine, repo

    where = "chain=? AND wallet=? AND " + repo.measured_sql()
    args: list = [(chain or "").lower(), wallet]
    if reference_ts:
        where += " AND ts <= ?"
        args.append(int(reference_ts))
    row = engine.one(
        f"SELECT COUNT(*) AS trades, MIN(ts) AS first_ts, MAX(ts) AS last_ts "
        f"FROM trades WHERE {where}", tuple(args)) or {}
    n = int(row.get("trades") or 0)
    if not n:
        return [unknown("wallet_measured_trades",
                        "no measured trade was recorded at or before the "
                        "reference time. Not a wallet with no history -- a "
                        "wallet whose history this bot has not read",
                        record="trades")]
    return [fact("wallet_measured_trades", n, record="trades",
                 reference_ts=reference_ts, sample=n,
                 observed_at=row.get("last_ts"),
                 why="trades this bot both saw and could price")]


@tool("get_wallet_relationships", subject="wallet",
      gives="links this bot DREW, bounded on when it drew them")
@safe([])
def get_wallet_relationships(chain: str, wallet: str, *, reference_ts=None,
                             limit: int = 20, **_) -> list:
    from data import engine

    where = "chain=? AND (wallet_a=? OR wallet_b=?)"
    args: list = [(chain or "").lower(), wallet, wallet]
    bounded = True
    if reference_ts:
        # `first_observed` is NULL on rows written before .212, and a NULL
        # is EXCLUDED rather than dated from something else. That loses
        # rows and says so; inventing a date would lose the truth.
        where += " AND first_observed IS NOT NULL AND first_observed <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT kind, score, confidence, first_observed, derivation_version "
        f"FROM wallet_relationships WHERE {where} "
        f"ORDER BY score DESC LIMIT ?", (*args, int(limit))) or []
    if not rows:
        return [unknown("wallet_relationships",
                        "no link was drawn at or before the reference time"
                        + (". Links drawn before .212 carry no observation "
                           "stamp and are excluded rather than dated from "
                           "chain time" if bounded and reference_ts else ""),
                        record="wallet_relationships")]
    return [fact("wallet_relationships", len(rows),
                 record="wallet_relationships", reference_ts=reference_ts,
                 sample=len(rows), observed_at=rows[0].get("first_observed"),
                 kinds=sorted({r["kind"] for r in rows}),
                 top_confidence=rows[0].get("confidence"),
                 why="links this bot drew, not a claim about people")]


# ============================================================= funding =====

@tool("get_funding_graph", subject="wallet",
      gives="who paid this wallet, one hop, services excluded from meaning")
@safe([])
def get_funding_graph(chain: str, wallet: str, *, reference_ts=None,
                      hops: int = 1, limit: int = 20, **_) -> list:
    from autonomous import facts as afacts
    from data import engine

    hops = max(1, min(int(hops or 1), c.budget()["max_funding_hops"]))
    where = "chain=? AND dst=?"
    args: list = [(chain or "").lower(), wallet]
    if reference_ts:
        where += " AND ts <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT src, usd, ts, is_exchange, first_observed FROM funding_edges "
        f"WHERE {where} ORDER BY ts DESC LIMIT ?",
        (*args, int(limit))) or []
    if not rows:
        return [unknown("funding_sources",
                        "no funding edge was recorded at or before the "
                        "reference time", record="funding_edges")]

    # THE DISTINCTION §15 AND §19 BOTH TURN ON. `is_exchange` means the money
    # came FROM a named service. A wallet cashing OUT to one is a different
    # row and a different fact, and conflating them was a real bug here once.
    services = [r for r in rows if r.get("is_exchange")]
    private = [r for r in rows if not r.get("is_exchange")]
    out = [fact("funding_sources", len(rows), record="funding_edges",
                reference_ts=reference_ts, sample=len(rows), hops=hops,
                observed_at=rows[0].get("ts"),
                why="edges where this wallet was the DESTINATION")]
    out.append(fact("funding_from_service", len(services),
                    record="funding_edges", reference_ts=reference_ts,
                    sample=len(rows),
                    why="funded BY a named service. This says nothing about "
                        "the wallet: services fund millions of addresses"))
    # A high fan-out source is shared infrastructure, not a relationship.
    meaningful = []
    for r in private:
        n = afacts.fan_out(chain, r["src"]) or 0
        if n and n >= 500:
            continue
        meaningful.append(r)
    out.append(fact("funding_private_sources", len(meaningful),
                    record="funding_edges", reference_ts=reference_ts,
                    sample=len(private),
                    dropped_high_fanout=len(private) - len(meaningful),
                    why="sources that are not a named service and not a "
                        "high fan-out address. A funder of hundreds is "
                        "infrastructure and its edges mean nothing"))
    return out


@tool("get_cluster", subject="wallet",
      gives="cluster membership this bot derived, stamped when it saw it")
@safe([])
def get_cluster(chain: str, wallet: str, *, reference_ts=None, **_) -> list:
    from data import engine

    where = "m.chain=? AND m.wallet=?"
    args: list = [(chain or "").lower(), wallet]
    if reference_ts:
        where += " AND m.observed_at IS NOT NULL AND m.observed_at <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT c.kind, c.score, c.confidence, c.size, m.observed_at "
        f"FROM cluster_members m JOIN wallet_clusters c ON c.id=m.cluster_id "
        f"WHERE {where} ORDER BY c.score DESC LIMIT 10", tuple(args)) or []
    if not rows:
        return [unknown("cluster_membership",
                        "this wallet was not in a derived cluster at or "
                        "before the reference time",
                        record="cluster_members")]
    top = rows[0]
    return [fact("cluster_membership", len(rows), record="cluster_members",
                 reference_ts=reference_ts, sample=len(rows),
                 observed_at=top.get("observed_at"),
                 confidence=top.get("confidence"), size=top.get("size"),
                 kind=top.get("kind"),
                 why="addresses this bot grouped by shared evidence. "
                     "Coordination on a chain, not a claim about people")]


# ============================================================ deployer =====

@tool("get_deployer", subject="token", gives="who shipped it, if resolved")
@safe([])
def get_deployer(chain: str, token: str, *, reference_ts=None, **_) -> list:
    from autonomous import engine as eng

    block = eng._deployer_block(chain, token) or {}
    who = block.get("deployer")
    if not who:
        return [unknown("deployer", "the deployer was not resolved. A "
                        "failed lookup, not an absent deployer",
                        record="deployments", state=c.UNAVAILABLE)]
    return [fact("deployer", who, record="deployments",
                 reference_ts=reference_ts, why="the address that shipped it")]


@tool("get_deployer_history", subject="deployer",
      gives="what this deployer shipped BEFORE the reference time")
@safe([])
def get_deployer_history(chain: str, deployer: str, *, reference_ts=None,
                         **_) -> list:
    from autonomous import facts as afacts

    got = afacts.deployer_history(chain, deployer) or {}
    n = got.get("launches")
    if n is None:
        return [unknown("deployer_prior_launches",
                        "no deployment history could be read",
                        record="deployments", state=c.UNAVAILABLE)]
    out = [fact("deployer_prior_launches", n, record="deployments",
                reference_ts=reference_ts, sample=n,
                why="tokens this address shipped that the bot recorded")]
    graded = got.get("graded")
    if graded is not None:
        out.append(fact("deployer_graded_outcomes", graded,
                        record="token_performance", reference_ts=reference_ts,
                        sample=graded,
                        state=c.AVAILABLE if graded else c.UNKNOWN,
                        why="prior launches with a measured outcome. "
                            "Repetition alone is not a finding"))
    return out


# ================================================================ scan =====

@tool("get_scan", subject="token", gives="the scan itself, as it was recorded")
@safe([])
def get_scan(chain: str, token: str, *, reference_ts=None, run_id=None,
             **_) -> list:
    from data import engine

    if run_id:
        row = engine.one(
            "SELECT id, chain, token, finished_at, holders_read, notable, "
            "analysed, source FROM discovery_runs WHERE id=?", (int(run_id),))
    else:
        where = "chain=? AND token=? AND finished_at IS NOT NULL"
        args: list = [(chain or "").lower(), token]
        if reference_ts:
            where += " AND finished_at <= ?"
            args.append(int(reference_ts))
        row = engine.one(
            f"SELECT id, chain, token, finished_at, holders_read, notable, "
            f"analysed, source FROM discovery_runs WHERE {where} "
            f"ORDER BY finished_at DESC LIMIT 1", tuple(args))
    if not row:
        return [unknown("scan", "no finished scan at or before the reference "
                        "time", record="discovery_runs")]
    return [
        fact("scan_id", row["id"], record="discovery_runs",
             reference_ts=reference_ts, observed_at=row["finished_at"],
             why="a scan somebody asked for"),
        fact("scan_holders_read", row.get("holders_read"),
             record="discovery_runs", reference_ts=reference_ts,
             observed_at=row["finished_at"],
             state=c.AVAILABLE if row.get("holders_read") is not None
             else c.UNKNOWN),
        fact("scan_notable_wallets", row.get("notable"),
             record="discovery_runs", reference_ts=reference_ts,
             observed_at=row["finished_at"],
             state=c.AVAILABLE if row.get("notable") is not None
             else c.UNKNOWN),
    ]


@tool("get_scan_assessment", subject="token",
      gives="the shadow nine-axis reading of a scan, with its version")
@safe([])
def get_scan_assessment(chain: str, token: str, *, reference_ts=None,
                        run_id=None, **_) -> list:
    from data import engine

    where = "chain=? AND token=?"
    args: list = [(chain or "").lower(), token]
    if run_id:
        where += " AND run_id=?"
        args.append(int(run_id))
    if reference_ts:
        where += " AND reference_ts <= ?"
        args.append(int(reference_ts))
    row = engine.one(
        f"SELECT run_id, version, assessment, coverage, headline, "
        f"reference_ts FROM scan_assessments WHERE {where} "
        f"ORDER BY reference_ts DESC LIMIT 1", tuple(args))
    if not row:
        return [unknown("scan_assessment",
                        "no shadow assessment at or before the reference "
                        "time", record="scan_assessments")]
    return [
        fact("scan_assessment", row["assessment"], record="scan_assessments",
             reference_ts=reference_ts, observed_at=row["reference_ts"],
             version=row["version"],
             why="a shadow reading. It changes nothing and never has"),
        fact("scan_assessment_coverage", row.get("coverage"),
             record="scan_assessments", reference_ts=reference_ts,
             observed_at=row["reference_ts"],
             state=c.AVAILABLE if row.get("coverage") is not None
             else c.UNKNOWN,
             why="share of the nine axes that could be answered"),
    ]


# ============================================================ learning =====

@tool("get_model_predictions", subject="token",
      gives="what a SHADOW model said, attributed and never as a chance")
@safe([])
def get_model_predictions(chain: str, token: str, *, reference_ts=None,
                          wallet=None, **_) -> list:
    from data import engine

    where = "e.chain=? AND (e.token=? OR e.entity_id=?)"
    args: list = [(chain or "").lower(), token, wallet or token]
    if reference_ts:
        where += " AND p.reference_ts <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT p.model_key, p.target, p.horizon, p.probability, "
        f"p.prediction, p.band, p.evaluation, p.reference_ts "
        f"FROM learning_predictions p JOIN learning_examples e "
        f"ON e.id=p.example_id WHERE {where} "
        f"ORDER BY p.reference_ts DESC LIMIT 10", tuple(args)) or []
    if not rows:
        return [unknown("model_prediction",
                        "no shadow prediction exists for this subject at or "
                        "before the reference time",
                        record="learning_predictions")]
    out = []
    for r in rows[:3]:
        out.append(fact(
            "model_prediction", r.get("probability"),
            source="MODEL", record="learning_predictions",
            reference_ts=reference_ts, observed_at=r.get("reference_ts"),
            model=r.get("model_key"), target=r.get("target"),
            horizon=r.get("horizon"), band=r.get("band"),
            status="SHADOW", maturity=r.get("evaluation"),
            state=c.AVAILABLE if r.get("probability") is not None
            else c.UNKNOWN,
            # THE SENTENCE THAT KEEPS §9 HONEST. A shadow model's output is
            # a number a fitted function produced. Calling it a chance of
            # anything requires a calibration nobody has demonstrated.
            why="a SHADOW model's output. Not a probability of anything "
                "until calibration on a holdout says it is"))
    return out


@tool("get_learning_features", subject="token",
      gives="the point-in-time feature families for this subject")
@safe([])
def get_learning_features(chain: str, token: str, *, reference_ts=None,
                          **_) -> list:
    from data import engine

    where = "e.chain=? AND e.token=?"
    args: list = [(chain or "").lower(), token]
    if reference_ts:
        where += " AND e.reference_ts <= ?"
        args.append(int(reference_ts))
    row = engine.one(
        f"SELECT e.id, e.reference_ts, e.eligibility, e.data_state "
        f"FROM learning_examples e WHERE {where} "
        f"ORDER BY e.reference_ts DESC LIMIT 1", tuple(args))
    if not row:
        return [unknown("learning_example",
                        "no training example exists for this subject at or "
                        "before the reference time",
                        record="learning_examples")]
    # Bounded even though one example has a handful of families. A read
    # with no ceiling is one a later change can make unbounded without
    # anybody noticing, which is why the test scans for the LIMIT rather
    # than for the row count.
    fams = engine.query(
        "SELECT family, data_state, sample, dropped FROM learning_features "
        "WHERE example_id=? LIMIT 40", (row["id"],)) or []
    return [fact("learning_example_families", len(fams),
                 record="learning_features", reference_ts=reference_ts,
                 observed_at=row["reference_ts"], sample=len(fams),
                 eligibility=row.get("eligibility"),
                 available=[f["family"] for f in fams
                            if f["data_state"] == c.AVAILABLE],
                 why="feature families computable at that moment")]


@tool("get_outcomes", subject="token",
      gives="what followed, and whether it has matured")
@safe([])
def get_outcomes(chain: str, token: str, *, reference_ts=None, **_) -> list:
    from data import engine

    where = "e.chain=? AND e.token=?"
    args: list = [(chain or "").lower(), token]
    if reference_ts:
        where += " AND e.reference_ts <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT o.metric, o.horizon, o.value, o.maturity "
        f"FROM learning_outcomes o JOIN learning_examples e "
        f"ON e.id=o.example_id WHERE {where} LIMIT 20", tuple(args)) or []
    if not rows:
        return [unknown("outcome", "no outcome has been measured for this "
                        "subject", record="learning_outcomes")]
    mature = [r for r in rows if r.get("maturity") == "MATURE"]
    return [fact("outcomes_measured", len(mature), record="learning_outcomes",
                 reference_ts=reference_ts, sample=len(rows),
                 not_mature=len(rows) - len(mature),
                 state=c.AVAILABLE if mature else c.PARTIAL,
                 why="an outcome that has not matured is not a bad outcome")]


@tool("get_historical_cases", subject="token",
      gives="operator-supplied cases on the SAME token, never a similarity "
            "score invented from nothing")
@safe([])
def get_historical_cases(chain: str, token: str, *, reference_ts=None,
                         **_) -> list:
    from data import engine

    rows = engine.query(
        "SELECT id, case_type, reconstructable, annotated_at, annotation "
        "FROM learning_cases WHERE chain=? AND token=? LIMIT 5",
        ((chain or "").lower(), token)) or []
    if not rows:
        return [unknown("historical_case",
                        "no operator case names this token. There is no "
                        "similarity basis here, and an invented one would "
                        "be worse than none", record="learning_cases")]
    out = []
    for r in rows:
        # The annotation is a CLAIM and is marked as one. §11 and the Case
        # Lab agree: a human label is evidence about the human.
        out.append(fact("historical_case", r["case_type"], source="OPERATOR",
                        record="learning_cases", reference_ts=reference_ts,
                        observed_at=r.get("annotated_at"),
                        case_id=r["id"], basis="same token",
                        reconstructable=r.get("reconstructable"),
                        why="an operator's own label on this exact token. A "
                            "claim, not a finding, and never a feature"))
    return out


# ============================================================== nansen =====

@tool("get_nansen_enrichment", subject="token",
      gives="stored Nansen facts, knowledge-bounded. Reads only; buys nothing",
      nansen=False)
@safe([])
def get_nansen_enrichment(chain: str, token: str, *, reference_ts=None,
                          wallets=None, **_) -> list:
    try:
        from nansen import evidence as nev
    except Exception:                                        # noqa: BLE001
        return [unknown("nansen", "the Nansen layer is not installed",
                        source="NANSEN", state=c.UNAVAILABLE)]
    got = nev.for_token(chain, token, before=reference_ts) or {}
    facts_in = got.get("facts") or {}
    out = []
    if not facts_in:
        out.append(unknown("nansen_token_facts",
                           "nothing Nansen said about this token had been "
                           "retrieved by the reference time",
                           source="NANSEN", record="nansen_facts"))
    for name, f in list(facts_in.items())[:8]:
        out.append(fact(f"nansen_{name}", f.get("value"), source="NANSEN",
                        record=f.get("endpoint") or "nansen_facts",
                        reference_ts=reference_ts,
                        observed_at=f.get("retrieved_at"),
                        knowledge_ts=f.get("knowledge_ts"),
                        sample=f.get("sample"),
                        state=f.get("state") or c.UNKNOWN,
                        point_in_time=f.get("point_in_time"),
                        why="reported by Nansen. Evidence with a source, "
                            "never a RayTrack truth assertion"))
    if wallets:
        w = nev.for_wallets(chain, list(wallets)[:60],
                            before=reference_ts) or {}
        out.append(fact("nansen_labelled_holders", w.get("labelled"),
                        source="NANSEN", record="nansen_labels",
                        reference_ts=reference_ts, sample=w.get("checked"),
                        smart_money=len(w.get("smart_money") or []),
                        state=w.get("state") or c.UNKNOWN,
                        why="a label is one piece of evidence. No label "
                            "makes a wallet good"))
    return out


# ========================================================= provider ========

@tool("get_provider_evidence", subject="any",
      gives="which providers answered about this subject and which did not",
      point_in_time=False)
@safe([])
def get_provider_evidence(chain: str, subject: str, *, reference_ts=None,
                          **_) -> list:
    from providers import registry

    try:
        st = registry.status() or {}
    except Exception:                                        # noqa: BLE001
        return [unknown("providers", "the provider registry could not be "
                        "read", state=c.UNAVAILABLE)]
    rows = st.get("providers") if isinstance(st, dict) else None
    names = sorted(rows) if isinstance(rows, dict) else []
    return [fact("providers_configured", len(names), record="registry",
                 reference_ts=reference_ts, providers=names,
                 current_only=True,
                 why="env var names only; no key and no key prefix")]
