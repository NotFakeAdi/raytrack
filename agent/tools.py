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

# A funder of this many addresses is infrastructure. The same number
# `autonomous.decisions` and `agent.selfcheck` use -- named once so the
# three cannot drift into disagreeing about what a relationship is.
SERVICE_FAN_OUT = 500


def tool(name: str, *, subject: str, gives: str, provider: bool = False,
         nansen: bool = False, point_in_time: bool = True,
         admin_only: bool = False, outcome_only: bool = False):
    """Declare a tool. The decorator IS the registration.

    `outcome_only` marks a tool whose answers are measured AFTER the moment
    being investigated. Its facts are readable, storable and shown on the
    record -- and they are dropped before the assessor, so they cannot
    reach a decision about a moment that preceded them.
    """
    def wrap(fn):
        REGISTRY[name] = {
            "name": name, "fn": fn, "subject": subject, "gives": gives,
            "provider": provider, "nansen": nansen,
            "point_in_time": point_in_time, "admin_only": admin_only,
            "outcome_only": outcome_only,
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

@tool("get_token", subject="token", gives="the token row the bot recorded. "
      "The row is mutated in place, so most of it is a CURRENT reading",
      point_in_time=False)
@safe([])
def get_token(chain: str, token: str, *, reference_ts=None, **_) -> list:
    """The `tokens` row, honestly labelled.

    This was declared point-in-time and is not: `tokens` is upserted, so
    `symbol` and `supply` say what is true NOW whatever timestamp a caller
    passes. They are marked `current_only` and the self-check refuses them
    for a historical moment.

    `first_seen` is different in kind. It is when THIS BOT first recorded
    the token, it is written once, and it is therefore a genuine knowledge
    stamp -- so it carries `knowledge_ts` and a token the bot had not seen
    by T0 comes back UNKNOWN rather than described.
    """
    from data import engine

    row = engine.one("SELECT * FROM tokens WHERE chain=? AND address=?",
                     ((chain or "").lower(), token))
    if not row:
        return [unknown("token_row", "no token row has been recorded",
                        record="tokens", state=c.UNAVAILABLE)]
    row = dict(row)
    first = row.get("first_seen")

    # The bot had not seen this token at the reference time, so nothing on
    # the row was knowledge it held then.
    if reference_ts and first and int(first) > int(reference_ts):
        return [unknown("token_row",
                        "this bot first recorded the token after the "
                        "reference time, so nothing on its row was known "
                        "then", record="tokens")]

    out = [fact("token_first_seen", first, record="tokens",
                state=c.AVAILABLE if first is not None else c.UNKNOWN,
                reference_ts=reference_ts, observed_at=first,
                knowledge_ts=first,
                why="when this bot first recorded the token. Written once")]
    for key, name in (("symbol", "token_symbol"), ("supply", "token_supply")):
        v = row.get(key)
        out.append(fact(name, v, record="tokens",
                        state=c.AVAILABLE if v is not None else c.UNKNOWN,
                        reference_ts=reference_ts,
                        current_only=True,
                        why="read from a row that is updated in place, so "
                            "it describes now rather than the reference "
                            "time"))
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
    # `mcap_usd`, not `mcap`. This read four keys that the producer has
    # never returned -- so every market fact was UNKNOWN from the day the
    # tool shipped, and `@safe` had nothing to catch because nothing
    # raised. The symptom was a page of dashes on a store full of readings,
    # which is exactly what an empty store looks like.
    out = []
    for key, name in (("mcap_usd", "market_cap_usd"),
                      ("liquidity_usd", "liquidity_usd"),
                      ("price_usd", "price_usd"),
                      ("volume_usd", "volume_usd")):
        v = block.get(key)
        out.append(fact(name, v, record="market", reference_ts=reference_ts,
                        observed_at=block.get("as_of"),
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
    unstamped = 0
    if reference_ts:
        # `first_observed`, NOT `ts`. `ts` is CHAIN time: an edge that
        # happened in March and that this bot only ingested in June has a
        # chain time before T0 and was not knowledge it held. Bounding on
        # it let months of backfill into a historical reading, and the tool
        # was already SELECTing the right column without ever using it.
        #
        # Pre-.212 rows carry NULL and are EXCLUDED, counted, never dated
        # from chain time.
        unstamped = engine.scalar(
            f"SELECT COUNT(*) AS n FROM funding_edges WHERE {where} "
            f"AND first_observed IS NULL", tuple(args), default=0) or 0
        where += " AND first_observed IS NOT NULL AND first_observed <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT src, usd, ts, is_exchange, first_observed FROM funding_edges "
        f"WHERE {where} ORDER BY ts DESC LIMIT ?",
        (*args, int(limit))) or []
    if not rows:
        return [unknown("funding_sources",
                        "no funding edge had been observed by the reference "
                        "time" + (f". {unstamped} edge(s) carry no "
                                  f"observation stamp and were excluded "
                                  f"rather than dated from chain time"
                                  if unstamped else ""),
                        record="funding_edges")]

    # THE DISTINCTION §15 AND §19 BOTH TURN ON. `is_exchange` means the money
    # came FROM a named service. A wallet cashing OUT to one is a different
    # row and a different fact, and conflating them was a real bug here once.
    services = [r for r in rows if r.get("is_exchange")]
    private = [r for r in rows if not r.get("is_exchange")]
    out = [fact("funding_sources", len(rows), record="funding_edges",
                reference_ts=reference_ts, sample=len(rows), hops=hops,
                observed_at=rows[0].get("first_observed") or rows[0].get("ts"),
                knowledge_ts=rows[0].get("first_observed"),
                excluded_unstamped=unstamped,
                # Read by the self-check. The tool queries `dst=?` and
                # nothing else, so an edge can only be one this wallet
                # RECEIVED -- a cash-out to an exchange is a row with this
                # wallet as `src` and cannot appear here at all.
                direction="inbound",
                state=c.PARTIAL if unstamped else c.AVAILABLE,
                why="edges where this wallet was the DESTINATION")]
    out.append(fact("funding_from_service", len(services),
                    record="funding_edges", reference_ts=reference_ts,
                    sample=len(rows),
                    why="funded BY a named service. This says nothing about "
                        "the wallet: services fund millions of addresses"))
    # A high fan-out source is shared infrastructure, not a relationship.
    #
    # THE FAN-OUT MUST BE BOUNDED TOO. `facts.fan_out` counts every edge in
    # the table and is memoised, so a historical reading used TODAY's
    # number: an address that had funded four wallets by March and nine
    # hundred by September was dropped from March as infrastructure. The
    # count itself is append-only, so the bias is one-directional -- a past
    # reading can only ever over-exclude -- and over-excluding here is not
    # conservative, because `infrastructure_as_coordination` is a FATAL
    # check and a dropped genuine funder can fail it and withdraw the whole
    # reading.
    meaningful = []
    for r in private:
        if reference_ts:
            # NULL is INCLUDED here, and only here. Everywhere else in this
            # layer an unstamped row is excluded, because including it
            # would let unknown history masquerade as known. This count is
            # the exception because it runs the other way: it decides
            # whether to DISCARD a funder as infrastructure, so
            # over-counting means declining to claim a relationship and
            # under-counting means inventing one. An unstamped edge also
            # predates .212 and therefore predates any recent reference
            # time, so counting it is very nearly just correct.
            n = engine.scalar(
                "SELECT COUNT(DISTINCT dst) AS n FROM funding_edges "
                "WHERE chain=? AND src=? AND (first_observed IS NULL "
                "OR first_observed <= ?)",
                ((chain or "").lower(), r["src"], int(reference_ts)),
                default=0) or 0
        else:
            n = afacts.fan_out(chain, r["src"]) or 0
        if n and n >= SERVICE_FAN_OUT:
            continue
        meaningful.append(r)
    out.append(fact("funding_private_sources", len(meaningful),
                    record="funding_edges", reference_ts=reference_ts,
                    sample=len(private),
                    dropped_high_fanout=len(private) - len(meaningful),
                    fanout_bounded=bool(reference_ts),
                    fanout_threshold=SERVICE_FAN_OUT,
                    why="sources that are not a named service and not a "
                        "high fan-out address AS OF the reference time. A "
                        "funder of hundreds is infrastructure and its edges "
                        "mean nothing"))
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


@tool("get_token_buyers", subject="token",
      gives="the wallets a scan FOUND, stamped when it found them")
@safe([])
def get_token_buyers(chain: str, token: str, *, reference_ts=None,
                     limit: int = 60, **_) -> list:
    """Buyers from `discovery_wallets`, which is genuinely point-in-time.

    Every row was written while a scan was running and carries its own
    `observed_at`, so bounding on it asks a question the table can answer
    honestly -- unlike the engine's current-state buyer block, which reads
    whatever is true today.

    The rows themselves ride on the fact so the assessor can read them.
    They are the one place this layer passes structure rather than a
    number, because `decisions._buyers` counts DISTINCT wallets by
    category and a count computed here would be a second implementation
    of that.
    """
    from data import engine
    from data.models import norm_address

    tok = norm_address(chain, token or "")
    where = "r.chain=? AND r.token=? AND r.finished_at IS NOT NULL"
    args: list = [(chain or "").lower(), tok]
    if reference_ts:
        where += " AND r.finished_at <= ?"
        args.append(int(reference_ts))
    run = engine.one(
        f"SELECT r.id, r.finished_at FROM discovery_runs r WHERE {where} "
        f"ORDER BY r.finished_at DESC LIMIT 1", tuple(args))
    if not run:
        return [unknown("token_buyers",
                        "no finished scan of this token at or before the "
                        "reference time, so nobody was found to report",
                        record="discovery_runs")]

    wargs: list = [int(run["id"])]
    wwhere = "run_id=?"
    if reference_ts:
        wwhere += " AND observed_at IS NOT NULL AND observed_at <= ?"
        wargs.append(int(reference_ts))
    rows = engine.query(
        f"SELECT wallet, classification, label, excluded, token_metrics "
        f"FROM discovery_wallets WHERE {wwhere} ORDER BY rank ASC LIMIT ?",
        (*wargs, int(limit))) or []
    buyers = []
    for r in rows:
        if r.get("excluded"):
            continue
        metrics = engine.decode(r.get("token_metrics")) or {}
        entry = (metrics.get("scan") or {}) if isinstance(metrics, dict) else {}
        buyers.append({
            "wallet": r.get("wallet"),
            # `decisions._buyers` reads `category`; the scan writes
            # `classification`. One rename, here, rather than a second
            # categoriser.
            "category": (r.get("classification") or "").lower() or None,
            "usd": entry.get("positionUsd"),
            "entry_mcap": entry.get("entryMcap"),
        })
    if not buyers:
        return [unknown("token_buyers",
                        "the scan recorded no usable wallet at or before "
                        "the reference time",
                        record="discovery_wallets")]
    return [fact("token_buyers", len(buyers), record="discovery_wallets",
                 reference_ts=reference_ts, sample=len(buyers),
                 observed_at=run["finished_at"],
                 knowledge_ts=run["finished_at"],
                 rows=buyers,
                 why="wallets a scan found, each stamped when it was found")]


# ============================================================ deployer =====

@tool("get_deployer", subject="token", gives="who shipped it, if this bot "
      "had resolved one by the reference time")
@safe([])
def get_deployer(chain: str, token: str, *, reference_ts=None, **_) -> list:
    """Read from `deployments` directly, bounded on `detected_at`.

    It used to call `autonomous.engine._deployer_block`, which has no time
    bound at all and returns the key `address` -- not `deployer`, which is
    what this read. So it was both unbounded AND always empty: a failed
    lookup that looked exactly like an unresolved deployer.

    Reading the table gives the knowledge stamp as well as the address,
    which is what makes the answer placeable in time.
    """
    from data import engine
    from data.models import norm_address

    where = "chain=? AND token=? AND deployer IS NOT NULL"
    args: list = [(chain or "").lower(), norm_address(chain, token or "")]
    if reference_ts:
        where += " AND detected_at <= ?"
        args.append(int(reference_ts))
    row = engine.one(
        f"SELECT deployer, detected_at, deployed_at FROM deployments "
        f"WHERE {where} ORDER BY detected_at ASC LIMIT 1", tuple(args))
    if not row:
        return [unknown("deployer",
                        ("no deployer had been resolved by the reference "
                         "time" if reference_ts else
                         "the deployer was not resolved")
                        + ". A failed lookup, not an absent deployer",
                        record="deployments", state=c.UNAVAILABLE)]
    return [fact("deployer", row["deployer"], record="deployments",
                 reference_ts=reference_ts,
                 observed_at=row.get("detected_at"),
                 knowledge_ts=row.get("detected_at"),
                 why="the address that shipped it, as this bot had "
                     "recorded it by the reference time")]


@tool("get_deployer_history", subject="deployer",
      gives="what this deployer shipped that the bot had DETECTED by the "
            "reference time")
@safe([])
def get_deployer_history(chain: str, deployer: str, *, reference_ts=None,
                         exclude_token: str | None = None, **_) -> list:
    """Counted against `detected_at`, which is when THIS BOT saw it.

    It used to call `facts.deployer_history`, which counts every deployment
    in the table with no time bound at all -- so a historical investigation
    was told about launches that had not happened yet. `deployments` carries
    both `deployed_at` (chain time) and `detected_at` (knowledge time), and
    the knowledge bound is the honest one here: a token shipped before T0
    that this bot did not detect until afterwards was not something it knew.

    `detected_at` is NOT NULL today, so every row can be placed in
    knowledge time and the unstamped count below is a guard against a
    schema change rather than a live condition. It is kept because the
    alternative -- discovering later that some rows cannot be placed and
    silently counting them anyway -- is the failure this whole layer is
    about.
    """
    from data import engine
    from data.models import norm_address

    addr = norm_address(chain, deployer or "")
    if not addr:
        return [unknown("deployer_prior_launches",
                        "no deployer address was supplied",
                        record="deployments")]
    where = "chain=? AND deployer=?"
    args: list = [(chain or "").lower(), addr]
    if exclude_token:
        where += " AND token<>?"
        args.append(norm_address(chain, exclude_token))
    row = engine.one(
        f"SELECT COUNT(*) AS total, "
        f"SUM(CASE WHEN detected_at IS NULL THEN 1 ELSE 0 END) AS unstamped "
        f"FROM deployments WHERE {where}", tuple(args)) or {}
    total = int(row.get("total") or 0)
    unstamped = int(row.get("unstamped") or 0)

    if not reference_ts:
        return [fact("deployer_prior_launches", total, record="deployments",
                     reference_ts=None, sample=total,
                     state=c.AVAILABLE if total else c.UNKNOWN,
                     why="deployments by this address that the bot has "
                         "recorded. A floor on what they have shipped")]

    known = engine.scalar(
        f"SELECT COUNT(*) AS n FROM deployments WHERE {where} "
        f"AND detected_at IS NOT NULL AND detected_at <= ?",
        (*args, int(reference_ts)), default=0) or 0
    # PARTIAL, not AVAILABLE, when rows had to be dropped for having no
    # knowledge stamp: the count is a floor and the reader has to be told
    # it is one.
    #
    # THE STATE MUST NOT DEPEND ON `total`. It used to read
    # `AVAILABLE if total else UNKNOWN`, and `total` is TODAY's count --
    # so a deployer shipping six more tokens next month flipped a past
    # fact from UNKNOWN to AVAILABLE, handed the assessor a deployer block
    # it had not had, and moved the coverage of a historical reading. The
    # count itself was correctly bounded the whole time; the STATE around
    # it was not, which is the harder half to see.
    #
    # A measured zero is a real answer here: "this bot had recorded none
    # of theirs by then" is what the assessor grades as no track record
    # either way.
    state = c.PARTIAL if unstamped else c.AVAILABLE
    return [fact("deployer_prior_launches", int(known), record="deployments",
                 reference_ts=reference_ts, sample=int(known), state=state,
                 knowledge_ts=int(reference_ts),
                 excluded_unstamped=unstamped,
                 why=("deployments this bot had DETECTED by the reference "
                      "time" + (f". {unstamped} row(s) carry no detection "
                                f"stamp and were excluded rather than dated "
                                f"from chain time" if unstamped else
                                ", which is a floor on what they had "
                                "shipped")))]


# ================================================================ scan =====

@tool("get_scan", subject="token", gives="the scan itself, as it was recorded")
@safe([])
def get_scan(chain: str, token: str, *, reference_ts=None, run_id=None,
             **_) -> list:
    from data import engine

    if run_id:
        # Bounded even when the caller names the run. A run id is a
        # convenience, not permission to read a scan that had not finished
        # by the moment being investigated.
        rwhere = "id=? AND finished_at IS NOT NULL"
        rargs: list = [int(run_id)]
        if reference_ts:
            rwhere += " AND finished_at <= ?"
            rargs.append(int(reference_ts))
        row = engine.one(
            f"SELECT id, chain, token, finished_at, holders_read, notable, "
            f"analysed, source FROM discovery_runs WHERE {rwhere}",
            tuple(rargs))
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
      gives="what a SHADOW model said, attributed and never as a chance",
      outcome_only=True)
@safe([])
def get_model_predictions(chain: str, token: str, *, reference_ts=None,
                          wallet=None, **_) -> list:
    from data import engine

    where = "e.chain=? AND (e.token=? OR e.entity_id=?)"
    args: list = [(chain or "").lower(), token, wallet or token]
    if reference_ts:
        # BOTH clocks. `p.reference_ts` is the moment the prediction is
        # ABOUT; `p.predicted_at` is when the model produced it. Bounding
        # only on the first let a prediction made today about a past
        # example into a historical reading -- the model had already seen
        # the outcome, so it is the purest lookahead there is.
        where += " AND p.reference_ts <= ? AND p.predicted_at <= ?"
        args.append(int(reference_ts))
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT p.model_key, p.target, p.horizon, p.probability, "
        f"p.prediction, p.band, p.evaluation, p.reference_ts, "
        f"p.predicted_at "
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
            reference_ts=reference_ts, observed_at=r.get("predicted_at"),
            knowledge_ts=r.get("predicted_at"),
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
      gives="what followed. POST-HOC ONLY -- never evidence for a decision",
      point_in_time=False, outcome_only=True)
