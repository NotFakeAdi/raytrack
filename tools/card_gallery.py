"""The card gallery: every card the bot sends, drawn as Telegram draws it.

    python tools/card_gallery.py [--out PATH] [--only NAME]

CARD SYSTEM v3 (owner 2026-10-10: "I want every one of them to look perfect
not scattered ... design it like a pro"). A card's quality is a visual
question, and the only other place to see one is a live group. This renders
every fixture in `tools/card_fixtures.GALLERY` -- the cards already on
`audit/cardkit.py` and the ones still waiting their turn -- into ONE
self-contained HTML file that mimics Telegram's dark theme on a 390px phone:
the bubble, the HTML subset (<b> <i> <u> <s> <code> <pre> <a> <blockquote>,
an expandable quote folded behind "show more"), the inline keyboard under
it (copy / url / callback buttons, truncated where Telegram would truncate),
and the parent's quote above a reply.

Each card is VALIDATED as it is drawn: Telegram's tag set and nesting (a
refusal means the card never arrives -- red), the v3 skeleton contract for
converted cards (red), and the budget the card will have once ported
(amber: the gap still to close). No network: sockets are refused before
anything is imported, providers are never called, and the store is a temp
directory. Output defaults to E:/dev/rt-design/gallery.html.
"""
from __future__ import annotations

import argparse
import html
import os
import re
import socket
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_OUT = r"E:/dev/rt-design/gallery.html"


def _offline() -> None:
    """No card in the gallery may reach the network: refuse every socket
    before a provider module can open one, and point the store at a temp
    directory so nothing touches the real runtime files."""
    real_connect = socket.socket.connect

    def refuse(sock, address, *a, **k):
        # Loopback stays open: asyncio's own self-pipe on Windows is a
        # socketpair connected over 127.0.0.1.
        host = address[0] if isinstance(address, tuple) else str(address)
        if host in ("127.0.0.1", "::1", "localhost"):
            return real_connect(sock, address, *a, **k)
        raise OSError("card_gallery runs offline: no network")
    socket.socket.connect = refuse
    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="rt_gallery_")
    for k, v in {"TELEGRAM_BOT_TOKEN": "gallery", "HELIUS_API_KEY": "",
                 "GMGN_API_KEY": "", "NANSEN_ENABLED": "0",
                 "OPS_ENABLED": "0", "PUBLIC_URL": ""}.items():
        os.environ[k] = v
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)


# ------------------------------------------------- Telegram HTML -> page ---

_TOKEN = re.compile(r"<(/?)([a-zA-Z][\w-]*)([^<>]*)>"
                    r"|&(?:lt|gt|amp|quot|#\d+|#x[0-9a-fA-F]+);|[<>&]|\n")
_INLINE = {"b": "strong", "strong": "strong", "i": "em", "em": "em",
           "u": "u", "ins": "u", "s": "s", "strike": "s", "del": "s"}


def telegram_to_html(text: str) -> str:
    """Telegram's HTML subset as page HTML, spaced the way the clients
    space it: a newline is a line break, a quote is a block (the one newline
    that ends its last line is the block's own edge, so it is absorbed), and
    a tag Telegram does not know is shown as text -- which is what the
    validator beside it flags."""
    out, pos, after_quote = [], 0, False
    for m in _TOKEN.finditer(text or ""):
        out.append(html.escape(text[pos:m.start()], quote=False)
                   .replace("&amp;", "&amp;"))
        if text[pos:m.start()]:
            after_quote = False
        pos = m.end()
        tok = m.group(0)
        if tok == "\n":
            if after_quote:
                after_quote = False
                continue
            out.append("<br>")
            continue
        after_quote = False
        if m.group(2):
            close, name, attrs = m.group(1), m.group(2).lower(), m.group(3)
            if name in _INLINE:
                out.append(f"<{'/' if close else ''}{_INLINE[name]}>")
            elif name == "code":
                out.append("</code>" if close else '<code class="tg-code">')
            elif name == "pre":
                out.append("</pre>" if close else '<pre class="tg-pre">')
            elif name == "a":
                if close:
                    out.append("</a>")
                else:
                    href = re.search(r'href="([^"]*)"', attrs or "")
                    url = html.unescape(href.group(1)) if href else "#"
                    out.append(f'<a class="tg-link" href="{html.escape(url)}"'
                               f' target="_blank" rel="noopener">')
            elif name == "blockquote":
                if close:
                    out.append("</div>")
                    after_quote = True
                elif "expandable" in (attrs or ""):
                    out.append('<div class="tg-quote tg-exp" '
                               'onclick="this.classList.toggle(\'open\')">')
                else:
                    out.append('<div class="tg-quote">')
            elif name in ("tg-spoiler",) or (name == "span" and
                                             "tg-spoiler" in (attrs or "")):
                out.append("</span>" if close
                           else '<span class="tg-spoiler" onclick="this.'
                                'classList.add(\'shown\')">')
            elif name in ("span", "tg-emoji"):
                out.append("</span>" if close else "<span>")
            else:
                out.append(f'<span class="tg-bad">{html.escape(tok)}</span>')
        elif len(tok) > 1:
            out.append(tok)
        else:
            out.append(html.escape(tok))
    out.append(html.escape((text or "")[pos:], quote=False))
    return "".join(out)


