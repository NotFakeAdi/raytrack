"""RayTrack — Helius webhook receiver -> Telegram alerts.

Policy (set in config / env):
  A-tier  : every buy >= MIN_BUY_SOL fires immediately.
  B-tier  : silent alone; surfaces only inside a conviction cluster.
  Cluster : CLUSTER_MIN_WALLETS distinct wallets buying one mint inside
            CLUSTER_WINDOW_MIN, re-alerting once at CLUSTER_ESCALATE_AT.
  Follow-up: OFF unless the room turned tracking on for that token. An alert
            is a signal, not a subscription -- see services/tracking_service.

An alert used to buy six market reads and up to six Telegram replies whether
anybody wanted them or not. Now the recurring work is something a person asks
for, per token, per room, with an expiry; `run_tracking` below is the only
recurring paid work left, and a pass with nothing due is one indexed query.
"""
import hmac
import asyncio, json, os, time, httpx
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse

import config, db, alerts, enrich, store, commands
import personal
import flows

# Before anything can log: every secret in the environment is masked out of
# stdout and stderr (see audit/redact.install_log_redaction).
from audit.redact import install_log_redaction, redact
install_log_redaction()
import pathlib

import access
import usage
import changelog
from audit import market as audit_market
from audit import chains as audit_chains
from audit import evm as audit_evm
from audit.helius import Helius
from audit.solana import SolanaAdapter
from audit.gmgn import wallet_records as gmgn_records
from audit import store as audit_store
import holders
import repairs
import intro
from data import store as datastore
from data import performance as dataperf
from data import followup as datafollowup
from data import record as datarecord
from services import tracking_service
from services import wallet_intel, wallet_tracking
from audit import chart as audit_chart
from audit import render as audit_render
from audit import watch
from config import WEBHOOK_SECRET, TG_SECRET, CHAT_IDS

client: httpx.AsyncClient | None = None
_worker: asyncio.Task | None = None
_deploy_worker: asyncio.Task | None = None
_autonomous_worker: asyncio.Task | None = None
_patterns_worker: asyncio.Task | None = None
_dqueue_worker: asyncio.Task | None = None
_learning_worker: asyncio.Task | None = None
_nansen_worker: asyncio.Task | None = None
_ops_worker: asyncio.Task | None = None
# The wallet-first pass. A module-level handle because the ops
# registry watches the LIVE task, and a local would leave it
# reporting None for ever -- the corpse-watching failure the
# registry itself exists to catch.
_alpha_worker: asyncio.Task | None = None
# The one worker whose handle never reached module scope. It was assigned
# inside `lifespan` without being declared global, so it was a LOCAL of
# that generator: nothing outside could see it, and the worker registry
# reported it as "not registered" on the first live read. The generator
# stays suspended at its yield, so the task was held and the worker ran --
# which is why it went unnoticed, and why a restart would have created a
# second task while the first kept going.
_backfill_worker: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client, _worker, _deploy_worker, _autonomous_worker
    global _patterns_worker, _learning_worker, _nansen_worker
    global _ops_worker, _backfill_worker, _alpha_worker, _dqueue_worker
    db.init()
    store.load_settings()
    # The durable store, opened and migrated on every boot. Idempotent, and it
    # cannot fail the boot: a Postgres that is unreachable, or simply not
    # provisioned yet, logs and is skipped. The bot alerted for months without
    # any of this and must keep being able to.
    try:
        _data = datastore.setup()
        print(f"[boot] data store: {_data.get('backend')} "
              f"({_data.get('tables', 0)} tables"
              + (f", {len(_data['errors'])} errors" if _data.get("errors") else "")
              + ")")
    except Exception as e:
        print("[boot] data store unavailable:", type(e).__name__, str(e)[:120])
    # Connection-level retries, and a keep-alive short enough that the pool does
    # not hand out a connection the far end has already closed. A bare
    # AsyncClient() retries nothing: the first call after an idle spell fails,
    # the next one opens a fresh connection and works, and every caller here
    # treats a failure as an answer -- which is how a slow moment became "that
    # address has no trading pool" for a token that had one.
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=8.0),
        transport=httpx.AsyncHTTPTransport(retries=2),
        limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=15.0),
    )
    a, b = store.counts()
    print(f"[boot] tracking {a + b} wallets ({a} A / {b} B), "
          f"min_buy={config.MIN_BUY_SOL} SOL, "
          f"cluster>={config.CLUSTER_MIN_WALLETS} in {config.CLUSTER_WINDOW_MIN}m, "
          f"follow-up {config.FOLLOWUP_MIN}m (tracked tokens only), "
          f"routing to {len(CHAT_IDS)} chat(s)")
    try:
        print(f"[boot] tracking subscriptions active: "
              f"{tracking_service.health().get('active', 0)}, "
              f"passive alert horizons: "
              f"{[h[0] for h in datarecord.repo.perf_horizons()]}")
    except Exception as e:
        print("[boot] tracking unavailable:", type(e).__name__, str(e)[:100])
    # Publish the command menu on every boot. It is what Telegram autocompletes,
    # and keeping it in step with the router by hand did not work: removed
    # commands lingered in the menu and new ones never appeared.
    asyncio.create_task(_publish_commands())
    # Push the address list to Helius on every boot.
    #
    # Alerts and token watches both ride one Helius webhook, and that webhook
    # belongs to the API key's account. Rotating the key -- which is the normal
    # thing to do when one runs out of credits -- moves the bot to an account
    # with no webhook on it, and nothing here noticed: sync only ran when a
    # wallet or a watch changed, so the bot would sit silent until somebody
    # happened to add one, with every other sign of health intact.
    # The wallet-first engine hangs off the durable write path. Set at
    # startup rather than imported by `data/`, so the store still works
    # with `services/` deleted -- the additive guarantee this rests on.
    try:
        from services import wallet_alpha
        wallet_alpha.install()
        print('[boot] wallet-first engine installed')
    except Exception as e:
        print('[boot] wallet-first engine NOT installed',
              type(e).__name__, e)
    asyncio.create_task(_reclaim_store_space())
    _alpha_worker = asyncio.create_task(wallet_alpha_worker())
    asyncio.create_task(_sync_webhook_on_boot())
    asyncio.create_task(_learn_own_name())
    asyncio.create_task(_register_telegram_webhook())
    asyncio.create_task(_announce_release())
    # Close out any scan the previous process died holding, so a frozen progress
    # bar from a crash or a hard redeploy does not sit there forever.
    asyncio.create_task(_warm_chart())
    asyncio.create_task(_explain_addressing())
    asyncio.create_task(_recover_scans())
    _worker = asyncio.create_task(followup_worker())
    # The handle is KEPT, like followup_worker's above. `create_task` returns a
    # task the event loop holds only weakly once it is not scheduled, so a
    # fire-and-forget loop can be collected mid-flight -- the asyncio docs say
    # to save the reference for exactly this reason. It also means this one can
    # be cancelled on shutdown instead of being torn down mid-pass, which is
    # the common case here because a redeploy is how this process usually ends.
    _deploy_worker = asyncio.create_task(deployintel_worker())
    # v35: bounded wallet-history backfills, one at a time, only for wallets
    # somebody asked about. Idle it is one indexed query every few seconds,
    # and a deploy with no provider keys runs every job to FAILED/UNAVAILABLE
    # with the env var named -- it cannot fail the boot.
    _backfill_worker = asyncio.create_task(backfill_worker())
    # The autonomous intelligence engine, beside the bot rather than inside it.
    #
    # It is started here like any other worker and is a dependency of NOTHING:
    # no command imports it, and `AUTONOMOUS_ENGINE=0` makes its loop idle
    # without touching the store, which is what proves the rest of the product
    # does not rest on it. It observes, investigates and decides; it does not
    # deliver. Delivery is the gate the bot already owns, installed below and
    # off until somebody turns it on.
    _autonomous_worker = asyncio.create_task(autonomous_worker())
    # The pattern research layer, beside the engine rather than inside it.
    # Its own task and its own switch: mining is a different amount of work
    # from watching, and an operator has to be able to stop one without
    # stopping the other.
    _patterns_worker = asyncio.create_task(patterns_worker())
    # The handle is kept like every other worker's: a bare create_task
    # has its only reference dropped and can be garbage collected mid-run.
    _dqueue_worker = asyncio.create_task(discovery_queue_worker())
    _learning_worker = asyncio.create_task(learning_worker())
    # Optional and OFF by default. The task is always created and the
    # loop inside it returns immediately while the switch is off, so
    # "is it running" and "is it enabled" stay two separate questions.
    _nansen_worker = asyncio.create_task(nansen_worker())
    # The operations layer. Started last because it WATCHES the others:
    # registering a worker before its task exists would record a handle
    # that is always None and report every worker as unregistered.
    #
    # Registration is what makes a restart possible at all. The restart
    # callables below are source code, written here, closing over the
    # module globals -- there is no path from a database row or a model to
    # starting a task, which is the §17 boundary and the reason `ops/`
    # cannot start anything it was not told about at boot.
    _ops_worker = asyncio.create_task(ops_worker())
    _register_workers()
    yield
    if _ops_worker:
        _ops_worker.cancel()
    if _patterns_worker:
        _patterns_worker.cancel()
    if _learning_worker:
        _learning_worker.cancel()
    if _nansen_worker:
        _nansen_worker.cancel()
    if _autonomous_worker:
        _autonomous_worker.cancel()
    if _backfill_worker:
        _backfill_worker.cancel()
    # Shutdown. Anything the per-buy coalescing was holding is written first --
    # a graceful stop should lose nothing, and a redeploy is the common case.
    try:
        watch.flush()
        usage.flush()
    except Exception as e:
        print("[shutdown] flush", type(e).__name__, e)
    # Running scans are told before the process goes, so a redeploy does not
    # leave a progress bar frozen mid-scan looking like a hang.
    try:
        from audit.command import abort_inflight
        await asyncio.wait_for(abort_inflight("the bot restarted"), timeout=5)
    except Exception:
        pass
    if _worker:
        _worker.cancel()
    if _deploy_worker:
        _deploy_worker.cancel()
    await client.aclose()
    db.close()


async def _explain_addressing() -> None:
    """Ask whether to tell the groups where plain commands cannot reach us.

    This is the only way that news can travel: Telegram withholds unaddressed
    commands from a privacy-mode bot that is not an admin, so the bot never
    learns somebody typed one and cannot notice its own silence. Speaking first
    is the whole remedy.

    But speaking first means walking into other people's rooms uninvited, so it
    is proposed rather than sent -- the owner sees the exact text and the exact
    list, and presses the button or does not.
    """
    await asyncio.sleep(25)
    if config.BOT_READS_ALL:
        return
    targets = []
    for row in access.chats():
        cid = row.get("id")
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid in CHAT_IDS or cid > 0:      # home rooms, and DMs, are unaffected
            continue
        # A week, so a group that has been told is not told again on every
        # redeploy, and one that has forgotten hears it again eventually.
        if time.time() - access.told(cid, "addressing") < 7 * 86400:
            continue
        try:
            me = await commands.tg(client, "getChatMember", chat_id=cid,
                                   user_id=int(config.TELEGRAM_TOKEN.split(":")[0]))
            status = (((me or {}).get("result") or {}).get("status") or "")
            if status in ("administrator", "creator"):
                continue          # plain commands already work there
            targets.append(cid)
        except Exception as e:
            print("[addressing]", cid, type(e).__name__, e)

    if targets:
        await commands.propose_broadcast(
            client, "addressing", intro.addressing_card(), targets,
            note="groups where plain commands cannot reach me")


async def _warm_chart() -> None:
    """Draw one throwaway chart at boot.

    Matplotlib builds a font cache the first time it renders, which took two
    seconds -- paid by whoever ran the first /price after a deploy, and paid
    again after every deploy. Paying it here means nobody waits for it.
    """
    await asyncio.sleep(5)
    try:
        rows = [(1_700_000_000 + i * 900, 1.0, 1.1, 0.9, 1.05, 1.0) for i in range(6)]
        await asyncio.to_thread(audit_chart._draw, rows, "WARM", "15m", None)
        print("[boot] chart renderer warm")
    except Exception as e:
        print("[boot] chart warm-up failed", type(e).__name__, e)


async def _recover_scans() -> None:
    try:
        from audit.command import recover_interrupted
        from commands import tg
        n = await recover_interrupted(client, tg)
        if n:
            print(f"[boot] closed {n} scan(s) interrupted by the last shutdown")
    except Exception as e:
        print("[boot] scan recovery failed:", type(e).__name__, e)


async def _publish_commands() -> None:
    """Publish the "/" menu. Never fatal: a stale menu still answers commands.

    Twice over: the public list for everyone, then public + admin commands
    scoped to each admin's own DM with the bot, so the people who have them
    can find them without a room of strangers being offered them.

    Telegram's answer is READ. One bad entry rejects the whole list, and this
    used to print "published" whatever came back.
    """
    try:
        from setup_telegram import ADMIN_COMMANDS, COMMANDS, payload
    except Exception as e:
        print("[boot] command list unreadable:", type(e).__name__, e)
        return
    url = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/setMyCommands"
    jobs = [("everyone", {"commands": payload(COMMANDS)})]
    for admin in sorted(config.ADMIN_IDS or ()):
        jobs.append((f"admin {admin}", {
            "commands": payload(COMMANDS + ADMIN_COMMANDS),
            "scope": {"type": "chat", "chat_id": int(admin)}}))
    for who, body in jobs:
        try:
            r = await client.post(url, json=body, timeout=20)
            got = r.json() or {}
            if got.get("ok"):
                print(f"[boot] published {len(body['commands'])} commands "
                      f"for {who}")
            else:
                # An admin who has never opened a DM with the bot has no chat
                # to scope to. Expected, and said rather than hidden.
                print(f"[boot] setMyCommands for {who} refused:",
                      got.get("description"))
        except Exception as e:
            print(f"[boot] setMyCommands for {who} failed:",
                  type(e).__name__, e)


# The interactive docs are OFF unless somebody turns them on.
#
# §45. FastAPI serves /docs, /redoc and /openapi.json unauthenticated by
# default, and this app is public-facing: every admin route, its parameters
# and its response schema were readable by anyone who could reach the host.
# Nothing secret is in there, which is exactly why it was easy to miss -- the
# value to an attacker is the map, and the only thing in front of the admin
# API is one token that memory says is short and guessable.
#
# Kept behind a switch rather than deleted, because they are genuinely useful
# locally and a developer who wants them should not have to patch the app.
_DOCS = os.getenv("ENABLE_API_DOCS", "").lower() in ("1", "true", "yes")

app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if _DOCS else None,
    redoc_url="/redoc" if _DOCS else None,
    openapi_url="/openapi.json" if _DOCS else None,
)


def _record_tx(tx: dict) -> None:
    """Keep the transaction itself in the permanent record.

    Nothing wrote the `transactions` table, so the automation, bot and
    arbitrage features had no samples in production -- while every tracked
    wallet's own signed transactions were arriving here and being dropped
    once their trade legs were read. Real rows only, from this payload: the
    wallet that paid the fee is the one that signed it. A sample of the
    wallet's activity (what the webhook delivers), never a reconstruction.
    """
    try:
        if not tx.get("feePayer") or not tx.get("timestamp"):
            return
        from types import SimpleNamespace
        from data import repo as _repo
        _repo.record_transaction(SimpleNamespace(
            chain="solana", tx_hash=tx["signature"],
            block_number=tx.get("slot"), ts=int(tx["timestamp"]),
            signer=tx["feePayer"], success=not tx.get("transactionError"),
            fee=tx.get("fee"), source="helius_webhook"))
    except Exception as e:                                   # noqa: BLE001
        print("[tx record]", type(e).__name__)


# A SOL price the bot read this recently is used to value a webhook leg;
# older, and the leg is stored unpriced rather than priced from a stale number.
LEG_PRICE_MAX_AGE = 1800

# A market reading this old still describes the trade. Past it the leg keeps
# its quantity and its price and carries NO market cap, because a cap from
# hours earlier stamped on a memecoin trade is a number nobody measured.
LEG_MARKET_MAX_AGE = 900


def _leg_market(mint: str) -> dict:
    """The last market reading the bot took for this mint, if it is recent.

    Read from the in-process market cache only. Nothing here fetches: the
    webhook path must not grow a provider call, and a leg with no cap is a leg
    with no cap.
    """
    try:
        from audit import market as _market
        hit = _market._cache.get(mint)
        if not hit or time.time() - hit[0] > LEG_MARKET_MAX_AGE:
            return {}
        row = hit[1] or {}
        return {"mcap": row.get("marketCap"), "liq": row.get("liquidityUsd"),
                "ts": int(hit[0]), "basis": "cached_reading"}
    except Exception:                                        # noqa: BLE001
        return {}


def _record_leg(leg: dict) -> None:
    """Keep a tracked wallet's trade -- buys AND sells -- in `trades`.

    Part 47. The webhook delivers every swap a tracked wallet makes, and each
    leg was written to the legacy event log only. `trades` got buys, and only
    those a watch alert fired on, so a position could never close: realised
    PnL, profit capture and a wallet's exits were unmeasurable for the very
    wallets the bot follows most closely. This is the data already in hand,
    persisted -- nothing fetched, nothing reconstructed.

    **What a leg is WORTH is not what it moved in SOL.** That was the whole of
    the valuation here and it is the same hole `audit/watch.py :: buys` was
    fixed for: a purchase paid in USDC, or in wrapped SOL the wallet already
    held, moves no lamports, so it arrived as the transaction FEE. In the
    alert path that produced a $14,000 buy sized at sixty-six cents; here it
    produced a COST BASIS of sixty-six cents, and every later sell of that
    position then reads as a twenty-thousand-fold return. `flows.py` sizes the
    payment from where the wallet ended up; this values it: stables at a
    dollar, SOL at a price the bot read in the last half hour, and a payment
    in some third token as UNPRICED -- which the position engine counts as
    quantity with no cost rather than as a free purchase.

    Idempotent on (chain, tx_hash, wallet, token, side), so a redelivered
    webhook is not a second trade.
    """
    try:
        from data import repo as _repo
        from data.models import Trade
        stable = float(leg.get("usd_quote") or 0.0)
        px = None
        hit = enrich._cache.get("__sol__")
        if hit and time.time() - hit[0] <= LEG_PRICE_MAX_AGE:
            px = (hit[1] or {}).get("p") or None
        # One valuation rule for the webhook and the history backfill
        # (`flows.value_leg`); only the price handed to it differs.
        usd, basis = flows.value_leg(leg, px)
        if basis == "native_price_unknown":
            basis = "sol_price_too_old"          # quantity kept, cost unknown
        sol_usd = (usd - stable) if (usd is not None and basis in (
            "sol_price", "sol_price+stablecoin")) else None
        qty = leg.get("qty")
        market = _leg_market(leg["mint"])
        _repo.ingest_trade(Trade(
            chain="solana", tx_hash=leg["sig"], wallet=leg["wallet"],
            token=leg["mint"], side=leg["side"], qty=qty, usd=usd,
            price_usd=(round(usd / qty, 12) if usd and qty else None),
            quote_symbol=("USD" if stable and not sol_usd else "SOL"),
            ts=int(leg.get("ts") or 0),
            venue=leg.get("venue"), source="helius_webhook"),
            mcap_usd=market.get("mcap"), liq_usd=market.get("liq"),
            market_ts=market.get("ts"), market_basis=market.get("basis"),
            slot=leg.get("slot"), usd_basis=basis)
    except Exception as e:                                   # noqa: BLE001
        print("[trade record]", type(e).__name__)


