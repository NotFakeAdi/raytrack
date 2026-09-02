"""Telegram message formatting and delivery."""
import html, sys, time, httpx
from config import TELEGRAM_TOKEN, CHAT_IDS, short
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
    if not v:            return "$0"
    if v >= 1_000_000:   return f"${v/1_000_000:.1f}M"
    if v >= 1_000:       return f"${v/1_000:.0f}K"
    if v >= 1:           return f"${v:,.2f}".rstrip("0").rstrip(".")
    if v >= 0.01:        return f"${v:.4f}".rstrip("0")
    # sub-cent: keep 3 significant figures wherever the leading digit lands
    import math
    dp = min(12, abs(int(math.floor(math.log10(v)))) + 3)
    return f"${v:.{dp}f}".rstrip("0")

def _ago(ts: int) -> str:
    m = max(0, int((time.time() - ts) / 60))
    return "now" if m < 1 else f"{m}m ago"

def _wline(addr: str, sol: float | None = None, ts: int | None = None) -> str:
    w = store.get(addr) or {}
    bits = [f"<code>{short(addr, 5)}</code>", f"<b>{w.get('tier','?')}</b>"]
    if sol is not None: bits.append(f"{sol:.2f} SOL")
    if ts is not None:  bits.append(_ago(ts))
    return "  " + " · ".join(bits)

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
    head = f"🟢 <b>A-TIER BUY</b> · <b>${sym}</b>"
    body = [
        head, "",
        f"<code>{short(wallet,5)}</code> bought <b>{sol:.2f} SOL</b> ({_fmt_usd(usd)})",
        "",
        f"Wallet: <b>+{w.get('realized_sol_pnl',0):.0f} SOL</b> realized · "
        f"{w.get('real_win_rate') or 0:.0f}% WR · {w.get('closed_positions',0)} closed",
    ]
    if tok.get("mcap"):
        body.append(f"Token:  MC {_fmt_usd(tok['mcap'])} · {_fmt_usd(tok['price_usd'])}")
    body += ["", f"<code>{tok['mint']}</code>"]
    return "\n".join(body)

def cluster(members: list[dict], tok: dict, sol_px: float, escalated: bool = False) -> str:
    sym = html.escape(tok["symbol"])
    n = len(members)
    total = sum(m["sol"] for m in members)
    span = max(1, int((time.time() - min(m["ts"] for m in members)) / 60))
    tiers = "".join(sorted((store.get(m["wallet"]) or {}).get("tier", "?") for m in members))
    head = "🔥🔥 <b>CONVICTION ESCALATED</b>" if escalated else "🔥 <b>CONVICTION</b>"
    out = [f"{head} · <b>{n} wallets</b> · <b>${sym}</b>", ""]
    out += [_wline(m["wallet"], m["sol"], m["ts"]) for m in members[:8]]
    if n > 8: out.append(f"  …and {n-8} more")
    out += ["", f"Total <b>{total:.2f} SOL</b> ({_fmt_usd(total*sol_px)}) in {span}m · tiers {tiers}"]
    if tok.get("mcap"):
        out.append(f"MC {_fmt_usd(tok['mcap'])} · {_fmt_usd(tok['price_usd'])}")
    out += ["", f"<code>{tok['mint']}</code>"]
    return "\n".join(out)
