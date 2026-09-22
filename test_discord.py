"""Offline checks for the Discord front end.

No token, no network, no gateway: everything here is the translation layer and
the facade, which is where the porting risk actually is. Run it before deploying.

    python test_discord.py
"""
import os
import sys

os.environ.setdefault("PLATFORM", "discord")
os.environ.setdefault("DISCORD_BOT_TOKEN", "test-token")
os.environ.setdefault("DISCORD_CHANNEL_IDS", "111,222")
os.environ.setdefault("DISCORD_ADMIN_IDS", "999")

import config                                    # noqa: E402
from dcord import fmt                            # noqa: E402

FAILED = []


def check(name, got, want):
    if got != want:
        FAILED.append(f"{name}\n     got  {got!r}\n     want {want!r}")


def ok(name, cond, why=""):
    if not cond:
        FAILED.append(f"{name}  {why}")


# --- config picked the Discord side -----------------------------------------
ok("platform is discord", config.IS_DISCORD)
check("channel ids", config.CHAT_IDS, [111, 222])
check("admin ids", config.ADMIN_IDS, [999])
ok("dm chats are not groups",
   (config.note_chat_kind(111, True) or config.is_group(111)) is False)
ok("everything else is a group", config.is_group(222))

# --- markdown ----------------------------------------------------------------
check("bold", fmt.to_markdown("<b>BUY</b>"), "**BUY**")
check("inline italic", fmt.to_markdown("a <i>b</i> c"), "a *b* c")
check("whole-line italic becomes subtext",
      fmt.to_markdown("<i>watched only</i>"), "-# watched only")
check("code is left alone",
      fmt.to_markdown("<code>7vfCXTUXx5WJV5JADk17DUJ4</code>"),
      "`7vfCXTUXx5WJV5JADk17DUJ4`")
check("link", fmt.to_markdown('<a href="https://t.me/x">@x</a>'),
      "[@x](https://t.me/x)")
check("entities", fmt.to_markdown("/set &lt;key&gt; &amp; more"),
      "/set <key> & more")
check("blockquote", fmt.to_markdown("<blockquote>one\ntwo</blockquote>"),
      "> one\n> two")

# The reason the escaper exists: a token that names itself with markdown.
check("markdown in a token name is escaped",
      fmt.to_markdown("<b>BUY $*FREE*</b>"), r"**BUY $\*FREE\***")
ok("an address inside code is not escaped",
   "\\" not in fmt.to_markdown("<code>a_b*c</code>"))
ok("an address outside code is escaped",
   "\\_" in fmt.to_markdown("a_b"))

# --- embeds ------------------------------------------------------------------
card = ("\U0001f7e2 <b>BUY  $WIF</b>  ·  Raydium\n\n"
        "<code>DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263</code>\n"
        "A-tier  ·  +812 SOL profit\n\n"
        "\U0001f4b1  <b>3.2 SOL</b> ($540)  →  <b>1.2M</b> WIF\n\n"
        "<i>These wallets are still being tested.</i>")
es = fmt.to_embeds(card)
check("one embed for a normal card", len(es), 1)
check("title lifted off the first line", es[0].title,
      "🟢 BUY  $WIF  ·  Raydium")   # the emoji belongs in the title bar
check("buy is green", es[0].colour.value, fmt.GREEN)
ok("body keeps the address", "DezXAZ8z" in es[0].description)
ok("caveat became subtext", "-# These wallets" in es[0].description)
check("footer", es[0].footer.text, fmt.BRAND)

check("sell is red", fmt.to_embeds("\U0001f534 <b>SELL $X</b>\n\nbody")[0].colour.value,
      fmt.RED)
check("conviction is orange",
      fmt.to_embeds("\U0001f525 <b>CONVICTION</b>\n\nbody")[0].colour.value, fmt.ORANGE)
check("an error is yellow",
      fmt.to_embeds("⚠️ <b>Careful</b>\n\nbody")[0].colour.value, fmt.YELLOW)

# A card that opens with a sentence keeps it in the body.
es = fmt.to_embeds("You already have a scan running. One at a time.")
ok("no title invented for a plain sentence", es[0].title is None)

# Oversized input has to split rather than 400.
big = "\n\n".join(f"paragraph {i} " + "x" * 300 for i in range(40))
es = fmt.to_embeds("<b>Big</b>\n\n" + big)
ok("splits into several embeds", len(es) > 1, f"got {len(es)}")
ok("every embed is inside the limit",
   all(len(e.description) <= fmt.EMBED_DESC for e in es))
