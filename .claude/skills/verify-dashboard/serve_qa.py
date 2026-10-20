"""Serve the real app against a throwaway store, with every provider stubbed.

Local QA only. Nothing here reaches a network. The provider keys are
removed, and the boot tasks and both workers are replaced before the app
starts, so opening the dashboard costs no provider call at all. The admin
token is a local QA value and never production's.

    python .claude/skills/verify-dashboard/serve_qa.py --seed <seed.py> [--port 8105] [--keep]

The seed script runs after the store is reset and before the app is imported.
It should write through the real paths (`data.record`, `data.repo`,
`data.deploy_store`) so the page is tested against what the bot writes.
"""
import argparse
import asyncio
import os
import runpy
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
QA_TOKEN = "qa-local-only"

# The preview runner starts this from .claude/launch.json with fixed
# arguments, so the seed also has a default location. Write the seed there
# and no config needs editing per run.
DEFAULT_SEED = os.path.join(tempfile.gettempdir(), "raytrack-qa-seed.py")

ap = argparse.ArgumentParser()
ap.add_argument("--seed", default=os.environ.get("QA_SEED") or (
    DEFAULT_SEED if os.path.exists(DEFAULT_SEED) else None),
    help="a script that writes rows into the fresh store")
ap.add_argument("--port", type=int, default=8105)
ap.add_argument("--db", default=os.path.join(tempfile.gettempdir(), "raytrack-qa.db"))
ap.add_argument("--keep", action="store_true", help="reuse the existing QA store")
opts = ap.parse_args()

sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["DATA_DB_PATH"] = opts.db
os.environ["ADMIN_API_TOKEN"] = QA_TOKEN
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["TELEGRAM_BOT_TOKEN"] = ""
# KEYLESS FOR REAL (the 2026-10-14 perf audit): popping the keys was undone
# by `config.py`'s load_dotenv(), which found the main checkout's .env (it
# searches upward, from a worktree too) and put the real Helius / GMGN keys
# back -- a QA checkup spent real Helius credits. Two locks: load_dotenv is
# a no-op here, and every provider key is set EMPTY (load_dotenv never
# overrides a variable that exists; '' reads as "not set" everywhere).
import dotenv                                                   # noqa: E402
dotenv.load_dotenv = lambda *a, **k: False
PROVIDER_KEYS = (
    "HELIUS_API_KEY", "HELIUS_BACKFILL_API_KEY", "HELIUS_WEBHOOK_SECRET",
    "GMGN_API_KEY", "ZERION_API_KEY", "ALCHEMY_API_KEY", "ETHERSCAN_API_KEY",
    "BSCSCAN_API_KEY", "BLOCKSCOUT_API_KEY", "SOLSCAN_API_KEY",
    "SOLANAFM_API_KEY", "COINGECKO_API_KEY", "NANSEN_API_KEY", "HELIUS_API_KEYS",
    "GOPLUS_APP_KEY", "GOPLUS_APP_SECRET", "ANTHROPIC_API_KEY",
    "DISCORD_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "WEBHOOK_SECRET")
for key in PROVIDER_KEYS:
    os.environ[key] = ""
os.environ.pop("DATABASE_URL", None)

if not opts.keep:
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(opts.db + suffix):
            os.remove(opts.db + suffix)

from data import store as ds                                    # noqa: E402
ds.reset_for_tests(opts.db)
if opts.seed:
    runpy.run_path(opts.seed, run_name="__seed__")

import app                                                      # noqa: E402

# Refuse to serve if anything put a key back (presence only, never the value).
_leaked = [k for k in PROVIDER_KEYS if os.environ.get(k)]
if _leaked:
    raise SystemExit(f"[qa] refusing to start: provider keys present {_leaked}")


async def _idle(*_a, **_k):
    while True:
        await asyncio.sleep(3600)


async def _nothing():
    return None


app.followup_worker = _idle
app.backfill_worker = _idle
# The stored-candle pass calls GeckoTerminal (keyless, so removing the keys
# does not stop it): a QA page must leave its windows queued, never fetched.
app.candle_worker = _idle
# The operations loop too. It is harmless with OPS_ENABLED unset, but a QA
# seed switches it ON so the new pages have something to show -- and a
# supervisor writing incidents underneath a page being read makes every
# assertion about that page a race.
app.ops_worker = _idle
for name in ("_publish_commands", "_sync_webhook_on_boot", "_learn_own_name",
             "_register_telegram_webhook", "_announce_release", "_warm_chart",
             "_explain_addressing", "_recover_scans"):
    if hasattr(app, name):
        setattr(app, name, _nothing)

if __name__ == "__main__":
    import uvicorn
    print("[qa] store %s  token %s  http://127.0.0.1:%d/admin"
          % (opts.db, QA_TOKEN, opts.port), flush=True)
    uvicorn.run(app.app, host="127.0.0.1", port=opts.port, log_level="warning")
