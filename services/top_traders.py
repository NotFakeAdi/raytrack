"""/toptraders <CA>: the best HISTORICAL traders of one token.

Not the top holders. A holder list answers "who has it now"; this answers
"who made money trading it", and the wallets that made the most usually SOLD
-- they are exactly the ones a holder list cannot show. No free provider
lists a token's historical traders (the audit looked), so this walks the
token's own on-chain history and rebuilds every wallet's position on it.

WHERE THE TRADES COME FROM (Solana)
    `getSignaturesForAddress` on the MINT. SPL's checked transfer names the
    mint in its static keys (measured 56/56 on real swaps, solana-buys.md),
    so the mint's signature list is a superset of every pool's -- including
    fills that crossed no pool at all. Each transaction is parsed by the
    Helius enhanced endpoint and read with `flows.read`, the webhook's own
    parser: size from where the wallet ENDED UP (net tokenBalanceChanges),
    a payment in a third token is UNPRICED, never zero, and a token transfer
    is not a trade. A trade is credited to the transaction's FEE PAYER only
    -- the measured rule from the alert path (36 of 37 real buyers are the
    fee payer; lifting it turned 24 routers and pool authorities into
    whales). A buy signed by a relayer is therefore missed, never credited
    to the pool it crossed.

THE WALK IS BOUNDED, AND SAYS SO
    Per request, at most:
      * SIG_CALLS (10) signature calls of 1,000 -- up to 10,000 signatures,
        one credit each, newest first;
      * NEWEST_PAGES (6) + EARLIEST_PAGES (4) parse calls of 100 -- up to
        1,000 transactions. The newest 600 and the EARLIEST 400 the
        signature walk reached, so the launch-week traders -- the ones a
        newest-first read never gets to on a busy token -- are seen too.
    So one run costs at most 20 Helius calls. The coverage block reports
    pages read, signatures seen, the span covered and whether the walk was
    COMPLETE (reached the first signature and parsed every live one). A
    partial walk ranks what it read and says that it is partial: a wallet
    whose trades fell in the unread middle is absent, not unprofitable.

EVM
    No free source enumerates a token's historical swaps cheaply: the public
    Ethereum RPC serves ~96 blocks of logs (evm-chains.md), and Blockscout's
    token-transfer pages are transfers, not trades. Those chains answer
    UNSUPPORTED with that reason -- never a list built from what happened to
    be cheap.

THE 30 ARE A CANDIDATE POOL, NOT 30 GOOD WALLETS
    The top 30 by realised P&L ON THIS TOKEN go through the same pipeline as
    /scan and Discovery: a sighting (`registry.observe`, source TOP_TRADERS),
    a `discovery_runs` row (source TOPTRADERS, so Scan History lists it) and
    a bounded history read at the discovery priority. A wallet's QUALITY is
    `services.wallet_quality` over whatever the ledger holds; the ranking
    here is only ever shown as "on this token".

Dashboard GETs read the stored run only (`result`); nothing here is called
from a GET that reaches a provider.
"""
from __future__ import annotations

import asyncio
import os
import time

import flows
from data import engine, registry
from data.models import norm_address
from data.repo import safe
from intel import positions as _positions

# ------------------------------------------------------------- vocabulary --

#: What `registry.observe` records as the sighting's source.
OBSERVE_SOURCE = "TOP_TRADERS"
#: What `discovery_runs.source` carries, so Scan History lists the run.
RUN_SOURCE = "TOPTRADERS"
#: The fixed size of the candidate pool.
CANDIDATES = 30
#: Rows per Telegram page.
PAGE_SIZE = 10

OK, UNSUPPORTED, UNAVAILABLE, FAILED, BUSY = (
    "OK", "UNSUPPORTED", "UNAVAILABLE", "FAILED", "BUSY")

UNSUPPORTED_WHY = (
    "No free source lists a token's historical swaps on {name}: the public "
    "RPC serves about 96 blocks of logs, and the explorer's token-transfer "
    "pages are transfers, not trades. Top traders read Solana only.")


def _env_int(name: str, default: int, lo: int = 1, hi: int = 50) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


def sig_calls() -> int:
    """Signature calls per run (1,000 signatures each)."""
    return _env_int("TOPTRADERS_SIG_CALLS", 10)