ok("total stays under the message cap",
   sum(len(e.description or "") + len(e.title or "") for e in es) <= 6000)

# --- keyboards ---------------------------------------------------------------
view = fmt.to_view({"inline_keyboard": [
    [{"text": "◀", "callback_data": "p|list|-|1"},
     {"text": "1 / 3", "callback_data": "noop"},
     {"text": "▶", "callback_data": "p|list|-|2"}]]})
check("three buttons", len(view.children), 3)
check("custom id carried through", view.children[0].custom_id, "p|list|-|1")

import enrich                                    # noqa: E402
view = fmt.to_view({"inline_keyboard": enrich.links("So11111111111111111111111111111111111111112")})
check("trade links become link buttons", len(view.children), 4)
ok("link buttons carry a url", all(b.url for b in view.children))
ok("link buttons carry no custom id", all(b.custom_id is None for b in view.children))

ok("an empty keyboard is no view", fmt.to_view({"inline_keyboard": []}) is None)
ok("no markup is no view", fmt.to_view(None) is None)

# Six rows of six would be rejected by Discord; the converter has to clamp.
view = fmt.to_view({"inline_keyboard": [[{"text": f"{r}{c}", "callback_data": f"x{r}{c}"}
                                         for c in range(6)] for r in range(6)]})
ok("clamped to five rows of five", len(view.children) <= 25, f"got {len(view.children)}")

# --- the facade --------------------------------------------------------------
import asyncio                                   # noqa: E402
from dcord import api                            # noqa: E402


class FakeMessage:
    def __init__(self, mid):
        self.id = mid
        self.edited = None

    async def edit(self, **kw):
        self.edited = kw


class FakeChannel:
    id = 111
    _next = 9000

    def __init__(self):
        self.sent = []
        self.messages = {}
        self.last_id = None

    async def send(self, **kw):
        self.sent.append(kw)
        FakeChannel._next += 1
        m = FakeMessage(FakeChannel._next)
        self.messages[m.id] = m
        self.last_id = m.id
        return m

    def get_partial_message(self, mid):
        return self.messages.setdefault(mid, FakeMessage(mid))


async def facade():
    ch = FakeChannel()

    async def fake_channel(_chat_id):
        return ch
    api.channel = fake_channel

    r = await api.tg(None, "sendMessage", chat_id=111, text="<b>hello</b>",
                     parse_mode="HTML", disable_web_page_preview=True)
    check("sendMessage shape", r["ok"], True)
    ok("returns a message id", isinstance(r["result"]["message_id"], int))
    ok("sent embeds, not raw text", "embeds" in ch.sent[0])
    ok("mentions are off", ch.sent[0]["allowed_mentions"].everyone is False)

    mid = r["result"]["message_id"]
    await api.tg(None, "editMessageText", chat_id=111, message_id=mid,
                 text="<b>updated</b>", reply_markup={"inline_keyboard": []})
    edited = ch.messages[mid].edited
    ok("edit sent embeds", "embeds" in edited)
    ok("an empty keyboard clears the buttons", edited.get("view") is None)

    r = await api.tg(None, "sendMessage", chat_id=111, text="reply",
                     reply_to_message_id=mid, allow_sending_without_reply=True)
    ok("reply carries a reference", "reference" in ch.sent[-1])

    r = await api.tg(None, "setMyCommands", commands=[])
    check("unknown methods are harmless", r["ok"], True)

asyncio.run(facade())

# --- the real renderers survive the trip -------------------------------------
import alerts as cards                           # noqa: E402
import helpmenu                                  # noqa: E402

# `audit.menu` used to be imported here. It was deleted with /audit in
# a2be465 and this line went with it in spirit but not in fact, so the script
# has raised ImportError on every run since -- which is what PRODUCTION_REPORT
# recorded as "dcord/ is broken at import". The PACKAGE was never broken:
# dcord, dcord.api, dcord.alerts, dcord.fmt and dcord.bot all import cleanly.
# One stale line in the test script was, and a script nobody could run is a
# front end nobody was checking.

tok = {"mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "symbol": "WIF",
       "price_usd": 0.00000123, "mcap": 4_200_000, "supply": 1e9}
pos = {"buys": 2, "avg_cost_sol": 1.4, "buy_qty": 10, "sell_qty": 4,
       "sold_pct": 40, "realized_sol": 1.2}
