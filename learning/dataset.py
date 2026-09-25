"""Turning what the bot recorded into training examples. Bounded, resumable.

An example is one moment: an identity, the nine clocks that moment has, the
features that were true at T0, and -- later, as horizons close -- what
happened afterwards. It is written once and never rewritten, because a row
that changes cannot be the basis of a reproducible dataset.

**Two populations, kept apart and labelled.** `alert` examples come from
cards that were actually sent; `event` examples come from the observation
universe, which includes everything the bot decided NOT to send. Pooling them
without the label would hide the selection: the alert ledger holds only buys
a judge already passed, and a model fitted to it has learned that judge.

**Nothing here calls a provider.** Every number comes from a row this bot
already wrote. That is what makes it safe to run over the whole store, and a
test asserts it by making the socket constructor raise.

**Bounded per pass, cursor persisted, idempotent.** Generating the same
example twice writes the same row; the unique key is the mechanism, not a
check the caller has to remember.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe
from . import contract as c
from . import features as feat
from . import outcomes as out
from . import splits
from .cutoff import Cutoff

BUILD_JOB = "learning:build"
OUTCOME_JOB = "learning:outcomes"
SPLIT_JOB = "learning:split"

# Bounds. Generous enough to catch up over a day, small enough that a pass
# never becomes the thing holding the worker up.
BUILD_PER_PASS = 60
OUTCOME_PER_PASS = 120
SPLIT_PER_PASS = 2000

ORIGIN_ALERT = "alert"
ORIGIN_EVENT = "event"
# A scan somebody asked for. THE THIRD POPULATION, kept apart from the other
# two because it is selected differently: an alert is a buy a judge passed,
# an event is something the engine noticed on its own, and a scan is a
# contract a PERSON chose to look at. Pooling them would hide all three
# selections at once.
ORIGIN_SCAN = "scan"

# An example needs SOME history behind it or it describes nothing. Two
# trades is not a wallet's behaviour, it is two trades -- and a model fed
# mostly on such rows learns the coverage of the store.
MIN_WALLET_TRADES = 3


def _now() -> int:
    return int(time.time())


def _key(origin: str, origin_id, world: str, version: int) -> str:
    return f"{origin}:{origin_id}:{world}:v{int(version)}"


# --------------------------------------------------------------- the clocks --

def _clocks(row: dict, origin: str) -> dict:
    """Every timestamp this moment has, each under its own name.

    The awkwardness is the point. One column called `timestamp` would be
    whichever of these the first writer happened to have, and no later reader
    could tell which -- so a feature bounded on it would be bounded on chain
    time for some rows and observation time for others.
    """
    if origin == ORIGIN_SCAN:
        # A scan has no chain time of its own: the bot ran it, so when it
        # RAN is when the world contained it. `finished_at` is T0 because
        # everything the scan learned, it had learned by then -- bounding on
        # `started_at` would exclude the scan's own findings from its own
        # assessment.
        return {
            c.T_CHAIN: row.get("finished_at"),
            c.T_OBSERVED: row.get("finished_at"),
            c.T_PROCESSED: row.get("finished_at"),
            c.T_INVESTIGATED: row.get("started_at"),
            c.T_DECIDED: row.get("finished_at"),
            c.T_ALERTED: None,
        }
    if origin == ORIGIN_ALERT:
        return {
            c.T_CHAIN: row.get("triggered_at"),
            c.T_OBSERVED: row.get("triggered_at"),
            c.T_PROCESSED: row.get("triggered_at"),
            c.T_ALERTED: row.get("triggered_at"),
            c.T_INVESTIGATED: None, c.T_DECIDED: row.get("triggered_at"),
        }
    return {
        c.T_CHAIN: row.get("ts"),
        c.T_OBSERVED: row.get("observed_at"),
        c.T_PROCESSED: row.get("last_seen_at") or row.get("observed_at"),
        c.T_INVESTIGATED: row.get("inv_created_at"),
        c.T_DECIDED: row.get("decided_at"),
        c.T_ALERTED: row.get("alerted_at"),
    }


def reference_ts(clocks: dict, world: str):
    """T0 for this world, or None when the row cannot be placed in time.

    In the KNOWLEDGE world T0 is when the bot STORED it -- a backfilled row
    whose chain time is months old was not knowable then, and bounding on
    chain time would hand the model a history the bot did not have. A row
    with no observation stamp has no honest T0 in that world at all, and gets
    INVALID_REFERENCE rather than a substituted one.
    """
    if world == c.AS_OF_MARKET:
        return clocks.get(c.T_CHAIN) or clocks.get(c.T_OBSERVED)
    return clocks.get(c.T_OBSERVED)


# ----------------------------------------------------------- the candidates --

_ALERT_SQL = (
    "SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, a.triggered_at, "
    "a.trigger_price, a.trigger_mcap, a.trigger_liquidity, a.watch_event_id, "
    "aw.wallet AS wallet "
    "FROM alerts a LEFT JOIN alert_wallets aw ON aw.alert_id=a.id "
    "WHERE a.id > ? ORDER BY a.id ASC LIMIT ?"
)

_EVENT_SQL = (
    "SELECT e.id, e.event_key, e.chain, e.event_type, e.ts, e.observed_at, "
    "e.last_seen_at, e.wallet, e.token, e.pool, e.deployer, e.usd_value, "
    "e.price_usd, e.market_cap_usd, e.liquidity_usd, e.source, e.confidence, "
    "e.data_state, e.priority, e.state, e.filtered_why, e.seen_count, "
    "i.created_at AS inv_created_at, i.decided_at, i.decision, i.status, "
    "i.alert_id, al.triggered_at AS alerted_at "
    "FROM autonomous_events e "
    "LEFT JOIN autonomous_investigations i ON i.trigger_event_id = e.id "
    "LEFT JOIN alerts al ON al.id = i.alert_id "
    "WHERE e.id > ? ORDER BY e.id ASC LIMIT ?"
)


# `discovery_runs` IS the scan ledger -- Telegram and the dashboard both end
# in it. There is no second scan table and no hook on the scan path: this
# reads the rows the scan already wrote, on its own cursor, so a scan is
# never slowed down by the fact that somebody might learn from it later.
_SCAN_SQL = (
    "SELECT r.id, r.chain, r.token, r.symbol, r.source, r.status, "
    "r.started_at, r.finished_at, r.token_context, r.holders_read, "
    "r.analysed, r.excluded, r.qualified, r.usable, r.notable, "
    "r.not_notable, r.high_confidence, r.provider_calls, r.duration_ms, "
    "r.error, r.telegram_id, r.chat_id, r.chat_type "
    "FROM discovery_runs r WHERE r.id > ? AND r.finished_at IS NOT NULL "
    "ORDER BY r.id ASC LIMIT ?"
)


def _subject(row: dict, origin: str) -> tuple[str, str]:
    """(entity_type, entity_id). The thing the example is ABOUT.

    A wallet buying is an example about the wallet; a pool appearing is an
    example about the token. Getting this wrong does not break anything
    visibly -- it quietly makes the entity holdout split on the wrong
    identity, which is the failure this whole package is built to avoid.
    """
    chain = row.get("chain") or ""
    # A scan is always ABOUT the contract. Somebody typed a CA; the wallets
    # are what was found, not what was asked about, and splitting the
    # holdout on a wallet here would put one prolific holder's every scan
    # appearance on one side of a wall built for tokens.
    if origin == ORIGIN_SCAN:
        return c.E_TOKEN, norm_address(chain, row.get("token") or "")
    if origin == ORIGIN_ALERT and row.get("wallet"):
        return c.E_WALLET, norm_address(chain, row["wallet"])
    kind = (row.get("event_type") or "").upper()
    if kind in ("WHALE_BUY", "BEHAVIOR_CHANGE", "FUNDING",
                "CLUSTER_ACTIVITY") and row.get("wallet"):
        return c.E_WALLET, norm_address(chain, row["wallet"])
    if row.get("token"):
        return c.E_TOKEN, norm_address(chain, row["token"])
    if row.get("deployer"):
        return c.E_DEPLOYER, norm_address(chain, row["deployer"])
    if row.get("wallet"):
        return c.E_WALLET, norm_address(chain, row["wallet"])
    return c.E_TOKEN, ""


# ------------------------------------------------------------- eligibility --

def eligibility_of(ex: dict, families: dict, chain: str) -> tuple[str, str]:
    """(state, sentence). Why this example is or is not usable.

    NONE OF THESE IS AN OUTCOME. An excluded exchange did not lose money and
    an immature horizon did not fail. They are separated from the outcome
    vocabulary by having no word in common, and a test checks that.
    """
    from .sources import exclusion_for

    if not ex.get("entity_id"):
        return c.INVALID_REFERENCE, "the observation names no subject"
    if not ex.get("reference_ts"):
        return c.INVALID_REFERENCE, (
            "no timestamp places this row in the "
            f"{ex.get('as_of_world')} world, so there is no moment to "
            "measure it as of")

    why = exclusion_for(chain, ex["entity_type"], ex["entity_id"])
    if why:
        return why, ("the subject is a named service. It is excluded from "
                     "training, which is not a judgement about it -- a "
                     "venue's flow is not a trader's behaviour")

    wal = (families.get(c.F_WALLET) or {})
    if ex["entity_type"] == c.E_WALLET:
        n = (wal.get("payload") or {}).get("trade_count")
        if n is None:
            return c.INSUFFICIENT_HISTORY, (
                "no trade of this wallet was stored by T0, so there is "
                "nothing to describe it with")
        if int(n) < MIN_WALLET_TRADES:
            return c.INSUFFICIENT_HISTORY, (
                f"{n} trade(s) known by T0, under the {MIN_WALLET_TRADES} "
                f"this layer treats as a history")

    # A scan that did not finish describes nothing. It stays in the universe
    # as an observation -- somebody looked, and that is a fact -- but it is
    # not a training row, and the reason is NOT an outcome.
    if ex.get("origin") == ORIGIN_SCAN and (ex.get("scan_status") or "").lower() \
            not in ("done", "ok", "complete", "completed"):
        return c.ELIG_UNAVAILABLE, (
            f"the scan ended {ex.get('scan_status') or 'unfinished'}, so "
            f"there was nothing for it to describe. Not a bad result -- no "
            f"result")

    tok = (families.get(c.F_TOKEN) or {})
    if ex["entity_type"] == c.E_TOKEN and tok.get("data_state") in (
            c.UNAVAILABLE, c.UNKNOWN):
        return c.INSUFFICIENT_HISTORY, (
            "nothing about this token was recorded at or before T0 -- no "
            "price, no market cap, no liquidity")

    # ELIGIBLE here means "describable". Whether it is also MEASURABLE is the
    # outcome pass's answer, and it moves this to NOT_MATURE or
    # INSUFFICIENT_OUTCOME later. Deciding both at once would mean rebuilding
    # features every time a horizon closed.
    return c.ELIGIBLE, ""


# --------------------------------------------------------------- the build --

def build_example(row: dict, origin: str, *, world: str = c.DEFAULT_WORLD,
                  version: int = c.DATASET_VERSION) -> dict | None:
    """One example, features and all. Pure: nothing is written here."""
    chain = row.get("chain") or ""
    clocks = _clocks(row, origin)
    t0 = reference_ts(clocks, world)
    entity_type, entity_id = _subject(row, origin)

    ex = {
        "example_key": _key(origin, row.get("id"), world, version),
        "dataset_version": int(version), "chain": chain, "origin": origin,
        "origin_id": row.get("id"), "event_type": row.get("event_type")
        or row.get("alert_type"),
        "entity_type": entity_type, "entity_id": entity_id,
        "wallet": norm_address(chain, row.get("wallet") or "") or None,
        "token": norm_address(chain, row.get("token") or "") or None,
        "deployer": norm_address(chain, row.get("deployer") or "") or None,
        "as_of_world": world, "reference_ts": int(t0) if t0 else None,
        "chain_ts": clocks.get(c.T_CHAIN),
        "observed_ts": clocks.get(c.T_OBSERVED),
        "processed_ts": clocks.get(c.T_PROCESSED),
        "investigated_ts": clocks.get(c.T_INVESTIGATED),
        "decided_ts": clocks.get(c.T_DECIDED),
        "alerted_ts": clocks.get(c.T_ALERTED),
        "signal_state": row.get("state") or (
            row.get("source") if origin == ORIGIN_SCAN else None),
        "decision": row.get("decision") or row.get("status"),
        "scan_status": row.get("status") if origin == ORIGIN_SCAN else None,
        "feature_version": c.FEATURE_SCHEMA_VERSION,
    }

    if not t0:
        ex["eligibility"] = c.INVALID_REFERENCE
        ex["eligibility_why"] = (
            "this row carries no observation timestamp, so in the KNOWLEDGE "
            "world there is no moment at which the bot can be said to have "
            "known it")
        ex["families"] = {}
        ex["data_state"] = c.UNKNOWN
        return ex

    cut = Cutoff(as_of=int(t0), world=world)
    alert_id = row.get("alert_id") or (row.get("id") if origin == ORIGIN_ALERT
                                       else None)
    families = {}
    for name, build in feat.BUILDERS.items():
        try:
            if name == c.F_WALLET:
                fam = build(cut, chain, ex["wallet"], token=ex["token"])
            elif name == c.F_TOKEN:
                fam = build(cut, chain, ex["token"],
                            event_row=_frozen_market(row, origin))
            elif name == c.F_DEPLOYER:
                fam = build(cut, chain, ex["deployer"] or _token_deployer(
                    cut, chain, ex["token"]))
            elif name == c.F_SIGNAL:
                fam = build(cut, chain, event_row=row, alert_id=alert_id)
            else:
                fam = build(cut, chain, ex["wallet"] or ex["token"])
            families[name] = fam.as_row()
        except Exception as e:                               # noqa: BLE001
            # A family that raises is UNAVAILABLE with the reason, never
            # absent: an absent family looks like a family nobody asked for.
            families[name] = {
                "family": name, "payload": {}, "data_state": c.UNAVAILABLE,
                "coverage": None, "sample": 0, "dropped": 0,
                "provenance": {"error": f"{type(e).__name__}: {str(e)[:100]}"},
            }
    # The optional outside family. Always present so its absence is never
    # ambiguous, and always routed through `nansen.pit`, which refuses any
    # fact RayTrack did not hold at T0 -- with the reason kept, so a
    # missing Nansen feature can be told apart from a refused one.
    families[c.F_NANSEN] = _nansen_family(chain, ex, world, int(t0))
    ex["families"] = families

    states = [f["data_state"] for f in families.values()]
    ex["data_state"] = (c.AVAILABLE if all(s == c.AVAILABLE for s in states)
                        else c.UNKNOWN if all(s == c.UNKNOWN for s in states)
                        else c.PARTIAL)
    elig, why = eligibility_of(ex, families, chain)
    ex["eligibility"], ex["eligibility_why"] = elig, why
    ex["provenance"] = {
        "origin": origin, "origin_id": row.get("id"),
        "world": world, "world_means": c.AS_OF_MEANING[world],
        "cutoff": cut.describe(),
        "feature_version": c.FEATURE_SCHEMA_VERSION,
        "built_at": _now(),
    }
    return ex


def _frozen_market(row: dict, origin: str) -> dict:
    """The market numbers frozen AT the observation, whatever it was.

    An autonomous event carries them on the row; a scan carries them in
    `token_context`, written while the scan was running. Either way they are
    contemporaneous, which is why they beat any stored series -- a reading
    taken five minutes later is a different reading of a moving market.
    """
    if origin != ORIGIN_SCAN:
        return row
    ctx = engine.decode(row.get("token_context")) or {}
    return {**row,
            "price_usd": ctx.get("price"),
            "market_cap_usd": ctx.get("mcap"),
            "liquidity_usd": ctx.get("liquidity")}


def _token_deployer(cut: Cutoff, chain: str, token: str | None):
    if not token:
        return None
    row, _st = cut.latest("deployments", "deployer",
                          where="chain=? AND token=?", params=(chain, token))
    return (row or {}).get("deployer")


# --------------------------------------------------------------- persisting --

@safe({})
def store(ex: dict) -> dict:
    """Write one example and its families. Idempotent by unique key.

    An example already present is NOT rewritten. Its features were built by
    whatever code was running then, and silently replacing them would mean
    two models trained a week apart were trained on different data under one
    dataset version.
    """
    now = _now()
    seen = engine.one("SELECT id FROM learning_examples WHERE example_key=?",
                      (ex["example_key"],))
    if seen:
        return {"id": seen["id"], "new": False, "reason": c.DUPLICATE}

    row_id = engine.returning_id(
        "INSERT INTO learning_examples(example_key,dataset_version,chain,"
        "origin,origin_id,event_type,entity_type,entity_id,wallet,token,"
        "deployer,as_of_world,reference_ts,chain_ts,observed_ts,processed_ts,"
        "investigated_ts,decided_ts,alerted_ts,feature_ts,signal_state,"
        "decision,eligibility,eligibility_why,data_state,feature_version,"
        "provenance,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (example_key) DO NOTHING",
        (ex["example_key"], ex["dataset_version"], ex["chain"], ex["origin"],
         ex.get("origin_id"), ex.get("event_type"), ex["entity_type"],
         ex["entity_id"], ex.get("wallet"), ex.get("token"),
         ex.get("deployer"), ex["as_of_world"], ex.get("reference_ts") or 0,
         ex.get("chain_ts"), ex.get("observed_ts"), ex.get("processed_ts"),
         ex.get("investigated_ts"), ex.get("decided_ts"), ex.get("alerted_ts"),
         ex.get("reference_ts"), ex.get("signal_state"), ex.get("decision"),
         ex.get("eligibility") or c.NOT_MATURE, ex.get("eligibility_why"),
         ex.get("data_state"), ex.get("feature_version"),
         engine.encode(ex.get("provenance")), now, now))
    if not row_id:
        got = engine.one("SELECT id FROM learning_examples WHERE example_key=?",
                         (ex["example_key"],))
        return {"id": (got or {}).get("id"), "new": False,
                "reason": c.DUPLICATE}

    for name, fam in (ex.get("families") or {}).items():
        engine.execute(
            "INSERT INTO learning_features(example_id,family,feature_version,"
            "as_of,as_of_world,data_state,coverage,sample,dropped,payload,"
            "provenance,computed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (example_id, family, feature_version) DO NOTHING",
            (row_id, name, c.FEATURE_SCHEMA_VERSION,
             ex.get("reference_ts") or 0, ex["as_of_world"],
             fam.get("data_state") or c.UNKNOWN, fam.get("coverage"),
             int(fam.get("sample") or 0), int(fam.get("dropped") or 0),
             engine.encode(fam.get("payload") or {}),
             engine.encode(fam.get("provenance") or {}), now), write=True)
    return {"id": row_id, "new": True, "reason": ""}


@safe([])
def features_for(example_id: int, version: int | None = None) -> dict:
    """The stored families for one example, decoded."""
    rows = engine.query(
        "SELECT family, payload, data_state, coverage, sample, dropped, "
        "provenance FROM learning_features WHERE example_id=? AND "
        "feature_version=?",
        (int(example_id), int(version or c.FEATURE_SCHEMA_VERSION))) or []
    return {r["family"]: {**dict(r),
                          "payload": engine.decode(r["payload"]) or {},
                          "provenance": engine.decode(r["provenance"]) or {}}
            for r in rows}


# ---------------------------------------------------------------- the pass --

@safe({"built": 0})
def build_pass(limit: int = BUILD_PER_PASS, *, world: str = c.DEFAULT_WORLD,
               origin: str = ORIGIN_EVENT, now: int | None = None) -> dict:
    """One bounded slice of example generation. Resumable, idempotent.

    The cursor advances only when the write landed. `@safe` turns a refused
    write into a zero that is indistinguishable from "nothing to do", and a
    cursor advanced past a batch that was never stored is a hole in the
    dataset nobody will ever notice.
    """
    from autonomous.patterns import ledger

    job = f"{BUILD_JOB}:{origin}:{world}"
    after = int((ledger.cursor(job) or {}).get("cursor_id") or 0)
    sql = ({ORIGIN_ALERT: _ALERT_SQL, ORIGIN_SCAN: _SCAN_SQL}
           .get(origin, _EVENT_SQL))
    rows = engine.query(sql, (after, int(limit))) or []
    m = {"built": 0, "duplicate": 0, "ineligible": 0, "failed": 0,
         "read": len(rows), "origin": origin, "world": world,
         "by_eligibility": {}}
    if not rows:
        return m

    reached = after
    for row in rows:
        try:
            ex = build_example(dict(row), origin, world=world)
            if not ex:
                m["failed"] += 1
                continue
            got = store(ex)
            if got.get("new"):
                m["built"] += 1
            elif got.get("reason") == c.DUPLICATE:
                m["duplicate"] += 1
            else:
                # The write did not land. Stop here rather than stepping over
                # it: the next pass retries from this id.
                m["failed"] += 1
                break
            k = ex.get("eligibility") or "?"
            m["by_eligibility"][k] = m["by_eligibility"].get(k, 0) + 1
            if k != c.ELIGIBLE:
                m["ineligible"] += 1
            reached = max(reached, int(row["id"]))
        except Exception as e:                               # noqa: BLE001
            m["failed"] += 1
            m["last_error"] = f"{type(e).__name__}: {str(e)[:90]}"
            break
    if reached > after:
        ledger.advance(job, ts=now or _now(), row_id=reached)
    m["cursor"] = reached
    return m


@safe({"measured": 0})
def outcome_pass(limit: int = OUTCOME_PER_PASS, now: int | None = None) -> dict:
    """Measure what happened after T0, for examples whose horizons have moved.

    Re-running is idempotent: an outcome already MATURE is never recomputed,
    so a row cannot drift once it has been settled. Everything else -- not
    mature, unavailable, partial -- is re-asked, because those are the ones a
    later reading can legitimately change.
    """
    now = now or _now()
    # Examples whose longest horizon has already closed are not re-read.
    # `matured_ts` is the stamp that says so, and without this clause the
    # pass re-measures the settled half of the dataset for ever -- growing
    # more expensive precisely as the dataset becomes more useful.
    rows = engine.query(
        "SELECT * FROM learning_examples WHERE eligibility NOT IN (?,?,?,?) "
        "AND (matured_ts IS NULL OR matured_ts > ?) "
        "ORDER BY COALESCE(outcome_ts,0) ASC, id ASC LIMIT ?",
        (c.INVALID_REFERENCE, c.EXCLUDED_SERVICE, c.EXCLUDED_BOT,
         c.EXCLUDED_INFRA, now, int(limit))) or []
    m = {"measured": 0, "rows": 0, "mature": 0, "waiting": 0,
         "unavailable": 0, "read": len(rows)}
    for row in rows:
        ex = dict(row)
        # An example that was not describable at T0 can never be a training
        # row, so measuring its future is work with no reader. It is stamped
        # and skipped -- not dropped, because the count of them is exactly
        # what says how much of the record is too thin to learn from.
        if (ex.get("eligibility") in (c.INVALID_REFERENCE,
                                      c.INSUFFICIENT_HISTORY)
                or ex.get("eligibility") in c.EXCLUSIONS):
            _settle(ex, [], c.NOT_COMPUTED, None, now)
            m["skipped"] = m.get("skipped", 0) + 1
            continue
        fams = features_for(ex["id"])
        try:
            got = out.evaluate(ex, features=fams, now=now)
        except Exception as e:                               # noqa: BLE001
            m["last_error"] = f"{type(e).__name__}: {str(e)[:90]}"
            continue
        written = _write_outcomes(ex["id"], got)
        m["rows"] += written
        m["measured"] += 1
        maturity, longest = out.maturity_of(ex, got)
        if maturity == c.MATURE:
            m["mature"] += 1
        elif maturity == c.M_NOT_MATURE:
            m["waiting"] += 1
        elif maturity == c.M_UNAVAILABLE:
            m["unavailable"] += 1
        _settle(ex, got, maturity, longest, now)
    return m


def _write_outcomes(example_id: int, rows: list) -> int:
    """Insert or refresh outcome rows. A MATURE row is never overwritten.

    Two things this does NOT do, both of which the first version did and both
    of which cost the same forty seconds per five hundred examples:

    **It does not rewrite a row whose answer has not moved.** Forty-four
    outcome rows per example, re-upserted on every pass until the longest
    horizon closes a week later, is the same row written a hundred times to
    say the same thing. The stored maturity is read once and only the rows
    that have actually changed are sent.

    **It does not send them one at a time.** An upsert per row is an upsert
    per row; the batch is one statement.

    A row already MATURE is skipped entirely rather than sent and guarded by
    a CASE, so the settled part of the dataset costs nothing to re-examine.
    """
    if not rows:
        return 0
    seen = {(r["metric"], r["horizon"]): r for r in (engine.query(
        "SELECT metric, horizon, maturity, value FROM learning_outcomes "
        "WHERE example_id=?", (int(example_id),)) or [])}

    pending = []
    for r in rows:
        was = seen.get((r["metric"], r["horizon"]))
        if was is not None:
            # Settled is settled. Re-measuring a closed horizon is how a
            # dataset drifts under a model that was trained on it.
            if was.get("maturity") == c.MATURE:
                continue
            if (was.get("maturity") == r["maturity"]
                    and was.get("value") == r["value"]):
                continue
        pending.append((
            int(example_id), r["family"], r["metric"], r["horizon"],
            r["value"], r["reference"], r["observed"], r["samples"],
            r["maturity"], r["data_state"], r["source"], r["reading_ts"],
            r["due_ts"], r["measured_at"],
            r["why"][:400] if r["why"] else None))
    if not pending:
        return 0
    ok = engine.executemany(
        "INSERT INTO learning_outcomes(example_id,family,metric,horizon,"
        "value,reference,observed,samples,maturity,data_state,source,"
        "reading_ts,due_ts,measured_at,why) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (example_id, metric, horizon) DO UPDATE SET "
        "value=excluded.value, reference=excluded.reference, "
        "observed=excluded.observed, samples=excluded.samples, "
        "maturity=excluded.maturity, data_state=excluded.data_state, "
        "source=excluded.source, reading_ts=excluded.reading_ts, "
        "measured_at=excluded.measured_at, why=excluded.why",
        pending)
    return len(pending) if ok else 0


def _settle(ex: dict, rows: list, maturity: str, longest, now: int) -> None:
    """Move the example's eligibility now that its horizons have spoken."""
    elig, why = ex.get("eligibility"), ex.get("eligibility_why")
    # A build-time verdict is not revisited -- INSUFFICIENT_HISTORY is about
    # what was knowable at T0 and no later reading changes it. But the STAMPS
    # are still written, and the first version of this returned before doing
    # so: those examples then matched the outcome pass's filter for ever, so
    # every pass re-read the same four hundred rows and the rest of the
    # dataset was never measured at all. The queue looked busy and was stuck.
    settled_at_build = (elig in (c.INVALID_REFERENCE, c.INSUFFICIENT_HISTORY)
                        or elig in c.EXCLUSIONS)
    if settled_at_build:
        engine.execute(
            "UPDATE learning_examples SET outcome_ts=?, matured_ts=?, "
            "updated_at=? WHERE id=?",
            (now, longest or now, now, int(ex["id"])), write=True)
        return
    if maturity == c.M_NOT_MATURE:
        elig, why = c.NOT_MATURE, "the horizons have not elapsed"
    elif maturity == c.M_UNAVAILABLE:
        elig = c.INSUFFICIENT_OUTCOME
        why = ("the horizons elapsed and nothing was recorded for this token "
               "afterwards. Not a bad result -- no result")
    else:
        elig, why = c.ELIGIBLE, ""
    engine.execute(
        "UPDATE learning_examples SET eligibility=?, eligibility_why=?, "
        "outcome_ts=?, matured_ts=?, updated_at=? WHERE id=?",
        (elig, why, now, longest, now, int(ex["id"])), write=True)


