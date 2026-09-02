"""Configuration, loaded from environment. Never hardcode secrets."""
import os, json, pathlib
from dotenv import load_dotenv

load_dotenv()
ROOT = pathlib.Path(__file__).parent

def _f(k, d): return float(os.getenv(k, d))
def _i(k, d): return int(os.getenv(k, d))

HELIUS_KEY      = os.getenv("HELIUS_API_KEY", "")
TELEGRAM_TOKEN  = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT   = os.getenv("TELEGRAM_CHAT_ID", "")
WEBHOOK_SECRET  = os.getenv("WEBHOOK_AUTH", "")      # shared secret Helius sends back
PUBLIC_URL      = os.getenv("PUBLIC_URL", "").rstrip("/")

# --- alert policy -----------------------------------------------------------
# A-tier: every buy at or above this size. Tuned from history: 1.0 SOL keeps
# 56% of A-tier buys (~183 alerts/day); raise to 2.0 for ~103/day.
MIN_BUY_SOL       = _f("MIN_BUY_SOL", 1.0)
ALERT_A_SELLS     = os.getenv("ALERT_A_SELLS", "false").lower() == "true"
MIN_SELL_SOL      = _f("MIN_SELL_SOL", 2.0)

# B-tier only surfaces via clustering.
CLUSTER_WINDOW_MIN = _i("CLUSTER_WINDOW_MIN", 30)   # look-back for conviction
CLUSTER_MIN_WALLETS = _i("CLUSTER_MIN_WALLETS", 2)  # distinct wallets to fire
CLUSTER_MIN_SOL    = _f("CLUSTER_MIN_SOL", 0.25)    # ignore dust in clusters

# Stop the same token spamming as wallets pile in.
TOKEN_COOLDOWN_MIN = _i("TOKEN_COOLDOWN_MIN", 45)
# A cluster that grows to this many wallets re-alerts once, ignoring cooldown.
CLUSTER_ESCALATE_AT = _i("CLUSTER_ESCALATE_AT", 4)

DB_PATH = os.getenv("DB_PATH", str(ROOT / "raytrack.db"))

# Quote/base currencies -- these are the other side of a trade, never the signal.
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",   # wSOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
    "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4",  # JLP
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So",   # mSOL
    "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn",  # jitoSOL
    "7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs",  # ETH (wormhole)
}

def load_wallets():
    """address -> {tier, rank, stats...}"""
    with open(ROOT / "wallets.json", encoding="utf8") as fh:
        return {w["address"]: w for w in json.load(fh)}

WALLETS = load_wallets()
A_TIER = {a for a, w in WALLETS.items() if w["tier"] == "A"}
B_TIER = {a for a, w in WALLETS.items() if w["tier"] == "B"}

def short(addr: str, n: int = 4) -> str:
    return f"{addr[:n]}…{addr[-n:]}"
