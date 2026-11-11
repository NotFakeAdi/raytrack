"""Each measured wallet's stored quality verdict, for the alert path to READ.

`services/wallet_quality.assess` decides what a wallet's record is worth, but
it needs the wallet's whole ledger book and horizons, and building those is a
replay of every trade the wallet has. That is exactly what the alert path must
never do (`intel.md`: "the alert path reads and never builds; a test counts
its queries"). So the wallet-alpha clock (`services/wallet_evaluator`) runs
`assess` off the alert path and stores the verdict here, one row per (chain,
wallet), and an alert costs ONE indexed read of this table for the wallets it
names (`for_alert`).

WHAT A ROW IS. One assessment, whole. The verdict fields are replaced
together on every refresh (`excluded.x`, not `COALESCE(excluded.x, x)`):
a row holding the trader quality of one assessment beside the realised PnL of
an older one would be a verdict nobody ever reached. A failed read never gets
here -- the evaluator writes only what `assess` returned over a book it read.
NOT replaced: `first_assessed_at` (when the wallet was first judged, for
the roster card's "newly judged" count -- the INSERT writes it, a
re-assessment leaves it) and the sticky dormancy marks (forward only; see
`put`).

WHEN IT IS REFRESHED (`stale`), and nothing else triggers it:
  * NEW EVIDENCE -- the wallet's recorded trades changed since the verdict
    (`evidence_marks`: trade count and newest trade time, one GROUP BY read);
    a backfill inserting OLDER trades moves the count even when it does not
    move the newest time;
  * TTL -- `TTL_SEC` after `assessed_at`. Some of a verdict moves with no new
    trade: dormancy is silence measured against the clock, signal quality
    moves as alert outcomes are graded, worth moves the size tier. A day is
    the wallet-alpha clock's own cadence;
  * VERSION -- `VERSION` differs, so a change to the quality rules re-assesses
    every wallet instead of leaving old verdicts in their old vocabulary.

BOUNDED: one row per wallet the evaluator measured, upserted -- it grows with
the wallet universe, never per event, so it needs no bound in
`data/retention.py`. Dormant wallets keep their row: a quiet wallet is
classified, never deleted or retired (section 21).
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

#: Bump when `services/wallet_quality`'s rules or this row's meaning change:
#: every stored verdict then reads as stale and is re-assessed.
#: 2: EXCEPTIONAL evidence, TOKEN_DEPENDENT, and the follow / lifetime /
#: recent-form / activity columns -- a version-1 row has none of them.
#: 3: CONSISTENT / PROVEN profitable-token share 50% / 55% -> 40% / 45%
#: (`wallet_quality.QUALITY_GATES`): a stored trader or lifetime quality
#: from version 2 may be a rung too low. The wave re-judges every reachable
#: verdict, SILENTLY (`wallet_roster.baseline`): a rules change is not news
#: about any wallet.
#: 4 (2026-10-25): the anti-lottery gate (realised > 0 and realised without
#: its best token >= $0 for CONSISTENT / PROVEN / EXCEPTIONAL) and the
#: SCALPER_FAST concern (a roster veto). Re-judged silently the same way; a
#: member that now fails is warned on the roster, never removed.
#: 5 (2026-11-04): the BOT_LIKE concern (owner: "eliminate all wallets
#: which have a bot behaviour"). A veto, and the one exception to permanent
#: membership: a member carrying it or SCALPER_FAST is removed by the bot
#: rule (`wallet_roster.remove_bot`). The wave takes roster members first.
#: 6 (2026-11-12): the owner's Good-wallet filters -- HIGH_FREQUENCY (bot
#: pace), SMALL_APES, OPEN_LOSSES and EMPTY_WALLET (`wallet_quality.
#: filter_concerns`), each a veto that removes a member by its rule
#: (`wallet_roster.remove_by_rule`). Re-judged silently, members first.
VERSION = 6

#: A verdict older than this is re-assessed even with no new trade.
TTL_SEC = 86400

#: The columns `for_alert` returns -- the card's whole need, nothing more.
ALERT_COLUMNS = ("wallet", "evidence_state", "trader_quality",
                 "signal_quality", "data_confidence", "characteristics",
                 "concerns", "behaviour", "why", "realised_usd",
                 "realised_state", "graded_positions", "coverage_mode",
                 "history_complete", "assessed_at", "quality_version",
                 "follow_state", "follow_basis", "follow_why",
                 "lifetime_quality", "recent_form", "activity_state",
                 "first_assessed_at", "win_rate_pct", "win_rate_90d_pct",
                 "graded_90d",
                 # The cold-form brake (`wallet_quality.cold_form`): the
                 # home confluence leaves a cold wallet out and its tracked
                 # buy card says so.
                 "cold_14d", "form_14d_graded", "form_14d_win_pct",
                 "form_14d_realised_usd",
                 # The good roster's quiet route reads it: a wallet DORMANT
                 # inside the form's window keeps an unread 90 days silent.
                 "dormant_last_at")

#: Addresses per IN-list. An alert names one wallet (a cluster a handful),
#: so this only bounds a caller handing over a whole pass.
_CHUNK = 200


def _addrs(chain: str, wallets) -> list:
    return list(dict.fromkeys(norm_address(chain, w) for w in (wallets or [])
                              if w))


def _decode_list(raw) -> list:
    got = engine.decode(raw) if isinstance(raw, str) else raw
    return [str(x) for x in (got or []) if x] if isinstance(got, list) else []


def why_line(q: dict) -> str | None:
    """The short reason a verdict stands, from `assess`'s own bullets.

    The first three `why_notable` bullets -- checkable figures (closed
    positions, profit factor, profitable tokens), never an adjective. None
    when the record holds no positive evidence: an empty reason is not
    printed as one.
    """
    bits = [str(b) for b in (q.get("why_notable") or []) if b][:3]
    return "; ".join(bits) or None


#: A stored follow reason is one line; the card prints it beside a verdict.
FOLLOW_WHY_MAX = 200


def follow_line(q: dict) -> str | None:
    """The FIRST reason of the follow verdict, whole sentences only.

    The first bullet is the deciding one (`follow_verdict` lists the deciding
    reason first); the rest are on the wallet page. Over FOLLOW_WHY_MAX the
    bullet is dropped rather than cut mid-word -- a stored half-sentence is
    a claim nobody made. None when there is no reason to give."""
    why = [str(w) for w in ((q.get("follow") or {}).get("why") or []) if w]
    if not why or len(why[0]) > FOLLOW_WHY_MAX:
        return None
    return why[0]


@safe(False)
def put(chain: str, wallet: str, q: dict, *, evidence_mark: str | None,
        realised_usd: float | None = None, realised_state: str | None = None,
        graded_positions: int | None = None, coverage: dict | None = None,
        win_rate_pct: float | None = None,
        win_rate_90d_pct: float | None = None,
        graded_90d: int | None = None,
        form_14d: dict | None = None,
        now: int | None = None) -> bool:
    """Store one wallet's verdict, replacing the previous one whole --
    except two kinds of column a refresh never blanks:

    * the sticky dormancy marks, which only ever move forward.
      `dormant_first_at` / `dormant_last_at` (the 2026-10-11 brief: dormant
      wallets are kept for good). The DORMANT characteristic goes the
      moment a wallet trades again, and it was the only place a
      quality-engine-only dormant wallet was recorded, so the next
      assessment silently took away every protection
      `registry.known_dormant` gives -- retirement, cleanup, plays pruning,
      the deep history read;
    * `first_assessed_at`, which only the INSERT writes: a re-assessment
      (new evidence, the TTL, a VERSION wave) never moves when the wallet
      was first judged, and a row from before the column stays NULL
      (unknown), never "first judged now"."""
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    cov = coverage or {}
    t = int(now or time.time())
    follow = q.get("follow") or {}
    dormant_at = t if "DORMANT" in (q.get("characteristics") or []) else None

    def _num(v, cast):
        return None if v is None else cast(v)
    f14 = form_14d or {}
    cold = f14.get("cold")
    return engine.execute(
        "INSERT INTO wallet_verdicts(chain,wallet,evidence_state,"
        "trader_quality,signal_quality,data_confidence,characteristics,"
        "concerns,behaviour,why,realised_usd,realised_state,graded_positions,"
        "coverage_mode,history_complete,evidence_mark,quality_version,"
        "assessed_at,follow_state,follow_basis,follow_why,lifetime_quality,"
        "recent_form,activity_state,dormant_first_at,dormant_last_at,"
        "win_rate_pct,win_rate_90d_pct,graded_90d,cold_14d,form_14d_graded,"
        "form_14d_win_pct,form_14d_realised_usd,first_assessed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
        "?,?,?,?) "
        # first_assessed_at is deliberately NOT in the DO UPDATE list.
        "ON CONFLICT (chain, wallet) DO UPDATE SET "
        "evidence_state=excluded.evidence_state, "
        "trader_quality=excluded.trader_quality, "
        "signal_quality=excluded.signal_quality, "
        "data_confidence=excluded.data_confidence, "
        "characteristics=excluded.characteristics, "
        "concerns=excluded.concerns, behaviour=excluded.behaviour, "
        "why=excluded.why, realised_usd=excluded.realised_usd, "
        "realised_state=excluded.realised_state, "
        "graded_positions=excluded.graded_positions, "
        "coverage_mode=excluded.coverage_mode, "
        "history_complete=excluded.history_complete, "
        "evidence_mark=excluded.evidence_mark, "
        "quality_version=excluded.quality_version, "
        "assessed_at=excluded.assessed_at, "
        "follow_state=excluded.follow_state, "
        "follow_basis=excluded.follow_basis, "
        "follow_why=excluded.follow_why, "
        "lifetime_quality=excluded.lifetime_quality, "
        "recent_form=excluded.recent_form, "
        "activity_state=excluded.activity_state, "
        "win_rate_pct=excluded.win_rate_pct, "
        "win_rate_90d_pct=excluded.win_rate_90d_pct, "
        "graded_90d=excluded.graded_90d, "
        "cold_14d=excluded.cold_14d, "
        "form_14d_graded=excluded.form_14d_graded, "
        "form_14d_win_pct=excluded.form_14d_win_pct, "
        "form_14d_realised_usd=excluded.form_14d_realised_usd, "
        # Forward only: the first mark is kept, the newest moves, and an
        # assessment without DORMANT clears neither.
        "dormant_first_at=COALESCE(wallet_verdicts.dormant_first_at, "
        "excluded.dormant_first_at), "
        "dormant_last_at=COALESCE(excluded.dormant_last_at, "
        "wallet_verdicts.dormant_last_at)",
        (ch, addr, q.get("evidence_state"), q.get("trader_quality"),
         q.get("signal_quality"), q.get("data_confidence"),
         engine.encode(list(q.get("characteristics") or [])),
         engine.encode(list(q.get("concerns") or [])),
         q.get("behaviour"), why_line(q),
         None if realised_usd is None else float(realised_usd),
         realised_state,
         None if graded_positions is None else int(graded_positions),
         cov.get("coverage_mode"), 1 if cov.get("history_complete") else 0,
         evidence_mark, VERSION, t,
         follow.get("state"), follow.get("basis"), follow_line(q),
         (q.get("lifetime_quality") or {}).get("state"),
         (q.get("recent_form") or {}).get("state"),
         (q.get("activity") or {}).get("state"), dormant_at, dormant_at,
         _num(win_rate_pct, float), _num(win_rate_90d_pct, float),
         _num(graded_90d, int),
         None if cold is None else (1 if cold else 0),
         _num(f14.get("graded"), int), _num(f14.get("win_pct"), float),
         _num(f14.get("realised_usd"), float), t), write=True)


@safe({})
def for_alert(chain: str, wallets, *, strict: bool = False) -> dict | None:
    """{wallet: verdict} for the wallets one alert names. ONE indexed read.

    `strict`: None when the store did not ANSWER (`engine.answered`), never
    the {} of "nobody assessed it" -- `ai.enrich` reads it unwrapped so its
    potential verdict says "not assessed yet" only off an answer.

    The primary key (chain, wallet) answers it; no ledger, no `assess`, no
    provider. A wallet with no row is simply absent, and the card then reads
    exactly as it did before verdicts existed -- no quality word is invented
    for a wallet nobody assessed.

    `roster_label` is the wallet's GOOD-ROSTER row label (None when it is
    not on the roster), joined in the same read: the alert's good headline
    needs membership, not a form-based trader quality -- a roster wallet
    good by its lifetime or the quiet route woke with no good word (the
    review). `audit/` never reads the store; the payload carries it.
    A member whose verdict no longer meets the rule (`lapsed_at`, kept on
    the roster since membership is permanent) carries NO roster label: an
    alert's good headline says what the wallet is TODAY, and a member
    under the rule is not "Lifetime proven" on a card.

    `roster_lapsed_at` / `roster_lapsed_why` are that member's stored
    warning (None for a non-member or a member meeting the rule), from the
    SAME join -- the potential verdict's "Good wallet · under the rule now"
    (`services/wallet_potential`) costs no second read.
    """
    ch = (chain or "").strip().lower()
    addrs = _addrs(ch, wallets)
    out: dict = {}
    cols = ",".join(f"v.{c}" for c in ALERT_COLUMNS)
    read = engine.answered if strict else engine.query
    for i in range(0, len(addrs), _CHUNK):
        part = addrs[i:i + _CHUNK]
        marks = ",".join("?" for _ in part)
        rows = read(
            f"SELECT {cols}, CASE WHEN r.lapsed_at IS NULL THEN r.label "
            f"END AS roster_label, r.lapsed_at AS roster_lapsed_at, "
            f"r.lapsed_why AS roster_lapsed_why FROM wallet_verdicts v "
            f"LEFT JOIN wallet_roster r ON r.chain = v.chain "
            f"AND r.wallet = v.wallet "
            f"WHERE v.chain=? AND v.wallet IN ({marks})",
            (ch, *part))
        if rows is None:
            return None
        for r in rows:
            row = dict(r)
            row["characteristics"] = _decode_list(row.get("characteristics"))
            row["concerns"] = _decode_list(row.get("concerns"))
            row["history_complete"] = bool(row.get("history_complete"))
            out[row["wallet"]] = row
    return out


@safe({})
def stored_marks(chain: str, wallets) -> dict:
    """{wallet: (evidence_mark, quality_version, assessed_at)}, one read."""
    ch = (chain or "").strip().lower()
    addrs = _addrs(ch, wallets)
    out: dict = {}
    for i in range(0, len(addrs), _CHUNK):
        part = addrs[i:i + _CHUNK]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, evidence_mark, quality_version, assessed_at "
                f"FROM wallet_verdicts WHERE chain=? AND wallet IN ({marks})",
                (ch, *part)) or []:
            out[r["wallet"]] = (r.get("evidence_mark"),
                                r.get("quality_version"), r.get("assessed_at"))
    return out


@safe(0)
def expire(chain: str, wallets) -> int:
    """Make these verdicts DUE now: their evidence mark is cleared, which
    `stale` reads as new evidence, so the next `refresh_verdicts` re-judges
    them (and the roster's `observe` runs). For evidence that is not a
    trade -- a fresh balance read (`services/wallet_conviction`). The
    verdict itself is untouched until that pass replaces it whole."""
    ch = (chain or "").strip().lower()
    addrs = _addrs(ch, wallets)
    n = 0
    for i in range(0, len(addrs), _CHUNK):
        part = addrs[i:i + _CHUNK]
        marks = ",".join("?" for _ in part)
        engine.execute(f"UPDATE wallet_verdicts SET evidence_mark=NULL WHERE "
                       f"chain=? AND wallet IN ({marks})", (ch, *part),
                       write=True)
        n += len(part)
    return n


@safe({})
def evidence_marks(chain: str, wallets) -> dict:
    """{wallet: "count:newest_ts"} from the recorded trades, one GROUP BY.

    The fingerprint of the evidence a verdict was reached over. A wallet with
    no trade is absent (no evidence, nothing to assess).
    """
    ch = (chain or "").strip().lower()
    addrs = _addrs(ch, wallets)
    out: dict = {}
    for i in range(0, len(addrs), _CHUNK):
        part = addrs[i:i + _CHUNK]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, COUNT(*) AS n, MAX(ts) AS newest FROM trades "
                f"WHERE chain=? AND wallet IN ({marks}) GROUP BY wallet",
                (ch, *part)) or []:
            out[r["wallet"]] = f"{int(r.get('n') or 0)}:{int(r.get('newest') or 0)}"
    return out


def stale(chain: str, wallets, *, now: int | None = None) -> dict:
    """{wallet: (reason, evidence_mark)} for the wallets whose verdict must
    be (re)assessed: never assessed, new evidence, TTL expired, or an older
    VERSION. Wallets with no recorded trade are left out -- there is nothing
    to assess, and a verdict over nothing would be a claim from no data."""
    t = int(now or time.time())
    ev = evidence_marks(chain, wallets) or {}
    have = stored_marks(chain, list(ev)) or {}
    out: dict = {}
    for w, mark in ev.items():
        cur = have.get(w)
        if cur is None:
            out[w] = ("new", mark)
        elif cur[1] != VERSION:
            out[w] = ("version", mark)
        elif cur[0] != mark:
            out[w] = ("new_evidence", mark)
        elif t - int(cur[2] or 0) >= TTL_SEC:
            out[w] = ("ttl", mark)
    return out
