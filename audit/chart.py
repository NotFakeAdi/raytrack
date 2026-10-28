"""A candlestick image for the quote card.

The bots everybody already reads put a chart at the top of the card, and the
reason is not decoration: a number says where a token is and a chart says what
it has been doing, and the second question is usually the real one.

Drawn here rather than linked out to, because a link is a tab and a tab is a
decision. Candles come from GeckoTerminal, free and keyless -- the same source
the scanner already prices entries from, so the picture and the entry prices
agree with each other, which they would not if this pulled from somewhere else.

Never raises. A token with no pool, a pool with no candles, a rate limit, a
render that fails: all of them return None and the card goes out as text, which
is what it was before this existed.
"""
import asyncio
import io
import os
import tempfile
import time

import httpx

from . import gecko as _gecko

# Matplotlib writes a font cache on first use and warns loudly if it cannot.
os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(), "mpl"))

# Every chain GeckoTerminal indexes (`chains.Chain.gecko`), not Solana alone:
# the /scan card carries a chart on the EVM chains too (.184).
#
# A PATH, not a URL (2026-10-21): `audit/gecko.get` asks the public host,
# and CoinGecko onchain with the owner's keys when it answers 429.
GT = "/networks"
TIMEOUT = 8.0
CANDLES = 120          # a readable number of candles at any width


def _step(age_seconds):
    """How long a candle should be, given how long the token has existed.

    A token minted this morning wants minutes; a year-old one wants days.
    Chosen so the chart covers a useful window rather than the token's whole
    life -- what happened recently is the question being asked.
    """
    a = age_seconds or 0
    if a < 6 * 3600:
        return "minute", 1, "1m"
    if a < 2 * 86400:
        return "minute", 15, "15m"
    if a < 14 * 86400:
        return "hour", 1, "1h"
    if a < 120 * 86400:
        return "hour", 4, "4h"
    return "day", 1, "1d"


