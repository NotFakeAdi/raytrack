"""Weekly re-triage: re-run the same on-chain grading over the full universe,
rewrite wallets.json, refresh the Helius webhook, and Telegram a diff.

    python rescore.py            # score + write + notify
    python rescore.py --dry-run  # score + report, change nothing
"""
import json, sys, time, pathlib, collections, subprocess
import httpx
from config import HELIUS_KEY, TELEGRAM_TOKEN, CHAT_IDS, QUOTE_MINTS, WALLETS_FILE

ROOT = pathlib.Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Content-Type": "application/json"}
RPC = f"https://mainnet.helius-rpc.com/?api-key={HELIUS_KEY}"
TXURL = "https://api.helius.xyz/v0/addresses/{}/transactions?api-key=" + HELIUS_KEY
NOW = time.time()
MAX_TX, MAX_AGE = 500, 60 * 86400

# Thresholds mirror the original triage.
DORMANT_DAYS, MIN_SOL = 30, 0.005
AIRDROP_MAX, A_MIN_CLOSED, A_MIN_WR = 0.20, 10, 30.0
B_MIN_CLOSED, HFT_SWAPS_DAY = 5, 50.0
EXCHANGE_USD, POT_EXCHANGE_USD = 10_000_000, 5_000_000


def get(c, url, tries=8):
    d = 0.5
    for _ in range(tries):
        try:
            r = c.get(url, timeout=60)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(d); d = min(d * 2, 30); continue
            return r.json()
        except Exception:
            time.sleep(d); d = min(d * 2, 30)
    raise RuntimeError("exhausted")


def post(c, payload, tries=8):
    d = 0.5
    for _ in range(tries):
        try:
            r = c.post(RPC, json=payload, timeout=90)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(d); d = min(d * 2, 30); continue
            return r.json()
        except Exception:
            time.sleep(d); d = min(d * 2, 30)
    raise RuntimeError("exhausted")


def history(c, a):
    txs, before = [], None
    while len(txs) < MAX_TX:
        u = TXURL.format(a) + "&limit=100" + (f"&before={before}" if before else "")
        b = get(c, u)
        if not isinstance(b, list) or not b:
            break
        txs.extend(b)
        before = b[-1]["signature"]
        if b[-1].get("timestamp", 0) < NOW - MAX_AGE or len(b) < 100:
            break
    return txs