def _record_flows(tx: dict, read: dict) -> None:
    """The half of a tracked wallet's activity that is not a trade.

    Transfers, airdrops, claims and funding were parsed out of this payload
    and thrown away -- which is why `token_transfers` and `funding_edges` had
    no writer at all, and why "where did this wallet's money come from" could
    not be answered about the wallets the bot follows most closely.

    Deliberately AFTER the trade legs and deliberately separate: an airdrop is
    not trading capital, and a wallet that was handed a bag and sold it has
    not made a trading profit. Wrapped, like every other writer here, so a
    store that will not open costs a row rather than a webhook.
    """
    try:
        from data import repo as _repo
        for row in read.get("transfers") or []:
            _repo.record_flow("solana", row)
        for row in read.get("funding") or []:
            if row.get("asset") == "SOL" and row.get("usd") is None:
                hit = enrich._cache.get("__sol__")
                if hit and time.time() - hit[0] <= LEG_PRICE_MAX_AGE:
                    px = (hit[1] or {}).get("p") or 0.0
                    if px > 0:
                        row = {**row, "usd": round(row["amount"] * float(px), 2)}
            _repo.record_funding("solana", row)
    except Exception as e:                                   # noqa: BLE001
        print("[flow record]", type(e).__name__)


def parse(tx: dict) -> list[dict]:
    """Extract trade legs for tracked wallets in one transaction.

    Each leg carries the SOL moved, the token quantity, and the venue, so the
    alert card can show the whole trade rather than just its SOL side.

    The reading itself lives in `flows.py` now, alongside the transfers and
    funding out of the same payload -- and it reads the payment the way
    `audit/watch.py :: buys` does, which this did not. Sizing from the native
    balance change alone meant a purchase paid for in USDC, or in wrapped SOL
    the wallet already held, arrived as the transaction fee: the same bug that
    sized a $14,000 buy at sixty-six cents on the alert path, here quietly
    setting a position's cost basis.
    """
    return flows.legs(tx, personal.tracked_addresses("solana"))


def cooling(mint: str) -> bool:
    la = db.last_alert(mint)
    return bool(la and time.time() - la["ts"] < config.TOKEN_COOLDOWN_MIN * 60)


def _schedule(landed, mint, kind, tok, wallet, sol_spent):
    """Queue the outcome check, but only for rooms that asked to be told.

    This used to queue one unconditionally for every chat the card reached,
    which meant an automatic re-price and an automatic Telegram reply per alert
    per room whether anybody wanted them or not. That is the behaviour being
    removed: an alert is a signal, not a subscription.

    The table and the worker are untouched -- historical rows stay queryable
    and the delivery machinery that was hardened last release is exactly as it
    was. All that changed is who gets a row written for them.

    `chain` is passed to the gate because a mint is only unique within one, and
    these call sites are Solana's. Reading it off the token snapshot keeps that
    true if the legacy path ever reaches another chain.
    """
    if config.FOLLOWUP_MIN <= 0:
        return
    chain = (tok or {}).get("chain") or "solana"
    for chat_id, mid in landed:
        if mid and tracking_service.wants(chat_id, chain, mint):
            db.schedule_followup(mint, chat_id, mid, kind, tok.get("symbol"),
                                 wallet, tok.get("price_usd"), tok.get("mcap"),
                                 sol_spent, config.FOLLOWUP_MIN)


def _cluster_intel(members: list, tok: dict, sol_px: float) -> dict:
    """Score every wallet in a conviction cluster, not just the biggest one.

    §11 and §12 of the intelligence brief. Two things this must not do:

      - Silently ignore a wallet nobody can score. `aggregate` counts them and
        reports "2 of 3 scored", because "smart money 84" and "smart money 84
        over two of three wallets" are different claims and only one is true.
      - Let a cluster of wallets that funded each other look like three
        independent opinions. `relatedness` says how many of the pairs the
        store already links -- never that they share an owner, which
        intel/relations.py refuses to claim and so does this.

    Best-effort and swallowed: a cluster card has always gone out without any
    of this and still must.
    """
    try:
        from intel import signal, significance
    except Exception:
        return {}
    try:
        chain = "solana"
        mcap = (tok or {}).get("marketCap") or (tok or {}).get("fdv")
        liq = (tok or {}).get("liquidityUsd")
        vol = (tok or {}).get("volume24h")
        events = []
        for m in members:
            wallet = m.get("wallet") or ""
            usd = (m.get("sol") or 0) * (sol_px or 0)
            q = signal.wallet_quality(chain, wallet)
            buy = significance.score(
                buy_usd=usd or None, mcap=mcap, liquidity=liq, volume24h=vol,
                wallet_worth=None, worth_kind=None,
                held_before=None, prior_txs=None,
                token_age_sec=None, age_basis=None)
            events.append({
                "wallet": wallet, "buy_usd": usd or None, "buy": buy,
                "quality": q if q.get("available") else None,
                "signal": signal.signal_score(
                    labels=["whale"], buy=buy,
                    quality=q if q.get("available") else None),
            })
        out = {"aggregate": signal.aggregate(events), "wallets": events}
        out["related"] = signal.relatedness(
            chain, [e["wallet"] for e in events])
        return out
    except Exception as e:
        print("[cluster intel]", type(e).__name__, str(e)[:100])
        return {}


async def evaluate(leg: dict) -> None:
    """Decide whether this leg is worth a message, then send it."""
    mint, wallet, side = leg["mint"], leg["wallet"], leg["side"]
    sol, qty = leg["sol"], leg.get("qty") or 0.0

    ts = int(leg.get("ts") or time.time())
    if side == "buy":
        members = db.cluster_for(mint, config.CLUSTER_WINDOW_MIN,
                                 config.CLUSTER_MIN_SOL)
        n = len(members)
        if n >= config.CLUSTER_MIN_WALLETS:
            prev = db.last_alert(mint)
            seen_n = prev["wallets"] if prev and prev["kind"] == "cluster" else 0
            escalate = n >= config.CLUSTER_ESCALATE_AT and n > seen_n
            if escalate or not cooling(mint):
                # Per person, from THEIR wallets only. A cluster card names
                # every member, and the members come from several people's
                # private lists -- one card for everybody would show each of
                # them the wallets the others track.
                mine: dict[int, dict] = {}
                for m in members:
                    for r in personal.recipients(m["wallet"], ts=ts):
                        slot = mine.setdefault(r["deliver_to"],
                                               {"r": r, "members": []})
                        slot["members"].append(m)
                sent_any = []
                tok = px = None
                bucket = ts // max(60, config.CLUSTER_WINDOW_MIN * 60)
                for to, slot in mine.items():
                    own = slot["members"]
                    if len(own) < config.CLUSTER_MIN_WALLETS:
                        continue
                    if tok is None:
                        tok = await enrich.token(client, mint)
                        px = await enrich.sol_price(client)
                    text = alerts.cluster(own, tok, px, escalate,
                                          db.first_seen(mint),
                                          intel=_cluster_intel(own, tok, px))
                    wallets = [m["wallet"] for m in own]
                    sent_any += await alerts.deliver(
                        client, text, mint, [slot["r"]],
                        event_id=f"cluster:{mint}:{len(own)}:{bucket}",
                        kind="cluster", leg=leg, cluster_n=len(own),
                        cluster_sol=sum(m["sol"] for m in own),
                        recheck=lambda r, ws=wallets: any(
                            personal.still_wants(r, w) for w in ws))
                if sent_any:
                    db.log_alert(mint, "cluster", n)
                    _schedule(sent_any, mint, "cluster", tok, None,
                              sum(m["sol"] for m in members))
                    return

    # Somebody switched alerts on for this wallet before this trade happened,
    # or nobody hears about it. That replaces the old tier gate ("A-tier
    # alerts, B-tier is cluster-only"), which decided on a rating nobody here
    # asked for.
    recips = personal.recipients(wallet, ts=ts)
    if not recips:
        return
    floor = min(config.MIN_BUY_SOL, config.MIN_SELL_SOL, 0.1)
    if sol < floor:
        return
    if cooling(mint):
        return

    tok = await enrich.token(client, mint)
    px = await enrich.sol_price(client)
    held = await enrich.holdings(client, wallet, mint)
    pos = db.position(wallet, mint)
    seen = db.first_seen(mint)
    vname = enrich.venue(leg.get("venue"))
    build = alerts.sell_card if side == "sell" else alerts.buy_card
    text = build(wallet, tok, sol, sol * px, qty, vname, pos, held, seen, px)
    landed = await alerts.deliver(
        client, text, mint, recips, event_id=f"{side}:{leg.get('sig')}:{wallet}",
        kind=side, wallet=wallet, leg=leg,
        recheck=lambda r: personal.still_wants(r, wallet))
    if landed:
        db.log_alert(mint, side, 1)
        if side == "buy":
            _schedule(landed, mint, "buy", tok, wallet, sol)


async def _announce_release() -> None:
    """Say what changed, once, to the chats this was built for.

    Compared against a version written on the volume rather than announced on
    every boot, so a restart, a crash loop or a scale event says nothing. Only a
    deliberate version bump speaks.

    If the file cannot be written the note is not sent at all: a changelog that
    might repeat itself every few minutes is worse than one that never arrives.
    """
    stamp = config.DATA_DIR / "version.json"
    try:
        last = json.loads(stamp.read_text(encoding="utf-8")).get("version")
    except Exception:
        last = None
    if last == changelog.VERSION:
        return

    # Claim the announcement, then check the claim held.
    #
    # A rolling deploy runs the old instance and the new one at the same time
    # for a few seconds. Both read the old version, both decided they were the
    # one to announce it, and the room got the same note twice. Writing a token
    # with the version and re-reading it after the settle means only whichever
    # wrote last speaks; the other finds a stranger's token and stays quiet.
    claim = f"{os.getpid()}-{time.time()}"
    try:
        stamp.write_text(json.dumps({"version": changelog.VERSION,
                                     "at": int(time.time()), "by": claim}),
                         encoding="utf-8")
    except Exception as e:
        print("[release] cannot record the version, so not announcing:", e)
        return

    # No version file is ambiguous: a brand new volume, or an existing
    # deployment upgrading to the first build that records one. The access list
    # tells them apart -- if this bot has been serving chats, this is an upgrade
    # and the notes are exactly what the room wants.
    if last is None and not (config.DATA_DIR / "access.json").exists():
        print(f"[release] fresh install on {changelog.VERSION}, staying quiet")
        return

    await asyncio.sleep(3)  # let the webhook and menu settle first
    try:
        held = json.loads(stamp.read_text(encoding="utf-8")).get("by")
    except Exception:
        held = claim
    if held != claim:
        print("[release] another instance is announcing this one, staying quiet")
        return
    # Only what has not been announced, oldest first, so a deploy that skipped
    # a release still tells the room about it in order -- and one that did not
    # skip anything does not repeat itself.
    for entry in changelog.since(last):
        for chat_id in CHAT_IDS:
            try:
                await commands.tg(client, "sendMessage", chat_id=chat_id,
                                  text=changelog.card(entry), parse_mode="HTML",
                                  disable_web_page_preview=True)
                print(f"[release] announced {entry['version']} in {chat_id}")
            except Exception as e:
                print("[release]", type(e).__name__, e)


async def _register_telegram_webhook() -> None:
    """Tell Telegram where to send updates, on every boot.

    setWebhook lived only in a hand-run script, so the bot depended on somebody
    having executed it against the right URL at some point in the past. If that
    registration is ever lost the bot goes completely deaf -- no commands, no
    buttons, no notice of being added to a group -- while the process stays up,
    /health stays green, and nothing in the logs says anything is wrong.

    That failure has not been observed on this bot. It is guarded against here
    because it is silent when it happens, which is the kind that costs a day.

    Registering it here makes a deploy sufficient. Existing updates are kept
    rather than dropped: a queue at boot is usually a restart, and the messages
    in it were addressed to a bot that was only briefly away.
    """
    if not config.PUBLIC_URL:
        print("[boot] telegram webhook NOT set: PUBLIC_URL is unset, "
              "so nothing will reach this bot")
        return
    await asyncio.sleep(1)
    payload = {"url": f"{config.PUBLIC_URL}/telegram",
               "allowed_updates": ["message", "edited_message", "callback_query",
                                   "my_chat_member"]}
    if TG_SECRET:
        payload["secret_token"] = TG_SECRET
    try:
        r = await commands.tg(client, "setWebhook", **payload)
        ok = (r or {}).get("ok")
        print(f"[boot] telegram webhook -> {config.PUBLIC_URL}/telegram : "
              f"{'ok' if ok else r}")
    except Exception as e:
        print("[boot] telegram webhook failed", type(e).__name__, e)


async def _learn_own_name(quiet: bool = False) -> None:
    """Ask Telegram what we are called, and whether it lets us hear a room.

    Needed to tell "/status@phookabot" -- addressed to us -- from the same
    command aimed at another bot in the same room. Guessing either way is wrong:
    assume it is ours and we answer for other bots, assume it is not and we
    ignore people talking directly to us.
    """
    try:
        me = await commands.tg(client, "getMe")
        name = ((me or {}).get("result") or {}).get("username") or ""
        if name:
            config.BOT_USERNAME = name
            config.BOT_READS_ALL = bool(
                ((me or {}).get("result") or {}).get("can_read_all_group_messages"))
            if not quiet:
                print(f"[boot] I am @{name} · plain group commands reach me: "
                      f"{config.BOT_READS_ALL}")
    except Exception as e:
        print("[boot] getMe failed", type(e).__name__, e)


def _wallet_alpha_health() -> dict:
    """What the supervisor needs to know about the wallet-first pass.

    `enabled` is derived from the store, not from a flag: the loop cannot
    do anything without a wallet universe, and "on but with nothing to
    track" is a different state from "off" -- which is the distinction
    every other health block here exists to preserve.
    """
    try:
        from data import universe as U
        counts = U.counts_by_status() or {}
        tracked = sum(counts.get(s, 0) for s in U.LIVE_STATES)
        return {"enabled": True, "tracked": tracked,
                "by_status": counts,
                "last_pass_ts": _alpha_beat[0] or None,
                "watches_open": len(U.watches(status="open", limit=500))}
    except Exception as e:                                   # noqa: BLE001
        return {"enabled": False, "error": type(e).__name__}


# When the wallet-first pass last completed. A list for the same reason
# `_worker_beat` is one: the worker writes it without a global.
_alpha_beat = [0.0]


async def wallet_alpha_worker() -> None:
    """Sections 9, 18 and 20: the loop running unattended.

    One pass every ten minutes. Not faster: every unit of work here is
    either free (a stored read) or a market call, and a watch whose expiry
    is ten minutes stale is not a worse answer -- it is the same answer,
    arrived at for less.

    `market_for` is passed in rather than imported by the evaluator, so the
    cost stays visible at the call site and the evaluator stays testable
    without a provider.
    """
    await asyncio.sleep(45)          # let the boot reclaim finish first
    from audit.market import market_for as _market_for
    from services import watch_evaluator

    async def market_for(chain, token):
        # The FULL chain, never `get_market`: anything user-visible uses
        # `market_for`, and a milestone is about as user-visible as it gets.
        # It is ASYNC and takes the shared client -- `(client, mint)`, not
        # `(token, chain=...)`, which is what the first version of this
        # worker got wrong on all three counts without any test noticing,
        # because only the running path would ever have found out.
        return await _market_for(client, token) or {}

    while True:
        try:
            r = await watch_evaluator.evaluate_due(market_for=market_for)
            if r.get("looked"):
                print("[wallet-alpha] watches", r)
            # Measure BEFORE judging. Probation reads these metrics, so a
            # pass that decided first would decide on yesterday's numbers --
            # or, on the first run, on none at all.
            from services import wallet_evaluator
            m = wallet_evaluator.evaluate_due()
            if m.get("measured"):
                print("[wallet-alpha] measured", m)
            p = watch_evaluator.evaluate_probation()
            if p.get("looked"):
                print("[wallet-alpha] probation", p)
            # Radar, on the same clock. It reads the deployments the bot
            # already collected and spends nothing, so it costs a pass
            # rather than a budget.
            from services import radar as _radar
            _radar.ensure_defaults()
            rd = _radar.run_once()
            if rd.get("matched") or rd.get("unfireable"):
                print("[wallet-alpha] radar", rd)
            # THE EXIT FROM THE FUNNEL. `run_once` promotes candidates
            # into `token_watches`; this is what turns a promotion into a
            # watch the judges actually sweep, and into a signal `ops/`
            # can route. Without it the radar found tokens and nothing
            # ever looked at a single trade on one.
            #
            # After the sweep, because it opens watches for what that
            # sweep just promoted, and bounded per pass -- each one
            # resolves a pool and reads a market cap.
            rw = await _radar.open_escalated_watches(client)
            if rw.get("opened") or rw.get("failed"):
                print("[wallet-alpha] radar watches", rw)
            # §16E. Volume that HELD, over the watches that sweep just
            # opened. Reads rows this bot already wrote -- one indexed
            # query per watched token, no provider call -- so it sits on
            # this pass rather than earning a clock of its own.
            # WHERE THE STUCK TOKENS TRADE. The source gate needs origin
            # AND a Raydium pool, and 638 tokens had the first and had
            # never been asked about the second. Thirty per call, four
            # calls a pass, newest-liquidity first.
            try:
                vn = await _radar.venue_pass(client)
                if vn.get("answered"):
                    print("[wallet-alpha] venues", vn)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] venue pass failed",
                      type(e).__name__, str(e)[:90])
            # §16C. Wallets that bought a watched token together.
            # Reads `trades` the webhook already wrote -- no provider
            # call -- so it rides the same pass.
            try:
                cp = await _radar.coordination_pass()
                if cp.get("groups"):
                    print("[wallet-alpha] coordination", cp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] coordination failed",
                      type(e).__name__, str(e)[:90])
            try:
                vp = await _radar.volume_pass()
                if vp.get("surging") or vp.get("sent"):
                    print("[wallet-alpha] volume", vp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] volume pass failed",
                      type(e).__name__, str(e)[:90])
            # WHO PAID DEXSCREENER. Three list endpoints, no key, no
            # per-token lookup -- the whole feed in one go, which is the
            # only reason it can sit beside a radar whose first stage
            # spends nothing. Asked for as "the main objective is to
            # watch dex": a token somebody paid to be found is a token
            # worth looking at even when the launch feed never caught it.
            # EACH FEED IN ITS OWN TRY, like the passes above. They shared
            # the pass's one handler, so anything raising before the
            # top/trending read skipped it silently -- and that read is
            # the radar's freshest market numbers.
            try:
                from services import dex_paid as _paid
                dp = await _paid.poll(client)
                if dp.get("written") or dp.get("failed"):
                    print("[wallet-alpha] dex paid", dp)
                # AND GIVE THEM A MARKET CAP. The paid feed reports who
                # spent, never what the pool is worth, so without this
                # they sit in the "unpriced" band where no size condition
                # can reach them -- honest, and useless. One batched call
                # per thirty tokens, only for the ones we have no fresh
                # reading for.
                dpp = await _paid.price(client)
                if dpp.get("priced"):
                    print("[wallet-alpha] dex paid priced", dpp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] dex paid failed",
                      type(e).__name__, str(e)[:90])
            # WHAT IS ACTUALLY TRADED, which the launch feed cannot see.
            # On the ten-minute pass rather than the one-minute one:
            # GeckoTerminal 429s past about thirty calls a minute and
            # `deploy_feed` already spends eight of them, while a top-
            # pools list does not change meaningfully in sixty seconds.
            try:
                from services import dex_seen as _seen
                ds = await _seen.poll(client,
                                      chains_on=_radar.enabled_chains())
                if ds.get("written") or ds.get("failed"):
                    print("[wallet-alpha] dex pools", ds)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] dex pools failed",
                      type(e).__name__, str(e)[:90])

            # Say it out loud, LAST. Everything above is the useful work
            # and is already durable; announcing is the part that may fail
            # without costing anything, so it goes at the end of the pass.
            from services import wallet_alpha_alerts
            a = await wallet_alpha_alerts.announce_pass({})
            if a.get("sent"):
                print("[wallet-alpha] alerts", a)
        except Exception as e:                               # noqa: BLE001
            print("[wallet-alpha] pass failed", type(e).__name__,
                  str(e)[:160])
        # Stamped even after a failed pass: the supervisor's question is
        # "is this worker alive", and a worker that is failing loudly every
        # ten minutes is alive. A stall is the silence, not the error.
        _alpha_beat[0] = time.time()
        await asyncio.sleep(600)


