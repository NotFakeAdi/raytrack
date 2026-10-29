"""RayTrack — Helius webhook receiver -> Telegram alerts.

Policy (set in config / env):
  A-tier  : every buy >= MIN_BUY_SOL fires immediately.
  B-tier  : silent alone; surfaces only inside a conviction cluster.
  Confluence: CLUSTER_MIN_WALLETS independent tracked wallets each putting
            CONFLUENCE_MIN_USD+ into one token inside CONFLUENCE_WINDOW_MIN
            make ONE card (CONFLUENCE_MIN_SELLERS for a distribution), and
            again only when the independent count rises (services/confluence).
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
import trackprefs
import flows
import offloop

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
from audit import cardkit as audit_cardkit
from audit import chart as audit_chart
from audit import render as audit_render
from audit import watch
from config import WEBHOOK_SECRET, TG_SECRET, CHAT_IDS

client: httpx.AsyncClient | None = None
_worker: asyncio.Task | None = None
_dqueue_worker: asyncio.Task | None = None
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
# Stored candles for wallets' positions (services/token_candles): a bounded
# GeckoTerminal pass the wallet page queues and never waits on.
_candle_worker: asyncio.Task | None = None


async def _sync_after_watch_change() -> str | None:
    """`watch_service`'s webhook hook: every start / stop through it (the
    dashboard's buttons) pushes the watched set to Helius, on the bot's own
    client. None before the client exists (a test, a script): nothing is
    synced and nothing is claimed. 2026-10-21 watchlist audit: the dashboard
    never synced, so a watch started there could stay off Helius for hours."""
    if client is None:
        return None
    return await commands.sync_webhook(client)


try:
    from services import watch_service as _watch_service
    _watch_service.set_webhook_sync(_sync_after_watch_change)
except Exception as _e:                                      # noqa: BLE001
    print("[boot] watch webhook hook not set:", type(_e).__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client, _worker, _nansen_worker
    global _ops_worker, _backfill_worker, _alpha_worker, _dqueue_worker
    global _candle_worker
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
    # Before any worker or the boot webhook sync can spend a Helius call.
    _install_helius_quota()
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
          f"confluence>={config.CLUSTER_MIN_WALLETS} in "
          f"{config.CONFLUENCE_WINDOW_MIN}m, "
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
    # Where the event loop is when it stops answering (2026-10-21: /health
    # took 248 s and nothing said which line held the loop).
    import loop_watch
    loop_watch.start()
    asyncio.create_task(loop_watch.heartbeat())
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
    # The write-ahead log folded off the lock, every CHECKPOINT_EVERY_S.
    asyncio.create_task(_checkpoint_loop())
    # The request thread pool, read by /health (`_with_loop`): a sync route
    # waits here for a free thread, which no route timing can tell apart from
    # slow work (.562: /discovery/runs/{id}/wallets 19 s, 0.4 s of it store).
    global _THREAD_LIMITER
    try:
        import anyio.to_thread as _anyio_thread
        _THREAD_LIMITER = _anyio_thread.current_default_thread_limiter()
    except Exception:                                        # noqa: BLE001
        _THREAD_LIMITER = None
    # Rows the old writers filed under the wrong chain (CUBE twice on the
    # Tokens page, 2026-10-15), re-filed from stored evidence. Once: a
    # schema_meta marker, bounded, in a thread; counts on /health.
    asyncio.create_task(_repair_chains_on_boot())
    # Rows stored from a misread market cap ($Dacity, 2026-10-21: a child
    # token's cap measured "3,919x"), re-marked from stored rows. Once:
    # a schema_meta marker, paged and bounded, in a thread; counts on /health.
    asyncio.create_task(_repair_misreads_on_boot())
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
    asyncio.create_task(_warm_pages_on_boot())
    _worker = asyncio.create_task(followup_worker())
    # v35: bounded wallet-history backfills, one at a time, only for wallets
    # somebody asked about. Idle it is one indexed query every few seconds,
    # and a deploy with no provider keys runs every job to FAILED/UNAVAILABLE
    # with the env var named -- it cannot fail the boot.
    _backfill_worker = asyncio.create_task(backfill_worker())
    # The empty Entry timing / MFE / Capture cells (owner, 2026-10-10):
    # candles for the windows wallet pages asked about, a few calls a pass.
    _candle_worker = asyncio.create_task(candle_worker())
    # The autonomous engine, the pattern layer and the learning layer had
    # workers here until they were retired whole; see
    # docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md before bringing one back.
    #
    # The handle is kept like every other worker's: a bare create_task
    # has its only reference dropped and can be garbage collected mid-run.
    _dqueue_worker = asyncio.create_task(discovery_queue_worker(client))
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
    if _nansen_worker:
        _nansen_worker.cancel()
    if _backfill_worker:
        _backfill_worker.cancel()
    if _candle_worker:
        _candle_worker.cancel()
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


async def _warm_pages_on_boot() -> None:
    """All wallets and Good wallets built the moment the process is up
    (owner, 2026-10-29: "slow", All wallets on its skeleton right after
    .569 deployed). Their warm-ups ran only from the follow-up worker AFTER
    its first round of store passes -- retention alone took 36 s on boot --
    so the first visitor after every release paid the whole cold build.
    Each starts its own thread and returns; the worker keeps them warm."""
    await asyncio.sleep(2)
    for name in ("wallet_discovery", "wallet_overview"):
        try:
            mod = __import__(f"services.{name}", fromlist=["keep_warm"])
            mod.keep_warm()
        except Exception as e:
            print("[boot] page warm-up", name, type(e).__name__, str(e)[:90])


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
# Compressed answers (the 2026-10-14 perf audit): the wallet page's 184 KB
# document went out raw and again on every 90 s poll; gzip is 6-14x smaller
# on every large dashboard read. Under 2 KB is left alone (the webhook's
# replies, /health's small answers stay as they were).
from starlette.middleware.gzip import GZipMiddleware            # noqa: E402

app.add_middleware(GZipMiddleware, minimum_size=2048)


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
# ONE number with the card's (`enrich.sol_price` answers the last good price
# this old when a read fails), so the card and the ledger value a leg alike.
LEG_PRICE_MAX_AGE = enrich.SOL_PRICE_USABLE

# A market reading this old still describes the trade. Past it the leg keeps
# its quantity and its price and carries NO market cap, because a cap from
# hours earlier stamped on a memecoin trade is a number nobody measured.
LEG_MARKET_MAX_AGE = 900

# A cached reading's CAP is the trade's only while the reading's price is
# within this of the trade's own fill. Past it the cap is left NULL and the
# ledger derives the trade's cap from its own price x the supply
# (`wallet_ledger._trade_market`), labelled derived.
LEG_MARKET_PRICE_TOL = 0.10


def _leg_market(mint: str, fill: float | None = None) -> dict:
    """The last market reading the bot took for this mint, if it is recent.

    Read from the in-process market cache only. Nothing here fetches: the
    webhook path must not grow a provider call, and a leg with no cap is a leg
    with no cap.

    `fill` is the trade's own price per token (None unpriced). A reading up
    to LEG_MARKET_MAX_AGE old is a memecoin's market up to fifteen minutes
    before the trade: its cap was stored as the trade's RECORDED cap, a
    measurement at the trade -- a buy at 5x the reading's price got the
    reading's cap, the entry MC on the wallet page, the tracked entry's cap
    (and the credibility floor that reads it), and the supply the ledger
    infers from recorded caps (cap / the trade's price) all 5x low (review
    of the 2026-10-20 accuracy branch). So the cap is kept only while the
    reading's price is within LEG_MARKET_PRICE_TOL of the fill; liquidity
    and the reading's time are kept either way. Nothing is derived here
    (`data/migrate.py` v24: a derivation belongs beside its inputs).
    """
    try:
        from audit import market as _market
        hit = _market._cache.get(mint)
        if not hit or time.time() - hit[0] > LEG_MARKET_MAX_AGE:
            return {}
        row = hit[1] or {}
        mcap = row.get("marketCap")
        try:
            px = float(row.get("priceUsd") or 0.0)
            if fill and (not px or abs(px / float(fill) - 1)
                         > LEG_MARKET_PRICE_TOL):
                mcap = None
        except (TypeError, ValueError, ZeroDivisionError):
            mcap = None
        # `vol` and `created` (the token's EARLIEST pool, ms -> s) ride for
        # a full-tier buy card's 📊 line (owner, 2026-10-21: "5k+ ...
        # detailed analysis"): the same cached reading, never a fetch.
        made = row.get("earliestPairCreatedAt") or row.get("pairCreatedAt")
        return {"mcap": mcap, "liq": row.get("liquidityUsd"),
                "vol": row.get("volume24h"),
                "created": int(float(made) / 1000) if made else None,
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
        market = _leg_market(leg["mint"],
                             (usd / qty) if usd and qty else None)
        _repo.ingest_trade(Trade(
            chain="solana", tx_hash=leg["sig"], wallet=leg["wallet"],
            token=leg["mint"], side=leg["side"], qty=qty, usd=usd,
            price_usd=(round(usd / qty, 12) if usd and qty else None),
            quote_symbol=("USD" if stable and not sol_usd else "SOL"),
            ts=int(leg.get("ts") or 0),
            venue=leg.get("venue"), source="helius_webhook"),
            mcap_usd=market.get("mcap"), liq_usd=market.get("liq"),
            market_ts=market.get("ts"), market_basis=market.get("basis"),
            slot=leg.get("slot"), usd_basis=basis,
            # A buy this wallet paid for and had DELIVERED to another
            # (`flows.destination_buy`): stored on the row the webhook was
            # already writing -- no second write on the loop -- so the
            # ledger's replay takes the tokens straight back out of this
            # wallet's bag (`intel.positions._with_deliveries`).
            recipient=leg.get("recipient"))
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


#: A buy at least this many times the card that started a room's cooldown
#: is news again in that room (a 0.15 SOL test buy must not swallow the
#: 30 SOL entry that follows it).
COOLDOWN_BREAKTHROUGH_X = 3.0


def cooling(mint: str, recips: list, size_usd: float | None) -> list:
    """The recipients whose ROOM got a buy card for this token inside
    TOKEN_COOLDOWN_MIN and for whom this buy is not news. Per room (owner,
    2026-10-21: a ticked box with no number alerts on every size, and the
    one GLOBAL cooldown let a small card in one room silence a $50k buy in
    another); a buy COOLDOWN_BREAKTHROUGH_X times the size of the room's
    card goes through. A failed read cools nobody."""
    from data import tracked_alerts as _TA
    if config.TOKEN_COOLDOWN_MIN <= 0:          # switched off: nothing cools
        return []
    hot = _TA.recent_entry_rooms(
        "solana", mint, int(time.time()) - config.TOKEN_COOLDOWN_MIN * 60)
    if not hot:
        return []
    out = []
    for r in recips:
        try:
            room = int(r["deliver_to"])
        except (KeyError, TypeError, ValueError):
            continue
        if room not in hot:
            continue
        prev = hot[room]
        if (size_usd is not None and prev is not None
                and size_usd >= COOLDOWN_BREAKTHROUGH_X * prev):
            continue
        out.append(r)
    return out


def _schedule(landed, mint, kind, tok, wallet, sol_spent, usd_spent=None,
              fill=(None, None), at=None):
    """Queue the outcome check, but only for rooms that asked to be told.

    `usd_spent` is the buy's dollar size (`flows.value_leg`) or None when it
    could not be priced; `sol_spent` is kept for a purely SOL-paid leg only
    (`_followup_sizes`), so a USDC buy's fee can never be sized as the buy.

    `fill` is the buy's own (usd, qty): the follow-up counts from the BUY
    CARD's entry (`alerts.followup_basis` -- the fill and its cap, or the
    market reading above a thin fill), never the reading alone. It stored
    `tok["price_usd"]` / `tok["mcap"]`: on $USC (fill $26.3k, a reading at
    $9.7k) a 20% fall read "▲ 117%" under a card that said "MC $26.3k"
    (review of the owner's 2026-10-20 report). A confluence has no one
    fill: the reading. The reading at the alert is stored beside the base
    (`read0`): a fill the reading did not describe is compared an hour
    later only with a reading that does (`alerts.followup_card`). `at` is
    the trade's chain time: a LIVE buy card that refused the reading
    printed the fill's cap alone, and the follow-up counts from that. `usd`
    is the WHOLE buy or None -- `flows.value_leg` never hands a floor
    (the stables of a SOL+stable leg with no SOL price) as the buy.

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
    chain = audit_chains.chain_for(mint, (tok or {}).get("chain"))
    price0, mcap0, read0 = alerts.followup_basis(tok or {}, *fill, at=at)
    for chat_id, mid in landed:
        if mid and tracking_service.wants(chat_id, chain, mint):
            db.schedule_followup(mint, chat_id, mid, kind,
                                 tok.get("symbol") or None,
                                 wallet, price0, mcap0,
                                 sol_spent, config.FOLLOWUP_MIN,
                                 usd_spent=usd_spent, read0=read0)


def _followup_sizes(leg: dict, usd, basis) -> tuple[float, float | None]:
    """(sol_spent, usd_spent) for a buy's follow-up row.

    `leg["sol"]` is the leg's NATIVE side, fee and rent included
    (`flows._quote_side`), and stablecoins ride apart in `usd_quote`. The
    follow-up used to store `sol` alone: a USDC-paid buy became ~0.002 SOL
    and its card read "Followed +<$1 · on 0.00205 SOL" beside a $14,000 buy;
    a SOL+USDC buy kept only its SOL part. So the SOL figure is kept only for
    a purely SOL-paid leg (it is the fallback when no SOL price was read),
    and the dollar figure is the one valuation rule's (`flows.value_leg`),
    which never hands a floor as the buy: a real SOL side it cannot price
    leaves the whole leg unpriced (None), the stables beside it included.
    `basis` is that rule's word for it, kept for the call's shape."""
    sol = float(leg.get("sol") or 0.0)
    pure_sol = not leg.get("usd_quote") and not leg.get("unpriced")
    # The ONE floor rule (`flows.usd_floor`), shared with the card's size
    # tier: a floor is never tiered as a total there, nor stored as one here.
    floor = flows.usd_floor(leg, basis)
    return (sol if pure_sol else 0.0), (None if floor else usd)


def _warm_sol_price_needed() -> bool:
    """Is the cached SOL price missing or older than half the age a leg may
    be valued at? (`_record_leg` refuses one older than LEG_PRICE_MAX_AGE.)"""
    hit = enrich._cache.get("__sol__")
    return not hit or time.time() - hit[0] > LEG_PRICE_MAX_AGE / 2


async def _warm_sol_price() -> None:
    """Read the SOL price before a leg is recorded, at most a few times an
    hour.

    The leg used to be recorded AFTER `evaluate`, which read the price as a
    side effect -- but only for a wallet somebody had alerts on. A tracked
    wallet with alerts off (every wallet `wallet_import.track` enrols) had
    its SOL-paid trades stored UNPRICED whenever the cache was cold, and an
    unpriced trade can never count toward a confluence. Never raises.
    """
    if not _warm_sol_price_needed():
        return
    try:
        await enrich.sol_price(client)
    except Exception as e:                                   # noqa: BLE001
        print("[sol price]", type(e).__name__)


def _pulse_watch(hit: dict, intel: dict | None = None) -> None:
    """The dashboard's live feed (`services/pulse.py`) for a watch card
    Telegram ACCEPTED -- called on all three send paths right after
    `datarecord.watch_alert`, once per room; the feed keeps one event per
    sighting. An O(1) append of the hit the card was drawn from AND the
    enrichment the card read (`intel`): the feed's dormant / whale words are
    the card's own (`render.hit_tiers`) -- given the bare hit it called a
    Re-entry "Dormant wallet woke" and woke a wallet again on its top-up.
    No read, no await, never raises."""
    try:
        from services import pulse
        pulse.watch_hit(hit, intel)
    except Exception:                                        # noqa: BLE001
        pass


def _pulse_crowd(conf: dict, tok: dict, now: int) -> None:
    """The live feed for a confluence / distribution card that went out
    (the home copy reached a room, or a room's own card landed): one event
    per token and window, a later room's card merged in. No read."""
    try:
        from services import pulse
        pulse.crowd(conf, tok, now)
    except Exception:                                        # noqa: BLE001
        pass


def _crowd_record(conf: dict, tok: dict) -> dict:
    """The measured fields a confluence row stores: the combined USD (None
    when nothing in it was priced -- never $0), whether the card printed it
    as "AT LEAST" (a member with some trades unpriced; the Pulse's replay
    says the same), the counts."""
    return {"symbol": tok.get("symbol") or None,
            "usd": conf.get("combined_usd"),
            "detail": {"wallets": len(conf.get("wallets") or []),
                       "independent": conf.get("independent"),
                       "tier": conf.get("tier"), "trades": conf.get("trades"),
                       "side": conf.get("side"),
                       "usd_floor": any(m.get("unpriced")
                                        for m in conf.get("wallets") or [])}}


def _record_home_crowd(conf: dict, got: dict, mint: str, side: str,
                       tok: dict, now: int) -> None:
    """The home group's confluence copy goes through ops delivery, not
    `alerts.deliver`, so it is recorded here: one tracked_alerts row per
    member in each home room the dispatch SENT it to, with its message id --
    a member's sell there then replies to it. Wrapped: never the card's
    problem."""
    try:
        from ops import destinations as _D
        from services import confluence as CF
        by_id = {int(d["id"]): d.get("address") for d in _D.all_rows()}
        key = CF.key_for(conf, now)
        kind = "sell" if side == "sell" else "confluence"
        rec = _crowd_record(conf, tok)
        rec["detail"]["via"] = "the home group's ops copy"
        for row in (got or {}).get("rows") or []:
            if row.get("state") != "SENT" or not row.get("message_id"):
                continue
            try:
                chat = int(str(by_id.get(int(row.get("destination_id") or 0))))
                mid = int(str(row["message_id"]))
            except (TypeError, ValueError):
                continue
            for m in conf.get("wallets") or []:
                alerts.track_row("solana", mint, m["wallet"], kind,
                                 f"{key}:{m['wallet']}", chat, "SENT",
                                 message_id=mid, categories=[kind], **rec)
    except Exception as e:                                   # noqa: BLE001
        print("[confluence record]", type(e).__name__, str(e)[:120])


async def _confluence(leg: dict) -> set:
    """Several tracked wallets moving one token together: ONE card per room
    that tracks them, and ONE copy for the home group (owner sections
    44-46). `services/confluence` decides; this only delivers.

    RUNS AFTER `_record_leg`. The detector reads `trades`, so the leg that
    completes a confluence must already be in it -- run first, the third
    wallet's buy would never be counted with the first two.

    Returns the delivery chats where a confluence card now covers THIS
    wallet's trade, so `evaluate` does not post its single card there as
    well: a member's top-up inside a live confluence is aggregated, never
    announced again. Never raises: on any failure the single cards behave
    exactly as they did before confluence existed.
    """
    covered: set = set()
    try:
        from services import confluence as CF
        from services import wallet_alpha_alerts as WAA
    except Exception as e:                                   # noqa: BLE001
        print("[confluence] unavailable:", type(e).__name__)
        return covered
    try:
        chain = "solana"
        side, mint, wallet = leg["side"], leg["mint"], leg["wallet"]
        now = int(leg.get("ts") or time.time())
        kind = "distribution" if side == "sell" else "confluence"
        rows = CF.window_rows(chain, mint, side, now=now)
        quals = CF.qualifying(rows)
        if len(quals) < CF.floor_wallets(side):
            return covered
        # What each candidate's move did to its RECORDED bag, ONE positions
        # read, before anything is decided: a seller trimming 3% of a known
        # bag is not distribution, and every card for this leg shows the
        # same share or growth.
        CF.attach_bags(rows, chain, mint, side)
        quals = CF.qualifying(rows)
        if len(quals) < CF.floor_wallets(side):
            return covered
        crowd = CF.crowd(chain, quals)

        # Each room's own alerting wallets, grouped by where they deliver
        # (.176): a card names only wallets THAT room tracks, so nobody
        # learns what somebody else's list holds.
        rooms: dict = {}
        for r in rows:
            for rec in personal.recipients(r["wallet"], ts=r["first_ts"]):
                slot = rooms.setdefault(rec["deliver_to"],
                                        {"r": rec, "wallets": set()})
                slot["wallets"].add(r["wallet"])
        confs: dict = {}
        for to, slot in rooms.items():
            # The room's own bars, applied in the detector before anything
            # is claimed: a confluence under the bar now must still be
            # sendable once a member's top-up lifts it over (`evaluate`).
            chat = slot["r"]["chat_id"]
            got = CF.evaluate(
                rows, side=side, chain=chain, token=mint,
                wallets=slot["wallets"], crowd_read=crowd,
                need=trackprefs.setting(chat, "cluster_min_wallets"),
                min_combined=trackprefs.setting(chat, "cluster_min_usd"))
            if got:
                confs[to] = got
        # Each candidate's stored verdict, ONE primary-key read for every
        # card below AND the cold-form brake: the home copy is said UNASKED,
        # so a wallet in a cold 14 days (`wallet_quality.cold_form`, stored
        # by the sweep) is not counted there. The rooms that track it still
        # get their own card -- they asked.
        verdicts: dict = {}
        try:
            from data import wallet_verdicts as _wv
            verdicts = _wv.for_alert(
                chain, sorted({r["wallet"] for r in rows})) or {}
        except Exception as e:                               # noqa: BLE001
            print("[confluence verdicts]", type(e).__name__)
        cold = {w for w, v in verdicts.items() if (v or {}).get("cold_14d")}
        # ...and the home group's copy, over the wallets home can see, at
        # the global combined bar.
        hchats = WAA.home_chats()
        home = CF.evaluate(rows, side=side, chain=chain, token=mint,
                           wallets=CF.home_wallets(hchats, chain) - cold,
                           crowd_read=crowd,
                           min_combined=config.CLUSTER_MIN_USD)
        if not confs and not home:
            return covered

        # The facts every card shares, read once: the token and each
        # wallet's canonical nickname (the verdicts were read above).
        every = sorted({m["wallet"] for x in [home, *confs.values()] if x
                        for m in (x["wallets"] + x["unpriced"])})
        tok = await enrich.token(client, mint)
        canon: dict = {}
        try:
            from data import nicknames as _nick
            canon = _nick.many(every) or {}
        except Exception as e:                               # noqa: BLE001
            print("[confluence who]", type(e).__name__)

        reached: set = set()
        # Home rooms an earlier home copy reached inside the cooldown: the
        # per-room card is not sent there either. Their own per-room row
        # from then is a skip ("the home group's copy already carries it",
        # never sent), so `db.notified_any` alone would re-send it there.
        cooling: set = set()
        if home:
            names = {**personal.names_in(hchats, every), **canon}
            send = WAA.distribution if side == "sell" else WAA.multiple_wallets
            # The home copy carries Copy CA and the venues (it went bare,
            # and the per-room card -- which has them -- is skipped in every
            # room it reached). No Track button: one dispatch can reach
            # several home rooms, and a tracking state is one room's.
            got = await send(home, text=alerts.confluence_card(
                home, tok, names, verdicts), now=now,
                markup=alerts.alert_buttons(0, mint, None, track=False))
            reached = set(got.get("reached") or ())
            cooling = set(got.get("cooling") or ())
            _record_home_crowd(home, got, mint, side, tok, now)
            if reached:
                _pulse_crowd(home, tok, now)
            if CF.member(home, wallet):
                covered |= reached

        for to, conf in confs.items():
            slot = rooms[to]
            key = CF.key_for(conf, now)
            if to in reached:
                # The home group's copy is already in this room; a second
                # card here would be the same fact twice.
                db.notify_skip(to, key, kind,
                               "the home group's copy already carries it",
                               entity=mint, user_id=slot["r"]["user_id"])
                if CF.member(conf, wallet):
                    covered.add(to)
                continue
            if db.notified_any(to, CF.covering_keys(conf, now)):
                # Told already at this tier or higher: a top-up by a member
                # (a DCA) changes nothing worth a message.
                if CF.member(conf, wallet):
                    covered.add(to)
                continue
            if to in cooling or db.notified_any(to, CF.cooldown_keys(conf,
                                                                     now)):
                # Told within CONFLUENCE_COOLDOWN_MIN, before the previous
                # window: the same wallets buying on is not news. NOT
                # `covered` -- a card hours old does not carry THIS trade,
                # so the member's own single-card rules still apply.
                continue
            names = {**personal.names_in([to], every), **canon}
            ws = [m["wallet"] for m in conf["wallets"]]
            # One tracked_alerts row per member, the same message id, so
            # each member's sell or transfer later replies to this card.
            landed = await alerts.deliver(
                client, alerts.confluence_card(conf, tok, names, verdicts),
                mint, [slot["r"]], event_id=key, kind=kind, leg=leg,
                cluster_n=conf["independent"],
                cluster_usd=conf["combined_usd"],
                recheck=lambda r, ws=ws: any(
                    personal.still_wants(r, w) for w in ws),
                card_kind="sell" if side == "sell" else "confluence",
                members=ws, record=_crowd_record(conf, tok))
            if landed and CF.member(conf, wallet):
                covered.add(to)
            if landed:
                _pulse_crowd(conf, tok, now)
            if landed and side == "buy":
                _schedule(landed, mint, "confluence", tok, None, 0.0)
    except Exception as e:                                   # noqa: BLE001
        print("[confluence]", type(e).__name__, str(e)[:120])
    return covered


def _ledger_position(leg: dict) -> dict | None:
    """The ledger's `positions` row for this leg's wallet and token, or None
    when the store cannot answer. One primary-key read, wrapped.

    None too for a row marked `rebuild_due`: a busy pair's position is
    rebuilt by the worker, not on this leg (`repo.LIVE_REBUILD_MAX_ROWS`),
    so the row does not hold the leg just recorded -- read as the bag
    AFTER it, a buy card's cost and average entry would leave this buy out.
    Unknown, never a figure that is one leg behind."""
    try:
        from data import repo as _repo
        row = _repo.get_position("solana", leg["wallet"], leg["mint"])
        return None if (row or {}).get("rebuild_due") is not None else row
    except Exception:                                        # noqa: BLE001
        return None


def _fold_bag(rows: list, wallet: str, mint: str) -> dict | None:
    """`services.wallet_ledger.fold_bag` -- the ONE fold of a bag, shared
    with the position catch-up (`services/tracked_outcomes.position_pass`)
    so a live card and a late one can never read two different bags."""
    from services.wallet_ledger import fold_bag
    return fold_bag(rows, wallet, mint, "solana")


def _ledger_bag(wallet: str, mint: str, sig: str | None) -> dict | None:
    """The ledger's bag of this token just BEFORE and just AFTER one
    transaction (`sig`), transfers out included: {"before", "after"}, each
    a `positions`-shaped dict or None. None when the store or the fold
    could not answer -- the caller then says less, never more.

    ONE read, `services.wallet_ledger.bag_around` (moved there so the
    catch-up reads the same bag; owner, 2026-10-10). Reported (release
    review): the stored `positions` row folds TRADES ONLY. A wallet that
    moved its bag out and bought again printed "ADD · held 1,000 before"
    when it held nothing; selling its real bag read "TOOK PROFIT · sold
    50% · +$300 (2.0x)" for a full exit at 1.2x; and `opened_ts` there is
    the first buy EVER, so a MOVED OUT reply went to a room whose only buy
    card was for a position closed months before. "Before" is every other
    row, so a trade a history backfill stored seconds earlier is never
    read as its own "before".

    A pair past `LIVE_BAG_MAX_ROWS` is NOT read here (`bag_around`'s None,
    which only the cap returns -- a store that will not answer raises):
    {"before": None, "after": None, "busy": the cap}, so the card says why
    the bag is unknown instead of "the ledger could not be read" for a read
    nobody tried (the loop-stalls review, 2026-10-21)."""
    try:
        from services.wallet_ledger import LIVE_BAG_MAX_ROWS, bag_around
        got = bag_around(wallet, mint, sig, chain="solana",
                         max_rows=LIVE_BAG_MAX_ROWS)
        return got if got is not None else {"before": None, "after": None,
                                            "busy": LIVE_BAG_MAX_ROWS}
    except Exception as e:                                   # noqa: BLE001
        print("[ledger bag]", type(e).__name__, str(e)[:120])
        return None


async def evaluate(leg: dict, covered: set | None = None) -> None:
    """Decide whether this leg is worth a message, then send it.

    `covered` is what `_confluence` returned: rooms where a confluence card
    already carries this wallet's trade. They do not get the single card as
    well -- one fact, one card; a member's top-up is aggregated there.

    Every room a leg is dropped for gets the reason in both ledgers
    (`alerts.suppress` / `alerts.deliver` -> `db.notifications` and
    `tracked_alerts`): these early returns used to leave no trace at all --
    except a leg under the alert floor, which is dust no room ever hears
    about, and writes nothing."""
    mint, wallet, side = leg["mint"], leg["wallet"], leg["side"]
    sol, qty = leg["sol"], leg.get("qty") or 0.0

    ts = int(leg.get("ts") or time.time())
    # Somebody switched alerts on for this wallet before this trade happened,
    # or nobody hears about it. That replaces the old tier gate ("A-tier
    # alerts, B-tier is cluster-only"), which decided on a rating nobody here
    # asked for.
    recips = personal.recipients(wallet, ts=ts)
    event_id = f"{side}:{leg.get('sig')}:{wallet}"
    # What the ledger alone says this leg was (add / exit / sell ...), for
    # the rows of rooms dropped before anything is priced.
    early = trackprefs.position_change(
        side, qty=qty, usd=None, before=leg.get("pos_before"),
        after=leg.get("pos_after"), recipient=leg.get("recipient"))
    drop = dict(event_id=event_id, kind=side, mint=mint, wallet=wallet,
                card_kind=trackprefs.card_kind(side, early, ()),
                record={"tx_hash": leg.get("sig"), "qty": qty or None})
    if covered:
        alerts.suppress([r for r in recips if r["deliver_to"] in covered],
                        why="carried by the confluence card in this room",
                        **drop)
        recips = [r for r in recips if r["deliver_to"] not in covered]
    if not recips:
        return
    # A leg paid in USDC moves no SOL, and the SOL floor alone dropped a
    # $14,000 stablecoin buy here before anything sized it. A sell taking
    # real COST out of a bag the ledger saw open is not dust either (owner,
    # 2026-10-10: an exit at 0.1x on $168 of cost fetched $22, under 0.1
    # SOL once SOL is over $220).
    if trackprefs.under_floor(sol, leg.get("usd_quote"),
                              trackprefs.alert_floor(),
                              early if side == "sell" else None):
        # Silent, deliberately: nothing under the floor can ever alert, and
        # recording it wrote a never-pruned `db.notifications` row plus a
        # `tracked_alerts` row per room for EVERY dust swap -- a volume bot
        # tracked in two rooms was ~2,000 rows a day on the volume that
        # filled once (release review). The trade itself is in `trades`.
        return
    # The per-token cooldown exists to stop BUY noise. A sell, a take profit
    # or an exit continues a card a room already has, so it is exempt:
    # reported, every tracked sell of a token in the 45 minutes after its
    # buy card was dropped -- the take-profit the owner asked about among
    # them -- and the drop was silent.
    if side == "buy":
        size0 = flows.value_leg(leg, await enrich.sol_price(client))[0]
        cool = cooling(mint, recips, size0)
        if cool:
            alerts.suppress(cool, why=f"token cooldown "
                                      f"({config.TOKEN_COOLDOWN_MIN} min)",
                            **drop)
            recips = [r for r in recips if r not in cool]
            if not recips:
                return

    tok = await enrich.token(client, mint)
    # The pool's liquidity the bot already read: the index reading's own
    # (`enrich`), else the market cache's last reading (`_leg_market`, never
    # a fetch). A COPY -- `enrich` caches the dict it returns. Absent is no
    # "Liq" tail, never a default: every real BUY printed a bare "MC at
    # entry" while the gallery's buys all showed "Liq $38.0k".
    if not tok.get("liquidity"):
        liq = _leg_market(mint).get("liq")
        if liq:
            tok = {**tok, "liquidity": liq}
    px = await enrich.sol_price(client)
    # The balance AFTER this transaction (its slot), or None when it could
    # not be read -- unknown, which only `position_change` tells apart from
    # none; every reader below takes 0.0 as "unread".
    #
    # Not read for a buy DELIVERED to another wallet (`flows.destination_buy`,
    # the $FTR report): the buyer's balance does not hold this buy, so as the
    # "after" of it every reader below would see a bag that never grew.
    # Unread is the honest input; the card says where the tokens went.
    balance = (None if leg.get("recipient") else
               await enrich.holdings(client, wallet, mint,
                                     slot=leg.get("slot")))
    held = balance or 0.0
    pos = db.position(wallet, mint)
    vname = enrich.venue(leg.get("venue"))
    # One valuation rule for the card, the gate and the ledger
    # (`flows.value_leg`): SOL at its price plus stables at a dollar, and
    # None -- never $0 -- for a leg nobody can price.
    usd, basis = flows.value_leg(leg, px)
    # What the leg did to the position, from the ledger's own bag before and
    # after it (`_on_leg`): a full exit, a take profit, a trim at a loss, a
    # sell of unknown cost, an add. Replaces the legacy `db.position` view,
    # which forgot buys after a week and costed in SOL only.
    # `at`: "held" is measured to the trade, never to when the card is
    # built (the catch-up passes the sale's own time the same way).
    change = trackprefs.position_change(
        side, qty=qty, usd=usd, held=balance, before=leg.get("pos_before"),
        after=leg.get("pos_after"), at=ts,
        ledger_unread=bool(leg.get("ledger_unread")),
        ledger_busy=leg.get("ledger_busy"),
        # Delivered elsewhere: a BUY, never an add to the payer's own bag.
        recipient=leg.get("recipient"))
    if side == "sell" and change.get("kind") != "exit":
        recips = alerts.sell_cooldown(recips, wallet, mint, change, drop)
        if not recips:
            return
    # Which categories this trade is (owner sections 39-40): an important
    # buy or sell, a new position, heavy DCA, a large position change, an
    # exit. All from what was just read for the card; each recipient's own
    # ticked categories and USD bars decide in `alerts.deliver`.
    sigs = trackprefs.signals(side, qty=qty, held=held, pos=pos, usd=usd,
                              sol=sol, sol_px=px, change=change)
    # The tracked TRADE card (owner 2026-10-14: "take reference from second
    # image"): its sentence says what the leg paid or fetched as the wallet
    # ENDED UP -- the SOL side and the stablecoin side apart, and which
    # stablecoin (`flows`) -- and line 1 the venue the transaction names.
    # BUY MORE / SELL 99% say what the category notes used to.
    paid = dict(change=change, sig=leg.get("sig"),
                stable=leg.get("usd_quote") or 0.0,
                stable_sym=leg.get("quote_stable"))
    # A $10k+ buy's chart (`_big_chart`): the card's large preview.
    preview = None
    if side == "sell":
        text = alerts.sell_card(wallet, tok, sol, usd, qty, vname, pos, held,
                                None, px, **paid)
    else:
        # SIZE TIERS (owner, 2026-10-21: "If a wallet aped 1k, it should pop
        # a decent alert with decent history"). The stored verdict is read
        # ONCE here (it was read inside `buy_card`, the same one read) so its
        # dormancy can lift the tier; `cardkit.size_tier` is the one decider,
        # a floor is never a total (`flows.usd_floor`), and the tier only
        # decides how much the card SAYS -- never whether it is sent: every
        # room's ticked categories and bars still decide that in `deliver`.
        verdict, verdict_read = alerts.read_verdict(wallet)
        floor = flows.usd_floor(leg, basis)
        tier = alerts.buy_tier(usd, floor=floor, verdict=verdict)
        brief = None
        if audit_cardkit.tier_at_least(tier, "detailed"):
            # ONE thread hop for every new read of this leg, before the
            # per-room loop: never per read, never per room (the alert path
            # reads, never builds -- `services/alert_brief`). A $10k+ buy's
            # chart is drawn BESIDE it, never after (`_big_chart`).
            from services import alert_brief
            chart = (asyncio.create_task(_big_chart(mint, "solana"))
                     if tier == "major" else None)
            try:
                brief = await asyncio.to_thread(
                    alert_brief.gather, wallet, mint, tier=tier, at=ts,
                    dormant=alerts.verdict_dormant(verdict))
            except Exception as e:                           # noqa: BLE001
                print("[alert brief]", type(e).__name__, str(e)[:120])
            if chart is not None:
                preview = await chart
            # What the ledger's bag already says (zero reads): how many buys
            # of this token are on record, this one included.
            if brief is not None and not leg.get("ledger_unread"):
                brief["token_buys"] = (leg.get("pos_after") or {}).get("buys")
            if audit_cardkit.tier_at_least(tier, "full"):
                m = _leg_market(mint)
                tok = {**tok, **{k: v for k, v in (
                    ("volume24h", m.get("vol")),
                    ("created_ts", m.get("created"))) if v}}
        # Why a buy alerted when BUY MORE cannot say it ("Heavy DCA · 3rd
        # buy in 7d"): the category note, one line, the same in every room.
        text = alerts.buy_card(wallet, tok, sol, usd, qty, vname, pos, held,
                               None, px, verdict=verdict,
                               note=alerts.trade_note(sigs), tier=tier,
                               usd_floor=floor, brief=brief,
                               verdict_read=verdict_read,
                               recipient=leg.get("recipient"), **paid)
    record = alerts.trade_record(tok, leg.get("sig"), usd, qty, vname, sol,
                                 held, change)
    landed = await alerts.deliver(
        client, text, mint, recips, event_id=event_id,
        kind=side, wallet=wallet, leg=leg,
        recheck=lambda r: personal.still_wants(r, wallet), signals=sigs,
        card_kind=lambda fired: trackprefs.card_kind(side, change, fired),
        record=record, since=change.get("opened_ts"), preview=preview)
    # Only a BUY starts the token's cooldown: a sell card is a follow-up,
    # not buy noise, and must not silence the next buy either.
    if landed and side == "buy":
        db.log_alert(mint, side, 1)
        sol_spent, usd_spent = _followup_sizes(leg, usd, basis)
        _schedule(landed, mint, "buy", tok, wallet, sol_spent,
                  usd_spent=usd_spent, fill=(usd, qty), at=ts)


async def _transfer_alerts(read: dict) -> None:
    """A tracked wallet moving a token it HOLDS (per the ledger) to another
    address: a reply to the buy card in every room that got one.

    Reported with a tracked buy that went ~12x: "...or it took profits, or
    transferred or anything like that". Transfers arrive on the second
    Helius webhook (`commands.sync_transfers_webhook`, tracked wallets only,
    every transaction type since 2026-10-10) -- and only there: `hook`
    calls this for that feed alone, and a row from a trade-typed
    transaction (which that feed now carries too) is skipped here. Reported
    (release review): a SWAP-feed dump of a rugged bag for under the trade
    floor (0.002 SOL) became a transfer_out row and got "MOVED OUT 100% of
    the bag ... not proceeds" -- it was a sale. `read["slot"]` is the
    transaction's slot, so the balance is read no older than it. Never
    raises into the webhook.

    A token ARRIVING -- an airdrop or a mint (`trackprefs.INBOUND_KINDS`,
    the owner's Track list) -- goes to `_received`, under the SAME type
    rule: only from a non-trade transaction. A SWAP- or UNKNOWN-typed
    "airdrop" is a bundled buy (one fee payer buying for several wallets
    has exactly the shape of one sender handing a token to 3+ wallets) or a
    buy too small to be a leg -- recorded, never alerted. A plain transfer
    IN is never alerted: where it came from is not established. The main
    (SWAP-only) webhook never carries a TRANSFER or TOKEN_MINT transaction,
    so it can never win the `mark_seen` race for one and skip this."""
    import transfer_feed
    if not transfer_feed.enabled():
        return
    for row in read.get("transfers") or []:
        if (row.get("tx_type") or "").upper() not in flows.NON_TRADE_TYPES:
            continue
        out = row.get("kind") == "transfer_out" and row.get("direction") == "out"
        arrived = (row.get("direction") == "in"
                   and row.get("kind") in trackprefs.INBOUND_KINDS)
        if not (out or arrived):
            continue
        try:
            if out:
                await _transfer_out(row, slot=read.get("slot"))
            else:
                await _received(row)
        except Exception as e:                               # noqa: BLE001
            print("[transfer alert]", type(e).__name__, str(e)[:120])


async def _received(row: dict) -> None:
    """One airdrop / mint row -> a 🪂 AIRDROP / ✨ MINTED card, or nothing.

    Owner's Track list: "token mints ... airdrops", wherever the data
    exists. Tracked wallets are airdropped scam tokens constantly, so every
    gate here costs nothing and writes nothing until a room will hear it:
      1. only rooms that TICKED the kind (opt-in, `kinds_on`) -- none, done;
      2. the value from RayTrack's last STORED price under 24h old
         (`alerts.inbound_price`, one indexed read, no provider) -- an
         unpriced token is never a size;
      3. at least one of those rooms' bars cleared (`trackprefs.
         significant`, the wallet's bar, then the room's, then the default).
    A row that fails any of them writes no `tracked_alerts` or
    `notifications` row -- like a leg under the alert floor: spam airdrops
    would be a row per room per dust token (the ~2,000 rows/day lesson).
    Only then `alerts.deliver_received` (`enrich.token` for the symbol) goes
    to EVERY recipient, so a room that did not tick it or whose bar it
    missed is recorded SUPPRESSED with why. Alerted only from the transfers
    feed (`_transfer_alerts`), never from the history backfill."""
    kind = row.get("kind")
    wallet, mint, sig = row.get("wallet"), row.get("token"), row.get("sig")
    qty = float(row.get("qty") or 0.0)
    if kind not in trackprefs.INBOUND_KINDS or not (wallet and mint and sig) \
            or qty <= 0:
        return
    ts = int(row.get("ts") or time.time())
    recips = personal.recipients(wallet, ts=ts)
    wanting = [r for r in recips if kind in trackprefs.kinds_on(
        r["chat_id"], r.get("alerts_on"), r.get("alerts_offered"))]
    if not wanting:
        return
    price = alerts.inbound_price(mint)
    p = (price or {}).get("price_usd")
    value = float(p) * qty if p else None
    # Dust is never an alert, here too (review, 2026-10-21): a ticked
    # Airdrops box with no number is every size, and scam airdrops worth
    # cents arrive all day -- the same $ floor a stable-paid leg has.
    if value is None or value < trackprefs.MIN_LEG_USD:
        return
    sigs = {kind: {"usd": value, "sol": 0.0}}
    if not any(trackprefs.significant(
            r["chat_id"], sigs, r.get("alerts_on"), r.get("thresholds"),
            side="buy", offered=r.get("alerts_offered"))[0] for r in wanting):
        return
    await alerts.deliver_received(
        client, kind=kind, wallet=wallet, mint=mint, sig=sig, qty=qty,
        price=price, counterparty=row.get("counterparty"),
        recipients=row.get("recipients"), recips=recips,
        recheck=lambda r: personal.still_wants(r, wallet), at=ts)


async def _transfer_out(row: dict, slot: int | None = None) -> None:
    """One transfer_out row -> a 📤 MOVED OUT position update, or nothing.

    Nothing unless the ledger -- trades AND earlier transfers out
    (`_ledger_bag`) -- held an open bag of the token just before it, and
    some entry tracking the wallet still alerts. Then `alerts.
    deliver_transfer` -- the ONE delivery the position catch-up
    (`services/tracked_outcomes.position_pass`) also ends in -- sends it
    to every such room: a reply to the room's entry card for THIS bag,
    else standalone when it clears the exit bar (owner, 2026-10-10: "send
    the update where its being tracked as well in form of reply cards").
    A room that unticked "Tokens moved out" is SUPPRESSED, not skipped. The
    share of the bag must be KNOWN (the chain's balance after it, or a move
    of the whole ledger bag) and at least 5%; when it is not, the rooms
    that would have been told are recorded SUPPRESSED with why, so the
    catch-up -- which reads "no row in any room" as "never handled" --
    never second-guesses this decision with a later balance.

    Findings from the release review: a room whose only buy card was for a
    position closed months ago got the reply threaded under it (the thread
    is THIS bag's since it opened); the crumbs a FULL EXIT leaves (under
    `EXIT_DUST` of the bag) still read as an open bag, so sweeping them out
    posted "MOVED OUT · 100% of the bag"; and the balance was read at
    `finalized`, before the transfer landed, so a full move printed "50%
    of the bag"."""
    wallet, mint, sig = row.get("wallet"), row.get("token"), row.get("sig")
    qty = float(row.get("qty") or 0.0)
    if not (wallet and mint and sig) or qty <= 0:
        return
    bag = _ledger_bag(wallet, mint, sig) or {}
    before = bag.get("before")
    if not trackprefs._is_open(before):
        return
    ts = int(row.get("ts") or time.time())
    recips = personal.recipients(wallet, ts=ts)
    if not recips:
        return
    # Read at `confirmed`, no older than this transaction: what it holds
    # AFTER the move, so qty / (held + qty) is the share it moved.
    held = await enrich.holdings(client, wallet, mint, slot=slot)
    share = trackprefs.transfer_share(qty, held, before)
    if share is None or share < trackprefs.TRANSFER_MIN_SHARE:
        told = [r for r in recips if "transfer_out" in trackprefs.kinds_on(
            r["chat_id"], r.get("alerts_on"), r.get("alerts_offered"))]
        alerts.suppress(
            told, event_id=f"transfer_out:{sig}:{wallet}:{mint}",
            kind="transfer_out", mint=mint, wallet=wallet,
            why=(alerts.TRANSFER_UNKNOWN if share is None
                 else alerts.TRANSFER_DUST),
            record={"tx_hash": sig, "qty": qty,
                    "detail": {"share": share, "held_after": held}})
        return
    await alerts.deliver_transfer(
        client, wallet=wallet, mint=mint, sig=sig, qty=qty, share=share,
        before=before, after=bag.get("after"), held=held,
        counterparty=row.get("counterparty"), recips=recips,
        recheck=lambda r: personal.still_wants(r, wallet), at=ts)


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
    # The cadence the Good wallets page promises ("a re-check sweep every
    # 10 minutes"), read from the one constant the page reads too.
    from services.wallet_evaluator import SWEEP_EVERY as _alpha_every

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
            # THE GROWTH STEP. A watch that just reached 5x+ is a winner;
            # dig its first buyers and propose the ones that were early in
            # another winner too -- and, from the SAME walk, record its top
            # traders as found wallets (owner, 2026-10-14: "I need more
            # wallets"). One winner a pass, paced to <= 2 Helius calls a
            # second, once per token; `market_for` decides the walk's pool
            # (30, or 100 over a verified $50M cap). Its own try: a failed
            # dig must not cost the measurement and probation below.
            try:
                from services import wallet_import as _wi
                ex = await _wi.excavation_pass(market_for=market_for)
                if ex.get("looked"):
                    print("[wallet-alpha] excavation", ex)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] excavation failed",
                      type(e).__name__, str(e)[:90])
            # ---- scantraders ---- A /scan's or a Discovery run's top-30
            # walk that met another walk (or was recorded in a thread) waits
            # in top_traders_requests: start the next ONE in the background,
            # after the excavation's own walk has finished.
            try:
                from services import top_traders_queue as _ttq
                dq = await _ttq.drain()
                if dq.get("started") or dq.get("settled") or dq.get("failed"):
                    print("[wallet-alpha] top-trader queue", dq)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] top-trader queue failed",
                      type(e).__name__, str(e)[:90])
            # AND GET THE THREE-WINNER CANDIDATES READ, so the dashboard's
            # inbox can show their record. Sends nothing: candidates are
            # triaged on the Candidates page, never in Telegram (.396).
            try:
                from services import wallet_import as _wi
                co = await _wi.candidate_pass()
                if co.get("ripe"):
                    print("[wallet-alpha] candidates", co)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] candidate pass failed",
                      type(e).__name__, str(e)[:90])
            # Measure BEFORE judging. Probation reads these metrics, so a
            # pass that decided first would decide on yesterday's numbers --
            # or, on the first run, on none at all.
            from services import wallet_evaluator
            m = wallet_evaluator.evaluate_due()
            if m.get("measured"):
                print("[wallet-alpha] measured", m)
            # EVERY KNOWN WALLET, not only the (unwritten) wallet universe:
            # each registry wallet with a recorded trade gets a stored
            # verdict, never-assessed first. In a thread, because a batch
            # replays ledgers and the event loop also carries the webhook.
            try:
                sv = await asyncio.to_thread(wallet_evaluator.sweep_verdicts)
                if sv.get("assessed"):
                    print("[wallet-alpha] verdict sweep", sv)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] verdict sweep failed",
                      type(e).__name__, str(e)[:90])
            # STRONG TOP TRADERS BECOME CANDIDATES, after the sweep so their
            # verdicts are fresh: a strong play whose wallet's own record is
            # measured and not poor goes to the Candidates inbox -- never to
            # Telegram (.396). Store reads only, in a thread, its own try.
            try:
                from services import top_traders as _tt
                pp = await asyncio.to_thread(_tt.promote_pass)
                if pp.get("proposed") or pp.get("backfilled"):
                    print("[wallet-alpha] top-trader candidates", pp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] top-trader promotion failed",
                      type(e).__name__, str(e)[:90])
            # THE GOOD-WALLET ROSTER UPDATE, after the sweep so it reports
            # this pass's verdicts: at most one Home-group card a window
            # naming wallets that entered or left the good category. Store
            # work in a thread; its own try.
            try:
                from services import wallet_roster as _wr
                ru = await _wr.digest_pass()
                if ru.get("built") or ru.get("state") in (
                        "SENT", "PENDING", "NETTED"):
                    print("[wallet-alpha] good-wallet roster", ru)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] roster update failed",
                      type(e).__name__, str(e)[:90])
            # WHY SO FEW ARE GOOD (owner, 2026-10-14: "only 2 wallets out
            # of those 2k ... doesnt seem right"): the roster's funnel, as
            # counts on /health, once after boot and then daily. Started in
            # its OWN daemon thread -- a replay of every stored verdict must
            # never hold this loop's pass -- and `kick` returns at once.
            try:
                from services import roster_funnel as _rf
                if _rf.kick():
                    print("[wallet-alpha] roster funnel pass started")
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] roster funnel failed",
                      type(e).__name__, str(e)[:90])
            # CLASSIFY THE POPULATION ON A CLOCK, at most daily: discovery
            # effectiveness and the Cleanup page were only as fresh as the
            # last button press. A preview only -- it never applies, and it
            # never supersedes a person's pending preview.
            try:
                from services import wallet_cleanup as _wc
                cl = await asyncio.to_thread(_wc.scheduled_preview)
                if cl.get("ran"):
                    print("[wallet-alpha] classification", cl)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] classification failed",
                      type(e).__name__, str(e)[:90])
            # ONE ROW PER TRACKED WALLET PER UTC DAY: "make a database of
            # its performance over time and all other wallets which get
            # added to tracking". Every per-wallet table was overwritten in
            # place. Gated to once a day inside; in a thread because it is
            # one batched ledger build over every tracked wallet.
            try:
                from services import tracked_wallets as _tw
                dp = await asyncio.to_thread(_tw.snapshot_daily)
                if dp.get("ran") or dp.get("error"):
                    print("[wallet-alpha] daily performance", dp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] daily performance failed",
                      type(e).__name__, str(e)[:90])
            p = watch_evaluator.evaluate_probation()
            if p.get("looked"):
                print("[wallet-alpha] probation", p)
            # §16C/§16E over the WATCHED tokens. Both read rows this bot
            # already wrote -- one indexed query per watched token, no
            # provider call -- so they sit on this pass rather than
            # earning a clock of their own.
            #
            # These two lived in `services/radar.py` until the radar was
            # retired, and only because that is where they were written:
            # neither has ever read a radar candidate. They walk
            # `token_watches`, which is the wallet-first product.
            from services import watch_passes as _passes
            # SAMPLE FIRST. Tokens a tracked wallet bought were auto-watched
            # and then never priced again, so no forward return, peak or
            # drawdown after a wallet's buy could ever be computed -- and the
            # volume check below read nothing. One batched read per thirty
            # tokens, wallet-bought watches first, anything sampled in the
            # last half hour skipped.
            try:
                sp = await _passes.snapshot_pass(client=client)
                if sp.get("stored") or sp.get("error"):
                    print("[wallet-alpha] snapshots", sp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] snapshot pass failed",
                      type(e).__name__, str(e)[:90])
            try:
                cp = await _passes.coordination_pass()
                if cp.get("groups"):
                    print("[wallet-alpha] coordination", cp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] coordination failed",
                      type(e).__name__, str(e)[:90])
            try:
                vp = await _passes.volume_pass()
                if vp.get("surging") or vp.get("sent"):
                    print("[wallet-alpha] volume", vp)
            except Exception as e:                           # noqa: BLE001
                print("[wallet-alpha] volume pass failed",
                      type(e).__name__, str(e)[:90])
            # No end-of-pass announcer: `announce_pass` had sent nothing
            # since .396 (candidate cards were spam; the crowd card moved to
            # the webhook path) and was deleted on the 2026-10-09 brief.
        except Exception as e:                               # noqa: BLE001
            print("[wallet-alpha] pass failed", type(e).__name__,
                  str(e)[:160])
        # Stamped even after a failed pass: the supervisor's question is
        # "is this worker alive", and a worker that is failing loudly every
        # ten minutes is alive. A stall is the silence, not the error.
        _alpha_beat[0] = time.time()
        await asyncio.sleep(_alpha_every)