def newest_pages() -> int:
    """Parse calls (100 transactions each) for the newest slice."""
    return _env_int("TOPTRADERS_NEWEST_PAGES", 6)


def earliest_pages() -> int:
    """Parse calls for the earliest slice the signature walk reached."""
    return _env_int("TOPTRADERS_EARLIEST_PAGES", 4)


#: A finished run this young is shown again rather than walked again: the
#: second person asking about a token in the same half hour costs nothing.
REUSE_SECONDS = 30 * 60
#: A run still "running" after this belonged to a process that died.
STALE_RUNNING = 15 * 60

PARSE_CHUNK = 100
SIG_BLOCK = 1000

# One walk at a time across the process. The Helius key the walk spends is
# the one the wallet webhooks run on (~35% rate-limited already), so two
# simultaneous 20-call walks are a cost the alert path pays.
_ACTIVE: set = set()

# How a background run is started. Replaced in tests so a POST can be
# asserted without an event loop outliving the request.
SPAWN = None


def _now() -> int:
    return int(time.time())


def chain_of(token: str, chain: str | None = None) -> str:
    """The chain asked for, else what the address shape says (0x is EVM,
    base58 is Solana). An EVM address with no chain stays 'evm' -- every EVM
    chain answers UNSUPPORTED alike, so nothing is guessed."""
    c = (chain or "").strip().lower()
    if c:
        return c
    return "evm" if (token or "").lower().startswith("0x") else "solana"


def supported(chain: str) -> tuple[bool, str | None]:
    if chain == "solana":
        return True, None
    try:
        from audit import chains as _chains
        name = _chains.BY_KEY[chain].name if chain in _chains.BY_KEY else (
            "EVM chains" if chain == "evm" else chain)
    except Exception:                                        # noqa: BLE001
        name = chain
    return False, UNSUPPORTED_WHY.format(name=name)


# ------------------------------------------------------------------- walk --

async def walk_solana(mint: str, *, newest: int | None = None,
                      earliest: int | None = None,
                      sig_budget: int | None = None,
                      pause_s: float = 0.0) -> dict:
    """The mint's history, bounded: {"state", "why", "txs", "coverage"}.

    Signatures first (cheap: 1,000 per call), then the enhanced parse of
    the newest slice and the earliest slice. A failure part-way keeps what
    was read and says where it stopped; a failure before anything was read
    is the provider's state (UNAVAILABLE with no key, RATE_LIMITED, FAILED)
    -- never an empty list, which would read as "nobody traded it".

    `newest` / `earliest` / `sig_budget` override the page budgets (the
    winner excavation wants the launch only), and `pause_s` is slept
    between consecutive provider calls: each call opens its own 4-rps
    client, so nothing else spaces calls ACROSS them.
    """
    from providers import solana_history
    budget = sig_calls() if sig_budget is None else int(sig_budget)
    n_newest = newest_pages() if newest is None else int(newest)
    n_earliest = earliest_pages() if earliest is None else int(earliest)
    sigs: list = []
    calls = 0
    before = None
    more = True
    fail_state, stopped = None, None
    while more and calls < budget:
        if calls and pause_s:
            await asyncio.sleep(pause_s)
        r = await solana_history.signature_block(mint, before=before,
                                                 limit=SIG_BLOCK)
        calls += 1
        if not r.ok:
            fail_state, stopped = r.state, (r.why or r.state)
            break
        got = (r.data or {}).get("sigs") or []
        more = bool((r.data or {}).get("more")) and bool(got)
        sigs.extend(got)
        if got:
            before = got[-1].get("signature")
    # The first signature was reached only if the last block came back
    # short AND nothing failed on the way.
    reached_start = not more and fail_state is None
    live = [s["signature"] for s in sigs
            if s.get("signature") and not s.get("err")]
    times = {s["signature"]: s.get("blockTime") for s in sigs
             if s.get("signature")}
    newest = live[:n_newest * PARSE_CHUNK]
    earliest = live[max(len(newest),
                        len(live) - n_earliest * PARSE_CHUNK):]
    slices: list = []
    txs: list = []
    parse_calls = 0
    parse_failed = False
    for which, part in (("newest", newest), ("earliest", earliest)):
        if not part:
            continue
        read_here = 0
        for i in range(0, len(part), PARSE_CHUNK):
            chunk = part[i:i + PARSE_CHUNK]
            if pause_s:
                await asyncio.sleep(pause_s)
            pr = await solana_history.parse_page(chunk)
            parse_calls += 1
            if not pr.ok:
                # A refused parse (a 429 most likely) is not retried in a
                # loop: the walk stops and keeps what it has.
                parse_failed = True
                fail_state, stopped = pr.state, (pr.why or pr.state)
                break
            txs.extend((pr.data or {}).get("txs") or [])
            read_here += len(chunk)
        if read_here:
            span = [times.get(s) for s in part[:read_here] if times.get(s)]
            slices.append({"which": which, "signatures": read_here,
                           "from_ts": min(span) if span else None,
                           "to_ts": max(span) if span else None})
        if parse_failed:
            break
    parsed = sum(s["signatures"] for s in slices)
    cov = _coverage(sigs, calls, budget, reached_start, slices, parse_calls,
                    parsed, stopped, more,
                    parse_budget=n_newest + n_earliest)
    # Something read is a result, with the stop recorded in the coverage.
    # Nothing read after a failure is the provider's state -- never an empty
    # list. Nothing read because the mint has no signatures is an honest
    # empty walk (complete, zero trades).
    if fail_state and not txs:
        return {"state": fail_state, "why": stopped, "txs": [],
                "coverage": cov}
    return {"state": OK, "why": None, "txs": txs, "coverage": cov}