def _assess_job(version: int) -> str:
    """The ledger key for the assessment cursor, per version.

    One function so the pass and the health read cannot disagree about
    where the cursor is. They did not disagree; they would have the first
    time somebody changed the format in one place.
    """
    return f"learning:assess:v{int(version)}"


# The catch-up count stops here. A number past this is not more useful to an
# operator than "more than a thousand", and counting the whole backlog on
# every /health poll is how a diagnostic becomes the outage.
CATCH_UP_CAP = 1000


@safe({})
def assessment_catch_up(cap: int = CATCH_UP_CAP) -> dict:
    """Can an operator prove every stored scan has the current version?

    This exists because `.213` fixed a version-aware cursor and then there
    was no way to tell from outside whether the resulting backfill had
    actually run. The pass reported `read=0`, which is what both "finished"
    and "matches nothing" look like. Two states that differ only in what
    you assume are not an operational answer.

    Bounded on both sides: the remaining count is an anti-join walked from
    the cursor forward and abandoned at `cap`, and the processed count is
    served by `ix_scanassess_version`.
    """
    from autonomous.patterns import ledger
    from . import scan as ls

    version = int(ls.ASSESSMENT_VERSION)
    cursor = int((ledger.cursor(_assess_job(version)) or {})
                 .get("cursor_id") or 0)
    rows = engine.query(
        "SELECT r.id FROM discovery_runs r LEFT JOIN scan_assessments a "
        "ON a.run_id = r.id AND a.version = ? "
        "WHERE r.id > ? AND r.finished_at IS NOT NULL AND a.run_id IS NULL "
        "ORDER BY r.id ASC LIMIT ?",
        (version, cursor, int(cap) + 1)) or []
    remaining = len(rows)
    capped = remaining > int(cap)
    return {
        "current_version": version,
        "cursor_run_id": cursor,
        # So "caught up" can be read against something. On an empty ledger
        # the anti-join is also empty, and "every stored scan has the
        # current version" is then true and useless -- this is the number
        # that tells the two apart. MAX on the primary key, so it costs an
        # index lookup rather than a count.
        "latest_run_id": engine.scalar(
            "SELECT MAX(id) AS n FROM discovery_runs", default=None),
        "processed": engine.scalar(
            "SELECT COUNT(*) AS n FROM scan_assessments WHERE version=?",
            (version,), default=None),
        "remaining": int(cap) if capped else remaining,
        "remaining_is_capped": capped,
        # The only claim worth making, and it is only safe to make when the
        # anti-join came back empty. "Caught up" inferred from a quiet pass
        # is the thing this function replaces.
        "caught_up": (not capped) and remaining == 0,
        "counted_up_to": int(cap),
    }