@safe([])
def get_outcomes(chain: str, token: str, *, reference_ts=None, **_) -> list:
    """What happened AFTER. Marked so the assessor cannot consume it.

    An outcome is measured after the moment being investigated, so it is
    future information by definition. It is not deleted and it is not
    hidden -- it is what the evaluation layer reads -- but every fact it
    returns carries `outcome_only`, and `plan._evidence_from_facts` drops
    those before the assessor sees anything.
    """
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
        return [fact("outcome", None, record="learning_outcomes",
                     state=c.UNKNOWN, reference_ts=reference_ts,
                     outcome_only=True,
                     why="no outcome has been measured for this subject")]
    mature = [r for r in rows if r.get("maturity") == "MATURE"]
    return [fact("outcomes_measured", len(mature), record="learning_outcomes",
                 reference_ts=reference_ts, sample=len(rows),
                 not_mature=len(rows) - len(mature), outcome_only=True,
                 state=c.AVAILABLE if mature else c.PARTIAL,
                 why="measured AFTER the reference time. Post-hoc evaluation "
                     "data, never evidence for the decision. An outcome that "
                     "has not matured is not a bad outcome")]


@tool("get_historical_cases", subject="token",
      gives="operator-supplied cases on the SAME token, never a similarity "
            "score invented from nothing")
