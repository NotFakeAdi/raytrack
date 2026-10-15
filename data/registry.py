"""The permanent wallet record: what we saw, when, and why we know it.

Token watching is temporary. A watch ends, a room unwatches, a contract stops
being interesting — and every wallet that token taught us about is still worth
knowing about tomorrow. Nothing here is keyed on a watch, joined to one, or
deleted with one. `watch_targets` can be emptied entirely and every row in this
module survives, which is the product rule and is pinned by a test.

Three things live here and they are deliberately separate:

  observe()    an immutable record of ONE sighting
  rollups      a cache of GROUP BY over those sightings, on the wallet row
  status       where a wallet stands with us, and who put it there

The split matters because they change at different rates and for different
reasons. A wallet's current score changes every time its profile is rebuilt; a
sighting from three weeks ago must not. Overwrite the second with the first and
every historical question — "did our high scores actually do better" — is
being asked of today's numbers wearing yesterday's date.

Additive, like the rest of `data/`: every writer is wrapped, nothing raises
into an alert path, and a store that is down costs an observation rather than
a card.
"""
import time

from . import engine
from .models import norm_address
from .repo import safe

# What put a wallet in front of us. Not the alert type -- an alert has one of
# those and a scan does not, and "why do we know this wallet" has to be
# answerable for both.
#
# WALLET_DISCOVERY is what a scan actually writes (`wallet_discovery.analyse`,
# for a Telegram /scan and a dashboard run alike -- which one is in the
# observation's evidence, `scan_source`, beside its `run_id`). It was
# missing from this list while being the commonest source in the table, and
# "SCAN" was listed while nothing wrote it. SCAN stays, as the name older
# rows and older filters may carry; nothing new is written under it.
WALLET_DISCOVERY = "WALLET_DISCOVERY"
#: WINNER_EXCAVATION: an early buyer of a 5x+ winner that was early in
#: another winner too (`wallet_import.propose_from_winners`).
SOURCES = ("WATCH_ALERT", WALLET_DISCOVERY, "TOP_TRADERS", "SCAN", "DCA",
           "CLUSTER", "MANUAL", "TRACKING", "WINNER_EXCAVATION")
LEGACY_SOURCES = ("SCAN",)

# Where a wallet stands. The order is the workflow, and it is one direction by
# convention rather than by constraint: a wallet can be sent back to OBSERVED
# from anywhere, because a mistake in the other direction should not need a
# database edit to undo.
STATUSES = ("OBSERVED", "INTERESTING", "CANDIDATE", "REVIEWED",
            "WATCHER", "IGNORED", "SNOOZED")

# Absence of a row means this. Written for ten thousand discovered wallets it
# would be ten thousand rows saying nothing happened.
DEFAULT_STATUS = "OBSERVED"


def _now() -> int:
    return int(time.time())


# ---------------------------------------------------------------- observing

def _is_fresh(alert_type, labels) -> bool:
    """Whether this sighting is a FRESH-wallet one, decided on the way in.

    The `fresh` ranking used to ask this of every stored row with
    `alert_type LIKE '%fresh%' OR labels LIKE '%fresh%'` -- a leading
    wildcard, one of them over a JSON blob, so no index could answer it
    and the cost grew with the table forever. The same test, once, here.

    Deliberately the SAME substring test and not a tighter one: a
    narrower rule would silently change which wallets the ranking lists,
    and this change is about where the work happens, not about what
    counts as fresh. `0` is written when it is false rather than NULL,
    because NULL has to mean "written before this column existed" for the
    one-time backfill to know what to fill.
    """
    if "fresh" in str(alert_type or "").lower():
        return True
    return any("fresh" in str(x).lower() for x in (labels or []))