def _nansen_family(chain: str, ex: dict, world: str, t0: int) -> dict:
    """The NANSEN feature family for one example, or an honest blank.

    Never raises into the builder and never invents a value. With the layer
    off, deleted, or holding nothing for this subject, the family is
    UNAVAILABLE with a reason in its provenance -- which is a different
    fact from a family of zeroes and reads differently on every page.
    """
    blank = {"family": c.F_NANSEN, "payload": {}, "data_state": c.UNAVAILABLE,
             "coverage": None, "sample": 0, "dropped": 0,
             "provenance": {"source": "NANSEN",
                            "why": "the Nansen layer is not available"}}
    subject = ex.get("token") or ex.get("wallet")
    if not subject:
        return blank
    try:
        from nansen import evidence as nev
    except Exception:                                        # noqa: BLE001
        return blank
    try:
        got = nev.features(chain, subject, t0, world) or {}
    except Exception as e:                                   # noqa: BLE001
        return {**blank, "provenance": {"source": "NANSEN",
                                        "error": f"{type(e).__name__}"}}
    kept = got.get("features") or {}
    refused = got.get("refused") or {}
    return {
        "family": c.F_NANSEN,
        "payload": {k: v.get("value") for k, v in kept.items()},
        "data_state": (c.AVAILABLE if kept else
                       c.UNKNOWN if refused else c.UNAVAILABLE),
        "coverage": None,
        "sample": len(kept),
        # A refused fact is DROPPED, not missing. The count is the honest
        # measure of how much outside evidence the point-in-time rules
        # kept out of this example.
        "dropped": len(refused),
        "provenance": {
            "source": "NANSEN", "world": world,
            "schema_version": got.get("schema_version"),
            "detail": {k: {"endpoint": v.get("endpoint"),
                           "retrieved_at": v.get("retrieved_at"),
                           "knowledge_ts": v.get("knowledge_ts"),
                           "point_in_time": v.get("point_in_time"),
                           "staleness_s": v.get("staleness_s")}
                       for k, v in kept.items()},
            "refused": refused,
            "why": got.get("note"),
        },
    }