def _coverage(sigs, calls, budget, reached_start, slices, parse_calls,
              parsed, stopped, more, parse_budget=None) -> dict:
    times = [s.get("blockTime") for s in sigs if s.get("blockTime")]
    live = sum(1 for s in sigs if not s.get("err"))
    return {
        "signature_calls": calls,
        "signature_call_budget": budget,
        "signatures_seen": len(sigs),
        "failed_signatures": len(sigs) - live,
        "reached_start": bool(reached_start),
        "more_history": bool(more) and not reached_start,
        "parse_calls": parse_calls,
        "parse_budget": (newest_pages() + earliest_pages()
                         if parse_budget is None else parse_budget),
        "transactions_read": parsed,
        "unread_transactions": max(0, live - parsed),
        "newest_ts": max(times) if times else None,
        "oldest_ts": min(times) if times else None,
        "slices": slices,
        "complete": bool(reached_start) and parsed >= live and not stopped,
        "stopped": stopped or None,
        "provider_calls": calls + parse_calls,
    }


# ------------------------------------------------------------ the trades --

def legs_of(txs: list, mint: str) -> list:
    """Every trade of `mint`, one leg per (transaction, fee payer).

    `flows.read` decides buy/sell/transfer and the payment, exactly as it
    does for a tracked wallet. Only legs naming THIS mint are kept: a route
    that touched it in passing produced no leg for it, and a transfer is a
    transfer, not a trade.
    """
    out = []
    seen = set()
    for tx in txs or []:
        signer = (tx or {}).get("feePayer")
        sig = (tx or {}).get("signature")
        if not signer or not sig or (sig, signer) in seen:
            continue
        seen.add((sig, signer))
        for leg in flows.read(tx, {signer}).get("legs") or []:
            if leg.get("mint") == mint and leg.get("wallet") == signer:
                out.append(leg)
    return out


async def price_legs(legs: list) -> list:
    """Each leg as a ledger trade: USD from `flows.value_leg` at the hourly
    SOL price of its own hour. No price within 2h -> UNPRICED (usd None)."""
    from providers import prices as _prices
    need = sorted({int(l.get("ts") or 0) for l in legs
                   if l.get("ts") and float(l.get("sol") or 0) > 0
                   and not l.get("unpriced")})
    px = await _prices.native_prices("solana", need) if need else {}
    out = []
    for leg in legs:
        usd, basis = flows.value_leg(leg, (px or {}).get(int(leg.get("ts") or 0)))
        out.append({"wallet": leg["wallet"], "side": leg["side"],
                    "qty": float(leg.get("qty") or 0), "usd": usd,
                    "usd_basis": basis, "ts": int(leg.get("ts") or 0),
                    "tx_hash": leg.get("sig")})
    return out