async def _repair_chains_on_boot(delay: float = 5.0) -> None:
    """`data/chain_repair.run`, once per store, after the boot settles.

    The watch registry is handed in as evidence (`watch.registry_chains`,
    what each watch recorded from the index when it was placed) because
    `data/` does not import the watcher. A thread, because a first pass
    over a large store reads several tables; nothing waits on it, and a
    failure costs the repair, never the boot.
    """
    await asyncio.sleep(delay)
    try:
        from data import chain_repair
        await asyncio.to_thread(chain_repair.run,
                                registry=watch.registry_chains())
    except Exception as e:                                   # noqa: BLE001
        print("[boot] chain repair failed", type(e).__name__, redact(e)[:120])


async def _repair_misreads_on_boot(delay: float = 20.0) -> None:
    """`data/misread_repair.run`, once per store, after the boot settles
    (and after the chain repair has had its start). A thread: it pages the
    alerts and trades by id and releases the store between pages; nothing
    waits on it, and a failure costs the repair, never the boot."""
    await asyncio.sleep(delay)
    try:
        from data import misread_repair
        await asyncio.to_thread(misread_repair.run)
    except Exception as e:                                   # noqa: BLE001
        print("[boot] misread repair failed", type(e).__name__)


async def _checkpoint_loop() -> None:
    """Fold the store's write-ahead log every CHECKPOINT_EVERY_S on a
    connection of its own, off the lock and off the loop (.558). Left to
    SQLite, a COMMIT that crossed 1000 log pages copied and synced the log
    inside the write lock: 1-9 s for a 200-row DELETE or one trade on .557,
    with the webhook's writes waiting. Once this loop runs, commits only do
    it past the safety net (`engine.WAL_AUTOCHECKPOINT_PAGES`)."""
    from data import engine as dataengine
    await asyncio.sleep(20)
    try:
        await asyncio.to_thread(dataengine.take_over_checkpoints)
    except Exception as e:                                   # noqa: BLE001
        print("[checkpoint] take over failed", type(e).__name__)
    while True:
        try:
            await asyncio.to_thread(dataengine.passive_checkpoint)
        except Exception as e:                               # noqa: BLE001
            print("[checkpoint]", type(e).__name__)
        await asyncio.sleep(dataengine.CHECKPOINT_EVERY_S)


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
    # Both IN A THREAD (.557): on the loop the checkpoint froze the bot 15 s
    # after every deploy (/health loop stalls, 2026-10-28) -- the same lesson
    # as the retention run below.
    try:
        from data import engine as dataengine
        print("[boot] wal checkpoint", await asyncio.to_thread(dataengine.checkpoint))
    except Exception as e:
        print("[boot] wal checkpoint failed", type(e).__name__, e)
    pruned = None
    try:
        from data import usage as datausage
        pruned = await asyncio.to_thread(datausage.prune)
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
    # instead of journalling a row at a time. The tables it drops are the
    # ones retired subsystems left behind (`schema.DROPPED_TABLES`), so it
    # is idempotent and can never take a live table: the one-shot
    # `emergency_drop_checkpoints` this replaced dropped a table that went
    # with the autonomous engine.
    try:
        from data import engine as dataengine, retention as dataretention
        if (dataengine.disk() or {}).get("state") == "FULL":
            from data import store as ds
            rescue = dataretention.drop_retired_tables()
            print("[boot] store FULL -- retired tables dropped:", rescue)
            ck = await asyncio.to_thread(dataengine.checkpoint)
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
    # behind by 1.95M checkpoints and 2.69M outcomes that retention
    # deleted, and by the retired subsystems' tables it has since dropped. On a volume billed by the gigabyte that is most of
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
        ck = await asyncio.to_thread(dataengine.checkpoint)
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
        rows = await asyncio.to_thread(datastore.boot_audit)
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