def _nansen_evidence(run: dict, t0: int) -> dict | None:
    """Stored Nansen facts for this scan, bounded on KNOWLEDGE time.

    Imported at call time and wrapped, because `nansen/` is additive: the
    package can be deleted and this pass must carry on assessing exactly as
    it did before Phase 5. An enrichment layer that can break the
    assessment is not additive, whatever the directory listing says.

    The bound is T0. A fact retrieved after the scan finished was not
    available to the scan, and letting it in would make the assessment
    depend on when it was re-read rather than on what was knowable.
    """
    if not t0:
        return None
    try:
        from nansen import evidence as nev
    except Exception:                                        # noqa: BLE001
        return None
    try:
        token = run.get("token")
        chain = run.get("chain")
        tok_facts = nev.for_token(chain, token, before=t0) or {}
        wallets = [w.get("wallet") for w in (run.get("wallets") or [])
                   if not w.get("excluded")]
        wal_facts = nev.for_wallets(chain, wallets[:60], before=t0) or {}
        by_axis = {}
        for axis in (ls.A_WALLETS, ls.A_CLUSTER):
            lines = nev.axis_evidence(axis, tok_facts, wal_facts)
            if lines:
                by_axis[axis] = lines
        if not by_axis:
            return {"state": tok_facts.get("state") or "UNKNOWN",
                    "by_axis": {}}
        return {"state": "AVAILABLE", "by_axis": by_axis,
                "checked": wal_facts.get("checked"),
                "labelled": wal_facts.get("labelled")}
    except Exception:                                        # noqa: BLE001
        return None


