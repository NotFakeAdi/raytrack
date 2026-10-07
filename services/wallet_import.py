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


# ---------------------------------------------------- winner excavation --
#
# THE LOOP'S GROWTH STEP, which existed and was never called. `excavate`,
# `propose_from_winners` and `promote_ready` had no caller outside the
# tests, so a token that went 10x produced no candidate wallet -- the step
# the objective names as how the wallet universe "grows by itself".

#: The source a wallet found this way carries, everywhere it is recorded.
SOURCE = "WINNER_EXCAVATION"
#: A winner, for this purpose: a confirmed 5x or better, on a pool deep
#: enough that "5x" is not a dust pool doubling twice.
EXCAVATE_MILESTONES = ("5x", "10x", "20x")
EXCAVATE_MIN_LIQ_USD = 25_000.0
EXCAVATE_MIN_MC_USD = 100_000.0
#: The walk's budget: signature calls of 1,000 looking for the launch, then
#: ONE parse page of its first 100 transactions -- 31 Helius calls at most.
EXCAVATE_SIG_CALLS = 30
EXCAVATE_PAGES = 1
#: Seconds between consecutive Helius calls, so a walk runs at no more than
#: 2 a second on the free key's 10 that the wallet webhooks also use.
EXCAVATE_PAUSE_S = 0.5
#: A walk that failed or was refused is tried again after this, never sooner.
EXCAVATE_RETRY_S = 6 * 3600
#: Winners dug per pass, serially: one walk is ~16s at the pause above.
EXCAVATE_PER_PASS = 1
#: Outcomes that are final for a winner: one excavation per token.
DONE = ("OK", "PARTIAL", "UNSUPPORTED")

_LAST: dict = {}


def last_pass() -> dict:
    """What the last excavation pass did, for /health."""
    return dict(_LAST)


def due_winners(limit: int = EXCAVATE_PER_PASS,
                now: int | None = None) -> list[dict]:
    """Winners whose first buyers have not been dug for, newest first."""
    t = int(now or _now())
    ms = ",".join("?" for _ in EXCAVATE_MILESTONES)
    done = ",".join("?" for _ in DONE)
    try:
        return engine.query(
            f"SELECT id, chain, token, milestone, latest_mc, peak_mc, "
            f"current_liquidity, excavation FROM token_watches "
            f"WHERE milestone IN ({ms}) "
            f"AND COALESCE(current_liquidity, 0) >= ? "
            f"AND COALESCE(latest_mc, peak_mc, 0) >= ? "
            f"AND (excavation IS NULL OR (excavation NOT IN ({done}) "
            f"     AND COALESCE(excavated_at, 0) < ?)) "
            f"ORDER BY COALESCE(milestone_at, 0) DESC LIMIT ?",
            (*EXCAVATE_MILESTONES, EXCAVATE_MIN_LIQ_USD, EXCAVATE_MIN_MC_USD,
             *DONE, t - EXCAVATE_RETRY_S, int(limit))) or []
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] due read failed", type(e).__name__, str(e)[:90])
        return []