def keyboard_html(kb: dict | None) -> str:
    rows = (kb or {}).get("inline_keyboard") or []
    if not rows:
        return ""
    out = ['<div class="tg-kb">']
    for row in rows:
        out.append('<div class="tg-kb-row">')
        for b in row:
            label = html.escape(str(b.get("text") or ""))
            if b.get("url"):
                kind, glyph = "url", '<span class="g">&#8599;</span>'
                tip = b["url"]
            elif b.get("copy_text"):
                kind, glyph = "copy", '<span class="g">&#10697;</span>'
                tip = "copies: " + str((b.get("copy_text") or {}).get("text"))
            else:
                kind, glyph = "cb", ""
                tip = "callback: " + str(b.get("callback_data"))
            out.append(f'<div class="tg-btn {kind}" title="{html.escape(tip)}">'
                       f'<span class="l">{label}</span>{glyph}</div>')
        out.append("</div>")
    out.append("</div>")
    return "".join(out)


# ------------------------------------------------------------ measuring ---

def measure(fx, text: str, kb: dict | None) -> dict:
    from audit import cardkit as ck
    from tools import card_fixtures as cf
    # The one map (`cardkit.BUDGETS`), so the size-tiered budgets
    # (TRADE_DETAIL, DETAIL) are measured here the day they exist.
    budget = ck.BUDGETS[fx.budget]
    s = ck.shape(text)
    refuse = cf.tg_html_errors(text)
    gap = ck.violations(text, budget)
    contract = cf.skeleton_problems(text, kb, fx) if fx.v3 else []
    return {"lines": s["lines"], "chars": s["chars"], "quotes": s["quotes"],
            "folds": s["folds"], "head_w": ck.width(s["head"]),
            "budget": budget, "refuse": refuse,
            "gap": [] if fx.v3 else gap, "contract": contract}


