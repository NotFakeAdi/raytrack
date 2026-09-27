"""Bringing wallets in, and finding new ones.

Specification sections 5 (import), 21 (winner archaeology), 22 (discovery)
and 23 (promotion). One module because they are one pipeline seen from two
ends: an operator hands the product wallets, and the product hands itself
more.

SECTION 4'S WARNING IS OBEYED HERE. "Do NOT automatically inherit the old
useless 84/89-style default population if those records are not explicit
user-approved wallets." `import_legacy_registry` exists and takes an
explicit decision with an explicit status; nothing calls it at boot.
"""
from __future__ import annotations

import re
import time

from data import engine, universe as U
from data.models import norm_address

#: The five chains, and no others.
CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")

#: Section 21: how deep archaeology digs. "First 20-50 buyers where data
#: allows" -- the cap is the point, because an unbounded dig on a token with
#: forty thousand holders is a provider bill, not a finding.
FIRST_N = 50

#: Section 22: what makes an early buyer worth proposing. Deliberately
#: several conditions rather than one score -- a wallet is a candidate
#: because of things that can each be pointed at.
MIN_WINNER_APPEARANCES = 2
MIN_CANDIDATE_SAMPLE = 5

def _looks_like_chain(word: str) -> bool:
    """Is this token trying to be a chain name rather than an address?

    Short, alphabetic and not address-shaped. Used only to choose a better
    REJECTION MESSAGE, never to accept anything -- so a wrong guess costs a
    less helpful sentence and nothing else.
    """
    w = (word or "").strip()
    return bool(w) and w.isalpha() and len(w) <= 16


_SOLANA = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _now() -> int:
    return int(time.time())


def valid_address(chain: str, address: str) -> bool:
    """Is this a plausible address on this chain?

    Shape only. It cannot know whether an address exists, and pretending
    otherwise would be a claim the data does not support -- but it can stop
    a pasted column header or a truncated address becoming a row that
    silently never matches anything.
    """
    a = (address or "").strip()
    if (chain or "").lower() == "solana":
        return bool(_SOLANA.match(a))
    return bool(_EVM.match(a))


def parse(text: str, default_chain: str | None = None) -> dict:
    """Read `chain,address[,name]` or bare addresses into rows and reasons.

    Returns `{"rows": [...], "rejected": [...]}` and never raises on input:
    this is fed by a paste box, so malformed lines are the normal case and
    each one comes back with the reason it was refused rather than being
    dropped silently. A silent drop on an import of four hundred wallets is
    a wallet the operator believes is tracked and is not.
    """
    rows, rejected, seen = [], [], set()
    for lineno, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in re.split(r"[,\t;]", line) if p.strip()]
        if not parts:
            continue
        # A HEADER ROW IS THE COMMONEST LINE IN A PASTED CSV, and it must
        # not come back as an error -- an import of four hundred wallets
        # that reports one failure sends the operator looking for a problem
        # that is not there.
        if parts[0].lower() in ("chain", "address", "wallet", "account"):
            continue
        chain, address, name = None, None, None
        if len(parts) == 1:
            chain, address = default_chain, parts[0]
        elif parts[0].lower() in CHAINS:
            chain, address = parts[0].lower(), parts[1]
            name = parts[2] if len(parts) > 2 else None
        elif _looks_like_chain(parts[0]):
            # Named a chain, just not one of the five. Say THAT, rather
            # than "no chain given": the operator gave one and it is the
            # answer they need.
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"unsupported chain '{parts[0].lower()}'"
                                    f" -- supported: {', '.join(CHAINS)}"})
            continue
        else:
            chain, address = default_chain, parts[0]
            name = parts[1] if len(parts) > 1 else None
        if not chain:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": "no chain in the line and none selected"})
            continue
        if chain not in CHAINS:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"unsupported chain '{chain}'"})
            continue
        if not valid_address(chain, address):
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"not a valid {chain} address"})
            continue
        key = (chain, norm_address(chain, address))
        if key in seen:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": "duplicate in this import"})
            continue
        seen.add(key)
        rows.append({"chain": chain, "address": address, "name": name})
    return {"rows": rows, "rejected": rejected}


def import_wallets(text: str, default_chain: str | None = None, *,
                   status: str | None = None, source: str = "import",
                   added_by: int | None = None) -> dict:
    """Import a list. Idempotent, and honest about what it did.

    `added` and `already_present` are counted separately because they are
    different answers to "did my import work", and an operator who pastes
    the same file twice should be told it changed nothing rather than shown
    a success that implies four hundred new wallets.
    """
    parsed = parse(text, default_chain)
    added = already = failed = 0
    for row in parsed["rows"]:
        existing = U.get_wallet(row["chain"], row["address"])
        ok = U.upsert_wallet(row["chain"], row["address"], name=row["name"],
                             source=source, status=status or U.SEED,
                             added_by=added_by)
        if not ok:
            failed += 1
        elif existing:
            already += 1
        else:
            added += 1
    return {"added": added, "already_present": already, "failed": failed,
            "rejected": parsed["rejected"],
            "parsed": len(parsed["rows"])}