# Installed by app.py, called with (run, assessment) once a scan
# assessment has been STORED. A hook rather than an import: `learning/`
# does not depend on `ops/`.
ON_ASSESSED = None


@safe({"assessed": 0})
def assess_pass(limit: int = 40, now: int | None = None) -> dict:
    """A shadow reading of each finished scan. Bounded, resumable, idempotent.

    Deliberately NOT a hook on the scan path. A scan writes its rows and
    returns; this reads them afterwards on its own cursor, so nobody waiting
    on a Telegram card is ever waiting on this. An assessment already stored
    for a run is never recomputed -- one that moved after the outcome arrived
    could not be evidence about what was said beforehand.
    """
    from autonomous.patterns import ledger
    from . import scan as ls

    # THE CURSOR IS PER VERSION. Without that, bumping ASSESSMENT_VERSION
    # changes nothing for scans already seen: the shared cursor sits past
    # them and v2 only ever reads scans that arrive afterwards. The whole
    # point of a version bump is to re-read the stored scans under the
    # improved rules -- the .212 entry fix works retroactively precisely
    # because the evidence was recorded at scan time and merely unread.
    #
    # Starting v2 from zero re-walks the ledger once. The LEFT JOIN below
    # already skips runs that have a v2 assessment, so it is a single
    # bounded catch-up and not a repeating scan.
    job = _assess_job(ls.ASSESSMENT_VERSION)
    after = int((ledger.cursor(job) or {}).get("cursor_id") or 0)
    rows = engine.query(
        "SELECT r.id FROM discovery_runs r LEFT JOIN scan_assessments a "
        "ON a.run_id = r.id AND a.version = ? "
        "WHERE r.id > ? AND r.finished_at IS NOT NULL AND a.run_id IS NULL "
        "ORDER BY r.id ASC LIMIT ?",
        (ls.ASSESSMENT_VERSION, after, int(limit))) or []
    m = {"assessed": 0, "read": len(rows), "failed": 0, "by_assessment": {}}
    reached = after
    for row in rows:
        try:
            run = ls.scan_facts(row["id"])
            if not run:
                m["failed"] += 1
                continue
            t0 = ls.reference_ts(run)
            fams, holders = {}, None
            if t0:
                cut = Cutoff(as_of=t0)
                chain = run["chain"]
                dep = _token_deployer(cut, chain, run.get("token"))
                fams = {
                    c.F_DEPLOYER: feat.deployer(cut, chain, dep).as_row(),
                    c.F_TOKEN: feat.token(
                        cut, chain, run.get("token"),
                        event_row=_frozen_market(run, ORIGIN_SCAN)).as_row(),
                }
                # Funding and coordination are about the wallets the scan
                # FOUND, which is what those axes have always claimed and
                # not what they were computed from.
                from . import sources as lsrc
                holders = lsrc.holder_evidence(
                    cut, chain,
                    [w.get("wallet") for w in (run.get("wallets") or [])
                     if not w.get("excluded")])
            got = ls.assess(run, fams, holder_evidence=holders,
                            nansen=_nansen_evidence(run, t0))
            if not ls.store(run, got):
                # The write did not land. Stop rather than stepping over it.
                m["failed"] += 1
                break
            m["assessed"] += 1
            k = got["assessment"]
            m["by_assessment"][k] = m["by_assessment"].get(k, 0) + 1
            reached = max(reached, int(row["id"]))
            # The notification layer, once per STORED assessment. The pass
            # is cursor-backed and never recomputes one, so this fires
            # exactly once per scan per assessment version -- which is
            # what makes a favorable verdict a single event rather than a
            # row re-read on every pass.
            if ON_ASSESSED is not None:
                try:
                    ON_ASSESSED({**run, "id": int(row["id"])}, got)
                except Exception as e:                       # noqa: BLE001
                    from audit.redact import redact
                    print("[learning.on_assessed]", type(e).__name__,
                          redact(e)[:120])
        except Exception as e:                               # noqa: BLE001
            m["failed"] += 1
            m["last_error"] = f"{type(e).__name__}: {str(e)[:90]}"
            break
    if reached > after:
        ledger.advance(job, ts=now or _now(), row_id=reached)
    m["cursor"] = reached
    return m


