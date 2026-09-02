"""Telegram message formatting and delivery.

Formatting rules learned from live use:
  * Full addresses only. Telegram copies whatever is inside <code>, so a
    shortened address there copies the ellipsis, not the wallet.
  * Plain language over jargon -- "123 trades", not "123 closed".
  * Each address sits alone on its line so tapping it copies cleanly.
"""
import html, math, sys, time, httpx
from config import TELEGRAM_TOKEN, CHAT_IDS
import enrich, store

API = "https://api.telegram.org/bot{}/sendMessage"


def _safe_print(text: str) -> None:
    """Windows consoles are often cp1252; never let logging kill an alert."""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    safe = text.encode(enc, "replace").decode(enc, "replace")
    sys.stdout.write(safe + chr(10))
    sys.stdout.flush()


def _fmt_usd(v: float) -> str:
    """Memecoin prices run to 1e-9; never render them as '$0.'."""
    if not v:
        return "$0"
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M"
    if v >= 1_000:
        return f"${v / 1_000:.0f}K"
    if v >= 1:
        return f"${v:,.2f}".rstrip("0").rstrip(".")
    if v >= 0.01:
        return f"${v:.4f}".rstrip("0")
    dp = min(12, abs(int(math.floor(math.log10(v)))) + 3)
    return f"${v:.{dp}f}".rstrip("0")


def _ago(ts: int) -> str:
    m = max(0, int((time.time() - ts) / 60))
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m}m ago"
    return f"{m // 60}h{m % 60:02d}m ago"


def stats_line(w: dict) -> str:
    """Plain-language wallet summary. No unexplained shorthand."""
    bits = []
    pnl = w.get("realized_sol_pnl")
    if pnl is not None:
        bits.append(f"{pnl:+,.0f} SOL profit")
    wr = w.get("real_win_rate")
    if wr is not None:
        bits.append(f"{wr:.0f}% wins")
    cp = w.get("closed_positions")
    if cp is not None:
        bits.append(f"{cp} trades")
    return " · ".join(bits)


def _token_line(tok: dict) -> str:
    bits = []
    if tok.get("price_usd"):
        bits.append(_fmt_usd(tok["price_usd"]))
    if tok.get("mcap"):
        bits.append(f"MC {_fmt_usd(tok['mcap'])}")
    return " · ".join(bits)


async def send(client: httpx.AsyncClient, text: str, mint: str) -> bool:
    """Broadcast to every configured chat. True if at least one delivered."""
    left = store.muted()
    if left:
        print(f"[alert] muted {left}m, dropped")
        return False
    if not TELEGRAM_TOKEN or not CHAT_IDS:
        _safe_print("[alert] telegram not configured:" + chr(10) + text)
        return False
    kb = {"inline_keyboard": enrich.links(mint)}
    delivered = 0
    for chat_id in CHAT_IDS:
        try:
            r = await client.post(API.format(TELEGRAM_TOKEN), timeout=20, json={
                "chat_id": chat_id, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": True, "reply_markup": kb})
            if r.status_code == 200:
                delivered += 1
            else:
                print(f"[alert] chat {chat_id} -> {r.status_code} {r.text[:160]}")
        except Exception as e:
            print(f"[alert] chat {chat_id} exception", type(e).__name__, e)
    return delivered > 0


def single_buy(wallet: str, tok: dict, sol: float, usd: float) -> str:
    w = store.get(wallet) or {}
    sym = html.escape(tok["symbol"])
    tl = _token_line(tok)
    out = ["🟢 <b>A-TIER BUY</b>", "",
           f"<b>${sym}</b>" + (f"   {tl}" if tl else ""),
           f"Bought <b>{sol:.2f} SOL</b>  ({_fmt_usd(usd)})",
           "", "<b>WALLET</b>", f"<code>{wallet}</code>"]
    st = stats_line(w)
    if st:
        out.append(st)
    out += ["", "<b>TOKEN</b>", f"<code>{tok['mint']}</code>"]
    return "\n".join(out)


def single_sell(wallet: str, tok: dict, sol: float, usd: float) -> str:
    return (single_buy(wallet, tok, sol, usd)
            .replace("🟢 <b>A-TIER BUY</b>", "🔴 <b>A-TIER SELL</b>")
            .replace("Bought", "Sold"))


def cluster(members: list[dict], tok: dict, sol_px: float,
            escalated: bool = False) -> str:
    sym = html.escape(tok["symbol"])
    n = len(members)
    total = sum(m["sol"] for m in members)
    span = max(1, int((time.time() - min(m["ts"] for m in members)) / 60))
    tiers = "".join(sorted((store.get(m["wallet"]) or {}).get("tier", "?")
                           for m in members))
    head = "🔥🔥 <b>CONVICTION ESCALATED</b>" if escalated else "🔥 <b>CONVICTION</b>"
    tl = _token_line(tok)
    out = [f"{head}  ·  <b>{n} wallets</b>", "",
           f"<b>${sym}</b>" + (f"   {tl}" if tl else ""),
           f"Total <b>{total:.2f} SOL</b>  ({_fmt_usd(total * sol_px)})  "
           f"in {span}m  ·  tiers {tiers}",
           "", f"<b>BUYERS</b>"]
    for m in members[:6]:
        w = store.get(m["wallet"]) or {}
        out += ["",
                f"{w.get('tier', '?')}-tier · <b>{m['sol']:.2f} SOL</b> "
                f"({_fmt_usd(m['sol'] * sol_px)}) · {_ago(m['ts'])}",
                f"<code>{m['wallet']}</code>"]
    if n > 6:
        out += ["", f"…and {n - 6} more"]
    out += ["", "<b>TOKEN</b>", f"<code>{tok['mint']}</code>"]
    return "\n".join(out)