async def _reclaim_store_space() -> None:
    """Give the store its disk back, before anything else needs to write.

    The volume filled up and every write started failing. SQLite reports that
    as an exception per write, `repo.safe` turns each into a default, and the
    owner sees whatever sentence the caller had ready -- in the first case
    "Tracking could not be saved.", which is a true statement about the one
    thing that was not broken.

    Two reclaims, cheapest first:

    * TRUNCATE the write-ahead log. SQLite only recycles it when no reader is
      inside a transaction, and this process reads continuously, so the log
      can grow without ever being handed back. This returns real bytes to the
      filesystem and needs no space of its own to do it.

    * Drop `api_usage` rows past their retention window. That policy has
      existed since the table did, `usage.prune` implements it, a test covers
      it -- and NOTHING EVER CALLED IT. `db.prune()` in the follow-up worker
      is a different function on a different table, which is exactly why the
      gap survived: the call looked present at a glance.

    Order matters. A DELETE is a transaction and a transaction needs journal
    room, so on a volume at 100% the prune can only run after the checkpoint
    has freed some.
    """
    await asyncio.sleep(3)
    try:
        from data import engine as dataengine
        print("[boot] wal checkpoint", dataengine.checkpoint())
    except Exception as e:
        print("[boot] wal checkpoint failed", type(e).__name__, e)
    pruned = None
    try:
        from data import usage as datausage
        pruned = datausage.prune()
        print(f"[boot] api_usage pruned {pruned} rows")
    except Exception as e:
        # On a volume with nothing left, even a DELETE can fail: it is a
        # transaction and a transaction needs journal room. Recorded rather
        # than swallowed, because "the prune could not run" is the single
        # most useful sentence in that state.
        pruned = f"failed: {type(e).__name__}"
        print("[boot] api_usage prune failed", type(e).__name__, e)
    # THE RESCUE, if the store is wedged. At 0 bytes free nothing above can
    # work -- freeing space is a transaction and a transaction needs journal
    # room -- so the only lever left is DROP TABLE, which unlinks a page tree
    # instead of journalling a row at a time. Guarded to run once ever: the
    # file does not shrink afterwards, so "still full" would be true on every
    # subsequent boot and each one would destroy fresh checkpoints.
    try:
        from data import engine as dataengine, retention as dataretention
        if (dataengine.disk() or {}).get("state") == "FULL":
            from data import store as ds
            rescue = dataretention.emergency_drop_checkpoints()
            print("[boot] store FULL -- emergency drop:", rescue)
            ck = dataengine.checkpoint()
            print("[boot] wal checkpoint (retry)", ck)
            # Into /health, not only the log. The first attempt failed with
            # an OperationalError that went nowhere a person could read it.
            ds.note_reclaim({"rescue": rescue, "checkpoint": ck})
            try:
                # IN A THREAD. `engine.execute` is synchronous, so a
                # 50,000-row DELETE runs ON THE EVENT LOOP and takes
                # the health route with it -- Railway answered 502 for
                # the whole reclaim window on the .256 deploy, which
                # reads as a failed deploy and is really a blocked
                # loop. `create_task` never helped: the work was async
                # in name only. `data/engine.py` already measures table
                # counts in a thread for exactly this reason.
                got = await asyncio.to_thread(dataretention.run_all)
                ds.note_reclaim({"retention": got})
            except Exception as e:
                ds.note_reclaim({"retention": f"failed: {type(e).__name__}"})
    except Exception as e:
        print("[boot] emergency reclaim failed", type(e).__name__, e)

    # THE ONE-SHOT REBUILD, and it only happens if somebody asked for it.
    #
    # A deleted row does not shrink a SQLite file: the page goes on the
    # freelist and is reused, so the store stays at its high-water mark
    # for ever. Production measured 5,411MB against roughly 1,400MB of
    # live data in its five biggest tables -- the rest is the ground left
    # behind by 1.95M checkpoints and 2.69M outcomes that retention has
    # already deleted. On a volume billed by the gigabyte that is most of
    # the bill, and buying a larger plan does not touch it.
    #
    # NOT AUTOMATIC. VACUUM is safe -- it writes a new file and swaps, so
    # an interrupted one leaves the original intact -- but it holds the
    # store's single connection for minutes, and every webhook, worker
    # and dashboard read queues behind it. A deploy is already a restart,
    # so setting STORE_VACUUM=1 picks that window on purpose. It runs on
    # the first boot that sees the flag and marks itself done; afterwards
    # the file is in INCREMENTAL mode and `retention.incremental_reclaim`
    # keeps it trim on the ordinary pass, with no long lock and no second
    # rebuild ever needed.
    if os.getenv("STORE_VACUUM", "").strip() in ("1", "true", "yes"):
        try:
            from data import retention as dataretention, store as ds3
            got = await asyncio.to_thread(dataretention.vacuum)
            print("[boot] store vacuum", got)
            ds3.note_reclaim({"vacuum": got})
        except Exception as e:                               # noqa: BLE001
            print("[boot] store vacuum failed", type(e).__name__, e)

    try:
        from data import engine as dataengine, store as datastore
        ck = dataengine.checkpoint()
        disk = dataengine.disk()
        print("[boot] store disk", disk)
        datastore.note_reclaim({"pruned": pruned, "after": ck, "disk": disk})
    except Exception:
        pass

    # WHICH table, not just how full. A COUNT over every table of a
    # four-gigabyte store is seconds of work, so it runs in a thread and
    # only ever writes to a cache `/health` reads -- measuring the problem
    # must not become a second one.
    try:
        from data import store as datastore
        rows = await asyncio.to_thread(datastore.measure_tables)
        print("[boot] biggest tables", dict(list(rows.items())[:8]))
    except Exception as e:
        print("[boot] table measure failed", type(e).__name__, e)


async def _sync_webhook_on_boot() -> None:
    await asyncio.sleep(2)  # let the client settle before a 40s call
    try:
        print("[boot]", await commands.sync_webhook(client))
    except Exception as e:
        print("[boot] webhook sync failed", type(e).__name__, e)


_holder_seen: dict = {}
_identity_at = [0.0]


# When the follow-up worker last completed a pass. A list rather than a bare
# float so the worker can write it without a global declaration.
_worker_beat = [0.0]


# When `api_usage` was last pruned. A list for the same reason
# `_worker_beat` is one: the worker writes it without a global.
_usage_pruned = [0.0]


# When tracking shipped (commit 099ebf1, 2026-09-09 08:06 IST).
#
# Every follow-up queued before this moment was created by the old automatic
# behaviour -- nobody chose it, and it would render the LEGACY follow-up card
# against price and market cap captured by an alert from before any of this.
# Dropping a card in that old shape into a freshly configured tracking setup
# is confusing even when the token happens to be tracked now, so the whole
# pre-tracking backlog is closed rather than only the untracked part of it.
#
# A fixed timestamp rather than a flag, so it is one-time by construction: it
# cannot fire twice, cannot be reset by a restart, and stops applying to
# anything created from here on.
TRACKING_EPOCH = 1788921364


def drain_untracked_followups(limit: int = 200) -> int:
    """Close every queued follow-up nobody subscribed to. Idempotent.

    Seven of these were already queued when tracking shipped, each due to
    re-price a token and interrupt a room that never asked for it. Waiting for
    them to come due and refusing them there would work, but it leaves the
    backlog sitting in /health looking like an outstanding obligation for
    however long the longest one has left.

    Not a migration and not a one-off script: it runs every pass, so a room
    that stops tracking today has whatever was queued yesterday closed within
    the minute rather than arriving after it asked the bot to stop.

    Two queries, not one per row -- `tracked_tokens` reads the whole
    entitlement set at once, which is the same N+1 the dashboard work spent a
    release removing.

    Rows are CLOSED, never deleted: `status='untracked'` with a NULL
    `sent_ts`, so "how many did the tracking change stop" stays answerable.
    """
    rows = db.open_followups(limit=limit)
    if not rows:
        return 0
    live = tracking_service.tracked_tokens()
    n = 0
    for r in rows:
        legacy = (r.get("created_ts") or 0) < TRACKING_EPOCH
        if legacy or (r["chat_id"], "solana", r["mint"]) not in live:
            db.followup_untracked(r["id"])
            n += 1
    return n


# Every active watch gets a market reading at least this often, and at most
# this many are read per pass (oldest reading first). DexScreener, Jupiter and
# GeckoTerminal are keyless and free; thirty reads every five minutes is a
# rounding error on any of them.
WATCH_MARKET_EVERY = 300
WATCH_MARKET_CAP = 30
# When a read last FAILED, per mint. A token no index knows stores nothing,
# so without this it looked never-read on every pass and took a slot ahead
# of every readable token. In-process: a restart simply tries it again.
_watch_market_failed: dict[str, float] = {}


async def refresh_watch_markets(client, market_for, *, now: float | None = None,
                                every: int = WATCH_MARKET_EVERY,
                                cap: int = WATCH_MARKET_CAP) -> dict:
    """A stored market reading for every running watch, every few minutes.

    Reported with two screenshots: all six watchboard cards STALE or NO DATA,
    Change NOT MEASURED, and a watched token's own page with no current MC,
    no liquidity and an empty chart -- three days into a seven-day watch.
    Nothing re-read a watched token's market: readings were stored by scans,
    alert follow-ups and /track subscriptions only, so a watch that had not
    alerted kept the cap it was watched at and nothing else. The one token
    checked answered DexScreener at once.

    A token whose latest stored reading is younger than `every` is skipped --
    whoever stored it (a scan, a follow-up, this) -- so a restart does not
    re-read the board. A failed read stores nothing, never a zero.
    `market_for` is passed in so this is testable without a network.
    """
    from data import repo as _repo
    from services import watch_service as _ws
    now = now or time.time()
    rows = [w for w in (_ws.listing().get("watches") or [])
            if (w.get("seconds_left") or 0) > 0 or (w.get("until") or 0) > now]
    if not rows:
        return {"due": 0, "stored": 0, "failed": 0}
    snaps = _repo.latest_snapshots([(w["chain"], w["mint"]) for w in rows]) or {}
    from data.models import norm_address as _norm

    def last(w):
        s = snaps.get((w["chain"], _norm(w["chain"], w["mint"])))
        return max((s or {}).get("ts") or 0,
                   _watch_market_failed.get(w["mint"]) or 0)

    due = sorted((w for w in rows if now - last(w) >= every), key=last)[:cap]
    if not due:
        return {"due": 0, "stored": 0, "failed": 0}
    got = await asyncio.gather(*(market_for(client, w["mint"]) for w in due),
                               return_exceptions=True)
    stored = failed = 0
    for w, m in zip(due, got):
        if not isinstance(m, dict) or (m.get("priceUsd") is None
                                       and m.get("marketCap") is None
                                       and m.get("fdv") is None):
            failed += 1
            _watch_market_failed[w["mint"]] = now
            continue
        _watch_market_failed.pop(w["mint"], None)
        # Through `cap_of`, so this sweep and the two other writers agree
        # on the fallback AND on saying which number they wrote.
        _cap, _measure = _repo.cap_of(m)
        _repo.snapshot_token(
            w["chain"], w["mint"], price_usd=m.get("priceUsd"),
            mcap_usd=_cap, measure=_measure,
            liquidity_usd=m.get("liquidityUsd"), volume24h=m.get("volume24h"),
            source=m.get("source") or "watch sweep", venue=m.get("dex"))
        stored += 1
    return {"due": len(due), "stored": stored, "failed": failed}


async def run_tracking(client, market_for, send, limit: int = 25) -> dict:
    """One pass of the tracking scheduler. The only recurring paid work left.

    Three properties, in the order they matter:

    **It reads nothing when nothing is due.** `due()` is one indexed query. A
    bot with no subscriptions, or a hundred that are not due yet, does exactly
    that query and stops. Nothing sweeps every alert, token or wallet -- that
    pattern is what this replaces.

    **One market read per TOKEN, not per subscription.** Three rooms tracking
    the same contract share one reading, the same way `measure_due` already
    shares one across horizons. And the reading is skipped entirely for a
    subscription that selected no market event, which is the default -- so the
    common subscription costs zero provider calls for its whole life.

    **NO_CHANGE sends nothing.** It is recorded, for the cost ledger and for
    debugging, and the user hears nothing at all. A tracking check that says
    "still holding, token +3%" every fifteen minutes is the behaviour people
    mute, and a muted channel loses the alerts that mattered.

    `market_for` and `send` are passed in so this is testable without a network
    or a Telegram token, and so the caller keeps control of which index chain
    is used -- the same reason data/performance.py takes it as a parameter.
    """
    out = {"expired": tracking_service.expire_due(), "due": 0, "checked": 0,
           "events": 0, "quiet": 0, "sent": 0, "errors": 0, "calls": 0}
    subs = tracking_service.due(limit=limit)
    out["due"] = len(subs)
    if not subs:
        return out

    # Which tokens actually need a reading. A subscription watching only wallet
    # events is not in this set and never causes a call.
    need = {(s["chain"], s["token"]) for s in subs
            if tracking_service.wants_token_data(s)}
    prices: dict = {}
    for chain, token in need:
        try:
            # NOT RECORDED HERE. `market_for` records the call itself,
            # against whichever index actually answered -- DexScreener,
            # Jupiter or GeckoTerminal. Recording it again as
            # "dexscreener" counted every market read TWICE and attributed
            # the second one to the index that may well have refused, so
            # API Usage overstated DexScreener and understated the two
            # that were carrying it.
            prices[(chain, token)] = await market_for(client, token) or {}
            out["calls"] += 1
        except Exception:                                    # noqa: BLE001
            prices[(chain, token)] = {}
            out["calls"] += 1

    for sub in subs:
        key = (sub["chain"], sub["token"])
        market = prices.get(key)
        # Learn the ticker from the reading we just took, once.
        #
        # A subscription saved from a pasted address has no symbol and the
        # `tokens` table has no row for a mint nobody has audited, so the card
        # was headed by a shortened address while this very dict knew the
        # name. Written to BOTH -- the subscription so its own cards are right
        # from now on, and `tokens` so the watchlist and every other surface
        # stop rediscovering it. Neither overwrites a value already there.
        if market and market.get("symbol") and not sub.get("symbol"):
            sub["symbol"] = market["symbol"]
            tracking_service.learn_symbol(sub["id"], market["symbol"])
            try:
                datastore.repo.upsert_token(
                    sub["chain"], sub["token"], symbol=market.get("symbol"),
                    name=market.get("name"))
            except Exception as e:                   # noqa: BLE001
                print("[tracking symbol]", type(e).__name__, str(e)[:80])
        # Charged to the subscription that caused it, and split when several
        # shared one reading, so the per-subscription ledger adds up to the
        # calls actually made rather than over-counting each sharer.
        calls = 1 if key in need else 0
        nxt = tracking_service.next_due(sub["starts_at"], sub["intervals"])
        try:
            verdict = tracking_service.evaluate(sub, market)
        except Exception as e:
            tracking_service.record_check(
                sub, result=tracking_service.ERROR, next_check_ts=nxt,
                provider_calls=calls, detail=f"{type(e).__name__}: {e}")
            out["errors"] += 1
            continue

        out["checked"] += 1
        events = verdict.get("events") or []
        if verdict["result"] == tracking_service.NO_CHANGE:
            out["quiet"] += 1
            # The throttle is stamped on EVERY reading, not only on the ones
            # that produced an event. Stamping it in the event branch alone
            # would leave a quiet subscription reading a market at full cadence
            # -- which is the case that runs for hours and is the one the
            # throttle exists for.
            if calls:
                tracking_service.note_market_read(sub, market)
            tracking_service.record_check(
                sub, result=tracking_service.NO_CHANGE, next_check_ts=nxt,
                provider_calls=calls)
            continue

        out["events"] += 1
        # The final recheck, one step before the send (Part 69). The check
        # above can take seconds; a room that pressed Stop, or saved new
        # settings, in that time has a different subscription now, and the
        # old one must not speak. `starts_at` IS the version: every save
        # stamps a new one.
        version = int(sub.get("starts_at") or 0)
        eid = f"tracking:{sub['id']}:{version}:{int(time.time()) // 60}"
        ledger = dict(entity=sub["token"], subscription=f"tracking:{sub['id']}",
                      version=version)
        try:
            live_sub = tracking_service.dt.get(sub["chat_id"], sub["chain"],
                                               sub["token"]) or {}
        except Exception:                                    # noqa: BLE001
            live_sub = {}
        if (live_sub.get("status") != tracking_service.ACTIVE
                or int(live_sub.get("starts_at") or 0) != version):
            db.notify_skip(sub["chat_id"], eid, "tracking",
                           "stopped or changed before send", **ledger)
            tracking_service.record_check(
                sub, result=tracking_service.EVENT_TRIGGERED, next_check_ts=nxt,
                provider_calls=calls, events=[e.get("event") for e in events],
                detail="superseded before send")
            continue
        nid = db.notify_claim(sub["chat_id"], eid, "tracking", **ledger)
        if not nid:
            continue
        text = audit_render.tracking_update(sub, events, market)
        ok = False
        try:
            # WITH the controls, which it did not have.
            #
            # The card ended "Open the token to change or stop it" and carried
            # no buttons, so stopping an update you did not want meant going
            # and finding the token first. Reported as "need something to cut
            # it manually" -- the instruction was there and the means was not.
            # `track_keyboard` is the same one the token panel uses, so Stop
            # here is the identical action rather than a second path to it.
            sent = await send(
                chat_id=sub["chat_id"], text=text,
                reply_markup=audit_render.track_keyboard(
                    sub["chain"], sub["token"],
                    {"tracking": True, "status": sub.get("status")}))
            ok = bool((sent or {}).get("ok"))
        except Exception as e:
            print("[tracking send]", type(e).__name__, str(e)[:90])
        if ok:
            db.notify_sent(nid)
        else:
            db.notify_suppressed(nid, "telegram refused")
        if ok:
            out["sent"] += 1
            # A crossing is remembered only once it has actually been told to
            # somebody. Recording it before the send would leave a wallet that
            # crossed the line, was never announced, and never will be.
            if (base := tracking_service.crossed_after(sub, events)):
                tracking_service.set_baseline(sub["id"], base)
        if calls:
            tracking_service.note_market_read(sub, market)
        tracking_service.record_check(
            sub, result=tracking_service.EVENT_TRIGGERED, next_check_ts=nxt,
            provider_calls=calls, events=[e.get("event") for e in events],
            detail=None if ok else "telegram refused")
    return out