@safe({"assigned": 0})
def split_pass(limit: int = SPLIT_PER_PASS,
               method: str = c.SPLIT_COMBINED,
               version: int | None = None) -> dict:
    """Assign train/validation/holdout over the whole eligible population.

    Over the WHOLE population, not a slice: the time boundary is a quantile
    of the timeline, so computing it from a page would give every page its
    own boundary and an example's split would depend on when it happened to
    be processed.
    """
    v = int(version or c.DATASET_VERSION)
    rows = engine.query(
        "SELECT id, chain, entity_id, reference_ts FROM learning_examples "
        "WHERE dataset_version=? AND eligibility=? ORDER BY reference_ts ASC "
        "LIMIT ?", (v, c.ELIGIBLE, int(limit))) or []
    if not rows:
        return {"assigned": 0, "why": "no eligible example to split"}
    got = splits.assign([dict(r) for r in rows], method=method)
    n = 0
    for row_id, where in got["assignment"].items():
        n += 1 if engine.execute(
            "UPDATE learning_examples SET split=?, split_method=?, "
            "updated_at=? WHERE id=?",
            (where, method, _now(), int(row_id)), write=True) else 0
    return {"assigned": n, "counts": got["counts"],
            "entities": got["entities"],
            "entity_isolated": got["entity_isolated"],
            "entities_on_both_sides": got["entities_on_both_sides"],
            "purged": got["purged"], "purged_why": got["purged_why"],
            "holdout_from_ts": got["holdout_from_ts"],
            "validation_from_ts": got["validation_from_ts"],
            "describes": got["describes"], "method": method}


