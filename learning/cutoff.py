"""The one gate every point-in-time read goes through.

The no-lookahead rule is not a convention here and it is not a code review
item. It is a query builder: a feature builder never writes its own time
clause, so it cannot forget one, and it cannot read a table that has no
honest answer to "what did this say at T0?" because the registry below
refuses.

Three ways a dataset leaks, all of them invisible in the output:

  1. **A missing bound.** A feature that counts a wallet's trades without a
     cutoff counts the trades it made after the alert. The model then knows
     the future and scores beautifully, and nothing about the number looks
     wrong.
  2. **A mutated row.** `wallet_profiles`, `wallets.worth_usd` and `positions`
     are upserted in place: they hold TODAY's answer under a column named as
     though it were a fact. There is no bound that makes them historical, so
     they are refused outright rather than bounded and trusted.
  3. **The wrong clock.** A row backfilled last week carries a chain time from
     March. Bounding it on chain time says the bot knew it in March. It did
     not. `KNOWLEDGE` bounds on when the row was STORED, which is the only
     world a live model could have been reading.

What this module cannot do is make a missing history exist. Where the bound
leaves too little behind, the answer is a data state, never a zero.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from data import engine
from . import contract as c


class Leakage(Exception):
    """A read that could see past its own cutoff. Never caught quietly."""


@dataclass(frozen=True)
class Source:
    """How one table answers "as of when?", and whether it can at all.

    `chain_col` is when the world did it. `knowledge_col` is when this bot
    stored it. `refuse` marks a table with no honest as-of answer; `mutable`
    marks one whose rows are rewritten in place, so a bound on it is
    conservative rather than exact and every read of it is PARTIAL.
    """
    chain_col: str | None = None
    knowledge_col: str | None = None
    # A row whose knowledge column is NULL cannot be placed in time. Dropping
    # it is correct and silently dropping it is not, so the reader always
    # gets the count.
    knowledge_nullable: bool = False
    mutable: bool = False
    refuse: str = ""
    note: str = ""


# Every table this layer is allowed to read, and the ones it is not.
#
# Adding a table here is the only way to make it readable, which is the
# point: a new feature builder that reaches for `wallets` gets an exception
# with a sentence explaining why, rather than a number.
SOURCES: dict[str, Source] = {
    "trades": Source(
        chain_col="ts", knowledge_col="observed_ts", knowledge_nullable=True,
        note="rows written before .208 have no observation time. In the "
             "KNOWLEDGE world they are UNKNOWN and excluded, and the count "
             "of excluded rows travels with the answer"),
    "funding_edges": Source(
        chain_col="ts", knowledge_col="first_observed",
        knowledge_nullable=True,
        note="`first_observed` arrived in .212 and is written once per hop, "
             "never moved. Edges written before it have NULL there and are "
             "excluded from the KNOWLEDGE world rather than dated from "
             "chain time -- a backfilled edge would otherwise look like "
             "something the bot knew when the transfer happened"),
    "autonomous_events": Source(chain_col="ts", knowledge_col="observed_at"),
    # A scan IS an observation this bot made: the two clocks are the same
    # stamp, because there is no sense in which the scan happened on chain
    # earlier than the bot ran it. `finished_at` rather than `started_at`,
    # since everything the scan learned it had learned by the time it ended.
    "discovery_runs": Source(chain_col="finished_at",
                             knowledge_col="finished_at",
                             knowledge_nullable=True,
                             note="a run still in flight has no finish "
                                  "stamp and cannot be placed in time; it "
                                  "is excluded rather than dated from its "
                                  "start"),
    "discovery_wallets": Source(chain_col="observed_at",
                                knowledge_col="observed_at",
                                knowledge_nullable=True,
                                note="the scan's own verdict on one wallet, "
                                     "stamped when it was reached"),
    # v31 gave these two an observation stamp. Rows written before it have
    # NULL there and stay refused for the KNOWLEDGE world rather than being
    # dated from a column that means something else.
    "scan_assessments": Source(chain_col="reference_ts",
                               knowledge_col="reference_ts",
                               note="frozen at the scan it describes"),
    "deployments": Source(
        chain_col="deployed_at", knowledge_col="detected_at",
        knowledge_nullable=True,
        note="deployed_at is the chain; detected_at is when this bot found "
             "it, which for an old token can be months later"),
    "prices": Source(
        chain_col="ts", knowledge_col="ts",
        note="a price row IS a reading this bot took, so the two clocks are "
             "the same stamp"),
    "token_performance_snapshots": Source(chain_col="ts", knowledge_col="ts"),
    "alerts": Source(chain_col="triggered_at", knowledge_col="triggered_at"),
    "alert_intel": Source(
        chain_col="computed_at", knowledge_col="computed_at",
        note="the one table in this repo built to be frozen at the moment it "
             "describes. Its schema forbids a column naming a future fact"),
    "wallet_observations": Source(chain_col="observed_at",
                                  knowledge_col="observed_at"),
    "autonomous_investigations": Source(chain_col="created_at",
                                        knowledge_col="created_at"),
    "autonomous_checkpoints": Source(chain_col="ts", knowledge_col="ts"),
    "wallet_relationships": Source(
        chain_col="first_observed", knowledge_col="first_observed",
        knowledge_nullable=True, mutable=True,
        note="bounded on `first_observed` since .212, which is written once "
             "and never moved -- `updated_at` says when the row was last "
             "touched, so a link drawn in March and refreshed today read as "
             "a link from today. Rows written before .212 have NULL and are "
             "excluded. Still PARTIAL: the row itself is upserted, so its "
             "SCORE is today's answer even where its date is not"),
    "wallet_clusters": Source(
        chain_col="created_at", knowledge_col="created_at", mutable=True,
        note="the row is a snapshot and `updated_at` moves; created_at is "
             "the only stamp that does not"),

    # ---- refused, with the reason a reader will need ----
    "wallets": Source(refuse=(
        "every column is upserted in place, so `worth_usd` and "
        "`discovery_value` are today's answer under a historical-sounding "
        "name")),
    "wallet_profiles": Source(refuse=(
        "the profile is recomputed and overwritten; `computed_at` says when "
        "it was last rebuilt, not when it was true")),
    "positions": Source(refuse=(
        "upserted as trades arrive, so a position row describes the bag NOW. "
        "Replay the trades through intel/positions.py instead -- that is "
        "point-in-time by construction")),
    # Readable from .211 onward and not before. The row carried no timestamp
    # of any kind until v31 added one, so every membership written earlier is
    # NULL here -- excluded rather than dated from the cluster's own
    # `created_at`, which says when the GROUP was first seen and not when
    # this wallet joined it. The answer improves going forward and is never
    # backfilled.
    "cluster_members": Source(
        chain_col="observed_at", knowledge_col="observed_at",
        knowledge_nullable=True,
        note="membership written before .211 has no stamp and cannot be "
             "placed in time; it is excluded, and the count of excluded "
             "rows travels with the answer"),
    "alert_performance": Source(refuse=(
        "this is the OUTCOME ledger. A feature that reads it is reading the "
        "answer")),
    "wallet_scores": Source(refuse=(
        "scores are computed from alert outcomes, so they carry the future "
        "of every alert the wallet appears in")),
    "token_performance": Source(refuse=(
        "aggregated outcomes, overwritten in place")),
}


@dataclass
class Read:
    """Rows, plus what had to be given up to bound them honestly."""
    rows: list = field(default_factory=list)
    state: str = c.AVAILABLE
    dropped_unplaceable: int = 0
    why: str = ""

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self):
        return iter(self.rows)


@dataclass(frozen=True)
class Cutoff:
    """T0, and the world it is measured in. Immutable on purpose.

    A cutoff that a builder could widen mid-way is a cutoff that means
    nothing, so this is frozen and every read derives from it.
    """
    as_of: int
    world: str = c.DEFAULT_WORLD

    def __post_init__(self):
        if self.world not in c.AS_OF_WORLDS:
            raise Leakage(f"{self.world!r} is not a world this layer knows; "
                          f"expected one of {c.AS_OF_WORLDS}")
        if int(self.as_of) <= 0:
            raise Leakage("a cutoff of zero bounds nothing at all")

    # ------------------------------------------------------------ reading --

    def source(self, table: str) -> Source:
        got = SOURCES.get(table)
        if got is None:
            raise Leakage(
                f"{table!r} is not registered in learning/cutoff.py, so "
                f"nothing knows which of its columns is a time. Register it "
                f"with the two clocks, or refuse it with the reason.")
        if got.refuse:
            raise Leakage(f"{table!r} cannot answer a point-in-time "
                          f"question: {got.refuse}")
        return got

    def _bound(self, table: str) -> tuple[str, str, bool]:
        """(column, state, needs_not_null) for this table in this world."""
        src = self.source(table)
        if self.world == c.AS_OF_MARKET:
            col = src.chain_col
            if not col:
                raise Leakage(f"{table!r} has no chain time to bound on")
            return col, c.PARTIAL if src.mutable else c.AVAILABLE, False
        col = src.knowledge_col
        if not col:
            # No observation time was ever stored. Falling back to chain time
            # is the only thing left, and it OVERSTATES what the bot knew --
            # so the read says PARTIAL and the reason travels with it.
            return (src.chain_col or "", c.PARTIAL, False)
        return col, (c.PARTIAL if src.mutable else c.AVAILABLE), (
            src.knowledge_nullable)

    def rows(self, table: str, columns: str, *, where: str = "",
             params: tuple = (), order: str = "", limit: int = 1000,
             strictly_before: bool = False) -> Read:
        """Rows from one table, bounded at T0. The caller never writes a time.

        `strictly_before` asks for `< T0` rather than `<= T0`. It matters for
        the subject of the example itself: the trade that IS the observation
        must not be counted among the trades that preceded it, or every
        example arrives with its own answer folded into its history.
        """
        col, state, not_null = self._bound(table)
        if not col:
            raise Leakage(f"{table!r} has no usable time column in the "
                          f"{self.world} world")
        op = "<" if strictly_before else "<="
        clauses = [f"{col} {op} ?"]
        args: list = [int(self.as_of)]
        dropped = 0
        if not_null:
            clauses.append(f"{col} IS NOT NULL")
        if where:
            clauses.append(f"({where})")
            args.extend(params)
        sql = (f"SELECT {columns} FROM {table} WHERE "
               + " AND ".join(clauses)
               + (f" ORDER BY {order}" if order else "")
               + " LIMIT ?")
        args.append(int(limit))
        got = engine.query(sql, tuple(args)) or []

        if not_null:
            # Say how many rows could not be placed in time rather than
            # letting a shrinking universe pass for a quiet one.
            dropped = int(engine.scalar(
                f"SELECT COUNT(*) AS n FROM {table} WHERE {col} IS NULL"
                + (f" AND ({where})" if where else ""),
                tuple(params) if where else (), default=0) or 0)
            if dropped and not got:
                state = c.UNKNOWN
            elif dropped:
                state = c.PARTIAL

        src = SOURCES[table]
        return Read(rows=list(got), state=state, dropped_unplaceable=dropped,
                    why=src.note)

    def count(self, table: str, *, where: str = "", params: tuple = (),
              strictly_before: bool = False) -> tuple[int, str]:
        """(count, state). A count that could not be bounded is not a zero."""
        col, state, not_null = self._bound(table)
        if not col:
            return 0, c.UNKNOWN
        op = "<" if strictly_before else "<="
        clauses = [f"{col} {op} ?"]
        args: list = [int(self.as_of)]
        if not_null:
            clauses.append(f"{col} IS NOT NULL")
        if where:
            clauses.append(f"({where})")
            args.extend(params)
        got = engine.scalar(
            f"SELECT COUNT(*) AS n FROM {table} WHERE " + " AND ".join(clauses),
            tuple(args), default=None)
        if got is None:
            return 0, c.UNAVAILABLE
        return int(got), state

    def latest(self, table: str, columns: str, *, where: str = "",
               params: tuple = (), strictly_before: bool = False):
        """The newest row at or before T0, or None. Never the newest row."""
        col, _state, _nn = self._bound(table)
        got = self.rows(table, columns, where=where, params=params,
                        order=f"{col} DESC", limit=1,
                        strictly_before=strictly_before)
        return (got.rows[0] if got.rows else None), got.state

    # ----------------------------------------------------------- describing --

    def describe(self) -> dict:
        return {
            "as_of": int(self.as_of),
            "world": self.world,
            "world_means": c.AS_OF_MEANING[self.world],
            "refused_tables": sorted(
                t for t, s in SOURCES.items() if s.refuse),
            "mutable_tables": sorted(
                t for t, s in SOURCES.items() if s.mutable and not s.refuse),
        }


def forward(as_of: int, horizon_s: int, world: str = c.DEFAULT_WORLD) -> Cutoff:
    """A cutoff at T0 + h, for reading an OUTCOME.

    Deliberately the same object: the outcome engine is doing a bounded read
    too, and a second mechanism for "read up to a moment" is a second place
    to get it wrong. What keeps it from being a leak is WHERE it is used --
    outcomes are joined to an example after the features are frozen, never
    while they are being built.
    """
    return Cutoff(as_of=int(as_of) + int(horizon_s), world=world)


def refused_reason(table: str) -> str:
    """Why this table is not point-in-time readable. Empty if it is."""
    return (SOURCES.get(table) or Source()).refuse