async def run_wallet_tracking(send, limit: int = 25) -> dict:
    """One pass of the WALLET tracking scheduler.

    The free counterpart to `run_tracking`. Every event it can report is read
    from a table the bot already wrote, so this whole function costs zero
    provider calls however many subscriptions are due -- which is why it has
    no market argument and no budget.

    Silent unless something happened, same as the token side. A check that
    found nothing is recorded and says nothing: SS22/SS23, and the reason a
    subscription survives its first week.
    """
    out = {"expired": wallet_tracking.expire_due(), "due": 0, "checked": 0,
           "events": 0, "quiet": 0, "sent": 0}
    subs = wallet_tracking.due(limit=limit)
    out["due"] = len(subs)

    for w in subs:
        cfg = datastore.engine.decode(w.get("config")) or {}
        nxt = tracking_service.next_due(cfg.get("starts_at") or w["added_at"],
                                        cfg.get("intervals"))
        try:
            verdict = wallet_tracking.evaluate(w)
        except Exception as e:
            wallet_tracking.record_check(
                w, result=wallet_tracking.ERROR, next_check_ts=nxt,
                error=f"{type(e).__name__}: {e}")
            continue

        out["checked"] += 1
        events = verdict.get("events") or []
        if verdict.get("result") == wallet_tracking.NO_CHANGE or not events:
            out["quiet"] += 1
            wallet_tracking.record_check(
                w, result=wallet_tracking.NO_CHANGE,
                config=verdict.get("config"), next_check_ts=nxt)
            continue

        out["events"] += len(events)
        # A subscription with no room to speak to is still worth CHECKING --
        # the counters and the high-water marks stay honest, and turning a
        # chat on later does not replay a week of history as news.
        if w.get("chat_id"):
            sub = wallet_tracking.describe(w)
            try:
                got = await send(chat_id=w["chat_id"],
                                 text=audit_render.wallet_track_update(sub, events))
                if (got or {}).get("ok"):
                    out["sent"] += 1
            except Exception as e:
                print("[wallet-track send]", type(e).__name__, str(e)[:90])
        wallet_tracking.record_check(
            w, result=wallet_tracking.EVENT_TRIGGERED,
            config=verdict.get("config"), next_check_ts=nxt)
    return out


async def deployintel_worker() -> None:
    """Chain-wide deployment intelligence, once a minute.

    THIS RUNS WHETHER OR NOT ANYBODY HAS ALERTS ON, and it opens an httpx
    client every pass to do it. It used to say "costs nothing until somebody
    turns it on -- a bot nobody has enabled it in never opens a client",
    which was accurate before §7 separated collection from alerting and is
    now the opposite of what the code does. The standing cost is ~13 provider
    calls a minute for detection plus a small idle enrichment budget
    (`IDLE_ENRICH_PER_POLL`), and it is deliberate: the deployment record is
    the product, and it cannot be backfilled for an hour nobody was
    listening.

    `enabled_chats()` is still read every pass, but only to decide who gets
    SENT to and how big the enrichment budget is -- never whether to collect.

    A Helius client is opened only for the Solana wealth read, and only when
    Solana is among the chains somebody selected: `SolanaAdapter` takes a
    Helius client rather than an httpx one, and the portfolio call is the
    only thing in this pipeline that needs it. With no chat asking for
    Solana that stays closed even though Solana is still collected.
    """
    from services import deploy_settings, deploy_worker
    await asyncio.sleep(25)                  # let the store migrate first
    while True:
        try:
            # NOT gated on anyone having alerts enabled.
            #
            # This used to be `if chats:` -- so with /deployintel off in every
            # room the whole pass was skipped, and the permanent deployment
            # record grew a hole for exactly as long as nobody was listening.
            # That record is what every later first-ever and dormancy verdict
            # is built from and it cannot be reconstructed afterwards, which
            # is why SS7 separates collection from alerting and SS41 Case H
            # asks for the raw event either way. `pass_once` does its own
            # gating: it always collects, and only sends where a chat asked.
            chats = deploy_settings.enabled_chats()
            wants_solana = any("solana" in c["settings"]["chains"]
                               for c in chats)
            hh = None
            async with httpx.AsyncClient(
                    timeout=httpx.Timeout(25.0, connect=8.0),
                    transport=httpx.AsyncHTTPTransport(retries=1),
                    headers={"accept": "application/json"}) as hc:
                try:
                    if wants_solana and os.getenv("HELIUS_API_KEY"):
                        hh = Helius(os.getenv("HELIUS_API_KEY", ""))
                        await hh.__aenter__()
                    await deploy_worker.pass_once(
                        hc, send=_send_deploy_card, helius=hh)
                finally:
                    if hh:
                        await hh.__aexit__(None, None, None)
        except Exception as e:
            print("[deployintel]", type(e).__name__, str(e)[:140])
        await asyncio.sleep(deploy_worker.POLL_SECONDS)


async def _send_deploy_card(chat_id, text, keyboard):
    """Send one deployment card. Returns the RAW Telegram response.

    It used to unwrap the id here:

        return ((r or {}).get("result") or {}).get("message_id")

    On a refusal `tg()` returns {"ok": false, "description": ...} rather than
    raising, so `result` is absent and this returned None -- which `_send_one`
    read as a delivered card with no id. Every message Telegram rejected was
    counted as an alert. Handing back the whole response keeps the `ok` flag
    and the description, and the description is what lands in the alert row's
    `send_error`.

    Deliberately NOT routed through broadcast.py's approval gate. That gate
    exists for things the bot says to rooms unasked; this is a subscription a
    chat turned on itself, in the same class as a watch alert, and putting it
    behind an owner approval would make a time-sensitive feed useless.
    """
    from commands import tg
    async with httpx.AsyncClient(timeout=20.0) as c:
        return await tg(c, "sendMessage", chat_id=chat_id, text=text,
                        parse_mode="HTML", disable_web_page_preview=True,
                        reply_markup=keyboard)


async def _daily_reports() -> None:
    """Send any 24h report that has fallen due, at most once per period.

    Thin on purpose. Everything that decides anything lives in
    services/daily_report.py and data/daily_report.py, so this is reachable from
    the worker, from /dailyreport and from a test with the same behaviour --
    scheduling logic that lives in a worker can only be exercised by running the
    worker, which is why the last once-a-day feature (usage.digest_due) marks
    its day done before the send and loses the digest when Telegram refuses.

    The report does NOT go through broadcast.py's approval gate. That gate is for
    things the bot says to rooms that did not ask -- an announcement, a public
    note. This is a standing subscription a room turned on for itself, the same
    basis the tracking follow-ups send on, and routing it through an owner
    approval would mean a daily report nobody receives until somebody presses a
    button every morning.
    """
    if not config.DAILY_REPORT:
        return
    from data import daily_report as schedule
    from services import daily_report as reports

    # Anything a killed process left mid-send, put back. Without this a redeploy
    # during the send leaves the period claimed forever and the room silently
    # never gets it -- indistinguishable, from outside, from a delivered report.
    if (freed := schedule.recover()):
        print(f"[daily-report] recovered {freed} interrupted send(s)")

    async def send(chat_id, text):
        r = await commands.tg(client, "sendMessage", chat_id=chat_id, text=text,
                              parse_mode="HTML", disable_web_page_preview=True)
        # commands.tg RETURNS {"ok": false} on a refusal rather than raising,
        # which is exactly how the follow-up worker used to lose updates
        # silently -- its `except` never fired. Checked, not assumed.
        if not (r and r.get("ok")):
            return False
        # The message id, so the summary can be pinned. Truthy either way, so
        # nothing that only checks the return value changes behaviour.
        return ((r.get("result") or {}).get("message_id")) or True

    async def pin(chat_id, message_id):
        """Pin the summary, which is what notifies every member.

        `disable_notification` is left at its default of false on purpose: that
        is the whole point here. Telegram sends a notification about the new pin
        to all chat members, and it is the only call in the Bot API that reaches
        members the bot cannot enumerate.
        """
        r = await commands.tg(client, "pinChatMessage", chat_id=chat_id,
                              message_id=message_id)
        return bool(r and r.get("ok"))

    async def unpin(chat_id, message_id):
        r = await commands.tg(client, "unpinChatMessage", chat_id=chat_id,
                              message_id=message_id)
        return bool(r and r.get("ok"))

    async def mentions(chat_id):
        """The members this bot is allowed to name: the administrators.

        There is no Bot API call that lists a group's ordinary members --
        getChatMember answers about one user you already know and
        getChatMemberCount returns a number -- so this is genuinely everyone who
        can be mentioned, not a sample. Bots are left out: pinging another bot
        notifies nobody.
        """
        r = await commands.tg(client, "getChatAdministrators", chat_id=chat_id)
        if not (r and r.get("ok")):
            return []
        out = []
        for m in r.get("result") or []:
            u = m.get("user") or {}
            if u.get("is_bot") or not u.get("id"):
                continue
            out.append({"id": u["id"],
                        "name": u.get("first_name") or u.get("username") or "member"})
        return out

    for chat_id in reports.audience(config.DAILY_REPORT_CHATS):
        try:
            await reports.deliver(
                chat_id, send, hour=config.DAILY_REPORT_HOUR,
                pin=pin if config.DAILY_REPORT_PIN else None,
                unpin=unpin if config.DAILY_REPORT_PIN else None,
                mentions=mentions if config.DAILY_REPORT_MENTION else None)
        except Exception as e:                               # noqa: BLE001
            print("[daily-report]", chat_id, type(e).__name__, e)


