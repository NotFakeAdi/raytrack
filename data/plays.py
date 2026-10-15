"""Top Traders from Plays: the ONE writer of `wallet_plays`.

A play is a token a wallet was found on BECAUSE of how it did there -- a
/toptraders candidate with its whole record on that token, or one of a
winner's first buyers with its entry. One row per (chain, wallet, token,
source), upserted, so re-walking a token updates its rows rather than adding
a second set, and "which wallets did this on several plays" is one GROUP BY
instead of a crawl through run JSON.

Two callers, both through `record`: `services/top_traders.adopt` (role
`trader`) and `services/wallet_import.excavate_winner` (role `early_buyer`).
The one-time backfill of older runs (`services/plays.backfill_once`) writes
through it too.

UNKNOWN IS NOT ZERO. An early buyer's P&L on the winner was never priced, so
its realised and return columns are NULL; a trader whose return could not be
taken over a priced cost has a NULL return. `COALESCE(excluded.x, x)` on
every optional column, so a later read that knows less cannot blank what an
earlier one measured. `strong` is the newest measurement's, never sticky.

Nothing here is awaited by anything that decides an alert, and every writer
is wrapped: a failed write returns its default.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

#: The sources a play can come from -- the registry's own names.
TOP_TRADERS = "TOP_TRADERS"
WINNER_EXCAVATION = "WINNER_EXCAVATION"
SOURCES = (TOP_TRADERS, WINNER_EXCAVATION)
#: What the wallet did on the play.
TRADER, EARLY_BUYER = "trader", "early_buyer"
ROLES = (TRADER, EARLY_BUYER)

#: The measured columns a caller may pass, in table order. Each is NULL
#: unless the caller has it; nothing is defaulted.
FIELDS = ("rank", "entry_rank", "entry_ts", "exit_ts", "avg_entry_usd",
          "avg_exit_usd", "entry_vs_low", "exit_capture", "invested_usd",
          "realised_usd", "return_pct", "hold_seconds", "still_holding",
          "consistency", "trades", "confidence")

#: The rank's P&L beside realised (the 2026-10-10 report): the open bag at
#: the walk's price, realised + that, and which halves the total holds.
#: NEWEST WALK'S, NEVER COALESCED -- like `strong`. Unrealised is a mark at
#: one moment: a wallet that has since sold out has none, and keeping the
#: old mark beside a "realised" basis would print a paper gain on a bag
#: that is gone.
MARKED = ("unrealised_usd", "total_usd", "pnl_basis")

#: The halves a total is BUILT FROM (the review): a row carrying a total
#: takes its realised and return from the same walk, never COALESCEd. A
#: later walk that could not price an earlier sale wrote realised NULL,
#: unrealised $80, total $80 -- and the old realised $100 stayed beside
#: them: parts that no longer add up to the total, from two walks. A row
#: with no total (an early buy, an older caller) keeps the COALESCE.
WITH_TOTAL = ("realised_usd", "return_pct")

_COLS = ("chain", "wallet", "token", "source", "role", "symbol", "run_id",
         *FIELDS, *MARKED, "strong", "evidence", "found_at", "updated_at")

_HAS_TOTAL = ("(excluded.pnl_basis IS NOT NULL "
              "OR excluded.total_usd IS NOT NULL)")

_SQL = (
    f"INSERT INTO wallet_plays({','.join(_COLS)}) "
    f"VALUES({','.join('?' for _ in _COLS)}) "
    "ON CONFLICT (chain, wallet, token, source) DO UPDATE SET "
    "role=excluded.role, "
    + ", ".join(f"{c}=COALESCE(excluded.{c}, wallet_plays.{c})"
                for c in ("symbol", "run_id", *FIELDS, "evidence")
                if c not in WITH_TOTAL)
    + "".join(f", {c}=CASE WHEN {_HAS_TOTAL} THEN excluded.{c} "
              f"ELSE COALESCE(excluded.{c}, wallet_plays.{c}) END"
              for c in WITH_TOTAL)
    + "".join(f", {c}=excluded.{c}" for c in MARKED)
    + ", strong=excluded.strong, updated_at=excluded.updated_at")


def _bool(v):
    return None if v is None else (1 if v else 0)


@safe(0)
def record(chain: str, token: str, source: str, rows: list, *,
           role: str, symbol: str | None = None, run_id: int | None = None,
           now: int | None = None) -> int:
    """Upsert one play per row. Returns how many rows were written.

    Each row is a dict with `wallet` and any of FIELDS and MARKED, plus
    `strong` and `evidence` (a dict). A row without a wallet is skipped, never stored
    under an empty key.
    """
    ch = (chain or "").strip().lower()
    # Checked against the token by the one helper: a play of an 0x token
    # filed under Solana is the duplicate the owner saw on 2026-10-15.
    if ch:
        from audit.chains import chain_for
        ch = chain_for(token, ch)
    tok = norm_address(ch, token or "")
    if not ch or not tok or source not in SOURCES or role not in ROLES:
        return 0
    t = int(now or time.time())
    out = []
    for r in rows or []:
        w = norm_address(ch, (r or {}).get("wallet") or "")
        if not w:
            continue
        vals = []
        for f in FIELDS:
            v = r.get(f)
            vals.append(_bool(v) if f == "still_holding" else v)
        vals += [r.get(f) for f in MARKED]
        ev = r.get("evidence")
        out.append((ch, w, tok, source, role, r.get("symbol") or symbol,
                    r.get("run_id") or run_id, *vals,
                    1 if r.get("strong") else 0,
                    engine.encode(ev) if ev else None, t, t))
    for i in range(0, len(out), 200):
        engine.executemany(_SQL, out[i:i + 200])
    return len(out)


@safe(0)
def retire_marks(chain: str, token: str, source: str, keep: list, *,
                 role: str, run_id: int | None = None,
                 now: int | None = None) -> int:
    """A finished walk of `token` did not rank these plays' wallets: their
    open bag's mark is from an EARLIER walk, so it is retired rather than
    left standing as the current figure (the review: a holder ranked +$500
    unrealised kept it after the token rugged and 30 wallets passed it, and
    From Plays sorted that dead paper gain to the top). unrealised -> NULL,
    total -> the realised it still has (basis "realised"), or NULL with
    none; the evidence says why. Realised stays: an exit does not decay.
    `updated_at` is left alone -- a retirement is not a new measurement,
    and All wallets picks a wallet's newest play by it. Returns how many."""
    ch = (chain or "").strip().lower()
    tok = norm_address(ch, token or "")
    if not ch or not tok or source not in SOURCES or role not in ROLES:
        return 0
    kept = {norm_address(ch, w) for w in keep or [] if w}
    t = int(now or time.time())
    out = []
    for r in engine.query(
            "SELECT id, wallet, realised_usd, evidence FROM wallet_plays "
            "WHERE chain=? AND token=? AND source=? AND role=? "
            "AND unrealised_usd IS NOT NULL", (ch, tok, source, role)) or []:
        if r["wallet"] in kept:
            continue
        ev = engine.decode(r.get("evidence"))
        ev = dict(ev) if isinstance(ev, dict) else {}
        for k in ("mark_usd", "mark_ts"):
            ev.pop(k, None)
        ev["unrealised_why"] = (
            "a later walk of the token"
            + (f" (#{run_id})" if run_id else "")
            + " did not rank it: the open bag's old mark is retired, not "
              "carried as current")
        ev["mark_retired_at"] = t
        rl = r.get("realised_usd")
        out.append((rl, "realised" if rl is not None else None,
                    engine.encode(ev), r["id"]))
    for i in range(0, len(out), 200):
        engine.executemany(
            "UPDATE wallet_plays SET unrealised_usd=NULL, total_usd=?, "
            "pnl_basis=?, evidence=? WHERE id=?", out[i:i + 200])
    return len(out)


#: The schema_meta key the one-time backfill stamps when it has finished.
BACKFILL_KEY = "backfill_wallet_plays_v1"


@safe(False)
def backfilled() -> bool:
    return bool(engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                              (BACKFILL_KEY,), default=None))


@safe(False)
def mark_backfilled(value: str) -> bool:
    return engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (BACKFILL_KEY, value, int(time.time())), write=True)


@safe(0)
def mark_proposed(chain: str, wallet: str, tokens: list,
                  now: int | None = None) -> int:
    """Stamp the plays a candidate proposal was made from, so the same play
    never proposes the same wallet twice -- a rejected wallet comes back only
    on a NEW strong play, never on the evidence somebody already turned
    down."""
    ch = (chain or "").strip().lower()
    w = norm_address(ch, wallet or "")
    toks = [norm_address(ch, t) for t in tokens or [] if t]
    if not w or not toks:
        return 0
    marks = ",".join("?" for _ in toks)
    return engine.affected(
        f"UPDATE wallet_plays SET proposed_at=? WHERE chain=? AND wallet=? "
        f"AND source=? AND token IN ({marks}) AND proposed_at IS NULL",
        (int(now or time.time()), ch, w, TOP_TRADERS, *toks))