def score(a, txs, portfolio_usd, sol_balance):
    """Same rules as the original triage, recomputed from fresh history."""
    e = {"address": a, "portfolio_usd": portfolio_usd, "sol_balance": sol_balance}
    if not txs:
        return {**e, "grade": "ELIMINATE", "reason": "no_activity"}

    ts = [t.get("timestamp") for t in txs if t.get("timestamp")]
    days = (NOW - max(ts)) / 86400 if ts else 999
    e["days_since_last"] = round(days, 1)

    pos = collections.defaultdict(lambda: {"buy": 0.0, "sell": 0.0, "b": 0.0, "s": 0.0})
    swap_nbc = 0.0
    nswap = 0
    for t in txs:
        if t.get("transactionError"):
            continue
        if t.get("type") != "SWAP":
            continue
        nbc = sum((x.get("nativeBalanceChange") or 0)
                  for x in (t.get("accountData") or []) if x.get("account") == a) / 1e9
        nswap += 1
        swap_nbc += nbc
        for x in t.get("tokenTransfers") or []:
            m = x.get("mint")
            if not m or m in QUOTE_MINTS:
                continue
            amt = float(x.get("tokenAmount") or 0)
            if amt <= 0:
                continue
            p = pos[m]
            if x.get("toUserAccount") == a:
                p["b"] += amt
                if nbc < 0:
                    p["buy"] += -nbc
            elif x.get("fromUserAccount") == a:
                p["s"] += amt
                if nbc > 0:
                    p["sell"] += nbc

    closed, wins, air_sol, tot_sell = [], 0, 0.0, 0.0
    for p in pos.values():
        tot_sell += p["sell"]
        if p["s"] > 0 and p["b"] <= 0:
            air_sol += p["sell"]
            continue
        if p["b"] > 0 and p["s"] >= 0.90 * p["b"]:
            pnl = p["sell"] - p["buy"]
            closed.append(pnl)
            wins += pnl > 0

    span = (max(ts) - min(ts)) / 86400 if len(ts) > 1 else 1
    e.update(realized_sol_pnl=round(swap_nbc, 4), swaps=nswap,
             closed_positions=len(closed),
             real_win_rate=round(100 * wins / len(closed), 1) if closed else None,
             airdrop_share=round(air_sol / tot_sell, 3) if tot_sell > 0 else 0.0,
             swaps_per_day=round(nswap / span, 2) if span > 0.5 else float(nswap))

    if portfolio_usd and portfolio_usd >= EXCHANGE_USD:
        return {**e, "grade": "EXCHANGE", "reason": f"portfolio ${portfolio_usd:,.0f}"}
    if portfolio_usd and portfolio_usd >= POT_EXCHANGE_USD:
        return {**e, "grade": "POTENTIAL_EXCHANGE", "reason": f"portfolio ${portfolio_usd:,.0f}"}
    if days > DORMANT_DAYS:
        return {**e, "grade": "ELIMINATE", "reason": f"dormant_{int(days)}d"}
    if nswap == 0:
        return {**e, "grade": "ELIMINATE", "reason": "no_swaps"}
    if e["airdrop_share"] > 0.5:
        return {**e, "grade": "ELIMINATE",
                "reason": f"airdrop_dump_{int(e['airdrop_share'] * 100)}pct"}
    if e["realized_sol_pnl"] < 0:
        return {**e, "grade": "ELIMINATE", "reason": f"losing_{e['realized_sol_pnl']:.1f}_SOL"}
    if sol_balance is not None and sol_balance < MIN_SOL:
        return {**e, "grade": "ELIMINATE", "reason": "drained"}
    if e["swaps_per_day"] >= HFT_SWAPS_DAY:
        return {**e, "grade": "BOT/HFT", "reason": f"{e['swaps_per_day']:.0f}_swaps_day"}
    if (days <= 7 and e["closed_positions"] >= A_MIN_CLOSED
            and (e["real_win_rate"] or 0) >= A_MIN_WR
            and e["airdrop_share"] <= AIRDROP_MAX):
        return {**e, "grade": "A-PRIME", "reason": "active_profitable_consistent"}
    if days <= 15 and e["closed_positions"] >= B_MIN_CLOSED:
        return {**e, "grade": "B-SOLID", "reason": "profitable_active"}
    return {**e, "grade": "ELIMINATE", "reason": "insufficient_track_record"}


def value(c, a):
    """(portfolio_usd, sol_balance) -- best effort."""
    try:
        r = post(c, {"jsonrpc": "2.0", "id": "1", "method": "getAssetsByOwner",
                     "params": {"ownerAddress": a, "page": 1, "limit": 1000,
                                "displayOptions": {"showFungible": True,
                                                   "showNativeBalance": True}}})
        res = r.get("result") or {}
        nb = res.get("nativeBalance") or {}
        tok = sum(((i.get("token_info") or {}).get("price_info") or {}).get("total_price") or 0
                  for i in (res.get("items") or []))
        return (nb.get("total_price") or 0) + tok, (nb.get("lamports") or 0) / 1e9
    except Exception:
        return None, None