def trader_stats(wallet: str, trades: list, mint: str,
                 now: int | None = None) -> dict:
    """One wallet's record ON THIS TOKEN, through `intel.positions.replay`
    -- weighted average cost, the ledger's own arithmetic.

    Realised P&L is over the PRICED share of the bag only; a sell of a bag
    whose cost was never known realises UNKNOWN, never 0. Return % is the
    realised P&L over the cost those priced sales took out of the bag.
    """
    events = _positions.replay(trades, chain="solana", wallet=wallet,
                               token=mint)
    p = events[-1]["position"] if events else _positions.Position(
        chain="solana", wallet=wallet, token=mint)
    realised_here = [e["realised_here"] for e in events
                     if e.get("realised_here") is not None]
    cost_out = sum((e["cost_before"] - e["cost_after"]) for e in events
                   if e.get("realised_here") is not None)
    realised = sum(realised_here) if realised_here else None
    total = p.buys + p.sells
    priced = p.priced_buys + p.priced_sells
    open_ = p.is_open
    if total and priced == total:
        confidence = "all_priced"
    elif priced:
        confidence = "partly_priced"
    else:
        confidence = "unpriced"
    first = p.first_entry_ts
    last_ts = max((t.get("ts") or 0) for t in trades) if trades else None
    return {
        "wallet": wallet,
        "realised_usd": round(realised, 2) if realised is not None else None,
        "return_pct": (round(100.0 * realised / cost_out, 1)
                       if realised is not None and cost_out > 0 else None),
        "invested_usd": round(p.invested_usd, 2) if p.priced_buys else None,
        "proceeds_usd": round(p.proceeds_usd, 2) if p.priced_sells else None,
        "unbacked_proceeds_usd": (round(p.unbacked_proceeds_usd, 2)
                                  if p.unbacked_proceeds_usd else None),
        "avg_entry_usd": p.avg_entry_usd,
        "avg_exit_usd": p.avg_exit_usd,
        "buys": p.buys, "sells": p.sells, "trades": total,
        "bought_qty": p.bought_qty, "sold_qty": p.sold_qty,
        "held_qty": p.qty if open_ else 0.0,
        "first_ts": first, "last_ts": last_ts or None,
        "last_exit_ts": p.last_exit_ts,
        # Closed: entry to last exit. Open: unknown length (still running),
        # so the start is given instead of a number that keeps growing.
        "hold_seconds": p.holding_seconds,
        "still_holding": bool(open_),
        "status": "holding" if open_ else ("sold_out" if p.sells else "no_sells"),
        "best_trade_usd": (round(max(realised_here), 2)
                           if realised_here else None),
        "worst_trade_usd": (round(min(realised_here), 2)
                            if realised_here else None),
        "priced_trades": priced,
        "priced_share": round(priced / total, 3) if total else None,
        "confidence": confidence,
        "unpriced_exits": p.unpriced_exits,
        # Sold more than the read window shows it buying: it bought before
        # the window, or received tokens by transfer. Its realised figure is
        # over what WAS seen, and the row says so.
        "unbacked_sells": int((p.evidence or {}).get("unbacked_sells") or 0),
    }


def _infrastructure(wallets: list) -> dict:
    """{wallet: why} for the ones that are not traders: a known service,
    or a stored label naming an exchange, pool, router or machinery --
    `wallet_quality.infrastructure`, the rule Top Wallets applies."""
    out: dict = {}
    try:
        from audit.known_services import is_service
        for w in wallets:
            if is_service("solana", w):
                out[w] = "a known exchange or service address"
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from services import wallet_quality as _wq
        ctxs = _wq.contexts_for("solana", [w for w in wallets
                                           if w not in out]) or {}
        for w, ctx in ctxs.items():
            inf = _wq.infrastructure(ctx)
            if inf.get("excluded_from_rankings"):
                out[w] = inf.get("why") or "infrastructure"
    except Exception:                                        # noqa: BLE001
        pass
    return out