@safe([])
def get_historical_cases(chain: str, token: str, *, reference_ts=None,
                         **_) -> list:
    from data import engine

    # ANNOTATED BEFORE THE MOMENT, or it is not evidence about it. An
    # operator who labelled a token in June knew things in June; letting
    # that label into a March investigation is the plainest leakage there
    # is, and it would read as the bot having spotted something.
    where = "chain=? AND token=?"
    args: list = [(chain or "").lower(), token]
    if reference_ts:
        where += " AND annotated_at IS NOT NULL AND annotated_at <= ?"
        args.append(int(reference_ts))
    rows = engine.query(
        f"SELECT id, case_type, reconstructable, annotated_at, annotation "
        f"FROM learning_cases WHERE {where} LIMIT 5", tuple(args)) or []
    if not rows:
        return [unknown("historical_case",
                        ("no operator case names this token and predates "
                         "the reference time" if reference_ts else
                         "no operator case names this token")
                        + ". There is no similarity basis here, and an "
                          "invented one would be worse than none",
                        record="learning_cases")]
    out = []
    for r in rows:
        # The annotation is a CLAIM and is marked as one. §11 and the Case
        # Lab agree: a human label is evidence about the human.
        out.append(fact("historical_case", r["case_type"], source="OPERATOR",
                        record="learning_cases", reference_ts=reference_ts,
                        observed_at=r.get("annotated_at"),
                        knowledge_ts=r.get("annotated_at"),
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