def card_html(fx, built, err: str | None) -> tuple[str, dict]:
    title = html.escape(fx.name)
    tag = ('<span class="pill v3">v3</span>' if fx.v3
           else '<span class="pill pending">pending port</span>')
    head = (f'<div class="meta"><div class="t">{title}</div>'
            f'<div class="s">{tag} <code>{html.escape(fx.renderer or "")}'
            f'</code> · {html.escape(fx.budget.upper())} budget'
            + (f' · {html.escape(fx.note)}' if fx.note else "") + "</div>")
    if err:
        body = (f'<div class="phone"><div class="err">NOT RENDERED<br>'
                f'<pre>{html.escape(err)}</pre></div></div>')
        return (f'<section class="card bad" data-v3="{int(fx.v3)}" '
                f'data-bad="1">{head}</div>{body}</section>',
                {"bad": True, "error": True})
    text, kb = built
    m = measure(fx, text, kb)
    b = m["budget"]
    lim_l = f"/{b.lines}" if b.lines else ""
    stats = (f'{m["lines"]}{lim_l} lines · {m["chars"]}/{b.chars} chars · '
             f'line 1 {m["head_w"]}/40 wide · {m["quotes"]} quote'
             f'{"" if m["quotes"] == 1 else "s"}'
             + (f' · {m["folds"]} fold' if m["folds"] else ""))
    flags = []
    if m["refuse"]:
        flags.append('<div class="flag red"><b>TELEGRAM WOULD REFUSE THIS '
                     'CARD</b> -- it would never arrive:<ul>'
                     + "".join(f"<li>{html.escape(x)}</li>"
                               for x in m["refuse"]) + "</ul></div>")
    else:
        flags.append('<div class="flag ok">Telegram accepts it</div>')
    # A tracked trade card keeps its own contract (owner 2026-10-14).
    contract = ("the trade skeleton (T1-T8)"
                if fx.budget in ("trade", "trade_detail")
                else "the v3 skeleton (S1-S10)")
    if m["contract"]:
        flags.append(f'<div class="flag red"><b>Breaks {contract}</b><ul>'
                     + "".join(f"<li>{html.escape(x)}</li>"
                               for x in m["contract"]) + "</ul></div>")
    elif fx.v3:
        flags.append(f'<div class="flag ok">Keeps {contract}</div>')
    if m["gap"]:
        flags.append('<div class="flag amber"><b>Gap to v3</b> (closes when '
                     'it is ported)<ul>'
                     + "".join(f"<li>{html.escape(x)}</li>"
                               for x in m["gap"][:8]) + "</ul></div>")
    reply = ""
    if fx.reply_to:
        reply = ('<div class="tg-reply"><div class="who">RayTrack</div>'
                 f'<div class="q">{html.escape(fx.reply_to)}</div></div>')
    bubble = (f'<div class="phone"><div class="chat"><div class="bubble">'
              f'<div class="sender">RayTrack</div>{reply}'
              f'<div class="txt">{telegram_to_html(text)}</div>'
              f'<div class="time">12:41</div></div>{keyboard_html(kb)}'
              f'</div></div>')
    bad = bool(m["refuse"] or m["contract"])
    raw = (f'<details class="raw"><summary>HTML as sent</summary><pre>'
           f'{html.escape(text)}</pre></details>')
    return (f'<section class="card{" bad" if bad else ""}" '
            f'data-v3="{int(fx.v3)}" data-bad="{int(bad)}" '
            f'data-gap="{int(bool(m["gap"]))}">{head}'
            f'<div class="s2">{stats}</div></div>{bubble}'
            f'<div class="flags">{"".join(flags)}</div>{raw}</section>',
            {"bad": bad, "gap": bool(m["gap"]), "error": False})