def rank(trades: list, mint: str, *, limit: int = CANDIDATES) -> dict:
    """Group by wallet, rebuild each position, drop infrastructure, and
    keep the top `limit` by realised P&L. A wallet with no realised figure
    (never sold, or every sale unpriced) is counted, not ranked: it has no
    number to rank by, and a zero would be a claim."""
    by: dict = {}
    for t in trades:
        by.setdefault(t["wallet"], []).append(t)
    infra = _infrastructure(list(by))
    stats = [trader_stats(w, ts, mint) for w, ts in by.items()
             if w not in infra]
    measured = [s for s in stats if s["realised_usd"] is not None]
    measured.sort(key=lambda s: (-s["realised_usd"], s["wallet"]))
    top = measured[:max(0, int(limit))]
    for i, s in enumerate(top, 1):
        s["rank"] = i
    return {"rows": top,
            "traders": len(by),
            "measured": len(measured),
            "unmeasured": len(stats) - len(measured),
            "excluded": [{"wallet": w, "why": why}
                         for w, why in sorted(infra.items())][:20],
            "excluded_count": len(infra)}


# --------------------------------------------------------------- the run --

def _run_row(run_id: int) -> dict | None:
    r = engine.one("SELECT * FROM discovery_runs WHERE id=?", (run_id,))
    if not r or (r.get("source") or "") != RUN_SOURCE:
        return None
    return r


@safe(None)
def recent_run(chain: str, token: str, *, max_age: int = REUSE_SECONDS):
    """The newest finished run of this token younger than `max_age`."""
    return engine.one(
        "SELECT id FROM discovery_runs WHERE source=? AND chain=? AND token=? "
        "AND status='done' AND started_at>=? ORDER BY id DESC LIMIT 1",
        (RUN_SOURCE, chain, norm_address(chain, token), _now() - max_age))


@safe(None)
def open_run(chain: str, token: str, *, source: str = "DASHBOARD",
             identity: dict | None = None,
             requested_by=None) -> int | None:
    """A discovery_runs row, opened before any work so a crash is a FAILED
    run rather than nothing. Through `wallet_discovery.start_run` (one
    INSERT for every kind of run), then stamped TOPTRADERS -- start_run
    only knows TELEGRAM/DASHBOARD, and who asked is still in the identity
    columns."""
    from services import wallet_discovery as _wd
    run_id = _wd.start_run(chain, token, requested_by=requested_by,
                           source=source, identity=identity,
                           token_context={"kind": "top_traders",
                                          "asked_from": source})
    if run_id:
        engine.execute("UPDATE discovery_runs SET source=? WHERE id=?",
                       (RUN_SOURCE, run_id), write=True)
    return run_id


def adopt(run_id: int, chain: str, token: str, rows: list,
          symbol: str | None = None) -> dict:
    """Every candidate through the Discovery pipeline: a sighting with its
    performance on this token, and a history read at the discovery
    priority. The queue cap is `wallet_backfill.request`'s own -- a
    refusal comes back as NOT_QUEUED and is recorded on the row, never
    reported as queued."""
    try:
        from services import wallet_backfill as _bf
        from services.wallet_discovery import DISCOVERY_BACKFILL_PRIORITY
    except Exception:                                        # noqa: BLE001
        _bf, DISCOVERY_BACKFILL_PRIORITY = None, 3
    observed = queued = 0
    for r in rows:
        w = r["wallet"]
        evidence = {
            "run_id": run_id, "scan_source": RUN_SOURCE, "role": "trader",
            "category": "top_trader", "rank": r.get("rank"),
            "selected_because": ["top realised P&L on this token"],
            "realised_usd": r.get("realised_usd"),
            "return_pct": r.get("return_pct"),
            "invested_usd": r.get("invested_usd"),
            "trades": r.get("trades"), "buys": r.get("buys"),
            "sells": r.get("sells"), "hold_seconds": r.get("hold_seconds"),
            "still_holding": r.get("still_holding"),
            "priced_share": r.get("priced_share"),
        }
        oid = registry.observe(
            chain, w, source=OBSERVE_SOURCE, token=token, symbol=symbol,
            event_type="top_trader", confidence=r.get("confidence"),
            position_state=r.get("status"),
            evidence={k: v for k, v in evidence.items() if v is not None},
            data_quality=r.get("confidence"))
        if oid is not None:
            observed += 1
        state = None
        if _bf is not None:
            try:
                got = _bf.request(chain, w,
                                  priority=DISCOVERY_BACKFILL_PRIORITY,
                                  reason=f"top traders run #{run_id}",
                                  requested_by="discovery")
                state = got.get("state")
                if state in (_bf.QUEUED, _bf.RUNNING):
                    queued += 1
            except Exception:                                # noqa: BLE001
                state = None
        r["backfill_state"] = state
    return {"observed": observed, "queued": queued}