#: How often a FAILED webhook sync (transfers_webhook ERROR / UNKNOWN) is
#: tried again. Helius bills a list read, not a retry storm: one GET every
#: ten minutes while it stays broken, and nothing while it is SYNCED.
WEBHOOK_RETRY_S = 600
_webhook_retry_at = [0.0]


async def _retry_failed_webhook_sync(now: float | None = None) -> bool:
    """Sync the webhooks again when the last sync failed and WEBHOOK_RETRY_S
    has passed. True when a sync was attempted. Never raises.

    "Failed" covers the MAIN webhook too (the 2026-10-21 watchlist audit):
    the gate read only the tracked feed, so a main push that failed -- a
    list Helius would not return leaves the tracked feed "unchanged" and
    SYNCED while the main one records ok=False -- was never retried, and a
    new watch stayed off Helius until the next deploy. And it covers DRIFT:
    the main webhook's last push succeeded but the list it should carry now
    differs (`commands.main_webhook_drift`, an in-memory walk), e.g. a watch
    started somewhere that did not sync."""
    try:
        import transfer_feed
        t = now if now is not None else time.time()
        tf = transfer_feed.state() or {}
        st = tf.get("state")
        main_failed = (tf.get("main_webhook") or {}).get("ok") is False
        if (st not in (transfer_feed.ERROR, transfer_feed.UNKNOWN)
                and not main_failed and not commands.main_webhook_drift()):
            return False
        if t - _webhook_retry_at[0] < WEBHOOK_RETRY_S:
            return False
        _webhook_retry_at[0] = t
        print("[webhook retry]", await commands.sync_webhook(client))
        return True
    except Exception as e:                                   # noqa: BLE001
        print("[webhook retry]", type(e).__name__, str(e)[:100])
        return False