@safe(None)
def observe(chain: str, wallet: str, *, source: str, token: str | None = None,
            symbol: str | None = None, alert_type: str | None = None,
            event_type: str | None = None, alert_id: int | None = None,
            labels=None, signal_score=None, wallet_quality=None,
            significance=None, confidence: str | None = None,
            buy_usd=None, worth_usd=None, worth_kind: str | None = None,
            position_state: str | None = None, token_context=None,
            evidence=None, data_quality: str | None = None,
            observed_at: int | None = None) -> int | None:
    """Record one sighting, permanently, and roll it into the wallet row.

    Everything passed is what was believed AT THIS MOMENT. Nothing here is
    updated later: a second sighting is a second row, never an edit of the
    first. That is what makes "what did we know at time T" answerable
    separately from "what happened after T", which is the whole basis of any
    future learning and the thing that is impossible to reconstruct once it
    has been overwritten once.
    """
    if not chain or not wallet:
        return None
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`), by the token when there is one: a sighting
    # of an 0x token "on Solana" split its wallets across two chains.
    from . import repo as _repo
    chain = _repo.filed(chain, token or wallet, "registry.observe")
    addr = norm_address(chain, wallet)
    tok = norm_address(chain, token) if token else None
    ts = observed_at or _now()

    obs_id = engine.returning_id(
        "INSERT INTO wallet_observations(chain,wallet,token,symbol,observed_at,"
        "source,alert_type,event_type,alert_id,labels,signal_score,"
        "wallet_quality,significance,confidence,buy_usd,worth_usd,worth_kind,"
        "position_state,token_context,evidence,data_quality,is_fresh) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (chain, addr, tok, symbol, ts, source, alert_type, event_type, alert_id,
         engine.encode(list(labels) if labels else None), signal_score,
         wallet_quality, significance, confidence, buy_usd, worth_usd,
         worth_kind, position_state, engine.encode(token_context),
         engine.encode(evidence), data_quality,
         1 if _is_fresh(alert_type, labels) else 0))

    _touch_registry(chain, addr, ts)
    # A sighting with no alert type cannot change the wallet's alert types,
    # so the second aggregate is skipped for it -- every discovery row is
    # one, and a 50-holder run paid for 100 aggregates where 50 answer.
    refresh_rollups(chain, addr, types=bool(alert_type))
    return obs_id


@safe(None)
def observe_alert(alert_id: int, chain: str, token: str, alert_type: str,
                  wallets: list, *, symbol=None, source: str = "WATCH_ALERT",
                  token_context=None, observed_at=None) -> int:
    """Every wallet in one alert, observed together.

    Called from `repo.record_alert` rather than from the alert path, so no
    caller can forget: a new alert kind gets its wallets captured because it
    recorded an alert at all, not because somebody remembered to add a line.
    Returns how many were written.
    """
    n = 0
    for w in wallets or []:
        addr = w.get("wallet") or w.get("owner")
        if not addr:
            continue
        if observe(chain, addr, source=source, token=token, symbol=symbol,
                   alert_type=alert_type, event_type=w.get("event_type"),
                   alert_id=alert_id, labels=w.get("labels"),
                   signal_score=w.get("signal_score"),
                   wallet_quality=w.get("wallet_quality"),
                   significance=w.get("significance"),
                   confidence=w.get("confidence"),
                   buy_usd=w.get("buy_usd"), worth_usd=w.get("worth_usd"),
                   worth_kind=w.get("worth_kind"),
                   position_state=w.get("position_state"),
                   token_context=token_context, evidence=w.get("evidence"),
                   data_quality=w.get("data_quality"),
                   observed_at=observed_at) is not None:
            n += 1
    return n


def _touch_registry(chain: str, addr: str, ts: int) -> None:
    """Make sure a wallets row exists, without clobbering what is on it.

    COALESCE on every column: a sighting knows when it happened and nothing
    else, and a wallet whose worth was read last week must not be blanked by
    one that did not read it. Same rule the rest of the upserts follow.
    """
    engine.execute(
        "INSERT INTO wallets(chain,address,first_seen,last_seen,"
        "first_observed_ts,last_observed_ts) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT (chain,address) DO UPDATE SET "
        # GREATEST/LEAST, not the two-argument MAX/MIN: that is SQLite-only
        # and Postgres has no such function, so every sighting's registry
        # write failed there. engine registers both names on SQLite.
        "last_seen=GREATEST(wallets.last_seen, excluded.last_seen), "
        "first_observed_ts=LEAST(COALESCE(wallets.first_observed_ts, "
        "excluded.first_observed_ts), excluded.first_observed_ts), "
        "last_observed_ts=GREATEST(COALESCE(wallets.last_observed_ts, 0), "
        "excluded.last_observed_ts)",
        (chain, addr, ts, ts, ts, ts), write=True)


# ---------------------------------------------------------------- rollups

#: One unit of discovery EVIDENCE, as SQL. An alert is evidence on its own
#: (each alert is a separate event, even on one token); a sighting without
#: an alert -- a scan -- is evidence once per TOKEN, however many times the
#: token is rescanned.
#:
#: `discovery_count` was COUNT(*), so scanning one token ten times made a
#: wallet look ten times as discovered as one found once in each of two
#: different tokens -- the opposite of what the number is read for. The
#: sightings themselves stay append-only (`sightings` below); only what is
#: COUNTED AS EVIDENCE changed. CAST, not a bare `'a' || alert_id`: an
#: integer concatenated to text is the kind of thing only one backend lets
#: past.
EVIDENCE_KEY_SQL = ("CASE WHEN alert_id IS NOT NULL "
                    "THEN 'a' || CAST(alert_id AS TEXT) "
                    "ELSE 't' || COALESCE(token, '') END")


@safe(None)
def refresh_rollups(chain: str, wallet: str, *, types: bool = True) -> dict | None:
    """Recompute one wallet's counters from its observations.

    A cache of a GROUP BY, written on the wallet row. The alternative is a
    leaderboard that runs a subquery per wallet, which §35 of the brief exists
    to forbid and which turns a page into a timeout at a few thousand rows.

    Cheap by design: one aggregate over an index the observations already
    carry, and it runs on write rather than on read. `types=False` skips the
    second (the distinct alert types) for a sighting that has none to add.
    """
    addr = norm_address(chain, wallet)
    row = engine.one(
        "SELECT COUNT(*) AS n, "
        f"COUNT(DISTINCT {EVIDENCE_KEY_SQL}) AS evidence, "
        "COUNT(DISTINCT token) AS tokens, "
        "COUNT(DISTINCT alert_id) AS alerts, "
        "MIN(observed_at) AS first_ts, MAX(observed_at) AS last_ts, "
        "MAX(signal_score) AS best, AVG(signal_score) AS avg_sig, "
        "MAX(worth_usd) AS worth, SUM(buy_usd) AS capital "
        "FROM wallet_observations WHERE chain=? AND wallet=?",
        (chain, addr))
    if not row:
        return None

    out = {"observations": row["n"], "evidence": row["evidence"],
           "tokens": row["tokens"], "alerts": row["alerts"]}
    if types:
        kinds = engine.query(
            "SELECT DISTINCT alert_type FROM wallet_observations "
            "WHERE chain=? AND wallet=? AND alert_type IS NOT NULL",
            (chain, addr)) or []
        out["alert_types"] = sorted({r["alert_type"] for r in kinds
                                     if r.get("alert_type")})
        type_sql, type_arg = "alert_types=?", engine.encode(out["alert_types"])
    else:
        type_sql, type_arg = "alert_types=COALESCE(alert_types, ?)", \
            engine.encode([])

    engine.execute(
        "UPDATE wallets SET discovery_count=?, unique_tokens=?, "
        f"unique_alerts=?, {type_sql}, first_observed_ts=?, "
        "last_observed_ts=?, best_signal=?, avg_signal=?, observed_capital=? "
        "WHERE chain=? AND address=?",
        (row["evidence"], row["tokens"], row["alerts"], type_arg,
         row["first_ts"], row["last_ts"], row["best"], row["avg_sig"],
         row["capital"], chain, addr), write=True)
    return out


@safe({})
def discovery_evidence(chain: str, wallets: list, *,
                       limit: int = 5000) -> dict:
    """{wallet: {"tokens", "runs", "sightings", "by_token": {token: [run]}}}
    over each wallet's WALLET_DISCOVERY sightings, in ONE read.

    The rule "seen in N distinct scanned tokens" reads `tokens`; `runs` and
    `by_token` say how many separate runs saw it on each, so a token scanned
    five times reads as one token seen in five runs rather than as five
    discoveries. Run ids live in the observation's evidence (JSON, which
    Postgres stores as JSONB and no LIKE can read), so they are decoded
    here rather than counted in SQL. Bounded by `limit` rows.
    """
    addrs = sorted({norm_address(chain, w) for w in wallets or [] if w})
    if not addrs:
        return {}
    marks = ",".join("?" for _ in addrs)
    rows = engine.query(
        f"SELECT wallet, token, evidence FROM wallet_observations "
        f"WHERE chain=? AND source=? AND wallet IN ({marks}) "
        f"ORDER BY observed_at DESC LIMIT ?",
        (chain, WALLET_DISCOVERY, *addrs, int(limit))) or []
    out: dict = {}
    for r in rows:
        d = out.setdefault(r["wallet"], {"tokens": 0, "runs": 0,
                                         "sightings": 0, "by_token": {}})
        d["sightings"] += 1
        runs = d["by_token"].setdefault(r.get("token") or "", [])
        run = (engine.decode(r.get("evidence")) or {}).get("run_id")
        if run is not None and run not in runs:
            runs.append(run)
    for d in out.values():
        d["tokens"] = sum(1 for t in d["by_token"] if t)
        d["runs"] = len({x for v in d["by_token"].values() for x in v})
    return out


#: Words that mark a sighting as one of a DORMANT wallet: the judges' alert
#: type and tags ("dormant"), and Discovery's category ("dormant_whale"...).
_DORMANT = "dormant"

#: A ceiling on one read of the whole dormant population (`dormant_population`).
#: Far above production's size; past it the reader says it was capped.
DORMANT_POPULATION_MAX = 50000

#: The evidence sources, in the order a wallet's first `why` is taken from.
DORMANT_SOURCES = ("alert", "discovery", "watch_tag", "alert_intel",
                   "verdict", "cleanup")


def _day(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))
    except (TypeError, ValueError):
        return "an unknown date"


def _dormant_evidence(chain: str | None, addrs: list | None,
                      limit: int, failed: list | None = None) -> list:
    """[(chain, wallet, source, why, ts)] -- every piece of evidence that
    RayTrack has called a wallet dormant, over `addrs` of one chain, or over
    the whole store (`addrs` None; `chain` optional).

    THE ONE DEFINITION (the 2026-10-11 brief: "dormant wallets must be
    retained permanently, regardless of quality"). Two readings had
    drifted: the Dormant page listed every alert_intel dormancy check while
    `known_dormant` read only alert types, Discovery and tags -- so a wallet
    the page listed could be retired, cleaned up or read shallow, and a
    Discovery-only or verdict-only dormant never reached the page. Both now
    read this.

    Six sources, each read on its own so one that fails (a store migrated
    before a column existed) does not hide the other five:
      * alert      -- a sighting whose alert type names dormancy;
      * discovery  -- a Discovery sighting whose category or groups name it;
      * watch_tag  -- a tracked buy tagged dormant at the time;
      * alert_intel-- an alert's frozen dormancy check (the Dormant page's
                      own base: every one the page lists stays protected);
      * verdict    -- the quality engine called it DORMANT, ever (the
                      sticky `wallet_verdicts.dormant_first_at`);
      * cleanup    -- a cleanup run classed it dormant.

    JSON columns are pre-filtered with CAST(.. AS TEXT) LIKE -- valid on both
    backends; a bare LIKE on JSONB is an error on Postgres -- and DECODED to
    confirm, so "dormant" inside some other string never counts.
    """
    out: list = []

    def scope(c_col: str, w_col: str) -> tuple[str, list]:
        where, args = [], []
        if chain:
            where.append(f"{c_col}=?")
            args.append(chain)
        if addrs is not None:
            where.append(f"{w_col} IN ({','.join('?' for _ in addrs)})")
            args += list(addrs)
        return "".join(f" AND {w}" for w in where), args

    def read(src: str, sql: str, args: list) -> list:
        try:
            return engine.query(sql, tuple(args) + (int(limit),)) or []
        except Exception:                                    # noqa: BLE001
            # Said, never silent: a reader that lists the population
            # (`dormant_population(failed=)`) prints which source it lacks.
            if failed is not None:
                failed.append(src)
            return []

    s, a = scope("chain", "wallet")
    for r in read("alert",
            "SELECT chain, wallet, MAX(alert_type) AS alert_type, "
            "MAX(observed_at) AS ts FROM wallet_observations WHERE "
            f"alert_type IS NOT NULL AND LOWER(alert_type) LIKE ?{s} "
            "GROUP BY chain, wallet LIMIT ?", [f"%{_DORMANT}%", *a]):
        out.append((r["chain"], r["wallet"], "alert",
                    f"a {r['alert_type']} alert named it", r.get("ts")))
    for r in read("discovery",
            "SELECT chain, wallet, evidence, observed_at AS ts FROM "
            "wallet_observations WHERE source=? AND "
            f"CAST(evidence AS TEXT) LIKE ?{s} "
            "ORDER BY observed_at DESC LIMIT ?",
            [WALLET_DISCOVERY, f"%{_DORMANT}%", *a]):
        ev = engine.decode(r.get("evidence")) or {}
        cat = str(ev.get("category") or "")
        if _DORMANT in cat or _DORMANT in (ev.get("groups") or []):
            out.append((r["chain"], r["wallet"], "discovery",
                        f"Discovery run #{ev.get('run_id')} classed it "
                        f"{cat or 'dormant'}", r.get("ts")))
    for r in read("watch_tag",
            "SELECT chain, wallet, tags, COALESCE(last_action_ts, "
            "first_buy_ts) AS ts FROM token_watch_wallets WHERE tags IS NOT "
            f"NULL AND CAST(tags AS TEXT) LIKE ?{s} LIMIT ?",
            [f'%"{_DORMANT}"%', *a]):
        if _DORMANT in (engine.decode(r.get("tags")) or []):
            out.append((r["chain"], r["wallet"], "watch_tag",
                        "it bought a watched token while dormant",
                        r.get("ts")))
    for r in read("alert_intel",
            "SELECT chain, wallet, MAX(computed_at) AS ts, "
            "MAX(dormancy_confidence) AS conf FROM alert_intel WHERE "
            f"dormancy_confidence IS NOT NULL AND wallet IS NOT NULL{s} "
            "GROUP BY chain, wallet LIMIT ?", a):
        conf = r.get("conf")
        out.append((r["chain"], r["wallet"], "alert_intel",
                    "an alert's dormancy check scored it"
                    + (f" {float(conf):.0f}/100" if conf is not None else ""),
                    r.get("ts")))
    for r in read("verdict",
            "SELECT chain, wallet, dormant_first_at, dormant_last_at FROM "
            f"wallet_verdicts WHERE dormant_first_at IS NOT NULL{s} LIMIT ?",
            a):
        out.append((r["chain"], r["wallet"], "verdict",
                    "the quality engine called it DORMANT (first "
                    f"{_day(r.get('dormant_first_at'))})",
                    r.get("dormant_last_at")))
    for r in read("cleanup",
            "SELECT chain, wallet, dormant_why, classified_at AS ts FROM "
            f"wallet_classes WHERE dormant=1{s} LIMIT ?", a):
        out.append((r["chain"], r["wallet"], "cleanup",
                    r.get("dormant_why") or "a cleanup run classed it dormant",
                    r.get("ts")))
    return out


@safe({})
def known_dormant(chain: str, wallets: list, *, limit: int = 5000) -> dict:
    """{wallet: why} for every wallet RayTrack has ever called dormant.

    Spec section 21: dormant wallets are permanent -- good or bad they stay,
    classified -- so anything that retires, deletes or deprioritises a
    wallet asks this first. ONE function, because the probation judge, the
    cleanup, retention and the history backfill all need the answer and two
    copies of "is this a dormant wallet" would drift (CLAUDE.md, "two
    places deciding one fact"). `dormant_population` reads the same
    evidence (`_dormant_evidence`) for the whole store.

    Generous on purpose: wrongly keeping a wallet costs a row; wrongly
    retiring a dormant one breaks the rule.
    """
    addrs = sorted({norm_address(chain, w) for w in wallets or [] if w})
    if not addrs:
        return {}
    found: dict = {}
    for i in range(0, len(addrs), 500):
        for ch, w, src, why, _ts in _dormant_evidence(
                chain, addrs[i:i + 500], int(limit)):
            found.setdefault(w, {})[src] = found.get(w, {}).get(src) or why
    return {w: next(by[s] for s in DORMANT_SOURCES if s in by)
            for w, by in found.items()}


def dormant_among(chain: str, wallets: list, *,
                  limit: int = 5000) -> set | None:
    """The dormant subset of `wallets` (normalised), or None when ANY
    evidence source could not be read.

    For callers about to DELETE or RETIRE: `known_dormant` answers {} on a
    failed read, and a failed read is not a finding that nobody is dormant
    -- on None the caller keeps everything it asked about. Same evidence
    as `known_dormant`."""
    try:
        addrs = sorted({norm_address(chain, w) for w in wallets or [] if w})
        failed: list = []
        out: set = set()
        for i in range(0, len(addrs), 500):
            out |= {w for _ch, w, *_ in _dormant_evidence(
                chain, addrs[i:i + 500], int(limit), failed)}
        return None if failed else out
    except Exception:                                        # noqa: BLE001
        return None


@safe({})
def dormant_population(chain: str | None = None, *,
                       limit: int = DORMANT_POPULATION_MAX,
                       failed: list | None = None) -> dict:
    """{(chain, wallet): {"why": [..], "sources": [..], "last_ts"}} -- every
    wallet RayTrack has ever called dormant, on every chain (or one), from
    the same evidence as `known_dormant`.

    `why` holds one line per source, in DORMANT_SOURCES order; `last_ts` is
    the newest timestamp any source carries (None when none does). Each
    source is capped at `limit` rows, far above production's size. A
    source that could not be read is appended to `failed` when given -- a
    failed read is not an empty one."""
    out: dict = {}
    for ch, w, src, why, ts in _dormant_evidence(
            (chain or "").lower() or None, None, int(limit), failed):
        if not ch or not w:
            continue
        d = out.setdefault((ch, w), {"why": {}, "last_ts": None})
        d["why"].setdefault(src, why)
        if ts:
            d["last_ts"] = max(int(ts), d["last_ts"] or 0)
    for d in out.values():
        by = d.pop("why")
        d["sources"] = [s for s in DORMANT_SOURCES if s in by]
        d["why"] = [by[s] for s in d["sources"]]
    return out


@safe(0)
def rebuild_rollups(limit: int = 5000) -> int:
    """Recompute every wallet's counters from the observations themselves.

    The repair path. The rollups are a cache, and a cache that cannot be
    rebuilt from the thing it caches is a second source of truth wearing a
    performance argument.
    """
    rows = engine.query(
        "SELECT DISTINCT chain, wallet FROM wallet_observations LIMIT ?",
        (limit,)) or []
    n = 0
    for r in rows:
        if refresh_rollups(r["chain"], r["wallet"]) is not None:
            n += 1
    return n


# ---------------------------------------------------------------- reading

@safe([])
def observations(chain: str, wallet: str, limit: int = 100,
                 offset: int = 0) -> list:
    """Everything we ever saw this wallet do, newest first."""
    return engine.query(
        "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
        "ORDER BY observed_at DESC, id DESC LIMIT ? OFFSET ?",
        (chain, norm_address(chain, wallet), limit, offset)) or []


@safe([])
def discovery_trail(chain: str, wallet: str, limit: int = 50) -> list:
    """Which tokens taught us about this wallet, and what they said.

    One row per token rather than per sighting: the question is "where did this
    come from", and a wallet seen forty times on one token has one origin, not
    forty.
    """
    return engine.query(
        "SELECT token, MAX(symbol) AS symbol, MIN(observed_at) AS first_seen, "
        "MAX(observed_at) AS last_seen, COUNT(*) AS sightings, "
        "MAX(signal_score) AS best_signal, "
        "MAX(source) AS source, MAX(alert_type) AS alert_type "
        "FROM wallet_observations WHERE chain=? AND wallet=? AND token IS NOT NULL "
        "GROUP BY token ORDER BY MAX(observed_at) DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit)) or []


@safe([])
def wallets_for_token(chain: str, token: str, limit: int = 500,
                      offset: int = 0) -> list:
    """Every wallet this token taught us about.

    Reads observations, not the watch. A token unwatched last month still
    answers this, which is the point of the whole module.
    """
    return engine.query(
        "SELECT wallet, COUNT(*) AS sightings, MIN(observed_at) AS first_seen, "
        "MAX(observed_at) AS last_seen, MAX(signal_score) AS best_signal, "
        "AVG(signal_score) AS avg_signal, SUM(buy_usd) AS bought_usd, "
        "MAX(worth_usd) AS worth_usd, "
        "COUNT(DISTINCT alert_id) AS alerts "
        "FROM wallet_observations WHERE chain=? AND token=? "
        "GROUP BY wallet ORDER BY MAX(signal_score) DESC NULLS LAST, "
        "MAX(observed_at) DESC LIMIT ? OFFSET ?",
        (chain, norm_address(chain, token), limit, offset)) or []


@safe(None)
def count_wallets_for_token(chain: str, token: str) -> int | None:
    """How many DISTINCT wallets this token has taught us about.

    The paged read above answers "the first N"; this answers "how many
    there are". The panel printed the length of the page it had been
    given as the token's wallet count, so a token with 900 observed
    wallets read "300 of 300" forever -- a page-size constant doing duty
    as a metric, which is the same fault the user page's scan and watch
    KPIs had. None, never 0, when the read fails: no wallets and no
    answer are different sentences.
    """
    return engine.scalar(
        "SELECT COUNT(*) AS n FROM (SELECT wallet FROM wallet_observations "
        "WHERE chain=? AND token=? GROUP BY wallet) x",
        (chain, norm_address(chain, token)), default=None)


@safe([])
def recent(limit: int = 50, since_ts: int | None = None,
           source: str | None = None) -> list:
    """The live discovery feed: newest sightings across every wallet."""
    sql = "SELECT * FROM wallet_observations WHERE 1=1"
    args: list = []
    if since_ts:
        sql += " AND observed_at >= ?"
        args.append(since_ts)
    if source:
        sql += " AND source = ?"
        args.append(source)
    sql += " ORDER BY observed_at DESC, id DESC LIMIT ?"
    args.append(limit)
    return engine.query(sql, tuple(args)) or []


# ---------------------------------------------------------------- status

@safe(None)
def status_of(chain: str, wallet: str) -> dict:
    """Where this wallet stands. Never None -- an unrecorded wallet is
    OBSERVED, and making the caller handle a missing row is how half of them
    end up printing "unknown" at somebody."""
    addr = norm_address(chain, wallet)
    row = engine.one(
        "SELECT * FROM wallet_status WHERE chain=? AND wallet=?", (chain, addr))
    if not row:
        return {"chain": chain, "wallet": addr, "status": DEFAULT_STATUS,
                "changed_at": None, "changed_by": None, "reason": None,
                "default": True}
    out = dict(row)
    out["default"] = False
    # A snooze that has run out is not a snooze. Reporting it as one would have
    # a wallet sitting in a queue nobody looks at because it was hidden for a
    # day three weeks ago.
    if _snooze_ran_out(out):
        out["status"] = "OBSERVED"
        out["snooze_expired"] = True
    return out


def _snooze_ran_out(row: dict) -> bool:
    return (row.get("status") == "SNOOZED"
            and (row.get("snoozed_until") or 0) < _now())


@safe({})
def statuses_of(chain: str, wallets) -> dict:
    """`status_of` for many wallets in ONE query: {wallet: status}.

    The Candidates page's Tracked tab asked `status_of` once per tracked
    address with no `wallets` row -- an N+1 on a list the owner keeps
    growing. Same rules as the single read: no row is OBSERVED, and a
    snooze that has run out is not a snooze.
    """
    addrs = sorted({norm_address(chain, w) for w in (wallets or []) if w})
    out = {a: DEFAULT_STATUS for a in addrs}
    for i in range(0, len(addrs), 500):
        part = addrs[i:i + 500]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                "SELECT wallet, status, snoozed_until FROM wallet_status "
                f"WHERE chain=? AND wallet IN ({marks})",
                (chain, *part)) or []:
            out[r["wallet"]] = ("OBSERVED" if _snooze_ran_out(r)
                                else r.get("status") or DEFAULT_STATUS)
    return out


@safe(None)
def set_status(chain: str, wallet: str, status: str, *, reason: str | None = None,
               notes: str | None = None, by: str | None = None,
               snoozed_until: int | None = None, evidence=None) -> dict | None:
    """Move a wallet, and keep the fact that it moved.

    The event row is the valuable half. "Why was this promoted" is asked months
    later, and the answer is the feedback any future ranking would be trained
    against -- so it is written even when the status did not change, because
    somebody re-affirming a decision is also evidence.
    """
    if status not in STATUSES:
        return None
    addr = norm_address(chain, wallet)
    was = status_of(chain, wallet) or {}
    ts = _now()

    engine.execute(
        "INSERT INTO wallet_status(chain,wallet,status,reason,notes,changed_at,"
        "changed_by,snoozed_until) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet) DO UPDATE SET status=excluded.status, "
        "reason=excluded.reason, notes=excluded.notes, "
        "changed_at=excluded.changed_at, changed_by=excluded.changed_by, "
        "snoozed_until=excluded.snoozed_until",
        (chain, addr, status, reason, notes, ts, by, snoozed_until), write=True)

    engine.execute(
        "INSERT INTO wallet_status_events(chain,wallet,from_status,to_status,"
        "reason,notes,evidence,changed_at,changed_by) VALUES(?,?,?,?,?,?,?,?,?)",
        (chain, addr, was.get("status"), status, reason, notes,
         engine.encode(evidence), ts, by), write=True)

    # A wallet has to exist to have a status. It normally will -- status is
    # reached from a dossier -- but a promotion by address from the API is a
    # real path and must not silently write a status nothing can join to.
    _touch_registry(chain, addr, ts)
    return status_of(chain, wallet)


@safe([])
def status_history(chain: str, wallet: str, limit: int = 50) -> list:
    return engine.query(
        "SELECT * FROM wallet_status_events WHERE chain=? AND wallet=? "
        "ORDER BY changed_at DESC, id DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit)) or []


@safe({})
def status_counts() -> dict:
    """How many wallets sit in each state, for the dashboard's tabs.

    OBSERVED is counted as "every wallet minus the ones with another status",
    because the default is not written and counting rows would report zero
    observed wallets on a bot that has seen thousands.
    """
    rows = engine.query(
        "SELECT status, COUNT(*) AS n FROM wallet_status GROUP BY status") or []
    out = {r["status"]: r["n"] for r in rows}
    total = engine.one("SELECT COUNT(*) AS n FROM wallets")
    explicit = sum(out.values())
    out["OBSERVED"] = max(0, (total or {}).get("n", 0) - explicit) + out.get("OBSERVED", 0)
    return out


# ---------------------------------------------------------------- watchers

@safe(None)
def add_watcher(chain: str, wallet: str, *, reason: str | None = None,
                by: str | None = None, config=None, chat_id=None) -> dict | None:
    """Promote a wallet into the watcher registry.

    UNIQUE (chain, wallet) does the idempotency, the same way `tracking` does
    it: two dashboard tabs both pressing Promote update one row rather than
    creating a second that would double every future check. The constraint
    guarantees it, rather than the verb -- there are two front ends and only
    one of them can be checked by reading a file.
    """
    addr = norm_address(chain, wallet)
    engine.execute(
        "INSERT INTO wallet_watchers(chain,wallet,status,added_at,added_by,"
        "reason,config,chat_id,enabled) VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet) DO UPDATE SET status='active', "
        "reason=COALESCE(excluded.reason, wallet_watchers.reason), "
        "config=COALESCE(excluded.config, wallet_watchers.config), "
        "enabled=1",
        (chain, addr, "active", _now(), by, reason, engine.encode(config),
         chat_id, 1), write=True)
    set_status(chain, addr, "WATCHER", reason=reason, by=by)
    return get_watcher(chain, addr)


@safe(None)
def get_watcher(chain: str, wallet: str) -> dict | None:
    return engine.one("SELECT * FROM wallet_watchers WHERE chain=? AND wallet=?",
                      (chain, norm_address(chain, wallet)))


@safe([])
def watchers(status: str | None = "active", limit: int = 500,
             chain: str | None = None) -> list:
    sql = "SELECT * FROM wallet_watchers"
    where, args = [], []
    if status:
        where.append("status=?")
        args.append(status)
    if chain:
        where.append("chain=?")
        args.append(chain)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY added_at DESC LIMIT ?"
    args.append(limit)
    return engine.query(sql, tuple(args)) or []


@safe(None)
def set_watcher_status(chain: str, wallet: str, status: str,
                       by: str | None = None) -> dict | None:
    """Pause, resume or remove a watcher.

    Removing sets a status; it does not DELETE. A watcher that was removed is
    itself a fact worth keeping -- "we watched this and stopped" is an answer,
    and a deleted row gives "we never watched it", which is a different and
    false one.
    """
    addr = norm_address(chain, wallet)
    engine.execute(
        "UPDATE wallet_watchers SET status=?, enabled=? WHERE chain=? AND wallet=?",
        (status, 1 if status == "active" else 0, chain, addr), write=True)
    if status != "active":
        set_status(chain, addr, "REVIEWED", reason=f"watcher {status}", by=by)
    return get_watcher(chain, addr)


# ---------------------------------------------------------------- labels

@safe(None)
def label_observation(chain: str, wallet: str, verdict: str, *,
                      alert_id: int | None = None,
                      observation_id: int | None = None,
                      reason: str | None = None, by: str | None = None):
    """A human's verdict on something the bot claimed.

    Kept, not acted on. This is the training feedback for a ranking that does
    not exist yet, and the reason it is stored now is that it cannot be
    collected retroactively -- nobody remembers in March whether January's
    dormant call was right.
    """
    if verdict not in ("VALID", "FALSE_POSITIVE", "UNKNOWN"):
        return None
    return engine.returning_id(
        "INSERT INTO observation_labels(chain,wallet,alert_id,observation_id,"
        "verdict,reason,labelled_at,labelled_by) VALUES(?,?,?,?,?,?,?,?)",
        (chain, norm_address(chain, wallet), alert_id, observation_id, verdict,
         reason, _now(), by))


@safe([])
def labels_for_wallet(chain: str, wallet: str, limit: int = 50) -> list:
    return engine.query(
        "SELECT * FROM observation_labels WHERE chain=? AND wallet=? "
        "ORDER BY labelled_at DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit)) or []


@safe({})
def health() -> dict:
    """What the permanent record actually holds, for /health."""
    def n(sql, args=()):
        row = engine.one(sql, args)
        return (row or {}).get("n", 0)
    return {
        "observations": n("SELECT COUNT(*) AS n FROM wallet_observations"),
        "wallets_observed": n("SELECT COUNT(DISTINCT wallet) AS n "
                              "FROM wallet_observations"),
        "tokens_observed": n("SELECT COUNT(DISTINCT token) AS n "
                             "FROM wallet_observations WHERE token IS NOT NULL"),
        "watchers": n("SELECT COUNT(*) AS n FROM wallet_watchers "
                      "WHERE status='active'"),
        "labels": n("SELECT COUNT(*) AS n FROM observation_labels"),
        "by_status": status_counts(),
    }