async def execute(run_id: int, chain: str, token: str) -> dict:
    """Walk, price, rank, adopt, store. Never raises: a failure is a FAILED
    run with its reason, which is what Scan History and the page show."""
    from services import wallet_discovery as _wd
    began = time.time()
    key = (chain, token)
    _ACTIVE.add(key)
    try:
        walk = await walk_solana(token)
        cov = walk["coverage"]
        if walk["state"] != OK:
            out = {"state": walk["state"], "why": walk.get("why"),
                   "coverage": cov, "rows": []}
            _wd.finish_run(run_id, counts={}, stages={"top_traders": out},
                           provider_calls=cov.get("provider_calls") or 0,
                           duration_ms=int((time.time() - began) * 1000),
                           status=_wd.FAILED,
                           error=str(walk.get("why") or walk["state"])[:300])
            return {"run_id": run_id, **out}
        legs = legs_of(walk["txs"], token)
        trades = await price_legs(legs)
        ranked = rank(trades, token)
        cov.update({"trades": len(trades),
                    "unpriced_trades": sum(1 for t in trades
                                           if t["usd"] is None),
                    "traders": ranked["traders"]})
        symbol = _symbol(chain, token)
        pipe = adopt(run_id, chain, token, ranked["rows"], symbol=symbol)
        out = {"state": OK, "why": None, "coverage": cov,
               "rows": ranked["rows"], "measured": ranked["measured"],
               "unmeasured": ranked["unmeasured"],
               "excluded": ranked["excluded"],
               "excluded_count": ranked["excluded_count"],
               "observed": pipe["observed"], "queued": pipe["queued"]}
        _wd.finish_run(
            run_id,
            counts={"analysed": ranked["traders"],
                    "qualified": len(ranked["rows"]),
                    "excluded": ranked["excluded_count"],
                    "usable": ranked["measured"],
                    "enriched": pipe["queued"]},
            stages={"top_traders": out},
            provider_calls=cov.get("provider_calls") or 0,
            duration_ms=int((time.time() - began) * 1000))
        if symbol:
            _wd.set_token(run_id, symbol=symbol,
                          token_context={"kind": "top_traders"})
        return {"run_id": run_id, **out}
    except Exception as e:                                   # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:200]}"
        print("[toptraders]", why)
        _wd.finish_run(run_id, counts={},
                       stages={"top_traders": {"state": FAILED, "why": why,
                                               "rows": []}},
                       duration_ms=int((time.time() - began) * 1000),
                       status=_wd.FAILED, error=why)
        return {"run_id": run_id, "state": FAILED, "why": why, "rows": []}
    finally:
        _ACTIVE.discard(key)


def _symbol(chain: str, token: str) -> str | None:
    try:
        from services import query_service as _qs
        return ((_qs.token_labels([(chain, token)]) or {})
                .get((chain, token)) or {}).get("symbol")
    except Exception:                                        # noqa: BLE001
        return None


def busy() -> bool:
    return bool(_ACTIVE)


def release(chain: str, token: str) -> None:
    """Give back a claim `start` made for a run that never got going."""
    _ACTIVE.discard((chain, norm_address(chain, token)))


def start(chain: str | None, token: str, *, source: str = "DASHBOARD",
          identity: dict | None = None, requested_by=None,
          fresh: bool = False) -> dict:
    """Open (or reuse) a run. Returns {"state", "run_id", "reused", "why"}.

    The caller decides how to run it: the dashboard spawns `execute` and
    returns at once; Telegram awaits it behind a progress message.
    """
    token = (token or "").strip()
    chain = chain_of(token, chain)
    ok, why = supported(chain)
    if not ok:
        return {"state": UNSUPPORTED, "chain": chain, "why": why}
    if not token:
        return {"state": FAILED, "why": "a token contract address is required"}
    if token.lower().startswith("0x"):
        # "solana" typed beside an EVM address: walking Helius for it would
        # spend calls to learn nothing.
        return {"state": FAILED, "chain": chain,
                "why": "that is an EVM address, not a Solana mint"}
    token = norm_address(chain, token)
    if not fresh:
        prior = recent_run(chain, token)
        if prior:
            return {"state": OK, "run_id": prior["id"], "reused": True,
                    "chain": chain, "token": token}
    if busy():
        return {"state": BUSY, "chain": chain, "token": token,
                "why": "another top-traders walk is running; one at a time "
                       "keeps the Helius key the alerts use clear"}
    run_id = open_run(chain, token, source=source, identity=identity,
                      requested_by=requested_by)
    if not run_id:
        return {"state": FAILED, "why": "the store would not open a run"}
    _ACTIVE.add((chain, token))       # claimed now, released by execute
    return {"state": OK, "run_id": run_id, "reused": False, "chain": chain,
            "token": token}