# ---------------------------------------------------------------- reading ---

@safe({})
def health(version: int | None = None) -> dict:
    """Counts the dashboard and the report both read. One query per question."""
    v = int(version or c.DATASET_VERSION)
    by_elig = {r["eligibility"]: r["n"] for r in engine.query(
        "SELECT eligibility, COUNT(*) AS n FROM learning_examples "
        "WHERE dataset_version=? GROUP BY eligibility", (v,)) or []}
    by_split = {r["split"] or "UNASSIGNED": r["n"] for r in engine.query(
        "SELECT split, COUNT(*) AS n FROM learning_examples "
        "WHERE dataset_version=? GROUP BY split", (v,)) or []}
    by_origin = {r["origin"]: r["n"] for r in engine.query(
        "SELECT origin, COUNT(*) AS n FROM learning_examples "
        "WHERE dataset_version=? GROUP BY origin", (v,)) or []}
    by_state = {r["data_state"] or "?": r["n"] for r in engine.query(
        "SELECT data_state, COUNT(*) AS n FROM learning_examples "
        "WHERE dataset_version=? GROUP BY data_state", (v,)) or []}
    total = engine.scalar("SELECT COUNT(*) AS n FROM learning_examples "
                          "WHERE dataset_version=?", (v,), default=None)
    # THE NUMBER THAT DECIDES WHETHER ANY OF THIS IS USABLE YET.
    #
    # In the KNOWLEDGE world a trade is only visible to a feature builder if
    # it carries an observation stamp, and `trades.observed_ts` was added in
    # .208 -- so every trade written before then is excluded, and a wallet
    # whose whole history predates it looks like a wallet with no history.
    # That is the correct behaviour and it is also, today, most of the store.
    trades_total = engine.scalar("SELECT COUNT(*) AS n FROM trades",
                                 default=None)
    trades_stamped = engine.scalar(
        "SELECT COUNT(*) AS n FROM trades WHERE observed_ts IS NOT NULL",
        default=None)
    return {
        "dataset_version": v,
        "feature_version": c.FEATURE_SCHEMA_VERSION,
        "knowledge_world_coverage": {
            "trades": trades_total,
            "usable_in_knowledge_world": trades_stamped,
            "invisible": ((trades_total - trades_stamped)
                          if trades_total is not None
                          and trades_stamped is not None else None),
            "why": ("a feature bounded on observation time can only see a "
                    "trade that has one. Rows written before .208 have NULL "
                    "there and are excluded rather than dated from chain "
                    "time -- the bot did not know them then, and pretending "
                    "otherwise is the leak this world exists to prevent"),
        },
        "examples": total,
        "by_eligibility": by_elig,
        "by_split": by_split,
        "by_origin": by_origin,
        "by_data_state": by_state,
        "eligible": by_elig.get(c.ELIGIBLE, 0),
        "excluded": sum(by_elig.get(k, 0) for k in c.EXCLUSIONS),
        "waiting": by_elig.get(c.NOT_MATURE, 0),
        "eligibility_meaning": c.ELIGIBILITY_MEANING,
        "populations": (
            "THREE, never pooled silently. `alert` is a card that was sent "
            "-- only buys a judge already passed. `event` is what the engine "
            "noticed on its own, including everything it decided NOT to "
            "send. `scan` is a contract a person chose to look at. Each is "
            "selected differently, and a rate computed across all three "
            "would be conditional on all three selections at once"),
        "state": c.AVAILABLE if total else c.INSUFFICIENT_DATA,
    }