CSS = """
:root{--bg:#0b1118;--chat:#0e1621;--bubble:#182533;--text:#f1f5f9;
--muted:#7f91a4;--link:#6ab3f3;--accent:#6ab3f3;--code:#9ccbff;
--btn:#1f2f3f;--red:#ff5c5c;--amber:#f4b740;--green:#4fd18b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45
-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
header{padding:28px 32px 8px}
h1{margin:0 0 6px;font-size:22px;font-weight:650;letter-spacing:.2px}
.sub{color:var(--muted);max-width:1100px}
.summary{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}
.stat{background:#132030;border:1px solid #1e2f42;border-radius:10px;
padding:10px 14px;min-width:120px}
.stat b{display:block;font-size:20px}
.stat.red b{color:var(--red)}.stat.amber b{color:var(--amber)}
.stat.green b{color:var(--green)}
.filters{display:flex;gap:8px;margin:6px 0 4px}
.filters button{background:#132030;color:var(--text);border:1px solid
#25384d;border-radius:8px;padding:6px 12px;cursor:pointer;font:inherit}
.filters button.on{background:var(--accent);color:#04121f;border-color:
var(--accent)}
h2{margin:30px 32px 12px;font-size:16px;color:#c9d6e3;font-weight:600;
border-bottom:1px solid #1b2b3c;padding-bottom:8px}
.grid{display:flex;flex-wrap:wrap;gap:26px;padding:0 32px 10px;
align-items:flex-start}
.card{width:390px}
.meta .t{font-weight:650;font-size:14px}
.meta .s,.meta .s2{color:var(--muted);font-size:12px;margin-top:2px}
.meta code{color:#b8c7d6;font-size:11.5px}
.pill{display:inline-block;border-radius:6px;padding:0 6px;font-size:11px;
font-weight:700;letter-spacing:.3px}
.pill.v3{background:#163b2a;color:var(--green)}
.pill.pending{background:#3a2e12;color:var(--amber)}
.phone{width:390px;margin-top:8px;border-radius:22px;overflow:hidden;
border:1px solid #1d2b3a;background:var(--chat);
background-image:radial-gradient(#13202d 1px,transparent 1px);
background-size:18px 18px}
.chat{padding:14px 12px 12px}
.bubble{position:relative;background:var(--bubble);border-radius:14px
14px 14px 4px;padding:7px 11px 18px;max-width:100%;
box-shadow:0 1px 1px rgba(0,0,0,.35);font-size:15px;line-height:1.38}
.sender{color:#66c2ff;font-weight:600;font-size:13.5px;margin-bottom:2px}
.txt{word-wrap:break-word;overflow-wrap:anywhere}
.time{position:absolute;right:10px;bottom:4px;color:var(--muted);
font-size:11.5px}
.tg-link{color:var(--link);text-decoration:none}
.tg-code{font-family:"SF Mono",Menlo,Consolas,"Roboto Mono",monospace;
font-size:13.5px;color:var(--code);background:rgba(255,255,255,.05);
border-radius:4px;padding:0 2px}
.tg-pre{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:13px;
background:rgba(0,0,0,.25);border-radius:6px;padding:6px 8px;margin:4px 0;
white-space:pre-wrap}
.tg-quote{position:relative;margin:3px 0;padding:3px 8px 3px 11px;
border-left:3px solid var(--accent);background:rgba(106,179,243,.10);
border-radius:4px 6px 6px 4px}
.tg-quote.tg-exp{max-height:4.3em;overflow:hidden;cursor:pointer}
.tg-quote.tg-exp:after{content:"show more \\25BE";position:absolute;right:6px;
bottom:2px;font-size:11.5px;color:var(--link);background:#1c3043;
padding:0 4px;border-radius:4px}
.tg-quote.tg-exp.open{max-height:none}
.tg-quote.tg-exp.open:after{content:"show less \\25B4"}
.tg-spoiler{background:#4a5866;color:transparent;border-radius:3px;
cursor:pointer}.tg-spoiler.shown{background:none;color:inherit}
.tg-bad{color:var(--red);text-decoration:underline wavy}
.tg-reply{border-left:3px solid #66c2ff;background:rgba(102,194,255,.10);
border-radius:4px;padding:2px 8px;margin:2px 0 5px}
.tg-reply .who{color:#66c2ff;font-size:12.5px;font-weight:600}
.tg-reply .q{font-size:13px;white-space:nowrap;overflow:hidden;
text-overflow:ellipsis;color:#d2dde8}
.tg-kb{margin-top:4px;display:flex;flex-direction:column;gap:4px}
.tg-kb-row{display:flex;gap:4px}
.tg-btn{position:relative;flex:1;min-width:0;background:rgba(31,47,63,.92);
border-radius:8px;height:38px;display:flex;align-items:center;
justify-content:center;padding:0 14px;font-size:14px;font-weight:550;
color:#eef4fa}
.tg-btn .l{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tg-btn .g{position:absolute;right:5px;top:2px;font-size:10px;
color:#9fb3c7}
.flags{margin-top:8px;font-size:12.5px}
.flag{border-radius:8px;padding:6px 10px;margin-top:5px}
.flag ul{margin:4px 0 0;padding-left:18px}
.flag.ok{background:#10281d;color:var(--green)}
.flag.red{background:#3a1416;color:#ffb3b3;border:1px solid #6b2226}
.flag.red b{color:var(--red)}
.flag.amber{background:#33280f;color:#f8d99a;border:1px solid #5e4816}
.flag.amber b{color:var(--amber)}
.err{padding:18px;color:#ffb3b3}.err pre{white-space:pre-wrap;
font-size:11px;color:#ffcccc}
.raw{margin-top:6px;color:var(--muted);font-size:12px}
.raw pre{white-space:pre-wrap;word-break:break-all;background:#0d151e;
border:1px solid #1b2836;border-radius:8px;padding:8px;color:#a9bccd;
font-size:11px}
footer{color:var(--muted);padding:24px 32px 40px;font-size:12px}
"""

JS = """
function show(f){document.querySelectorAll('.filters button').forEach(
b=>b.classList.toggle('on',b.dataset.f===f));
document.querySelectorAll('section.card').forEach(c=>{let v=true;
if(f==='v3')v=c.dataset.v3==='1';if(f==='pending')v=c.dataset.v3==='0';
if(f==='bad')v=c.dataset.bad==='1';c.style.display=v?'':'none'});
document.querySelectorAll('.group').forEach(g=>{g.style.display=
[...g.querySelectorAll('section.card')].some(c=>c.style.display!=='none')
?'':'none'})}
"""