def spawn(run_id: int, chain: str, token: str):
    """Run `execute` in the background (the dashboard's POST)."""
    coro = execute(run_id, chain, token)
    if SPAWN is not None:
        return SPAWN(coro)
    task = asyncio.ensure_future(coro)
    # Held until done: the loop keeps only a weak reference to a task, and
    # a walk collected half way is a run left "running" forever.
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


_TASKS: set = set()


# ------------------------------------------------------------------ reads --

def _backfill_states(chain: str, wallets: list) -> dict:
    if not wallets:
        return {}
    marks = ",".join("?" for _ in wallets)
    try:
        return {r["wallet"]: r for r in engine.query(
            f"SELECT wallet, state, finished_ts, reached_start FROM "
            f"wallet_backfills WHERE chain=? AND wallet IN ({marks})",
            (chain, *wallets)) or []}
    except Exception:                                        # noqa: BLE001
        return {}


def _quality(chain: str, wallets: list) -> dict:
    """Each wallet's verdicts from `wallet_quality`, over the ledger as it
    stands now (store only). A wallet the ledger has nothing on is absent:
    no word, rather than a word nobody measured."""
    out: dict = {}
    try:
        from services import wallet_quality as _wq
        for a, got in _wq.iter_wallets(chain, wallets):
            q = got.get("quality") or {}
            out[a] = {
                # How many trades the ledger holds for the wallet. Zero means
                # the verdicts below describe an empty book ("NEW"), which a
                # card must not print as if it were a finding.
                "ledger_trades": len((got.get("book") or {}).get("trades")
                                     or []),
                "evidence_state": q.get("evidence_state"),
                "trader_quality": q.get("trader_quality"),
                "concerns": q.get("concerns") or [],
                "characteristics": q.get("characteristics") or [],
                "behaviour": q.get("behaviour"),
                "signal_quality": q.get("signal_quality"),
                "wallet_data_confidence": q.get("data_confidence"),
            }
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders] quality", type(e).__name__, str(e)[:120])
    return out


@safe(None)
def result(run_id: int, *, with_quality: bool = True) -> dict | None:
    """A stored run, as both front ends show it. Reads the store only: no
    provider is called, so a dashboard GET and a Telegram page button cost
    nothing however often they are pressed."""
    r = _run_row(run_id)
    if not r:
        return None
    stages = engine.decode(r.get("stages")) or {}
    tt = stages.get("top_traders") or {}
    status = r.get("status") or "running"
    if status == "running" and (r.get("started_at") or 0) < _now() - STALE_RUNNING:
        status = "stalled"
    rows = [dict(x) for x in (tt.get("rows") or [])]
    chain = r.get("chain") or "solana"
    symbol = r.get("symbol") or _symbol(chain, r.get("token"))
    if rows:
        wallets = [x["wallet"] for x in rows]
        q = _quality(chain, wallets) if with_quality else {}
        bf = _backfill_states(chain, wallets)
        for x in rows:
            x.update(q.get(x["wallet"]) or {})
            x["in_ledger"] = bool((q.get(x["wallet"]) or {})
                                  .get("ledger_trades"))
            job = bf.get(x["wallet"])
            if job:
                x["backfill_state"] = job.get("state")
    return {"run_id": r["id"], "chain": chain, "token": r.get("token"),
            "symbol": symbol, "status": status,
            "state": tt.get("state") or ("RUNNING" if status == "running"
                                         else None),
            "why": tt.get("why") or r.get("error"),
            "started_at": r.get("started_at"),
            "finished_at": r.get("finished_at"),
            "coverage": tt.get("coverage"),
            "rows": rows,
            "candidates": len(rows),
            "candidate_cap": CANDIDATES,
            "measured": tt.get("measured"),
            "unmeasured": tt.get("unmeasured"),
            "excluded": tt.get("excluded") or [],
            "excluded_count": tt.get("excluded_count"),
            "observed": tt.get("observed"),
            "queued": tt.get("queued"),
            "budget": {"signature_calls": sig_calls(),
                       "newest_pages": newest_pages(),
                       "earliest_pages": earliest_pages(),
                       "page": PARSE_CHUNK, "signature_block": SIG_BLOCK},
            "note": ("Ranked by realised P&L on this token only. These are "
                     f"{CANDIDATES} candidates for the wallet pipeline, not "
                     f"{CANDIDATES} good wallets: each wallet's quality comes "
                     "from its own ledger history.")}