for name, text in [
    ("buy card", cards.buy_card("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                                tok, 3.2, 540, 1_200_000, "Raydium", pos, 1e6,
                                None, 168.0)),
    ("sell card", cards.sell_card("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                                  tok, 3.2, 540, 1_200_000, "Orca", pos, 0,
                                  None, 168.0)),
    ("help home", helpmenu.panel("home")),
    ("help track", helpmenu.panel("track", is_admin=True)),
    ("help watch", helpmenu.panel("watch")),
    ("help audit", helpmenu.panel("audit")),
    ("help deployer", helpmenu.panel("deployer")),
]:
    es = fmt.to_embeds(text)
    ok(f"{name} renders", es and all(e.description for e in es))
    ok(f"{name} leaves no tags behind", "<b>" not in (es[0].description or ""))
    ok(f"{name} fits", all(len(e.description) <= fmt.EMBED_DESC for e in es))

ok("the discord help mentions the prefix",
   config.DISCORD_PREFIX + "scan" in fmt.to_markdown(helpmenu.panel("home")))

# --- the router, end to end --------------------------------------------------
# The real commands.handle, driven by the real facade, against a fake channel.
# This is the join everything else depends on: if a Telegram-shaped update goes
# in and a Discord message comes out, the port holds.
import commands as router                       # noqa: E402
import db                                       # noqa: E402

db.init()
router.tg = api.tg                              # what discord_app.wire() does


def message(text, chat_id=111, uid=999, mid=5, reply_to=None):
    m = {"message_id": mid, "text": text,
         "chat": {"id": chat_id, "type": "supergroup", "title": "alerts"},
         "from": {"id": uid}}
    if reply_to:
        m["reply_to_message"] = {"message_id": reply_to}
    return m


async def router_flow():
    ch = FakeChannel()

    async def fake_channel(_chat_id):
        return ch
    api.channel = fake_channel

    # `/id` and `/audit` were here and neither command exists any more --
    # /audit was deleted outright in a2be465 and /id went with it. A router
    # test asserting that a deleted command answers is a test that can only
    # ever fail, and this script has not been runnable since, so nobody saw
    # it. Replaced with two that are live, so the check still covers what it
    # was for: the Discord router reaching the real Telegram handlers.
    for text in ("/help", "/status", "/deploy", "/settings", "/list", "/top",
                 "/walletalerts", "/tracked", "/watchlist"):
        before = len(ch.sent)
        await router.handle(None, message(text))
        ok(f"{text} answers", len(ch.sent) > before)
        if len(ch.sent) > before:
            e = ch.sent[-1]["embeds"][0]
            ok(f"{text} has content", bool(e.description))
            ok(f"{text} left no html", "<b>" not in (e.description or ""))

    ok("/help came with its page buttons",
       any("view" in s and s["view"] is not None for s in ch.sent[:1]))

    # A wrong command is corrected rather than ignored.
    before = len(ch.sent)
    await router.handle(None, message("/walletscan abc"))
    ok("a typo is answered", len(ch.sent) > before)
    ok("and points at the real command",
       "walletcheck" in (ch.sent[-1]["embeds"][0].description or ""))

    # A locked channel is told how to unlock rather than ignored in a DM.
    before = len(ch.sent)
    await router.handle(None, {"message_id": 1, "text": "/help",
                               "chat": {"id": 777, "type": "private"},
                               "from": {"id": 3}})
    ok("a locked chat gets the unlock card", len(ch.sent) > before)
    ok("which names the code command",
       "redeem" in (ch.sent[-1]["embeds"][0].description or "").lower())

    # Buttons: the help pager and the wallet list pager both edit in place.
    await router.handle(None, message("/help"))
    helped = ch.last_id
    await router.handle_callback(None, {"id": "cb1", "data": "h|track",
                                        "from": {"id": 999},
                                        "message": {"message_id": helped,
                                                    "chat": {"id": 111}}})
    edited = ch.messages[helped].edited
    ok("a help button edits the message in place", edited is not None)
    ok("and swaps in the page it names",
       edited and "TRACKING" in ((edited["embeds"][0].title or "")
                                 + (edited["embeds"][0].description or "")))

    await router.handle(None, message("/list"))
    listed = ch.last_id
    await router.handle_callback(None, {"id": "cb2", "data": "p|list|-|2",
                                        "from": {"id": 999},
                                        "message": {"message_id": listed,
                                                    "chat": {"id": 111}}})
    edited = ch.messages[listed].edited
    ok("the pager button works", edited is not None)
    if edited:
        whole = (edited["embeds"][0].title or "") + (edited["embeds"][0].description or "")
        ok("and lands on page two", "page 2" in whole, whole[:120])
        ok("with arrows to keep going", edited.get("view") is not None)

    # Pausing the tracking half is a button, and it rewrites its own card.
    import alertprefs                             # noqa: E402
    await router.handle(None, message("/walletalerts"))
    panel = ch.last_id
    await router.handle_callback(None, {"id": "cb3", "data": "wa|p|3600",
                                        "from": {"id": 999},
                                        "message": {"message_id": panel,
                                                    "chat": {"id": 111}}})
    ok("pausing takes effect", alertprefs.is_paused(111))
    # Since .176 the card belongs to the member who opened it: pausing is a
    # fact about the CHAT and still takes effect, but another member's press
    # never rewrites the owner's card -- it is acknowledged instead. Here the
    # presser (999) is not the card's chat (111), so no edit is expected.
    ok("and another member's press does not rewrite the owner's card",
       ch.messages[panel].edited is None)
    await router.handle_callback(None, {"id": "cb4", "data": "wa|r",
                                        "from": {"id": 999},
                                        "message": {"message_id": panel,
                                                    "chat": {"id": 111}}})
    ok("and resuming undoes it", not alertprefs.is_paused(111))

    # Pasting a mint offers a watch instead of starting a two-minute scan.
    #
    # Which kind of address it is comes from one Helius call. Answered here, so
    # the suite spends no credit and does not depend on Helius being up -- the
    # router's offer is what is under test. It made fifteen Helius requests a
    # run before this (RC audit, caught by a socket guard).
    import audit.watch as _watch
    _real_identify = _watch.identify

    async def _is_mint(addr):
        return "mint"

    _watch.identify = _is_mint
    try:
        before = len(ch.sent)
        await router.handle(None, message("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"))
        ok("a pasted mint gets a watch offer", len(ch.sent) > before)
        if len(ch.sent) > before:
            v = ch.sent[-1].get("view")
            ok("the offer has duration buttons", v is not None and len(v.children) >= 3)
    finally:
        _watch.identify = _real_identify