def notify(text):
    """Report to every configured chat."""
    if not (TELEGRAM_TOKEN and CHAT_IDS):
        print(text)
        return
    for chat_id in CHAT_IDS:
        try:
            httpx.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                       timeout=20,
                       json={"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                             "disable_web_page_preview": True})
        except Exception as ex:
            print(f"notify {chat_id} failed:", ex)


def main():
    dry = "--dry-run" in sys.argv
    universe = json.load(open(ROOT / "universe.json", encoding="utf8"))
    old = {w["address"]: w for w in json.load(open(WALLETS_FILE, encoding="utf8"))}
    print(f"re-scoring {len(universe)} wallets...")

    graded = []
    with httpx.Client(headers=UA, timeout=90) as c:
        for i, a in enumerate(universe, 1):
            try:
                txs = history(c, a)
                pusd, sol = value(c, a)
                graded.append(score(a, txs, pusd, sol))
            except Exception as ex:
                print(f"  [skip] {a[:8]} {type(ex).__name__}")
            if i % 100 == 0:
                print(f"  {i}/{len(universe)}")

    keep = [e for e in graded if e["grade"] in ("A-PRIME", "B-SOLID")]
    new = {e["address"]: e for e in keep}
    added = [a for a in new if a not in old]
    dropped = [a for a in old if a not in new]

    n_a = sum(1 for e in keep if e["grade"] == "A-PRIME")
    n_b = len(keep) - n_a
    lines = ["\U0001F4CA <b>Weekly re-score</b>", "",
             f"Tracking <b>{len(new)}</b> (was {len(old)})",
             f"  A-tier {n_a} · B-tier {n_b}", "",
             f"➕ added {len(added)}   ➖ dropped {len(dropped)}"]
    if dropped:
        lines += ["", "<b>Dropped</b>"]
        for a in dropped[:10]:
            g = next((e for e in graded if e["address"] == a), {})
            lines.append(f"  <code>{a[:6]}...</code> {g.get('reason', '?')}")
        if len(dropped) > 10:
            lines.append(f"  ...and {len(dropped) - 10} more")
    if added:
        lines += ["", "<b>Added</b>"]
        for a in added[:10]:
            lines.append(f"  <code>{a[:6]}...</code> {new[a]['grade']} "
                         f"+{new[a]['realized_sol_pnl']:.0f} SOL")
        if len(added) > 10:
            lines.append(f"  ...and {len(added) - 10} more")
    report = "\n".join(lines)

    if dry:
        plain = (report.replace("<b>", "").replace("</b>", "")
                       .replace("<code>", "").replace("</code>", ""))
        print(plain)
        print("\n[dry-run] wallets.json unchanged")
        print("grades:", dict(collections.Counter(e["grade"] for e in graded)))
        return

    out = [{"address": e["address"],
            "tier": "A" if e["grade"] == "A-PRIME" else "B",
            "rank": None,
            "realized_sol_pnl": e["realized_sol_pnl"],
            "real_win_rate": e["real_win_rate"],
            "closed_positions": e["closed_positions"],
            "swaps_per_day": e["swaps_per_day"],
            "sol_balance": e.get("sol_balance"),
            "airdrop_share": e["airdrop_share"],
            "days_since_last": e["days_since_last"]} for e in keep]
    out.sort(key=lambda x: (x["tier"], -(x["realized_sol_pnl"] or 0)))
    tmp = WALLETS_FILE.with_suffix(".tmp")
    json.dump(out, open(tmp, "w", encoding="utf8"), indent=1)
    tmp.replace(WALLETS_FILE)                       # atomic swap
    json.dump(graded, open(WALLETS_FILE.parent / "last_rescore.json", "w",
                           encoding="utf8"), indent=1)
    print(f"wrote {WALLETS_FILE} ({len(out)})")
    try:
        import store
        store.reload()                              # drop the in-process cache
    except Exception:
        pass

    # The webhook is NOT re-registered here (.191). It used to shell out to
    # register_webhook.py, which set the Helius webhook to this registry --
    # and the webhook set is `personal.tracked_addresses() | watch.pools()`
    # (commands.sync_webhook), so that overwrote every watched pool until the
    # bot next synced. The bot syncs it on boot and on every change.
    notify(report)


if __name__ == "__main__":
    main()