async def followup_worker() -> None:
    """Re-price alerted tokens once their follow-up falls due."""
    await asyncio.sleep(10)
    while True:
        try:
            # Anything a previous process died holding, back into the queue.
            # A worker killed mid-send leaves the row claimed, and a claimed
            # row is never picked up again -- which on Railway, where a restart
            # is routine, is a steady leak of lost updates.
            if recovered := db.recover_followups():
                print(f"[followup] recovered {recovered} claimed by a "
                      f"previous process")

            # Anything queued for a room that does not track it, closed before
            # it can come due. Runs before the claim loop so a row is never
            # picked up, priced, and then refused -- that would spend the
            # provider call this exists to avoid.
            try:
                if dropped := drain_untracked_followups():
                    print(f"[followup] closed {dropped} queued for rooms that "
                          f"do not track them")
            except Exception as e:
                print("[followup drain]", type(e).__name__, str(e)[:90])

            for f in db.claim_followups():
                fid, attempts = f["id"], f.get("attempts") or 1
                # Gated at SEND, not only at creation.
                #
                # `_schedule` stops writing these for untracked rooms, but that
                # only governs rows made from now on -- seven were already
                # queued when tracking shipped, and each would have re-priced a
                # token and interrupted a room that never asked. Worse, the two
                # gates would have drifted: a room that stops tracking today
                # would still be sent whatever was queued yesterday.
                #
                # So the same question is asked here, one step before the send,
                # and the row is closed as `untracked` rather than failed: it
                # is a policy decision, not a delivery problem, and filing it
                # as a failure would put a phantom error on /health.
                if not tracking_service.wants(f["chat_id"], "solana", f["mint"],
                                              created_ts=f.get("created_ts")):
                    db.notify_skip(f["chat_id"], f"followup:{fid}", "followup",
                                   "not tracked, or queued before tracking "
                                   "was switched on", entity=f["mint"])
                    db.followup_untracked(fid)
                    print(f"[followup] id={fid} mint={f['mint'][:10]} "
                          f"chat={f['chat_id']} closed: nobody tracks it")
                    continue
                try:
                    tok = await enrich.token(client, f["mint"], fresh=True)
                    px = await enrich.sol_price(client)
                    # Same caveat as the card this replies to.
                    text = (alerts.followup_card(f, tok, px).rstrip()
                            + '\n\n' + alerts.TESTING_NOTICE)
                    sent = await commands.tg(
                        client, "sendMessage", chat_id=f["chat_id"], text=text,
                        parse_mode="HTML", disable_web_page_preview=True,
                        reply_to_message_id=f["message_id"],
                        allow_sending_without_reply=True)
                    # The ok flag, not merely the absence of an exception.
                    #
                    # tg() RETURNS {"ok": false, "description": ...} when
                    # Telegram refuses; it does not raise. So the old except
                    # never fired on a refusal and the finally marked the
                    # follow-up done -- the update vanished with no log line at
                    # all. This is the whole bug.
                    # Ledgered per attempt: the follow-up table already
                    # guarantees once-only, and a retry must not be refused
                    # as its own duplicate.
                    nid = db.notify_claim(f["chat_id"], f"followup:{fid}:{attempts}",
                                          "followup", entity=f["mint"])
                    if nid:
                        if (sent or {}).get("ok"):
                            db.notify_sent(nid)
                        else:
                            db.notify_suppressed(nid, str((sent or {}).get(
                                "description") or "telegram refused")[:120])
                    if (sent or {}).get("ok"):
                        db.followup_sent(fid)
                    else:
                        why = str((sent or {}).get("description")
                                  or "telegram refused with no description")
                        state = db.followup_failed(fid, why, attempts)
                        print(f"[followup] id={fid} mint={f['mint'][:10]} "
                              f"chat={f['chat_id']} attempt={attempts} "
                              f"{state}: {why[:120]}")
                except Exception as e:
                    state = db.followup_failed(fid, f"{type(e).__name__}: {e}",
                                               attempts)
                    print(f"[followup] id={fid} mint={f['mint'][:10]} "
                          f"chat={f['chat_id']} attempt={attempts} {state}: "
                          f"{type(e).__name__} {str(e)[:120]}")
            db.prune()
            # The OTHER prune. `db.prune` above is db.py's, over
            # follow-ups; this one is the retention policy on
            # `api_usage`, which nothing called for the table's
            # entire existence. Hourly, because it opens with a
            # COUNT over every row.
            if time.time() - _usage_pruned[0] > 3600:
                _usage_pruned[0] = time.time()
                try:
                    # Imported here, not at module scope: `usage` at the top
                    # of this file is a DIFFERENT module, and shadowing it
                    # would be a silent swap of one writer for another.
                    from data import retention as dataretention
                    from data import store as _ds
                    done = dataretention.run_all()
                    if any(done.values()):
                        print("[worker] retention", done)
                    # ONTO /health, not only into a log. "Is retention
                    # running" was unanswerable from outside, and guessing
                    # at it cost a wrong hypothesis about query speed --
                    # the query is fast; what was missing was the report.
                    _ds.note_reclaim({"retention_last": done,
                                      "retention_at": int(time.time())})
                except Exception as e:
                    print("[worker] retention failed",
                          type(e).__name__, e)
                    try:
                        from data import store as _ds2
                        _ds2.note_reclaim(
                            {"retention_last": f"failed: {type(e).__name__}"})
                    except Exception:
                        pass

            # What happened after each alert. Bounded per pass and entirely
            # best-effort: this shares the worker with follow-ups and watch
            # expiry, and a slow index must not hold either of them up.
            try:
                await asyncio.wait_for(
                    dataperf.measure_due(client, audit_market.market_for), 45)
            except Exception as e:
                print("[perf]", type(e).__name__, str(e)[:90])

            # Tracking: the only recurring PAID work left in the bot, and it
            # only happens for tokens somebody explicitly asked about. A pass
            # with no due subscription is one indexed query and nothing else.
            try:
                t = await asyncio.wait_for(
                    run_tracking(client, audit_market.market_for,
                                 lambda **kw: commands.tg(
                                     client, "sendMessage", parse_mode="HTML",
                                     disable_web_page_preview=True, **kw)), 45)
                if t.get("events") or t.get("expired"):
                    print(f"[tracking] due={t['due']} events={t['events']} "
                          f"quiet={t['quiet']} sent={t['sent']} "
                          f"calls={t['calls']} expired={t['expired']}")
            except Exception as e:
                print("[tracking]", type(e).__name__, str(e)[:90])

            # Running watches: a stored market reading every few minutes, so
            # the watchboard and the token page say what the token is worth
            # now rather than what it was worth when somebody typed /watch.
            try:
                t = await asyncio.wait_for(
                    refresh_watch_markets(client, audit_market.market_for), 45)
                if t.get("failed"):
                    print(f"[watch-market] due={t['due']} stored={t['stored']} "
                          f"failed={t['failed']}")
            except Exception as e:
                print("[watch-market]", type(e).__name__, str(e)[:90])

            # Wallet subscriptions. Free by construction -- every event is a
            # read of a row the bot already wrote -- so this runs on every
            # pass regardless of what the paid side is doing.
            try:
                t = await asyncio.wait_for(
                    run_wallet_tracking(
                        lambda **kw: commands.tg(
                            client, "sendMessage", parse_mode="HTML",
                            disable_web_page_preview=True, **kw)), 30)
                if t.get("events") or t.get("expired"):
                    print(f"[wallet-track] due={t['due']} events={t['events']} "
                          f"quiet={t['quiet']} sent={t['sent']} "
                          f"expired={t['expired']}")
            except Exception as e:
                print("[wallet-track]", type(e).__name__, str(e)[:90])

            # Rescore the wallets whose discovery value is missing or stale.
            #
            # Without this the column is never written, the leaderboard sorts
            # on NULL and the candidate queue is permanently empty -- the
            # feature exists, is tested, and never runs. Bounded and
            # staleness-filtered so it cannot grow into the most expensive
            # thing the bot does; it reads stored rows only.
            try:
                if (n := wallet_intel.refresh_all_discovery(limit=150)):
                    print(f"[discovery] rescored {n} wallet(s)")
            except Exception as e:
                print("[discovery]", type(e).__name__, str(e)[:90])

            # Co-trading edges the observations already prove. Guarded hard
            # against relating everyone to everyone -- see derive_cotrading
            # for the three thresholds.
            try:
                if (n := wallet_intel.derive_cotrading()):
                    print(f"[relations] {n} co-trading pair(s)")
            except Exception as e:
                print("[relations]", type(e).__name__, str(e)[:90])

            # Repair the service flags on stored funding edges, a slice at
            # a time. Until a row is reconciled it may still carry the old
            # either-end meaning of `is_exchange` -- and every such row is an
            # edge excluded from the relationship graph. Bounded, resumable,
            # and it stops once it has caught up.
            try:
                got = wallet_intel.reconcile_funding_pass()
                if got.get("changed"):
                    print(f"[funding] reconciled {got['changed']} flag(s), "
                          f"{got.get('cleared', 0)} edge(s) released")
            except Exception as e:
                print("[funding]", type(e).__name__, str(e)[:90])

            # The shared-funder edges, which had no writer at all.
            #
            # `wallet_relationships` read ZERO on production against 50,460
            # funding edges and 119 clusters: co-trading is a high bar (the
            # same two wallets on three quiet tokens inside six hours) and
            # was the only writer, while `derive_clusters` builds clusters
            # straight from funding without ever recording the pairs. So the
            # cluster pipeline had been running on a graph with no edges.
            # Incremental -- only funders with a new edge since the cursor.
            try:
                if (n := wallet_intel.derive_funding_relationships()):
                    print(f"[relations] {n} shared-funder pair(s)")
            except Exception as e:
                print("[relations]", type(e).__name__, str(e)[:90])

            # And the funding clusters (.198). The note that used to stand
            # here said funding-based inference had nothing to read because
            # `funding_edges` had no writer -- true when it was written, and
            # false since `.150`: the webhook, the history backfill and
            # `intel/funding.py` all write it now. So `cluster_from_funder`
            # and `save_cluster`, both tested since the engine landed, sat
            # with no caller and `wallet_clusters` stayed empty. Refusals are
            # the ones that module already makes: an exchange is not a
            # cluster, and neither is a funder with a crowd behind it.
            try:
                if (n := wallet_intel.derive_clusters()):
                    print(f"[relations] {n} funding cluster(s)")
            except Exception as e:
                print("[clusters]", type(e).__name__, str(e)[:90])

            # And what the WALLET did, which is the half a chart cannot show.
            # Reads rows the bot already wrote -- no chain call, no extra API
            # cost -- and sends only the checkpoints where something actually
            # changed. `sweep` still RECORDS every checkpoint, so the history
            # and the dashboard timeline are unaffected; `due` now returns only
            # the rooms that turned tracking on, so nothing is sent unasked.
            try:
                datafollowup.sweep()
                for step in datafollowup.due():
                    try:
                        step["detail"] = datastore.engine.decode(step.get("detail"))
                        sent = await commands.tg(
                            client, "sendMessage", chat_id=step["chat_id"],
                            text=audit_render.followup(step), parse_mode="HTML",
                            disable_web_page_preview=True,
                            reply_to_message_id=step.get("message_id"),
                            allow_sending_without_reply=True)
                        # Marked only when Telegram ACCEPTED it, so a refused
                        # update is retried rather than silently lost.
                        if (sent or {}).get("ok"):
                            datafollowup.mark_sent(step["alert_id"],
                                                   step["horizon"],
                                                   step["chain"])
                    except Exception as e:
                        print("[followup send]", type(e).__name__, str(e)[:90])
            except Exception as e:
                print("[followup]", type(e).__name__, str(e)[:90])
            # Watches end by themselves. Dropping the pool from the webhook is
            # the point: an expired watch that keeps streaming is a watch that
            # never really stopped.
            if watch.expire():
                await commands.sync_webhook(client)

            # Scheduled departures. leaveChat needs no permission from the
            # group, which is what lets somebody who owns the bot remove it
            # from a room they are only a member of.
            for cid in access.due_departures():
                try:
                    await commands.tg(client, "sendMessage", chat_id=cid,
                                      text=commands.LEAVING_NOW, parse_mode="HTML")
                except Exception:
                    pass  # say goodbye if we can; leave either way
                try:
                    await commands.tg(client, "leaveChat", chat_id=cid)
                    print(f"[leave] left {cid} on schedule")
                except Exception as e:
                    print("[leave]", type(e).__name__, e)
                access.forget(cid)

            # Privacy mode is flipped in BotFather, not here, so the boot-time
            # answer goes stale the moment somebody changes it -- and the bot
            # then reports the wrong thing about itself until the next deploy.
            if time.time() - _identity_at[0] > 1800:
                _identity_at[0] = time.time()
                before = config.BOT_READS_ALL
                await _learn_own_name(quiet=True)
                if before != config.BOT_READS_ALL:
                    print("[identity] plain group commands reach me: "
                          f"{config.BOT_READS_ALL}")
                    for home in config.CHAT_IDS:
                        try:
                            await commands.tg(
                                client, "sendMessage", chat_id=home, parse_mode="HTML",
                                text=("✅ <b>Group privacy is off</b> — plain commands "
                                      "now reach me in groups I am added to from here "
                                      "on.\n\n<i>Groups I was already in need me removed "
                                      "and re-added: Telegram only applies the change "
                                      "when a bot joins.</i>"
                                      if config.BOT_READS_ALL else
                                      "⚠️ <b>Group privacy is on again</b> — plain "
                                      "commands in groups will stop reaching me."))
                        except Exception as e:
                            print("[identity notice]", type(e).__name__, e)

            # Older watches listened on one pool; the rest of a token's pools
            # carry real volume, and buys there never arrived at all.
            try:
                if await watch.backfill_pools(client):
                    await commands.sync_webhook(client)
            except Exception as e:
                print("[pools backfill]", type(e).__name__, e)

            # Anything the per-buy coalescing left unwritten. Bounded loss on
            # a crash: at most a minute of duplicate-suppression bookkeeping,
            # never a watch itself, which always writes through.
            watch.flush()

            # A holder point for every token being watched, spaced out. The
            # series is what lets /holders answer a window nobody thought to
            # ask for at the time -- and a watched token is exactly the one
            # somebody will ask about.
            for mint in list(watch.mints())[:12]:
                try:
                    if time.time() - _holder_seen.get(mint, 0) < 1800:
                        continue
                    _holder_seen[mint] = time.time()
                    for old, at in list(_holder_seen.items()):
                        if time.time() - at > 86400:
                            del _holder_seen[old]   # watches end; this should too
                    row = await audit_market.jupiter_holders(client, mint)
                    if row:
                        holders.record(mint, row["now"])
                except Exception as e:
                    print("[holders]", mint[:8], type(e).__name__, e)

            # Go back for what an alert could not read. Off the hot path by
            # design: the alert already went out, and what this recovers lands
            # in the cache the next one reads. Capped per sweep, because these
            # retries share the rate limits that caused the failure.
            due = repairs.due()
            # One client for the sweep rather than one per wallet: opening a
            # connection pool to retry a single call is most of the cost of
            # the call.
            hh = None
            if any("portfolio" in r["missing"] for r in due):
                hh = Helius(os.getenv("HELIUS_API_KEY", ""))
                await hh.__aenter__()
            # ONE BATCH CALL FOR EVERY MISSING RECORD, not one per wallet.
            # `wallet_records` sends every address it is given in a single
            # `wallet_profits` POST -- that is the whole reason it takes a
            # list -- and this called it inside the loop with a list of
            # one, so a sweep of twenty wallets sent twenty POSTs to the
            # endpoint built to answer them together. On a tier that bans
            # on overuse, and in the retry path for failures that rate
            # limiting caused in the first place.
            need_record = [r["wallet"] for r in due if "record" in r["missing"]]
            records: dict = {}
            if need_record:
                try:
                    records, _rec_err = await gmgn_records(client, need_record)
                except Exception as e:                       # noqa: BLE001
                    # A failed batch is not a reason to skip the portfolio
                    # half of the same sweep.
                    print("[repair] gmgn batch", type(e).__name__, str(e)[:120])
            try:
                for row in due:
                    fixed = []
                    try:
                        if "portfolio" in row["missing"] and hh:
                            got = await SolanaAdapter(hh).portfolio(row["wallet"])
                            if got.get("usdKnown"):
                                w = audit_store.get_wallet(row["wallet"]) or {"owner": row["wallet"]}
                                w.update(got)
                                audit_store.put_wallet(w)
                                fixed.append("portfolio")
                        if "record" in row["missing"]:
                            rec = records.get(row["wallet"])
                            if rec:
                                audit_store.put_gmgn(row["wallet"], rec)
                                fixed.append("record")
                    except Exception as e:
                        print("[repair]", row["wallet"][:8], type(e).__name__, e)
                    repairs.done(row["wallet"], fixed)
                    if fixed:
                        print(f"[repair] {row['wallet'][:8]} recovered {', '.join(fixed)}")
            finally:
                if hh:
                    await hh.__aexit__(None, None, None)

            # What the Helius key is costing. A threshold alert is the point
            # -- finding out by having scans fail is the failure this prevents
            # -- and the daily line is so the number is familiar before it
            # matters.
            usage.flush()
            for text in (usage.due_alert(),
                         usage.yesterday_card() if usage.digest_due() else None):
                if not text:
                    continue
                for home in config.CHAT_IDS:
                    try:
                        await commands.tg(client, "sendMessage", chat_id=home,
                                          text=text, parse_mode="HTML",
                                          disable_web_page_preview=True)
                    except Exception as e:
                        print("[usage report]", type(e).__name__, e)

            # The 24h wallet intelligence report, to the rooms that asked for
            # one. Costs no provider calls at all -- every figure is a read of
            # something the alert path already wrote -- so it rides this sweep
            # rather than earning a worker of its own.
            #
            # Whether it is DUE is a durable question, answered by a row per
            # (chat, period) rather than by anything this process remembers: a
            # redeploy in the minute the report fell due must not send it twice,
            # and one that dies mid-send must not lose it. Off unless
            # DAILY_REPORT is set.
            try:
                await _daily_reports()
            except Exception as e:
                print("[daily-report]", type(e).__name__, e)

            # Base, pulled rather than pushed. Helius holds a webhook open for
            # Solana; nothing free does that for Base, so its pools are read
            # forward once a sweep. Costs one call per pool, and nothing at all
            # when no Base token is being watched.
            try:
                await base_sweep()
            except Exception as e:
                print("[base sweep]", type(e).__name__, e)

            # Top-ups held back during a wallet's quiet window. Without this
            # sweep one is only sent when the NEXT buy arrives, so a wallet that
            # adds twice and stops is never mentioned again.
            for note in await watch.flush_notes(client):
                # Enriched HERE, once per note, exactly as the live path does.
                #
                # This site built its card with no enrichment at all, so a
                # top-up that arrived during a wallet's quiet window came out
                # as the old four-line notice while the identical event on the
                # live path came out scored. Two rendering paths for one event,
                # which is the drift §33 names -- and the sweep is the path
                # that sends a top-up from a wallet that added twice and
                # stopped, so it was the half most likely to be seen.
                extra = _enrich(note)
                for chat_id in watch.chats_for(note["mint"]):
                    # One place decides which card a hit gets, so the sweep and
                    # the live path cannot disagree about the same note.
                    text = _watch_card(note, chat_id, extra)
                    try:
                        sent = await commands.tg(
                            client, "sendMessage", chat_id=chat_id, text=text,
                            parse_mode="HTML", disable_web_page_preview=True)
                        # Recorded like every other alert, and only when
                        # Telegram accepted it -- a top-up is a position event
                        # and belongs in the history the dashboard reads.
                        if (sent or {}).get("ok"):
                            datarecord.watch_alert(
                                note, chat_id=chat_id,
                                message_id=(sent.get("result") or {}).get("message_id"),
                                intel=extra)
                    except Exception as e:
                        print("[watch note]", type(e).__name__, e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[followup worker]", type(e).__name__, e)
        # Stamped whether the pass succeeded or raised: the question /health
        # answers with this is "is the worker alive", and a pass that failed
        # loudly still proves it is running. A worker that has STOPPED is
        # otherwise invisible -- every number on the page keeps its last value.
        _worker_beat[0] = time.time()
        await asyncio.sleep(60)


@app.post("/helius")
async def hook(req: Request):
    # Constant-time, like the dashboard's `_auth`. `!=` returns at the first
    # differing byte, which leaks the secret a character at a time to anyone
    # who can time enough requests -- impractical over the internet, and free
    # to rule out.
    if WEBHOOK_SECRET and not hmac.compare_digest(
            str(req.headers.get("authorization") or ""), WEBHOOK_SECRET):
        return Response(status_code=401)
    try:
        body = await req.json()
    except Exception:
        return Response(status_code=400)
    txs = body if isinstance(body, list) else [body]
    # Deliveries cost credits like calls do, and on a busy watch they are the
    # larger half of the bill.
    try:
        usage.record("webhookEvent", len(txs))
    except Exception:
        pass

    for tx in txs:
        sig = tx.get("signature")
        if not sig or not db.mark_seen(sig):
            continue
        _record_tx(tx)
        # One read of the payload, three kinds of fact out of it. The legs are
        # what the tracked-wallet alerts have always run on; the transfers and
        # funding are what used to be dropped, which is why two tables in the
        # schema had no writer and an airdrop was invisible.
        # Only wallets somebody is tracking. The old registry of eighty-nine
        # is kept as records but no longer read here -- nobody chose it.
        read = flows.read(tx, personal.tracked_addresses("solana"))
        for leg in read["legs"]:
            db.record(leg["sig"], leg["wallet"], leg["mint"], leg["side"],
                      leg["sol"], leg["ts"], leg.get("qty") or 0.0,
                      leg.get("venue"))
            try:
                await evaluate(leg)
            except Exception as e:              # never 500 back at Helius
                print("[evaluate]", type(e).__name__, e)
            # After the judge, which reads the SOL price the leg is valued at.
            _record_leg(leg)
        _record_flows(tx, read)

        # Watched tokens ride the same stream. Separate pass because the two ask
        # opposite questions: the tracker looks for wallets it already follows,
        # a watch looks for the buyer nobody knows yet.
        try:
            await watch_buys(tx)
        except Exception as e:
            print("[watch]", type(e).__name__, e)
    return {"ok": True, "n": len(txs)}


def _watch_card(hit: dict, chat_id: int, intel: dict | None = None) -> str:
    """The right card for what judge() actually returned.

    judge() answers with one of two things -- a full card for a wallet's first
    buy of a token, and a one-line top-up note for every buy after it -- and
    the note says so in its "kind". Nothing here read that, so every top-up
    past the quiet window was rendered as a first-buy card: "Bought $10.7k"
    above a position block showing nine earlier buys, with the thirty-day
    record block repeated underneath. Three statements, one of them false, on
    a card that already knew better.
    """
    payload = {**hit, "mcapAtWatch": watch.mcap_at_watch(hit["mint"], chat_id),
               # Woven into the card rather than appended under it. The scores
               # were a tail below the signature block, which is the last place
               # a reader looks and the wrong place for the number the card is
               # arranged around. Absent -> the card renders exactly as before.
               "intel": intel or {}}
    text = (audit_render.watch_dca(payload) if hit.get("kind") == "dca"
            else audit_render.watch_alert(payload))
    # The tracking footer. An OFFER, not a subscription (SS17): saying whether
    # tracking is on for this room and this token is the whole of it, and
    # nothing here creates anything. It is appended rather than woven into the
    # card because it is a fact about the ROOM, and watch_alert is a card about
    # a wallet -- render.py cannot read a subscription and must not learn how.
    return "\n".join([text.rstrip()]
                     + audit_render.track_offer(_track_state(hit, chat_id)))


def _track_state(hit: dict, chat_id: int) -> dict:
    """This room's tracking state for the token an alert is about.

    One indexed read, wrapped: an unreadable store must render as "off" rather
    than stopping the card. A footer is not worth an alert.
    """
    try:
        return tracking_service.get(chat_id, hit.get("chain") or "solana",
                                    hit.get("mint") or "")
    except Exception:
        return {"tracking": False}


def _enrich(hit: dict) -> dict:
    """Wallet intelligence for an alert that has ALREADY been decided.

    Wrapped and swallowed: this runs after the judge, after dedup, and after
    the card exists. A failure here -- no store, no key, a model timing out --
    returns {} and the card goes out exactly as it did before Phase 4. That is
    the whole contract of the enrichment layer.
    """
    try:
        from ai import enrich as ai_enrich
        return ai_enrich.for_alert(hit) or {}
    except Exception as e:
        print("[enrich]", type(e).__name__, str(e)[:100])
        return {}


# What a Base swap was paid in, priced. WETH and the two stables cover very
# nearly every pool on the chain, and one lookup each serves every pool that
# quotes in them.
_QUOTES = audit_evm.QUOTES
_quote_px: dict = {}
_quote_at = 0.0


async def _quote_prices() -> dict:
    """Priced every few minutes, not every sweep. ETH does not move enough in
    sixty seconds to be worth a call, and the stables move less than that."""
    global _quote_px, _quote_at
    if _quote_px and time.time() - _quote_at < 300:
        return _quote_px
    # A stablecoin is a dollar on every chain.
    px = {a: 1.0 for a, (sym, _d) in _QUOTES.items() if sym.startswith("USD")}

    # The wrapped native, per chain, and NOT just Base's.
    #
    # This priced 0x4200…0006 alone, which is Base's WETH. Ethereum's WETH is a
    # different address for the same asset, and poll_evm drops any leg whose
    # quote side it cannot value -- without a word, because an unpriced quote
    # is not an error, it is just nothing to report. So every WETH-quoted buy
    # on Ethereum, which is nearly all of them, would have been swept, parsed,
    # and then silently thrown away.
    for chain in audit_chains.EVM_CHAINS:
        wrapped = [a for a, (sym, _d) in chain.quotes.items()
                   if sym.lower() == "w" + chain.native.lower()]
        if not wrapped:
            continue
        rate = await audit_evm.EvmChain(client, chain).coin_price()
        if rate:
            for a in wrapped:
                px[a] = rate
    if px:
        _quote_px, _quote_at = px, time.time()
    return _quote_px


async def base_sweep() -> None:
    """One pass over every EVM chain's pools, and a card for what earns one.

    Still called base_sweep because that is what schedules it and what the logs
    say, but it is no longer Base alone: poll_all_evm walks the chains and a
    chain nobody is watching returns without a call.
    """
    if not any(watch.evm_mints(c.key) for c in audit_chains.EVM_CHAINS):
        return
    legs = await watch.poll_all_evm(client, await _quote_prices())
    if not legs:
        return

    # Judged together, not one after another.
    #
    # A first-time wallet costs a Blockscout read, and Blockscout answers in
    # seven to thirteen seconds -- so seven buys judged in turn is two minutes
    # inside the sweep that every other periodic job shares. Four at a time
    # keeps that near the cost of the slowest one, and the whole batch is
    # capped so a hanging explorer cannot hold the worker at all.
    async def judged(leg):
        try:
            return leg, await watch.judge_base(client, leg,
                                               watch.entry(leg["mint"]) or {})
        except Exception as e:
            print("[base judge]", str(leg.get("wallet"))[:10], type(e).__name__, e)
            return leg, None

    hits = []
    for i in range(0, len(legs), 4):
        try:
            hits += await asyncio.wait_for(
                asyncio.gather(*(judged(l) for l in legs[i:i + 4])), timeout=90)
        except asyncio.TimeoutError:
            print("[base judge] batch timed out; the rest wait for next sweep")
            break

    for leg, hit in hits:
        if not hit:
            continue
        extra = _enrich(hit)
        for chat_id in watch.chats_for(leg["mint"]):
            text = _watch_card(hit, chat_id, extra)
            try:
                sent = await commands.tg(
                    client, "sendMessage", chat_id=chat_id, text=text,
                    parse_mode="HTML", disable_web_page_preview=True,
                    reply_markup=audit_render.track_keyboard(
                        hit.get("chain") or "solana", hit["mint"],
                        _track_state(hit, chat_id)))
                if (sent or {}).get("ok"):
                    datarecord.watch_alert(
                        hit, chat_id=chat_id,
                        message_id=(sent.get("result") or {}).get("message_id"),
                        intel=extra)
            except Exception as e:
                print("[base send]", type(e).__name__, e)


async def watch_buys(tx: dict) -> None:
    """Sift one transaction for buyers of a watched token, and alert on the
    few that qualify. Everything expensive happens inside judge(), and only
    after the buy has cleared a dollar floor that costs nothing to check."""
    watched = watch.mints()
    if not watched:
        return
    legs = watch.buys(tx, watched)
    if not legs:
        return
    px = await enrich.sol_price(client)
    for leg in legs:
        hit = await watch.judge(client, leg, px)
        if not hit:
            continue
        # Rendered per chat rather than once: "up 340% since you started
        # watching" is a statement about that room's own starting point, and
        # one render for everybody handed every room the first room's number.
        # Optional enrichment, computed once for the wallet rather than per
        # room. Everything above this line already decided the alert; nothing
        # below it can stop the card going out.
        extra = _enrich(hit)
        for chat_id in watch.chats_for(leg["mint"]):
            text = _watch_card(hit, chat_id, extra)
            try:
                sent = await commands.tg(
                    client, "sendMessage", chat_id=chat_id, text=text,
                    parse_mode="HTML", disable_web_page_preview=True,
                    reply_markup=audit_render.track_keyboard(
                        hit.get("chain") or "solana", hit["mint"],
                        _track_state(hit, chat_id)))
                # Recorded after the send and only when Telegram ACCEPTED it,
                # so the alerts table is what a room was actually told rather
                # than what was composed. tg() returns {"ok": False} instead of
                # raising, so the except below never sees a refusal -- checking
                # the flag is the only thing that keeps a rejected card out of
                # the performance tables, where it would be graded as a call
                # nobody ever saw.
                if (sent or {}).get("ok"):
                    datarecord.watch_alert(
                        hit, chat_id=chat_id,
                        message_id=(sent.get("result") or {}).get("message_id"),
                        intel=extra)
            except Exception as e:
                print("[watch send]", type(e).__name__, e)


# Update ids already handled. Telegram redelivers an update whose webhook did
# not answer quickly enough -- a cold container after a deploy is enough -- and
# a redelivered command is a command run twice. Somebody saw the same refusal
# printed at them twice; a scheduled departure would have been set twice.
_seen_updates: dict = {}


def _fresh_update(upd: dict) -> bool:
    uid = upd.get("update_id")
    if uid is None:
        return True
    if uid in _seen_updates:
        return False
    _seen_updates[uid] = time.time()
    if len(_seen_updates) > 2000:
        for old in sorted(_seen_updates, key=_seen_updates.get)[:1000]:
            del _seen_updates[old]
    return True


FAILURE_TEXT = ("⚠️ <b>UNAVAILABLE</b>\n\nThat did not work on my side, and "
                "nothing was changed.\n<i>Try again in a moment. The error is "
                "logged for the owner.</i>")


async def _tell_failure(client, upd: dict) -> None:
    """A command that crashed answers in one compact line -- never silence
    (which looks exactly like a dead bot) and never the exception, whose text
    can carry a provider URL, a key or a stack of internals."""
    try:
        m = upd.get("message") or upd.get("edited_message") or {}
        chat_id = (m.get("chat") or {}).get("id")
        if chat_id and str(m.get("text") or "").startswith("/"):
            await commands.reply(client, chat_id, FAILURE_TEXT, m.get("message_id"))
    except Exception as e:                                   # noqa: BLE001
        print("[telegram] could not report the failure:", type(e).__name__)


@app.post("/telegram")
async def telegram(req: Request):
    if TG_SECRET and not hmac.compare_digest(
            str(req.headers.get("x-telegram-bot-api-secret-token") or ""),
            TG_SECRET):
        return Response(status_code=401)
    try:
        upd = await req.json()
    except Exception:
        return Response(status_code=400)
    if not _fresh_update(upd):
        print("[telegram] ignored a redelivered update", upd.get("update_id"))
        return {"ok": True}
    t0 = time.monotonic()
    ok, err = True, None
    try:
        if cq := upd.get("callback_query"):
            await commands.handle_callback(client, cq)
        elif msg := (upd.get("message") or upd.get("edited_message")):
            await commands.handle(client, msg)
        elif mcm := upd.get("my_chat_member"):
            await commands.handle_membership(client, mcm)
    except Exception as e:                # a bad update must never 500 Telegram
        ok, err = False, type(e).__name__
        print("[telegram]", type(e).__name__, e)
        await _tell_failure(client, upd)
    # Who used what, recorded here rather than inside the router.
    #
    # The router has around thirty early returns -- a locked chat, a gate
    # refusing, a paste handled instead of a command -- and instrumenting it in
    # place would need a line at each or would miss most of them. Those are
    # exactly the rows worth having: a command that was refused is still a
    # command somebody tried. This is the one place every update passes
    # through, so it sees all of them, including the refusals.
    _log_update(upd, ok, err, int((time.monotonic() - t0) * 1000))
    return {"ok": True}


def _log_update(upd: dict, ok: bool, err, ms: int) -> None:
    """The verb, who ran it, and the address if there was one. Never the text.

    Wrapped in its own try because analytics may not break the webhook: an
    exception here would 500 Telegram, and Telegram answers a 500 by
    redelivering the same update -- turning a logging bug into every command
    running twice.
    """
    try:
        msg = (upd.get("message") or upd.get("edited_message")
               or (upd.get("callback_query") or {}).get("message") or {})
        frm = ((upd.get("callback_query") or {}).get("from")
               or msg.get("from") or {})
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if upd.get("callback_query"):
            # A button press is activity, not a command. Recorded as such so
            # the two are not averaged together in a "commands" count.
            if frm.get("id"):
                datarecord.repo.touch_user(frm["id"], frm.get("username"))
                datarecord.repo.record_activity(
                    frm["id"], "button", chat_id=(msg.get("chat") or {}).get("id"),
                    detail=((upd["callback_query"].get("data") or "").split("|")[0]
                            or None))
            return
        if not text.startswith("/"):
            return                       # a paste is not a command
        parts = text.split()
        cmd = parts[0].lstrip("/").split("@")[0].lower()
        if not cmd:
            return
        entity = next((a for a in parts[1:] if commands.CA.match(a)), None)
        chain = None
        if entity:
            chain = "evm" if entity.startswith("0x") else "solana"
        datarecord.command(
            cmd, telegram_id=frm.get("id"),
            chat_id=(msg.get("chat") or {}).get("id"),
            username=frm.get("username"), chain=chain, entity=entity,
            ok=ok, error=err, duration_ms=ms)
    except Exception as e:
        print("[usage]", type(e).__name__, str(e)[:90])


# The admin dashboard's API. Mounted unconditionally and refusing
# unconditionally: with no ADMIN_API_TOKEN set every route answers 503, so an
# unconfigured deploy has no admin surface rather than an open one.
try:
    from dashboard.api import router as _admin_router
    from dashboard.api import record_latency as _record_latency
    app.include_router(_admin_router)
    # Section 44: the product read layer. Mounted beside the admin API and
    # authorised by the SAME `_auth`, so "fails closed without a token" is
    # one implementation rather than two that can drift apart.
    try:
        from dashboard.product_api import router as _product_router
        app.include_router(_product_router)
    except Exception as e:                                   # noqa: BLE001
        print("[boot] product API not mounted", type(e).__name__, e)
    # The autonomous subsystem's own routes, mounted on the APP rather than
    # included into the admin router: that router already carries the
    # /admin/api prefix and this one carries the whole path, so nesting them
    # would serve every autonomous route at /admin/api/admin/api/autonomous.
    # Mounted in its own try so the newest surface cannot cost the bot its
    # existing admin API if it fails to import.
    try:
        from dashboard.autonomous_api import router as _auto_router
        app.include_router(_auto_router)
    except Exception as _e:                                  # noqa: BLE001
        print("[admin] autonomous routes unavailable:",
              type(_e).__name__, str(_e)[:120])

    # Same shape, same reason, its own try: the pattern layer is the newest
    # surface in the repo and must not be able to cost the dashboard the
    # routes that already work.
    try:
        from dashboard.patterns_api import router as _patterns_router
        app.include_router(_patterns_router)
        from dashboard.learning_api import router as _learning_router
        app.include_router(_learning_router)
    except Exception as _e:                                  # noqa: BLE001
        print("[admin] pattern routes unavailable:",
              type(_e).__name__, str(_e)[:120])

    # Its OWN try, not folded in above. The Nansen layer is optional and
    # deletable, so a missing package must cost the dashboard nothing --
    # including the learning routes it would otherwise have been grouped
    # with.
    try:
        from dashboard.nansen_api import router as _nansen_router
        app.include_router(_nansen_router)
    except Exception as _e:                                  # noqa: BLE001
        print("[admin] nansen routes unavailable:",
              type(_e).__name__, str(_e)[:120])

    # Its own try again, and it matters more here than anywhere above: the
    # operations routes are what an operator opens WHEN SOMETHING IS
    # WRONG. A failure to import them must cost the rest of the dashboard
    # nothing, because the rest of the dashboard is how they would find
    # out why.
    try:
        from dashboard.ops_api import router as _ops_router
        app.include_router(_ops_router)
    except Exception as _e:                                  # noqa: BLE001
        print("[admin] ops routes unavailable:",
              type(_e).__name__, str(_e)[:120])

    @app.middleware("http")
    async def _admin_latency(request: Request, call_next):
        """Part 58: dashboard API latency per route template."""
        if not request.url.path.startswith("/admin/api/"):
            return await call_next(request)
        t0 = time.perf_counter()
        try:
            from data import engine as _engine
            tok = _engine.begin_request()
        except Exception:                                    # noqa: BLE001
            _engine, tok = None, None
        response = await call_next(request)
        route = request.scope.get("route")
        template = getattr(route, "path", None) or "unmatched"
        try:
            n, db_ms = _engine.end_request(tok) if _engine else (None, None)
            size = response.headers.get("content-length")
            _record_latency(template, (time.perf_counter() - t0) * 1000.0,
                            response.status_code, queries=n, db_ms=db_ms,
                            nbytes=int(size) if size and size.isdigit() else None)
        except Exception:                                    # noqa: BLE001
            pass
        return response
except Exception as _e:                              # pragma: no cover
    print("[boot] admin API not mounted:", type(_e).__name__, str(_e)[:120])


# The dashboard's compiled bundle, served from this same container.
#
# A catch-all route rather than a StaticFiles mount, for two reasons. The
# router above owns /admin/api and must keep winning -- a mount at /admin could
# swallow it depending on registration order, and that failure would look like
# the API being down rather than being shadowed. And React Router uses real
# paths (/admin/alerts, /admin/wallets), so a request for one has to return
# index.html rather than 404: those paths exist in the browser's router, not on
# disk.
_ADMIN_DIST = pathlib.Path(__file__).parent / "dashboard" / "web" / "dist"


@app.get("/admin")
@app.get("/admin/{path:path}")
async def admin_spa(path: str = ""):
    """The admin single-page app, or a plain explanation of why there is none."""
    # An API path the router does not know is a missing ROUTE, not a page of
    # the app. Answering it with index.html and a 200 meant a call to an
    # endpoint this deploy does not have -- the login gate's /auth/check on an
    # older build -- looked like success.
    if path == "api" or path.startswith("api/"):
        return JSONResponse({"detail": "not found"}, status_code=404)
    if not _ADMIN_DIST.is_dir():
        return JSONResponse(
            {"detail": "the dashboard bundle is not built into this deploy "
                       "(dashboard/web/dist is missing)"}, status_code=503)
    # A real file if it is one, index.html otherwise. resolve() and the
    # is_relative_to check are what stop /admin/../../etc/passwd walking out of
    # the bundle -- the path comes from a URL and is not trusted.
    target = (_ADMIN_DIST / path).resolve()
    if path and target.is_file() and target.is_relative_to(_ADMIN_DIST.resolve()):
        return FileResponse(target)
    # A MISSING ASSET IS A MISSING FILE, not a page of the app. AFTER the
    # is_file() check above, or this 404s the real bundle and takes the
    # whole dashboard down -- which is what the first version of this did,
    # caught by its own test.
    #
    # Reported as "I am not able to load the web dashboard". Every deploy
    # content-hashes the bundle and deletes the previous one, so a browser
    # holding a cached index.html asks for a filename that is gone, and
    # this fell through to index.html with a 200 and `text/html`. The
    # browser refuses to execute HTML as a script, the page is blank, and
    # nothing in the console names the cause. A 404 is at least loud.
    #
    # `/admin/wallets` genuinely IS a page of the app and still falls
    # through; `/admin/assets/index-OLD.js` never was.
    if path.startswith("assets/"):
        return JSONResponse({"detail": "not found"}, status_code=404)
    index = _ADMIN_DIST / "index.html"
    if not index.is_file():
        return JSONResponse({"detail": "dashboard bundle is incomplete"},
                            status_code=503)
    # NEVER CACHE THE SHELL. It is the one file whose name does not change
    # between deploys, and it is the file that names the ones that do -- so
    # a cached copy points a browser at assets this deploy deleted. The
    # assets themselves are content-hashed and may be cached for ever; this
    # must not be, or a deploy does not reach anybody already holding one.
    return FileResponse(index, headers={
        "Cache-Control": "no-store, must-revalidate"})


async def backfill_worker() -> None:
    try:
        from services import wallet_backfill
        # Learn Solscan's plan once, before the worker could need it: with
        # Helius healthy nothing else ever calls Solscan, so its refusal was
        # never seen and /health said "ok". Cached on disk for 6 hours.
        try:
            from providers import solscan as _solscan
            print("[boot] solscan plan:", await _solscan.probe_plan())
        except Exception as e:                               # noqa: BLE001
            print("[boot] solscan probe", type(e).__name__)
        await wallet_backfill.worker()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[backfill worker]", type(e).__name__, str(e)[:120])


async def discovery_queue_worker() -> None:
    """Drain the re-scan queue, ONE contract at a time.

    Asked for as "scan them all at one time, or maybe add to queue": the
    queue is the answer to the first half. Stage 1 of a run reads holders
    from a provider, and forty-one of those together is the spike that
    earns a rate limit -- one shared with the watcher's alert path, so a
    burst here costs alerts somewhere else.

    `GAP_SECONDS` between scans is a throttle on the BURST, not on any
    one call: a loop that starts the next read the millisecond the last
    returns is the same forty-one back-to-back reads wearing a queue's
    name.
    """
    try:
        from services import discovery_queue as Q
        from services import wallet_discovery
        while True:
            job = Q.claim_next()
            if not job:
                await asyncio.sleep(10)
                continue
            try:
                out = await wallet_discovery.run_pipeline(
                    job["chain"], job["token"], symbol=job.get("symbol"),
                    requested_by=job.get("requested_by"), source="QUEUE")
                if out.get("ok"):
                    Q.finish(int(job["id"]), run_id=out.get("run_id"))
                else:
                    # The reason travels onto the row. A queue entry that
                    # just says FAILED sends somebody to the logs.
                    Q.finish(int(job["id"]), run_id=out.get("run_id"),
                             error=str(out.get("error") or "failed"))
            except asyncio.CancelledError:
                raise
            except Exception as e:                           # noqa: BLE001
                Q.finish(int(job["id"]),
                         error=f"{type(e).__name__}: {str(e)[:160]}")
            await asyncio.sleep(Q.GAP_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[discovery queue worker]", type(e).__name__, str(e)[:120])


async def patterns_worker() -> None:
    """The pattern research layer's loop, wrapped like every other worker.

    It has no alert seam and needs none. The layer measures and publishes;
    the only thing that can make one of its findings influence what the bot
    says is an operator pressing a button on the dashboard, and that route
    is in `dashboard/patterns_api.py` rather than here.
    """
    try:
        from autonomous.patterns import worker as _patterns
        await _patterns.worker()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[patterns worker]", type(e).__name__, redact(e)[:160])


def _patterns_health() -> dict:
    """Never let the newest layer break the one window into the bot."""
    try:
        from autonomous.patterns import worker as _patterns
        return _patterns.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


# ------------------------------------------------------------ operations --
#
# The supervision, routing and QA layer. Additive like every other package
# beside it: delete `ops/` and this file still boots, because each hook
# below is inside its own try and nothing above depends on any of them.


async def _ops_send(kind: str, address: str, text: str, meta: dict):
    """The ONE place a routed message leaves this process.

    Returns Telegram's message id, or None. None is a real answer and is
    treated as a failure by the caller: `_send_one` in the deployment
    worker learned that the expensive way, counting a callback that
    returned nothing as a delivered card.
    """
    if kind == "DISCORD_CHANNEL":
        return None                  # the Discord mirror is not a sink yet
    got = await commands.tg("sendMessage", chat_id=int(address), text=text,
                            parse_mode="HTML",
                            disable_web_page_preview=True)
    if isinstance(got, dict) and got.get("ok") is False:
        # tg() RETURNS {"ok": false, "description": ...} on a refusal
        # rather than raising. Read, never assumed -- a refused card that
        # counted as sent is the bug this whole ledger exists to expose.
        raise RuntimeError(str(got.get("description"))[:160])
    if isinstance(got, dict):
        return (got.get("result") or {}).get("message_id")
    return got


async def _ops_notify(category: str, text: str, meta: dict | None = None):
    """Route one operations card. Delivery decides who hears it."""
    from ops import delivery as _del
    meta = dict(meta or {})
    event = str(meta.get("incident_id") or meta.get("repair_id") or
                meta.get("digest") or "")
    return await _del.dispatch(category, subject=meta.get("subsystem"),
                               event=event, text=text, meta=meta)


async def _ops_read_commands():
    """What Telegram says is published. Used to VERIFY a republish."""
    got = await commands.tg("getMyCommands")
    if isinstance(got, dict):
        return got.get("result") or []
    return got or []


def _ops_webhook_state():
    """How many addresses the webhook SHOULD carry, for verification.

    The same expression `commands.sync_webhook` pushes -- tracked wallets
    plus watched pools -- rather than a second idea of what belongs on the
    webhook. Two places deciding one fact will drift, and the drift here
    would be a resync that verified against the wrong list and reported a
    repair.
    """
    try:
        return {"addresses": len(personal.tracked_addresses("solana")
                                 | set(watch.pools()))}
    except Exception as e:                                   # noqa: BLE001
        return {"addresses": 0, "why": type(e).__name__}


def _register_workers() -> None:
    """Tell `ops/registry.py` what exists, and how to make a new one.

    Every restart callable is written HERE, in source, closing over this
    module's globals. `ops/` can restart what it was handed and nothing
    else -- there is no path from a stored row to starting a task.
    """
    try:
        from ops import registry as _reg
        from ops import supervisor as _sup
        from ops import delivery as _del
    except Exception as e:                                   # noqa: BLE001
        print("[ops] registry unavailable:", type(e).__name__, str(e)[:120])
        return

    def _restart_of(var, factory):
        def restart():
            globals()[var] = asyncio.create_task(factory())
        return restart

    def _enabled_of(health):
        """Ask the SUBSYSTEM whether it is on, never a second env read.

        Each of these already publishes `enabled` in its own health
        block, computed by its own contract -- and those contracts do not
        agree on a spelling: `AUTONOMOUS_ENGINE` defaults to ON and is
        disabled by "0", while `NANSEN_ENABLED` defaults to OFF and is
        enabled by "1". A switch table here would have got both backwards
        and reported the engine as off on every deploy that never set it.
        """
        if health is None:
            return lambda: True

        def ask():
            try:
                got = health() or {}
                return bool(got.get("enabled", True))
            except Exception:                                # noqa: BLE001
                return True
        return ask

    def _deploy_health():
        try:
            from services import deploy_worker as _dw
            return _dw.health()
        except Exception as e:                               # noqa: BLE001
            return {"error": type(e).__name__}

    specs = [
        ("followup_worker", "_worker", followup_worker, None, True),
        ("deploy_worker", "_deploy_worker", deployintel_worker,
         _deploy_health, True),
        ("backfill_worker", "_backfill_worker", backfill_worker, None, False),
        ("autonomous_worker", "_autonomous_worker", autonomous_worker,
         _autonomous_health, False),
        ("patterns_worker", "_patterns_worker", patterns_worker,
         _patterns_health, False),
        ("learning_worker", "_learning_worker", learning_worker,
         _learning_health, False),
        ("nansen_worker", "_nansen_worker", nansen_worker,
         _nansen_health, False),
        # `own_health`, NOT `_ops_health`. The deep block includes the
        # worker registry, and the registry asks every worker for its
        # health -- registering the deep one made the snapshot call
        # itself until the stack ran out.
        ("ops_worker", "_ops_worker", ops_worker, _ops_own_health, False),
        ("wallet_alpha_worker", "_alpha_worker", wallet_alpha_worker,
         _wallet_alpha_health, False),
    ]
    for name, var, factory, health, critical in specs:
        try:
            _reg.register(name, task=(lambda v=var: globals().get(v)),
                          restart=_restart_of(var, factory),
                          health=health, enabled=_enabled_of(health),
                          critical=critical)
        except Exception as e:                               # noqa: BLE001
            print("[ops] could not register", name, type(e).__name__, e)

    # What the playbooks need in order to act. Each is a function in THIS
    # module; a playbook with no entry here says so rather than pretending
    # it ran.
    _sup.CTX.update({
        "republish": _publish_commands,
        "read_commands": _ops_read_commands,
        "sync_webhook": lambda: commands.sync_webhook(client),
        "webhook_state": _ops_webhook_state,
        "recover_scans": _ops_recover_scans,
    })
    _del.SENDER = _ops_send
    _install_producers()
    print(f"[ops] {len(_reg.registered())} worker(s) registered, "
          f"{len(_sup.CTX)} repair hook(s) installed")


# Producer tasks, kept. `create_task` returns a task the event loop holds
# only weakly once it is not scheduled, so a fire-and-forget notification
# can be collected mid-flight -- the same reason every worker handle in
# this module is kept. Bounded by construction: each task is discarded the
# moment it finishes.
_PRODUCER_TASKS: set = set()


def _spawn(coro) -> None:
    """Run a producer's async half from a synchronous hook.

    The hooks fire from inside `data.record.watch_alert`, the deployment
    worker and the assessor, none of which may be slowed down or taken
    down by the notification layer. With no running loop -- a test, a
    script -- the coroutine is closed rather than left pending, which
    keeps "nothing was routed" and "a coroutine was never awaited" from
    looking the same.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return
    task = loop.create_task(coro)
    _PRODUCER_TASKS.add(task)
    task.add_done_callback(_PRODUCER_TASKS.discard)


def _install_producers() -> None:
    """Wire the existing intelligence into the notification categories.

    Five hooks, each at the ONE place its subsystem records the thing that
    already happened. None of them decides anything: `ops/producers.py`
    translates a decision another layer made into a signal, and the
    routing layer decides who hears it.

    Each is installed in its own try. A layer that cannot be imported --
    `nansen/` deleted, `learning/` unavailable -- must cost the others
    nothing, which is the same rule the routers upstairs are mounted by.
    """
    from ops import producers as _prod

    def _try(what, fn):
        try:
            fn()
        except Exception as e:                               # noqa: BLE001
            print(f"[ops] {what} producer unavailable:",
                  type(e).__name__, str(e)[:120])

    def _wallet():
        datarecord.ON_ALERT = lambda hit, alert_id=None: _spawn(
            _prod.on_wallet_alert(hit, alert_id))

    def _deploy():
        from services import deploy_worker as _dw
        _dw.ON_SENT = lambda alert, trigger, dep_id=None: _spawn(
            _prod.on_deployment(alert, trigger, dep_id))

    def _assess():
        from learning import dataset as _ds
        _ds.ON_ASSESSED = lambda run, got: _spawn(
            _prod.on_assessment(run, got))

    for what, fn in (("wallet", _wallet), ("deployment", _deploy),
                     ("assessment", _assess)):
        _try(what, fn)


async def _ops_recover_scans() -> int:
    from audit.command import recover_interrupted
    from commands import tg
    return int(await recover_interrupted(client, tg) or 0)


async def ops_worker() -> None:
    """Supervision, self-repair, dashboard QA and the digest.

    OFF by default and by deploy. With `OPS_ENABLED` unset the loop polls
    slowly and reads nothing, so "is it running" and "is it switched on"
    stay two separate questions -- the same shape as Nansen.
    """
    try:
        from ops import worker as _ops
        await _ops.worker(notify=_ops_notify)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[ops worker]", type(e).__name__, redact(e)[:160])


def _ops_health() -> dict:
    """Never let the newest layer break the one window into the bot."""
    try:
        from ops import worker as _ops
        return _ops.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__, "enabled": False,
                "state": "UNKNOWN"}


def _ops_own_health() -> dict:
    """The SHALLOW block, for the worker registry. See the note there."""
    try:
        from ops import worker as _ops
        return _ops.own_health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__, "enabled": False}


async def nansen_worker() -> None:
    """The optional Nansen enrichment loop.

    Wrapped like every other worker here, and additive twice over: the
    package can be deleted, and with `NANSEN_ENABLED` unset the loop polls
    slowly and opens no socket. It is the only thing in this process that
    can spend a Nansen credit, which is why it is the only thing that has
    to be switched on deliberately.
    """
    try:
        from nansen import worker as _nansen
        await _nansen.worker()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[nansen worker]", type(e).__name__, redact(e)[:160])


def _nansen_health() -> dict:
    """Never let the newest and most optional layer break /health."""
    try:
        from nansen import worker as _nansen
        return _nansen.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__, "enabled": False}


async def learning_worker() -> None:
    """The training-data layer's loop.

    It builds point-in-time examples out of rows the bot already wrote,
    measures what happened after them, and fits baselines into a registry.
    It has no alert seam and no ACTIVE state to reach: nothing in this
    process reads a prediction, so the worst a broken pass can do is stop
    producing data nobody is waiting for.
    """
    try:
        from learning import worker as _learning
        await _learning.worker()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[learning worker]", type(e).__name__, redact(e)[:160])


def _learning_health() -> dict:
    """Never let the newest layer break the one window into the bot."""
    try:
        from learning import worker as _learning
        from learning import dataset as _dataset
        got = _learning.health()
        got["dataset"] = {k: v for k, v in (_dataset.health() or {}).items()
                          if k in ("examples", "eligible", "waiting",
                                   "excluded", "dataset_version",
                                   "by_eligibility")}
        return got
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


async def autonomous_worker() -> None:
    """The autonomous engine's loop, wrapped like every other worker here.

    Wrapped rather than started directly so an import error or a bad pass can
    never take the boot with it: this subsystem is additive, and a product
    that will not start because its newest and least proven component threw is
    the opposite of additive.
    """
    try:
        from autonomous import engine as _auto
        _auto.ALERT_SINK = _autonomous_alert_sink
        await _auto.worker()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[autonomous worker]", type(e).__name__, str(e)[:160])


def autonomous_alerts_on() -> bool:
    """Whether a confirmed autonomous finding may actually be sent.

    OFF by default, and deliberately separate from `AUTONOMOUS_ENGINE`. The
    engine earning its first alert and the bot posting its first unasked
    message are two different decisions, and the second one is the owner's:
    every card this bot sends unprompted goes through an approval gate, and a
    brand new source of them starts silent so its verdicts can be read on the
    dashboard before anybody's phone buzzes. Set AUTONOMOUS_ALERTS=1 to open
    it; the engine keeps deciding either way, and /health counts what is
    waiting.
    """
    return (os.environ.get("AUTONOMOUS_ALERTS") or "0").strip() in (
        "1", "on", "true", "yes")


# How long one subject stays quiet after the engine has spoken about it.
# The investigation queue already refuses to hand the same investigation over
# twice; this is the second guard, on the SUBJECT, because a settled
# investigation can be reopened by a new event and "the same token again
# ninety seconds later" is the shape of spam whatever opened it.
AUTONOMOUS_ALERT_COOLDOWN_S = 6 * 3600


def _autonomous_recently_alerted(chain, subject) -> bool:
    """Has the engine already spoken about this subject lately?"""
    if not chain or not subject:
        return False
    try:
        from data import engine as _dbe
        n = _dbe.scalar(
            "SELECT COUNT(*) AS n FROM alerts WHERE chain=? AND token=? "
            "AND alert_type LIKE 'autonomous%' AND triggered_at>?",
            (chain, subject, int(time.time()) - AUTONOMOUS_ALERT_COOLDOWN_S),
            default=0)
        return bool(n)
    except Exception:                                        # noqa: BLE001
        # A store that cannot answer is not permission to send. Treated as
        # "yes, recently" so a failing read can never turn into a repeat.
        return True


async def _autonomous_alert_sink(payload: dict):
    """Hand one confirmed finding to the ledger and, if it is open, the owner.

    This is the ONLY door between the autonomous engine and anything a person
    sees, and it is deliberately narrow.

    **The ledger first.** `repo.record_alert` is the same function every other
    alert is recorded through, so an autonomous finding is graded on the same
    horizons as a tracked buy and appears in the same outcome tables. The
    trigger figures are passed under the names the payload actually uses --
    `trigger_price`, not `price_usd`. They were read under the wrong names
    until now, which stored NULLs: `record_performance` computes its return
    against the trigger price, so every horizon would have matured and
    measured nothing, forever, without ever looking broken.

    **Then the owner, and only the owner.** An alert is a signal, not a
    subscription: no room asked to hear from the autonomous engine, so
    nothing is sent to one. The admin DM is the whole audience, which is also
    why this is not routed through `broadcast.py` -- that gate exists to show
    the owner what is about to be said to OTHER people, and here the owner is
    the only reader.

    Returns the alert id when the finding was recorded, which is what the
    engine stores against the investigation. A card that could not be
    delivered does not un-record the finding; it is printed and the id stands,
    because the grading is of the signal and not of the delivery.
    """
    if not autonomous_alerts_on():
        return None
    chain = payload.get("chain")
    subject = payload.get("token") or payload.get("wallet")
    if _autonomous_recently_alerted(chain, subject):
        return None
    try:
        from data import repo as _repo
        head = payload.get("headline") or {}
        alert_id = _repo.record_alert(
            chain, subject, payload.get("alert_type") or "autonomous",
            symbol=head.get("symbol"),
            trigger_price=payload.get("trigger_price"),
            trigger_mcap=payload.get("trigger_mcap"),
            trigger_liquidity=payload.get("trigger_liquidity"),
            payload=payload)
    except Exception as e:                                   # noqa: BLE001
        print("[autonomous sink]", type(e).__name__, redact(e)[:120])
        return None

    try:
        from audit import render
        from commands import tg
        card = render.autonomous(payload)
        for admin in sorted(config.ADMIN_IDS or ()):
            await tg(client, "sendMessage", chat_id=int(admin), text=card,
                     parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:                                   # noqa: BLE001
        print("[autonomous card]", type(e).__name__, redact(e)[:120])

    # The notification layer, after the ledger and after the admin card.
    # LAST on purpose: this sink's contract is to return the alert id, and
    # a routing failure must not turn a recorded finding into an
    # unrecorded one. The engine's own cooldown above has already run, so
    # this cannot be reached twice for one subject inside it.
    try:
        from ops import producers as _prod
        await _prod.on_autonomous(payload)
    except Exception as e:                                   # noqa: BLE001
        print("[autonomous route]", type(e).__name__, redact(e)[:120])
    return alert_id


def _autonomous_health() -> dict:
    """Never let the newest subsystem break the one window into the bot."""
    try:
        from autonomous import engine as _auto
        out = _auto.health()
        out["alerts_open"] = autonomous_alerts_on()
        return out
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _provider_health() -> dict:
    try:
        from providers import registry
        from services import wallet_backfill
        rows = {p["provider"]: {k: p.get(k) for k in
                                ("configured", "state", "calls_today",
                                 "remaining_today", "unsupported")
                                if p.get(k) not in (None, [])}
                for p in registry.status()["providers"]}
        q = wallet_backfill.metrics()
        return {"sources": rows,
                "backfill": {k: q.get(k) for k in
                             ("queue_depth", "oldest_queued_s", "by_state",
                              "run_p50_s", "run_p95_s", "failure_rate_24h",
                              "stale_running")}}
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


@app.get("/chart/{key}.png")
async def scan_chart(key: str):
    """The chart a /scan drew, for Telegram to fetch as the card's preview
    (.184). Serves only what this process drew and kept -- never draws on
    request, so the route cannot be used to make the server call providers."""
    png = audit_chart.shot(key)
    if not png:
        return Response(status_code=404)
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=21600"})


#: /health is polled by the status bar, and it is 4.2 SECONDS of work.
#:
#: Measured on production, three times: 4.27s, 4.45s, 4.16s. It contains
#: no `await` at all, so every one of those seconds ran ON THE EVENT
#: LOOP -- the webhook, the workers and every other request waited
#: behind a status check. `app.py` already records this trap one
#: subsystem over ("a 50,000-row DELETE runs ON THE EVENT LOOP and takes
#: the health route with it"); this is the health route doing it to
#: everything else.
#:
#: Two changes, and the cache is the smaller one. Running the body in a
#: thread is what stops it blocking; the cache stops a polling dashboard
#: paying for it repeatedly. Three seconds, because /health is also how
#: a deploy is confirmed and a longer window would show the old release
#: string after the new one is live.
_HEALTH_TTL = 3.0
_health_cache: dict = {"at": 0.0, "doc": None}


@app.get("/health")
async def health():
    """Liveness plus a config audit -- booleans only, never values."""
    now = time.time()
    doc = _health_cache["doc"]
    if doc is not None and now - _health_cache["at"] < _HEALTH_TTL:
        return doc
    # IN A THREAD. Everything below is synchronous store work, and
    # `async def` without an await is a promise to the event loop that
    # this function does not keep.
    t0 = time.perf_counter()
    doc = await asyncio.to_thread(_health_doc)
    # THE WHOLE THING, measured where the caller feels it.
    #
    # The per-block timings summed to about 620ms against a 4.1s
    # request, and a gap that large is not twenty small blocks -- it is
    # either time spent between them or time spent waiting. The store is
    # ONE connection under ONE lock, so a health read competes with the
    # webhook and every worker for it, and that wait lands between the
    # calls rather than inside any of them.
    try:
        doc.setdefault("state", {})["health_ms"] = round(
            (time.perf_counter() - t0) * 1000, 1)
    except Exception:                                        # noqa: BLE001
        pass
    _health_cache["at"] = now
    _health_cache["doc"] = doc
    return doc


#: Time each block of /health, so a slow one names itself.
#:
#: /health took 4.1 SECONDS against a 0.44s baseline on the same host,
#: and three rounds of reading the code guessed wrong about which part
#: -- `queue_health` was a real 1.7s and removing it moved the total by
#: almost nothing. Twenty blocks, any of which can turn slow as a table
#: grows, is exactly the shape that needs measuring rather than
#: reasoning about. The cost is a `perf_counter` per block.
def _timed(into: dict, name: str, fn):
    t0 = time.perf_counter()
    try:
        return fn()
    finally:
        ms = (time.perf_counter() - t0) * 1000
        # EVERY block, not just the slow ones. A 50ms floor hid the
        # answer: twenty blocks under the floor still add up, and the
        # gap between the total and the visible sum was 2,950ms with
        # nothing named. The floor was protecting the reader from the
        # one number that mattered.
        into[name] = round(ms, 1)


def _health_doc():
    """Liveness plus a config audit -- booleans only, never values."""
    _t: dict = {}
    a, b = _timed(_t, "store.counts", store.counts)
    cfg = {
        "helius_key":      bool(config.HELIUS_KEY),
        "telegram_token":  bool(config.TELEGRAM_TOKEN),
        "chat_ids":        len(CHAT_IDS),
        "admin_ids":       len(config.ADMIN_IDS),
        "public_url":      config.PUBLIC_URL or None,
        "helius_auth":     bool(WEBHOOK_SECRET),
        "telegram_secret": bool(TG_SECRET),
        "data_dir":        str(config.DATA_DIR),
        "data_dir_writable": os.access(config.DATA_DIR, os.W_OK),
        "persistent":      config.storage_is_persistent(),
        # Which product this build believes it is. A release string says what
        # shipped; this says what it was trying to be.
        "objective_version": config.RAYTRACK_PRODUCT_OBJECTIVE_VERSION,
    }
    missing = [k for k, v in (("HELIUS_API_KEY", cfg["helius_key"]),
                              ("TELEGRAM_BOT_TOKEN", cfg["telegram_token"]),
                              ("TELEGRAM_CHAT_IDS", cfg["chat_ids"]),
                              ("TELEGRAM_ADMIN_IDS", cfg["admin_ids"]),
                              ("PUBLIC_URL", cfg["public_url"]),
                              ("WEBHOOK_AUTH", cfg["helius_auth"]),
                              ("TELEGRAM_WEBHOOK_SECRET", cfg["telegram_secret"])) if not v]
    if not cfg["persistent"]:
        missing.append("DATA_DIR (edits lost on redeploy)")
    # State that silences the bot everywhere at once. Neither of these was
    # visible from outside, which is how "commands stopped working in every
    # chat but the home one" became a guess rather than a lookup.
    state = {
        "release":     changelog.RELEASES[0]["version"] if changelog.RELEASES else None,
        "lockdown":    access.lockdown_on(),
        # Cards Telegram refused (reason, method, length -- never the text).
        # A refused card is repaired and resent formatted, so this is how the
        # cause of a card that lost its formatting gets found.
        "telegram_refusals": list(getattr(commands, "TG_REFUSALS", []))[-5:],
        # False means Telegram only delivers commands addressed as
        # /cmd@thebot in groups -- privacy mode, fixed by making the bot an
        # admin of the group rather than by anything in here.
        "reads_groups": bool(getattr(config, "BOT_READS_ALL", False)),
        "chats":       len(_timed(_t, "chats", access.chats) or []),
        # Lookups that failed and what was recovered afterwards. Silent
        # failures were being printed to readers as facts.
        "repairs":     _timed(_t, "repairs", repairs.summary),
        "market":      _timed(_t, "market", audit_market.health),
        # The EVM explorers, counted from the calls already made. Blockscout
        # goes down as a whole host, not per address, and until this was here
        # the only symptom was a command answering something wrong.
        "explorers":   _timed(_t, "explorers", audit_evm.explorer_health),
        # The durable store and what the providers are costing. Both are
        # cheap to compute and both were invisible before: "which API is
        # consuming the most" could not be answered at all.
        "store":       _timed(_t, "store", datastore.health),
        "claude":      _timed(_t, "claude", _claude_health),
        "api":         _timed(_t, "api", _api_health),
        # v35 providers and the backfill queue. Configured-or-not and states
        # only: an env var NAME can appear here, a value never can.
        "providers":   _timed(_t, "providers", _provider_health),
        # The autonomous subsystem, reported even when switched off: "off" and
        # "on but finding nothing" look identical from outside and are
        # completely different problems.
        "autonomous":  _timed(_t, "autonomous", _autonomous_health),
        # The research layer, reported separately from the engine because it
        # has its own switch: "watching but not mining" is a real state and a
        # combined block could not say it.
        "patterns":    _timed(_t, "patterns", _patterns_health),
        "learning":    _timed(_t, "learning", _learning_health),
        # Reported even when switched off, for the same reason the
        # autonomous block is: "off" and "on but finding nothing" look
        # identical from outside and are completely different problems.
        "nansen":      _timed(_t, "nansen", _nansen_health),
        # The operations layer: supervision, routing, repairs and QA.
        # Reported even when switched off, for the reason every other
        # block here is: "off" and "on and finding nothing" are different
        # problems that look identical from outside.
        "ops":         _timed(_t, "ops", _ops_health),
    }
    if state["lockdown"]:
        missing.append("LOCKDOWN IS ON (only the home rooms answer)")
    # Follow-up delivery, in enough detail to diagnose a production failure.
    #
    # `pending_followups` alone could not distinguish "nothing due" from
    # "everything silently marked done after failing to send", which is the
    # state this bot was actually in. A failed delivery is countable now, and
    # a growing `failed` is the signal that something is wrong with sending
    # rather than with the market.
    try:
        fu = _timed(_t, "followups", db.followup_health)
        state["followups"] = fu
        if fu.get("failed"):
            missing.append(f"{fu['failed']} follow-up(s) gave up after "
                           f"retrying — see status counts")
        # Something due long ago and still pending means the worker is not
        # running, which nothing else here would reveal.
        oldest = fu.get("oldest_due_ts")
        if oldest and time.time() - oldest > 3600:
            missing.append("a follow-up has been due for over an hour — the "
                           "worker may not be running")
    except Exception as e:
        state["followups"] = {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    # What the per-token enrichment budget turned away.
    #
    # A skipped buy used to be a bare `return None` -- no log, nothing here --
    # so a real dormant wallet putting $2.26k into a busy token produced
    # exactly the same silence as no dormant wallet buying at all. Reported
    # live before it was visible, which is the definition of a blind spot.
    try:
        lk = _timed(_t, "lookups", watch.lookup_health)
        state["lookups"] = lk
        if lk.get("skipped_total"):
            missing.append(
                f"{lk['skipped_total']} first-time buyer(s) went unexamined — "
                f"per-token enrichment budget spent")
    except Exception as e:
        state["lookups"] = {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    # Deployment intelligence. Reported even when it is off, because "off"
    # and "on but detecting nothing" look identical from outside and are
    # completely different problems -- the enrichment budget hid 508 skipped
    # buyers for exactly that reason before it was instrumented.
    # B7/B18: the market provider's own state, so a 429 flood is visible as a
    # cooldown rather than only as a wall of identical Activity lines.
    try:
        state["market_cooldown"] = _timed(_t, "market_cooldown", audit_market.dex_health)
        if state["market_cooldown"]["cooling_for"] > 0:
            missing.append(
                f"DexScreener cooling down for "
                f"{state['market_cooldown']['cooling_for']:.0f}s "
                f"(fallbacks in use)")
    except Exception as e:
        state["market_cooldown"] = {"error": f"{type(e).__name__}"}

    # The same thing for the RPC hosts deployer resolution uses. Measured
    # 2026-09-11: 7,233 of 22,442 resolution attempts came back rate limited,
    # and every one after the first in a window was a call we already knew
    # would fail. `calls_skipped` is what the cooldown saved.
    try:
        from intel import deployer as _deployer
        state["rpc_cooldown"] = _timed(_t, "rpc_cooldown", _deployer.rpc_health)
        if state["rpc_cooldown"].get("cooling"):
            for host, left in state["rpc_cooldown"]["cooling"].items():
                missing.append(f"{host} cooling down for {left:.0f}s "
                               f"(deployer resolution deferred, not failed)")
    except Exception as e:
        state["rpc_cooldown"] = {"error": f"{type(e).__name__}"}

    try:
        from services import deploy_settings, deploy_worker
        from data import deploy_store
        from services import deploy_mints
        di = _timed(_t, "deployintel.worker", deploy_worker.health)
        di["enabled_chats"] = len(_timed(_t, "deploy_settings.enabled_chats", lambda: deploy_settings.enabled_chats()))
        # What each chain can ACTUALLY detect, measured rather than assumed.
        # Two of five have no creation feed at all, and a health block that
        # did not say so would let "no deployments on BNB" read as a quiet
        # chain rather than as an absent capability.
        # Explicit wording: three chains detect token CREATION, two only see
        # a pool appear. §9 asks that nobody be able to mistake one for the
        # other by reading this panel.
        di["creation_coverage"] = _timed(_t, "deploy_mints.health", lambda: deploy_mints.health())
        di["detection_model"] = {
            "ethereum": "token creation (chain-wide log scan)",
            "base": "token creation (chain-wide log scan)",
            "robinhood": "token creation (chain-wide log scan)",
            "solana": "POOL DISCOVERY ONLY - no verified native creation feed",
            "bnb": "POOL DISCOVERY ONLY - no verified native creation feed",
        }
        # The queue, which is the difference between deferring work and
        # discarding it. `waiting` climbing without `ENRICHED` moving is the
        # shape of a budget that is too small, and it is invisible otherwise.
        # The queue already comes back on the pass result with a measured
        # throughput; recomputed here only when no pass has run yet.
        di.setdefault("queue", _timed(_t, "deployintel.queue",
                                      deploy_store.queue_health))
        # Why nothing alerted, over the last hundred enriched candidates.
        # §10: this is the thing that has to be readable BEFORE any threshold
        # is touched, and it was not readable at all.
        from services import deploy_diag
        di["alert_diagnosis"] = _timed(_t, "deploy_diag.summary", lambda: deploy_diag.summary(limit=100))
        # §13/§27: how far deployments get, and what the token validation
        # actually managed. Both read from stored rows rather than from this
        # process's counters, so a restart does not zero them.
        di["funnel"] = _timed(_t, "deploy_store.funnel_counts", lambda: deploy_store.funnel_counts())
        di["token_validation"] = {
            "validated_last_pass": di.get("validated"),
            "risk_blocked_last_pass": di.get("risk_blocked"),
            # §21: whether the feed is quiet because nothing happened, or
            # because everything interesting failed a gate.
            "actionability_last_pass": di.get("actionability"),
            "intelligence_only_last_pass": di.get("intel_only"),
            "tradeability_last_pass": di.get("tradeability"),
            "risk_levels_last_pass": di.get("risk_levels"),
            # Said here because it is the most surprising fact about the
            # feature and the one most likely to be read as a fault: four of
            # five chains have no quote path, so tradeability can only ever
            # reach VERIFIED on Solana.
            "route_checks": {"solana": "buy and sell quotes",
                             "ethereum": "unsupported", "base": "unsupported",
                             "bnb": "unsupported", "robinhood": "unsupported"},
            "lp_lock": "not establishable by this build on any chain",
        }
        # Public route: both per-room breakdowns are keyed by Telegram chat
        # id. Nothing a probe reads needs WHICH room -- "room 1 stops on the
        # chain, room 2 on the protocol" diagnoses exactly as well -- and a
        # public endpoint has no business publishing private group ids. The
        # admin API (`/intel/deployments/queue`) keeps the real keys.
        di = _timed(_t, "deployintel.anonymise",
                    lambda: _anonymise_rooms(di))
        state["deployintel"] = di
        # WHAT THE RADAR'S SOURCE GATE ADMITTED LAST PASS. The gate is
        # strict by design -- Pump.fun origin AND Raydium presence, with
        # unknown refused -- so it drops almost everything, and "the
        # radar found nothing worth watching" and "the gate let nothing
        # through to look at" are different failures that read
        # identically from outside. This radar has been reported broken
        # once for exactly that confusion, so the counts go where the
        # only window is.
        try:
            from services import radar as _rdr
            got = _rdr.last_gate()
            if got:
                state["radar_source_gate"] = got
            # And what the venue pass -- the thing that CLEARS that
            # backlog -- managed. It only printed when it answered
            # something, so a failed or empty pass looked exactly like
            # one that was never scheduled.
            vgot = _rdr.last_venue()
            if vgot:
                state["radar_venue_pass"] = vgot
            # And what the FILTER then did with what the gate let in.
            # "159 admitted" over an empty radar said nothing about why.
            sgot = _rdr.last_sweep()
            if sgot:
                state["radar_sweep"] = sgot
        except Exception:                                    # noqa: BLE001
            pass
        # Collection no longer depends on anybody listening, so staleness is
        # checked whether or not a chat has alerts on. It used to be gated on
        # `enabled_chats`, which meant the one configuration where the feed is
        # most likely to be quietly broken was the one nobody was watching.
        if di.get("last_pass_ts"):
            behind = int(time.time()) - int(di["last_pass_ts"])
            if behind > 5 * deploy_worker.POLL_SECONDS:
                missing.append(
                    f"deployment feed has not run for {behind // 60}m")
            elif di.get("detected") and not di.get("enriched"):
                # Detecting but never enriching means every deployment is
                # being dismissed before stage 3, which is a filter fault
                # rather than a quiet chain.
                missing.append("deployment feed detects but enriches nothing")
    except Exception as e:
        state["deployintel"] = {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    # Tracking, which is now the only recurring provider spend in the bot.
    #
    # SS27. The number that matters is `provider_calls`: if tracking is off
    # everywhere it must be zero, and if it is not zero this says exactly which
    # subscriptions are spending it. `no_change` beside `events_triggered` is
    # the second reading -- a hundred quiet checks per event is a threshold set
    # too tight, and there is no way to see that from outside without it.
    try:
        state["tracking"] = _timed(_t, "tracking",
                                   lambda: tracking_service.health(hours=1))
        if (state["tracking"].get("failed") or 0) > 5:
            missing.append(f"{state['tracking']['failed']} tracking check(s) "
                           f"failed in the last hour")
    except Exception as e:
        state["tracking"] = {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    # When the worker last completed a pass. A worker that has stopped is
    # otherwise invisible: every other number on this page keeps its last
    # value and looks healthy.
    state["worker"] = {
        "last_pass_ts": _worker_beat[0] or None,
        "seconds_since": (int(time.time() - _worker_beat[0])
                          if _worker_beat[0] else None),
    }
    if _worker_beat[0] and time.time() - _worker_beat[0] > 300:
        missing.append("the follow-up worker has not completed a pass in "
                       "over five minutes")

    # SLOWEST FIRST, and only blocks over 50ms: a list of twenty 0.1ms
    # entries is noise, and the one that matters is always the one that
    # got slow since last time.
    if _t:
        state["timings_ms"] = dict(
            sorted(_t.items(), key=lambda kv: -kv[1])[:12])
        state["timings_sum_ms"] = round(sum(_t.values()), 1)

    return {"ok": not missing, "wallets": a + b, "a_tier": a, "b_tier": b,
            "muted_min": _timed(_t, "store.muted", lambda: store.muted()), "pending_followups": _timed(_t, "db.pending_followups", lambda: db.pending_followups()),
            "state": state, "config": cfg, "missing": missing}


def _claude_health() -> dict:
    """Booleans only. Whether a key exists, never what it is."""
    try:
        from ai import claude
        return claude.health()
    except Exception as e:
        return {"configured": False, "error": type(e).__name__}


def _anonymise_rooms(di: dict) -> dict:
    """The deployment block with chat ids replaced by "room N".

    One numbering for both breakdowns, by sorted id, so "room 1" is the same
    room in `per_chat` and in `alert_diagnosis.per_chat`. Returns new dicts
    rather than editing in place: `deploy_worker.health()` is a shallow copy,
    and its nested `per_chat` is the worker's own, which the admin route reads.
    """
    def _id(k) -> str:
        return str(k).split(":", 1)[-1]

    out = dict(di)
    diag = out.get("alert_diagnosis")
    blocks = [out.get("per_chat"),
              diag.get("per_chat") if isinstance(diag, dict) else None]
    ids = sorted({_id(k) for b in blocks if isinstance(b, dict) for k in b})
    label = {cid: f"room {n}" for n, cid in enumerate(ids, 1)}
    if isinstance(out.get("per_chat"), dict):
        out["per_chat"] = {label[_id(k)]: v for k, v in out["per_chat"].items()}
    if isinstance(diag, dict) and isinstance(diag.get("per_chat"), dict):
        diag = dict(diag)
        diag["per_chat"] = {label[_id(k)]: v for k, v in diag["per_chat"].items()}
        out["alert_diagnosis"] = diag
    return out


def _api_health() -> dict:
    """Per-source call counts over the last day, cache hits included.

    Wrapped because /health must answer even when the store does not: an
    endpoint that 500s because its diagnostics failed is worse than one that
    says the diagnostics failed.
    """
    try:
        from data import usage as datausage
        return datausage.summary(hours=24).get("sources") or {}
    except Exception as e:
        return {"error": type(e).__name__}


@app.get("/stats")
async def stats():
    a, b = store.counts()
    return {**db.stats(24), "tracking": a + b,
            "pending_followups": db.pending_followups(),
            "policy": store.current_settings()}