# When the follow-up worker last completed a pass. A list rather than a bare
# float so the worker can write it without a global declaration.
_worker_beat = [0.0]


# When `api_usage` was last pruned. A list for the same reason
# `_worker_beat` is one: the worker writes it without a global.
_usage_pruned = [0.0]
# When db.py's own file last handed pages back. Hourly, beside the prune.
_legacy_reclaimed = [0.0]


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
    # In a thread (`offloop`): every running watch's newest reading, a read
    # per group over the snapshot table, every few minutes on the loop until
    # 2026-10-21. A read that is still running (a `wait_for` gave up on it)
    # leaves this pass with nothing due -- never every watch "never read",
    # which would re-read the whole board.
    snaps = await offloop.run(
        "watch_market_snapshots", _repo.latest_snapshots,
        [(w["chain"], w["mint"]) for w in rows], busy=None)
    if snaps is None:
        return {"due": 0, "stored": 0, "failed": 0, "busy": True}
    snaps = snaps or {}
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
            source=m.get("source") or "watch sweep")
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
        text = audit_render.tracking_update(
            sub, events, market, dashboard=audit_render.dashboard_token_url(
                config.PUBLIC_URL, sub["chain"], sub["token"]))
        ok = False
        try:
            # WITH the controls, which it did not have.
            #
            # The card ended "Open the token to change or stop it" and carried
            # no buttons, so stopping an update you did not want meant going
            # and finding the token first. Reported as "need something to cut
            # it manually" -- the instruction was there and the means was not.
            # The controls are the token panel's own (`track_controls`), so
            # Stop here is the identical action rather than a second path to
            # it; 📋 Copy CA leads (CARD SYSTEM v3).
            sent = await send(
                chat_id=sub["chat_id"], text=text,
                reply_markup=audit_render.tracking_update_keyboard(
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
        # And a room outside the tracking rooms (Home, Godfather) is never
        # spoken to: rows saved while the form took a TYPED chat id may name
        # any group at all, and this send bypasses every other whitelist.
        if w.get("chat_id") and not personal.is_tracking_room(w["chat_id"]):
            out["refused"] = out.get("refused", 0) + 1
        elif w.get("chat_id"):
            sub = wallet_tracking.describe(w)
            try:
                # 📋 Copy wallet: the one wallet the card is about, in a tap.
                got = await send(
                    chat_id=w["chat_id"],
                    text=audit_render.wallet_track_update(
                        sub, events,
                        dashboard=audit_render.dashboard_wallet_url(
                            config.PUBLIC_URL, sub.get("chain"),
                            sub.get("wallet"))),
                    reply_markup={"inline_keyboard": audit_render.fit_rows(
                        audit_render.copy_row(sub.get("wallet")))})
                if (got or {}).get("ok"):
                    out["sent"] += 1
            except Exception as e:
                print("[wallet-track send]", type(e).__name__, str(e)[:90])
        wallet_tracking.record_check(
            w, result=wallet_tracking.EVENT_TRIGGERED,
            config=verdict.get("config"), next_check_ts=nxt)
    return out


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


async def _legacy_upkeep() -> None:
    """db.py's prune every pass and its reclaim hourly, IN A THREAD.

    The loop watchdog (2026-10-21) caught `db.prune`'s DELETEs holding the
    event loop 11-13 s after every boot. A thread alone is not the fix:
    every webhook event takes `db._lock` on the loop, so a long hold in a
    thread stalls it just the same. Both walk in short steps, the lock
    held per step (`db.PRUNE_STEP_ROWS`, `db.RECLAIM_STEP_PAGES`).
    `db._lock` is a leaf -- db.py calls nothing that takes another lock --
    so a thread holding it cannot wait on anything the loop holds.
    """
    try:
        await offloop.run("legacy_prune", db.prune)
    except Exception as e:                                   # noqa: BLE001
        print("[db] legacy prune failed", type(e).__name__, str(e)[:90])
    # AND GIVE THE SPACE BACK. `prune` empties a week of pages every pass
    # and the legacy file never returned one: 158MB on production with no
    # way to tell live rows from emptied pages. Hourly, bounded, and a
    # one-time rebuild into incremental mode only when enough is free to be
    # worth the pause.
    if time.time() - _legacy_reclaimed[0] > 3600:
        _legacy_reclaimed[0] = time.time()
        try:
            got = await offloop.run("legacy_reclaim", db.reclaim, busy={})
            if got.get("freed_mb") or got.get("error"):
                print("[db] legacy reclaim", got)
        except Exception as e:                               # noqa: BLE001
            print("[db] legacy reclaim failed", type(e).__name__,
                  str(e)[:90])


async def _rebuild_due_positions() -> dict:
    """The worker's half of `repo.LIVE_REBUILD_MAX_ROWS`, IN A THREAD.

    One worker, awaited, on `offloop`'s bounded pool, so one rebuild runs at
    a time: no burst of webhook legs can turn into a burst of threads (a leg
    only MARKS its pair). It takes `repo._due_lock`, then the store's lock
    page by page (`repo.REBUILD_PAGE_ROWS`)."""
    try:
        from data import repo as _repo
        got = await offloop.run("positions_rebuild",
                                _repo.rebuild_due_positions,
                                busy={"busy": True}) or {}
        if got.get("rebuilt") or got.get("failed"):
            print("[positions] deferred rebuilds", got)
        return got
    except Exception as e:                                   # noqa: BLE001
        print("[positions] deferred rebuilds failed", type(e).__name__,
              str(e)[:90])
        return {"error": type(e).__name__}


def _followup_sweep_due() -> list:
    """`data.followup`'s sweep, then the steps due to send: the worker runs
    this in a thread (`offloop`) and sends on the loop. Both read and write
    the store only -- a checkpoint per alert horizon, on the event loop
    every minute until 2026-10-21 (the loop watchdog)."""
    datafollowup.sweep()
    return datafollowup.due() or []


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
                    # CARD SYSTEM v3: the caveat is the card's own meta line
                    # (DYOR), not an appended TESTING_NOTICE, and the copy
                    # row is its keyboard.
                    text = alerts.followup_card(f, tok, px)
                    sent = await commands.tg(
                        client, "sendMessage", chat_id=f["chat_id"], text=text,
                        parse_mode="HTML", disable_web_page_preview=True,
                        reply_markup=alerts.followup_buttons(f),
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
            await _legacy_upkeep()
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
                    # IN A THREAD (`offloop`), as boot's reclaim already
                    # runs it: a DELETE per policy over the store's biggest
                    # tables, then the file trim, all on the event loop
                    # every hour until 2026-10-21 (the loop watchdog).
                    done = await offloop.run("retention", dataretention.run_all,
                                             busy=None)
                    if done is None:
                        # The last pass's thread is still going: neither a
                        # failure nor a result, so /health keeps the last.
                        print("[worker] retention: the last pass is still running")
                    else:
                        if any(done.values()):
                            print("[worker] retention", done)
                        # ONTO /health, not only into a log. "Is retention
                        # running" was unanswerable from outside, and
                        # guessing at it cost a wrong hypothesis about query
                        # speed -- the query is fast; what was missing was
                        # the report.
                        _ds.note_reclaim({"retention_last": done,
                                          "retention_at": int(time.time())})
                    # THE STORAGE AUDIT, DAILY. It ran only at boot, so on
                    # a bot that stays up a week the biggest-table ranking
                    # and the duplicate-key count described the volume as
                    # it was a week ago. In a thread: it is a COUNT and a
                    # GROUP BY over the store, never on the event loop.
                    if _ds.measure_due():
                        await asyncio.to_thread(_ds.measure_all)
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

            # The busy pairs' positions the webhook left to us (a wallet with
            # more than `repo.LIVE_REBUILD_MAX_ROWS` trades in the token is
            # not rebuilt per leg on the loop), rebuilt in a thread -- BEFORE
            # the tracking checks below, which compare the stored bag with
            # the trades since their last check.
            await _rebuild_due_positions()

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

            # WHAT BECAME OF EVERY TRACKED BUY. Reported: a tracked buy at a
            # $338k entry went ~12x and nothing was said -- no 2x, no 3x, not
            # whether the wallet sold, took profit or moved the bag. Entries
            # from the trades, a GeckoTerminal batch for their tokens (the
            # budget is on /health), the samples folded in, and a REPLY to
            # the buy card in each room that got it when a higher rung is
            # crossed -- and the position updates (take profit, exit, moved
            # out) the live webhook never handled, e.g. a sell only the
            # history backfill stored (owner, 2026-10-10). Each step is
            # wrapped inside `run`; this try only keeps a surprise from
            # costing the rest of the worker.
            # TRACKED PERFORMANCE (owner, 2026-10-16): the table of every
            # tracked buy and what its token did since, rebuilt every 4h.
            try:
                from services import tracked_performance as _tperf
                if _tperf.due():
                    await _tperf.rebuild(client=client)
                elif _tperf.names_due():
                    await asyncio.to_thread(_tperf.rename)
            except Exception as e:                           # noqa: BLE001
                print("[tracked-perf]", type(e).__name__, str(e)[:90])
            try:
                from services import tracked_outcomes as _outcomes
                oc = await _outcomes.run(
                    lambda **kw: commands.tg(
                        client, "sendMessage", parse_mode="HTML",
                        disable_web_page_preview=True, **kw),
                    client=client)
                mu = oc.get("multiples") or {}
                po = oc.get("positions") or {}
                if (mu.get("sent") or mu.get("failed") or po.get("sent")
                        or po.get("failed")) or any(
                        (oc.get(k) or {}).get("error") for k in (
                            "entries", "sampling", "samples", "multiples",
                            "positions")):
                    print("[outcomes]", {k: oc.get(k) for k in (
                        "entries", "sampling", "samples", "multiples",
                        "positions")})
            except Exception as e:                           # noqa: BLE001
                print("[outcomes]", type(e).__name__, str(e)[:90])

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
            #
            # These three IN A THREAD (`offloop`): a hundred and fifty
            # rescores, the co-trading pair join and the funding slice are
            # hundreds of store statements a minute, all of them on the
            # event loop until 2026-10-21 (the loop watchdog). A thread does
            # not shorten a statement: the store's one lock is held for each
            # whole one, and the loop's store calls wait for it. Co-trading's
            # opening read was ONE statement over every token (a 6.7 s hold
            # on a seeded 1M-observation store) and is paged now
            # (`wallet_intel._quiet_tokens`, 56 ms there). The rescoring and
            # the funding slice are per-wallet / per-slice statements, NOT
            # measured at production size (the review, 2026-10-21).
            try:
                if (n := await offloop.run(
                        "discovery_rescore", wallet_intel.refresh_all_discovery,
                        limit=150, busy=0)):
                    print(f"[discovery] rescored {n} wallet(s)")
            except Exception as e:
                print("[discovery]", type(e).__name__, str(e)[:90])

            # All wallets built before anybody opens it, and kept built
            # while the dashboard is in use (2026-10-29: the page sat on its
            # skeleton through a 30 s+ cold build). Starts one thread and
            # returns; the build itself never runs on the loop.
            try:
                from services import wallet_discovery as _wd_warm
                _wd_warm.keep_warm()
            except Exception as e:
                print("[discovery] keep warm", type(e).__name__, str(e)[:90])
            # And Good wallets' default page (81 s cold on .567's boot).
            try:
                from services import wallet_overview as _wo_warm
                _wo_warm.keep_warm()
            except Exception as e:
                print("[good wallets] keep warm", type(e).__name__, str(e)[:90])

            # Co-trading edges the observations already prove. Guarded hard
            # against relating everyone to everyone -- see derive_cotrading
            # for the three thresholds.
            try:
                if (n := await offloop.run(
                        "cotrading", wallet_intel.derive_cotrading, busy=0)):
                    print(f"[relations] {n} co-trading pair(s)")
            except Exception as e:
                print("[relations]", type(e).__name__, str(e)[:90])

            # Repair the service flags on stored funding edges, a slice at
            # a time. Until a row is reconciled it may still carry the old
            # either-end meaning of `is_exchange` -- and every such row is an
            # edge excluded from the relationship graph. Bounded, resumable,
            # and it stops once it has caught up.
            try:
                got = await offloop.run("funding_reconcile",
                                        wallet_intel.reconcile_funding_pass,
                                        busy={}) or {}
                if got.get("changed"):
                    print(f"[funding] reconciled {got['changed']} flag(s), "
                          f"{got.get('cleared', 0)} edge(s) released")
            except Exception as e:
                print("[funding]", type(e).__name__, str(e)[:90])

            # THE LINKS: the shared-funder relationships, the funding
            # clusters and the operator groups, under the funder rule
            # (`services/funder_rebuild.links_pass`).
            #
            # The shared-funder edges had no writer at all: `wallet_
            # relationships` read ZERO on production against 50,460 funding
            # edges and 119 clusters, because co-trading was the only writer
            # and `derive_clusters` builds clusters straight from funding.
            # The funding clusters (.198) had no caller although
            # `funding_edges` has been written since `.150`. OPERATORS come
            # right after the clusters they read: twenty wallets one operator
            # funded are one opinion, not twenty. Incremental, and cheap when
            # nothing changed (a cursor and a fingerprint).
            #
            # THE FUNDER RULE (owner, 2026-10-14: a 25-wallet "operator"
            # drawn through airdrop-like funders -- "apply these changes
            # globally to all existing wallets and for future"): only a
            # WALLET funder links. The one-off rebuild of links already
            # stored runs in its OWN thread, once per `funder_kind.
            # RULE_VERSION`; until it has run (or tried) the derivations
            # wait, so its before/after counts on /health are honest.
            #
            # In a THREAD: the operator pass alone measured 1.32 s of
            # synchronous store time with the kind reads (the review), on
            # the loop that answers webhooks.
            try:
                from services import funder_rebuild as _fr
                lp = await asyncio.to_thread(_fr.links_pass)
                if lp.get("rebuild_started"):
                    print("[relations] funder-rule rebuild started")
                if lp.get("relationships"):
                    print(f"[relations] {lp['relationships']} shared-funder "
                          f"pair(s)")
                if lp.get("clusters"):
                    print(f"[relations] {lp['clusters']} funding cluster(s)")
                og = lp.get("operators") or {}
                if og and not og.get("skipped"):
                    print("[operators]", og)
                for step, err in (lp.get("errors") or {}).items():
                    print(f"[relations] {step}", err)
            except Exception as e:                           # noqa: BLE001
                print("[relations]", type(e).__name__, str(e)[:90])

            # And what the WALLET did, which is the half a chart cannot show.
            # Reads rows the bot already wrote -- no chain call, no extra API
            # cost -- and sends only the checkpoints where something actually
            # changed. `sweep` still RECORDS every checkpoint, so the history
            # and the dashboard timeline are unaffected; `due` now returns only
            # the rooms that turned tracking on, so nothing is sent unasked.
            try:
                for step in await offloop.run("followup_sweep",
                                              _followup_sweep_due, busy=[]):
                    try:
                        step["detail"] = datastore.engine.decode(step.get("detail"))
                        step["dashboardUrl"] = audit_render.dashboard_wallet_url(
                            config.PUBLIC_URL, step.get("chain"),
                            step.get("wallet"))
                        # The buyer and the CA as 📋 copy buttons (CARD
                        # SYSTEM v3): the reply may land without its alert.
                        sent = await commands.tg(
                            client, "sendMessage", chat_id=step["chat_id"],
                            text=audit_render.followup(step), parse_mode="HTML",
                            disable_web_page_preview=True,
                            reply_to_message_id=step.get("message_id"),
                            allow_sending_without_reply=True,
                            reply_markup={"inline_keyboard": audit_render.fit_rows(
                                audit_render.copy_row(step.get("wallet"),
                                                      step.get("token")))})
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
            gone, ended_seats = watch.expire_seats()
            # THE WEBHOOK FIRST. The record below waits on the store's one
            # lock; awaited ahead of the resync, a slow or locked store kept
            # a fully expired token streaming (and billing) at Helius for
            # as long as the lock was held (the watchlist review,
            # 2026-10-21).
            if gone:
                await commands.sync_webhook(client)
            # AND THE RECORD ENDS TOO: every dropped seat's `watch_targets`
            # row stayed active=1 for ever, so the history said "active"
            # about watches long over. A store write, so in a thread -- the
            # 2026-10-21 outage was store work on this loop. No message to
            # the room: anything sent unasked goes through the approval gate.
            if ended_seats:
                try:
                    from services import watch_service as _ws_exp
                    await asyncio.to_thread(_ws_exp.close_expired, ended_seats)
                except Exception as e:                       # noqa: BLE001
                    print("[watch expire] record not closed",
                          type(e).__name__, str(e)[:90])
            # A webhook sync that FAILED is retried on a clock. The sync ran
            # only at boot and when a watch or pool changed, so a boot sync
            # refused while the Helius quota was still marked exhausted left
            # the tracked wallets off every webhook until the next deploy
            # (production, 2026-10-14: quota OK, transfers_webhook ERROR,
            # tracked_wallets_on []).
            await _retry_failed_webhook_sync()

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
                extra = await _enrich_big(note, _enrich(note))
                for chat_id in watch.chats_for(note["mint"]):
                    # One place decides which card a hit gets and how it is
                    # sent, recorded and counted, so the sweep and the live
                    # path cannot disagree about the same note -- and a card
                    # that will not render costs its own room, not the pass
                    # (`_note` has already cleared what it carries).
                    await _send_watch_card(note, chat_id, extra, "watch note")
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


async def _on_leg(leg: dict) -> None:
    """One tracked wallet's trade leg off the webhook: PRICE, RECORD, THEN
    DECIDE.

    The leg is valued at a SOL price read here (it used to be read by
    `evaluate` as a side effect, for alerting wallets only), recorded in
    `trades`, and only then judged: the confluence detector reads `trades`,
    so the trade that completes a confluence has to be in it first -- and
    `evaluate` is told which rooms that confluence card already covers.
    """
    db.record(leg["sig"], leg["wallet"], leg["mint"], leg["side"],
              leg["sol"], leg["ts"], leg.get("qty") or 0.0,
              leg.get("venue"))
    await _warm_sol_price()
    _record_leg(leg)
    # The ledger's bag just before and just after this leg, transfers out
    # included -- what the card classifies a sell from (full exit / took
    # profit / trimmed) and an add from. ONE read (`_ledger_bag`); a store
    # that cannot answer leaves the stored row after the leg and no
    # "before", so nothing is claimed about what it held.
    bag = _ledger_bag(leg["wallet"], leg["mint"], leg.get("sig"))
    if bag is None or bag.get("busy"):
        busy = (bag or {}).get("busy")
        bag = {"before": None, "after": _ledger_position(leg)}
        # Said on the card: a sell with no bag before is then a read that
        # failed -- or, for a busy pair, one not made live (`busy`, the
        # cap) -- never "no open bag on record" (`alerts.sell_card`).
        leg["ledger_unread"] = True
        if busy:
            leg["ledger_busy"] = busy
    leg["pos_before"], leg["pos_after"] = bag["before"], bag["after"]
    covered = await _confluence(leg)
    try:
        await evaluate(leg, covered)
    except Exception as e:                      # never 500 back at Helius
        print("[evaluate]", type(e).__name__, e)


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
    # Which Helius webhook this came from: the main SWAP one (watched pools,
    # and the tracked wallets only while their own is not live), or the
    # tracked wallets' own one -- every transaction type since the owner's
    # 2026-10-10 report -- at `?feed=transfers` (same route, same auth).
    feed = str(req.query_params.get("feed") or "")
    if feed == "transfers":
        import transfer_feed
        if not transfer_feed.enabled():
            # Switched off: the sync removes the webhook, and anything Helius
            # sends before it is gone is not recorded or alerted on.
            return {"ok": True, "n": 0, "dropped": "TRACK_TRANSFERS off"}
    # Deliveries cost credits like calls do, and on a busy watch they are the
    # larger half of the bill.
    try:
        usage.record("webhookEvent", len(txs))
    except Exception:
        pass

    for tx in txs:
        sig = tx.get("signature")
        if not sig:
            continue
        # Per feed and per Helius type, IN MEMORY (/health `lookups.funnel.
        # deliveries`): whether the main webhook delivers UNKNOWN-typed buys
        # at all was unanswerable (the 2026-10-21 watchlist audit). A dict
        # bump -- no store, no await, on the webhook's own loop.
        watch.note_delivery(feed or "main", tx.get("type"))
        # TWO webhooks can now deliver one transaction: a tracked wallet's
        # swap in a watched pool is on the tracked feed (the wallet) AND the
        # main one (the pool). The trade is read, recorded and alerted ONCE
        # per signature, whichever feed lands first (`seen`). The watched-
        # token pass belongs to the MAIN feed and has its own mark: keyed on
        # the signature alone, a tracked feed that won the race silenced the
        # watch card of that pool's buy.
        new = db.mark_seen(sig)
        watch_new = feed != "transfers" and db.mark_seen(f"watch:{sig}")
        if not new:
            if watch_new:
                try:
                    await watch_buys(tx)
                except Exception as e:
                    print("[watch]", type(e).__name__, e)
            continue
        tracked = personal.tracked_addresses("solana")
        # The main webhook asks for UNKNOWN too since 2026-10-21, and every
        # one of those (arbitrage and MEV on a busy watched pool included)
        # would add a synchronous `transactions` write here, on the loop, on
        # the day store work on the loop took production down (the review).
        # Recorded as before for SWAP and the tracked feed; a main-feed
        # UNKNOWN only when a tracked wallet signed it -- the wallets whose
        # samples this record exists for.
        if (feed == "transfers"
                or str(tx.get("type") or "").upper() in ("SWAP", "")
                or tx.get("feePayer") in tracked):
            # IN A THREAD (.558): on the loop, this write waited for any
            # background write holding the store and froze the whole bot
            # with it -- 7.8 s at 13:28 on .557 (/health loop stalls,
            # 2026-10-28, "loading is still slow"). Awaited, so the order
            # of everything after it is unchanged.
            await asyncio.to_thread(_record_tx, tx)
        # One read of the payload, three kinds of fact out of it. The legs are
        # what the tracked-wallet alerts have always run on; the transfers and
        # funding are what used to be dropped, which is why two tables in the
        # schema had no writer and an airdrop was invisible.
        # Only wallets somebody is tracking. The old registry of eighty-nine
        # is kept as records but no longer read here -- nobody chose it.
        read = flows.read(tx, tracked)
        legs = read["legs"]
        if feed == "transfers":
            import transfer_feed
            legs = [lg for lg in legs if str(lg.get("type") or "").upper()
                    in transfer_feed.LIVE_TRADE_TYPES]
        for leg in legs:
            await _on_leg(leg)
        # In a thread for the same reason, awaited: `_transfer_alerts` below
        # still runs only after these rows are stored.
        await asyncio.to_thread(_record_flows, tx, read)
        # The tracked wallets' own feed (`?feed=transfers`): their legs were
        # read above like any feed's (a sell Helius does not type as SWAP
        # reaches `evaluate` from here); the watched pools are not on it.
        if feed == "transfers":
            # A held token moved out: recorded above, and now a reply to the
            # buy card in the rooms that got one. AFTER the record, like a
            # trade: the fact is durable before any card is tried. ONLY from
            # this feed, and never for a trade-typed row (`_transfer_alerts`
            # checks the type): this feed carries swaps too now, and a
            # "transfer_out" row of a swap is a sale too small to be a trade
            # leg (release review: a rug dumped for 0.002 SOL got "MOVED OUT
            # 100% ... not proceeds").
            read["slot"] = tx.get("slot")
            await _transfer_alerts(read)
            continue
        # Watched tokens ride the same stream. Separate pass because the two ask
        # opposite questions: the tracker looks for wallets it already follows,
        # a watch looks for the buyer nobody knows yet.
        if watch_new:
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
               "intel": intel or {},
               # The links line's Dashboard (the buyer's wallet page, where
               # what left the short card lives); None without PUBLIC_URL.
               "dashboardUrl": audit_render.dashboard_wallet_url(
                   config.PUBLIC_URL, _hit_chain(hit), hit.get("owner"))}
    # No tracking footer (CARD SYSTEM v3, owner 2026-10-10): this room's
    # tracking state is the label of the ONE button under the card
    # (`render.alert_keyboard` -> `cardkit.track_button`, from the same
    # `_track_state` in `_alert_send_kw`). Still an OFFER, never a
    # subscription (SS17): nothing here creates anything.
    return audit_render.alert_card(payload)


def _hit_chain(hit: dict) -> str:
    """The chain an alert hit is about: `audit.chains.chain_for`, the same
    decision `data.record.hit_chain` files the alert under. The thread a
    top-up replies to is looked up by (chain, token), so a lookup that
    defaulted to Solana while the row was filed under Base found nothing
    -- or, before the recorder was fixed, found the Solana duplicate."""
    return audit_chains.chain_for(hit.get("mint"), hit.get("chain"))


def _track_state(hit: dict, chat_id: int) -> dict:
    """This room's tracking state for the token an alert is about.

    One indexed read, wrapped: an unreadable store must render as "off" rather
    than stopping the card. A footer is not worth an alert.
    """
    try:
        return tracking_service.get(chat_id, _hit_chain(hit),
                                    hit.get("mint") or "")
    except Exception:
        return {"tracking": False}


def _alert_send_kw(hit: dict, chat_id: int) -> dict:
    """The buttons and the thread for one wallet alert in one room.

    Buttons: the copy row ("if a wallet buys, at least let me copy it")
    above this room's tracking controls.

    Thread: a top-up REPLIES to the card this room already got for the same
    wallet on the same token. Reported with a repeat-buy card: "should be a
    reply message ... context isn't clear" -- an add arrived as a new card
    with nothing tying it to the first buy it adds to. A first buy is a new
    event and starts no thread. One indexed read, wrapped: a store that will
    not answer sends the card unthreaded rather than not at all.
    """
    kw = {"reply_markup": audit_render.alert_keyboard(
        _hit_chain(hit), hit.get("mint") or "",
        hit.get("owner"), _track_state(hit, chat_id),
        venues=audit_render.watch_venues(hit))}
    if hit.get("kind") == "dca" and hit.get("owner"):
        try:
            mid = datastore.repo.alert_message_for(
                _hit_chain(hit), hit.get("mint") or "",
                chat_id, hit["owner"])
        except Exception:                                    # noqa: BLE001
            mid = None
        if mid:
            kw.update(reply_to_message_id=int(mid),
                      allow_sending_without_reply=True)
    return kw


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


async def _enrich_big(hit: dict, extra: dict) -> dict:
    """A DETAILED or FULL watch card's reads (owner, 2026-10-21: "if its
    1k-5k, a lot detailed, if its 5k+ ... detailed analysis"): the wallet's
    past, its tracked calls and the potential verdict (`ai.enrich.
    for_big_buy`, two indexed LIMITed reads), in ONE thread hop per alert
    -- never on the event loop (2026-10-21's outage was store work there)
    and never per room. A compact card is no hop and no read: the size is
    `enrich.watch_size`, the decider the card itself reads. Wrapped like
    `_enrich`: a failure leaves the card as the enrichment had it."""
    try:
        from ai import enrich as ai_enrich
        size = ai_enrich.watch_size(hit)
        if size not in ai_enrich.BIG_SIZES:
            return extra
        # A $10k+ buy's chart, drawn BESIDE the reads (`_big_chart`) and
        # kept on the hit for every room's send.
        chart = (asyncio.create_task(_big_chart(hit.get("mint"),
                                                hit.get("chain")))
                 if size == "major" else None)
        got = await asyncio.to_thread(ai_enrich.for_big_buy, hit, extra)
        if chart is not None:
            hit["chartPreview"] = await chart
    except Exception as e:
        print("[enrich big]", type(e).__name__, str(e)[:100])
        return extra
    return {**extra, **got} if got else extra


#: How long a $10k+ buy's card waits for its chart. It is drawn BESIDE the
#: reads the card already waits on, so this is the most it ever adds.
BIG_CHART_WAIT_S = 5.0


async def _big_chart(mint: str | None, chain: str | None = None) -> str | None:
    """A $10k+ buy's price chart as the card's LARGE PREVIEW (owner,
    2026-10-28: "above 10k even better ... use the best formatting that tg
    can provide"): the /scan chart (`audit.command._scan_chart`, one
    `market_for` read and GeckoTerminal's candles, kept and served at
    `/chart/{key}.png`), stamped "at buy". None -- the card goes without a
    picture, exactly as before -- with no PUBLIC_URL, no candles, a draw
    that failed, or past BIG_CHART_WAIT_S."""
    if not mint:
        return None
    try:
        from audit import command as audit_command
        return await asyncio.wait_for(
            audit_command._scan_chart(client, mint, word="at buy"),
            BIG_CHART_WAIT_S)
    except Exception as e:                                   # noqa: BLE001
        print("[big chart]", type(e).__name__, str(e)[:80])
        return None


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


async def _send_watch_card(hit: dict, chat_id, extra, tag: str) -> bool:
    """One watch card to one room: written, sent, recorded and counted.
    The ONE place all three watch paths -- the Solana webhook, the top-up
    sweep and the EVM sweep -- deliver a card (the 2026-10-21 review: the
    sweeps rendered outside each room's try, so one card that would not
    render ended the whole pass and the notes `_note` had already cleared
    were lost, and only the webhook path counted what it delivered).

    Never raises. Each outcome is its own stage, because they are different
    claims: `render_error` is our card, `send_error` is the road to
    Telegram (`tg` turns a network failure into ok:false with kind
    TG_NETWORK), and only `refused_send` is Telegram saying no."""
    mint = hit.get("mint")
    try:
        text = _watch_card(hit, chat_id, extra)
        kw = _alert_send_kw(hit, chat_id)
    except Exception as e:                                   # noqa: BLE001
        watch.funnel("render_error", mint)
        print(f"[{tag}] card not written:", type(e).__name__, str(e)[:100])
        return False
    from audit import command as audit_command
    preview = hit.get("chartPreview")
    try:
        sent = await commands.tg(
            client, "sendMessage", chat_id=chat_id, text=text,
            parse_mode="HTML",
            link_preview_options=audit_command.preview_options(preview), **kw)
        if preview and not (sent or {}).get("ok")                 and (sent or {}).get("kind") != commands.TG_NETWORK:
            # A refused picture must never cost the card: the same card
            # again, without it.
            sent = await commands.tg(
                client, "sendMessage", chat_id=chat_id, text=text,
                parse_mode="HTML", disable_web_page_preview=True, **kw)
    except Exception as e:                                   # noqa: BLE001
        watch.funnel("send_error", mint)
        print(f"[{tag}]", type(e).__name__, str(e)[:100])
        return False
    sent = sent or {}
    # Recorded after the send and only when Telegram ACCEPTED it, so the
    # alerts table is what a room was actually told rather than what was
    # composed. tg() returns {"ok": False} instead of raising -- checking
    # the flag is the only thing that keeps a rejected card out of the
    # performance tables, where it would be graded as a call nobody saw.
    if not sent.get("ok"):
        watch.funnel("send_error" if sent.get("kind") == commands.TG_NETWORK
                     else "refused_send", mint)
        return False
    watch.funnel("delivered", mint)
    try:
        datarecord.watch_alert(
            hit, chat_id=chat_id,
            message_id=(sent.get("result") or {}).get("message_id"),
            intel=extra)
    except Exception as e:                                   # noqa: BLE001
        print(f"[{tag}] delivered, not recorded:", type(e).__name__)
    # The dashboard's live feed: a card Telegram ACCEPTED, with the
    # enrichment it was drawn from (its WHO badges are the card's own). After
    # the row, never instead of it; an O(1) append that reads nothing. Here,
    # in the ONE place all three watch paths deliver, so no path can forget.
    _pulse_watch(hit, extra)
    return True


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
        extra = await _enrich_big(hit, _enrich(hit))
        for chat_id in watch.chats_for(leg["mint"]):
            # Per room, never raising: a render failure here used to drop
            # every later hit and room, their wallets already marked alerted.
            await _send_watch_card(hit, chat_id, extra, "base send")


async def watch_buys(tx: dict) -> None:
    """Sift one transaction for buyers of a watched token, and alert on the
    few that qualify. Everything expensive happens inside judge(), and only
    after the buy has cleared a dollar floor that costs nothing to check.

    Every way a buy stops here is counted IN MEMORY (`watch.funnel`, on
    /health as `lookups.funnel`; the 2026-10-21 watchlist audit) -- never a
    store write: this runs on the webhook's event loop."""
    import transfer_feed
    watched = watch.mints()
    if not watched:
        return
    # Only trade-typed transactions reach the judge. The main webhook asks
    # for SWAP and UNKNOWN now (a pump.fun buy arrives as UNKNOWN about as
    # often as SWAP); anything else with the shape of a buy -- an NFT sale,
    # an LP mint -- never alerted before and must not start now.
    if str(tx.get("type") or "").upper() not in transfer_feed.LIVE_TRADE_TYPES:
        watch.funnel("not_trade_type")
        return
    legs = watch.buys(tx, watched)
    if not legs:
        return
    px = await enrich.sol_price(client)
    for leg in legs:
        # No room left to tell (every seat lapsed, `expire()` not run yet):
        # judging would spend lookups and write memos for a card nobody can
        # receive.
        if not watch.chats_for(leg["mint"]):
            watch.funnel("no_live_room", leg["mint"])
            continue
        # The buy's slot, so the first-buy history check reads no older
        # than the transaction it is judging (`token_history`'s
        # minContextSlot). Set here, not in `buys()`.
        if tx.get("slot") and not leg.get("slot"):
            leg["slot"] = tx.get("slot")
        # One leg's failure is that leg's: a raise used to abort every other
        # buyer in the same transaction.
        try:
            hit = await watch.judge(client, leg, px)
        except Exception as e:                               # noqa: BLE001
            print("[watch judge]", type(e).__name__, str(e)[:100])
            continue
        if not hit:
            continue
        # Rendered per chat rather than once: "up 340% since you started
        # watching" is a statement about that room's own starting point, and
        # one render for everybody handed every room the first room's number.
        # Optional enrichment, computed once for the wallet rather than per
        # room. Everything above this line already decided the alert; nothing
        # below it can stop the card going out.
        extra = await _enrich_big(hit, _enrich(hit))
        for chat_id in watch.chats_for(leg["mint"]):
            # Per room: a card that will not render for one room used to
            # skip every room after it. Decided and not delivered is counted
            # apart from delivered, so "judged" and "sent" can disagree
            # visibly -- and by WHY it was not delivered.
            await _send_watch_card(hit, chat_id, extra, "watch send")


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
    # Optional routers are mounted on the APP rather than included into the
    # admin router: that router already carries the /admin/api prefix and
    # each of these carries the whole path, so nesting them would serve
    # every route at /admin/api/admin/api/... Each in its OWN try: the
    # Nansen layer is optional and deletable, so a missing package must
    # cost the dashboard nothing.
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
        # Content-hashed assets are immutable (owner, 2026-10-25: "website
        # loading is very slow"): with no Cache-Control every visit asked
        # again for each chunk -- a 304 is still a round trip per file.
        if path.startswith("assets/"):
            return FileResponse(target, headers={
                "Cache-Control": "public, max-age=31536000, immutable"})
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


async def candle_worker() -> None:
    """Candles for the positions wallet pages show (services/token_candles):
    at most CALLS_PER_PASS GeckoTerminal calls every PASS_EVERY seconds,
    the page's asks first. The page queues; this fetches; neither waits."""
    try:
        from services import token_candles
        await token_candles.worker(lambda: client)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[candle worker]", type(e).__name__, str(e)[:120])


#: When this process started: a holder scan still RUNNING from before it is
#: dead (`wallet_discovery.close_interrupted`), one started after is ours.
_PROCESS_STARTED = int(time.time())
#: How often the re-scan worker's idle tick closes holder scans hung past
#: every deadline in THIS process (`wallet_discovery.close_interrupted`).
_STALE_SWEEP_S = 300


async def _bulk_reports(client) -> None:
    """Edit each bulk scan's ONE Telegram status card (owner, 2026-10-17:
    no N separate scan cards): progress at most once a minute while the
    batch moves, and once when it ends (`discovery_queue.bulk_jobs_to_
    report`). A card that can no longer be edited (deleted, too old) gets
    the final summary as ONE reply under it. Marked reported either way,
    so a refusal never loops."""
    if client is None:
        return
    from services import discovery_queue as Q
    from audit import render as R
    owed = await asyncio.to_thread(Q.bulk_jobs_to_report)
    dash = f"{config.PUBLIC_URL}/admin/discovery" if config.PUBLIC_URL else None
    for job_id, final in owed or []:
        rep = await asyncio.to_thread(Q.bulk_report, job_id)
        if not rep:
            continue
        meta = rep.get("meta") or {}
        if not final and int(rep.get("processed") or 0) == int(meta.get("progress_n") or -1):
            continue
        text = R.bulk_scan_card(rep, dashboard=dash)
        got = await commands.tg(client, "editMessageText",
                                chat_id=meta["chat_id"],
                                message_id=int(meta["message_id"]), text=text,
                                parse_mode="HTML", disable_web_page_preview=True)
        if final and isinstance(got, dict) and got.get("ok") is False                 and "not modified" not in str(got.get("description") or ""):
            await commands.tg(client, "sendMessage", chat_id=meta["chat_id"],
                              text=text, parse_mode="HTML",
                              disable_web_page_preview=True,
                              reply_to_message_id=int(meta["message_id"]),
                              allow_sending_without_reply=True)
        fields = {"progress_at": int(time.time()),
                  "progress_n": int(rep.get("processed") or 0)}
        if final:
            fields["reported_at"] = int(time.time())
        await asyncio.to_thread(Q.set_job_meta, job_id, **fields)


async def _bulk_alpha_ping(client, job_id: int, run_id) -> None:
    """THE INSTANT PING (owner, 2026-10-25): a bulk-scanned token a Good or
    tracked wallet holds is said the moment its scan lands -- to the chat
    that pasted the batch, else the home group (a dashboard paste is the
    owner's ask too). One message per token per batch
    (`discovery_queue.bulk_alpha_hit` records it first). Never raises into
    the worker: a failed send is printed and the batch goes on."""
    if client is None:
        return
    try:
        from services import discovery_queue as Q
        from services import wallet_alpha_alerts as WA
        from audit import render as R
        hit = await asyncio.to_thread(Q.bulk_alpha_hit, job_id, run_id)
        if not hit:
            return
        rooms = [hit["chat_id"]] if hit.get("chat_id") else WA.home_chats()[:1]
        text = R.bulk_alpha_ping(hit)
        for room in rooms:
            await commands.tg(client, "sendMessage", chat_id=room, text=text,
                              parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:                                   # noqa: BLE001
        print("[bulk alpha ping]", type(e).__name__, str(e)[:120])


async def discovery_queue_worker(client=None) -> None:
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

    RESCAN ALL (owner, 2026-10-14 master prompt 3.3-3.4). A row with a
    `job_id` runs as RESCAN -- holders AND the top-traders walk, queued
    behind every person's -- and its outcome code goes on the row
    (`Q.finish`: bounded backoff, permanent failures named). At start, a
    row the last process died holding goes back in the line (`Q.recover`)
    and a holder scan it left RUNNING is closed as interrupted
    (`close_interrupted`). While the Helius allowance is used up no
    Solana row is claimed (the job shows PAUSED with that reason; EVM rows
    carry on) and none is failed for it; when the cooldown runs out the
    next scan's first call is the one probe. A finished job is closed and
    its summary frozen on the idle tick (`Q.finalize`).
    """
    try:
        from services import discovery_queue as Q
        from services import scan_outcome as SO
        from services import wallet_discovery
        try:
            n = Q.recover()
            m = wallet_discovery.close_interrupted(before_ts=_PROCESS_STARTED)
            if n or m:
                print(f"[discovery queue] {n} re-scan(s) back in the line, "
                      f"{m} interrupted scan(s) closed")
        except Exception as e:                               # noqa: BLE001
            print("[discovery queue] recover", type(e).__name__, str(e)[:120])
        swept = 0.0
        while True:
            # A bulk scan's status card, edited as the batch moves and once
            # when it ends: a failed edit costs the worker nothing.
            try:
                await _bulk_reports(client)
            except Exception as e:                           # noqa: BLE001
                print("[bulk scan report]", type(e).__name__, str(e)[:100])
            # The queue's scans read on the history ring (`background`), so
            # it is THAT ring's allowance that holds its Solana rows.
            held = ("solana",) if SO.helius_block("queue") else ()
            job = Q.claim_next(skip_chains=held)
            if not job:
                # In a thread: `finalize` reads every row of the job and its
                # walks (`job_status`), and this tick runs every 10s on the
                # loop the webhook and the alerts share.
                await asyncio.to_thread(Q.finalize)
                # A holder scan hung in THIS process past every deadline is
                # closed too (boot only catches the last process's), at most
                # every `_STALE_SWEEP_S`: one indexed read (`ix_drun_status`).
                if time.time() - swept >= _STALE_SWEEP_S:
                    swept = time.time()
                    await asyncio.to_thread(wallet_discovery.close_interrupted)
                await Q.wait(10)
                continue
            rescan = bool(job.get("job_id"))
            # A BULK row's mode (owner, 2026-10-17, bulk scan): "notable" is
            # the holders alone, "traders" the top-traders walk alone --
            # one at a time like every walk, so a walk already running sends
            # the row back to wait its turn (never an attempt). None = both.
            row_mode = (job.get("mode") or "both").lower()
            try:
                if row_mode == "traders":
                    got = await wallet_discovery.start_traders_scan(
                        job["chain"], job["token"],
                        source="DISCOVERY_TRADERS",
                        requested_by=job.get("requested_by"))
                    stt = str(got.get("state") or "").upper()
                    if stt == "BUSY":
                        Q.requeue_later(int(job["id"]), 60,
                                        "waiting for the walk running now")
                        await asyncio.sleep(Q.GAP_SECONDS)
                        continue
                    # `top_traders.begin`: OK (started, or a recent walk
                    # reused) / UNSUPPORTED (permanent) / UNAVAILABLE or
                    # FAILED (worth asking again, the queue's own backoff).
                    started = stt == "OK"
                    code = (SO.COMPLETE if started else SO.UNSUPPORTED_CHAIN
                            if stt == "UNSUPPORTED" else SO.PROVIDER_RATE_LIMITED)
                    Q.finish(int(job["id"]), run_id=got.get("run_id"),
                             outcome=SO.outcome(code, None if started
                                                else got.get("why")),
                             error=None if started else str(got.get("why")))
                    await asyncio.sleep(Q.GAP_SECONDS)
                    continue
                out = await wallet_discovery.run_pipeline(
                    job["chain"], job["token"], symbol=job.get("symbol"),
                    requested_by=job.get("requested_by"),
                    token_context=({"rescan_job": int(job["job_id"])}
                                   if rescan else None),
                    source=(wallet_discovery.RESCAN_SOURCE if rescan
                            else "QUEUE"),
                    mode=("notable" if row_mode == "notable" else "both"),
                    background=True)
                counts = out.get("counts") or {}
                # The reason travels onto the row. A queue entry that just
                # says FAILED sends somebody to the logs.
                Q.finish(int(job["id"]), run_id=out.get("run_id"),
                         outcome=out.get("outcome"),
                         error=(None if out.get("ok")
                                else str(out.get("error") or "failed")),
                         holders=counts.get("notable"),
                         holders_read=counts.get("holders_read"))
                if out.get("ok") and job.get("job_id"):
                    await _bulk_alpha_ping(client, int(job["job_id"]),
                                           out.get("run_id"))
            except asyncio.CancelledError:
                raise
            except Exception as e:                           # noqa: BLE001
                # The CLASSIFIED why, which is redacted: the raw text went on
                # the row and `job_status` serves it on the page, and a
                # provider URL in an exception's message carries its key.
                oc = SO.classify(e)
                Q.finish(int(job["id"]), outcome=oc, error=oc.get("why"))
            await asyncio.sleep(Q.GAP_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        print("[discovery queue worker]", type(e).__name__, str(e)[:120])


# ------------------------------------------------------------ operations --
#
# The supervision, routing and QA layer. Additive like every other package
# beside it: delete `ops/` and this file still boots, because each hook
# below is inside its own try and nothing above depends on any of them.


async def _ops_send(kind: str, address: str, text: str, meta: dict):
    """The ONE place a routed message leaves this process.

    Returns Telegram's message id, or None. None is a real answer and is
    treated as a failure by the caller. The retired deployment worker
    learned that the expensive way, counting a callback that returned
    nothing as a delivered card.
    """
    if kind == "DISCORD_CHANNEL":
        return None                  # the Discord mirror is not a sink yet
    # THE CLIENT FIRST. `tg(client, method, **payload)`: this called
    # `tg("sendMessage", ...)`, so "sendMessage" was taken as the client and
    # every routed alert raised TypeError before reaching Telegram -- 110
    # FAILED of 110 home-room sends in a day on .392, and no Telegram refusal
    # on /health because Telegram was never asked. The tests stubbed SENDER,
    # so this function had never run under one.
    # A card may carry buttons (the candidate card's "Track Wallet"); the
    # routed path used to drop them, so a delivered card could not be acted
    # on from the room it reached.
    extra = ({"reply_markup": meta["reply_markup"]}
             if (meta or {}).get("reply_markup") else {})
    # A card in a conversation already under way answers the one before it
    # (`delivery.reply_target`). Never at the cost of the card: a deleted
    # original sends it unthreaded rather than refused.
    if (meta or {}).get("reply_to"):
        try:
            extra.update(reply_to_message_id=int(meta["reply_to"]),
                         allow_sending_without_reply=True)
        except (TypeError, ValueError):
            pass
    got = await commands.tg(client, "sendMessage", chat_id=int(address),
                            text=text, parse_mode="HTML",
                            disable_web_page_preview=True, **extra)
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
    got = await commands.tg(client, "getMyCommands")   # client first, as above
    if isinstance(got, dict):
        return got.get("result") or []
    return got or []


def _ops_webhook_state():
    """How many addresses the webhook SHOULD carry, for verification.

    The same function `commands.sync_webhook` pushes from
    (`commands.main_webhook_addresses`: watched pools, plus the tracked
    wallets while their own webhook is not live) rather than a second idea
    of what belongs on the webhook. Two places deciding one fact will
    drift, and the drift here would be a resync that verified against the
    wrong list and reported a repair.
    """
    try:
        return {"addresses": len(commands.main_webhook_addresses())}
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
        agree on a spelling: `NANSEN_ENABLED` defaults to OFF and is
        enabled by "1", while others default to ON. A switch table here
        would have got one of them backwards and reported a worker as off
        on every deploy that never set it.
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

    specs = [
        ("followup_worker", "_worker", followup_worker, None, True),
        ("backfill_worker", "_backfill_worker", backfill_worker, None, False),
        ("candle_worker", "_candle_worker", candle_worker, None, False),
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

    The hook fires from inside `data.record.watch_alert`, which must not
    be slowed down or taken down by the notification layer. With no running loop -- a test, a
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

    One hook, at the ONE place the wallet path records the alert that
    already happened. It decides nothing: `ops/producers.py` translates a
    decision another layer made into a signal, and the routing layer
    decides who hears it. The scan-assessment hook went with the learning
    layer (docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md).

    Each hook is installed in its own try, so a layer that cannot be
    imported costs the others nothing -- the same rule the routers
    upstairs are mounted by.
    """
    from ops import producers as _prod

    def _try(what, fn):
        try:
            fn()
        except Exception as e:                               # noqa: BLE001
            print(f"[ops] {what} producer unavailable:",
                  type(e).__name__, str(e)[:120])

    def _carded(hit: dict) -> dict:
        # The rooms watching this token, which get the full card from their
        # own watch -- read here because app.py owns the watch loop and the
        # producer reads no watch state. Taken as the WHOLE set, not the
        # rooms sent so far: the hook fires after the first room's send,
        # before the rest of the loop has run.
        try:
            rooms = watch.chats_for(hit.get("mint") or "")
        except Exception:                                    # noqa: BLE001
            rooms = []
        return {**hit, "carded_rooms": rooms}

    def _wallet():
        datarecord.ON_ALERT = lambda hit, alert_id=None: _spawn(
            _prod.on_wallet_alert(_carded(hit), alert_id))

    def _helius_quota():
        # A Helius key's allowance flipping to used up and back
        # (`audit/helius_quota`, one event per flip, never per call). The
        # flip can happen on a worker THREAD's own loop (a backfill pass run
        # with asyncio.run), whose leftover tasks die with it -- so the
        # notice is handed to the loop this was installed on.
        from audit import helius_quota as HQ
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:                                 # a script
            loop = None

        def hand(coro) -> None:
            try:
                here = asyncio.get_running_loop()
            except RuntimeError:
                here = None
            if loop is None or here is loop:
                _spawn(coro)
            elif loop.is_running():
                asyncio.run_coroutine_threadsafe(coro, loop)
            else:
                coro.close()

        def on_flip(flip: dict) -> None:
            hand(_prod.on_helius_quota(flip))
            # The alert key working again re-syncs the webhooks at once: a
            # sync refused while it was exhausted is not retried by anything
            # else until the clock above, and the tracked wallets stream
            # through them.
            if (flip.get("state") == HQ.OK and flip.get("key") == HQ.ALERT
                    and client is not None):
                hand(commands.sync_webhook(client))
        HQ.ON_FLIP[:] = [on_flip]

    for what, fn in (("wallet", _wallet), ("helius quota", _helius_quota)):
        _try(what, fn)


def _install_helius_quota() -> None:
    """The Helius quota state across restarts (`audit/helius_quota`).

    Restored from `schema_meta` so a deploy during an exhaustion neither
    announces it again nor forgets it; the restored key is probed at its
    first use (one cheap call), which is also how a NEW key the owner set
    in Railway is recognised and the recovery announced. The writer is
    installed as ON_CHANGE. Never a key value -- the snapshot holds states.
    Additive: with `data/` unavailable the gate still works in memory."""
    try:
        from audit import helius_quota as HQ
        from data import engine as _eng
    except Exception as e:                                   # noqa: BLE001
        print("[boot] helius quota store unavailable:", type(e).__name__)
        return
    try:
        raw = _eng.scalar("SELECT value FROM schema_meta WHERE key=?",
                          (HQ.STORE_KEY,), default=None)
        got = HQ.restore(json.loads(raw) if raw else {})
        if got:
            print(f"[boot] Helius quota still exhausted on the "
                  f"{', '.join(got)} key(s); probing at the first call")
    except Exception as e:                                   # noqa: BLE001
        print("[boot] helius quota not restored:", type(e).__name__)

    def _save(snap: dict) -> None:
        try:
            _eng.execute(
                "INSERT INTO schema_meta(key, value, updated_at) "
                "VALUES(?,?,?) ON CONFLICT (key) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at",
                (HQ.STORE_KEY, json.dumps(snap), int(time.time())),
                write=True)
        except Exception:                                    # noqa: BLE001
            pass
    HQ.ON_CHANGE[:] = [_save]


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
        back = {k: q.get(k) for k in
                ("queue_depth", "waiting_by_tier", "scan_line",
                 "oldest_queued_s", "by_state", "run_p50_s", "run_p95_s",
                 "failure_rate_24h", "stale_running", "dormant",
                 "promising",
                 # The hour's capacity and the one-time EVM re-read
                 # (2026-10-25): metrics() had them, this list did not.
                 "pages_per_hour", "pages_last_hour", "queue_cap",
                 "evm_reread",
                 # The working history keys the allowance scales with.
                 "history_keys",
                 # What the enhanced parse was asked for and returned
                 # (.564): metrics() had it and this list did not, so
                 # /health said nothing for the figure .564 shipped to read.
                 "parse")}
        # The tracked wallets' newest-page refresh: its clock and its page
        # cost beside the hourly background allowance it is not counted in.
        back["tracked_refresh"] = wallet_backfill.tracked_refresh_health()
        return {"sources": rows, "backfill": back,
                "helius_quota": _helius_quota_health()}
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__,
                "helius_quota": _helius_quota_health()}


def _helius_quota_health() -> dict:
    """/health providers.helius_quota: {state OK|EXHAUSTED, since,
    next_probe_at, key "alert"|"backfill", env (a NAME), calls_skipped,
    why}. The account's allowance, apart from a 429 burst -- 2,748 refused
    calls in forty minutes once looked like ordinary rate limiting."""
    try:
        from audit import helius_quota as HQ
        return HQ.status()
    except Exception as e:                                   # noqa: BLE001
        return {"state": "UNKNOWN", "error": type(e).__name__}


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


def _build_status() -> dict | None:
    try:
        from dashboard import build_info
        return build_info.status(changelog.RELEASES[0]["version"]
                                 if changelog.RELEASES else None)
    except Exception:                                        # noqa: BLE001
        return None


@app.get("/health")
async def health():
    """Liveness plus a config audit -- booleans only, never values."""
    now = time.time()
    doc = _health_cache["doc"]
    if doc is not None and now - _health_cache["at"] < _HEALTH_TTL:
        return _with_loop(doc)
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
    return _with_loop(doc)


_THREAD_LIMITER = None


def _with_loop(doc: dict) -> dict:
    """The loop watchdog's stalls, read NOW (the rest of the doc is cached)."""
    try:
        import loop_watch
        doc.setdefault("state", {})["loop"] = loop_watch.status()
    except Exception:                                        # noqa: BLE001
        pass
    # The other half of a stall: WHO held the store lock the loop waited
    # on (`engine.lock_status`, memory only).
    try:
        from data import engine as _eng
        doc.setdefault("state", {})["store_lock"] = _eng.lock_status()
    except Exception:                                        # noqa: BLE001
        pass
    # The slowest dashboard routes (owner, 2026-10-28: a wallet page stuck
    # loading after every fix measured clean): route TEMPLATES and timings
    # only -- no address, no payload -- so a slow page is named here, where
    # it can be read without the admin token. Memory only.
    try:
        from dashboard.api import latency_snapshot
        doc.setdefault("state", {})["api_latency"] = latency_snapshot(top=10)
    except Exception:                                        # noqa: BLE001
        pass
    # Where slow wallet pages spent their time, step by step (no address).
    try:
        from services import wallet_terminal as _wt
        doc.setdefault("state", {})["wallet_docs_slow"] = list(_wt.SLOW_DOCS[:6])
    except Exception:                                        # noqa: BLE001
        pass
    try:
        if _THREAD_LIMITER is not None:
            st = _THREAD_LIMITER.statistics()
            doc.setdefault("state", {})["threadpool"] = {
                "size": int(_THREAD_LIMITER.total_tokens),
                "busy": int(st.borrowed_tokens), "waiting": int(st.tasks_waiting)}
    except Exception:                                        # noqa: BLE001
        pass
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
        # The served dashboard against the source deployed beside it, the
        # commit and the process start (`dashboard/build_info`): whether the
        # interface a person sees IS this release. Ids only, nothing secret.
        "build":       _build_status(),
        "lockdown":    access.lockdown_on(),
        # Cards Telegram refused (reason, method, length -- never the text).
        # A refused card is repaired and resent formatted, so this is how the
        # cause of a card that lost its formatting gets found.
        "telegram_refusals": list(getattr(commands, "TG_REFUSALS", []))[-5:],
        # False means Telegram only delivers commands addressed as
        # /cmd@thebot in groups -- privacy mode, fixed by making the bot an
        # admin of the group rather than by anything in here.
        "reads_groups": bool(getattr(config, "BOT_READS_ALL", False)),
        # The tracked wallets' own webhook (every transaction type; the key
        # keeps its old name): SYNCED / UNSUPPORTED (with Helius' redacted
        # words) / OFF / ERROR, its address count and last sync, its types,
        # what the main webhook was last told, and `tracked_wallets_on` --
        # which webhook carries them now. Never the key, never the URL
        # (`transfer_feed.state`).
        "transfers_webhook": _timed(_t, "transfers_webhook", _transfers_health),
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
        # db.py's own file, apart from the durable store: its size, the pages
        # `prune` emptied and whether they are being handed back.
        "legacy_db":   _timed(_t, "legacy_db", db.disk),
        # How far scoring every known wallet has got, and how fast history
        # is being read for the ones with nothing to judge yet.
        "wallet_scoring": _timed(_t, "wallet_scoring", _wallet_scoring),
        # The last winner excavation: winners looked at, buyers recorded,
        # candidates proposed, Helius calls spent, and how each one ended.
        "winner_excavation": _timed(_t, "winner_excavation",
                                    _winner_excavation),
        # ---- scantraders ---- /scan- and Discovery-requested top-30 walks:
        # waiting, walking, and when the last one finished. Counts only.
        "top_traders_queue": _timed(_t, "top_traders_queue",
                                    _top_traders_queue),

        # The good-wallet roster: how many are good, the day's changes, what
        # waits for the Home-group update and why, and the silent baseline.
        "wallet_roster": _timed(_t, "wallet_roster", _wallet_roster),
        # WHY the roster is the size it is: every stored verdict at the
        # first evidence rung replayed through the real rules -- the
        # funnel, each condition's failures, vetoes, history, dormancy and
        # the what-ifs -- as COUNTS (no address, no key). Measured in a
        # thread daily; "not measured yet in this process" before the first
        # pass, never zeros (`services/roster_funnel.py`).
        "roster_funnel": _timed(_t, "roster_funnel", _roster_funnel),
        # LINKED WALLETS under the funder rule (2026-10-14): the one-off
        # rebuild's operator groups and shared-funder links before / after,
        # and every classified funder by kind (WALLET / DISTRIBUTOR /
        # EXCHANGE / PROGRAM). Counts only -- never an address.
        "linked_funders": _timed(_t, "linked_funders", _linked_funders),
        # TOKENS FILED UNDER THE WRONG CHAIN (the owner, 2026-10-15: CUBE,
        # a Base token, listed as Solana AND Base). What the one-off boot
        # repair moved per table, the addresses it could not resolve from
        # stored evidence, and what any writer re-filed since boot (which
        # should stay empty). Counts only -- never an address or a key.
        "chain_repair": _timed(_t, "chain_repair", _chain_repair),
        # ROWS STORED FROM A MISREAD MARKET CAP ($Dacity, 2026-10-21: a
        # pump.fun child's cap stored as the token's, "3,919x"). What the
        # one-off boot repair re-marked per table. This process's counts
        # only -- no store read, never an address.
        "misread_repair": _timed(_t, "misread_repair", _misread_repair),
        "claude":      _timed(_t, "claude", _claude_health),
        "api":         _timed(_t, "api", _api_health),
        # v35 providers and the backfill queue. Configured-or-not and states
        # only: an env var NAME can appear here, a value never can.
        "providers":   _timed(_t, "providers", _provider_health),
        # Reported even when switched off: "off" and "on but finding
        # nothing" look identical from outside and are completely
        # different problems.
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

    # What became of every tracked buy (services/tracked_outcomes): the
    # last pass, entries followed, rows sampled, rung replies sent/failed,
    # the last error, and what its sampling may spend. Counts kept by the
    # pass itself -- no store read here.
    try:
        from services import tracked_outcomes as _outcomes
        state["tracked_outcomes"] = _timed(_t, "tracked_outcomes",
                                           _outcomes.health)
    except Exception as e:                                   # noqa: BLE001
        state["tracked_outcomes"] = {"error": f"{type(e).__name__}"}

    # Stored candles for wallets' positions: what the pass fetched, what it
    # may spend, and what is queued. Its own counters -- no store read.
    try:
        from services import token_candles as _candles
        state["token_candles"] = _timed(_t, "token_candles", _candles.health)
    except Exception as e:                                   # noqa: BLE001
        state["token_candles"] = {"error": f"{type(e).__name__}"}

    # Owner section 46: do wallet signals reach the home group, in ONE
    # sentence at the top of the document, and a refused id is LOUD. A typo
    # in TELEGRAM_CHAT_IDS used to vanish in `config._ids` and every alert
    # quietly went to the fallback group. Counts only, never an id.
    home = _timed(_t, "alerts_home", _alerts_home)
    errors = int(home.get("config_errors") or 0)
    if errors:
        missing.append(f"{errors} malformed id(s) in TELEGRAM_CHAT_IDS / "
                       f"TELEGRAM_ADMIN_IDS were ignored")
    if home.get("home_source") == "fallback":
        missing.append("home alerts go to the fallback group: "
                       "TELEGRAM_CHAT_IDS is empty or invalid")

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
            "alerts_home": home.get("sentence"), "config_errors": errors,
            "state": state, "config": cfg, "missing": missing}


def _transfers_health() -> dict:
    try:
        import transfer_feed
        out = transfer_feed.state()
    except Exception as e:                                   # noqa: BLE001
        return {"state": "ERROR", "why": type(e).__name__}
    # What the main webhook SHOULD carry now beside what it was last told
    # (`addresses`): a watch started without a sync showed only as silence
    # (the 2026-10-21 watchlist audit). In memory -- the registry and the
    # tracked lists, no store read, no Helius call. Its own guard: a failure
    # here says so in its own key and leaves the feed's state readable.
    try:
        out["main_webhook"] = {**(out.get("main_webhook") or {}),
                               **commands.main_webhook_expected()}
    except Exception as e:                                   # noqa: BLE001
        out["main_webhook"] = {**(out.get("main_webhook") or {}),
                               "expected_error": type(e).__name__}
    return out


def _alerts_home() -> dict:
    """`ops.worker.home_alerts`, wrapped: the newest layer must never break
    the one window into the bot, and its absence is said, not hidden."""
    try:
        from ops import worker as _ops
        return _ops.home_alerts() or {}
    except Exception as e:                                   # noqa: BLE001
        return {"sentence": f"UNKNOWN: {type(e).__name__}",
                "config_errors": config.config_errors()}


def _winner_excavation() -> dict:
    """The last excavation pass, from memory: no store read on /health."""
    try:
        from services import wallet_import as _wi
        last = _wi.last_pass() or {"looked": 0, "why": "no pass has run yet"}
        return {**last,
                # Today's growth from winners (UTC): SOLANA winners whose
                # launch walk ran (EVM's stored-trade reads beside them),
                # the traders each winner's newest walk recorded and queued
                # (`wallet_import.today_counts`) -- as the pass last read
                # it; before it ran, said, not zero.
                "today": last.get("today") or {
                    "winners_excavated": None,
                    "why": "counted by the excavation pass, which has not "
                           "run in this process yet -- not zero"},
                # The three-winner candidates: how many, how many wait for
                # a verdict, how many read MEASURED or better.
                "offers": _wi.last_offer_pass() or None,
                # The dashboard inbox, counted: candidates saved, and how
                # many were tracked or rejected. Nothing goes to Telegram.
                "inbox": (_wi.inbox("qualified", limit=1) or {}).get("counts")}
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _top_traders_queue() -> dict:
    """{queued, running, last_done_at} of the scan-requested walks."""
    try:
        from services import top_traders_queue as _ttq
        return _ttq.health() or {"queued": None, "running": None,
                                 "last_done_at": None}
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _wallet_roster() -> dict:
    """The good-wallet roster for /health. Counts only, stored reads."""
    try:
        from services import wallet_roster as _wr
        return _wr.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _roster_funnel() -> dict:
    """The roster funnel for /health: the last pass's counts, kept in
    memory by the thread that measured them (one indexed read before the
    first pass, for the previous process's result)."""
    try:
        from services import roster_funnel as _rf
        return _rf.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _chain_repair() -> dict:
    """The boot-time chain repair for /health: rows re-filed per table,
    addresses unresolved or ambiguous, and anything a writer re-filed since
    boot (`data/chain_repair.health`). Counts only -- never an address."""
    try:
        from data import chain_repair as _cr
        return _cr.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _misread_repair() -> dict:
    """The boot-time misread repair for /health (`data/misread_repair.
    health`): rows re-marked per table, from memory only."""
    try:
        from data import misread_repair as _mr
        return _mr.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _linked_funders() -> dict:
    """The funder-rule rebuild and the latest operator pass, for /health:
    counts only (`services/funder_rebuild.health`)."""
    try:
        from services import funder_rebuild as _fr
        return _fr.health()
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _wallet_scoring() -> dict:
    """Scoring progress for /health. Counts only, counted in a thread
    (`scoring_progress_cached`); MEASURING until the first count lands."""
    try:
        from services import wallet_evaluator
        return wallet_evaluator.scoring_progress_cached() or {
            "state": "MEASURING",
            "why": "counted in the background; not measured yet in this "
                   "process"}
    except Exception as e:                                   # noqa: BLE001
        return {"error": type(e).__name__}


def _claude_health() -> dict:
    """Booleans only. Whether a key exists, never what it is."""
    try:
        from ai import claude
        return claude.health()
    except Exception as e:
        return {"configured": False, "error": type(e).__name__}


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