def runs(limit: int = 20, offset: int = 0) -> dict:
    """Recent top-traders runs, newest first (Scan History's own reader)."""
    from services import wallet_discovery as _wd
    page = _wd.runs_page(source=RUN_SOURCE, limit=limit, offset=offset,
                         order="desc")
    return {"runs": page.get("rows") or [], "total": page.get("total") or 0}


async def run(chain: str | None, token: str, *, source: str = "TELEGRAM",
              identity: dict | None = None, requested_by=None,
              fresh: bool = False) -> dict:
    """Start (or reuse) and finish one run, returning the stored result
    plus the start state. What Telegram awaits behind its progress
    message."""
    st = start(chain, token, source=source, identity=identity,
               requested_by=requested_by, fresh=fresh)
    if st["state"] != OK:
        return st
    if not st.get("reused"):
        await execute(st["run_id"], st["chain"], st["token"])
    got = result(st["run_id"]) or {}
    return {**got, "reused": bool(st.get("reused")), "start": st["state"]}


# ----------------------------------------------------------------- export --

EXPORT_COLUMNS = [
    ("rank", "rank"), ("wallet", "wallet"), ("chain", "chain"),
    ("realised_usd", "realised_pnl_usd_on_token"),
    ("return_pct", "return_pct_on_token"),
    ("invested_usd", "invested_usd"), ("proceeds_usd", "proceeds_usd"),
    ("unbacked_proceeds_usd", "proceeds_of_unknown_cost_usd"),
    ("avg_entry_usd", "avg_entry_usd"), ("avg_exit_usd", "avg_exit_usd"),
    ("buys", "buys"), ("sells", "sells"), ("trades", "trades"),
    ("status", "status"), ("hold_seconds", "hold_seconds"),
    ("first_ts", "first_trade"), ("last_ts", "last_trade"),
    ("best_trade_usd", "best_trade_usd"), ("worst_trade_usd", "worst_trade_usd"),
    ("priced_share", "priced_share"), ("confidence", "on_token_confidence"),
    ("unbacked_sells", "sells_beyond_window"),
    ("evidence_state", "evidence_state"), ("trader_quality", "trader_quality"),
    ("concerns", "concerns"), ("characteristics", "characteristics"),
    ("behaviour", "behaviour"), ("signal_quality", "signal_quality"),
    ("wallet_data_confidence", "wallet_data_confidence"),
    ("backfill_state", "history_read"),
]


def export(run_id: int, fmt: str = "csv") -> tuple | None:
    """(body, media type, filename) for a stored run, or None. CSV and
    XLSX through `wallet_export`'s own writers, so an unknown cell is EMPTY
    -- never a zero a spreadsheet would sum."""
    from services import wallet_export as _we
    res = result(run_id)
    if res is None:
        return None
    rows = []
    for r in res.get("rows") or []:
        row = {**r, "chain": res.get("chain")}
        for k in ("concerns", "characteristics"):
            if isinstance(row.get(k), list):
                row[k] = ", ".join(row[k]) or None
        rows.append(row)
    name = f"top-traders-{res.get('symbol') or str(res.get('token'))[:8]}-run{run_id}"
    if fmt == "xlsx":
        if not _we._xlsx_ready():
            return None
        return (_we._xlsx(rows, EXPORT_COLUMNS, "Top traders"),
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet", f"{name}.xlsx")
    if fmt == "csv":
        return _we._csv(rows, EXPORT_COLUMNS), "text/csv", f"{name}.csv"
    return None