# ------------------------------------------------------------ archaeology --

def excavate(chain: str, token: str, limit: int = FIRST_N) -> dict:
    """Section 21: who got into this winner first.

    FROM STORED TRADES ONLY. "Prefer existing historical data" is the
    instruction, and it is also the only version of this that is affordable:
    the product already holds every trade it has ever seen, and reading them
    costs one query. A provider sweep for the first fifty buyers of every
    10x would be the single most expensive feature in the system.

    The consequence is stated rather than hidden: `source` is `trades` and
    `coverage` says how many buyers this actually found. "The first twenty
    buyers" from our own trade table and the same phrase from a full chain
    read are different claims, and only one of them is being made.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    rows = engine.query(
        "SELECT wallet, MIN(ts) AS ts, SUM(COALESCE(usd,0)) AS usd "
        "FROM trades WHERE chain=? AND token=? AND LOWER(side)='buy' "
        "GROUP BY wallet ORDER BY MIN(ts) LIMIT ?",
        (ch, tok, max(1, min(int(limit), 200)))) or []
    w = U.get_watch(ch, tok) or {}
    buyers = [{"wallet": r["wallet"], "ts": r.get("ts"),
               "usd": r.get("usd"), "mc": w.get("first_mc"),
               "rank": i, "source": "trades"}
              for i, r in enumerate(rows, start=1)]
    n = U.record_buyers(ch, tok, buyers)
    return {"found": n, "requested": limit, "source": "trades",
            "complete": n >= limit}


def propose_from_winners(chain: str, token: str) -> dict:
    """Section 22: turn early buyers of a winner into CANDIDATES.

    Candidates, not tracked wallets. "Do not instantly track every buyer" is
    explicit, and it is the difference between a curated universe and a list
    of everyone who was in the room.

    A buyer is proposed only if it has appeared early in SEVERAL winners.
    One appearance is a coincidence -- somebody was always going to be first
    -- and a universe built from single appearances is noise with provenance
    attached.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    made = skipped = 0
    for b in U.buyers(ch, tok, limit=FIRST_N):
        addr = b["wallet"]
        if U.get_wallet(ch, addr):
            skipped += 1                       # already ours, in some state
            continue
        # How many OTHER winners has this wallet been early in?
        rows = engine.query(
            "SELECT b.token AS token, b.buy_rank AS rank FROM winner_buyers b "
            "JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
            "WHERE b.chain=? AND b.wallet=? AND w.milestone IS NOT NULL",
            (ch, addr)) or []
        if len(rows) < MIN_WINNER_APPEARANCES:
            skipped += 1
            continue
        m = U.metrics(ch, addr, "all") or {}
        U.put_candidate(
            ch, addr, found_via_token=tok,
            found_reason=f"early in {len(rows)} winners",
            winner_appearances=[{"token": r["token"], "rank": r["rank"]}
                                for r in rows],
            early_entries=len(rows), win_rate=m.get("win_rate"),
            usual_multiple=m.get("usual_win_multiple"),
            trader_type=m.get("trader_type"), sample=m.get("sample") or 0,
            coverage=m.get("coverage"))
        made += 1
    return {"candidates": made, "skipped": skipped}


def promote_ready(limit: int = 25) -> dict:
    """Section 23: promote candidates that have earned it.

    The criteria are ALL required, and each is pointed at in the recorded
    reason. A candidate that meets three of four stays a candidate -- there
    is no aggregate score here to paper over the missing one, deliberately.
    """
    out = {"looked": 0, "promoted": 0, "held": 0}
    for c in U.candidates("PENDING", limit=limit):
        out["looked"] += 1
        appearances = int(c.get("early_entries") or 0)
        sample = int(c.get("sample") or 0)
        if appearances >= MIN_WINNER_APPEARANCES and \
                sample >= MIN_CANDIDATE_SAMPLE:
            U.upsert_wallet(c["chain"], c["address"], source="discovery",
                            found_via_token=c.get("found_via_token"),
                            found_reason=c.get("found_reason"))
            U.set_wallet_status(
                c["chain"], c["address"], U.PROBATION,
                why=f"early in {appearances} winners over {sample} trades",
                evidence={"appearances": appearances, "sample": sample},
                actor="discovery")
            U.decide_candidate(c["chain"], c["address"], "PROMOTED",
                               "criteria met; entering probation")
            out["promoted"] += 1
        else:
            out["held"] += 1
    return out