def build(only: str | None = None) -> tuple[str, dict]:
    from tools import card_fixtures as cf
    fixtures = [fx for fx in cf.GALLERY
                if not only or only.lower() in fx.name.lower()
                or only.lower() in (fx.renderer or "").lower()]
    groups: dict[str, list[str]] = {}
    tally = {"cards": 0, "v3": 0, "pending": 0, "refused": 0, "bad": 0,
             "gap": 0, "errors": 0}
    for fx in fixtures:
        err, built = None, None
        try:
            out = fx.build()
            if isinstance(out, str):
                out = (out, None)
            built = (out[0] or "", out[1] if len(out) > 1 else None)
        except Exception:                                   # noqa: BLE001
            err = traceback.format_exc(limit=3)
        piece, st = card_html(fx, built, err)
        groups.setdefault(fx.group or "Other", []).append(piece)
        tally["cards"] += 1
        tally["v3" if fx.v3 else "pending"] += 1
        tally["errors"] += int(st.get("error", False))
        tally["bad"] += int(st.get("bad", False))
        tally["gap"] += int(st.get("gap", False))
        if built and cf.tg_html_errors(built[0]):
            tally["refused"] += 1
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    parts = [
        "<!doctype html><html lang=en><head><meta charset=utf-8>",
        "<meta name=viewport content='width=device-width,initial-scale=1'>",
        "<title>RayTrack card gallery</title>",
        f"<style>{CSS}</style><script>{JS}</script></head><body>",
        "<header><h1>RayTrack card gallery &middot; CARD SYSTEM v3</h1>",
        "<div class=sub>Every card the bot sends, drawn as Telegram's dark "
        "theme draws it on a 390px phone, from fixture payloads (no network)."
        " <b>v3</b> cards are built by <code>audit/cardkit.py</code> and "
        "checked against the skeleton contract; <b>pending</b> cards are "
        "still on their old renderer, measured against the budget they will "
        "have. Red is a card Telegram would refuse or a broken contract; "
        "amber is the gap still to close. Tap an expandable quote to open "
        f"it. Generated {stamp}.</div>",
        "<div class=summary>",
        f"<div class=stat><b>{tally['cards']}</b>cards</div>",
        f"<div class='stat green'><b>{tally['v3']}</b>on v3</div>",
        f"<div class='stat amber'><b>{tally['pending']}</b>pending port</div>",
        f"<div class='stat {'red' if tally['refused'] else 'green'}'>"
        f"<b>{tally['refused']}</b>Telegram would refuse</div>",
        f"<div class='stat {'red' if tally['bad'] else 'green'}'>"
        f"<b>{tally['bad']}</b>red flags</div>",
        f"<div class='stat amber'><b>{tally['gap']}</b>with a gap to v3</div>",
        f"<div class='stat {'red' if tally['errors'] else 'green'}'>"
        f"<b>{tally['errors']}</b>not rendered</div></div>",
        "<div class=filters><button class=on data-f=all onclick=\"show('all')"
        "\">All</button><button data-f=v3 onclick=\"show('v3')\">v3</button>"
        "<button data-f=pending onclick=\"show('pending')\">Pending</button>"
        "<button data-f=bad onclick=\"show('bad')\">Red flags</button></div>"
        "</header>"]
    for g in groups:                     # registry order: v3 alerts first
        parts.append(f"<div class=group><h2>{html.escape(g)}</h2>"
                     f"<div class=grid>{''.join(groups[g])}</div></div>")
    parts.append("<footer>Regenerate: <code>python tools/card_gallery.py "
                 "[--out PATH] [--only NAME]</code>. The contract it checks is"
                 " <code>docs/CARD_SYSTEM_V3.md</code>; the same checker runs "
                 "in <code>tests.py::test_every_alert_card_follows_the_one_"
                 "skeleton</code>.</footer></body></html>")
    return "".join(parts), tally


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--only", default=None,
                    help="only cards whose name or renderer contains this")
    args = ap.parse_args(argv)
    _offline()
    page, tally = build(args.only)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(page)
    print(f"[gallery] {tally['cards']} cards ({tally['v3']} v3, "
          f"{tally['pending']} pending) -> {args.out}")
    print(f"[gallery] Telegram would refuse: {tally['refused']} · red flags: "
          f"{tally['bad']} · gap to v3: {tally['gap']} · not rendered: "
          f"{tally['errors']}")
    return 1 if (tally["refused"] or tally["errors"]) else 0


if __name__ == "__main__":
    sys.exit(main())