async def candles(client: httpx.AsyncClient, pool: str, age,
                  network: str = "solana") -> tuple[list, str]:
    """Up to CANDLES full OHLCV rows, oldest first."""
    tf, aggregate, label = _step(age)
    try:
        r, _src = await _gecko.get(
            client, f"{GT}/{network}/pools/{pool}/ohlcv/{tf}",
            params={"aggregate": aggregate, "limit": CANDLES,
                    "currency": "usd"},
            headers={"accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code != 200:
            return [], label
        rows = (((r.json() or {}).get("data") or {})
                .get("attributes") or {}).get("ohlcv_list") or []
    except Exception:
        return [], label

    out = []
    for c in rows:
        try:
            ts, o, hi, lo, cl = (int(c[0]), float(c[1]), float(c[2]),
                                 float(c[3]), float(c[4]))
            vol = float(c[5] or 0) if len(c) > 5 else 0.0
        except (TypeError, ValueError, IndexError):
            continue
        if o > 0 and cl > 0 and hi > 0 and lo > 0:
            out.append((ts, o, hi, lo, cl, vol))
    out.sort()
    return out, label


async def top_pool(client: httpx.AsyncClient, mint: str,
                   network: str = "solana") -> str | None:
    """The token's deepest pool, asked of GeckoTerminal directly.

    Needed when the market data came from Jupiter, whose firstPool id for a
    launchpad token is the mint address rather than a pool -- so the candle
    request 404s and a brand new token, the kind most likely to be pasted, gets
    no chart at all.
    """
    got = await pools(client, mint, network)
    return got[0]["address"] if got else None


async def pools(client: httpx.AsyncClient, mint: str,
                network: str = "solana", *,
                attempts: list | None = None) -> list | None:
    """The token's pools, deepest first: [{address, liq_usd, created_ts}].

    [] when the index answered and lists none (a finding), None when it
    refused or the call failed (not one) -- the stored-candle pass records
    the first and retries the second. `top_pool` is the first of these.
    `attempts` gets one entry per HTTP request (`gecko.get`), so a budget
    counts a CoinGecko fallback call as the call it is.
    """
    try:
        r, _src = await _gecko.get(
            client, f"{GT}/{network}/tokens/{mint}/pools", attempts=attempts,
            params={"page": 1},
            headers={"accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code == 404:
            return []
        if r.status_code != 200:
            return None
        rows = (r.json() or {}).get("data") or []
    except Exception:
        return None
    out = []
    for row in rows:
        attrs = row.get("attributes") or {}
        if not attrs.get("address"):
            continue
        try:
            liq = float(attrs.get("reserve_in_usd") or 0)
        except (TypeError, ValueError):
            liq = 0.0
        created = None
        try:
            from datetime import datetime
            raw = attrs.get("pool_created_at")
            if raw:
                created = int(datetime.fromisoformat(
                    str(raw).replace("Z", "+00:00")).timestamp())
        except (TypeError, ValueError):
            created = None
        out.append({"address": attrs["address"], "liq_usd": liq,
                    "created_ts": created})
    # Stable on ties, deepest first -- the order `top_pool` always picked.
    out.sort(key=lambda p: -p["liq_usd"])
    return out


def _compact(v, _=None) -> str:
    v = abs(v)
    if v >= 1e9:
        return f"{v / 1e9:.1f}B"
    if v >= 1e6:
        return f"{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{v / 1e3:.0f}K"
    return f"{v:.4g}"


def _draw(rows: list, symbol: str, label: str, supply, stamp: str | None = None):
    """Candles and volume, on the dark ground the chat is already using.

    Priced in market cap rather than dollars per token wherever the float is
    known: nobody reads "$0.000153", and every conversation about one of these
    is in market cap anyway.
    """
    import datetime as dt

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    scale = supply if supply else 1.0
    times = [dt.datetime.fromtimestamp(r[0], dt.timezone.utc) for r in rows]
    o = [r[1] * scale for r in rows]
    hi = [r[2] * scale for r in rows]
    lo = [r[3] * scale for r in rows]
    cl = [r[4] * scale for r in rows]
    vol = [r[5] for r in rows]

    BG, GRID, UP, DOWN, TEXT = "#0e1621", "#1b2733", "#26a69a", "#ef5350", "#8fa6bb"

    fig, (ax, axv) = plt.subplots(
        2, 1, figsize=(9, 4.8), dpi=110, sharex=True,
        gridspec_kw={"height_ratios": [4, 1], "hspace": 0.06})
    fig.patch.set_facecolor(BG)

    # Candle width as a share of the gap between candles, so thirty candles and
    # a hundred and twenty both look like candles rather than blocks or hairs.
    span = (times[-1] - times[0]).total_seconds() if len(times) > 1 else 60
    width = (span / max(1, len(times))) / 86400 * 0.7

    for i, t in enumerate(times):
        colour = UP if cl[i] >= o[i] else DOWN
        ax.vlines(t, lo[i], hi[i], color=colour, linewidth=0.8)
        # A doji has no body to draw, so it gets a line thick enough to see.
        body = abs(cl[i] - o[i]) or (hi[i] - lo[i]) * 0.02 or hi[i] * 1e-4
        ax.bar(t, body, bottom=min(o[i], cl[i]), width=width,
               color=colour, edgecolor=colour, linewidth=0)
        axv.bar(t, vol[i], width=width, color=colour, alpha=0.55, linewidth=0)

    for a in (ax, axv):
        a.set_facecolor(BG)
        a.grid(True, color=GRID, linewidth=0.6)
        a.tick_params(colors=TEXT, labelsize=8)
        for s in a.spines.values():
            s.set_color(GRID)
        a.yaxis.tick_right()
        a.yaxis.set_label_position("right")
        a.yaxis.set_major_formatter(FuncFormatter(_compact))

    # The last price, called out. On a chart read in two seconds it is the only
    # level anybody looks for.
    last, first = cl[-1], o[0]
    move = (last - first) / first * 100 if first else 0.0
    line = UP if move >= 0 else DOWN
    ax.axhline(last, color=line, linewidth=0.7, linestyle="--", alpha=0.7)
    ax.annotate(_compact(last), xy=(1, last), xycoords=("axes fraction", "data"),
                xytext=(5, 0), textcoords="offset points", color=BG, fontsize=8.5,
                va="center", fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.28", fc=line, ec="none"))

    what = "market cap" if supply else "price"
    # `stamp` says WHEN the picture was taken: a /scan card's chart is the
    # market at the scan, and without the time a card read tomorrow would pass
    # yesterday's candles off as now.
    ax.set_title(f"{symbol}  ·  {label}  ·  {what}  ·  {move:+.1f}% over the window"
                 + (f"  ·  {stamp}" if stamp else ""),
                 color=TEXT, fontsize=10, loc="left", pad=8)
    ax.text(0.5, 0.5, "@phookabot", transform=ax.transAxes, color=TEXT,
            fontsize=22, alpha=0.07, ha="center", va="center")

    # Let matplotlib choose how many dates fit rather than stamping one under
    # every candle, which ran them into each other: "03 Sep 15:003 Sep 18:00".
    loc = mdates.AutoDateLocator(minticks=4, maxticks=7)
    axv.xaxis.set_major_locator(loc)
    axv.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    fig.autofmt_xdate(rotation=0, ha="center")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG, bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)
    return buf.getvalue()


async def render_market(client: httpx.AsyncClient, market: dict | None,
                        network: str = "solana", stamp: str | None = None):
    """A PNG from the market data alone.

    Everything the picture needs -- the pool, the symbol, the age, the market
    cap it is scaled to -- is in the one cheap DexScreener call, so the chart
    does not have to wait for the Helius half of the quote to finish. It is the
    slower half, and waiting for it doubled the time to a card.
    """
    m = market or {}
    age = None
    if m.get("pairCreatedAt"):
        age = max(0, int(time.time() - m["pairCreatedAt"] / 1000))
    return await render(client, {"market": m, "symbol": m.get("symbol"),
                                 "mint": m.get("mint"),
                                 "ageSeconds": age, "found": bool(m)},
                        network=network, stamp=stamp)


async def render(client: httpx.AsyncClient, q: dict, network: str = "solana",
                 stamp: str | None = None):
    """A PNG for this quote, or None if anything at all is missing."""
    m = q.get("market") or {}
    pool = m.get("pairAddress")
    if not pool:
        return None
    rows, label = await candles(client, pool, q.get("ageSeconds"), network)
    if len(rows) < 5:
        # Either the pool id was not one GeckoTerminal knows, or that pool has
        # no candles yet. Ask which pool it should have been -- one call, and
        # only on the tokens that would otherwise have no chart.
        found = await top_pool(client, q.get("mint") or (m.get("baseMint") or ""),
                               network)
        if not found or found == pool:
            return None
        rows, label = await candles(client, found, q.get("ageSeconds"), network)
        if len(rows) < 5:
            return None

    # Anchor the scale so the right-hand edge of the chart equals the market
    # cap printed on the card. Deriving the float from cap over price instead
    # left the two disagreeing by 15% -- DexScreener quotes the deepest pool
    # and GeckoTerminal quotes this one, and a card whose number and picture
    # contradict each other is worse than a card with no picture.
    supply = None
    if m.get("marketCap") and rows[-1][4]:
        supply = m["marketCap"] / rows[-1][4]

    try:
        # Drawing is CPU work, and on the event loop it would stall every other
        # update the bot is handling while it ran.
        return await asyncio.wait_for(
            asyncio.to_thread(_draw, rows, q.get("symbol") or "?", label, supply,
                              stamp), 15.0)
    except Exception as e:
        print("[chart]", type(e).__name__, e)
        return None


# ---------------- the /scan card's chart (.184) ----------------
#
# A photo caption holds 1,024 characters and the scan card is longer, so the
# chart rides as the message's LINK PREVIEW instead: large, above the text
# (`link_preview_options.show_above_text`), with the card and its buttons
# intact. Telegram fetches the picture from us, so the PNG drawn at the scan
# is kept here under a random key and served by `/chart/{key}.png`.
#
# Only a picture this process drew is ever served. The route never draws on
# request -- otherwise anyone could make the server call GeckoTerminal and
# spend CPU on matplotlib for any address they liked.

import secrets

SHOT_TTL = 6 * 3600      # Telegram fetches within seconds; this covers retries
SHOT_MAX = 64            # about 5 MB of PNGs at the most
_shots: dict[str, tuple[float, bytes]] = {}


def keep_shot(png: bytes) -> str:
    """Keep a drawn chart and return the key it is served under."""
    now = time.time()
    for k in [k for k, (at, _) in _shots.items() if now - at > SHOT_TTL]:
        del _shots[k]
    while len(_shots) >= SHOT_MAX:
        del _shots[min(_shots, key=lambda k: _shots[k][0])]
    key = secrets.token_urlsafe(12)
    _shots[key] = (now, png)
    return key


def shot(key: str) -> bytes | None:
    """A kept chart, or None when it was never drawn here or has expired."""
    hit = _shots.get(key or "")
    if not hit or time.time() - hit[0] > SHOT_TTL:
        return None
    return hit[1]


async def scan_shot(client: httpx.AsyncClient, market: dict | None,
                    network: str | None, word: str = "at scan") -> str | None:
    """Draw the market as it is at this scan and keep it; the key, or None.

    None for a chain GeckoTerminal does not index, a token with no pool or
    candles, or a draw that failed -- the card then goes out without a
    chart, exactly as before.
    """
    if not market or not network:
        return None
    import datetime as dt
    # "at scan" for /scan, "at buy" for a $10k+ buy's card (2026-10-28).
    stamp = f"{word} " + dt.datetime.now(dt.timezone.utc).strftime("%H:%M UTC")
    try:
        png = await render_market(client, market, network=network, stamp=stamp)
    except Exception as e:
        print("[scan chart]", type(e).__name__, str(e)[:80])
        return None
    return keep_shot(png) if png else None