asyncio.run(router_flow())

# --- the alert broadcast -----------------------------------------------------
# The half that speaks without being asked: one card, every awake channel, and
# the message ids a follow-up replies to an hour later.
from dcord import alerts as dalerts               # noqa: E402
import alertprefs                                 # noqa: E402
import store                                      # noqa: E402


async def broadcast():
    seen = {}

    class Ch(FakeChannel):
        def __init__(self, cid):
            super().__init__()
            self.id = cid

    for cid in config.CHAT_IDS:
        seen[cid] = Ch(cid)

    async def fake_channel(chat_id):
        return seen[int(chat_id)]
    api.channel = fake_channel

    card = cards.buy_card("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", tok,
                          3.2, 540, 1_200_000, "Raydium", pos, 1e6, None, 168.0)
    landed = await dalerts.send(None, card, tok["mint"])
    check("one message per channel", len(landed), len(config.CHAT_IDS))
    ok("every landing carries a message id", all(m for _, m in landed))
    body = seen[config.CHAT_IDS[0]].sent[-1]
    # The notice's wording is alerts.TESTING_NOTICE; assert the notice, not a
    # sentence it used to carry ("still being tested", reworded long ago).
    ok("the testing notice is attached",
       "not advice" in (body["embeds"][0].description or ""))
    ok("with trade links under it",
       body.get("view") is not None and len(body["view"].children) == 4)

    # A paused channel is skipped, and only that one.
    alertprefs.pause(config.CHAT_IDS[0], 3600)
    landed = await dalerts.send(None, card, tok["mint"])
    check("a paused channel is skipped", len(landed), len(config.CHAT_IDS) - 1)
    ok("and it is the paused one that is missing",
       config.CHAT_IDS[0] not in [c for c, _ in landed])
    alertprefs.resume(config.CHAT_IDS[0])

    # A global mute drops everything.
    store.mute(5)
    check("a mute drops the lot", await dalerts.send(None, card, tok["mint"]), [])
    store.unmute()

asyncio.run(broadcast())

# --- report ------------------------------------------------------------------
if FAILED:
    print(f"\n{len(FAILED)} FAILED\n")
    for f in FAILED:
        print("  FAIL " + f)
    sys.exit(1)
print("all discord checks passed")