async def excavate_winner(chain: str, token: str) -> dict:
    """The first 50 buyers of one winner, from the launch itself.

    SOLANA READS THE LAUNCH, NOT OUR TRADE TABLE, FIRST. `trades` holds what
    the bot saw -- tracked wallets' buys, mostly -- so "the first buyers we
    stored" is usually a list of our own wallets that bought later, and
    `record_buyers` keeps the LOWEST rank a wallet was ever given, so a
    stored-first pass would stamp them as buyers #1-#5 for good. The mint's
    own history is walked to its first signature (bounded, paced) and only
    a walk that REACHED it is recorded as first buyers; one that did not is
    PARTIAL and records nothing, because the earliest slice of a partial
    walk is not the launch. Stored trades are the fallback -- and all there
    is on EVM, where no free source lists a token's first swaps.

    Every buyer is recorded as evidence (`winner_buyers`); only wallets that
    were early in ANOTHER winner too become candidates
    (`propose_from_winners`). One appearance is somebody being first.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    out = {"chain": ch, "token": tok, "state": None, "why": None,
           "from_history": 0, "from_trades": 0, "candidates": 0, "calls": 0}
    if ch == "solana":
        from services import top_traders as TT
        if TT.busy():
            # Not an outcome: nothing was tried, so nothing is recorded and
            # the next pass asks again.
            out["state"], out["why"] = "BUSY", "another history walk is running"
            return out
        key = (ch, tok)
        TT._ACTIVE.add(key)
        try:
            walk = await TT.walk_solana(
                tok, newest=0, earliest=EXCAVATE_PAGES,
                sig_budget=EXCAVATE_SIG_CALLS, pause_s=EXCAVATE_PAUSE_S)
        finally:
            TT._ACTIVE.discard(key)
        cov = walk.get("coverage") or {}
        out["calls"] = int(cov.get("provider_calls") or 0)
        if walk.get("state") != TT.OK:
            out["state"] = walk.get("state") or "FAILED"
            out["why"] = walk.get("why")
        elif not cov.get("reached_start"):
            out["state"] = "PARTIAL"
            out["why"] = (f"the launch was not reached within "
                          f"{cov.get('signatures_seen') or 0:,} signatures, "
                          f"so its first buyers are not known")
        else:
            seen, first = set(), []
            for leg in sorted((l for l in TT.legs_of(walk.get("txs"), tok)
                               if l.get("side") == "buy"),
                              key=lambda l: int(l.get("ts") or 0)):
                if leg["wallet"] not in seen:
                    seen.add(leg["wallet"])
                    first.append(leg)
            infra = TT._infrastructure([l["wallet"] for l in first])
            first = [l for l in first if l["wallet"] not in infra][:FIRST_N]
            out["from_history"] = U.record_buyers(ch, tok, [
                {"wallet": l["wallet"], "ts": l.get("ts"), "rank": i,
                 "source": "helius"} for i, l in enumerate(first, start=1)])
            out["state"] = "OK"
    else:
        # EVM: the stored trades are all there is. NOT a Solana fallback: a
        # failed walk is retried after EXCAVATE_RETRY_S, because stored
        # buyers recorded now would keep their wrong low ranks once the
        # walk succeeds.
        stored = excavate(ch, tok)
        out["from_trades"] = stored.get("found") or 0
        out["state"] = "PARTIAL" if out["from_trades"] else "UNSUPPORTED"
        out["why"] = ("no free source lists this chain's first buyers; "
                      "the bot's own stored trades only")
    out["candidates"] = (propose_from_winners(ch, tok) or {}).get(
        "candidates", 0)
    return out


async def excavation_pass(limit: int = EXCAVATE_PER_PASS,
                          now: int | None = None) -> dict:
    """Dig the next winner(s). Bounded, serial, never raises."""
    t = int(now or _now())
    out = {"looked": 0, "dug": 0, "recorded": 0, "candidates": 0,
           "calls": 0, "states": {}, "at": t}
    for w in due_winners(limit, now=t):
        out["looked"] += 1
        try:
            got = await excavate_winner(w["chain"], w["token"])
        except Exception as e:                               # noqa: BLE001
            got = {"state": "FAILED", "why": f"{type(e).__name__}: {e}"[:160]}
        st = got.get("state") or "FAILED"
        out["states"][st] = out["states"].get(st, 0) + 1
        out["calls"] += int(got.get("calls") or 0)
        out["recorded"] += int(got.get("from_history") or 0) + int(
            got.get("from_trades") or 0)
        out["candidates"] += int(got.get("candidates") or 0)
        if st == "BUSY":
            continue
        out["dug"] += 1
        engine.execute(
            "UPDATE token_watches SET excavated_at=?, excavation=?, "
            "updated_at=? WHERE id=?", (t, st, t, int(w["id"])), write=True)
        if got.get("why"):
            out["last_why"] = str(got["why"])[:160]
    _LAST.clear()
    _LAST.update(out)
    return out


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
            found_reason=f"{SOURCE}: early in {len(rows)} winners",
            winner_appearances=[{"token": r["token"], "rank": r["rank"]}
                                for r in rows],
            early_entries=len(rows), win_rate=m.get("win_rate"),
            usual_multiple=m.get("usual_win_multiple"),
            trader_type=m.get("trader_type"), sample=m.get("sample") or 0,
            coverage=m.get("coverage"))
        _adopt(ch, addr, tok, len(rows))
        made += 1
    return {"candidates": made, "skipped": skipped}


# ----------------------------------------------------- offering a candidate --
#
# NOT `promote_ready`, which never ran and could not have: it read the
# candidate's sample from `wallet_metrics`, which is written only for wallets
# already in the universe, so every candidate's sample was 0 against a floor
# of 5. The record that exists for a candidate is the quality engine's stored
# verdict (`data.wallet_verdicts`), filled once its history has been read.

#: A candidate is offered once it was early in this many DISTINCT winners
#: inside the window -- three, because two winners can still be luck or a
#: sniper bot that buys everything, and this is the step a person acts on.
OFFER_MIN_WINNERS = 3
OFFER_WINDOW_S = 30 * 86400
#: The evidence a verdict must reach. A wallet below MEASURED has not been
#: shown to be anything yet, however early it was.
OFFER_EVIDENCE = ("MEASURED", "CONSISTENT", "PROVEN", "NOTABLE")
#: Cards a pass may send, and the history-read priority a waiting candidate
#: is raised to (lower is sooner; /walletcheck is 1, Discovery 3).
OFFER_PER_PASS = 3
OFFER_BACKFILL_PRIORITY = 2
OFFERED = "OFFERED"

_LAST_OFFER: dict = {}


def last_offer_pass() -> dict:
    return dict(_LAST_OFFER)


def ripe_candidates(limit: int = 20, now: int | None = None) -> list[dict]:
    """PENDING candidates early in OFFER_MIN_WINNERS distinct winners lately."""
    t = int(now or _now())
    try:
        return engine.query(
            "SELECT c.id, c.chain, c.address, c.found_reason, c.early_entries, "
            "c.sample, c.trader_type, COUNT(DISTINCT b.token) AS wins "
            "FROM wallet_candidates c "
            "JOIN winner_buyers b ON b.chain=c.chain AND b.wallet=c.address "
            "JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
            "WHERE c.state='PENDING' AND w.milestone IS NOT NULL "
            "AND b.found_at >= ? "
            "GROUP BY c.id, c.chain, c.address, c.found_reason, "
            "c.early_entries, c.sample, c.trader_type "
            "HAVING COUNT(DISTINCT b.token) >= ? "
            "ORDER BY COUNT(DISTINCT b.token) DESC, c.id ASC LIMIT ?",
            (t - OFFER_WINDOW_S, OFFER_MIN_WINNERS, int(limit))) or []
    except Exception as e:                                   # noqa: BLE001
        print("[candidates] ripe read failed", type(e).__name__, str(e)[:90])
        return []


def _winners_of(chain: str, wallet: str, since: int) -> list[dict]:
    return engine.query(
        "SELECT b.token, b.buy_rank AS rank, w.symbol, w.milestone "
        "FROM winner_buyers b JOIN token_watches w "
        "ON w.chain=b.chain AND w.token=b.token "
        "WHERE b.chain=? AND b.wallet=? AND w.milestone IS NOT NULL "
        "AND b.found_at >= ? ORDER BY b.found_at DESC",
        (chain, wallet, since)) or []


async def candidate_pass(limit: int = OFFER_PER_PASS,
                         now: int | None = None) -> dict:
    """Offer the candidates that have earned it. Never adds one by itself.

    Three distinct winners AND a stored verdict of MEASURED or better: a
    card to the home rooms with [➕ Track Wallet]. Three winners and no
    verdict yet: its history read is raised in the queue (the backfill
    worker's own hourly budget paces it) and it waits. The card is the
    end of the machine's part; tracking is a person's press.
    """
    t = int(now or _now())
    out = {"ripe": 0, "offered": 0, "waiting": 0, "below": 0, "at": t}
    rows = ripe_candidates(now=t)
    out["ripe"] = len(rows)
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(r["address"])
    try:
        from data import wallet_verdicts as WV
        verdicts = {(ch, w): v for ch, addrs in by_chain.items()
                    for w, v in (WV.for_alert(ch, addrs) or {}).items()}
    except Exception:                                        # noqa: BLE001
        verdicts = {}
    from services import wallet_alpha_alerts as A
    for r in rows:
        v = verdicts.get((r["chain"], r["address"]))
        state = (v or {}).get("evidence_state")
        if not v:
            out["waiting"] += 1
            try:
                from services import wallet_backfill as _bf
                _bf.request(r["chain"], r["address"],
                            priority=OFFER_BACKFILL_PRIORITY,
                            reason=f"early in {r['wins']} winners; "
                                   f"waiting for a verdict",
                            requested_by="discovery")
            except Exception:                                # noqa: BLE001
                pass
            continue
        if state not in OFFER_EVIDENCE:
            out["below"] += 1
            continue
        if out["offered"] >= int(limit):
            break
        got = await A.candidate(
            r, verdict=v,
            winners=_winners_of(r["chain"], r["address"], t - OFFER_WINDOW_S))
        if (got or {}).get("sent"):
            U.decide_candidate(r["chain"], r["address"], OFFERED,
                               f"early in {r['wins']} winners, evidence "
                               f"{state}; offered in Telegram")
            out["offered"] += 1
    _LAST_OFFER.clear()
    _LAST_OFFER.update(out)
    return out


def candidate_by_id(cid: int) -> dict | None:
    try:
        return engine.one("SELECT * FROM wallet_candidates WHERE id=?",
                          (int(cid),))
    except Exception:                                        # noqa: BLE001
        return None


def approve(cand: dict, by) -> dict:
    """A person pressed Track: the candidate is PROMOTED, on their say-so.

    The wallet joins the universe on PROBATION -- the lifecycle every
    discovered wallet goes through -- with who approved it recorded. The
    personal list it lands in is the caller's job (`commands`), because the
    list is per person and per room.
    """
    ch, addr = cand["chain"], cand["address"]
    if cand.get("state") == "PROMOTED":
        return {"promoted": False, "why": "already promoted"}
    U.upsert_wallet(ch, addr, source="discovery",
                    found_via_token=cand.get("found_via_token"),
                    found_reason=cand.get("found_reason"))
    U.set_wallet_status(ch, addr, U.PROBATION,
                        why=f"approved in Telegram by {by}",
                        evidence={"early_entries": cand.get("early_entries")},
                        actor=f"telegram:{by}")
    U.decide_candidate(ch, addr, "PROMOTED", f"approved in Telegram by {by}")
    return {"promoted": True}


def _adopt(chain: str, wallet: str, token: str, appearances: int) -> None:
    """A candidate into the discovery pipeline: a sighting, so it is
    OBSERVED and gets a verdict, and a history read at the discovery
    priority, so the verdict has trades to judge. Candidates only -- every
    early buyer of every winner would spend the shared history budget on
    wallets that were simply first once."""
    try:
        from data import registry
        registry.observe(chain, wallet, source=SOURCE, token=token,
                         event_type="early_buyer",
                         evidence={"winner_appearances": appearances})
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] observe failed", type(e).__name__, str(e)[:90])
    try:
        from services import wallet_backfill as _bf
        from services.wallet_discovery import DISCOVERY_BACKFILL_PRIORITY
        _bf.request(chain, wallet, priority=DISCOVERY_BACKFILL_PRIORITY,
                    reason=f"early in {appearances} winners",
                    requested_by="discovery")
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] history request failed", type(e).__name__,
              str(e)[:90])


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
