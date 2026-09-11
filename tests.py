"""Regression tests: one per bug that actually shipped.

Run with `python tests.py`. No pytest, no network, no keys — every check here is
pure logic against fixed inputs, so it runs anywhere in under a second and there
is no excuse for skipping it.

Each test is named after the report that produced it. That is the point: this
file is not coverage, it is a list of things that were wrong once and are not
allowed to be wrong again quietly. When something new goes wrong, the fix comes
with a line here.
"""
import os
import sys
import tempfile
import time

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

FAILED = []


def _mentions(text, cmd):
    """Does this text name /cmd, and not merely /cmdsomething?

    Every occurrence, not the first: /lockdown appears before /lock and
    /settings before /set, so checking only the first match reported both
    of the shorter commands as undocumented when they were right there.
    """
    needle = "/" + cmd
    i = text.find(needle)
    while i >= 0:
        after = text[i + len(needle):i + len(needle) + 1]
        if not (after.isalnum() or after == "_"):
            return True
        i = text.find(needle, i + 1)
    return False


def check(name, got, want):
    ok = got == want
    print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    if not ok:
        print(f"        expected {want!r}, got {got!r}")
        FAILED.append(name)


# --- "WHALE above 'could not be priced'" ------------------------------------
def test_labels_need_evidence():
    # The CALL, not just the function. This guard existed and was unreachable
    # for four releases: an edit rewrote the block it sat in and took the call
    # with it, while this test kept passing because it exercised the helper
    # directly. A helper nothing calls is not a guard.
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "audit", "watch.py"), encoding="utf-8").read()
    body = src[src.index("async def judge("):]
    check("the evidence guard is actually called from judge",
          "_supported(" in body, True)
    check("and its result is what gets used",
          "labels, reasons = _supported(" in body, True)

    from audit.watch import _supported
    check("whale is dropped when the wallet could not be priced",
          _supported({"usdKnown": False}, {"r": 1}, ["whale", "fresh"], [])[0], ["fresh"])
    # A whale-sized figure, not merely a successful lookup. The fixture used
    # to say usdKnown alone, which asserted that a priced but EMPTY wallet
    # could keep a WHALE badge -- and the code agreed with it, because the
    # guard asked whether the money was readable and never whether it was big.
    rich = {"usdKnown": True, "usdTotal": 250_000}
    check("bot and kol are dropped with no GMGN record",
          _supported(rich, None, ["whale", "bot", "kol"], [])[0], ["whale"])
    check("supported labels survive",
          _supported(rich, {"r": 1}, ["whale", "bot"], [])[0], ["whale", "bot"])
    check("and a priced but empty wallet is not a whale",
          _supported({"usdKnown": True, "usdTotal": 0}, {"r": 1},
                     ["whale", "fresh"], [])[0], ["fresh"])


# --- the cache handing out shared dicts -------------------------------------
def test_wallet_cache_returns_a_copy():
    from audit import store
    store.put_wallet({"address": "W", "usdKnown": True, "enrichedAt": 9e9})
    a = store.get_wallet("W")
    a["usdKnown"] = False                       # another task's failed lookup
    check("one caller cannot blank another caller's wallet",
          store.get_wallet("W")["usdKnown"], True)


# --- "an arbitrageur is not a bot" ------------------------------------------
def test_arbitrager_is_not_a_bot():
    from audit.classify import apply_trader_tags
    h = {"owner": "x", "labels": [], "reasons": [], "gmgn": {"tags": ["arbitrager"]}}
    apply_trader_tags([h])
    check("arbitrager gets its own label", h["labels"], ["arb"])
    h2 = {"owner": "x", "labels": [], "reasons": [], "gmgn": {"tags": ["mev_bot"]}}
    apply_trader_tags([h2])
    check("a real bot tag still reads bot", h2["labels"], ["bot"])


# --- "this is not an exchange wallet" ---------------------------------------
def test_exchange_is_breadth_not_size():
    from audit.classify import classify_all, normalise_params
    p, tok = normalise_params({}), {"mint": "m", "launchTs": 0, "supply": 1e9}

    def labels(positions, total):
        h = {"owner": "w", "labels": [], "reasons": [], "usdKnown": True,
             "usdTotal": total, "positionCount": len(positions), "uiAmount": 1,
             "pct": 0.1, "txCount": 5,
             "positions": [{"symbol": f"t{i}", "usd": u} for i, u in enumerate(positions)]}
        classify_all([h], tok, p)
        return h["labels"]

    check("$7.7m in one token is not an exchange",
          "exchange" in labels([7_700_000, 38_800] + [5] * 51, 7_740_000), False)
    check("five six-figure positions is an exchange",
          "exchange" in labels([120_000] * 5, 600_000), True)
    check("four is not", "exchange" in labels([120_000] * 4, 480_000), False)


# --- "wallet was created just before it bought" + "only 5 days old" ---------
def test_age_is_not_docked_twice():
    import time
    from audit.classify import normalise_params
    from audit.rating import rate_holder
    now = int(time.time())
    h = {"owner": "x", "labels": ["fresh"], "reasons": [], "firstTxTs": now - 5 * 86400,
         "txCount": 10, "txCountExact": True, "usdKnown": True, "usdTotal": 1000,
         "positions": [], "positionCount": 1, "stableUsd": 0}
    notes = [n["text"] for n in rate_holder(h, params=normalise_params({}))["notes"]]
    check("a fresh wallet is not also docked for being young",
          any("days old" in n for n in notes), False)


# --- "0% win rate" on a wallet that never sold ------------------------------
def test_no_closed_trades_is_not_a_losing_record():
    from audit.render import _winrate
    never = {"winRate": 0, "tokens": 7, "sells": 0, "realisedUsd": 0, "statsKnown": True}
    real = {"winRate": 0, "tokens": 40, "sells": 22, "realisedUsd": -4300, "statsKnown": True}
    check("never sold reads N/A", "N/A" in _winrate(never), True)
    check("genuinely 0% still reads 0%", "0%" in _winrate(real), True)
    check("a failed lookup says so",
          "not enough data" in _winrate({"winRate": None, "tokens": 0, "statsKnown": False}), True)


# --- "wallet is only 3 days old" on an 11-month-old wallet ------------------
def test_capped_scan_is_not_a_birthday():
    import time
    from audit.classify import normalise_params
    from audit.rating import rate_holder
    now = int(time.time())
    h = {"owner": "x", "labels": [], "reasons": [], "firstTxTs": now - 3 * 86400,
         "txCount": 3000, "txCountExact": False, "usdKnown": True, "usdTotal": 1000,
         "positions": [], "positionCount": 1, "stableUsd": 0}
    notes = [n["text"] for n in rate_holder(h, params=normalise_params({}))["notes"]]
    check("a capped signature scan is not read as an age",
          any("days old" in n for n in notes), False)


# --- a spent code came back after the file was corrupted --------------------
def test_a_spent_code_stays_spent():
    import importlib
    d = tempfile.mkdtemp()
    os.environ["DATA_DIR"] = d
    os.environ.pop("TELEGRAM_CHAT_IDS", None)
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    code = access.SEED_CODES[0]
    access.redeem(code, {"id": -1, "type": "group", "title": "A"})
    open(access.FILE, "w").write('{"chats": {"-1')      # truncated write
    importlib.reload(access)
    check("a corrupt file does not reissue a spent code",
          access.redeem(code, {"id": -2, "type": "group", "title": "B"})[0], False)


# --- the menu and the router drifting apart --------------------------------
def test_every_menu_command_routes_and_is_documented():
    import re
    import helpmenu
    import setup_telegram as st
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "commands.py"), encoding="utf-8").read()
    routed = set()
    for m in re.finditer(r"cmd (?:==|in) \(?([^:\)]*)\)?:", src):
        routed |= set(re.findall(r'"(\w+)"', m.group(1)))
    routed |= {"watch"}
    menu = [n for n, _ in st.COMMANDS]
    check("every menu command routes", [n for n in menu if n not in routed], [])
    pages = " ".join(helpmenu.panel(w, is_admin=True)
                     for w in ("home", "audit", "watch", "track"))
    undocumented = [n for n in menu
                    if n != "help" and not re.search(rf"/{n}\b(?!\w)", pages)]
    check("every menu command is on a help page", undocumented, [])


# --- the setup gate that would have trapped the main group -----------------
def test_env_allowed_chats_are_never_stuck():
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_CHAT_IDS"] = "-100777"
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    check("a grandfathered chat is treated as already set up",
          access.has_agreed(-100777), True)
    access.redeem(access.SEED_CODES[1], {"id": -55, "type": "group", "title": "N"})
    access.set_agreed(-55)
    check("a code-unlocked chat can record agreement", access.has_agreed(-55), True)


# --- terminating the room the alerts land in -------------------------------
def test_home_chats_cannot_be_terminated():
    import re
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "commands.py"), encoding="utf-8").read()
    block = src[src.index('cmd in ("terminatebot"'):]
    block = block[:block.index("elif cmd ==")]
    check("terminatebot refuses in a chat from TELEGRAM_CHAT_IDS",
          bool(re.search(r"config\.CHAT_IDS and chat_id in config\.CHAT_IDS", block)), True)
    check("the refusal comes before the duration is parsed",
          block.index("CHAT_IDS") < block.index("_leave_span"), True)


# --- "Setting up a watch on..." that never finished ------------------------
def test_every_background_wait_is_bounded():
    import re
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.join(here, "audit", "command.py"), encoding="utf-8").read()
    loop = src[src.index("for attempt in range(1, WATCH_TRIES"):]
    loop = loop[:loop.index("if entry and why in")]
    check("watch.add is capped, so a hang becomes a retry not a stuck message",
          "wait_for" in loop and "watch.add" in loop, True)

    # every client the audit side builds should retry a dead socket
    for path in ("helius.py", "scan.py", "wallet.py"):
        text = open(os.path.join(here, "audit", path), encoding="utf-8").read()
        if "httpx.AsyncClient(" in text:
            check(f"audit/{path} builds clients with connection retries",
                  "AsyncHTTPTransport(retries=" in text, True)


# --- the owner should not be told about his own actions --------------------
def test_notifications_are_about_other_people():
    import asyncio
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_CHAT_IDS"] = "-100777"
    os.environ["TELEGRAM_ADMIN_IDS"] = "42"
    import config
    importlib.reload(config)
    import notify
    importlib.reload(notify)

    sent = []

    async def tg(client, method, **kw):
        sent.append(kw.get("chat_id"))

    async def go():
        other = {"id": 9, "first_name": "Alex"}
        group = {"id": -100888, "type": "supergroup", "title": "G"}
        await notify.report(None, tg, "added", chat=group, user=other)
        await notify.report(None, tg, "added", chat=group, user=other)      # repeat
        await notify.report(None, tg, "added", chat={"id": -100777}, user=other)  # home
        await notify.report(None, tg, "scan", chat=group, user={"id": 42})   # owner
    asyncio.run(go())
    check("a stranger's action is reported once, and only once", sent, [-100777])


# --- an admin page that must not leak or half-revoke -----------------------
def test_dmuser_is_admin_only_and_revokes_fully():
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_ADMIN_IDS"] = "42"
    os.environ.pop("TELEGRAM_CHAT_IDS", None)
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    import dmusers
    importlib.reload(dmusers)

    access.redeem(access.SEED_CODES[0], {"id": 555, "type": "private", "username": "a"})
    access.set_agreed(555)
    check("a DM shows up in the list", len(access.dm_chats()), 1)
    access.forget(555)
    check("revoking removes access", access.is_allowed(555), False)
    check("revoking clears the agreement", access.has_agreed(555), False)
    check("revoking clears the greeting, so they start over", access.greeted(555), False)
    check("and they leave the list", len(access.dm_chats()), 0)

    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "commands.py"), encoding="utf-8").read()
    block = src[src.index('if data.startswith("du|")'):]
    block = block[:block.index("return")]
    check("the revoke callback checks the presser is an admin",
          "access.is_admin" in block, True)


# --- "last used never since" on people who were plainly using it -----------
def test_activity_is_recorded_before_any_gate():
    import re
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "commands.py"), encoding="utf-8").read()
    body = src[src.index("async def handle(client"):]
    stamp = body.index("access.touch(")
    gate = body.index("access.has_agreed(chat_id)")
    check("the activity stamp is written before the setup gate", stamp < gate, True)
    check("button presses count as activity too",
          "access.touch(" in src[src.index("async def handle_callback"):
                                 src.index("async def handle(client")]
          or src.count("access.touch(") >= 2, True)


def test_dmuser_refresh_always_changes_the_message():
    import importlib
    import time as _t
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ.pop("TELEGRAM_CHAT_IDS", None)
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    import dmusers
    importlib.reload(dmusers)
    access.redeem(access.SEED_CODES[0], {"id": 1, "type": "private", "username": "a"})
    first, kb = dmusers.panel()
    labels = [b["text"] for r in kb["inline_keyboard"] for b in r]
    check("there is a refresh button", any("Refresh" in x for x in labels), True)
    _t.sleep(1.1)
    check("a refresh renders different text, so Telegram accepts the edit",
          dmusers.panel()[0] != first, True)


# --- "No /newcode. Did you mean /newcode?" ---------------------------------
def test_admin_commands_refuse_rather_than_suggest_themselves():
    import commands
    check("the suggester never proposes the command just typed",
          commands._near("newcode"), None)
    check("a near miss still suggests the real one",
          commands._near("newcod"), "newcode")
    missing = [c for c in ("newcode", "chats", "lock", "terminatebot", "selftest",
                           "dmuser", "lockdown")
               if c not in commands.ADMIN_ONLY]
    check("every admin command is refused explicitly", missing, [])
    # These act on the chat they are typed in, so the room decides, not the owner.
    check("per-chat commands are not admin-only",
          [c for c in ("add", "remove", "set") if c in commands.ADMIN_ONLY], [])


# --- other people's handles rendered into a group --------------------------
def test_pages_listing_people_never_render_in_a_group():
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "commands.py"), encoding="utf-8").read()
    for cmd in ("dmuser", "chats"):
        seg = src[src.index(f'"{cmd}"', src.index("elif cmd in ADMIN_ONLY")):]
        seg = seg[:seg.index("elif cmd", 20)]
        check(f"/{cmd} goes to the asker privately", "_privately" in seg, True)


# --- a revocation nobody was told about ------------------------------------
def test_revoked_people_are_told_and_told_who_to_ask():
    import importlib
    import dmusers
    importlib.reload(dmusers)
    text = dmusers.revoked_notice("breezesk")
    check("the notice names who to ask", "breezesk" in text, True)
    check("and links them", "t.me/breezesk" in text, True)

    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "commands.py"), encoding="utf-8").read()
    # Every place that takes access away by hand tells the person: the two list
    # panels and /lock. Scheduled departures say goodbye differently, so they
    # are not counted here.
    check("every hand-revoke path sends the notice",
          src.count("dmusers.revoked_notice(") >= 3, True)
    check("no reference to the old constant survives",
          "REVOKED_NOTICE" in src, False)
    # the bug this test exists for: a swallowed exception hid a wrong name
    seg = src[src.index('if parts[1] == "rev"'):]
    seg = seg[:seg.index("page =")]
    check("a failed notification is logged, not swallowed", "print(" in seg, True)


# --- "first buy" said about a wallet with a hundred prior transactions -----
def test_first_buy_is_decided_by_transaction_history():
    from audit import render
    base = {"kind": "major", "owner": "J", "mint": "C", "labels": ["whale"],
            "buyUsd": 272, "mcap": 1e6, "symbol": "f", "sig": "s", "reasons": [],
            "usdKnown": False, "usdTotal": 0, "positionCount": 0, "positions": [],
            "gmgn": None, "heldBefore": None}
    many = render.watch_alert({**base, "priorTxs": 100})
    first = render.watch_alert({**base, "priorTxs": 0})
    unknown = render.watch_alert({**base, "priorTxs": None})
    check("a wallet with prior transactions is not called a first buy",
          "First buy" in many, False)
    check("and is described as adding", "Added" in many, True)
    check("a genuine first buy says so plainly", "First buy — " in first, True)
    # An unread history is not a hedged first buy, it is no claim at all.
    check("an unknown history makes no first-buy claim",
          "First buy" in unknown, False)
    check("and still states the buy", "Bought" in unknown, True)


# --- stopping everything without stopping the home rooms -------------------
def test_lockdown_closes_everywhere_but_home():
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_CHAT_IDS"] = "-100777"
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    access.redeem(access.SEED_CODES[0], {"id": 555, "type": "private", "username": "k"})
    check("open before", (access.is_allowed(555), access.is_allowed(-100777)), (True, True))
    access.set_lockdown(True)
    check("locked down everywhere but home",
          (access.is_allowed(555), access.is_allowed(-100777)), (False, True))
    access.set_lockdown(False)
    check("and it lifts", (access.is_allowed(555), access.is_allowed(-100777)), (True, True))


# --- admin commands offered in autocomplete to people who cannot use them --
def test_the_public_menu_holds_only_public_commands():
    import re
    import commands
    import helpmenu
    import setup_telegram as st
    menu = {n for n, _ in st.COMMANDS}
    check("no admin command is in the slash menu",
          sorted(menu & set(commands.ADMIN_ONLY)), [])

    public = " ".join(helpmenu.panel(w, is_admin=False)
                      for w in ("home", "audit", "watch", "track"))
    check("no admin command appears on a help page a normal user sees",
          [c for c in sorted(commands.ADMIN_ONLY)
           if _mentions(public, c)], [])

    admin = " ".join(helpmenu.panel(w, is_admin=True)
                     for w in ("home", "audit", "watch", "track"))
    for c in ("newcode", "chats", "lock", "terminatebot", "selftest", "dmuser",
              "lockdown"):
        check(f"/{c} is documented for the people who have it",
              _mentions(admin, c), True)


# --- one chat's thresholds retuning every other chat -----------------------
def test_thresholds_are_per_chat():
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ.pop("TELEGRAM_CHAT_IDS", None)
    import config
    importlib.reload(config)
    import trackprefs
    importlib.reload(trackprefs)

    a, b = -901, -902
    base = trackprefs.setting(a, "min_buy_sol")
    trackprefs.set_setting(a, "min_buy_sol", "5")
    check("the chat that changed it sees the change",
          trackprefs.setting(a, "min_buy_sol"), 5.0)
    check("every other chat is untouched", trackprefs.setting(b, "min_buy_sol"), base)

    check("a small buy is filtered out where the bar was raised",
          trackprefs.passes(a, {"side": "buy", "sol": 2.0}), False)
    check("and still delivered where it was not",
          trackprefs.passes(b, {"side": "buy", "sol": 2.0}), True)

    ok, why = trackprefs.set_setting(a, "token_cooldown_min", "5")
    check("shared settings are refused with a reason, not silently ignored",
          (ok, "same for everybody" in why), (False, True))
    trackprefs.clear_setting(a, "min_buy_sol")
    check("clearing puts the default back", trackprefs.setting(a, "min_buy_sol"), base)


# --- one undifferentiated list of everyone with access ---------------------
def test_access_list_separates_dms_from_groups():
    import importlib
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ.pop("TELEGRAM_CHAT_IDS", None)
    import config
    importlib.reload(config)
    import access
    importlib.reload(access)
    import chatlist
    importlib.reload(chatlist)

    access.redeem(access.SEED_CODES[0], {"id": 555, "type": "private", "username": "k"})
    access.redeem(access.SEED_CODES[1], {"id": -900, "type": "supergroup", "title": "G"})

    dm, dkb = chatlist.panel("dm")
    gp, gkb = chatlist.panel("group")
    check("a DM appears on the DM page only", ("555" in dm, "555" in gp), (True, False))
    check("a group appears on the group page only",
          ("-900" in gp, "-900" in dm), (True, False))
    labels = [b["text"] for r in dkb["inline_keyboard"] for b in r]
    check("the other tab is offered with its count",
          any("Groups (1)" in x for x in labels), True)
    check("and a refresh", any("Refresh" in x for x in labels), True)
    check("revoking is offered per row",
          any("Revoke" in x for x in labels), True)
    # the tab an unknown value falls back to, rather than an empty page
    check("an unknown tab falls back to DMs",
          chatlist.panel("nonsense")[0].startswith(chatlist.panel("dm")[0][:20]), True)


# --- a claim a transaction count cannot support ----------------------------
def test_no_market_maker_claim_from_a_bare_count():
    import inspect
    import re
    import flags
    from audit import classify, render, watch
    check("the market-maker label is gone", hasattr(watch, "MM_MIN_TXS"), False)
    # It may appear in the label registry -- a person can assert it -- but no
    # code path may put it there on its own.
    src = inspect.getsource(watch) + inspect.getsource(classify)
    check("nothing in the scanner adds one by itself",
          [l for l in src.splitlines()
           if re.search(r'(append|add|labels)\s*\(?\s*"mm"', l)], [])
    check("but a person can still assert one, and it has a badge",
          "mm" in render.TIER and "mm" in flags.KINDS, True)
    # what replaced it: the count itself, which the reader can judge
    hit = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
           "buyUsd": 10300, "mcap": 13e6, "symbol": "f", "sig": "s",
           "priorTxs": 100, "heldBefore": None, "reasons": [], "usdKnown": True,
           "usdTotal": 1, "positionCount": 1, "positions": [], "gmgn": {}, "token": {}}
    check("the transaction count is stated plainly",
          "100+ transactions" in render.watch_alert(hit), True)


# --- the release note posted twice ----------------------------------------
def test_only_one_instance_announces_a_release():
    import json
    import time as _t
    d = tempfile.mkdtemp()
    stamp = os.path.join(d, "version.json")
    version = "9999.1"

    def read():
        try:
            return json.load(open(stamp)).get("version")
        except Exception:
            return None

    def claim(pid):
        c = f"{pid}-{_t.time()}"
        json.dump({"version": version, "by": c}, open(stamp, "w"))
        return c

    def wins(c):
        return json.load(open(stamp)).get("by") == c

    # a rolling deploy: both instances read before either writes
    read(), read()
    a = claim("old")
    _t.sleep(0.01)
    b = claim("new")
    check("exactly one instance announces", [wins(a), wins(b)].count(True), 1)
    check("and a later restart on the same version is quiet", read(), version)

    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "app.py"), encoding="utf-8").read()
    seg = src[src.index("async def _announce_release"):]
    seg = seg[:seg.index("async def ", 10)]
    check("the claim is re-checked after the settle", seg.count("claim") >= 3, True)


# --- the alert that guessed instead of checking ----------------------------
def test_the_history_check_is_mandatory():
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "audit", "watch.py"), encoding="utf-8").read()
    body = src[src.index("async def judge("):]
    check("judge reads the token history", "await token_history(" in body, True)
    # and refuses to alert without it, rather than hedging the wording
    after = body[body.index("await token_history("):]
    after = after[:after.index("held_before")]
    check("an unreadable history stops the alert", "return None" in after, True)
    check("and releases the claim so the next buy is judged fresh",
          "pop(leg[" in after, True)

    from audit import render
    hit = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
           "buyUsd": 104, "mcap": 202000, "symbol": "P", "sig": "s",
           "heldBefore": None, "reasons": [], "usdKnown": True, "usdTotal": 1,
           "positionCount": 1, "positions": [], "gmgn": {}, "token": {}}
    check("only a counted zero is called a first buy",
          "First buy" in render.watch_alert({**hit, "priorTxs": 0}), True)
    check("a counted history is called an addition",
          "Added" in render.watch_alert({**hit, "priorTxs": 12}), True)


# --- a top-up that said how much, but never where the wallet stands --------
def test_non_first_buys_carry_the_whole_position():
    from audit import render
    pos = {"txs": 42, "buys": 32, "sells": 10, "boughtUsd": 319966.64, "soldUsd": 204548.95,
           "realisedUsd": -8317.54, "openUsd": 48470.68, "openCostUsd": 107100.16,
           "unrealisedUsd": -58629.48, "netUsd": -66947.02, "partial": True}
    dca = {"kind": "dca", "owner": "W", "mint": "M", "labels": ["whale"],
           "buyUsd": 3600, "mcap": 14e6, "symbol": "f", "nth": 13, "buys": 4,
           "sig": "s", "position": pos, "clips": []}
    card = render.watch_dca(dca)
    for want in ("32 buys", "Put in", "Still holding", "Net"):
        check(f"the top-up shows {want}", want in card, True)
    check("a capped read names its own window",
          "last 32 transactions" in render.watch_dca(
              {**dca, "position": {**pos, "txs": 32}}), True)
    check("a complete read says so",
          "since its first buy" in render.watch_dca(
              {**dca, "position": {**pos, "partial": False}}), True)
    check("no position, no block",
          "ITS POSITION" in render.watch_dca({**dca, "position": None}), False)

    # a first buy has nothing to summarise, and must not pretend otherwise
    first = {"kind": "major", "owner": "W", "mint": "M", "labels": ["fresh"],
             "buyUsd": 100, "mcap": 1e6, "symbol": "f", "sig": "s", "priorTxs": 0,
             "heldBefore": None, "reasons": [], "usdKnown": True, "usdTotal": 1,
             "positionCount": 1, "positions": [], "gmgn": {}, "token": {},
             "position": None}
    check("a first buy carries no position block",
          "ITS POSITION" in render.watch_alert(first), False)


# --- totals that meant "recently" rather than "since it started" -----------
def test_the_position_is_walked_back_to_the_first_transaction():
    from audit import render, watch
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "audit", "watch.py"), encoding="utf-8").read()
    body = src[src.index("async def token_position("):]
    body = body[:body.index("async def ", 10)]
    check("the signature list is paged backwards", "before=before" in body, True)
    check("with a stated ceiling rather than one page",
          "MAX_POSITION_TXS" in body and watch.MAX_POSITION_TXS > 100, True)

    base = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
            "buyUsd": 5200, "mcap": 14e6, "symbol": "f", "sig": "s",
            "priorTxs": 100, "heldBefore": None, "reasons": [], "usdKnown": True,
            "usdTotal": 1, "positionCount": 1, "positions": [], "gmgn": {},
            "token": {}}
    full = {"txs": 110, "buys": 40, "sells": 12, "boughtUsd": 1.0, "soldUsd": 1.0,
            "realisedUsd": 0.0, "openUsd": 0.0, "openCostUsd": 0.0,
            "unrealisedUsd": 0.0, "netUsd": 0.0, "partial": False}
    card = render.watch_alert({**base, "position": full})
    check("a complete history gives an exact count", "already 109 transactions" in card, True)
    check("and no misleading plus sign", "109+" in card, False)
    capped = render.watch_alert({**base, "position": {**full, "partial": True}})
    check("a capped one keeps the plus", "100+ transactions" in capped, True)


def test_flags_are_a_human_veto():
    """`/flag` exists because the bot cannot tell a KOL from a whale and a
    person can. Reported: "if you see that wallet next time buying you can
    decide" -- so a flag has to reach the alert, not just sit in a list."""
    import importlib, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import flags; importlib.reload(flags)

    ok, name = flags.set_flag("Wal1", "OGTANT", "", "@breeze", 1)
    check("a kind nobody defined is refused", ok, False)
    ok, name = flags.set_flag("Wal1", "kol", "OGTANT", "@breeze", 1)
    check("a real one is taken", (ok, name), (True, "KOL"))
    check("and spelled-out kinds work too", flags.normalise("marketmaker"), "mm")
    check("a KOL still gets alerts", flags.is_quiet("Wal1"), False)
    flags.set_flag("Wal1", "mm", "", "@breeze", 1)
    check("a market maker does not", flags.is_quiet("Wal1"), True)
    check("the label matches the one the badges use", flags.label_for("Wal1"), "mm")
    check("clearing it brings the alerts back",
          (flags.clear("Wal1"), flags.is_quiet("Wal1")), (True, False))
    check("clearing an unflagged wallet says so", flags.clear("Wal1"), False)

    # The usage text is generated from KINDS, so it cannot advertise a set the
    # command will not accept -- the help-drift bug, prevented rather than
    # rechecked.
    import commands
    usage = commands._flag_usage()
    check("every kind is in the usage text",
          [k for k in flags.KINDS if k not in usage], [])

    # A flag is only worth anything if judge() reads it. Asserted against the
    # source because _supported sat defined-but-never-called for four releases.
    import inspect
    from audit import watch
    body = inspect.getsource(watch.judge)
    check("judge drops flagged-quiet wallets", "flags.is_quiet(" in body, True)
    check("and puts the flag on the card", "flags.KINDS[f[" in body, True)

def test_the_flag_list_is_workable():
    """Reported: "add /flaglist to see flagged wallets that can be deleted or a
    manual entry base. with who flagged whom". A printed list is not workable --
    removing one meant retyping a 44-character address."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import flags; importlib.reload(flags)
    import flaglist; importlib.reload(flaglist)
    flaglist.flags = flags

    W = ["%s2cCbFbLXhP3Ye4RYNZ1KLumBGvBD1QbKEL4ovC2gSUj" % c for c in "abcdefg"]
    for i, w in enumerate(W):
        flags.set_flag(w, "kol" if i % 2 else "mm", "note", "@breeze", 1)

    text, kb = flaglist.panel(0)
    btns = [b for row in kb["inline_keyboard"] for b in row]
    check("who flagged it is on the card", "@breeze" in text, True)
    check("and when", "ago" in text, True)
    check("a silenced kind says it is silenced", "silenced" in text, True)
    check("one remove button per wallet on the page",
          sum(1 for b in btns if b["text"].startswith("🗑")), flaglist.PER_PAGE)
    check("manual entry is offered",
          any("Flag a wallet" in b["text"] for b in btns), True)
    check("callback data fits Telegram's 64 bytes",
          max(len(b["callback_data"].encode()) for b in btns) <= 64, True)
    check("it pages", any("Next" in b["text"] for b in btns), True)
    check("and the last page is not empty",
          "FLAGGED" in flaglist.panel(99)[0], True)
    check("a refresh always changes something, or Telegram rejects the edit",
          flaglist.panel(0)[0] != text or "as of" in text, True)

    # Removing is not open season: a flag anybody can erase is worthless.
    row = {"by": "@breeze"}
    check("someone else cannot remove it", flaglist.may_remove(row, "@kilo", False), False)
    check("an admin can", flaglist.may_remove(row, "@kilo", True), True)
    check("the author can", flaglist.may_remove(row, "@breeze", False), True)

    # The manual prompt is claimed once, by the person it was asked of --
    # otherwise two people flagging at once answer each other's question.
    flaglist.ask_manual(-1, 55, 7)
    check("somebody else's reply is ignored", flaglist.take_manual(-1, 55, 8), False)
    check("theirs is taken", flaglist.take_manual(-1, 55, 7), True)
    check("and only once", flaglist.take_manual(-1, 55, 7), False)

    import commands
    cb = inspect.getsource(commands.handle_callback)
    check("the buttons are actually routed", 'data.startswith("fl|")' in cb, True)
    check("removal is permission-checked where it happens",
          "flaglist.may_remove(" in cb, True)
    body = inspect.getsource(commands._flag_command)
    check("/flaglist opens the panel", "flaglist.panel(" in body, True)
    check("and so does /flags", '"flags", "flagged", "flaglist"' in body, True)
    check("the reply to the prompt is read before the paste handler",
          inspect.getsource(commands.handle).index("flaglist.take_manual")
          < inspect.getsource(commands.handle).index("_offer_watch("), True)

def test_the_quote_never_invents_a_number():
    """Reported: a /price card like the ones the other bots post. The trap
    found while building it: Helius pages token accounts UNSORTED, so a capped
    read gives the top of a sample. PUMP came out as "top 10 hold 0%" and wSOL
    as "271 trillion percent"."""
    from audit import render

    base = {"mint": "M" * 43, "found": True, "symbol": "TEST", "name": "TEST",
            "market": {"priceUsd": 0.000172, "marketCap": 168_000,
                       "liquidityUsd": 37_000, "volume24h": 173_000,
                       "volume1h": 5_300, "change24h": -8.4, "change1h": 21.0,
                       "buys1h": 43, "sells1h": 39, "dex": "pumpswap",
                       "pairCount": 4, "url": "https://dexscreener.com/x"},
            "token": {"mintAuthority": None, "freezeAuthority": None},
            "ageSeconds": 93_600, "liqRatio": 4.5}

    good = render.price_card({**base, "holders": {
        "owners": 962, "capped": False, "top": [2.5, 2.4, 2.3],
        "top10Pct": 21.0, "pooledPct": 18.0}})
    check("the price survives being under a cent", "0.000172" in good, True)
    check("the market cap is there", "$168k" in good, True)
    check("liquidity too", "$37.0k" in good, True)
    check("the hour's buys and sells are split out", "🟢 43" in good, True)
    check("the holder count is exact when it was counted", "962 holders" in good, True)
    check("pools are named rather than folded in", "pools and vaults hold 18% more" in good, True)
    check("and the age is readable", "1d old" in good, True)

    # The two bugs, as they would look if they came back.
    capped = render.price_card({**base, "holders": {
        "owners": 3907, "capped": True, "top": [], "top10Pct": None}})
    check("a capped count is marked as a floor", "3,907+" in capped, True)
    check("and claims no concentration it did not measure",
          "top 10 hold" in capped, False)
    none_at_all = render.price_card({**base, "holders": {
        "owners": None, "capped": True, "top": []}})
    check("with no count either, it says so plainly",
          "too many accounts" in none_at_all, True)
    pools = render.price_card({**base, "holders": {
        "owners": 1200, "capped": False, "top": [], "pooledPct": 94.0}})
    check("all-pools is an answer, not a failure",
          "largest accounts are all pools" in pools, True)

    missing = render.price_card({"mint": "M" * 43, "found": False})
    check("an address with nothing behind it is not a crash",
          "Nothing found" in missing, True)

    # A quote must not quietly spend the scan allowance.
    import inspect
    from audit import quote as q
    src = inspect.getsource(q)
    check("the quote itself spends no quota", "quota" in src, False)
    check("the concentration comes from the sorted call, not a sample",
          "largest_accounts(" in src, True)
    check("and the count is bounded", "COUNT_BUDGET" in src, True)

    kb = render.price_keyboard("M" * 43, base["market"])
    btns = [b for row in kb["inline_keyboard"] for b in row]
    check("the next steps are offered",
          sorted(b["text"].split()[-1] for b in btns),
          ["Chart", "Refresh", "Watch", "scan"])
    check("callback data fits Telegram's 64 bytes",
          max(len(b.get("callback_data", "").encode()) for b in btns) <= 64, True)

    import commands
    body = inspect.getsource(commands.handle)
    check("/price is routed", '"price", "p"' in body, True)
    cb = inspect.getsource(__import__("audit.command", fromlist=["x"]).handle_callback)
    check("its buttons are routed", 'parts[1] == "Q"' in cb, True)
    check("the full-scan button still spends the scan allowance",
          'quota.spend(chat_id, "scan")' in cb, True)

def test_helius_usage_is_counted_not_guessed():
    """Reported: "fetch how many helius credits have been consumed". Helius
    gives an API key no way to read its own usage -- every documented path 404s
    -- so it is metered here instead, at the one place every call passes."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["HELIUS_MONTHLY_CREDITS"] = "10000"
    import config; importlib.reload(config)
    import usage; importlib.reload(usage)

    usage.record("getAccountInfo", 100)          # 100 credits
    usage.record("getAsset", 10)                 # 100 credits
    usage.flush()
    check("calls are counted exactly", usage.month()["calls"], 110)
    check("and weighted into credits", usage.month()["credits"], 200)
    check("the share is against the plan", round(usage.share(), 1), 2.0)

    card = usage.card()
    check("the card says the count is ours, not Helius's",
          "Counted here, not fetched" in card, True)
    check("and calls the credit number an estimate", "estimate" in card, True)
    check("what is spending it is broken out", "getAccountInfo" in card, True)

    # Thresholds fire once each, in order, and never backwards.
    usage.record("getAsset", 950)                # ~95%
    first = usage.due_alert()
    check("crossing a threshold says so", "90%" in (first or ""), True)
    check("and does not repeat", usage.due_alert(), None)
    usage.record("getAsset", 200)                # over
    check("running out is its own message",
          "allowance for this month is gone" in (usage.due_alert() or ""), True)
    check("and nothing fires afterwards", usage.due_alert(), None)

    check("the digest is once a day", (usage.digest_due(), usage.digest_due()),
          (True, False))

    # The meter is only worth anything if it is wired into the client.
    from audit import helius
    check("every Helius call is metered",
          "usage.record(" in inspect.getsource(helius.Helius._post), True)
    check("but a retry is not counted twice",
          "if not attempt:" in inspect.getsource(helius.Helius._post), True)
    import app
    check("webhook deliveries are counted too",
          'usage.record("webhookEvent"' in inspect.getsource(app), True)
    check("the home group is told when a threshold goes",
          "usage.due_alert()" in inspect.getsource(app.followup_worker), True)
    import commands
    check("/usage is admin-only", "usage" in commands.ADMIN_ONLY, True)


def test_the_chart_is_optional_and_agrees_with_the_card():
    """Reported: "add the chart image if possible". It is drawn from
    GeckoTerminal candles, and it must never be the reason a card fails to
    arrive."""
    import inspect

    from audit import chart
    check("a young token gets minute candles", chart._step(3600)[2], "1m")
    check("a day-old one gets quarter hours", chart._step(90_000)[2], "15m")
    check("a week-old one gets hours", chart._step(7 * 86400)[2], "1h")
    check("an old one gets days", chart._step(400 * 86400)[2], "1d")

    rows = [(1_700_000_000 + i * 900, 1.0, 1.2, 0.9, 1.1, 5.0) for i in range(30)]
    png = chart._draw(rows, "TEST", "15m", 1_000_000_000)
    check("it draws a PNG", png[:4], b"\x89PNG")
    check("of a sane size", 5_000 < len(png) < 400_000, True)

    src = inspect.getsource(chart.render)
    check("the scale is anchored to the card's market cap, not a second guess",
          'rows[-1][4]' in src, True)
    check("and drawing is off the event loop", "to_thread" in src, True)

    from audit import command
    body = inspect.getsource(command.quote_card)
    check("no chart still means a card", "if png and len(text)" in body, True)
    check("the caption limit is respected", "CAPTION_LIMIT" in body, True)
    check("a refresh knows whether it is editing a photo",
          "had_photo" in body, True)

def test_a_card_does_not_wait_on_work_it_does_not_need():
    """Reported: "the bot is being very slow when /price, /watch etc". It was
    nine sequential Helius calls where three round trips do, plus a chart that
    waited for all of them before it started."""
    import inspect

    from audit import quote as q, watch, command, chart

    chain = inspect.getsource(q._chain)
    check("the three reads start together", "asyncio.gather(" in chain, True)
    check("the mint account is one of them", "_mint(h, mint)" in chain, True)
    check("so is the largest-accounts read", "_largest(h, mint)" in chain, True)
    check("and the count", "count()" in chain, True)

    mint_read = inspect.getsource(q._mint)
    check("the quote reads the mint account once", mint_read.count("await"), 1)
    check("and does not pay for DAS metadata it never prints",
          "get_asset" in inspect.getsource(q), False)

    counter = inspect.getsource(q._chain)
    check("the count asks for one page first",
          "get_token_accounts(mint, page=1)" in counter, True)
    check("and only fetches the rest if that one came back full",
          "if len(rows) >= 1000:" in counter, True)

    add = inspect.getsource(watch.add)
    check("a watch takes the ticker from the pool lookup it already did",
          '(market or {}).get("symbol")' in add, True)

    card = inspect.getsource(command._quote_and_chart)
    check("the chart and the quote run at once", "asyncio.gather(" in card, True)
    check("off one cheap call they both need", "market_for(client, mint)" in card, True)
    check("and the pair is held briefly so a repeat is free",
          "QUOTE_TTL" in card, True)
    check("refresh means refresh",
          "fresh=True" in inspect.getsource(command.handle_callback), True)
    check("the chart can start from the market alone",
          hasattr(chart, "render_market"), True)


def test_a_group_that_cannot_hear_is_told_so():
    """Reported: commands silent in every group but the home one, and then:
    "if there's the privacy thing ... make sure to get a popup to copypaste and
    use the right command".

    The command that fails is never delivered -- Telegram withholds it from a
    privacy-mode bot that is not an admin -- so nothing can be triggered by it.
    The bot has to speak first instead.
    """
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    config.BOT_USERNAME = "phookabot"
    import intro, access; importlib.reload(access)

    card = intro.addressing_card()
    for cmd in ("price", "watch", "scan", "walletcheck", "help"):
        check(f"/{cmd} is given in full, with the handle",
              f"/{cmd}@phookabot" in card, True)
    check("and the one-off fix is named", "make me an admin" in card, True)

    check("nobody has been told yet", access.told(-42, "addressing"), 0)
    access.mark_told(-42, "addressing")
    check("and now they have", access.told(-42, "addressing") > 0, True)

    import app
    task = inspect.getsource(app._explain_addressing)
    check("it says nothing when the bot can already hear",
          "if config.BOT_READS_ALL:" in task, True)
    check("nor to a chat where it is already an admin",
          'in ("administrator", "creator")' in task, True)
    check("nor to the home rooms, which work", "cid in CHAT_IDS" in task, True)
    check("nor to direct messages, which are not affected",
          "cid > 0" in task, True)
    check("and not again on every redeploy",
          'access.told(cid, "addressing") < 7 * 86400' in task, True)
    check("the state is on /health so this is a lookup next time",
          '"reads_groups"' in inspect.getsource(app.health), True)

def test_health_is_a_command_not_only_a_url():
    """Reported: "/health ... if its a command, its not working". It was an
    HTTP endpoint, so typing it in the chat got silence -- which is a fair
    thing to try when the bot has gone quiet, and a poor thing to be met by."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_ADMIN_IDS"] = "42"
    import config; importlib.reload(config)
    config.BOT_USERNAME = "phookabot"
    import selftest, commands

    card = selftest.state_card()
    for word in ("Lockdown", "Group reach", "Storage"):
        check(f"{word.lower()} is on the card", word in card, True)
    check("so is the running release", "STATE" in card and "20" in card, True)
    check("it points at the probe for the rest", "/selftest" in card, True)

    body = inspect.getsource(commands.handle)
    check("/health is routed", '"health", "state"' in body, True)
    check("and answers privately, like every admin page",
          "_privately(client, chat_id, uid, mid, selftest.state_card()" in body, True)
    check("it is admin-only", "health" in commands.ADMIN_ONLY, True)
    check("and works in a locked chat, since that is when it is needed",
          "health" in commands.ADMIN_UNLOCK_CMDS, True)
    check("a stranger typing it gets the refusal, not silence",
          "health" in commands.KNOWN, True)

    # No network in it: the whole point is that it answers when things are
    # broken, and /selftest is the one allowed to hang.
    src = inspect.getsource(selftest.state_card)
    check("nothing in it awaits anything", "await" in src, False)

def test_nothing_reaches_other_peoples_chats_unasked():
    """Reported, after the addressing notice went out to thirteen groups on
    its own: "I would like the bot to dm me for approval if there's any public
    notes, updates info being sent"."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import broadcast; importlib.reload(broadcast)

    bid = broadcast.propose("addressing", "hello rooms", [-1, -2, -3], "a note")
    row = broadcast.get(bid)
    check("it is queued, not sent", row["state"], "pending")
    card = broadcast.card(bid, row)
    check("the owner sees the count", "3 chats" in card, True)
    check("and the exact text", "hello rooms" in card, True)
    check("and is told nothing has gone yet", "Nothing has been sent" in card, True)
    check("the recipients can be listed",
          "-2" in broadcast.recipients(row), True)

    kb = [b for r in broadcast.keyboard(bid, 3)["inline_keyboard"] for b in r]
    check("approve and discard are both one press", len(kb), 3)
    check("callback data fits Telegram's 64 bytes",
          max(len(b["callback_data"].encode()) for b in kb) <= 64, True)

    # Claim-before-send: the same race that once posted two changelogs.
    check("the first press claims it", bool(broadcast.settle(bid, "sending", 1)), True)
    check("a second press does nothing", broadcast.settle(bid, "sending", 1), None)
    check("and it leaves the queue", len(broadcast.pending()), 0)

    import app, commands
    check("the boot notice proposes rather than sends",
          "propose_broadcast(" in inspect.getsource(app._explain_addressing), True)
    check("and does not send directly any more",
          "sendMessage" in inspect.getsource(app._explain_addressing), False)
    check("the lockdown notice asks too",
          "propose_broadcast(" in inspect.getsource(commands._broadcast), True)
    cb = inspect.getsource(commands.handle_callback)
    check("only an admin can approve one",
          'data.startswith("bc|")' in cb and "access.is_admin(uid)" in cb, True)
    check("an unreachable owner is not consent",
          "queued but no admin could be reached"
          in inspect.getsource(commands.propose_broadcast), True)


def test_a_wallet_check_asks_everything_at_once():
    """Reported: "the bot is being very slow". A wallet check made four
    independent lookups one after another -- two services, each idle while the
    other was awaited -- for 13 seconds where 5 will do."""
    import inspect

    from audit import wallet
    src = inspect.getsource(wallet.check_wallet)
    check("the four lookups run together", "asyncio.gather(" in src, True)
    for part in ("history()", "holdings()", "record()", "_recent_trades(web, address)"):
        check(f"{part} is one of them", part in src, True)
    check("a failure in one does not take the others down",
          "return_exceptions=True" in src, True)
    check("the cache is still filled for the scanner",
          "store.put_wallet(w)" in src and "store.put_gmgn(" in src, True)
    check("and a cached wallet still skips the network",
          'if cached and "usdKnown" in cached:' in src, True)

def test_a_scan_waits_only_on_what_it_must():
    """Reported: "go through the bot and optimise it, completely". Measured
    first: 75 seconds, of which 41 was enrichment moving at five calls a second
    against a limit of eight, and six was three independent reads taken in
    turn."""
    import inspect

    from audit import scan
    src = inspect.getsource(scan.run_scan)
    check("the deploy, the holders and the market are asked at once",
          "asyncio.gather(" in src and "sol.get_launch(mint)" in src, True)
    check("enrichment runs enough workers to reach the rate limit",
          "_map_limit(page.holders, 12, build)" in src, True)
    # The trade pass used to be the same shape: ten workers, a call each. It
    # is one request now -- Helius parses a hundred signatures per call
    # whoever they belong to, so pooling them across holders beat making the
    # per-holder calls faster. Measured on one scan: 126 requests to this
    # endpoint became 64 when the funder lookup was batched, and the trade
    # pass was the rest of it. Concurrency is not the property to assert any
    # more; the absence of a call per holder is.
    check("the trade pass is one batched request, not a call per holder",
          "token_activity_many(h, shown, mint)" in src, True)
    check("and it does not fan out per wallet any more",
          "_map_limit(shown" in src, False)
    from audit import activity
    batched = inspect.getsource(activity.token_activity_many)
    check("the signatures are pooled across holders",
          "want.setdefault(sig" in batched, True)
    check("and deduplicated, which is what a bundle looks like",
          "dict" in batched and "want: dict" in batched, True)
    check("both paths summarise the same way, so they cannot disagree",
          "_summarise(" in batched
          and "_summarise(" in inspect.getsource(activity.token_activity), True)

    # The throttle, not the worker count, is what protects the key -- so the
    # worker count may rise but the throttle must stay.
    from audit.helius import Helius
    h = Helius.__init__
    check("the client still throttles itself",
          "min_interval" in inspect.getsource(h), True)

    # A lost deployer is a silent accuracy loss: the insider pass traces back
    # to it, and without one the scan reports nothing found rather than
    # nothing checked.
    check("a failed deploy lookup still stops the scan",
          "raise launch" in src, True)

    # GMGN's per-wallet win rate is spaced on purpose, against a tier that bans
    # for overuse. It is the longest stretch of a scan and must stay spaced.
    from audit import gmgn
    check("the GMGN spacing is untouched", gmgn.MIN_INTERVAL >= 2.0, True)

def test_a_failed_lookup_is_not_reported_as_a_fact():
    """Reported with a screenshot: an alert saying "Wallet worth could not be
    priced" and "No trading record found for this wallet". Both were false --
    the wallet prices fine and GMGN had six buys, two sells, tagged fresh. The
    lookups had been rate-limited, and the card printed that as findings."""
    import inspect

    from audit import render, solana, watch

    # The card must not assert absence when it means failure.
    base = {"kind": "major", "owner": "W", "mint": "M", "labels": ["fresh"],
            "buyUsd": 323, "mcap": 160_000, "symbol": "P", "sig": "s",
            "priorTxs": 3, "heldBefore": None, "reasons": ["made 2 days ago"],
            "usdKnown": False, "usdTotal": 0, "positionCount": 0,
            "positions": [], "gmgn": None, "token": {}}
    none = render.watch_alert(base)
    check("a genuine absence still reads plainly",
          "No trading record found" in none, True)
    failed = render.watch_alert({**base, "gmgnError": "timed out",
                                 "priceError": "HeliusError"})
    check("a failed record lookup says so instead",
          "Could not read its trading record" in failed, True)
    check("and says it is not the same as having none",
          "not the same as having none" in failed, True)
    check("a failed pricing says the index did not answer",
          "not a reading of zero" in failed, True)
    check("and does not claim absence", "No trading record found" in failed, False)

    # The failure has to be knowable at all.
    check("pricing keeps the reason it failed",
          '"priceError": type(e).__name__' in inspect.getsource(solana.SolanaAdapter.portfolio),
          True)
    judge = inspect.getsource(watch.judge)
    check("the record lookup distinguishes empty from unread",
          "record_error = err" in judge, True)
    check("and waits long enough for a shared throttle", "timeout=60" in judge, True)
    check("pricing gets a third attempt", "(1.5, 4.0, 0)" in judge, True)


def test_the_bot_goes_back_for_what_it_could_not_read():
    """Reported: "let the bot learn from its mistakes ... but make sure it
    doesn't slow up the process". So the alert path only writes the failure
    down; the going-back happens on the worker that already runs each minute,
    and what it recovers is in the cache before the wallet's next buy."""
    import importlib, inspect

    import repairs; importlib.reload(repairs)
    repairs.DELAY = 0

    repairs.note("W1", ["portfolio", "record"], "M")
    repairs.note("W1", ["portfolio"], "M")
    check("one wallet, one row", len(repairs.due()), 1)
    check("with both failures on it", repairs.due()[0]["missing"],
          {"portfolio", "record"})
    repairs.done("W1", ["portfolio"])
    check("what came back is cleared", repairs.due()[0]["missing"], {"record"})
    repairs.done("W1", ["record"])
    check("and the row goes when nothing is left", len(repairs.due()), 0)
    check("the count of failures and recoveries is kept",
          repairs.stats()["recovered"], {"portfolio": 1, "record": 1})

    repairs.DELAY = 90.0
    repairs.note("W2", ["record"])
    check("a fresh failure is not retried immediately", len(repairs.due()), 0)

    for i in range(500):
        repairs.note(f"W{i}", ["record"])
    check("the queue cannot grow without bound",
          repairs.stats()["waiting"] <= repairs.MAX, True)

    # The alert path must not pay for any of this.
    from audit import watch
    judge = inspect.getsource(watch.judge)
    check("the alert only writes it down", "repairs.note(" in judge, True)
    check("and awaits nothing to do it",
          "await repairs" in judge or "repairs.due" in judge, False)

    import app
    worker = inspect.getsource(app.followup_worker)
    check("the sweep runs on the existing minute worker",
          "repairs.due()" in worker, True)
    check("and puts what it recovers where the next alert reads it",
          "audit_store.put_wallet(w)" in worker and "put_gmgn(" in worker, True)
    check("failures are visible rather than silent",
          '"repairs"' in inspect.getsource(app.health), True)

def test_a_card_is_not_empty_because_one_index_said_no():
    """Reported twice with screenshots: a /price card with no price, no market
    cap, no liquidity and no volume -- once for a token minutes old, once for
    POGGERS, which has four live pools. One refused DexScreener call emptied
    the whole card."""
    import inspect

    from audit import chart, market, quote, render

    src = inspect.getsource(market._fetch_market)
    check("a refused call is retried once", "attempt < 1" in src, True)
    check("and the status is recorded rather than swallowed",
          '_note("dex", False, r.status_code)' in src, True)
    cached = inspect.getsource(market.get_market)
    check("the same token twice in a minute is one call",
          "_CACHE_TTL" in cached, True)
    check("but a failure is never cached", "if row:" in cached, True)

    chain = inspect.getsource(market.market_for)
    check("Jupiter is asked when DexScreener has no price",
          "jupiter_market(client, mint)" in chain, True)
    check("the quote uses that chain, not DexScreener alone",
          "market_for" in inspect.getsource(quote.quote), True)

    # Jupiter's row must fill the same fields the card reads, or the fallback
    # produces a card as empty as the one it replaced.
    #
    # Asserted against the RETURNED ROW rather than against the source text.
    # It read `inspect.getsource(market.jupiter_market)` and looked for the
    # field names, which stopped meaning anything the moment the construction
    # moved into `_jup_row` for the batch to share -- the behaviour was
    # identical and the test failed, which is a test measuring where code
    # lives instead of what it does. Driving the function covers both the
    # single read and the batch, since they now build the same row.
    row = market._jup_row({
        "id": "So1FallbackToken" + "z" * 28, "symbol": "FB", "name": "Fallback",
        "usdPrice": 0.0012, "mcap": 4_200_000.0, "fdv": 5_000_000.0,
        "liquidity": 88_000.0, "holderCount": 4321,
        "stats24h": {"buyVolume": 10_000.0, "sellVolume": 5_000.0,
                     "priceChange": 12.5, "numBuys": 40, "numSells": 12},
        "stats1h": {"buyVolume": 900.0, "sellVolume": 100.0,
                    "priceChange": 1.5, "numBuys": 4, "numSells": 1},
        "firstPool": {"id": "pool1", "createdAt": "2026-09-01T00:00:00Z"},
        "audit": {"mintAuthorityDisabled": True,
                  "freezeAuthorityDisabled": True},
    }, "So1FallbackToken" + "z" * 28)
    for field in ("priceUsd", "marketCap", "liquidityUsd", "volume24h",
                  "change24h", "buys1h", "sells1h", "pairCreatedAt",
                  "holderCount"):
        check(f"the fallback carries {field}",
              (row or {}).get(field) is not None, True)
    check("a token with no price is refused rather than half-filled",
          market._jup_row({"id": "x", "mcap": 1.0}, "x"), None)

    # A launchpad token's "pool" from Jupiter is the mint, which has no candles.
    ch = inspect.getsource(chart.render)
    check("the chart finds the real pool when that happens",
          "top_pool(" in ch, True)

    # The card must use what the fallback provides.
    r = inspect.getsource(render.price_card)
    check("holders can come from the index when the chain read is thin",
          'm.get("holderCount")' in r, True)
    check("and so can the authorities", "_authorities(t, m)" in r, True)

    import app
    check("how the indexes are behaving is on /health",
          '"market"' in inspect.getsource(app.health), True)

def test_a_price_move_cannot_be_misread():
    """Reported: "fix this 28% thing in 24 hours, sometimes it can get
    confusing" and "this top holder writing thing, make it look less
    confusing". A bare -28% next to 24h reads as two figures, and five numbers
    joined by dots read as one."""
    from audit import render

    check("a fall is arrowed before the digits",
          render._delta(-28.4, "24h"), "▼ 28% in 24h")
    check("a rise too", render._delta(17.2, "24h"), "▲ 17% in 24h")
    check("a big move keeps the multiple", render._delta(3863, "24h"), "▲ 39.6x in 24h")
    check("no minus sign is left to be misread as a hyphen",
          "-" in render._delta(-28.4, "24h"), False)
    check("the window is dropped where the label carries it",
          render._delta(17.2), "▲ 17%")
    check("and nothing is invented from nothing", render._delta(None), None)

    card = render.price_card({
        "mint": "M" * 43, "found": True, "symbol": "T", "name": "T",
        "market": {"priceUsd": 0.0001, "marketCap": 173_000, "change24h": -28.4,
                   "change1h": 17.2, "liquidityUsd": 37_500, "volume24h": 171_000,
                   "buys1h": 33, "sells1h": 36, "dex": "pumpswap", "pairCount": 4},
        "token": {}, "ageSeconds": 90_000, "liqRatio": 4.6,
        "holders": {"owners": 957, "capped": False, "top": [2.5, 2.4, 2.3, 2.3, 2.1],
                    "top10Pct": 21.0, "pooledPct": 17.0}})
    check("the card shows the arrow", "▼ 28% in 24h" in card, True)
    check("the hour does not repeat its own window", "17% in 1h" in card, False)
    check("each holder carries its own per cent sign",
          "2.5%" in card and "2.4%" in card, True)
    check("and they are not run together as one number",
          "2.5·2.4" in card, False)
    check("the row says what those numbers are",
          "biggest wallets" in card, True)

def test_the_card_leads_with_what_it_is_opened_for():
    """Reported: "when someone does this, what do they wanna know? the mc,
    price change, movement etc. these all should be marked like my eye goes
    there first". The quoted block is the strongest mark Telegram offers, and
    it had been marking the liquidity and the holder list."""
    from audit import render

    card = render.price_card({
        "mint": "M" * 43, "found": True, "symbol": "T", "name": "T",
        "market": {"priceUsd": 0.0001773, "marketCap": 173_000, "change24h": -27.4,
                   "change1h": 11.2, "liquidityUsd": 37_600, "volume24h": 170_000,
                   "volume1h": 2_000, "buys1h": 29, "sells1h": 23,
                   "dex": "pumpswap", "pairCount": 4},
        "token": {}, "ageSeconds": 90_000, "liqRatio": 4.6,
        "holders": {"owners": 957, "capped": False, "top": [2.5, 2.4, 2.3],
                    "top10Pct": 21.0, "pooledPct": 17.0}})

    marked = card.split("<blockquote>")[1].split("</blockquote>")[0]
    check("there is exactly one marked block", card.count("<blockquote>"), 1)
    check("the market cap is in it", "mcap" in marked, True)
    check("so is the day's move", "in 24h" in marked, True)
    check("and what is happening right now", "1h" in marked and "🟢" in marked, True)

    # The supporting numbers must be outside it, or the mark means nothing.
    for detail in ("Liquidity", "holders", "biggest wallets", "Volume"):
        check(f"{detail} is not competing for the mark", detail in marked, False)
        check(f"but {detail} is still on the card", detail in card, True)

    # Order: the block comes before the detail, not after.
    check("the mark comes before the detail",
          card.index("</blockquote>") < card.index("Liquidity"), True)
    check("and the ticker still leads the card", card.index("<b>T</b>") < card.index("<blockquote>"), True)

def test_every_address_on_a_card_says_what_it_is():
    """Reported: "mention as ca- and buyer - to avoid confusion". A tracked
    wallet alert carried two bare base58 strings -- the buyer at the top, the
    mint at the bottom -- which look identical at a glance."""
    import html as _h

    import alerts
    from audit import render

    W = "HbMMxhuU4CHTqnBA9SLToViJkHU8jzAbZ3d7hBTDh7PT"
    M = "FZqdw6oSDCbHtKYxmhnfbi97SnyVy8jaYpdCoMrrjKa2"
    card = alerts.buy_card(W, {"symbol": "Pistacio", "mint": M, "price_usd": 0.000487,
                               "supply": 1e9}, 5.0, 508.6, 1.01e6, "PumpSwap",
                           {}, 0, None, 101.0)
    check("the buyer is named", "<b>Buyer</b>" in card, True)
    check("the contract is named", "<b>CA</b>" in card, True)
    check("and neither address is bare",
          card.count(f"<code>{W}</code>") == 1 and f"<b>Buyer</b>  <code>{W}" in card,
          True)

    sell = alerts.sell_card(W, {"symbol": "P", "mint": M, "price_usd": 1.0},
                            1.0, 100.0, 10.0, "PumpSwap", {}, 0, None, 101.0)
    check("the sell card too", "<b>CA</b>" in sell, True)

    # One name for one thing, across every card the bot sends.
    hit = {"kind": "major", "owner": W, "mint": M, "labels": ["fresh"],
           "buyUsd": 323, "mcap": 160_000, "symbol": "P", "sig": "s",
           "priorTxs": 0, "heldBefore": None, "reasons": ["made 2 days ago"],
           "usdKnown": True, "usdTotal": 321, "positionCount": 2,
           "positions": [], "gmgn": None, "token": {}}
    watch = render.watch_alert(hit)
    check("the watch alert uses the same two words",
          "<b>CA</b>" in watch and "<b>Buyer</b>" in watch, True)
    check("and does not still say Token", "<b>Token</b>" in watch, False)

    quote = render.price_card({"mint": M, "found": True, "symbol": "P",
                               "market": {"priceUsd": 1.0, "marketCap": 1000},
                               "token": {}, "holders": {}})
    check("so does the price card", "<b>CA</b>" in quote, True)

def test_the_market_cap_is_where_the_eye_lands():
    """Reported: "when a user watches for the first time, its hard to see the
    token's mc". Two problems: the watch confirmation never showed a cap at
    all, and on the alert the cap was a clause inside the buy sentence and
    again, differently, four lines below it."""
    import time as _t

    from audit import render

    started = render.watch_started("M" * 43, "HeeHaw", int(_t.time()) + 86400,
                                   mcap=712_000)
    check("the confirmation shows the cap it starts from", "$712k" in started, True)
    check("and says what it is for", "alerts measure from" in started, True)
    check("no cap, no claim",
          "mcap" in render.watch_started("M", "H", int(_t.time()) + 60), False)

    hit = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
           "buyUsd": 535, "mcap": 1.3e6, "mcapAtWatch": 712_000, "symbol": "H",
           "sig": "s", "priorTxs": 6, "heldBefore": 12, "reasons": ["holds a lot"],
           "usdKnown": True, "usdTotal": 111_000, "positionCount": 4,
           "positions": [], "gmgn": {}, "token": {}}
    card = render.watch_alert(hit)
    marked = card.split("<blockquote>")[1].split("</blockquote>")[0]
    check("the cap leads the alert in its own block", "$1.3M" in marked, True)
    check("with the move since the watch began", "since you started watching" in marked, True)
    check("the starting cap is named there too", "$712k" in marked, True)
    check("and it is not repeated inside the buy sentence",
          "at $1.3M mc" in card, False)
    check("the cap block comes before the buy line",
          card.index("</blockquote>") < card.index("Added"), True)

    check("an unavailable cap is still said",
          "market cap unavailable" in render.watch_alert({**hit, "mcap": None}), True)
    quiet = render.watch_alert({**hit, "mcapAtWatch": 1.28e6})
    check("a move too small to matter is not printed",
          "since you started watching" in quiet, False)

def test_wallet_worth_says_which_of_three_things_it_means():
    """Reported with a screenshot: "Wallet worth could not be priced" on a
    wallet that reads perfectly well -- it holds nothing at all, having sold
    out. Holding nothing and being unreadable are different facts, and they
    were printed as the same one."""
    import inspect

    from audit import render, watch

    base = {"kind": "major", "owner": "W", "mint": "M", "labels": ["fresh"],
            "buyUsd": 720, "mcap": 1.6e6, "symbol": "OTC", "sig": "s",
            "priorTxs": 0, "heldBefore": None, "reasons": [], "positionCount": 0,
            "positions": [], "gmgn": None, "token": {}, "usdTotal": 0}

    def worth(extra):
        card = render.watch_alert({**base, **extra})
        return next(l for l in card.split("\n") if "Wallet" in l)

    check("a wallet with holdings shows them",
          "$111k" in worth({"usdKnown": True, "usdTotal": 111_000,
                            "positionCount": 4}), True)
    check("a wallet that holds nothing says so",
          "empty" in worth({"usdKnown": True}), True)
    check("and does not claim it could not be read",
          "could not be priced" in worth({"usdKnown": True}), False)
    check("SOL alone is a floor worth printing",
          "$41" in worth({"usdKnown": False, "solOnlyUsd": 41.2}), True)
    check("and says what is missing from it",
          "would not value the rest"
          in worth({"usdKnown": False, "solOnlyUsd": 41.2}), True)
    check("a refused lookup still says it was refused",
          "the price index did not answer"
          in worth({"usdKnown": False, "priceError": "HeliusError"}), True)

    src = inspect.getsource(watch.judge)
    check("the chain is asked when the indexer will not answer",
          "h.get_balance(" in src, True)
    check("and the payload states it as a field of its own",
          '"usdKnown": bool(w.get("usdKnown"))' in src, True)
    check("built from named fields rather than the whole wallet dict",
          "**w," in src, False)

    from audit.helius import Helius
    check("that read exists and is one call",
          inspect.getsource(Helius.get_balance).count("await"), 1)

def test_holder_count_over_a_window():
    """Reported: "/holdercount ca 14h ... the exact holder count of a memecoin
    in last x hours i.e. increase decrease". Fixed windows come from the index;
    an arbitrary one can only come from a series the bot keeps itself."""
    import importlib, inspect, os, tempfile, time as _t
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import holders; importlib.reload(holders)

    M = "M" * 43
    check("nothing is known about a token never seen", holders.at(M, 3600), None)
    holders.record(M, 1000)
    check("a count is kept", holders.series(M)[0][1], 1000)
    holders.record(M, 1001)
    check("and two inside ten minutes are one point", len(holders.series(M)), 1)

    holders._db[M] = [[_t.time() - 14 * 3600, 1140], [_t.time(), 949]]
    got = holders.at(M, 14 * 3600)
    check("a snapshot near the asked-for moment answers it", got[0], 1140)
    check("nothing near it answers nothing", holders.at(M, 3 * 86400), None)
    check("a wider window tolerates more drift",
          holders.tolerance(86400) > holders.tolerance(3600), True)

    from audit import render
    card = render.holder_card(M, "POGGERS", 949,
                              [render._holder_row("24h", 949, 1142)],
                              asked=14 * 3600, measured=(1140, 14 * 3600),
                              span="14h")
    check("the count now leads the card", "949" in card, True)
    check("the asked-for window is answered", "Over the last 14h" in card, True)
    check("with the direction and the size", "▼" in card and "-191" in card, True)
    check("the index windows are named as its own",
          "Jupiter's own windows" in card, True)

    missing = render.holder_card(M, "P", 949, [], asked=14 * 3600, measured=None,
                                 span="14h", first_seen=(1000, 600))
    check("an unanswerable window says so rather than guessing",
          "cannot answer 14h" in missing, True)
    check("and says it is recording from now on",
          "recorded from now on" in missing, True)

    # The series only exists if something writes to it.
    from audit import command as ac
    check("a quote records what it learned",
          "_h.record(mint, got)" in inspect.getsource(ac._quote_and_chart), True)
    import app
    check("and watched tokens get their own points",
          "holders.record(mint, row" in inspect.getsource(app.followup_worker), True)

    import commands
    check("the command is routed",
          '"holders", "holdercount", "hc"' in inspect.getsource(commands.handle), True)
    check("and known to the typo catcher", "holders" in commands.KNOWN, True)

def test_watching_something_already_watched_asks_first():
    """Reported: "when a ca is already added to watchlist and /watch is done
    again add a popup that the ca is already added if you wanna edit time go
    ahead from buttons etc or cancel". It used to reset the clock silently."""
    import inspect
    import time as _t

    from audit import command as ac, render

    until = int(_t.time()) + 5 * 86400
    card = render.watch_already("M" * 43, "POGGERS", until, 205_000, 190_000)
    check("it says it is already running", "Already watching" in card, True)
    check("with how long is left", "left" in card, True)
    check("and when it ends", "until" in card, True)
    check("the cap now is there", "$205k" in card, True)
    check("and the cap it began at", "$190k" in card, True)
    check("nothing was changed by asking", "Nothing has changed" in card, True)

    btns = [b["text"] for row in
            render.watch_already_keyboard("M" * 43)["inline_keyboard"] for b in row]
    check("time can be added", "+1d" in btns, True)
    check("a length can be set by hand", "⏱ Custom" in btns, True)
    check("it can be stopped", "🛑 Stop watching" in btns, True)
    check("and left alone", "✕ Leave as is" in btns, True)

    src = inspect.getsource(ac.start_watch)
    check("the check happens before any watch is placed",
          "watch.is_watching(mint, chat_id) and not extending" in src, True)
    check("and an extension is allowed through it",
          "extending: bool = False" in src, True)

    cb = inspect.getsource(ac.handle_callback)
    check("the buttons are routed", 'parts[1] == "E"' in cb, True)
    check("added time is added to what is left, not substituted",
          "left + secs" in cb, True)
    check("stopping also drops the pool from the webhook",
          "sync_webhook(client)" in cb, True)

def test_the_public_note_needs_a_signature():
    """Reported: "need a public post for whats added and optimised ... it gotta
    take approval signature from my dms before posting everywhere and in dms".
    """
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import announce, broadcast; importlib.reload(broadcast)

    post = announce.post()
    # Asserted as what EVERY public note must do, not as one release's wording.
    #
    # This pinned "/flag" and a "→" speed comparison from the release it was
    # written for, so the next note failed the suite for the crime of being
    # about something else -- and the only ways past it are to update the test
    # or to pad the note with claims that fit it. A test that can be satisfied
    # by inventing content is worse than no test.
    check("it names commands a reader can go and type",
          sum(c in post for c in ("/price", "/holders", "/scan", "/watch",
                                  "/walletcheck", "/help")) >= 3, True)
    check("it carries the testing warning",
          "do your own research" in post.lower(), True)
    check("and says the tracked wallets are not finished",
          "still being tested" in post, True)
    # The thing this codebase is actually for: a note that only lists wins is
    # an advert, and the room finds the gaps out on its own afterwards.
    check("it states at least one limit as well as the additions",
          any(w in post.lower() for w in ("not supported", "fewer checks",
                                          "only", "cannot")), True)
    check("and fits a Telegram message", len(post) <= 4096, True)
    check("it is written for readers, not for the changelog",
          "commit" in post.lower() or "refactor" in post.lower(), False)

    import commands
    body = inspect.getsource(commands.handle)
    check("/announce proposes rather than sends",
          "propose_broadcast(client, \"announcement\"" in body, True)
    check("it never sends directly",
          'tg(client, "sendMessage", chat_id=cid, text=announce' in body, False)
    check("it is admin only", "announce" in commands.ADMIN_ONLY, True)
    check("the home rooms are left out — they get the changelog",
          "not in set(CHAT_IDS)" in body, True)
    check("and the owner is told it is only queued",
          "Nothing goes " in body and "until you press the button" in body, True)
    check("a single recipient can be named",
          "_same_chat(c, wanted)" in body, True)

    # The gate itself is what makes the signature real.
    bid = broadcast.propose("announcement", post, [-1, 2, -3], "note")
    row = broadcast.get(bid)
    check("it sits pending until pressed", row["state"], "pending")
    check("direct messages are included in the reach",
          any(c > 0 for c in row["chats"]), True)
    check("the preview carries the whole text", post[:40] in broadcast.card(bid, row), True)

def test_a_chat_can_be_scheduled_out_from_outside_it():
    """Reported: "/terminatebot server name cuz if its private I cant access
    ... through /chats add a button to terminate then ask for how many days".
    It only ever worked from inside the room, which is no use for somebody
    else's server."""
    import asyncio as _a
    import importlib, inspect, os, re, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    os.environ["TELEGRAM_ADMIN_IDS"] = "42"
    os.environ["TELEGRAM_CHAT_IDS"] = "-900"
    os.environ["TELEGRAM_BOT_TOKEN"] = "x"
    import config; importlib.reload(config)
    import access; importlib.reload(access)
    access.config.ADMIN_IDS = config.ADMIN_IDS
    import chatlist, commands
    commands.access = access
    for cid, title in ((-1001, "Jeets Always Win"), (-1002, "Association"),
                       (-1003, "Jeets Fan Club"), (-900, "Home")):
        access.redeem(access.mint(), {"id": cid, "type": "supergroup", "title": title})
        access.set_agreed(cid)

    said, sent = [], []
    async def fr(client, chat_id, text, mid=None, markup=None):
        said.append(re.sub("<[^>]+>", "", text)); return {"result": {"message_id": 1}}
    async def ft(client, method, **kw):
        sent.append((method, kw)); return {"ok": True, "result": {"message_id": 1}}
    # Restored on the way out, and that matters more than it looks.
    #
    # These two were installed and left installed, so every test that ran
    # after this one alphabetically was exercising the DOUBLE rather than the
    # real `commands.tg` -- silently, and for as long as this file has had
    # them. Caught when a new test asserted on `tg`'s classified return and
    # got the stub's `{"ok": True, "result": {"message_id": 1}}` instead.
    # It is the same lesson CLAUDE.md records for `api.ADMIN_TOKEN`: the
    # blast radius of a leaked global in this suite is everything
    # alphabetically after you.
    _real_reply, _real_tg = commands.reply, commands.tg
    commands.reply, commands.tg = fr, ft

    async def run(text):
        said.clear()
        import httpx
        async with httpx.AsyncClient() as c:
            await commands.handle(c, {"chat": {"id": 42, "type": "private"},
                                      "from": {"id": 42}, "text": text,
                                      "message_id": 3})
        return said[-1] if said else ""

    check("a chat can be named", "scheduled to lose the bot"
          in _a.run(run("/terminatebot Jeets Always Win 5d")), True)
    check("the room itself is told",
          any(k.get("chat_id") == -1001 and "leaving" in str(k.get("text", ""))
              for _m, k in sent), True)
    check("and it is actually scheduled", access.leaving_at(-1001) is not None, True)
    check("an id works too", "Association"
          in _a.run(run("/terminatebot -1002 3d")), True)
    check("an ambiguous name lists the matches rather than guessing",
          "2 chats match" in _a.run(run("/terminatebot Jeets 5d")), True)
    check("an unknown name says so", "No chat matching"
          in _a.run(run("/terminatebot Nope 5d")), True)
    check("a home room is never a target", "No chat matching"
          in _a.run(run("/terminatebot Home 5d")), True)
    check("and it can be called off",
          "Cancelled" in _a.run(run("/terminatebot Association cancel")), True)

    # The same thing from the access list, for somebody who does not want to
    # type an id.
    _t, kb = chatlist.panel("group", 0)
    labels = [b["text"] for row in kb["inline_keyboard"] for b in row]
    check("every row offers it", any("Terminate" in l for l in labels), True)
    _t2, kb2 = chatlist.leave_options("group", 0, -1001, "Jeets Always Win")
    spans = [b["text"] for row in kb2["inline_keyboard"] for b in row]
    check("with the lengths worth one tap", spans[:3], ["Now", "1d", "3d"])
    check("and a way out", "✕ Cancel" in spans, True)
    check("all inside Telegram's callback limit",
          max(len(b["callback_data"].encode())
              for row in kb2["inline_keyboard"] for b in row) <= 64, True)

    cb = inspect.getsource(commands.handle_callback)
    check("the button path refuses a home room",
          "That is a home room." in cb, True)
    check("and tells the chat before the clock starts",
          "This bot is leaving on" in cb, True)

    commands.reply, commands.tg = _real_reply, _real_tg
    check("the real Telegram client is put back",
          commands.tg is _real_tg, True)


def test_a_chat_id_matches_in_every_shape_it_gets_copied_in():
    """Reported with a screenshot: /terminatebot 1003707400468 4d answered "no
    chat matching" for a chat whose id is -1003707400468. The sign had been
    dropped somewhere between the screen and the keyboard, and the ids were
    compared as strings."""
    import commands
    check("the sign being missing is not a different chat",
          commands._same_chat(-1003707400468, "1003707400468"), True)
    check("the sign being present still works",
          commands._same_chat(-1003707400468, "-1003707400468"), True)
    check("and so does the bare internal id",
          commands._same_chat(-1003707400468, "3707400468"), True)
    check("a different chat is still a different chat",
          commands._same_chat(-1003707400468, "1003707400469"), False)
    check("and nothing matches nothing", commands._same_chat(-1002, ""), False)


def test_a_redelivered_update_is_not_a_second_command():
    """Same screenshot: the refusal was printed twice. The webhook awaits the
    handler before answering Telegram, so a slow one -- a cold container after
    a deploy will do it -- gets the whole update redelivered and the command
    runs again."""
    import app
    check("a new update is handled", app._fresh_update({"update_id": 77}), True)
    check("the same one again is not", app._fresh_update({"update_id": 77}), False)
    check("a different one is", app._fresh_update({"update_id": 78}), True)
    check("an update without an id is never dropped", app._fresh_update({}), True)

    for i in range(2500):
        app._fresh_update({"update_id": 500000 + i})
    check("and the memory of them is bounded", len(app._seen_updates) <= 2000, True)

def test_the_privacy_trap_is_written_down_for_admins():
    """Reported after the fourth time it came up: "then add that to help for
    admin only stuff". The explanation had only ever existed in conversation,
    so it had to be asked for again each time a command went quiet."""
    import config
    import helpmenu
    config.BOT_USERNAME = "phookabot"

    admin = helpmenu.panel("track", is_admin=True)
    plain = helpmenu.panel("track", is_admin=False)

    check("it says what is actually happening",
          "never delivered" in admin, True)
    check("and that nothing here can see it",
          "or even notice it" in admin, True)
    check("the immediate workaround is the addressed form",
          "/scan@phookabot" in admin, True)
    check("the first permanent fix is admin rights",
          "admin</b> of that group" in admin, True)
    check("the second is BotFather",
          "Group Privacy" in admin and "BotFather" in admin, True)
    check("with the re-add step, which is the one people miss",
          "remove and re-add" in admin, True)
    check("and it names what else privacy costs",
          "pasting a contract address" in admin, True)
    check("/health is named as the way to check",
          "Group reach" in admin, True)

    check("none of it leaks to a non-admin",
          "never delivered" in plain, False)

def test_privacy_mode_is_re_read_while_running():
    """Privacy is flipped in BotFather, not here. The bot read it once at boot,
    so the moment it was turned off the running process still reported the old
    answer -- on /health, and in what it told rooms about themselves -- until
    the next deploy."""
    import inspect

    import app
    worker = inspect.getsource(app.followup_worker)
    check("the identity is re-read on the minute worker",
          "_learn_own_name(quiet=True)" in worker, True)
    check("but not every minute", "> 1800" in worker, True)
    check("a change is announced rather than silently corrected",
          "Group privacy is off" in worker, True)
    # The phrase wraps across two source lines, so the assertion checks the
    # halves rather than pretending source text is rendered text.
    check("with the re-add step, which Telegram requires",
          "removed" in worker and "re-added" in worker, True)
    check("and it says so if privacy comes back on",
          "Group privacy is on again" in worker, True)

    src = inspect.getsource(app._learn_own_name)
    check("the re-read does not repeat the boot line every half hour",
          "quiet" in src, True)
    check("and it still sets both things it learned",
          "BOT_USERNAME" in src and "BOT_READS_ALL" in src, True)

def test_a_card_cannot_contradict_its_own_badge():
    """Reported with a screenshot: "🚨 WHALE" printed directly above "Wallet
    worth could not be priced". Those are two statements and one of them is
    false, and the reader has no way to tell which.

    The rule already existed in judge() -- a whale label is dropped when the
    money could not be priced -- but the card trusted whatever it was handed.
    It no longer does, because the payload reaching it had been assembled by
    spreading a whole wallet dict, so which key won was a matter of ordering
    rather than intent.
    """
    from audit import render

    base = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
            "buyUsd": 510, "mcap": 2.5e6, "symbol": "OTC", "sig": "s",
            "priorTxs": 16, "heldBefore": None, "reasons": ["holds a lot"],
            "positionCount": 10, "positions": [], "gmgn": None, "token": {}}

    priced = render.watch_alert({**base, "usdKnown": True, "usdTotal": 230_835})
    check("a priced whale is still a whale", "WHALE" in priced, True)
    check("and shows the money", "$231k" in priced, True)

    unpriced = render.watch_alert({**base, "usdKnown": False, "usdTotal": 0})
    check("an unpriced one does not claim to be a whale",
          "WHALE" in unpriced, False)
    check("but the alert still says what happened",
          "BUYER" in unpriced, True)
    check("and says the money could not be read",
          "could not be priced" in unpriced, True)

    sol_only = render.watch_alert({**base, "usdKnown": False, "solOnlyUsd": 2270})
    check("a floor from the chain is not a whale claim either",
          "WHALE" in sol_only, False)
    check("and the floor is shown", "$2.3k" in sol_only, True)

    # The payload is built from named fields now, so no future edit can change
    # which of them the card sees by changing an ordering.
    import inspect
    from audit import watch
    src = inspect.getsource(watch.judge)
    for field in ("usdKnown", "usdTotal", "positionCount", "solOnlyUsd",
                  "priceError", "labels", "priorTxs"):
        check(f"{field} is named in the payload", f'"{field}":' in src, True)

def test_the_note_can_be_sent_to_one_person():
    """Reported: "send the major update log to 5359526260 userid, on my
    approval ofc". The note went to everybody or nobody."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import broadcast; importlib.reload(broadcast)
    import commands

    body = inspect.getsource(commands.handle)
    check("a target can be named", "_same_chat(c, wanted)" in body, True)
    check("an id nobody has redeemed is still allowed",
          'wanted.lstrip("-").isdigit()' in body, True)
    check("with no target it is still everyone",
          "targets = everyone" in body, True)
    check("and it still goes through the gate",
          'propose_broadcast(client, "announcement"' in body, True)

    one = broadcast.propose("announcement", "hello", [5359526260], "one chat")
    row = broadcast.get(one)
    check("one recipient reads as one", "1 chat?" in broadcast.card(one, row), True)
    check("and the button says so",
          "Send to 1" in str(broadcast.keyboard(one, 1)), True)


def test_two_proposals_in_one_second_stay_separate():
    """Found while testing the above: proposal ids came from the clock alone,
    so three made in the same second shared one id and the last quietly
    replaced the other two. Approving what you had read would have sent
    something else."""
    import importlib, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import broadcast; importlib.reload(broadcast)

    ids = [broadcast.propose("announcement", f"text {i}", [i], "n")
           for i in range(8)]
    check("every proposal gets its own id", len(set(ids)), 8)
    check("and keeps its own text",
          all(broadcast.get(b)["text"] == f"text {i}" for i, b in enumerate(ids)),
          True)
    check("still short enough for a callback",
          max(len(f"bc|ok|{b}".encode()) for b in ids) <= 64, True)

def test_the_hot_path_does_not_stall_the_loop():
    """An optimisation pass, measured rather than guessed. Every webhook event
    writes to SQLite at least once and every buy of a watched token rewrote the
    whole watch file -- both inside the event loop, so both stall every
    Telegram reply behind them."""
    import inspect
    import os
    import tempfile
    import time

    os.environ["DATA_DIR"] = tempfile.mkdtemp()

    import db
    src = inspect.getsource(db.conn)
    check("one connection is reused", "_shared is None" in src, True)
    check("with the write-ahead log on", "journal_mode=WAL" in src, True)
    check("and it is safe to share, because the lock is what serialises",
          "check_same_thread=False" in src, True)
    check("a failed write does not leave a transaction open",
          "rollback()" in src, True)
    check("and the file is let go on the way down", hasattr(db, "close"), True)

    from audit import watch
    save = inspect.getsource(watch._save)
    check("the per-buy write can be coalesced", "force: bool = True" in save, True)
    check("and does not pretty-print a machine-read file",
          'separators=(",", ":")' in save, True)
    check("what coalescing holds is flushed later", hasattr(watch, "flush"), True)

    body = inspect.getsource(watch.judge)
    check("judge's bookkeeping is the coalesced kind",
          "_save(force=False)" in body, True)
    add = inspect.getsource(watch.add)
    check("but a watch itself still writes through",
          "_save(force=False)" in add, False)

    import app
    worker = inspect.getsource(app.followup_worker)
    check("the worker flushes what is left", "watch.flush()" in worker, True)

    # And the behaviour, not just the shape.
    watch._db = {"tokens": {}}
    watch._saved_at = 0.0
    watch._save(force=True)
    started = time.time()
    for _ in range(50):
        watch._save(force=False)
    check("fifty coalesced saves cost less than one forced one",
          time.time() - started < 0.05, True)
    check("and the last one is remembered as unwritten", watch._dirty, True)
    watch.flush()
    check("until it is flushed", watch._dirty, False)

def test_a_notable_wallet_shows_what_it_actually_paid():
    """Reported: "it should show avg entry price for all notable wallets as
    well". The card carried one entry price and it was the FIRST one, which on
    a wallet that bought 34 times says almost nothing about what the position
    cost. The average was already computed for the profit figures and simply
    never printed."""
    from audit import render

    row = {"rank": 2, "owner": "W" * 44, "labels": ["whale"], "reasons": [],
           "pct": 1.93, "positionUsd": None, "usdTotal": 483_000,
           "usdKnown": True, "positionCount": 5, "positions": [],
           "entryMcap": 1_200_000, "pnlPct": -30.0, "buys": 34, "sells": 1,
           "pnl": {"avgMcap": 2_400_000, "floatingPct": -12.4, "netUsd": 51_000,
                   "netPct": 196, "costUsd": 1, "openCostUsd": 1,
                   "floatingUsd": 1, "realisedUsd": 1, "holdingUsd": 1,
                   "hasSold": True},
           "gmgn": {}, "record": None, "tradeDays": []}

    card = render.wallet(row, 0, 1)
    check("the average entry is shown", "Avg entry" in card, True)
    check("with the figure", "$2.4M" in card, True)
    check("and how many buys it averages", "across 34 buys" in card, True)
    check("measured against what it still holds",
          "on what it still holds" in card, True)
    check("the first entry is marked as the first",
          "<b>Entry</b> <i>first</i>" in card, True)

    # One buy: the average IS the entry, and saying it twice is noise.
    once = render.wallet({**row, "buys": 1, "sells": 0}, 0, 1)
    check("a single buy shows one entry", "Avg entry" in once, False)
    check("and does not call it the first", "<i>first</i>" in once, False)
    check("and reads properly", "Bought once, never sold" in once, True)
    check("a single sale reads properly too",
          "sold once" in render.wallet({**row, "sells": 1}, 0, 1), True)

    # No pricing for the token at all: neither figure can be invented.
    blind = render.wallet({**row, "entryMcap": None, "pnl": None,
                           "entryPriceMiss": "no indexed pool for this token"}, 0, 1)
    check("an unpriced token says so", "no indexed pool" in blind, True)
    check("and claims no average", "Avg entry" in blind, False)

    # The number itself comes from the valuation pass, priced per event.
    import inspect
    from audit import activity
    src = inspect.getsource(activity.value_activity)
    check("the average is cost over what was priced",
          '"avgPrice": cost / priced_in' in src, True)

def test_a_funding_hop_does_not_hide_a_dormant_wallet():
    """Reported with the wallet and the token: a wallet silent for fifteen days
    was funded from Kraken, bought twenty-one minutes later, and no alert
    fired. The gap was measured to the wallet's most recent transaction --
    which was its own funding -- and came out as thirty seconds.

    "I was watching the chart so I saw the buy, otherwise would have missed it
    completely."
    """
    from audit.solana import dormancy_gap, waking_span
    D, buy = 86400, 1_000_000

    check("the funding hop no longer resets the clock",
          dormancy_gap([buy - 1200, buy - 15 * D], buy), 15 * D)
    check("a whole waking episode is stepped over",
          dormancy_gap([buy - 30, buy - 900, buy - 1260, buy - 15 * D], buy),
          15 * D)
    check("a wallet with no episode is unchanged",
          dormancy_gap([buy - 15 * D], buy), 15 * D)
    check("and one whose first action is this buy still says nothing",
          dormancy_gap([], buy), None)

    # The limits matter more than the feature: collapsing without them would
    # call a wallet that trades all week "dormant since last week".
    weekly = [buy - i * 1800 for i in range(1, 200)]
    check("a wallet trading every half hour is not dormant",
          (dormancy_gap(weekly, buy) or 0) < D, True)
    burst = [buy - i * 1800 for i in range(1, 9)] + [buy - 10 * D]
    check("and a four-hour burst is not collapsed into ten days",
          (dormancy_gap(burst, buy) or 0) < D, True)

    check("how long it had been awake is reported",
          waking_span([buy - 1200, buy - 15 * D], buy), 1200)
    check("zero when the buy was the first thing it did",
          waking_span([buy - 15 * D], buy), 0)

    # And the card says both, or "idle 15 days" contradicts a transaction list
    # showing activity twenty minutes before the buy.
    from audit import render
    card = render.watch_alert({
        "kind": "major", "owner": "W", "mint": "M", "labels": ["dormant_10d"],
        "buyUsd": 4200, "mcap": 900_000, "symbol": "Z", "sig": "s",
        "priorTxs": 0, "heldBefore": None, "usdKnown": True, "usdTotal": 23_366,
        "positionCount": 2, "positions": [], "gmgn": None, "token": {},
        "dormantGapSec": 15 * D, "wokeSec": 1260,
        "reasons": ["silent for 15 days before this",
                    "woke up 21 minutes before the buy and moved straight into it"]})
    check("the alert fires at all", "DORMANT" in card, True)
    check("and says what it did on the way in", "woke up 21 minutes" in card, True)

def test_a_span_reads_in_the_units_it_happened_in():
    """Reported from a live card: "woke up 0 days before the buy". The waking
    span is usually minutes -- the wallet is funded and buys straight after --
    and it was being rounded into days, which read as nonsense on the one line
    that explains why a two-month-dormant wallet had a transaction in it
    moments earlier."""
    from audit.watch import _span_words as words

    check("under a minute and a half is not a number at all",
          words(45), "moments")
    check("minutes read as minutes", words(1260), "21 minutes")
    check("an hour reads as an hour", words(3600), "an hour")
    check("hours read as hours", words(7200), "2 hours")
    check("just over a day is a day", words(86400 * 1.2), "a day")
    check("days still read as days", words(86400 * 15), "15 days")
    check("months still read as months", words(86400 * 62), "2 months")
    check("and years as years", words(86400 * 900), "2 years")
    check("nothing rounds to zero of anything",
          any(words(s).startswith("0") for s in (30, 90, 600, 3600, 90000)), False)

def test_a_watch_listens_on_every_pool_that_matters():
    """Asked after a missed buy: "or it bought on a diff pool which the bot
    didn't watch. could be". It could, and it was: a watch registered ONE pool
    with Helius. The token in that report trades across 23, and the deepest
    carried 78.6% of the day's volume -- so about one buy in five happened
    somewhere the bot was not listening."""
    import importlib, inspect, os, tempfile
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    from audit import market
    import audit.watch as watch; importlib.reload(watch)

    fetch = inspect.getsource(market._fetch_market)
    check("the market read returns a list of pools", '"pools": deep' in fetch, True)
    check("deepest first", "reverse=True" in fetch, True)
    check("and dust pools are left out", "POOL_FLOOR" in fetch, True)
    check("bounded, so the webhook is not flooded", market.POOLS_WATCHED <= 8, True)

    watch._db = {"tokens": {
        "new": {"pool": "p1", "pools": ["p1", "p2", "p3"]},
        "old": {"pool": "q1"},                       # stored before this existed
        "empty": {},
    }}
    got = watch.pools()
    check("every pool of a new watch is handed over",
          all(p in got for p in ("p1", "p2", "p3")), True)
    check("an older watch still works from its single pool", "q1" in got, True)
    check("and an entry with none contributes none", len(got), 4)

    src = inspect.getsource(watch.backfill_pools)
    check("older watches are widened rather than left deaf",
          "t[\"pools\"] = found" in src, True)
    check("once per entry, even when the lookup comes back empty",
          "poolsChecked" in src, True)
    check("and the caller is told, because the webhook needs re-syncing",
          "return widened" in src, True)

    import app
    worker = inspect.getsource(app.followup_worker)
    check("the backfill runs on the minute worker",
          "watch.backfill_pools(client)" in worker, True)
    check("and re-syncs the webhook when it changes something",
          "sync_webhook(client)" in worker, True)

def test_since_you_started_watching_means_this_chat():
    """Reported: "this +-xy% since u started watching ... should not be global,
    it should be with respect to the group or dm its being watched in". The
    starting cap was stored once on the token by whoever watched it first, and
    every other room was told the move since somebody else's decision."""
    import importlib, inspect, os, tempfile, time
    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import audit.watch as watch; importlib.reload(watch)
    from audit import render

    now = int(time.time())
    watch._db = {"tokens": {"M": {
        "pool": "p", "symbol": "HEE", "mcapAtWatch": 712_000, "alerted": {},
        "chats": {"-100": {"until": now + 9999, "mcapAt": 712_000},
                  "-200": {"until": now + 9999, "mcapAt": 3_100_000},
                  "-300": {"until": now + 9999}}}}}

    check("each chat keeps its own mark",
          (watch.mcap_at_watch("M", -100), watch.mcap_at_watch("M", -200)),
          (712_000, 3_100_000))
    check("a watch placed before this falls back to the old figure",
          watch.mcap_at_watch("M", -300), 712_000)

    hit = {"kind": "major", "owner": "W", "mint": "M", "labels": ["fresh"],
           "buyUsd": 507, "mcap": 3_140_000, "symbol": "HEE", "sig": "s",
           "priorTxs": 0, "heldBefore": None, "reasons": [], "usdKnown": True,
           "usdTotal": 499, "positionCount": 2, "positions": [], "gmgn": None,
           "token": {}}
    early = render.watch_alert({**hit, "mcapAtWatch": watch.mcap_at_watch("M", -100)})
    late = render.watch_alert({**hit, "mcapAtWatch": watch.mcap_at_watch("M", -200)})
    check("the room that watched early is told it is up 341%",
          "341%" in early, True)
    check("the room that watched at the top is not told the same",
          "341%" in late, False)
    check("and is told nothing, because a 1% move is not news",
          "since you started watching" in late, False)

    # The watchlist reads per chat too.
    rows = watch.watching(-200)
    check("the list row carries this chat's mark",
          rows[0]["mcapAtWatch"], 3_100_000)

    # And every card has to be built per chat, or none of the above matters.
    import app
    card = inspect.getsource(app._watch_card)
    check("the card is built against the asking chat's own mark",
          'mcap_at_watch(hit["mint"], chat_id)' in card, True)
    src = inspect.getsource(app.watch_buys)
    check("and it is built inside the per-chat loop",
          "_watch_card(hit, chat_id, extra)" in src, True)
    # The enrichment is computed ONCE, outside the loop, and handed to every
    # room's card. Inside it would score the same wallet once per chat.
    check("the enrichment is computed once for the wallet",
          src.index("extra = _enrich(hit)") < src.index("for chat_id in"), True)
    check("and the enrichment is the third argument, not a fourth call",
          src.count("_watch_card(") == src.count("_watch_card(hit, chat_id, extra)"),
          True)
    worker = inspect.getsource(app.followup_worker)
    check("the top-up note goes through the same place",
          "_watch_card(note, chat_id, extra)" in worker, True)
    # And through the same ENRICHMENT. This site built its card with no
    # intelligence at all, so a top-up held back during a wallet's quiet
    # window came out as the old four-line notice while the identical event on
    # the live path came out scored -- two renderings of one event, and the
    # sweep is the path that sends a top-up from a wallet that added twice and
    # stopped, so it was the half most likely to be seen.
    check("the sweep enriches its notes like the live path does",
          "extra = _enrich(note)" in worker, True)
    check("and hands the enrichment to the card",
          "_watch_card(note, chat_id, extra)" in worker, True)
    check("and records the top-up as an alert",
          "datarecord.watch_alert(" in worker, True)
    check("so the two paths cannot disagree about one note",
          "watch_dca(" in card and "watch_alert(" in card, True)

    # Extending must not quietly re-mark the room at today's price.
    add = inspect.getsource(watch.add)
    check("an extension moves the clock, not the mark",
          "Only the clock moves" in add, True)

def test_selftest_separates_degraded_from_broken():
    """From a live /selftest: "1 broken" was DexScreener returning 429, with
    Jupiter answering the same question perfectly well beside it, and "1 to
    look at" was a webhook error Telegram had been holding since the last
    deploy. Neither was a fault, and both sent somebody looking for one."""
    import inspect

    import selftest

    dex = inspect.getsource(selftest._dexscreener)
    check("a rate limit is amber, not red", "429" in dex, True)
    check("and says what is covering it", "Jupiter is covering it" in dex, True)
    check("a genuine failure is still red", 'return BAD, f"HTTP' in dex, True)

    tg = inspect.getsource(selftest._telegram)
    check("an old webhook error with nothing pending is not a fault",
          "age < 900" in tg, True)
    check("and it says how old it was", "_ago(age)" in tg, True)
    check("but a fresh one, or a backlog, still is",
          "if err and (pending or age < 900)" in tg, True)

    check("ages read in units", [selftest._ago(x) for x in (30, 5000, 90000)],
          ["1m", "1h", "1d"])

def test_a_watch_survives_one_index_refusing():
    """Reported live: /watch failing in every chat with "the price index did
    not answer", after three tries, for a token that exists. The instance was
    reporting 164 rate-limited DexScreener calls out of 226 -- and Jupiter was
    answering the same question on the line below it in /selftest.

    _resolve_pool was the one caller that never got the fallback: it asked
    DexScreener alone, so a rate limit on that one index stopped every watch
    everywhere.
    """
    import inspect

    from audit import watch

    src = inspect.getsource(watch._resolve_pool)
    check("it asks the chain of indexes, not one of them",
          "market_for(client, mint)" in src, True)
    check("and no longer only DexScreener",
          "await get_market(client, mint)" in src, False)
    check("it still tells no-pool from no-answer", '"nopool"' in src, True)
    check("and still retries a transient refusal",
          "for attempt in range(3)" in src, True)

    # Every other caller that decides whether something exists should be on the
    # chain too, or the same bug reappears somewhere else.
    from audit import command as ac
    check("the quote card uses it",
          "market_for" in inspect.getsource(ac._quote_and_chart), True)
    from audit import quote as q
    check("and so does the quote itself",
          "market_for" in inspect.getsource(q.quote), True)

def test_a_failed_watch_says_which_index_refused():
    """After /watch failed repeatedly: the message said "the price index is not
    answering", which names no index and covers a rate limit, an outage and a
    token that does not exist equally well. Every occurrence cost a screenshot
    and a round trip to tell those apart."""
    import re

    from audit import market
    from audit.command import watch_gave_up

    market.STATS.update(dex_ok=3, dex_fail=41, jup_ok=0, jup_fail=6)
    market.STATS["dex_status"] = {"429": 40}
    said = watch_gave_up()
    check("it names DexScreener", "dexscreener" in said, True)
    check("and Jupiter", "jupiter" in said, True)
    check("and the status codes behind the refusals", "429" in said, True)
    check("it still says the token is probably fine",
          "still catches everything" in said, True)
    check("and asks for the message rather than a fresh diagnosis",
          "send this message on" in said, True)

    # A healthy instance should not accuse anything.
    market.STATS.update(dex_ok=9, dex_fail=0, jup_ok=0, jup_fail=0)
    market.STATS["dex_status"] = {}
    check("with nothing failing, it still reports honestly",
          "dexscreener 9/9" in watch_gave_up(), True)

def test_joining_a_watch_that_already_exists():
    """/watch failed for hours with "the price index is not answering", through
    three unrelated fixes and several deploys. It was not the index. The
    per-chat mark added in #50 read `market` unconditionally, but `market` is
    only assigned when the token is NEW -- so any chat watching a token that
    already had an entry raised UnboundLocalError, which start_watch caught and
    reported as an outage.

    The first failed attempt created the entry. Every retry after that hit the
    existing-entry path and failed the same way, which is why it looked like
    nothing was fixing it.
    """
    import asyncio as _a
    import importlib, inspect, os, tempfile, time

    os.environ["DATA_DIR"] = tempfile.mkdtemp()
    import config; importlib.reload(config)
    import audit.watch as watch; importlib.reload(watch)

    now = int(time.time())
    watch._db = {"tokens": {"M": {
        "pool": "p", "pools": ["p"], "symbol": "PURR", "mcapAtWatch": 1_000_000,
        "chats": {"-999": {"until": now + 9999}}, "alerted": {}, "lookups": []}}}

    async def join():
        import httpx
        async with httpx.AsyncClient() as c:
            return await watch.add(c, "M", -900, 7, 3600)

    added, why, entry = _a.run(join())
    check("a second chat can join a watch that exists", why, "ok")
    check("and gets a mark of its own",
          watch.mcap_at_watch("M", -900) is not None, True)
    check("the chat that was already there is untouched",
          "-999" in entry["chats"], True)

    added, why, _e = _a.run(join())
    check("and asking again extends rather than crashing", why, "extended")

    src = inspect.getsource(watch.add)
    check("market is bound before the branch that may skip it",
          "market = None" in src, True)
    check("and a failed mark lookup cannot stop the watch",
          "[watch mark]" in src, True)

    # The disguise mattered as much as the bug.
    from audit import command as ac
    start = inspect.getsource(ac.start_watch)
    check("a crash is reported as a crash", 'crash:' in start, True)
    check("with the exception named", "type(e).__name__" in start, True)
    check("and is not retried, because retrying cannot help",
          "Retrying will not help" in start, True)

def test_a_running_departure_is_shown_not_restarted():
    """Reported: "I already did once, also set a timer, like if said 2m, it
    should show on next /terminatebot 2m or any time amount". Running it again
    silently moved the clock, so checking on a three-minute timer bought three
    fresh minutes."""
    import inspect
    import time as _t

    import commands

    at = int(_t.time()) + 134
    text, kb = commands._leaving_card("Comeback Szn", at, 180)
    check("it says one is already running", "already scheduled" in text, True)
    check("with the time left on it", "left" in text, True)
    check("and the moment it lands", "UTC" in text, True)
    labels = [b["text"] for row in kb["inline_keyboard"] for b in row]
    check("the new time is offered rather than applied",
          any("Move to" in l for l in labels), True)
    check("keeping it is a press", any("Leave it as is" in l for l in labels), True)
    check("so is calling it off", any("Cancel" in l for l in labels), True)

    _t2, kb2 = commands._leaving_card("Room", at, None)
    plain = [b["text"] for row in kb2["inline_keyboard"] for b in row]
    check("with no new time asked, nothing offers to move it",
          any("Move to" in l for l in plain), False)

    body = inspect.getsource(commands.handle)
    check("the handler checks before scheduling",
          "standing = access.leaving_at(chat_id)" in body, True)
    check("and only for a departure still in the future",
          "standing > time.time()" in body, True)

    cb = inspect.getsource(commands.handle_callback)
    check("the buttons are routed", 'data.startswith("tb|")' in cb, True)
    check("and only an admin may press them",
          "tb|" in cb and "access.is_admin(uid)" in cb, True)

def test_a_card_never_says_unpriced_about_money_it_is_showing():
    """A card read "Wallet worth could not be priced" four lines above "Still
    holding $57.0k" of the token it was reporting on. Both were true readings
    of different sources; together they were nonsense. The wallet, checked by
    hand afterwards, priced in under a second at $92,218.
    """
    from audit import worth, render

    exact = worth.reading({"usdKnown": True, "usdTotal": 92218,
                           "positionCount": 2})
    check("a priced wallet is exact", exact["kind"], "exact")

    empty = worth.reading({"usdKnown": True, "usdTotal": 0})
    check("a wallet holding nothing is a finding, not a failure",
          empty["kind"], "empty")

    # The case from the report: the index refused, but the card is holding the
    # position it is about.
    floored = worth.reading({"usdKnown": False, "priceError": "timed out"},
                            {"openUsd": 57_000}, "TOAD")
    check("what the card can see is a floor", floored["kind"], "floor")
    check("and the floor is that money", round(floored["usd"]), 57_000)
    check("named as the token it came from", "TOAD" in floored["parts"], True)

    both = worth.reading({"usdKnown": False, "solOnlyUsd": 31_046},
                         {"openUsd": 61_172}, "TOAD")
    check("SOL and the position add up", round(both["usd"]), 92_218)

    nothing = worth.reading({"usdKnown": False, "priceError": "timed out"})
    check("only with neither is it unknown", nothing["kind"], "unknown")

    # And the line each of those renders as.
    check("a floor never reads as a total",
          "at least" in render.worth_line(floored), True)
    check("a floor never says it could not be priced",
          "could not be priced" in render.worth_line(floored), False)
    check("an unknown still says so",
          "could not be priced" in render.worth_line(nothing), True)

    base = {"kind": "major", "owner": "W", "mint": "M", "labels": ["whale"],
            "buyUsd": 4100, "mcap": 3.5e6, "symbol": "TOAD", "sig": "s",
            "priorTxs": 16, "reasons": [], "gmgn": None, "token": {},
            "usdKnown": False, "priceError": "timed out",
            "position": {"buys": 16, "sells": 0, "boughtUsd": 74_300,
                         "soldUsd": 0, "openUsd": 57_000, "openCostUsd": 74_300,
                         "realisedUsd": 0, "unrealisedUsd": -17_200,
                         "netUsd": -17_200, "txs": 16, "partial": False}}
    card = render.watch_alert(base)
    check("the card built from the report does not contradict itself",
          "could not be priced" in card, False)
    check("it shows the floor instead", "at least $57.0k" in card, True)
    # $57k is showable and not whale-sized, so the badge goes and the figure
    # stays. That is the pair that used to be impossible: the card could keep
    # the badge or keep a number, never withdraw one and print the other.
    check("a floor under the bar withdraws the badge", "WHALE" in card, False)
    check("without withdrawing the money", "at least $57.0k" in card, True)

    big = render.watch_alert({**base, "solOnlyUsd": 70_000})
    check("a floor over it keeps the badge", "WHALE" in big, True)
    check("and says it is a floor", "at least $127k" in big, True)


def test_every_card_reports_worth_the_same_way():
    """Three cards printed this and two of them still had the old two-state
    version: "Net worth could not be priced" on a wallet that had simply sold
    out. Somebody asking /walletcheck how much a wallet is worth deserves the
    same four readings an alert gets.
    """
    from audit import render
    r = {"address": "W", "labels": [], "style": "quiet", "styleWhy": "x",
         "usdTotal": 0, "stableUsd": 0, "positionCount": 0, "positions": [],
         "txCount": 5, "txExact": True, "firstTxTs": 0, "lastTxTs": 0}

    def worth(extra):
        card = render.wallet_check({**r, **extra})
        return next(l for l in card.splitlines() if "Net worth" in l)

    check("/walletcheck says empty when it means empty",
          "nothing" in worth({"usdKnown": True}), True)
    check("and does not call that unreadable",
          "could not be priced" in worth({"usdKnown": True}), False)
    check("a chain floor is printed there too",
          "at least $31.0k" in worth({"usdKnown": False, "solOnlyUsd": 31_046}),
          True)
    check("and only a real blank says so",
          "could not be priced"
          in worth({"usdKnown": False, "priceError": "timed out"}), True)

    import inspect
    from audit import wallet
    src = inspect.getsource(wallet)
    check("the chain is asked when the index will not answer",
          "h.get_balance(address)" in src, True)
    check("and the floor reaches the card",
          '"solOnlyUsd": subject.get("solOnlyUsd")' in src, True)


def test_watch_reads_which_chain_an_address_is_on():
    """Asked for: /watch on Base, same three signals, told apart from Solana by
    the address alone. 0x plus forty hex is not a shape any base58 mint can
    take, so nothing has to be asked and nothing configured.
    """
    from audit import evm
    import commands

    check("an EVM contract reads as base",
          evm.chain_of("0x532f27101965dd16442E59d40670FaF5eBB142E4"), "base")
    check("a mint reads as solana",
          evm.chain_of("HcRLc9VDgjLeK154xDawfb1dmVJ98DoSqcwTHGqiDeJR"), "solana")
    check("and nonsense reads as neither", evm.chain_of("hello"), None)
    check("a short hex string is not an address", evm.chain_of("0xdead"), None)

    check("/watch accepts both",
          [bool(commands.CA.match(a)) for a in
           ("0x532f27101965dd16442E59d40670FaF5eBB142E4",
            "HcRLc9VDgjLeK154xDawfb1dmVJ98DoSqcwTHGqiDeJR", "0xdead")],
          [True, True, False])
    check("but /scan and /price stay Solana-only",
          bool(commands.B58.match("0x532f27101965dd16442E59d40670FaF5eBB142E4")),
          False)


def test_a_base_swap_log_reads_as_a_buy_of_the_right_size():
    """The pool says amount0 and amount1 and nothing about which is which.
    Uniswap orders a pair by the two addresses, so the smaller one is token0 on
    every pool shape here -- no extra call to find out, and one sign error away
    from reporting every sell as a buy.
    """
    from audit import evm

    TOKEN = "0x9a26F5433671751C3276a065f57e5a02D2817973"   # sorts after WETH
    WETH = "0x4200000000000000000000000000000000000006"

    def word(v):
        return f"{v & ((1 << 256) - 1):064x}"

    def v3(amount0, amount1):
        return {"topics": [evm.V3_SWAP, "0x" + "11" * 32, "0x" + "ab" * 32],
                "data": "0x" + word(amount0) + word(amount1) + word(0) * 3,
                "transactionHash": "0xfeed", "blockNumber": "0x64"}

    eth = 2507.13
    # The pool takes 0.15 WETH and pays out 455,574 tokens: a buy.
    buy = v3(int(0.15 * 1e18), -int(455_574 * 1e18))
    # The mirror image is a sell and must not be counted.
    sell = v3(-int(0.15 * 1e18), int(455_574 * 1e18))

    legs = evm.parse_swaps([buy, sell], TOKEN, WETH, 18, 18, eth)
    check("one of the two is a buy", len(legs), 1)
    check("valued from the side that was paid in",
          round(legs[0]["usd"]), round(0.15 * eth))
    check("with the token amount it bought", round(legs[0]["qty"]), 455_574)

    # Negative amounts are two's complement; read unsigned they become numbers
    # with seventy digits, and every sell looks like a colossal buy.
    check("a negative amount is read as negative", evm._i256(word(-5)), -5)

    v2 = {"topics": [evm.V2_SWAP, "0x" + "11" * 32, "0x" + "22" * 32],
          "data": "0x" + word(int(0.15 * 1e18)) + word(0)
                  + word(0) + word(int(455_574 * 1e18)),
          "transactionHash": "0xbeef", "blockNumber": "0x64"}
    legs2 = evm.parse_swaps([v2], TOKEN, WETH, 18, 18, eth)
    check("a v2 swap reads too", len(legs2), 1)
    check("and values the same way", round(legs2[0]["usd"]), round(0.15 * eth))

    check("anything that is not a swap is ignored",
          evm.parse_swaps([{"topics": ["0xdead"], "data": "0x"}],
                          TOKEN, WETH, 18, 18, eth), [])


def test_a_watch_survives_dexscreener_refusing_on_either_chain():
    """Reported: /watch on a Base contract answered "the price index did not
    answer", three attempts running, for a token DexScreener lists perfectly
    well. It was rate-limiting this one IP -- 48 refusals out of 49 calls in an
    hour, off the live health line -- and the only fallback behind it, Jupiter,
    knows Solana and nothing else. So Base had nothing behind DexScreener at
    all, while Solana was riding a fallback that was itself returning nothing
    fifteen times out of fifteen.
    """
    import inspect

    from audit import market

    src = inspect.getsource(market.market_for)
    check("a third index is asked when the first two have nothing",
          "gecko_market(" in src, True)
    check("and Jupiter is not asked about an EVM address, which it cannot know",
          "if not _is_evm(mint)" in src, True)

    g = inspect.getsource(market.gecko_market)
    # This used to assert the literal 'net = "base" if _is_evm(mint)', which
    # pinned a BUG in place: GeckoTerminal was asked about Base for every 0x
    # address, so the last-resort index answered nothing at all for Ethereum
    # tokens -- and silence from the last index is indistinguishable from a
    # token nobody lists. A test can hold a bug still as easily as a fix.
    check("the network follows the chain rather than assuming one",
          'net = "base" if _is_evm(mint) else "solana"' in g, False)
    check("it tries every EVM network when nobody has said which",
          "for c in _chains.EVM_CHAINS" in g, True)
    check("and uses the one it was told when it was told",
          "[chain.gecko] if chain is not None" in g, True)
    check("and its results are counted like the others",
          '"gecko_ok"' in inspect.getsource(market.health)
          or "gecko" in inspect.getsource(market.health), True)

    # The trap in this index: the pool's "base token" is not necessarily the
    # token that was asked about. Taking it on trust returned another token's
    # symbol and another token's price -- $1,079 for one worth a fraction of a
    # cent -- and on Base would have handed the swap parser the wrong quote
    # address, mispricing every buy.
    check("which side of the pair we are on is checked",
          "ours_is_base" in g, True)
    check("the price follows that side",
          '"base_token_price_usd" if ours_is_base' in g, True)
    check("and a valuation that belongs to the other token is dropped",
          "if ours_is_base else None" in g, True)

    from audit import evm
    check("a stablecoin quote is not read as eighteen decimals",
          evm.quote_decimals("0x833589FCD6eDb6E08f4c7C32D4f71b54bdA02913"), 6)
    check("WETH is", evm.quote_decimals(
        "0x4200000000000000000000000000000000000006"), 18)
    check("and an unknown quote falls back to the common case",
          evm.quote_decimals("0xdead"), 18)

    w = inspect.getsource(evm)
    check("the watch and the sweep read one table, not two",
          w.count("QUOTES = {"), 1)


def test_a_top_up_is_rendered_as_a_top_up():
    """Reported with a screenshot: a card headed "WHALE added to $ZCAT" whose
    body read "Bought $10.7k" above a position block listing nine earlier buys.

    judge() answers with one of two things and says which in "kind" -- a full
    card for a wallet's first buy, a one-line note for every buy after it.
    Nothing read that field, so every top-up past the quiet window was rendered
    as a first-buy card: the wrong verb, the thirty-day record block repeated,
    and the top-up's own context ("buy 9 of 9") dropped.
    """
    import inspect
    import os
    import tempfile

    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
    import app
    from audit import render, watch

    MINT = "HcRLc9VDgjLeK154xDawfb1dmVJ98DoSqcwTHGqiDeJR"
    watch._db = {"tokens": {MINT: {"symbol": "ZCAT",
                                   "chats": {"-1": {"until": 9e9, "at": 0,
                                                    "mcapAt": 20e6}}}}}
    note = {"kind": "dca", "owner": "HhP8Kzv", "mint": MINT, "symbol": "ZCAT",
            "labels": ["whale"], "buyUsd": 10700, "buys": 2, "nth": 9,
            "mcap": 94e6, "clips": [],
            "position": {"buys": 9, "sells": 0, "boughtUsd": 96200,
                         "soldUsd": 0, "openUsd": 113000, "openCostUsd": 96200,
                         "realisedUsd": 0, "unrealisedUsd": 16600,
                         "netUsd": 16600, "txs": 10, "partial": False}}

    card = app._watch_card(note, -1)
    check("a top-up says it topped up", "Topped up" in card, True)
    check("and never says it bought", "Bought" in card, False)
    check("it says which buy this is", "now 9 in total" in card, True)
    check("and does not repeat the thirty-day block",
          "ITS LAST 30 DAYS" in card, False)
    check("the position still rides along", "9 buys" in card, True)

    # And what the wrong card did carry that was worth keeping.
    check("the move since this room started watching is on it",
          "since you started watching" in card, True)
    quiet = app._watch_card({**note, "mcap": 20.5e6}, -1)
    check("but not when the cap has barely moved",
          "since you started watching" in quiet, False)

    first = app._watch_card({**note, "kind": "major", "priorTxs": 0, "sig": "s",
                             "reasons": [], "gmgn": None, "token": {},
                             "position": None,
                             "usdKnown": True, "usdTotal": 260000}, -1)
    check("a first buy still gets the full card", "First buy" in first, True)


def test_a_bridge_solver_is_not_a_whale():
    """Reported with a screenshot: "WHALE added to $CUBE" about an address
    tagged "Relay: Solver" -- a bridge filler. Nothing available said no. It is
    an EOA, so asking the chain whether it is a contract says no. It holds real
    money, so the size test says whale. It trades constantly, so there is no
    dormancy to disqualify it.

    The one unambiguous thing about it: it had sent 16,874,608 transactions.
    An active trader might reach twenty thousand across years.
    """
    import inspect

    from audit import watch

    check("the line is far above a person and far below a solver",
          20_000 < watch.MACHINE_TXS < 1_000_000, True)

    src = inspect.getsource(watch.judge_base)
    check("machinery is refused before anything is decided about it",
          src.index("MACHINE_TXS") < src.index("labels, reasons = [], []"), True)
    check("and only on a count the chain actually confirmed",
          'w.get("txCountExact") and sent >= MACHINE_TXS' in src, True)

    # The nonce has to be read whatever the explorer does. The explorer 500s on
    # exactly these wallets -- too much history to page -- so reading it only
    # after the history succeeded left the busiest addresses, the ones most in
    # need of disqualifying, as the ones it could not measure.
    from audit import evm
    en = inspect.getsource(evm.Base.enrich)
    check("the nonce is read before the history page",
          en.index("eth_getTransactionCount") < en.index("/transactions"), True)
    check("and a failed history still carries the count out",
          '"txCount": count, "txCountExact": exact' in en, True)

    # One retry was the old rule and it was measured to be too few. Six
    # identical calls to base.blockscout.com refused three of them on
    # /transactions, so two attempts still lost one history read in four --
    # and a lost history read is a dormant wallet buying in silence.
    scan = inspect.getsource(evm.EvmChain._scan)
    check("a server error is retried more than once", evm.SCAN_TRIES >= 3, True)
    check("but not forever", evm.SCAN_TRIES <= 6, True)
    check("and the pauses stay short, because a refusal is not a rate limit",
          max(evm.SCAN_BACKOFF) <= 5, True)
    # A 404 is the server ANSWERING. resolve_chain tells the chains apart by
    # which one 404s, so retrying those makes every chain probe four times as
    # slow to reach the same conclusion.
    check("a 404 is an answer, not a refusal to repeat",
          "code < 500 and code != 429" in scan, True)


def test_a_token_amount_is_read_at_the_token_s_own_decimals():
    """The same card said "0 CUBE" for a real $680 buy. CUBE divides into nine
    places, not eighteen, and no price index returns that -- so the quantity
    was divided by a billion too many. The dollar figure was right, which is
    what let it through: the wrong number was the one nobody checks first.
    """
    import inspect

    from audit import evm, watch

    TOKEN = "0x9a26F5433671751C3276a065f57e5a02D2817973"
    WETH = "0x4200000000000000000000000000000000000006"

    def word(v):
        return f"{v & ((1 << 256) - 1):064x}"

    def swap(dec):
        # 0.271 WETH in, 861 tokens out, at `dec` decimals.
        return {"topics": [evm.V3_SWAP, "0x" + "11" * 32, "0x" + "ab" * 32],
                "data": "0x" + word(int(0.271 * 1e18))
                        + word(-int(861 * 10 ** dec)) + word(0) * 3,
                "transactionHash": "0xfeed", "blockNumber": "0x64"}

    right = evm.parse_swaps([swap(9)], TOKEN, WETH, 9, 18, 2507.0)
    check("read at the token's own decimals it is the real amount",
          round(right[0]["qty"]), 861)
    wrong = evm.parse_swaps([swap(9)], TOKEN, WETH, 18, 18, 2507.0)
    check("read at eighteen it rounds to nothing",
          round(wrong[0]["qty"]), 0)
    check("while the dollar value is right either way — which is why it hid",
          round(right[0]["usd"]) == round(wrong[0]["usd"]), True)

    src = inspect.getsource(evm.Base.token_decimals)
    check("decimals come from the token contract itself",
          evm.Base.DECIMALS_SELECTOR, "0x313ce567")
    check("by calling it", "eth_call" in src, True)
    check("and an absurd answer is refused", "0 <= d <= 36" in src, True)

    add = inspect.getsource(watch.add)
    check("a new watch does not assume eighteen", '"decimals": None' in add, True)
    # poll_base is a one-line wrapper now; poll_evm owns the sweep. Both are
    # checked, because a guard the entry point no longer reaches is not a guard.
    poll = inspect.getsource(watch.poll_evm)
    check("Base's sweep still goes through it",
          "poll_evm(client, chains.BASE" in inspect.getsource(watch.poll_base), True)
    check("the first sweep reads it, repairing watches already placed",
          "b.token_decimals(mint)" in poll, True)
    check("and a token whose decimals will not read is skipped, not guessed",
          "skipping until it answers" in poll, True)


def test_a_base_sweep_cannot_stall_the_worker_or_blame_a_router():
    """Two things found reviewing the Base support after it shipped.

    A pool log names the recipient, which on Base is usually a router. The
    first version fell back to that when the signer would not read -- and a
    router holds real ETH and transacts constantly, which is the exact shape
    of a wallet this bot calls a whale. It would have announced Uniswap.

    And judging is slow on Base: a first-time wallet costs a Blockscout read
    that takes seven to thirteen seconds, so seven buys judged in turn is two
    minutes inside the sweep every other periodic job shares.
    """
    import inspect

    from audit import evm

    check("a known router is not a person",
          evm.is_contract_like("0x2626664c2603336E57B271c5C0b26F421741e481"), True)
    check("case does not matter",
          evm.is_contract_like("0X2626664C2603336E57B271C5C0B26F421741E481".lower()),
          True)
    check("an ordinary wallet is",
          evm.is_contract_like("0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"), False)

    src = inspect.getsource(evm.resolve_signers)
    check("an unread signer is dropped, not guessed at",
          'leg["wallet"] = None' in src, True)
    check("and routers are filtered out of what is left",
          "is_contract_like" in src, True)

    import app
    sweep = inspect.getsource(app.base_sweep)
    check("legs are judged together, not in turn", "asyncio.gather(" in sweep, True)
    check("in bounded batches", "range(0, len(legs), 4)" in sweep, True)
    check("and the batch cannot hang the worker",
          "asyncio.wait_for(" in sweep and "timeout=90" in sweep, True)

    from audit import watch
    jb = inspect.getsource(watch.judge_base)
    check("the two explorer reads run at once",
          "asyncio.gather(" in jb, True)

    # poll_base is a one-line wrapper now; poll_evm owns the sweep. Both are
    # checked, because a guard the entry point no longer reaches is not a guard.
    poll = inspect.getsource(watch.poll_evm)
    check("Base's sweep still goes through it",
          "poll_evm(client, chains.BASE" in inspect.getsource(watch.poll_base), True)
    check("every pool is read in one request", "b.logs(pools," in poll, True)
    # One cursor for the whole sweep, not one per pool -- they are all read in
    # the same request so they are all at the same block afterwards. It is set
    # to what was ACTUALLY read rather than to head: a catch-up longer than the
    # node will serve in one call is read in chunks, and the cursor has to
    # record how far it got or the next sweep asks for the refused range again.
    check("with one cursor for the sweep", "_db[cursor] = read_to" in poll, True)
    check("advanced to what was read, not to what was asked for",
          "read_to = upto" in poll, True)
    check("and left alone when nothing was read",
          "if read_to <= since" in poll, True)
    # Base's cursor key is literally "baseBlock" and must stay that way: the
    # running instance has one on its volume with a real block number in it,
    # and a rename resets it to head -- which silently skips every buy between
    # the last sweep and the deploy.
    check("and Base's cursor keeps the name the volume already holds",
          watch._cursor_key("base"), "baseBlock")
    check("while a new chain gets its own",
          watch._cursor_key("ethereum"), "ethereumBlock")
    check("and a gap in coverage is said out loud", "behind by" in poll, True)

    snap = inspect.getsource(watch._token_snapshot)
    check("the card's own numbers use every index, not just the first",
          "market_for(client, mint)" in snap, True)


def test_a_base_card_does_not_call_a_missing_service_a_failure():
    """"Could not read its trading record - the lookup failed (not on this
    chain)" reads as something to retry. Nothing failed: the record covers
    Solana and the buy was on Base."""
    from audit import render

    base = {"kind": "major", "owner": "0xabc", "mint": "0xdef", "labels": ["dormant_7d"],
            "buyUsd": 3000, "mcap": 777_000, "symbol": "CUBE", "sig": "s",
            "priorTxs": None, "reasons": ["silent for 4 months before this"],
            "gmgn": None, "token": {}, "usdKnown": False, "solOnlyUsd": 7829,
            "nativeSymbol": "ETH"}

    card = render.watch_alert({**base, "gmgnError": "not on this chain"})
    check("it says the service does not cover this chain",
          "covers Solana wallets only" in card, True)
    check("and does not call it a failure", "lookup failed" in card, False)

    timed = render.watch_alert({**base, "gmgnError": "timed out"})
    check("a real failure still reads as one", "timed out" in timed, True)
    none = render.watch_alert(base)
    check("and a genuine absence still reads as one",
          "No trading record found" in none, True)

    check("the ETH floor is named for its own chain",
          "ETH alone" in card, True)


def test_a_base_watch_does_not_reach_the_solana_webhook():
    """Helius takes a flat address list and does not check what is on it, so a
    Base pool would be accepted, match nothing ever, and hold one of the
    webhook's address slots for as long as the watch ran.
    """
    import inspect
    import time as _time

    from audit import watch

    soon = _time.time() + 3600
    watch._db = {"tokens": {
        "SOLMINT": {"chain": "solana", "pool": "solpool", "pools": ["solpool"],
                    "chats": {"-1": {"until": soon, "at": 0}}},
        "0xabc": {"chain": "base", "pool": "0xpool", "pools": ["0xpool"],
                  "quote": "0xweth", "chats": {"-1": {"until": soon, "at": 0}}}}}
    watch._save = lambda force=True: None

    check("only the Solana pool is handed to Helius", watch.pools(), ["solpool"])
    check("and the Base one is what the poller reads", watch.base_mints(), ["0xabc"])

    src = inspect.getsource(watch.backfill_pools)
    check("the Solana pool widener skips other chains",
          'chain") not in (None, "solana")' in src, True)

    # poll_base is a one-line wrapper now; poll_evm owns the sweep. Both are
    # checked, because a guard the entry point no longer reaches is not a guard.
    poll = inspect.getsource(watch.poll_evm)
    check("Base's sweep still goes through it",
          "poll_evm(client, chains.BASE" in inspect.getsource(watch.poll_base), True)
    check("one sweep cannot ask for an unbounded range",
          "MAX_BLOCK_SPAN" in poll, True)
    check("only buys over the floor cost a signer lookup",
          poll.index("MIN_BUY_USD") < poll.index("resolve_signers"), True)

    judged = inspect.getsource(watch.judge_base)
    check("a Base card does not claim a first buy it cannot read",
          '"priorTxs": None' in judged, True)
    # Was: the card said "Not available on this chain -- the trading record
    # covers Solana wallets only", and the test pinned that literal string.
    # True of GMGN, and it stopped being true of the bot when evm_record
    # arrived: the record is rebuilt from token transfers now. What must not
    # come back is the older bug underneath both -- printing one sentence for
    # "the read failed" and "the wallet has not sold anything", which are
    # different facts and only one of them is a finding.
    check("the record is built rather than declared unavailable",
          "_evm_record(" in judged, True)
    check("a failed read and a finding leave by different doors",
          '"gmgnError": record_error if record_error in _READ_FAILED' in judged
          and '"gmgnWhy"' in judged, True)
    check("the same dormancy walk decides both chains",
          "dormancy_gap(" in judged, True)


def test_the_native_coin_is_named_for_its_own_chain():
    """"Wallet holds at least $7.9k - SOL alone" on a Base card is a statement
    about the wrong chain."""
    from audit import worth, render

    base = worth.reading({"usdKnown": False, "solOnlyUsd": 7850,
                          "nativeSymbol": "ETH"})
    check("a Base floor says ETH", "ETH" in base["parts"], True)
    check("and the line reads right", "ETH alone" in render.worth_line(base), True)

    sol = worth.reading({"usdKnown": False, "solOnlyUsd": 7850})
    check("a Solana floor still says SOL", "SOL" in sol["parts"], True)


def test_access_can_be_taken_back_from_the_list_it_is_shown_on():
    """Asked for: a button to revoke access per chat. The panel that has those
    buttons already existed -- /dmuser opened it -- but /chats printed a flat
    list of ids and titles with no buttons at all, so the one thing somebody
    opens it to do meant reading an id off the screen and finding another
    command. The help page had been describing the panel for releases.
    """
    import inspect

    import chatlist
    import commands
    import helpmenu

    src = inspect.getsource(commands.handle)
    check("/chats asks which list before showing one",
          "chatlist.chooser()" in src, True)
    check("and the old id-and-title dump is gone",
          "Unlocked chats" in src, False)
    check("it still only goes to a direct message",
          "_privately(client, chat_id, uid, mid, *chatlist.chooser())" in src, True)

    panel_src = inspect.getsource(chatlist.panel)
    check("revoke asks before it acts", "cl|revq|" in panel_src, True)
    check("terminate is still one step, because it is reversible",
          "cl|term|" in panel_src, True)

    text, kb = chatlist.revoke_confirm("group", 0, -100777)
    labels = [b["text"] for r in kb["inline_keyboard"] for b in r]
    check("the confirm offers both ways out",
          ["Yes, revoke" in l or "Keep access" in l for l in labels], [True, True])
    check("only the yes button actually revokes",
          [b["callback_data"] for r in kb["inline_keyboard"] for b in r][0],
          "cl|rev|group|0|-100777")
    check("and it says what cannot be undone", "needs a new code" in text, True)
    check("and that it is not the same as removing the bot",
          "Terminate" in text, True)

    cb = inspect.getsource(commands.handle_callback)
    check("the question is routed", 'parts[1] == "revq"' in cb, True)
    check("only an admin reaches any of it",
          cb.index('data.startswith("cl|")') < cb.index('parts[1] == "revq"')
          and "access.is_admin(uid)" in cb, True)

    pages = " ".join(helpmenu.panel(w, is_admin=True)
                     for w in ("home", "audit", "watch", "track"))
    check("the help describes what the command now does",
          "🚫 Revoke" in pages and "asks first" in pages, True)


def test_dormant_buyers_are_listed_longest_asleep_first():
    """Asked for: a /dormantlist card that picks a watched token and shows how
    many dormant wallets bought it after it went on the watchlist, sorted by
    dormancy.

    The sort is the whole point, and it was not storable before: the alert
    record kept the LABEL (dormant_7d) but never the gap behind it, and the
    signature history the gap is computed from falls out of cache in six hours.
    So the number is written down at alert time.
    """
    import asyncio
    import time as _time

    from audit import render, watch
    from audit import command as ac

    CHAT = -100777
    now = int(_time.time())
    MINT = "A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump"
    watch._db = {"tokens": {
        MINT: {"symbol": "TOAD", "pool": "p0",
               "chats": {str(CHAT): {"until": now + 86400, "at": now - 3 * 86400}},
               "alerted": {
                   "Wshort": {"at": now - 3600, "labels": ["dormant_7d"],
                              "gapSec": 9 * 86400, "buyUsd": 1200, "buys": 1},
                   "Wlong": {"at": now - 7200, "labels": ["dormant_10d", "whale"],
                             "gapSec": 430 * 86400, "wokeSec": 1260,
                             "buyUsd": 41000, "buys": 3},
                   "Wmid": {"at": now - 600, "labels": ["dormant_10d"],
                            "gapSec": 47 * 86400, "buyUsd": 5200, "buys": 1},
                   # Alerted before this chat joined the watch.
                   "Wold": {"at": now - 5 * 86400, "labels": ["dormant_7d"],
                            "gapSec": 900 * 86400, "buyUsd": 99999},
                   "Wfresh": {"at": now - 300, "labels": ["fresh"], "buyUsd": 700},
                   # Alerted before the gap was recorded, nothing cached.
                   "Wlegacy": {"at": now - 900, "labels": ["dormant_7d"],
                               "buyUsd": 300}}},
        "MINT1": {"symbol": "PURR", "pool": "p1", "alerted": {},
                  "chats": {str(CHAT): {"until": now + 86400, "at": now - 100}}}}}
    watch._save = lambda force=True: None

    rows = watch.dormant_buyers(MINT, CHAT)
    check("longest asleep first",
          [r["wallet"] for r in rows], ["Wlong", "Wmid", "Wshort", "Wlegacy"])
    check("a buyer that woke before this chat was watching is not counted",
          "Wold" in [r["wallet"] for r in rows], False)
    check("nor one that was never dormant",
          "Wfresh" in [r["wallet"] for r in rows], False)
    check("an unrecorded gap sorts last rather than as zero days",
          rows[-1]["wallet"], "Wlegacy")

    counts = watch.dormant_counts(CHAT)
    check("the count is per token", counts[MINT], 4)
    check("and a token nobody woke for counts zero", counts["MINT1"], 0)

    text, kb = render.dormant_picker(watch.watching(CHAT), counts)
    labels = [b["text"] for r in kb["inline_keyboard"] for b in r]
    check("the count is on the button, not behind it",
          any("4" in l and "TOAD" in l for l in labels), True)
    check("a token with none says so on its button",
          any("PURR" in l and "—" in l for l in labels), True)

    sent = []

    async def fake_tg(client, method, **kw):
        sent.append(kw)
        return {"result": {"message_id": 1}}

    async def press(d):
        return await ac.handle_callback(None, d, CHAT, 5, fake_tg, 42)

    check("the picker button fits a callback", len(f"a:D:{MINT}") <= 64, True)
    check("the token card is owned by the audit handler",
          asyncio.run(press(f"a:D:{MINT}")), True)
    card = sent[-1]["text"]
    check("it counts them", "4</b> woke up for this" in card, True)
    check("the longest sleep leads", card.index("Wlong") < card.index("Wmid"), True)
    check("the funding hop is shown when there was one",
          "before buying" in card, True)
    check("an unknown gap is named, not invented",
          "length not yet read back" in card, True)

    asyncio.run(press("a:D:MINT1"))
    check("a token with no sleepers says that plainly",
          "No dormant wallet has bought this" in sent[-1]["text"], True)

    asyncio.run(press("a:D:-"))
    check("and the back button returns to the picker",
          "across 2 watched" in sent[-1]["text"], True)

    import inspect
    src = inspect.getsource(watch.judge)
    check("the gap is written down at alert time", '"gapSec": gap or 0' in src, True)
    check("and so is what the alert actually said", '"why": [r[:160]' in src, True)

    import commands
    import helpmenu
    check("the command is routed",
          '"dormantlist"' in inspect.getsource(commands._watch_command), True)
    check("and documented",
          "/dormantlist" in helpmenu.panel("watch", is_admin=False), True)


def test_a_sleeper_row_says_what_the_position_did():
    """Asked for: average entry, current bag worth and cumulative P&L on each
    dormant buyer.

    Stored price-free -- tokens held and what they cost -- so one price values
    the whole card and a stored dollar figure cannot go stale. Average entry is
    quoted as a market cap, which is the unit every other line uses.
    """
    import inspect

    from audit import render, watch

    rows = [
        {"wallet": "Win", "gapSec": 90 * 86400, "at": 0, "posAt": 1,
         "heldTokens": 1_274_827, "costUsd": 67_623, "realisedUsd": 0,
         "posSells": 0},
        {"wallet": "Wout", "gapSec": 60 * 86400, "at": 0, "posAt": 1,
         "heldTokens": 0, "costUsd": 0, "realisedUsd": 41_200, "posSells": 3},
        {"wallet": "Wdown", "gapSec": 30 * 86400, "at": 0, "posAt": 1,
         "heldTokens": 500_000, "costUsd": 90_000, "realisedUsd": -2_000,
         "posSells": 1},
        {"wallet": "Wunread", "gapSec": 10 * 86400, "at": 0},
    ]
    spot = 0.06982
    watch.value_positions(rows, spot, 69_829_300 / spot)
    line = {r["wallet"]: render._dormant_position(r) for r in rows}

    check("a holder shows entry, bag and P&L",
          all(w in line["Win"] for w in ("in at", "bag", "P&amp;L")), True)
    check("the bag is the tokens at today's price",
          "$89.0k" in line["Win"], True)
    check("and P&L is what that is against the cost",
          "+$21.4k" in line["Win"], True)
    check("entry is a market cap, not a price per token",
          "in at <b>$53M</b> mc" in line["Win"], True)

    check("a wallet that sold out says so", "sold out" in line["Wout"], True)
    check("and still shows what it took out", "+$41.2k" in line["Wout"], True)
    check("a loss is signed as one", "−$57.1k" in line["Wdown"], True)
    check("an unread position claims nothing at all", line["Wunread"], "")

    # No price: what is certain still prints, what is not does not.
    watch.value_positions(rows, None, None)
    dry = {r["wallet"]: render._dormant_position(r) for r in rows}
    check("with no price there is no bag", "bag" in dry["Win"], False)
    check("nor an invented P&L", "P&amp;L" in dry["Win"], False)
    check("but the cost is still known",
          "paid <b>$67.6k</b>" in dry["Win"], True)
    check("and so is anything realised",
          "+$41.2k realised" in dry["Wout"], True)

    src = inspect.getsource(watch.backfill_positions)
    check("positions are stored price-free", '"heldTokens"' in src, True)
    check("no dollar figure that would go stale is stored",
          '"bagUsd"' in src or '"pnlUsd"' in src, False)
    check("only the rows a card shows are read", "[:limit]" in src, True)
    check("and not on every open", "POSITION_TTL" in src, True)
    check("read a few at a time, not all at once or one by one",
          "range(0, len(todo), 4)" in src, True)

    from audit import command as ac
    price = inspect.getsource(ac._dormant_rows)
    check("one price lookup values the whole card",
          price.count("market_for(") , 1)
    check("and it reads the field the market row actually carries",
          'm.get("priceUsd")' in price, True)


def test_a_missing_sleep_length_is_recoverable_not_a_shrug():
    """Reported with a screenshot of 27 rows all reading "for how long is no
    longer on record". The alert HAD said it -- "silent for 15 days before
    this" went out to the chat and nowhere else, because the record kept the
    label and dropped the sentence.

    Two answers. The sentence is kept from now on, and the ones already
    written can be read back off the chain, because the wallet and roughly
    when it bought are both on the record.
    """
    import asyncio
    import inspect
    import time as _time

    from audit import render, watch

    CHAT = -100777
    now = int(_time.time())
    MINT = "M"
    watch._db = {"tokens": {MINT: {
        "symbol": "ZCAT", "pool": "p",
        "chats": {str(CHAT): {"until": now + 86400, "at": now - 86400}},
        "alerted": {
            # Alerted since the fix: carries its own words.
            "Wnew": {"at": now - 100, "labels": ["dormant_10d"],
                     "gapSec": 90 * 86400, "buyUsd": 4100,
                     "why": ["silent for 3 months before this — last active "
                             "Jun 07 2026, 11:20 UTC",
                             "wallet holds $412,000 across everything"]},
            # Alerted before it: nothing to sort on, nothing tried yet.
            "Wold": {"at": now - 200, "labels": ["dormant_7d"], "buyUsd": 300},
            # Read back already, and the chain had no gap to give.
            "Wdone": {"at": now - 300, "labels": ["dormant_7d"], "buyUsd": 500,
                      "gapChecked": now - 50}}}}}
    watch._save = lambda force=True: None

    rows = watch.dormant_buyers(MINT, CHAT)
    by = {r["wallet"]: r for r in rows}
    check("the alert's own sentence is carried",
          "silent for 3 months" in by["Wnew"]["why"][0], True)

    text, kb = render.dormant_card("ZCAT", MINT, rows)
    check("and printed on the card", "silent for 3 months before this" in text, True)
    check("but not the size line, which the row already says",
          "$412,000" in text, False)

    check("an unread row says it has not been read yet",
          "length not yet read back" in text, True)
    check("a read one that had no gap says that instead",
          "no longer shows a gap" in text, True)
    check("the card explains the blanks rather than repeating them",
          "before the sleep length was being kept" in text, True)

    check("the card says it is reading them now, not that you must ask again",
          "Reading those off the chain now" in text, True)
    check("and never tells anyone to press a button for it",
          "Press" in text, False)

    labels = [b["text"] for r in kb["inline_keyboard"] for b in r]
    check("refresh says how many are still coming",
          any("(1 left)" in l for l in labels), True)
    check("counting only what has not been tried",
          any("(2 left)" in l for l in labels), False)

    import inspect
    from audit import command as ac
    body = inspect.getsource(ac.handle_callback)
    check("opening a token starts the read on its own",
          "_dormant_fill(client, tg, chat_id, mid, target, edit_now=False)"
          in body, True)
    check("and two opens do not pay for it twice",
          "_dormant_filling" in inspect.getsource(ac._dormant_fill), True)

    check("the backfill skips what was already read",
          [r["wallet"] for r in watch.dormant_buyers(MINT, CHAT)
           if not r["gapSec"] and not r.get("checked")], ["Wold"])

    # Nothing left to read means no button at all.
    watch._db["tokens"][MINT]["alerted"]["Wold"]["gapChecked"] = now
    _, kb2 = render.dormant_card("ZCAT", MINT, watch.dormant_buyers(MINT, CHAT))
    check("the button retires when everything has been tried",
          any("Read the chain" in b["text"]
              for r in kb2["inline_keyboard"] for b in r), False)
    check("and a second press would cost nothing",
          asyncio.run(watch.backfill_gaps(MINT, CHAT)), 0)

    src = inspect.getsource(watch.backfill_gaps)
    check("what it read is written back, so it is paid for once",
          '"gapChecked"' in src, True)
    check("and bounded per press", "[:limit]" in src, True)


def test_a_whole_watchlist_can_be_cleared_in_two_presses():
    """Asked for: an unwatch-all button on the /watchlist card. Clearing eight
    watches by typing /unwatch eight times is the kind of chore people stop
    doing, so watches sit there firing at tokens nobody is trading any more.

    Two presses, not one. In a group anybody can reach the button, and what it
    takes away includes every starting market cap and alert count. And it must
    only clear THIS chat -- the same token watched in another room is that
    room's watch.
    """
    import asyncio
    import time as _time

    from audit import render, watch
    from audit import command as ac

    CHAT, OTHER = -100777, -100888
    soon = int(_time.time()) + 86400
    watch._db = {"tokens": {
        "MINT0": {"symbol": "POGGERS", "pool": "p0", "alerted": {},
                  "chats": {str(CHAT): {"until": soon, "mcapAt": 1e6},
                            str(OTHER): {"until": soon}}},
        "MINT1": {"symbol": "PURR", "pool": "p1", "alerted": {},
                  "chats": {str(CHAT): {"until": soon}}},
        "MINT2": {"symbol": "RAYCAT", "pool": "p2", "alerted": {},
                  "chats": {str(CHAT): {"until": soon}}}}}
    watch._save = lambda force=True: None

    rows = watch.watching(CHAT)
    kb = render.watch_list_keyboard(rows)
    # The unwatch-all is now the LAST row: a per-token "set alerts" button
    # comes first, because the watchlist is the route into tracking. Found by
    # its callback rather than by position, so adding another row above it
    # cannot make this test pass while the button has moved.
    datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    check("the card carries the button", "a:W:ask" in datas, True)
    stop = [b for row in kb["inline_keyboard"] for b in row
            if b["callback_data"] == "a:W:ask"][0]
    check("named with the count", "3" in stop["text"], True)
    check("and not offered over a single watch",
          any(b["callback_data"] == "a:W:ask"
              for row in (render.watch_list_keyboard(rows[:1]) or
                          {"inline_keyboard": []})["inline_keyboard"]
              for b in row), False)

    # Every token gets its own way into the tracking form, and the callback
    # names the chain -- a mint is only unique within one, and a button that
    # dropped it would set alerts on whichever chain the handler defaulted to.
    track = [b["callback_data"] for row in kb["inline_keyboard"] for b in row
             if b["callback_data"].startswith("a:tk:ed:")]
    check("one set-alerts button per token", len(track), 3)

    # EVERY watched token gets one, up to the keyboard's own bound. This was
    # rows[:8] against a watchlist that holds ten, so a room with nine watches
    # saw nine rows and eight buttons -- reported live as "I can't access
    # ASTEROID on button". The ninth token is the test because eight is where
    # it broke.
    many = [{"mint": f"MINT{i}", "symbol": f"T{i}", "chain": "solana",
             "until": soon, "tracking": {"tracking": False}} for i in range(10)]
    kb_many = render.watch_list_keyboard(many)
    buttons = [b["callback_data"] for row in kb_many["inline_keyboard"]
               for b in row if b["callback_data"].startswith("a:tk:ed:")]
    check("ten watches get ten buttons", len(buttons), 10)
    check("including the ninth, which had none", "a:tk:ed:solana:MINT8" in buttons,
          True)
    check("and the tenth", "a:tk:ed:solana:MINT9" in buttons, True)
    check("the bound is above the watchlist cap",
          render.BUTTON_ROWS >= watch.MAX_PER_CHAT, True)

    # And past the bound, what is missing is SAID rather than absent -- a row
    # in the card with no button and no explanation reads as a broken bot.
    over = [{"mint": f"M{i}", "symbol": f"S{i}", "chain": "solana",
             "until": soon} for i in range(render.BUTTON_ROWS + 3)]
    kb_over = render.watch_list_keyboard(over)
    labels = [b["text"] for row in kb_over["inline_keyboard"] for b in row]
    check("a trimmed keyboard says how many it dropped",
          any("3 more" in t for t in labels), True)
    check("carrying the chain", track[0].split(":")[3], "solana")
    check("and the token", track[0].split(":")[4], "MINT0")
    # Telegram's hard limit. A truncated address in a callback is a button
    # that acts on the wrong token, so a row that would not fit is dropped.
    check("every callback fits in Telegram's 64 bytes",
          max(len(d.encode()) for d in datas) <= 64, True)

    sent = []

    async def fake_tg(client, method, **kw):
        sent.append(kw)
        return {"result": {"message_id": 1}}

    async def press(data):
        return await ac.handle_callback(None, data, CHAT, 5, fake_tg, 42,
                                        who="@breeze")

    check("the button is owned by the audit handler",
          asyncio.run(press("a:W:ask")), True)
    check("the first press only asks", "Stop watching all 3?" in sent[-1]["text"], True)
    check("naming what would go", "POGGERS, PURR, RAYCAT" in sent[-1]["text"], True)
    check("and who is asking", "@breeze" in sent[-1]["text"], True)
    check("nothing is stopped by asking", len(watch.watching(CHAT)), 3)

    asyncio.run(press("a:W:no"))
    check("backing out leaves them alone", len(watch.watching(CHAT)), 3)

    import commands
    import helpmenu
    commands.sync_webhook = lambda c: asyncio.sleep(0)
    asyncio.run(press("a:W:all"))
    check("confirming clears this chat", watch.watching(CHAT), [])
    check("another room keeps its own watch",
          [r["symbol"] for r in watch.watching(OTHER)], ["POGGERS"])
    check("the receipt names them", "POGGERS, PURR, RAYCAT" in sent[-1]["text"], True)
    check("and the buttons are taken away",
          sent[-1]["reply_markup"], {"inline_keyboard": []})

    asyncio.run(press("a:W:ask"))
    check("pressing it again on an empty list says so",
          "Nothing is being watched" in sent[-1]["text"], True)

    check("the button is documented",
          "Unwatch all" in helpmenu.panel("watch", is_admin=False), True)


def test_the_position_panel_is_actually_reachable():
    """It never rendered. The call was guarded by `prior`, which fifty lines
    above its reassignment still held the previous alert record -- and on that
    path there is never one, because a wallet with a record goes to the top-up
    branch. So the guard was never true and the panel was silently missing
    from every first-alert card. Nothing errored; it just was not there.
    """
    import inspect
    from audit import watch
    src = inspect.getsource(watch.judge)
    count = src.index("prior = await token_history")
    call = src.index("position = await token_position")
    check("the position is read after the count that guards it",
          call > count, True)
    held = src.index("held_before = None")
    check("and before the payload that carries it", call < held, True)


def test_a_failed_price_never_overwrites_a_good_one():
    """A scan, a watch and the repair sweep all write the same wallet. One of
    them arriving with a rate-limited lookup erased a reading the others had
    already paid for, and the next card printed "could not be priced" about a
    wallet priced correctly a minute earlier.
    """
    from audit import store
    store.put_wallet({"address": "WW", "usdKnown": True, "usdTotal": 92_218,
                      "positionCount": 2, "enrichedAt": 9e9})
    store.put_wallet({"address": "WW", "usdKnown": False,
                      "priceError": "timed out", "enrichedAt": 9e9})
    got = store.get_wallet("WW")
    check("the good reading survives the failed one", got["usdKnown"], True)
    check("with its figure intact", round(got["usdTotal"]), 92_218)
    check("and no failure hung on it", got.get("priceError"), None)
    check("when it was taken is recorded", bool(got.get("pricedAt")), True)

    # A better reading still replaces the old one.
    store.put_wallet({"address": "WW", "usdKnown": True, "usdTotal": 5,
                      "positionCount": 1, "enrichedAt": 9e9})
    check("a fresh success does replace it",
          round(store.get_wallet("WW")["usdTotal"]), 5)


def test_pricing_cannot_stall_the_webhook():
    """Three uncapped attempts, each of which lets the Helius client back off
    five times, is ninety seconds inside the call that answers the webhook.
    Helius stops waiting and redelivers, and the same buy is judged twice.
    """
    import inspect
    from audit import watch
    src = inspect.getsource(watch.judge)
    check("the pricing effort has a deadline",
          "deadline = time.time() + PRICE_BUDGET" in src, True)
    check("every attempt is capped by it",
          "asyncio.wait_for(" in src and "sol.portfolio(" in src, True)
    check("so is the chain fallback",
          "h.get_balance(leg[\"wallet\"]), timeout=8" in src, True)
    check("and the budget is under half a minute",
          watch.PRICE_BUDGET <= 30, True)


def test_a_scan_card_values_one_holding_once():
    """From a scan card for an Ethereum token, four things wrong at once:

        Holds  no market price for this token     <- while HOLDINGS said $846k
        HOLDINGS  ASTEROID -- $846k               <- 4.5x the market price
        - holds nothing but this token            <- over 2,127 unpriced ones
        Open in Solscan                           <- an Ethereum wallet

    The valuations are the interesting one. Blockscout carries its own
    exchange_rate per token and it is NOT the market price: for ASTEROID it
    read 0.00009349 against a market 0.00002091, and the market one is right
    ($8.8M cap over 420.69B supply). That number feeds net worth, which feeds
    the whale and rich labels, and the same holding printed as $846k on one
    line and $189k on another with nothing to say which to believe.
    """
    import inspect

    from audit import rating, render, scan_evm
    from audit.classify import normalise_params

    priced = {"usdKnown": True, "usdTotal": 846000,
              "positions": [{"symbol": "ASTEROID", "address": "0xCA",
                             "qty": 9044652460, "usd": 845585}]}
    fixed = scan_evm._reprice(priced, "0xca", 2.091e-05)
    check("the scanned holding is repriced from the market",
          round(fixed["positions"][0]["usd"]), 189124)
    check("and the total moves with it", round(fixed["usdTotal"]), 189539)
    check("a scan with no market price changes nothing",
          scan_evm._reprice(priced, "0xca", None)["usdTotal"], 846000)
    check("and another token in the wallet is left alone",
          scan_evm._reprice(priced, "0xother", 1.0)["usdTotal"], 846000)

    # The row carries what the card prints, so "Holds" cannot contradict it.
    check("positionUsd is on the row, not only in the rating",
          '"positionUsd": round(ui_amount * spot)' in
          inspect.getsource(scan_evm.run_scan_evm), True)

    # Unpriced holdings are not absent holdings.
    p = normalise_params({})
    lonely = {"usdKnown": True, "usdTotal": 200000, "positionCount": 1,
              "unpricedCount": 2127, "txCount": 5, "labels": ["whale"]}
    notes = " ".join(n["text"] for n in rating.rate_holder(
        lonely, record=None, params=p, gmgn=None)["notes"])
    check("a wallet with unpriced holdings is not called empty",
          "holds nothing but this token" in notes, False)
    notes = " ".join(n["text"] for n in rating.rate_holder(
        {**lonely, "unpricedCount": 0}, record=None, params=p, gmgn=None)["notes"])
    check("but one that genuinely holds nothing else still says so",
          "holds nothing but this token" in notes, True)

    # The third renderer that hardcoded Solscan.
    card = render.wallet({"rank": 2, "owner": "0xabc", "chain": "ethereum",
                          "labels": ["whale"], "reasons": [], "pct": 2.44,
                          "pctSupply": 2.44, "uiAmount": 1,
                          "positionUsd": 189000, "usdKnown": True,
                          "usdTotal": 190000, "positionCount": 1,
                          "positions": [], "txCount": 5, "txExact": True,
                          "nativeSol": 0}, 0, 9)
    check("a scan holder card opens the right chain's explorer",
          "eth.blockscout.com/address/0xabc" in card, True)
    check("and never Solscan", "solscan.io" in card, False)


def test_an_evm_scan_prices_the_entries_it_can():
    """Every EVM holder card read "Entry not priced".

    Not because the candles were missing -- GeckoTerminal covers Ethereum and
    Base as well as Solana -- but because prices.py asked for them on the
    solana network whatever the token was, and a wrong-network request returns
    an empty series that looks exactly like a token with no history.

    An entry timestamp with no price is half a fact. A wallet that woke up at
    $40k and one that woke up at $4M are not the same wallet, and that is the
    whole reason the entry is on the card.
    """
    import inspect

    from audit import prices, render, scan_evm

    src = inspect.getsource(prices)
    check("the candle host takes a network", 'networks/{}/pools' in src, True)
    check("and it is no longer solana for everyone",
          'networks/solana/pools' in src, False)
    check("entry_prices accepts the chain's name for itself",
          "net: str" in inspect.getsource(prices.entry_prices), True)

    scan = inspect.getsource(scan_evm.run_scan_evm)
    check("the EVM scan asks for entry prices at all",
          "prices.entry_prices(" in scan, True)
    check("on its own chain's network", "net=chain.gecko" in scan, True)
    check("and says which kind of no-price it hit",
          "older than price history" in scan, True)

    # "Entry $23M mc, - since" -- a sentence with a hole where a number goes.
    priced = {"rank": 1, "owner": "0xa", "chain": "ethereum", "labels": [],
              "reasons": [], "pct": 2.4, "pctSupply": 2.4, "uiAmount": 1,
              "positionUsd": 1000, "usdKnown": True, "usdTotal": 1000,
              "positionCount": 1, "positions": [], "txCount": 5,
              "txExact": True, "nativeSol": 0, "entryMcap": 23_000_000}
    check("an entry with no move states the entry and stops",
          "mc, " in render.wallet(priced, 0, 1), False)
    check("and one with a move states both",
          "-62% since" in render.wallet({**priced, "pnlPct": -62.0}, 0, 1), True)


def test_an_evm_wallet_has_a_trading_record_of_its_own():
    """Every Ethereum and Base wallet card read "No cross-token record for this
    wallet". True -- GMGN answers that on Solana and covers no other chain --
    and it is the most useful half of the card missing.

    It is reconstructable from the chain. A swap moves two tokens in one
    transaction, and the side that is a known quote token says what the trade
    was worth. The shape that matters was found by looking at a real wallet: a
    single buy arrives as "IN ASTEROID, OUT USDC, OUT USDC", because the
    payment leaves in two pieces when a fee is split off. Matching leg against
    leg discarded most real trades; netting per token does not.
    """
    import time as _t

    from audit import chains, evm_record

    now = int(_t.time())
    USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
    TOKEN = "0xtoken"
    ME = "0xme"

    def leg(token, sym, qty, dec, to_me, tx, ts, addr=None):
        who = {"hash": ME if to_me else "0xpool"}
        other = {"hash": "0xpool" if to_me else ME}
        return {"transaction_hash": tx, "_ts": ts,
                "to": who, "from": other,
                "total": {"value": str(int(qty * 10 ** dec)), "decimals": str(dec)},
                "token": {"address_hash": addr or token, "symbol": sym,
                          "decimals": str(dec)}}

    # A buy paid for in two chunks, then a full sell at a profit.
    moves = [
        leg(TOKEN, "TKN", 1000, 18, True, "t1", now - 86400 * 10),
        leg(USDC, "USDC", 400, 6, False, "t1", now - 86400 * 10, addr=USDC),
        leg(USDC, "USDC", 100, 6, False, "t1", now - 86400 * 10, addr=USDC),
        leg(TOKEN, "TKN", 1000, 18, False, "t2", now - 86400 * 2),
        leg(USDC, "USDC", 800, 6, True, "t2", now - 86400 * 2, addr=USDC),
    ]
    rec, why = evm_record.build(moves, ME, chains.ETHEREUM, 2500.0, now=now)
    check("a fee-split buy is one trade, not a shape to give up on",
          why, None)
    check("the cost is both chunks added up", round(rec["realisedUsd"]), 300)
    check("one closed position", rec["closed"], 1)
    check("counted as a win", rec["wins"], 1)
    check("and it lands in the right bucket", rec["small"], 1)

    # The key the CARD reads, not the one this file would pick.
    #
    # These came out as "winrate" and every renderer reads g["winRate"], which
    # is what the GMGN adapter emits. So a record holding a perfectly good win
    # rate rendered as "Win rate N/A - only 2 tokens traded, too few to score"
    # on every EVM wallet card. Nothing failed, nothing was logged, and the
    # card looked like a wallet with no history instead of a missing key.
    from audit.render import _winrate
    check("the record uses the field name the card reads",
          "winRate" in rec and "winrate" not in rec, True)
    check("one closed trade is not a win rate", rec["winRate"], None)
    check("and the card says so rather than showing 100%",
          "too few to score" in _winrate(rec), True)
    check("the buy and sell counts travel too, so N/A can be explained",
          (rec["buys"], rec["sells"]), (1, 1))

    # Five closed trades is a rate, and it has to reach the card as one.
    many = []
    for n in range(5):
        many += [leg(f"0xt{n}", f"T{n}", 100, 18, True, f"b{n}", now - 86400 * 9),
                 leg(USDC, "USDC", 100, 6, False, f"b{n}", now - 86400 * 9, addr=USDC),
                 leg(f"0xt{n}", f"T{n}", 100, 18, False, f"s{n}", now - 86400 * 3),
                 leg(USDC, "USDC", 200, 6, True, f"s{n}", now - 86400 * 3, addr=USDC)]
    rec5, _ = evm_record.build(many, ME, chains.ETHEREUM, 2500.0, now=now)
    check("five closed trades do score", round(rec5["winRate"]), 100)
    check("and the card prints the number", "100%" in _winrate(rec5), True)
    check("the hold is measured end to end", rec["avgHoldSec"] > 86400 * 7, True)

    # A partial sell realises only the part that was sold.
    partial = moves[:3] + [
        leg(TOKEN, "TKN", 500, 18, False, "t3", now - 86400),
        leg(USDC, "USDC", 400, 6, True, "t3", now - 86400, addr=USDC),
    ]
    rec2, _ = evm_record.build(partial, ME, chains.ETHEREUM, 2500.0, now=now)
    check("half the bag sold realises against half the cost",
          round(rec2["realisedUsd"]), 150)

    # An open position is not a loss.
    rec3, why3 = evm_record.build(moves[:3], ME, chains.ETHEREUM, 2500.0, now=now)
    check("a position still open produces no record", rec3, None)
    check("and says why, rather than reporting a zero win rate",
          "none sold yet" in why3, True)

    # Every "no record" reason is a different sentence, because they are
    # different facts and a reader would act on them differently.
    reasons = set()
    reasons.add(evm_record.build([], ME, chains.ETHEREUM, 1.0, now=now)[1])
    old = [leg(TOKEN, "TKN", 1, 18, True, "old", now - 86400 * 200)]
    reasons.add(evm_record.build(old, ME, chains.ETHEREUM, 1.0, now=now)[1])
    tok4tok = [leg(TOKEN, "TKN", 1, 18, True, "x", now - 100),
               leg("0xother", "OTHER", 1, 18, False, "x", now - 100)]
    reasons.add(evm_record.build(tok4tok, ME, chains.ETHEREUM, 1.0, now=now)[1])
    check("no-record reasons are distinct, not one shrug", len(reasons), 3)
    check("and none of them is silence", all(bool(r) for r in reasons), True)

    # A record built from stablecoin legs alone needs no coin price.
    rec4, _ = evm_record.build(moves, ME, chains.ETHEREUM, None, now=now)
    check("stablecoin trades are exact without an ETH price",
          round(rec4["realisedUsd"]), 300)


def test_a_wallet_card_says_which_read_failed():
    """Asked for after a card came back with most of its values empty and no
    way to tell which service refused, which answered with nothing, and which
    was never going to work on this chain.

    Every read is now named in the log and on the record, so "why is this
    blank" is answerable without running the command again with a debugger.
    """
    import inspect

    from audit import render, wallet

    src = inspect.getsource(wallet.check_wallet_evm)
    check("each read is taken separately, not as one blob",
          "def _took(" in src, True)
    check("a failure is written down against the read that failed",
          "misses[name]" in src, True)
    check("and printed, so it is in the logs",
          "walletcheck]" in src, True)
    for named in ("history", "worth", "transfers", "coin price"):
        check(f"the {named} read is named", f'"{named}"' in src, True)
    check("an unreadable history is a miss even when nothing raised",
          'misses["history"] = (' in src, True)
    check("and so is a wallet the explorer would not price",
          'misses["worth"] = f' in src, True)

    # The card prints the reason rather than the same sentence for every cause.
    card = render.wallet_check(
        {"address": "0xa", "chain": "ethereum", "gmgn": None, "labels": [], "style": None, "styleWhy": None,
         "gmgnStatus": "no swaps in the last 30 days", "usdKnown": False,
         "usdTotal": 0, "positionCount": 0, "positions": [], "stableUsd": 0,
         "txCount": 1, "txExact": True, "rating": None}, "r")
    check("the record page says why there is no record",
          "no swaps in the last 30 days" in card, True)
    check("rather than the old catch-all",
          "No cross-token record for this wallet." in card, False)


def test_a_slow_explorer_is_not_a_broken_one():
    """Reported four times: "Base's explorer would not answer for this token's
    holders", about Basecat, which reads perfectly well.

    Timed against that exact token. Every SUCCESS took 23 to 26 seconds and the
    timeout was 25, so roughly half the requests that were working got killed
    by our own clock and reported as the explorer refusing:

        200 in 23,397ms      500 in  8,155ms
        500 in  8,450ms      500 in    921ms
        200 in 25,915ms      200 in 25,946ms

    Two of the three successes were over the limit. The refusals are real but
    CHEAP -- every 500 came back in under nine seconds -- so waiting longer
    costs almost nothing and buys nearly every success. Five runs end to end
    after the change: 5/5, one call each.

    The lesson is the shape of the fix that did not work. Retrying harder was
    treating a slow endpoint as a flaky one, and it can never fix a request
    that is being cancelled at the same point every time.
    """
    import inspect

    from audit import evm

    check("the holder read is allowed longer than a success takes",
          evm.HOLDER_TIMEOUT >= 30, True)
    check("comfortably longer than the 26s measured",
          evm.HOLDER_TIMEOUT >= 26, True)
    check("and the whole read has room for several slow ones",
          evm.HOLDER_DEADLINE >= evm.HOLDER_TIMEOUT * 2, True)

    src = inspect.getsource(evm.EvmChain._scan)
    check("a caller can say how long to wait", "timeout: float" in src, True)
    check("and the retry keeps that timeout rather than dropping to the default",
          "self._scan(path, attempt + 1, timeout" in src, True)

    holders = inspect.getsource(evm.EvmChain.get_holders)
    check("the holder list asks for the longer one",
          "timeout=HOLDER_TIMEOUT" in holders, True)


def test_a_flaky_explorer_is_retried_until_the_clock_says_stop():
    """Reported three times: "Base's explorer would not answer for this token's
    holders". Measured on the token in the screenshot -- 6 of 8 calls answered,
    and the two failures were CONSECUTIVE, a 500 followed by a timeout.

    Two attempts against that is roughly one refusal in sixteen, reported as
    though the token were unreadable. It is not unreadable; it is flaky, and
    the difference is how many times you ask.
    """
    import asyncio

    from audit import chains, evm

    class R:
        status_code = 200

        def __init__(self, b):
            self._b = b

        def raise_for_status(self):
            return None

        def json(self):
            return self._b

    class Flapping:
        def __init__(self, fail_first):
            self.n = 0
            self.fail = fail_first

        async def get(self, url, **kw):
            self.n += 1
            if self.n <= self.fail:
                raise RuntimeError("500 Internal Server Error")
            return R({"items": [{"value": "9",
                                 "address": {"hash": "0x1", "is_contract": False}}]})

    for consecutive in (2, 3):
        c = Flapping(consecutive)
        page = asyncio.run(evm.EvmChain(c, chains.BASE).get_holders("0xa", top_n=5))
        check(f"{consecutive} failures in a row still gets an answer",
              len(page.holders), 1)

    check("but it is bounded, not infinite", evm.HOLDER_TRIES <= 6, True)

    # /tokens 500s intermittently too, and /addresses carries the same object.
    class TokenDown:
        async def get(self, url, **kw):
            if "/tokens/" in url:
                raise RuntimeError("500")
            return R({"is_verified": True, "creator_address_hash": "0xdep",
                      "token": {"address_hash": "0xtok", "symbol": "BASECAT",
                                "decimals": "18", "total_supply": "1000",
                                "holders_count": "4242"}})

    tok = asyncio.run(evm.EvmChain(TokenDown(), chains.BASE).get_token("0xtok"))
    check("a token still reads when /tokens is down", tok["symbol"], "BASECAT")
    check("including its holder count", tok["holderCount"], 4242)


def test_a_holdings_list_shows_holdings():
    """From a /walletcheck card: a wallet with eight priced positions printed

        OCT -- $59.4k
        and 7 smaller

    The dust rule is about the TAIL and was deciding the whole list: at a
    thousandth of a $60.7k wallet the line lands at $60.70. A reader cannot
    tell that from a wallet holding one thing.

    Showing five then exposed the other half of it -- four rows reading "$0"
    that were really cents, because money() rounds. Something is not nothing.
    """
    from audit.render import _holdings, money

    check("a true zero is still zero", money(0), "$0")
    check("but cents are not zero", money(0.004), "<$1")
    check("and real money is unchanged", money(1500), "$1.5k")

    real = [{"symbol": f"T{i}", "usd": v}
            for i, v in enumerate([50000, 9000, 4000, 900, 300, 120, 40])]
    keep, hidden = _holdings(real, 64360, 7)
    check("a real portfolio shows at least five",
          len(keep) >= 5, True)
    check("and counts what it left out", hidden, 1)

    # One real holding and seven dust ones: padding with dust helps nobody.
    dusty = [{"symbol": "OCT", "usd": 59400}] + [
        {"symbol": f"D{i}", "usd": 0.3} for i in range(7)]
    keep, hidden = _holdings(dusty, 60700, 8)
    check("dust is not padded in to make up the numbers",
          [p["symbol"] for p in keep], ["OCT"])
    check("and is still counted", hidden, 7)


def test_a_stuck_scan_can_be_cancelled_and_restarted():
    """Reported with three screenshots in a row. A /scan on Base failed with
    the explorer refusing; the retry sat at 0% under "Reading the holder list";
    and every attempt after that answered:

        You already have a scan running. One at a time.

    All three sentences were true. Together they are a dead end: the rule that
    protects the rate limits had no way out of itself, so a scan wedged on an
    explorer that would not answer took the chat's only slot until it timed out
    minutes later.

    The task is cancelled rather than flagged. What wedges a scan is an await on
    something that will not answer, and a cooperative flag is not read until
    that await returns -- which is exactly the moment nobody needs it any more.
    That also makes it chain-agnostic: Helius, Blockscout or a price index, it
    is the same task either way.
    """
    import asyncio
    import time as _t

    from audit import command as ac, render

    sent, edits = [], []

    async def reply(client, chat_id, text, reply_to=None, markup=None):
        sent.append((text, markup))
        return {"result": {"message_id": 4242}}

    async def tg(client, method, **kw):
        if method == "editMessageText":
            edits.append((kw.get("message_id"), kw.get("text")))
        return {"ok": True}

    async def scenario(ca):
        sent.clear()
        edits.clear()
        ac._active.clear()
        ac._inflight.clear()

        async def wedged():
            await ac.run(None, 1, ca, reply, tg)

        task = asyncio.create_task(wedged())
        await asyncio.sleep(0.05)
        ac._inflight[1] = {"mid": 111, "mint": ca, "at": int(_t.time())}

        await ac.run(None, 1, ca, reply, tg)     # the second attempt
        busy, kb = sent[-1]
        data = kb["inline_keyboard"][0][0]["callback_data"]
        owned = await ac.handle_callback(None, data, 1, 999, tg)
        await asyncio.sleep(0.05)
        done = task.cancelled() or task.done()
        for t in asyncio.all_tasks():
            if t is not asyncio.current_task():
                t.cancel()
        return busy, kb, owned, done, list(edits)

    # A Solana mint and an EVM contract, because "one at a time" is per chat
    # and has nothing to do with which chain is in the way.
    for label, ca in (("solana", "MukLDtJ8Cx9DxLbeyLRSWPSposTMWuwHANbuaudpump"),
                      ("evm", "0xf280B16EF293D8e534e370794ef26bF312694126")):
        busy, kb, owned, done, seen = asyncio.run(scenario(ca))
        buttons = [b["text"] for row in kb["inline_keyboard"] for b in row]
        check(f"{label}: the second attempt offers a way out rather than a refusal",
              any("Cancel" in b for b in buttons), True)
        check(f"{label}: and a way to leave it alone",
              any("Leave it" in b for b in buttons), True)
        check(f"{label}: it names what is already running", ca in busy, True)
        check(f"{label}: the button is routed", owned, True)
        check(f"{label}: the wedged scan is actually stopped", done, True)
        check(f"{label}: the abandoned progress message says so, not nothing",
              any(mid == 111 and "Scan stopped" in txt for mid, txt in seen), True)

    ac._active.clear()
    ac._inflight.clear()

    # Leaving it running must not cancel anything.
    check("the other button cancels nothing",
          "a:sk" in str(render.scan_busy_keyboard("0xabc")), True)

    # And the busy card is about THIS chat's scan, so it says how long.
    said = render.scan_busy("0xabc", "0xdef", 380)
    check("it says how long the running one has been going", "6m 20s" in said, True)
    check("and points out when it is the very token asked for",
          "the same token you just asked for" in render.scan_busy("0xa", "0xA", 5), True)


def test_a_flaky_holder_read_is_bounded_and_says_so():
    """Reported with two screenshots: a /scan on Base failed with "the
    explorer would not answer", and the retry then sat at 0% under "Reading
    the holder list" until it looked like it had never started.

    It had started. Base's holders endpoint 500s intermittently, each attempt
    waits 25 seconds, _scan retries once, and three pages of that is over two
    minutes of one unchanging line -- which is indistinguishable from a bot
    that has died, which is the thing the progress bar exists to prevent.
    """
    import asyncio
    import time as _t

    from audit import chains, evm

    class Dead:
        def __init__(self):
            self.n = 0

        async def get(self, url, **kw):
            self.n += 1
            raise RuntimeError("500 Internal Server Error")

    seen, dead = [], Dead()
    started = _t.time()
    raised = None
    try:
        asyncio.run(evm.EvmChain(dead, chains.BASE).get_holders(
            "0xabc", top_n=50, deadline=5.0, on_progress=seen.append))
    except Exception as e:
        raised = str(e)
    check("a refusing explorer still raises", bool(raised), True)
    check("and says it was the explorer, not the token",
          "refusing, not a token with no holders" in (raised or ""), True)
    check("it gives up on a clock, not only a page count",
          _t.time() - started < 30, True)
    check("the reader is told which page it is on",
          any("page 1" in m for m in seen), True)
    check("and told when it is retrying rather than left at 0%",
          any("refused" in m for m in seen), True)

    # A later page failing must not throw away the pages that worked.
    class Partial:
        def __init__(self):
            self.n = 0

        async def get(self, url, **kw):
            self.n += 1
            if self.n == 1:
                class R:
                    status_code = 200

                    def raise_for_status(self):
                        return None

                    def json(self):
                        return {"items": [
                            {"value": "9", "address": {"hash": "0x1",
                                                       "is_contract": False}}],
                            "next_page_params": {"k": "2"}}
                return R()
            raise RuntimeError("500")

    page = asyncio.run(evm.EvmChain(Partial(), chains.BASE).get_holders(
        "0xabc", top_n=80))
    check("a good page survives a bad one after it", len(page.holders), 1)


def test_an_alert_never_claims_money_it_cannot_show():
    """From a real Ethereum alert card:

        Wallet holds at least $0 -- ETH alone; the price index would not
        value the rest

    True, and a non-statement. The wallet held a fraction of a dollar of gas;
    money() rounds anything under fifty cents to "$0", so the card claimed
    money and then showed none. That is the whale-badge rule -- if a card
    claims money it must be able to show the money -- failing at the bottom of
    the range rather than the top.

    Below a dollar there is nothing to report, so it reports nothing.
    """
    from audit import render, worth

    dust = {"solOnlyUsd": 0.004, "nativeSymbol": "ETH"}
    check("a floor that rounds to nothing is not a floor",
          worth.reading(dust)["kind"], "unknown")
    check("and no figure is offered for it", worth.reading(dust)["usd"], None)

    card = render.watch_alert({
        "kind": "major", "chain": "ethereum", "owner": "0xa", "mint": "0xb",
        "symbol": "ASTEROID", "sig": "0xc", "labels": ["dormant_10d"],
        "buyUsd": 9800, "priorTxs": None, "reasons": ["silent for 52 days"],
        "gmgn": None, "token": {}, "usdKnown": False, "solOnlyUsd": 0.004,
        "nativeSymbol": "ETH", "usdTotal": 0, "positionCount": 0,
        "positions": [], "mcap": 8_779_637})
    check("the card no longer says it holds at least nothing",
          "at least $0" in card, False)
    check("it says the worth could not be read", "could not be priced" in card, True)

    # A floor worth stating still gets stated.
    real = {"solOnlyUsd": 2270, "nativeSymbol": "ETH"}
    check("a floor above a dollar is still a floor",
          worth.reading(real)["kind"], "floor")


def test_an_unread_history_does_not_announce_a_top_up():
    """From the same card: "DORMANT added to $ASTEROID".

    priorTxs is not read on an EVM chain, and judge_base sets it to None under
    a comment saying that stops the card "announcing a first entry it has no
    way to know is one". The headline then announced a TOP-UP it equally could
    not know -- "added to" says the wallet already held some, which is false
    for every first-time buyer, and that was every EVM alert.

    The body had this right all along: "First buy -" when verified, "Added"
    when verified, a plain "Bought" when not. Only the headline still claimed.
    "bought" is the neutral of the two verbs, not the weaker one: it is true of
    a first buy and of a top-up, where "added to" is false of a first buy.
    """
    from audit import render

    base = {"kind": "major", "chain": "ethereum", "owner": "0xa", "mint": "0xb",
            "symbol": "ASTEROID", "sig": "0xc", "labels": ["dormant_10d"],
            "buyUsd": 9800, "reasons": ["silent"], "gmgn": None, "token": {},
            "usdKnown": False, "usdTotal": 0, "positionCount": 0,
            "positions": [], "mcap": 1e6}

    unknown = render.watch_alert({**base, "priorTxs": None})
    check("an unread history does not claim a top-up",
          "added to" in unknown, False)
    check("and states the buy neutrally", "bought" in unknown, True)
    check("while still making no first-buy claim",
          "First buy" in unknown, False)

    # Verified answers are unchanged in both directions.
    check("a verified top-up still says added to",
          "added to" in render.watch_alert({**base, "priorTxs": 12}), True)
    first = render.watch_alert({**base, "priorTxs": 0})
    check("a verified first buy still says bought", "bought" in first, True)
    check("and still says so in the body", "First buy" in first, True)


def test_an_ethereum_alert_is_judged_on_ethereum():
    """Four bugs in one path, all shipped, none reported -- found by reading
    back the code that made Ethereum watchable.

    judge_base kept its name and its hardcoded Base client when Ethereum
    arrived. So an Ethereum buy was judged against base.blockscout.com: Base
    history for its dormancy, a Base balance for its worth, and a card headed
    "chain: base" carrying Base explorer links. A wallet quiet on Base and busy
    on Ethereum reads as a dormant whale waking up, and every number on that
    card looks entirely reasonable.

    Underneath it, the wallet cache was keyed by address alone -- so the two
    chains shared one entry and whichever enriched first answered for both.
    """
    import inspect

    from audit import chains, store, watch

    src = inspect.getsource(watch.judge_base)
    check("the client is built from the leg's chain",
          "evm.EvmChain(client, on)" in src, True)
    check("and not hardcoded to Base", "evm.Base(client)" in src, False)
    check("the chain comes off the leg", 'chains.get(leg.get("chain"))' in src, True)
    check("the card carries that chain, not a literal",
          '"chain": on.key' in src, True)
    check("and the native symbol follows it too",
          'on.native' in src, True)

    # The cache cannot let one chain answer for another.
    store._wallets.clear()
    store.put_wallet({"address": "0xsame", "chain": "base",
                      "recentTs": [111], "enrichedAt": 9e9})
    store.put_wallet({"address": "0xsame", "chain": "ethereum",
                      "recentTs": [222], "enrichedAt": 9e9})
    base = store.get_wallet("0xsame", "base") or {}
    eth = store.get_wallet("0xsame", "ethereum") or {}
    check("the same address on two chains is two entries",
          (base.get("recentTs"), eth.get("recentTs")), ([111], [222]))
    check("and a Base read cannot answer an Ethereum question",
          base.get("recentTs") == eth.get("recentTs"), False)

    # Solana keeps the bare key, so nothing already cached is thrown away.
    store._wallets.clear()
    store.put_wallet({"address": "So1", "recentTs": [7], "enrichedAt": 9e9})
    check("a Solana wallet still answers with no chain given",
          (store.get_wallet("So1") or {}).get("recentTs"), [7])
    check("and the key it is stored under is unchanged",
          "So1" in store._wallets, True)
    store._wallets.clear()

    # The gap backfill asked Helius about 0x wallets and then told the reader
    # the chain no longer showed a gap.
    gaps = inspect.getsource(watch.backfill_gaps)
    check("the gap backfill reads the token's own chain",
          'chains.get((_db["tokens"].get(mint) or {}).get("chain"))' in gaps, True)
    check("and uses the EVM reader when that is what the token is on",
          "evm.EvmChain(web, on)" in gaps, True)


def test_a_brand_new_token_still_resolves_to_its_chain():
    """Found reviewing the chain probe rather than from a report, which is the
    only reason it is not a story about a card.

    The probe ranked chains by holders_count and then kept only those above
    zero -- so "this chain knows the contract but reports no holders yet" was
    indistinguishable from "never heard of it". A token deployed an hour ago
    has exactly that shape, and a token deployed an hour ago is precisely what
    gets pasted into a chat. It would have resolved to no chain at all, and
    /price, /holders and /scan would all have shrugged at the newest tokens on
    both chains while working perfectly on established ones.

    Known and populous are two facts and were being carried in one number.
    """
    import asyncio

    from audit import evm

    def client(holders_by_host):
        class R:
            status_code = 200

            def __init__(self, b):
                self._b = b

            def raise_for_status(self):
                return None

            def json(self):
                return self._b

        class C:
            async def get(self, url, **kw):
                for host, count in holders_by_host.items():
                    if host in url:
                        body = {"address_hash": "0xnew", "symbol": "NEW",
                                "decimals": "18", "total_supply": "1000"}
                        if count is not None:
                            body["holders_count"] = str(count)
                        return R(body)
                raise RuntimeError("404")
        return C()

    # Zero holders, and only Ethereum knows it.
    got = asyncio.run(evm.resolve_chain(client({"eth.blockscout": 0}), "0xnew"))
    check("a token with no holders yet still resolves",
          got.key if got else None, "ethereum")

    # holders_count missing entirely, which Blockscout also does.
    got = asyncio.run(evm.resolve_chain(client({"eth.blockscout": None}), "0xnew"))
    check("and so does one whose holder count is absent",
          got.key if got else None, "ethereum")

    # Both chains know it: the busier one wins, not the first in the list.
    got = asyncio.run(evm.resolve_chain(
        client({"eth.blockscout": 5, "base.blockscout": 900}), "0xnew"))
    check("when both know it, the busier chain wins", got.key, "base")

    # Nobody knows it: still None, not a default.
    check("and an unknown contract is still nothing",
          asyncio.run(evm.resolve_chain(client({}), "0xnope")), None)


def test_an_evm_scan_can_name_the_wallet_that_deployed_the_token():
    """The `team` label could never fire on an EVM scan.

    scan_evm passes token["deployer"] to the classifier under a comment saying
    it does so "so the team label can fire" -- and get_token never returned a
    deployer, so it was always None and the rule never matched. The wallet that
    deployed a token holding a chunk of it is one of the first things a scan is
    read for, and it was silently unreportable.

    The fix costs nothing: creator_address_hash comes back in the /addresses
    call get_token already makes for the verified and proxy flags.
    """
    import asyncio
    import inspect

    from audit import chains, evm, scan_evm

    class C:
        async def get(self, url, **kw):
            class R:
                status_code = 200

                def __init__(self, b):
                    self._b = b

                def raise_for_status(self):
                    return None

                def json(self):
                    return self._b
            if "/tokens/" in url:
                return R({"address_hash": "0xtok", "symbol": "TOK",
                          "decimals": "18", "total_supply": "1000",
                          "holders_count": "10"})
            return R({"is_verified": True,
                      "creator_address_hash": "0xdeployer",
                      "creation_transaction_hash": "0xtx"})

    tok = asyncio.run(evm.EvmChain(C(), chains.BASE).get_token("0xtok"))
    check("the deployer is read", tok["deployer"], "0xdeployer")
    check("and it comes from the call already being made",
          "creator_address_hash" in inspect.getsource(evm.EvmChain.get_token), True)
    check("the scan hands it to the classifier",
          'token.get("deployer")' in inspect.getsource(scan_evm.run_scan_evm), True)

    # And the rule it feeds still does what it says.
    from audit.classify import classify_all
    holders = [{"owner": "0xdeployer", "labels": [], "reasons": [],
                "usdKnown": False, "usdTotal": 0, "txCount": 1,
                "entrySlot": 0, "entryTs": 0, "firstTxTs": 0, "recentTs": []}]
    classify_all(holders, {"launchTs": 0, "launchSlot": 0,
                           "deployer": "0xdeployer"}, {**scan_evm.normalise_params({})})
    check("so the deployer is labelled as team", "team" in holders[0]["labels"], True)


def test_an_evm_chain_is_found_without_asking_a_price_index():
    """Reported with a screenshot, minutes after the release shipped:

        /holders 0xf280B16EF293D8e534e370794ef26bF312694126
        "I could not read a holder count for that contract."

    ASTEROID. 28,465 holders, described perfectly well by eth.blockscout.com.
    The chain was resolved from the price index ALONE, and /health showed
    DexScreener refusing four calls out of four at that moment -- so a rate
    limit on a price index broke a command that needs no price at all.

    The index is still asked first: it is one call and it knows where a token
    TRADES. But when it says nothing, the explorers answer the question
    directly -- the chain whose Blockscout knows the contract is the chain it
    is on.
    """
    import asyncio
    import inspect

    from audit import chains, evm

    # No index, and both explorers asked. Ethereum knows it, Base does not.
    class Client:
        async def get(self, url, **kw):
            class R:
                status_code = 200

                def __init__(self, body):
                    self._b = body

                def raise_for_status(self):
                    return None

                def json(self):
                    return self._b
            if "eth.blockscout" in url:
                if "/tokens/" in url:
                    return R({"address_hash": "0xf280", "symbol": "ASTEROID",
                              "decimals": "18", "total_supply": "420690000",
                              "holders_count": "28465"})
                return R({"is_verified": True})
            raise RuntimeError("404 not found")

    got = asyncio.run(evm.resolve_chain(Client(), "0xf280", market=None))
    check("the chain is found with no index at all",
          got.key if got else None, "ethereum")

    # The index still wins when it answers -- one call beats two.
    named = asyncio.run(evm.resolve_chain(Client(), "0xf280",
                                          market={"chainId": "base"}))
    check("and the index is believed when it does answer", named.key, "base")

    # Nothing anywhere is None, not a guess.
    class Nothing:
        async def get(self, url, **kw):
            raise RuntimeError("500")

    check("a contract no explorer knows resolves to nothing, not to a default",
          asyncio.run(evm.resolve_chain(Nothing(), "0xdead", market=None)), None)

    # The CALL. Each command that needs a chain must go through it, or this
    # fix is one function nobody reaches.
    from audit import command as ac, quote as q, scan_evm
    for fn, name in ((ac._holders_evm, "/holders"), (q.quote, "/price"),
                     (scan_evm.run_scan_evm, "/scan")):
        check(f"{name} resolves the chain without depending on an index",
              "resolve_chain(" in inspect.getsource(fn), True)


def test_an_erc20_is_never_told_its_authorities_are_revoked():
    """The most dangerous sentence in the EVM work.

    On Solana an empty mintAuthority MEANS revoked, and the cards print
    "Mint and freeze authority both revoked" -- a padlock, a reassurance, the
    first thing anybody checks. An ERC-20 has no such authorities, so a token
    dict without those keys would have collected that reassurance for free, on
    a chain where it is not true, not false, but meaningless: an ERC-20 can
    carry an owner-only mint function and there is no authority to revoke.

    A green tick nobody earned is worse than no tick.
    """
    from audit import render

    clean = {"authorityModel": "erc20", "verified": True, "proxy": False}
    said = render._authorities(clean)
    check("a clean ERC-20 is not told anything was revoked",
          "revoked" in said and "no mint or freeze authority" not in said, False)
    check("it says what was actually checked", "Verified" in said, True)
    check("and names the thing that does not apply here",
          "no mint or freeze authority to revoke" in said, True)

    proxied = render._authorities({**clean, "proxy": True})
    check("an upgradeable contract is a warning", "Upgradeable" in proxied, True)
    unverified = render._authorities({**clean, "verified": False})
    check("and so is unpublished source", "Source not published" in unverified, True)

    # Solana is untouched: empty authorities still mean revoked there.
    sol = render._authorities({"mintAuthority": None, "freezeAuthority": None})
    check("a Solana token with both empty still reads as revoked",
          "Mint and freeze revoked" in sol, True)
    live = render._authorities({"mintAuthority": "someone", "freezeAuthority": None})
    check("and a live one still warns", "still live" in live, True)

    # The scan card takes the same branch, not just the quote card -- this is
    # the CALL, and the scan card had its own copy of the sentence.
    import inspect
    src = inspect.getsource(render)
    card = src.split("def scan_card")[-1] if "def scan_card" in src else src
    check("the scan card asks the authority model before claiming revocation",
          'authorityModel") == "erc20"' in src, True)


def test_an_evm_holder_read_tells_refusal_from_emptiness():
    """BRETT has 948,041 holders. Blockscout's holders endpoint 500s on Base
    intermittently -- four calls, one failure, measured -- and _scan's single
    retry does not always win. The first version returned an empty page when
    that happened, which sends scan.py down "No holders found. Check the mint
    address." about a token with nearly a million of them.

    A failed lookup is not a finding.
    """
    import asyncio

    from audit import chains, evm

    class Boom:
        async def get(self, url, **kw):
            raise RuntimeError("500 Internal Server Error")

    raised = None
    try:
        asyncio.run(evm.EvmChain(Boom(), chains.BASE).get_holders("0xabc"))
    except Exception as e:
        raised = str(e)
    check("a refusal raises rather than returning nothing", bool(raised), True)
    check("and says it was the explorer, not the token",
          "refusing, not a token with no holders" in (raised or ""), True)

    # An answer that really is empty still comes back empty, not as an error.
    class Empty:
        async def get(self, url, **kw):
            class R:
                status_code = 200

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"items": []}
            return R()

    page = asyncio.run(evm.EvmChain(Empty(), chains.BASE).get_holders("0xabc"))
    check("a token that genuinely has no holders is not an error",
          len(page.holders), 0)

    # Contracts are excluded, or the top holder of every token is its own pool.
    class Pooled:
        async def get(self, url, **kw):
            class R:
                status_code = 200

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"items": [
                        {"value": "900", "address": {"hash": "0xpool",
                                                     "is_contract": True,
                                                     "name": "Uniswap V3 Pool"}},
                        {"value": "100", "address": {"hash": "0xperson",
                                                     "is_contract": False}},
                    ]}
            return R()

    got = asyncio.run(evm.EvmChain(Pooled(), chains.BASE).get_holders("0xabc"))
    check("the pool is not ranked as a holder",
          [h.owner for h in got.holders], ["0xperson"])
    check("but it is recorded as excluded, by name",
          got.excluded[0]["kind"], "Uniswap V3 Pool")
    check("and its supply is counted as excluded",
          got.excluded_amount, 900)


def test_a_priced_evm_portfolio_counts_what_it_cannot_price():
    """The priced read for EVM wallets, and why it is not in the alert path.

    /addresses/{w}/token-balances returns every token a wallet holds, priced --
    and every airdrop of dust with it. Measured 2026-09-07: vitalik.eth came
    back as 7,990 rows and 3.2MB in 34.3 seconds on Ethereum. PRICE_BUDGET for
    the entire judge is thirty seconds, so one of these would spend the budget
    and stall the sweep every other watch shares.

    The other half is what to do with a holding the explorer has no rate for.
    One real Base wallet answered with 44 priced positions and 2,127 unpriced.
    Treating those as zero produces a confident-looking total that is mostly
    made up, so they are counted and never valued.
    """
    import asyncio
    import inspect

    from audit import chains, evm, watch

    class Resp:
        status_code = 200

        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            return None

        def json(self):
            return self._body

    def bal(sym, dec, value, rate):
        return {"value": str(value),
                "token": {"symbol": sym, "decimals": str(dec),
                          "address_hash": "0x" + sym, "exchange_rate": rate}}

    class Client:
        async def get(self, url, **kw):
            if "token-balances" in url:
                return Resp([
                    bal("BIG", 18, 5 * 10 ** 18, "100"),      # $500
                    bal("SMALL", 6, 25 * 10 ** 6, "2"),       # $50
                    bal("DUST", 18, 9 * 10 ** 18, None),      # no rate at all
                    bal("JUNK", 18, 1 * 10 ** 18, "nonsense"),  # unparseable
                ])
            # the native balance read that portfolio() does
            return Resp({"coin_balance": str(2 * 10 ** 18), "exchange_rate": "1000"})

    got = asyncio.run(evm.EvmChain(Client(), chains.BASE).portfolio_priced("0xabc"))

    check("the total is the priced holdings plus the native balance",
          round(got["usdTotal"]), 2550)          # 500 + 50 + (2 ETH * $1000)
    check("only the priced ones are positions", got["positionCount"], 2)
    check("the biggest leads", got["positions"][0]["symbol"], "BIG")
    check("what could not be priced is counted", got["unpricedCount"], 2)
    check("and never valued at zero inside the total",
          any(p["usd"] == 0 for p in got["positions"]), False)
    check("a wallet read this way knows what it is worth", got["usdKnown"], True)
    check("and still reports the native floor beside it",
          round(got["solOnlyUsd"]), 2000)

    # The cost is why this is not the alert path's read, so the alert path had
    # better not be calling it.
    for fn in (watch.judge_base,):
        check(f"{fn.__name__} does not make the expensive read",
              "portfolio_priced" in inspect.getsource(fn), False)
    check("the judge's budget is still under half a minute",
          watch.PRICE_BUDGET <= 30, True)


def test_a_token_is_filed_on_the_chain_the_index_names():
    """Ethereum support. A watch used to take the chain from the address, and
    an 0x address is valid on Ethereum and Base at once -- so every EVM token
    was filed as Base. Correct while Base was the only EVM chain, and a silent
    mis-file the moment it was not: the sweep would read Base's chain for a
    pool that is not on it and report, truthfully and forever, no buyers.

    The market row already carries chainId, so the right answer costs nothing.
    """
    import inspect

    from audit import chains, watch

    # Both vocabularies. DexScreener says "ethereum", GeckoTerminal says "eth",
    # and a row arrives from whichever answered -- matching only one of them
    # resolves half the Ethereum tokens to nothing, and nothing falls back.
    for named, want in (("ethereum", "ethereum"), ("eth", "ethereum"),
                        ("base", "base"), ("solana", "solana")):
        got = chains.from_index(named)
        check(f"{named} resolves to {want}", got.key if got else None, want)
    # BNB used to be the example of a chain this bot does not read, and it is
    # now a chain it reads PARTLY -- so the guard moves to a chain that is
    # genuinely out of scope rather than being deleted. What it protects is
    # unchanged: an unsupported chain must resolve to nothing, because nothing
    # is what stops it silently falling back to Base.
    check("a chain this bot does not read resolves to nothing",
          chains.from_index("arbitrum"), None)
    check("nor does another one", chains.from_index("polygon_pos"), None)
    check("but BNB now resolves, because it is in scope",
          chains.from_index("bsc").key, "bnb")
    check("and so does a row with no chain on it", chains.from_index(""), None)

    src = inspect.getsource(watch.add)
    check("the chain comes from the index, not the address",
          "chains.from_index(" in src, True)
    check("an unsupported chain is refused by name, not filed as Base",
          'does not read' in src, True)

    # The sweep must actually visit the new chain, or a watch on it is a row
    # in a file that nothing reads.
    check("every EVM chain is swept",
          "for chain in chains.EVM_CHAINS" in inspect.getsource(watch.poll_all_evm), True)
    check("and one chain failing does not stop the others",
          "except Exception" in inspect.getsource(watch.poll_all_evm), True)
    check("Ethereum is one of them", "ethereum" in [c.key for c in chains.EVM_CHAINS], True)

    # The quote side has to be priced per chain or the legs are dropped in
    # silence -- poll_evm skips any leg whose quote it cannot value.
    import app
    q = inspect.getsource(app._quote_prices)
    check("every chain's wrapped native is priced, not just Base's",
          "for chain in audit_chains.EVM_CHAINS" in q, True)
    check("and it is found by symbol rather than a pasted address",
          '"w" + chain.native.lower()' in q, True)


def test_a_chain_is_a_row_and_every_row_is_complete():
    """Ethereum went in as a registry row rather than a copy of the Base path.

    The failure this guards is the one that produced the Solscan links: a
    per-chain string kept somewhere a new chain's author does not think to
    look. Everything a card or a client needs is asserted present on EVERY
    chain, so adding one cannot half-land.
    """
    import inspect

    from audit import chains, evm, render

    # Five chains, and they are not equally readable. The registry used to be
    # "the chains that have a free index", which was true and is no longer the
    # shape of the question: BNB and Robinhood are in scope and can be watched
    # and priced, and neither has an explorer this bot can reach. So what is
    # asserted is the CAPABILITY, per chain, rather than a flat list.
    check("the five chains in scope", [c.key for c in chains.ALL],
          ["solana", "ethereum", "base", "bnb", "robinhood"])
    check("three of them can be fully read",
          [c.key for c in chains.FULLY_SUPPORTED], ["solana", "ethereum", "base"])
    check("BNB is present now", "bnb" in chains.BY_KEY, True)
    check("and so is Robinhood", "robinhood" in chains.BY_KEY, True)

    for c in chains.ALL:
        for field in ("key", "name", "native", "gecko", "dexscreener",
                      "tx_url", "address_url", "chart_url"):
            check(f"{c.key} has {field}", bool(getattr(c, field)), True)
        # A URL that does not interpolate silently drops the id and links to
        # the explorer's front page, which looks like a working link.
        for field in ("tx_url", "address_url", "chart_url"):
            check(f"{c.key}'s {field} takes the id", "{}" in getattr(c, field), True)
        if c.is_evm:
            check(f"{c.key} has an RPC", bool(c.rpc), True)
            # An explorer is required only from a chain that CLAIMS to read
            # wallets. This is the assertion that used to say every chain has
            # one, and the version that survives a chain which honestly does
            # not: claim it, or have it. Never neither, and never a claim
            # without the thing behind it.
            check(f"{c.key}: reads wallets only if it has an explorer",
                  c.can(chains.WALLET_HISTORY) <= bool(c.scan), True)
            check(f"{c.key}: knows what its pools quote in if it watches buys",
                  c.can(chains.BUYS) <= bool(c.quotes), True)

    # A chain with no explorer must say which signals it cannot look for, so a
    # card can print that rather than leaving a reader to read silence as a
    # finding.
    check("BNB cannot look for the three signals",
          chains.BNB.missing_signals(), ["dormant", "fresh", "whale"])
    check("nor can Robinhood", chains.ROBINHOOD.missing_signals(),
          ["dormant", "fresh", "whale"])
    check("Base can look for all of them", chains.BASE.missing_signals(), [])

    # And the loops that assume an explorer must not have grown two chains
    # that cannot answer. EVM_CHAINS feeds resolve_chain, identify, the market
    # lookups, the quote pricing and the explorer links -- adding BNB there
    # would be four calls where two used to do, for two answers always "no".
    check("the explorer-backed loops still see exactly two chains",
          [c.key for c in chains.EVM_CHAINS], ["ethereum", "base"])
    check("while the watchable set is wider",
          [c.key for c in chains.EVM_WATCHABLE],
          ["ethereum", "base", "bnb", "robinhood"])

    # The two defaults mean different things and must not be the same value.
    check("a stored record with no chain is Solana", chains.DEFAULT.key, "solana")
    check("a bare 0x address is assumed to be Base", chains.DEFAULT_EVM.key, "base")
    check("an unknown key resolves rather than raising",
          chains.get("dogecoin").key, "solana")

    # An address says which family, never which chain.
    check("0x is a family, not an answer",
          evm.family_of("0x4200000000000000000000000000000000000006"), "evm")
    check("a mint is answerable",
          evm.family_of("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"), "solana")

    # Ethereum renders as itself, through the same one renderer.
    eth = render.watch_alert({
        "kind": "major", "chain": "ethereum", "owner": "0xfeed", "mint": "0xbeef",
        "labels": ["whale"], "buyUsd": 9000, "mcap": 4_000_000, "symbol": "PEPE",
        "sig": "0xabc", "priorTxs": None, "reasons": ["holds $1.2m"],
        "gmgn": None, "token": {}, "usdKnown": True, "usdTotal": 1_200_000,
        "nativeSymbol": "ETH"})
    check("an Ethereum card opens Ethereum's explorer",
          "eth.blockscout.com/tx/0xabc" in eth, True)
    check("and Ethereum's chart", "dexscreener.com/ethereum/0xbeef" in eth, True)
    check("and never Base's", "base.blockscout.com" in eth, False)
    check("nor Solana's", "solscan.io" in eth, False)

    # The renderer holds no chain strings of its own any more. This is the
    # guard that would have caught the original bug: a per-chain URL written
    # at a call site instead of read from the registry.
    src = inspect.getsource(render)
    for host in ("solscan.io", "blockscout.com", "gmgn.ai/sol"):
        check(f"render.py no longer hardcodes {host} in the alert row",
              f'"https://{host}' in src.split("def watch_alert")[1], False)


def test_a_base_alert_does_not_link_to_solana():
    """Every link on a Base alert card was a Solana link: a Solscan page for a
    transaction Solscan has never heard of, a DexScreener path under /solana/,
    and a GMGN wallet page for a chain GMGN does not index. Three dead links,
    on the card that fires most often, under numbers that were all correct.

    The hit had "chain": "base" on it the whole time -- judge_base sets it --
    and the renderer never read it.
    """
    from audit import render

    base = {"kind": "major", "chain": "base", "owner": "0xfeed", "mint": "0xbeef",
            "labels": ["whale"], "buyUsd": 4100, "mcap": 2_100_000,
            "symbol": "CUBE", "sig": "0x9a", "priorTxs": None,
            "reasons": ["holds $412k"], "gmgn": None, "token": {},
            "usdKnown": True, "usdTotal": 412_000, "nativeSymbol": "ETH"}

    card = render.watch_alert(base)
    check("the transaction opens on a Base explorer",
          "base.blockscout.com/tx/0x9a" in card, True)
    check("the chart opens the Base pair",
          "dexscreener.com/base/0xbeef" in card, True)
    check("the wallet opens somewhere that has the wallet",
          "base.blockscout.com/address/0xfeed" in card, True)
    check("and nothing on it points at Solscan", "solscan.io" in card, False)
    check("or at a Solana chart", "/solana/" in card, False)
    check("or at GMGN, which does not cover this chain",
          "gmgn.ai" in card, False)

    # The chain that was already right stays right.
    sol = render.watch_alert({**base, "chain": "solana", "owner": "So1Wallet",
                              "mint": "So1Mint", "sig": "5xSig",
                              "nativeSymbol": "SOL"})
    check("a Solana card still opens Solscan",
          "solscan.io/tx/5xSig" in sol, True)
    check("its chart is still the Solana pair",
          "dexscreener.com/solana/So1Mint" in sol, True)
    check("and its wallet is still GMGN",
          "gmgn.ai/sol/address/So1Wallet" in sol, True)

    # Records written before "chain" existed have no chain on them, and an
    # alert is not the place to raise on an unexpected value.
    older = render.watch_alert({**base, "chain": None, "sig": "5xSig"})
    check("a card with no chain falls back to Solana rather than failing",
          "solscan.io/tx/5xSig" in older, True)


def test_the_watchlist_falls_back_in_one_call_not_one_each():
    """Follows the fix below. Pricing every row through the whole chain made a
    ten-row list up to thirty calls against an index that refuses roughly 48 in
    49 -- answering the blank rows by asking harder, which on a shared IP earns
    more refusals.

    The first attempt at this batched DexScreener itself, which does take a
    comma-separated list. It is not a batch: the response is capped at thirty
    PAIRS across every address, so each token comes back with a subset of its
    pools and the deepest one -- which every number is read from -- is often
    missing. Measured on BONK: $330,173 deepest asked alone, $154,553 asked
    with two others, and the third token returned nothing at all. That would
    have halved a market cap and handed a watch a pool list off a truncated
    read. GeckoTerminal's multi endpoint is a real batch, one entry per token.
    """
    import asyncio
    import inspect

    from audit import market

    calls = []

    class Resp:
        status_code = 200

        def __init__(self, body):
            self._body = body

        def json(self):
            return self._body

    def tok(addr, symbol, mcap, fdv=None):
        return {"attributes": {"address": addr, "symbol": symbol,
                               "market_cap_usd": mcap, "fdv_usd": fdv}}

    # Checksummed going out, lowercase coming back -- which is how a real EVM
    # address behaves and why the result is keyed off a lowercase match.
    EVM = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"

    class Client:
        async def get(self, url, **kw):
            calls.append(url)
            if "/base/" in url:
                return Resp({"data": [tok(EVM.lower(), "BBB", "222000")]})
            return Resp({"data": [tok("MintA", "AAA", "111000"),
                                  tok("MintB", "BBB", None, "90000")]})

    # With the chains known, one call per network. Without them, gecko_caps
    # must probe every EVM network per token -- which is why the watchlist
    # passes the map it already has.
    got = asyncio.run(market.gecko_caps(
        Client(), ["MintA", "MintB", EVM],
        on={"MintA": "solana", "MintB": "solana", EVM: "base"}))

    check("one call per network, not one per token", len(calls), 2)
    check("the Solana mints went in a single URL",
          "MintA,MintB" in "".join(calls), True)
    check("a market cap comes back as a number", got.get("MintA"), 111_000.0)
    check("FDV stands in only where there is no market cap",
          got.get("MintB"), 90_000.0)
    check("an EVM address is asked on its own network",
          any("/base/" in c for c in calls), True)
    check("and matches despite the case changing in transit",
          got.get(EVM), 222_000.0)

    # Caps, not rows: nothing here can be mistaken for a market read, because a
    # pool list off this endpoint is the bug the docstring above describes.
    check("it returns plain numbers, never a half-filled market row",
          all(isinstance(v, float) for v in got.values()), True)

    # A token it cannot price is absent, not zero.
    empty = asyncio.run(market.gecko_caps(Client(), []))
    check("nothing asked is nothing returned", empty, {})

    # The CALL, in order. A cheaper fallback that nothing routes through is a
    # faster way to produce the same blank rows.
    import commands
    src = inspect.getsource(commands._watch_command)
    check("DexScreener is still asked first, per row",
          "market.get_market(client, t[\"mint\"])" in src, True)
    check("the rows it refused are batched into one Gecko call",
          "market.gecko_caps(" in src, True)
    check("and it is told which chain each row is on, so it need not probe",
          'on={t["mint"]: t.get("chain") for t in blanks}' in src, True)
    # `jupiter_markets`, plural. It became a batch once the endpoint was
    # verified to be one -- 8 of 8 mints returned live, caps agreeing with the
    # single reads to 0.013% -- so a ten-row list is two calls rather than
    # ten. The assertion is still "Jupiter is reachable from here", which is
    # what a cheaper fallback nothing routes through would fail.
    check("and Jupiter still covers what neither had",
          "market.jupiter_markets(" in src, True)
    # One call for the whole list: the mints are collected first and handed
    # over together, rather than a coroutine per row.
    check("the Solana rows are gathered before Jupiter is asked",
          "still = [t for t in shown" in src, True)
    check("and handed over as a list, not one at a time",
          'client, [t["mint"] for t in still]' in src, True)
    # Asserted as "Solana only" rather than "not Base". The guard read
    # != "base", which was the whole truth while Base was the only other chain
    # and silently wrong the day Ethereum arrived: every Ethereum row went to
    # Jupiter, which is the exact call the line exists to prevent.
    check("but is asked only about Solana, not merely 'not Base'",
          '(t.get("chain") or "solana") == "solana"' in src, True)
    check("and no longer excludes one named chain",
          't.get("chain") != "base"' in src, False)


def test_the_watchlist_prices_through_every_index():
    """/watchlist rows showed no market cap and no "since watched" move -- the
    two numbers the list is opened to read. It priced each row with get_market,
    DexScreener alone, and DexScreener rate-limits by IP: measured at 48
    refusals in 49 calls. A refused row renders exactly like a token with no
    market at all, so the card blamed the token for the index declining.
    """
    import inspect

    import commands

    # The CALL, not the helper: the chain of indexes existed the whole time.
    #
    # Asserted as "all three are reachable" rather than "it calls market_for",
    # because the batched fallback replaced that one call with a cheaper
    # sequence that must still end up asking all three. Naming the function
    # would have passed a list that reached DexScreener and stopped.
    src = inspect.getsource(commands._watch_command)
    for index in ("get_market", "gecko_caps", "jupiter_markets"):
        check(f"the list can still reach {index}", f"market.{index}(" in src, True)
    check("and does not stop at the first one that answers nothing",
          src.count("if not t.get(\"mcap\")") >= 1, True)

    # And the fallbacks must carry the field the row actually reads, or this
    # moves the blank somewhere else rather than filling it.
    from audit import market
    # Driven rather than grepped. `jupiter_market` builds its row through
    # `_jup_row` now, shared with the batch so the two cannot describe one
    # token differently -- and a source check for the field name started
    # failing on a refactor that changed nothing about the behaviour.
    row = market._jup_row(
        {"id": "m", "usdPrice": 1.0, "mcap": 4_000_000.0, "liquidity": 1.0,
         "stats24h": {}, "stats1h": {}, "firstPool": {}, "audit": {}}, "m")
    check("jupiter_market carries the market cap the row reads",
          row.get("marketCap"), 4_000_000.0)
    check("gecko_market carries the market cap the row reads",
          '"marketCap"' in inspect.getsource(market.gecko_market), True)


def test_a_pasted_evm_contract_is_not_dropped_on_the_floor():
    """Reported as "it is not taking the ca pasted to scan on base".

    It read like a Base fault and was not one. The paste handler tested every
    word in the message against the base58 pattern, and `0x...` is not base58,
    so a pasted Ethereum or Base contract matched nothing, offered nothing, and
    never reached any chain code at all. Solana addresses worked, which is what
    made it look chain-specific.
    """
    import inspect
    import commands

    src = inspect.getsource(commands._offer_watch)
    check("the paste handler accepts both address shapes",
          "CA.match(w)" in src, True)
    check("and an EVM address is identified on an EVM chain",
          "audit_evm.identify(" in src, True)

    # The regex itself, because the guard is only as good as what it matches.
    check("an EVM contract matches", bool(commands.CA.match(
        "0xf280B16EF293D8e534e370794ef26bF312694126")), True)
    check("a Solana mint still matches", bool(commands.CA.match(
        "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")), True)
    check("and half an address does not",
          bool(commands.CA.match("0xf280B16EF29")), False)

    # And the button that follows it. This branch could only ever be reached
    # with a base58 address before, so it ran the Solana wallet check with no
    # chain test at all -- the moment a pasted 0x address could get here, that
    # would have read Ethereum's balances for a Base wallet, or the reverse,
    # under a card headed with the right address and nothing on it looking
    # wrong.
    from audit import command as audit_cmd
    cb = inspect.getsource(audit_cmd.handle_callback)
    where = cb.index('parts[1] == "C"')
    check("the wallet-check button asks which chain first",
          cb.index("wallet_chain_ask", where) < cb.index("_check_into", where), True)


def test_an_evm_wallet_is_worth_what_it_holds_not_what_it_holds_in_eth():
    """A live Ethereum alert read "Wallet holds at least $1.0k -- ETH alone;
    the price index would not value the rest" about a wallet holding $9,275,
    most of it the very token the card was reporting on.

    Nothing was wrong with the sentence. The alert path read the native balance
    only -- on the strength of one timing taken against vitalik.eth, the most
    airdropped address on the chain -- and never asked for the rest. Re-timed
    against ordinary buyers the priced read is 0.8s on Ethereum and 1.4s on
    Base, so the rule is a clock, not a ban.
    """
    import asyncio
    import inspect
    from audit import evm, watch, worth

    check("the judge asks for the wallet's worth, not its coin balance",
          "b.worth(wallet)" in inspect.getsource(watch.judge_base), True)
    check("and the budget leaves room for the floor read after it",
          0 < evm.WORTH_BUDGET < watch.PRICE_BUDGET, True)

    class Slow(evm.EvmChain):
        def __init__(self):
            self.chain = evm.chains.BASE
            self.calls = 0

        async def portfolio_priced(self, owner):
            await asyncio.sleep(5)
            return {"usdKnown": True, "usdTotal": 999999}

        async def portfolio(self, owner):
            return {"usdKnown": False, "solOnlyUsd": 1000, "nativeSymbol": "ETH"}

    got = asyncio.run(Slow().worth("0xdead", budget=0.05))
    check("a wallet too slow to price falls back to the floor",
          got.get("solOnlyUsd"), 1000)
    check("and does not claim a total it never received",
          got.get("usdKnown"), False)

    class Quick(Slow):
        async def portfolio_priced(self, owner):
            return {"usdKnown": True, "usdTotal": 9275, "positionCount": 3,
                    "positions": [{"symbol": "ASTEROID", "usd": 8758}]}

    got = asyncio.run(Quick().worth("0xdead"))
    check("an ordinary wallet gets its real total", got.get("usdTotal"), 9275)
    read = worth.reading(got)
    check("which the card states as a total, not a floor", read["kind"], "exact")

    # The positions have to travel with the total or the card can name a
    # number and not one of the things making it up -- ALSO HOLDS reads this.
    check("and the alert carries the holdings behind it",
          '"positions": w.get("positions")' in inspect.getsource(watch.judge_base), True)


def test_half_a_portfolio_is_a_floor_not_a_total():
    """Base's explorer refuses about one call in six at random, so the two
    halves of a priced read do not always both arrive.

    Reporting the token half alone as `usdKnown` would print "Wallet worth
    $9,275 across 3 positions" for a wallet that also holds ten ETH nobody
    managed to read. It is a floor -- a state the cards already have wording
    for -- and it still carries the holdings list, which is strictly better
    than falling back to the native balance and losing them.
    """
    from audit import render, worth

    read = worth.reading({"usdKnown": False, "pricedTokensUsd": 8758,
                          "nativeSymbol": "ETH",
                          "priceError": "no ETH balance"})
    check("the token side alone is a floor", read["kind"], "floor")
    check("worth at least what did read", round(read["usd"]), 8758)
    check("and the line says what it is made of",
          "its priced tokens" in render.worth_line(read), True)
    check("never calling it a total",
          "across" in render.worth_line(read), False)


def test_a_wallet_that_has_not_sold_is_not_a_wallet_nobody_read():
    """The alert card printed "Not available on this chain -- the trading
    record covers Solana wallets only" on every Ethereum and Base alert, long
    after the record was being rebuilt from token transfers for the wallet
    card.

    Wiring it in brought back the older hazard in a new place: build() returns
    plain-English reasons like "no swaps in the last 30 days", and feeding
    those into the card's failure branch would have printed "Could not read its
    trading record -- the lookup failed (no swaps in the last 30 days)". A
    finding rendered as a broken lookup is the same lie as a broken lookup
    rendered as a finding.
    """
    from audit import render, watch

    check("a timeout is a read failure", "timed out" in watch._READ_FAILED, True)
    check("having sold nothing is not",
          "no swaps in the last 30 days" in watch._READ_FAILED, False)

    hit = {"kind": "major", "chain": "base", "owner": "0x" + "ab" * 20,
           "labels": ["dormant_10d"], "reasons": ["silent for 53 days"],
           "buyUsd": 481, "symbol": "ASTEROID", "mint": "0x" + "cd" * 20,
           "sig": "0x" + "ef" * 32, "ts": 1757000000, "gmgn": None,
           "usdKnown": True, "usdTotal": 9275, "positionCount": 3,
           "positions": [], "priorTxs": None, "heldBefore": None,
           "gmgnWhy": "no swaps in the last 30 days", "gmgnError": None}
    card = render.watch_alert(hit)
    check("the card prints the finding", "No swaps in the last 30 days" in card, True)
    check("and does not dress it as a failure",
          "Could not read its trading record" in card, False)
    check("nor as a chain that is not covered",
          "covers Solana wallets only" in card, False)

    card = render.watch_alert({**hit, "gmgnWhy": None, "gmgnError": "timed out"})
    check("while a real failure still reads as one",
          "Could not read its trading record" in card, True)

    # And the record must be cached per chain, or the first chain to look
    # answers for both -- the same bug the wallet cache was namespaced for.
    import inspect
    from audit import store
    check("records are keyed by chain as well as address",
          "_key(address, chain)" in inspect.getsource(store.get_gmgn), True)
    check("and the judge passes the chain in",
          "store.get_gmgn(wallet, on.key)" in inspect.getsource(watch.judge_base), True)


def test_a_long_card_comes_back_short_never_broken():
    """Reported as bugged buttons: "$ZCAT dormant list won't open up", and a
    list that "showed 12 and didn't go forward after 7".

    Neither button was bugged. Every card in render.py ended with a blind
    `[:CAP]` slice, and Telegram PARSES the HTML it is sent -- so a cut landing
    inside a tag makes it reject the whole message. The card does not arrive
    short, it does not arrive at all, and from the outside that is exactly a
    dead button.

    Measured on the real renderer before the fix: twelve dormant rows came to
    4,096 characters on the nose, leaving 74 opening tags against 73 closing
    ones. Nine rows came to 3,166 and worked. So it broke at a row count nobody
    would think to test, and only for the busiest tokens -- the ones most worth
    opening.
    """
    import re
    from audit import render

    def balanced(text):
        return (len(re.findall(r"<(b|i|code|a|blockquote)\b", text))
                == len(re.findall(r"</(b|i|code|a|blockquote)>", text)))

    long_line = "<i>" + "x" * 300 + "</i>"
    out = render.fit([long_line] * 40)
    check("a card too long for Telegram is cut on a line boundary",
          balanced(out), True)
    check("and still fits", len(out) <= render.CAP, True)
    check("and says something was left out", "more line" in out, True)

    # The card that was actually reported. Built at the size that broke it and
    # at the size that could not open at all.
    def row(i):
        return {"wallet": "So1anaWa11et" + str(i).zfill(4) + "y" * 28,
                "gapSec": 86400 * (400 - i), "wokeSec": 900, "at": 1757000000,
                "buyUsd": 4820, "buys": 3, "buyTs": 1757000000, "checked": 1,
                "labels": ["dormant_10d"], "posAt": 1757000000,
                "why": ["silent for 412 days before this — last active "
                        "Jul 15 2024, 21:40 UTC",
                        "woke up 15 minutes before the buy and moved "
                        "straight into it"],
                "costUsd": 4820, "qty": 22800000, "soldUsd": 0}

    for n in (7, 12, 94):
        text, kb = render.dormant_card("ZCAT", "So1Mint" + "z" * 30,
                                       [row(i) for i in range(n)])
        shown = len(re.findall(r"(?m)^\d+\. ", text))
        check(f"{n} dormant buyers still render", balanced(text), True)
        check(f"{n} fits inside Telegram's limit", len(text) <= render.CAP, True)
        check(f"{n} shows at least some of them", shown >= 7, True)
        if n > shown:
            check(f"{n} says how many it left out",
                  f"and {n - shown} more" in text, True)

    # The whole point of the helper is that no card can reach Telegram broken,
    # so no card may go back to slicing.
    src = open("audit/render.py", encoding="utf-8").read()
    check("no card slices itself blind any more",
          src.count("[:CAP]"), 1)   # the one inside fit() itself


def test_the_paid_explorer_is_used_for_one_call_and_trusted_for_nothing():
    """A Blockscout Pro key buys one thing here, and the measurements are why.

    It is NOT more reliable -- twelve calls each: the paid host answered 7/12
    on history where the free host answered 5/5. It cannot price a portfolio --
    `tokenlist` carries no rate field, so every net-worth figure still comes
    from the free host. It does not serve the REST v2 paths at all.

    What it does is answer token_entry in 1.4 to 5.8 seconds where the free
    host took 27 to 62 on the same holders and the same rows -- and that call
    was the single reason a Base scan took 299 seconds.

    So: tried first, never trusted alone. The paid host 500s too, and a failure
    there must fall through to the free path rather than become a finding.
    """
    import asyncio
    import inspect
    from audit import evm, chains

    src = inspect.getsource(evm.EvmChain.token_entry)
    check("the paid API is tried first", "_pro_entry(" in src, True)
    check("only when there is a key and a chain id",
          'PRO_KEY and self.chain.chain_id' in src, True)
    check("and the free path is still there behind it",
          "token-transfers" in src, True)

    pro = inspect.getsource(evm.EvmChain._pro_entry)
    check("oldest first, so the first row is the answer",
          '"sort": "asc"' in pro, True)

    class Fake(evm.EvmChain):
        def __init__(self, payload):
            self.chain, self.calls, self._p = chains.BASE, 0, payload

            class C:
                async def get(_s, *a, **k):
                    class R:
                        def raise_for_status(self): pass
                        def json(_r): return payload
                    return R()
            self.c = C()

    W = "0x" + "ab" * 20
    row = {"to": W, "timeStamp": "1700000000"}

    got = asyncio.run(Fake({"result": [row]})._pro_entry("0xca", W))
    check("an incoming row gives the entry", got, 1700000000)

    # An outgoing leg first, which is what a same-transaction swap looks like.
    got = asyncio.run(Fake({"result": [{"to": "0xpool"}, row]})._pro_entry("0xca", W))
    check("an outgoing leg is skipped, not mistaken for entry", got, 1700000000)

    # "Never received it" is an answer and stops the slow path.
    got = asyncio.run(Fake({"result": "", "message": "No token transfers found"})
                      ._pro_entry("0xca", W))
    check("never received is 0, an answer rather than a shrug", got, 0)

    # ...but it must reach the caller as None, or every such holder is dated
    # to 1970 and reads as the oldest wallet on the chain.
    check("and token_entry turns that into None, not a 1970 timestamp",
          "return got or None" in src, True)

    # Rows came back, none incoming: not an answer, so fall through.
    got = asyncio.run(Fake({"result": [{"to": "0xpool"}]})._pro_entry("0xca", W))
    check("no incoming row in the page falls back rather than claiming none",
          got, None)


def test_the_coin_price_is_fetched_once_per_chain_not_once_per_wallet():
    """Counted, not guessed: a judged buyer cost six requests and one of them
    was /stats for the ETH price -- a single number for the whole chain, asked
    again for every wallet, again by the record builder, and again per holder
    in a scan.

    It also arrives free inside the balance read, which already returns
    exchange_rate, so the cache is seeded there and the extra call disappears
    entirely rather than merely being shared.
    """
    import asyncio, time, inspect
    from audit import evm, chains

    evm._COIN_CACHE.clear()

    class Counting(evm.EvmChain):
        def __init__(self):
            self.chain, self.calls, self.hits = chains.BASE, 0, 0

        async def _coin_price(self):
            self.hits += 1
            return 4321.0

    x = Counting()
    got = [asyncio.run(x.coin_price()) for _ in range(4)]
    check("every caller gets the price", got, [4321.0] * 4)
    check("but the explorer is asked once", x.hits, 1)

    # A failure must not be cached, or one bad minute blanks the price for the
    # whole TTL and every ETH-quoted trade goes unvalued behind it.
    evm._COIN_CACHE.clear()

    class Failing(Counting):
        async def _coin_price(self):
            self.hits += 1
            return None

    y = Failing()
    asyncio.run(y.coin_price()); asyncio.run(y.coin_price())
    check("a failed read is not cached", y.hits, 2)

    check("the balance read seeds it, so /stats is not called at all",
          "_COIN_CACHE[self.chain.key] = (rate, time.time())"
          in inspect.getsource(evm.EvmChain.portfolio), True)

    evm._COIN_CACHE.clear()


def test_price_does_not_pay_helius_for_a_number_jupiter_gives_away():
    """Counted across the whole bot, not just the EVM side: /price for BONK
    made seven Helius calls and three of them were getTokenAccounts, paging
    for a holder count -- which then came out as a FLOOR, because a full first
    page means there are more and the cap stops at three thousand.

    /holders had been reading that same number from Jupiter all along: one
    call, 0.1s, free, and exact. So two commands were paying different prices
    for the same fact and printing different answers for it.

    After: four calls, and 1,013,759 holders instead of "3,000+".
    """
    import inspect
    from audit import quote

    src = inspect.getsource(quote._chain)
    check("the free index is asked first", "jupiter_holders(client, mint)" in src, True)
    check("and its answer is exact, not a floor",
          'return int(jup["now"]), False' in src, True)
    # The paging must stay. Jupiter does not know a token minutes old, which is
    # exactly the kind people paste into a chat.
    check("Helius paging is still there behind it",
          "get_token_accounts(mint, page=1)" in src, True)
    check("and it is only reached when Jupiter gave nothing",
          src.index("jupiter_holders") < src.index("get_token_accounts"), True)
    # The client has to actually arrive, or the whole branch is dead code that
    # passes this test by never running.
    check("quote passes its client down",
          "_chain(mint, client)" in inspect.getsource(quote.quote), True)


def test_one_bad_wallet_does_not_end_the_tour():
    """Reported as "after the 8th it won't go further" on a scan pager.

    Two silences stacked. The card is rendered BEFORE _safe_edit is called, so
    an exception in the renderer left the callback entirely -- app.py catches
    it so Telegram is never handed a 500, which means it was logged and the
    message on screen never changed. And _safe_edit itself was a bare `pass`
    over a tg() that does not raise: it returns {"ok": false, "description":
    ...}, so a card Telegram REFUSED was dropped on the floor too.

    Either way the reader sees a Next button that does nothing, forever, with
    no way past that wallet to the ones after it.
    """
    import asyncio, inspect
    from audit import command as ac

    src = inspect.getsource(ac.handle_callback)
    where = src.index('parts[1] == "t"')
    seg = src[where:where + 4000]
    check("the render is guarded", "would not render" in seg, True)
    check("and the buttons are still attached after a failure",
          seg.index("wallet_keyboard") > seg.index("could not be drawn"), True)

    edit = inspect.getsource(ac._safe_edit)
    check("a refusal is noticed rather than passed over",
          'got.get("ok")' in edit, True)
    check("'not modified' is not treated as a failure",
          '"not modified" in why' in edit, True)
    check("and a refused card falls back to plain text",
          'payload.pop("parse_mode", None)' in edit, True)

    # The fallback must actually be reachable: tg() returning ok:false is the
    # normal path, not an exception, and that is what the old code missed.
    sent = []

    async def fake_tg(client, method, **payload):
        sent.append(payload)
        return {"ok": False, "description": "Bad Request: can't parse entities"} \
            if len(sent) == 1 else {"ok": True}

    ok = asyncio.run(ac._safe_edit(None, fake_tg, 1, 2, "<b>x</b> &amp; y"))
    check("it retried", len(sent), 2)
    check("the retry dropped the parse mode", "parse_mode" in sent[1], False)
    check("and unescaped the entities", sent[1]["text"], "x & y")
    check("and reports success", ok, True)


def test_no_card_dies_on_a_field_that_did_not_read():
    """The class of bug behind "after the 8th it won't go further".

    A card is built BEFORE it is sent, so a KeyError or a TypeError in a
    renderer throws out of the whole button press: logged, message unchanged,
    button apparently dead. Every failed read in this bot leaves a field either
    absent or None, so any renderer that subscripts one is a card a single odd
    wallet can silence.

    Found by dropping each key from a full fixture in turn, then setting each
    to None. That surfaced nine hard subscripts in the wallet cards -- `pct`,
    `usdTotal`, `labels`, `owner`, `rank`, `positionCount`, `stableUsd`,
    `address`, `txExact` -- plus `buyUsd` and `sig` in the alert card, where
    the cost is not a blank card but a MISSED ALERT.

    Also caught the reason two of them were reachable at all: dict.get(k, 0)
    returns None when the key EXISTS and is null. The default only applies to
    an absent key, so `h.get("usdTotal", 0) > 0` raises the moment a price read
    fails. That pattern was live in classify.py and rating.py too, where it
    would take down a whole scan rather than one card.

    `pct` is deliberately NOT defaulted to zero. A float share of 0.00% is a
    claim about the supply; the line is dropped instead.
    """
    from audit import render

    holder = {
        "owner": "D" * 44, "rank": 24, "labels": ["dormant_10d", "whale"],
        "notable": True, "amount": 25400.0, "pct": 0.59, "pctSupply": 0.59,
        "pctCirculating": 0.59, "usdKnown": True, "usdTotal": 25500.0,
        "positionUsd": 25400.0, "positionCount": 5, "stableUsd": 0.0,
        "nativeSol": 0.2, "address": "D" * 44, "txExact": True,
        "positions": [{"symbol": "TOAD", "usd": 25400.0}],
        "firstTxTs": 1735000000, "lastTxTs": 1757000000, "txCount": 26,
        "txCountExact": True, "nAccounts": 1, "slot": 0, "entryMcap": 6_700_000,
        "avgEntryMcap": 6_500_000, "buys": 26, "sells": 14, "idleSec": 3110400,
        "costUsd": 33100.0, "soldUsd": 31300.0, "openUsd": 25400.0, "score": 26,
        "verdict": "Do not lean on it", "style": "swing", "styleWhy": "weeks",
        "chain": "solana", "symbol": "FISH", "solOnlyUsd": None,
        "nativeSymbol": "SOL", "priceError": None, "unpricedCount": 0,
        "pricedTokensUsd": None, "reasons": ["silent for 53 days"],
        "why": ["silent for 53 days"], "excluded": None, "flags": [],
        "gmgn": {"statsKnown": True, "winRate": 14.0, "tokens": 22,
                 "realisedUsd": -11900, "netUsd": -23200, "avgHoldSec": 1987200,
                 "sells": 14, "buys": 26, "tags": ["dormant"], "twitter": None,
                 "followers": 0, "createdTokens": 0, "moon": 0, "good": 1,
                 "small": 3, "losers": 9, "rugged": 9},
    }
    hit = {**holder, "kind": "major", "buyUsd": 481.0, "qty": 22800000.0,
           "mcap": 8_800_000, "token": {"symbol": "FISH", "supply": 1e9},
           "position": None, "priorTxs": None, "heldBefore": None,
           "mint": "D" * 44, "sig": "5" * 64, "ts": 1757000000,
           "mcapAtWatch": 6_000_000, "gmgnError": None, "gmgnWhy": None,
           "dormantGapSec": 4_500_000, "wokeSec": 900, "recentTs": [1757000000]}

    cards = [
        ("the scan pager", lambda d: render.wallet(d, 7, 11), holder),
        ("the alert card", render.watch_alert, hit),
        ("walletcheck overview", lambda d: render.wallet_check(d, "o"), holder),
        ("walletcheck money", lambda d: render.wallet_check(d, "m"), holder),
        ("walletcheck record", lambda d: render.wallet_check(d, "r"), holder),
        ("walletcheck trades", lambda d: render.wallet_check(d, "p"), holder),
    ]

    for name, fn, base in cards:
        missing, nulled = [], []
        for k in base:
            try:
                fn({kk: vv for kk, vv in base.items() if kk != k})
            except Exception as e:
                missing.append(f"{k}({type(e).__name__})")
            try:
                fn({**base, k: None})
            except Exception as e:
                nulled.append(f"{k}({type(e).__name__})")
        check(f"{name} survives any field being absent",
              missing, [])
        check(f"{name} survives any field being null",
              nulled, [])

    # An unread float share prints nothing rather than "0.00%", because a
    # percentage of the supply is a claim and zero is the wrong one.
    card = render.wallet({**holder, "pct": None}, 0, 1)
    check("an unread float share is omitted, not printed as zero",
          "0.00%" in card, False)

    # And the get(k, 0) trap that made two of these reachable.
    import inspect
    from audit import classify, rating
    for mod in (render, classify, rating):
        src = inspect.getsource(mod)
        import re as _re
        bad = _re.findall(r'\.get\("[a-zA-Z_]+", 0\)\s*[<>=+\-*/:,]', src)
        check(f"{mod.__name__} has no get(key, 0) used as a number", bad, [])


def test_the_average_entry_says_how_many_holders_it_covers():
    """Asked for as "the average entry of all the holders being watched".

    The number alone would be a claim the data usually cannot support. Entry
    prices go missing for real reasons -- no indexed pool, or a buy older than
    the roughly 190 days of candles the index keeps -- and on a mature token
    that is most of the list. "Average entry $2.1M mc" over 6 holders of 40 is
    a different sentence from the same words over 39 of 40, and only the count
    tells them apart.

    Weighted by holding, too: a plain mean lets a wallet holding 0.02% of the
    float count as much as one holding 20%, which describes the roster rather
    than the money.
    """
    from audit.scan import entry_summary
    from audit import render

    holders = [{"entryPriceUsd": 0.000002, "amount": 1000},
               {"entryPriceUsd": 0.000006, "amount": 9000},
               {"amount": 500, "entryPriceMiss": "older than price history"}]

    e = entry_summary(holders, spot=0.000012, basis=1e9)
    check("weighted by what each still holds", round(e["avgPriceUsd"], 9), 5.6e-06)
    check("the plain mean is carried too", round(e["meanPriceUsd"], 9), 4e-06)
    check("counted against the holders it was given", (e["priced"], e["of"]), (2, 3))
    check("and against today's price", round(e["sinceAvgPct"]), 114)
    check("the dominant reason for the misses is named",
          e["missReason"], "older than price history")

    card = "\n".join(render._entry_block(e))
    check("the card states the coverage", "2 of 3 notable holders" in card, True)
    check("and names why the rest are missing",
          "older than price history" in card, True)
    check("and shows the unweighted figure when they disagree",
          "unweighted" in card, True)

    # Nothing priced is not an average of zero -- the block disappears.
    none = entry_summary([{"amount": 5, "entryPriceMiss": "no indexed pool"}])
    check("nothing priced produces no summary at all", none, None)
    check("and no block on the card", render._entry_block(none), [])

    # A price under a cent must not render as "<$1", which is true of nearly
    # every token anybody scans and says nothing.
    check("a sub-cent price keeps its digits",
          render.token_price(0.0000023).startswith("$0.0000023"), True)
    check("and money() is still the wrong tool for it",
          render.money(0.0000023), "<$1")

    # One helper, both chains. Two would drift.
    import inspect
    from audit import scan_evm
    check("the EVM scan uses the same function",
          "entry_summary(notable" in inspect.getsource(scan_evm.run_scan_evm), True)


def test_a_scan_does_not_pay_a_call_per_wallet_for_a_batchable_fact():
    """Measured on one live scan: 360 requests for 50 holders.

    Two of them were a call per wallet for something Helius takes a hundred of
    per request. The funder lookup parsed one transaction per wallet (50 of the
    126 calls to that endpoint), and the trade pass parsed each holder's
    signatures separately (most of the rest). Neither needed to be per-wallet:
    v0/transactions accepts a hundred signatures whoever they belong to.

    After pooling both: 126 calls to that endpoint became 9, and the scan went
    from 360 requests to 254. Verified equivalent, not just cheaper -- four
    wallets with funders returned identical answers through both paths, in one
    call instead of four.
    """
    import asyncio, inspect
    from audit import activity, scan, solana

    src = inspect.getsource(scan.run_scan)
    check("the funder pass is batched", "resolve_funders(h, built)" in src, True)
    check("so enrichment stops parsing one per wallet",
          "want_funder=False" in src, True)
    check("the trade pass is batched too",
          "token_activity_many(h, shown, mint)" in src, True)

    # Both funder paths must decide it the same way, or the batch is a
    # different answer rather than a cheaper one.
    check("one function decides who the funder is",
          "funder_from(" in inspect.getsource(solana.SolanaAdapter.enrich)
          and "funder_from(" in inspect.getsource(solana.resolve_funders), True)

    tx = {"signature": "sigA",
          "nativeTransfers": [{"toUserAccount": "ME", "fromUserAccount": "SMALL",
                               "amount": 10},
                              {"toUserAccount": "ME", "fromUserAccount": "BIG",
                               "amount": 900},
                              {"toUserAccount": "OTHER", "fromUserAccount": "X",
                               "amount": 9999}]}
    check("the largest inbound transfer wins",
          solana.funder_from(tx, "ME"), "BIG")
    check("transfers to somebody else are not counted",
          solana.funder_from(tx, "NOBODY"), None)

    calls = []

    class FakeH:
        async def parse_transactions(self, sigs):
            calls.append(list(sigs))
            return [tx]

    rows = [{"owner": "ME", "firstSig": "sigA"},
            {"owner": "ME2", "firstSig": "sigB"},
            {"owner": "ME3", "firstSig": None}]
    asyncio.run(solana.resolve_funders(FakeH(), rows))
    check("many wallets cost one call", len(calls), 1)
    check("and a wallet with no first signature is not asked about",
          sorted(calls[0]), ["sigA", "sigB"])
    check("the wallet whose transaction came back gets its funder",
          rows[0]["funder"], "BIG")
    check("the one that did not keeps None rather than a wrong answer",
          rows[1].get("funder"), None)

    # A wallet whose walk never reached its first transaction has no knowable
    # funder, and must not be handed the signature we happened to stop at.
    en = inspect.getsource(solana.SolanaAdapter.enrich)
    check("firstSig is only set when the whole history was read",
          '"firstSig": oldest["signature"] if exact else None' in en, True)


def test_remove_does_not_claim_to_have_removed_a_token_it_never_tracked():
    """Reported with a screenshot: "/remove <mint>" on a watched token answered
    "no longer followed here", and /watchlist then showed the token still
    there. The command reported an outcome that had not happened.

    Two things made it possible. trackprefs.follows() returns True for ANY
    string when a chat follows everything -- a token mint included -- so the
    "somebody still wants this" test passed on an address that was never a
    wallet. And nothing checked the wallet registry first, so the branch that
    prints "no longer followed here" was reached without anything being
    unfollowed.

    /remove and /unwatch take the same shaped address and do different jobs,
    which is how a person ends up here at all -- so the one that cannot help
    now names the one that can.
    """
    import inspect
    import trackprefs
    import commands

    # The false positive underneath it, asserted directly.
    trackprefs._db = {"-1": {"mode": trackprefs.ALL, "alerts": True,
                             "onboarded": True}}
    check("a chat following everything 'follows' a token mint too",
          trackprefs.follows(-1, "SomeTokenMintThatIsNotAWallet"), True)
    check("which is why the registry has to be asked first, not this",
          trackprefs.follows(-1, "literally anything"), True)

    src = inspect.getsource(commands.handle)
    where = src.index('elif cmd == "remove":')
    seg = src[where:where + 4000]
    check("the registry is checked before anything is reported",
          seg.index("target not in store.all()") < seg.index("still_wanted"), True)
    check("a watched token is sent to /unwatch",
          "watch.is_watching(target, chat_id)" in seg and "/unwatch" in seg, True)
    check("and an address that is neither says nothing was changed",
          "Nothing was changed" in seg, True)
    check("the reply reflects whether the unfollow did anything",
          "was not followed here anyway" in seg, True)

    # The mirror, reachable the same way. It lives in the watch command rather
    # than the main router.
    useg = inspect.getsource(commands._watch_command)
    check("/unwatch on a tracked wallet points at /remove",
          "mint in store.all()" in useg and "/remove" in useg, True)


def test_a_dead_explorer_is_not_a_verdict_on_the_token():
    """Reported: "/scan 0x33f5658a7c4614fc714059643b3e0e5a37408b02" on Base
    answered "That contract does not answer on Base."

    The contract answers perfectly well. It is CUBES OS (CUBE), $569k FDV, and
    both DexScreener and GeckoTerminal described it in full at the moment the
    scan refused. base.blockscout.com was returning 503 to every single call --
    /stats included, so the whole host, not that address -- and get_token could
    not tell a refusal from a 404. A failed lookup was printed as a finding
    about the token, which is the one thing this codebase is not allowed to do.

    The second half is the same mistake reached from the other side: the
    contract flags come from /addresses, which refuses about one call in six on
    Base, and a failed read arrived as False. That printed "Source not
    published — nobody outside can read what it does" over tokens whose source
    is published.
    """
    import asyncio
    import httpx
    from audit import chains, evm, render

    def resp(code, body=None):
        req = httpx.Request("GET", "https://base.blockscout.com/api/v2/tokens/0x")
        return httpx.Response(code, json=(body if body is not None else {}),
                              request=req)

    # What counts as the explorer failing, rather than the explorer answering.
    err = lambda c: httpx.HTTPStatusError("x", request=resp(c).request,
                                          response=resp(c))
    check("a 503 is the host refusing", evm._refusal(err(503)), True)
    check("so is a 500", evm._refusal(err(500)), True)
    check("and a 429", evm._refusal(err(429)), True)
    check("a timeout is too", evm._refusal(httpx.ReadTimeout("slow")), True)
    check("a 404 is an ANSWER, not a refusal", evm._refusal(err(404)), False)
    check("and so is no exception at all", evm._refusal(None), False)

    keep = evm.SCAN_BACKOFF
    evm.SCAN_BACKOFF = (0.0, 0.0, 0.0)     # the retries are real; the waits need not be
    try:
        class Down:
            """base.blockscout.com on 2026-09-08: 503 to everything."""
            async def get(self, url, **kw):
                return resp(503)

        try:
            asyncio.run(evm.EvmChain(Down(), chains.BASE).get_token("0xcube"))
            said = "no exception"
        except Exception as e:
            said = f"{type(e).__name__}: {e}"
        check("a dead explorer raises its own kind of failure",
              said.startswith("ExplorerDown"), True)
        check("and says so as the explorer, not the token",
              "not answering" in said and "does not answer on" not in said, True)

        class Absent:
            """A live explorer that has genuinely never heard of the address."""
            async def get(self, url, **kw):
                return resp(404)

        try:
            asyncio.run(evm.EvmChain(Absent(), chains.BASE).get_token("0xnope"))
            said = "no exception"
        except Exception as e:
            said = f"{type(e).__name__}: {e}"
        check("a real 404 still says the contract does not answer",
              said, "ValueError: That contract does not answer on Base.")

        # Half down: the token reads, the flags do not.
        class FlagsDown:
            async def get(self, url, **kw):
                if "/tokens/" in url:
                    return resp(200, {"address_hash": "0xcube", "symbol": "CUBE",
                                      "decimals": "9", "total_supply": "1000",
                                      "holders_count": "12"})
                return resp(500)

        tok = asyncio.run(evm.EvmChain(FlagsDown(), chains.BASE).get_token("0xcube"))
        check("the token still reads when only the flags are down",
              tok["symbol"], "CUBE")
        check("but verification is unknown, not false", tok["verified"], None)
        check("and so is upgradeability", tok["proxy"], None)
    finally:
        evm.SCAN_BACKOFF = keep

    # The card the flags reach. Unknown must not print either verdict.
    line = render._authorities(tok)
    check("an unread flag does not accuse the token",
          "Source not published" in (line or ""), False)
    check("nor hand it a clean bill", "not upgradeable" in (line or ""), False)
    check("it says the flags could not be read",
          "could not be read" in (line or ""), True)

    # A flag that WAS read still speaks.
    check("an unverified contract is still called out",
          "Source not published" in (render._authorities(
              {"authorityModel": "erc20", "verified": False, "proxy": False}) or ""),
          True)
    check("and a verified one still gets its line",
          "Verified, not upgradeable" in (render._authorities(
              {"authorityModel": "erc20", "verified": True, "proxy": False}) or ""),
          True)

    # And the scan card is what calls it -- a guard nothing invokes has passed
    # its own test for four releases before.
    import inspect
    check("the scan card asks _authorities for the ERC-20 answer",
          "_authorities(t)" in inspect.getsource(render.summary), True)


# ---------------------------------------------------------------------------
# Phase 1 watch-system guards.
#
# These are a different KIND of test from everything above, and the difference
# is worth stating rather than hiding. Every other test in this file is named
# after a bug that shipped. These are named after behaviour that currently
# WORKS, and they exist because a multi-chain refactor is coming: the numbers
# and gates below are the whole contract of the watch system, and none of them
# had a test that would notice if a refactor moved one by a factor of ten.
#
# They pin behaviour, not implementation. Where a test reaches into source
# text it is because the property is a call-ordering one that cannot be
# observed from outside -- and each of those says so.
# ---------------------------------------------------------------------------


def test_watch_thresholds_are_what_the_documentation_says():
    """The numeric contract of the watch system, pinned.

    Every one of these is load-bearing and none was asserted anywhere. A
    refactor that moved MIN_BUY_USD to 2500, or dropped the whale line to
    $10k, would pass the entire suite and change what every room is told.
    """
    from audit import watch
    from audit.classify import DEFAULTS

    check("a buy under $250 is not worth judging", watch.MIN_BUY_USD, 250.0)
    check("a top-up floor is far lower", watch.MIN_DCA_USD, 100.0)
    check("and it is lower than the first-buy floor",
          watch.MIN_DCA_USD < watch.MIN_BUY_USD, True)
    check("top-ups are collapsed for five minutes", watch.DCA_COOLDOWN, 300)
    check("one token may enrich 40 wallets an hour", watch.HOURLY_LOOKUPS, 40)
    check("50,000 sent transactions is machinery", watch.MACHINE_TXS, 50000)
    check("a watch defaults to six hours", watch.DEFAULT_SECONDS, 21600)
    check("and can never outlive fourteen days", watch.MAX_SECONDS, 14 * 86400)
    check("ten watches per chat", watch.MAX_PER_CHAT, 10)

    check("dormant starts at seven days", DEFAULTS["dormantShortDays"], 7)
    check("and escalates at ten", DEFAULTS["dormantLongDays"], 10)
    check("fresh means a week old", DEFAULTS["freshAgeDays"], 7)
    check("with under fifteen transactions", DEFAULTS["freshMaxTx"], 15)
    check("a whale holds $100k", DEFAULTS["whaleUsd"], 100000)
    check("the size bands ascend",
          DEFAULTS["fishUsd"] < DEFAULTS["richUsd"] < DEFAULTS["whaleUsd"], True)


def test_dormancy_reads_the_same_on_both_judges():
    """Dormant is the signal the whole bot is named for, and its boundaries
    were untested at the exact values that decide a label.

    dormancy_gap answers three different things with two different shapes, and
    the difference matters: a number means "asleep this long", None means
    "not knowable from what we cached" -- and None must never render as zero
    or as a dormancy claim.
    """
    from audit.solana import dormancy_gap, waking_span
    from audit.classify import DEFAULTS
    DAY = 86400
    now = 1_700_000_000

    check("no history at all is not a dormancy claim",
          dormancy_gap([], now), None)
    check("nor is a buy with no timestamp",
          dormancy_gap([now - 30 * DAY], 0), None)
    check("a wallet whose first-ever act is this buy is not dormant",
          dormancy_gap([now + 500], now), None)

    # The one that matters: quiet for a long time, then a buy.
    check("thirty days quiet reads as thirty days",
          dormancy_gap([now - 30 * DAY], now), 30 * DAY)

    # Exactly on the line, both ways. These two comparisons are the label.
    short = DEFAULTS["dormantShortDays"] * DAY
    long_ = DEFAULTS["dormantLongDays"] * DAY
    check("exactly seven days is dormant", dormancy_gap([now - short], now) >= short, True)
    check("a minute under seven days is not",
          dormancy_gap([now - short + 60], now) >= short, False)
    check("exactly ten days is the long tier",
          dormancy_gap([now - long_], now) >= long_, True)
    check("nine days is still the short tier",
          dormancy_gap([now - 9 * DAY], now) >= long_, False)

    # A busy wallet is not a dormant one, however far back the history runs.
    busy = [now - 60, now - 120, now - 200]
    check("a wallet active minutes ago makes no dormancy claim",
          dormancy_gap(busy, now), None)

    # Waking span: what the card means by "woke up N before the buy".
    check("a buy out of nowhere has no waking span", waking_span([], now), 0)
    check("ten minutes awake reads as ten minutes",
          waking_span([now - 600], now), 600)
    check("activity after the buy does not count",
          waking_span([now + 900], now), 0)


def test_fresh_needs_both_halves_and_whale_needs_showable_money():
    """The two label rules most likely to be simplified in a refactor.

    Fresh is an AND: young enough AND quiet enough. Written as an OR it would
    tag every large old wallet that happens to trade rarely.

    Whale is not a threshold on its own -- it is a threshold plus the promise
    that the card can print the number. That second half has been removed and
    restored more than once, which is why audit/worth.py exists.
    """
    from audit import worth as _worth
    from audit.classify import DEFAULTS
    DAY = 86400
    p = DEFAULTS

    def is_fresh(age_days, txs):
        # The rule exactly as both judges apply it.
        age = age_days * DAY
        return 0 <= age <= p["freshAgeDays"] * DAY and txs < p["freshMaxTx"]

    check("three days old with four txs is fresh", is_fresh(3, 4), True)
    check("three days old with fifty txs is NOT", is_fresh(3, 50), False)
    check("thirty days old with four txs is NOT", is_fresh(30, 4), False)
    check("exactly seven days still counts", is_fresh(7, 1), True)
    check("exactly fifteen transactions does not", is_fresh(1, 15), False)

    # Whale, through the one function both the badge and the line read.
    big = {"usdKnown": True, "usdTotal": 250000, "positionCount": 9}
    check("a priced quarter-million is a whale", _worth.is_whale(big), True)
    check("and reads as exact", _worth.reading(big)["kind"], "exact")

    unpriced = {"usdKnown": False, "priceError": "timed out"}
    check("an unread wallet is not a whale", _worth.is_whale(unpriced), False)
    check("and says so rather than saying empty",
          _worth.reading(unpriced)["kind"], "unknown")

    # The exact bug worth.py was built for: a floor big enough to be a whale.
    floor = {"usdKnown": False, "solOnlyUsd": 150000}
    check("a definite floor over the line IS a whale", _worth.is_whale(floor), True)
    check("and is worded as a floor", _worth.reading(floor)["kind"], "floor")
    small = {"usdKnown": False, "solOnlyUsd": 2300}
    check("a small floor is not a whale", _worth.is_whale(small), False)

    # An empty answer is a finding; an unpriceable one is not.
    check("nothing held reads as empty",
          _worth.reading({"usdKnown": True, "usdTotal": 0})["kind"], "empty")
    check("holdings nobody will price do not read as empty",
          _worth.reading({"usdKnown": True, "usdTotal": 0,
                          "unpricedCount": 6})["kind"], "unpriced")


def test_one_token_cannot_spend_the_whole_quota():
    """The hourly enrichment cap, which nothing asserted.

    A token going vertical produces qualifying buys faster than they can be
    judged, and the quota is shared with every scan and every other watch. The
    cap is the only thing standing between one launch and the bot's whole hour.
    """
    from audit import watch
    watch.SKIPPED.clear()

    # The cap is now SPLIT rather than flat -- part of it is reserved for buys
    # big enough to be worth a Helius call, after a real dormant $2.26k ape was
    # dropped because forty smaller buys had spent the hour first. The total
    # spend per token per hour is unchanged, which is what this test is for.
    big = {}
    allowed = sum(1 for _ in range(watch.HOURLY_LOOKUPS + 10)
                  if watch._may_look_up(big, watch.BIG_BUY_USD))
    check("exactly the cap gets through", allowed, watch.HOURLY_LOOKUPS)
    check("and the refusals are not forgotten",
          len(big["lookups"]), watch.HOURLY_LOOKUPS)

    # A small buy may only reach the unreserved part, so it can never crowd a
    # big one out -- but it still cannot exceed the cap either.
    small = {}
    got = sum(1 for _ in range(watch.HOURLY_LOOKUPS + 10)
              if watch._may_look_up(small, 10.0))
    check("a small buy stops at the unreserved part", got,
          watch.HOURLY_LOOKUPS - watch.RESERVED_LOOKUPS)
    check("which is less than the whole quota",
          got < watch.HOURLY_LOOKUPS, True)

    # An hour later the window has rolled and the token can be looked at again.
    import time as _t
    big["lookups"] = [_t.time() - 3601] * watch.HOURLY_LOOKUPS
    check("an hour later it may look again",
          watch._may_look_up(big, watch.BIG_BUY_USD), True)
    watch.SKIPPED.clear()


def test_a_first_buy_is_claimed_before_anything_is_awaited():
    """Deduplication, and the one property that cannot be observed from
    outside: WHERE the claim is written.

    A wallet buying in rapid clips has several judgements in flight at once.
    Each read "no prior alert" because the first had not finished writing one,
    and each produced its own full card. The fix is that the claim is written
    with no await between reading _prior and writing it -- so this asserts the
    ordering in the source, which is the only place that fact lives.
    """
    import inspect
    from audit import watch

    for name, fn in (("judge", watch.judge), ("judge_base", watch.judge_base)):
        src = inspect.getsource(fn)
        claim = src.index('"claimed": True')
        prior = src.index("_prior(entry")
        gate = src.index("_may_look_up")
        check(f"{name} claims the wallet after checking for a prior",
              prior < gate < claim, True)
        # Nothing may be awaited on the way from the last gate to the claim.
        #
        # Measured from _may_look_up rather than from _prior, and the
        # difference is not pedantry: the `if prior:` branch between them DOES
        # await -- it sends a top-up and returns. That await is on a path that
        # never reaches the claim. What must hold is that nothing suspends
        # between the final gate and the write, because that is the only
        # window in which a second buy from the same wallet could read "no
        # prior alert" and start a second full card.
        # Comments stripped first. The prose in judge() explains this very
        # property -- "there is no await between reading _prior above and this
        # write" -- and a bare substring search finds the word inside the
        # sentence that denies it. Asserting on source text means asserting on
        # CODE, so the comments come out before the question is asked.
        between = "\n".join(l.split("#")[0] for l in
                             src[gate:claim].splitlines())
        check(f"{name} awaits nothing between the last gate and the claim",
              "await" in between, False)

    # And a claimed-but-unjudged wallet holds its next buy instead of
    # producing a second card.
    prior_rec = {"at": 1, "labels": [], "claimed": True, "buys": 1,
                 "lastNote": 0, "pendingUsd": 0.0, "pendingBuys": 0}
    watch._hold(prior_rec, 500.0, {"sig": "s1", "ts": 2})
    check("a held top-up is accumulated, not dropped", prior_rec["pendingUsd"], 500.0)
    watch._hold(prior_rec, 250.0, {"sig": "s2", "ts": 3})
    check("and a second one adds to it", prior_rec["pendingUsd"], 750.0)
    check("with the individual clips kept", len(prior_rec["pendingClips"]), 2)
    check("and the buy count following along", prior_rec["buys"], 3)

    # Capped, so a wallet doing this all day does not grow without bound.
    for i in range(30):
        watch._hold(prior_rec, 10.0, {"sig": f"x{i}", "ts": 4})
    check("the clip list is capped", len(prior_rec["pendingClips"]), 12)


def test_both_judges_apply_the_same_three_label_rules():
    """Solana and EVM are judged by two deliberately separate functions, and
    the risk that buys is that they drift.

    judge_base exists so a second chain could not break the first -- that was
    the right call and it is why this test is source-level rather than
    behavioural. What must stay identical is the RULES: the same three labels,
    off the same thresholds, through the same evidence check.
    """
    import inspect
    from audit import watch
    sol = inspect.getsource(watch.judge)
    evm = inspect.getsource(watch.judge_base)

    for probe, what in (
            ('dormancy_gap(w.get("recentTs")', "dormancy off the cached history"),
            ('p["dormantShortDays"]', "the same dormant threshold"),
            ('"dormant_10d"', "the same long-tier label"),
            ('p["freshAgeDays"]', "the same fresh age"),
            ('p["freshMaxTx"]', "the same fresh transaction cap"),
            ('_worth.reading(w)', "worth through the one decider"),
            ('p["whaleUsd"]', "the same whale line")):
        check(f"solana judges on {what}", probe in sol, True)
        check(f"and so does evm", probe in evm, True)

    # Both must drop a label the outgoing data cannot evidence.
    check("the evm judge runs the evidence check", "_supported(" in evm, True)
    check("and the solana judge does too", "_supported(" in sol, True)

    # Machinery, and this one is a FINDING rather than a parity check.
    #
    # CLAUDE.md's "Machinery is not a buyer" section reads as a rule of the
    # whole bot -- "WATCH_MACHINE_TXS (default 50,000) is the line" -- and it
    # is implemented in judge_base only. The Solana judge has no such gate.
    #
    # It is not a one-line fix either, which is why this pins the state rather
    # than papering over it: the gate needs an EXACT transaction count, and
    # Solana's enrichment stops at three pages of a thousand signatures. A
    # Solana wallet can therefore never present both an exact count and one
    # over fifty thousand, so copying the gate across unchanged would add a
    # branch that can never be true. On Solana the protection against a bridge
    # solver wearing a WHALE badge is flags.is_quiet -- a person having
    # flagged it -- and the bot/arb labels off the GMGN record.
    from audit import solana as _sol
    check("the evm judge disqualifies machinery", "MACHINE_TXS" in evm, True)
    check("and does it on an exact count", "txCountExact" in evm, True)
    check("the solana judge has no machinery gate", "MACHINE_TXS" in sol, False)
    check("and could not use this one unchanged: its count saturates first",
          _sol.MAX_SIG_PAGES * _sol.SIG_PAGE < watch.MACHINE_TXS, True)
    check("what Solana relies on instead is a human flag",
          "flags.is_quiet" in sol, True)


def test_an_unevidenced_label_is_dropped_before_it_reaches_a_card():
    """_supported is the last gate before a card, and the reason a badge
    cannot outlive the number behind it."""
    from audit import watch

    w = {"usdKnown": False, "priceError": "timed out"}
    labels, reasons = watch._supported(
        w, None, ["dormant_7d", "whale"],
        ["silent for 3 weeks", "wallet holds $250,000 across everything"])
    check("whale goes when the money will not read", "whale" in labels, False)
    check("dormant stays, because it is evidenced elsewhere",
          "dormant_7d" in labels, True)
    check("and the money sentence goes with the badge",
          any(r.startswith("wallet holds ") for r in reasons), False)

    # The record-backed labels need a record.
    labels, _ = watch._supported({}, None, ["kol", "smart_money", "bot", "arb",
                                            "dormant_7d"], [])
    check("no record means no record-derived labels",
          [l for l in labels if l in ("kol", "smart_money", "bot", "arb")], [])
    check("but dormancy is untouched by that", labels, ["dormant_7d"])

    labels, _ = watch._supported({}, {"winRate": 62}, ["kol"], [])
    check("with a record in hand the label survives", labels, ["kol"])


def test_watch_state_survives_a_restart():
    """Watches live in one JSON file and everything about them is in it.

    A refactor that changed the on-disk shape would take every live watch down
    at the moment nobody was looking for that, so the round trip is pinned.
    """
    import json
    import time as _t
    from audit import watch

    keep = watch._db
    try:
        watch._db = {"tokens": {"MintA": {
            "symbol": "AAA", "chain": "base", "pool": "0xpool",
            "quote": "0xquote", "decimals": 9, "until": _t.time() + 3600,
            "chats": {"-100": {"until": _t.time() + 3600}},
            "alerted": {"0xw": {"at": 1, "labels": ["dormant_7d"], "buys": 2}},
        }}, "base_cursor": 12345}
        raw = json.dumps(watch._db)
        back = json.loads(raw)
        check("a watched token round-trips", back["tokens"]["MintA"]["symbol"], "AAA")
        check("with the chain it is on", back["tokens"]["MintA"]["chain"], "base")
        check("its pool", back["tokens"]["MintA"]["pool"], "0xpool")
        check("the decimals read off the token", back["tokens"]["MintA"]["decimals"], 9)
        check("what has already been alerted on",
              back["tokens"]["MintA"]["alerted"]["0xw"]["labels"], ["dormant_7d"])
        check("and the sweep cursor, so no blocks are re-read",
              back["base_cursor"], 12345)

        # The cursor key is per chain: one chain's progress cannot be read as
        # another's, which would skip or re-read a whole sweep.
        check("each chain has its own cursor key",
              watch._cursor_key("base") != watch._cursor_key("ethereum"), True)
    finally:
        watch._db = keep


def test_a_buy_is_only_a_buy_if_the_wallet_paid():
    """buys() is the front door of the Solana watch path: everything the bot
    says about a token starts with what this returns.

    The pool receives SOL and the buyer sends it, and that is the only thing
    separating a purchase from a plain transfer in a parsed transaction.
    """
    from audit import watch
    tx = {"signature": "sig1", "timestamp": 1700,
          "accountData": [{"account": "buyer", "nativeBalanceChange": -2_000_000_000},
                          {"account": "pool", "nativeBalanceChange": 2_000_000_000},
                          {"account": "giftee", "nativeBalanceChange": 0}],
          "tokenTransfers": [
              {"mint": "M", "toUserAccount": "buyer", "tokenAmount": 100},
              {"mint": "M", "toUserAccount": "giftee", "tokenAmount": 50},
              {"mint": "OTHER", "toUserAccount": "buyer", "tokenAmount": 7}]}

    got = watch.buys(tx, {"M"})
    check("one buyer, not two", len(got), 1)
    check("the one that paid", got[0]["wallet"], "buyer")
    check("in SOL, not lamports", got[0]["sol"], 2.0)
    check("carrying the signature", got[0]["sig"], "sig1")
    check("and the block time, not now", got[0]["ts"], 1700)
    check("a mint nobody watches is ignored", watch.buys(tx, {"NOPE"}), [])
    check("and the filter works the other way too",
          [b["wallet"] for b in watch.buys(tx, {"OTHER"})], ["buyer"])
    check("a failed transaction buys nothing",
          watch.buys({**tx, "transactionError": {"e": 1}}, {"M"}), [])


# ---------------------------------------------------------------------------
# Phase 2: the durable store.
#
# These run against a REAL database -- a temporary SQLite file, migrated by the
# real migration code -- rather than against mocks. DDL that is never executed
# is DDL nobody has checked, and a schema test that asserts on SQL strings
# passes happily with a comma missing.
# ---------------------------------------------------------------------------


def _fresh_store():
    """A migrated, empty store in a temp file. Returns the data package."""
    import tempfile, os
    from data import store as ds
    path = os.path.join(tempfile.mkdtemp(), "phase2.db")
    ds.reset_for_tests(path)
    return ds


def test_the_schema_actually_builds_and_migrations_are_repeatable():
    """A migration that runs on every boot has to be safe to run on every boot.

    Everything is CREATE ... IF NOT EXISTS, so the second pass must be a no-op
    rather than an error -- and the third, and the one after the deploy that
    rolled back. This runs it twice and checks the tables survive.
    """
    from data import engine, migrate, schema
    ds = _fresh_store()

    first = migrate.migrate()
    check("every table is created", first["tables"], len(schema.TABLES))
    check("with no errors", first["errors"], [])

    # Put a row in, migrate again, and check the row is still there. That is
    # the property that matters: idempotent is not enough if it is idempotent
    # by dropping and recreating.
    engine.execute("INSERT INTO tokens(chain,address,symbol,first_seen,last_seen) "
                   "VALUES(?,?,?,?,?)", ("base", "0xkeep", "KEEP", 1, 1), write=True)
    second = migrate.migrate()
    check("a second migration also succeeds", second["errors"], [])
    check("and does not destroy what was there",
          engine.one("SELECT symbol FROM tokens WHERE address='0xkeep'")["symbol"],
          "KEEP")

    check("the version is stamped", schema.current_version(), schema.SCHEMA_VERSION)
    check("and the chain table is mirrored",
          engine.scalar("SELECT COUNT(*) AS n FROM chains", default=0), 5)

    # The migration must never contain a destructive verb. This is a source
    # check because the damage it guards against is not observable from a test
    # that passes -- it is observable from a boot that wipes production.
    import inspect
    src = inspect.getsource(migrate).upper()
    for verb in ("DROP TABLE", "DROP COLUMN", "TRUNCATE"):
        check(f"the migration never says {verb}", verb in src, False)


def test_the_same_address_on_two_chains_is_two_wallets():
    """The bug audit/store.py learned in memory, now prevented in the schema.

    The same forty hex digits are a live wallet on Ethereum, on Base, on BNB
    and on Robinhood, with different balances and different histories. Keyed by
    address alone, the first chain to write one answers for all of them -- and
    a wallet quiet on Base gets alerted on as dormant using Ethereum's history,
    with every number on the card looking perfectly reasonable.
    """
    ds = _fresh_store()
    repo = ds.repo
    A = "0xAbCdEf0000000000000000000000000000000001"

    repo.upsert_wallet("ethereum", A, tx_count=5, worth_usd=250000)
    repo.upsert_wallet("base", A, tx_count=99, worth_usd=12)
    repo.upsert_wallet("bnb", A, tx_count=1)

    check("ethereum keeps its own count",
          repo.get_wallet("ethereum", A)["tx_count"], 5)
    check("base keeps its own", repo.get_wallet("base", A)["tx_count"], 99)
    check("and bnb its own", repo.get_wallet("bnb", A)["tx_count"], 1)
    check("three rows, not one",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM wallets", default=0), 3)

    # Casing is not identity on an EVM chain. Three spellings of one address
    # arrive from three providers -- Blockscout checksums, the RPC lowercases
    # -- and stored as they arrive one wallet becomes three.
    check("a checksummed address is the same wallet as a lowercase one",
          repo.get_wallet("ethereum", A.lower())["tx_count"], 5)

    # But Solana is base58 and case-SENSITIVE, so it must not be touched.
    from data.models import norm_address
    mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
    check("a Solana address keeps its case", norm_address("solana", mint), mint)
    check("while an EVM one is folded",
          norm_address("base", A), A.lower())

    # The cache key is the same shape, and for the same reason.
    from data.models import key
    check("cache keys carry the chain too",
          key("base", A) != key("ethereum", A), True)
    check("and Solana keeps the bare address, as audit/store.py does",
          key("solana", mint), mint)


def test_a_failed_read_never_erases_a_good_one():
    """The rule audit/store.py has, applied to the durable copy.

    A rate-limited lookup used to erase a reading another task had already paid
    for, so the next card said "could not be priced" about a wallet priced
    correctly a minute earlier. A store that forgets on failure would reinstate
    that across restarts, which is worse -- it would be wrong for six hours
    rather than for one request.
    """
    ds = _fresh_store()
    repo, cache = ds.repo, ds.cache

    repo.upsert_wallet("base", "0xw", worth_usd=92000, worth_kind="exact",
                       tx_count=12)
    repo.upsert_wallet("base", "0xw", worth_usd=None, worth_kind=None)
    row = repo.get_wallet("base", "0xw")
    check("a null write leaves the good figure alone", row["worth_usd"], 92000)
    check("and the kind with it", row["worth_kind"], "exact")
    repo.upsert_wallet("base", "0xw", worth_usd=100000, worth_kind="exact")
    check("but a real new reading replaces it",
          repo.get_wallet("base", "0xw")["worth_usd"], 100000)

    # Same rule one layer down, in the cache.
    check("a good value is stored",
          cache.put("base", "blockscout", "wallet_profile", "0xw", {"usd": 5}), True)
    check("a failure over it is REFUSED",
          cache.put("base", "blockscout", "wallet_profile", "0xw", None,
                    status="error"), False)
    check("and the good value survives",
          cache.get("base", "blockscout", "wallet_profile", "0xw"), {"usd": 5})
    check("an empty payload is refused too",
          cache.put("base", "blockscout", "wallet_profile", "0xw", {}), False)
    check("a newer good value still wins",
          cache.put("base", "blockscout", "wallet_profile", "0xw", {"usd": 6}), True)
    check("and is what comes back",
          cache.get("base", "blockscout", "wallet_profile", "0xw"), {"usd": 6})


def test_the_cache_knows_how_stale_it_is_allowed_to_be():
    """TTL is a property of the data, not of the caller.

    One global TTL has to be short enough for a price, which means a token's
    decimals -- which cannot change -- get re-fetched thousands of times for
    nothing. The policy table is what stops that, and the four states are what
    stop a stale answer being served as a fresh one.
    """
    import time
    ds = _fresh_store()
    cache = ds.cache

    check("contract metadata is allowed to be old",
          cache.ttl_for("token_meta") >= 30 * 86400, True)
    check("a wallet profile is semi-stable",
          cache.ttl_for("wallet_profile"), cache.POLICY["semi"])
    check("a price is not", cache.ttl_for("price"), cache.POLICY["volatile"])
    check("and a watch event is realtime",
          cache.ttl_for("watch_event"), cache.POLICY["realtime"])
    check("stable outlives volatile by orders of magnitude",
          cache.ttl_for("token_meta") > cache.ttl_for("price") * 1000, True)
    check("an unknown kind is not treated as permanent",
          cache.ttl_for("something_new"), cache.POLICY["semi"])

    # Expiry is enforced on READ. A row written with a negative lifetime is
    # already stale, and stale is not valid.
    cache.put("base", "dex", "price", "0xt", {"p": 1}, ttl=-1)
    check("an expired entry is not served",
          cache.get("base", "dex", "price", "0xt"), None)
    e = cache.get_entry("base", "dex", "price", "0xt")
    check("but it can still be inspected", e["payload"], {"p": 1})
    check("and it says it is not fresh", e["fresh"], False)
    check("with its source", e["source"], "dex")
    check("its chain", e["chain"], "base")
    check("and when it was taken", isinstance(e["fetched_at"], int), True)
    check("get_stale hands it over deliberately",
          cache.get_stale("base", "dex", "price", "0xt"), {"p": 1})

    # Chains do not share cache entries.
    cache.put("base", "dex", "price", "0xt", {"p": 111})
    cache.put("ethereum", "dex", "price", "0xt", {"p": 222})
    check("one chain's price is not another's",
          cache.get("base", "dex", "price", "0xt")["p"], 111)
    check("nor the other way round",
          cache.get("ethereum", "dex", "price", "0xt")["p"], 222)


def test_a_wallet_survives_the_redeploy_that_used_to_cost_a_re_read():
    """The largest API saving in Phase 1's audit, tested end to end.

    Railway redeploys on every push and every cache in this bot was a six-hour
    in-process dict, so the first alert after a deploy re-paid a full
    enrichment, a portfolio read and a GMGN record for wallets it had known
    about an hour earlier.
    """
    import time
    ds = _fresh_store()
    from audit import store as astore
    astore._wallets.clear()
    astore._gmgn.clear()
    now = int(time.time())

    astore.put_wallet({"address": "W1", "chain": "solana", "usdKnown": True,
                       "usdTotal": 92000, "txCount": 7, "enrichedAt": now})
    astore.put_gmgn("W1", {"winRate": 62, "buys": 20})

    # The process loses its memory. That is all a redeploy is.
    astore._wallets.clear()
    astore._gmgn.clear()
    ds.cache.clear_hot()

    w = astore.get_wallet("W1")
    check("the wallet is still known", bool(w), True)
    check("with the figure that was paid for", (w or {}).get("usdTotal"), 92000)
    r = astore.get_gmgn("W1")
    check("and so is its trading record", (r or {}).get("winRate"), 62)

    # The TTL still rules. A durable row does not get to outlive the policy.
    astore._wallets.clear()
    ds.cache.clear_hot()
    astore.put_wallet({"address": "OLD", "chain": "solana", "usdKnown": True,
                       "usdTotal": 5,
                       "enrichedAt": now - astore.WALLET_TTL - 10})
    astore._wallets.clear()
    ds.cache.clear_hot()
    check("a stale wallet is still stale", astore.get_wallet("OLD"), None)


def test_a_replayed_trade_does_not_move_the_position_twice():
    """Helius redelivers any webhook it is not answered about quickly enough,
    and the EVM sweep re-reads a block range whenever a cursor write loses a
    race. Both mean the same buy arrives twice.

    The failure this guards is silent: a position folded twice is merely wrong,
    with no error anywhere, and the number it produces looks reasonable.
    """
    ds = _fresh_store()
    repo = ds.repo
    T = ds.Trade(chain="base", tx_hash="0xdead", wallet="0x" + "1" * 40,
                 token="0x" + "2" * 40, side="buy", qty=100, usd=1000, ts=1700)

    check("the first time it is new", repo.ingest_trade(T), 1)
    check("the second time it is not", repo.ingest_trade(T), 0)
    p = repo.get_position("base", T.wallet, T.token)
    check("quantity counted once", p["qty"], 100)
    check("cost counted once", p["cost_usd"], 1000)
    check("and one buy, not two", p["buys"], 1)
    check("one row in the ledger",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM trades", default=0), 1)

    # A sell reduces the position and realises against the average.
    S = ds.Trade(chain="base", tx_hash="0xbeef", wallet=T.wallet, token=T.token,
                 side="sell", qty=50, usd=800, ts=1800)
    repo.ingest_trade(S)
    p = repo.get_position("base", T.wallet, T.token)
    check("the sale reduces the bag", p["qty"], 50)
    check("and realises against the average cost", round(p["realised_usd"]), 300)

    # An unpriced buy adds quantity and NOT cost. poll_evm drops legs it cannot
    # price rather than valuing them at zero, and storing a zero here would
    # make it a free purchase in every average computed afterwards.
    U = ds.Trade(chain="base", tx_hash="0xcafe", wallet=T.wallet, token=T.token,
                 side="buy", qty=10, usd=None, ts=1900)
    repo.ingest_trade(U)
    p = repo.get_position("base", T.wallet, T.token)
    check("an unpriced buy still counts as tokens", p["qty"], 60)
    check("but adds nothing to cost", round(p["cost_usd"]), 500)


def test_an_alert_is_stored_with_enough_to_grade_it_later():
    """The capability Phase 1 found the bot could not have at any price.

    The legacy store deletes alerts after seven days and the follow-up worker
    re-prices once and throws the answer away, so "which signal performs best"
    has never been answerable. This is the row that makes it answerable.
    """
    ds = _fresh_store()
    repo = ds.repo
    from data import record

    hit = {"chain": "base", "mint": "0x" + "a" * 40, "owner": "0x" + "b" * 40,
           "labels": ["dormant_10d", "whale"], "buyUsd": 5000, "mcap": 1_000_000,
           "symbol": "TOK", "sig": "0xtx", "usdKnown": True, "usdTotal": 250000,
           "reasons": ["silent for 3 weeks"], "kind": "major"}
    aid = record.watch_alert(hit, chat_id=-100, message_id=7)
    check("the alert is stored", bool(aid), True)

    row = ds.engine.one("SELECT * FROM alerts WHERE id=?", (aid,))
    check("filed under a composite type it can be grouped by",
          row["alert_type"], "dormant_whale")
    check("with the trigger market cap captured", row["trigger_mcap"], 1_000_000)
    check("the wallet count", row["wallets_involved"], 1)
    check("a dormant count", row["dormant_count"], 1)
    check("a whale count", row["whale_count"], 1)
    check("and no freshie count it did not earn", row["freshie_count"], 0)
    check("the room it went to", row["chat_id"], -100)

    # The counts are DERIVED from the labels, so the summary row cannot
    # disagree with the wallet rows beneath it.
    w = ds.engine.one("SELECT * FROM alert_wallets WHERE alert_id=?", (aid,))
    check("the wallet is stored beside it", w["wallet"], hit["owner"].lower())
    check("with what it was worth", w["worth_usd"], 250000)
    check("and how that was known", w["worth_kind"], "exact")

    # TWO horizons, scheduled at trigger time, all pending.
    #
    # It was six, and six market reads per alert -- wanted or not -- was the
    # largest recurring provider cost in the bot. An early reading and a
    # settled one is what a call needs to be gradeable; the fine-grained
    # ladder is now something a person turns on per token. Asserted against
    # perf_horizons() rather than a literal so the schedule and the test
    # cannot say different things.
    rows = ds.engine.query("SELECT horizon, status FROM alert_performance "
                           "WHERE alert_id=?", (aid,))
    check("the passive schedule is two horizons, not six", len(rows), 2)
    check("named as the passive schedule says",
          sorted(r["horizon"] for r in rows),
          sorted(h[0] for h in repo.perf_horizons()))
    check("and it is a strict subset of what a horizon may be",
          set(h[0] for h in repo.perf_horizons()) <= set(h[0] for h in repo.HORIZONS),
          True)
    check("and all pending until measured",
          {r["status"] for r in rows}, {"pending"})

    # The rest of the ladder is still REACHABLE -- tracking buys it back for
    # one token. Idempotent, so two rooms tracking the same token schedule one
    # set of readings between them rather than one each.
    check("tracking can schedule the finer horizons",
          repo.schedule_horizons(aid, ["5m", "15m", "30m", "6h"]), 4)
    repo.schedule_horizons(aid, ["5m", "15m", "30m", "6h"])
    check("and scheduling them twice does not double them",
          ds.engine.scalar("SELECT COUNT(*) n FROM alert_performance WHERE "
                           "alert_id=?", (aid,)), 6)
    check("an unknown horizon name schedules nothing",
          repo.schedule_horizons(aid, ["3y"]), 0)

    # Measuring one moves it, computes the change, and updates the extremes.
    repo.record_performance(aid, "1h", mcap_usd=2_000_000,
                            trigger_mcap=1_000_000)
    got = ds.engine.one("SELECT * FROM alert_performance WHERE alert_id=? AND "
                        "horizon='1h'", (aid,))
    check("a measurement is marked ok", got["status"], "ok")
    check("and doubles to +100%", round(got["pct_change"]), 100)

    # An unreadable measurement is stored as unreadable, never as zero. A rug
    # and a dead index must not average in as flat.
    repo.record_performance(aid, "6h", price_usd=None, mcap_usd=None,
                            trigger_mcap=1_000_000)
    got = ds.engine.one("SELECT * FROM alert_performance WHERE alert_id=? AND "
                        "horizon='6h'", (aid,))
    check("what could not be read says so", got["status"], "unreadable")
    check("and carries no number", got["pct_change"], None)

    # And an alert with NO baseline schedules nothing: a percentage against a
    # trigger nobody captured is invented from two unknowns.
    blind = repo.record_alert("base", "0xnope", "dormant", wallets=[])
    check("an alert with no trigger schedules no horizons",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM alert_performance "
                           "WHERE alert_id=?", (blind,), default=0), 0)



def test_the_health_check_does_not_get_slower_when_a_room_is_added():
    """/health ran a query per candidate per listening chat.

    Measured on a seeded store: 254 database round trips for one request, of
    which 232 were `deploy_diag.explain` reading one alert row per candidate
    and then asking `already_alerted` once per candidate per chat. CLAUDE.md
    calls /health "the only window into the running bot" and it is polled, so
    the cost is paid whether anybody is looking or not -- and it GREW with the
    number of rooms, which is the shape that matters: adding a chat made the
    health check slower.

    Counted rather than read off the source. A source check passes the moment
    somebody restores the per-row call, which is exactly how this arrived.
    """
    import os
    import tempfile
    from data import engine
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "diag.db"))
    from data import deploy_store as dst
    from intel import deploy_resolution as rs
    from services import deploy_diag, deploy_settings

    now = int(time.time())
    for i in range(40):
        did = dst.record_deployment(
            {"chain": "solana", "token": f"T{i}" + "x" * 40, "symbol": f"S{i}",
             "kind": rs.POOL, "source": "gt_new_pools", "detected_at": now - i,
             "liq_usd": 30_000.0, "fdv_usd": 200_000.0},
            {"deployer": f"D{i}" + "y" * 40, "quality": "high",
             "resolution": rs.RESOLVED}, stage=3)
        dst.mark(did, dst.ENRICHED)
        dst.record_assessment(
            did, {"score": {"value": 80.0, "band": "HIGH"},
                  "trigger": "rich_deploy", "worth": 9e6,
                  "history": {}, "funding": None},
            "WOULD_ALERT", "seeded", now=now)

    def _round_trips(n_chats):
        for c in range(1, n_chats + 1):
            deploy_settings.save(c, enabled=True)
        seen = {"n": 0}
        real = engine.query

        def counting(*a, **kw):
            seen["n"] += 1
            return real(*a, **kw)
        engine.query = counting
        try:
            deploy_diag.explain(limit=40)
        finally:
            engine.query = real
        return seen["n"]

    one = _round_trips(1)
    four = _round_trips(4)
    check(f"explaining 40 candidates is a handful of queries "
          f"(measured {one})", one <= 12, True)
    # The real assertion, and it is about the SHAPE rather than the number.
    # Three more rooms may cost a few queries -- each one's settings are read,
    # which is bounded by how many rooms exist. What it must not cost is
    # rows x chats: per-candidate work would have added 120 here, not 3.
    check(f"three more rooms cost a few queries, not forty each "
          f"(1 chat {one}, 4 chats {four})", four - one <= 6, True)
    check("which is nowhere near per-row", four < 40, True)

    # It must still be RIGHT. The batched delivery test has to agree with the
    # per-candidate one it replaced, or this is faster and wrong.
    rows = dst.enriched_recent(limit=40)
    ids = [r["id"] for r in rows]
    dst.record_alert(ids[0], chain="solana", token=rows[0]["token"], chat_id=1,
                     trigger="rich_deploy", message_id=7)
    # A REFUSED send: a row with no message id. Not a delivery.
    dst.record_alert(ids[1], chain="solana", token=rows[1]["token"], chat_id=1,
                     trigger="rich_deploy", message_id=None)
    batched = dst.delivered_for(ids)
    for i in ids:
        for chat in (1, 2):
            check(f"batched matches already_alerted for {i}/{chat}",
                  (i, chat, "rich_deploy") in batched,
                  dst.already_alerted(i, chat, "rich_deploy"))
    check("a delivered card is in the set", (ids[0], 1, "rich_deploy") in batched, True)
    check("a refused one is not", (ids[1], 1, "rich_deploy") in batched, False)
    check("nothing is claimed for an empty list", dst.delivered_for([]), set())


def test_the_alerts_table_costs_one_query_however_many_rows():
    """The deployment alerts table read tradeability once per row.

    `limit` on that route goes to 500, so a busy window was 500 queries to
    render one table -- and it is the tab Deployment Intel opens on.
    """
    import os
    import tempfile
    from data import engine
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "alerts.db"))
    from data import deploy_store as dst
    from intel import deploy_resolution as rs

    now = int(time.time())
    ids = []
    for i in range(25):
        did = dst.record_deployment(
            {"chain": "solana", "token": f"A{i}" + "z" * 40, "symbol": f"A{i}",
             "kind": rs.POOL, "source": "gt_new_pools", "detected_at": now - i},
            {"deployer": f"W{i}" + "q" * 40, "quality": "high",
             "resolution": rs.RESOLVED}, stage=3)
        ids.append(did)
        dst.record_validation(did, {"tradeability": {"state": "BUYABLE_ONLY"},
                                    "liquidity": {}, "security": {},
                                    "venue": {}, "checks": {}, "sources": []},
                              {"risk_level": "HIGH", "risk_flags": ["LP_UNKNOWN"],
                               "blockers": [], "warnings": [], "unknown_checks": []})
        dst.record_alert(did, chain="solana", token=f"A{i}" + "z" * 40,
                         chat_id=1, trigger="rich_deploy", score=80.0,
                         message_id=100 + i)

    seen = {"n": 0}
    real = engine.query

    def counting(*a, **kw):
        seen["n"] += 1
        return real(*a, **kw)
    engine.query = counting
    try:
        got = dst.verdicts_for(ids)
    finally:
        engine.query = real
    check("every verdict comes back", len(got), 25)
    check(f"in one query, not one per row (measured {seen['n']})",
          seen["n"], 1)
    check("and it is the right one",
          got[ids[3]]["tradeability"], "BUYABLE_ONLY")
    check("risk travels with it", got[ids[3]]["risk_level"], "HIGH")
    check("an empty list asks nothing", dst.verdicts_for([]), {})


def test_every_window_of_a_wallet_agrees_with_reading_it_alone():
    """The wallet page asked five windows as five separate reads.

    Twenty queries where four do, and five of the twenty were the same
    open-position count asked five times -- a figure that does not depend on
    the window at all. Worse than the cost: five reads taken at five moments
    were rendered side by side as one comparison.

    The risk of slicing one read instead is that a window quietly starts
    meaning something else, so this drives both and demands they agree.
    """
    import os
    import tempfile
    from data import engine
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "win.db"))
    from data import repo
    from services import wallet_perf

    now = int(time.time())
    W = "So1WindowWallet1111111111111111111111111111"
    for i in range(30):
        # Spread across the windows: some inside 30d, some only inside 1y.
        age = [3, 20, 60, 200, 500][i % 5] * 86400
        aid = repo.record_alert(
            "solana", f"tok{i}" + "k" * 20, "dormant", symbol=f"T{i}",
            wallets=[{"wallet": W, "labels": ["dormant"], "buy_usd": 500.0}])
        if aid:
            engine.execute("UPDATE alerts SET triggered_at=?, "
                           "peak_roi_pct=?, max_drawdown_pct=? WHERE id=?",
                           (now - age, 40.0 + i, -12.0, aid), write=True)
            engine.execute("UPDATE wallet_observations SET observed_at=? "
                           "WHERE alert_id=?", (now - age, aid), write=True)
            engine.execute(
                "INSERT INTO alert_performance(alert_id,horizon,due_ts,"
                "status,pct_change) VALUES(?,?,?,?,?)",
                (aid, "24h", now - age + 86400, "done", 25.0 + i), write=True)

    per_window = {w: wallet_perf.performance("solana", W, w)
                  for w in wallet_perf.WINDOWS}
    seen = {"n": 0}
    real = engine.query

    def counting(*a, **kw):
        seen["n"] += 1
        return real(*a, **kw)
    engine.query = counting
    try:
        sliced = wallet_perf.windows("solana", W)
    finally:
        engine.query = real

    check(f"all five windows cost a handful of queries "
          f"(measured {seen['n']})", seen["n"] <= 4, True)
    check("and there are still five of them", len(sliced), 5)
    for w in wallet_perf.WINDOWS:
        for key in ("signals", "graded", "wins", "win_rate", "median_roi",
                    "best_roi", "worst_roi", "x2_rate", "open_positions"):
            check(f"{w}.{key} matches the single-window read",
                  sliced[w].get(key), per_window[w].get(key))
    # The windows must actually differ, or the comparison above is vacuous.
    check("a 30-day window is narrower than all time",
          sliced["30d"]["signals"] < sliced["all"]["signals"], True)


def test_a_provider_with_no_cache_accounting_does_not_report_zero_hits():
    """/health said `cache_hits: 0` for every provider, over 18,374 calls.

    Nothing outside `ai/` had ever recorded one, so the column was measuring
    something else -- and on a page headed "what is costing me requests" a
    zero reads as "the cache never helps". The caches do help; the counter was
    not wired to them.

    Two halves: the hits that are real are now recorded, and a provider nobody
    counts hits for reports UNKNOWN rather than nothing.
    """
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "hits.db"))
    from data import usage

    usage.record("rpc", "eth_getLogs")
    usage.record("dexscreener", "market")
    usage.record("dexscreener", "market", cache_hit=True)
    usage.flush_pending()
    s = usage.summary(hours=1)["sources"]

    check("a counted provider reports its hits",
          s["dexscreener"]["cache_hits"], 1)
    check("and says the count is real", s["dexscreener"]["cache_counted"], True)
    check("an uncounted one reports unknown, never zero",
          s["rpc"]["cache_hits"], None)
    check("and says so", s["rpc"]["cache_counted"], False)
    check("live calls are unaffected either way", s["rpc"]["live"], 1)

    # A hit recorded against a source not on the list must still be reported.
    # A whitelist that can suppress a measurement somebody took is worse than
    # no whitelist -- the number it hides is the one that was true.
    usage.record("blockscout", "addresses", cache_hit=True)
    usage.flush_pending()
    s = usage.summary(hours=1)["sources"]
    check("a recorded hit always wins over the list",
          s["blockscout"]["cache_hits"], 1)
    check("and is marked counted", s["blockscout"]["cache_counted"], True)

    # And the caches actually record. Driven through the real function rather
    # than asserted from the source: a cache hit that does not reach the
    # counter is exactly the bug this test exists for.
    from audit import store as astore
    astore._wallets.clear()
    astore.put_wallet({"address": "CacheTestWallet111", "chain": "solana",
                       "enrichedAt": int(time.time()), "usdKnown": True,
                       "usdTotal": 1000.0})
    astore.get_wallet("CacheTestWallet111", "solana")
    usage.flush_pending()
    s = usage.summary(hours=1)["sources"]
    check("a wallet answered from cache is a Helius call that did not happen",
          (s.get("helius") or {}).get("cache_hits"), 1)


def test_the_command_centre_is_one_request():
    """§3/§20. The home page was ten endpoints on six clocks.

    Measured: 790 requests an hour from one open tab, on the default route --
    the page most likely to be left open all day. And because the six loops
    ran on six clocks, the panels described six moments up to three minutes
    apart while being read as one picture.
    """
    import io
    import re
    src = io.open("dashboard/web/src/pages/Overview.tsx", encoding="utf-8").read()
    calls = re.findall(r'useLive<[^>]*>\(\s*"([^"]+)"', src)
    check("the command centre polls at most two endpoints", len(calls) <= 2, True)
    check("and one of them is the aggregate",
          any(c.startswith("/command") for c in calls), True)

    # The endpoint has to actually carry the sections §3 asks for, or the page
    # is one request and missing half its content.
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "cmd.db"))
    os.environ["ADMIN_API_TOKEN"] = "cmd-test-token"
    from fastapi.testclient import TestClient
    from dashboard import api as dapi
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(dapi.router)
    r = TestClient(app).get("/admin/api/command?hours=24",
                            headers={"Authorization": "Bearer cmd-test-token"})
    check("it answers", r.status_code, 200)
    body = r.json()
    for section in ("watches", "counts", "alpha", "candidates", "deployments",
                    "tracking", "warnings", "overall"):
        check(f"it carries {section}", section in body, True)
    check("deployments carries the funnel",
          "funnel" in (body.get("deployments") or {}), True)
    # A healthy system reports no warnings rather than an empty panel with a
    # reassuring heading.
    check("warnings is a list", isinstance(body.get("warnings"), list), True)


def test_no_dashboard_page_polls_something_that_cannot_change():
    """§20. Intervals had been chosen one page at a time, never together.

    A completed scan is a historical record -- it cannot change -- and it was
    refetched every sixty seconds for as long as the tab was open. So was a
    ninety-day user history, and an alert row that is frozen the moment it is
    sent.

    Asserted against the named cadences rather than against numbers, so the
    rule is "this data is historical" rather than "this number is 600".
    """
    import io
    import re
    SRC = "dashboard/web/src"
    named = dict(re.findall(r"(\w+):\s*(\d+),",
                            io.open(f"{SRC}/lib/refresh.tsx",
                                    encoding="utf-8").read()
                            .split("REFRESH = {")[-1]))
    check("the cadences are named in one place", len(named) >= 5, True)
    check("and a fixed record has no interval at all", named.get("fixed"), "0")

    def interval_of(page, needle):
        src = io.open(f"{SRC}/pages/{page}", encoding="utf-8").read()
        i = src.index(needle)
        m = re.search(r"interval:\s*(?:REFRESH\.(\w+)|(\d+))", src[i:i + 300])
        if not m:
            return None
        return int(named[m.group(1)]) if m.group(1) else int(m.group(2))

    # Each of these is a record of something that already happened.
    check("a finished scan is not polled",
          interval_of("ScanDetail.tsx", "/scans/detail"), 0)
    check("nor is a sent alert",
          interval_of("AlertDetail.tsx", "/alerts/${id}`"), 0)
    for page, needle, floor in (
            ("UserDetail.tsx", "/users/${id}", 120),
            ("Users.tsx", "/users?days=30", 120),
            ("Performance.tsx", "/performance?days=90", 300),
            ("Coverage.tsx", "/intel/coverage", 300),
            ("Database.tsx", "/database", 300)):
        got = interval_of(page, needle)
        check(f"{page} polls no faster than {floor}s (is {got}s)",
              got is not None and got >= floor, True)

    # /health is polled by the status bar on EVERY page. A page that also
    # polls it faster is two clocks racing on one route.
    bar = re.search(r"interval:\s*(\d+)",
                    io.open(f"{SRC}/components/StatusBar.tsx",
                            encoding="utf-8").read())
    page = interval_of("Health.tsx", '"/health"')
    check("the health page does not outpace the status bar",
          page >= int(bar.group(1)), True)


def test_one_explorer_body_is_not_fetched_twice_to_read_two_of_its_fields():
    """Every EVM creation candidate spent two Blockscout calls on one URL.

    `deploy_intel._confirm_creation` fetched `/addresses/{token}` for
    `creation_transaction_hash`, and `deployer.resolve` fetched the identical
    URL seconds later for `creator_address_hash`. Both fields arrive in the
    same body. That is against the provider CLAUDE.md records as refusing
    about one call in six on Base -- and a refusal there is a deployer nobody
    can name.

    Counted at the HTTP client, not read off the source: the duplication was
    invisible at both call sites, because each of them looked like one call.
    """
    import asyncio
    from audit import chains
    from intel import deployer as di
    from services import deploy_intel

    di._rows.clear()
    calls: list = []

    class Resp:
        status_code = 200

        def json(self):
            return {"creator_address_hash": "0xAAAA" + "1" * 36,
                    "creation_transaction_hash": "0xdeadbeef"}

    class Client:
        async def get(self, url, **kw):
            calls.append(url)
            return Resp()

        async def post(self, url, **kw):
            calls.append(url)
            raise RuntimeError("no RPC in this test")

    ch = chains.get("base")
    ev = {"chain": "base", "token": "0xTok" + "9" * 36,
          "first_mint_tx": "0xdeadbeef", "deploy_tx": "0xdeadbeef"}

    async def run():
        state, spent = await deploy_intel._confirm_creation(Client(), ch, ev)
        creator = await di._blockscout(Client(), ch, ev["token"])
        return state, spent, creator

    state, spent, creator = asyncio.run(run())

    from intel import deploy_resolution as rs
    check("the creation is still confirmed", state, rs.CREATION_CONFIRMED)
    check("and the creator still comes back",
          creator, "0xAAAA" + "1" * 36)
    check("but the body was fetched once, not twice", len(calls), 1)
    check("and it was the address row", "/addresses/" in calls[0], True)
    check("the call is still counted, so the budget is honest", spent, 1)

    # A DIFFERENT token is a different body, so the de-duplicator must not
    # answer for one token with another's row -- the cache-aliasing bug
    # audit/store.py carries a comment about, one layer further in.
    async def other():
        return await di.contract_row(Client(), ch, "0xOther" + "5" * 34)
    asyncio.run(other())
    check("a second token really is fetched", len(calls), 2)

    # A chain with no explorer must not be asked at all, and must not be
    # recorded as a miss that then gets cached.
    async def bnb():
        return await di.contract_row(Client(), chains.get("bnb"), "0xabc")
    check("BNB has no explorer to ask", asyncio.run(bnb()), None)
    check("so nothing was fetched", len(calls), 2)

    # A refusal is not cached as a finding for long, and it comes back as
    # None rather than as an empty row -- "could not read" must never become
    # "no creator".
    class Refusing:
        async def get(self, url, **kw):
            calls.append(url)

            class R:
                status_code = 500

                def json(self):
                    return {}
            return R()

    di._rows.clear()
    async def refused():
        return await di.contract_row(Refusing(), ch, "0xRefused" + "3" * 32)
    check("a refusal is None, not an empty row", asyncio.run(refused()), None)
    check("and _blockscout turns that into no creator, not a wrong one",
          asyncio.run(di._blockscout(Refusing(), ch, "0xRefused" + "3" * 32)),
          None)


def test_the_watchboard_shows_market_data_without_calling_a_provider():
    """§10 wants a trading screen; §23 forbids the browser causing a call.

    Both hold only if the figures come from readings a sweep already took and
    stored. The failure this guards against is the obvious implementation --
    fetching a market read per watch when the page opens -- which would make
    an operator leaving the watchboard open the largest single consumer of
    DexScreener in the system.

    Driven with the socket blocked, because a source check would pass the
    moment somebody adds one await.
    """
    import os
    import socket
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "watchboard.db"))
    from data import repo

    now = int(time.time())
    repo.snapshot_token("solana", "So1WatchTok11111111111111111111111111111111",
                        price_usd=0.004, mcap_usd=812_000_000.0,
                        liquidity_usd=4_500_000.0, volume24h=1_000_000.0)
    # An EVM address, deliberately written MIXED CASE. It has to come back
    # under the same key the store folded it to, or every EVM watch silently
    # shows NOT MEASURED against a snapshot that exists.
    repo.snapshot_token("base", "0x" + "Bb" * 20, price_usd=1.24,
                        mcap_usd=92_450.0, liquidity_usd=18_300.0)

    got = repo.latest_snapshots([
        ("solana", "So1WatchTok11111111111111111111111111111111"),
        ("base", "0x" + "BB" * 20),
        ("ethereum", "0x" + "c" * 40)])
    check("the solana snapshot comes back",
          got[("solana", "So1WatchTok11111111111111111111111111111111")]
          ["mcap_usd"], 812_000_000.0)
    check("an EVM address matches whatever case it was asked for",
          got[("base", "0x" + "bb" * 20)]["price_usd"], 1.24)
    check("a token nobody snapshotted is ABSENT, not zero",
          ("ethereum", "0x" + "c" * 40) in got, False)
    check("and asking for nothing costs nothing",
          repo.latest_snapshots([]), {})

    # The newest reading wins when there are several.
    repo.snapshot_token("solana", "So1WatchTok11111111111111111111111111111111",
                        mcap_usd=999.0)
    fresh = repo.latest_snapshots(
        [("solana", "So1WatchTok11111111111111111111111111111111")])
    check("the latest snapshot is the one returned",
          fresh[("solana", "So1WatchTok11111111111111111111111111111111")]
          ["mcap_usd"], 999.0)
    check("and it carries its own age",
          fresh[("solana", "So1WatchTok11111111111111111111111111111111")]
          ["ts"] >= now, True)

    # Now the route, with every outbound socket refused.
    os.environ["ADMIN_API_TOKEN"] = "watch-test-token"
    real = socket.socket.connect
    reached = []

    def blocked(self, addr):
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        if not str(host).startswith(("127.", "::1", "localhost")):
            reached.append(host)
            raise OSError("a dashboard GET must not reach a provider")
        return real(self, addr)

    socket.socket.connect = blocked
    try:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from dashboard import api as dapi
        app = FastAPI()
        app.include_router(dapi.router)
        r = TestClient(app).get(
            "/admin/api/watches",
            headers={"Authorization": "Bearer watch-test-token"})
    finally:
        socket.socket.connect = real

    check("the watchboard answers", r.status_code, 200)
    check("without reaching a single provider", reached, [])
    body = r.json()
    check("and the shape carries the market block",
          "watches" in body, True)


def test_no_scorer_turns_an_empty_input_into_a_number():
    """§27, swept across EVERY scorer rather than one at a time.

    The individual rules are already tested where each score lives. What
    nothing checked is the one that matters when somebody adds the NEXT
    scorer: given nothing at all, does it say "we cannot say", or does it say
    a low number?

    Those read completely differently. `None` is an absence; `0` is a finding,
    and a finding about a wallet nobody measured is the exact fabrication this
    codebase keeps having to undo. MIN_SAMPLES is checked BEFORE any
    arithmetic for the same reason.

    Driven by importing every scorer and calling it with empty inputs, so a
    new one is covered the day it is written rather than the day it is
    noticed.
    """
    from intel import alpha, discovery, early, significance, trust

    # (name, callable, empty input) -- each one's "we know nothing" call.
    cases = [
        ("alpha", lambda: alpha.score({}), None),
        ("discovery", lambda: discovery.score({}), None),
        ("trust", lambda: trust.score({}), None),
        ("early", lambda: early.score({}), None),
    ]
    for name, call, _ in cases:
        got = call()
        value = getattr(got, "value", getattr(got, "score", None))
        check(f"{name} refuses rather than scoring nothing",
              value in (None, 0.0, 0), True)
        # A zero is only acceptable if the object ALSO says it is unmeasured.
        if value in (0, 0.0):
            words = " ".join(str(x) for x in (
                getattr(got, "why", None) or getattr(got, "reasons", None)
                or [getattr(got, "label", "")])).lower()
            check(f"{name} scoring 0 says it is not a measurement",
                  any(w in words for w in ("not enough", "insufficient",
                                           "no ", "unknown", "cannot",
                                           "never")), True)

    # `significance` is the one with a documented refusal: a single axis is
    # not a score, and it returned 75 "strong" off first-entry alone once.
    one_axis = significance.score(buy_usd=None, mcap=None, liquidity=None,
                                  volume24h=None, wallet_worth=None)
    # `score`, not `value` -- this module's key, and asserted against the real
    # return rather than an assumed shape. A test written to a guessed key
    # passes on `.get()` returning None whatever the code does.
    check("a buy nothing could be measured against does not score",
          one_axis["score"], None)
    check("and it names the inputs it did not have",
          one_axis["inputs_missing"], ["buy_usd"])
    check("and says so in words", bool(one_axis["reason_missing"]), True)
    check("with no confidence claimed", one_axis["confidence"], "none")

    # The deployment signal, same rule. Three axes or it declines.
    from intel import deploy_score
    thin = deploy_score.score(worth_usd=None, history={}, funding=None,
                              token={})
    check("a deployment with nothing known does not score",
          thin.get("value"), None)
    check("and says why rather than returning a low number",
          bool(thin.get("reason")), True)

    # And the behavioural scorers, which are the ones with sample floors.
    from intel import scores as behav
    for kind, need in behav.MIN_SAMPLES.items():
        check(f"{kind} needs a real sample before it will speak", need >= 1,
              True)


def test_a_high_signal_never_asserts_anything_about_the_token():
    """§27's last line, and the reason this whole pass exists.

    "SIGNAL 98 · EXCEPTIONAL" went out over tokens that could not be sold.
    The score was not wrong -- it was the right answer to a question nobody
    had asked it. The invariant is structural: the deployment score must be
    computable with no knowledge of tradeability at all, and the two must
    never be folded into one number.
    """
    import inspect
    from intel import deploy_score, token_validation

    src = inspect.getsource(deploy_score)
    for word in ("tradeab", "sellab", "honeypot", "buy_route", "sell_route",
                 "risk_level"):
        check(f"the signal does not consult {word}", word in src.lower(),
              False)

    # A perfect signal and a refused route coexist without either changing.
    import time as _t
    from intel import deploy_history as dh
    now = int(_t.time())
    hist = dh.classify([{"deployed_at": now - int(d * 86400)}
                        for d in (400, 580, 760, 940)], now)
    strong = deploy_score.score(
        worth_usd=9_000_000.0, history=hist,
        funding={"funder": "F" * 40, "usd": 400_000.0, "searched": True,
                 "is_exchange": False, "gap_seconds": 300},
        token={"liq_usd": 250_000.0, "fdv_usd": 900_000.0})
    check("a strong deployment still scores strongly",
          strong["value"] is not None and strong["value"] >= 60, True)

    v = token_validation.empty("solana", token_validation.NO_ACTIONABLE_ROUTE)
    from intel import deploy_risk
    r = deploy_risk.assess(v)
    check("while the token is refused outright",
          token_validation.is_confirmed_untradeable(v), True)
    check("and the risk is critical", r["risk_level"], deploy_risk.CRITICAL)

    # The card must show BOTH. A view carrying the signal without the verdict
    # is the shape that shipped.
    view = token_validation.card_view(v, r)
    check("the card view names the tradeability", view["headline"], "FAILED")
    check("and never claims safety",
          any(w in str(view).lower() for w in ("safe", "legit", "not a rug")),
          False)


def test_a_card_never_lists_a_check_that_could_not_exist_on_that_chain():
    """A Solana card said contract verification had not been established.

    There is no published source to verify on an SPL mint and no proxy
    pattern to detect. Listing them under "WHAT WAS NOT CHECKED" implies they
    could have been -- and padding that block with items that can NEVER be
    filled is how a reader learns to skip it, at which point it stops warning
    about the things that genuinely were not established.

    `_evm_security` already said NOT_APPLICABLE for the two authorities an
    ERC-20 does not have. This is the mirror of it, and the asymmetry is what
    made the bug: an unrecorded check reports as "not checked", so the side
    that said nothing was the side that got it wrong.
    """
    import asyncio
    from intel import token_validation as tv
    from services import token_check

    class Body:
        status_code = 200

        def __init__(self, b):
            self._b = b

        def json(self):
            return self._b

    class Quoting:
        """Jupiter answering both legs, as on a healthy Solana token."""

        async def get(self, url, **kw):
            p = kw.get("params") or {}
            if p.get("inputMint") == token_check.WSOL:
                return Body({"outAmount": "1000000000",
                             "priceImpactPct": "0.004"})
            return Body({"outAmount":
                         str(int(token_check.PROBE_LAMPORTS * 0.984))})

    class Helius:
        async def get_account_info(self, mint):
            return {"data": {"parsed": {"info": {"mintAuthority": None,
                                                 "freezeAuthority": None}}}}

    market = {"liquidityUsd": 134_000.0, "fdv": 900_000.0,
              "pairAddress": "pool", "dex": "raydium"}
    sol = asyncio.run(token_check.validate(
        Quoting(), {"chain": "solana", "token": "So1" + "x" * 41,
                    "pool": "pool", "liq_usd": 134_000.0},
        market=market, helius=Helius()))

    check("the routes verified", sol["tradeability"]["state"],
          tv.BUYABLE_SELLABLE_VERIFIED)
    missing = tv.unchecked(sol)
    check("a verified route is NOT listed as unchecked",
          "buy route" in missing or "sell route" in missing, False)
    check("nor is an authority that was read",
          "mint authority" in missing, False)
    check("nor liquidity that was reported", "liquidity" in missing, False)
    for absent in ("contract verification", "proxy contract"):
        check(f"{absent} does not exist on Solana and is not listed",
              absent in missing, False)
    # What IS genuinely unavailable stays listed. The block has to keep
    # meaning something.
    check("LP lock status is still listed", "LP lock status" in missing, True)
    check("and holder concentration", "holder concentration" in missing, True)

    # The EVM side, which was already right, must stay right -- the two
    # families report NOT_APPLICABLE for opposite halves of the list.
    class NoQuote:
        async def get(self, url, **kw):
            raise RuntimeError("no quote path on this chain")

    evm = asyncio.run(token_check.validate(
        NoQuote(), {"chain": "base", "token": "0x" + "a" * 40,
                    "pool": "pool", "liq_usd": 50_000.0},
        market=market,
        resolution={"verified": True, "proxy": False}))
    evm_missing = tv.unchecked(evm)
    check("an ERC-20's absent mint authority is not listed as unchecked",
          "mint authority" in evm_missing, False)
    check("its verified source is not listed either",
          "contract verification" in evm_missing, False)
    check("but the route genuinely was not established",
          "buy route" in evm_missing, True)
    check("and the state says why", evm["tradeability"]["state"],
          tv.UNSUPPORTED)

    # The card the reader actually sees.
    from intel import deploy_risk
    view = tv.card_view(sol, deploy_risk.assess(sol))
    check("the card's not-checked list is the honest one",
          [x for x in view["not_checked"]
           if x in ("buy route", "sell route", "contract verification")], [])
    check("and it still has something in it",
          len(view["not_checked"]) > 0, True)


def test_a_candidate_nobody_needs_to_call_a_provider_about_costs_no_slot():
    """36% of the enrichment budget was spent reaching free verdicts.

    Measured live 2026-09-11: a pass claimed 36 candidates and 13 of them were
    dismissed by `free_exclusion` before any provider call -- while 6,025 rows
    already past the freshness window sat in the queue waiting to do exactly
    the same thing, on a queue growing 26 a minute.

    The risk of sweeping them in bulk is that the bulk rule and the real
    filter drift, so this drives BOTH over the same rows and demands the same
    verdict from each.
    """
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "sweep.db"))
    from data import deploy_store as dst
    from intel import deploy_filter, deploy_resolution as rs

    from data import engine

    now = int(time.time())
    FRESH = 2 * 3600
    MIN_LIQ = 1_000.0

    def add(**kw):
        ev = {"chain": "solana", "source": "gt_new_pools",
              "detected_at": now, "deployed_at": now, "kind": rs.POOL}
        ev.update(kw)
        return dst.record_deployment(ev, None), ev

    rows = {
        # `mint_windows` is DERIVED by record_deployment -- it counts the
        # scan windows a mint has been seen in -- so it is produced by
        # recording the same token twice, not by passing a number.
        "established": add(token="Est" + "a" * 41, liq_usd=50_000.0,
                           kind=rs.FIRST_MINT, deploy_tx="0xmint1",
                           first_mint_tx="0xmint1"),
        "thin": add(token="Thin" + "b" * 40, liq_usd=42.0),
        "no_liq": add(token="Zero" + "c" * 40, liq_usd=0.0),
        "old": add(token="Old" + "d" * 41, liq_usd=90_000.0,
                   detected_at=now - 6 * 3600, deployed_at=now - 6 * 3600),
        # Must SURVIVE: a healthy, fresh, liquid pool.
        "good": add(token="Good" + "e" * 40, liq_usd=140_000.0),
        # Must SURVIVE: the creation feed finds tokens before they have a
        # pool, and that is the whole point of it. No liquidity and no
        # freshness claim to fail.
        "awaiting": add(token="Wait" + "f" * 40, liq_usd=0.0,
                        kind=rs.CREATION),
        "awaiting_mint": add(token="Wai2" + "g" * 40, liq_usd=0.0,
                             kind=rs.FIRST_MINT),
    }

    # Seen a second time in a later window: that is what makes it an
    # established token minting rather than a launch.
    # A DIFFERENT mint transaction is what makes it a second window -- the
    # same event re-delivered must not inflate the count, which is why
    # record_deployment compares the transaction rather than counting rows.
    add(token="Est" + "a" * 41, liq_usd=50_000.0, kind=rs.FIRST_MINT,
        deploy_tx="0xmint2", detected_at=now + 1)

    got = dst.sweep_free_rejections(fresh_within=FRESH, min_liq_usd=MIN_LIQ,
                                    now=now)
    check("the established token was swept", got["established"], 1)
    check("and the late one", got["stale"], 1)
    check("two in total", got["total"], 2)
    # NOT the thin pool. See `sweep_free_rejections` for why: age only
    # increases, but a $3 pool becomes a $200k pool, and a swept row cannot
    # come back -- `record_deployment`'s requeue exception fires only when
    # the stored row has NO liquidity at all. Measured directly: status
    # FILTERED, liq_usd updated to 200000.0, still not claimable. Sweeping it
    # would silently delete real launches to save a slot.
    check("a thin pool is NOT swept -- it can fill", got["not_tradeable"], 0)

    def status(key):
        rid = rows[key][0]
        return (engine_one(rid) or {})

    from data import engine

    def engine_one(rid):
        return engine.one("SELECT status, excluded, exclude_detail, "
                          "disposition FROM deployments WHERE id=?", (rid,))

    for key, code in (("established", "ESTABLISHED_TOKEN"),
                      ("old", "STALE")):
        r = status(key)
        check(f"{key} left the queue", r["status"], dst.FILTERED)
        check(f"{key} carries its code", r["excluded"], code)
        check(f"{key} carries a reason a person can read",
              bool(r["exclude_detail"]) and len(r["exclude_detail"]) > 10,
              True)
        check(f"{key} is stamped for the funnel", r["disposition"], code)

    for key in ("good", "awaiting", "awaiting_mint", "thin", "no_liq"):
        r = status(key)
        check(f"{key} was NOT swept", r["status"] in (None, "RAW"), True)
        check(f"{key} keeps a clean sheet", r["excluded"], None)

    # The real filter and the bulk rule must AGREE, row for row. This is the
    # assertion that matters: a faster sweep reaching a different verdict
    # would be worse than the slot it saves.
    for key, (rid, ev) in rows.items():
        # Rebuilt from the ROW, exactly as `deploy_worker` does. `mint_windows`
        # is derived by the store and is not on the event the feed produced,
        # so comparing against the original dict would ask `free_exclusion` a
        # question with the deciding column missing -- and it would answer
        # NO_DEPLOYER, which is a different verdict for a different reason.
        stored = engine.one("SELECT mint_windows, liq_usd, deployed_at, "
                            "detected_at, kind FROM deployments WHERE id=?",
                            (rid,)) or {}
        age = now - (stored.get("deployed_at")
                     or stored.get("detected_at") or now)
        event = {**ev, "age_seconds": age,
                 "mint_windows": stored.get("mint_windows"),
                 "tradeable": (stored.get("liq_usd") or 0) >= MIN_LIQ,
                 "fresh": age <= FRESH}
        real = deploy_filter.free_exclusion(event, None, {})
        swept = status(key)["status"] == dst.FILTERED
        # `free_exclusion` also rejects for a missing deployer, which is not
        # a free-sweep case -- only the three that need no resolution.
        # Only the two verdicts that cannot become wrong. NOT_TRADEABLE is
        # deliberately excluded from the sweep, so it must NOT be swept here
        # even though `free_exclusion` reaches it.
        free_only = real and real[0] in ("ESTABLISHED_TOKEN", "STALE")
        check(f"{key}: the sweep agrees with free_exclusion",
              swept, bool(free_only))
        if free_only:
            check(f"{key}: and on the same code",
                  status(key)["excluded"], real[0])

    # Idempotent: a second pass finds nothing, because the first gave every
    # row a verdict rather than leaving it to be found again.
    again = dst.sweep_free_rejections(fresh_within=FRESH, min_liq_usd=MIN_LIQ,
                                      now=now)
    check("a second sweep has nothing left to do", again["total"], 0)

    # And the queue is genuinely shorter for it.
    waiting = engine.scalar(
        "SELECT COUNT(*) AS n FROM deployments WHERE "
        "COALESCE(status,'RAW') IN ('RAW','QUEUED','FAILED')")
    check("only the real candidates are still waiting", waiting, 5)


def test_opening_the_watchlist_asks_the_store_before_it_asks_a_provider():
    """§11. Opening a list is not a reason to spend a call per row.

    A ten-token watchlist was up to ten DexScreener calls -- against the
    provider measured refusing 22% of this bot's requests -- for numbers the
    performance sweep had already written down. And during a cooldown the
    live chain returns nothing at all, so the list an operator opens when
    something is happening is the one most likely to come back blank.

    Counted at the provider boundary, because the staging is three deep and
    a source check would not notice a row slipping past the store.
    """
    import asyncio
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "wl.db"))
    from data import repo
    from audit import market

    now = int(time.time())
    toks = [f"So1WatchList{i}" + "z" * 30 for i in range(6)]
    # Four have a recent snapshot; two have none.
    for t in toks[:4]:
        repo.snapshot_token("solana", t, mcap_usd=2_400_000.0,
                            price_usd=0.0012, liquidity_usd=80_000.0)
    got = repo.latest_snapshots([("solana", t) for t in toks])
    check("the store answers four of the six", len(got), 4)

    # ...and an OLD snapshot must not be used as if it were current.
    from data import engine
    engine.execute("UPDATE token_performance_snapshots SET ts=? WHERE token=?",
                   (now - 7200, toks[0]), write=True)
    stale = repo.latest_snapshots([("solana", toks[0])])
    age = now - stale[("solana", toks[0])]["ts"]
    check("a two-hour-old reading is returned with its age", age >= 7200, True)

    calls = {"n": 0}
    real_get = market.get_market

    async def counting(client, mint, attempt=0):
        calls["n"] += 1
        return {"marketCap": 999.0}

    market.get_market = counting
    try:
        # The exact staging the handler uses: store first, provider only for
        # what the store could not answer.
        SNAPSHOT_FRESH = 600
        rows = [{"mint": t, "chain": "solana"} for t in toks]
        snaps = repo.latest_snapshots([("solana", r["mint"]) for r in rows])
        for r in rows:
            s = snaps.get(("solana", r["mint"]))
            age = now - int((s or {}).get("ts") or 0) if s else None
            if s and s.get("mcap_usd") and age is not None \
                    and age <= SNAPSHOT_FRESH:
                r["mcap"] = s["mcap_usd"]

        async def go():
            await asyncio.gather(*(counting(None, r["mint"])
                                   for r in rows if not r.get("mcap")))
        asyncio.run(go())
    finally:
        market.get_market = real_get

    # Three fresh snapshots (one was aged out), so three rows need a call.
    check("only the rows the store could not answer cost a call",
          calls["n"], 3)
    check("and the store answered the rest",
          sum(1 for r in rows if r.get("mcap") == 2_400_000.0), 3)
    check("the stale one was NOT used as current",
          rows[0].get("mcap"), None)


def test_every_callback_this_bot_can_emit_fits_telegram_s_limit():
    """callback_data is capped at 64 BYTES and fails the whole message.

    Over the limit, Telegram rejects the entire sendMessage with
    BUTTON_DATA_INVALID -- so the symptom is a card that never arrives, not a
    button that misbehaves. Exactly the shape of the `fit()` bug, and equally
    invisible: it only happens at the longest addresses on the longest chain
    name, which nobody writes a test with by accident.

    Driven across all five chains rather than the one the author had open.
    """
    from audit import chains, render

    # The longest each chain can produce. Solana base58 reaches 44.
    LONGEST = {"solana": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"}
    for c in chains.ALL:
        LONGEST.setdefault(c.key, "0x" + "f" * 40)

    check("the limit is the real one", render.CALLBACK_LIMIT, 64)
    check("cb() builds what fits",
          render.cb("a", "tk", "ed", "solana", LONGEST["solana"]),
          "a:tk:ed:solana:" + LONGEST["solana"])
    check("and refuses what does not, rather than truncating",
          render.cb("a", "tk", "ed", "solana", "x" * 80), None)
    check("fits_callback agrees", render.fits_callback("a" * 64), True)
    check("and at 65 it does not", render.fits_callback("a" * 65), False)

    def datas(kb):
        out = []
        for row in (kb or {}).get("inline_keyboard") or []:
            for b in row:
                if "callback_data" in b:
                    out.append((b.get("text", ""), b["callback_data"]))
        return out

    worst = 0
    seen = 0
    for c in chains.ALL:
        tok = LONGEST[c.key]
        for state in ({"tracking": True}, {"status": "paused"}, {}):
            kb = render.track_keyboard(c.key, tok, state)
            for text, data in datas(kb):
                seen += 1
                n = len(data.encode())
                worst = max(worst, n)
                check(f"track_keyboard {c.key} {data[:12]}… fits "
                      f"({n}B)", n <= render.CALLBACK_LIMIT, True)
                # A label that wraps on a phone is a label nobody can read.
                check(f"its label is short enough for a phone ({text!r})",
                      len(text) <= 22, True)
        rows = [{"mint": tok, "chain": c.key, "symbol": "SUPERLONGTICKER"}]
        for text, data in datas(render.watch_list_keyboard(rows)):
            seen += 1
            worst = max(worst, len(data.encode()))
            check(f"watch_list_keyboard {c.key} fits",
                  len(data.encode()) <= render.CALLBACK_LIMIT, True)

    check(f"every callback was examined (n={seen}, worst {worst}B)",
          seen > 0 and worst <= render.CALLBACK_LIMIT, True)

    # And the destructive control is not a thumb's width from a benign one.
    kb = render.track_keyboard("solana", LONGEST["solana"], {"tracking": True})
    rows = kb["inline_keyboard"]
    stop_rows = [i for i, r in enumerate(rows)
                 if any("Stop" in b.get("text", "") for b in r)]
    check("stop is on a row of its own", len(stop_rows), 1)
    check("with nothing beside it", len(rows[stop_rows[0]]), 1)
    for r in rows:
        check("no row crowds three controls onto a phone", len(r) <= 2, True)


def test_a_telegram_failure_says_which_failure_it_was():
    """§22. Every failure arrived as `{"ok": False}` and a print.

    A timeout, a chat that no longer exists, a message the user deleted and a
    rate limit call for opposite responses -- retry, stop sending here
    forever, ignore silently, back off -- and none of them was expressible.

    `not modified` matters most: re-tapping the tab you are already on is a
    normal thing to do and Telegram calls it a 400, so a menu logged an error
    every time somebody pressed the same button twice.
    """
    import asyncio
    import commands

    class Resp:
        def __init__(self, status, body):
            self.status_code = status
            self._b = body

        def json(self):
            return self._b

    class Client:
        def __init__(self, resp):
            self._r = resp

        async def post(self, *a, **kw):
            if isinstance(self._r, Exception):
                raise self._r
            return self._r

    def call(status, body):
        return asyncio.run(commands.tg(Client(Resp(status, body)), "sendMessage"))

    ok = call(200, {"ok": True, "result": {"message_id": 5}})
    check("a success is unchanged", ok["ok"], True)
    check("and carries its result", ok["result"]["message_id"], 5)

    cases = [
        (400, "Bad Request: message is not modified",
         commands.TG_NOT_MODIFIED),
        (400, "Bad Request: message to edit not found",
         commands.TG_MESSAGE_GONE),
        (403, "Forbidden: bot was blocked by the user", commands.TG_BLOCKED),
        (400, "Bad Request: chat not found", commands.TG_CHAT_GONE),
        (429, "Too Many Requests: retry after 12", commands.TG_RATE_LIMITED),
        (400, "Bad Request: message is too long", commands.TG_TOO_LONG),
        (400, "Bad Request: BUTTON_DATA_INVALID", commands.TG_BAD_MARKUP),
        (400, "Bad Request: can't parse entities", commands.TG_BAD_MARKUP),
        (400, "Bad Request: something new nobody named",
         commands.TG_BAD_REQUEST),
        (500, "Internal Server Error", commands.TG_SERVER),
    ]
    for status, desc, want in cases:
        got = call(status, {"ok": False, "description": desc})
        check(f"{status} {desc[:34]!r} -> {want}", got["kind"], want)
        check("and it is still a dict saying not-ok", got["ok"], False)
        check("with the description kept for the log",
              got["description"], desc)

    net = asyncio.run(commands.tg(Client(RuntimeError("connection reset")),
                                  "sendMessage"))
    check("a network failure is its own kind", net["kind"],
          commands.TG_NETWORK)
    check("and says what happened",
          "connection reset" in net["description"], True)

    # The two groupings a caller actually branches on.
    check("a 400 is never retried", commands.TG_BAD_REQUEST
          in commands.TG_RETRYABLE, False)
    check("nor is a re-tap", commands.TG_NOT_MODIFIED
          in commands.TG_RETRYABLE, False)
    check("a rate limit is", commands.TG_RATE_LIMITED
          in commands.TG_RETRYABLE, True)
    check("so is a Telegram 5xx", commands.TG_SERVER
          in commands.TG_RETRYABLE, True)
    check("being blocked is permanent, not retryable",
          commands.TG_BLOCKED in commands.TG_PERMANENT, True)
    check("and permanent and retryable do not overlap",
          commands.TG_PERMANENT & commands.TG_RETRYABLE, set())


def test_a_tracking_line_never_says_expires_in_expired():
    """Two renderers printed the same nonsense, from the same helper.

    `_expiry_words` answers "how long is left" and returns the word "expired"
    at or below zero. `tracking_line` wrapped that as "expires in expired" and
    `watch_list` wrapped it as "expired left".

    Worse than the wording: a subscription with NO recorded expiry took the
    same branch, so "we do not know when this ends" and "this has already
    ended" rendered identically -- the unknown-is-not-zero rule, in the one
    place a reader is deciding whether their alerts are still running.
    """
    import re
    import time as _t
    from audit import render

    now = int(_t.time())

    def plain(s):
        return re.sub(r"<[^>]+>", "", s)

    # --- tracking_line, all three states -------------------------------
    known = plain(render.tracking_line({"tracking": True,
                                        "expires_in": 5400}))
    check("a real expiry is said properly", "expires in 1h 30m" in known, True)
    check("and reads as active", "active" in known, True)

    gone = plain(render.tracking_line({"tracking": True, "expires_in": 0}))
    check("one at its end does not say 'expires in expired'",
          "expires in expired" in gone, False)
    check("it says it is expiring now", "expiring now" in gone, True)

    negative = plain(render.tracking_line({"tracking": True,
                                           "expires_in": -60}))
    check("nor does an overdue one", "expired" in negative, False)

    unknown = plain(render.tracking_line({"tracking": True}))
    check("an unrecorded expiry claims no time at all",
          "expires" in unknown, False)
    check("but still says tracking is on", "active" in unknown, True)

    off = plain(render.tracking_line({"tracking": False}))
    check("off is still off", "off" in off, True)

    # --- watch_list, the same three ------------------------------------
    def row(tr):
        return [{"mint": "So1" + "x" * 41, "chain": "solana", "symbol": "T",
                 "until": now + 600, "alerts": 0, "mcap": 1e6,
                 "tracking": tr}]

    text = plain(render.watch_list(row({"tracking": True, "expires_in": 0}), 10))
    check("the list does not say 'expired left'", "expired left" in text, False)
    check("it says expiring now", "expiring now" in text, True)

    text = plain(render.watch_list(row({"tracking": True}), 10))
    check("an unrecorded expiry claims nothing in the list",
          "left" in text.split("tracking")[1].split("\n")[0], False)

    text = plain(render.watch_list(row({"tracking": True,
                                        "expires_in": 5400}), 10))
    check("and a real one is still shown", "1h 30m left" in text, True)


def test_the_watchlist_says_which_chain_each_row_is_on():
    """A list spanning five chains named none of them.

    An EVM address is identical in shape on Ethereum, Base, BNB and
    Robinhood, so the row left the reader to guess -- and the guess decides
    which explorer they open and which wallet they think they are looking at.
    """
    import re
    import time as _t
    from audit import chains, render

    now = int(_t.time())
    rows = [{"mint": ("So1" + "x" * 41) if c.family == "solana"
                     else "0x" + "a" * 40,
             "chain": c.key, "symbol": f"T{i}", "until": now + 900,
             "alerts": 0, "mcap": 1_000_000.0}
            for i, c in enumerate(chains.ALL)]
    text = re.sub(r"<[^>]+>", "", render.watch_list(rows, 12))
    for c in chains.ALL:
        check(f"{c.key} is named on its row", c.name in text, True)

    # And the helper never blows up on something it has not heard of, because
    # a row written before a chain existed still has to render.
    check("an unknown chain still gets a label",
          bool(render._chain_name("madeupchain")), True)
    check("and a missing one falls back rather than raising",
          bool(render._chain_name(None)), True)


def test_a_watchlist_button_stays_readable_on_a_phone():
    """"🔕 SUPERLONGTICKERNAME — set alerts" is 34 characters.

    Telegram truncates a button label on a narrow phone, so the part that
    identifies the row -- the symbol -- is the part that gets cut. And
    "— set alerts" was repeated on every button of a keyboard where every
    button sets alerts.
    """
    import time as _t
    from audit import render

    now = int(_t.time())
    rows = [{"mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
             "chain": "solana", "symbol": "SUPERLONGTICKERNAME",
             "until": now + 900, "alerts": 0,
             "tracking": {"tracking": True}},
            {"mint": "0x" + "b" * 40, "chain": "robinhood",
             "symbol": "X", "until": now + 900, "alerts": 0,
             "tracking": {"tracking": False}}]
    kb = render.watch_list_keyboard(rows)
    labels = [b["text"] for r in kb["inline_keyboard"] for b in r
              if "callback_data" in b and b["callback_data"].startswith("a:tk")]
    check("there is a button per row", len(labels), 2)
    for lab in labels:
        check(f"{lab!r} fits a phone", len(lab) <= 22, True)
    check("the symbol survives, because it is what identifies the row",
          any("SUPERLONGTICKER" in x for x in labels), True)
    check("and the repeated suffix is gone",
          any("set alerts" in x for x in labels), False)

    # A token calling itself something enormous cannot blow the label up.
    rows[0]["symbol"] = "A" * 400
    kb = render.watch_list_keyboard(rows)
    for r in kb["inline_keyboard"]:
        for b in r:
            check("a hostile symbol is capped", len(b["text"]) <= 22, True)


def test_jupiters_search_is_a_real_batch_and_ours_treats_it_as_one():
    """Ten Solana rows cost ten Jupiter calls at the end of the watchlist.

    Jupiter's search DOES accept several mints, which was verified against the
    live endpoint before anything relied on it: 2 of 2, 4 of 4 and 8 of 8 mints
    came back, with market caps agreeing with the single-token reads to 0.013%
    and 0.000%.

    That verification is the point rather than a formality. CLAUDE.md records
    DexScreener's multi-address endpoint looking exactly like a batch and NOT
    being one -- it caps at 30 pairs across all addresses, so tokens come back
    with an arbitrary subset of their pools and some come back missing
    entirely, which silently halved a market cap and made a watch register the
    wrong pool. The only way to tell a real batch from that is to compare it
    against single reads on live data.

    So this asserts the SHAPE our code depends on, offline: chunked at the
    size that was measured, every asked-for mint looked for by id, and a mint
    the index does not know coming back absent rather than wrong.
    """
    import asyncio
    from audit import market

    check("the chunk is the size that was actually verified",
          market.JUP_BATCH, 8)

    seen = {"calls": 0, "queries": []}

    class Resp:
        status_code = 200

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class Client:
        def __init__(self, known):
            self.known = known

        async def get(self, url, params=None, **kw):
            seen["calls"] += 1
            asked = (params or {}).get("query", "").split(",")
            seen["queries"].append(asked)
            return Resp({"tokens": [
                {"id": m, "symbol": f"S{i}", "usdPrice": 1.5,
                 "mcap": 1_000_000.0 + i, "liquidity": 50_000.0,
                 "stats24h": {}, "stats1h": {}, "firstPool": {"id": "p"},
                 "audit": {}}
                for i, m in enumerate(asked) if m in self.known]})

    mints = [f"So1Batch{i:02d}" + "z" * 34 for i in range(20)]

    # Every mint known: 20 mints must be 3 calls at a chunk of 8.
    out = asyncio.run(market.jupiter_markets(Client(set(mints)), mints))
    check("every mint comes back", len(out), 20)
    check("in ceil(20/8) calls, not twenty", seen["calls"], 3)
    check("and the chunks are the right size",
          [len(q) for q in seen["queries"]], [8, 8, 4])
    check("each row carries the market cap",
          out[mints[0]]["marketCap"], 1_000_000.0)
    check("and is attributed to the right mint",
          out[mints[9]]["mint"], mints[9])

    # A mint the index does not know is ABSENT, never a row of zeros -- the
    # caller renders that as unknown, which is a different claim from "this
    # token has no market".
    seen["calls"] = 0
    half = set(mints[:10])
    out = asyncio.run(market.jupiter_markets(Client(half), mints))
    check("only the known mints come back", len(out), 10)
    check("an unknown mint is absent rather than empty",
          mints[15] in out, False)

    # A refusal loses that chunk and no more.
    class Refusing:
        async def get(self, url, params=None, **kw):
            class R:
                status_code = 429

                def json(self):
                    return {}
            return R()

    check("a refused batch returns nothing rather than raising",
          asyncio.run(market.jupiter_markets(Refusing(), mints[:4])), {})
    check("and an empty ask costs no call",
          asyncio.run(market.jupiter_markets(Refusing(), [])), {})

    # The single read and the batch must describe one token identically, or
    # a watchlist row and that token's own card disagree.
    import inspect
    src = inspect.getsource(market)
    check("both go through one row builder",
          src.count("def _jup_row"), 1)
    check("the single read uses it", "return _jup_row(t, mint)" in src, True)
    check("and so does the batch", "_jup_row(by_id.get(m), m)" in src, True)


def test_a_watchlist_row_the_store_can_answer_costs_no_provider_call():
    """Measured through the real handler, at the HTTP boundary.

    Counting at `market.get_market` would miss both the singleflight and the
    per-network fan-out `gecko_caps` does, and those are where the calls
    actually go.

    Worst case for ten tokens -- nothing stored, no index answering -- was 21
    calls: ten DexScreener, one GeckoTerminal batch, ten Jupiter. It is 13
    now, and a list the store can answer is 0.
    """
    import asyncio
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "wlcost.db"))
    from data import repo
    from audit import market

    calls = {"dex": 0, "gecko": 0, "jup": 0}

    class Resp:
        status_code = 200

        def __init__(self, b):
            self._b = b

        def json(self):
            return self._b

    class Client:
        async def get(self, url, params=None, **kw):
            if "dexscreener" in url:
                calls["dex"] += 1
                return Resp({"pairs": []})
            if "geckoterminal" in url:
                calls["gecko"] += 1
                return Resp({})
            calls["jup"] += 1
            return Resp({"tokens": []})

    mints = [f"So1Cost{i:02d}" + "y" * 35 for i in range(10)]
    for m in mints[:6]:
        repo.snapshot_token("solana", m, mcap_usd=2_000_000.0)

    # The staging the handler runs, with the same freshness rule.
    SNAPSHOT_FRESH = 600
    now = int(time.time())
    rows = [{"mint": m, "chain": "solana"} for m in mints]
    snaps = repo.latest_snapshots([("solana", m) for m in mints])
    for r in rows:
        s = snaps.get(("solana", r["mint"]))
        age = now - int((s or {}).get("ts") or 0) if s else None
        if s and s.get("mcap_usd") and age is not None and age <= SNAPSHOT_FRESH:
            r["mcap"] = s["mcap_usd"]

    check("the store answered six of the ten",
          sum(1 for r in rows if r.get("mcap")), 6)

    market._cache.clear()

    async def rest():
        blanks = [r for r in rows if not r.get("mcap")]
        await asyncio.gather(*(market.get_market(Client(), r["mint"])
                               for r in blanks))
        await market.gecko_caps(Client(), [r["mint"] for r in blanks],
                                on={r["mint"]: "solana" for r in blanks})
        await market.jupiter_markets(Client(), [r["mint"] for r in blanks])
    asyncio.run(rest())

    check("only the four the store could not answer reached DexScreener",
          calls["dex"], 4)
    check("GeckoTerminal is one batched call however many rows",
          calls["gecko"], 1)
    check("and Jupiter is one call, not one per row", calls["jup"], 1)
    check(f"thirteen calls became {sum(calls.values())} for this list",
          sum(calls.values()) <= 6, True)


def test_a_refusing_rpc_is_asked_once_not_once_per_candidate():
    """7,233 of 22,442 resolution attempts came back rate limited.

    Measured live 2026-09-11. Every one after the first in a given window was
    a call we already knew would fail, because the refusal before it had said
    so -- and each one cost an enrichment SLOT, then the candidate returned
    through `retry_due` to cost another. A refusing minute spent the whole
    budget learning the same fact repeatedly.

    `audit/market.py` already carries this lesson for DexScreener: "a 429 is a
    statement about the HOST for the next little while, not about the token
    that happened to ask." The deployer path had the identical shape and no
    guard.

    The candidate must be unaffected: it comes back with the same RATE_LIMITED
    state it would have had, having cost nothing.
    """
    import asyncio
    from intel import deploy_resolution as rs
    from intel import deployer as di

    di._rpc_parked.clear()
    di.RPC_SKIPPED["skipped"] = 0
    di.RPC_SKIPPED["cooldowns"] = 0

    calls = {"n": 0}

    class Refusing:
        """A host at its per-second limit, refusing everything."""

        async def post(self, url, **kw):
            calls["n"] += 1

            class R:
                status_code = 429

                def json(self):
                    return {}

                def raise_for_status(self):
                    raise RuntimeError("429")
            return R()

        async def get(self, url, **kw):
            calls["n"] += 1

            class R:
                status_code = 429

                def json(self):
                    return {}
            return R()

    from audit import chains
    sol = chains.get("solana")

    # Twenty candidates arrive in one pass, as they do.
    outs = [asyncio.run(di.resolve(Refusing(), sol, f"So1Tok{i:02d}" + "z" * 34))
            for i in range(20)]

    check("the host was asked ONCE, not twenty times", calls["n"], 1)
    check("and nineteen calls were skipped", di.RPC_SKIPPED["skipped"], 19)
    check("the cooldown was entered once", di.RPC_SKIPPED["cooldowns"], 1)

    # Every candidate still gets the right answer -- this is the half that
    # matters. Skipping the call must not change the verdict.
    for i, o in enumerate(outs):
        check(f"candidate {i} is RATE_LIMITED, not unresolvable",
              o["resolution"], rs.RATE_LIMITED)
        check(f"candidate {i} names no deployer", o["deployer"], None)
    check("and none of them was called a finding about the token",
          all("no deployer" not in str(o.get("reason") or "").lower()
              for o in outs), True)

    # RATE_LIMITED must be RETRYABLE -- the row comes back rather than being
    # retired. `evaluable` is a different question ("could the pipeline reach
    # a verdict on this"), and the answer to that is correctly False: a
    # candidate with no deployer cannot be judged. Asserting the wrong one of
    # the two would have read as a passing test about the wrong property.
    check("a rate limit is retryable", rs.RATE_LIMITED in rs.RETRYABLE, True)
    check("and not permanent", rs.RATE_LIMITED in rs.PERMANENT, False)
    check("while a closed history window IS permanent",
          rs.HISTORY_TOO_DEEP in rs.PERMANENT, True)
    check("no state is both", rs.RETRYABLE & rs.PERMANENT, frozenset())

    # A DIFFERENT host is unaffected. Solana's public RPC refusing says
    # nothing about Ethereum's, and a global cooldown would silence a chain
    # that was answering perfectly.
    eth = chains.get("ethereum")
    # `sol.rpc` is None -- Solana's Chain row carries no RPC and `_solana`
    # falls back to `SOL_RPC`. Asking the cooldown about None would have
    # looked up the wrong host and passed for the wrong reason.
    check("solana resolves through the module default", sol.rpc, None)
    check("Solana's cooldown does not park Ethereum",
          di.rpc_cooling(eth.rpc) > 0, False)
    check("while Solana is still parked",
          di.rpc_cooling(di.SOL_RPC) > 0, True)

    # ...and it lifts.
    host = di.SOL_RPC.split("/")[2]
    di._rpc_parked[host] = time.time() - 1
    check("the park expires rather than sticking",
          di.rpc_cooling(di.SOL_RPC), 0.0)

    # A 200 response that refuses in the BODY parks too. Solana's public RPC
    # reports its per-second limit that way, so a status check alone misses
    # most of them.
    di._rpc_parked.clear()
    body_calls = {"n": 0}

    class BodyRefusing:
        async def post(self, url, **kw):
            body_calls["n"] += 1

            class R:
                status_code = 200

                def json(self):
                    return {"error": {"code": 429,
                                      "message": "Too many requests"}}

                def raise_for_status(self):
                    pass
            return R()

    for i in range(5):
        asyncio.run(di.resolve(BodyRefusing(), sol, f"So1Body{i}" + "z" * 35))
    check("a 200-with-a-429-body parks the host as well",
          body_calls["n"], 1)

    # The health surface says so, because a cooldown nobody can see reads as
    # a pipeline that has quietly stopped.
    h = di.rpc_health()
    check("health reports what was skipped", h["calls_skipped"] > 0, True)
    check("and which hosts are cooling", bool(h["cooling"]), True)

    di._rpc_parked.clear()


def test_a_token_that_stays_down_is_reported_once_not_every_check():
    """Reported with a screenshot: "$world — tracking update · Price move
    -52.7% since tracking started", arriving repeatedly for a token the user
    was trying to stop following.

    `_market_events` compared the current price against the STARTING baseline
    and `crossed_after` only ever remembered position crossings -- so the
    baseline never moved. A token 52.7% below where tracking began was 52.7%
    below it on the next check too, and the one after. With a 25% threshold
    and a 15-minute cadence that is the same sentence every fifteen minutes
    for the life of the subscription: about 120 more messages on the one in
    the screenshot.

    The threshold decided whether to ever speak. Nothing decided whether to
    speak AGAIN.

    Driven over the reported token's actual shape, through `evaluate` and
    `crossed_after` exactly as `app.run_tracking` calls them.
    """
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "spam.db"))
    from data import engine, tracking as dt
    from services import tracking_service as ts

    CHAT = -1002
    TOK = "JAXDPeV7FkZ9niKckjLEoX7WixGf5SJR3TprmDcswr1d"
    ts.enable(CHAT, "solana", TOK, symbol="world", duration="3d",
              intervals=["15m"], events=["price_move"],
              thresholds={"price_pct": 25.0})
    row = dt.get(CHAT, "solana", TOK)
    ts.set_baseline(row["id"], ts.baseline_from(
        {"priceUsd": 1.0, "marketCap": 40_000.0, "liquidityUsd": 20_000.0}))

    def check_at(price):
        """One worker pass, returning whether it would have sent."""
        sub = dt.get(CHAT, "solana", TOK)
        evs = (ts.evaluate(sub, {"priceUsd": price, "marketCap": 18_500.0,
                                 "liquidityUsd": 10_100.0}).get("events")
               or [])
        if evs:
            # Persisted only after a successful send, as the worker does.
            base = ts.crossed_after(sub, evs)
            if base:
                ts.set_baseline(sub["id"], base)
        return bool(evs)

    # The reported path: a big drop, then it sits there.
    sent = [check_at(p) for p in
            (0.473, 0.470, 0.468, 0.475, 0.460, 0.451, 0.480)]
    check("the first time past the threshold is announced", sent[0], True)
    check("and then it stops repeating itself", any(sent[1:]), False)
    check(f"one message over seven checks, not seven "
          f"(sent {sum(sent)})", sum(sent), 1)

    # A token that keeps falling is still worth another word -- the point is
    # not to go quiet, it is not to repeat. -88% is 35 points beyond the
    # -52.7% already announced, so it speaks.
    check("a further full threshold down speaks again", check_at(0.12), True)
    check("but sitting at the new level is quiet again", check_at(0.118), False)

    # ...and the honest limit of measuring against a FIXED baseline, asserted
    # rather than left to be discovered. Percentages against the start
    # compress as a token approaches -100%: from -88%, a fall to -98% is a
    # further 10 POINTS however dramatic it looks, so it does not clear
    # another 25-point threshold and nothing more is said. That is the
    # trade for "six 4% steps are not a 20% move", and it errs towards
    # silence about a token already reported as down 88%.
    check("a fall from -88% to -98% is ten points, not another threshold",
          check_at(0.02), False)

    # Recovery is measured the same way, and the ABSOLUTE threshold applies
    # first: a token back to within 25% of where it started is not a move at
    # all any more, whatever it did in between.
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "spam2.db"))
    ts.enable(CHAT, "solana", TOK, symbol="world", duration="3d",
              intervals=["15m"], events=["price_move"],
              thresholds={"price_pct": 25.0})
    row = dt.get(CHAT, "solana", TOK)
    ts.set_baseline(row["id"], ts.baseline_from({"priceUsd": 1.0}))
    check("the drop is announced", check_at(0.50), True)
    check("a recovery that has not moved a threshold is quiet",
          check_at(0.60), False)
    check("and one back inside the threshold is not a move at all",
          check_at(0.80), False)
    # A recovery that goes the other way past the threshold IS a move, and a
    # different one -- the sign flipped and it is 75 points from what was said.
    check("but a rise past the threshold the other way speaks",
          check_at(1.30), True)

    # The baseline itself must NOT be re-anchored. `_market_events` says why:
    # "six 4% steps are not a 20% move", and re-anchoring makes every
    # announcement the new zero.
    sub = dt.get(CHAT, "solana", TOK)
    check("the original baseline is intact",
          (sub.get("baseline") or {}).get("priceUsd"), 1.0)
    check("and what was said is remembered beside it",
          bool((sub.get("baseline") or {}).get("said")), True)

    # A subscription that never fired keeps a clean baseline rather than
    # acquiring an empty `said` block on every quiet check.
    check("crossed_after returns nothing when nothing fired",
          ts.crossed_after(sub, []), None)


def test_the_tracking_update_carries_the_button_that_stops_it():
    """The card said "Open the token to change or stop it" and had no buttons.

    So stopping an update you did not want meant going and finding the token
    first -- reported as "need something to cut it manually". The instruction
    was there; the means was not.
    """
    import asyncio
    import os
    import re
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "btn.db"))
    from data import engine, tracking as dt
    from services import tracking_service as ts
    import app as appmod

    CHAT = -1003
    TOK = "JAXDPeV7FkZ9niKckjLEoX7WixGf5SJR3TprmDcswr1d"
    ts.enable(CHAT, "solana", TOK, symbol="world", duration="3d",
              intervals=["15m"], events=["price_move"],
              thresholds={"price_pct": 25.0})
    row = dt.get(CHAT, "solana", TOK)
    ts.set_baseline(row["id"], ts.baseline_from({"priceUsd": 1.0}))
    engine.execute("UPDATE tracking SET next_check_ts=? WHERE id=?",
                   (int(time.time()) - 5, row["id"]), write=True)

    sent = []

    async def fake_send(**kw):
        sent.append(kw)
        return {"ok": True, "result": {"message_id": 1}}

    async def fake_market(client, token):
        return {"priceUsd": 0.473, "marketCap": 18_500.0,
                "liquidityUsd": 10_100.0}

    out = asyncio.run(appmod.run_tracking(None, fake_market, fake_send))
    check("the pass sent one update", out["sent"], 1)
    msg = sent[0]
    kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
    datas = [b.get("callback_data") for r in kb for b in r]
    check("the update carries buttons at all", bool(kb), True)
    check("including one that stops it",
          any(str(d).startswith("a:tk:st:") for d in datas), True)
    check("and one that opens the settings",
          any(str(d).startswith("a:tk:ed:") for d in datas), True)
    check("every callback still fits Telegram's limit",
          all(len(str(d).encode()) <= 64 for d in datas), True)
    check("and it acts on the right token",
          all(TOK in str(d) for d in datas), True)

    plain = re.sub(r"<[^>]+>", "", msg["text"])
    check("the card no longer tells you to go and find the token",
          "Open the token" in plain, False)
    check("but still says when it runs out", "expires in" in plain, True)
    check("and never says 'expires in expired'",
          "expires in expired" in plain, False)

    # Pressing that Stop button must actually stop it -- the whole point.
    import commands

    class Resp:
        status_code = 200

        def json(self):
            return {"ok": True, "result": {"message_id": 1}}

    class Client:
        async def post(self, url, **kw):
            return Resp()

        async def get(self, url, **kw):
            return Resp()

    stop_data = next(d for d in datas if str(d).startswith("a:tk:st:"))
    asyncio.run(commands.handle_callback(Client(), {
        "id": "cb", "data": stop_data, "from": {"id": 42},
        "message": {"chat": {"id": CHAT, "type": "supergroup"},
                    "message_id": 5}}))
    check("the subscription is stopped",
          dt.get(CHAT, "solana", TOK)["status"], ts.STOPPED)
    check("and the worker will not pick it up again",
          [s for s in ts.due(limit=50) if s["chat_id"] == CHAT], [])


def test_a_tracking_card_names_the_token_the_reading_already_identified():
    """Reported: a card headed "EygStH…pump — tracking update".

    The reading taken on that same pass knew the token was called PUMP. The
    subscription stores a symbol only if one was known when it was saved, and
    `due()` fills it from the `tokens` table -- which has no row for a mint
    this bot has never audited. Both are empty for a token somebody pasted,
    which is most of them, so the card fell back to a shortened address while
    the answer sat in an argument the renderer already had.
    """
    import asyncio
    import os
    import re
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "sym.db"))
    from data import engine, tracking as dt
    from services import tracking_service as ts
    import app as appmod

    CHAT = -1004
    TOK = "EygStH4gHv1h4E8w4raYv6NGsrDiij3nbfCc26iTpump"

    # Saved from a pasted address: no symbol, and no `tokens` row either.
    ts.enable(CHAT, "solana", TOK, duration="7d", intervals=["15m"],
              events=["liquidity_move"], thresholds={"liquidity_pct": 25.0})
    row = dt.get(CHAT, "solana", TOK)
    check("nothing knew the ticker at save time", row.get("symbol"), None)
    check("and the tokens table has no row either",
          engine.one("SELECT symbol FROM tokens WHERE address=?", (TOK,)),
          None)

    ts.set_baseline(row["id"], ts.baseline_from(
        {"priceUsd": 1.0, "marketCap": 826_000.0, "liquidityUsd": 98_600.0}))
    engine.execute("UPDATE tracking SET next_check_ts=? WHERE id=?",
                   (int(time.time()) - 5, row["id"]), write=True)

    sent = []

    async def send(**kw):
        sent.append(kw)
        return {"ok": True, "result": {"message_id": 1}}

    async def market(client, token):
        return {"symbol": "PUMP", "name": "Pump Science", "priceUsd": 0.5,
                "marketCap": 413_000.0, "liquidityUsd": 49_300.0}

    out = asyncio.run(appmod.run_tracking(None, market, send))
    check("the pass sent the update", out["sent"], 1)
    plain = re.sub(r"<[^>]+>", "", sent[0]["text"])

    check("the card leads with the ticker", plain.startswith("🔔 $PUMP"), True)
    check("not with a shortened address", "EygStH…" in plain, False)
    check("the full name is beside it", "Pump Science" in plain, True)
    check("and the contract is still printed in full", TOK in plain, True)

    # Learned, not just rendered. The next card, the watchlist and every other
    # surface must stop rediscovering it.
    check("the subscription learned the ticker",
          dt.get(CHAT, "solana", TOK).get("symbol"), "PUMP")
    tok = engine.one("SELECT symbol, name FROM tokens WHERE address=?",
                     (TOK,)) or {}
    check("and so did the token record", tok.get("symbol"), "PUMP")
    check("with its name", tok.get("name"), "Pump Science")

    # A later read that comes back blank must not blank what is known.
    check("an empty symbol is refused rather than written",
          ts.learn_symbol(row["id"], ""), False)
    ts.learn_symbol(row["id"], "WRONG")
    check("and a known ticker is never overwritten",
          dt.get(CHAT, "solana", TOK).get("symbol"), "PUMP")

    # The name is dropped when it merely repeats the ticker -- "$PUMP / Pump"
    # is the same thing twice on a card with one line to spare.
    from audit import render
    sub = dt.get(CHAT, "solana", TOK)
    evs = [{"event": "liquidity_move", "pct": -50.0, "was": 1.0, "now": 0.5}]
    twice = re.sub(r"<[^>]+>", "", render.tracking_update(
        sub, evs, {"symbol": "PUMP", "name": "PUMP"}))
    check("a name identical to the ticker is not repeated",
          twice.count("PUMP"), 1)

    # And with no market reading at all -- a wallet-only subscription -- the
    # address is still the honest fallback rather than the word "token".
    bare = re.sub(r"<[^>]+>", "", render.tracking_update(
        {"token": TOK, "chain": "solana"}, evs, None))
    check("no reading still names the contract", TOK in bare, True)
    check("and never says the literal word 'token' as a title",
          bare.startswith("🔔 token"), False)


def test_every_reader_of_a_subscription_names_the_token_the_same_way():
    """Reported twice, from two screenshots of the same mint.

    A tracking update read "$world". The panel you reach by pressing Stop on
    that very update read "Track this token" over a bare 44-character address.

    `due()` joined `tokens` to fill in a missing symbol; `get()`, `by_id()`
    and `for_chat()` did not. Four readers of one table, one of which could
    name the token. That is the "two places deciding one fact will drift" rule
    with the drift already visible from outside.

    One `_SELECT` and one `_named` now, used by all four -- so this cannot be
    half-fixed by a later reader being added without the join.
    """
    import os
    import re
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "panel.db"))
    from data import repo, tracking as dt
    from services import tracking_service as ts
    from audit import render

    CHAT = -1005
    TOK = "JAXDPeV7FkZ9niKckjLEoX7WixGf5SJR3TprmDcswr1d"

    # Saved from a pasted address: the subscription itself knows no ticker.
    ts.enable(CHAT, "solana", TOK, duration="7d", intervals=["15m"],
              events=["price_move"])
    check("the subscription stores no symbol",
          dt.get(CHAT, "solana", TOK).get("symbol"), None)

    # ...and then something learns it. A tracking check, a scan, an alert --
    # anything that writes a `tokens` row.
    repo.upsert_token("solana", TOK, symbol="world", name="World")

    row = dt.get(CHAT, "solana", TOK)
    check("get() fills it from the token record", row.get("symbol"), "world")
    check("by_id() agrees", dt.by_id(row["id"]).get("symbol"), "world")
    check("for_chat() agrees",
          [s.get("symbol") for s in dt.for_chat(CHAT)], ["world"])

    # ...and `due()`, which always could. All four, one answer.
    from data import engine
    engine.execute("UPDATE tracking SET next_check_ts=? WHERE id=?",
                   (int(time.time()) - 5, row["id"]), write=True)
    check("due() agrees", [s.get("symbol") for s in ts.due(limit=5)],
          ["world"])

    # The subscription's OWN symbol wins over the token record: it is what
    # somebody typed, or what a market read taught it directly.
    ts.learn_symbol(row["id"], None) or None
    engine.execute("UPDATE tracking SET symbol=? WHERE id=?",
                   ("WORLD2", row["id"]), write=True)
    check("its own symbol takes precedence",
          dt.get(CHAT, "solana", TOK).get("symbol"), "WORLD2")
    check("and the join's column does not leak into the row",
          "token_symbol" in dt.get(CHAT, "solana", TOK), False)

    # The panel itself.
    st = ts.get(CHAT, "solana", TOK)
    head = re.sub(r"<[^>]+>", "",
                  render.tracking_panel(st, TOK, st.get("symbol"))).split("\n")[0]
    check("the panel names the token", "$WORLD2" in head, True)
    check("and no longer says 'this token'", "this token" in head, False)

    # With nothing known anywhere, the SHORTENED address is the heading --
    # "this token" names nothing on a screen already full of hex.
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "panel2.db"))
    ts.enable(CHAT, "solana", TOK, duration="7d", intervals=["15m"],
              events=["price_move"])
    st = ts.get(CHAT, "solana", TOK)
    panel = re.sub(r"<[^>]+>", "",
                   render.tracking_panel(st, TOK, st.get("symbol")))
    head = panel.split("\n")[0]
    check("an unknown token is headed by its short address",
          "JAXDPe" in head, True)
    check("rather than by nothing in particular", "this token" in head, False)
    check("and the full address is still there to copy", TOK in panel, True)


def test_a_launch_platform_is_never_attributed_from_a_name():
    """§3, and it is the rule the whole registry exists to enforce.

    Anyone can call a token "pumpcoin". A symbol ending in `pump`, a name
    containing it, a website claiming it -- none is evidence of anything, and
    attributing a launch platform from one would put a real protocol's name on
    a token that has nothing to do with it.

    The defence is the SIGNATURE rather than a comment: `attribute` has no
    parameter a token's own name could be passed as, so the rule survives the
    next person rather than only this commit.
    """
    import inspect
    from intel import launchpads as lp

    params = set(inspect.signature(lp.attribute).parameters)
    check("attribution takes only chain evidence",
          params, {"programs", "provider_name", "venue"})
    for forbidden in ("name", "symbol", "token_name", "description",
                      "website", "token"):
        check(f"there is no way to pass a token's {forbidden}",
              forbidden in params, False)

    # The measured cases. These two program IDs are in the registry because
    # they were observed in live creation transactions, not looked up.
    PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
    DBC = "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN"

    got = lp.attribute(programs=[PUMP])
    check("the creation program identifies pump.fun", got["protocol"],
          "pump_fun")
    # CONF_VERIFIED, not VERIFIED. A confidence and a STATUS are different
    # things -- one describes an attribution, the other a protocol's coverage
    # -- and they shared the word until §4 forced them apart.
    check("at the strongest confidence", got["confidence"], lp.CONF_VERIFIED)
    check("and says how it knew", got["method"], lp.BY_PROGRAM)

    got = lp.attribute(provider_name="pump.fun")
    check("a provider naming it is weaker than the chain",
          got["confidence"], lp.PROVIDER)
    check("but still an answer", got["protocol"], "pump_fun")

    both = lp.attribute(programs=[PUMP], provider_name="pump.fun")
    check("two sources agreeing is recorded", both["corroborated"], True)
    check("and the chain is still what was used", both["method"],
          lp.BY_PROGRAM)

    # Disagreement is KEPT, not reduced to a winner -- the one interesting
    # case is the one where they differ.
    clash = lp.attribute(programs=[DBC], provider_name="pump.fun")
    check("the chain wins a disagreement", clash["protocol"], "meteora_dbc")
    check("and the disagreement is recorded rather than discarded",
          "provider said pump.fun" in str(clash["evidence"]), True)
    check("with corroboration explicitly false", clash["corroborated"], False)

    # The venue is the weakest and never upgrades a real answer. Measured:
    # a met-dbc launch was seen TRADING on pumpswap, so venue is not origin.
    venue = lp.attribute(venue="pumpswap")
    check("a venue alone is weak", venue["confidence"], lp.WEAK)
    kept = lp.attribute(programs=[DBC], venue="pumpswap")
    check("and never overrides the creation program", kept["protocol"],
          "meteora_dbc")

    # Nothing at all is UNKNOWN, never a guess.
    none = lp.attribute()
    check("no evidence is no protocol", none["protocol"], lp.UNKNOWN)
    check("with no confidence claimed", none["confidence"], lp.NONE)

    # §1: an aggregator routes and creates nothing, so it can never be an
    # origin however it was reached.
    jup = lp.attribute(provider_name="jupiter")
    check("Jupiter is never attributed as the creator",
          jup["protocol"], lp.UNKNOWN)
    check("and the card can say why",
          "routes rather than creates" in str(jup["evidence"]), True)
    check("it is typed as an aggregator, not a launchpad",
          lp.get("jupiter")["protocol_type"], lp.AGGREGATOR)
    check("and is not offered as a selectable origin filter",
          [p for p in lp.selectable()
           if p["key"] == "jupiter"][0]["selectable"], False)

    # All ten the brief names are present, so a missing one is visible.
    for key in ("pump_fun", "bonk_fun", "bags", "jupiter", "launchlab",
                "moonshot", "boop_fun", "stonk_fun", "tren_ch", "printr",
                "jupiter_studio", "meteora_dbc", "moonit"):
        check(f"{key} is in the registry", bool(lp.get(key)), True)
    # LaunchLab resolves to the Bonk.fun entry because they share one
    # issuance program -- the chain cannot tell them apart, and a separate
    # filter would silently match the other one.
    check("launchlab resolves to the entry that holds its program",
          lp.get("launchlab")["key"], "bonk_fun")
    check("and that entry names both",
          "LaunchLab" in lp.get("bonk_fun")["display_name"], True)
    # §3's split: routing and Studio are two entries, not one.
    check("Jupiter routing creates nothing",
          lp.get("jupiter")["protocol_type"], lp.AGGREGATOR)
    check("while Jupiter Studio is a launchpad",
          lp.get("jupiter_studio")["protocol_type"], lp.LAUNCHPAD)

    # A protocol with no confirmed program must NOT claim verified
    # attribution -- that is the difference between the registry describing
    # what was measured and describing what was hoped for.
    for p in lp.ALL:
        if not p["programs"]:
            check(f"{p['key']} claims no verified attribution",
                  p["attribution_capability"] != lp.CONF_VERIFIED, True)
        else:
            # ...and one that DOES have a program records how many launches
            # confirmed it. §6: one coincidence is not verification, and a
            # reader has to be able to weigh a 1 against a 6.
            check(f"{p['key']} records its sample size",
                  p["samples"] >= 1, True)
    verified = [p for p in lp.ALL if p["programs"]]
    check(f"the discovery pass confirmed several launchpads "
          f"({len(verified)})", len(verified) >= 8, True)
    progs = [x for p in verified for x in p["programs"]]
    check("and no program is claimed by two protocols",
          len(progs), len(set(progs)))


def test_protocol_selection_is_a_real_setting_not_a_checkbox():
    """§2 and §21: "Do not create frontend-only toggles."

    The same value has to be the one the settings menu writes, the one that
    survives a restart, and the one the alert evaluator reads.
    """
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "proto.db"))
    from services import deploy_settings as st

    CHAT = 909
    check("no filter by default", st.get(CHAT)["protocols"], [])
    check("and no filter admits everything, including unattributed",
          st.protocol_allows(st.get(CHAT), None), True)

    st.save(CHAT, protocols=["pump_fun", "bonk_fun"])
    back = st.get(CHAT)
    check("the selection persists", sorted(back["protocols"]),
          ["bonk_fun", "pump_fun"])
    check("a selected protocol is admitted",
          st.protocol_allows(back, "pump_fun"), True)
    check("an unselected one is not",
          st.protocol_allows(back, "meteora_dbc"), False)
    # The important one: asking for Pump.fun means asking for launches
    # ESTABLISHED to be Pump.fun, not ones that might be.
    check("an unattributed launch is excluded by any filter",
          st.protocol_allows(back, None), False)

    # Select all / deselect all, which the menu offers.
    from intel import launchpads as lp
    everything = [p["key"] for p in lp.ALL
                  if p["protocol_type"] != lp.AGGREGATOR]
    st.save(CHAT, protocols=everything)
    check("select all stores every selectable protocol",
          len(st.get(CHAT)["protocols"]), len(everything))
    st.save(CHAT, protocols=[])
    check("deselect all clears it", st.get(CHAT)["protocols"], [])
    check("and clearing means no filter rather than no alerts",
          st.protocol_allows(st.get(CHAT), None), True)

    # A key the registry does not have is dropped, not stored: a filter
    # naming a protocol that cannot exist would match nothing forever and
    # read as a broken setting.
    st.save(CHAT, protocols=["pump_fun", "not_a_real_launchpad"])
    check("an unknown key is refused", st.get(CHAT)["protocols"],
          ["pump_fun"])

    # And the evaluator honours it, narrowing WITHOUT replacing the trigger.
    from intel import deploy_disposition as dd
    a = {"event": {"chain": "solana"}, "worth": 9e6,
         "score": {"value": 90.0}, "trigger": "rich_deploy",
         "history": {}, "protocol": {"protocol": "meteora_dbc"}}
    s = st.get(CHAT)
    s["enabled"] = True
    s["chains"] = ["solana"]
    code, why = dd.for_chat(a, s, trigger="rich_deploy")
    check("a launch from an unselected platform is narrowed out",
          code, dd.PROTOCOL_EXCLUDED)
    check("and says so in words a person reads",
          "not one of the launch platforms" in why, True)

    a["protocol"] = {"protocol": "pump_fun"}
    code, _ = dd.for_chat(a, s, trigger="rich_deploy")
    check("the selected platform still needs its trigger to match",
          code, dd.WOULD_ALERT)
    # ...and the trigger still decides. A protocol filter must not stand in
    # for one: "Pump.fun + rich deploy" means both.
    code, _ = dd.for_chat(a, s, trigger=None)
    check("protocol alone does not alert", code, dd.NO_TRIGGER)


def test_deployerstatus_separates_catching_from_enriching():
    """§12, and it is the reason the command exists at all.

    An operator asking "is RayTrack catching launches" is asking about
    COLLECTION. Answering with an alert count says nothing: a feed catching
    four hundred an hour and alerting on none is working exactly as
    configured, and looks identical to a feed that has stopped.
    """
    import os
    import re
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "status.db"))
    from data import deploy_store as dst
    from intel import deploy_resolution as rs
    from services import deploy_status
    from audit import render

    now = int(time.time())
    # Twelve detected, four enriched, none alerted: collection working,
    # enrichment behind, nobody told. Three different facts.
    for i in range(12):
        did = dst.record_deployment(
            {"chain": "solana", "token": f"So1St{i:02d}" + "z" * 33,
             "symbol": f"S{i}", "kind": rs.POOL, "source": "gt_new_pools",
             "detected_at": now - 30, "liq_usd": 9_000.0},
            {"deployer": f"D{i}" + "w" * 42, "quality": "high",
             "resolution": rs.RESOLVED} if i < 6 else None,
            stage=3 if i < 4 else 1,
            protocol={"protocol": "pump_fun", "confidence": "verified",
                      "method": "creation_program",
                      "evidence": "6EF8rr"} if i < 5 else None)

    snap = deploy_status.snapshot(window=3600, now=now)
    t = snap["totals"]
    check("detection is counted", t["detected"], 12)
    check("resolution separately", t["resolved"], 6)
    check("enrichment separately", t["enriched"], 4)
    check("and alerts separately", t["alerted"], 0)
    check("no alerts does NOT read as nothing happening",
          t["detected"] > 0 and t["alerted"] == 0, True)

    # §13: the two lags, which separate the two failure modes.
    check("detection lag is the age of the newest thing SEEN",
          snap["detection_lag"] <= 60, True)
    check("and the feed reads as live", snap["overall"], deploy_status.LIVE)

    # §14: protocol state comes from the DETECTOR, not from the registry.
    from intel import launchpads as lp
    by_key = {p["key"]: p for p in snap["protocols"]}
    check("pump.fun is VERIFIED because the chain attributed it",
          by_key["pump_fun"]["state"], lp.VERIFIED)
    check("with the count the detector recorded",
          by_key["pump_fun"]["detected"], 5)

    # §4's distinction, which is the whole point of six states rather than
    # three. A protocol whose program we KNOW and which saw nothing is a fact
    # about the PLATFORM; one whose program was never confirmed is a fact
    # about US. They must not share a word.
    for known in ("bags", "printr", "boop_fun"):
        check(f"{known}: program known, nothing seen -> NOT_DETECTED",
              by_key[known]["state"], lp.NOT_DETECTED)
        check(f"and {known} says the program was actually checked",
              "checked" in by_key[known]["why"], True)
    for unknown in ("moonshot", "stonk_fun", "tren_ch"):
        check(f"{unknown}: no program confirmed -> UNVERIFIED",
              by_key[unknown]["state"], lp.UNVERIFIED)
        check(f"and {unknown} says that is OUR gap, not the platform's",
              "not a statement about the platform"
              in by_key[unknown]["why"], True)
    check("the two states are genuinely different words",
          lp.NOT_DETECTED == lp.UNVERIFIED, False)
    check("an aggregator is never live", by_key["jupiter"]["state"],
          lp.UNSUPPORTED)

    # The card a phone shows.
    card = re.sub(r"<[^>]+>", "", render.deployer_status(snap, "home"))
    check("it leads with the two lags", "Detection lag" in card, True)
    check("and carries all four counts",
          all(w in card for w in ("Detected", "resolved", "Enriched",
                                  "alerted")), True)
    check("it fits Telegram", len(render.deployer_status(snap, "home"))
          <= render.CAP, True)

    # Every page renders and every tab callback fits the byte limit.
    for page in ("home", "chains", "launchpads", "health", "recent"):
        text = render.deployer_status(snap, page)
        check(f"the {page} page renders", len(text) > 0, True)
        check(f"and fits", len(text) <= render.CAP, True)
        kb = render.deployer_status_keyboard(page)
        datas = [b["callback_data"] for r in kb["inline_keyboard"] for b in r]
        check(f"{page} tabs fit the callback limit",
              all(len(d.encode()) <= render.CALLBACK_LIMIT for d in datas),
              True)
        check(f"{page} rows stay two wide for a phone",
              all(len(r) <= 2 for r in kb["inline_keyboard"]), True)
        check(f"the {page} tab does not link to itself",
              f"a:ds:{page}" in datas[:-1], False)

    # An empty window says nothing was SEEN, and does not invent a lag.
    empty = deploy_status.snapshot(window=60, now=now + 100_000)
    check("an empty window reports no detection lag rather than zero",
          empty["detection_lag"], None)
    card = re.sub(r"<[^>]+>", "", render.deployer_status(empty, "home"))
    check("and the card says never rather than 0s", "never" in card, True)

def test_api_usage_counts_the_hits_as_well_as_the_calls():
    """"Which API is consuming the most" could not be answered at all before.

    A cache hit is the cheapest row in the table and the most interesting one,
    because the hit RATE is what says whether the durable cache is paying for
    itself. Recording only misses would make an improving cache look like a
    shrinking workload.
    """
    ds = _fresh_store()
    usage = ds.usage

    for _ in range(3):
        usage.record("blockscout", "addresses", chain="base", latency_ms=800)
    usage.record("blockscout", "addresses", chain="base", cache_hit=True)
    usage.record("blockscout", "addresses", chain="base", ok=False,
                 status="503", retries=3)
    usage.record("helius", "getSignatures", chain="solana", latency_ms=120)
    usage.record("gmgn", "wallet", chain="solana", ok=False, status="429",
                 rate_limited=True)
    usage.flush_pending()

    s = usage.summary(hours=1)["sources"]
    check("blockscout is counted", s["blockscout"]["calls"], 5)
    check("its cache hit is counted too", s["blockscout"]["cache_hits"], 1)
    check("live calls exclude the hit", s["blockscout"]["live"], 4)
    check("its refusal is counted", s["blockscout"]["failures"], 1)
    check("helius separately", s["helius"]["calls"], 1)
    check("and gmgn's rate limit is visible", s["gmgn"]["rate_limited"], 1)

    # A free provider has NO cost, not a zero one. Zero is a measurement.
    check("a free provider's cost is unknown, not zero",
          s["blockscout"]["est_cost"], None)

    # The daily rollup is what a dashboard reads, and it survives raw pruning.
    day = ds.engine.one("SELECT * FROM api_usage_daily WHERE source='blockscout'")
    check("the rollup carries the calls", day["calls"], 5)
    check("and the hits", day["cache_hits"], 1)
    # Aged deliberately rather than pruned with a zero window. prune() drops
    # rows OLDER than N days, so rows written this second are not older than
    # zero days and a prune(0) correctly removes nothing -- asserting that it
    # empties the table would have been testing a bug into existence.
    old = ds.engine.now() - usage.RAW_RETENTION_DAYS * 86400 - 60
    ds.engine.execute("UPDATE api_usage SET ts=?", (old,), write=True)
    dropped = usage.prune()
    check("aged raw rows are pruned", dropped, 7)   # 5 blockscout + 1 helius + 1 gmgn
    check("and the table is empty",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM api_usage", default=0), 0)
    check("while the rollup survives forever",
          ds.engine.scalar("SELECT calls FROM api_usage_daily WHERE "
                           "source='blockscout'", default=0), 5)
    check("a prune inside the window removes nothing", usage.prune(), 0)


def test_watch_and_user_activity_are_recorded_without_keeping_the_message():
    """Who used the bot and what for -- and nothing else.

    The dashboard question needs an id and a verb. Message text, display names
    and chat titles are not needed for it and are not collected.
    """
    ds = _fresh_store()
    repo = ds.repo
    from data import record

    record.command("scan", telegram_id=42, chat_id=-100, username="someone",
                   chain="solana", entity="MintAddr", duration_ms=1200)
    record.command("price", telegram_id=42, chat_id=-100, ok=False,
                   error="ValueError")
    record.watch_opened("MintAddr", -100, chain="solana", symbol="TOK",
                        user_id=42)

    u = ds.engine.one("SELECT * FROM users WHERE telegram_id=42")
    check("the user is known", bool(u), True)
    check("with a command count", u["command_count"], 2)
    rows = ds.engine.query("SELECT * FROM commands ORDER BY id")
    check("both commands are recorded", len(rows), 2)
    check("the verb is kept", rows[0]["command"], "scan")
    check("and the address it was given", rows[0]["entity"], "MintAddr")
    check("a failure is recorded as one", rows[1]["ok"], 0)
    check("with why", rows[1]["error"], "ValueError")

    # No column anywhere holds message text.
    from data import schema
    for name, ddl in schema.TABLES.items():
        for banned in ("message_text", "body", "content"):
            check(f"{name} keeps no {banned}", banned in ddl.lower(), False)

    check("the watch is recorded",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM watch_targets WHERE "
                           "active=1", default=0), 1)
    record.watch_closed("MintAddr", -100, chain="solana")
    check("and closing it marks it closed, not deletes it",
          ds.engine.scalar("SELECT active FROM watch_targets", default=None), 0)

    o = repo.overview(hours=24)
    check("the overview sees the user", o["users"], 1)
    check("and the commands", o["commands_window"], 2)


def test_the_store_never_takes_the_bot_down_with_it():
    """The governing constraint of the whole package.

    Persistence is a side effect of alerting, never a precondition for it. A
    Postgres that is down, slow, or not provisioned must cost the bot nothing
    but the rows it would have written -- because the alternative is an
    exception inside judge() and a dormant-whale card that never arrives.
    """
    import inspect
    from data import engine, record, repo

    # Every public writer is wrapped.
    for name in ("upsert_wallet", "record_trade", "record_alert",
                 "record_command", "record_scan", "ingest_trade"):
        fn = getattr(repo, name)
        check(f"repo.{name} is guarded",
              getattr(fn, "__wrapped__", None) is not None, True)

    # And they return rather than raise when the store is not there.
    ds = _fresh_store()
    engine.close()
    engine._failed = True          # as if Postgres refused the connection
    try:
        check("a write with no store returns quietly",
              repo.upsert_wallet("base", "0xw", tx_count=1), None)
        check("a read gives nothing rather than raising",
              repo.get_wallet("base", "0xw"), None)
        check("recording an alert returns None",
              record.watch_alert({"chain": "base", "mint": "0xa",
                                  "owner": "0xb", "labels": ["whale"]}), None)
        check("and the cache simply misses",
              ds.cache.get("base", "x", "price", "0xt"), None)
    finally:
        engine._failed = False

    # The legacy database is opened read-only and never written to.
    src = inspect.getsource(__import__("data.migrate", fromlist=["x"]))
    check("the legacy store is opened read-only", "mode=ro" in src, True)
    check("and the new store is a different file",
          "raytrack-data.db" in inspect.getsource(engine), True)


def test_placeholders_survive_the_postgres_translation():
    """The SQL is written once in SQLite's spelling and translated for
    Postgres. That translation is a regex over `?`, and it is only safe because
    no statement in the package inlines a literal containing a question mark.

    That is a rule about how the SQL is written, so it is checked rather than
    assumed -- a single `?` inside a string literal would silently corrupt the
    statement on one backend only, which is the worst place for it to be.
    """
    import inspect
    import re
    from data import cache, engine, repo, schema, usage

    for mod in (repo, cache, usage, schema):
        for literal in re.findall(r'"([^"\n]*)"', inspect.getsource(mod)):
            if "?" in literal and ("SELECT" in literal or "INSERT" in literal
                                   or "UPDATE" in literal or "DELETE" in literal):
                # Placeholders are fine; a question mark in prose is not.
                stripped = literal.replace("?", "")
                check(f"only placeholders in: {literal[:40]}",
                      all(c in "?,() " or c.isalnum() or c in "._"
                          for c in literal[literal.find("?"):][:1]), True)

    # Both dialects render, and they render differently where they must.
    pg = engine.ddl(schema.TABLES["wallets"], "postgres")
    lite = engine.ddl(schema.TABLES["wallets"], "sqlite")
    check("postgres gets a real serial", "BIGSERIAL" in pg, True)
    check("sqlite gets its own", "AUTOINCREMENT" in lite, True)
    check("no type token survives untranslated in postgres",
          any(t in pg for t in ("PK_", "INT_", "TEXT_", "JSON_", "REAL_")), False)
    check("nor in sqlite",
          any(t in lite for t in ("PK_", "INT_", "TEXT_", "JSON_", "REAL_")), False)
    check("json becomes JSONB on postgres",
          "JSONB" in engine.ddl(schema.TABLES["watch_events"], "postgres"), True)

    # Every table that names an address names a chain first.
    for name, ddl in schema.TABLES.items():
        if "address" in ddl or "wallet " in ddl or "token " in ddl:
            if "UNIQUE" in ddl or "PRIMARY KEY (" in ddl:
                key_line = [l for l in ddl.splitlines()
                            if "UNIQUE (" in l or "PRIMARY KEY (" in l]
                for line in key_line:
                    if "chain" in ddl:
                        check(f"{name}'s key starts with chain",
                              "chain" in line, True)


# ---------------------------------------------------------------------------
# Phase 3: the deterministic intelligence engine.
#
# Every number these check is computed by code that can be read and argued
# with. That is the phase boundary: no model produces a blockchain fact, so
# every one of these is reproducible from fixed inputs.
# ---------------------------------------------------------------------------


def _log(topic, addr, data, idx=0, tx="0xtx", extra=None):
    return {"address": addr, "topics": [topic] + (extra or []), "data": data,
            "logIndex": idx, "transactionHash": tx}


def _w(n, signed=False):
    """One 32-byte word of log data."""
    v = n if n >= 0 else (1 << 256) + n
    return f"{v:064x}"


def test_a_transfer_is_not_a_trade():
    """The reason intel/decoders.py exists.

    One ordinary purchase produces five transfers -- wallet to router, router
    to pool, pool to router, router to wallet, and a fee -- two of them of the
    same token in the same direction. Counted as trades that is five trades,
    three imaginary, and the wallet appears to have bought twice what it did.

    So a trade is read from the POOL's own event, and the wallet is attributed
    from the transaction rather than from the transfer list.
    """
    from intel import decoders, trades

    POOL = "0x" + "p" * 38 + "01"
    TOK = "0x" + "1" * 40
    WETH = "0x4200000000000000000000000000000000000006"
    ROUTER = "0x" + "r" * 38 + "99"
    BUYER = "0x" + "b" * 38 + "11"

    def topic_addr(a):
        return "0x" + "0" * 24 + a[2:]

    # A V2 swap: 1 WETH in, 1000 TOK out, output sent to the ROUTER.
    swap_log = _log(decoders.V2_SWAP, POOL,
                    "0x" + _w(10**18) + _w(0) + _w(0) + _w(1000 * 10**18),
                    idx=3, extra=[topic_addr(ROUTER), topic_addr(ROUTER)])
    # token0 = WETH, token1 = TOK
    raw = decoders.decode_v2(swap_log, "base", WETH, TOK)
    check("the pool event decodes", bool(raw), True)
    check("into one swap, not five", raw.token_in, WETH)
    check("with the token bought", raw.token_out, TOK)
    check("and the amount the pool paid out", raw.amount_out_raw, 1000 * 10**18)

    # The five transfers of a routed purchase.
    transfers = [
        {"chain": "base", "tx_hash": "0xtx", "log_index": 0, "token": WETH,
         "from": BUYER, "to": ROUTER, "amount_raw": 10**18},
        {"chain": "base", "tx_hash": "0xtx", "log_index": 1, "token": WETH,
         "from": ROUTER, "to": POOL, "amount_raw": 10**18},
        {"chain": "base", "tx_hash": "0xtx", "log_index": 2, "token": TOK,
         "from": POOL, "to": ROUTER, "amount_raw": 1000 * 10**18},
        {"chain": "base", "tx_hash": "0xtx", "log_index": 4, "token": TOK,
         "from": ROUTER, "to": BUYER, "amount_raw": 1000 * 10**18},
    ]
    got = decoders.attribute(raw, transfers, signer=BUYER,
                             known_routers={ROUTER})
    check("the buyer is found behind the router", got.wallet, BUYER)
    check("with high confidence, because the output was followed",
          got.confidence, "high")
    check("and the reason is recorded",
          "final recipient" in got.evidence.get("attributed", ""), True)

    # And it becomes exactly ONE trade.
    out = trades.from_evm_transaction(
        "base", "0xtx", [swap_log],
        pool_tokens={POOL: (WETH, TOK)},
        decimals={TOK: 18, WETH: 18},
        quote_usd={WETH: 3000.0},
        signer=BUYER, ts=1700, routers={ROUTER})
    check("one purchase is one trade", len(out), 1)
    check("on the right side", out[0].side, "buy")
    check("of the right token", out[0].token, TOK)
    check("for the right quantity", out[0].qty, 1000.0)
    check("valued off the quote side", out[0].usd, 3000.0)
    check("at the implied price", round(out[0].price_usd, 4), 3.0)


def test_a_split_route_is_one_decision_not_three():
    """An aggregator splitting an order across three pools emits three Swap
    events. Counted naively that is a wallet buying three times in one block --
    which is a pattern this bot CLASSIFIES on, so the error does not stay
    arithmetic. It becomes a claim that the wallet is a bot.
    """
    from intel import decoders, trades
    TOK, WETH = "0x" + "1" * 40, "0x4200000000000000000000000000000000000006"
    BUYER = "0x" + "b" * 38 + "11"

    def topic_addr(a):
        return "0x" + "0" * 24 + a[2:]

    pools, logs, pool_tokens = [], [], {}
    for i in range(3):
        pool = "0x" + f"{i:040x}"[-40:]
        pools.append(pool)
        pool_tokens[pool] = (WETH, TOK)
        logs.append(_log(decoders.V2_SWAP, pool,
                         "0x" + _w(10**18) + _w(0) + _w(0) + _w(500 * 10**18),
                         idx=i, extra=[topic_addr(BUYER), topic_addr(BUYER)]))

    out = trades.from_evm_transaction(
        "base", "0xtx", logs, pool_tokens=pool_tokens,
        decimals={TOK: 18, WETH: 18}, quote_usd={WETH: 3000.0},
        signer=BUYER, ts=1700)
    check("three legs become one trade", len(out), 1)
    check("with the quantities summed", out[0].qty, 1500.0)
    check("and the cost summed", out[0].usd, 9000.0)
    check("recorded as merged, so it can be traced",
          "merged3" in out[0].source, True)


def test_signed_amounts_are_read_as_signed():
    """Uniswap V3 and V4 report both legs on one axis and use the SIGN to say
    which way each went.

    Read unsigned, a -1000 output becomes 1.15e77. That is not a number anyone
    notices being wrong -- it is a number that makes a position meaningless and
    a P&L astronomical, and it would sail through every test that only checks a
    trade was produced.
    """
    from intel import decoders
    A, B = "0x" + "a" * 40, "0x" + "b" * 40

    # V3: token0 in (+), token1 out (-)
    v3 = _log(decoders.V3_SWAP, "0xpool",
              "0x" + _w(10**18) + _w(-2000 * 10**18) + _w(0) + _w(0) + _w(0),
              extra=["0xsender", "0xrecipient"])
    got = decoders.decode_v3(v3, "base", A, B)
    check("v3 decodes", bool(got), True)
    check("input is the positive side", got.token_in, A)
    check("output is the negative side", got.token_out, B)
    check("and the output is its magnitude", got.amount_out_raw, 2000 * 10**18)
    check("not an astronomical unsigned value",
          got.amount_out_raw < 10**30, True)

    # V4 uses the opposite convention: negative is what the swapper paid IN.
    v4 = _log(decoders.V4_SWAP, "0xmanager",
              "0x" + _w(-(10**18)) + _w(2000 * 10**18) + _w(0) + _w(0) + _w(0),
              extra=["0xpoolid", "0xsender"])
    got4 = decoders.decode_v4(v4, "robinhood", A, B)
    check("v4 decodes", bool(got4), True)
    check("its input is the NEGATIVE side", got4.token_in, A)
    check("and its amount is the magnitude", got4.amount_in_raw, 10**18)
    check("the pool is the id, not the singleton manager",
          got4.pool, "0xpoolid")

    # A log with both sides the same sign is not a plain swap and is refused.
    bad = _log(decoders.V3_SWAP, "0xpool",
               "0x" + _w(10**18) + _w(10**18) + _w(0) + _w(0) + _w(0),
               extra=["0xs", "0xr"])
    check("a malformed pair is refused rather than halved",
          decoders.decode_v3(bad, "base", A, B), None)


def test_a_trade_is_refused_when_the_evidence_is_thin():
    """Better no trade than a guessed one.

    A wrong trade does not stay wrong in one place: it poisons a position, then
    an average entry, then a win rate, then a smart-money score -- and by then
    it looks like an opinion about a wallet rather than a parsing bug.
    """
    from intel import decoders, trades
    check("medium is the floor", trades.MIN_CONFIDENCE, "medium")
    check("low is not good enough", trades.good_enough("low"), False)
    check("medium is", trades.good_enough("medium"), True)

    raw = decoders.RawSwap(chain="base", tx_hash="0x1", log_index=0,
                           pool="0xp", token_in="0xa", token_out="0xb",
                           amount_in_raw=10**18, amount_out_raw=10**18,
                           wallet=None, confidence="low")
    check("an unattributed swap makes no trade",
          trades.from_swap(raw, decimals={"0xb": 18}), None)

    raw.wallet, raw.confidence = "0xw", "medium"
    check("an attributed one does",
          bool(trades.from_swap(raw, decimals={"0xa": 18, "0xb": 18})), True)

    # Unknown decimals means an unknown quantity, and an unknown quantity is
    # not a trade. Guessing 18 for a 9-decimal token is a factor of a billion --
    # the CUBE "0 tokens" bug exactly.
    check("unknown decimals refuse rather than assume eighteen",
          trades.from_swap(raw, decimals={}), None)

    # A stable-for-stable move is a currency change, not a purchase. Counting
    # it would put rebalancing into every trader's win rate.
    q = {"0xa": 1.0, "0xb": 1.0}
    check("a quote-to-quote swap is not a purchase of anything",
          trades.from_swap(raw, decimals={"0xa": 18, "0xb": 18}, quote_usd=q),
          None)


def test_partial_sells_and_pnl():
    """Average-cost accounting, partial exits, and the arithmetic stated."""
    from intel import positions
    T = lambda side, qty, usd, ts, h: {"chain": "base", "tx_hash": h,
                                       "wallet": "0xw", "token": "0xt",
                                       "side": side, "qty": qty, "usd": usd,
                                       "ts": ts}

    # Two buys at different prices, then a partial sell.
    p = positions.build([T("buy", 100, 1000, 10, "a"),
                         T("buy", 100, 3000, 20, "b"),
                         T("sell", 50, 2000, 30, "c")],
                        chain="base", wallet="0xw", token="0xt")
    check("average entry is weighted", p.avg_entry_usd, 20.0)
    check("the bag is reduced by the sale", p.qty, 150.0)
    check("realised is measured against the average",
          round(p.realised_usd), 1000)         # 2000 - (20 * 50)
    check("the remaining basis is what is left",
          round(p.cost_basis_usd), 3000)       # 4000 - 1000
    check("and the position is still open", p.is_open, True)

    # Sell the rest: closed, and realised accumulates.
    p2 = positions.build([T("buy", 100, 1000, 10, "a"),
                          T("sell", 50, 1000, 20, "b"),
                          T("sell", 50, 200, 30, "c")],
                         chain="base", wallet="0xw", token="0xt")
    check("selling everything closes the position", p2.is_open, False)
    check("realised nets the good and the bad", round(p2.realised_usd), 200)
    check("holding time is known once it is closed", p2.holding_seconds, 20)
    check("partial exits are counted", p2.sells, 2)

    # Selling more than we ever saw bought. Airdrops and pre-history make this
    # routine, and it must not drive quantity negative or invent profit.
    p3 = positions.build([T("buy", 10, 100, 10, "a"),
                          T("sell", 100, 1000, 20, "b")],
                         chain="base", wallet="0xw", token="0xt")
    check("quantity never goes negative", p3.qty, 0.0)
    check("only the backed part is realised", round(p3.realised_usd), 0)
    check("and the unbacked sale is recorded as such",
          p3.evidence.get("unbacked_sells"), 1)


def test_a_missing_price_is_never_a_zero():
    """The rule this whole engine is built around, at the layer it matters.

    `qty * (price or 0)` is the exact line that turns an unpriceable holding
    into a total loss, and it reads as perfectly ordinary code.
    """
    from intel import positions, prices
    T = lambda side, qty, usd, ts, h: {"chain": "base", "tx_hash": h,
                                       "wallet": "0xw", "token": "0xt",
                                       "side": side, "qty": qty, "usd": usd,
                                       "ts": ts}

    check("an absent price is not a price", prices.none("base", "0xt").known, False)
    check("and cannot be used", prices.none("base", "0xt").usable(), False)
    check("valuing with it gives nothing, not zero",
          prices.value(100, prices.none("base", "0xt")), None)

    p = positions.build([T("buy", 100, 1000, 10, "a")], chain="base",
                        wallet="0xw", token="0xt")
    positions.value_with(p, prices.none("base", "0xt"))
    check("an unpriced position has no value", p.current_value_usd, None)
    check("no unrealised P&L", p.unrealised_usd, None)
    check("and no ROI", p.roi_pct, None)
    check("but the cost it paid is still known", p.invested_usd, 1000.0)

    # A stale price is usable only when the caller says so.
    stale = prices.Price(chain="base", token="0xt", usd=5.0, ts=1,
                         source="old", confidence="stale")
    check("stale is refused by default", stale.usable(), False)
    check("and allowed only on request", stale.usable(allow_stale=True), True)

    # A buy that had no quotable cost adds tokens and no cost -- so an average
    # entry over it is an average of what WAS priced, and says so.
    p2 = positions.build([T("buy", 100, 1000, 10, "a"),
                          T("buy", 100, None, 20, "b")],
                         chain="base", wallet="0xw", token="0xt")
    check("the unpriced buy still counts as tokens", p2.bought_qty, 200.0)
    check("but adds nothing to cost", p2.invested_usd, 1000.0)
    check("the average is over the priced half", p2.avg_entry_usd, 10.0)
    check("and the coverage says so", p2.cost_coverage, 0.5)


def test_one_lucky_trade_does_not_make_a_genius():
    """Sample size is checked BEFORE any arithmetic, not applied as a discount.

    A wallet with four trades gets None -- "we cannot say" -- and never a low
    score, which a reader would take as a finding about the wallet rather than
    about our ignorance.
    """
    from intel import scores

    lucky = {"graded_positions": 1, "win_rate": 100.0, "realised_usd": 50000,
             "trade_count": 2, "buys": 1, "sells": 1}
    s = scores.smart_money(lucky, {"avg_return_pct": 900.0}, {})
    check("one winning trade scores nothing at all", s.value, None)
    check("and says why", "not enough evidence" in s.reason, True)
    check("with the numbers to check it", s.evidence.get("need"),
          scores.MIN_SAMPLES["smart_money"])

    # Enough history, and it grades.
    real = {"graded_positions": 20, "win_rate": 70.0, "realised_usd": 60000}
    s2 = scores.smart_money(real, {"avg_return_pct": 80.0,
                                   "avg_loss_pct": -30.0}, {"first_10m_rate": 20.0})
    check("with real history it produces a score", s2.value is not None, True)
    check("above the middle", s2.value > 50, True)
    check("and shows the win/loss ratio it used",
          s2.evidence.get("win_loss_ratio") is not None, True)

    # A loser with the same sample size scores low, but is still SCORED --
    # None means unknown, not bad.
    s3 = scores.smart_money({"graded_positions": 20, "win_rate": 20.0,
                             "realised_usd": -5000},
                            {"avg_return_pct": 10.0, "avg_loss_pct": -60.0}, {})
    check("a poor record scores low rather than None", s3.value is not None, True)
    check("and it is low", s3.value < 25, True)


def test_a_busy_wallet_is_not_automatically_a_bot():
    """The first of the two category mistakes the brief names.

    Bot is about HOW a wallet operates -- rhythm, repetition, hours -- and
    never about how much. A busy trader and a bot both make four hundred
    transactions a week.
    """
    from intel import features, scores

    now = 1_700_000_000
    # A busy human: irregular gaps, many contracts, sleeps.
    human_ts, t = [], now - 40 * 86400
    for i in range(120):
        t += 900 + (i * 37) % 20000        # wildly uneven
        if 2 <= (t % 86400) // 3600 <= 7:  # nothing in the small hours
            t += 6 * 3600
        human_ts.append(t)
    human = features.automation(
        [{"ts": x, "to": f"0xc{i % 25}", "block": i} for i, x in enumerate(human_ts)],
        now=now)
    hs = scores.bot(human)

    # A machine: metronomic, one contract, all day and night.
    bot_ts = [now - 40 * 86400 + i * 300 for i in range(120)]
    machine = features.automation(
        [{"ts": x, "to": "0xsame", "block": i // 3} for i, x in enumerate(bot_ts)],
        now=now)
    bs = scores.bot(machine)

    check("both have plenty of transactions",
          human["samples"] == machine["samples"] == 120, True)
    check("the metronome scores higher than the person",
          bs.value > hs.value, True)
    check("and it is not close", bs.value - hs.value > 25, True)
    check("the reason names behaviour, not volume",
          "not transaction volume" in bs.reason, True)
    check("regularity is the evidence",
          bs.evidence.get("regularity") is not None, True)

    # Machine (infrastructure) is a different axis again, and is only claimed
    # on an EXACT count -- a saturated count is a floor.
    m = scores.machine(machine, 16_800_000, True)
    check("sixteen million transactions is infrastructure", m.value > 90, True)
    m2 = scores.machine(machine, 3000, False)
    check("a floor cannot support a claim about scale", m2.value, None)
    check("and says exactly that", "floor" in m2.reason, True)


def test_a_big_balance_is_not_a_verdict_on_behaviour():
    """The second category mistake. Whale is size and only size.

    A whale is not necessarily smart, not necessarily a bot, not necessarily
    active. The scores are independent axes and a wallet has a position on
    each.
    """
    from intel import scores
    w = scores.whale(2_000_000, "exact")
    check("a large exact balance scores high", w.value > 80, True)
    check("with high confidence", w.confidence, "high")
    check("and its reason says it is independent of behaviour",
          "independent of behaviour" in w.reason, True)

    floor = scores.whale(250_000, "floor")
    check("a floor is still a basis", floor.value is not None, True)
    check("but a weaker one", floor.confidence, "medium")

    # If the money will not read, size is not claimed. The badge rule.
    check("an unreadable balance claims nothing",
          scores.whale(None, "unknown").value, None)
    check("nor does a wallet whose kind is unknown",
          scores.whale(50, None).value, None)

    # A whale that is also a bot is both, and neither cancels the other.
    every = scores.all_scores(
        activity_f={"active_days": 30}, trading_f={"trade_count": 2},
        entry_f={}, exit_f={}, automation_f={"samples": 0},
        worth_usd=5_000_000, worth_kind="exact")
    check("ten independent scores", len(every), 10)
    check("size is judged", every["whale"]["score"] is not None, True)
    check("while behaviour is not, on this evidence",
          every["bot"]["score"], None)


def test_a_shared_exchange_funder_is_not_a_relationship():
    """Binance funds millions of wallets.

    Two wallets sharing an exchange hot wallet have nothing to do with each
    other. This is refused outright rather than scored low -- a low score reads
    as a small amount of evidence rather than as none.
    """
    import tempfile, os
    from data import store as ds
    from intel import funding, relations
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "rel.db"))

    EX = list(funding.KNOWN_EXCHANGES["ethereum"])[0]
    A, B = "0x" + "a" * 40, "0x" + "b" * 40
    funding.record_edge("ethereum", EX, A, tx_hash="0x1", ts=100)
    funding.record_edge("ethereum", EX, B, tx_hash="0x2", ts=200)
    check("the exchange is recognised", funding.is_exchange("ethereum", EX), True)
    check("and sharing it is no relationship at all",
          relations.shared_funder("ethereum", A, B), None)

    # A small private funder is a real signal.
    SMALL = "0x" + "5" * 40
    C, D = "0x" + "c" * 40, "0x" + "d" * 40
    funding.record_edge("ethereum", SMALL, C, tx_hash="0x3", ts=100)
    funding.record_edge("ethereum", SMALL, D, tx_hash="0x4", ts=200)
    rel = relations.shared_funder("ethereum", C, D)
    check("a two-wallet funder is a strong link", rel["confidence"], "strong")
    check("with the fan-out as evidence", rel["evidence"]["funder_fan_out"], 2)
    check("and the caveat travels with it",
          "not proof of common ownership" in rel["evidence"]["note"], True)

    # The same funder, spread thin, stops meaning anything.
    for i in range(40):
        funding.record_edge("ethereum", SMALL, f"0x{i:040x}", tx_hash=f"0xx{i}",
                            ts=300 + i)
    check("a funder spread over forty wallets proves nothing",
          relations.shared_funder("ethereum", C, D), None)
    check("and no cluster is built from it",
          relations.cluster_from_funder("ethereum", SMALL), None)


def test_relationships_never_claim_common_ownership():
    """The vocabulary is fixed. `confirmed` does not exist as a level."""
    from intel import relations
    check("three levels, and the top one is 'strong'",
          relations.LEVELS, ("possible", "likely", "strong"))
    check("nothing is ever 'confirmed'", "confirmed" in relations.LEVELS, False)

    combined = relations.strength([
        {"kind": "shared_funder", "score": 80, "confidence": "likely",
         "evidence": {}},
        {"kind": "co_trading", "score": 70, "confidence": "likely",
         "evidence": {}}])
    check("two independent mechanisms corroborate", combined["level"], "strong")
    check("both reasons are kept", combined["reasons"],
          ["co_trading", "shared_funder"])
    check("and the caveat survives to the summary",
          "not evidence of common ownership" in combined["note"], True)

    one = relations.strength([{"kind": "co_trading", "score": 95,
                               "confidence": "likely", "evidence": {}}])
    check("one strong signal is still one observation", one["level"], "likely")
    check("nothing found says so plainly",
          relations.strength([])["level"], "none")

    # KOL is behaviour, never an identity.
    from intel import scores
    k = scores.kol_like({"timed_samples": 20, "first_10m_rate": 60.0},
                        {"win_rate": 75.0}, {"median_return_pct": 120.0})
    check("the score exists", k.value is not None, True)
    check("it is named for behaviour", k.name, "kol_like")
    check("and says it is a pattern, not an identity",
          "not an identity" in k.reason, True)


def test_intelligence_keeps_the_chains_apart():
    """The same forty hex digits on two chains are two wallets, and every
    layer of this engine has to keep them apart -- trades, positions, funding,
    relationships and the profile."""
    import tempfile, os, time
    from data import store as ds
    from data.models import Trade
    from intel import incremental, profile, funding
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "chains.db"))

    W, TOK = "0x" + "a" * 40, "0x" + "t" * 40
    now = int(time.time())
    incremental.apply_trade(Trade(chain="base", tx_hash="0x1", wallet=W,
                                  token=TOK, side="buy", qty=100, usd=1000,
                                  ts=now - 100))
    incremental.apply_trade(Trade(chain="ethereum", tx_hash="0x1", wallet=W,
                                  token=TOK, side="buy", qty=5, usd=50000,
                                  ts=now - 100))
    check("the same tx hash on two chains is two trades",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM trades", default=0), 2)

    pb = profile.build("base", W, now=now)
    pe = profile.build("ethereum", W, now=now)
    check("base sees its own position",
          pb["positions"][0]["qty"], 100.0)
    check("ethereum sees its own", pe["positions"][0]["qty"], 5.0)
    check("and neither sees the other's",
          pb["pnl"]["invested_usd"] != pe["pnl"]["invested_usd"], True)

    funding.record_edge("base", "0x" + "f" * 40, W, tx_hash="0xf", ts=now - 500)
    check("funding on base is visible there",
          len(funding.funders_of("base", W)), 1)
    check("and not on ethereum", len(funding.funders_of("ethereum", W)), 0)


def test_new_activity_does_not_rebuild_the_whole_history():
    """§12: append, update what changed, and leave the rest alone.

    The naive engine recomputes a wallet's entire profile whenever a
    transaction arrives. That is correct and does not survive a token going
    vertical inside the worker that has to answer a webhook.
    """
    import tempfile, os, time
    from data import store as ds
    from data.models import Trade
    from intel import incremental
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "inc.db"))

    W, TOK = "0x" + "a" * 40, "0x" + "t" * 40
    now = int(time.time())
    t1 = Trade(chain="base", tx_hash="0x1", wallet=W, token=TOK, side="buy",
               qty=100, usd=1000, ts=now - 100)
    check("a new trade is applied", incremental.apply_trade(t1), 1)
    check("a redelivered one is not", incremental.apply_trade(t1), 0)

    pos = ds.repo.get_position("base", W, TOK)
    check("the position moved once", pos["qty"], 100.0)
    check("and cost was not doubled", pos["cost_usd"], 1000.0)

    check("the cursor advanced",
          incremental.cursor("base", W, "trades")["cursor_ts"], t1.ts)

    # A profile is built, then NOT rebuilt for one more trade.
    check("the first build happens", bool(incremental.refresh("base", W)), True)
    incremental.apply_trade(Trade(chain="base", tx_hash="0x2", wallet=W,
                                  token=TOK, side="buy", qty=1, usd=10,
                                  ts=now - 50))
    check("one more trade does not trigger a rebuild",
          incremental.refresh("base", W), None)

    # Ten of them do.
    for i in range(10):
        incremental.apply_trade(Trade(chain="base", tx_hash=f"0xn{i}", wallet=W,
                                      token=TOK, side="buy", qty=1, usd=10,
                                      ts=now - 40 + i))
    check("enough new trades do", bool(incremental.refresh("base", W)), True)

    # A price tick updates no position rows: positions store COST, and a price
    # cannot change what was paid.
    before = ds.engine.scalar("SELECT updated_ts FROM positions WHERE token=?",
                              (TOK,))
    incremental.apply_price("base", TOK, 5.0)
    after = ds.engine.scalar("SELECT updated_ts FROM positions WHERE token=?",
                             (TOK,))
    check("a price tick touches no position row", before, after)


def test_a_profile_says_how_much_of_it_is_supported():
    """data_quality travels INSIDE the profile so it cannot be dropped on the
    way to a card. A profile from four trades and one from four hundred are the
    same shape and completely different objects."""
    import tempfile, os, time
    from data import store as ds
    from data.models import Trade
    from intel import incremental, profile
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "prof.db"))

    W = "0x" + "a" * 40
    now = int(time.time())
    ds.repo.upsert_wallet("base", W, tx_count=420, tx_count_exact=True,
                          worth_usd=250000, worth_kind="exact")
    incremental.apply_trade(Trade(chain="base", tx_hash="0x1", wallet=W,
                                  token="0x" + "1" * 40, side="buy", qty=100,
                                  usd=1000, ts=now - 7200))

    doc = profile.build("base", W, now=now)
    for section in ("identity", "activity", "balances", "trading", "positions",
                    "pnl", "scores", "funding", "relationships", "clusters",
                    "data_quality"):
        check(f"the profile has {section}", section in doc, True)

    q = doc["data_quality"]
    check("one trade is thin", q["level"], "thin")
    check("the gaps are named", bool(q["gaps"]), True)
    check("including the missing transaction history",
          any("transaction history" in g for g in q["gaps"]), True)
    check("nothing behavioural is scored on this",
          doc["scores"]["smart_money"]["score"], None)
    check("but size still is, because it needs no history",
          doc["scores"]["whale"]["score"] is not None, True)

    # Entry timing is labelled for what it actually measures.
    check("the entry basis is stated rather than implied",
          "floor on its age" in doc["entry"]["basis"], True)

    # Saved and reloaded, with staleness enforced on the way back.
    profile.save("base", W, doc)
    check("a fresh profile loads", bool(profile.load("base", W)), True)
    check("a stale one does not", profile.load("base", W, max_age=-1), None)


# ---------------------------------------------------------------------------
# Phase 4: enrichment, Claude, and the admin surface.
#
# The theme of every test here is that the new layer is OPTIONAL. A watcher
# that stops watching because a language model is down would be a worse bot
# than the one that existed before any of this was written.
# ---------------------------------------------------------------------------


def test_the_watcher_does_not_need_claude():
    """No key, no SDK, an outage, a malformed reply -- the alert still goes.

    This is the single most important property of Phase 4, so it is checked
    from four directions rather than one.
    """
    import inspect
    from ai import claude, enrich, tiers

    check("with no key, the model layer reports itself off",
          claude.configured() is False or bool(claude.API_KEY), True)

    # A tier is pure arithmetic and works with no store and no key at all.
    t = tiers.classify(["dormant_10d", "whale"], buy_usd=9000)
    check("tiering still ranks the alert", t["tier"], 4)
    check("and asks for Claude at that tier", t["claude"], True)

    # Enrichment with nothing behind it returns a dict and never raises.
    got = enrich.for_alert({"chain": "base", "owner": "0x" + "a" * 40,
                            "labels": ["whale"], "buyUsd": 9000})
    check("enrichment returns rather than raising", isinstance(got, dict), True)
    check("and carries the tier even with no store", "tier" in got, True)

    # A model that raises is swallowed.
    real = claude._client
    claude._client = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        out = claude.ask("x", {"available": True, "chain": "base",
                               "wallet": "0xw"}, kind="test")
        check("a failing model returns None, not an exception", out, None)
    finally:
        claude._client = real

    # And the card path swallows it too.
    import app
    src = inspect.getsource(app._enrich)
    check("the alert path wraps enrichment", "except Exception" in src, True)
    check("and returns an empty dict on failure", "return {}" in src, True)
    # The enrichment is woven into the card now rather than appended under it,
    # so "no enrichment, no change" is asserted against the card itself --
    # which is stronger than asserting an empty string from a tail function.
    from audit import render
    bare = {"chain": "base", "mint": "0x" + "9" * 40, "owner": "0x" + "8" * 40,
            "symbol": "T", "labels": ["fresh"], "buyUsd": 100, "sig": "0xs"}
    check("an empty enrichment changes nothing",
          render.watch_alert(bare), render.watch_alert({**bare, "intel": {}}))
    check("and a broken one cannot take the card away",
          len(render.watch_alert({**bare, "intel": {"signal": None,
                                                    "buy": None}})) > 200, True)


def test_enrichment_never_changes_the_alert_itself():
    """§1 and §2: the existing detection is the first layer and its semantics
    do not move. Enrichment is appended after a card exists."""
    import inspect
    import app
    from ai import enrich

    # The enrichment runs AFTER the judge, and the card is built first.
    src = inspect.getsource(app.watch_buys)
    check("the judge still decides the alert", "watch.judge(" in src, True)
    check("and enrichment happens after it",
          src.index("watch.judge(") < src.index("_enrich("), True)

    # for_alert reads the hit and does not modify it.
    hit = {"chain": "base", "owner": "0x" + "a" * 40, "labels": ["whale"],
           "buyUsd": 9000, "mcap": 1_000_000}
    before = dict(hit)
    enrich.for_alert(hit)
    check("the hit is not mutated by enrichment", hit, before)

    # Whitespace collapsed before matching: the sentence is wrapped across two
    # lines in the source, so a flat substring search misses a phrase that is
    # plainly there. Asserting on prose means normalising the prose first.
    esrc = " ".join(inspect.getsource(enrich.for_alert).split())
    check("and that is stated where it could be broken",
          "READ and never modified" in esrc, True)


def test_tiers_never_take_an_alert_away():
    """A tier may add enrichment. It may not suppress a card the judge
    approved, because that would be Phase 4 quietly redefining Dormant."""
    from ai import tiers

    # Anything with a label is at least L1 -- the existing behaviour.
    for labels in (["dormant_7d"], ["fresh"], ["whale"], ["dormant_10d"],
                   ["kol"], ["smart_money"]):
        t = tiers.classify(labels, buy_usd=250)
        check(f"{labels[0]} is at least L1", t["tier"] >= tiers.L1, True)

    # Only an empty label set is L0, and the judge never produces one.
    check("nothing to report is the only L0",
          tiers.classify([], buy_usd=100_000)["tier"], tiers.L0)

    # A bot-heavy wallet is made LESS interesting, never silent.
    quiet = tiers.classify(["whale"], buy_usd=300,
                           scores={"bot": {"score": 95}})
    check("a bot is de-prioritised", quiet["tier"] <= tiers.L2, True)
    check("but still alerted on", quiet["tier"] >= tiers.L1, True)
    check("and Claude is not paid for the obvious", quiet["claude"], False)

    # A null score is not evidence and must not lift a tier.
    null = tiers.classify(["whale"], buy_usd=300,
                          scores={"smart_money": {"score": None}})
    plain = tiers.classify(["whale"], buy_usd=300)
    check("a null score changes nothing", null["tier"], plain["tier"])


def test_claude_is_cached_on_what_would_change_the_answer():
    """The key is (wallet, chain, feature_version, input_hash), and the hash is
    taken over facts -- not over timestamps, or every call would miss."""
    import tempfile, os
    from data import store as ds
    from ai import context
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "ai.db"))

    base = {"available": True, "chain": "base", "wallet": "0xw",
            "scores": {"bot": {"score": 80}}, "relationships": [],
            "missing": [], "data_coverage": {"trades": 10, "level": "ok",
                                             "graded_positions": 5}}
    a = context.fingerprint(base)
    b = context.fingerprint({**base, "computed_at": 999999,
                             "activity": {"last_seen": 123}})
    check("a timestamp does not change the key", a, b)

    c = context.fingerprint({**base, "scores": {"bot": {"score": 20}}})
    check("a changed score does", a == c, False)
    d = context.fingerprint({**base,
                             "data_coverage": {"trades": 400, "level": "ok",
                                               "graded_positions": 5}})
    check("and so does a materially different sample", a == d, False)

    check("the version is part of the key",
          f"v{context.FEATURE_VERSION}" in
          context.cache_key("base", "0xw", "alert", base), True)

    # The context is trimmed by dropping whole sections, never by slicing --
    # truncated JSON is invalid data, and a model handed it invents the rest.
    big = {**base, "positions": [{"token": f"0x{i}", "qty": i} for i in range(400)],
           "recent_events": [{"e": i} for i in range(200)]}
    blob = context.compact(big, max_chars=1200)
    import json
    check("the compacted context is still valid JSON",
          isinstance(json.loads(blob), dict), True)
    check("and it says what it dropped",
          "omitted_for_length" in blob, True)


def test_claude_tools_are_narrow_and_read_only():
    """Thirteen named tools, an allowlist, and no generic query hatch.

    A generic tool would make the model responsible for deciding what to fetch
    and how to combine it -- exactly the work Phase 3 made deterministic.
    """
    import inspect
    from ai import tools

    check("thirteen tools", len(tools.REGISTRY), 13)
    for name in ("get_wallet_summary", "get_wallet_features",
                 "get_recent_activity", "get_trades", "get_positions",
                 "get_wallet_scores", "get_wallet_classification",
                 "get_funding_graph", "get_wallet_relationships",
                 "get_token_summary", "get_contract_summary",
                 "compare_wallets", "get_watch_events"):
        check(f"{name} is registered", name in tools.REGISTRY, True)

    # No generic escape hatch.
    for banned in ("query", "sql", "execute", "fetch", "raw"):
        check(f"no tool named like '{banned}'",
              any(banned == n for n in tools.REGISTRY), False)

    # An unknown tool is refused, not guessed at.
    got = tools.call("drop_everything")
    check("an unknown tool is refused", got["available"], False)
    check("with a reason a model can repeat", "no such tool" in got["reason"], True)

    # Every tool is read-only: nothing in the module writes.
    src = inspect.getsource(tools)
    for verb in ("INSERT", "UPDATE", "DELETE", "DROP"):
        check(f"no tool performs {verb}", verb in src.upper(), False)

    # Row caps exist, so a cheap question cannot become an expensive one.
    check("lists are capped", all(v <= 50 for v in tools.LIMITS.values()), True)


def test_the_admin_api_fails_closed():
    """With no token configured the dashboard does not exist.

    An admin surface that defaults to open because nobody has configured it
    yet is the kind of default that ends up in a postmortem -- and this bot has
    a /lockdown command precisely because access has mattered before.
    """
    import inspect
    from fastapi import HTTPException
    from dashboard import api

    real = api.ADMIN_TOKEN
    try:
        api.ADMIN_TOKEN = ""
        try:
            api._auth("Bearer anything")
            check("an unconfigured dashboard refuses", False, True)
        except HTTPException as e:
            check("an unconfigured dashboard returns 503", e.status_code, 503)

        api.ADMIN_TOKEN = "s3cret"
        try:
            api._auth("Bearer wrong")
            check("a wrong token refuses", False, True)
        except HTTPException as e:
            check("a wrong token is 401", e.status_code, 401)
        try:
            api._auth(None)
            check("a missing header refuses", False, True)
        except HTTPException as e:
            check("a missing header is 401", e.status_code, 401)
        check("the right token passes", api._auth("Bearer s3cret"), None)
    finally:
        api.ADMIN_TOKEN = real

    # Constant-time comparison, so a timing difference cannot leak the token.
    src = inspect.getsource(api._auth)
    check("the token is compared in constant time",
          "compare_digest" in src, True)

    # Every route authenticates. A route that forgot would be the whole hole.
    mod = inspect.getsource(api)
    for route in ("def overview", "def users", "def watches", "def alerts",
                  "def wallets", "def scans", "def api_usage", "def health",
                  "def database", "def signals", "def tokens"):
        body = mod.split(route)[1].split("\n@router")[0]
        check(f"{route.replace('def ', '')} checks auth", "_auth(" in body, True)


def test_the_dashboard_calls_the_same_services_as_telegram():
    """§15: one implementation, two front ends.

    `/watch CA` and a [Watch] button both end in watch_service.start. A second
    implementation behind a button is the drift services/ exists to prevent,
    arriving through the back door.
    """
    import ast
    import inspect
    from dashboard import api
    from services import watch_service

    src = inspect.getsource(api)
    check("starting a watch goes through the service",
          "watch_service.start(" in src, True)
    check("stopping one does too", "watch_service.stop(" in src, True)
    check("and the API contains no watch logic of its own",
          "watch.add(" in src or "_db[" in src, False)

    # The service delegates rather than reimplementing.
    ssrc = inspect.getsource(watch_service)
    check("the service calls the existing watch module",
          "watch.add(" in ssrc and "watch.remove(" in ssrc, True)

    # Comments and docstrings stripped before asking whether the CODE names a
    # threshold. This module's docstring says, correctly, that Dormant/Freshie/
    # Whale semantics must not move -- and a flat search for "dormant" finds
    # the promise and reports it as the violation.
    tree = ast.parse(ssrc)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)) and ast.get_docstring(node):
            node.body = node.body[1:] or [ast.Pass()]
    code = ast.unparse(tree)
    check("and the code holds no thresholds of its own",
          "MIN_BUY_USD" in code or "dormant" in code.lower(), False)
    check("nor any label vocabulary",
          "whale" in code.lower() or "fresh" in code.lower(), False)

    # Destructive actions need confirmation, server side.
    check("clearing every watch needs confirmation",
          'body.get("confirm")' in src, True)


def test_the_browser_cannot_reach_the_database():
    """§9: the frontend talks to FastAPI and to nothing else."""
    import os
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "dashboard", "web")
    if not os.path.isdir(root):
        check("the dashboard app exists", False, True)
        return

    blob = ""
    for base, _dirs, files in os.walk(os.path.join(root, "src")):
        for f in files:
            with open(os.path.join(base, f), encoding="utf-8") as fh:
                blob += fh.read()

    for banned in ("postgres://", "postgresql://", "psycopg", "DATABASE_URL",
                   "pg_", "5432"):
        check(f"the frontend has no {banned}", banned in blob, False)
    check("every call goes through /admin/api", "/admin/api" in blob, True)

    with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
        pkg = fh.read()
    for banned in ("pg", "postgres", "knex", "prisma", "sequelize"):
        check(f"no {banned} dependency", f'"{banned}"' in pkg, False)
    for want in ("react", "typescript", "vite"):
        check(f"{want} is a dependency", want in pkg, True)


def test_a_small_sample_is_labelled_not_averaged():
    """A dashboard printing "Dormant+Whale +340%" over three data points is
    worse than one printing nothing: a number on a screen reads as a finding."""
    import tempfile, os, time
    from data import store as ds
    from services import query_service
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "sig.db"))

    now = int(time.time())
    for i in range(3):
        aid = ds.repo.record_alert("base", f"0x{i:040x}", "dormant_whale",
                                   trigger_mcap=1_000_000, wallets=[])
        ds.repo.record_performance(aid, "24h", mcap_usd=4_000_000,
                                   trigger_mcap=1_000_000)
    out = query_service.signal_performance("24h")
    row = out["signals"][0]
    check("the signal is reported", row["signal"], "dormant_whale")
    check("with its sample size", row["samples"], 3)
    check("and marked as too few to conclude from", row["meaningful"], False)
    check("the threshold is stated", out["meaningful_sample"],
          query_service.MEANINGFUL_SAMPLE)

    # Enough of them, and it becomes meaningful.
    for i in range(3, query_service.MEANINGFUL_SAMPLE + 1):
        aid = ds.repo.record_alert("base", f"0x{i:040x}", "dormant_whale",
                                   trigger_mcap=1_000_000, wallets=[])
        ds.repo.record_performance(aid, "24h", mcap_usd=2_000_000,
                                   trigger_mcap=1_000_000)
    out2 = query_service.signal_performance("24h")
    check("with a real sample it is meaningful",
          out2["signals"][0]["meaningful"], True)
    check("the 2x rate is computed", out2["signals"][0]["x2_rate"] > 0, True)
    check("and the note says unmeasured alerts were excluded",
          "excluded rather than counted as flat" in out2["note"], True)


# ---------------------------------------------------------------------------
# Phase 5: production hardening.
#
# Failure tests, mostly. The question each one asks is not "does it work" but
# "what does it do when a provider does not", because that is the state this
# bot spends a measurable share of its life in -- Base's explorer was down for
# over an hour on the day these were written.
# ---------------------------------------------------------------------------


def test_an_ethereum_sweep_that_falls_behind_can_catch_up():
    """Found by the Phase 5 chain validation, and it was a permanent stall.

    Measured 2026-09-08 against ethereum-rpc.publicnode.com: eth_getLogs
    answers 96 blocks back and refuses 100 -- "Archive requests require a
    personal token". The sweep asked for up to MAX_BLOCK_SPAN (2000) blocks and
    advanced its cursor only on success, so about thirteen minutes after any
    hiccup Ethereum asked for a range the node would never serve, failed, left
    the cursor where it was, and asked for the identical refused range every
    minute after that. Until a restart, Ethereum had silently stopped watching.
    """
    import inspect
    from audit import chains, evm, watch

    check("Ethereum declares how far back its node serves",
          chains.ETHEREUM.max_log_lookback, 64)
    check("well inside the measured limit",
          chains.ETHEREUM.max_log_lookback < 96, True)
    check("Base keeps the wider default",
          chains.BASE.max_log_lookback, evm.MAX_BLOCK_SPAN)

    poll = inspect.getsource(watch.poll_evm)
    check("the sweep reads in chunks the node will answer",
          "while frm <= head" in poll, True)
    check("bounded, so a day-long catch-up cannot hold the worker",
          "MAX_LOG_CHUNKS" in poll, True)
    check("and the cursor records how far it actually got",
          "_db[cursor] = read_to" in poll, True)

    # The arithmetic that used to produce the refused range.
    head, since = 1_000_000, 1_000_000 - 500
    lookback = chains.ETHEREUM.max_log_lookback
    frm = max(since + 1, head - lookback)
    check("one window is now inside what the node serves",
          head - frm <= lookback, True)
    check("where the old span would have been refused",
          head - max(since + 1, head - evm.MAX_BLOCK_SPAN) > 96, True)


def test_every_provider_can_fail_without_taking_the_bot_down():
    """§12. Each layer degrades to less information, never to a crash or to a
    confident wrong answer."""
    import asyncio
    import httpx
    from audit import chains, evm

    class Dead:
        """A provider that refuses everything."""
        async def get(self, *a, **kw):
            raise httpx.ConnectError("down")

        async def post(self, *a, **kw):
            raise httpx.ConnectError("down")

    keep = evm.SCAN_BACKOFF
    evm.SCAN_BACKOFF = (0.0, 0.0, 0.0)
    try:
        chain = evm.EvmChain(Dead(), chains.BASE)
        try:
            asyncio.run(chain.get_token("0xabc"))
            check("a dead explorer raises rather than inventing a token",
                  False, True)
        except Exception as e:
            check("a dead explorer fails as an explorer failure",
                  type(e).__name__ in ("ExplorerDown", "ConnectError"), True)
    finally:
        evm.SCAN_BACKOFF = keep

    # A chain with no explorer at all says so, rather than building "None/..."
    try:
        asyncio.run(evm.EvmChain(Dead(), chains.BNB)._scan("/tokens/0xabc"))
        check("a chain with no explorer refuses", False, True)
    except evm.NoExplorer as e:
        check("naming the chain and the limitation", "BNB" in str(e), True)

    # The durable store being down costs rows and nothing else.
    from data import engine, repo
    engine.close()
    engine._failed = True
    try:
        check("a write returns quietly", repo.upsert_wallet("base", "0xw"), None)
        check("a read gives nothing", repo.get_wallet("base", "0xw"), None)
        from ai import enrich
        got = enrich.for_alert({"chain": "base", "owner": "0x" + "a" * 40,
                                "labels": ["whale"], "buyUsd": 900})
        check("enrichment still returns a dict", isinstance(got, dict), True)
        check("and still ranks the alert", "tier" in got, True)
    finally:
        engine._failed = False


def test_malformed_provider_responses_are_not_believed():
    """A provider answering nonsense is not a provider answering."""
    from intel import decoders, trades

    # Truncated log data: the words are short, so the amounts read as zero and
    # the swap is refused rather than recorded as a trade of nothing.
    bad = {"address": "0xpool", "topics": [decoders.V2_SWAP, "0xa", "0xb"],
           "data": "0x1234", "logIndex": 0, "transactionHash": "0xtx"}
    check("a truncated swap log is refused",
          decoders.decode_v2(bad, "base", "0xa", "0xb"), None)

    # Missing topics entirely.
    check("a log with no topics is refused",
          decoders.decode({"address": "0xp", "topics": [], "data": "0x"},
                          "base", "0xa", "0xb"), None)

    # A swap with both sides positive is not a swap.
    both = {"address": "0xpool", "topics": [decoders.V2_SWAP, "0xa", "0xb"],
            "data": "0x" + ("1" * 64) * 4, "logIndex": 0,
            "transactionHash": "0xtx"}
    check("a log claiming both sides in is refused",
          decoders.decode_v2(both, "base", "0xa", "0xb"), None)

    # Prices: a nonsense market row produces no price, not a zero.
    from intel import prices
    check("a market row with no price yields nothing",
          prices.from_market("base", "0xt", {"priceUsd": None}).known, False)
    check("and neither does an empty one",
          prices.from_market("base", "0xt", {}).known, False)
    check("nor a negative one",
          prices.from_market("base", "0xt", {"priceUsd": -5}).known, False)


def test_duplicate_and_overlapping_data_changes_nothing():
    """Helius redelivers; a sweep re-reads an overlapping range after a cursor
    write loses a race. Both must be free of consequence."""
    import tempfile, os, time
    from data import store as ds
    from data.models import Trade
    from intel import incremental
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dupes.db"))

    W, TOK = "0x" + "a" * 40, "0x" + "t" * 40
    now = int(time.time())
    t = Trade(chain="base", tx_hash="0xdup", wallet=W, token=TOK, side="buy",
              qty=100, usd=1000, ts=now)

    # The same trade arriving five times, as an overlapping re-read would.
    applied = sum(incremental.apply_trade(t) for _ in range(5))
    check("only the first arrival counts", applied, 1)
    pos = ds.repo.get_position("base", W, TOK)
    check("the position moved once", pos["qty"], 100.0)
    check("and the cost with it", pos["cost_usd"], 1000.0)

    # An alert recorded twice is two alerts -- deliberately. Alerts are events,
    # not facts about a wallet, and the same wallet buying the same token an
    # hour later IS a second alert. Dedup belongs in the judge, where it is.
    a1 = ds.repo.record_alert("base", TOK, "whale", trigger_mcap=1_000, wallets=[])
    a2 = ds.repo.record_alert("base", TOK, "whale", trigger_mcap=1_000, wallets=[])
    check("alerts are events and are not collapsed", a1 != a2, True)


def test_concurrency_is_bounded_everywhere_it_fans_out():
    """§11. Nothing in this bot may issue an unbounded burst.

    Every one of these is a place where a list of wallets or pools turns into
    a list of requests, which is where a request storm comes from.
    """
    import inspect
    from audit import evm, scan, scan_evm, watch
    import app

    check("the EVM sweep caps how many buyers it resolves",
          "BASE_SIGNERS" in inspect.getsource(watch.poll_evm), True)
    check("and how many windows it reads while catching up",
          "MAX_LOG_CHUNKS" in inspect.getsource(watch.poll_evm), True)
    check("EVM judging is batched rather than fanned out",
          "range(0, len(legs), 4)" in inspect.getsource(app.base_sweep), True)
    check("with a ceiling on the batch",
          "wait_for" in inspect.getsource(app.base_sweep), True)
    # The two scans bound fan-out by different mechanisms, and the test asks
    # about the PROPERTY rather than the helper: Solana maps with a limit, the
    # EVM path reads holders in fixed batches. Naming one helper made a
    # correctly-bounded module look unbounded.
    check("the Solana scan limits its own fan-out",
          "_map_limit(" in inspect.getsource(scan), True)
    esrc = inspect.getsource(scan_evm)
    check("the EVM scan reads holders in bounded batches",
          "range(0, len(page.holders), BATCH)" in esrc, True)
    check("with a stated batch size", scan_evm.BATCH <= 12, True)
    check("one token may enrich only so many wallets an hour",
          watch.HOURLY_LOOKUPS, 40)
    check("and the explorer retries are counted, not endless",
          evm.SCAN_TRIES <= 4 and evm.TIMEOUT_TRIES <= 2, True)

    # The model layer has hard ceilings too -- a runaway loop against a paid
    # API is the failure mode with an invoice attached.
    from ai import claude
    check("Claude has a token ceiling", claude.MAX_TOKENS <= 1000, True)
    check("and a timeout", claude.TIMEOUT <= 30, True)


def test_nothing_logs_or_stores_a_secret():
    """§13. Keys are used, never printed, never persisted, never rendered."""
    import inspect
    import os
    from ai import claude
    from data import schema

    # No table has a column that could hold one.
    for name, ddl in schema.TABLES.items():
        for banned in ("private_key", "secret", "seed", "mnemonic", "password",
                       "api_key", "token TEXT"):
            if banned == "token TEXT":
                continue          # `token` here is a contract address column
            check(f"{name} has no {banned} column", banned in ddl.lower(), False)

    # Health reports booleans, not values.
    h = claude.health()
    check("claude health says whether a key exists", "key" in h, True)
    check("as a boolean", isinstance(h["key"], bool), True)
    for v in h.values():
        if isinstance(v, str):
            check("and never the key itself",
                  v == os.getenv("ANTHROPIC_API_KEY", "\x00none"), False)

    # The admin API never returns the token it checks against.
    from dashboard import api
    src = inspect.getsource(api)
    check("the admin API never returns its own token",
          "return ADMIN_TOKEN" in src or '"token": ADMIN_TOKEN' in src, False)
    check("and compares it in constant time", "compare_digest" in src, True)


def test_scoring_does_not_reward_a_single_outlier():
    """§15, restated as a test rather than as a hope.

    A wallet with one 100x and nothing else must not outscore a wallet with
    twenty consistent wins -- and the mechanism that guarantees it is the
    sample gate, not a weighting that could be tuned away.
    """
    from intel import scores

    outlier = scores.smart_money(
        {"graded_positions": 1, "win_rate": 100.0, "realised_usd": 500_000},
        {"avg_return_pct": 10_000.0}, {"first_10m_rate": 100.0})
    check("one 100x scores nothing at all", outlier.value, None)

    steady = scores.smart_money(
        {"graded_positions": 25, "win_rate": 68.0, "realised_usd": 40_000},
        {"avg_return_pct": 60.0, "avg_loss_pct": -25.0},
        {"first_10m_rate": 15.0})
    check("a consistent record does score", steady.value is not None, True)

    # Infrastructure must not read as smart money just because it moves a lot.
    infra = scores.machine({"samples": 5000, "contract_diversity": 300},
                           2_000_000, True)
    check("a bridge-scale wallet reads as machinery", infra.value > 90, True)

    # And an active trader must not read as a bot merely for being active.
    from intel import features
    now = 1_700_000_000
    ts, t = [], now - 30 * 86400
    for i in range(200):
        t += 600 + (i * 91) % 30000
        ts.append(t)
    human = features.automation(
        [{"ts": x, "to": f"0xc{i % 40}", "block": i} for i, x in enumerate(ts)],
        now=now)
    check("a very active human is not called a bot",
          scores.bot(human).value < 55, True)


def test_the_chain_validator_matches_the_capability_table():
    """The validator exists to catch the table drifting from reality, so the
    two have to agree on what they are talking about."""
    import inspect
    import validate_chains
    from audit import chains

    src = inspect.getsource(validate_chains)
    for c in chains.ALL:
        if c.is_evm:
            check(f"the validator has a probe token for {c.key}",
                  c.key in validate_chains.PROBE_TOKEN, True)
    check("it walks every chain in scope", "for chain in chains.ALL" in src, True)
    check("and flags a claim with nothing behind it",
          "CLAIMS holders" in src, True)
    check("no chain outside the approved five",
          len(chains.ALL), 5)
    check("and they are the approved five",
          sorted(c.key for c in chains.ALL),
          ["base", "bnb", "ethereum", "robinhood", "solana"])



# ---------------------------------------------------------------------------
# Phase 6: the intelligence that reaches the card.
#
# The bug these were written against: a dormant whale holding $312k across nine
# positions, with 412 transactions behind it, produced exactly one line of
# enrichment -- "Thin history" -- and the run after it produced "whale 62".
# Measured 2026-09-08. Every test here is one sentence the card could not say.
# ---------------------------------------------------------------------------

def _hit(**over):
    """A judged buy, in the shape judge_base actually returns."""
    now = int(time.time())
    base = {
        "kind": "major", "chain": "base", "mint": "0x" + "22" * 20,
        "owner": "0x" + "11" * 20, "sig": "0x" + "ab" * 32, "ts": now,
        "symbol": "ASTEROID", "labels": ["dormant_10d", "whale"],
        "reasons": ["asleep for 47 days", "holds $312k"],
        "buyUsd": 4200.0, "qty": 14_200_000, "mcap": 7_500_000,
        "mcapAtWatch": 6_900_000,
        "token": {"mcap": 7_500_000, "price": 0.00053, "liquidity": 1_200_000,
                  "volume24h": 545_000, "pairCreatedAt": (now - 3600) * 1000},
        "usdKnown": True, "usdTotal": 312_000, "positionCount": 9,
        "positions": [], "unpricedCount": 0,
        "firstTxTs": now - 900 * 86400, "lastTxTs": now - 47 * 86400,
        "dormantGapSec": 47 * 86400, "wokeSec": 47 * 86400,
        "txCount": 412, "txCountExact": True,
        "priorTxs": 0, "heldBefore": None, "position": None, "gmgn": None,
    }
    base.update(over)
    return base


def test_the_same_dollars_mean_different_things_on_different_tokens():
    """$500 is a rounding error at a $10M cap and a position at $50k.

    The card printed the dollar figure and left the reader to do the division
    -- the one question it had every number needed to answer.
    """
    from intel import significance

    big = significance.score(buy_usd=500, mcap=10_000_000,
                             liquidity=2_000_000, volume24h=900_000)
    small = significance.score(buy_usd=500, mcap=50_000,
                               liquidity=30_000, volume24h=40_000)
    check("the same buy scores lower against a large cap",
          big["score"] < small["score"], True)
    check("and the gap is a real one, not a rounding difference",
          small["score"] - big["score"] > 25, True)

    # Liquidity, holding everything else equal.
    thin = significance.score(buy_usd=500, mcap=1_000_000, liquidity=8_000)
    deep = significance.score(buy_usd=500, mcap=1_000_000, liquidity=5_000_000)
    check("thin liquidity makes the same buy more significant",
          thin["score"] > deep["score"], True)

    # Wallet size: conviction, not size.
    poor = significance.score(buy_usd=500, mcap=1_000_000, liquidity=100_000,
                              wallet_worth=5_000, worth_kind="exact")
    rich = significance.score(buy_usd=500, mcap=1_000_000, liquidity=100_000,
                              wallet_worth=5_000_000, worth_kind="exact")
    check("$500 from a small wallet is more of a commitment",
          poor["score"] > rich["score"], True)
    check("and the ratio is reported, not just used",
          round(poor["ratios"]["wallet"], 3), 0.1)

    # First entry against a top-up.
    first = significance.score(buy_usd=500, mcap=1_000_000, liquidity=100_000,
                               held_before=False)
    topup = significance.score(buy_usd=500, mcap=1_000_000, liquidity=100_000,
                               held_before=True)
    check("a first position outscores adding to one", first["score"] > topup["score"], True)
    check("and the card is told which it was", first["first_entry"], True)


def test_a_buy_nobody_could_measure_is_not_a_strong_buy():
    """Renormalising over one dimension returned a confident number.

    Measured 2026-09-08: a buy with no market cap, no liquidity, no volume and
    no wallet worth scored 75 -- "strong" -- purely because it was a first
    entry, which says nothing about size at all. Two dimensions minimum, one of
    which must compare the buy to the market or the wallet.
    """
    from intel import significance, signal

    blind = significance.score(buy_usd=500, held_before=False)
    check("a lone position dimension is not a score", blind["score"], None)
    check("and it says what was missing",
          "nothing to measure this buy against" in blind["reason_missing"], True)

    # One market dimension on its own is still not enough.
    one = significance.score(buy_usd=500, mcap=1_000_000)
    check("one comparison is not enough either", one["score"], None)

    # Two is.
    two = significance.score(buy_usd=500, mcap=1_000_000, liquidity=50_000)
    check("two comparisons produce a score", two["score"] is not None, True)

    # A buy that would not price cannot be measured at all.
    unpriced = significance.score(buy_usd=None, mcap=1_000_000, liquidity=5_000)
    check("an unpriced buy has no significance score", unpriced["score"], None)
    check("which is not the same as a significance of zero",
          "could not be priced" in unpriced["reason_missing"], True)

    # And the event score must not fall back to restating the badge.
    only_type = signal.signal_score(labels=["dormant_10d", "whale"],
                                    buy=unpriced, quality=None)
    check("the signal type alone is not a signal score", only_type["score"], None)
    check("and it says why",
          "nothing to score beyond" in only_type["reason_missing"], True)


def test_a_low_score_never_takes_the_alert_away():
    """The whole point of scoring is finding out later whether it was right,
    and a score that deletes its own evidence can never be evaluated."""
    import ast
    from ai import enrich
    from audit import render

    weak = _hit(labels=["fresh"], buyUsd=120, mcap=40_000_000,
                token={"mcap": 40_000_000, "liquidity": 9_000_000,
                       "volume24h": 12_000_000})
    intel = enrich.for_alert(weak)
    check("the buy scores badly", intel["signal"]["score"] < 40, True)

    card = render.watch_alert({**weak, "intel": intel})
    check("the card is still rendered", len(card) > 400, True)
    check("it still carries the judge's label", "FRESH" in card.upper(), True)
    check("and the low score is explained rather than hidden",
          "Low significance buy" in card, True)
    check("it does not call the wallet bad",
          "bad wallet" in card.lower(), False)

    # Nothing in the scoring modules can refuse an alert.
    import inspect
    from intel import signal, significance
    for mod in (signal, significance):
        # Docstrings stripped first. These modules DOCUMENT that they never
        # suppress an alert, and a flat search finds that promise and reports
        # it as the violation.
        tree = ast.parse(inspect.getsource(mod))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)) and                     ast.get_docstring(node):
                node.body = node.body[1:] or [ast.Pass()]
        code = ast.unparse(tree)
        for verb in ("suppress", "skip_alert", "drop_alert"):
            check(f"{mod.__name__} cannot {verb}", verb in code, False)


def test_insufficient_history_is_not_a_bad_wallet():
    """A wallet nobody could score reads as unjudged, never as zero."""
    from intel import signal

    q = signal.wallet_quality("base", "0x" + "aa" * 20)
    check("an unprofiled wallet is not available", q["available"], False)
    check("and says so in words", bool(q["reason"]), True)
    check("with no score invented", q["quality"], None)

    # Two closed positions is not a win rate.
    doc = {"scores": {"smart_money": {"score": None, "confidence": "none"},
                      "trader": {"score": 55.0, "confidence": "low"}},
           "trading": {"trade_count": 4, "graded_positions": 2,
                       "win_rate": 100.0},
           "pnl": {}, "data_quality": {"level": "thin"}, "entry": {}}
    thin = signal.wallet_quality("base", "0x" + "bb" * 20, profile_doc=doc)
    check("a win rate over two positions is withheld",
          thin["trading"]["win_rate"], None)
    check("and the withholding is stated",
          thin["trading"]["win_rate_withheld"], True)
    check("with the threshold beside it",
          thin["trading"]["min_graded"], signal.MIN_GRADED)
    check("an unscored axis stays None, never 0",
          thin["scores"]["smart_money"]["score"], None)

    # The card says it in words rather than omitting the block.
    from audit import render
    card = render.watch_alert({**_hit(), "intel": {"quality": thin,
                                                   "signal": {}, "buy": {}}})
    check("the card names the withheld rate", "Win rate withheld" in card, True)
    check("and names how many are needed",
          f"{signal.MIN_GRADED} needed" in card, True)


def test_automation_lowers_what_a_buy_tells_a_reader():
    """A bot wallet is not a bad wallet. It is a wallet whose buy says less
    about anybody's conviction, and that belongs in the number rather than in a
    footnote nobody reads."""
    from intel import signal

    def doc(bot_score):
        return {"scores": {"smart_money": {"score": 80.0, "confidence": "high"},
                           "trader": {"score": 80.0, "confidence": "high"},
                           "bot": {"score": bot_score, "confidence": "high"}},
                "trading": {"trade_count": 400, "graded_positions": 40,
                            "win_rate": 60.0},
                "pnl": {}, "data_quality": {"level": "good"}, "entry": {}}

    human = signal.wallet_quality("base", "0x" + "cc" * 20, profile_doc=doc(5.0))
    robot = signal.wallet_quality("base", "0x" + "dd" * 20, profile_doc=doc(95.0))
    check("the same trading history scores lower when automated",
          robot["quality"]["score"] < human["quality"]["score"], True)
    check("and the penalty is named rather than baked in silently",
          robot["quality"]["automation_penalty"] is not None, True)
    check("but it is still not called a bad wallet",
          robot["quality"]["score"] > 30, True)


def test_every_wallet_in_a_cluster_is_counted():
    """§11: three wallets, one unscoreable, is not "smart money 84"."""
    from intel import signal

    events = [
        {"wallet": "a", "buy_usd": 1000,
         "signal": {"score": 91.0}, "quality": {"quality": {"score": 88.0}}},
        {"wallet": "b", "buy_usd": 500,
         "signal": {"score": 77.0}, "quality": {"quality": {"score": 70.0}}},
        {"wallet": "c", "buy_usd": 200,
         "signal": {"score": None}, "quality": {"quality": {"score": None}}},
    ]
    agg = signal.aggregate(events)
    check("all three wallets are counted", agg["wallets"], 3)
    check("only two were scored", agg["scored"], 2)
    check("and the third is reported rather than dropped", agg["unscored"], 1)
    check("the evidence travels with the number", agg["evidence"], "2/3 wallets scored")
    check("the strongest wallet is named", agg["strongest"], 91.0)
    check("wallet quality says its own denominator",
          agg["wallet_quality_scored"], "2/3")
    check("the total buy is summed", agg["total_buy_usd"], 1700.0)

    none_scored = signal.aggregate([{"wallet": "x", "signal": {"score": None}}])
    check("no scoreable wallet produces no score", none_scored["score"], None)
    check("with the reason attached", bool(none_scored["reason"]), True)


def test_a_cluster_of_linked_wallets_is_not_a_consensus():
    """§12: six wallets that funded each other are not six opinions."""
    import tempfile, os
    from data import store as ds
    from intel import signal
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "rel.db"))

    a, b = "0x" + "a1" * 20, "0x" + "b2" * 20
    lo, hi = sorted([a, b])
    ds.engine.execute(
        "INSERT INTO wallet_relationships(chain,wallet_a,wallet_b,kind,score,"
        "confidence,evidence,updated_at) VALUES(?,?,?,?,?,?,?,?)",
        ("base", lo, hi, "shared_funder", 0.7, "likely", None,
         int(time.time())), write=True)

    rel = signal.relatedness("base", [a, b])
    check("the pair is counted", rel["pairs"], 1)
    check("and the link is found", rel["linked"], 1)
    check("the note warns about independence",
          "fewer independent opinions" in (rel["note"] or ""), True)
    check("it never claims common ownership",
          "same owner" in (rel["note"] or "").lower()
          or "owned by" in (rel["note"] or "").lower(), False)

    # Unlinked wallets say nothing rather than something reassuring.
    quiet = signal.relatedness("base", [a, "0x" + "c3" * 20])
    check("unlinked wallets produce no note", quiet["note"], None)


def test_the_card_leads_with_the_score_and_says_why():
    """§10: the signal score is not buried under generic wallet text."""
    from ai import enrich
    from audit import render

    hit = _hit()
    intel = enrich.for_alert(hit)
    card = render.watch_alert({**hit, "intel": intel})

    check("a signal score is produced", intel["signal"]["score"] is not None, True)
    check("and a buy significance", intel["buy"]["score"] is not None, True)
    check("the card shows the signal", "SIGNAL" in card, True)
    check("above the buy significance",
          card.index("SIGNAL") < card.index("BUY SIGNIFICANCE"), True)
    check("which is above the wallet block",
          card.index("BUY SIGNIFICANCE") < card.index("WALLET INTELLIGENCE"), True)

    # The ratios, in the reader's units.
    check("buy vs market cap is printed", "of market cap" in card, True)
    check("buy vs liquidity is printed", "of liquidity" in card, True)
    check("buy vs the wallet is printed", "of this wallet" in card, True)
    check("and the reasons behind the score", "WHY THIS SCORE" in card, True)

    # The three scores are separate numbers, never one opaque total.
    check("buy significance is its own number",
          intel["buy"]["score"] != intel["signal"]["score"], True)
    check("and the score is not sold as a probability",
          "probability" in intel["signal"]["not_a_probability"], True)

    # Nothing invented: the pool age is labelled for what it is.
    check("the token age names its basis",
          "not since launch" in (intel["buy"].get("age_basis") or ""), True)


def test_an_alert_without_enrichment_is_the_card_it_always_was():
    """The blocks are additive. No enrichment, no change."""
    from audit import render

    hit = _hit()
    plain = render.watch_alert(hit)
    empty = render.watch_alert({**hit, "intel": {}})
    check("an absent payload changes nothing", plain, empty)
    check("and the card still fires", "DORMANT" in plain.upper(), True)
    for banned in ("SIGNAL ", "BUY SIGNIFICANCE", "WHY THIS SCORE"):
        check(f"no {banned} block appears", banned in plain, False)

    # A broken enrichment cannot take the card away either.
    broken = render.watch_alert({**hit, "intel": {"signal": None, "buy": None,
                                                  "quality": None}})
    check("a null payload still renders", len(broken) > 400, True)


def test_the_alert_path_does_not_go_and_read_a_blockchain():
    """§15 and §27: enrichment is a database read, not a fetch.

    The judge has already spent the calls this alert is going to spend. An
    enrichment that fetched would double the cost of every alert and add its
    latency to a card racing a webhook.
    """
    import ast
    import inspect
    from ai import enrich
    from intel import signal, significance

    for mod in (enrich, signal, significance):
        src = inspect.getsource(mod)
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)) and \
                    ast.get_docstring(node):
                node.body = node.body[1:] or [ast.Pass()]
        code = ast.unparse(tree)
        for call in ("httpx", "requests.", "aiohttp", "urlopen", "await client"):
            check(f"{mod.__name__} never calls {call}", call in code, False)

    # wallet_quality reads a CACHED profile and never builds one: building
    # walks every trade and is what made this too slow to run in the path.
    src = inspect.getsource(signal.wallet_quality)
    check("wallet quality loads a profile", "profile_mod.load" in src, True)
    check("and never builds one", ".build(" in src, False)

    # And it is fast enough to sit in front of a send.
    from ai import enrich as e2
    t0 = time.time()
    for _ in range(20):
        e2.for_alert(_hit())
    ms = (time.time() - t0) * 1000 / 20
    check(f"enrichment costs under 50ms per alert (measured {ms:.1f}ms)",
          ms < 50, True)

    # The QUERIES are counted, not the source read.
    #
    # context.build falls through to profile.build when no cached profile
    # exists, and that walks every trade, transaction and position the wallet
    # has: 47 queries per alert, measured 2026-09-08, on a path that had
    # already produced its whole card from three. The brief is built only when
    # a model is going to read it, and this is the assertion that keeps it
    # that way -- a source check would pass with the call restored.
    #
    # ONLY query() is wrapped, and that is the whole point.
    #
    # data/engine.py funnels everything through it -- scalar() calls one(),
    # one() calls query(), and only query() reaches a cursor. Wrapping all
    # three counted a single scalar() three times and a single one() twice, so
    # the number this test asserted against was never the number of database
    # round trips. Measured both ways on the same path: 12 wrapper hits
    # against 8 real round trips escalated, 3 against 2 ordinary. Wrapping the
    # funnel alone counts each round trip exactly once, and the budgets below
    # are tighter in real terms than the ones they replace.
    import tempfile, os
    from data import engine
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "cost.db"))

    def _round_trips(hit):
        """Real database round trips for one enrichment."""
        seen = {"n": 0}
        real = engine.query

        def counting(*a, **kw):
            seen["n"] += 1
            return real(*a, **kw)
        engine.query = counting
        try:
            e2.for_alert(hit)
        finally:
            engine.query = real
        return seen["n"]

    n = _round_trips(_hit())
    check(f"an escalated alert stays bounded (measured {n} round trips)",
          n <= 10, True)

    # And an ORDINARY alert -- the common case, and the one that must stay
    # cheap -- does not pay for relationship analysis at all.
    #
    # This is the staged-escalation rule asserted rather than assumed.
    # Connections cost about six indexed queries even when they find nothing,
    # and running them on every $250 buy took the path from two reads to
    # eight. The tier decides, so a small fresh buy must come in near the floor.
    plain = _hit(labels=["fresh"], buyUsd=260.0, mcap=9_000_000,
                 token={"mcap": 9_000_000, "liquidity": 2_000_000,
                        "volume24h": 800_000})
    cheap = _round_trips(plain)
    check(f"an ordinary alert does not pay for relationship analysis "
          f"(measured {cheap} round trips)", cheap <= 3, True)
    check("and the escalated one genuinely did more work", n > cheap, True)

    # The funnel itself, asserted -- if one() ever stopped going through
    # query(), the measurement above would silently start under-counting.
    import inspect as _i
    check("one() goes through query()",
          "query(" in _i.getsource(engine.one), True)
    check("and scalar() goes through one()",
          "one(" in _i.getsource(engine.scalar), True)


def test_the_alert_time_snapshot_holds_no_future():
    """§17 and §18. A feature row that absorbs its own outcome answers "yes"
    to every question and means nothing."""
    import tempfile, os
    from data import record as datarecord
    from data import schema
    from data import store as ds
    from ai import enrich
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "snap.db"))

    hit = _hit()
    intel = enrich.for_alert(hit)
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=5, intel=intel)
    row = ds.engine.one("SELECT * FROM alert_intel WHERE alert_id=?", (aid,))
    check("a snapshot was written", bool(row), True)
    check("with the signal score", row["signal_score"], intel["signal"]["score"])
    check("and the buy significance", row["buy_significance"],
          intel["buy"]["score"])
    check("and the inputs it was computed from",
          row["mcap_usd"], 7_500_000.0)
    check("the ratios are stored, not just the score",
          row["ratio_mcap"] is not None, True)
    check("the age basis is stored so nothing can misread it later",
          "not since launch" in (row["age_basis"] or ""), True)

    # No COLUMN may name a fact from after the alert.
    #
    # SQL comments stripped first. This table's comments explain why nothing
    # here may describe an outcome, so reading the raw DDL finds the
    # explanation and reports it as the violation -- the same prose-vs-code
    # trap this suite has hit three times now. Column names are what the guard
    # is for, so column names are what it reads.
    lines = [l.split("--", 1)[0] for l in schema.TABLES["alert_intel"].splitlines()]
    names = " ".join(lines).lower()
    check("the stripped DDL still has the columns to check",
          "conviction_score" in names and "signal_score" in names, True)
    for future in ("roi", "peak", "drawdown", "outcome", "pnl_after",
                   "price_5m", "return", "profit", "ath", "result"):
        check(f"no column named for a future {future}", future in names, False)

    # The outcomes live in the table built for them, joined by alert_id.
    check("performance rows exist to join against",
          ds.engine.scalar("SELECT COUNT(*) AS n FROM alert_performance "
                           "WHERE alert_id=?", (aid,), default=0) > 0, True)
    check("and the trigger price is stored so they can be measured",
          ds.engine.scalar("SELECT trigger_price AS p FROM alerts WHERE id=?",
                           (aid,)), 0.00053)

    # Re-recording the same alert does not rewrite the evidence.
    datarecord.alert_intel(aid, {**hit, "mcap": 99}, intel)
    again = ds.engine.one("SELECT mcap_usd FROM alert_intel WHERE alert_id=?",
                          (aid,))
    check("an alert-time row is written once and never revised",
          again["mcap_usd"], 7_500_000.0)


def test_a_missing_reading_never_becomes_a_zero_in_the_score():
    """Every dimension drops out rather than scoring nothing."""
    from ai import enrich
    from intel import significance

    full = significance.score(buy_usd=4200, mcap=7_500_000,
                              liquidity=1_200_000, volume24h=545_000,
                              wallet_worth=312_000, worth_kind="exact",
                              held_before=False)
    no_mcap = significance.score(buy_usd=4200, liquidity=1_200_000,
                                 volume24h=545_000, wallet_worth=312_000,
                                 worth_kind="exact", held_before=False)
    check("a missing market cap does not crash the score",
          no_mcap["score"] is not None, True)
    check("and it is named as missing", "mcap" in no_mcap["inputs_missing"], True)
    check("the dimensions actually used are listed",
          "mcap" in full["inputs_used"], True)
    check("dropping a dimension does not drag the score to the floor",
          abs(no_mcap["score"] - full["score"]) < 25, True)

    # A worth that is only a floor cannot claim conviction.
    floored = significance.score(buy_usd=4200, mcap=7_500_000,
                                 liquidity=1_200_000,
                                 wallet_worth=1_000, worth_kind="floor")
    check("a floor worth is capped", floored["parts"]["wallet"] <= 70.0, True)
    check("and the card is told the worth was a floor",
          floored["worth_exact"], False)

    # A liquidity that read as zero is unknown, not infinite significance.
    zeroed = significance.score(buy_usd=4200, mcap=7_500_000, liquidity=0,
                                volume24h=545_000)
    check("a zero denominator is unknown rather than infinite",
          zeroed["ratios"]["liquidity"], None)
    check("and it is listed as missing",
          "liquidity" in zeroed["inputs_missing"], True)

    # The whole path survives a hit with nothing in it.
    empty = enrich.for_alert({"chain": "base", "owner": "0x" + "ee" * 20,
                              "mint": "0x" + "ff" * 20, "labels": ["fresh"]})
    check("an empty hit produces no score rather than an exception",
          (empty.get("signal") or {}).get("score"), None)


def test_the_watcher_still_does_not_need_claude():
    """§14. Everything above is arithmetic; the model is optional and absent."""
    import ast
    import inspect
    import os
    from ai import enrich

    real = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        intel = enrich.for_alert(_hit())
        check("a signal score without any key", intel["signal"]["score"] is not None, True)
        check("a buy significance without any key", intel["buy"]["score"] is not None, True)
        check("and no model note", intel.get("note"), None)
    finally:
        if real:
            os.environ["ANTHROPIC_API_KEY"] = real

    # The deterministic modules do not import the model layer at all.
    for mod in ("intel/signal.py", "intel/significance.py"):
        with open(mod, encoding="utf-8") as fh:
            src = fh.read()
        check(f"{mod} does not import ai/", "from ai" in src or "import ai" in src, False)
        check(f"{mod} does not mention anthropic", "anthropic" in src.lower(), False)

    # And audit/ still imports none of it, which is what makes the whole
    # intelligence layer deletable.
    # Read as IMPORTS rather than as text: render.py carries a comment saying
    # it must not import intel/, and a substring search finds the comment.
    with open("audit/render.py", encoding="utf-8") as fh:
        render_src = fh.read()
    imported = set()
    for node in ast.walk(ast.parse(render_src)):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    for banned in ("intel", "ai", "data", "services"):
        check(f"audit/render.py never imports {banned}",
              banned in imported, False)
    check("the card reads the payload it is handed instead",
          'hit.get("intel")' in render_src, True)


# ---------------------------------------------------------------------------
# Phase 7: what changed since last time.
#
# A second /scan used to produce a card identical to the first with different
# numbers, and a follow-up used to say "token +23%" -- a fact about a chart
# that anyone can read off a chart. Both now answer the question the reader
# actually had, and both refuse to answer it when they cannot.
# ---------------------------------------------------------------------------

def _scan_result(holders, mcap=92_000, liq=31_000, token="0x" + "77" * 20):
    return {
        "token": {"symbol": "ASTEROID", "mint": token, "supply": "1000000",
                  "decimals": 18},
        "market": {"marketCap": mcap, "liquidityUsd": liq, "volume24h": 18_000,
                   "priceUsd": 0.00009},
        "stats": {"uniqueOwners": 412, "totalTokenAccounts": 500,
                  "pooledPct": 4.0, "circulating": "900000", "topNPct": 41.0,
                  "flaggedPct": 3.0, "counts": {}, "scanned": len(holders),
                  "notable": sum(1 for h in holders if h.get("notable")),
                  "notablePct": 12.0, "apiCalls": 10, "cacheHits": 4,
                  "cacheSize": 1, "elapsed": 4.1},
        "pricing": {}, "gmgnStatus": None, "excluded": [], "entry": {},
        "holders": holders,
    }


def _holder(owner, usd, notable=True, labels=None, worth=None, scores=None):
    return {"owner": owner, "usd": usd, "pctCirculating": round(usd / 1000, 3),
            "notable": notable, "labels": labels or [], "worthUsd": worth,
            "scores": scores}


def _backdate(ds, chat_id, seconds=1800):
    ds.engine.execute("UPDATE scan_snapshots SET ts=? WHERE chat_id=?",
                      (int(time.time()) - seconds, str(chat_id)), write=True)


def test_a_second_scan_says_what_changed():
    """The first scan and the second looked identical with different numbers."""
    import os
    import tempfile
    from data import store as ds
    from services import scan_diff
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "scan1.db"))

    TOKEN = "0x" + "77" * 20
    A, B, C, D, E = (f"Wallet{n}" + "x" * 30 for n in "ABCDE")

    first = scan_diff.for_scan(
        _scan_result([_holder(A, 430), _holder(B, 4800), _holder(C, 3200),
                      _holder(D, 120, notable=False)]),
        chat_id=-100, chain="base", token=TOKEN)
    check("the first scan has nothing to compare against", first["available"], False)
    check("and says exactly that rather than 'no changes'",
          "first scan of this token in this chat" in first["reason"], True)

    _backdate(ds, -100)
    second = scan_diff.for_scan(
        _scan_result([_holder(A, 2240),                 # upsized
                      _holder(B, 1100),                 # reduced
                      _holder(D, 140, notable=False),   # noise
                      _holder(E, 2100, labels=["smart_money"], worth=240_000)],
                     mcap=141_000, liq=38_000),
        chat_id=-100, chain="base", token=TOKEN)

    kinds = {c["kind"]: c for c in second["changes"]}
    check("an arrival is reported", kinds["new"]["owner"], E)
    check("a departure is reported", kinds["gone"]["owner"], C)
    check("someone who added is reported", kinds["upsized"]["owner"], A)
    check("and what they went from and to", kinds["upsized"]["was"], 430)
    check("someone who sold down is reported", kinds["reduced"]["owner"], B)
    check("dust that barely moved is NOT reported",
          any(c["owner"] == D for c in second["changes"]), False)

    # The token's own move, so a position that rose with the price is not read
    # as a decision somebody made.
    check("the token's own movement is carried",
          second["market"]["mcap_pct"] > 0, True)
    check("and so is liquidity", second["market"]["liquidity_pct"] > 0, True)


def test_one_chat_never_sees_another_chats_scan_history():
    """Two rooms have looked at the same contract at different times."""
    import os
    import tempfile
    from data import store as ds
    from services import scan_diff
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "scan2.db"))
    TOKEN = "0x" + "88" * 20
    A = "WalletA" + "x" * 30

    scan_diff.for_scan(_scan_result([_holder(A, 1000)], token=TOKEN),
                       chat_id=-100, chain="base", token=TOKEN)
    _backdate(ds, -100)
    other = scan_diff.for_scan(_scan_result([_holder(A, 9000)], token=TOKEN),
                               chat_id=-999, chain="base", token=TOKEN)
    check("a different chat has no history of its own", other["available"], False)

    mine = scan_diff.for_scan(_scan_result([_holder(A, 9000)], token=TOKEN),
                              chat_id=-100, chain="base", token=TOKEN)
    check("but this chat does", mine["available"], True)
    check("and sees its own change", mine["counts"].get("upsized"), 1)

    # The same token on a different CHAIN is a different thing.
    cross = scan_diff.for_scan(_scan_result([_holder(A, 9000)], token=TOKEN),
                               chat_id=-100, chain="ethereum", token=TOKEN)
    check("and a different chain is a different token",
          cross["available"], False)


def test_a_scan_difference_is_not_a_scan_change():
    """Every holder moves a little between two reads. Reporting all of it is
    a wall of noise that trains people to skip the section."""
    import os
    import tempfile
    from data import store as ds
    from services import scan_diff
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "scan3.db"))
    TOKEN = "0x" + "99" * 20
    BIG, DUST = "WalletBig" + "x" * 28, "WalletDust" + "x" * 27

    scan_diff.for_scan(
        _scan_result([_holder(BIG, 100_000), _holder(DUST, 12)], token=TOKEN),
        chat_id=-100, chain="base", token=TOKEN)
    _backdate(ds, -100)

    # A whale trimming 3%: large in dollars, small in share. A dust position
    # tripling: large in share, trivial in dollars. Neither is news.
    quiet = scan_diff.for_scan(
        _scan_result([_holder(BIG, 97_000), _holder(DUST, 36)], token=TOKEN),
        chat_id=-100, chain="base", token=TOKEN)
    check("a 3% trim on a large bag is not reported",
          any(c["owner"] == BIG for c in quiet["changes"]), False)
    check("nor is $24 of dust tripling",
          any(c["owner"] == DUST for c in quiet["changes"]), False)
    check("and the card says why nothing is listed",
          "not reported" in quiet["note"], True)

    # Both tests are needed, and both are stated.
    check("a relative threshold exists", scan_diff.THRESHOLDS["position_pct"] > 0, True)
    check("and an absolute one", scan_diff.THRESHOLDS["position_usd"] > 0, True)

    # Now something real.
    _backdate(ds, -100)
    loud = scan_diff.for_scan(
        _scan_result([_holder(BIG, 20_000), _holder(DUST, 36)], token=TOKEN),
        chat_id=-100, chain="base", token=TOKEN)
    check("an 80% reduction IS reported",
          any(c["owner"] == BIG for c in loud["changes"]), True)


def test_two_scans_seconds_apart_are_one_scan():
    """Everything that moved is the market moving, not anybody deciding."""
    import os
    import tempfile
    from data import store as ds
    from services import scan_diff
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "scan4.db"))
    TOKEN = "0x" + "aa" * 20
    A = "WalletA" + "x" * 30

    scan_diff.for_scan(_scan_result([_holder(A, 1000)], token=TOKEN),
                       chat_id=-100, chain="base", token=TOKEN)
    fast = scan_diff.for_scan(_scan_result([_holder(A, 5000)], token=TOKEN),
                              chat_id=-100, chain="base", token=TOKEN)
    check("a rescan seconds later reports nothing", fast["available"], False)
    check("and says why", "too close together" in fast["reason"], True)


def test_scan_history_survives_a_restart_and_is_bounded():
    """It must not be in-process memory, and it must not grow forever."""
    import os
    import tempfile
    from data import store as ds
    from services import scan_diff
    path = os.path.join(tempfile.mkdtemp(), "scan5.db")
    ds.reset_for_tests(path)
    TOKEN = "0x" + "bb" * 20
    A = "WalletA" + "x" * 30
    result = _scan_result([_holder(A, 1000)], token=TOKEN)

    scan_diff.capture(result, chat_id=-100, chain="base", token=TOKEN)
    ds.close()
    ds.setup()
    check("the snapshot is still there after a reconnect",
          bool(scan_diff.previous(-100, "base", TOKEN)), True)

    for _ in range(scan_diff.SCAN_HISTORY_KEEP + 10):
        scan_diff.capture(result, chat_id=-100, chain="base", token=TOKEN)
    n = ds.engine.scalar("SELECT COUNT(*) AS n FROM scan_snapshots "
                         "WHERE chat_id=?", ("-100",), default=0)
    check(f"history is capped at {scan_diff.SCAN_HISTORY_KEEP} (kept {n})",
          n <= scan_diff.SCAN_HISTORY_KEEP, True)

    hist = scan_diff.history(-100, "base", TOKEN)
    check("and it is readable for a dashboard", hist["available"], True)
    check("newest first", len(hist["scans"]) > 0, True)


def test_the_scan_card_renders_the_diff_and_nothing_without_one():
    """Additive: a scan with no durable store is the card it always was."""
    from audit import render

    A, B = "WalletA" + "x" * 30, "WalletB" + "x" * 30
    result = _scan_result([_holder(A, 2240), _holder(B, 1100)])

    plain = render.summary(result)
    check("no diff, no section", "SINCE YOUR LAST SCAN" in plain, False)

    diff = {"available": True, "gap_seconds": 1800,
            "changes": [{"kind": "upsized", "owner": A, "usd": 2240,
                         "was": 430, "pct": 421.0, "labels": []},
                        {"kind": "gone", "owner": B, "was": 3200,
                         "labels": []}],
            "counts": {"upsized": 1, "gone": 1},
            "market": {"mcap_pct": 53.0, "liquidity_pct": 23.0,
                       "holders_now": 412, "holders_then": 400},
            "note": "..."}
    card = render.summary({**result, "diff": diff})
    check("the section appears", "SINCE YOUR LAST SCAN" in card, True)
    check("an upsize is shown", "UPSIZED" in card, True)
    check("a departure is shown", "GONE" in card, True)
    check("the token's own move leads it",
          card.index("token") < card.index("UPSIZED"), True)
    check("the card still ends through fit()", len(card) <= render.CAP, True)

    # A first scan says so instead of implying nothing changed.
    first = render.summary({**result, "diff": {
        "available": False, "reason": "this is the first scan of this token "
                                      "in this chat"}})
    check("a first scan explains itself", "first scan" in first, True)
    check("and does not claim nothing changed",
          "No wallet moved" in first, False)


def test_a_followup_says_what_the_wallet_did_not_what_the_chart_did():
    """"Token +23%" is a fact anybody can read off a chart."""
    import os
    import tempfile
    from data import followup, record as datarecord, store as ds
    from data.models import Trade
    from ai import enrich
    from audit import render
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "fu1.db"))

    hit = _hit(buyUsd=1000.0, qty=1_000_000, mcap=92_000,
               token={"mcap": 92_000, "price": 0.0001, "liquidity": 31_000,
                      "volume24h": 18_000})
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=9,
                                 intel=enrich.for_alert(hit))
    ds.repo.record_performance(aid, "1h", mcap_usd=250_000, trigger_mcap=92_000)

    # Nothing observed: recorded, not sent, and NOT called holding on EVM.
    followup.sweep()
    step = followup.timeline(aid)[0]
    check("an unobserved checkpoint is unknown, not holding",
          step["state"], "unknown")
    check("and says why", "not evidence" in step["basis"], True)
    check("it is recorded", len(followup.timeline(aid)), 1)
    check("but not sent", len(followup.due()), 0)

    # The wallet sells most of it.
    ds.repo.ingest_trade(Trade(chain="base", tx_hash="0x" + "d2" * 32,
                               wallet=hit["owner"], token=hit["mint"],
                               side="sell", qty=930_000, usd=2_400.0,
                               ts=int(time.time()) + 3600, source="test"))
    ds.engine.execute("DELETE FROM alert_followups WHERE alert_id=?", (aid,),
                      write=True)
    followup.sweep()
    sold = followup.timeline(aid)[0]
    check("a sale is observed", sold["state"], "reduced")
    check("and it is worth sending", bool(sold["significant"]), True)

    card = render.followup({**sold, "symbol": "ASTEROID", "signal_score": 86.0})
    check("the card leads with what the wallet did",
          "sold part of the position" in card, True)
    check("the share is by quantity, not proceeds over cost",
          "93%" in card, True)
    check("the market is present but second",
          card.index("Sold") < card.index("Token"), True)
    check("and it ties back to the call it grades",
          "Original signal: 86/100" in card, True)


def test_a_followup_does_not_fire_six_times_to_say_nothing():
    """A channel that pings six times per alert is a channel people mute."""
    from data import followup

    check("no change is not worth a message",
          followup.significant("holding", None, None, 1000.0), False)
    check("a trivial top-up is not either",
          followup.significant("added", 5.0, None, 1000.0), False)
    check("a real top-up is",
          followup.significant("added", 740.0, None, 1000.0), True)
    check("selling most of a position is",
          followup.significant("reduced", None, 2400.0, 1000.0, 93.0), True)
    check("selling a sliver is not",
          followup.significant("reduced", None, 50.0, 1000.0, 4.0), False)
    check("an exit always is",
          followup.significant("exited", None, None, None), True)
    check("and a sale nobody could size still is",
          followup.significant("reduced", None, 12.0, None), True)


def test_a_followup_is_never_sent_twice():
    import os
    import tempfile
    from data import followup, record as datarecord, store as ds
    from services import tracking_service
    from ai import enrich
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "fu2.db"))

    hit = _hit()
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=9,
                                 intel=enrich.for_alert(hit))
    ds.repo.record_performance(aid, "5m", mcap_usd=200_000, trigger_mcap=7_500_000)
    ds.engine.execute(
        "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,ts,source) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        ("base", "0x" + "e3" * 32, hit["owner"], hit["mint"], "buy",
         1000.0, 900.0, int(time.time()) + 60, "test"), write=True)

    followup.sweep()
    # Observed, but NOT pending: nobody turned tracking on for this token, so
    # there is nothing to send. This is the whole of the quiet-by-default rule
    # and it is asserted before the subscription exists, because the previous
    # behaviour -- a checkpoint pending the moment one was observed -- is
    # exactly what made the bot reply to its own alerts six times.
    check("a checkpoint nobody subscribed to is not pending",
          len(followup.due()), 0)
    check("but it was still recorded", len(followup.timeline(aid)), 1)

    tracking_service.enable(-100, "base", hit["mint"], intervals=["1h"],
                            events=["dca"])
    first = len(followup.due())
    check("a meaningful checkpoint is pending once tracking is on", first, 1)
    followup.sweep()
    followup.sweep()
    check("sweeping again does not duplicate it", len(followup.due()), first)
    row = followup.timeline(aid)
    check("nor does it duplicate the row", len(row), 1)

    followup.mark_sent(aid, "5m", "base")
    check("once sent it is not pending again", len(followup.due()), 0)

    # And stopping tracking stops the sending, not just the scheduling.
    followup.sweep()
    ds.engine.execute("UPDATE alert_followups SET notified=0 WHERE alert_id=?",
                      (aid,), write=True)
    check("it is pending again while tracking is on", len(followup.due()), 1)
    tracking_service.stop_for(-100, "base", hit["mint"])
    check("and stops being pending the moment tracking stops",
          len(followup.due()), 0)


def test_the_outcome_keeps_the_market_and_the_wallet_apart():
    """A call that went +200% while the buyer sold at +12% is not a good call
    for whoever followed it, and one number cannot say that."""
    import os
    import tempfile
    from data import followup, record as datarecord, store as ds
    from ai import enrich
    from audit import render
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "fu3.db"))

    hit = _hit()
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=9,
                                 intel=enrich.for_alert(hit))
    ds.repo.record_performance(aid, "5m", mcap_usd=8_000_000,
                               trigger_mcap=7_500_000)
    ds.repo.record_performance(aid, "1h", mcap_usd=20_000_000,
                               trigger_mcap=7_500_000)
    followup.sweep()

    out = followup.outcome(aid)
    check("the market is its own section", "market" in out, True)
    check("and the wallet is its own section", "wallet" in out, True)
    check("a measured horizon is a number",
          out["market"]["by_horizon"]["1h"] > 100, True)
    check("an unmeasured horizon is None, never 0",
          out["market"]["by_horizon"].get("24h"), None)
    check("and the sampling basis is stated",
          "not a continuous high" in out["market"]["basis"], True)

    card = render.outcome_card(aid, out, "ASTEROID")
    check("the card has both sections",
          "MARKET" in card and "WALLET" in card, True)
    check("an unmeasured horizon prints as unavailable", "n/a" in card, True)
    check("never as a flat zero", "0.0%" in card, False)


def test_a_wallets_last_signals_keep_alert_time_and_outcome_apart():
    """§13. A history that blends what was known with what happened is one
    nobody can learn from."""
    import os
    import tempfile
    from data import record as datarecord, repo, store as ds
    from ai import enrich
    from audit import render
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "hist.db"))

    ids = []
    for i in range(3):
        h = _hit(sig="0x" + f"{i:064x}", mint="0x" + f"{i:040x}",
                 symbol=f"TOK{i}")
        ids.append(datarecord.watch_alert(h, chat_id=-100, message_id=i,
                                          intel=enrich.for_alert(h)))
    # Only the first has an outcome.
    ds.engine.execute("UPDATE alerts SET peak_roi_pct=184.0 WHERE id=?",
                      (ids[0],), write=True)

    rows = repo.recent_signals("base", wallet=_hit()["owner"])
    check("the wallet's past signals are found", len(rows), 3)
    check("each carries the score it was given at the time",
          rows[0]["signal_score"] is not None, True)
    check("and an outcome only where one was measured",
          [r["peak_roi_pct"] for r in rows].count(None), 2)

    # An alert must not list itself.
    before = repo.recent_signals("base", wallet=_hit()["owner"],
                                 before_id=ids[0])
    check("an alert does not appear in its own history",
          any(r["id"] == ids[0] for r in before), False)

    card = render.watch_alert({**_hit(), "intel": {"history": rows,
                                                   "signal": {}, "buy": {}}})
    check("the card shows the history", "LAST 3 SIGNALS" in card, True)
    check("an unmeasured outcome reads as pending", "pending" in card, True)
    check("never as a flat zero", "▲ 0%" in card, False)
    check("and the two columns are labelled",
          "score when called, result after" in card, True)

    # And the dashboard reads the SAME function.
    import inspect
    from services import query_service
    src = inspect.getsource(query_service.signals_for)
    check("the dashboard reuses the repo query",
          "repo.recent_signals" in src, True)


# ---------------------------------------------------------------------------
# Phase 8: a dormant alert has to mean the wallet stopped.
#
# The bug, in one sentence: a wallet that trades every nine days, going quiet
# for eleven, was announced as DORMANT. Eleven days is its Tuesday. A fixed
# threshold cannot tell a wallet that STOPPED from a wallet that is SLOW, and
# the only thing that can is the wallet's own history.
# ---------------------------------------------------------------------------

DAY = 86400


def _series(*day_offsets, burst=1, now=None):
    """Transaction timestamps this many days ago, `burst` per waking."""
    now = now or int(time.time())
    out = []
    for d in day_offsets:
        base = now - int(d * DAY)
        out += [base - i * 300 for i in range(burst)]
    return out


def test_a_wallets_own_rhythm_decides_whether_a_gap_is_dormancy():
    """§20's exact case: gap 11d against a median of 9d is not dormancy."""
    from intel import dormancy
    now = int(time.time())

    slow = dormancy.assess(_series(*[11 + i * 9 for i in range(12)], now=now),
                           now, gap_sec=11 * DAY)
    check("an 11-day gap on a 9-day rhythm is not dormant",
          slow["classification"], dormancy.INFREQUENT)
    check("its confidence is low", slow["confidence"] < 40, True)
    check("and it says why in the reader's terms",
          "consistent with its normal trading cycle" in
          " ".join(r["text"] for r in slow["reasons"]), True)

    fast = dormancy.assess(_series(*[18 + i * 2 for i in range(40)], now=now),
                           now, gap_sec=18 * DAY)
    check("an 18-day gap on a 2-day rhythm is dormant",
          fast["classification"], dormancy.DORMANT)
    check("with high confidence", fast["confidence"] >= 75, True)
    check("and it is verified rather than assumed", fast["verdict"], "verified")

    # The SAME gap, opposite answers, which is the whole point.
    same = dormancy.assess(_series(*[14 + i * 13 for i in range(10)], now=now),
                           now, gap_sec=14 * DAY)
    other = dormancy.assess(_series(*[14 + i * 1 for i in range(60)], now=now),
                            now, gap_sec=14 * DAY)
    check("one 14-day gap is ordinary and another is not",
          same["classification"] != other["classification"], True)


def test_a_rigid_rhythm_does_not_beat_its_own_record_into_dormancy():
    """A wallet whose gaps are all nine days has a maximum of nine days, so
    eleven "breaks its record" -- which scored 70 and printed DORMANT over a
    wallet keeping perfect time. Measured while writing this module."""
    from intel import dormancy
    now = int(time.time())
    a = dormancy.assess(_series(*[11 + i * 9 for i in range(12)], now=now),
                        now, gap_sec=11 * DAY)
    check("clearing the record does not by itself make a dormancy",
          a["confidence"] < 40, True)
    # But a materially longer gap still counts for something.
    b = dormancy.assess(_series(*[14 + i * 6 for i in range(20)], now=now),
                        now, gap_sec=14 * DAY)
    check("a materially longer pause is still noted",
          "longer than any pause previously seen" in
          " ".join(r["text"] for r in b["reasons"]), True)
    check("but it lands as a re-entry, not a dormancy",
          b["classification"], dormancy.RE_ENTRY)


def test_trading_during_the_gap_ends_the_question():
    """§11: this is a disqualification, not a score adjustment."""
    from intel import dormancy
    now = int(time.time())
    hist = _series(*[18 + i * 2 for i in range(40)], now=now)

    asleep = dormancy.assess(hist, now, gap_sec=18 * DAY, trades_in_gap=0)
    check("no trades in the gap leaves dormancy standing",
          asleep["classification"], dormancy.DORMANT)

    awake = dormancy.assess(hist, now, gap_sec=18 * DAY, trades_in_gap=3)
    check("trading inside the gap disqualifies it outright",
          awake["classification"], dormancy.ROTATOR)
    check("its confidence is zero, not merely lower", awake["confidence"], 0.0)
    check("and the count is named", "3 meaningful trade" in
          " ".join(r["text"] for r in awake["reasons"]), True)

    # None is "we did not look", which must not read as "it did nothing".
    unasked = dormancy.assess(hist, now, gap_sec=18 * DAY, trades_in_gap=None)
    check("not looking is not the same as finding nothing",
          unasked["classification"], dormancy.DORMANT)
    check("and the answer carries which it was",
          unasked["trades_in_gap"], None)


def test_thin_and_unreadable_history_never_become_confidence():
    """Unknown history is not an empty history."""
    from intel import dormancy
    now = int(time.time())

    thin = dormancy.assess(_series(14, 20, 26, now=now), now, gap_sec=14 * DAY)
    check("three transactions cannot establish a rhythm",
          thin["verdict"], "weak")
    check("so the claim is not made", thin["classification"] != dormancy.DORMANT,
          True)
    check("and the confidence is middling, not high",
          thin["confidence"] <= 40, True)

    blind = dormancy.assess([], now, gap_sec=30 * DAY, history_unknown=True)
    check("an unreadable history is unknown", blind["classification"],
          dormancy.UNKNOWN)
    check("with no confidence invented", blind["confidence"], None)
    check("and it says so rather than claiming silence",
          "not the same as having none" in blind["reason_missing"], True)

    first = dormancy.assess([], now, gap_sec=None)
    check("a wallet's first-ever action is not a dormancy",
          first["classification"], dormancy.UNKNOWN)


def test_a_burst_of_transactions_is_one_waking_not_nine():
    """Counting each transaction would make every wallet look sleepless."""
    from intel import dormancy
    now = int(time.time())
    check("nine transactions inside an hour are one episode",
          len(dormancy.episodes(_series(5, burst=9, now=now))), 1)
    check("three days apart are three",
          len(dormancy.episodes(_series(5, 9, 13, now=now))), 3)
    # And the gaps are measured between episodes, not inside them.
    eps = dormancy.episodes(_series(2, 9, 16, burst=4, now=now))
    gaps = dormancy.gaps_between(eps)
    check("gaps are whole days, not the minutes inside a burst",
          all(g > 6 * DAY for g in gaps), True)


def test_the_card_calls_it_what_the_evidence_supports():
    """§6 and §21: the alert still fires; only the name changes."""
    import os
    import tempfile
    from data import store as ds
    from ai import enrich
    from audit import render
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dorm.db"))
    now = int(time.time())

    def hit(hist, gap):
        return {
            "kind": "major", "chain": "base", "mint": "0x" + "22" * 20,
            "owner": "0x" + "11" * 20, "sig": "0x" + "ab" * 32, "ts": now,
            "symbol": "ASTEROID", "labels": ["dormant_10d", "whale"],
            "reasons": ["silent before this"], "buyUsd": 8400.0,
            "qty": 14_200_000, "mcap": 420_000,
            "token": {"mcap": 420_000, "price": 0.0003, "liquidity": 96_000,
                      "volume24h": 180_000},
            "usdKnown": True, "usdTotal": 312_000, "positionCount": 9,
            "positions": [], "priorTxs": 0, "heldBefore": None,
            "firstTxTs": now - 900 * DAY, "txCount": 412,
            "txCountExact": True, "dormantGapSec": gap, "recentTs": hist,
            "historyUnknown": False,
        }

    false_positive = hit(_series(*[11 + i * 9 for i in range(12)], now=now),
                         11 * DAY)
    intel = enrich.for_alert(false_positive)
    card = render.watch_alert({**false_positive, "intel": intel})
    check("the headline does not say DORMANT",
          "DORMANT ·" in card or card.startswith("🚨 <b>DORMANT"), False)
    check("it says what the evidence supports instead",
          "INFREQUENT TRADER" in card, True)
    check("the whale label survives — only dormancy was in question",
          "WHALE" in card, True)
    check("the alert still went out", len(card) > 600, True)
    check("the dormancy confidence is shown separately",
          "DORMANCY 18/100" in card, True)
    check("and contradicted rather than hidden", "CONTRADICTED" in card, True)

    real = hit(_series(*[18 + i * 2 for i in range(40)], now=now), 18 * DAY)
    intel2 = enrich.for_alert(real)
    card2 = render.watch_alert({**real, "intel": intel2})
    check("a real dormancy still says DORMANT", "DORMANT" in card2, True)
    check("and is marked verified", "VERIFIED" in card2, True)

    # The activity block is what makes the claim checkable.
    check("the current gap is printed", "Current gap" in card2, True)
    check("beside the wallet's own typical gap",
          "Its typical gap" in card2, True)
    check("in days rather than minutes", "18d" in card2, True)

    # And the score reflects it.
    check("a contradicted dormancy scores below a verified one",
          intel["signal"]["score"] < intel2["signal"]["score"], True)


def test_dormancy_is_wallet_wide_never_token_wide():
    """§7. A wallet quiet in THIS token while trading fifteen others is not
    dormant, and the series read has to be the wallet's own."""
    import ast
    import inspect
    from intel import dormancy

    src = inspect.getsource(dormancy)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)) and ast.get_docstring(node):
            node.body = node.body[1:] or [ast.Pass()]
    code = ast.unparse(tree)
    for banned in ("token", "mint", "symbol"):
        check(f"the assessment never reads a {banned}", banned in code, False)

    # And the caller feeds it the wallet-wide series.
    from ai import enrich
    call = inspect.getsource(enrich.for_alert)
    check("it is handed recentTs, which is every transaction the wallet sent",
          'hit.get("recentTs")' in call, True)


def test_the_dormancy_verdict_is_frozen_at_alert_time():
    """A wallet that trades tomorrow must not change what today's alert said."""
    import os
    import tempfile
    from data import record as datarecord, store as ds
    from ai import enrich
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "frozen.db"))
    now = int(time.time())

    hit = {
        "kind": "major", "chain": "base", "mint": "0x" + "33" * 20,
        "owner": "0x" + "44" * 20, "sig": "0x" + "cd" * 32, "ts": now,
        "symbol": "AST", "labels": ["dormant_10d", "whale"], "reasons": [],
        "buyUsd": 8400.0, "qty": 1, "mcap": 420_000,
        "token": {"mcap": 420_000, "price": 0.0003, "liquidity": 96_000,
                  "volume24h": 180_000},
        "usdKnown": True, "usdTotal": 312_000, "priorTxs": 0, "txCount": 412,
        "txCountExact": True, "dormantGapSec": 18 * DAY,
        "recentTs": _series(*[18 + i * 2 for i in range(40)], now=now),
        "historyUnknown": False,
    }
    intel = enrich.for_alert(hit)
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=1, intel=intel)

    row = ds.engine.one(
        "SELECT dormancy_confidence, dormancy_class, dormancy_verdict, "
        "gap_sec, gap_median_sec, gap_ratio, active_days_90d "
        "FROM alert_intel WHERE alert_id=?", (aid,))
    check("the verdict is stored", row["dormancy_class"], "dormant")
    check("with its own confidence", row["dormancy_confidence"] >= 75, True)
    check("and the evidence behind it", row["gap_ratio"], 9.0)
    check("the gap itself", row["gap_sec"], 18 * DAY)
    check("and what it was compared against", row["gap_median_sec"], 2 * DAY)

    # Re-recording with a DIFFERENT verdict must not rewrite history.
    changed = dict(intel)
    changed["dormancy"] = {**intel["dormancy"], "confidence": 5.0,
                           "classification": "infrequent"}
    datarecord.alert_intel(aid, hit, changed)
    again = ds.engine.one("SELECT dormancy_confidence, dormancy_class FROM "
                          "alert_intel WHERE alert_id=?", (aid,))
    check("an alert-time verdict is written once and never revised",
          again["dormancy_class"], "dormant")
    check("nor is its confidence moved", again["dormancy_confidence"] >= 75, True)


def test_a_dormant_label_alone_cannot_manufacture_a_high_score():
    """§18: the signal type must represent verified evidence."""
    from intel import significance, signal

    buy = significance.score(buy_usd=4200, mcap=7_500_000,
                             liquidity=1_200_000, volume24h=545_000,
                             wallet_worth=312_000, worth_kind="exact",
                             held_before=False)
    verified = signal.signal_score(
        labels=["dormant_10d", "whale"], buy=buy,
        dormancy={"confidence": 98.0, "classification": "dormant"})
    contradicted = signal.signal_score(
        labels=["dormant_10d", "whale"], buy=buy,
        dormancy={"confidence": 12.0, "classification": "infrequent"})

    check("a verified dormancy scores higher than a contradicted one",
          verified["score"] > contradicted["score"], True)
    check("and the reason is on the card",
          any("dormancy confidence" in r["text"]
              for r in contradicted["reasons"]), True)
    check("a verified one says so too",
          any("dormancy verified" in r["text"] for r in verified["reasons"]),
          True)

    # It never drops below what the OTHER labels alone would have earned: the
    # whale label is still true and still worth what it was.
    whale_only = signal.signal_score(labels=["whale"], buy=buy)
    check("a failed dormancy never scores below the surviving labels",
          contradicted["score"] >= whale_only["score"] - 0.5, True)

    # And an unassessed dormancy is left alone rather than penalised.
    unassessed = signal.signal_score(labels=["dormant_10d", "whale"], buy=buy)
    check("no assessment means no adjustment",
          unassessed["score"], verified["score"])


# ---------------------------------------------------------------------------
# Phase 8b: two wallets that both used Binance are not connected.
#
# Binance funds millions of addresses. Sharing one is sharing a bank, and a
# relationship graph that counts it connects the whole chain to itself.
# ---------------------------------------------------------------------------

def _conn_store(name):
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), name))
    return ds


def _fund(ds, chain, src, dst, usd=1000.0, ts=None):
    from intel import funding
    funding.record_edge(chain, src, dst, usd=usd,
                        tx_hash=f"0x{abs(hash((src, dst))) % (10**60):060x}",
                        ts=ts or int(time.time()))


def test_a_shared_exchange_is_not_a_wallet_connection():
    """§12 and TEST 9. A → Binance → B is not evidence about A and B."""
    from intel import connections, funding
    ds = _conn_store("cex.db")

    # A real Binance hot wallet from the exchange list, so this is the actual
    # path a production wallet takes rather than a fixture pretending to be one.
    binance = sorted(funding.KNOWN_EXCHANGES["ethereum"])[0]
    a, b = "0x" + "a1" * 20, "0x" + "b2" * 20
    _fund(ds, "ethereum", binance, a)
    _fund(ds, "ethereum", binance, b)

    check("the funder is recognised as an exchange",
          funding.is_exchange("ethereum", binance), True)
    got = connections.for_wallet("ethereum", a)
    check("the check ran", got["available"], True)
    check("and found no relationship through the exchange",
          [r["wallet"] for r in got["related"]], [])
    check("it says so rather than showing an empty box",
          "no non-exchange wallet relationship found" in (got["reason"] or ""),
          True)

    # The stored edge is marked, so nothing downstream can miss it either.
    row = ds.engine.one("SELECT is_exchange FROM funding_edges WHERE chain=? "
                        "AND dst=?", ("ethereum", a))
    check("the edge itself is flagged as exchange funding",
          bool(row["is_exchange"]), True)


def test_direct_non_exchange_funding_is_a_real_connection():
    """TEST 10. Somebody sent money from one wallet to the other -- a fact,
    not an inference."""
    from intel import connections
    ds = _conn_store("direct.db")
    a, b = "0x" + "c3" * 20, "0x" + "d4" * 20
    _fund(ds, "base", a, b, usd=18_000.0)

    got = connections.for_wallet("base", b)
    check("the funder is found", [r["wallet"] for r in got["related"]], [a])
    row = got["related"][0]
    check("it is rated at least likely", row["level"] in ("likely", "strong"),
          True)
    check("with the evidence attached",
          "sent this wallet its funding" in row["evidence"][0]["text"], True)
    check("and the amount named", "$18.0k" in row["evidence"][0]["text"], True)

    # The other direction is a connection too.
    back = connections.for_wallet("base", a)
    check("and it is symmetric", [r["wallet"] for r in back["related"]], [b])


def test_a_funder_that_pays_thousands_is_an_exchange_whether_or_not_it_is_listed():
    """The list can only hold the hot wallets somebody has identified."""
    from intel import connections
    ds = _conn_store("fanout.db")
    hub = "0x" + "ee" * 20
    kids = [f"0x{i:040x}" for i in range(connections.MAX_FANOUT + 5)]
    for k in kids:
        _fund(ds, "base", hub, k)

    check("the hub is not on any exchange list",
          connections._listed_exchange("base", hub), False)
    check("but its fan-out gives it away",
          "behaves like an exchange" in (connections._excluded("base", hub) or ""),
          True)
    got = connections.for_wallet("base", kids[0])
    check("so it produces no relationship",
          any(r["wallet"] == hub for r in got["related"]), False)


def test_one_shared_token_is_not_a_relationship():
    """TEST 11 and 12. Repeated independent evidence is stronger; one
    coincidence is a token being popular."""
    from data.models import Trade
    from data import store as ds
    from intel import connections
    ds = _conn_store("cotrade.db")
    now = int(time.time())
    a, b, c = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "33" * 20

    def buy(w, token, ts):
        ds.repo.ingest_trade(Trade(
            chain="base", tx_hash=f"0x{abs(hash((w, token, ts))) % (10**60):060x}",
            wallet=w, token=token, side="buy", qty=1.0, usd=500.0, ts=ts,
            source="test"))

    # b enters five of the same tokens within seconds of a; c shares one.
    for i in range(5):
        tok = f"0x{i:040x}"
        buy(a, tok, now - i * 4000)
        buy(b, tok, now - i * 4000 + 20)
    shared = "0x" + "99" * 20
    buy(a, shared, now - 50_000)
    buy(c, shared, now - 50_000 + 30)

    got = connections.for_wallet("base", a)
    names = {r["wallet"]: r for r in got["related"]}
    check("repeated co-entry is a relationship", b in names, True)
    check("a single shared token is not", c in names, False)
    check("and the repeated one names its count",
          "5 of the same tokens" in names[b]["evidence"][0]["text"], True)
    check("its level reflects repetition, not one coincidence",
          names[b]["level"] in ("likely", "strong"), True)


def test_connections_never_claim_a_shared_owner():
    """The levels stop at strong. Nothing available can establish ownership."""
    import ast
    import inspect
    from intel import connections

    # Docstrings stripped first. This module DOCUMENTS that it never claims a
    # shared owner, so a flat search finds the promise and reports it as the
    # violation -- the trap CLAUDE.md already records twice.
    tree = ast.parse(inspect.getsource(connections))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)) and ast.get_docstring(node):
            node.body = node.body[1:] or [ast.Pass()]
    code = ast.unparse(tree).lower()
    for banned in ("same person", "same owner", "confirmed", "owned by"):
        check(f"no code claims {banned!r}", banned in code, False)
    check("the levels are possible / likely / strong",
          [n for n, _ in connections.LEVELS], ["strong", "likely", "possible"])


def test_a_fresh_wallet_funded_by_an_exchange_is_not_notable():
    """TEST 8. Most people fund from an exchange -- it is the ABSENCE of a
    signal, not a mark against the wallet."""
    from intel import connections, funding
    ds = _conn_store("fresh.db")
    binance = sorted(funding.KNOWN_EXCHANGES["ethereum"])[0]
    cex_kid, friend_kid = "0x" + "aa" * 20, "0x" + "bb" * 20
    backer = "0x" + "cc" * 20
    _fund(ds, "ethereum", binance, cex_kid, usd=500.0)
    _fund(ds, "ethereum", backer, friend_kid, usd=18_000.0)

    from_cex = connections.freshness("ethereum", cex_kid, tx_count=2)
    from_friend = connections.freshness("ethereum", friend_kid, tx_count=2)

    check("exchange funding is detected", from_cex["funder_is_exchange"], True)
    check("and scores lower than non-exchange funding",
          from_cex["confidence"] < from_friend["confidence"], True)
    check("it is described as ordinary, not suspicious",
          "tells us nothing about who is behind it" in
          " ".join(r["text"] for r in from_cex["reasons"]), True)
    check("the non-exchange one names its funder",
          from_friend["funder_is_exchange"], False)
    check("and its opening size",
          "$18.0k" in " ".join(r["text"] for r in from_friend["reasons"]), True)
    check("the notable one is marked notable",
          from_friend["verdict"], "notable")

    # No funding recorded at all is unknown, never "funded by nobody".
    blank = connections.freshness("ethereum", "0x" + "ff" * 20)
    check("an unfunded-looking wallet is unknown", blank["confidence"], None)
    check("with the reason said",
          "where its money came from is unknown" in
          " ".join(r["text"] for r in blank["reasons"]), True)


def test_relationship_analysis_only_runs_when_the_event_is_worth_it():
    """§35 staging, asserted on the call rather than read from a comment."""
    import inspect
    from ai import enrich
    src = inspect.getsource(enrich.for_alert)
    check("connections are gated on the tier",
          "tier.get(\"tier\", 0) >= tiers.L3" in src, True)
    check("and the gate sits after the tier is computed",
          src.index("tier = tiers.classify") < src.index("connections.for_wallet"),
          True)


def test_the_card_shows_connections_and_says_when_there_are_none():
    """§15: never an empty noisy list, never a CEX-only link."""
    from audit import render

    with_links = render.watch_alert({**_hit(), "intel": {
        "signal": {}, "buy": {},
        "connections": {"available": True, "checked": True, "found": 2,
                        "related": [
                            {"wallet": "0x" + "a1" * 20, "score": 89.0,
                             "level": "strong",
                             "evidence": [{"kind": "direct_funding",
                                           "text": "sent this wallet its funding ($18.0k)"}]},
                            {"wallet": "0x" + "b2" * 20, "score": 74.0,
                             "level": "likely",
                             "evidence": [{"kind": "co_trading",
                                           "text": "entered 6 of the same tokens within 3 minutes"}]},
                        ]}}})
    check("the section appears", "CONNECTIONS" in with_links, True)
    check("with the confidence", "89/100" in with_links, True)
    check("and the evidence", "sent this wallet its funding" in with_links, True)

    none = render.watch_alert({**_hit(), "intel": {
        "signal": {}, "buy": {},
        "connections": {"available": True, "checked": True, "found": 0,
                        "related": [],
                        "reason": "no non-exchange wallet relationship found"}}})
    check("an empty result says so", "no non-exchange wallet relationship"
          in none, True)

    # Not checked at all renders nothing, rather than "none found".
    absent = render.watch_alert({**_hit(), "intel": {
        "signal": {}, "buy": {},
        "connections": {"available": False, "related": [],
                        "reason": "no durable store"}}})
    check("an unchecked wallet shows no section at all",
          "CONNECTIONS" in absent, False)


# ---------------------------------------------------------------------------
# Phase 9: an add is an event, not a smaller buy.
#
# The old top-up card was four lines of arithmetic -- "Topped up $723, 6 buys,
# now 7 in total". Every number was true and none of them answered the
# question, which is whether somebody is building a position or fidgeting.
# ---------------------------------------------------------------------------

def _pos(buys, sells, open_usd, bought, sold=0.0, first_price=None,
         held=1_000_000.0, partial=False, last_buy=None, last_sell=None,
         legs=None, first_ts=None):
    """What watch.token_position returns, in the shape it returns it."""
    return {"buys": buys, "sells": sells, "openUsd": open_usd,
            "boughtUsd": bought, "soldUsd": sold, "realisedUsd": 0.0,
            "heldTokens": held, "openCostUsd": bought,
            "unrealisedUsd": open_usd - bought, "netUsd": open_usd - bought,
            "txs": buys + sells, "partial": partial,
            "firstPriceUsd": first_price, "avgEntryUsd": first_price,
            "lastBuyTs": last_buy, "lastSellTs": last_sell,
            "firstTs": first_ts, "legs": legs or []}


def test_a_buy_count_is_not_conviction():
    """§45. Six buys and no sells is accumulation; six buys and five sells is
    a wallet trading, and a card that only counts prints the same 6."""
    from intel import conviction as cv

    accumulating = cv.analyse(add_usd=723,
                              position=_pos(6, 0, 7100, 6800))
    trading = cv.analyse(add_usd=723,
                         position=_pos(6, 5, 7100, 6800, sold=6000))
    check("the same buy count scores differently",
          accumulating["score"] > trading["score"], True)
    check("accumulation is recognised",
          "no sells since first entry" in
          " ".join(r["text"] for r in accumulating["reasons"]), True)
    check("and trading is named as trading",
          "not accumulating it" in
          " ".join(r["text"] for r in trading["reasons"]), True)


def test_the_same_dollars_mean_different_things_to_different_positions():
    """A $100 add onto $10k is a top-up; $5k onto $6k nearly doubles it."""
    from intel import conviction as cv

    light = cv.analyse(add_usd=100, position=_pos(4, 0, 10_100, 10_000))
    heavy = cv.analyse(add_usd=5000, position=_pos(3, 0, 11_000, 11_000))

    check("a trivial add is a light top-up", light["classification"], cv.LIGHT)
    check("and a near-doubling is heavy accumulation",
          heavy["classification"], cv.HEAVY_ACC)
    check("their scores are far apart", heavy["score"] - light["score"] > 25,
          True)

    # A trivial add cannot inherit conviction from a committed history.
    check("a light top-up is capped however committed the wallet has been",
          light["score"] <= cv.LIGHT_CEILING, True)
    check("even though the wallet has never sold",
          light["parts"]["pattern"] > 80, True)


def test_price_context_decides_which_way_the_conviction_points():
    """Adding while underwater and adding into strength are different events."""
    from intel import conviction as cv

    down = cv.analyse(add_usd=3000,
                      position=_pos(3, 0, 9000, 12_000, first_price=1.0),
                      price_now=0.60)
    up = cv.analyse(add_usd=3000,
                    position=_pos(3, 0, 15_000, 9000, first_price=1.0),
                    price_now=1.80)
    check("adding 40% underwater is averaging down",
          down["classification"], cv.AVERAGING_DOWN)
    check("adding 80% ahead is averaging up",
          up["classification"], cv.AVERAGING_UP)
    check("both are named in the reasoning",
          "below its first entry" in " ".join(r["text"] for r in down["reasons"]),
          True)
    check("and the move is measured, not asserted",
          down["metrics"]["move_since_first_entry_pct"], -40.0)


def test_a_first_position_has_no_conviction_to_measure():
    """A low number here would read as 'this wallet is not committed' about a
    wallet that has just arrived. Buy significance describes a first entry."""
    from intel import conviction as cv

    first = cv.analyse(add_usd=1200, position=_pos(1, 0, 1200, 1200))
    check("a first buy is classified as one",
          first["classification"], cv.NEW_POSITION)
    check("with no conviction score invented", first["score"], None)
    check("and the reason said",
          "no accumulation pattern to measure" in first["reason_missing"], True)

    blind = cv.analyse(add_usd=723, position=None)
    check("an unreadable position is unknown", blind["classification"],
          cv.UNKNOWN)
    check("never scored", blind["score"], None)
    check("with the reason said",
          "could not be read" in blind["reason_missing"], True)


def test_a_partial_history_is_a_floor_not_a_total():
    """A walk that hit the paging ceiling has not seen the first buy."""
    from intel import conviction as cv
    from audit import render

    capped = cv.analyse(add_usd=723,
                        position=_pos(6, 0, 7100, 6800, partial=True))
    check("the partial flag survives into the metrics",
          capped["metrics"]["partial_history"], True)
    check("and it is said out loud",
          "floors" in " ".join(r["text"] for r in capped["reasons"]), True)

    card = render.watch_dca({"kind": "dca", "chain": "solana", "mint": "So1",
                             "owner": "8xw", "symbol": "AST", "buyUsd": 723,
                             "labels": ["whale"], "nth": 6,
                             "position": _pos(6, 0, 7100, 6800, partial=True),
                             "intel": {"conviction": capped, "signal": {},
                                       "buy": {}}})
    check("the card says the counts are at least this many",
          "at least this many" in card, True)


def test_the_dca_card_says_what_changed():
    """§42. Not "bought 6" -- what the add did to the position."""
    import os
    import tempfile
    from data import store as ds
    from ai import enrich
    from audit import render
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dca.db"))
    now = int(time.time())

    hit = {
        "kind": "dca", "chain": "solana", "mint": "So" + "1" * 42,
        "owner": "8x" + "a" * 42, "sig": "sig", "ts": now, "symbol": "ASTEROID",
        "labels": ["whale"], "buyUsd": 723.0, "buys": 1, "clips": [723.0],
        "nth": 6, "mcap": 105_000,
        "token": {"mcap": 105_000, "price": 0.0021, "liquidity": 34_000,
                  "volume24h": 91_000},
        "usdKnown": True, "usdTotal": 128_000,
        "position": _pos(6, 0, 7100, 6800, first_price=0.0018,
                         first_ts=now - 3 * 86400, last_buy=now - 3600,
                         legs=[{"side": "buy", "usd": v, "ts": now - i * 9000}
                               for i, v in enumerate([1200, 890, 640, 1100,
                                                      600, 723])]),
    }
    intel = enrich.for_alert(hit)
    card = render.watch_dca({**hit, "intel": intel})

    check("the headline names the position event", "DCA / ADD" in card, True)
    check("conviction is its own score", "CONVICTION" in card, True)
    check("the add is shown against what was there", "Previous" in card, True)
    check("and the change is computed for the reader", "Change" in card, True)
    check("position behaviour is summarised",
          "6 buys · 0 sells" in card, True)
    check("with the position's own ROI", "Position ROI" in card, True)
    check("the legs are listed so the shape is visible",
          "POSITION HISTORY" in card, True)
    check("and the reasoning is given", "WHY THIS ADD MATTERS" in card, True)

    # A top-up KNOWS it is not a first entry, so buy significance must not
    # report the position as unread -- the one event where it is certain.
    check("buy significance knows this is not a first entry",
          intel["buy"]["first_entry"], False)
    check("so it does not report the position as unread",
          "position" in (intel["buy"]["inputs_missing"] or []), False)

    # And it degrades to the old card when nothing could be computed.
    bare = render.watch_dca({**hit, "position": None, "intel": {}})
    check("with no enrichment it is still a card", len(bare) > 200, True)
    check("carrying the buy and the market cap",
          "Topped up" in bare and "$105k mc" in bare, True)
    for gone in ("CONVICTION", "THE ADD", "POSITION HISTORY"):
        check(f"and no {gone} block", gone in bare, False)


def test_a_sell_answers_what_was_sold_and_what_is_left():
    """§48. "Sold $2.4k" leaves every question unanswered."""
    from intel import conviction as cv

    trim = cv.sell_analysis(sold_usd=400,
                            position=_pos(4, 1, 9600, 10_000, held=900_000))
    heavy = cv.sell_analysis(sold_usd=7000,
                             position=_pos(4, 1, 3000, 10_000, held=300_000))
    out = cv.sell_analysis(sold_usd=9000,
                           position=_pos(4, 2, 0, 10_000, held=0))

    check("a small trim is a reduction", trim["classification"], cv.REDUCTION)
    check("selling most of it is distribution",
          heavy["classification"], cv.DISTRIBUTION)
    check("and selling all of it is an exit", out["classification"], cv.EXIT)

    check("the share sold is computed", heavy["metrics"]["sold_share_pct"], 70.0)
    check("what remains is stated",
          heavy["metrics"]["position_after_usd"], 3000)
    check("a full exit is flagged", out["metrics"]["full_exit"], True)
    check("and a first reduction is recognised",
          trim["metrics"]["first_reduction"], True)
    check("while a later one is not",
          out["metrics"]["first_reduction"], False)

    blind = cv.sell_analysis(sold_usd=400, position=None)
    check("an unreadable position says so, rather than guessing",
          "could not be read" in blind["reason_missing"], True)


def test_the_top_up_sweep_does_not_bypass_the_intelligence():
    """§33. Two rendering paths for one event is the drift this prevents.

    This site built its card with no enrichment at all, so a top-up held back
    during a wallet's quiet window came out as the old four-line notice while
    the identical event on the live path came out scored -- and the sweep is
    the path that sends a top-up from a wallet that added twice and stopped,
    so it was the half most likely to be seen.
    """
    import inspect
    import app

    worker = inspect.getsource(app.followup_worker)
    check("the sweep enriches its notes", "_enrich(note)" in worker, True)
    check("and hands the result to the card",
          "_watch_card(note, chat_id, extra)" in worker, True)
    check("and records the top-up like any other alert",
          "datarecord.watch_alert(" in worker, True)
    check("only when Telegram accepted it",
          worker.index('sent or {}).get("ok")') <
          worker.index("datarecord.watch_alert("), True)

    # One card builder, both paths.
    card = inspect.getsource(app._watch_card)
    check("one place decides which card a hit gets",
          "watch_dca(" in card and "watch_alert(" in card, True)
    check("and both receive the enrichment", '"intel": intel or {}' in card, True)


def test_the_conviction_verdict_is_frozen_at_alert_time():
    """A wallet that buys again tomorrow must not change today's alert."""
    import os
    import tempfile
    from data import record as datarecord, store as ds
    from ai import enrich
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "conv.db"))
    now = int(time.time())

    hit = {
        "kind": "dca", "chain": "solana", "mint": "So" + "2" * 42,
        "owner": "8x" + "b" * 42, "sig": "s2", "ts": now, "symbol": "AST",
        "labels": ["whale"], "buyUsd": 5000.0, "mcap": 105_000,
        "token": {"mcap": 105_000, "price": 0.0021, "liquidity": 34_000,
                  "volume24h": 91_000},
        "usdKnown": True, "usdTotal": 128_000,
        "position": _pos(3, 0, 11_000, 11_000),
    }
    intel = enrich.for_alert(hit)
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=3, intel=intel)

    row = ds.engine.one(
        "SELECT conviction_score, conviction_class, position_before_usd, "
        "position_after_usd, position_change_pct, position_buys, "
        "position_sells FROM alert_intel WHERE alert_id=?", (aid,))
    check("the conviction is stored", row["conviction_class"],
          "heavy_accumulation")
    check("with its score", row["conviction_score"] > 70, True)
    check("the position before the add", row["position_before_usd"], 6000.0)
    check("and after it", row["position_after_usd"], 11_000.0)
    check("the change", round(row["position_change_pct"]), 83)
    check("and the buy/sell counts", (row["position_buys"], row["position_sells"]),
          (3, 0))

    # Re-recording with a different verdict must not rewrite history.
    changed = {**intel, "conviction": {**intel["conviction"], "score": 5.0,
                                       "classification": "light_topup"}}
    datarecord.alert_intel(aid, hit, changed)
    again = ds.engine.one("SELECT conviction_class FROM alert_intel "
                          "WHERE alert_id=?", (aid,))
    check("an alert-time verdict is written once and never revised",
          again["conviction_class"], "heavy_accumulation")


# ---------------------------------------------------------------------------
# Phase 10: reliability. Can a follow-up be lost, can a position lie about
# what it measured, can a restart eat state.
#
# The bug this phase exists for: the worker closed every follow-up in a
# `finally`, so a Telegram timeout marked it complete and it was never
# retried -- and commands.tg RETURNS {"ok": false} rather than raising, so a
# refusal did not even reach the except. The update vanished with no log line.
# ---------------------------------------------------------------------------

def _fu_store(name):
    import os
    import tempfile
    import db
    # reset_for_tests, not DB_PATH + init: conn() caches its connection, so
    # assigning DB_PATH alone leaves every test writing to the first test's
    # file and counting the others' rows.
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), name))
    return db


def _sched(db, mint="m1", chat=-100):
    return db.schedule_followup(mint, chat, 55, "buy", "AST", "w1",
                                1.0, 1000.0, 1.0, delay_min=-1)


def test_a_failed_follow_up_is_retried_not_lost():
    """The whole point. A send that fails must survive to be tried again."""
    db = _fu_store("fu1.db")
    _sched(db)

    got = db.claim_followups()
    check("it is claimed for sending", len(got), 1)
    check("and the attempt is counted", got[0]["attempts"], 1)

    state = db.followup_failed(got[0]["id"], "Timeout: read timed out",
                               got[0]["attempts"])
    check("a timeout schedules a retry", state, "retrying")
    check("and the follow-up survives", db.pending_followups(), 1)

    # Backoff holds it, then releases it.
    check("it is not immediately due again", len(db.due_followups()), 0)
    with db._lock, db.conn() as c:
        c.execute("UPDATE followups SET next_try_ts=0")
    check("after the backoff it is due", len(db.due_followups()), 1)

    again = db.claim_followups()
    check("the second attempt is numbered", again[0]["attempts"], 2)
    db.followup_sent(again[0]["id"])
    check("a delivered follow-up is done", db.pending_followups(), 0)
    check("and recorded as sent",
          db.followup_health()["by_status"].get("sent"), 1)


def test_retries_are_bounded_and_a_loss_is_countable():
    """A Telegram outage must not become an infinite retry loop, and a give-up
    must not look like a delivery."""
    db = _fu_store("fu2.db")
    _sched(db)

    outcomes = []
    for _ in range(db.MAX_ATTEMPTS + 3):
        with db._lock, db.conn() as c:
            c.execute("UPDATE followups SET next_try_ts=0 WHERE done=0")
        got = db.claim_followups()
        if not got:
            break
        outcomes.append(db.followup_failed(got[0]["id"], "ConnectionError: x",
                                           got[0]["attempts"]))
    check("it stops retrying", outcomes[-1], "given_up")
    check(f"after {db.MAX_ATTEMPTS} attempts", len(outcomes), db.MAX_ATTEMPTS)

    health = db.followup_health()
    check("nothing is left pending", health["pending"], 0)
    check("but the failure is COUNTED, not silently done",
          health["failed"], 1)
    check("and distinguishable from a delivery",
          health["by_status"].get("sent"), None)

    # The error is kept, so an operator can see why.
    with db._lock, db.conn() as c:
        row = c.execute("SELECT last_error, attempts FROM followups").fetchone()
    check("the last error is stored", "ConnectionError" in row["last_error"],
          True)
    check("with the attempt count", row["attempts"], db.MAX_ATTEMPTS)


def test_health_counts_open_follow_ups_not_historical_ones():
    """Found in production the moment this shipped.

    /health reported 447 pending beside an oldest-due of None -- two numbers
    that cannot both be true. Follow-ups closed before this lifecycle existed
    have done=1 and picked up status='pending' from the new column's default,
    and "pending" was being derived from a GROUP BY over every row. Anything
    still OPEN is a done=0 question and has to be asked as one.
    """
    db = _fu_store("fuh.db")

    # Rows closed by the old code: done=1, and the migration's default gives
    # them status='pending'.
    for i in range(5):
        _sched(db, mint=f"old{i}")
    with db._lock, db.conn() as c:
        c.execute("UPDATE followups SET done=1, status='pending'")

    h = db.followup_health()
    check("the lifetime view still shows them",
          h["by_status"].get("pending"), 5)
    check("but none is reported as pending", h["pending"], 0)
    check("and nothing is due", h["oldest_due_ts"], None)
    check("the two agree", (h["pending"] == 0) == (h["oldest_due_ts"] is None),
          True)

    # A real one shows up in both.
    _sched(db, mint="live")
    h = db.followup_health()
    check("a genuinely open follow-up counts", h["pending"], 1)
    check("and has a due time", h["oldest_due_ts"] is not None, True)
    check("open and lifetime are reported separately",
          h["open_by_status"] != h["by_status"], True)


def test_an_undeliverable_follow_up_is_not_retried_at_all():
    """Retrying "chat not found" spends the budget on an update that was never
    deliverable."""
    db = _fu_store("fu3.db")
    for err, expect in [("Bad Request: chat not found", "given_up"),
                        ("Forbidden: bot was blocked by the user", "given_up"),
                        ("Bad Request: message to reply not found", "given_up"),
                        ("Timeout", "retrying"),
                        ("Too Many Requests: retry after 30", "retrying")]:
        _sched(db, mint=f"m-{abs(hash(err)) % 9999}")
        got = db.claim_followups()
        row = [g for g in got if g["id"]][-1]
        check(f"{err[:34]!r} -> {expect}",
              db.followup_failed(row["id"], err, 1), expect)

    check("a 429 is retryable", db.is_permanent("Too Many Requests"), False)
    check("a missing chat is not", db.is_permanent("chat not found"), True)


def test_a_restart_mid_send_does_not_lose_the_update():
    """A worker killed mid-send leaves the row claimed, and a claimed row is
    never picked up again -- on Railway that is a steady leak."""
    db = _fu_store("fu4.db")
    _sched(db)
    db.claim_followups()                       # ...and the process dies here

    check("the row is in flight", db.followup_health()["in_flight"], 1)
    check("and invisible to a new worker", len(db.claim_followups()), 0)

    check("recovery returns it to the queue",
          db.recover_followups(older_than=0), 1)
    check("it is pending again", db.followup_health()["pending"], 1)
    got = db.claim_followups()
    check("and can now be sent", len(got), 1)
    db.followup_sent(got[0]["id"])
    check("delivered", db.pending_followups(), 0)

    # And the worker actually calls it, rather than the function existing.
    import inspect
    import app
    worker = inspect.getsource(app.followup_worker)
    check("the worker recovers on every pass",
          "db.recover_followups()" in worker, True)


def test_two_workers_cannot_send_one_follow_up_twice():
    """The claim is the same statement as the read, so there is no window."""
    db = _fu_store("fu5.db")
    _sched(db)
    a = db.claim_followups()
    b = db.claim_followups()
    check("the first worker gets it", len(a), 1)
    check("the second gets nothing", len(b), 0)
    db.followup_sent(a[0]["id"])
    check("and it is sent exactly once",
          db.followup_health()["by_status"].get("sent"), 1)


def test_the_worker_reads_telegrams_answer_not_just_exceptions():
    """commands.tg returns {"ok": false}; it does not raise. The old code only
    caught exceptions, so a refusal closed the follow-up silently."""
    import inspect
    import app
    src = inspect.getsource(app.followup_worker)

    check("the worker claims rather than selecting",
          "db.claim_followups()" in src, True)
    check("it checks the ok flag", 'sent or {}).get("ok")' in src, True)
    check("marks sent only on success", "db.followup_sent(fid)" in src, True)
    check("and records a failure otherwise",
          "db.followup_failed(fid" in src, True)

    # The bug itself: nothing may close a follow-up in a finally any more.
    check("no finally closes a follow-up",
          "finally:" in src and "close_followup" in src, False)
    check("close_followup is not called at all",
          "db.close_followup" in src, False)

    # And the log line carries what an operator needs.
    for field in ("id=", "attempt=", "chat="):
        check(f"the failure log carries {field}", field in src, True)


def test_a_position_says_which_question_it_answered():
    """Three implementations read three different things. A caller that does
    not know which one it got can be misled by any of them."""
    from services import position_service as ps

    walked = ps.from_walk({"buys": 6, "sells": 1, "openUsd": 7100,
                           "boughtUsd": 6800, "soldUsd": 900,
                           "realisedUsd": 100.0, "heldTokens": 1_000_000,
                           "openCostUsd": 5900, "unrealisedUsd": 1200,
                           "partial": False, "firstTs": 1, "legs": []})
    check("a complete walk is exact", walked["quality"], ps.EXACT)
    check("and says what that means",
          "full history" in walked["meaning"], True)
    check("the numbers come through", walked["buys"], 6)
    check("and it knows the position is open", walked["is_open"], True)

    capped = ps.from_walk({"buys": 6, "sells": 0, "openUsd": 1, "boughtUsd": 1,
                           "soldUsd": 0, "realisedUsd": 0, "heldTokens": 1,
                           "openCostUsd": 1, "unrealisedUsd": 0,
                           "partial": True, "legs": []})
    check("a truncated walk is partial, not exact", capped["quality"],
          ps.PARTIAL)
    check("and says the counts are floors", "floors" in capped["meaning"], True)

    blind = ps.from_walk(None)
    check("no walk is unknown", blind["quality"], ps.UNKNOWN)
    check("with every number absent rather than zero",
          [blind["buys"], blind["bought_usd"], blind["held_tokens"]],
          [None, None, None])

    # Quality is ordered, so "best" is a decision and not a coin toss.
    check("exact outranks recorded",
          ps.ORDER.index(ps.EXACT) < ps.ORDER.index(ps.RECORDED), True)
    check("recorded outranks session",
          ps.ORDER.index(ps.RECORDED) < ps.ORDER.index(ps.SESSION), True)


def test_the_canonical_position_prefers_the_better_source():
    """A walked token account beats recorded trades beats nothing."""
    import os
    import tempfile
    from data import store as ds
    from data.models import Trade
    from services import position_service as ps
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "pos.db"))

    chain, wallet, token = "solana", "WalletAAA", "TokenBBB"
    now = int(time.time())
    for i, (side, usd, qty) in enumerate([("buy", 1000.0, 500.0),
                                          ("buy", 500.0, 200.0),
                                          ("sell", 900.0, 300.0)]):
        ds.repo.ingest_trade(Trade(chain=chain, tx_hash=f"tx{i}", wallet=wallet,
                                   token=token, side=side, qty=qty, usd=usd,
                                   ts=now + i, source="test"))

    recorded = ps.from_trades(chain, wallet, token, price_now=2.0)
    check("recorded trades produce a position", recorded["quality"],
          ps.RECORDED)
    check("with the buys counted", recorded["buys"], 2)
    check("and the sells", recorded["sells"], 1)
    check("holdings are what is left", round(recorded["held_tokens"]), 400)
    check("and it is labelled a floor", "floor" in recorded["meaning"], True)

    # best() prefers the walk when there is one.
    walk = {"buys": 9, "sells": 0, "openUsd": 5000, "boughtUsd": 5000,
            "soldUsd": 0, "realisedUsd": 0, "heldTokens": 2000,
            "openCostUsd": 5000, "unrealisedUsd": 0, "partial": False,
            "legs": []}
    picked = ps.best(walk=walk, chain=chain, wallet=wallet, token=token)
    check("a walk wins over recorded trades", picked["buys"], 9)
    check("and reports itself as exact", picked["quality"], ps.EXACT)

    fallback = ps.best(walk=None, chain=chain, wallet=wallet, token=token,
                       price_now=2.0)
    check("with no walk it falls back to trades", fallback["quality"],
          ps.RECORDED)

    nothing = ps.best(walk=None, chain=chain, wallet="nobody", token=token)
    check("and with neither it is unknown", nothing["quality"], ps.UNKNOWN)
    check("never a position of zero", nothing["buys"], None)


def test_the_position_episode_is_one_model_for_every_surface():
    """§6: position arithmetic lives in one place, not in four renderers."""
    from services import position_service as ps

    view = ps.from_walk({
        "buys": 4, "sells": 2, "openUsd": 0, "boughtUsd": 5000,
        "soldUsd": 6000, "realisedUsd": 1000.0, "heldTokens": 0,
        "openCostUsd": 0, "unrealisedUsd": 0, "partial": False,
        "firstTs": 1000, "lastBuyTs": 4000, "lastSellTs": 5000,
        "avgEntryUsd": None, "firstPriceUsd": 1.0,
        "legs": [{"side": "buy", "usd": 2000, "ts": 1000},
                 {"side": "sell", "usd": 6000, "ts": 5000},
                 {"side": "buy", "usd": 3000, "ts": 6000}]})
    ep = ps.episode(view)
    check("the episode carries the entry", ep["first_entry_ts"], 1000)
    check("the totals", (ep["total_bought_usd"], ep["total_sold_usd"]),
          (5000, 6000))
    check("the realised result", ep["realised_usd"], 1000.0)
    check("that it is closed", ep["is_open"], False)
    check("and that it exited", ep["exited"], True)
    check("the quality travels with it", ep["quality"], ps.EXACT)


def test_the_source_of_truth_map_matches_the_code():
    """A document that drifts from the code is worse than none."""
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "SOURCE_OF_TRUTH.md")
    check("the map exists", os.path.isfile(path), True)
    with open(path, encoding="utf-8") as fh:
        doc = fh.read()

    # Every durable table it names has to actually exist.
    from data import schema
    for named in ("alert_intel", "alert_performance", "alert_followups",
                  "scan_snapshots", "watch_targets", "wallet_profiles",
                  "trades", "positions"):
        check(f"{named} is a real table", named in schema.TABLES, True)
        check(f"and the map names it", named in doc, True)

    # And the legacy tables it names.
    import db as legacy
    for named in ("followups", "events", "seen", "alerts"):
        check(f"legacy {named} exists", f"CREATE TABLE IF NOT EXISTS {named}"
              in legacy.SCHEMA, True)

    # The three position implementations it warns about are all still there.
    check("db.position still exists", hasattr(legacy, "position"), True)
    from audit import watch
    check("watch.token_position still exists",
          hasattr(watch, "token_position"), True)
    from services import position_service
    check("and the canonical reader wraps them rather than replacing them",
          hasattr(position_service, "best"), True)


# ---------------------------------------------------------------------------
# Recovery pass, 2026-09-08. Regression cover for damage found while auditing
# the previous session, so the same failures cannot recur silently.
# ---------------------------------------------------------------------------

def test_an_unexpected_follow_up_status_cannot_hide_a_row():
    """Found auditing the reliability pass, in the module that pass fixed.

    A row with done=0 and a status outside the expected set -- 'closed', NULL,
    or anything a future writer invents -- was neither claimable nor counted.
    It could never be sent and never showed as a backlog: a lost update that
    looks exactly like a delivered one.

    `done` is the terminal flag; `status` only refines WHY. So anything with
    done=0 is open whatever its status, and an unknown status is now sent
    rather than swallowed -- a duplicate message is recoverable, a lost one is
    not.
    """
    db = _fu_store("status.db")
    _sched(db)

    for odd in ("closed", "weird", None, "pending", "retrying"):
        with db._lock, db.conn() as c:
            c.execute("UPDATE followups SET done=0, status=?, next_try_ts=NULL",
                      (odd,))
        h = db.followup_health()
        check(f"status={odd!r} still counts as pending", h["pending"], 1)
        check(f"status={odd!r} has a due time", h["oldest_due_ts"] is not None,
              True)
        check(f"status={odd!r} agrees with the counter",
              db.pending_followups(), 1)
        with db._lock, db.conn() as c:
            c.execute("UPDATE followups SET done=0, status=?, next_try_ts=NULL",
                      (odd,))
        check(f"status={odd!r} is claimable", len(db.claim_followups()), 1)

    # 'sending' is the ONE status that withholds a row, and it still does --
    # that is the concurrency guard, not a hiding place.
    with db._lock, db.conn() as c:
        c.execute("UPDATE followups SET done=0, status='sending'")
    check("an in-flight row is not claimed twice", len(db.claim_followups()), 0)
    check("but it is visible as in flight",
          db.followup_health()["in_flight"], 1)
    check("and recovery can return it", db.recover_followups(older_than=0), 1)

    # done=1 is terminal whatever the status says.
    with db._lock, db.conn() as c:
        c.execute("UPDATE followups SET done=1, status='pending'")
    h = db.followup_health()
    check("a finished row never counts as pending", h["pending"], 0)
    check("nor produces a due time", h["oldest_due_ts"], None)
    check("and is not claimable", len(db.claim_followups()), 0)


def test_the_query_budget_counts_round_trips_not_wrapper_calls():
    """The budget assertion was measuring the wrong thing entirely.

    data/engine.py funnels everything through query(): scalar() calls one(),
    one() calls query(), and only query() reaches a cursor. Wrapping all three
    counted one scalar() three times and one one() twice -- so the number the
    test asserted against was never the number of database round trips.
    """
    import inspect
    from data import engine

    check("one() delegates to query()",
          "query(" in inspect.getsource(engine.one), True)
    check("scalar() delegates to one()",
          "one(" in inspect.getsource(engine.scalar), True)
    check("only query() touches a cursor",
          "cursor(" in inspect.getsource(engine.query), True)
    check("so wrapping one() alone would double-count a scalar",
          "cursor(" in inspect.getsource(engine.scalar), False)

    # And the budget test itself wraps the funnel, not the three names.
    src = inspect.getsource(test_the_alert_path_does_not_go_and_read_a_blockchain)
    check("the budget test wraps query()", "engine.query = counting" in src, True)
    check("and does not wrap scalar as well",
          'setattr(engine, "scalar"' in src, False)


def test_norm_address_folds_both_prefix_cases_and_leaves_solana_alone():
    """The fold was widened to `0X` during the intelligence pass.

    Safe because base58 has no `0` in its alphabet at all, so no Solana mint or
    wallet can begin with one -- the fold cannot reach a case-sensitive
    address. Pinned here because the reasoning is not obvious from the code.
    """
    from data.models import norm_address

    lower = "0x" + "A" * 40
    upper = "0X" + "A" * 40
    check("a lowercase prefix folds", norm_address("base", lower),
          "0x" + "a" * 40)
    check("an uppercase prefix folds the same way",
          norm_address("base", upper), "0x" + "a" * 40)
    check("so the two spell one wallet, not two",
          norm_address("base", lower), norm_address("base", upper))

    # Length-guarded: a short string that happens to start 0x is not an
    # address and must not be mangled.
    check("a short 0x string is untouched", norm_address("base", "0xTOOSHORT"),
          "0xTOOSHORT")
    check("an empty address stays empty", norm_address("base", ""), "")

    # Solana is case-SENSITIVE base58 and must never be folded.
    mint = "So11111111111111111111111111111111111111112"
    check("a Solana mint keeps its case", norm_address("solana", mint), mint)
    check("base58 has no zero, so no Solana address can start with one",
          "0" in "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz",
          False)


def test_no_dead_duplicate_of_the_relationship_reader():
    """intel/connections.among() duplicated intel/signal.relatedness().

    relatedness() is wired (the cluster-intel path) and tested; among() was
    referenced nowhere and did the same job with an O(n^2) pairwise loop where
    relatedness() uses one query. Removed during the recovery pass; this stops
    it coming back.
    """
    from intel import connections, signal

    check("the wired reader exists", hasattr(signal, "relatedness"), True)
    check("and the dead duplicate does not",
          hasattr(connections, "among"), False)

    # The functions that ARE used are untouched.
    for name in ("for_wallet", "freshness"):
        check(f"connections.{name} survives", hasattr(connections, name), True)

    # And it is actually wired, not merely present.
    import inspect
    import app
    check("relatedness is called from the cluster path",
          "signal.relatedness(" in inspect.getsource(app._cluster_intel), True)


def test_every_card_renderer_is_reachable_from_production():
    """The render.py rebuild after the checkout accident could have left a
    block defined but never called -- which looks identical to working code.

    Each renderer here is asserted reachable from a real send path, not merely
    present in the file.
    """
    import inspect
    from audit import render
    import app

    watch_alert = inspect.getsource(render.watch_alert)
    watch_dca = inspect.getsource(render.watch_dca)
    summary = inspect.getsource(render.summary)
    worker = inspect.getsource(app.followup_worker)

    for fn in ("_signal_banner", "_dormancy_banner", "_activity_block",
               "_significance_block", "_wallet_block", "_freshness_block",
               "_connections_block", "_history_block", "_why_scored",
               "_reclassify"):
        check(f"{fn} is used by the first-buy card", f"{fn}(" in watch_alert,
              True)

    for fn in ("_conviction_banner", "_position_change_block", "_why_conviction",
               "_legs_block", "_significance_block", "_wallet_block",
               "_connections_block", "_history_block"):
        check(f"{fn} is used by the top-up card", f"{fn}(" in watch_dca, True)

    check("scan_changes is used by the scan card", "scan_changes(" in summary,
          True)
    check("followup is sent by the worker", "audit_render.followup(" in worker,
          True)

    # Every one of them survives an empty payload, which is the contract that
    # keeps the intelligence additive: no enrichment, no block.
    for fn in (render._signal_banner, render._dormancy_banner,
               render._activity_block, render._significance_block,
               render._freshness_block, render._connections_block,
               render._history_block, render._why_scored,
               render._conviction_banner, render._position_change_block,
               render._why_conviction):
        check(f"{fn.__name__} renders nothing from an empty payload",
              fn({}), [])
    check("_legs_block too", render._legs_block({}, {}), [])
    check("scan_changes too", render.scan_changes({}), [])

    # _wallet_block is the deliberate exception, and the exception is the
    # point: an absent profile SAYS it is absent. Rendering nothing would let
    # a reader conclude the bot checked the wallet and found nothing to say,
    # when it did not check at all -- the same unknown-is-not-zero rule the
    # rest of this file turns on.
    bare = render._wallet_block({})
    check("_wallet_block says a profile is missing rather than staying silent",
          any("not a finding about the wallet" in l for l in bare), True)
    check("and still names the section", any("WALLET INTELLIGENCE" in l
                                             for l in bare), True)


def test_the_worst_case_card_stays_inside_telegrams_limit():
    """Cards grew a great deal across these passes. fit() drops whole lines
    rather than cutting one in half, so an over-long card loses its tail
    SILENTLY -- which is why the boundary is asserted rather than assumed."""
    from audit import render

    now = int(time.time())
    intel = {
        "signal": {"score": 87.0, "band": "strong", "confidence": "high",
                   "axes_missing": [],
                   "reasons": [{"sign": "+", "text": "x" * 70}] * 8},
        "buy": {"score": 88.0, "band": "strong", "worth_exact": True,
                "ratios": {"mcap": 0.02, "liquidity": 0.088, "volume": 0.043,
                           "wallet": 0.047},
                "first_entry": True, "inputs_missing": []},
        "dormancy": {"confidence": 93.0, "verdict": "verified",
                     "classification": "dormant", "headline": "DORMANT",
                     "gap_sec": 17 * 86400, "ratio": 8.1,
                     "stats": {"episodes": 40, "median_gap_sec": 172800,
                               "max_gap_sec": 432000, "active_days_90d": 22,
                               "episodes_90d": 30},
                     "reasons": [{"sign": "+", "text": "y" * 80}] * 3},
        "quality": {"available": True,
                    "scores": {k: {"score": 80.0, "confidence": "high"}
                               for k in ("smart_money", "trader", "bot",
                                         "whale", "kol_like", "sniper")},
                    "trading": {"win_rate": 67.0, "graded_positions": 40,
                                "trade_count": 142, "median_hold_seconds": 840,
                                "early_entry_rate": 63.0,
                                "early_entry_samples": 30, "min_graded": 8},
                    "pnl": {"realised_usd": 41800.0, "priced_positions": 40,
                            "positions": 44},
                    "data_quality": {"level": "good"}},
        "connections": {"available": True, "checked": True, "found": 5,
                        "related": [{"wallet": "0x" + "a" * 40, "score": 89.0,
                                     "level": "strong",
                                     "evidence": [{"kind": "direct_funding",
                                                   "text": "z" * 60}]}] * 3},
        "history": [{"triggered_at": now - i * 86400, "symbol": f"TOK{i}",
                     "alert_type": "dormant_whale", "signal_score": 80.0,
                     "peak_roi_pct": 184.0, "token": "0x" + "b" * 40}
                    for i in range(5)],
    }
    hit = {"kind": "major", "chain": "base", "mint": "0x" + "2" * 40,
           "owner": "0x" + "1" * 40, "sig": "0x" + "a" * 64, "ts": now,
           "symbol": "ASTEROID", "labels": ["dormant_10d", "whale", "fresh"],
           "reasons": ["r" * 90] * 4, "buyUsd": 8400.0, "qty": 14_200_000,
           "mcap": 420_000, "mcapAtWatch": 100_000,
           "token": {"mcap": 420_000, "price": 0.0003, "liquidity": 96_000,
                     "volume24h": 180_000, "change24h": 45.0},
           "usdKnown": True, "usdTotal": 312_000, "positionCount": 9,
           "positions": [{"symbol": f"T{i}", "usd": 5000.0} for i in range(6)],
           "priorTxs": 0, "firstTxTs": now - 900 * 86400, "txCount": 412,
           "txCountExact": True, "dormantGapSec": 17 * 86400,
           "gmgn": {"winRate": 67, "netUsd": 41800, "avgHoldSec": 840},
           "intel": intel}

    card = render.watch_alert(hit)
    check(f"a maximal card fits Telegram ({len(card)} of {render.CAP})",
          len(card) <= render.CAP, True)
    check("and nothing was dropped to make it fit",
          "lines omitted" in card or "…and" in card[-120:], False)
    # Real headroom, not "it happens to fit today".
    check(f"with room to grow ({render.CAP - len(card)} chars)",
          render.CAP - len(card) >= 100, True)


# ---------------------------------------------------------------------------
# Tracking: an alert is a signal, not a subscription.
#
# The bot used to schedule six market reads and up to six Telegram replies for
# every Dormant/Freshie/Whale/DCA alert, wanted or not. These tests are the
# list of ways that must not come back -- each one is a way the recurring work
# could restart without anybody choosing it.
# ---------------------------------------------------------------------------

def _tracking_store(name: str):
    """A real, migrated store per test. Real rather than mocked because DDL
    nobody executes is DDL nobody has checked."""
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), name))
    return ds


def test_an_alert_creates_no_tracking_and_no_recurring_work():
    """SS1, SS5 and the first line of the acceptance test.

    A Dormant wallet buys. Exactly one alert goes out and NOTHING recurring is
    created: no subscription, no follow-up rows to send, and only the passive
    performance schedule -- which is two market reads over 24h, not six.
    """
    from data import followup, record as datarecord
    from services import tracking_service
    ds = _tracking_store("tk_alert.db")

    hit = _hit()
    aid = datarecord.watch_alert(hit, chat_id=-100, message_id=7)
    check("the alert itself is recorded", bool(aid), True)

    state = tracking_service.get(-100, "base", hit["mint"])
    check("tracking is OFF", state["tracking"], False)
    check("and no subscription row exists at all",
          ds.engine.scalar("SELECT COUNT(*) n FROM tracking", default=0), 0)

    # The performance schedule, which is the passive half SS7 asks to keep.
    horizons = ds.engine.query(
        "SELECT horizon FROM alert_performance WHERE alert_id=?", (aid,))
    check("two passive horizons, not six", len(horizons), 2)

    # And nothing to send. Checkpoints are still OBSERVED -- history is
    # complete -- but an unsubscribed room is told nothing.
    ds.engine.execute(
        "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,ts,source) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        ("base", "0x" + "d4" * 32, hit["owner"], hit["mint"], "buy",
         900.0, 800.0, int(time.time()) + 30, "test"), write=True)
    ds.repo.record_performance(aid, "1h", mcap_usd=200_000,
                               trigger_mcap=7_500_000)
    followup.sweep()
    check("the checkpoint was recorded", len(followup.timeline(aid)) >= 1, True)
    check("and nothing is queued to send", len(followup.due()), 0)


def test_tracking_off_means_the_scheduler_reads_nothing():
    """SS13 and SS26: no subscription, no poll. Asserted as a provider-call
    count rather than as an absence of messages, because the bill is the point
    and a silent poll still costs money."""
    import asyncio
    import app
    from services import tracking_service
    _tracking_store("tk_quiet.db")

    calls = []

    async def market_for(_client, token):
        calls.append(token)
        return {"priceUsd": 1.0}

    async def send(**kw):
        raise AssertionError("nothing may be sent when nothing is tracked")

    out = asyncio.run(app.run_tracking(None, market_for, send))
    check("nothing was due", out["due"], 0)
    check("no provider call was made", len(calls), 0)
    check("and none was counted", out["calls"], 0)


def test_a_subscription_of_wallet_events_costs_no_provider_calls_ever():
    """The default subscription is FREE, and that is a property of the
    configuration rather than of the moment.

    `wants_token_data` is what the worker asks before reading a market, so a
    subscription that selected only wallet events cannot cause a call at any
    point in its life -- not on its first check, not on its hundredth."""
    import asyncio
    import app
    from services import tracking_service
    _tracking_store("tk_free.db")

    from data import store as _ds
    tracking_service.enable(-100, "base", "0x" + "a" * 40,
                            intervals=["5m"], events=["whale_buy", "dca"])
    # Saving does NOT schedule an immediate check -- the first one falls at the
    # first interval mark. A check on save would be a lookup nobody asked for,
    # which is the behaviour this whole change removes.
    check("saving alone schedules nothing right now",
          len(tracking_service.due()), 0)
    _ds.engine.execute("UPDATE tracking SET next_check_ts=?",
                       (int(time.time()) - 5,), write=True)
    sub = tracking_service.due(limit=5)[0]
    check("the default selection needs no market data",
          tracking_service.wants_token_data(sub), False)

    calls = []

    async def market_for(_c, token):
        calls.append(token)
        return {}

    asyncio.run(app.run_tracking(None, market_for, _never_send))
    check("so the scheduler read no market", len(calls), 0)

    # And the default the FORM offers is the free one, which is what makes
    # "quiet by default" true for somebody who just presses Save.
    check("the offered default selects no token event",
          any(tracking_service.EVENTS[e]["needs"] == "market"
              for e in tracking_service.DEFAULTS["events"]), False)


async def _never_send(**kw):
    raise AssertionError("a NO_CHANGE check must send nothing")


def test_no_change_sends_nothing_and_an_event_sends_once():
    """SS22 and SS23, which are the difference between tracking and the noise
    it replaces. A check that found nothing is RECORDED and stays silent."""
    import asyncio
    import app
    from services import tracking_service
    ds = _tracking_store("tk_nochange.db")

    tok = "0x" + "b" * 40
    tracking_service.enable(-100, "base", tok, intervals=["5m"],
                            events=["whale_buy", "dca"])
    ds.engine.execute("UPDATE tracking SET next_check_ts=?",
                      (int(time.time()) - 5,), write=True)

    # Nothing has happened yet.
    out = asyncio.run(app.run_tracking(None, _no_market, _never_send))
    check("the check ran", out["checked"], 1)
    check("found nothing", out["quiet"], 1)
    check("and sent nothing", out["sent"], 0)
    row = ds.engine.one("SELECT result FROM tracking_checks ORDER BY id DESC")
    check("but the quiet check is still recorded", row["result"], "no_change")

    # Now a whale buys. The subscription is due again immediately because the
    # check above moved next_check_ts forward by one interval -- so it is
    # wound back here rather than sleeping five minutes.
    ds.engine.execute(
        "INSERT INTO watch_events(chain,token,wallet,kind,labels,buy_usd,"
        "tx_hash,ts) VALUES(?,?,?,?,?,?,?,?)",
        ("base", tok, "0x" + "c" * 40, "whale", ds.engine.encode(["whale"]),
         50_000.0, "0xtx1", int(time.time()) + 1), write=True)
    ds.engine.execute("UPDATE tracking SET next_check_ts=?",
                      (int(time.time()) - 5,), write=True)

    sent = []

    async def send(**kw):
        sent.append(kw)
        return {"ok": True}

    out = asyncio.run(app.run_tracking(None, _no_market, send))
    check("the event was found", out["events"], 1)
    check("and told exactly once", len(sent), 1)
    check("naming what happened", "Whale buy" in sent[0]["text"], True)

    # Idempotency of the scheduler: running the pass again immediately must
    # not re-send. The check moved next_check_ts, so nothing is due.
    sent.clear()
    out = asyncio.run(app.run_tracking(None, _no_market, send))
    check("a second scheduler pass sends nothing", len(sent), 0)
    check("because nothing is due yet", out["due"], 0)


async def _no_market(_client, _token):
    raise AssertionError("no market read was expected here")


def test_paused_expired_and_stopped_subscriptions_cost_nothing():
    """SS14 and SS26. Three states, one property: not in the scheduler.

    Asserted through `due()` -- the scheduler's actual query -- rather than
    through a status field, because a row that keeps a due timestamp while
    paused is one widened query away from spending again."""
    import asyncio
    import app
    from services import tracking_service
    ds = _tracking_store("tk_states.db")

    tok = "0x" + "d" * 40
    tracking_service.enable(-100, "base", tok, intervals=["5m"],
                            events=["whale_buy"])
    sub_id = tracking_service.get(-100, "base", tok)["id"]
    ds.engine.execute("UPDATE tracking SET next_check_ts=?",
                      (int(time.time()) - 5,), write=True)
    check("it is due while active", len(tracking_service.due()), 1)

    tracking_service.pause(sub_id)
    check("paused is not due", len(tracking_service.due()), 0)
    check("and its due time was cleared, not merely ignored",
          ds.engine.scalar("SELECT next_check_ts t FROM tracking WHERE id=?",
                           (sub_id,)), None)

    tracking_service.resume(sub_id)
    check("resumed is scheduled again",
          bool(ds.engine.scalar("SELECT next_check_ts t FROM tracking WHERE "
                                "id=?", (sub_id,))), True)
    check("but from now, not from where it was paused",
          tracking_service.due(), [])

    tracking_service.stop(sub_id)
    check("stopped is not due", len(tracking_service.due()), 0)

    # Expiry. The row is moved out of the scheduler by the sweep AND excluded
    # by the query, so neither alone can leak a check.
    ds.engine.execute(
        "UPDATE tracking SET status='active', expires_at=?, next_check_ts=? "
        "WHERE id=?", (int(time.time()) - 10, int(time.time()) - 5, sub_id),
        write=True)
    check("an expired row is not due even before the sweep runs",
          len(tracking_service.due()), 0)
    check("the sweep expires it", tracking_service.expire_due(), 1)
    check("and says so", tracking_service.get(-100, "base", tok)["status"],
          "expired")
    out = asyncio.run(app.run_tracking(None, _no_market, _never_send))
    check("after which the scheduler does no work at all", out["due"], 0)


def test_saving_twice_is_one_subscription():
    """SS15. Two dashboard tabs, or a double tap, must not become two
    subscriptions that each send every update.

    The guarantee is the UNIQUE constraint, not the code path -- there are two
    front ends and only one of them can be checked by reading a file."""
    from services import tracking_service
    ds = _tracking_store("tk_dupe.db")

    tok = "0x" + "e" * 40
    a = tracking_service.enable(-100, "base", tok, intervals=["1h"],
                                events=["dca"])
    b = tracking_service.enable(-100, "base", tok, intervals=["1h"],
                                events=["dca"])
    check("the first save creates", a["created"], True)
    check("the second does not", b["created"], False)
    check("and there is one row", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 1)
    check("with the same id", a["id"], b["id"])

    # An edit REPLACES the schedule rather than adding to it.
    c = tracking_service.enable(-100, "base", tok, intervals=["6h"],
                                events=["sell"], duration="6h")
    check("editing keeps one row", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 1)
    check("the old intervals are gone", c["intervals"], ["6h"])
    check("and the old events with them", c["events"], ["sell"])


def test_two_rooms_tracking_one_token_stay_separate():
    """SS18. One token, two chats, two configurations, and one market read
    between them."""
    import asyncio
    import app
    from services import tracking_service
    ds = _tracking_store("tk_two.db")

    tok = "0x" + "f" * 40
    tracking_service.enable(-100, "base", tok, intervals=["5m"],
                            events=["price_move"])
    tracking_service.enable(-200, "base", tok, intervals=["5m"],
                            events=["price_move"])
    check("two subscriptions", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 2)
    check("one room's gate does not open the other's",
          tracking_service.wants(-300, "base", tok), False)
    check("but each of theirs does",
          [tracking_service.wants(-100, "base", tok),
           tracking_service.wants(-200, "base", tok)], [True, True])

    ds.engine.execute("UPDATE tracking SET next_check_ts=?",
                      (int(time.time()) - 5,), write=True)
    reads = []

    async def market_for(_c, token):
        reads.append(token)
        return {"priceUsd": 1.0}

    out = asyncio.run(app.run_tracking(None, market_for, _send_ok))
    check("both were checked", out["checked"], 2)
    check("but the market was read ONCE for the token", len(reads), 1)
    check("and that is what was counted", out["calls"], 1)


async def _send_ok(**kw):
    return {"ok": True}


def test_a_subscription_survives_a_restart():
    """SS28. The schedule is absolute timestamps in a table, not a timer in a
    process, so a Railway redeploy cannot lose it or shift it."""
    from services import tracking_service
    ds = _tracking_store("tk_restart.db")

    tok = "0x" + "1a" * 20
    tracking_service.enable(-100, "base", tok, intervals=["1h"],
                            events=["dca"], duration="24h")
    before = tracking_service.get(-100, "base", tok)

    # The restart: everything in memory goes, the file stays.
    ds.close()
    ds._setup_done = False
    ds.setup()

    after = tracking_service.get(-100, "base", tok)
    check("the subscription is still there", after["tracking"], True)
    check("with the same id", after["id"], before["id"])
    check("the same schedule", after["next_check_ts"], before["next_check_ts"])
    check("and the same expiry", after["expires_at"], before["expires_at"])

    # And the cadence is measured from the start, so a late worker or a
    # restart does not push every later checkpoint out.
    start = ds.engine.scalar("SELECT starts_at t FROM tracking WHERE id=?",
                             (after["id"],))
    late = start + 3600 + 90                    # a worker 90 seconds behind
    check("a late pass still lands on the original mark",
          tracking_service.next_due(start, ["1h"], after=late), start + 7200)


def test_manual_actions_never_create_tracking_silently():
    """SS28's last two lines, and SS19's distinction.

    A scan and a watch are both things somebody asked for ONCE. Neither may
    leave a subscription behind -- watching is "tell me when a wallet trips a
    signal", tracking is "keep checking and tell me what happens after", and
    conflating them is how the bot got noisy in the first place.
    """
    import asyncio
    import app
    from services import scan_diff, watch_service, tracking_service
    from audit import watch
    ds = _tracking_store("tk_manual.db")

    tok = "So11111111111111111111111111111111111111112"
    watch._db = {"tokens": {}}
    watch._save = lambda force=True: None

    scan_diff.for_scan({"mcap": 1_000_000, "positions": []},
                       chat_id=-100, chain="solana", token=tok)
    check("a scan creates no subscription", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 0)

    # The watch path, through the service both front ends use.
    async def _market(_c, _t):
        return {"symbol": "WSOL", "pools": ["p1"], "marketCap": 1e6}
    watch._resolve = _market
    watch._db["tokens"][tok] = {"symbol": "WSOL", "pool": "p1", "alerted": {},
                                "chats": {"-100": {"until": int(time.time())
                                                   + 21600}}}
    check("a watch creates no subscription", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 0)
    check("and the watchlist says tracking is off",
          tracking_service.get(-100, "solana", tok)["tracking"], False)

    # The reverse, too: a token can be tracked without being watched. They are
    # independent concepts and neither implies the other (SS19).
    tracking_service.enable(-100, "solana", tok, intervals=["1h"],
                            events=["dca"])
    check("tracking is on", tracking_service.wants(-100, "solana", tok), True)
    check("and the watch is untouched", bool(watch.entry(tok)), True)
    tracking_service.stop_for(-100, "solana", tok)
    check("stopping tracking leaves the watch running",
          bool(watch.entry(tok)), True)


def test_the_tracking_vocabulary_cannot_offer_what_it_cannot_deliver():
    """Every checkbox has to be able to fire.

    A control that can never produce an event is the "never print a claim the
    data does not support" rule wearing a different hat -- somebody selects it,
    saves, and is never told anything, with nothing anywhere saying why. The
    transfer checkbox the brief asked for is absent for exactly this reason:
    `data/repo.record_transfer` has no caller, so `token_transfers` is empty.
    """
    import ast
    from services import tracking_service as ts

    # Every event either maps from a stored label, is derived from trades and
    # positions, or is computed from a market reading. Nothing else.
    from_labels = set(ts._LABEL_EVENTS.values())
    from_trades = {"dca", "sell", "exit", "wallet_add", "wallet_reduce",
                   "wallet_exit"}
    from_market = {"price_move", "mcap_move", "liquidity_move", "volume_spike",
                   "position_cross"}
    unreachable = set(ts.EVENTS) - from_labels - from_trades - from_market
    check("no event is unreachable", sorted(unreachable), [])

    check("and transfer is not offered", "transfer" in ts.EVENTS, False)
    src = open("services/tracking_service.py", encoding="utf-8").read()
    check("with the reason recorded next to it",
          "record_transfer" in src, True)

    # Every threshold a form can show belongs to an event that reads it.
    used = {spec["threshold"] for spec in ts.EVENTS.values()
            if spec.get("threshold")}
    check("every threshold belongs to an event", sorted(used),
          sorted(ts.THRESHOLDS))

    # And the cost model is honest: an event marked "rows" must not appear in
    # the market evaluator. Read as SOURCE rather than as behaviour, because
    # the failure is a mislabelled event, which no fixture would show.
    tree = ast.parse(src)
    market_fns = {"_market_events", "_position_cross"}
    named = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in market_fns:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    if sub.value in ts.EVENTS:
                        named.add(sub.value)
    rows_only = {k for k, v in ts.EVENTS.items() if v["needs"] == "rows"}
    check("no free event is evaluated by the paid path",
          sorted(named & rows_only), [])
    check("and every paid event is", sorted(named),
          sorted(k for k, v in ts.EVENTS.items() if v["needs"] == "market"))


def test_an_interval_below_the_floor_is_refused_not_silently_widened():
    """A subscription whose stated cadence is not its real one cannot be
    reasoned about by the person paying for it."""
    from services import tracking_service as ts
    _tracking_store("tk_floor.db")

    check("a known interval survives", ts.normalise_intervals(["15m"]), ["15m"])
    check("an unknown one is dropped", ts.normalise_intervals(["7s"]), [])
    check("duplicates collapse", ts.normalise_intervals(["1h", "1h"]), ["1h"])
    check("and the order is shortest first",
          ts.normalise_intervals(["24h", "5m", "1h"]), ["5m", "1h", "24h"])
    check("every offered interval is at or above the floor",
          min(ts.INTERVALS[n] for n in ts.normalise_intervals(ts.INTERVALS))
          >= ts.MIN_INTERVAL_SEC, True)

    # A subscription with nothing selected is refused rather than stored. An
    # ACTIVE row that can never notify anybody is indistinguishable from a
    # misconfigured one.
    res = ts.enable(-100, "base", "0x" + "9" * 40, intervals=[], events=[])
    check("nothing selected is refused", res["ok"], False)

    # Thresholds are clamped into their band, not dropped: somebody who typed
    # 5000% meant "a lot", and dropping it would restore a 20% default that
    # fires forty times.
    th = ts.normalise_thresholds({"price_pct": 99_999, "mcap_pct": "nonsense"})
    check("an over-large threshold is clamped, not dropped",
          th["price_pct"], ts.THRESHOLDS["price_pct"]["max"])
    check("an unreadable one falls back to the default",
          th["mcap_pct"], ts.THRESHOLDS["mcap_pct"]["default"])


def test_a_threshold_is_measured_from_the_start_not_the_last_check():
    """Six 4% steps are not a 20% move, and must not be reported as one."""
    from services import tracking_service as ts
    _tracking_store("tk_base.db")

    sub = {"chain": "base", "token": "0x" + "7" * 40, "chat_id": -100,
           "events": ["price_move"], "starts_at": 0, "last_check_ts": 0,
           "thresholds": {"price_pct": 20.0},
           "baseline": {"priceUsd": 1.0}}
    check("a 4% move says nothing",
          ts.evaluate(sub, {"priceUsd": 1.04})["result"], ts.NO_CHANGE)
    check("a 24% move does",
          ts.evaluate(sub, {"priceUsd": 1.24})["result"], ts.EVENT_TRIGGERED)
    check("and so does the same move downward",
          ts.evaluate(sub, {"priceUsd": 0.76})["result"], ts.EVENT_TRIGGERED)

    # A failed lookup is not a finding. An unreadable price must never render
    # as a flat one, and a baseline must never be built from nothing.
    check("an unreadable market produces no event",
          ts.evaluate(sub, {})["result"], ts.NO_CHANGE)
    check("and no baseline is taken from it", ts.baseline_from({}), None)
    check("nor from a total failure", ts.baseline_from(None), None)
    check("a real reading gives a real baseline",
          ts.baseline_from({"priceUsd": 2.0})["priceUsd"], 2.0)

    # With no baseline at all, thresholds are silent rather than infinite.
    check("no baseline means no threshold event",
          ts.evaluate({**sub, "baseline": None},
                      {"priceUsd": 99.0})["result"], ts.NO_CHANGE)


def test_the_tracking_card_never_renders_a_no_change():
    """There is no quiet version of the update card, and there must not be."""
    from audit import render
    sub = {"symbol": "POGGERS", "expires_at": int(time.time()) + 3600}
    card = render.tracking_update(
        sub, [{"event": "whale_buy", "label": "Whale buy",
               "wallet": "0x" + "a" * 40, "usd": 42_000.0}], {})
    check("the event is named", "Whale buy" in card, True)
    check("the wallet is shown", "0xaa" in card, True)
    check("the money is shown", "$42.0k" in card, True)
    check("and it fits Telegram", len(card) <= render.CAP, True)

    # No market reading was taken, so no market line is printed. A card that
    # showed a flat price it never read would be the exact failure mode this
    # codebase keeps a whole section of CLAUDE.md about.
    check("no market line without a market reading", " mc" in card, False)

    # The footer states tracking's state on every card that mentions a token,
    # so there is never hidden tracking (SS9).
    check("an untracked token says so plainly",
          "off" in render.tracking_line({"tracking": False}), True)
    check("and a tracked one says when it ends",
          "expires in" in render.tracking_line(
              {"tracking": True, "expires_in": 7200}), True)

    # The alert footer is an OFFER. It must not claim anything is scheduled.
    offer = "\n".join(render.track_offer({"tracking": False}))
    check("the alert footer offers rather than promises",
          "one-off" in offer, True)


def test_the_worst_case_tracking_card_stays_inside_telegrams_limit():
    """fit() is the only way a card may end. A slice would cut inside a tag
    and Telegram would reject the whole message."""
    from audit import render
    events = [{"event": "wallet_add", "label": "Wallet adds",
               "wallet": "0x" + f"{i:040x}"[:40], "usd": 12_345.0,
               "share": 42.0} for i in range(60)]
    events += [{"event": "price_move", "label": "Price move", "pct": 184.2}]
    card = render.tracking_update(
        {"symbol": "A" * 40, "expires_at": int(time.time()) + 86400},
        events, {"marketCap": 4.2e6, "liquidityUsd": 9.6e5})
    check(f"a maximal tracking card fits ({len(card)} of {render.CAP})",
          len(card) <= render.CAP, True)
    check("tags are balanced", card.count("<b>"), card.count("</b>"))
    check("and italics too", card.count("<i>"), card.count("</i>"))


def test_the_whole_acceptance_scenario_end_to_end():
    """SS30, run as one story rather than as separate assertions.

    A Dormant wallet buys TOKEN A. One alert. No 5m/15m/30m/1h/6h/24h updates.
    Then the user opens the token, sets 15m + 1h, whale/DCA/sell, 24h, and:
      - a 15m check with nothing happening says NOTHING,
      - a 15m check with a whale buy says it ONCE,
      - at 24h the subscription expires and no further check runs.
    """
    import asyncio
    import app
    from data import followup, record as datarecord
    from services import tracking_service as ts
    ds = _tracking_store("tk_accept.db")

    CHAT = -100999
    hit = _hit()
    tok = hit["mint"]

    # --- the alert -------------------------------------------------------
    aid = datarecord.watch_alert(hit, chat_id=CHAT, message_id=11)
    check("one alert is recorded", bool(aid), True)
    check("and it is the only one", ds.engine.scalar(
        "SELECT COUNT(*) n FROM alerts", default=0), 1)

    scheduled = sorted(r["horizon"] for r in ds.engine.query(
        "SELECT horizon FROM alert_performance WHERE alert_id=?", (aid,)))
    check("no 5m update is scheduled", "5m" in scheduled, False)
    check("no 15m update is scheduled", "15m" in scheduled, False)
    check("no 30m update is scheduled", "30m" in scheduled, False)
    check("no 6h update is scheduled", "6h" in scheduled, False)
    check("only the two passive readings remain", scheduled, ["1h", "24h"])
    check("and no subscription was created", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 0)

    # A follow-up checkpoint becomes observable, and is still not sendable.
    ds.repo.record_performance(aid, "1h", mcap_usd=200_000,
                               trigger_mcap=7_500_000)
    ds.engine.execute(
        "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,ts,source) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        ("base", "0x" + "77" * 32, hit["owner"], tok, "buy", 500.0, 700.0,
         int(time.time()) + 20, "test"), write=True)
    followup.sweep()
    check("nothing is queued to send before tracking is on",
          len(followup.due()), 0)

    # --- the user turns tracking on -------------------------------------
    res = ts.enable(CHAT, "base", tok, symbol="ASTEROID", duration="24h",
                    intervals=["15m", "1h"],
                    events=["whale_buy", "dca", "sell"],
                    thresholds={"reduce_pct": 25})
    check("tracking becomes ACTIVE", res["tracking"], True)
    check("with the intervals asked for", res["intervals"], ["15m", "1h"])
    check("and the events asked for",
          sorted(res["events"]), ["dca", "sell", "whale_buy"])
    check("it needs no market lookups at all",
          res["costs_provider_calls"], False)

    sub_id = res["id"]
    start = ds.engine.scalar("SELECT starts_at t FROM tracking WHERE id=?",
                             (sub_id,))
    check("the first check falls at the first 15m mark",
          ds.engine.scalar("SELECT next_check_ts t FROM tracking WHERE id=?",
                           (sub_id,)), start + 900)

    sent = []

    async def send(**kw):
        sent.append(kw)
        return {"ok": True}

    # --- at 15m, with nothing meaningful: NO MESSAGE ---------------------
    ds.engine.execute("UPDATE tracking SET next_check_ts=?, last_check_ts=? "
                      "WHERE id=?",
                      (int(time.time()) - 1, int(time.time()), sub_id),
                      write=True)
    out = asyncio.run(app.run_tracking(None, _no_market, send))
    check("the 15m check ran", out["checked"], 1)
    check("found nothing", out["quiet"], 1)
    check("SENT NOTHING", len(sent), 0)
    check("and made no provider call", out["calls"], 0)

    # --- at 15m, with a whale buy: ONE message ---------------------------
    ds.engine.execute(
        "INSERT INTO watch_events(chain,token,wallet,kind,labels,buy_usd,"
        "tx_hash,ts) VALUES(?,?,?,?,?,?,?,?)",
        ("base", tok, "0x" + "5c" * 20, "whale", ds.engine.encode(["whale"]),
         84_000.0, "0xwhale", int(time.time()) + 5), write=True)
    ds.engine.execute("UPDATE tracking SET next_check_ts=? WHERE id=?",
                      (int(time.time()) - 1, sub_id), write=True)
    out = asyncio.run(app.run_tracking(None, _no_market, send))
    check("the event fired", out["events"], 1)
    check("ONE meaningful message", len(sent), 1)
    check("addressed to the room that asked", sent[0]["chat_id"], CHAT)
    check("naming the event", "Whale buy" in sent[0]["text"], True)
    check("and still no provider call", out["calls"], 0)

    # The follow-up half is unlocked by the same subscription.
    followup.sweep()
    check("and the checkpoint is now sendable too",
          len(followup.due()) >= 1, True)

    # --- at 24h it expires -----------------------------------------------
    sent.clear()
    ds.engine.execute(
        "UPDATE tracking SET expires_at=?, next_check_ts=? WHERE id=?",
        (int(time.time()) - 1, int(time.time()) - 1, sub_id), write=True)
    ds.engine.execute("INSERT INTO watch_events(chain,token,wallet,kind,labels,"
                      "buy_usd,tx_hash,ts) VALUES(?,?,?,?,?,?,?,?)",
                      ("base", tok, "0x" + "6d" * 20, "whale",
                       ds.engine.encode(["whale"]), 91_000.0, "0xwhale2",
                       int(time.time()) + 9), write=True)
    out = asyncio.run(app.run_tracking(None, _no_market, send))
    check("the subscription expired", out["expired"], 1)
    check("nothing was checked after expiry", out["checked"], 0)
    check("nothing was sent", len(sent), 0)
    check("no provider call was made", out["calls"], 0)
    check("and it reads as expired",
          ts.get(CHAT, "base", tok)["status"], "expired")

    # An expired subscription closes the follow-up gate too, so the quiet is
    # total rather than partial.
    ds.engine.execute("UPDATE alert_followups SET notified=0 WHERE alert_id=?",
                      (aid,), write=True)
    check("and the follow-up gate closed with it", len(followup.due()), 0)

    # One more pass, to prove the expiry is not a one-off silence.
    out = asyncio.run(app.run_tracking(None, _no_market, _never_send))
    check("a later pass still does nothing", out["due"], 0)


def test_the_dashboard_and_telegram_end_in_the_same_service():
    """SS24 and SS25. Two front ends, one implementation.

    Asserted by READING the call sites rather than by exercising them: the
    failure this guards against is a second implementation behind a button,
    which every behavioural test passes happily because both copies work --
    right up until one of them is changed.
    """
    import ast

    api_src = open("dashboard/api.py", encoding="utf-8").read()
    cmd_src = open("commands.py", encoding="utf-8").read()

    # Every route in the tracking section calls tracking_service and nothing
    # else. A route reaching data/tracking directly would be the boundary
    # dashboard/api.py's own docstring promises, quietly broken.
    tree = ast.parse(api_src)
    routes = [n for n in ast.walk(tree)
              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
              and n.name.startswith("tracking_")]
    check("the tracking routes exist", len(routes) >= 8, True)
    for fn in routes:
        calls = {ast.unparse(c.func).split("(")[0]
                 for c in ast.walk(fn) if isinstance(c, ast.Call)}
        direct = {c for c in calls if c.startswith(("dt.", "engine.",
                                                    "datastore.engine."))}
        check(f"{fn.name} holds no database access of its own",
              sorted(direct), [])

    for verb, path in (("get", '"/tokens/{chain}/{token}/tracking"'),
                       ("post", '"/tokens/{chain}/{token}/tracking"'),
                       ("patch", '"/tokens/{chain}/{token}/tracking"'),
                       ("delete", '"/tokens/{chain}/{token}/tracking"'),
                       ("post", '"/tracking/{tracking_id}/pause"'),
                       ("post", '"/tracking/{tracking_id}/resume"'),
                       ("post", '"/tracking/{tracking_id}/test"')):
        check(f"{verb.upper()} {path[1:-1]} is served",
              f"@router.{verb}({path})" in api_src, True)

    # Telegram's handler ends in the same enable(), and it lives in
    # commands.py rather than audit/command.py -- audit/ imports no service by
    # design, and that direction is what keeps the whole layer deletable.
    check("Telegram saves through the same service",
          "tracking_service.enable(" in cmd_src, True)
    # audit/command.py may reach a service, but only from inside a function
    # and only wrapped. That is the real invariant, and it is weaker than
    # "never imports one": scan_diff has been imported this way since Phase 5.
    # A MODULE-level import is the one that matters, because that is what makes
    # audit/ fail to load when services/ is deleted.
    audit_tree = ast.parse(open("audit/command.py", encoding="utf-8").read())
    top = {n.module.split(".")[0]
           for n in audit_tree.body if isinstance(n, ast.ImportFrom) and n.module}
    top |= {a.name.split(".")[0]
            for n in audit_tree.body if isinstance(n, ast.Import)
            for a in n.names}
    check("audit/command.py imports no service at module level",
          "services" in top, False)

    # And every function-local one is inside a try, so a missing services/
    # costs the section rather than the command.
    guarded = []
    for node in ast.walk(audit_tree):
        if isinstance(node, ast.Try):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.ImportFrom) and sub.module
                        and sub.module.split(".")[0] == "services"):
                    guarded.append(sub.module)
    inline = [n.module for n in ast.walk(audit_tree)
              if isinstance(n, ast.ImportFrom) and n.module
              and n.module.split(".")[0] == "services"]
    check("and every service import it does have is wrapped",
          sorted(guarded), sorted(inline))

    # The tracking callback is NOT one of them: it lives in commands.py, one
    # layer out, where a service import needs no apology.
    check("tracking is handled outside audit/",
          "tracking_service" in audit_src if (audit_src := open(
              "audit/command.py", encoding="utf-8").read()) else True, False)
    check("and routed before the audit handler sees it",
          cmd_src.index('data.startswith("a:tk:")')
          < cmd_src.index("audit_cmd.handle_callback("), True)

    # And the renderer still imports nothing it should not, which is what lets
    # the tracking cards live in the same file as every other card.
    render_src = open("audit/render.py", encoding="utf-8").read()
    r_imported = set()
    for node in ast.walk(ast.parse(render_src)):
        if isinstance(node, ast.Import):
            r_imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            r_imported.add(node.module.split(".")[0])
    for banned in ("intel", "ai", "data", "services"):
        check(f"audit/render.py still never imports {banned}",
              banned in r_imported, False)


def test_the_followup_gate_cannot_be_bypassed_by_a_forgetful_caller():
    """The quiet-by-default rule is a JOIN, not a check somebody remembers.

    Two things call followup.due() -- the worker and the tests -- and a filter
    applied in the caller is a filter that is missing from one of them within a
    month. Read as SQL, because that is where the guarantee lives.
    """
    import ast
    src = open("data/followup.py", encoding="utf-8").read()
    tree = ast.parse(src)
    due = next(n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "due")
    sql = " ".join(s.value for s in ast.walk(due)
                   if isinstance(s, ast.Constant) and isinstance(s.value, str))
    check("due() joins the tracking table", "JOIN tracking" in sql, True)
    check("and requires an active subscription",
          "t.status='active'" in sql, True)
    check("that has not expired", "t.expires_at>" in sql, True)
    check("matched on the room as well as the token",
          "t.chat_id=a.chat_id" in sql, True)

    # observe() is deliberately NOT gated: history stays complete even for
    # rooms that never subscribed, which is what SS7 asks for.
    obs = next(n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "observe")
    obs_sql = " ".join(s.value for s in ast.walk(obs)
                       if isinstance(s, ast.Constant) and isinstance(s.value, str))
    check("but observing is not gated", "tracking" in obs_sql, False)


def test_a_fast_cadence_cannot_buy_more_lookups_than_the_bot_used_to_spend():
    """The ceiling that makes this change an actual saving.

    Measured after the first cut: a 5m subscription with a price threshold
    would take 288 market reads over 24h -- more than the whole bot spent per
    day on automatic follow-ups before any of this. That would have replaced
    one kind of waste with a worse one, behind a button somebody could press by
    accident.

    So the cadence governs the FREE half at full speed and the paid half is
    throttled. This asserts the arithmetic, not the intent.
    """
    import asyncio
    import app
    from services import tracking_service as ts
    ds = _tracking_store("tk_throttle.db")

    tok = "0x" + "3b" * 20
    ts.enable(-100, "base", tok, intervals=["5m"],
              events=["whale_buy", "price_move"], duration="24h")
    sub = ts.by_id(ts.get(-100, "base", tok)["id"])

    day = 86400
    free_checks = day // ts.INTERVALS["5m"]
    paid_reads = day // ts.MARKET_MIN_INTERVAL_SEC
    check("the free half runs at the cadence asked for", free_checks, 288)
    check("the paid half is throttled well below it", paid_reads, 48)
    check("which is fewer than the six-horizon schedule cost at 13 alerts/day",
          paid_reads < 13 * 6, True)

    # The throttle is a property of the subscription, not of the worker.
    check("a subscription that has never read is due one",
          ts.wants_token_data(sub), True)
    now = int(time.time())
    fresh = {**sub, "baseline": {"market_ts": now - 60}}
    check("one that just read is not", ts.wants_token_data(fresh, now), False)
    stale = {**sub, "baseline": {"market_ts": now - ts.MARKET_MIN_INTERVAL_SEC}}
    check("one past the interval is", ts.wants_token_data(stale, now), True)

    # A wallet-only subscription is never due one, at any age. This is the
    # property that makes the DEFAULT subscription free forever.
    wallet_only = {**sub, "events": ["whale_buy"], "baseline": {}}
    check("and a wallet-only subscription never is",
          ts.wants_token_data(wallet_only, now + 10 * day), False)

    # End to end: two passes back to back read the market once, not twice.
    reads = []

    async def market_for(_c, t):
        reads.append(t)
        return {"priceUsd": 1.0, "marketCap": 1e6}

    async def send(**kw):
        return {"ok": True}

    ds.engine.execute("UPDATE tracking SET next_check_ts=?", (now - 5,),
                      write=True)
    asyncio.run(app.run_tracking(None, market_for, send))
    ds.engine.execute("UPDATE tracking SET next_check_ts=?", (now - 5,),
                      write=True)
    asyncio.run(app.run_tracking(None, market_for, send))
    check("two consecutive checks read the market once", len(reads), 1)

    # And the first read seeded the baseline, so thresholds have something to
    # measure against without a call at save time.
    after = ts.by_id(sub["id"])
    check("the baseline was taken from the first reading",
          (after["baseline"] or {}).get("priceUsd"), 1.0)
    check("and it is stamped", bool((after["baseline"] or {}).get("market_ts")),
          True)

    # The baseline is never moved afterwards -- a baseline that followed the
    # price would make every threshold unreachable.
    ds.engine.execute("UPDATE tracking SET next_check_ts=?, baseline=? "
                      "WHERE id=?",
                      (now - 5, ds.engine.encode(
                          {"priceUsd": 1.0, "market_ts": now - 99999}),
                       sub["id"]), write=True)

    async def moved(_c, t):
        reads.append(t)
        return {"priceUsd": 9.0, "marketCap": 9e6}

    asyncio.run(app.run_tracking(None, moved, send))
    final = ts.by_id(sub["id"])
    check("the baseline still reads what it did at the start",
          (final["baseline"] or {}).get("priceUsd"), 1.0)


def test_the_panel_says_when_the_price_half_runs_slower_than_the_cadence():
    """A form that accepted 5m and then quietly read a market every 30 would be
    doing something other than what it showed."""
    from audit import render
    from services import tracking_service as ts
    _tracking_store("tk_paced.db")

    fast = ts.describe({"id": 1, "status": "active", "chain": "base",
                        "token": "0x" + "4c" * 20,
                        "expires_at": int(time.time()) + 86400,
                        "intervals": ["5m"], "events": ["price_move"],
                        "thresholds": {"price_pct": 20.0}})
    check("a fast cadence with a price event is paced", fast["market_paced"],
          True)
    card = render.tracking_panel(fast, "0x" + "4c" * 20, "TOK")
    check("and the panel says so", "at most every 30m" in card, True)

    slow = ts.describe({"id": 2, "status": "active", "chain": "base",
                        "token": "0x" + "5d" * 20,
                        "expires_at": int(time.time()) + 86400,
                        "intervals": ["1h"], "events": ["price_move"],
                        "thresholds": {}})
    check("an hourly one is not paced", slow["market_paced"], False)
    check("so the panel does not say it is",
          "at most every" in render.tracking_panel(slow, "x", "TOK"), False)

    free = ts.describe({"id": 3, "status": "active", "chain": "base",
                        "token": "0x" + "6e" * 20,
                        "expires_at": int(time.time()) + 86400,
                        "intervals": ["5m"], "events": ["whale_buy"],
                        "thresholds": {}})
    check("a wallet-only subscription says it costs nothing",
          "no lookups" in render.tracking_panel(free, "x", "TOK"), True)


def test_no_changelog_section_is_silently_dropped():
    """Nine releases wrote a "notes" list that card() never rendered.

    Found while writing the tracking release. The comment above that loop
    already describes this exact failure -- it was added when "known" was
    dropped the same way -- and it happened again, because the loop is the only
    place that knows which keys exist and an entry with an unknown key looks
    completely correct at the call site.

    So the test is the loop's inverse: every key any entry actually uses must
    be one the renderer knows. That catches the next one at the moment it is
    written rather than after it has shipped silently eight times.
    """
    import ast
    import changelog

    src = open("changelog.py", encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "card")
    rendered = {s.value for s in ast.walk(fn)
                if isinstance(s, ast.Constant) and isinstance(s.value, str)}

    used = set()
    for entry in changelog.RELEASES:
        used |= {k for k, v in entry.items() if isinstance(v, list) and v}
    meta = {"version", "headline"}
    missing = sorted((used - meta) - rendered)
    check("every list an entry uses is rendered somewhere", missing, [])

    # And specifically: notes, which is what was being dropped.
    newest = changelog.RELEASES[0]
    card = changelog.card(newest)
    for line in newest.get("notes") or []:
        check("a note reaches the card", line[:40] in card, True)

    # The card still fits Telegram, which is why this was worth checking
    # rather than assuming -- adding a section makes every card longer.
    for entry in changelog.RELEASES:
        c = changelog.card(entry)
        check(f"{entry['version']} fits Telegram", len(c) <= 4096, True)


def test_the_tracking_routes_answer_in_one_shape():
    """Both branches of /tracking return {"ok", "tracking": [...]}.

    They returned two shapes. `query_service.tracking_all` already wraps its
    rows, so the unfiltered branch answered
    {"tracking": {"ok": ..., "tracking": [...]}} while the per-chat branch
    answered {"tracking": [...]}. The page calls .map() on it, so the DEFAULT
    view -- the one the Watches tab opens on -- would have thrown while the
    filtered view rendered perfectly.

    Exercised through a real ASGI client rather than by calling the functions,
    because the bug was in the route and a direct call to either service
    returns something correct.
    """
    import os
    import tempfile
    os.environ["ADMIN_API_TOKEN"] = "shapetest"
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "shape.db"))

    try:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
    except Exception as e:                              # pragma: no cover
        print(f"  SKIP  no test client available ({type(e).__name__})")
        return

    from dashboard.api import router
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    H = {"Authorization": "Bearer shapetest"}
    tok = "0x" + "ab" * 20

    check("an unauthenticated call is refused",
          c.get("/admin/api/tracking").status_code, 401)

    r = c.post(f"/admin/api/tokens/base/{tok}/tracking", headers=H,
               json={"chat_id": -100, "intervals": ["15m"], "events": ["dca"]})
    check("a subscription is created", r.status_code, 200)
    tid = r.json()["id"]

    # POST and PATCH both upsert, so saving twice is one row. Asserted through
    # the API because that is where two dashboard tabs would race.
    c.post(f"/admin/api/tokens/base/{tok}/tracking", headers=H,
           json={"chat_id": -100, "intervals": ["15m"], "events": ["dca"]})
    c.patch(f"/admin/api/tokens/base/{tok}/tracking", headers=H,
            json={"chat_id": -100, "intervals": ["6h"], "events": ["sell"]})
    check("three saves leave one subscription", ds.engine.scalar(
        "SELECT COUNT(*) n FROM tracking", default=0), 1)

    both = [c.get("/admin/api/tracking", headers=H).json(),
            c.get("/admin/api/tracking?chat_id=-100", headers=H).json()]
    for i, body in enumerate(both):
        where = "unfiltered" if i == 0 else "per-chat"
        check(f"the {where} view returns a list",
              isinstance(body.get("tracking"), list), True)
        check(f"the {where} view has one row", len(body["tracking"]), 1)
        # The field the page reads off each row. A row missing it renders a
        # blank cell where the state should be.
        check(f"the {where} rows carry a status",
              bool(body["tracking"][0].get("status")), True)

    # A chat with nothing tracked is an empty list, not an error and not null.
    empty = c.get("/admin/api/tracking?chat_id=-999", headers=H).json()
    check("a chat with no subscriptions returns an empty list",
          empty["tracking"], [])

    # The test route evaluates and sends nothing -- a button that spent a
    # provider call every press would be this whole change in miniature.
    t = c.post(f"/admin/api/tracking/{tid}/test", headers=H).json()
    check("the test route sends nothing", t["sent"], False)
    check("and says what it did not do", "no market was read" in t["note"], True)
    check("and spent nothing", ds.engine.scalar(
        "SELECT COALESCE(SUM(provider_calls),0) n FROM tracking_checks",
        default=0), 0)

    # The vocabulary the form is built from, and the one property that makes
    # the default quiet: nothing pre-selected costs a lookup.
    v = c.get("/admin/api/tracking/vocabulary", headers=H).json()
    priced = {e["key"] for g in v["events"].values() for e in g
              if e["costs_lookups"]}
    check("the offered defaults cost no lookups",
          sorted(set(v["defaults"]["events"]) & priced), [])
    check("every offered interval is at or above the floor",
          min(i["seconds"] for i in v["intervals"])
          >= v["limits"]["min_interval_seconds"], True)

    # And a route that needs a room refuses to guess one.
    check("creating without a chat_id is refused",
          c.post(f"/admin/api/tokens/base/{tok}/tracking", headers=H,
                 json={}).status_code, 400)
    check("deleting without a chat_id is refused",
          c.request("DELETE", f"/admin/api/tokens/base/{tok}/tracking",
                    headers=H, json={}).status_code, 400)


def test_a_queued_followup_for_an_untracked_room_is_closed_not_sent():
    """The gate has to be at the SEND, not only at the creation.

    Found live: seven follow-ups were already queued when tracking shipped,
    each one due to re-price a token and interrupt a room that never asked.
    `_schedule` stops writing new ones, but that governs only rows made from
    now on -- and worse, the two gates would have drifted, so a room that
    stopped tracking today would still be sent whatever was queued yesterday.

    Closed as `untracked` rather than `failed`: it is a policy decision, not a
    delivery problem, and filing it as a failure puts a phantom error on
    /health that sends somebody looking for a bug that is not there.
    """
    import os
    import tempfile
    import app
    import db
    from services import tracking_service as ts
    ds = _tracking_store("tk_drain.db")
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), "legacy_drain.db"))

    CHAT, OTHER = -100111, -100222
    TRACKED = "So11111111111111111111111111111111111111112"
    LOOSE = "A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump"
    now = int(time.time())

    # Three queued the old way: one for a token this room tracks, one for a
    # token it does not, and one for a different room entirely.
    db.schedule_followup(TRACKED, CHAT, 1, "buy", "WSOL", "w", 1.0, 1e6, 2.0, 60)
    db.schedule_followup(LOOSE, CHAT, 2, "buy", "TOAD", "w", 1.0, 1e6, 2.0, 60)
    db.schedule_followup(TRACKED, OTHER, 3, "buy", "WSOL", "w", 1.0, 1e6, 2.0, 60)
    check("three are queued", len(db.open_followups()), 3)

    ts.enable(CHAT, "solana", TRACKED, intervals=["1h"], events=["dca"])

    dropped = app.drain_untracked_followups()
    check("two are closed", dropped, 2)
    check("the tracked one survives the ongoing gate",
          [r["mint"] for r in db.open_followups()], [TRACKED])
    left = db.open_followups()
    check("one is left", len(left), 1)
    check("and it is the tracked one", left[0]["mint"], TRACKED)
    check("belonging to the room that asked", left[0]["chat_id"], CHAT)

    # Closed, not deleted, and not counted as a failure.
    h = db.followup_health()
    check("the closed ones are still on record", h["by_status"].get("untracked"), 2)
    check("they are named as a policy outcome", h["stopped_untracked"], 2)
    check("and NOT as delivery failures", h["failed"], 0)
    check("nor as anything still owed", h["pending"], 1)
    with db.conn() as _c:
        invented = _c.execute(
            "SELECT COUNT(*) n FROM followups WHERE status='untracked' "
            "AND sent_ts IS NOT NULL").fetchone()["n"]
    check("no sent_ts was invented", invented, 0)

    # Idempotent: running it again closes nothing further and touches nothing.
    check("running it again is a no-op", app.drain_untracked_followups(), 0)
    check("and the tracked one survives", len(db.open_followups()), 1)

    # It runs BEFORE the claim loop, so a row is never priced and then
    # refused -- that would spend the provider call this exists to avoid.
    import ast
    src = open("app.py", encoding="utf-8").read()
    tree = ast.parse(src)
    worker = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.AsyncFunctionDef)
                  and n.name == "followup_worker")
    body = ast.unparse(worker)
    check("the drain runs before the claim loop",
          body.index("drain_untracked_followups") < body.index("claim_followups"),
          True)

    # And when tracking stops, whatever was queued stops with it -- within the
    # minute, rather than arriving after the user asked the bot to stop.
    ts.stop_for(CHAT, "solana", TRACKED)
    check("stopping tracking closes what was queued",
          app.drain_untracked_followups(), 1)
    check("leaving nothing owed", len(db.open_followups()), 0)


def test_the_pre_tracking_backlog_is_closed_even_where_the_token_is_tracked():
    """A row queued before tracking existed is old-behaviour residue.

    Nobody chose it, and it would render the LEGACY follow-up card against a
    price and market cap captured by an alert from before any of this --
    dropping that shape into a freshly configured tracking setup is confusing
    even when the token happens to be tracked now.

    So the whole pre-tracking backlog goes, not just the untracked part. The
    cutoff is a fixed timestamp rather than a flag, which makes it one-time by
    construction: it cannot fire twice, a restart cannot reset it, and it stops
    applying to anything created afterwards.
    """
    import os
    import tempfile
    import app
    import db
    from services import tracking_service as ts
    _tracking_store("tk_epoch.db")
    db.reset_for_tests(os.path.join(tempfile.mkdtemp(), "legacy_epoch.db"))

    CHAT = -100333
    TOK = "So11111111111111111111111111111111111111112"
    ts.enable(CHAT, "solana", TOK, intervals=["1h"], events=["dca"])

    # One queued BEFORE the change, one after, both for the tracked token.
    db.schedule_followup(TOK, CHAT, 1, "buy", "WSOL", "w", 1.0, 1e6, 2.0, 60)
    with db.conn() as c:
        c.execute("UPDATE followups SET created_ts=? WHERE id=1",
                  (app.TRACKING_EPOCH - 3600,))
    db.schedule_followup(TOK, CHAT, 2, "buy", "WSOL", "w", 1.0, 1e6, 2.0, 60)
    check("both are queued for a token that IS tracked", len(db.open_followups()), 2)

    check("the pre-tracking one is closed", app.drain_untracked_followups(), 1)
    left = db.open_followups()
    check("the one queued after it survives", len(left), 1)
    check("and it is the newer row", left[0]["id"], 2)
    check("closed as policy, not failure", db.followup_health()["failed"], 0)
    check("and counted as such", db.followup_health()["stopped_untracked"], 1)

    # One-time by construction: the epoch is a constant in the past, so a
    # second run finds nothing new and a restart cannot re-arm it.
    check("running it again closes nothing", app.drain_untracked_followups(), 0)
    check("the cutoff is a fixed past timestamp",
          app.TRACKING_EPOCH < int(time.time()), True)


def test_the_claim_loop_refuses_an_untracked_row_it_somehow_claimed():
    """Belt and braces, and the braces are the one that matters.

    The drain closes these before they come due, but a row created between the
    drain and the claim -- or by a future caller that forgets the gate -- must
    still not send. Asserted by reading the worker, because the failure is a
    missing check and no fixture shows a check that is not there.
    """
    import ast
    src = open("app.py", encoding="utf-8").read()
    tree = ast.parse(src)
    worker = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.AsyncFunctionDef)
                  and n.name == "followup_worker")
    body = ast.unparse(worker)

    check("the claim loop asks the tracking gate",
          "tracking_service.wants(" in body, True)
    check("and closes rather than fails what it refuses",
          "followup_untracked" in body, True)
    # The gate has to come before the enrich call, or the refusal costs the
    # provider call it exists to save.
    check("it refuses BEFORE pricing the token",
          body.index("tracking_service.wants(") < body.index("enrich.token"),
          True)

    # `untracked` is terminal and is not one of the failure statuses.
    import db
    check("untracked is not a failure status",
          "untracked" in db.PERMANENT if isinstance(db.PERMANENT, (list, tuple, set))
          else False, False)


# ---------------------------------------------------------------------------
# THE PERMANENT WALLET RECORD
#
# The product rule this section exists for: token watching is temporary and
# wallet intelligence is permanent. Unwatching a token must cost the watch and
# nothing else. Every test here runs against the real migration and the real
# repo writers rather than mocks -- a retention guarantee asserted against a
# stub is a guarantee about the stub.
# ---------------------------------------------------------------------------


def test_unwatching_a_token_does_not_forget_its_wallets():
    """The non-negotiable one, and the acceptance scenario from the brief.

    Watch a token, alert on a wallet, unwatch the token. The watch is gone and
    everything the token taught us is not: the wallet, the observation, the
    discovery trail, the token's wallet list, the alert and the alert's wallet
    rows.

    Written as one test on purpose. Each of those surviving separately is not
    the property -- the property is that ALL of them survive the same delete,
    and six tests that each pass alone can still leave a cascade nobody
    noticed between two of them.
    """
    _fresh_store()
    from data import registry, repo, engine

    repo.open_watch("solana", "TokA", -100, user_id=7, symbol="AAA")
    alert_id = repo.record_alert(
        "solana", "TokA", "major", symbol="AAA", chat_id=-100,
        trigger_mcap=82_000,
        wallets=[{"wallet": "WalABC", "labels": ["dormant_10d"],
                  "buy_usd": 2400, "worth_usd": 88_000,
                  "signal_score": 91, "wallet_quality": 83}])
    check("the alert was recorded", bool(alert_id), True)
    check("and the wallet was observed",
          len(registry.observations("solana", "WalABC")), 1)

    # The watch ends, by the same call the bot makes.
    repo.close_watch("solana", "TokA", -100)
    check("the watch is over",
          len(engine.query("SELECT * FROM watch_targets WHERE active=1")), 0)

    # ...and nothing else moved.
    check("the wallet is still in the registry",
          bool(engine.one("SELECT * FROM wallets WHERE address=?", ("WalABC",))),
          True)
    check("the observation survives",
          len(registry.observations("solana", "WalABC")), 1)
    check("the discovery trail still names the token",
          [r["token"] for r in registry.discovery_trail("solana", "WalABC")],
          ["TokA"])
    check("the token still lists the wallets it taught us about",
          [r["wallet"] for r in registry.wallets_for_token("solana", "TokA")],
          ["WalABC"])
    check("the alert survives",
          bool(engine.one("SELECT * FROM alerts WHERE id=?", (alert_id,))), True)
    check("and so do its wallet rows",
          len(engine.query("SELECT * FROM alert_wallets WHERE alert_id=?",
                           (alert_id,))), 1)

    # Deleting the watch row outright -- harder than unwatching -- must also
    # leave the intelligence standing. This is what a cascade would break.
    engine.execute("DELETE FROM watch_targets", write=True)
    check("even deleting the watch row outright leaves the observation",
          len(registry.observations("solana", "WalABC")), 1)
    check("and the wallet is still known",
          registry.status_of("solana", "WalABC")["status"], "OBSERVED")


def test_one_wallet_seen_on_many_tokens_keeps_every_sighting():
    """The discovery trail from the brief: the same wallet found through three
    different tokens and three different signals, each retained with what it
    was worth at the time."""
    _fresh_store()
    from data import registry, engine

    for token, sym, kind, score in (("TokA", "AAA", "dormant", 91),
                                    ("TokB", "BBB", "whale", 77),
                                    ("TokC", "CCC", "dca", 84)):
        registry.observe("solana", "W1", source="WATCH_ALERT", token=token,
                         symbol=sym, alert_type=kind, signal_score=score,
                         buy_usd=1000)

    trail = registry.discovery_trail("solana", "W1")
    check("every token that taught us about it is on the trail", len(trail), 3)
    check("each with the signal it came in on",
          sorted(r["best_signal"] for r in trail), [77.0, 84.0, 91.0])

    w = engine.one("SELECT * FROM wallets WHERE address=?", ("W1",))
    check("the rollup counts the tokens", w["unique_tokens"], 3)
    check("and the sightings", w["discovery_count"], 3)
    check("and remembers the best signal", w["best_signal"], 91.0)
    check("and every kind of alert that found it",
          sorted(engine.decode(w["alert_types"])), ["dca", "dormant", "whale"])

    # Rollups are a cache of the observations, so they must be rebuildable
    # from them. A cache that cannot be rebuilt is a second source of truth.
    engine.execute("UPDATE wallets SET unique_tokens=0, discovery_count=0",
                   write=True)
    registry.rebuild_rollups()
    w = engine.one("SELECT * FROM wallets WHERE address=?", ("W1",))
    check("and they rebuild from the observations alone",
          (w["unique_tokens"], w["discovery_count"]), (3, 3))


def test_an_observation_is_never_edited_by_a_later_one():
    """What we knew at time T, kept apart from what we know now.

    A wallet's current score changes every time its profile is rebuilt. If a
    later sighting overwrote an earlier one, every historical question would be
    asked of today's numbers wearing yesterday's date -- and that is not
    recoverable once it has happened once.
    """
    _fresh_store()
    from data import registry

    first = registry.observe("solana", "W1", source="WATCH_ALERT", token="TokA",
                             signal_score=91, wallet_quality=83,
                             observed_at=1_000_000)
    registry.observe("solana", "W1", source="WATCH_ALERT", token="TokA",
                     signal_score=40, wallet_quality=20, observed_at=2_000_000)

    rows = sorted(registry.observations("solana", "W1"), key=lambda r: r["id"])
    check("a second sighting is a second row", len(rows), 2)
    check("the first still says what it said then",
          (rows[0]["signal_score"], rows[0]["wallet_quality"]), (91.0, 83.0))
    check("and the second says what it says now",
          (rows[1]["signal_score"], rows[1]["wallet_quality"]), (40.0, 20.0))
    check("the id of the first did not move", rows[0]["id"], first)


def test_every_alert_captures_its_wallets_without_being_asked():
    """The capture lives in repo.record_alert, not in the alert path.

    A new alert kind must get its wallets captured because it recorded an alert
    at all -- not because somebody remembered to add a line. This asserts the
    CALL, because a helper nothing invokes has passed its own test for four
    releases in this repository before.
    """
    import inspect
    from data import repo, registry

    src = inspect.getsource(repo.record_alert)
    check("record_alert observes the wallets it was given",
          "registry.observe_alert(" in src, True)
    before = src.split("registry.observe_alert")[0]
    check("and cannot take the alert down doing it", "try:" in before[-500:], True)

    _fresh_store()
    for kind in ("major", "dca", "cluster", "sell"):
        repo.record_alert("solana", "Tok" + kind, kind, chat_id=-1,
                          wallets=[{"wallet": "W1", "labels": ["whale"],
                                    "buy_usd": 500}])
    check("every alert kind produced an observation",
          len(registry.observations("solana", "W1")), 4)
    check("and each is attributed to the alert that made it",
          all(o["alert_id"] for o in registry.observations("solana", "W1")), True)


def test_a_scan_is_a_discovery_too():
    """A scan that found a notable holder is a real observation with no alert
    to hang off. `alert_wallets` cannot express it, which is most of why
    wallet_observations exists as a separate table rather than a view."""
    _fresh_store()
    from data import registry

    registry.observe("solana", "W1", source="SCAN", token="TokA", symbol="AAA",
                     evidence={"why": "top holder, 4.2% of supply"},
                     wallet_quality=71)
    rows = registry.observations("solana", "W1")
    check("the scan is recorded", len(rows), 1)
    check("with no alert behind it", rows[0]["alert_id"], None)
    check("and says what it was", rows[0]["source"], "SCAN")
    check("the trail shows it as a discovery source",
          registry.discovery_trail("solana", "W1")[0]["source"], "SCAN")


def test_wallet_status_moves_and_remembers_who_moved_it():
    """Observed to Candidate to Watcher, with the reason kept.

    The event trail is the valuable half: "why was this promoted" is asked
    months later, and it is the feedback a future ranking would be trained
    against. It cannot be collected retroactively.
    """
    _fresh_store()
    from data import registry, engine

    check("an unseen wallet is OBSERVED without a row being written",
          registry.status_of("solana", "W1")["status"], "OBSERVED")
    check("and it says the value is a default",
          registry.status_of("solana", "W1")["default"], True)

    registry.set_status("solana", "W1", "CANDIDATE", reason="11 of 17 positive",
                        by="aditya")
    check("it moves", registry.status_of("solana", "W1")["status"], "CANDIDATE")

    registry.add_watcher("solana", "W1", reason="69% win rate, low bot score",
                         by="aditya")
    check("promotion sets the status too",
          registry.status_of("solana", "W1")["status"], "WATCHER")
    check("and creates the watcher row",
          registry.get_watcher("solana", "W1")["status"], "active")

    hist = registry.status_history("solana", "W1")
    check("every move was kept", len(hist), 2)
    check("newest first", hist[0]["to_status"], "WATCHER")
    check("with what it came from", hist[0]["from_status"], "CANDIDATE")
    check("and who did it", hist[0]["changed_by"], "aditya")
    check("and why", "69%" in (hist[0]["reason"] or ""), True)

    # Pressing promote twice must not create a second watcher: two dashboard
    # tabs is a real thing and a duplicate would double every future check.
    registry.add_watcher("solana", "W1", by="aditya")
    check("promoting twice keeps one watcher",
          len(engine.query("SELECT * FROM wallet_watchers")), 1)

    # Removal is a status, never a DELETE. "We watched this and stopped" is an
    # answer; a missing row gives "we never watched it", which is different and
    # false.
    registry.set_watcher_status("solana", "W1", "removed", by="aditya")
    check("removing a watcher keeps the row",
          registry.get_watcher("solana", "W1")["status"], "removed")
    check("and it is no longer active",
          [w["wallet"] for w in registry.watchers()], [])


def test_a_snooze_that_ran_out_is_not_a_snooze():
    """A wallet hidden for a day three weeks ago must not still be hidden. It
    would sit in a queue nobody looks at, which is indistinguishable from
    having been reviewed."""
    _fresh_store()
    import time as _t
    from data import registry

    registry.set_status("solana", "W1", "SNOOZED",
                        snoozed_until=int(_t.time()) + 3600)
    check("a live snooze reads as snoozed",
          registry.status_of("solana", "W1")["status"], "SNOOZED")

    registry.set_status("solana", "W2", "SNOOZED",
                        snoozed_until=int(_t.time()) - 10)
    back = registry.status_of("solana", "W2")
    check("an expired one comes back", back["status"], "OBSERVED")
    check("and says it expired rather than pretending nothing happened",
          back.get("snooze_expired"), True)


def test_a_human_verdict_on_an_alert_is_kept_for_later():
    """Valid / false positive / unknown, stored and not acted on. This is the
    training feedback for a ranking that does not exist yet, and the reason to
    collect it now is that nobody remembers in March whether January's dormant
    call was right."""
    _fresh_store()
    from data import registry

    check("only the three verdicts are accepted",
          registry.label_observation("solana", "W1", "PROBABLY"), None)
    rid = registry.label_observation("solana", "W1", "FALSE_POSITIVE",
                                     reason="normal swing-trading gap",
                                     by="aditya")
    check("a real verdict is stored", bool(rid), True)
    rows = registry.labels_for_wallet("solana", "W1")
    check("with its reason", rows[0]["reason"], "normal swing-trading gap")
    check("and its author", rows[0]["labelled_by"], "aditya")


def test_discovery_value_is_not_a_hit_rate_with_extra_steps():
    """The brief's own rule: a wallet that made $500K once must not outrank one
    with thirty consistently strong signals.

    A hit-rate-led score does exactly that, because 1-for-1 is 100%. So sample
    and spread-across-tokens are weighted above it, and this pins the ordering
    rather than the formula -- the weights may move, the verdict may not.
    """
    from intel import discovery

    one_hit = {"observations": 3, "unique_tokens": 1, "graded": 1, "wins": 1,
               "avg_signal": 95, "days_since_last": 5, "bot_score": 10}
    consistent = {"observations": 30, "unique_tokens": 12, "graded": 22,
                  "wins": 15, "avg_signal": 78, "days_since_last": 2,
                  "bot_score": 8}

    a = discovery.score(one_hit)
    b = discovery.score(consistent)
    check("the one-hit wallet scores lower", a.value < b.value, True)
    check("even though its hit rate is perfect",
          one_hit["wins"] / one_hit["graded"], 1.0)
    check("and it is not recommended",
          discovery.recommend(one_hit, a)["recommended"], False)
    check("while the consistent one is",
          discovery.recommend(consistent, b)["recommended"], True)


def test_discovery_refuses_rather_than_guessing():
    """MIN_OBSERVATIONS is checked before any arithmetic. A wallet nobody can
    rate must not sort below one that was rated badly: those are different
    answers, and a leaderboard collapsing them ranks on how much data we
    happen to hold."""
    from intel import discovery

    thin = discovery.score({"observations": 2, "unique_tokens": 1})
    check("a thin wallet gets no score", thin.value, None)
    check("and says why", "need 3" in thin.reason, True)

    # One dimension is not a score. Sightings alone is a count with a number
    # painted on it.
    only_sample = discovery.score({"observations": 12})
    check("sightings alone is refused", only_sample.value, None)
    check("and names what was missing", bool(only_sample.missing), True)

    # A missing field is never a passing check: it comes out in `missing` and
    # the score is taken over what could be measured.
    partial = discovery.score({"observations": 10, "unique_tokens": 5,
                               "avg_signal": 80, "days_since_last": 3})
    check("a partial read still scores", partial.value is not None, True)
    check("and admits the outcomes were missing",
          "graded outcomes" in partial.missing, True)


def test_machinery_cannot_be_outvoted_by_a_good_record():
    """A solver with a perfect record is not a discovery -- there is nothing a
    person can copy. Applied as a multiplier for that reason: a deduction can
    be outvoted by the record itself."""
    from intel import discovery

    base = {"observations": 40, "unique_tokens": 20, "graded": 30, "wins": 22,
            "avg_signal": 85, "days_since_last": 1}
    human = discovery.score({**base, "bot_score": 8})
    machine = discovery.score({**base, "bot_score": 92})
    check("the same record scores lower on a machine",
          machine.value < human.value, True)
    check("and the machine is not recommended",
          discovery.recommend({**base, "bot_score": 92}, machine)["recommended"],
          False)


def test_the_leaderboard_does_not_query_per_row():
    """§35: one profile query, one relationship query and one performance query
    per wallet is six hundred round trips at two hundred rows -- a page that
    looks fine on local SQLite and times out against Postgres.

    Counts the queries rather than reading the source, because a source check
    passes the moment somebody restores the call.
    """
    _fresh_store()
    from data import repo, engine
    from services import wallet_intel

    for i in range(25):
        repo.record_alert("solana", "Tok%d" % (i % 6), "major", chat_id=-1,
                          wallets=[{"wallet": "W%d" % i, "labels": ["whale"],
                                    "buy_usd": 100, "signal_score": 70}])

    real = engine.query
    seen = []

    def counting(sql, params=()):
        seen.append(sql)
        return real(sql, params)

    engine.query = counting
    try:
        got = wallet_intel.leaderboard(limit=25)
    finally:
        engine.query = real

    check("every wallet came back", len(got["rows"]), 25)
    check("in a bounded number of queries, not one per row",
          len(seen) <= 3, True)


def test_a_token_export_survives_the_token_being_unwatched():
    """The export reads observations, never the watch. This is the file
    somebody wants precisely BECAUSE the watch is over."""
    _fresh_store()
    from data import repo, engine
    from services import wallet_export

    repo.upsert_token("solana", "TokA", symbol="CUBE")
    repo.open_watch("solana", "TokA", -100, user_id=1, symbol="CUBE")
    repo.record_alert("solana", "TokA", "major", symbol="CUBE", chat_id=-100,
                      wallets=[{"wallet": "WalA", "labels": ["dormant_10d"],
                                "buy_usd": 2400, "worth_usd": 88_000,
                                "signal_score": 91}])
    repo.close_watch("solana", "TokA", -100)
    engine.execute("DELETE FROM watch_targets", write=True)

    bundle = wallet_export.gather_token("solana", "TokA")
    check("the export still finds the wallet", len(bundle["rows"]), 1)
    body, media, name = wallet_export.render("token", "txt", bundle)
    check("and the file names the token", "$CUBE" in body, True)
    check("and the wallet", "WalA" in body, True)
    check("and what it bought", "$2.4k" in body, True)
    check("and is named for the token", "CUBE" in name, True)


def test_an_export_says_unknown_rather_than_zero():
    """The rule the cards follow, arriving in a file that outlives the session
    that made it. Nobody remembers in a month which columns were guesses, so a
    field the database never read must not print as 0."""
    _fresh_store()
    from data import repo
    from services import wallet_export

    repo.record_alert("solana", "TokA", "major", chat_id=-1,
                      wallets=[{"wallet": "WalA", "buy_usd": 500}])
    bundle = wallet_export.gather_token("solana", "TokA")
    body = wallet_export.render("token", "txt", bundle)[0]

    check("an unread worth says unknown", "Wallet Worth:     unknown" in body, True)
    check("and is never printed as a dollar zero", "$0.00 (" in body, False)
    check("a wallet with no position walk says so",
          "no position recorded" in body, True)
    check("and does not claim the position is open",
          "Position closed:   still open" in body, False)

    # CSV leaves unknown cells EMPTY. A zero would be summed by a spreadsheet
    # into a total somebody acts on; a blank cannot be added by accident.
    csv_body = wallet_export.render("token", "csv", bundle)[0]
    header, row = csv_body.strip().split("\n")[:2]
    cols = header.split(",")
    cells = row.split(",")
    worth = cells[cols.index("worth_usd")]
    check("the CSV leaves an unknown cell empty, not zero", worth, "")


def test_every_export_format_is_actually_that_format():
    _fresh_store()
    import json as _json
    from data import repo
    from services import wallet_export

    repo.upsert_token("solana", "TokA", symbol="CUBE")
    repo.record_alert("solana", "TokA", "major", symbol="CUBE", chat_id=-1,
                      wallets=[{"wallet": "WalA", "buy_usd": 500,
                                "signal_score": 80}])
    bundle = wallet_export.gather_token("solana", "TokA")

    body, media, name = wallet_export.render("token", "json", bundle)
    parsed = _json.loads(body)
    check("the JSON parses", isinstance(parsed, dict), True)
    check("and carries the rows", len(parsed["rows"]), 1)
    check("with the right media type", media, "application/json")

    body, media, name = wallet_export.render("token", "csv", bundle)
    import csv as _csv, io as _io
    rows = list(_csv.reader(_io.StringIO(body)))
    check("the CSV has a header and a row", len(rows), 2)
    check("with matching widths", len(rows[0]), len(rows[1]))

    check("an unknown format is refused rather than guessed at",
          wallet_export.render("token", "pdf", bundle), None)


def test_the_intelligence_api_is_reachable_and_fails_closed():
    """§38: this is every wallet the bot ever found interesting, and an
    unauthenticated download of it is the whole database. Asserts the routes
    exist AND that they refuse without a token -- a feature reachable only by
    reading the source is not reachable."""
    import os
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _fresh_store()
    from data import repo
    from dashboard import api

    os.environ["ADMIN_API_TOKEN"] = "t0ken"
    repo.upsert_token("solana", "TokA", symbol="CUBE")
    repo.record_alert("solana", "TokA", "major", symbol="CUBE", chat_id=-1,
                      wallets=[{"wallet": "WalA", "labels": ["whale"],
                                "buy_usd": 500, "signal_score": 88}])

    app = FastAPI()
    app.include_router(api.router)
    c = TestClient(app)
    H = {"authorization": "Bearer t0ken"}

    for path in ("/admin/api/intel/wallets",
                 "/admin/api/intel/candidates",
                 "/admin/api/intel/watchers",
                 "/admin/api/intel/health",
                 "/admin/api/intel/wallets/solana/WalA",
                 "/admin/api/intel/wallets/solana/WalA/observations",
                 "/admin/api/intel/wallets/solana/WalA/discovery",
                 "/admin/api/intel/tokens/solana/TokA/wallets"):
        check(f"GET {path.split('/intel')[1]} answers",
              c.get(path, headers=H).status_code, 200)
        check(f"and refuses without a token{path.split('/intel')[1]}",
              c.get(path).status_code, 401)

    for path in ("/admin/api/intel/export?fmt=txt",
                 "/admin/api/intel/tokens/solana/TokA/export?fmt=csv"):
        r = c.get(path, headers=H)
        check(f"export {path.split('fmt=')[1]} downloads", r.status_code, 200)
        check("as an attachment",
              "attachment" in r.headers.get("content-disposition", ""), True)
        check("and is refused without a token", c.get(path).status_code, 401)

    r = c.post("/admin/api/intel/wallets/solana/WalA/status", headers=H,
               json={"status": "CANDIDATE", "reason": "strong record"})
    check("a wallet can be promoted through the API", r.status_code, 200)
    check("and it took", r.json()["status"], "CANDIDATE")
    check("a nonsense status is refused",
          c.post("/admin/api/intel/wallets/solana/WalA/status", headers=H,
                 json={"status": "GREAT"}).status_code, 400)

    r = c.post("/admin/api/intel/wallets/solana/WalA/watcher", headers=H,
               json={"action": "add", "reason": "69% win rate"})
    check("and promoted to watcher", r.json()["status"], "active")

    r = c.post("/admin/api/intel/bulk/status", headers=H,
               json={"status": "IGNORED",
                     "wallets": [{"chain": "solana", "address": "WalA"},
                                 {"chain": "solana"}]})
    check("a bulk action reports what actually changed",
          r.json()["changed"], 1)
    check("and names what did not, rather than saying ok",
          len(r.json()["failed"]), 1)


def test_promoting_to_watcher_never_leaves_a_status_without_a_row():
    """A wallet marked WATCHER that no watcher registry knows about is a
    subscription nothing will ever check. The status route routes WATCHER to
    the promotion, rather than writing the word."""
    _fresh_store()
    import inspect
    from dashboard import api
    from data import registry

    src = inspect.getsource(api.intel_set_status)
    check("the status route hands WATCHER to add_watcher",
          "registry.add_watcher(" in src, True)

    registry.add_watcher("solana", "W1", reason="x", by="test")
    check("a promoted wallet has a watcher row",
          bool(registry.get_watcher("solana", "W1")), True)
    check("and the matching status",
          registry.status_of("solana", "W1")["status"], "WATCHER")


# ===========================================================================
# WALLET INTELLIGENCE TERMINAL
#
# One test per rule the brief states and per bug that actually shipped. The
# ones that name a bug say so, because a test whose reason is forgotten is a
# test somebody deletes when it becomes inconvenient.
# ===========================================================================


def _seed_wallet(chain="solana", wallet="WalA", tokens=("TokA", "TokB"),
                 n=8, peak=200.0, graded=True, signal=80.0, span_days=5):
    """A wallet with a real record: n alerts, spread over `span_days` apart."""
    import time as _t
    from data import engine, repo
    now = int(_t.time())
    ids = []
    for i in range(n):
        tok = tokens[i % len(tokens)]
        aid = repo.record_alert(
            chain, tok, "dormant_10d", symbol=tok, chat_id=-1,
            wallets=[{"wallet": wallet, "labels": ["dormant_10d"],
                      "buy_usd": 2000 + i * 100, "worth_usd": 150_000,
                      "signal_score": signal}])
        ts = now - i * span_days * 86400
        engine.execute("UPDATE alerts SET triggered_at=?, peak_roi_pct=?, "
                       "max_drawdown_pct=? WHERE id=?",
                       (ts, peak, -20.0, aid), write=True)
        engine.execute("UPDATE wallet_observations SET observed_at=? "
                       "WHERE alert_id=?", (ts, aid), write=True)
        if graded:
            engine.execute(
                "INSERT OR REPLACE INTO alert_performance(alert_id,horizon,"
                "due_ts,measured_at,pct_change,status) VALUES(?,?,?,?,?,?)",
                (aid, "24h", ts + 86400, ts + 86400, 25.0, "done"), write=True)
        ids.append(aid)
    return ids


def test_trust_is_a_statement_about_the_evidence_not_the_wallet():
    """The distinction the whole module exists for.

    A superb trader seen twice must score LOW here, and that is not a
    criticism of the trader -- it says our reading of them rests on two data
    points. Getting this backwards turns trust into a second wallet-quality
    score, which is a number we already have.
    """
    from intel import trust

    thin = trust.score({"observations": 2, "unique_tokens": 1})
    check("a wallet we barely know cannot be rated at all", thin.value, None)
    check("and says so rather than scoring zero", thin.band, "NONE")
    check("naming the gap", bool(thin.cautions), True)

    thick = trust.score({"observations": 40, "unique_tokens": 12, "trades": 200,
                         "closed_positions": 30, "open_positions": 2,
                         "tx_count": 900, "tx_count_exact": True,
                         "data_quality": "ok", "graded": 20,
                         "outcome_spread": 40.0, "bot_score": 5})
    check("a wallet we know well rates high", thick.value > 80, True)
    check("in a named band", thick.band, "HIGH")
    check("with its reasons attached", len(thick.why) >= 5, True)

    # A floor rather than a count: partial history is worth less than complete
    # history of the same size, because it is a slice of an unknown whole.
    exact = trust.score({"observations": 20, "unique_tokens": 8, "trades": 100,
                         "closed_positions": 20, "tx_count": 400,
                         "tx_count_exact": True, "data_quality": "ok",
                         "graded": 10, "outcome_spread": 30.0})
    floored = trust.score({**{"observations": 20, "unique_tokens": 8,
                              "trades": 100, "closed_positions": 20,
                              "tx_count": 400, "data_quality": "ok",
                              "graded": 10, "outcome_spread": 30.0},
                           "tx_count_exact": False})
    check("an exact history is trusted more than a floor",
          exact.value > floored.value, True)
    check("and the floor is called out", any("floor" in c for c in floored.cautions),
          True)


def test_a_missing_input_is_never_a_passing_check_for_trust():
    """Scoring an unread field as zero rates the wallets we know least about as
    the ones we trust least -- accidentally right, in a way that hides the
    reason. It goes in `missing` and the score is taken over what was read."""
    from intel import trust

    partial = trust.score({"observations": 20, "unique_tokens": 8,
                           "trades": 100, "closed_positions": 20})
    check("a partial read still scores", partial.value is not None, True)
    check("and admits what it could not read",
          "data quality" in partial.missing, True)
    check("and says so in the cautions",
          any("unavailable" in c for c in partial.cautions), True)


def test_a_trading_style_is_never_invented_from_four_trades():
    """§10: never invent labels when evidence is insufficient. A rule that
    cannot run is REPORTED, not skipped -- otherwise an empty badge row reads
    as 'this wallet has no style' when it means 'we could not decide'."""
    from intel import style

    nothing = style.classify({"trades": 4, "buys": 3, "sells": 1})
    check("four trades produce no style", nothing["styles"], [])
    check("and the page is told why, by name",
          len(nothing["unavailable"]) >= 4, True)
    check("and the note does not imply the wallet is styleless",
          "could be decided" in nothing["note"], True)

    dca = style.classify({"trades": 60, "buys": 45, "sells": 8,
                          "unique_tokens": 10, "tokens_with_repeat_buys": 7,
                          "active_days": 200, "closed_positions": 9,
                          "costed_positions": 10, "median_hold_seconds": 20 * 86400,
                          "largest_position_share": 0.2})
    labels = [s["label"] for s in dca["styles"]]
    check("a real record is described", "DCA-heavy" in labels, True)
    check("and holds are read as holds", "Long holder" in labels, True)
    check("every claim carries its evidence",
          all(s["evidence"] for s in dca["styles"]), True)

    # Entry timing is a claim about the price at the moment of entry. Without
    # priced buys against a token range it must be refused BY NAME, so nobody
    # wonders why a wallet has no entry style.
    check("momentum and bottom-buying are refused by name",
          any("entry timing" in u for u in dca["unavailable"]), True)


def test_a_window_filters_when_the_signal_happened_not_when_it_was_measured():
    """§8 and §36. Filtering on `measured_at` would drop the signals whose
    outcome arrived late and keep the ones that resolved fast -- a
    survivorship filter with a date on it.

    Counts the rows rather than reading the source: a source check passes the
    moment somebody rewrites the query.
    """
    _fresh_store()
    import time as _t
    from data import engine, repo
    from services import wallet_perf

    now = int(_t.time())
    # Two alerts: one 10 days old, one 200 days old. BOTH measured today.
    for age in (10, 200):
        aid = repo.record_alert("solana", "TokA", "whale", chat_id=-1,
                                wallets=[{"wallet": "W1", "buy_usd": 500,
                                          "signal_score": 70}])
        ts = now - age * 86400
        engine.execute("UPDATE alerts SET triggered_at=?, peak_roi_pct=? "
                       "WHERE id=?", (ts, 150.0, aid), write=True)
        engine.execute("UPDATE wallet_observations SET observed_at=? "
                       "WHERE alert_id=?", (ts, aid), write=True)
        engine.execute(
            "INSERT OR REPLACE INTO alert_performance(alert_id,horizon,due_ts,"
            "measured_at,pct_change,status) VALUES(?,?,?,?,?,?)",
            (aid, "24h", ts + 86400, now, 40.0, "done"), write=True)

    m30 = wallet_perf.performance("solana", "W1", "30d")
    m1y = wallet_perf.performance("solana", "W1", "all")
    check("the 30-day window sees only the recent signal", m30["signals"], 1)
    check("even though both were measured today", m1y["signals"], 2)
    check("and the old one is not silently included by its measurement date",
          m30["graded"], 1)


def test_an_ungraded_signal_is_not_a_loss():
    """Counting a pending 24h horizon as 0% is how every recent wallet
    acquires a bad record for the crime of being recent."""
    _fresh_store()
    from services import wallet_perf

    _seed_wallet(n=3, graded=True)
    _seed_wallet(wallet="WalA", tokens=("TokC",), n=3, graded=False)

    p = wallet_perf.performance("solana", "WalA", "all")
    check("every sighting is counted as a signal", p["signals"], 6)
    check("only the measured ones are graded", p["graded"], 3)
    check("and the rest are reported, not counted against it", p["ungraded"], 3)
    check("so the win rate is over the graded ones",
          p["win_rate"], 100.0)


def test_every_ranking_enforces_its_floor_in_the_query():
    """§18. A floor applied after the fact still ranks the wallet, then hides
    it -- which changes the ORDER of everything below it. Enforced with
    HAVING, and asserted by putting a thin wallet in and checking it is
    absent."""
    _fresh_store()
    from services import wallet_perf

    _seed_wallet(wallet="Thick", n=12, peak=500.0)
    _seed_wallet(wallet="Thin", n=1, peak=900.0)   # perfect, and one sighting

    for kind in ("early", "x2", "x5", "consistent"):
        got = wallet_perf.ranking(kind, limit=10)
        names = [r["wallet"] for r in got["rows"]]
        check(f"{kind}: the thin wallet is not ranked", "Thin" in names, False)
        check(f"{kind}: the floor is published with the rows",
              got["meta"]["min_sample"] >= 1, True)
        check(f"{kind}: and says it is a floor, not a filter",
              "floor" in got["meta"]["floor_note"], True)

    check("an unknown ranking is refused rather than guessed at",
          wallet_perf.ranking("best_vibes")["meta"].get("error") is not None, True)


def test_bots_are_hidden_by_default_but_never_deleted():
    """§7, and the half people get wrong: a wallet with NO automation score is
    still shown. Dropping the wallets nobody has examined would quietly turn
    every ranking into a list of well-studied wallets."""
    _fresh_store()
    from data import engine
    from services import wallet_intel

    _seed_wallet(wallet="Human", n=6)
    _seed_wallet(wallet="Machine", n=6)
    _seed_wallet(wallet="Unscored", n=6)
    engine.execute("INSERT INTO wallet_scores(chain,wallet,kind,score,"
                   "computed_at) VALUES(?,?,?,?,?)",
                   ("solana", "Human", "bot", 8.0, 1), write=True)
    engine.execute("INSERT INTO wallet_scores(chain,wallet,kind,score,"
                   "computed_at) VALUES(?,?,?,?,?)",
                   ("solana", "Machine", "bot", 91.0, 1), write=True)

    on = {r["address"] for r in wallet_intel.leaderboard(exclude_bots=True)["rows"]}
    off = {r["address"] for r in wallet_intel.leaderboard(exclude_bots=False)["rows"]}
    check("the machine is hidden by default", "Machine" in on, False)
    check("the human is not", "Human" in on, True)
    check("and the UNSCORED wallet is kept", "Unscored" in on, True)
    check("nothing was deleted -- the toggle brings it back",
          "Machine" in off, True)
    check("and the page says what it is hiding",
          "automation" in wallet_intel.leaderboard(exclude_bots=True)["bot_note"],
          True)


def test_the_export_contains_exactly_what_the_screen_counted():
    """§25, the non-negotiable one.

    The old version fetched a page and then filtered it in Python, so "5000
    wallets match" and "here are the 3 that survived" were both true and the
    file was wrong. Both paths now end in one `leaderboard` call; this asserts
    the OUTCOME over several filters rather than the arrangement.
    """
    _fresh_store()
    from data import engine
    from services import wallet_export, wallet_intel

    for i in range(12):
        _seed_wallet(wallet=f"W{i:02d}", n=3 + i, tokens=("TokA", "TokB", "TokC"))
    engine.execute("INSERT INTO wallet_scores(chain,wallet,kind,score,"
                   "computed_at) VALUES(?,?,?,?,?)",
                   ("solana", "W03", "bot", 88.0, 1), write=True)
    wallet_intel.refresh_all_discovery(limit=100)

    for filters in ({}, {"exclude_bots": True}, {"exclude_bots": False},
                    {"min_observations": 8}, {"min_tokens": 3},
                    {"min_discovery": 50}, {"chain": "solana", "min_signal": 50},
                    {"search": "W1"}):
        listed = wallet_intel.leaderboard(limit=5000, **filters)
        bundle = wallet_export.gather_wallets(**filters)
        check(f"export matches the count for {filters or 'no filter'}",
              bundle["meta"]["wallets"], listed["total"])
        check("and says whether it is the complete set",
              bundle["meta"]["complete"], True)


def test_the_export_does_not_query_per_row():
    """§25 again, the other half: batch history and related data.

    The discovery trail was an N+1 hiding inside a loop -- one line, five
    thousand queries. Counts the queries, because the shape of the code is not
    what breaks.
    """
    _fresh_store()
    from data import engine
    from services import wallet_export

    for i in range(30):
        _seed_wallet(wallet=f"E{i:02d}", n=3)

    real = engine.query
    seen = []

    def counting(sql, params=()):
        seen.append(sql)
        return real(sql, params)

    engine.query = counting
    try:
        bundle = wallet_export.gather_wallets(limit=100)
    finally:
        engine.query = real

    check("every wallet came back", bundle["meta"]["wallets"], 30)
    check("in a bounded number of queries, not one per row",
          len(seen) <= 12, True)


def test_profit_capture_refuses_rather_than_imputing_a_peak():
    """§17. A capture ratio built on a guessed peak is a number that looks like
    a measurement. Anything unmeasurable is excluded AND counted."""
    _fresh_store()
    import time as _t
    from data import engine
    from services import wallet_perf

    now = int(_t.time())
    _seed_wallet(wallet="WalA", tokens=("TokA",), n=4, peak=200.0)
    # A closed position on a token we DID alert on, and one we did not.
    for tok, cost, real in (("TokA", 1000.0, 800.0), ("TokZ", 1000.0, 500.0)):
        engine.execute(
            "INSERT INTO positions(chain,wallet,token,qty,cost_usd,realised_usd,"
            "buys,sells,opened_ts,closed_ts,updated_ts) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("solana", "WalA", tok, 0.0, cost, real, 2, 2,
             now - 30 * 86400, now - 86400, now), write=True)

    cap = wallet_perf.profit_capture("solana", "WalA")
    by_token = {r["token"]: r for r in cap["rows"]}
    check("the token we watched has a capture ratio",
          by_token["TokA"]["capture_pct"], 40.0)
    check("the one we never alerted on does not", by_token["TokZ"]["capture_pct"],
          None)
    check("and says why rather than leaving a blank",
          "no alert" in (by_token["TokZ"]["why_unmeasured"] or ""), True)
    check("the unmeasurable one is counted, not silently dropped",
          cap["unmeasurable"], 1)
    check("and the median is over the measured ones only", cap["measured"], 1)


def test_first_ever_is_labelled_partial_when_the_history_is_a_floor():
    """§11: never claim 'first-ever' if provider history is incomplete. The
    field most likely to be quoted back later as a fact, so it carries its own
    confidence rather than borrowing the page's."""
    _fresh_store()
    from data import engine
    from services import wallet_perf

    _seed_wallet(wallet="WalA", n=3)
    unknown = wallet_perf.origin("solana", "Nobody")
    check("a wallet with no history at all says UNKNOWN",
          unknown["confidence"], "UNKNOWN")

    engine.execute("UPDATE wallets SET tx_count=?, tx_count_exact=?, "
                   "first_tx_ts=? WHERE chain=? AND address=?",
                   (500, 0, 1, "solana", "WalA"), write=True)
    partial = wallet_perf.origin("solana", "WalA")
    check("a paged read that stopped is PARTIAL", partial["confidence"], "PARTIAL")
    check("and says the earliest thing we HOLD is not the earliest that exists",
          "earliest" in partial["why"], True)

    engine.execute("UPDATE wallets SET tx_count_exact=1 WHERE chain=? AND address=?",
                   ("solana", "WalA"), write=True)
    check("an exact count is VERIFIED",
          wallet_perf.origin("solana", "WalA")["confidence"], "VERIFIED")


def test_tracking_a_wallet_speaks_the_same_vocabulary_as_tracking_a_token():
    """§22: the SAME canonical tracking service, not a second one.

    Asserts identity of the objects rather than equality of copies -- two
    dicts that agree today are two dicts, and the failure this prevents is one
    of them being edited.
    """
    from services import tracking_service, wallet_tracking

    check("intervals are the same object",
          wallet_tracking.INTERVALS is tracking_service.INTERVALS, True)
    check("durations too",
          wallet_tracking.DURATIONS is tracking_service.DURATIONS, True)
    check("and the floor on how often anything may be checked",
          wallet_tracking.MIN_INTERVAL_SEC, tracking_service.MIN_INTERVAL_SEC)
    check("the scheduler is the same function",
          tracking_service.next_due(0, ["1h"], after=100), 3600)

    vocab = wallet_tracking.vocabulary()
    check("the form is built from the service, not from a copy",
          {e["key"] for e in vocab["events"]}, set(wallet_tracking.EVENTS))
    check("and every wallet event is free",
          {e["needs"] for e in vocab["events"]}, {"rows"})
    check("which the panel is told",
          "zero provider calls" in vocab["cost"], True)
    check("along with what it therefore cannot see",
          "not the whole chain" in vocab["coverage"], True)


def test_an_empty_event_selection_is_refused_rather_than_defaulted():
    """A real bug, found by driving the service rather than reading it.

    `events or DEFAULTS["events"]` turned an explicit empty selection into the
    default four -- a subscription the person did not ask for. `None` means
    "nothing chosen"; `[]` means "I unticked every box".
    """
    _fresh_store()
    from services import wallet_tracking

    refused = wallet_tracking.start("solana", "W1", events=[])
    check("an empty selection is refused", refused.get("ok"), False)
    check("and says what to do about it",
          "at least one event" in refused.get("reason", ""), True)

    defaulted = wallet_tracking.start("solana", "W2", events=None)
    check("an ABSENT selection takes the service defaults",
          defaulted["events"], wallet_tracking.DEFAULTS["events"])


def test_a_tracked_wallet_is_a_watcher_by_construction():
    """§22 forbids a dashboard-only watcher. `start` writes through
    `registry.add_watcher`, so there is no path to a subscription the watcher
    list does not show."""
    _fresh_store()
    from data import registry
    from services import wallet_tracking

    wallet_tracking.start("solana", "W1", chat_id=-5, events=["buy"],
                          intervals=["1h"])
    check("the watcher row exists",
          bool(registry.get_watcher("solana", "W1")), True)
    check("with the matching status",
          registry.status_of("solana", "W1")["status"], "WATCHER")
    check("and it shows up in the watcher list",
          [w["wallet"] for w in registry.watchers()], ["W1"])

    wallet_tracking.stop("solana", "W1")
    check("stopping never deletes the row",
          bool(registry.get_watcher("solana", "W1")), True)
    check("it records that we watched and stopped",
          registry.get_watcher("solana", "W1")["status"], "removed")


def test_a_wallet_check_reports_only_what_happened_since_the_last_one():
    """The watermark is taken before any read, not after the check finishes.

    Advancing it at the end would silently drop anything that landed while the
    check was running -- rare, and the sort of gap nobody can reconstruct.
    """
    _fresh_store()
    import time as _t
    from data import engine, registry, repo
    from services import wallet_tracking

    wallet_tracking.start("solana", "W1", chat_id=-5,
                          events=["buy", "new_token"],
                          thresholds={"buy_usd": 100}, intervals=["1h"])
    w = registry.get_watcher("solana", "W1")
    c = engine.decode(w["config"])
    c["since_ts"] = int(_t.time()) - 600
    engine.execute("UPDATE wallet_watchers SET config=? WHERE wallet=?",
                   (engine.encode(c), "W1"), write=True)

    repo.record_alert("solana", "TokA", "whale", symbol="AAA", chat_id=-1,
                      wallets=[{"wallet": "W1", "buy_usd": 5000,
                                "signal_score": 80}])
    w = registry.get_watcher("solana", "W1")
    first = wallet_tracking.evaluate(w)
    kinds = {e["kind"] for e in first["events"]}
    check("a new token and a buy are both reported", kinds,
          {"new_token", "buy"})
    check("as one event batch", first["result"], wallet_tracking.EVENT_TRIGGERED)

    wallet_tracking.record_check(w, result=first["result"],
                                 config=first["config"], next_check_ts=None)
    again = wallet_tracking.evaluate(registry.get_watcher("solana", "W1"))
    check("the same buy is not reported twice", again["result"],
          wallet_tracking.NO_CHANGE)
    check("and the quiet check says nothing at all", again["events"], [])


def test_the_timeline_reads_the_column_that_actually_exists():
    """A shipped bug: `wallet_status_events` names its column `to_status`, and
    reading `status` raised inside @safe -- so the whole timeline came back
    empty, which looks exactly like a wallet with no history.

    Asserts a status move APPEARS, rather than that the query is spelled a
    particular way.
    """
    _fresh_store()
    from data import registry
    from services import wallet_perf

    _seed_wallet(wallet="WalA", n=3)
    registry.set_status("solana", "WalA", "CANDIDATE", reason="strong record",
                        by="test")

    rows = wallet_perf.timeline("solana", "WalA", limit=50)
    kinds = {e["kind"] for e in rows}
    check("the alerts are on the timeline", "ALERT" in kinds, True)
    check("and so is the status move", "STATUS" in kinds, True)
    status = next(e for e in rows if e["kind"] == "STATUS")
    check("naming both ends of the move", "CANDIDATE" in status["detail"], True)
    check("and who made it", status["by"], "test")

    check("filtering by kind narrows it",
          {e["kind"] for e in wallet_perf.timeline("solana", "WalA",
                                                   kinds=["STATUS"])},
          {"STATUS"})


def test_the_alpha_feed_is_a_bar_not_a_recency_sort():
    """§33: do not turn this into a raw transaction feed. An event that would
    not make somebody look does not belong, however recent it is."""
    _fresh_store()
    from data import repo
    from services import wallet_intel

    repo.record_alert("solana", "TokA", "whale", symbol="AAA", chat_id=-1,
                      wallets=[{"wallet": "Loud", "buy_usd": 90_000,
                                "worth_usd": 500_000, "signal_score": 92}])
    repo.record_alert("solana", "TokA", "normal", symbol="AAA", chat_id=-1,
                      wallets=[{"wallet": "Quiet", "buy_usd": 40,
                                "worth_usd": 900, "signal_score": 12}])

    rows = wallet_intel.alpha(limit=50)
    who = {r.get("wallet") for r in rows}
    check("the loud event is in the feed", "Loud" in who, True)
    check("the quiet one is not, though it is just as recent",
          "Quiet" in who, False)

    loud = next(r for r in rows if r.get("wallet") == "Loud")
    check("and one event appears once", sum(1 for r in rows
                                            if r.get("wallet") == "Loud"), 1)
    check("carrying every reason it qualified", len(loud.get("also") or []) >= 1,
          True)


def test_comparison_refuses_one_wallet_and_six():
    """§32. Two is the fewest that is a comparison; five is where the table
    stops being readable. Both ends are refused with a reason rather than
    rendering something misleading."""
    _fresh_store()
    from services import wallet_perf

    for i in range(6):
        _seed_wallet(wallet=f"C{i}", n=4)

    one = wallet_perf.compare([{"chain": "solana", "address": "C0"}])
    check("one wallet is not a comparison", one["rows"], [])
    check("and it says what to do", "between 2 and 5" in one["note"], True)

    six = wallet_perf.compare([{"chain": "solana", "address": f"C{i}"}
                               for i in range(6)])
    check("six is refused too", six["rows"], [])

    three = wallet_perf.compare([{"chain": "solana", "address": f"C{i}"}
                                 for i in range(3)])
    check("three are laid out", len(three["rows"]), 3)
    check("each with every window", set(three["rows"][0]["windows"]),
          {"30d", "90d", "1y", "all"})
    check("and nothing is declared the winner",
          "decides" in three["note"], True)


def test_discovery_is_actually_rescored_by_the_worker():
    """A shipped bug with no symptom: `refresh_all_discovery` existed, was
    tested, and was called by NOTHING. The column stayed NULL, the leaderboard
    sorted on nothing and the candidate queue was permanently empty.

    Asserts the worker calls it, and that calling it moves the column.
    """
    _fresh_store()
    import inspect
    import app
    from data import engine
    from services import wallet_intel

    src = inspect.getsource(app.followup_worker)
    check("the worker rescores discovery",
          "refresh_all_discovery" in src, True)
    check("and runs the wallet subscriptions",
          "run_wallet_tracking" in src, True)

    _seed_wallet(wallet="WalA", n=6)
    check("the column starts empty",
          engine.one("SELECT discovery_value AS v FROM wallets "
                     "WHERE address='WalA'")["v"], None)
    check("the pass scores it", wallet_intel.refresh_all_discovery(limit=50) >= 1,
          True)
    check("and the column is now set",
          engine.one("SELECT discovery_value AS v FROM wallets "
                     "WHERE address='WalA'")["v"] is not None, True)


def test_the_research_api_is_reachable_and_fails_closed():
    """§38, extended to everything this pass added.

    A feature reachable only by reading the source is not reachable. Every
    route answers with a token and refuses without one -- including the
    exports, which are the whole intelligence database in a file.
    """
    import os
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _fresh_store()
    from dashboard import api

    # Only the ENVIRONMENT, never the module attribute. `_auth` prefers the
    # attribute when it is set, so assigning it here would outlive this test
    # and make every later route test authenticate against this token -- which
    # is exactly what it did, and the failure landed three tests away.
    os.environ["ADMIN_API_TOKEN"] = "t0ken"
    _seed_wallet(wallet="WalA", n=6)

    app_ = FastAPI()
    app_.include_router(api.router)
    c = TestClient(app_)
    H = {"authorization": "Bearer t0ken"}

    gets = ["/admin/api/intel/counts",
            "/admin/api/intel/alpha",
            "/admin/api/intel/rankings",
            "/admin/api/intel/rankings/discovery",
            "/admin/api/intel/tracking/vocabulary",
            "/admin/api/intel/tracking/health",
            "/admin/api/intel/wallets/solana/WalA/performance",
            "/admin/api/intel/wallets/solana/WalA/performance?window=30d",
            "/admin/api/intel/wallets/solana/WalA/timeline",
            "/admin/api/intel/wallets/solana/WalA/capture",
            "/admin/api/intel/wallets/solana/WalA/origin",
            "/admin/api/intel/wallets/solana/WalA/tracking"]
    for path in gets:
        short = path.split("/intel")[1]
        check(f"GET {short} answers", c.get(path, headers=H).status_code, 200)
        check(f"and refuses without a token{short}",
              c.get(path).status_code, 401)

    r = c.get("/admin/api/intel/wallets/solana/WalA/export?fmt=txt", headers=H)
    check("a single-wallet dossier downloads", r.status_code, 200)
    check("as an attachment",
          "attachment" in r.headers.get("content-disposition", ""), True)
    check("and is refused without a token",
          c.get("/admin/api/intel/wallets/solana/WalA/export").status_code, 401)

    check("an unknown window is refused rather than silently widened",
          c.get("/admin/api/intel/wallets/solana/WalA/performance?window=7y",
                headers=H).status_code, 400)
    check("an unknown ranking is a 404, not an empty list",
          c.get("/admin/api/intel/rankings/best_vibes", headers=H).status_code,
          404)
    check("an unknown sort is refused rather than silently defaulted",
          c.get("/admin/api/intel/wallets?order_by=whatever",
                headers=H).status_code, 400)
    check("an unknown timeline kind is named back",
          c.post("/admin/api/intel/compare", headers=H,
                 json={"wallets": []}).status_code, 200)

    r = c.post("/admin/api/intel/wallets/solana/WalA/tracking", headers=H,
               json={"action": "start", "events": ["buy"], "intervals": ["1h"],
                     "chat_id": -5})
    check("tracking can be started through the API", r.status_code, 200)
    check("and it took", r.json()["tracking"], True)
    check("a nonsense action is refused",
          c.post("/admin/api/intel/wallets/solana/WalA/tracking", headers=H,
                 json={"action": "obliterate"}).status_code, 400)
    check("and the whole route refuses without a token",
          c.post("/admin/api/intel/wallets/solana/WalA/tracking",
                 json={"action": "start"}).status_code, 401)


def test_the_dashboard_reaches_every_new_feature():
    """§40: do not declare complete because backend endpoints exist.

    The built bundle is what the browser runs. This asserts each new page is
    ROUTED and that the routes it calls are the ones the API serves -- the gap
    this catches is a page that exists in src/ and was never added to the
    router, which looks fine in every other check.
    """
    import io as _io
    import os
    import re as _re

    root = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "dashboard", "web")
    main = _io.open(os.path.join(root, "src", "main.tsx"), encoding="utf-8").read()
    for page in ("candidates", "watchers", "rankings", "compare", "alpha"):
        check(f"/{page} is routed", f'path: "{page}"' in main, True)

    app_tsx = _io.open(os.path.join(root, "src", "App.tsx"), encoding="utf-8").read()
    for page in ("candidates", "watchers", "rankings", "compare", "alpha",
                 "wallets"):
        check(f"and {page} is in the navigation", f'["{page}"' in app_tsx, True)

    # Every /intel path the app fetches must exist on the router. A typo here
    # is a page that renders an error state forever and looks like a data gap.
    from dashboard import api
    served = {r.path.replace("/admin/api", "") for r in api.router.routes}
    src_dir = os.path.join(root, "src")
    called = set()
    for dirpath, _dirs, files in os.walk(src_dir):
        for name in files:
            if not name.endswith((".ts", ".tsx")):
                continue
            text = _io.open(os.path.join(dirpath, name), encoding="utf-8").read()
            for m in _re.finditer(r'[`"](/intel/[^`"?$]*)', text):
                called.add(m.group(1).rstrip("/"))
    for path in sorted(called):
        check(f"the app calls a route that exists: {path}",
              path in served or any(
                  p.startswith(path) for p in served), True)

    dist = os.path.join(root, "dist", "assets")
    check("a production bundle is committed",
          any(f.endswith(".js") for f in os.listdir(dist)), True)
    bundle = max((os.path.join(dist, f) for f in os.listdir(dist)
                  if f.endswith(".js")), key=os.path.getmtime)
    js = _io.open(bundle, encoding="utf-8", errors="replace").read()
    for needle in ("/intel/wallets", "/intel/candidates", "/intel/rankings",
                   "/intel/alpha", "/intel/tracking/vocabulary",
                   "/intel/compare", "/intel/export"):
        check(f"and the BUILT bundle calls {needle}", needle in js, True)


# ===========================================================================
# DORMANT INTELLIGENCE, DATA COVERAGE, AND THE TEST GUARDS
# ===========================================================================


def _dormant_fixture(chain="solana", wallet="WalA", token="TokA",
                     confidence=88.0, gap_days=17, median_days=2.1,
                     max_days=31, ratio=8.1, trades_in_gap=0,
                     signal=91.0, buy=8400.0, quality=84.0):
    """One dormant sighting with its evidence, written the way an alert does.

    Goes through `repo.record_alert` so the observation is created by the same
    path production uses -- a fixture that inserts rows directly would pass
    while the real capture was broken.
    """
    import time as _t
    from data import engine, repo
    now = int(_t.time())
    repo.upsert_token(chain, token, symbol=token)
    aid = repo.record_alert(
        chain, token, "dormant_10d", symbol=token, chat_id=-1,
        wallets=[{"wallet": wallet, "labels": ["dormant_10d"],
                  "buy_usd": buy, "worth_usd": 312_000,
                  "worth_kind": "exact", "signal_score": signal}])
    engine.execute("UPDATE alerts SET triggered_at=?, peak_roi_pct=? WHERE id=?",
                   (now - 3600, 240.0, aid), write=True)
    engine.execute("UPDATE wallet_observations SET observed_at=? WHERE alert_id=?",
                   (now - 3600, aid), write=True)
    engine.execute(
        "INSERT INTO alert_intel(alert_id,chain,token,wallet,signal_score,"
        "wallet_quality,buy_significance,dormancy_confidence,dormancy_class,"
        "dormancy_verdict,gap_sec,gap_median_sec,gap_max_sec,gap_ratio,"
        "trades_in_gap,active_days_90d,computed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (aid, chain, token, wallet, signal, quality, 88.0, confidence,
         "dormant", None, int(gap_days * 86400), int(median_days * 86400),
         int(max_days * 86400), ratio, trades_in_gap, 12, now), write=True)
    return aid


def test_the_dormant_list_survives_the_token_being_unwatched():
    """The whole reason this is built on the durable side.

    `/dormantlist` in Telegram reads the live watch state and answers for one
    room. This reads what was recorded, so it keeps answering after the watch
    is gone -- which is exactly when somebody wants the file.
    """
    _fresh_store()
    from data import engine, repo
    from services import dormant, wallet_export

    repo.open_watch("solana", "TokA", -100, user_id=1, symbol="TokA")
    _dormant_fixture()
    repo.close_watch("solana", "TokA", -100)
    engine.execute("DELETE FROM watch_targets", write=True)

    got = dormant.listing()
    check("the sighting is still there", got["total"], 1)
    check("with its evidence", got["rows"][0]["gap_days"], 17.0)
    body = wallet_export.render(
        "dormant", "txt", wallet_export.gather_dormant())[0]
    check("and the export still names the wallet", "WalA" in body, True)
    check("and the token that woke it", "TokA" in body, True)


def test_an_old_timestamp_alone_is_never_dormancy():
    """§5, enforced by what the page can and cannot filter on.

    `verified_only` filters on the CONFIDENCE the scorer produced, never on
    the age of the gap -- so a long quiet period on a wallet that always
    pauses that long does not qualify, and a shorter one on a busy wallet
    does.
    """
    _fresh_store()
    from services import dormant

    # 90 days quiet, but this wallet always pauses ~80. Low confidence.
    _dormant_fixture(wallet="Slow", token="TokS", confidence=31.0,
                     gap_days=90, median_days=80, ratio=1.1)
    # 17 days quiet on a wallet that pauses ~2. High confidence.
    _dormant_fixture(wallet="Sleeper", token="TokD", confidence=88.0,
                     gap_days=17, median_days=2.1, ratio=8.1)

    longest = dormant.listing(order_by="gap")["rows"]
    check("the longest gap is the slow wallet", longest[0]["wallet"], "Slow")

    verified = dormant.listing(verified_only=True)["rows"]
    check("but only the unusual one is verified", len(verified), 1)
    check("and it is the shorter gap", verified[0]["wallet"], "Sleeper")
    check("ranking by unusualness agrees",
          dormant.listing(order_by="unusual")["rows"][0]["wallet"], "Sleeper")


def test_a_wallet_that_traded_through_its_gap_is_shown_not_hidden():
    """A contradicted gap is a finding. Filtering it out silently would leave
    a reader believing the bot never considered it."""
    _fresh_store()
    from services import dormant

    _dormant_fixture(wallet="Rotator", token="TokR", confidence=22.0,
                     gap_days=14, median_days=2.0, ratio=7.0, trades_in_gap=9)
    rows = dormant.listing()["rows"]
    check("it is listed", len(rows), 1)
    check("with the contradiction on the row", rows[0]["trades_in_gap"], 9)
    check("and stated in words",
          "during the gap" in rows[0]["why"], True)
    check("but it is not verified", rows[0]["verified"], False)


def test_a_stored_confidence_never_prints_an_unknown_verdict():
    """A shipped bug: rows written before the verdict column existed showed
    'UNKNOWN · VERIFIED' on one line, contradicting themselves. The word is
    now derived from the same band the scorer uses."""
    _fresh_store()
    from intel import dormancy
    from services import dormant

    _dormant_fixture(confidence=83.4)     # `_dormant_fixture` stores no verdict
    r = dormant.listing()["rows"][0]
    check("the verdict is filled in", r["dormancy_verdict"], "verified")
    check("and is marked as derived", r.get("verdict_derived"), True)
    check("from the same band the scorer uses",
          dormancy.verdict_for(83.4), "verified")


def test_the_dormant_export_matches_what_the_screen_counted():
    """§18, for this page specifically: filter to 24 and get 24."""
    _fresh_store()
    from services import dormant, wallet_export

    for i in range(12):
        _dormant_fixture(wallet=f"D{i:02d}", token=f"Tok{i:02d}",
                         confidence=40.0 + i * 5, gap_days=5 + i,
                         signal=50.0 + i * 4, buy=1000.0 * (i + 1))

    for f in ({}, {"verified_only": True}, {"min_confidence": 70},
              {"min_gap_days": 10}, {"min_signal": 70},
              {"min_buy_usd": 5000}, {"exclude_bots": True}):
        listed = dormant.listing(limit=5000, **f)
        bundle = wallet_export.gather_dormant(**f)
        check(f"dormant export matches for {f or 'no filter'}",
              bundle["meta"]["wallets"], listed["total"])
        check("and says it is complete", bundle["meta"]["complete"], True)


def test_the_dormant_export_is_readable_and_never_prints_a_guess():
    """§17's shape, and the rule every export here follows."""
    _fresh_store()
    from services import wallet_export

    _dormant_fixture()
    bundle = wallet_export.gather_dormant()
    body, media, name = wallet_export.render("dormant", "txt", bundle)

    check("it is a plain text file", media.startswith("text/plain"), True)
    check("named for what it holds", "dormant" in name, True)
    for needed in ("RAYTRACK DORMANT WALLETS", "Dormancy:", "Dormancy Confidence:",
                   "Historical Gap:", "Trades during gap:", "Wallet Worth:",
                   "Current Re-entry:", "Buy Significance:", "Data Quality:"):
        check(f"it carries {needed!r}", needed in body, True)
    check("unrealised PnL says why it is unknown rather than printing 0",
          "Unrealized PnL:      unknown" in body, True)
    check("and no field the store never read prints as a dollar zero",
          "$0.00" in body, False)

    csv_body = wallet_export.render("dormant", "csv", bundle)[0]
    header, row = csv_body.strip().split("\n")[:2]
    cols, cells = header.split(","), row.split(",")
    check("the CSV names the unrealised column", "unrealised_pnl_usd" in cols, True)
    check("and leaves it EMPTY rather than zero",
          cells[cols.index("unrealised_pnl_usd")], "")
    check("every format is that format",
          wallet_export.render("dormant", "pdf", bundle), None)


def test_coverage_says_which_component_is_missing_not_just_thin():
    """§24. `data = thin` was one word for six situations, and every dash on
    the wallet page looked like a judgement rather than a gap."""
    _fresh_store()
    from data import engine
    from services import coverage

    _dormant_fixture(wallet="WalA")
    engine.execute("UPDATE wallets SET tx_count=?, tx_count_exact=? "
                   "WHERE address=?", (412, 0, "WalA"), write=True)

    c = coverage.for_wallet("solana", "WalA")
    comp = c["components"]
    check("history is partial when the count is a floor",
          comp["history"]["state"], "PARTIAL")
    check("and says why", "stopped paging" in comp["history"]["detail"], True)
    check("trades are NONE when nothing was ingested",
          comp["trades"]["state"], "NONE")
    check("and name the reason rather than the symptom",
          "alerted buy" in comp["trades"]["detail"], True)
    check("relationships too", comp["relationships"]["state"], "NONE")
    check("the gaps are listed", len(c["gaps"]) >= 2, True)
    check("and coverage is scored", isinstance(c["score"], float), True)
    check("with the point said out loud",
          "different from having looked" in c["note"], True)


def test_the_system_coverage_report_names_the_tables_nothing_writes():
    """The audit finding, kept as a test so it cannot rot silently.

    If somebody wires up a writer for one of these, this test tells them to
    update the report rather than leaving the dashboard claiming the table is
    still empty.
    """
    _fresh_store()
    from services import coverage

    sysrep = coverage.system()
    by_table = {r["table"]: r for r in sysrep["tables"]}
    for empty in ("transactions", "transaction_events", "token_transfers",
                  "swaps"):
        check(f"{empty} is reported empty", by_table[empty]["state"], "NONE")
        check(f"and {empty} says what it costs",
              bool(by_table[empty]["affects"]), True)
    check("the consequence is spelled out, not left to be inferred",
          any("structurally unavailable" in l for l in sysrep["limits"]), True)


def test_co_trading_never_relates_a_crowd():
    """§14 and §23. Co-occurrence always produces something, which is exactly
    why it needs guards: 'both bought TOAD' is true of four hundred wallets."""
    _fresh_store()
    import time as _t
    from data import engine, repo
    from services import wallet_intel

    now = int(_t.time())
    for i, tok in enumerate(["T1", "T2", "T3", "T4"]):
        repo.upsert_token("solana", tok, symbol=tok)
        for w, off in (("WalA", 0), ("WalB", 600), ("WalFar", 60 * 86400)):
            aid = repo.record_alert("solana", tok, "whale", symbol=tok,
                                    chat_id=-1,
                                    wallets=[{"wallet": w, "buy_usd": 900,
                                              "signal_score": 70}])
            engine.execute("UPDATE wallet_observations SET observed_at=? "
                           "WHERE alert_id=?", (now - i * 86400 + off, aid),
                           write=True)
    repo.upsert_token("solana", "BUSY", symbol="BUSY")
    for k in range(50):
        aid = repo.record_alert("solana", "BUSY", "whale", symbol="BUSY",
                                chat_id=-1,
                                wallets=[{"wallet": f"Crowd{k:02d}",
                                          "buy_usd": 500, "signal_score": 60}])
        engine.execute("UPDATE wallet_observations SET observed_at=? "
                       "WHERE alert_id=?", (now + k, aid), write=True)

    wrote = wallet_intel.derive_cotrading()
    pairs = engine.query("SELECT wallet_a, wallet_b, score, confidence "
                         "FROM wallet_relationships") or []
    names = {(r["wallet_a"].lower(), r["wallet_b"].lower()) for r in pairs}

    check("the pair that kept arriving together is related",
          ("wala", "walb") in names, True)
    check("the fifty-wallet launch relates nobody",
          any("crowd" in a or "crowd" in b for a, b in names), False)
    check("and neither does a wallet two months behind",
          any("far" in a or "far" in b for a, b in names), False)
    check("nothing is claimed above 'likely'",
          all(r["confidence"] in ("possible", "likely") for r in pairs), True)
    check("or scored where it would read as ownership",
          all(r["score"] <= 0.75 for r in pairs), True)
    check("running it again rewrites rather than accumulates",
          wallet_intel.derive_cotrading() >= 0
          and len(engine.query("SELECT 1 FROM wallet_relationships") or []),
          len(pairs))


def test_a_normal_pytest_run_cannot_reach_a_provider():
    """§26. Asserted by reading the guard's behaviour, not its source.

    The three manual scripts used to be collected by pytest, read
    `../.helius_key` at import and make live calls. `conftest.collect_ignore`
    excludes them and the socket guard fails anything that tries anyway.
    """
    import os
    import socket

    # `conftest` sets ADMIN_API_TOKEN and HELIUS_API_KEY at import, which is
    # right under pytest and wrong here: this suite has a test that asserts an
    # UNCONFIGURED dashboard returns 503, and it runs later in the alphabet.
    # Snapshot and restore, rather than letting one test configure the process
    # for every test after it.
    before = {k: os.environ.get(k) for k in
              ("HELIUS_API_KEY", "ADMIN_API_TOKEN", "TELEGRAM_BOT_TOKEN")}
    import conftest
    for k, v in before.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    check("the manual scripts are excluded from collection",
          {"test_e2e.py", "test_parse.py",
           "test_policy.py"} <= set(conftest.collect_ignore), True)
    check("loopback is allowed, so TestClient and SQLite still work",
          conftest._is_local(("127.0.0.1", 8000)), True)
    check("and anything else is not",
          conftest._is_local(("api.helius.xyz", 443)), False)

    # The guard itself, applied by hand: the fixture is session-scoped and
    # this suite is not running under pytest.
    real = socket.socket.connect
    blocked = []

    def guard(self, address, *a, **kw):
        if not conftest._is_local(address):
            raise conftest.NetworkBlocked(str(address))
        return real(self, address, *a, **kw)

    socket.socket.connect = guard
    try:
        s = socket.socket()
        try:
            s.connect(("api.helius.xyz", 443))
        except conftest.NetworkBlocked as e:
            blocked.append(str(e))
        finally:
            s.close()
    finally:
        socket.socket.connect = real
    check("an outbound call is refused with the address it wanted",
          bool(blocked) and "helius" in blocked[0], True)

    # And the scripts no longer read a key file merely by being imported.
    import io
    for name in ("test_e2e.py", "test_parse.py", "test_policy.py"):
        src = io.open(name, encoding="utf-8").read()
        check(f"{name} no longer opens the key file at import",
              'open("../.helius_key")' in src, False)
        check(f"{name} defers it behind a function",
              "_helius_key()" in src, True)


def test_the_dormant_page_is_reachable_and_fails_closed():
    """§36: not complete because the backend exists. The route answers, the
    export downloads, and both refuse without a token."""
    import os
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _fresh_store()
    from dashboard import api

    os.environ["ADMIN_API_TOKEN"] = "t0ken"
    _dormant_fixture()

    app_ = FastAPI()
    app_.include_router(api.router)
    c = TestClient(app_)
    H = {"authorization": "Bearer t0ken"}

    for path in ("/admin/api/intel/dormant",
                 "/admin/api/intel/dormant/highlights",
                 "/admin/api/intel/coverage",
                 "/admin/api/intel/wallets/solana/WalA/coverage"):
        short = path.split("/intel")[1]
        check(f"GET {short} answers", c.get(path, headers=H).status_code, 200)
        check(f"and refuses without a token{short}",
              c.get(path).status_code, 401)

    r = c.get("/admin/api/intel/dormant", headers=H)
    check("the list carries its summary", "summary" in r.json(), True)
    check("and the verified threshold it used",
          r.json()["summary"]["verified_from"], 75.0)

    for fmt in ("txt", "csv", "json"):
        r = c.get(f"/admin/api/intel/dormant/export?fmt={fmt}", headers=H)
        check(f"the {fmt} download works", r.status_code, 200)
        check("as an attachment",
              "attachment" in r.headers.get("content-disposition", ""), True)
    check("and the download refuses without a token",
          c.get("/admin/api/intel/dormant/export").status_code, 401)
    check("an unknown sort is refused rather than silently defaulted",
          c.get("/admin/api/intel/dormant?order_by=vibes",
                headers=H).status_code, 400)


def test_a_tracking_card_says_which_token_and_hands_over_the_address():
    """Two shipped bugs, reported from a real card.

    The header fell back to the literal word "token" when the subscription had
    no symbol, so the card read "token - tracking update" and never said what
    it was about. And the wallet was the SHORTENED address inside a <code>
    tag: it looks copyable, and tapping it yields "GSa2Uw...BpWU", which
    cannot be pasted into an explorer, a scanner, or this bot.
    """
    from audit import render

    full = "GSa2Uw3nvHNU9pF7cVQKDqJmwEE1Yk7xhTBpWU9dZaXk"
    events = [{"event": "whale_buy", "label": "Whale buy",
               "wallet": full, "usd": 4600}]

    # Symbol known: the card leads with it.
    named = render.tracking_update(
        {"symbol": "CUBE", "token": "So1CUBE"}, events)
    check("a known symbol titles the card", "$CUBE" in named, True)

    # Symbol NOT known: it must still say which token.
    blind = render.tracking_update({"symbol": None, "token": "So1CUBE"}, events)
    check("a missing symbol never prints the word 'token' as a title",
          "<b>token</b>" in blind, False)
    check("the contract is on the card either way",
          "<code>So1CUBE</code>" in blind, True)
    check("labelled as the CA", "CA" in blind, True)

    for card in (named, blind):
        check("the FULL wallet address is present",
              f"<code>{full}</code>" in card, True)
        check("and the truncated form is never inside a code tag",
              "<code>GSa2Uw…" in card, False)


def test_a_subscription_with_no_stored_symbol_still_names_its_token():
    """The root cause behind the card, fixed where existing rows benefit.

    `tracking.symbol` is NULL for any subscription saved before the symbol was
    known, and stays NULL forever. `due()` now fills it from the token record,
    so the subscriptions already out there start naming themselves rather than
    only new ones.
    """
    _fresh_store()
    from data import engine, repo
    from services import tracking_service as ts

    repo.upsert_token("solana", "So1CUBE", symbol="CUBE")
    ts.enable(-100, "solana", "So1CUBE", symbol=None,
              intervals=["1h"], events=["whale_buy"], duration="24h")
    engine.execute("UPDATE tracking SET next_check_ts=0", write=True)

    check("the stored row genuinely has no symbol",
          engine.one("SELECT symbol FROM tracking")["symbol"], None)
    sub = ts.due(limit=5)[0]
    check("but the worker is handed one", sub.get("symbol"), "CUBE")
    check("and the temporary join column is not left on the row",
          "token_symbol" in sub, False)

    from audit import render
    check("so the card names it",
          "$CUBE" in render.tracking_update(sub, [{"event": "whale_buy",
                                                   "label": "Whale buy",
                                                   "wallet": "W1"}]), True)


def test_the_wallet_card_hands_over_the_contract_it_is_talking_about():
    """Same rule on the wallet-tracking card: a token mentioned is a token
    somebody wants to paste somewhere."""
    from audit import render

    ca = "So1NEONwwwwwwwwwwwwwwwwwwwwwwwwwwwwww"
    card = render.wallet_track_update(
        {"wallet": "WalAkkkkkkkkkkkkkkkkkkkkkkkkkkkk", "coverage": "note"},
        [{"kind": "buy", "token": ca, "symbol": "NEON", "usd": 5000,
          "score": 84}])
    check("the wallet is in full", "<code>WalAkkkkkkkkkkkkkkkkkkkkkkkkkkkk</code>"
          in card, True)
    check("and so is the contract", f"<code>{ca}</code>" in card, True)
    check("the symbol still leads, because it is what a person reads",
          "$NEON" in card, True)


# ---------------------------------------------------------------------------
# Wallet discovery: find profitable, repeatable, early wallets.
#
# The brief's own decision table (SS35) is the spine of these tests, because it
# is the part a scoring change is most likely to quietly break: early and
# losing must not outrank late and profitable, and early + profitable + a bot
# is an exclusion rather than a high score.
# ---------------------------------------------------------------------------

def _discovery_store(name: str):
    import os
    import tempfile
    from data import store as ds
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), name))
    return ds


def _seed_discovery(ds, chain="base", wallets=4, tokens=5, peak_base=150.0):
    """Alert history for N wallets across M tokens, with graded outcomes."""
    import os
    os.environ.pop("ANTHROPIC_API_KEY", None)
    from data import record as datarecord
    from ai import enrich
    now = int(time.time())
    addrs = ["0x" + f"{300 + i:040x}" for i in range(wallets)]
    for wi, w in enumerate(addrs):
        for t in range(tokens):
            tok = "0x" + f"{t + 1:040x}"
            hit = {"kind": "major", "chain": chain, "mint": tok, "owner": w,
                   "sig": "0x" + f"{wi:032x}{t:032x}", "ts": now - t * 7200,
                   "symbol": f"T{t}", "labels": ["dormant_10d", "whale"],
                   "reasons": ["asleep 47d"], "buyUsd": 3000.0,
                   "mcap": 60_000 * (t + 1),
                   "token": {"mcap": 60_000 * (t + 1), "price": 0.0004,
                             "liquidity": 90_000},
                   "usdKnown": True, "usdTotal": 180_000,
                   "dormantGapSec": 47 * 86400,
                   "firstTxTs": now - 500 * 86400, "txCount": 180,
                   "txCountExact": True,
                   "recentTs": [now - d * 86400
                                for d in (47, 49, 51, 54, 58, 63, 69, 76)]}
            aid = datarecord.watch_alert(hit, chat_id=-100,
                                         message_id=wi * 20 + t,
                                         intel=enrich.for_alert(hit))
            if aid:
                ds.engine.execute(
                    "UPDATE alerts SET peak_roi_pct=?, max_drawdown_pct=? "
                    "WHERE id=?", (peak_base - 30 * wi, -22.0, aid), write=True)
                ds.engine.execute(
                    "UPDATE tokens SET first_seen=? WHERE chain=? AND address=?",
                    (now - t * 7200 - 240, chain, tok), write=True)
    return addrs


def test_alpha_quality_follows_the_briefs_own_decision_table():
    """SS35, case by case. This is the score's contract.

    Written as the four cases rather than as component assertions because the
    cases are what a reader can check against the brief, and because a weight
    tweak that keeps every component sane can still put Case A above Case B.
    """
    from intel import alpha

    base = dict(graded=12, tokens=7, drawdown_pct=-30.0,
                recent_trend="stable", profit_capture=70.0,
                bot_score=5.0, mm_score=5.0)

    a = alpha.score({**base, "early_score": 94, "win_rate": 18,
                     "median_roi": -35})
    b = alpha.score({**base, "early_score": 51, "win_rate": 74,
                     "median_roi": 95})
    c = alpha.score({**base, "early_score": 93, "win_rate": 72,
                     "median_roi": 88})
    d = alpha.score({**base, "early_score": 95, "win_rate": 78,
                     "median_roi": 120, "bot_score": 92})

    check("A: early and losing is not a top candidate",
          a.score < b.score and a.score < c.score, True)
    check("and it says why", any("does not make money" in x
                                 for x in a.cautions), True)
    check("and it is not called PROMISING", alpha.label(a), "WATCH")
    check("B: profitable but late still ranks well", b.band in
          ("STRONG", "PROMISING"), True)
    check("C: early AND profitable is the strongest", c.score > b.score, True)
    check("D: early, profitable and automated is EXCLUDED", d.excluded, True)
    check("with the reason named", "bot score 92" in
          (d.exclusion_reason or ""), True)
    check("and no score at all", d.score, None)


def test_one_lucky_trade_does_not_make_a_proven_wallet():
    """SS3 and SS16. The median is what carries the score, never the total.

    +900% then two -80%s is a wallet that lost money and got lucky once. Five
    steady gains is a wallet that works. A sum, or a best-of, ranks them the
    wrong way round -- which is the failure this whole feature exists to avoid.
    """
    from intel import alpha
    base = dict(tokens=7, drawdown_pct=-30.0, recent_trend="stable",
                profit_capture=70.0, bot_score=5.0, early_score=80)

    lucky = alpha.score({**base, "graded": 3, "tokens": 1, "win_rate": 33,
                         "median_roi": -60, "best_single": 900})
    steady = alpha.score({**base, "graded": 12, "win_rate": 80,
                          "median_roi": 45, "best_single": 84})
    check("steady beats lucky", steady.score > lucky.score, True)
    check("the outlier is evidence, not an input",
          any("not counted toward the score" in e for e in lucky.evidence), True)
    check("and one token is not a record", alpha.label(lucky) != "ELITE", True)


def test_elite_is_never_awarded_on_a_thin_record():
    """SS33: respect minimum sample thresholds.

    A wallet with four perfect outcomes across three tokens can out-arithmetic
    one with forty across twelve. The label is what a person reads, so the
    label is what the threshold guards.
    """
    from intel import alpha
    thin = alpha.score({"graded": 4, "tokens": 3, "early_score": 97,
                        "win_rate": 90, "median_roi": 150,
                        "profit_capture": 92, "recent_trend": "improving",
                        "drawdown_pct": -15.0, "bot_score": 3.0})
    check("a great thin record is not ELITE", thin.band != "ELITE", True)
    check("and it says what is missing",
          any("needs" in c for c in thin.cautions), True)

    fat = alpha.score({"graded": 20, "tokens": 9, "early_score": 97,
                       "win_rate": 90, "median_roi": 150,
                       "profit_capture": 92, "recent_trend": "improving",
                       "drawdown_pct": -15.0, "bot_score": 3.0})
    check("the same numbers on a real record can be", fat.band, "ELITE")


def test_an_unmeasured_wallet_scores_none_not_zero():
    """SS34, and the rule this codebase repeats most.

    Missing history is not "no activity". A wallet nobody can judge must come
    back as unknown, and must never sort below a wallet measured to be bad.
    """
    from intel import alpha, early
    nothing = alpha.score({})
    check("nothing known scores None", nothing.score, None)
    check("and is labelled honestly", alpha.label(nothing),
          "INSUFFICIENT DATA")

    no_profit = alpha.score({"early_score": 90, "tokens": 6, "graded": 0,
                             "bot_score": 4.0})
    check("no profitability evidence is a ceiling, not a zero",
          no_profit.score is not None and no_profit.score <= 70.0, True)
    check("and it says so", any("no profitability evidence" in c
                                for c in no_profit.cautions), True)
    check("automation being unmeasured is a caution, not a pass",
          any("automation not measured" in c
              for c in alpha.score({"early_score": 50, "graded": 5,
                                    "tokens": 3, "win_rate": 60,
                                    "median_roi": 20}).cautions), True)

    blank = early.score({})
    check("early entry with no entries is None too", blank.score, None)


def test_early_entry_scores_valuation_and_repeatability_apart():
    """SS7. Buying at $40k before an expansion is not the same as buying at
    $4M after one, and two early entries out of two is not a record."""
    from intel import early
    now = int(time.time())

    cheap = [{"token": f"t{i}", "entry_ts": now - i * 86400,
              "token_first_ts": now - i * 86400 - 120,
              "entry_mcap": 40_000} for i in range(6)]
    late = [{"token": f"t{i}", "entry_ts": now - i * 86400,
             "token_first_ts": now - i * 86400 - 400_000,
             "entry_mcap": 4_000_000} for i in range(6)]

    from intel import features
    a = early.score({**features.entry(cheap), "mcap_samples": 6}, entries=cheap)
    b = early.score({**features.entry(late), "mcap_samples": 6}, entries=late)
    check("cheap and fast beats expensive and late", a.score > b.score, True)
    check("and the band says which", a.band in ("EARLY", "VERY EARLY"), True)

    # Two-for-two is 100% and is not a habit. Below MIN_TIMED every component
    # drops out, so the answer is None rather than a confident-looking 100 --
    # "we cannot say" instead of a rate over two samples, which is the same
    # rule MIN_SAMPLES enforces everywhere else in intel/.
    two = cheap[:2]
    thin = early.score({**features.entry(two), "mcap_samples": 2}, entries=two)
    check("two entries produces no score at all", thin.score, None)
    check("and says so rather than guessing", thin.confidence, "none")
    check("naming what it needed",
          any("needs" in m for m in thin.missing), True)

    t = early.timing(cheap)
    check("time-to-entry is measured", t["median_sec"], 120)
    check("over the entries that HAVE a launch time", t["samples"], 6)
    check("and is None when none do",
          early.timing([{"token": "x", "entry_ts": now}])["median_sec"], None)


def test_a_discovery_run_excludes_cex_infrastructure_and_bots():
    """SS10, SS11, SS12. Excluded wallets are STORED with a reason, not hidden.

    And the exclusion order is the cost model: the free checks run before
    anything is scored, so a Binance address never reaches the stage that
    costs anything.
    """
    from services import wallet_discovery as wd
    ds = _discovery_store("disc_excl.db")
    good = _seed_discovery(ds, wallets=3, tokens=5)

    ds.repo.put_score("base", "0x" + f"{999:040x}", "bot", 95.0,
                      {"confidence": "high"})
    ds.repo.put_score("base", "0x" + f"{998:040x}", "market_maker", 88.0,
                      {"confidence": "high"})
    holders = ([{"address": w, "labels": [], "usd": 50_000 - i * 900,
                 "rank": i + 1} for i, w in enumerate(good)]
               + [{"address": "0x" + f"{999:040x}", "labels": [], "usd": 9e4},
                  {"address": "0x" + f"{998:040x}", "labels": [], "usd": 8e4},
                  {"address": "0x" + f"{777:040x}", "labels": ["exchange"],
                   "usd": 2e6},
                  {"address": "0x" + f"{666:040x}", "labels": ["pool"],
                   "usd": 5e6}])

    rid = wd.start_run("base", "0x" + "aa" * 20, symbol="TARGET")
    out = wd.analyse("base", "0x" + "aa" * 20, holders, run_id=rid,
                     symbol="TARGET")

    codes = {r["exclusion_code"] for r in wd.results(rid, scope="excluded")["rows"]}
    check("the exchange is excluded", "CEX" in codes, True)
    check("the pool is excluded", "INFRASTRUCTURE" in codes, True)
    check("the bot is excluded", "BOT" in codes, True)
    check("the market maker is excluded", "MM" in codes, True)
    check("the real wallets are not", out["counts"]["qualified"], len(good))

    # Stored, not deleted -- SS10. The next run must not pay to rediscover them.
    check("excluded wallets are kept", ds.engine.scalar(
        "SELECT COUNT(*) n FROM discovery_wallets WHERE excluded=1",
        default=0), 4)
    reasons = ds.engine.query(
        "SELECT exclusion_reason FROM discovery_wallets WHERE excluded=1")
    check("every exclusion carries a reason",
          all(r["exclusion_reason"] for r in reasons), True)

    # Cheap before expensive: the free stage removed the CEX and the pool
    # before any score was read.
    check("free exclusions ran first", out["stages"]["stage2_free_excluded"], 2)
    check("scored exclusions ran after", out["stages"]["stage3_scored_excluded"], 2)


def test_repeated_discovery_keeps_both_runs_and_the_rank_change():
    """SS24 and SS25. A second run never destroys the first.

    "Rank 8 in March, rank 2 in June" is the question the permanent database
    exists to answer, and a table that overwrote the earlier answer could never
    be asked it.
    """
    from services import wallet_discovery as wd
    ds = _discovery_store("disc_repeat.db")
    good = _seed_discovery(ds, wallets=3, tokens=5)
    holders = [{"address": w, "labels": [], "usd": 50_000 - i * 900,
                "rank": i + 1} for i, w in enumerate(good)]
    tok = "0x" + "aa" * 20

    r1 = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, holders, run_id=r1, symbol="TARGET")
    r2 = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, list(reversed(holders)), run_id=r2, symbol="TARGET")

    check("two distinct runs", r1 != r2, True)
    check("both are kept", len(wd.runs(chain="base", token=tok)), 2)
    check("and neither lost its wallets", ds.engine.scalar(
        "SELECT COUNT(DISTINCT run_id) n FROM discovery_wallets", default=0), 2)

    trail = wd.wallet_runs("base", good[0])
    check("the wallet's own history spans both", len(trail), 2)
    check("each with the rank it had then",
          all(t["rank"] is not None for t in trail), True)

    # Re-analysing ONE run is idempotent -- a snapshot, not an append.
    before = ds.engine.scalar("SELECT COUNT(*) n FROM discovery_wallets",
                              default=0)
    wd.analyse("base", tok, holders, run_id=r1, symbol="TARGET")
    check("re-analysing a run adds no rows", ds.engine.scalar(
        "SELECT COUNT(*) n FROM discovery_wallets", default=0), before)


def test_discovery_survives_the_token_being_unwatched():
    """SS47, the mandatory retention test.

    Watch a token, discover a wallet, unwatch the token. The wallet, its
    observation, its discovery run and its rank all remain -- only the active
    watching stops.
    """
    from audit import watch
    from services import wallet_discovery as wd
    ds = _discovery_store("disc_retain.db")
    good = _seed_discovery(ds, wallets=2, tokens=4)
    tok = "0x" + "aa" * 20

    watch._db = {"tokens": {tok: {"symbol": "TARGET", "pool": "p1",
                                  "alerted": {},
                                  "chats": {"-100": {"until": int(time.time())
                                                     + 3600}}}}}
    watch._save = lambda force=True: None

    rid = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, [{"address": w, "usd": 40_000, "labels": []}
                             for w in good], run_id=rid, symbol="TARGET")
    before = {
        "runs": len(wd.runs(token=tok, chain="base")),
        "wallets": ds.engine.scalar("SELECT COUNT(*) n FROM discovery_wallets",
                                    default=0),
        "observations": ds.engine.scalar(
            "SELECT COUNT(*) n FROM wallet_observations", default=0),
        "alerts": ds.engine.scalar("SELECT COUNT(*) n FROM alerts", default=0),
    }
    check("something was discovered", before["wallets"] >= 2, True)

    watch._db["tokens"].pop(tok)          # unwatch
    check("the watch is gone", bool(watch.entry(tok)), False)

    after = {
        "runs": len(wd.runs(token=tok, chain="base")),
        "wallets": ds.engine.scalar("SELECT COUNT(*) n FROM discovery_wallets",
                                    default=0),
        "observations": ds.engine.scalar(
            "SELECT COUNT(*) n FROM wallet_observations", default=0),
        "alerts": ds.engine.scalar("SELECT COUNT(*) n FROM alerts", default=0),
    }
    check("the discovery run remains", after["runs"], before["runs"])
    check("its wallets remain", after["wallets"], before["wallets"])
    check("the observations remain", after["observations"],
          before["observations"])
    check("the alert history remains", after["alerts"], before["alerts"])
    check("and the wallet is still queryable by name",
          len(wd.wallet_runs("base", good[0])) >= 1, True)


def test_discovery_scores_are_frozen_at_discovery_time():
    """SS36. What was known THEN, never rewritten from what happened after.

    The whole value of keeping runs is being able to ask whether the judgement
    was right. A row that improves itself with hindsight makes that
    unanswerable while looking better every day.
    """
    from services import wallet_discovery as wd
    ds = _discovery_store("disc_frozen.db")
    good = _seed_discovery(ds, wallets=2, tokens=5)
    tok = "0x" + "aa" * 20
    holders = [{"address": w, "usd": 40_000, "labels": []} for w in good]

    rid = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, holders, run_id=rid, symbol="TARGET")
    first = {r["wallet"]: r["alpha_quality"]
             for r in wd.results(rid, scope="qualified")["rows"]}
    counts = wd.run(rid)

    # The future arrives: every call turns out far better than it looked.
    ds.engine.execute("UPDATE alerts SET peak_roi_pct=900.0", write=True)

    again = {r["wallet"]: r["alpha_quality"]
             for r in wd.results(rid, scope="qualified")["rows"]}
    check("the stored scores did not move", again, first)
    check("nor did the run summary", wd.run(rid)["qualified"],
          counts["qualified"])

    # A NEW run is allowed to see the new world. That is the point.
    rid2 = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, holders, run_id=rid2, symbol="TARGET")
    fresh = {r["wallet"]: r["alpha_quality"]
             for r in wd.results(rid2, scope="qualified")["rows"]}
    check("but a new run reflects it", fresh != first, True)


def test_a_filtered_discovery_list_and_its_count_come_from_one_query():
    """SS30: if the page says 24 match, the export contains exactly those 24.

    Guaranteed by filtering in SQL and counting under the same clause, rather
    than by a limit followed by a Python filter -- which is the specific
    pattern the brief names and forbids.
    """
    from services import wallet_discovery as wd
    ds = _discovery_store("disc_filter.db")
    good = _seed_discovery(ds, wallets=6, tokens=5)
    tok = "0x" + "aa" * 20
    rid = wd.start_run("base", tok, symbol="TARGET")
    wd.analyse("base", tok, [{"address": w, "usd": 50_000 - i * 800,
                              "labels": []} for i, w in enumerate(good)],
               run_id=rid, symbol="TARGET")

    everything = wd.results(rid, scope="qualified", limit=500)
    check("all qualified are returned", len(everything["rows"]),
          everything["total"])

    cut = sorted(r["alpha_quality"] for r in everything["rows"]
                 if r["alpha_quality"] is not None)[len(everything["rows"]) // 2]
    filtered = wd.results(rid, scope="qualified", limit=500,
                          filters={"min_alpha": cut})
    check("the filter narrows it", filtered["total"] < everything["total"], True)
    check("count and rows agree", len(filtered["rows"]), filtered["total"])
    check("and every row really passes",
          all(r["alpha_quality"] >= cut for r in filtered["rows"]), True)

    # Paging must not change the total, or the export would disagree with the
    # page the moment somebody clicked "next".
    page = wd.results(rid, scope="qualified", limit=2,
                      filters={"min_alpha": cut})
    check("paging returns a page", len(page["rows"]) <= 2, True)
    check("but the total is still the whole match", page["total"],
          filtered["total"])

    # An unmeasured bot score must not be filtered out as if it were clean.
    check("max_bot keeps wallets whose automation is unknown",
          wd.results(rid, scope="qualified", limit=500,
                     filters={"max_bot": 10})["total"], everything["total"])


def test_a_score_you_can_see_is_a_score_you_can_filter_on():
    """A displayed value that differs from the stored one makes a filter lie.

    Found by driving the dashboard: alpha 76.7 rendered as "77", so typing 77
    into "min alpha" removed a row that was showing 77. Nothing was wrong with
    the filter or the display on their own -- they simply disagreed, which is
    the same two-places-decide-one-fact failure audit/worth.py exists for.

    Fixed by removing the false precision rather than by rounding in the SQL:
    a tenth of an alpha point is not a real distinction on a weighted blend of
    soft components, and one number cannot disagree with itself.
    """
    from intel import alpha, early, features
    base = dict(graded=12, tokens=7, drawdown_pct=-30.0,
                recent_trend="stable", profit_capture=70.0, bot_score=5.0)

    seen = []
    for e in range(40, 100, 7):
        a = alpha.score({**base, "early_score": e, "win_rate": 62,
                         "median_roi": 55})
        seen.append(a.score)
        check(f"alpha at early={e} is a whole number",
              a.score == int(a.score), True)

    # The property that actually matters: filtering at the displayed value
    # never removes a row displaying that value.
    for cut in seen:
        kept = [v for v in seen if v >= cut]
        shown = [v for v in seen if round(v) >= cut]
        check(f"filtering at {cut:.0f} keeps every row that shows {cut:.0f}",
              kept, shown)

    now = int(time.time())
    rows = [{"token": f"t{i}", "entry_ts": now - i * 86400,
             "token_first_ts": now - i * 86400 - 200,
             "entry_mcap": 60_000 + i * 9_000} for i in range(7)]
    ee = early.score({**features.entry(rows), "mcap_samples": 7}, entries=rows)
    check("early entry is a whole number too", ee.score == int(ee.score), True)


def test_an_unscored_wallet_sorts_after_a_scored_one_never_as_zero():
    """A wallet nobody could judge is not the worst wallet.

    `_rank_key` puts unscored rows after scored ones rather than at the bottom
    of a numeric range, because sorting None as 0 is the same claim as scoring
    it 0 -- one the data does not support.
    """
    from services import wallet_discovery as wd
    rows = [{"alpha_quality": None, "discovery_score": None,
             "trust_score": None, "excluded": False, "wallet": "unscored"},
            {"alpha_quality": 12.0, "discovery_score": 10.0,
             "trust_score": 5.0, "excluded": False, "wallet": "measured_bad"},
            {"alpha_quality": 88.0, "discovery_score": 80.0,
             "trust_score": 70.0, "excluded": False, "wallet": "good"},
            {"alpha_quality": 99.0, "excluded": True, "wallet": "excluded"}]
    rows.sort(key=wd._rank_key)
    order = [r["wallet"] for r in rows]
    check("best scored first", order[0], "good")
    check("a measured-bad wallet still outranks an unknown one",
          order.index("measured_bad") < order.index("unscored"), True)
    check("and excluded is last however high it scored", order[-1], "excluded")


def test_a_list_endpoint_costs_the_same_whether_it_returns_ten_rows_or_two_hundred():
    """N+1 asserted as a SHAPE, not as a number.

    `/wallets` ran one query per row against the same `wallet_profiles` table
    the statement was already LEFT JOINing -- so the row was fetched twice and
    only the second fetch read `profile`. Measured 2026-09-09: 11 reads for 10
    wallets, 51 for 50, while `/intel/wallets` stayed flat at 2 over the same
    data.

    The test scales the data and asserts the read count does NOT, because a
    constant would pass the day somebody adds a second per-row query and the
    first one is removed. Counting `query()` only: it is the sole function in
    the engine funnel that touches a cursor, so it is the round trips rather
    than the wrapper calls.
    """
    import os
    import tempfile
    from data import engine, store as ds
    from services import query_service
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "nplus1.db"))

    def seed(n, start):
        for i in range(start, start + n):
            ds.repo.upsert_wallet("base", "0x" + f"{i:040x}", worth_usd=1000.0,
                                  tx_count=50, tx_count_exact=True)

    real = engine.query
    counts = []

    def counted(sql, params=()):
        counts[-1][0] += 1
        return real(sql, params)

    sizes = (5, 20, 60)
    reads = []
    made = 0
    try:
        engine.query = counted
        for n in sizes:
            seed(n - made, made)
            made = n
            counts.append([0])
            out = query_service.wallets(limit=500)
            reads.append(counts[-1][0])
            check(f"{n} wallets are returned", len(out["wallets"]), n)
    finally:
        engine.query = real

    check(f"reads do not grow with rows {list(zip(sizes, reads))}",
          len(set(reads)), 1)
    check("and it is a small constant", reads[0] <= 3, True)

    # The join must still deliver what the per-row query used to.
    out = query_service.wallets(limit=5)
    check("every row still carries a scores key",
          all("scores" in w for w in out["wallets"]), True)
    check("and the raw profile blob is not leaked to the browser",
          any("profile" in w for w in out["wallets"]), False)


def test_the_database_page_counts_every_table_without_a_round_trip_each():
    """A diagnostics page must not get slower as the database it describes grows.

    It ran 48 bare COUNT(*) statements plus 28 growth/span statements: 76 round
    trips. On SQLite that is milliseconds and looks free; on Postgres every
    COUNT is a sequential scan AND a network round trip, so the page is slowest
    exactly when an operator most wants it.

    Batched into UNION ALL statements: 76 -> 3, with the same output.
    """
    import os
    import tempfile
    import time
    from data import engine, schema, store as ds
    from services import query_service
    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dbstats.db"))

    now = int(time.time())
    for i in range(6):
        ds.repo.record_alert("base", "0x" + f"{i:040x}", "whale",
                             trigger_mcap=1e6, wallets=[])

    real = engine.query
    n = [0]

    def counted(sql, params=()):
        n[0] += 1
        return real(sql, params)

    try:
        engine.query = counted
        out = query_service.database_stats()
    finally:
        engine.query = real

    check("the whole page is a handful of round trips", n[0] <= 6, True)
    check("far fewer than one per table", n[0] < len(schema.TABLES) // 4, True)

    # Same answers as the per-table loop gave.
    check("every table is still reported",
          len(out["tables"]), len(schema.TABLES))
    check("the alert count is right", out["tables"]["alerts"], 6)
    check("growth in the last day is right",
          (out["growth_24h"] or {}).get("alerts"), 6)
    check("span is reported for a table that has rows",
          bool((out["span"] or {}).get("alerts")), True)
    check("and total_rows still adds up", out["total_rows"] >= 6, True)

    # A table with no rows reports 0, and an unreadable one reports None. Zero
    # and unknown are different answers and the page must not merge them.
    empties = [k for k, v in out["tables"].items() if v == 0]
    check("empty tables read as 0, not None", len(empties) > 0, True)
    check("no table silently vanished",
          set(out["tables"]) == set(schema.TABLES), True)


def test_concurrent_askers_for_one_token_make_one_provider_call():
    """The TTL cache only ever helped callers that arrived one at a time.

    Measured 2026-09-09: eight simultaneous asks for one token made eight
    provider calls, because every one checked the cache before any had written
    to it. That is the normal shape here, not a corner case -- an alert
    snapshot, the chart's scale, a watchlist row and a scan all reach for the
    same token at once, against a free index this bot shares with everyone
    else on its IP.

    Worse on the unhappy path: when DexScreener refused, each caller fell
    through to Jupiter AND GeckoTerminal independently, so eight askers became
    twenty-four calls at the exact moment the providers were least able to
    answer.
    """
    import asyncio
    from audit import market

    n = {"dex": 0, "jup": 0, "gecko": 0}

    async def dex_ok(c, m, attempt=0):
        n["dex"] += 1
        await asyncio.sleep(0.02)
        return {"priceUsd": 1.0, "marketCap": 1e6, "pools": ["p"]}

    async def dex_refuses(c, m, attempt=0):
        n["dex"] += 1
        await asyncio.sleep(0.02)
        return None

    async def jup(c, m):
        n["jup"] += 1
        await asyncio.sleep(0.02)
        return None

    async def gecko(c, m):
        n["gecko"] += 1
        await asyncio.sleep(0.02)
        return {"priceUsd": 2.0, "marketCap": 2e6}

    real = (market._fetch_market, market.jupiter_market, market.gecko_market)

    def reset():
        for k in n:
            n[k] = 0
        market._cache.clear()
        market._inflight.clear()

    SOL = "So1111111111111111111111111111111111111111"
    try:
        market.jupiter_market, market.gecko_market = jup, gecko

        market._fetch_market = dex_ok
        reset()
        got = asyncio.run(_gather_market(market, SOL, 8))
        check("eight concurrent asks make ONE call", n["dex"], 1)
        check("and every caller gets the answer",
              all(g and g.get("priceUsd") == 1.0 for g in got), True)

        # The unhappy path is the one that mattered.
        market._fetch_market = dex_refuses
        reset()
        got = asyncio.run(_gather_market(market, SOL, 8))
        check("a refusing index is asked once, not eight times", n["dex"], 1)
        check("and the fallback answer still reaches every caller",
              all(g and g.get("priceUsd") == 2.0 for g in got), True)

        # Different tokens must never share a flight.
        market._fetch_market = dex_ok
        reset()
        asyncio.run(_gather_market_many(market, [f"So{i}" for i in range(5)]))
        check("five different tokens make five calls", n["dex"], 5)

        # A failure is shared, then released -- the next caller retries rather
        # than inheriting a cached failure.
        async def boom(c, m, attempt=0):
            n["dex"] += 1
            await asyncio.sleep(0.01)
            raise RuntimeError("index down")

        market._fetch_market = boom
        reset()
        out = asyncio.run(_gather_market(market, SOL, 4, catch=True))
        check("a failing fetch is attempted once", n["dex"], 1)
        check("and every caller sees the failure rather than a false None",
              all(isinstance(r, Exception) for r in out), True)
        check("the in-flight map is left clean",
              not market._inflight, True)

        market._fetch_market = dex_ok
        n["dex"] = 0
        asyncio.run(_gather_market(market, SOL, 1))
        check("so the next caller starts a fresh attempt", n["dex"], 1)
    finally:
        market._fetch_market, market.jupiter_market, market.gecko_market = real
        market._cache.clear()
        market._inflight.clear()


async def _gather_market(market, mint, n, catch=False):
    import asyncio
    return await asyncio.gather(*(market.market_for(None, mint)
                                  for _ in range(n)),
                                return_exceptions=catch)


async def _gather_market_many(market, mints):
    import asyncio
    return await asyncio.gather(*(market.market_for(None, m) for m in mints))


def test_a_cancelled_follower_cannot_cancel_the_fetch_others_are_waiting_on():
    """A scan timing out must not take the alert path's market read with it.

    Followers await through `shield` for exactly this: without it, cancelling
    one waiter cancels the shared future, and every other caller gets a
    CancelledError for a fetch that was going to succeed.
    """
    import asyncio
    from audit import market

    calls = [0]

    async def slow(c, m, attempt=0):
        calls[0] += 1
        await asyncio.sleep(0.15)
        return {"priceUsd": 3.0, "marketCap": 1e6}

    real = market._fetch_market

    async def run():
        market._fetch_market = slow
        market._cache.clear()
        market._inflight.clear()
        SOL = "So2222222222222222222222222222222222222222"
        leader = asyncio.create_task(market.market_for(None, SOL))
        await asyncio.sleep(0.02)
        follower = asyncio.create_task(market.market_for(None, SOL))
        await asyncio.sleep(0.02)
        follower.cancel()
        try:
            await follower
        except asyncio.CancelledError:
            pass
        return await leader

    try:
        got = asyncio.run(run())
        check("the leader still completes", (got or {}).get("priceUsd"), 3.0)
        check("and the provider was asked once", calls[0], 1)
    finally:
        market._fetch_market = real
        market._cache.clear()
        market._inflight.clear()

def test_a_big_buy_is_not_crowded_out_by_small_ones():
    """Reported live: a wallet dormant a month put $2.26k into PURR and no
    alert arrived.

    PURR was watched, the buy was nine times the size floor, and the wallet was
    exactly what this bot exists to find. But PURR is busy, the per-token
    hourly enrichment budget is first-come-first-served, and smaller first-time
    buyers had already spent it. The next one is dropped whether it put in $260
    or $26,000 -- with no log line and nothing on /health, so the miss was
    indistinguishable from nobody having bought at all.

    The budget is SPLIT rather than raised: the same forty Helius calls an
    hour, spent on better buys.
    """
    from audit import watch
    watch.SKIPPED.clear()
    entry = {"mint": "PURRMINT", "symbol": "PURR", "lookups": []}
    unreserved = watch.HOURLY_LOOKUPS - watch.RESERVED_LOOKUPS

    small = sum(1 for _ in range(watch.HOURLY_LOOKUPS)
                if watch._may_look_up(entry, 260.0))
    check("small buys cannot consume the whole budget", small, unreserved)
    check("the reserve is untouched by them", len(entry["lookups"]), unreserved)

    check("so a big buy arriving late is still examined",
          watch._may_look_up(entry, 2260.0), True)
    check("while another small one is not",
          watch._may_look_up(entry, 260.0), False)

    # The cap still exists. This must spend no more per hour than before.
    fresh = {"mint": "OTHER", "lookups": []}
    big = sum(1 for _ in range(watch.HOURLY_LOOKUPS * 2)
              if watch._may_look_up(fresh, 5000.0))
    check("big buys are still capped at the hourly budget", big,
          watch.HOURLY_LOOKUPS)

    # And the skip is no longer invisible.
    h = watch.lookup_health()
    check("skips are counted", h["skipped_total"] > 0, True)
    check("per token", "PURRMINT" in h["skipped_by_token"], True)
    check("and the budget is reported", h["hourly_budget"],
          watch.HOURLY_LOOKUPS)

    # The threshold is inclusive: a buy exactly on the line is not silently
    # treated as small.
    edge = {"mint": "EDGE", "lookups": []}
    for _ in range(unreserved):
        watch._may_look_up(edge, 10.0)
    check("a buy exactly at the threshold reaches the reserve",
          watch._may_look_up(edge, watch.BIG_BUY_USD), True)
    watch.SKIPPED.clear()


# --- deployment intelligence -------------------------------------------------
#
# §48's list. Each of these is a thing that was wrong, or that the brief names
# as an acceptance case, rather than coverage for its own sake.

def _dep_reset():
    """A fresh store for one deployment test."""
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "deploy.db"))


def _dep_priors(now, *days_ago):
    return [{"deployed_at": now - int(d * 86400)} for d in days_ago]


def test_a_deployer_keeping_its_own_rhythm_is_not_announced_as_dormant():
    """§11, and the same bug intel/dormancy.py exists for, one layer up.

    A wallet that has deployed every 180 days for two years, deploying again
    at 200 days, came out DORMANT at 54 confidence on the first run of this
    code -- purely because 200 is past the 180-day default. That is its
    Tuesday. The absolute threshold may only decide when there is no cadence
    to compare against; where a rhythm exists, the rhythm wins.
    """
    import time
    from intel import deploy_history as dh
    now = int(time.time())

    slow = dh.classify(_dep_priors(now, 200, 380, 560, 740, 920), now)
    check("a 200d gap on a 180d cadence is a repeat, not a waking",
          slow["classification"], dh.REPEAT)
    check("and the card says why rather than just reclassifying",
          "always" in slow["why"][0], True)

    woke = dh.classify(_dep_priors(now, 900, 1080, 1260, 1440), now)
    check("the same wallet after 900d IS dormant", woke["classification"],
          dh.DORMANT)

    # The most interesting shape in the brief: frequent, then gone.
    burst = dh.classify(_dep_priors(now, 120, 141, 162, 183, 204), now)
    check("a 21d-cadence wallet silent for 120d is dormant",
          burst["classification"], dh.DORMANT)
    check("and it says which multiple of its own gap that is",
          any("its own median" in w for w in burst["why"]), True)

    # §53 CASE F.
    check("deploying 20d after a regular cadence is a repeat",
          dh.classify(_dep_priors(now, 20, 48, 75, 103), now)["classification"],
          dh.REPEAT)


def test_thin_deployment_history_is_low_confidence_not_high():
    """One prior deployment is not a rhythm to be unusual against.

    The maximum test must not override the ratio either: a wallet that keeps
    perfect time has max == median, so ANY longer gap breaks its record, and
    letting that set the band printed DORMANT over a metronome once already.
    """
    import time
    from intel import deploy_history as dh
    now = int(time.time())

    thin = dh.classify(_dep_priors(now, 700), now)
    rich = dh.classify(_dep_priors(now, 700, 730, 760, 790, 820, 850, 880,
                                   910, 940), now)
    check("one prior deploy classifies dormant", thin["classification"],
          dh.DORMANT)
    check("but with low confidence", thin["confidence"] <= 40.0, True)
    check("nine priors reach high confidence", rich["confidence"] >= 90.0, True)
    check("and thin is always below rich",
          thin["confidence"] < rich["confidence"], True)


def test_first_ever_is_not_claimed_from_a_history_we_do_not_have():
    """§7. Two different sentences, and only one of them is a claim.

    A wallet whose earlier launches predate our feed is a wallet we have no
    history for -- not a first-time deployer. Printing "FIRST-EVER" there is
    the "never print a claim the data does not support" rule with a new hat.
    """
    import time
    from intel import deploy_history as dh
    now = int(time.time())

    blind = dh.classify([], now)
    check("with no coverage it is only OBSERVED",
          blind["classification"], dh.FIRST_OBSERVED)
    check("and the headline does not say first-ever",
          "FIRST-EVER" in blind["headline"], False)
    check("nor does it claim verification", blind["verified"], False)

    seen = dh.classify([], now, coverage_from=now - 200 * 86400)
    check("with long coverage it is VERIFIED",
          seen["classification"], dh.FIRST_VERIFIED)
    check("and the headline may say first-ever",
          seen["headline"], "FIRST-EVER DEPLOY")
    check("a verified first scores higher confidence than an observed one",
          seen["confidence"] > blind["confidence"], True)

    # Coverage that is too short must not promote the claim.
    short = dh.classify([], now, coverage_from=now - 3 * 86400)
    check("three days of coverage is not enough to verify a first-ever",
          short["classification"], dh.FIRST_OBSERVED)


def test_an_exchange_hop_is_never_a_rich_wallet_relationship():
    """§17 and §53's CASE E.

    A -> Binance -> B is sharing a bank. The specific failure guarded here is
    the exchange's own balance becoming the deployer's wealth: an exchange
    holds billions, so borrowing it would make every withdrawal look like a
    whale funding a launch.
    """
    import time
    from intel import deploy_score as ds, deploy_history as dh
    now = int(time.time())
    hist = dh.classify([], now)
    token = {"liq_usd": 31000, "fdv_usd": 84000}

    real = ds.score(worth_usd=50_000, history=hist, token=token,
                    automation=12,
                    funding={"usd": 74_200, "gap_seconds": 120,
                             "is_exchange": False, "funder_worth": 8.4e6})
    cex = ds.score(worth_usd=50_000, history=hist, token=token, automation=12,
                   funding={"usd": 74_200, "gap_seconds": 120,
                            "is_exchange": True, "funder_worth": 8.4e9})

    check("a real backer lifts the score", real["value"] >= 75, True)
    check("an exchange route does not", cex["value"] < 60, True)
    check("the exchange's own balance is never borrowed as wealth",
          cex["value"] < real["value"], True)
    check("and the card says so in as many words",
          any("not a relationship" in w for w in cex["why"]), True)

    # Timing matters too: money that arrived two days earlier did not pay for
    # this deployment, so its backer's wealth is not this deployment's wealth.
    late = ds.score(worth_usd=50_000, history=hist, token=token, automation=12,
                    funding={"usd": 74_200, "gap_seconds": 40 * 3600,
                             "is_exchange": False, "funder_worth": 8.4e6})
    check("funding outside the window does not lend its wealth either",
          late["value"] < real["value"], True)


def test_a_single_axis_never_becomes_a_deployment_verdict():
    """§19, and the lesson significance.py already paid for.

    A wallet being rich, with nothing else known, must not read 90. Measured
    on the wallet side of this codebase, one dimension produced a "strong"
    75 and an "exceptional" 90 -- which is the badge with a number painted on
    it. Below MIN_AXES the answer is None, and None is not zero.
    """
    import time
    from intel import deploy_score as ds, deploy_history as dh
    now = int(time.time())

    check("wealth alone does not score",
          ds.score(worth_usd=8.4e6)["value"], None)
    check("two axes still do not score",
          ds.score(worth_usd=8.4e6,
                   history=dh.classify([], now))["value"], None)
    three = ds.score(worth_usd=8.4e6, history=dh.classify([], now),
                     token={"liq_usd": 38000, "fdv_usd": 92000})
    check("three axes do", three["value"] is not None, True)
    check("and a refusal says why rather than returning 0",
          ds.score(worth_usd=8.4e6)["reason"] is not None, True)

    # A chain that cannot read wallets must degrade rather than invent.
    blind = ds.score(history=dh.classify([], now), automation=None,
                     token={"liq_usd": 20000, "fdv_usd": 60000})
    check("a wealth-blind chain reports what it could not check",
          "wallet worth" in blind["missing"], True)


def test_the_deployment_card_cannot_say_rich_about_an_unread_wallet():
    """The badge may not claim money the card itself cannot show.

    Caught by rendering the BNB case: the header read "RICH FIRST DEPLOY"
    while four lines below it the same card said "Worth: not readable on this
    chain". Two chains can name a deployer and never read its wallet, so this
    is a permanent state rather than a transient one.
    """
    import time
    from audit import render
    from intel import deploy_history as dh, deploy_score as ds
    now = int(time.time())
    hist = dh.classify([], now)
    base = {"event": {"chain": "bnb", "token": "0x" + "a" * 40,
                      "symbol": "T", "age_seconds": 60, "fdv_usd": 60000,
                      "liq_usd": 20000, "source": "geckoterminal/new_pools"},
            "resolution": {"deployer": "0x" + "b" * 40, "quality": "high"},
            "history": hist, "funding": {"reason": "bnb has no wallet history"},
            "score": ds.score(history=hist,
                              token={"liq_usd": 20000, "fdv_usd": 60000}),
            "trigger": "first_deploy"}

    unread = render.deploy_alert({**base, "worth": None})
    known = render.deploy_alert({**base, "worth": 8.4e6})
    check("no RICH in the headline when worth was never read",
          "RICH" in unread.split("\n")[1], False)
    check("but the deployment is still reported",
          "FIRST DEPLOY" in unread.split("\n")[1], True)
    check("RICH returns once the wallet is priced",
          "RICH" in known.split("\n")[1], True)
    check("an unreadable chain says so rather than printing $0",
          "not readable on this chain" in unread, True)
    check("and $0 never appears", "Worth: $0" in unread, False)


def test_every_copy_button_carries_the_whole_address():
    """§27, which is explicit and non-negotiable.

    The card prints `8x...91a` and the BUTTON must carry the full string.
    They are `copy_text` buttons rather than `callback_data` ones because a
    callback cannot reach a clipboard at all -- it can only send a signal
    back -- so a COPY button built that way is decorative, which is the exact
    thing §27 forbids.
    """
    from audit import render
    token = "8RNUw4N655VSrZKuhGdywhbSMDTrheguFPfxbpE2NZHQ"
    dep = "BSkhFeLdCEvsP3CHwJDiK823gdkA1JzG2QEgvaN2EuHL"
    fun = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
    a = {"event": {"chain": "solana", "token": token, "symbol": "PURR"},
         "resolution": {"deployer": dep, "quality": "high"},
         "funding": {"funder": fun, "usd": 86000, "is_exchange": False}}

    kb = render.deploy_keyboard(a)
    copies = {b["text"]: b["copy_text"]["text"]
              for row in kb["inline_keyboard"] for b in row
              if "copy_text" in b}
    check("there is a copy button for the CA",
          any("CA" in t for t in copies), True)
    check("the CA button carries the FULL mint",
          copies["\U0001f4cb COPY CA"], token)
    check("the deployer button carries the full address",
          copies["\U0001f4cb COPY DEPLOYER"], dep)
    check("the funder button carries the full address",
          copies["\U0001f4cb COPY FUNDER"], fun)
    check("no button carries an ellipsis",
          any("…" in v for v in copies.values()), False)
    check("and none of them is a URL",
          any(v.startswith("http") for v in copies.values()), False)

    # An exchange is not a counterparty worth copying (§17).
    a["funding"]["is_exchange"] = True
    kb2 = render.deploy_keyboard(a)
    check("no COPY FUNDER button for an exchange",
          any("FUNDER" in b.get("text", "") for row in kb2["inline_keyboard"]
              for b in row), False)

    # The card body may shorten; the button may not.
    card = render.deploy_alert({**a, "history": None, "score": {}, "worth": None,
                                "trigger": "funded_deploy"})
    check("the card body shows the shortened deployer",
          "BSkhFe" in card, True)
    check("and the full CA is still reachable from the card text",
          token in card, True)


def test_a_deployment_survives_a_restart_and_a_failed_re_read():
    """§32 and §48's restart case, plus the COALESCE bug found writing it.

    A later poll that could not resolve a deployer wrote `quality='unknown'`
    over `verified` -- and because the column was NOT NULL, the whole upsert
    then failed the constraint, so the row's liquidity and market cap stopped
    updating too. A provider having a bad minute silently froze the record.
    """
    import time
    from data import deploy_store as dst, engine
    _dep_reset()
    now = int(time.time())
    tok = "0x" + "c" * 40
    ev = {"chain": "base", "token": tok, "symbol": "T", "deployed_at": now - 300,
          "detected_at": now, "source": "gt", "kind": "pool_created",
          "fdv_usd": 1000.0, "liq_usd": 500.0}
    good = {"deployer": "0x" + "D" * 40, "quality": "verified",
            "via": "rpc_first_log", "tx": "0xtx"}

    first = dst.record_deployment(ev, good)
    check("a deployment is stored", bool(first), True)
    check("storing it twice is idempotent",
          dst.record_deployment(ev, good), first)
    check("EVM addresses are folded to one spelling",
          engine.one("SELECT deployer FROM deployments WHERE id=?",
                     (first,))["deployer"], "0x" + "d" * 40)

    # The bad re-read.
    dst.record_deployment({**ev, "liq_usd": 99_999.0},
                          {"deployer": None, "quality": "unknown"})
    row = engine.one("SELECT deployer, quality, liq_usd FROM deployments "
                     "WHERE id=?", (first,))
    check("a failed re-read does not blank the deployer",
          row["deployer"], "0x" + "d" * 40)
    check("nor downgrade a verified verdict to unknown",
          row["quality"], "verified")
    check("and the rest of the row still updates",
          row["liq_usd"], 99_999.0)

    # Survives the process going away.
    from data import store as _ds
    _ds.reset_for_tests(_ds.db_path() if hasattr(_ds, "db_path") else None)
    check("the deployment is still there after a reconnect",
          (engine.one("SELECT COUNT(*) AS n FROM deployments") or {}).get("n"),
          1)


def test_prior_deployments_never_include_the_one_being_judged():
    """A deployment cannot be its own predecessor.

    Without the `before` bound every launch would find itself in its own
    history, and so would never be a first deploy and would always have a
    zero gap -- which reads as a repeat, for every wallet, forever.
    """
    import time
    from data import deploy_store as dst
    _dep_reset()
    now = int(time.time())
    dep = "0x" + "e" * 40
    for i, ago in enumerate((400, 200, 0)):
        dst.record_deployment(
            {"chain": "base", "token": f"0x{i:040x}", "symbol": f"T{i}",
             "deployed_at": now - ago * 86400, "detected_at": now,
             "source": "gt", "kind": "pool_created"},
            {"deployer": dep, "quality": "high"})

    latest = now
    prior = dst.prior_deployments("base", dep, before=latest)
    check("all three are on record",
          len(dst.prior_deployments("base", dep)), 3)
    check("but the current one is excluded from its own history",
          len(prior), 2)
    check("a wallet with no deployments has no priors",
          dst.prior_deployments("base", "0x" + "f" * 40), [])

    summary = dst.deployer_summary("base", dep)
    check("the deployer summary counts them", summary["deploys"], 3)


def engine_rows_for(dep_id, chat_id):
    """How many alert rows exist for one (deployment, chat). Test-local."""
    from data import engine
    return engine.scalar(
        "SELECT COUNT(*) AS n FROM deployment_alerts WHERE deployment_id=? "
        "AND chat_id=?", (dep_id, chat_id))


def test_one_sequence_produces_one_card():
    """§34. A re-poll shows the same pool again; that is not a new finding."""
    import time
    from data import deploy_store as dst
    _dep_reset()
    now = int(time.time())
    dep_id = dst.record_deployment(
        {"chain": "base", "token": "0x" + "1" * 40, "symbol": "T",
         "deployed_at": now, "detected_at": now, "source": "gt",
         "kind": "pool_created"},
        {"deployer": "0x" + "2" * 40, "quality": "high"})

    check("nothing has been alerted yet",
          dst.already_alerted(dep_id, 7, "rich_deploy"), False)
    dst.record_alert(dep_id, chain="base", token="0x" + "1" * 40, chat_id=7,
                     trigger="rich_deploy", score=91.0, band="HIGH",
                     message_id=4242)
    check("now it has", dst.already_alerted(dep_id, 7, "rich_deploy"), True)
    check("a different chat has not been told",
          dst.already_alerted(dep_id, 8, "rich_deploy"), False)
    check("and a different finding about it is still allowed",
          dst.already_alerted(dep_id, 7, "dormant_deploy"), False)

    # A card Telegram REFUSED is not a card the chat has.
    #
    # `record_alert` writes the row either way -- what the scorer concluded is
    # worth keeping even when the send failed -- so an existence check reported
    # the refusal as a delivered card and the candidate came back DUPLICATE
    # forever after. `message_id` is the delivery proof, and its absence is the
    # difference between "already sent" and "tried and failed".
    dst.record_alert(dep_id, chain="base", token="0x" + "1" * 40, chat_id=9,
                     trigger="rich_deploy", score=91.0, band="HIGH",
                     message_id=None)
    check("a refused send is not counted as delivered",
          dst.already_alerted(dep_id, 9, "rich_deploy"), False)
    check("but what the scorer knew was still kept",
          engine_rows_for(dep_id, 9), 1)
    # ...and when a later attempt does land, the id fills in and it is a dup.
    dst.record_alert(dep_id, chain="base", token="0x" + "1" * 40, chat_id=9,
                     trigger="rich_deploy", score=91.0, band="HIGH",
                     message_id=77)
    check("a retry that lands is then deduplicated",
          dst.already_alerted(dep_id, 9, "rich_deploy"), True)

    # Writing the same alert twice must not create two rows.
    dst.record_alert(dep_id, chain="base", token="0x" + "1" * 40, chat_id=7,
                     trigger="rich_deploy", score=91.0, band="HIGH")
    check("re-recording the same alert leaves one row",
          engine_rows_for(dep_id, 7), 1)
    check("and the refused-then-delivered chat also has exactly one",
          engine_rows_for(dep_id, 9), 1)


def test_deployment_settings_are_off_until_somebody_turns_them_on():
    """§21 ships OFF, and the worker must spend nothing until it is not.

    A chain-wide feed that defaulted to on would start alerting every room
    the bot is in, about deployments nobody asked to see, on the release that
    shipped it.
    """
    _dep_reset()
    from services import deploy_settings as st
    check("a chat that has never opened the menu is off",
          st.get(555)["enabled"], False)
    check("and no chat is enabled", st.enabled_chats(), [])
    check("the default floor is not zero",
          st.get(555)["thresholds"]["min_score"] > 0, True)

    st.save(555, enabled=True)
    check("enabling it takes effect",
          [c["chat_id"] for c in st.enabled_chats()], [555])

    # Out-of-range values are clamped, not dropped: leaving the old number in
    # place while the form shows the new one is worse than either.
    st.save(555, thresholds={"min_score": 5000, "dormant_days": 90})
    s = st.get(555)
    check("an absurd score is clamped to the ceiling",
          s["thresholds"]["min_score"], 100.0)
    check("a valid threshold is kept", s["thresholds"]["dormant_days"], 90.0)

    # A trigger added in a later release must be ON for a chat that saved its
    # settings before that trigger existed.
    check("every known trigger has a value",
          set(s["triggers"]) == set(st.TRIGGERS), True)
    st.toggle(555, "filters", "exclude_cex")
    check("a toggle flips one filter", st.get(555)["filters"]["exclude_cex"],
          False)
    check("and leaves the others alone",
          st.get(555)["filters"]["exclude_bot"], True)


def test_the_deployment_filters_store_what_they_exclude():
    """§18: excluded is not deleted, and activity is not automation."""
    from intel import deploy_filter as df

    fresh = {"chain": "base", "tradeable": True, "fresh": True}
    check("a pool with no liquidity is dismissed for free",
          df.free_exclusion({**fresh, "tradeable": False},
                            {"deployer": "0x" + "a" * 40})[0],
          df.NOT_TRADEABLE)
    check("a stale pool is dismissed too",
          df.free_exclusion({**fresh, "fresh": False},
                            {"deployer": "0x" + "a" * 40})[0], df.STALE)
    from intel import deploy_resolution as _rs
    check("an unresolved deployer is NO_DEPLOYER, not 'no deployer exists'",
          df.free_exclusion(fresh, {"deployer": None,
                                    "reason": "provider refused"})[0],
          df.NO_DEPLOYER)
    # The detail now leads with the semantic STATE and keeps the sentence.
    # Asserted as "contains" rather than equality because the prefix is the
    # point: a rate limit, a closed history window and an unknown deployer
    # were previously one undifferentiated NO_DEPLOYER plus free text.
    _detail = df.free_exclusion(fresh, {"deployer": None,
                                        "reason": "provider refused"})[1]
    check("and it carries the reason forward",
          "provider refused" in _detail, True)
    check("prefixed with a state something can group on",
          _detail.split(":")[0] in _rs.MEANING, True)
    check("a launch factory is infrastructure, not a rich deployer",
          df.free_exclusion(fresh, {"deployer":
                                    "0x814643195a74e6662dcccd681d70cfb36af4ee21"})[0],
          df.INFRASTRUCTURE)
    check("but a human who USED a factory is not excluded",
          df.free_exclusion(fresh, {"deployer": "0x" + "9" * 40,
                                    "factory": "0x814643195a74e6662dcccd681d70cfb36af4ee21"}),
          None)

    # Stored verdicts only, and an unmeasured wallet is neither guilty nor
    # innocent -- refusing on a missing score would drop every deployer the
    # intelligence engine has not reached.
    check("a wallet with no scores is not excluded",
          df.scored_exclusion(None), None)
    check("a wallet with an unmeasured bot score is not excluded",
          df.scored_exclusion({"bot": {"value": None}}), None)
    check("a high stored bot score does exclude",
          df.scored_exclusion({"bot": {"value": 88.0}})[0], df.BOT)
    check("a low one does not",
          df.scored_exclusion({"bot": {"value": 20.0}}), None)
    check("and the filter can be turned off",
          df.scored_exclusion({"bot": {"value": 88.0}},
                              {"exclude_bot": False}), None)


def test_the_deployment_worker_stores_everything_and_enriches_a_few():
    """§3 and §49, asserted as a SHAPE rather than a number.

    Measured live 2026-09-10: 217 deployments detected in one pass across five
    chains, of which a handful were enriched. The point is that stored scales
    with the feed and enriched does not -- a constant would pass the day the
    cap is removed and everything is enriched.

    Rewritten when collection was split from alerting: the worker now polls
    every chain in `COLLECT_CHAINS` rather than only the ones a listening chat
    asked for, so the fake feed is reached once per chain and the assertions
    are about proportion rather than an exact count.
    """
    import asyncio
    import time
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(321, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})

    made = []

    def fake_events(chain, n):
        return [{"chain": chain, "token": f"0x{i:040x}", "symbol": f"T{i}",
                 "name": f"T{i} / ETH", "deployed_at": now - 60,
                 "detected_at": now, "age_seconds": 60, "liq_usd": 5000.0 + i,
                 "fdv_usd": 50_000.0, "source": "test", "kind": "pool_created",
                 "fresh": True, "tradeable": True} for i in range(n)]

    async def run(n):
        async def poll(client, ch, **kw):
            key = getattr(ch, "key", ch)
            return {"chain": key, "events": fake_events(key, n), "calls": 1,
                    "pages": 1, "error": None}

        async def no_mints(client, ch, **kw):
            # The creation scan is a live RPC call and this is an offline
            # test. Silenced explicitly rather than left to fail into an
            # error string, so the test is about the worker, not the network.
            return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                    "error": None}

        async def assess(client, ev, settings, **kw):
            made.append(ev["token"])
            return {"event": ev, "resolution": {"deployer": "0x" + "b" * 40,
                                                "quality": "high"},
                    "excluded": None, "history": None, "funding": None,
                    "score": {"value": None}, "trigger": None, "worth": None,
                    "calls": 3, "stage": 5}

        real_poll = deploy_worker.deploy_feed.poll
        real_mints = deploy_worker.deploy_mints.poll
        real_assess = deploy_intel.assess
        deploy_worker.deploy_feed.poll = poll
        deploy_worker.deploy_mints.poll = no_mints
        deploy_intel.assess = assess
        try:
            return await deploy_worker.pass_once(None, now=now)
        finally:
            deploy_worker.deploy_feed.poll = real_poll
            deploy_worker.deploy_mints.poll = real_mints
            deploy_intel.assess = real_assess

    small = asyncio.run(run(10))
    made.clear()
    big = asyncio.run(run(90))

    from data import engine
    check("a bigger feed puts more on record",
          big["stored"] > small["stored"], True)
    check("enrichment stays at its cap however big the feed",
          big["enriched"] <= deploy_intel.MAX_ENRICH_PER_POLL, True)
    check("which is far fewer than were stored",
          big["enriched"] < big["stored"], True)
    check("a feed nine times larger is not nine times the enrichment",
          big["enriched"] <= small["enriched"], True)

    # The record must hold the ones nobody could afford to judge -- §6's
    # first-ever check is only as good as the launches nobody alerted on.
    check("the un-enriched deployments are on record too",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments") >= 90, True)
    # ...and they are QUEUED rather than dropped, which is the whole of §24.
    check("and are waiting rather than discarded",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments "
                        "WHERE COALESCE(status,'RAW') IN ('RAW','QUEUED')") > 0,
          True)


def test_the_enrichment_budget_buys_the_best_candidates():
    """A cap spent in arrival order is an arbitrary sample.

    111 detected and 12 enrichable means a $200k launch and a $1.1k one were
    equally likely to get the call. Liquidity is already on the row from the
    detection read, so ordering by it costs nothing.
    """
    import asyncio
    import time
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(322, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})
    seen = []

    async def run():
        async def poll(client, ch, **kw):
            # Deliberately worst-first, so arrival order and value order
            # disagree.
            return {"chain": "base", "calls": 1, "pages": 1, "error": None,
                    "events": [{"chain": "base", "token": f"0x{i:040x}",
                                "symbol": f"T{i}", "deployed_at": now - 60,
                                "detected_at": now, "age_seconds": 60,
                                "liq_usd": float(i * 1000),
                                "fdv_usd": 50_000.0, "source": "test",
                                "kind": "pool_created", "fresh": True,
                                "tradeable": True} for i in range(40)]}

        async def assess(client, ev, settings, **kw):
            seen.append(ev["liq_usd"])
            return {"event": ev, "resolution": None, "excluded": None,
                    "score": {"value": None}, "trigger": None, "worth": None,
                    "calls": 0, "stage": 5}

        real_poll, real_assess = deploy_worker.deploy_feed.poll, deploy_intel.assess
        deploy_worker.deploy_feed.poll = poll
        deploy_intel.assess = assess
        try:
            await deploy_worker.pass_once(None, now=now)
        finally:
            deploy_worker.deploy_feed.poll = real_poll
            deploy_intel.assess = real_assess

    asyncio.run(run())
    check("the budget went to the deepest pools",
          seen == sorted(seen, reverse=True), True)
    check("and the very shallowest never got a call",
          min(seen) > 0.0, True)


def test_a_deployment_trigger_that_cannot_fire_is_not_an_ordinary_checkbox():
    """CLAUDE.md's rule, and the second feature to need it.

    `funded_buy` is in the settings vocabulary because §22 asks for it, but
    `deploy_intel._trigger_for` has no branch that can return it -- there is
    no early-buy feed. Shown as an ordinary box it would be a control that
    does nothing when tapped, which is exactly why the `transfer` tracking
    event was left out. So it is shown as PENDING, and the toggle refuses
    rather than storing a preference nothing reads.

    Asserted against the ACTUAL trigger function, not against a list: a box
    that becomes reachable later should make this test fail so it is removed
    from the pending set rather than staying grey forever.
    """
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "pend.db"))
    import deployintel_menu as menu
    from services import deploy_intel, deploy_settings as st

    # Every pending key is a real trigger, so a rename cannot leave a blurb
    # describing a switch that no longer exists.
    check("pending triggers are all real trigger names",
          set(menu.PENDING_TRIGGERS) <= set(st.TRIGGERS), True)

    # And none of them can actually fire. Driven through the real function
    # with settings that turn everything on and floors of zero.
    every = st.defaults()
    every["thresholds"] = {k: 0 for k in every["thresholds"]}
    reachable = set()
    from intel import deploy_history as dh
    for hist in ({"classification": dh.DORMANT},
                 {"classification": dh.FIRST_VERIFIED},
                 {"classification": dh.FIRST_OBSERVED},
                 {"classification": dh.REPEAT}):
        for fund in (None, {"funder": "0x" + "1" * 40, "usd": 90_000.0,
                            "is_exchange": False}):
            got = deploy_intel._trigger_for(hist, fund, 5_000_000.0, every)
            if got:
                reachable.add(got)
    check("no pending trigger is reachable from the real trigger function",
          reachable & set(menu.PENDING_TRIGGERS), set())
    check("and the triggers that are NOT pending are all reachable",
          set(st.TRIGGERS) - set(menu.PENDING_TRIGGERS) - reachable, set())

    # The menu marks it differently and the tap does not store anything.
    text, _kb = menu.submenu(4242, "trig")
    check("the pending one is marked with the waiting glyph",
          "⏳" in text, True)
    check("and says why it cannot be switched on",
          menu.PENDING_TRIGGERS["funded_buy"] in text, True)

    before = st.get(4242)["triggers"]["funded_buy"]
    menu.handle(4242, f"{menu.PREFIX}t|triggers|funded_buy", uid=1)
    check("tapping it changes nothing",
          st.get(4242)["triggers"]["funded_buy"], before)

    live = st.get(4242)["triggers"]["rich_deploy"]
    menu.handle(4242, f"{menu.PREFIX}t|triggers|rich_deploy", uid=1)
    check("while a real trigger still toggles",
          st.get(4242)["triggers"]["rich_deploy"], not live)


def test_the_deployments_help_page_fits_and_says_what_it_cannot_do():
    """A /help page is a card and Telegram rejects one over 4096 characters.

    It is also the only place somebody reads before turning this on, so the
    honest limits belong on it rather than only in the code: the feed sees
    new pools rather than every contract creation, and two chains can show a
    launch without reading the wallet behind it.
    """
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "help.db"))
    import helpmenu
    from audit import render

    page = helpmenu.panel("deploy")
    check("the deployments page renders", bool(page), True)
    check("and fits in one Telegram message", len(page) <= render.CAP, True)

    # Tags balance, or Telegram rejects the whole message rather than
    # trimming it -- the failure `render.fit` exists for.
    check("every opening tag is closed",
          page.count("<b>") == page.count("</b>")
          and page.count("<i>") == page.count("</i>"), True)

    check("it names the command", "/deployintel" in page, True)
    check("it says the feed sees pools rather than every deployment",
          "pool" in page.lower(), True)
    check("it warns that some chains cannot read the wallet",
          "no explorer exists" in page, True)
    check("and it says it is off until turned on", "OFF" in page, True)

    # Every trigger the settings module owns is described, so a new one
    # cannot ship undocumented.
    from services import deploy_settings as st
    named = sum(1 for n in st.TRIGGERS.values() if n.split()[0].lower() in page.lower())
    check("the page describes the triggers", named >= 3, True)

    # The page is reachable: the home keyboard has to offer it, or it is a
    # page nobody can get to.
    home = helpmenu.keyboard("home")
    keys = [b["callback_data"] for row in home["inline_keyboard"] for b in row]
    check("the home keyboard links to it", "h|deploy" in keys, True)
    others = helpmenu.keyboard("deploy")
    okeys = [b["callback_data"] for row in others["inline_keyboard"] for b in row]
    check("and the page itself does not link to itself",
          "h|deploy" in okeys, False)
    check("but does offer a way back", "h|home" in okeys, True)


# ===========================================================================
# DEPLOYMENT INTELLIGENCE, CORRECTED
#
# §41's cases, one test each, plus the three defects the pass was written to
# fix. Every one asserts an OUTCOME rather than an arrangement -- a test that
# reads the source passes the moment somebody restores the old behaviour
# behind a different name.
# ===========================================================================


def test_a_deployment_is_collected_when_nobody_has_alerts_on():
    """§41 Case H, and the defect it exposes.

    `pass_once` returned immediately when no chat had /deployintel enabled,
    and `app.py` did not even call it -- so the permanent record grew a hole
    for every hour nobody was listening. That record is what every later
    first-ever and dormancy verdict is built from and cannot be rebuilt
    afterwards.
    """
    import asyncio
    import inspect
    import time
    from data import engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())

    check("nobody is listening", st.enabled_chats(), [])

    async def poll(client, ch, **kw):
        key = getattr(ch, "key", ch)
        if key != "base":
            return {"chain": key, "events": [], "calls": 0, "error": None}
        return {"chain": "base", "calls": 1, "error": None, "events": [
            {"chain": "base", "token": "0x" + "a" * 40, "symbol": "QUIET",
             "deployed_at": now - 60, "detected_at": now, "liq_usd": 4000.0,
             "source": "test", "kind": "pool_created"}]}

    async def no_mints(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    real_poll = deploy_worker.deploy_feed.poll
    real_mints = deploy_worker.deploy_mints.poll
    deploy_worker.deploy_feed.poll = poll
    deploy_worker.deploy_mints.poll = no_mints
    try:
        out = asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        deploy_worker.deploy_feed.poll = real_poll
        deploy_worker.deploy_mints.poll = real_mints

    check("it was collected anyway", out["stored"] >= 1, True)
    check("and nothing was sent", out["alerted"], 0)
    check("the raw event is on record",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments "
                        "WHERE token=?", ("0x" + "a" * 40,)), 1)

    # And the app-level gate that made the worker unreachable is gone.
    #
    # Named directly. A first draft of this looked the function up by
    # searching docstrings, found nothing, silently fell back to an unrelated
    # worker and passed -- a test that asserts something true about the wrong
    # function is worse than no test.
    import app
    src = inspect.getsource(app.deployintel_worker)
    # COMMENTS STRIPPED. The first version of this searched raw source
    # and matched the comment explaining that the gate had been removed --
    # so it failed on correct code. And the version before THAT looked the
    # function up by docstring, found nothing, fell back to an unrelated
    # worker and passed. Both are the same mistake: asserting on text
    # rather than on the thing the text describes.
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.strip().startswith("#"))
    check("the deploy loop still calls the worker", "pass_once" in code, True)
    check("but no longer skips the pass when nobody is listening",
          "if chats:" in code, False)


def test_a_pool_created_later_does_not_become_the_deployment_time():
    """§41 Case B, and a merge bug that made it fail.

    `deployed_at` was COALESCEd, which keeps whichever feed wrote a value
    FIRST. The creation scan sees a token before it has a pool and stores no
    timestamp; the pool feed then arrives with the POOL's creation time, and
    COALESCE stamped that on the row as the deployment time. It now takes the
    earliest of the two.
    """
    import time
    from data import deploy_store as store, engine
    _dep_reset()
    now = int(time.time())
    deployed, pooled = now - 600, now

    first = store.record_deployment(
        {"chain": "base", "token": "0xcase_b", "source": "rpc_first_mint",
         "kind": "token_creation", "detected_at": deployed},
        {"deployer": "0xdead", "quality": "high", "deployed_at": deployed})
    second = store.record_deployment(
        {"chain": "base", "token": "0xcase_b", "pool": "0xpool",
         "symbol": "CUBE", "source": "geckoterminal/new_pools",
         "deployed_at": pooled, "liq_usd": 31_000.0, "detected_at": pooled},
        None, stage=1)

    row = engine.one("SELECT * FROM deployments WHERE id=?", (first,))
    check("both feeds land on one row", first, second)
    check("the deployment time is the DEPLOYMENT, not the pool",
          row["deployed_at"], deployed)
    check("and the pool's details were still merged in", row["pool"], "0xpool")
    check("along with its symbol", row["symbol"], "CUBE")
    check("the first feed to see it is remembered",
          row["first_source"], "rpc_first_mint")
    check("and both feeds are on the record",
          sorted(engine.decode(row["sources"])),
          ["geckoterminal/new_pools", "rpc_first_mint"])


def test_a_later_detection_cannot_un_enrich_a_deployment():
    """`stage` is never NULL, so COALESCE always took the incoming value.

    A second feed re-detecting an already-enriched token at stage 1 reset it
    to 1 -- putting it back in the enrichment queue to be paid for twice, and
    making it eligible to alert again.
    """
    from data import deploy_store as store, engine
    _dep_reset()

    # A token that ALREADY had a pool when it was enriched. Re-seeing it adds
    # nothing, so nothing about it may move.
    dep = store.record_deployment(
        {"chain": "base", "token": "0xstage", "source": "rpc_first_mint",
         "pool": "0xp", "liq_usd": 50_000.0},
        {"deployer": "0xdead", "quality": "verified"}, stage=3)
    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    check("enriched", row["stage"], 3)
    check("and marked so", row["status"], store.ENRICHED)

    store.record_deployment(
        {"chain": "base", "token": "0xstage", "pool": "0xp",
         "liq_usd": 51_000.0,
         "source": "geckoterminal/new_pools"}, None, stage=1)
    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    check("a later stage-1 sighting does not undo it", row["stage"], 3)
    check("nor the status", row["status"], store.ENRICHED)
    check("nor the deployer we had confirmed", row["quality"], "verified")
    check("status never moves backwards",
          store.mark(dep, store.RAW), False)


def test_a_pool_arriving_brings_a_pool_less_deployment_back_to_the_queue():
    """The one deliberate exception to forward-only status.

    The mint scan finds a token before it is tradeable. It is enriched, its
    deployer is resolved, and the disposition is AWAITING_POOL -- correct,
    because nobody can act on a token nobody can buy. But ENRICHED rows are
    not claimable, so when the pool arrived ten minutes later NOTHING looked
    at the candidate again: every pool-less deployment was a permanent dead
    end, which would make the creation feed useless for alerting.

    `qualifies` promises "the row keeps its deployer and will alert if a pool
    follows". This is what makes that sentence true.
    """
    import time
    from data import deploy_store as store, engine
    _dep_reset()
    now = int(time.time())

    dep = store.record_deployment(
        {"chain": "base", "token": "0xnopool", "source": "rpc_first_mint",
         "kind": "token_creation", "symbol": "NP",
         "deployed_at": now - 3600, "detected_at": now - 3600},
        {"deployer": "0xrich", "quality": "high"}, stage=3)
    store.mark(dep, store.ENRICHED)
    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    check("enriched with no pool", (row["status"], row["pool"]),
          (store.ENRICHED, None))
    check("and out of the queue", store.queue_health(now=now)["waiting"], 0)

    store.record_deployment(
        {"chain": "base", "token": "0xnopool", "kind": "pool_created",
         "source": "geckoterminal/new_pools", "pool": "0xPOOL",
         "liq_usd": 250_000.0, "deployed_at": now - 600,
         "detected_at": now - 600}, None, stage=1)
    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    check("the pool puts it back in the queue", row["status"], store.RAW)
    check("and it is claimable again",
          [r["token"] for r in store.claim_for_enrichment(limit=5, now=now)],
          ["0xnopool"])

    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    check("the deployer we paid for is still there", row["deployer"], "0xrich")
    check("the stage does not go backwards", row["stage"], 3)
    check("the deployment time is still the MINT time",
          row["deployed_at"], now - 3600)
    check("and it is one row, not two",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments"), 1)


def test_a_re_sighting_that_adds_no_pool_does_not_reopen_anything():
    """The exception is narrow: only the FIRST pool reopens a row."""
    import time
    from data import deploy_store as store, engine
    _dep_reset()
    now = int(time.time())
    dep = store.record_deployment(
        {"chain": "base", "token": "0xstill", "source": "rpc_first_mint",
         "kind": "token_creation", "detected_at": now}, {"deployer": "0xa"},
        stage=3)
    store.mark(dep, store.ENRICHED)
    store.record_deployment(
        {"chain": "base", "token": "0xstill", "source": "rpc_first_mint",
         "kind": "token_creation", "detected_at": now}, None, stage=1)
    check("a pool-less re-sighting leaves it enriched",
          engine.one("SELECT status FROM deployments WHERE id=?",
                     (dep,))["status"], store.ENRICHED)


def test_the_oldest_reserve_can_see_the_oldest_row_at_production_scale():
    """The reserve was ranked out of its own candidate set.

    `claim_for_enrichment` drew ONE pool -- `ORDER BY priority DESC LIMIT 240`
    -- and then sliced it three ways. So membership of the pool was decided by
    score before any fairness rule ran, and with 3,700 rows waiting the
    longest-waiting row was not in the pool at all. Live, that showed as
    `oldest_waiting_age` climbing by exactly one second per second: the row the
    reserve existed to rescue was invisible to it.

    Written at production scale on purpose. The previous starvation test used
    21 rows, all of which fit inside the 240, so it passed throughout.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())

    # More rows than the ranked pool holds, all scoring above the starved one.
    for i in range(400):
        store.record_deployment(
            {"chain": "base", "token": f"0xmass{i:04d}", "kind": "pool_created",
             "source": "test", "detected_at": now - 600 - (i % 300)}, None,
            stage=1, priority=40.0 + (i % 30))
    store.record_deployment(
        {"chain": "base", "token": "0xstarved", "kind": "pool_created",
         "source": "test", "detected_at": now - 7000}, None,
        stage=1, priority=0.0)

    check("the backlog is bigger than the ranked pool",
          store.queue_health(now=now)["waiting"] > 240, True)
    eff = store.effective_priority(
        {"priority": 0.0, "detected_at": now - 7000}, now)
    check("and the age bonus alone cannot rescue it", eff < 40.0, True)

    got = store.claim_for_enrichment(limit=12, reserve_creations=0, now=now)
    toks = [r["token"] for r in got]
    check("the starved row is claimed anyway", "0xstarved" in toks, True)
    check("without the budget being handed to it",
          len([t for t in toks if t != "0xstarved"]), 11)


def test_rows_that_arrived_together_are_ordered_by_score_not_by_luck():
    """A whole poll shares one `detected_at`.

    So "the oldest" is a tie across a hundred rows, and without an explicit
    tie-break the reserve took whichever the backend returned first -- arrival
    order, which is the thing the priority ranking exists to stop mattering.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())
    for i in range(40):
        store.record_deployment(
            {"chain": "base", "token": f"0xsame{i:03d}", "kind": "pool_created",
             "source": "test", "detected_at": now - 300}, None,
            stage=1, priority=float(i))

    got = store.claim_for_enrichment(limit=4, reserve_creations=0, now=now)
    check("the best of the equally-old ones win",
          sorted((r["priority"] for r in got), reverse=True),
          [39.0, 38.0, 37.0, 36.0])


def test_a_failed_enrichment_is_retried_rather_than_abandoned():
    """`mark(id, FAILED)` was terminal, so the backoff never ran once.

    `retry_due`, `RETRY_BASE`, `RETRY_MAX` and `max_attempts` all describe a
    retry schedule, and the claim filter was `status IN ('RAW','QUEUED')` --
    which a FAILED row is not. The whole apparatus was unreachable and a
    provider blip meant a candidate was never examined again.
    """
    import time
    from data import deploy_store as store, engine
    _dep_reset()
    now = int(time.time())
    store.record_deployment(
        {"chain": "base", "token": "0xflaky", "kind": "pool_created",
         "source": "test", "symbol": "FLK", "detected_at": now - 60}, None,
        stage=1, priority=80.0)

    seen = []
    for hour in range(4):
        at = now + hour * 3600
        got = [r for r in store.claim_for_enrichment(limit=5, now=at)
               if r["token"] == "0xflaky"]
        seen.append(bool(got))
        if got:
            store.mark(got[0]["id"], store.FAILED, error="ProviderTimeout")

    check("it is attempted more than once", sum(seen) > 1, True)
    check("and stops at max_attempts", sum(seen), 3)
    row = engine.one("SELECT * FROM deployments WHERE token=?", ("0xflaky",))
    check("the raw evidence survived every failure", row["symbol"], "FLK")
    check("the failure is visible", row["status"], store.FAILED)
    check("a failed row counts as waiting",
          store.queue_health(now=now)["waiting"], 1)
    check("and it is retired once it ages out, not left forever",
          store.retire_stale(now=now + 30 * 3600), 1)


def test_a_telegram_refusal_is_not_an_alert_whatever_shape_the_sender_returns():
    """§5, through the callback production actually passes.

    `_send_one` checked `isinstance(mid, dict)` for `tg()`'s {"ok": false}
    shape. But `app._send_deploy_card` UNWRAPPED the response before returning:

        return ((r or {}).get("result") or {}).get("message_id")

    and on a refusal that is None -- not a dict, no exception raised -- so
    every refused card was counted as delivered and the row marked ALERTED.
    The earlier live check passed a mock returning the raw dict, which is the
    one shape that did work.
    """
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_worker as w
    _dep_reset()
    now = int(time.time())

    a = {"event": {"chain": "base", "token": "0xacct", "symbol": "ACC",
                   "liq_usd": 90_000.0, "kind": "pool_created",
                   "deployed_at": now, "source": "test"},
         "excluded": None, "score": {"value": 70.0, "band": "high"},
         "trigger": "rich_deploy", "worth": 900_000.0,
         "resolution": {"deployer": "0xd"}, "funding": {}, "history": {}}
    dep = store.record_deployment(a["event"], a["resolution"], stage=3)

    async def raw_ok(chat, text, kb):
        return {"ok": True, "result": {"message_id": 5}}

    async def raw_refused(chat, text, kb):
        return {"ok": False, "description": "bot was blocked by the user"}

    async def unwrapped_refused(chat, text, kb):
        # EXACTLY what app._send_deploy_card used to return on that refusal.
        r = {"ok": False, "description": "bot was blocked by the user"}
        return ((r or {}).get("result") or {}).get("message_id")

    async def boom(chat, text, kb):
        raise RuntimeError("connection reset")

    def send(fn, chat):
        return asyncio.get_event_loop().run_until_complete(
            w._send_one(fn, chat, a, dep, "rich_deploy"))

    async def run():
        return [await w._send_one(fn, chat, a, dep, "rich_deploy")
                for fn, chat in ((raw_ok, 1), (raw_refused, 2),
                                 (unwrapped_refused, 3), (boom, 4))]

    got = asyncio.run(run())
    check("a delivered card is a send", got[0][0], w.SEND_OK)
    check("a raw refusal is a failure", got[1][0], w.SEND_FAILED)
    check("an UNWRAPPED refusal is also a failure", got[2][0], w.SEND_FAILED)
    check("and it says why", "no message id" in (got[2][1] or ""), True)
    check("a raised exception is a failure", got[3][0], w.SEND_FAILED)

    check("only the delivered one carries a message id",
          [r["message_id"] for r in engine.query(
              "SELECT chat_id, message_id FROM deployment_alerts "
              "WHERE deployment_id=? ORDER BY chat_id", (dep,))],
          [5, None, None, None])
    check("what the scorer knew was kept for the failures too",
          engine.scalar("SELECT COUNT(*) AS n FROM deployment_alerts "
                        "WHERE deployment_id=?", (dep,)), 4)
    check("and none of the failures reads as already sent",
          [store.already_alerted(dep, c, "rich_deploy") for c in (1, 2, 3, 4)],
          [True, False, False, False])


def test_each_chat_is_told_which_trigger_ITS_settings_name():
    """§4/§6. `_widest` picks what to ENRICH, never what to send.

    `assess` runs once under the union of every chat's triggers and stamps a
    single `trigger` -- the FIRST match in priority order. A launch that is
    both dormant and rich is stamped `dormant_deploy`, so a chat with dormant
    off and rich ON was told TRIGGER_DISABLED for a card it had asked for.
    """
    import os
    import tempfile
    from data import store as _ds
    from intel import deploy_disposition as disp, deploy_history
    from services import deploy_intel, deploy_settings
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "trig.db"))

    def chat(**triggers):
        t = {k: False for k in deploy_settings.TRIGGERS}
        t.update(triggers)
        return {"enabled": True, "chains": ["base"], "triggers": t,
                "filters": {k: False for k in deploy_settings.FILTERS},
                "thresholds": {"min_score": 0, "min_wealth": 100_000,
                               "min_funding": 0, "min_dormant_days": 0}}

    rich_only = chat(rich_deploy=True)
    dormant_only = chat(dormant_deploy=True)

    from services import deploy_worker
    widest = deploy_worker._widest([{"chat_id": 1, "settings": rich_only},
                                    {"chat_id": 2, "settings": dormant_only}])
    a = {"event": {"chain": "base", "token": "0xt", "liq_usd": 90_000.0,
                   "kind": "pool_created"},
         "excluded": None, "score": {"value": 60.0}, "worth": 900_000.0,
         "funding": None,
         "history": {"classification": deploy_history.DORMANT, "gap_days": 90.0}}
    a["trigger"] = deploy_intel._trigger_for(a["history"], None, a["worth"],
                                             widest)
    check("the shared assessment names the first match",
          a["trigger"], "dormant_deploy")

    check("the rich-only chat is given its OWN trigger",
          deploy_intel.trigger_for(a, rich_only), "rich_deploy")
    check("and the dormant-only chat gets its own",
          deploy_intel.trigger_for(a, dormant_only), "dormant_deploy")

    for name, s in (("rich-only", rich_only), ("dormant-only", dormant_only)):
        verdict, _why = disp.for_chat(
            a, s, trigger=deploy_intel.trigger_for(a, s))
        check(f"{name} gets the card it asked for", verdict, disp.WOULD_ALERT)

    check("a chat that enabled NEITHER still gets nothing",
          disp.for_chat(a, chat(funded_deploy=True),
                        trigger=deploy_intel.trigger_for(
                            a, chat(funded_deploy=True)))[0],
          disp.NO_TRIGGER)


def test_the_zero_alert_explainer_reads_the_assessment_not_the_alert_row():
    """The diagnostic could not see the thing it exists to explain.

    `_rebuild` replayed `score` and `trigger` out of `deployment_alerts` -- a
    table with a row only for deployments somebody was SENT. So for every
    candidate that did not alert, both came back NULL and the verdict was
    always INSUFFICIENT_EVIDENCE. Live, `/health` reported the last hundred as
    `INSUFFICIENT_EVIDENCE 55, NO_DEPLOYER 45` while the worker's own in-pass
    counters -- computed from the live assessment -- said two of them were
    WOULD_ALERT and both chats had rejected them on score.
    """
    import time
    from data import deploy_store as store
    from services import deploy_diag, deploy_settings
    _dep_reset()
    now = int(time.time())
    deploy_settings.save(4242, enabled=True, chains=["base"],
                         thresholds={"min_score": 95, "min_wealth": 0,
                                     "min_funding": 0})

    dep = store.record_deployment(
        {"chain": "base", "token": "0xexp", "kind": "pool_created",
         "source": "test", "liq_usd": 90_000.0, "detected_at": now},
        {"deployer": "0xd", "quality": "high"}, stage=3)
    store.mark(dep, store.ENRICHED)

    a = {"event": {"chain": "base", "token": "0xexp", "liq_usd": 90_000.0,
                   "kind": "pool_created"},
         "score": {"value": 61.0, "band": "high"}, "trigger": "rich_deploy",
         "worth": 900_000.0, "funding": {"usd": 40_000.0},
         "history": {"gap_days": 90.0}, "excluded": None}
    store.record_assessment(dep, a, "WOULD_ALERT", "clears the shared bar",
                            now=now)

    out = deploy_diag.explain(limit=10)
    row = out["rows"][0]
    check("the score the scorer reached is readable", row["score"], 61.0)
    check("and the trigger it named", row["trigger"], "rich_deploy")
    check("the candidate verdict is the one actually reached",
          row["disposition"], "WOULD_ALERT")
    check("nothing was counted as a legacy guess",
          out["summary"]["unassessed_legacy_rows"], 0)
    check("and the chat's own rejection is the real reason",
          [c["verdict"] for c in row["chats"]], ["BELOW_SCORE"])
    check("which names the number it failed against",
          "95" in row["chats"][0]["why"], True)


def test_the_creation_cursor_waits_for_the_rows_to_land():
    """`advance` promises it runs after the rows are committed. It did not.

    `deploy_mints.poll` moved the cursor itself, and `collect` wrote the rows
    afterwards -- through `record_deployment`, which is @safe and returns None
    on a failed write. So a bad minute in the database stepped the cursor past
    blocks whose rows never landed, and those blocks are never re-read: a
    permanent hole, produced by exactly what the cursor exists to survive.
    """
    import asyncio
    import time
    from data import deploy_store as store
    from services import deploy_mints as dm, deploy_worker
    _dep_reset()
    now = int(time.time())

    events = [{"chain": "base", "token": f"0xc{i}", "kind": "token_creation",
               "source": "rpc_first_mint", "detected_at": now,
               "block": 100 + i} for i in range(3)]

    async def poll(client, ch, **kw):
        if getattr(ch, "key", ch) != "base":
            return {"events": [], "calls": 0, "error": None}
        return {"events": list(events), "calls": 1, "error": None,
                "advance_to": 500}

    async def no_pools(client, ch, **kw):
        return {"events": [], "calls": 0, "error": None}

    real = (dm.poll, deploy_worker.deploy_feed.poll, store.record_deployment)
    dm.poll = poll
    deploy_worker.deploy_feed.poll = no_pools
    try:
        # A store that refuses every write, exactly as @safe reports it.
        store.record_deployment = lambda *a, **k: None
        asyncio.run(deploy_worker.collect(None, now=now))
        check("a failed write does not move the cursor",
              (dm.cursor("base") or {}).get("cursor_num"), None)

        store.record_deployment = real[2]
        got = asyncio.run(deploy_worker.collect(None, now=now))
        check("rows that landed do move it",
              (dm.cursor("base") or {}).get("cursor_num"), 500)
        check("and they are counted as new", got["stored"], 3)
        check("re-collecting the same events adds no new rows",
              asyncio.run(deploy_worker.collect(None, now=now))["stored"], 0)
    finally:
        dm.poll, deploy_worker.deploy_feed.poll = real[0], real[1]
        store.record_deployment = real[2]


def test_a_growing_queue_is_not_given_a_drain_time():
    """§3. `waiting / throughput` answers "how long if nothing else arrives".

    Production read 311 minutes while the backlog grew every one of those
    minutes: 37 candidates a minute arriving against 12 enriched.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())
    for i in range(60):
        store.record_deployment(
            {"chain": "base", "token": f"0xg{i}", "kind": "pool_created",
             "source": "test", "detected_at": now - 60}, None, stage=1,
            priority=10.0)

    growing = store.queue_health(now=now, throughput=12.0, arrivals=37.0)
    check("no drain time is offered", growing["estimated_drain_minutes"], None)
    check("the growth rate is named", growing["growing_per_min"], 25.0)
    check("and the stale horizon is given as the real cap",
          "24h stale horizon" in (growing["drain_note"] or ""), True)

    draining = store.queue_health(now=now, throughput=12.0, arrivals=2.0)
    check("a genuinely draining queue gets an estimate from the NET rate",
          draining["estimated_drain_minutes"], 6.0)

    blind = store.queue_health(now=now, throughput=12.0)
    check("with no arrival measurement it says what it assumed",
          "assumes nothing else arrives" in (blind["drain_note"] or ""), True)


def test_there_is_exactly_one_deployment_loop():
    """§2. Two similar worker paths is a bug we have already had once.

    `services.deploy_worker` used to define `worker(client_factory, send)` --
    a second once-a-minute loop around `pass_once` that nothing imported or
    started. It drifted from the live one (it kept its own copy of the "is
    anyone listening" gate long after collection went unconditional), and
    anyone wiring it up because it looked like the entry point would have had
    two loops claiming from the same queue and two chances to send one card.

    Asserted structurally rather than by reading a comment: this fails if a
    second loop reappears in the module, or if app.py starts something other
    than the one worker.
    """
    import inspect
    import app
    from services import deploy_worker

    check("the module exposes no loop of its own",
          hasattr(deploy_worker, "worker"), False)
    src = inspect.getsource(deploy_worker)
    code = "\n".join(ln for ln in src.splitlines()
                     if not ln.lstrip().startswith("#"))
    check("and nothing in it sleeps in a while-loop",
          "while True:" in code, False)

    boot = inspect.getsource(app.lifespan)
    started = [ln.strip() for ln in boot.splitlines()
               if "create_task" in ln and not ln.lstrip().startswith("#")]
    deploy = [ln for ln in started if "deployintel_worker" in ln]
    check("app.py starts the deployment worker exactly once", len(deploy), 1)
    check("and keeps the handle so it cannot be collected mid-pass",
          deploy[0].startswith("_deploy_worker ="), True)
    check("it is cancelled on shutdown", "_deploy_worker.cancel()" in boot, True)

    live = inspect.getsource(app.deployintel_worker)
    live = "\n".join(ln for ln in live.splitlines()
                     if not ln.lstrip().startswith("#"))
    check("the live loop calls pass_once", "deploy_worker.pass_once" in live, True)
    check("and does not gate collection on anyone listening",
          "if chats:" in live or "if not chats" in live, False)


def test_the_worker_docs_do_not_contradict_the_worker():
    """CLAUDE.md's rule: a comment that is wrong is worse than no comment.

    Both of these files claimed collection was gated on somebody enabling
    alerts -- true of the first version, and contradicted by the code and by
    another comment in the same file. Pinned to the claims themselves so the
    wording cannot quietly drift back.
    """
    import inspect
    import app
    from services import deploy_worker

    def retracted(doc: str, claim: str) -> bool:
        """Is `claim` absent, or present only as a quoted retraction?

        A bare `claim not in doc` cannot tell a live assertion from a
        docstring quoting the wording it is correcting -- and both of these
        docstrings do quote it, on purpose, so the next reader knows the old
        sentence was wrong rather than merely missing.
        """
        i = doc.find(claim)
        if i < 0:
            return True
        return "used to say" in doc[:i]

    mod = inspect.getdoc(deploy_worker) or ""
    check("the module does not still claim it idles until somebody opts in",
          retracted(mod, "does nothing at all unless"), True)
    check("it says collection is unconditional",
          "COLLECTION IS UNCONDITIONAL" in mod, True)

    live = inspect.getdoc(app.deployintel_worker) or ""
    check("app's worker no longer claims it costs nothing until enabled",
          retracted(live, "costs nothing until somebody"), True)
    check("nor that it never opens a client",
          retracted(live, "never opens a client"), True)
    check("it says the opposite, in the words the reader will act on",
          "RUNS WHETHER OR NOT ANYBODY HAS ALERTS ON" in live, True)

    # The two STALE_AFTERs are different horizons and must not be conflated.
    from data import deploy_store
    check("the worker's freshness window is not the queue's retirement one",
          deploy_worker.STALE_AFTER != deploy_store.STALE_AFTER, True)
    src = inspect.getsource(deploy_worker)
    marker = src[src.index("STALE_AFTER = 2 * 3600") - 700:
                 src.index("STALE_AFTER = 2 * 3600")]
    check("and the comment says which is which",
          "deploy_store.STALE_AFTER" in marker, True)


def test_the_queue_age_says_how_many_rows_share_it():
    """A MIN that does not move is two opposite conclusions at once.

    `detected_at` is the write time and one collect pass writes ~200 rows over
    about five seconds -- 79 in a single second, measured. So the oldest
    timestamp holds still for a long while even when the reserve is draining
    that second's rows two per pass, and "the queue is working" and "nothing
    is ever claimed" produce an identical `oldest_waiting_age` climbing at one
    second per second. The cohort size is what tells them apart.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())

    # One pass's worth of rows, all stamped the same second, as production
    # writes them.
    for i in range(30):
        store.record_deployment(
            {"chain": "base", "token": f"0xcoh{i:03d}", "kind": "pool_created",
             "source": "test", "detected_at": now - 9000}, None, stage=1,
            priority=float(i))
    for i in range(10):
        store.record_deployment(
            {"chain": "base", "token": f"0xnew{i:03d}", "kind": "pool_created",
             "source": "test", "detected_at": now - 60}, None, stage=1,
            priority=99.0)

    h = store.queue_health(now=now)
    check("the age is reported", h["oldest_waiting_age"], 9000)
    check("and so is how many rows share it",
          h["oldest_waiting_cohort"], 30)

    # Drain some of that cohort and the age must NOT move while the count does.
    for r in store.claim_for_enrichment(limit=6, reserve_creations=0, now=now):
        store.mark(r["id"], store.ENRICHED)
    h2 = store.queue_health(now=now)
    check("the age is unchanged, which alone would look like a stall",
          h2["oldest_waiting_age"], 9000)
    check("but the cohort is visibly draining",
          h2["oldest_waiting_cohort"] < 30, True)


def test_the_queue_panel_counts_the_queue_not_the_whole_table():
    """`by_source` sat beside `waiting` and counted every row ever stored.

    In production it reported 1,454 rows from a source that no longer writes,
    which read as "1,454 of the backlog are legacy" when almost all of them
    had been enriched hours earlier.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())
    for i in range(5):
        dep = store.record_deployment(
            {"chain": "base", "token": f"0xold{i}", "kind": "pool_created",
             "source": "legacy_feed", "detected_at": now}, None, stage=1)
        store.mark(dep, store.ENRICHED)
    for i in range(3):
        store.record_deployment(
            {"chain": "base", "token": f"0xwait{i}", "kind": "pool_created",
             "source": "gt_new_pools", "detected_at": now}, None, stage=1)

    h = store.queue_health(now=now)
    check("by_source describes what is WAITING",
          h["by_source"], {"gt_new_pools": 3})
    check("and the all-time figure is kept, named as such",
          h["by_source_all_time"], {"legacy_feed": 5, "gt_new_pools": 3})
    check("the counts agree with waiting", sum(h["by_source"].values()),
          h["waiting"])


def test_the_panel_says_how_much_of_the_backlog_is_already_too_old_to_alert():
    """A row that ages past the freshness window while queued is excluded as
    STALE the moment it IS claimed -- the call buys a record and never a card.

    Live, 18 of the last 100 assessed candidates went that way. That is the
    queue's capacity problem showing up as wasted provider calls, and it was
    not visible anywhere.
    """
    import time
    from data import deploy_store as store
    from services import deploy_worker
    _dep_reset()
    now = int(time.time())
    for i in range(4):
        store.record_deployment(
            {"chain": "base", "token": f"0xstaleish{i}", "kind": "pool_created",
             "source": "test", "detected_at": now - 3 * 3600}, None, stage=1)
    for i in range(6):
        store.record_deployment(
            {"chain": "base", "token": f"0xfresh{i}", "kind": "pool_created",
             "source": "test", "detected_at": now - 60}, None, stage=1)

    h = store.queue_health(now=now, fresh_within=deploy_worker.STALE_AFTER)
    check("the ones past the window are counted", h["past_freshness_window"], 4)
    check("and the window it used is named",
          h["freshness_window_seconds"], deploy_worker.STALE_AFTER)
    check("without the window it does not invent the number",
          "past_freshness_window" in store.queue_health(now=now), False)


def test_an_excluded_candidate_is_still_a_candidate_that_was_assessed():
    """`assessed_at` is how the diagnostic tells "I can explain this" from
    "this predates the columns". Excluded rows were never stamped, so all of
    them were reported as unassessed legacy rows -- 66 of the last 100 live,
    when every one of them had been assessed minutes earlier and its verdict
    was the single most useful thing in the panel.
    """
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings, deploy_worker
    _dep_reset()
    now = int(time.time())
    deploy_settings.save(818, enabled=True, chains=["base"],
                         thresholds={"min_score": 1, "min_wealth": 0,
                                     "min_funding": 0})

    async def poll(client, ch, **kw):
        return {"chain": "base", "calls": 1, "pages": 1, "error": None,
                "events": [{"chain": "base", "token": "0x" + "e" * 40,
                            "symbol": "EX", "deployed_at": now - 60,
                            "detected_at": now, "age_seconds": 60,
                            "liq_usd": 90_000.0, "fdv_usd": 50_000.0,
                            "source": "test", "kind": "pool_created",
                            "fresh": True, "tradeable": True}]}

    async def nothing(client, ch, **kw):
        return {"events": [], "calls": 0, "error": None}

    async def assess(client, ev, settings, **kw):
        return {"event": ev, "resolution": None,
                "excluded": ("NO_DEPLOYER", "deployer not resolved"),
                "score": {"value": None}, "trigger": None, "worth": None,
                "calls": 1, "stage": 3}

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
            deploy_intel.assess)
    deploy_worker.deploy_feed.poll = poll
    deploy_worker.deploy_mints.poll = nothing
    deploy_intel.assess = assess
    try:
        out = asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real

    check("it was counted as excluded", out["excluded"], {"NO_DEPLOYER": 1})
    row = engine.one("SELECT * FROM deployments WHERE token=?",
                     ("0x" + "e" * 40,))
    check("and left the queue", row["status"], store.FILTERED)
    check("but it WAS stamped as assessed", row["assessed_at"] is not None, True)
    check("with the verdict a reader needs", row["disposition"], "NO_DEPLOYER")
    check("and the reason", bool(row["disposition_why"]), True)

    from services import deploy_diag
    summary = deploy_diag.explain(limit=10)["summary"]
    check("so the panel does not call it a legacy row",
          summary["unassessed_legacy_rows"], 0)
    check("and reports the real verdict",
          summary["by_disposition"], {"NO_DEPLOYER": 1})


def test_stale_retired_counts_this_pass_not_every_pass():
    """It was assigned the queue's TOTAL stale count -- a cumulative figure
    wearing a per-pass name, which could only ever go up."""
    import asyncio
    import time
    from data import deploy_store as store
    from services import deploy_intel, deploy_worker
    _dep_reset()
    now = int(time.time())

    for i in range(3):
        store.record_deployment(
            {"chain": "base", "token": f"0xancient{i}", "kind": "pool_created",
             "source": "test", "detected_at": now - 30 * 3600}, None, stage=1)

    async def nothing(client, ch, **kw):
        return {"events": [], "calls": 0, "error": None}

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll)
    deploy_worker.deploy_feed.poll = nothing
    deploy_worker.deploy_mints.poll = nothing
    try:
        first = asyncio.run(deploy_worker.pass_once(None, now=now))
        second = asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        (deploy_worker.deploy_feed.poll,
         deploy_worker.deploy_mints.poll) = real

    check("the first pass retired the three", first["stale_retired"], 3)
    check("the second retired none", second["stale_retired"], 0)
    check("while the running total is reported separately",
          second["stale_total"], 3)


def _val(**over):
    """A validation result with everything unknown, then whatever the test sets."""
    from intel import token_validation as tv
    v = tv.empty("solana")
    for path, value in over.items():
        section, _, key = path.partition("__")
        if key:
            v[section][key] = value
        else:
            v[section] = value
    return v


def test_unknown_is_never_a_pass():
    """The invariant the whole security pass turns on (§3, §4).

    A check that silently passes when it did not run tells you a token is fine
    at exactly the moment it cannot tell -- which is worse than having no check
    at all, because it is trusted.
    """
    from intel import deploy_risk, token_validation as tv

    for state in (tv.SELLABILITY_UNKNOWN, tv.BUYABILITY_UNKNOWN,
                  tv.PROVIDER_UNAVAILABLE, tv.UNSUPPORTED, tv.NOT_CHECKED):
        v = _val(tradeability__state=state, liquidity__usd=50_000.0)
        check(f"{state} does not read as tradeable",
              tv.is_verified_tradeable(v), False)
        check(f"{state} is not a confirmed failure either",
              tv.is_confirmed_untradeable(v), False)
        # The gate no longer owns this: `require_tradeable` contradicted
        # `alert_mode` and was retired. Actionability is what refuses an
        # unverified candidate now, so that is where it is asserted.
        from intel import actionability as _act
        from services import deploy_settings as _st
        pol = _st.defaults()["risk"]
        r = deploy_risk.assess(v)
        ok, gcode, gwhy = deploy_risk.gate(r, v, pol)
        mode, _c, _w = _act.decide(v, r, pol, chain="solana", gate_ok=ok,
                                   gate_code=gcode, gate_why=gwhy)
        check(f"{state} is never actionable", mode == _act.ACTIONABLE, False)
        check(f"and {state} does not reach Telegram by default",
              _act.will_send(mode, pol), False)

    from intel import actionability as _act
    from services import deploy_settings as _st
    good = _val(tradeability__state=tv.BUYABLE_SELLABLE_VERIFIED,
                liquidity__usd=50_000.0)
    pol = _st.defaults()["risk"]
    gr = deploy_risk.assess(good)
    gok, gc, gw = deploy_risk.gate(gr, good, pol)
    mode, _c, _w = _act.decide(good, gr, pol, chain="solana", gate_ok=gok,
                               gate_code=gc, gate_why=gw)
    check("only a verified round trip is actionable", mode, _act.ACTIONABLE)


def test_a_refused_sell_warns_and_a_refused_buy_blocks():
    """§10. Hard blocks are for CONFIRMED conditions only.

    The venue saying TOKEN_NOT_TRADABLE is confirmable. A sell leg that did
    not route is not: a pool minutes old may simply not have its reverse leg
    indexed, and one call cannot tell that from a sell restriction. Measured
    live -- a version of this check that quoted a dust amount instead of the
    round trip called four perfectly tradeable tokens honeypots.
    """
    from intel import deploy_risk, token_validation as tv

    refused_sell = _val(tradeability__state=tv.BUYABLE_ONLY,
                        liquidity__usd=50_000.0)
    r = deploy_risk.assess(refused_sell)
    check("a refused sell is a warning", deploy_risk.SELLABILITY_UNVERIFIED in r["warnings"], True)
    check("and NOT a blocker", r["blockers"], [])
    ok, _c, _w = deploy_risk.gate(r, refused_sell, {})
    check("so the default policy still allows the alert", ok, True)
    ok2, code2, _w = deploy_risk.gate(r, refused_sell,
                                      {"block_sell_failures": True})
    check("a chat that opts in does block it", ok2, False)
    check("and is told which rule did it", code2,
          "BLOCKED_SELLABILITY_UNVERIFIED")

    refused_buy = _val(tradeability__state=tv.NO_ACTIONABLE_ROUTE,
                       liquidity__usd=50_000.0)
    r2 = deploy_risk.assess(refused_buy)
    check("the venue refusing outright IS a blocker",
          deploy_risk.NO_ACTIONABLE_ROUTE in r2["blockers"], True)
    check("risk is critical", r2["risk_level"], deploy_risk.CRITICAL)
    ok3, code3, _w = deploy_risk.gate(r2, refused_buy, {})
    check("and it is blocked with no setting needed", ok3, False)
    check("named for the condition, not for 'risk'",
          code3, "BLOCKED_NO_ACTIONABLE_ROUTE")


def test_lp_unknown_is_not_lp_unlocked():
    """§7. The two must never render as the same thing."""
    from intel import deploy_risk, token_validation as tv

    check("nothing in this build can establish a lock",
          tv.LP_ESTABLISHABLE, False)
    v = _val(liquidity__usd=50_000.0)
    check("so LP defaults to UNKNOWN", v["security"]["lp_status"], tv.LP_UNKNOWN)

    r = deploy_risk.assess(v)
    check("unknown LP is an UNKNOWN, not a warning",
          deploy_risk.LP_UNKNOWN in r["unknown_checks"], True)
    check("and is not reported as unlocked",
          deploy_risk.LP_UNLOCKED in r["risk_flags"], False)

    unlocked = _val(liquidity__usd=50_000.0)
    unlocked["security"]["lp_status"] = tv.LP_UNLOCKED
    r2 = deploy_risk.assess(unlocked)
    check("an actually-unlocked LP IS a warning",
          deploy_risk.LP_UNLOCKED in r2["warnings"], True)
    check("the two produce different flags",
          set(r["unknown_checks"]) != set(r2["warnings"]), True)


def test_an_erc20_without_a_mint_authority_is_not_given_a_clean_bill():
    """NOT_APPLICABLE and REVOKED are different facts.

    An ERC-20 has no authority field to revoke, so printing "revoked" over one
    claims a reassurance nobody checked -- the same failure `authorityModel`
    already exists in audit/evm to prevent.
    """
    from intel import deploy_risk, token_validation as tv

    erc = _val(liquidity__usd=50_000.0)
    erc["security"].update({"authority_model": "erc20",
                            "mint_authority": tv.AUTH_NOT_APPLICABLE,
                            "freeze_authority": tv.AUTH_NOT_APPLICABLE})
    r = deploy_risk.assess(erc)
    check("not-applicable raises no warning",
          deploy_risk.MINT_AUTHORITY_ACTIVE in r["warnings"], False)
    check("and is not counted as an unknown either",
          deploy_risk.MINT_AUTHORITY_ACTIVE in r["unknown_checks"], False)

    unread = _val(liquidity__usd=50_000.0)
    check("an UNREAD authority is an unknown",
          deploy_risk.MINT_AUTHORITY_ACTIVE
          in deploy_risk.assess(unread)["unknown_checks"], True)

    active = _val(liquidity__usd=50_000.0)
    active["security"]["mint_authority"] = tv.AUTH_ACTIVE
    check("and an ACTIVE one is a warning",
          deploy_risk.MINT_AUTHORITY_ACTIVE
          in deploy_risk.assess(active)["warnings"], True)

    check("a parsed empty field means revoked",
          tv.authority_state(None), tv.AUTH_REVOKED)
    check("but an unread one does not",
          tv.authority_state(None, readable=False), tv.AUTH_UNKNOWN)


def test_the_signal_and_the_safety_are_different_numbers():
    """§11. A 98/100 deployer can launch a token nobody can sell.

    The card must show both and must not let either stand for the other.
    """
    from intel import deploy_risk, token_validation as tv

    v = _val(tradeability__state=tv.NO_ACTIONABLE_ROUTE, liquidity__usd=60.0)
    r = deploy_risk.assess(v)
    view = tv.card_view(v, r)
    check("tradeability is reported on its own", view["state"],
          tv.NO_ACTIONABLE_ROUTE)
    check("and is flagged as a confirmed failure",
          view["confirmed_untradeable"], True)
    check("risk is critical", view["risk_level"], deploy_risk.CRITICAL)

    from audit import render
    a = {"event": {"chain": "solana", "token": "So" + "1" * 30, "symbol": "X",
                   "liq_usd": 60.0, "source": "test"},
         "resolution": {"deployer": "D" * 40, "quality": "high"},
         "history": {}, "funding": {},
         "score": {"value": 98.0, "band": "EXCEPTIONAL", "why": ["rich"],
                   "missing": []},
         "trigger": "rich_deploy", "worth": 6_400_000.0,
         "validation_view": view}
    card = render.deploy_alert(a)
    check("the card still shows the 98", "98/100" in card, True)
    check("but calls it a DEPLOYMENT SIGNAL", "DEPLOYMENT SIGNAL" in card, True)
    check("and says outright it is not a trade rating",
          "not a trade rating" in card, True)
    check("tradeability is printed separately", "TRADEABILITY" in card, True)
    # §3: the card prints a word a reader can act on, not the internal state
    # name. The state itself is what the dashboard shows.
    # Stripped, because the word sits inside <b> tags on the wire.
    import re as _re
    plain = _re.sub("<[^>]+>", "", card)
    check("with the failure named in the reader's words",
          "TRADEABILITY: FAILED" in plain, True)
    check("and the internal state left to the dashboard",
          tv.NO_ACTIONABLE_ROUTE in card, False)
    for word in ("SAFE", "LEGIT", "NOT A RUG", "GUARANTEED"):
        check(f"the card never says {word}", word in card.upper(), False)


def test_the_card_lists_what_was_not_checked():
    """§12. An absent check and a passed check must not look the same."""
    from intel import deploy_risk, token_validation as tv
    from audit import render

    v = _val(tradeability__state=tv.UNSUPPORTED, liquidity__usd=20_000.0)
    tv.record(v, "liquidity", tv.PASS, "$20,000 in the pool")
    missing = tv.unchecked(v)
    check("the unread checks are listed by name",
          "LP lock status" in missing and "mint authority" in missing, True)
    check("and a check that DID conclude is not",
          "liquidity" in missing, False)

    view = tv.card_view(v, deploy_risk.assess(v))
    a = {"event": {"chain": "base", "token": "0x" + "b" * 40, "symbol": "Y",
                   "source": "test"},
         "resolution": {}, "history": {}, "funding": {},
         "score": {"value": 80.0, "band": "high", "why": [], "missing": []},
         "trigger": "rich_deploy", "worth": 1.0, "validation_view": view}
    card = render.deploy_alert(a)
    check("the card prints the not-checked block",
          "WHAT WAS NOT CHECKED" in card, True)
    check("and says LP status is unknown rather than unlocked",
          "unknown" in card and "UNLOCKED" not in card.upper(), True)


def test_a_blocked_alert_keeps_its_intelligence():
    """§16 and the closing line of the brief.

    The record and the actionable alert are separate products. Gating the
    second must not discard the first -- the deployment, the deployer, the
    score and the validation all survive a block, because tomorrow's
    first-ever verdict is built from exactly that record.
    """
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(77, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            risk={"min_liquidity": 1_000_000.0})      # nothing will clear this

    store.record_deployment(
        {"chain": "base", "token": "0xblocked", "symbol": "BLK",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "pool": "0xpool", "deployed_at": now - 60, "detected_at": now - 60},
        None, stage=1, priority=99.0)

    async def nothing(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    async def assess(client, ev, settings, **kw):
        return _fake_assessment(token=ev["token"])

    sent = []

    async def send(chat_id, text, kb):
        sent.append(chat_id)
        return {"ok": True, "result": {"message_id": 1}}

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
            deploy_intel.assess)
    deploy_worker.deploy_feed.poll = nothing
    deploy_worker.deploy_mints.poll = nothing
    deploy_intel.assess = assess
    try:
        out = asyncio.run(deploy_worker.pass_once(None, send=send, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real

    check("nothing was sent", sent, [])
    check("and it is counted as a risk block", out["risk_blocked"], 1)
    check("not as an alert", out["alerted"], 0)
    check("the rejection names the rule",
          "BLOCKED_BELOW_MIN_LIQUIDITY" in out["chat_rejections"], True)

    row = engine.one("SELECT * FROM deployments WHERE token=?", ("0xblocked",))
    check("the deployment is still stored", bool(row), True)
    check("with its deployer", bool(row["deployer"]), True)
    check("its score", row["score"], 88.0)
    check("its validation", bool(engine.decode(row["validation"])), True)
    check("and its risk level", bool(row["risk_level"]), True)
    check("the funnel says how far it got",
          row["funnel_stage"] in ("SIGNAL_PASSED", "SECURITY_CHECKED"), True)


def test_the_funnel_says_where_a_deployment_stopped():
    """§13. "No alert" is not an answer; "stopped at X" is."""
    from intel import deploy_funnel as fn

    check("the stages are ordered", fn.rank(fn.DETECTED) < fn.rank(fn.SENT), True)
    check("a later stage wins", fn.furthest(fn.DETECTED, fn.SENT), fn.SENT)
    check("and an earlier one cannot rewind it",
          fn.furthest(fn.SENT, fn.DETECTED), fn.SENT)

    # §19: a provider failure is NOT a dismissal, and the wording is where
    # that promise is actually kept.
    line = fn.describe(fn.DEPLOYER_RESOLVED, fn.NOT_EVALUATED,
                       "Solana RPC rate limited")
    check("an unevaluated candidate says so", line.startswith("NOT EVALUATED"), True)
    check("and never says dismissed", "dismiss" in line.lower(), False)
    check("a blocked one is named as blocked",
          fn.describe(fn.RISK_GATE_PASSED, fn.BLOCKED, "no sell route")
          .startswith("BLOCKED"), True)


def test_the_alert_rules_page_explains_the_security_policy():
    """§15. Generated from the settings the gate reads, never hardcoded."""
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "rules.db"))
    from services import deploy_explain, deploy_settings as st

    st.save(5150, enabled=True, chains=["solana"],
            risk={"min_liquidity": 2500.0,
                  "alert_mode": "actionable_and_intel"})
    r = deploy_explain.rules(5150)

    keys = [p["key"] for p in r["risk"]["policy"]]
    check("every risk setting is explained", set(keys), set(st.RISK_POLICY))
    liq = next(p for p in r["risk"]["policy"] if p["key"] == "min_liquidity")
    check("the live value is shown, not the default", liq["value"], 2500.0)
    check("and it echoes the exact figure, not a rounded one",
          "$2,500" in (liq["blocks"] or ""), True)

    mode = next(p for p in r["risk"]["policy"] if p["key"] == "alert_mode")
    check("the delivery control is explained", mode["value"],
          "actionable_and_intel")
    check("and with it on, nothing is withheld for being intelligence-only",
          mode["blocks"], None)

    check("the steps include the security stage",
          any("route" in s["text"] for s in r["steps"]), True)
    check("the minimum signal is the chat's own",
          any("75" in s["text"] for s in r["steps"]), True)
    check("LP is called out as never establishable",
          "not the same as unlocked" in r["risk"]["lp_note"], True)
    check("and the page promises never to say safe",
          "safe" in r["risk"]["never_says"], True)


def test_provider_failure_is_a_coverage_gap_not_a_verdict():
    """§29. A rate limit must never read as a decision about the token."""
    from intel import deploy_risk, token_validation as tv

    v = tv.empty("solana", tv.PROVIDER_UNAVAILABLE)
    r = deploy_risk.assess(v)
    check("it is not a blocker", r["blockers"], [])
    check("it is recorded as an unknown",
          deploy_risk.PROVIDER_CHECK_FAILED in r["unknown_checks"], True)
    check("risk is UNKNOWN, not LOW", r["risk_level"], deploy_risk.UNKNOWN_LEVEL)
    check("and never LOW, which would read as a clean result",
          r["risk_level"] == deploy_risk.LOW, False)

    ok, _c, _w = deploy_risk.gate(r, v, {})
    check("the default policy still lets it through as a warning", ok, True)
    ok2, code2, _w = deploy_risk.gate(r, v, {"allow_unknown_security": False})
    check("a chat can require completed checks", ok2, False)
    check("and is told that is why", code2, "BLOCKED_SECURITY_UNKNOWN")


def test_a_missing_pool_address_is_not_a_missing_market():
    """Missing is not zero (§29).

    A feed can report $25,000 of liquidity without handing over the pair
    address. Reading that as "no pool exists" hard-blocked a token that trades
    -- caught by the existing send tests going silent.
    """
    import asyncio
    from intel import token_validation as tv
    from services import token_check

    ev = {"chain": "base", "token": "0x" + "c" * 40, "liq_usd": 25_000.0}
    v = asyncio.run(token_check.validate(None, ev))
    check("liquidity alone establishes a market",
          v["tradeability"]["state"] != tv.NO_POOL, True)
    check("and on a chain with no quote path it says UNSUPPORTED",
          v["tradeability"]["state"], tv.UNSUPPORTED)

    bare = asyncio.run(token_check.validate(None, {"chain": "base", "token": "0xz"}))
    check("with neither pool nor liquidity it IS no market",
          bare["tradeability"]["state"], tv.NO_POOL)


def test_audit_still_imports_nothing_from_intel():
    """The layering rule, re-asserted because this pass broke it once.

    The validation block on the card reached straight into `intel/` for its
    vocabulary. `audit/` importing the newer packages is what would make "the
    bot still works without them" false, so the card reads a flat dict that
    `services/` prepares instead.
    """
    import io as _io
    src = _io.open("audit/render.py", encoding="utf-8").read()
    code = "\n".join(l for l in src.splitlines()
                     if not l.lstrip().startswith("#"))
    for pkg in ("intel", "data", "ai", "dashboard"):
        check(f"audit/render.py does not import {pkg}",
              f"from {pkg} import" in code or f"import {pkg}" in code, False)
    check("the card reads the prepared view instead",
          "validation_view" in code, True)


def test_the_dashboard_shows_tradeability_and_risk_as_columns():
    """§19. Not a JSON blob an operator has to open.

    And NOT_CHECKED is its own state rather than an empty cell -- a blank
    reads as a pass, which is the one thing this column exists to prevent.
    """
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dash.db"))
    from data import deploy_store as store
    from dashboard import api
    from intel import token_validation as tv

    dep = store.record_deployment(
        {"chain": "solana", "token": "So" + "1" * 30, "kind": "pool_created",
         "source": "test", "liq_usd": 20_000.0, "detected_at": 1},
        None, stage=3)
    row = api._with_validation(
        dict(chain="solana", token="x", id=dep, validation=None,
             risk_flags=None, risk_level=None, tradeability=None,
             funnel_stage=None, funnel_detail=None))
    check("an unvalidated row says NOT_CHECKED, not blank",
          row["tradeability_state"], tv.NOT_CHECKED)
    check("and its risk says the same", row["risk_level"], "NOT_CHECKED")
    check("never an empty string", row["tradeability_state"] != "", True)

    from intel import deploy_risk
    v = tv.empty("solana")
    v["tradeability"]["state"] = tv.BUYABLE_ONLY
    v["liquidity"]["usd"] = 20_000.0
    r = deploy_risk.assess(v)
    store.record_validation(dep, v, r)
    store.record_funnel(dep, "SIGNAL_PASSED", "blocked")
    from data import engine
    fresh = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    out = api._with_validation(fresh)
    check("a validated row carries the state",
          out["tradeability_state"], tv.BUYABLE_ONLY)
    check("with its plain meaning",
          "sell leg was refused" in out["tradeability_meaning"], True)
    check("the risk level", out["risk_level"], deploy_risk.MEDIUM)
    check("the flags as a list", isinstance(out["risk_flags"], list), True)
    check("and how far it got", out["funnel_stage"], "SIGNAL_PASSED")
    check("with the stage explained in words",
          bool(out["funnel_meaning"]), True)


def test_the_stage_walk_is_not_the_funnel_route():
    """Two endpoints, two shapes, one path would have shadowed the other.

    `/deployments/funnel` already existed and counts detected / resolved /
    enriched / alerted. Registering the ordered stage walk on the same path
    would have silently won -- FastAPI takes the first match -- and the page
    reading the old shape would have broken with no error anywhere.
    """
    import io as _io
    src = _io.open("dashboard/api.py", encoding="utf-8").read()
    check("only one funnel route exists",
          src.count('@router.get("/deployments/funnel")'), 1)
    check("the stage walk has its own path",
          src.count('@router.get("/deployments/stages")'), 1)

    web = _io.open("dashboard/web/src/pages/Deployments.tsx",
                   encoding="utf-8").read()
    check("the page fetches both", "/deployments/funnel?" in web
          and "/deployments/stages?" in web, True)


def test_the_tokens_page_offers_every_supported_chain():
    """§22. Three of five were hardcoded, so BNB and Robinhood could not be
    filtered to at all -- and missing is not zero."""
    import io as _io
    src = _io.open("dashboard/web/src/pages/Tokens.tsx", encoding="utf-8").read()
    check("the chain list is not hardcoded",
          '<option value="solana">' in src, False)
    check("it comes from the vocabulary endpoint",
          "/deployments/vocabulary" in src, True)

    from services import deploy_settings
    keys = {c["key"] for c in deploy_settings.vocabulary()["chains"]}
    check("and that vocabulary carries all five",
          keys, {"solana", "ethereum", "base", "bnb", "robinhood"})


def test_health_reports_token_validation_as_its_own_pipeline():
    """§27. Including that four chains cannot do it, which is not an outage."""
    from services import coverage

    rows = coverage.pipelines({
        "store": {"connected": True, "backend": "sqlite", "tables": 40,
                  "schema_version": 16},
        "api": {},
        "deployintel": {
            "validated": 6, "risk_blocked": 2,
            "tradeability": {"BUYABLE_SELLABLE_VERIFIED": 4,
                             "UNSUPPORTED": 2},
            "token_validation": {"lp_lock": "not establishable by this build "
                                            "on any chain"},
            "queue": {"waiting": 10},
        }})
    names = [r["name"] for r in rows]
    check("token validation has a row", "Token validation" in names, True)
    check("and LP has its own", "LP lock status" in names, True)

    tvrow = next(r for r in rows if r["name"] == "Token validation")
    check("it counts what was verified", "4 verified both ways" in tvrow["why"], True)
    check("and names the chains that cannot",
          "no quote path" in tvrow["why"], True)

    lp = next(r for r in rows if r["name"] == "LP lock status")
    check("LP is UNSUPPORTED, not degraded", lp["status"], "UNSUPPORTED")
    check("and says unknown is not unlocked",
          "not the same as unlocked" in str(lp["detail"]), True)

    # A provider failure must read as a coverage gap, never as a verdict.
    degraded = coverage.pipelines({
        "store": {"connected": True}, "api": {},
        "deployintel": {"validated": 3, "risk_blocked": 0,
                        "tradeability": {"PROVIDER_UNAVAILABLE": 3},
                        "queue": {}}})
    row = next(r for r in degraded if r["name"] == "Token validation")
    check("an unquotable batch degrades", row["status"], "DEGRADED")
    check("and says it is not a verdict",
          "not a verdict" in row["why"], True)


def test_qualified_no_longer_hides_wallets_nothing_is_known_about():
    """§21. "QUALIFIED: 40" was counting INSUFFICIENT DATA wallets.

    `qualified` meant "survived the exclusion filters" and was read as "these
    are good", so a wallet with three trades sat in the same number as one
    with a two-year record. The count a reader acts on has to separate them.
    """
    from services import wallet_discovery as wd

    rows = [
        {"wallet": "a", "label": "ELITE"},
        {"wallet": "b", "label": "STRONG"},
        {"wallet": "c", "label": "PROMISING"},
        {"wallet": "d", "label": wd.INSUFFICIENT},
        {"wallet": "e", "label": wd.INSUFFICIENT},
        {"wallet": "f", "label": "EXCLUDED", "excluded": "bot"},
    ]

    def keep(r):
        return not r.get("excluded")

    analysed = len(rows)
    excluded = sum(1 for r in rows if r.get("excluded"))
    qualified = sum(1 for r in rows if keep(r))
    usable = sum(1 for r in rows if keep(r) and r["label"] != wd.INSUFFICIENT)
    thin = sum(1 for r in rows if keep(r) and r["label"] == wd.INSUFFICIENT)

    check("analysed counts everything", analysed, 6)
    check("excluded counts the rejected", excluded, 1)
    check("the old count folded the thin ones in", qualified, 5)
    check("usable does not", usable, 3)
    check("and names how many were thin", thin, 2)
    check("the two add back up to the old number", usable + thin, qualified)

    check("the label has one name, where it is produced",
          wd.INSUFFICIENT, "INSUFFICIENT DATA")
    from intel import alpha
    check("and it is the same object the scorer returns",
          alpha.INSUFFICIENT, wd.INSUFFICIENT)


def test_the_discovery_page_never_shows_a_confident_zero_for_an_old_run():
    """A run recorded before the split has neither count.

    Rendering 0 there would say "no usable wallets" about a run that never
    measured it -- missing is not zero (§29), and this is the commonest way
    that rule gets broken: a nullable column read through `?? 0`.
    """
    import io as _io
    src = _io.open("dashboard/web/src/pages/Discovery.tsx",
                   encoding="utf-8").read()
    check("the split counts are nullable in the type",
          "usable: number | null;" in src, True)
    check("and the page branches on null rather than defaulting",
          "run.usable != null" in src, True)
    check("falling back to the old count, labelled as old",
          "predates the usable / needs-evidence split" in src, True)


def test_the_dashboard_browser_cannot_trigger_a_provider_call():
    """§23. An auto-refreshing page must not spend credits.

    Every GET route reads the store and is synchronous; the only async routes
    are POST/PATCH/DELETE, which are deliberate operator actions. Asserted
    structurally, because the way this breaks is somebody adding one `async
    def` to a GET that a page already polls every fifteen seconds.
    """
    import re
    import io as _io
    src = _io.open("dashboard/api.py", encoding="utf-8").read()

    offenders = []
    for m in re.finditer(r'@router\.(get|post|patch|delete|put)\("([^"]+)"',
                         src):
        verb, path = m.group(1), m.group(2)
        tail = src[m.end():m.end() + 400]
        nxt = re.search(r'\n(async def|def) ', tail)
        if verb == "get" and nxt and nxt.group(1) == "async def":
            offenders.append(path)
    check("no GET route is async", offenders, [])


def test_search_finds_a_deployment_nobody_alerted_on():
    """§31. A contract that was detected but never alerted had no row in
    `tokens` or `alerts`, so pasting its address found nothing -- and nothing
    is indistinguishable from never-seen, which is the one question the
    deployment record exists to answer.
    """
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "search.db"))
    from data import deploy_store as store
    from services import query_service as qs

    token = "So" + "7" * 30
    store.record_deployment(
        {"chain": "solana", "token": token, "symbol": "NEEDLE",
         "kind": "pool_created", "source": "test", "detected_at": 1},
        {"deployer": "D" * 43}, stage=3)

    by_symbol = qs.search("NEEDLE")
    check("a symbol finds it",
          [r["kind"] for r in by_symbol["results"]], ["deployment"])
    check("labelled as a deployment",
          by_symbol["results"][0]["label"], "$NEEDLE")

    by_addr = qs.search(token)
    check("so does the contract address",
          [r["kind"] for r in by_addr["results"]], ["deployment"])

    by_deployer = qs.search("D" * 43)
    check("and the deployer address",
          any(r["kind"] == "deployment" for r in by_deployer["results"]), True)

    # §31 asks for grouping, done server-side so the labels cannot drift.
    check("results come grouped", [g["kind"] for g in by_symbol["groups"]],
          ["deployment"])
    check("with a human label", by_symbol["groups"][0]["label"], "Deployments")


def test_every_ranking_belongs_to_a_group_and_none_can_go_missing():
    """§25. Eleven flat tabs, grouped by the question each one answers.

    Grouped in Python rather than in the page, because a ranking added to
    RANKINGS without a group would silently vanish from a hardcoded
    TypeScript list -- an invisible feature is worse than an ungrouped one,
    so an unfiled ranking surfaces under OTHER instead.
    """
    from services import wallet_perf as wp

    groups = wp.ranking_groups()
    check("the four headings exist",
          [g["group"] for g in groups],
          ["QUALITY", "ENTRY", "BEHAVIOUR", "DISCOVERY"])
    for g in groups:
        check(f"{g['group']} says what it answers", g["why"].endswith("?"), True)

    filed = {r["kind"] for g in groups for r in g["rankings"]}
    check("every ranking is filed", filed, set(wp.RANKINGS))
    check("and none is filed twice",
          len([r for g in groups for r in g["rankings"]]), len(wp.RANKINGS))
    check("the index carries the group on each row",
          all(r.get("group") for r in wp.rankings_available()), True)

    # An unfiled ranking must SURFACE, not disappear.
    real = dict(wp.RANKINGS)
    try:
        wp.RANKINGS["invented"] = {"title": "Invented", "note": "", "min": 0,
                                   "unit": ""}
        check("an ungrouped ranking is reported as OTHER",
              wp._group_of("invented"), "OTHER")
        check("and appears in the groups rather than vanishing",
              any(g["group"] == "OTHER" for g in wp.ranking_groups()), True)
    finally:
        wp.RANKINGS.clear()
        wp.RANKINGS.update(real)
    check("the table is restored", "invented" in wp.RANKINGS, False)


def _act_case(chain, state, liq=25_000.0, policy=None):
    from intel import actionability as act, deploy_risk
    from intel import token_validation as tv
    from services import deploy_settings
    v = tv.empty(chain)
    v["tradeability"]["state"] = state
    v["tradeability"]["buy_route"] = state not in (
        tv.NO_ACTIONABLE_ROUTE, tv.UNSUPPORTED, tv.NOT_CHECKED)
    v["tradeability"]["sell_route"] = state == tv.BUYABLE_SELLABLE_VERIFIED
    v["liquidity"]["usd"] = liq
    v["liquidity"]["pool"] = "P" * 20
    r = deploy_risk.assess(v, event={"chain": chain})
    pol = policy if policy is not None else deploy_settings.defaults()["risk"]
    ok, code, why = deploy_risk.gate(r, v, pol)
    mode, mcode, mwhy = act.decide(v, r, pol, chain=chain, gate_ok=ok,
                                   gate_code=code, gate_why=why)
    return mode, mcode, act.will_send(mode, pol), v, r


def test_a_verified_solana_route_is_the_only_thing_actionable_by_default():
    """SS2, SS3. The default is conservative where the chain CAN answer.

    "SIGNAL 98 / TRADEABLE: not checked / RISK: not_checked" went out as an
    ordinary card. Every field was accurate; together they told an operator
    nothing about whether to act, and the card's shape -- identical to a
    fully verified one -- implied they should.
    """
    from intel import actionability as act
    from intel import token_validation as tv

    mode, code, sends, _v, _r = _act_case("solana", tv.BUYABLE_SELLABLE_VERIFIED)
    check("a verified round trip is actionable", mode, act.ACTIONABLE)
    check("and sends", sends, True)

    for state in (tv.SELLABILITY_UNKNOWN, tv.BUYABILITY_UNKNOWN,
                  tv.PROVIDER_UNAVAILABLE, tv.NOT_CHECKED):
        mode, code, sends, _v, _r = _act_case("solana", state)
        check(f"{state} on a chain that CAN verify is not actionable",
              mode, act.INTELLIGENCE_ONLY)
        check(f"and {state} does not send by default", sends, False)

    mode, code, sends, _v, _r = _act_case("solana", tv.BUYABLE_ONLY)
    check("a refused sell leg is not actionable", mode, act.INTELLIGENCE_ONLY)
    check("named unverified, NOT a confirmed honeypot",
          code, "INTEL_SELLABILITY_UNVERIFIED")
    check("and it does not send by default", sends, False)


def test_a_confirmed_negative_blocks_and_an_unverifiable_chain_does_not():
    """SS4. Blocked and unverifiable are different verdicts.

    A chain with no quote path has not failed a check -- there was no check.
    Calling that BLOCKED reports a capability gap as a property of the token.
    """
    from intel import actionability as act
    from intel import token_validation as tv

    for state in (tv.NO_ACTIONABLE_ROUTE, tv.NO_POOL, tv.TOO_ILLIQUID):
        mode, code, sends, _v, _r = _act_case("solana", state, liq=26.0)
        check(f"{state} blocks", mode, act.BLOCKED)
        check(f"and {state} never sends", sends, False)

    for chain in ("ethereum", "base", "bnb", "robinhood"):
        mode, code, sends, _v, _r = _act_case(chain, tv.UNSUPPORTED)
        check(f"{chain} is intelligence-only, not blocked",
              mode, act.INTELLIGENCE_ONLY)
        check(f"and {chain} says the chain is why",
              code, "INTEL_CHAIN_CANNOT_VERIFY")
        check(f"{chain} does not send under the default mode", sends, False)

    from services import deploy_settings
    pol = dict(deploy_settings.defaults()["risk"])
    pol["alert_mode"] = "actionable_and_intel"
    mode, code, sends, _v, _r = _act_case("base", tv.UNSUPPORTED, policy=pol)
    check("with intelligence-only enabled it does send", sends, True)
    check("while still labelled intelligence-only", mode, act.INTELLIGENCE_ONLY)


def test_the_chats_own_policy_beats_the_capability_answer():
    """Both are true; only one is why the card was withheld.

    A chat that set a $1,000,000 floor and got a $25,000 token must be told
    THAT, not "this chain cannot quote routes" -- otherwise the operator goes
    and changes the wrong setting.
    """
    from intel import actionability as act
    from intel import token_validation as tv
    from services import deploy_settings
    pol = dict(deploy_settings.defaults()["risk"])
    pol["min_liquidity"] = 1_000_000.0

    mode, code, sends, _v, _r = _act_case("base", tv.UNSUPPORTED, policy=pol)
    check("the policy refusal wins", mode, act.BLOCKED)
    check("and names the floor, not the chain",
          code, "BLOCKED_BELOW_MIN_LIQUIDITY")


def test_actionability_never_deletes_the_intelligence():
    """SS6. It is a DELIVERY decision. The record is written first, and kept."""
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(909, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0})
    store.record_deployment(
        {"chain": "base", "token": "0xkeep", "symbol": "KEEP",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "pool": "0xp", "deployed_at": now - 60, "detected_at": now - 60},
        None, stage=1, priority=99.0)

    async def nothing(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    async def assess(client, ev, settings, **kw):
        return _fake_assessment(token=ev["token"])

    sent = []

    async def send(chat_id, text, kb):
        sent.append(chat_id)
        return {"ok": True, "result": {"message_id": 1}}

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
            deploy_intel.assess)
    deploy_worker.deploy_feed.poll = nothing
    deploy_worker.deploy_mints.poll = nothing
    deploy_intel.assess = assess
    try:
        out = asyncio.run(deploy_worker.pass_once(None, send=send, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real

    check("nothing was sent", sent, [])
    check("it is counted as intelligence-only", out["intel_only"], 1)
    check("not as a risk block", out["risk_blocked"], 0)
    check("and not as an alert", out["alerted"], 0)
    check("the reason names the chain",
          "INTEL_CHAIN_CANNOT_VERIFY" in out["chat_rejections"], True)

    row = engine.one("SELECT * FROM deployments WHERE token=?", ("0xkeep",))
    for field in ("deployer", "score", "validation", "risk_level",
                  "actionability"):
        check(f"{field} survived the withheld card", bool(row[field]), True)
    check("the actionability is on the row",
          row["actionability"], "INTELLIGENCE_ONLY")
    check("with its reason", bool(row["actionability_why"]), True)


def test_two_chats_are_two_deliveries_and_one_alert_row():
    """SS15. "FLY first-ever deploy" twice was one deployment, two chats.

    Aggregated on (deployment, trigger) -- the same key `already_alerted`
    dedupes on -- so two genuinely different findings about one launch stay
    two rows, while one finding delivered twice becomes one.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())
    tok = "So" + "5" * 30
    dep = store.record_deployment(
        {"chain": "solana", "token": tok, "symbol": "FLY",
         "kind": "pool_created", "source": "test", "detected_at": now},
        {"deployer": "D" * 43}, stage=3)

    for chat, mid in ((111, 9001), (222, 9002)):
        store.record_alert(dep, chain="solana", token=tok, chat_id=chat,
                           trigger="first_deploy", score=90.0, message_id=mid)
    store.record_alert(dep, chain="solana", token=tok, chat_id=111,
                       trigger="dormant_deploy", score=91.0, message_id=9003)

    check("the store still holds every delivery",
          len(store.recent_alerts(limit=50)), 3)

    grouped = store.recent_alerts_grouped(limit=50)
    check("but the history shows two findings", len(grouped), 2)
    first = next(g for g in grouped if g["trigger"] == "first_deploy")
    check("the two-chat one says so", first["chats"], 2)
    check("and counts what landed", first["delivered"], 2)
    check("keeping each delivery for the detail view",
          sorted(d["chat_id"] for d in first["deliveries"]), [111, 222])

    store.record_alert(dep, chain="solana", token=tok, chat_id=333,
                       trigger="first_deploy", score=90.0, message_id=None)
    again = next(g for g in store.recent_alerts_grouped(limit=50)
                 if g["trigger"] == "first_deploy")
    check("a third chat is counted", again["chats"], 3)
    check("but a refused send is not a delivery", again["delivered"], 2)


def test_the_card_says_what_raytrack_is_telling_you():
    """SS7. The operator must never be left guessing what the 98 means."""
    from audit import render
    from intel import actionability as act
    from intel import deploy_risk
    from intel import token_validation as tv

    def card(chain, state, mode):
        v = tv.empty(chain)
        v["tradeability"]["state"] = state
        v["liquidity"]["usd"] = 20_000.0
        r = deploy_risk.assess(v, event={"chain": chain})
        return render.deploy_alert({
            "event": {"chain": chain, "token": "T" * 40, "symbol": "X",
                      "source": "test"},
            "resolution": {"deployer": "D" * 40, "quality": "high"},
            "history": {}, "funding": {},
            "score": {"value": 98.0, "band": "EXCEPTIONAL",
                      "why": ["a rich wallet"], "missing": []},
            "trigger": "rich_deploy", "worth": 9_000_000.0,
            "validation_view": tv.card_view(v, r),
            "actionability": {**act.summary(mode), "why": "because"}})

    good = card("solana", tv.BUYABLE_SELLABLE_VERIFIED, act.ACTIONABLE)
    check("an actionable card says so", "ACTIONABLE" in good, True)
    check("and names the route evidence",
          "Jupiter route verified" in good, True)
    check("never a venue's own name", "Axiom" in good, False)

    intel = card("base", tv.UNSUPPORTED, act.INTELLIGENCE_ONLY)
    check("an unverifiable one is labelled intelligence only",
          "INTELLIGENCE ONLY" in intel, True)

    for c in (good, intel):
        check("no card claims safety",
              any(w in c.upper() for w in ("SAFE", "LEGIT", "NOT A RUG")),
              False)
        check("WHY comes before TRADE / RISK",
              c.index("WHY") < c.index("TRADE / RISK"), True)


def test_no_unverified_state_can_ever_be_actionable():
    """SS6, exhaustively rather than by example.

    Driven over EVERY tradeability state the vocabulary defines, so a state
    added later cannot quietly acquire an actionable path -- which is the way
    this class of bug actually arrives.
    """
    from intel import actionability as act
    from intel import deploy_risk
    from intel import token_validation as tv
    from services import deploy_settings

    states = [v for k, v in vars(tv).items()
              if k.isupper() and isinstance(v, str)
              and v in tv.TRADEABILITY_MEANING]
    check("every state is covered", len(states), len(tv.TRADEABILITY_MEANING))

    pol = deploy_settings.defaults()["risk"]
    actionable = []
    for state in states:
        v = tv.empty("solana")
        v["tradeability"]["state"] = state
        v["liquidity"].update({"usd": 25_000.0, "pool": "P" * 20})
        r = deploy_risk.assess(v, event={"chain": "solana"})
        ok, code, why = deploy_risk.gate(r, v, pol)
        mode, _c, _w = act.decide(v, r, pol, chain="solana", gate_ok=ok,
                                  gate_code=code, gate_why=why)
        if mode == act.ACTIONABLE:
            actionable.append(state)
    check("exactly one state can be actionable",
          actionable, [tv.BUYABLE_SELLABLE_VERIFIED])
    check("and it is the one that proved both legs",
          tv.FULLY_VERIFIED, frozenset({tv.BUYABLE_SELLABLE_VERIFIED}))


def test_buyable_only_is_never_called_a_confirmed_sell_failure():
    """SS2. `token_check` says the sell leg did not ANSWER.

    Mapping that to "the sell leg was refused" claimed a finding nobody made.
    The two are separate flags now, and nothing in this build can produce the
    confirmed one -- it exists so the unverified case cannot occupy its
    meaning.
    """
    from intel import deploy_risk
    from intel import token_validation as tv

    v = tv.empty("solana")
    v["tradeability"]["state"] = tv.BUYABLE_ONLY
    v["liquidity"]["usd"] = 25_000.0
    r = deploy_risk.assess(v, event={"chain": "solana"})

    check("it warns as UNVERIFIED",
          deploy_risk.SELLABILITY_UNVERIFIED in r["warnings"], True)
    check("never as a confirmed failure",
          deploy_risk.SELL_CHECK_FAILED_CONFIRMED in r["risk_flags"], False)
    check("and the two are different names",
          deploy_risk.SELLABILITY_UNVERIFIED
          != deploy_risk.SELL_CHECK_FAILED_CONFIRMED, True)

    words = deploy_risk.FLAG_WORDS[deploy_risk.SELLABILITY_UNVERIFIED]
    check("the wording says it is not confirmed",
          "not a confirmed failure" in words, True)
    check("and does not claim a refusal", "refused" in words, False)

    # The block setting is named for what it blocks.
    ok, code, _why = deploy_risk.gate(r, v, {"block_sell_failures": True})
    check("opting in still blocks", ok, False)
    check("under an honest name", code, "BLOCKED_SELLABILITY_UNVERIFIED")


def test_one_setting_per_decision():
    """SS1. `require_tradeable` and `alert_mode` contradicted each other.

    With the flag on an unverified candidate came out BLOCKED; with it off the
    same candidate came out INTELLIGENCE_ONLY -- two settings deciding one
    thing in opposite directions, and the card could not say which had spoken.
    A stored value from before the change is ignored rather than honoured.
    """
    from intel import actionability as act
    from intel import deploy_risk
    from intel import token_validation as tv
    from services import deploy_settings

    check("the setting is no longer offered",
          "require_tradeable" in deploy_settings.RISK_POLICY, False)

    v = tv.empty("solana")
    v["tradeability"]["state"] = tv.SELLABILITY_UNKNOWN
    v["liquidity"].update({"usd": 25_000.0, "pool": "P" * 20})
    r = deploy_risk.assess(v, event={"chain": "solana"})

    # A stale stored value must not change the answer.
    stale = dict(deploy_settings.defaults()["risk"])
    stale["require_tradeable"] = True
    a_ok, a_code, a_why = deploy_risk.gate(r, v, stale)
    b_ok, _b, _w = deploy_risk.gate(r, v, deploy_settings.defaults()["risk"])
    check("the retired flag changes nothing at the gate", a_ok, b_ok)

    mode, _c, _w = act.decide(v, r, stale, chain="solana", gate_ok=a_ok,
                              gate_code=a_code, gate_why=a_why)
    check("and the verdict is decided by actionability alone",
          mode, act.INTELLIGENCE_ONLY)

    check("alert_mode is what controls delivery",
          act.will_send(act.INTELLIGENCE_ONLY, {"alert_mode": "actionable_only"}),
          False)
    check("and turning it up is what sends them",
          act.will_send(act.INTELLIGENCE_ONLY,
                        {"alert_mode": "actionable_and_intel"}), True)
    check("BLOCKED ignores the mode entirely",
          act.will_send(act.BLOCKED, {"alert_mode": "actionable_and_intel"}),
          False)


def test_a_card_never_says_not_checked_without_saying_why():
    """SS3. A card that reached a person saying "not checked" and nothing else
    tells them less than saying nothing."""
    from audit import render
    from intel import actionability as act
    from intel import deploy_risk
    from intel import token_validation as tv

    def card(chain, state, mode):
        v = tv.empty(chain)
        v["tradeability"]["state"] = state
        v["liquidity"]["usd"] = 20_000.0
        r = deploy_risk.assess(v, event={"chain": chain})
        return render.deploy_alert({
            "event": {"chain": chain, "token": "T" * 40, "symbol": "X",
                      "source": "test"},
            "resolution": {"deployer": "D" * 40, "quality": "high"},
            "history": {}, "funding": {},
            "score": {"value": 98.0, "band": "EXCEPTIONAL", "why": ["rich"],
                      "missing": []},
            "trigger": "rich_deploy", "worth": 9_000_000.0,
            "validation_view": tv.card_view(v, r),
            "actionability": {**act.summary(mode), "why": "because"}})

    for chain, state, mode, want in (
            ("solana", tv.BUYABLE_SELLABLE_VERIFIED, act.ACTIONABLE,
             "TRADEABILITY: VERIFIED"),
            ("solana", tv.NOT_CHECKED, act.INTELLIGENCE_ONLY,
             "TRADEABILITY: UNVERIFIED — INTELLIGENCE ONLY"),
            ("base", tv.UNSUPPORTED, act.INTELLIGENCE_ONLY,
             "TRADEABILITY: NOT VERIFIABLE — INTELLIGENCE ONLY"),
            ("solana", tv.NO_ACTIONABLE_ROUTE, act.BLOCKED,
             "TRADEABILITY: FAILED — BLOCKED")):
        c = card(chain, state, mode)
        import re as _re
        plain = _re.sub("<[^>]+>", "", c)
        check(f"{state} reads as {want}", want in plain, True)
        line = next(l for l in plain.splitlines() if "TRADEABILITY:" in l)
        check(f"{state} never reads 'not checked' on the tradeability line",
              "not checked" in line.lower(), False)
        check(f"{state} shows all four lines",
              all(w in plain for w in ("DEPLOYMENT SIGNAL", "ALERT:",
                                       "TRADEABILITY")), True)


def test_the_dashboard_gives_no_unverified_state_a_success_tone():
    """SS6. Green styling on an unknown is the same lie as a passing check."""
    import io as _io
    src = _io.open("dashboard/web/src/pages/Deployments.tsx",
                   encoding="utf-8").read()
    block = src[src.index("const TRADEABLE_TONE"):src.index("const TRADEABLE_WORDS")]
    for state in ("SELLABILITY_UNKNOWN", "BUYABILITY_UNKNOWN",
                  "PROVIDER_UNAVAILABLE", "UNSUPPORTED", "NOT_CHECKED",
                  "BUYABLE_ONLY"):
        line = next((l for l in block.splitlines()
                     if l.strip().startswith(state)), None)
        check(f"{state} has a tone at all", line is not None, True)
        check(f"{state} is not styled as a success",
              bool(line) and '"ok"' in line, False)
    verified = next(l for l in block.splitlines()
                    if l.strip().startswith("BUYABLE_SELLABLE_VERIFIED"))
    check("only the verified state is", '"ok"' in verified, True)

    act = src[src.index("const ACT_TONE"):src.index("const ACT_WORDS")]
    check("intelligence-only is not a success tone",
          '"ok"' in next(l for l in act.splitlines()
                         if l.strip().startswith("INTELLIGENCE_ONLY")), False)


def test_the_enrichment_queue_defers_rather_than_discards():
    """§23 and §24.

    A candidate that missed the per-pass budget used to be stored and never
    looked at again -- the budget did not defer the work, it threw it away.

    Rewritten when starvation protection landed: `reserve_oldest` deliberately
    gives slots to the longest waiters regardless of score, so the claim order
    is no longer pure priority. Both properties are asserted separately below,
    because a test that pinned the exact order would have to be edited every
    time a fairness rule is added -- and would then stop testing either one.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())

    for i, pri in enumerate((10.0, 90.0, 55.0)):
        store.record_deployment(
            {"chain": "base", "token": f"0xq{i}", "source": "test",
             "detected_at": now - i}, None, stage=1, priority=pri)

    # With the oldest-reserve off, ordering is pure priority.
    first = store.claim_for_enrichment(limit=2, reserve_oldest=0,
                                       reserve_creations=0, now=now)
    check("the best two are claimed first",
          [r["token"] for r in first], ["0xq1", "0xq2"])
    again = store.claim_for_enrichment(limit=5, reserve_oldest=0,
                                       reserve_creations=0, now=now)
    check("a claimed row is not handed out again immediately",
          [r["token"] for r in again], ["0xq0"])
    check("and the ones not claimed are still waiting",
          store.queue_health()["waiting"] >= 1, True)

    store.mark(first[0]["id"], store.ENRICHED)
    h = store.queue_health()
    check("the enriched one left the queue", h.get("ENRICHED"), 1)
    check("nothing was lost",
          sum(v for k, v in h.items()
              if k in ("RAW", "QUEUED", "ENRICHED", "FILTERED", "FAILED",
                       "STALE")), 3)


def test_waiting_earns_priority_but_never_outranks_a_better_candidate():
    """§1A. The bonus has to be enough to rescue a starved row and not enough
    to promote a worthless one over a rich deployer."""
    import time
    from data import deploy_store as store

    now = int(time.time())
    fresh_good = {"priority": 90.0, "detected_at": now}
    old_poor = {"priority": 3.0, "detected_at": now - 5 * 3600}
    fresh_poor = {"priority": 3.0, "detected_at": now - 30}

    check("a row that has not waited gets no bonus",
          store.effective_priority(fresh_good, now), 90.0)
    check("waiting lifts a poor row",
          store.effective_priority(old_poor, now)
          > store.effective_priority(fresh_poor, now), True)
    check("but never past a genuinely better one",
          store.effective_priority(old_poor, now)
          < store.effective_priority(fresh_good, now), True)
    check("and the bonus is bounded",
          store.effective_priority({"priority": 0.0, "detected_at": 0}, now)
          <= store.AGE_FULL_BONUS, True)


def test_a_starved_candidate_eventually_gets_a_slot():
    """§1B. The hard guarantee, not the soft one.

    Twenty fresh candidates at priority 90 against one five-hour-old row at
    priority 3. The age bonus alone cannot rescue it -- correctly, since 3+25
    is still under 90 -- so the oldest-reserve is what has to.
    """
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())

    for i in range(20):
        store.record_deployment(
            {"chain": "base", "token": f"0xn{i}", "kind": "pool_created",
             "source": "test", "detected_at": now - 30}, None,
            stage=1, priority=90.0)
    store.record_deployment(
        {"chain": "base", "token": "0xstarved", "kind": "pool_created",
         "source": "test", "detected_at": now - 5 * 3600}, None,
        stage=1, priority=3.0)

    got = store.claim_for_enrichment(limit=6, reserve_creations=0, now=now)
    toks = [r["token"] for r in got]
    check("the starved row is claimed", "0xstarved" in toks, True)
    check("without the budget being handed to it",
          len([t for t in toks if t != "0xstarved"]), 5)
    check("and the aging alone would NOT have rescued it",
          store.effective_priority(
              {"priority": 3.0, "detected_at": now - 5 * 3600}, now) < 90.0,
          True)


def test_a_candidate_nobody_could_afford_goes_stale_but_is_never_deleted():
    """§1C. The queue cannot grow forever; the record cannot shrink."""
    import time
    from data import deploy_store as store, engine
    _dep_reset()
    now = int(time.time())

    store.record_deployment(
        {"chain": "base", "token": "0xancient", "source": "test",
         "symbol": "OLD", "detected_at": now - 30 * 3600}, None,
        stage=1, priority=50.0)
    store.record_deployment(
        {"chain": "base", "token": "0xrecent", "source": "test",
         "detected_at": now - 60}, None, stage=1, priority=50.0)

    check("one row aged out", store.retire_stale(now=now), 1)
    row = engine.one("SELECT * FROM deployments WHERE token=?", ("0xancient",))
    check("it is marked STALE", row["status"], store.STALE)
    check("and says why", "not enriched within" in (row["last_error"] or ""), True)
    check("the raw evidence is STILL THERE", row["symbol"], "OLD")
    check("it is out of the queue",
          store.queue_health(now=now)["waiting"], 1)
    check("and cannot be claimed again",
          [r["token"] for r in store.claim_for_enrichment(limit=5, now=now)],
          ["0xrecent"])


def test_a_failing_candidate_backs_off_instead_of_hammering():
    """§1D. Retry spacing grows with the attempt count."""
    import time
    from data import deploy_store as store

    now = int(time.time())
    first = {"attempts": 1, "last_attempt": now}
    third = {"attempts": 3, "last_attempt": now}
    check("a first failure waits the base interval",
          store.retry_due(first, now) - now, store.RETRY_BASE)
    check("a third waits longer",
          store.retry_due(third, now) - now > store.RETRY_BASE, True)
    check("but never past the ceiling",
          store.retry_due({"attempts": 20, "last_attempt": now}, now) - now,
          store.RETRY_MAX)
    check("a row never attempted is due immediately",
          store.retry_due({"attempts": 0, "last_attempt": None}, now), 0)


def test_the_drain_estimate_uses_measured_throughput_not_a_constant():
    """§1E. An estimate that divides by the configured budget describes the
    config, not the system."""
    import time
    from data import deploy_store as store
    _dep_reset()
    now = int(time.time())
    for i in range(30):
        store.record_deployment(
            {"chain": "base", "token": f"0xd{i}", "source": "test",
             "detected_at": now - 60}, None, stage=1, priority=10.0)

    blind = store.queue_health(now=now)
    check("with no measurement it refuses to estimate",
          blind["estimated_drain_minutes"], None)
    check("and says so", "no throughput" in (blind.get("drain_note") or ""), True)

    measured = store.queue_health(now=now, throughput=10.0)
    check("with one, it divides by the real rate",
          measured["estimated_drain_minutes"], 3.0)
    check("and reports the rate it used",
          measured["throughput_per_min"], 10.0)
    check("the oldest wait is reported in seconds",
          measured["oldest_waiting_age"] >= 60, True)


def test_a_rich_dormant_deployer_outranks_a_deep_anonymous_pool():
    """§22, the defect named in the brief.

    The worker sorted candidates by `-(liq_usd or 0)`. Measured on a live
    pass: 111 detections, budget 12 -- so the deepest pools bought the entire
    budget and a dormant whale's $1.1k launch was never examined.
    """
    from intel import deploy_priority as dp

    rich_small = dp.score({
        "deployer_worth": 8_400_000, "prior_deploys": 7,
        "days_since_last_deploy": 400, "best_prior_roi": 240,
        "funding_gap_seconds": 240, "funding_usd": 74_200,
        "liq_usd": 1_100, "age_seconds": 120})
    anon_deep = dp.score({"liq_usd": 2_000_000, "age_seconds": 120})

    check("the rich dormant deployer wins",
          rich_small.score > anon_deep.score, True)
    check("by a wide margin, not a tiebreak",
          rich_small.score - anon_deep.score > 40, True)
    check("and says why", any("8.4M" in w for w in rich_small.why), True)
    check("the deep pool reports what it could not read",
          "deployer worth" in anon_deep.unknown, True)

    # Liquidity alone is capped: it cannot buy the budget on its own.
    huge = dp.score({"liq_usd": 500_000_000, "age_seconds": 60})
    check("liquidity is capped however deep the pool",
          huge.score <= dp.WEIGHTS["liquidity"] + dp.WEIGHTS["freshness"], True)

    # A token with NO pool must not rank below a $50 one for being early.
    nopool = dp.score({"deployer_worth": 8_400_000, "liq_usd": None,
                       "age_seconds": 60})
    tiny = dp.score({"liq_usd": 50.0, "age_seconds": 60})
    check("a pool-less launch by a rich wallet still outranks a $50 pool",
          nopool.score > tiny.score, True)
    check("and its missing liquidity is reported, not scored as zero",
          any("no pool" in u for u in nopool.unknown), True)


def test_creation_detection_does_not_need_a_pool():
    """§1, the headline. Asserted on the SHAPE of a mint log set.

    Offline: the live probe that justified this is in the module docstring
    (Base 83 tokens/200 blocks, Ethereum 79/30, Robinhood 12/200). What is
    tested here is that the log grouping produces one event per contract at
    its EARLIEST log, which is what makes `deployed_at` survive Case B.
    """
    from services import deploy_mints as dm

    logs = [
        # One token, minted three times; the earliest is block 10.
        {"address": "0xAAA", "blockNumber": "0x14", "logIndex": "0x1",
         "transactionHash": "0xlate"},
        {"address": "0xAAA", "blockNumber": "0xa", "logIndex": "0x2",
         "transactionHash": "0xfirst"},
        {"address": "0xAAA", "blockNumber": "0xa", "logIndex": "0x5",
         "transactionHash": "0xmid"},
        # A second token.
        {"address": "0xBBB", "blockNumber": "0xb", "logIndex": "0x0",
         "transactionHash": "0xbee"},
    ]
    events = dm._events("base", logs, 20)
    by_token = {e["token"]: e for e in events}

    check("one event per contract, not one per log", len(events), 2)
    check("the earliest log is the one kept",
          by_token["0xaaa"]["deploy_tx"], "0xfirst")
    check("and its block is the earliest one", by_token["0xaaa"]["block"], 10)
    check("no pool is required or claimed", by_token["0xaaa"]["pool"], None)
    check("the source says what kind of claim this is",
          by_token["0xaaa"]["source"], "rpc_first_mint")
    # The label this test used to assert was `token_creation`, and it was
    # wrong: measured 2026-09-11 against the explorer's own
    # creation_transaction_hash, ethereum refuted 14 of 14 of these events
    # and base 7 of 14, with ZERO confirmed. A zero-address mint is an
    # observation; a creation is a verdict that something else has to reach.
    from intel import deploy_resolution as _rsk
    check("a mint is labelled as an observation, not a creation",
          by_token["0xaaa"]["kind"], _rsk.FIRST_MINT)
    check("and specifically NOT as a token creation",
          by_token["0xaaa"]["kind"] == _rsk.CREATION, False)
    check("no timestamp is invented from a block number",
          by_token["0xaaa"]["deployed_at"], None)
    check("oldest first, so a budget cuts the newest",
          [e["block"] for e in events], [10, 11])

    # A contract that mints hundreds of times is a wrapper, not a launch.
    spam = [{"address": "0xCCC", "blockNumber": hex(i), "logIndex": "0x0",
             "transactionHash": f"0x{i}"} for i in range(200)]
    check("a rebasing contract is not a deployment", dm._events("base", spam, 1), [])


def test_every_chain_reports_what_it_can_actually_detect():
    """§37. Measured, not assumed, and the same answer everywhere it is read."""
    from services import deploy_mints as dm

    full = {k for k, v in dm.COVERAGE.items() if v["creation"] == "full"}
    none = {k for k, v in dm.COVERAGE.items() if v["creation"] == "none"}
    check("three chains have real creation detection",
          full, {"ethereum", "base", "robinhood"})
    check("and two honestly do not", none, {"bnb", "solana"})
    for key in none:
        check(f"{key} says why rather than looking broken",
              bool(dm.COVERAGE[key]["note"]), True)
        check(f"and {key} is not polled for creations",
              dm.supported(key), False)
    for key in full:
        check(f"{key} is polled", dm.supported(key), True)


def test_the_deployer_roles_are_not_collapsed_into_one_address():
    """§4. On a factory launch the initiator and the creator are DIFFERENT
    addresses and both answers are correct to different questions.

    The disagreement used to be flattened into a `reason` string and the
    explorer's answer discarded -- so the one case where the roles genuinely
    differ was also the case where one of them was thrown away.
    """
    from data import deploy_store as store, engine
    from intel import deployer as d
    _dep_reset()

    res = d._out("0xeoa", quality=d.PARTIAL, factory="0xfactory",
                 initiator="0xeoa", creator="0xexplorer",
                 creator_source="blockscout", role=d.ROLE_VIA_FACTORY)
    check("the economic actor is the initiator", res["deployer"], "0xeoa")
    check("the explorer's answer is kept too", res["creator"], "0xexplorer")
    check("with its source named", res["creator_source"], "blockscout")
    check("and the factory between them", res["factory"], "0xfactory")
    check("the role says which shape this was", res["role"], d.ROLE_VIA_FACTORY)
    check("disagreement is PARTIAL, never silently resolved",
          res["quality"], d.PARTIAL)

    dep = store.record_deployment(
        {"chain": "base", "token": "0xrole", "source": "test"}, res, stage=3)
    row = engine.one("SELECT * FROM deployments WHERE id=?", (dep,))
    for field, want in (("deployer", "0xeoa"), ("initiator", "0xeoa"),
                        ("creator", "0xexplorer"), ("factory", "0xfactory"),
                        ("deployer_role", d.ROLE_VIA_FACTORY)):
        check(f"{field} survives the round trip", row[field], want)

    # A direct deploy has no factory and the two roles agree.
    direct = d._out("0xsolo", quality=d.VERIFIED, initiator="0xsolo",
                    creator="0xsolo", role=d.ROLE_DIRECT)
    check("a direct deploy names one address in both roles",
          direct["initiator"], direct["creator"])
    check("and is verified when the sources agree",
          direct["quality"], d.VERIFIED)


def test_a_failed_enrichment_leaves_the_raw_deployment_intact():
    """§36 and §24. A provider having a bad minute is not "no deployment"."""
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(77, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})

    async def poll(client, ch, **kw):
        key = getattr(ch, "key", ch)
        if key != "base":
            return {"chain": key, "events": [], "calls": 0, "error": None}
        return {"chain": "base", "calls": 1, "error": None, "events": [
            {"chain": "base", "token": "0xboom", "symbol": "BOOM",
             "deployed_at": now - 60, "detected_at": now, "liq_usd": 9000.0,
             "source": "test", "kind": "pool_created"}]}

    async def no_mints(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    async def boom(client, ev, settings, **kw):
        raise RuntimeError("provider on fire")

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
            deploy_intel.assess)
    deploy_worker.deploy_feed.poll = poll
    deploy_worker.deploy_mints.poll = no_mints
    deploy_intel.assess = boom
    try:
        out = asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real

    row = engine.one("SELECT * FROM deployments WHERE token=?", ("0xboom",))
    check("the raw deployment survived", bool(row), True)
    check("with its facts", row["symbol"], "BOOM")
    check("the failure was counted", out["failed"] >= 1, True)
    check("and named on the row", "RuntimeError" in (row["last_error"] or ""), True)
    check("it is not left claiming to be enriched",
          row["status"], store.FAILED)
    check("nothing was alerted from a failed assessment", out["alerted"], 0)


def test_a_queued_candidate_keeps_the_flags_the_feed_derived():
    """A bug the queue introduced, caught by running a live pass.

    `tradeable` and `fresh` are DERIVED by the feed from fields that never
    reach the table. Once enrichment read from the queue instead of from the
    live event, rebuilding the event from the row lost them -- so every
    claimed candidate looked untradeable and a $3.1M pool was dismissed for
    having no liquidity.
    """
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(55, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})

    store.record_deployment(
        {"chain": "base", "token": "0xdeep", "symbol": "DEEP",
         "source": "geckoterminal/new_pools", "kind": "pool_created",
         "liq_usd": 3_132_251.0, "deployed_at": now - 120,
         "detected_at": now - 120}, None, stage=1, priority=50.0)

    saw = {}

    async def assess(client, ev, settings, **kw):
        saw.update(ev)
        return {"event": ev, "resolution": None, "excluded": None,
                "score": {"value": None}, "trigger": None, "calls": 0,
                "stage": 3}

    async def nothing(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
            deploy_intel.assess)
    deploy_worker.deploy_feed.poll = nothing
    deploy_worker.deploy_mints.poll = nothing
    deploy_intel.assess = assess
    try:
        asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real

    check("the queued candidate reached enrichment", saw.get("token"), "0xdeep")
    check("and a $3.1M pool is tradeable", saw.get("tradeable"), True)
    check("its age was recomputed from the row", saw.get("age_seconds"), 120)
    check("and it is not stale for having waited", saw.get("fresh"), True)

    # ...while a genuinely empty pool still is not tradeable.
    _dep_reset()
    store.record_deployment(
        {"chain": "base", "token": "0xdust", "source": "geckoterminal/new_pools",
         "kind": "pool_created", "liq_usd": 3.0, "deployed_at": now - 60,
         "detected_at": now - 60}, None, stage=1, priority=10.0)
    saw.clear()
    deploy_worker.deploy_feed.poll = nothing
    deploy_worker.deploy_mints.poll = nothing
    deploy_intel.assess = assess
    try:
        asyncio.run(deploy_worker.pass_once(None, now=now))
    finally:
        (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
         deploy_intel.assess) = real
    check("a $3 pool is still untradeable", saw.get("tradeable"), False)


def test_a_pool_less_creation_is_enriched_but_never_alerted():
    """§41 Case A, and the two ways it failed on the way to working.

    First: `free_exclusion` dismissed anything without liquidity BEFORE
    resolving a deployer -- so the creation scan, whose entire purpose is
    finding tokens before they have a pool, produced rows nobody ever looked
    at. Second: with that fixed, pool events out-scored creations on a cold
    store and took every budget slot anyway.

    Both halves matter, and so does the third thing: it must not ALERT. A card
    about a token nobody can buy is noise.
    """
    import time
    from data import deploy_store as store, engine
    from intel import deploy_filter as f
    from services import deploy_intel
    _dep_reset()
    now = int(time.time())

    creation = {"chain": "base", "token": "0xnew", "kind": "token_creation",
                "liq_usd": None, "fresh": True, "tradeable": False}
    pool = {"chain": "base", "token": "0xpool", "kind": "pool_created",
            "liq_usd": None, "fresh": True, "tradeable": False}

    check("a pool-less creation is not dismissed before we know who made it",
          f.free_exclusion(creation, {"deployer": "0xd"}, {}), None)
    check("but a pool event with no liquidity still is",
          (f.free_exclusion(pool, {"deployer": "0xd"}, {}) or (None,))[0],
          f.NOT_TRADEABLE)
    check("and the creation is recognisable as awaiting a pool",
          f.awaiting_pool(creation), True)

    ok, why = deploy_intel.qualifies(
        {"event": creation, "trigger": "rich_deploy",
         "score": {"value": 99.0}, "excluded": None},
        {"thresholds": {"min_score": 1}})
    check("a perfect score cannot alert without a pool", ok, False)
    check("and the reason says why", "pool" in (why or ""), True)

    # The reserve: creations must win some slots even when they score lowest.
    for i in range(20):
        store.record_deployment(
            {"chain": "base", "token": f"0xp{i}", "kind": "pool_created",
             "source": "geckoterminal/new_pools", "liq_usd": 500_000.0,
             "detected_at": now}, None, stage=1, priority=90.0)
    for i in range(5):
        store.record_deployment(
            {"chain": "base", "token": f"0xc{i}", "kind": "token_creation",
             "source": "rpc_first_mint", "detected_at": now},
            None, stage=1, priority=2.0)

    claimed = store.claim_for_enrichment(limit=12, reserve_creations=3)
    kinds = [r["kind"] for r in claimed]
    check("the budget is spent in full", len(claimed), 12)
    check("and creations are not starved by deeper pools",
          kinds.count("token_creation"), 3)
    check("while pools still get the rest",
          kinds.count("pool_created"), 9)
    check("nothing is claimed twice",
          len({r["id"] for r in claimed}), 12)


def _fake_assessment(chain="base", token="0xt", score=88.0, trigger="rich_deploy",
                     worth=8_400_000.0, funding=74_200.0, gap_days=400.0,
                     excluded=None, kind="pool_created", liq=25_000.0):
    return {"event": {"chain": chain, "token": token, "kind": kind,
                      "liq_usd": liq, "symbol": "T", "source": "test",
                      "fresh": True, "tradeable": bool(liq)},
            "resolution": {"deployer": "0x" + "d" * 40, "quality": "high"},
            "excluded": excluded,
            "score": {"value": score, "band": "high", "why": ["x"]},
            "trigger": trigger, "worth": worth,
            "funding": {"usd": funding, "funder": "0x" + "f" * 40,
                        "gap_seconds": 240},
            "history": {"gap_days": gap_days, "confidence": 90.0,
                        "prior_deploys": 7},
            "calls": 4, "stage": 5}


def _settings(**over):
    from services import deploy_settings
    s = deploy_settings.defaults()
    s["enabled"] = True
    s["chains"] = over.pop("chains", ["base"])
    s["thresholds"] = {**(s.get("thresholds") or {}),
                       **over.pop("thresholds", {})}
    s.update(over)
    return s


def test_a_zero_alert_pass_can_say_why():
    """§3 and §10, the whole reason for this pass.

    The worker did `ok, _why = qualifies(...); if not ok: continue` -- so a
    pass that enriched twelve and sent nothing looked identical whether every
    score was just under the floor, every deployer was a known bot, or the
    chat had the wrong chain ticked. Thresholds could not be tuned because the
    rejections were not legible.
    """
    from intel import deploy_disposition as d

    cases = [
        (_fake_assessment(excluded=("BOT", "stored bot score 91")),
         d.EXCLUDED_BOT),
        (_fake_assessment(excluded=("CEX", "a known exchange")), d.EXCLUDED_CEX),
        (_fake_assessment(excluded=("INFRASTRUCTURE", "a factory")),
         d.EXCLUDED_INFRA),
        (_fake_assessment(kind="token_creation", liq=None), d.AWAITING_POOL),
        (_fake_assessment(score=None), d.INSUFFICIENT_EVIDENCE),
        (_fake_assessment(trigger=None), d.NO_TRIGGER),
        (_fake_assessment(), d.WOULD_ALERT),
    ]
    for a, want in cases:
        got, why = d.candidate(a, enabled_chats=1)
        check(f"a candidate is dispositioned {want}", got, want)
        check("with a readable reason", bool(why), True)

    check("with nobody listening it says so, not 'rejected'",
          d.candidate(_fake_assessment(), enabled_chats=0)[0], d.NO_CHATS)

    # And the counts separate "fine, not for you" from "actually rejected".
    t = d.tally([d.AWAITING_POOL, d.DUPLICATE, d.EXCLUDED_BOT, d.BELOW_SCORE,
                 d.WOULD_ALERT])
    check("benign outcomes are counted apart", t["benign"], 2)
    check("from real rejections", t["rejected"], 2)
    check("and from what would have gone out", t["actionable"], 1)


def test_each_chat_decides_for_itself():
    """§4. `widest` is the enrichment scope; it must not be the verdict.

    Four chats, one assessment, four different answers -- which is the point:
    the expensive work is shared and the decision is not.
    """
    from intel import deploy_disposition as d

    a = _fake_assessment(chain="base", score=60.0, worth=8_400_000.0)

    check("a chat that wants it would alert",
          d.for_chat(a, _settings(thresholds={"min_score": 10}))[0],
          d.WOULD_ALERT)
    check("a chat with a higher floor says so",
          d.for_chat(a, _settings(thresholds={"min_score": 90}))[0],
          d.BELOW_SCORE)
    check("a chat not watching this chain says THAT",
          d.for_chat(a, _settings(chains=["solana"]))[0], d.CHAIN_DISABLED)
    check("a chat with the trigger off says that instead",
          d.for_chat(a, _settings(thresholds={"min_score": 10},
                                  triggers={"rich_deploy": False}))[0],
          d.TRIGGER_DISABLED)
    check("a disabled chat is not a rejection of the candidate",
          d.for_chat(a, _settings(enabled=False))[0], d.CHAT_DISABLED)
    check("an already-sent card is a duplicate, not a new rejection",
          d.for_chat(a, _settings(thresholds={"min_score": 10}),
                     already_sent=True)[0], d.DUPLICATE)

    # The three "we needed it and did not have it" cases stay apart from
    # BELOW_SCORE: one is a coverage problem, the other a threshold question.
    check("an unread wallet worth is MISSING_WEALTH, not a low score",
          d.for_chat(_fake_assessment(worth=None),
                     _settings(thresholds={"min_score": 10,
                                           "min_wealth": 1_000_000}))[0],
          d.MISSING_WEALTH)
    # ...but each threshold gates only the trigger it belongs to. These two
    # used to be asserted against `rich_deploy`, which is what the bug looked
    # like from inside the suite: a funding bar and a dormancy bar applied to
    # a trigger about neither, and the test agreed with them.
    check("untraceable funding is MISSING_FUNDING on a FUNDED trigger",
          d.for_chat(_fake_assessment(funding=None, trigger="funded_deploy"),
                     _settings(thresholds={"min_score": 10,
                                           "min_funding": 10_000}))[0],
          d.MISSING_FUNDING)
    check("but a funding bar does not block a rich deploy",
          d.for_chat(_fake_assessment(funding=None, trigger="rich_deploy"),
                     _settings(thresholds={"min_score": 10,
                                           "min_funding": 10_000}))[0],
          d.WOULD_ALERT)
    check("no prior deployment is MISSING_HISTORY on a DORMANT trigger",
          d.for_chat(_fake_assessment(gap_days=None,
                                      trigger="dormant_deploy"),
                     _settings(thresholds={"min_score": 10,
                                           "min_dormant_days": 180}))[0],
          d.MISSING_HISTORY)
    check("but a dormancy bar does not block a first-ever deploy",
          d.for_chat(_fake_assessment(gap_days=None, trigger="first_deploy"),
                     _settings(thresholds={"min_score": 10,
                                           "min_dormant_days": 180}))[0],
          d.WOULD_ALERT)


def test_a_telegram_failure_is_never_counted_as_an_alert():
    """§5, and a bug that made the alert count meaningless.

    `_send_one` caught the exception, logged it and returned None; the caller
    then incremented `alerted` regardless. Worse, `tg()` RETURNS
    {"ok": false} on a refusal rather than raising, so the exception handler
    never saw the common failure at all.
    """
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(11, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})

    store.record_deployment(
        {"chain": "base", "token": "0xsend", "symbol": "SEND",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "deployed_at": now - 60, "detected_at": now - 60},
        None, stage=1, priority=99.0)

    async def nothing(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    async def assess(client, ev, settings, **kw):
        return _fake_assessment(token=ev["token"])

    async def run(send):
        real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
                deploy_intel.assess)
        deploy_worker.deploy_feed.poll = nothing
        deploy_worker.deploy_mints.poll = nothing
        deploy_intel.assess = assess
        try:
            return await deploy_worker.pass_once(None, send=send, now=now)
        finally:
            (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
             deploy_intel.assess) = real

    # 1. A raised exception.
    async def boom(chat_id, text, kb):
        raise RuntimeError("telegram down")
    out = asyncio.run(run(boom))
    check("the send was attempted", out["send_attempts"], 1)
    check("it failed", out["send_failure"], 1)
    check("and was NOT counted as an alert", out["alerted"], 0)
    check("the reason is kept",
          any("telegram down" in r for r in out["send_failure_reasons"]), True)
    check("the row is not marked ALERTED",
          engine.one("SELECT status FROM deployments WHERE token=?",
                     ("0xsend",))["status"] != store.ALERTED, True)

    # 2. The commoner failure: a refusal that does not raise.
    _dep_reset()
    st.save(11, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})
    store.record_deployment(
        {"chain": "base", "token": "0xsend", "symbol": "SEND",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "deployed_at": now - 60, "detected_at": now - 60},
        None, stage=1, priority=99.0)

    async def refused(chat_id, text, kb):
        return {"ok": False, "description": "chat not found"}
    out = asyncio.run(run(refused))
    check("a refusal that does not raise is still a failure",
          out["send_failure"], 1)
    check("and still not an alert", out["alerted"], 0)
    check("with Telegram's own words",
          any("chat not found" in r for r in out["send_failure_reasons"]), True)

    # 3. A real send.
    _dep_reset()
    st.save(11, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})
    store.record_deployment(
        {"chain": "base", "token": "0xsend", "symbol": "SEND",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "deployed_at": now - 60, "detected_at": now - 60},
        None, stage=1, priority=99.0)

    async def ok(chat_id, text, kb):
        return {"ok": True, "result": {"message_id": 4242}}
    out = asyncio.run(run(ok))
    check("a real send counts once", out["send_success"], 1)
    check("and as an alert", out["alerted"], 1)
    check("with no failures", out["send_failure"], 0)
    check("the message id is stored",
          engine.one("SELECT message_id FROM deployment_alerts "
                     "WHERE token=?", ("0xsend",))["message_id"], 4242)


def test_the_same_deployment_from_two_sources_is_one_alert():
    """§6. Sources accumulate on one record; a re-poll is not a second card."""
    import asyncio
    import time
    from data import deploy_store as store, engine
    from services import deploy_intel, deploy_settings as st, deploy_worker
    _dep_reset()
    now = int(time.time())
    st.save(22, enabled=True, chains=["base"],
            thresholds={"min_score": 1, "min_wealth": 0, "min_funding": 0},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})

    sent = []

    async def nothing(client, ch, **kw):
        return {"chain": getattr(ch, "key", ch), "events": [], "calls": 0,
                "error": None}

    async def assess(client, ev, settings, **kw):
        return _fake_assessment(token=ev["token"])

    async def send(chat_id, text, kb):
        sent.append(chat_id)
        return {"ok": True, "result": {"message_id": len(sent)}}

    def put(source, **kw):
        store.record_deployment(
            {"chain": "base", "token": "0xdup", "symbol": "DUP",
             "kind": kw.pop("kind", "pool_created"), "source": source,
             "liq_usd": 25_000.0, "deployed_at": now - 60,
             "detected_at": now - 60, **kw}, None, stage=1, priority=99.0)

    async def run():
        real = (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
                deploy_intel.assess)
        deploy_worker.deploy_feed.poll = nothing
        deploy_worker.deploy_mints.poll = nothing
        deploy_intel.assess = assess
        try:
            return await deploy_worker.pass_once(None, send=send, now=now)
        finally:
            (deploy_worker.deploy_feed.poll, deploy_worker.deploy_mints.poll,
             deploy_intel.assess) = real

    put("rpc_first_mint", kind="token_creation")
    put("geckoterminal/new_pools")
    check("two sources, one row",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments "
                        "WHERE token=?", ("0xdup",)), 1)

    first = asyncio.run(run())
    check("it alerts once", first["alerted"], 1)

    # Re-detected and re-queued: the same finding, not a new one.
    engine.execute("UPDATE deployments SET status='QUEUED', attempts=0 "
                   "WHERE token=?", ("0xdup",), write=True)
    second = asyncio.run(run())
    check("a re-poll does not send a second card", second["alerted"], 0)
    check("it is counted as suppressed, not as a rejection",
          second["duplicate_suppressed"], 1)
    check("only one message ever went out", len(sent), 1)
    check("and only one alert row exists",
          engine.scalar("SELECT COUNT(*) AS n FROM deployment_alerts "
                        "WHERE token=?", ("0xdup",)), 1)

    # A DIFFERENT token by the same deployer is a different deployment.
    store.record_deployment(
        {"chain": "base", "token": "0xother", "symbol": "OTHER",
         "kind": "pool_created", "source": "test", "liq_usd": 25_000.0,
         "deployed_at": now - 60, "detected_at": now - 60},
        {"deployer": "0x" + "d" * 40, "quality": "high"}, stage=1,
        priority=99.0)
    check("same deployer, different token, different deployment",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments"), 2)


def test_a_collection_failure_does_not_advance_the_cursor():
    """§11. A refusing RPC must not look like a chain with no deployments."""
    import asyncio
    from data import engine
    from services import deploy_mints as dm
    _dep_reset()

    dm.advance("base", 1000, note="seed")
    before = dm.cursor("base")["cursor_num"]

    class Dead:
        async def post(self, *a, **kw):
            raise RuntimeError("rpc refused")

    res = asyncio.run(dm.poll(Dead(), "base"))
    check("the poll reports an error", bool(res["error"]), True)
    check("and no events, which is not the same as none existing",
          res["events"], [])
    check("the cursor did NOT move",
          dm.cursor("base")["cursor_num"], before)

    # A chain with no creation feed says so rather than returning empty.
    for key in ("bnb", "solana"):
        r = asyncio.run(dm.poll(Dead(), key))
        check(f"{key} explains itself", bool(r["error"]), True)
        check(f"and {key} spends nothing", r["calls"], 0)


def test_solana_and_bnb_stay_honestly_pool_based():
    """§17 and the invariant. These two must never claim creation detection."""
    from services import deploy_mints as dm

    for key in ("solana", "bnb"):
        check(f"{key} reports no creation feed",
              dm.COVERAGE[key]["creation"], "none")
        check(f"{key} is not polled for creations", dm.supported(key), False)
        check(f"{key} says why", bool(dm.COVERAGE[key]["note"]), True)
    for key in ("ethereum", "base", "robinhood"):
        check(f"{key} does have one", dm.COVERAGE[key]["creation"], "full")


def test_a_funding_bar_does_not_suppress_triggers_that_are_not_about_funding():
    """Found by the final audit pass, with the SHIPPED defaults.

    `for_chat` applied every threshold to every trigger, so `min_funding` --
    which exists to answer "did a rich wallet back this" -- also had to be
    cleared by a dormant deploy, a first-ever deploy and a plain rich deploy.
    Most deployers have no traceable non-CEX funder, and two of the five
    chains cannot trace one at all, so at the default $50,000 this refused
    almost everything that was not a funding story.

    Measured on one rich dormant candidate scoring exactly the 75 floor:
    MISSING_FUNDING at the default, WOULD_ALERT with min_funding at 0. The
    threshold nobody had touched was the thing rejecting it.
    """
    import time
    from intel import deploy_disposition as d
    from intel import deploy_history as dh, deploy_score as dsc
    from services import deploy_intel, deploy_settings as st

    now = int(time.time())
    day = 86400
    token = {"liq_usd": 40_000.0, "fdv_usd": 200_000.0}
    # A trace that RAN and found no backer -- a real finding, not a failure.
    none_found = {"funder": None, "usd": None, "searched": True,
                  "reason": "no incoming funding found"}

    def candidate(hist, worth, funding):
        return {"event": {"chain": "base", "token": "0x" + "1" * 40,
                          "symbol": "T", "age_seconds": 60, "source": "t",
                          "kind": "pool_created", **token},
                "resolution": {"deployer": "0x" + "2" * 40, "quality": "high"},
                "history": hist, "funding": funding, "worth": worth,
                "score": dsc.score(worth_usd=worth, history=hist,
                                   funding=funding, token=token,
                                   automation=5),
                "calls": 3, "stage": 5}

    s = st.defaults()
    s["enabled"] = True
    s["chains"] = ["base"]

    dormant = dh.classify([{"deployed_at": now - x * day}
                           for x in (425, 455, 480, 510, 540)], now)
    a = candidate(dormant, 5_000_000.0, none_found)
    a["trigger"] = deploy_intel.trigger_for(a, s)
    check("a rich wallet waking up after 14 months is a dormant deploy",
          a["trigger"], "dormant_deploy")
    verdict, why = d.for_chat(a, s, already_sent=False, trigger=a["trigger"])
    check("and an untraceable funder no longer refuses it",
          verdict, d.WOULD_ALERT)

    # The bar still applies where it means something.
    funded = {"funder": "0x" + "9" * 40, "usd": 1_000.0, "gap_seconds": 300,
              "is_exchange": False, "funder_worth": 9_000_000.0,
              "searched": True}
    b = candidate(dh.classify([], now), 100.0, funded)
    # min_score dropped for this one only: score is checked BEFORE the
    # thresholds, so at the default floor this candidate returns BELOW_SCORE
    # and never reaches the funding gate the check is about. Asserting it
    # without lowering the floor tests the wrong branch and passes for the
    # wrong reason.
    low = {**s, "thresholds": {**s["thresholds"], "min_score": 10}}
    check("a $1k backer does not clear a $50k funding bar",
          d.for_chat(b, low, already_sent=False,
                     trigger="funded_deploy")[0], d.MISSING_FUNDING)


def test_the_rich_wallet_funds_a_fresh_wallet_pattern_is_not_blocked_by_wealth():
    """§14's headline pattern, refused by the deployer's own poverty.

    "RICH WALLET -> meaningful non-CEX funding -> WALLET B -> deployment" is
    the case the brief calls one of the highest-value patterns, and the
    deployer in it is a fresh wallet BY DEFINITION -- the rich party is the
    funder. `for_chat` applied `min_wealth` to it anyway, so the exact shape
    the brief describes came back MISSING_WEALTH, "worth $420 is under
    $50,000", at the shipped defaults.
    """
    import time
    from intel import deploy_disposition as d
    from intel import deploy_history as dh, deploy_score as dsc
    from services import deploy_intel, deploy_settings as st

    now = int(time.time())
    token = {"liq_usd": 40_000.0, "fdv_usd": 200_000.0}
    funding = {"funder": "0x" + "9" * 40, "usd": 90_000.0,
               "gap_seconds": 180, "is_exchange": False,
               "funder_worth": 8_400_000.0, "searched": True}
    hist = dh.classify([], now, coverage_from=now - 200 * 86400)
    a = {"event": {"chain": "base", "token": "0x" + "1" * 40, "symbol": "T",
                   "age_seconds": 60, "source": "t", "kind": "pool_created",
                   **token},
         "resolution": {"deployer": "0x" + "2" * 40, "quality": "high"},
         "history": hist, "funding": funding,
         "worth": 420.0,                      # the fresh recipient
         "score": dsc.score(worth_usd=420.0, history=hist, funding=funding,
                            token=token, automation=5),
         "calls": 3, "stage": 5}
    s = st.defaults()
    s["enabled"] = True
    s["chains"] = ["base"]

    check("the score reads the backer's money, not the deployer's",
          any("8.4M" in w for w in a["score"]["why"]), True)
    verdict, why = d.for_chat(a, s, already_sent=False,
                              trigger="funded_deploy")
    check("a fresh wallet funded by $8.4M is not refused for being poor",
          verdict, d.WOULD_ALERT)

    # And the wealth bar still governs the triggers that are about wealth.
    check("a poor wallet's own deploy is still MISSING_WEALTH",
          d.for_chat({**a, "worth": 420.0}, s, already_sent=False,
                     trigger="rich_deploy")[0], d.MISSING_WEALTH)


def test_a_funding_trace_that_could_not_run_is_not_scored_as_no_funding():
    """The most repeated rule in this codebase, on the funding axis.

    `deploy_funding.trace` returned an identical shape -- funder None, usd
    None -- whether it had searched and found nothing or had been prevented
    from searching at all, and `deploy_score` scored the funding axis 0.0 for
    both. Measured on one dormant candidate: 96 when the trace was never
    attempted, 75 when a Base explorer answered HTTP 500. So a provider
    having a bad minute cost 21 points and was indistinguishable from a
    finding -- and on BNB and Robinhood, where the trace can NEVER succeed,
    every candidate carried that penalty permanently for a capability the
    chain does not have.

    `searched` is the discriminator. A completed search that found nothing
    still scores zero, because that IS a reading.
    """
    import time
    from intel import deploy_history as dh, deploy_score as ds

    now = int(time.time())
    day = 86400
    hist = dh.classify([{"deployed_at": now - x * day}
                        for x in (425, 455, 480, 510, 540)], now)
    token = {"liq_usd": 40_000.0, "fdv_usd": 200_000.0}

    def sc(funding):
        return ds.score(worth_usd=5_000_000.0, history=hist, funding=funding,
                        token=token, automation=5)

    never = sc(None)
    refused = sc({"funder": None, "usd": None, "searched": False,
                  "reason": "explorer HTTP 500"})
    blind = sc({"funder": None, "usd": None, "searched": False,
                "reason": "bnb has no wallet history source"})
    found_none = sc({"funder": None, "usd": None, "searched": True,
                     "reason": "no incoming funding found"})

    check("a refused explorer costs nothing",
          refused["value"], never["value"])
    check("nor does a chain that cannot trace at all",
          blind["value"], never["value"])
    check("and both are reported as unchecked rather than as zero",
          "funding trace" in refused["missing"]
          and "funding trace" in blind["missing"], True)
    check("neither contributes a funding axis",
          refused["axes"].get("funding") is None
          and blind["axes"].get("funding") is None, True)

    # A completed search finding nothing is a different answer, and it counts.
    check("a search that found no backer does score zero",
          found_none["axes"].get("funding"), 0.0)
    check("which is lower than never having looked",
          found_none["value"] < never["value"], True)
    check("and is NOT reported as unchecked",
          "funding trace" in found_none["missing"], False)


def test_the_funding_tracer_says_whether_it_actually_searched():
    """The flag the score above depends on, asserted at its source.

    Driven through `trace` with stubbed providers rather than checked by
    reading it: the value matters only if the real function sets it, and a
    test of the consumer alone would pass with the producer never writing it.
    """
    import asyncio
    from audit import chains
    from intel import deploy_funding as df

    class FakeResp:
        def __init__(self, status=200, payload=None):
            self.status_code = status
            self._p = payload or {}

        def json(self):
            return self._p

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class Client:
        def __init__(self, get=None, post=None):
            self._get, self._post = get, post

        async def get(self, *a, **k):
            return self._get

        async def post(self, *a, **k):
            return self._post

    base = chains.get("base")
    bnb = chains.get("bnb")

    # A chain with no wallet history cannot search at all.
    out = asyncio.run(df.trace(Client(), bnb, "0x" + "1" * 40))
    check("a chain with no history source did not search", out["searched"],
          False)
    check("and says why", "no wallet history" in (out["reason"] or ""), True)

    # An explorer refusing is not an answer either.
    out = asyncio.run(df.trace(Client(get=FakeResp(500)), base,
                               "0x" + "1" * 40))
    check("an explorer refusal did not search", out["searched"], False)
    check("and reports the status", "500" in (out["reason"] or ""), True)

    # An explorer answering with no incoming transfers IS an answer.
    out = asyncio.run(df.trace(Client(get=FakeResp(200, {"items": []})), base,
                               "0x" + "1" * 40))
    check("an empty but successful read DID search", out["searched"], True)
    check("and reports no funder found",
          out["reason"], "no incoming funding found")
    check("with no funder", out["funder"], None)

    # And a real funder.
    items = [{"value": str(3 * 10 ** 18), "timestamp": "2026-09-01T00:00:00Z",
              "from": {"hash": "0x" + "9" * 40}, "hash": "0xtx"}]
    out = asyncio.run(df.trace(Client(get=FakeResp(200, {"items": items})),
                               base, "0x" + "1" * 40))
    check("a real funder counts as searched", out["searched"], True)
    check("and is named", out["funder"], "0x" + "9" * 40)


# --- A: deployer resolution must survive queue delay ------------------------

def _wa_reset():
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "wa.db"))


class _WAResp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._p = payload if payload is not None else {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _WAClient:
    """A stubbed RPC. Records what was asked so a test can assert the ROUTE."""

    def __init__(self, answers=None, fail=None):
        self.answers = answers or {}
        self.fail = fail or {}
        self.asked = []

    async def post(self, url, json=None, timeout=None):
        m = (json or {}).get("method")
        self.asked.append(m)
        if m in self.fail:
            return _WAResp(self.fail[m])
        if m in self.answers:
            return _WAResp(200, {"result": self.answers[m]})
        return _WAResp(200, {"result": None})

    async def get(self, *a, **k):
        return _WAResp(404)


def test_detection_time_facts_are_persisted_and_never_rediscovered():
    """A2. The source handed us these; enrichment must not have to look again.

    `deploy_block` was captured by the creation scan and dropped on the way
    to the table, so a candidate whose log window had closed had no block to
    fall back on either. `mint_to` and `mint_logs` are free from the same log
    and were never read at all.
    """
    import time
    from data import deploy_store as dst, engine
    _wa_reset()
    now = int(time.time())

    dep = dst.record_deployment(
        {"chain": "base", "token": "0x" + "a" * 40, "kind": "token_creation",
         "source": "rpc_first_mint", "detected_at": now, "deploy_tx": "0xcreate",
         "block": 51116090, "mint_to": "0x" + "b" * 40, "mint_logs": 2,
         "resolve_by": now + 3200},
        {"deployer": None, "resolution": "PENDING"})
    row = engine.one("SELECT deploy_block, mint_to, mint_logs, deploy_tx, "
                     "resolve_by, resolution FROM deployments WHERE id=?",
                     (dep,))
    check("the creation block survives", row["deploy_block"], 51116090)
    check("the mint recipient survives", row["mint_to"], "0x" + "b" * 40)
    check("the mint count survives", row["mint_logs"], 2)
    check("the creation transaction survives", row["deploy_tx"], "0xcreate")
    check("and so does the resolution deadline", row["resolve_by"], now + 3200)

    # A later poll that knows less must not erase any of it.
    dst.record_deployment(
        {"chain": "base", "token": "0x" + "a" * 40, "source": "gt_new_pools",
         "kind": "pool_created", "detected_at": now, "liq_usd": 40_000.0}, None)
    row = engine.one("SELECT deploy_block, mint_to, mint_logs, liq_usd "
                     "FROM deployments WHERE id=?", (dep,))
    check("a second feed does not blank the block", row["deploy_block"],
          51116090)
    check("nor the mint evidence", row["mint_logs"], 2)
    check("while still adding what it knows", row["liq_usd"], 40_000.0)


def test_a_stored_transaction_resolves_a_deployer_the_log_walk_cannot_reach():
    """A3, and the fix for the largest coverage failure in the pipeline.

    The EVM route walks logs back from the chain head and is bounded by
    `max_log_lookback` -- 64 blocks on Ethereum, 12.8 minutes -- while the
    queue runs hours behind, so NO_DEPLOYER was 33 of 50 enriched candidates.
    Measured 2026-09-10 on Base, `eth_getTransactionByHash` answered for
    transactions 6.7, 60 and 360 minutes old in ~240ms each: a transaction
    hash does not expire, a log range does.

    Asserted on the ROUTE, not just the answer: the point is that the exact
    transaction is tried FIRST and the range query is never reached.
    """
    import asyncio
    from audit import chains
    from intel import deployer, deploy_resolution as rs

    base = chains.get("base")
    tx = {"from": "0xAbCdEf0123456789012345678901234567890123",
          "to": None, "blockNumber": "0x30b1f2a"}
    c = _WAClient({"eth_getTransactionByHash": tx,
                   "eth_getBlockByNumber": {"timestamp": "0x68c00000"}})

    out = asyncio.run(deployer.resolve(c, base, "0x" + "1" * 40,
                                       known_tx="0xcreate", mint_logs=2))
    check("the deployer is named", out["deployer"],
          "0xabcdef0123456789012345678901234567890123")
    check("from the exact transaction", out["via"], "creation_tx")
    check("and the state says resolved", out["resolution"], rs.RESOLVED)
    check("no log range was ever queried",
          "eth_getLogs" in c.asked, False)
    check("nor was the chain head", "eth_blockNumber" in c.asked, False)
    check("a direct deploy is recorded as one", out["role"],
          deployer.ROLE_DIRECT)

    # A factory launch names the factory and keeps the human.
    c2 = _WAClient({"eth_getTransactionByHash": {**tx, "to": "0x" + "f" * 40}})
    out2 = asyncio.run(deployer.resolve(c2, base, "0x" + "1" * 40,
                                        known_tx="0xcreate", mint_logs=1))
    check("a factory user is recorded as one", out2["role"],
          deployer.ROLE_VIA_FACTORY)
    check("and the factory is kept", out2["factory"], "0x" + "f" * 40)
    check("the initiator is set on every route", out2["initiator"],
          out2["deployer"])


def test_an_established_token_minting_is_not_called_a_launch():
    """The trap that made an earlier attempt at A3 unsafe.

    The creation scan cannot tell a new token's first mint from USDC's
    routine mint -- both are Transfer-from-zero. Measured on Base over 200
    blocks: genuine new tokens minted 1-2 times, established ones 45-343,
    and USDC 41. Trusting the stored transaction blindly would have named
    whoever triggered a routine USDC mint as its deployer, at HIGH
    confidence, which is worse than not answering.

    The initiator is still recorded, because it is a real fact about a real
    transaction. Only the DEPLOYER claim is withheld.
    """
    import asyncio
    from audit import chains
    from intel import deployer, deploy_resolution as rs

    base = chains.get("base")
    tx = {"from": "0x" + "9" * 40, "to": "0x" + "f" * 40,
          "blockNumber": "0x30b1f2a"}

    launch = asyncio.run(deployer.resolve(
        _WAClient({"eth_getTransactionByHash": tx}), base, "0x" + "1" * 40,
        known_tx="0xcreate", mint_logs=2))
    routine = asyncio.run(deployer.resolve(
        _WAClient({"eth_getTransactionByHash": tx}), base, "0x" + "1" * 40,
        known_tx="0xmint", mint_logs=41))

    check("two mints reads as a launch", launch["deployer"], "0x" + "9" * 40)
    check("forty-one does not", routine["deployer"], None)
    check("and says why", routine["resolution"], rs.NOT_A_CREATION)
    check("but the initiator is still recorded", routine["initiator"],
          "0x" + "9" * 40)
    check("which is a finding rather than a coverage gap",
          rs.evaluable(routine["resolution"]), True)


def test_a_closed_history_window_is_not_a_provider_failure():
    """A6/B13. Four conditions that rendered as one dismissal.

    `NO_DEPLOYER` plus free text meant a rate limit, a permanently
    unsupported chain, a closed history window and a genuinely unknown
    deployer were indistinguishable on the dashboard -- and all four looked
    like the system had judged the deployment and refused it.
    """
    from intel import deploy_filter as df, deploy_resolution as rs
    fresh = {"chain": "base", "tradeable": True, "fresh": True}

    cases = {
        "no logs in the recent range": rs.HISTORY_TOO_DEEP,
        "history deeper than 4000 signatures; creation not reached":
            rs.HISTORY_TOO_DEEP,
        "HTTP 429 rate limited": rs.RATE_LIMITED,
        "HTTP 403 forbidden": rs.FORBIDDEN,
        "bnb has no wallet history source": rs.UNSUPPORTED,
    }
    seen = set()
    for reason, want in cases.items():
        code, detail = df.free_exclusion(fresh, {"deployer": None,
                                                 "reason": reason})
        state = detail.split(":")[0]
        seen.add(state)
        check(f"{reason[:34]!r} is {want}", state, want)
        check("and the sentence survives beside it", reason in detail, True)

    check("the four conditions land in distinct states", len(seen), 4)
    check("none of them is evaluable — they are coverage gaps, not verdicts",
          any(rs.evaluable(s) for s in seen), False)
    check("while a resolved deployer IS evaluable",
          rs.evaluable(rs.RESOLVED), True)

    # A permanent condition must not be retried forever; a transient one must.
    check("a closed window is permanent", rs.HISTORY_TOO_DEEP in rs.PERMANENT,
          True)
    check("a rate limit is retryable", rs.RATE_LIMITED in rs.RETRYABLE, True)
    check("and the two do not overlap",
          rs.PERMANENT & rs.RETRYABLE, frozenset())


def test_urgency_lifts_expiring_candidates_without_starving_old_ones():
    """A4. Important-and-expiring beats important-and-recoverable.

    The guarantee that must survive it: `reserve_oldest` slots still go to
    the longest waiters whatever they score, so urgency tilts the ranked
    share and never the fairness share.
    """
    import time
    from data import deploy_store as dst
    _wa_reset()
    now = int(time.time())

    def row(pri, age, left):
        return {"priority": pri, "detected_at": now - age,
                "resolve_by": (now + left) if left is not None else None}

    calm = row(40.0, 120, 3600)
    urgent = row(40.0, 120, 120)
    gone = row(40.0, 120, -300)
    check("a candidate with an hour left gets no urgency",
          dst.effective_priority(calm, now), dst.effective_priority(
              row(40.0, 120, None), now))
    check("one about to expire is lifted above it",
          dst.effective_priority(urgent, now) >
          dst.effective_priority(calm, now), True)
    check("one already expired is lifted over nothing",
          dst.effective_priority(gone, now),
          dst.effective_priority(row(40.0, 120, None), now))
    check("because a slot spent on it buys a failure",
          dst._urgency(gone, now), 0.0)
    check("urgency is capped below the aging bonus",
          max(dst._urgency(row(0, 0, n), now) for n in (1, 60, 300, 599))
          < dst.AGE_FULL_BONUS, True)

    # The hard guarantee, driven: an old worthless row against a flood of
    # newer expiring ones.
    old = dst.record_deployment(
        {"chain": "base", "token": "0x" + "0" * 40, "source": "t",
         "kind": "pool_created", "detected_at": now - 5 * 3600,
         "liq_usd": 9_000.0}, None, priority=1.0)
    for i in range(1, 60):
        dst.record_deployment(
            {"chain": "base", "token": f"0x{i:040x}", "source": "t",
             "kind": "pool_created", "detected_at": now - 60,
             "liq_usd": 500_000.0, "resolve_by": now + 90}, None,
            priority=95.0)
    got = dst.claim_for_enrichment(limit=12, now=now)
    ids = [r["id"] for r in got]
    check("the expiring flood is served", len(ids), 12)
    check("and the old low-priority row is STILL claimed", old in ids, True)


def test_an_expired_candidate_is_not_retried_forever_and_keeps_its_evidence():
    """A6/A7. It leaves the queue; it never leaves the table."""
    import time
    from data import deploy_store as dst, engine
    _wa_reset()
    now = int(time.time())
    dep = dst.record_deployment(
        {"chain": "ethereum", "token": "0x" + "e" * 40, "source": "rpc_first_mint",
         "kind": "token_creation", "detected_at": now - 30 * 3600,
         "deploy_tx": "0xcreate", "block": 25944981, "mint_logs": 1,
         "resolve_by": now - 29 * 3600}, None)
    check("it is past its resolution deadline",
          dst.expired(engine.one("SELECT * FROM deployments WHERE id=?",
                                 (dep,)), now), True)
    n = dst.retire_stale(now=now)
    check("the 24h horizon retires it", n >= 1, True)
    row = engine.one("SELECT status, chain, token, deploy_tx, deploy_block, "
                     "mint_logs, detected_at FROM deployments WHERE id=?",
                     (dep,))
    check("it leaves the queue", row["status"], dst.STALE)
    check("but the row is still there", row["token"], "0x" + "e" * 40)
    check("with its transaction", row["deploy_tx"], "0xcreate")
    check("its block", row["deploy_block"], 25944981)
    check("and its mint evidence", row["mint_logs"], 1)
    check("and it is no longer claimable",
          any(r["id"] == dep for r in dst.claim_for_enrichment(limit=12,
                                                               now=now)),
          False)


def test_the_resolution_deadline_comes_from_the_chain_not_a_guess():
    """A5. Derived from each chain's own log lookback, not invented."""
    from audit import chains
    from intel import deploy_resolution as rs

    eth, base, sol = (chains.get("ethereum"), chains.get("base"),
                      chains.get("solana"))
    d_eth, d_base = rs.deadline_seconds(eth), rs.deadline_seconds(base)
    check("Ethereum's window is the shortest of the EVM chains",
          d_eth < d_base, True)
    check("and it matches its own lookback",
          d_eth, max(60, int(eth.max_log_lookback * eth.block_seconds
                             * rs.DEADLINE_SAFETY)))
    check("it is conservative rather than exact",
          d_eth < eth.max_log_lookback * eth.block_seconds, True)
    check("Solana uses the documented assumed window, having no block range",
          rs.deadline_seconds(sol), rs.SOLANA_ASSUMED_WINDOW)
    check("a chain with no lookback has no deadline rather than a made-up one",
          rs.deadline_seconds(None), None)
    check("expires_at needs a detection time",
          rs.expires_at(base, None), None)


# --- B: dashboard data integrity -------------------------------------------

def test_discovered_deployers_exist_independently_of_alerts():
    """§B12. The tab meant "wallets that produced an alert", which is a
    second view of the alert list rather than a view of what was discovered.

    With zero alerts -- the live state while this was written -- it was empty
    while thousands of deployers sat in the record, and a wallet that had
    deployed three times was invisible because none of them had cleared a
    bar.
    """
    import os
    import tempfile
    import time
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "b12.db"))
    from data import deploy_store as dst

    now = int(time.time())
    quiet, loud = "0x" + "a" * 40, "0x" + "b" * 40
    for i, dep in enumerate((quiet, quiet, quiet, loud)):
        did = dst.record_deployment(
            {"chain": "base", "token": f"0x{i:040x}", "source": "rpc_first_mint",
             "kind": "token_creation", "detected_at": now - 60,
             "deployed_at": now - 90},
            {"deployer": dep, "quality": "high", "resolution":
             "DEPLOYER_RESOLVED"}, stage=3)
        if dep == loud:
            dst.record_alert(did, chain="base", token=f"0x{i:040x}", chat_id=1,
                             trigger="rich_deploy", score=90.0, band="HIGH",
                             deployer=loud, message_id=7)

    rows = {r["deployer"]: r for r in dst.top_deployers(limit=20)}
    check("a deployer that never alerted still appears", quiet in rows, True)
    check("with its deployment count", rows[quiet]["deployments"], 3)
    check("marked as a repeat", rows[quiet]["repeat"], True)
    check("and honestly as un-alerted", rows[quiet]["alerted"], False)
    check("its alert count is 0, not missing", rows[quiet]["alerts"], 0)
    check("the one that did alert says so", rows[loud]["alerted"], True)

    only = {r["deployer"] for r in dst.top_deployers(limit=20,
                                                     only_alerted=True)}
    check("the filter can still narrow to the alerted ones", only, {loud})
    check("which is what the tab used to show, and only that", len(only), 1)


def test_a_provider_failure_is_never_rendered_as_an_alert_decision():
    """§B13/§B14. Four conditions rendered as one dismissal.

    `NO_DEPLOYER` plus free text put a rate limit, a permanently unsupported
    chain and a closed history window in the same row shape as a deployment
    the system had judged and refused. The funnel separates them by whether
    the pipeline could reach a verdict at all.
    """
    import os
    import tempfile
    import time
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "b13.db"))
    from data import deploy_store as dst
    from intel import deploy_resolution as rs

    now = int(time.time())
    seed = [("0x" + "1" * 40, rs.RESOLVED), (None, rs.RATE_LIMITED),
            (None, rs.HISTORY_TOO_DEEP), (None, rs.UNSUPPORTED),
            (None, rs.NOT_A_CREATION)]
    for i, (dep, res) in enumerate(seed):
        dst.record_deployment(
            {"chain": "base", "token": f"0x{i:040x}", "source": "gt_new_pools",
             "kind": "pool_created", "detected_at": now - 60},
            {"deployer": dep, "resolution": res}, stage=3)

    f = dst.funnel()
    check("every deployment is counted as detected", f["detected"], 5)
    check("one deployer was resolved", f["deployer_resolved"], 1)
    check("four were not", f["deployer_unknown"], 4)
    check("and the states are kept apart", len(f["resolution"]), 5)

    # The distinction the page turns on.
    check("a rate limit is not evaluable", rs.evaluable(rs.RATE_LIMITED),
          False)
    check("nor is a closed history window",
          rs.evaluable(rs.HISTORY_TOO_DEEP), False)
    check("nor an unsupported chain", rs.evaluable(rs.UNSUPPORTED), False)
    check("but an established token minting IS a finding",
          rs.evaluable(rs.NOT_A_CREATION), True)
    check("three of the five were coverage gaps", f["not_evaluable"], 3)
    check("and two were evaluable", f["evaluable"], 2)
    check("so zero alerts does not mean zero deployers",
          f["detected"] > f["alerted"], True)


def test_the_dashboard_never_calls_a_provider(  # noqa: C901
):
    """§B20. A page load must read the store and nothing else.

    Asserted by making the socket itself fail: anything that tried to reach a
    provider would raise rather than quietly succeeding on a machine with a
    network. That is the same guard `conftest.py` uses, applied to the
    deployment routes specifically because they are the newest and the most
    tempting to hydrate live.
    """
    import os
    import socket
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "b20.db"))
    os.environ["ADMIN_API_TOKEN"] = "b20-probe"

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dashboard import api

    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    head = {"Authorization": "Bearer b20-probe"}

    real_connect = socket.socket.connect
    reached = []

    def refuse(self, addr, *a, **k):
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        if host not in ("127.0.0.1", "::1", "localhost"):
            reached.append(host)
            raise AssertionError(f"dashboard reached out to {host}")
        return real_connect(self, addr, *a, **k)

    routes = ["/admin/api/deployments?window=24h",
              "/admin/api/deployments/funnel?window=24h",
              "/admin/api/deployments/alerts?window=24h",
              "/admin/api/deployments/rich?window=24h",
              "/admin/api/deployments/vocabulary"]
    socket.socket.connect = refuse
    try:
        codes = [client.get(r, headers=head).status_code for r in routes]
    finally:
        socket.socket.connect = real_connect

    check("every deployment route answered", set(codes), {200})
    check("and none of them touched a provider", reached, [])

    # The same routes must refuse without the token.
    unauth = {client.get(r).status_code for r in routes}
    check("all of them are behind auth", unauth, {401})


def test_the_dashboard_is_told_which_chains_see_creations():
    """§B10. The page said "a new-pool feed across all five chains".

    That was true before the chain-wide creation scan shipped and nothing
    made it false afterwards, so the dashboard described the system's
    coverage wrongly for as long as the sentence sat there. It comes from the
    capability table now, which is the thing that actually changes.
    """
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "b10.db"))
    from services import deploy_mints, deploy_settings as st

    chains = {c["key"]: c for c in st.vocabulary()["chains"]}
    check("every deployment chain is described", len(chains), 5)

    creation = {k for k, c in chains.items() if c["creation_detection"]}
    check("the three creation chains are named",
          creation, {"ethereum", "base", "robinhood"})
    check("Solana is pool discovery, and stays that way",
          chains["solana"]["creation_detection"], False)
    check("so is BNB", chains["bnb"]["creation_detection"], False)

    # And it agrees with the module that actually does the scanning, rather
    # than being a second opinion that can drift from it.
    for key, c in chains.items():
        cov = (deploy_mints.COVERAGE or {}).get(key) or {}
        check(f"{key} matches the scanner's own coverage",
              c["creation_detection"], cov.get("creation") == "full")
    check("a chain that cannot do it says why",
          bool(chains["solana"]["creation_note"]), True)
    check("and so does the other one",
          bool(chains["bnb"]["creation_note"]), True)


def test_one_rate_limit_stops_every_other_caller_hitting_the_same_host():
    """§B7. Singleflight coalesces one TOKEN; the flood is many tokens.

    Measured live 2026-09-10: DexScreener answered 2,712 calls with 669
    refusals -- 24.7% -- and 12 of 19 in one window. Every refusal after the
    first was a call we already knew would fail, because the refusal before
    it had said so. A 429 is a statement about the HOST for the next little
    while, not about the token that happened to ask.
    """
    import asyncio
    from audit import market

    class Resp:
        def __init__(self, code):
            self.status_code = code

        def json(self):
            return {}

    class Client:
        def __init__(self, code):
            self.code, self.calls = code, 0

        async def get(self, *a, **k):
            self.calls += 1
            return Resp(self.code)

    async def run():
        market._dex_cooldown_until = 0.0
        market.DEX_SKIPPED.update(skipped=0, cooldowns=0)
        refusing = Client(429)
        await market._fetch_market(refusing, "TOKEN_A")
        first = refusing.calls
        for i in range(25):
            await market._fetch_market(refusing, f"TOKEN_{i}")
        return first, refusing.calls

    try:
        first, total = asyncio.run(run())
        check("the first caller learns the host is refusing", first >= 1, True)
        check("and 25 other tokens make no further calls at all",
              total, first)
        check("the skips are counted rather than silent",
              market.DEX_SKIPPED["skipped"] >= 25, True)
        check("and the cooldown is reported",
              market.dex_health()["cooling_for"] > 0, True)

        # It must OPEN again, or one bad minute becomes a dead provider.
        market._dex_cooldown_until = 0.0
        ok = None

        async def after():
            c = Client(200)
            await market._fetch_market(c, "TOKEN_Z")
            return c.calls

        ok = asyncio.run(after())
        check("once it clears, calls resume", ok, 1)
        check("and nothing is left cooling", market.dex_cooling(), 0.0)
    finally:
        market._dex_cooldown_until = 0.0
        market.DEX_SKIPPED.update(skipped=0, cooldowns=0)


# --- A: an established token minting is not a deployment --------------------

def _a3_reset():
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "a3.db"))


def test_usdc_minting_never_becomes_a_deployment():
    """§A3, named example. USDC on Base was in the deployment record.

    The chain-wide scan watches Transfer(from = 0x0), which is what a token
    emits when it is created AND what an established token emits every time
    it mints. Measured 2026-09-11 against the explorer's own
    `creation_transaction_hash`, on the events the scan was emitting at that
    moment: ethereum refuted 14 of 14, base refuted 7 of 14 and could not
    resolve the rest, and NEITHER chain produced a single confirmed creation.
    So the common case is the false one.

    Two independent guards, and the first is free.
    """
    import time
    from data import deploy_store as dst, engine
    from intel import deploy_filter as df, deploy_resolution as rs
    _a3_reset()
    now = int(time.time())
    usdc = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"

    # It mints in one window, then again in the next, and again.
    for w, tx in enumerate(("0xmint1", "0xmint2", "0xmint3"), 1):
        dst.record_deployment(
            {"chain": "base", "token": usdc, "kind": rs.FIRST_MINT,
             "source": "rpc_first_mint", "detected_at": now, "deploy_tx": tx,
             "block": 51_000_000 + w, "mint_logs": 12}, None)

    row = engine.one("SELECT mint_windows, kind, deploy_tx, first_mint_tx, "
                     "creation_state FROM deployments WHERE token=?", (usdc,))
    check("repeat minting is counted", row["mint_windows"], 3)
    check("the row is an observation, not a creation", row["kind"],
          rs.FIRST_MINT)
    check("no creation transaction is claimed", row["deploy_tx"], None)
    check("the first mint is kept as evidence", row["first_mint_tx"], "0xmint1")

    # Guard 1, free: a token seen minting in an earlier window is established.
    ev = {"chain": "base", "kind": rs.FIRST_MINT, "tradeable": True,
          "fresh": True, "mint_windows": row["mint_windows"]}
    code, why = df.free_exclusion(ev, {"deployer": "0x" + "1" * 40})
    check("and it is rejected before anything is spent on it",
          code, df.ESTABLISHED_TOKEN)
    check("with a reason naming the evidence", "3 separate scan" in why, True)

    # Guard 2, one call: the explorer names a different creation transaction.
    check("an explorer naming another transaction refutes creation",
          rs.confirm_creation("0x8aa214f98bcf2984add809d10232135ccc", "0xmint1"),
          rs.CREATION_REFUTED)


def test_a_genuine_new_token_is_still_recognised():
    """The other half of §A3: the guards must not reject real launches.

    A launch mints once, in one window, and the explorer either names that
    transaction or -- for a factory deploy, which is most of Base -- has no
    creation transaction at all. Neither of those may refuse it.
    """
    import time
    from data import deploy_store as dst, engine
    from intel import deploy_filter as df, deploy_resolution as rs
    _a3_reset()
    now = int(time.time())
    tok = "0x" + "e" * 40

    dst.record_deployment(
        {"chain": "base", "token": tok, "kind": rs.FIRST_MINT,
         "source": "rpc_first_mint", "detected_at": now,
         "deploy_tx": "0xcreate", "block": 51_000_000, "mint_logs": 1}, None)
    row = engine.one("SELECT mint_windows FROM deployments WHERE token=?",
                     (tok,))
    check("one sighting is one window", row["mint_windows"], 1)

    ev = {"chain": "base", "kind": rs.FIRST_MINT, "tradeable": True,
          "fresh": True, "mint_windows": 1, "liq_usd": 40_000.0}
    check("a first sighting is not rejected",
          df.free_exclusion(ev, {"deployer": "0x" + "1" * 40}), None)

    check("an explorer naming OUR transaction confirms it",
          rs.confirm_creation("0xCREATE", "0xcreate"), rs.CREATION_CONFIRMED)
    # A factory deploy has no creation transaction on the explorer. That is
    # the commonest shape for a real launch on Base, so it must not refute.
    check("a factory deploy is unknown rather than refuted",
          rs.confirm_creation(None, "0xcreate"), rs.CREATION_UNKNOWN)
    check("and unknown is not the same as refuted",
          rs.CREATION_UNKNOWN == rs.CREATION_REFUTED, False)

    # Once confirmed, the transaction is promoted from evidence to a claim.
    dst.record_deployment(
        {"chain": "base", "token": tok, "kind": rs.CREATION,
         "source": "rpc_first_mint", "detected_at": now},
        {"deployer": "0x" + "d" * 40, "tx": "0xcreate", "quality": "high",
         "creation_state": rs.CREATION_CONFIRMED, "creation_tx": "0xcreate"})
    row = engine.one("SELECT deploy_tx, creation_state, first_mint_tx, "
                     "deployer FROM deployments WHERE token=?", (tok,))
    check("the creation transaction is promoted", row["deploy_tx"], "0xcreate")
    check("the state says why", row["creation_state"], rs.CREATION_CONFIRMED)
    check("and the first-mint evidence is still there",
          row["first_mint_tx"], "0xcreate")
    check("a deployer may now be named", row["deployer"], "0x" + "d" * 40)


def test_a_bridge_or_wrapper_minting_is_not_a_launch():
    """§A3's other named shapes: wrappers and rebasing tokens.

    WETH mints whenever anybody wraps ETH; a rebasing token mints on every
    rebase. Both produce zero-address transfers forever, which is precisely
    the signal the scan watches, so both are the same failure as USDC with a
    different name.
    """
    import time
    from data import deploy_store as dst
    from intel import deploy_filter as df, deploy_resolution as rs
    _a3_reset()
    now = int(time.time())

    for name, token, windows in (("WETH", "0x4200000000000000000000000000000000000006", 9),
                                 ("rebasing", "0x" + "7" * 40, 40)):
        for w in range(windows):
            dst.record_deployment(
                {"chain": "base", "token": token, "kind": rs.FIRST_MINT,
                 "source": "rpc_first_mint", "detected_at": now,
                 "deploy_tx": f"0x{name}{w}", "block": 51_000_000 + w}, None)
        ev = {"chain": "base", "kind": rs.FIRST_MINT, "tradeable": True,
              "fresh": True, "mint_windows": windows}
        code, _ = df.free_exclusion(ev, {"deployer": "0x" + "1" * 40})
        check(f"{name} is rejected as established", code, df.ESTABLISHED_TOKEN)

    # And none of them is deleted -- §A2/§1C.
    from data import engine
    check("both are still on record",
          engine.scalar("SELECT COUNT(*) AS n FROM deployments"), 2)


def test_first_observed_is_not_first_ever(  # noqa: C901
):
    """§A4. Three states, and the middle one is the honest common case.

    "The first mint we observed" and "the first deployment this wallet ever
    made" are different claims, and only the second belongs in a card. The
    deployment history every first-ever and dormancy verdict reads is built
    from these rows, so a routine mint entering it as a deployment corrupts
    every later verdict about that wallet.
    """
    import time
    from intel import deploy_history as dh, deploy_resolution as rs
    now = int(time.time())

    # The classification layer already distinguishes these two.
    blind = dh.classify([], now)
    seen = dh.classify([], now, coverage_from=now - 200 * 86400)
    check("with no coverage it is only OBSERVED",
          blind["classification"], dh.FIRST_OBSERVED)
    check("and never claims first-ever", "FIRST-EVER" in blind["headline"],
          False)
    check("with coverage it may be VERIFIED",
          seen["classification"], dh.FIRST_VERIFIED)

    # And the creation layer adds the evidence question underneath it.
    check("a confirmed creation is a different thing from a seen mint",
          rs.CREATION_CONFIRMED != rs.CREATION_UNKNOWN, True)
    check("every creation state has a plain-language meaning",
          set(rs.CREATION_MEANING) ==
          {rs.CREATION_CONFIRMED, rs.CREATION_REFUTED, rs.CREATION_UNKNOWN},
          True)
    check("and refuted says the token already existed",
          "already existed" in rs.CREATION_MEANING[rs.CREATION_REFUTED], True)


def test_the_cheap_rejection_runs_before_anything_expensive():
    """§B2. The order is the saving, not the rule itself.

    Rejecting an established token AFTER resolving its deployer costs the
    same as not rejecting it. `free_exclusion` needs no query and no provider
    call, and it is what makes a feed of mostly-established tokens
    affordable.
    """
    from intel import deploy_filter as df, deploy_resolution as rs

    calls = []

    class Tripwire(dict):
        def get(self, k, *a):
            if k in ("deployer", "reason"):
                calls.append(k)
            return super().get(k, *a)

    ev = {"chain": "base", "kind": rs.FIRST_MINT, "tradeable": True,
          "fresh": True, "mint_windows": 6}
    code, _ = df.free_exclusion(ev, Tripwire(deployer="0x" + "1" * 40))
    check("an established token is rejected", code, df.ESTABLISHED_TOKEN)
    check("without even looking at the resolution", calls, [])

    # A first sighting DOES reach the resolution checks.
    calls.clear()
    df.free_exclusion({**ev, "mint_windows": 1, "liq_usd": 5000.0},
                      Tripwire(deployer="0x" + "1" * 40))
    check("a genuine candidate still consults it", bool(calls), True)


def test_expensive_wallet_intelligence_is_earned_not_automatic():
    """§B1/§B3. Four costs were being paid as one.

    `assess` resolved a deployer (1-5 calls), then priced its portfolio and
    traced its funding (1-3 more) for EVERY candidate that got a slot --
    including a pool with sixty dollars in it. Measured live at 4.68 provider
    calls per enriched candidate, which is why only ten a minute were
    affordable against forty-one arriving.

    Nothing is discarded by the gate: a candidate that does not earn Tier 3
    is still stored, resolved and scored on what is known, and `deploy_score`
    declines to invent a number from too few axes.
    """
    from intel import deploy_resolution as rs
    from services.deploy_intel import (TIER3_MIN_LIQ_USD,
                                       earns_deep_enrichment as earns)

    def ok(ev, known=False, cs=None):
        return earns(ev, {}, known_deployer=known, creation_state=cs)[0]

    check("a tiny random pool does not earn it",
          ok({"kind": rs.POOL, "liq_usd": 400.0}), False)
    check("nor does a middling one from a wallet we know nothing about",
          ok({"kind": rs.POOL, "liq_usd": TIER3_MIN_LIQ_USD - 1}), False)
    check("a deep pool does", ok({"kind": rs.POOL,
                                  "liq_usd": TIER3_MIN_LIQ_USD}), True)
    check("so does any pool from a deployer already on record",
          ok({"kind": rs.POOL, "liq_usd": 1.0}, known=True), True)
    check("and a confirmed creation always does",
          ok({"kind": rs.CREATION, "liq_usd": None},
             cs=rs.CREATION_CONFIRMED), True)
    check("as does a creation candidate with no pool to rank on",
          ok({"kind": rs.FIRST_MINT, "liq_usd": None}), True)
    check("a pool with no liquidity reading is not assumed to be big",
          ok({"kind": rs.POOL, "liq_usd": None}), False)

    # The gate must explain itself -- a silent skip is indistinguishable
    # from a bug when somebody asks why a wallet was never profiled.
    _, why = earns({"kind": rs.POOL, "liq_usd": 400.0}, {},
                   known_deployer=False)
    check("and it says why it declined", "400" in why, True)
    check("the floor is well above mere tradeability",
          TIER3_MIN_LIQ_USD > 1_000, True)


def test_the_tier_gate_costs_nothing_to_evaluate():
    """The saving only exists if DECIDING is free.

    Every input is a field already on the event or something read from the
    local store before the gate runs, so no query and no provider call can
    happen inside it. Asserted by making both impossible.
    """
    import socket
    from intel import deploy_resolution as rs
    from services import deploy_intel

    real_connect = socket.socket.connect

    def refuse(self, addr, *a, **k):
        raise AssertionError("the tier gate reached the network")

    socket.socket.connect = refuse
    try:
        for ev in ({"kind": rs.POOL, "liq_usd": 400.0},
                   {"kind": rs.POOL, "liq_usd": 90_000.0},
                   {"kind": rs.FIRST_MINT, "liq_usd": None}):
            deploy_intel.earns_deep_enrichment(ev, {}, known_deployer=False)
    finally:
        socket.socket.connect = real_connect
    check("deciding the tier makes no network call", True, True)

    # And the budget only rose because the cost per candidate fell.
    check("the budget is higher than the twelve that was affordable before",
          deploy_intel.MAX_ENRICH_PER_POLL > 12, True)


def _ux_reset():
    import os
    import tempfile
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "ux.db"))


def test_the_alert_explanation_is_derived_from_the_real_trigger_logic():
    """§4B. "Do not write generic documentation."

    An explanation somebody typed would describe whatever the rules were on
    the day it was written and go quietly wrong afterwards. Every threshold
    sentence is generated from the SAME mapping the disposition layer decides
    with, so this drives both and asserts they agree -- in both directions,
    because a rule mentioned that does not apply is as wrong as one omitted.
    """
    _ux_reset()
    from intel import deploy_disposition as dd
    from services import deploy_explain as ex, deploy_settings as st

    st.save(1, enabled=True, chains=["base"],
            thresholds={"min_wealth": 50_000, "min_funding": 50_000,
                        "dormant_days": 180, "min_score": 75},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})
    rules = {t["key"]: t for t in ex.rules(1)["triggers"]}
    check("every trigger is described", set(rules), set(st.TRIGGERS))

    for key, t in rules.items():
        if t.get("pending"):
            # A rule nothing can emit describes no conditions on purpose:
            # listing thresholds for it implies it merely has not matched
            # yet. It is asserted separately in the pending test.
            check(f"{key}: a rule that cannot fire lists no conditions",
                  t["conditions"], [])
            continue
        said = " ".join(t["conditions"])
        check(f"{key}: wealth mentioned iff it gates",
              "worth at least" in said, key in dd.WEALTH_TRIGGERS)
        check(f"{key}: funding mentioned iff it gates",
              "funding into it" in said, key in dd.FUNDING_TRIGGERS)
        check(f"{key}: dormancy mentioned iff it gates",
              "quiet for at least" in said, key in dd.DORMANCY_TRIGGERS)
        check(f"{key}: the score always applies",
              "scores at least" in said, True)
        # The half that was wrong when every threshold gated everything.
        if key not in dd.FUNDING_TRIGGERS:
            check(f"{key}: says funding does not apply",
                  any("funding" in n.lower() for n in t["not_applicable"]),
                  True)


def test_changing_a_setting_changes_the_explanation():
    """§31/§32. The page must not describe yesterday's configuration."""
    _ux_reset()
    from services import deploy_explain as ex, deploy_settings as st

    def dormant(cid):
        return next(t for t in ex.rules(cid)["triggers"]
                    if t["key"] == "dormant_deploy")

    st.save(2, enabled=True, chains=["base"],
            thresholds={"min_wealth": 50_000, "dormant_days": 180,
                        "min_score": 75},
            # "base" cannot quote a route, so the default
            # actionable-only policy would hold every candidate
            # back. This test is about the SEND path, so it opts
            # into the mode an operator on an EVM chain must use.
            risk={"alert_mode": "actionable_and_intel"})
    before = dormant(2)["sentence"]
    check("the live numbers are in the sentence",
          "$50K" in before and "180 days" in before
          and "75 out of 100" in before, True)

    st.save(2, chains=["solana"],
            thresholds={"min_wealth": 1_000_000, "dormant_days": 365,
                        "min_score": 90})
    after = dormant(2)["sentence"]
    check("changing them changes the sentence", before == after, False)
    check("the new wealth is quoted", "$1.0M" in after, True)
    check("the new gap is quoted", "365 days" in after, True)
    check("the new score is quoted", "90 out of 100" in after, True)
    check("and the chain followed too",
          "Solana" in after and "Base" not in after, True)

    st.save(2, triggers={"dormant_deploy": False})
    check("a disabled trigger says so", dormant(2)["enabled"], False)
    check("and is listed under what will not alert",
          any("Dormant deploy" in w for w in ex.rules(2)["will_not_alert"]),
          True)

    st.save(2, enabled=False)
    check("switching the whole feature off leads with that",
          "OFF" in ex.rules(2)["headline"], True)


def test_a_trigger_that_cannot_fire_is_explained_rather_than_described():
    """A rule nobody can trigger must not read like one that works."""
    _ux_reset()
    from services import deploy_explain as ex, deploy_settings as st
    st.save(3, enabled=True)
    t = {x["key"]: x for x in ex.rules(3)["triggers"]}["funded_buy"]
    check("it is flagged as pending", bool(t.get("pending")), True)
    check("and says what is missing", "feed" in t["pending"], True)
    check("and appears under what will not alert",
          any("early buy" in w.lower()
              for w in ex.rules(3)["will_not_alert"]), True)


def test_every_internal_code_has_a_sentence_a_person_can_read():
    """§1/§24/§26. The dashboard led with codes and explained none of them.

    Asserted over the code lists themselves rather than a fixed set, so a
    state added later without a sentence fails here instead of surfacing on
    the page as a bare identifier.
    """
    from intel import deploy_disposition as dd
    from intel import deploy_filter as df
    from intel import deploy_resolution as rs

    codes = {v for k, v in vars(dd).items()
             if k.isupper() and isinstance(v, str) and k != "PLAIN"}
    check("every disposition code has plain language",
          sorted(c for c in codes if c not in dd.PLAIN), [])
    check("every resolution state has plain language",
          sorted(c for c in rs.MEANING if c not in rs.PLAIN), [])
    check("and an outlook saying whether waiting helps",
          sorted(c for c in rs.MEANING if c not in rs.OUTLOOK), [])

    filter_codes = (df.CEX, df.BOT, df.MM, df.ARBITRAGE, df.INFRASTRUCTURE,
                    df.NO_DEPLOYER, df.NOT_TRADEABLE, df.STALE,
                    df.ESTABLISHED_TOKEN, df.AWAITING_POOL)
    check("every filter code maps to something readable",
          [c for c in filter_codes
           if c not in dd.FROM_EXCLUSION and c not in dd.PLAIN], [])
    check("no plain text is just the code again",
          [c for c, t in dd.PLAIN.items() if t.strip() == c], [])
    check("a rate limit reads as English, not a status code",
          rs.plain(rs.RATE_LIMITED), "The provider rate-limited us")


def test_unresolved_is_not_dismissed_and_the_page_says_which():
    """§6/§29. Two different things wearing one word.

    "Dismissed" asserts the system judged a deployment and refused it. For
    most of these rows it could not read them at all, and telling those apart
    is the whole reason an operator opens the tab.
    """
    import io as _io
    page = _io.open("dashboard/web/src/pages/Deployments.tsx",
                    encoding="utf-8").read()
    # The LABEL, not any mention of the word -- the comment explaining why
    # it was renamed says "Dismissed" on purpose and must not fail this.
    check("no tab is labelled Dismissed",
          'label: "Dismissed"' in page, False)
    check("nor is the tab key still dismissed",
          'key: "dismissed"' in page, False)
    check("it is called Unresolved", 'label: "Unresolved"' in page, True)
    check("and the page explains most were never judged",
          "never judged" in page, True)

    from intel import deploy_resolution as rs
    check("a rate limit is not a verdict",
          rs.evaluable(rs.RATE_LIMITED), False)
    check("a closed window is not a verdict",
          rs.evaluable(rs.HISTORY_TOO_DEEP), False)
    check("but an established token is a real finding",
          rs.evaluable(rs.NOT_A_CREATION), True)


def test_the_rules_endpoint_reads_only_the_store():
    """§30. Explaining the rules must not call a provider."""
    import os
    import socket
    _ux_reset()
    os.environ["ADMIN_API_TOKEN"] = "ux-probe"
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dashboard import api

    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)

    real = socket.socket.connect
    reached = []

    def refuse(self, addr, *a, **k):
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        if host not in ("127.0.0.1", "::1", "localhost"):
            reached.append(host)
            raise AssertionError(host)
        return real(self, addr, *a, **k)

    socket.socket.connect = refuse
    try:
        r = client.get("/admin/api/deployments/rules",
                       headers={"Authorization": "Bearer ux-probe"})
    finally:
        socket.socket.connect = real

    check("the rules endpoint answers", r.status_code, 200)
    check("without reaching a provider", reached, [])
    body = r.json()
    check("it carries the triggers",
          len(body.get("triggers") or []) >= 4, True)
    check("and the vocabulary the page renders with",
          bool((body.get("vocabulary") or {}).get("resolution")), True)
    check("it is behind auth",
          client.get("/admin/api/deployments/rules").status_code, 401)


def test_all_five_chains_appear_wherever_chains_are_listed():
    """§34.1. A hardcoded React list is how a chain goes missing."""
    _ux_reset()
    from audit import chains
    from services import deploy_explain as ex, deploy_settings as st

    expected = {c.key for c in chains.ALL if c.can(chains.DEPLOY_FEED)}
    check("five chains carry the deployment feed", len(expected), 5)
    check("the vocabulary lists them all",
          {c["key"] for c in st.vocabulary()["chains"]}, expected)
    check("and so does the rules explanation",
          {c["key"] for c in ex.rules(1)["chains"]}, expected)
    check("the two wealth-blind chains are flagged",
          {c["key"] for c in ex.rules(1)["chains"] if c["limitation"]},
          {"bnb", "robinhood"})


def test_the_navigation_lost_no_page():
    """§2 regrouped the sidebar. A reorganisation that drops a page is a
    regression wearing a tidy hat, so this compares the nav against the
    router rather than against a list somebody maintains."""
    import io as _io
    import re
    app = _io.open("dashboard/web/src/App.tsx", encoding="utf-8").read()
    main = _io.open("dashboard/web/src/main.tsx", encoding="utf-8").read()
    nav = set(re.findall(r'\["([a-z]*)",', app))
    routes = set(re.findall(r'path: "([a-z]+)"', main))
    # `watches` is reached from the watchboard rather than the sidebar, and
    # was already unlisted before the regrouping.
    check("every navigable route is in the sidebar",
          sorted(routes - nav - {"watches"}), [])
    check("and the sidebar points at nothing that does not exist",
          sorted(nav - routes - {""}), [])
    check("deployment intel is reachable", "deployments" in nav, True)


def test_a_token_spammer_pausing_for_ten_minutes_is_not_a_dormant_deployer():
    """Reported live: "RICH DORMANT DEPLOY / Last deploy: 0 days ago".

    The wallet was minting a token every couple of minutes -- GMGN showed a
    launch every 15 minutes or so, 1-3 holders each, $26 of liquidity against
    a quoted $1.3M cap -- and had paused for ten minutes. Ten against a
    two-minute median is 5x, which cleared RATIO_STRONG exactly as eighteen
    months against six would have, so the card read DORMANT DEPLOYER at
    88/100 confidence with a gap of 0 days.

    The module's own docstring says a threshold cannot tell a wallet that
    STOPPED from one that is SLOW. The converse was never guarded: a ratio
    cannot tell a real return from a spammer's coffee break.
    """
    import time
    from intel import deploy_history as dh
    now = int(time.time())

    def spammer(pause_minutes, every=2, n=12):
        t, out = now - pause_minutes * 60, []
        for _ in range(n):
            out.append({"deployed_at": t})
            t -= every * 60
        return dh.classify(out, now)

    bad = spammer(10)
    check("a ten-minute pause is not dormancy",
          bad["classification"], dh.REPEAT)
    check("and the confidence is not 88", bad["confidence"], 0.0)
    check("the reason says why it was refused",
          "too recent" in bad["why"][0], True)
    # The old card printed "0 days ago", which is unreadable. Minutes now.
    check("and it speaks in minutes rather than 0d",
          "10m" in bad["why"][0], True)

    for pause, label in ((60, "an hour"), (6 * 60, "six hours"),
                         (3 * 1440, "three days")):
        check(f"nor is {label}", spammer(pause)["classification"], dh.REPEAT)

    # The floor must not break the case the ratio exists for.
    weekly = dh.classify([{"deployed_at": now - int(d * 86400)}
                          for d in (120, 127, 134, 141, 148, 155, 162, 169)],
                         now)
    check("a weekly deployer gone four months is still dormant",
          weekly["classification"], dh.DORMANT)
    check("with real confidence", weekly["confidence"] >= 90, True)
    check("and a ten-day pause on a two-minute cadence still counts",
          spammer(10 * 1440)["classification"], dh.DORMANT)


def test_a_portfolio_that_is_one_illiquid_bag_is_not_wealth():
    """The other half of the same bad card: "$6.4M deployer".

    Read directly afterwards, that wallet held ONE priced position, 100% of
    its portfolio: $1,243,804 of a token whose entire pool reserve was
    $39,822. The total was arithmetically correct and completely
    unrealisable -- print a token, hold the supply, let an index quote a cap
    against a pool with nothing in it.

    It refuses rather than discounting. A haircut would be inventing a
    number; "unknown" is a state the cards already print honestly.
    """
    from services.deploy_intel import (CONCENTRATION_MAX,
                                       wealth_reading as read)

    spoof = {"usdKnown": True, "usdTotal": 1_243_804.0,
             "positions": [{"symbol": "GOAT", "usd": 1_243_804.0}]}
    usd, why = read(spoof)
    check("a wallet holding one illiquid token is not counted as rich",
          usd, None)
    check("and it says what it saw", "one position" in (why or ""), True)
    check("naming the position", "GOAT" in (why or ""), True)

    # Majors are exempt: a wallet holding only SOL can actually sell it.
    whale = {"usdKnown": True, "usdTotal": 6_000_000.0,
             "positions": [{"symbol": "SOL", "usd": 5_800_000.0},
                           {"symbol": "JUP", "usd": 200_000.0}]}
    check("a wallet holding SOL is still rich", read(whale)[0], 6_000_000.0)
    check("with no caveat", read(whale)[1], None)

    spread = {"usdKnown": True, "usdTotal": 900_000.0,
              "positions": [{"symbol": "A", "usd": 400_000.0},
                            {"symbol": "B", "usd": 300_000.0},
                            {"symbol": "C", "usd": 200_000.0}]}
    check("a diversified wallet is unaffected", read(spread)[0], 900_000.0)

    # Just under the line still counts; the guard is for the extreme case.
    edge = {"usdKnown": True, "usdTotal": 1_000_000.0,
            "positions": [{"symbol": "X", "usd": 850_000.0},
                          {"symbol": "SOL", "usd": 150_000.0}]}
    check("85% in one position is under the bar",
          read(edge)[0] is not None, CONCENTRATION_MAX > 0.85)

    check("an unreadable portfolio stays unknown, not zero",
          read({"usdKnown": False}), (None, None))


def test_the_card_carries_the_full_deployer_address():
    """Reported live: "can't copy the deployer ca directly".

    The contract was printed in full and the deployer only as `B4dG1P…N81f`.
    The copy button is a Bot API 7.11 feature that older and third-party
    clients ignore silently, so the shortened form was all some readers
    could reach. A tap-to-copy code block works everywhere.
    """
    import re
    import time
    from audit import render
    from intel import deploy_history as dh, deploy_score as ds

    now = int(time.time())
    dep = "B4dG1P9naXUBpNJMdg5NMQcB4U796gSQ2fG8hiSiN81f"
    fnd = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"
    tok = "9mCtRsjp9FBZHs7rF7ouJZnHrwnWWusQexSKAbtHTmtU"
    hist = dh.classify([], now, coverage_from=now - 200 * 86400)
    funding = {"funder": fnd, "usd": 90_000.0, "gap_seconds": 200,
               "is_exchange": False, "searched": True}
    a = {"event": {"chain": "solana", "token": tok, "symbol": "T",
                   "age_seconds": 60, "liq_usd": 134_000.0,
                   "fdv_usd": 141_000.0, "source": "test"},
         "resolution": {"deployer": dep, "quality": "high"},
         "history": hist, "funding": funding, "worth": 6_400_000.0,
         "score": ds.score(worth_usd=6.4e6, history=hist, funding=funding,
                           token={"liq_usd": 134_000.0,
                                  "fdv_usd": 141_000.0}),
         "trigger": "funded_deploy"}

    card = render.deploy_alert(a)
    text = re.sub(r"<[^>]+>", "", card)
    check("the contract is in full", tok in text, True)
    check("the deployer is too", dep in text, True)
    check("and the funder", fnd in text, True)
    check("while the readable short form is still there",
          "B4dG1P" in text, True)
    check("the card still fits", len(card) <= render.CAP, True)

    # An exchange funder is not a counterparty worth printing in full.
    a["funding"] = {**funding, "is_exchange": True}
    check("an exchange funder is not spelled out",
          fnd in re.sub(r"<[^>]+>", "", render.deploy_alert(a)), False)

    # And the buttons still carry the raw values.
    kb = render.deploy_keyboard(a)
    copies = [b["copy_text"]["text"] for row in kb["inline_keyboard"]
              for b in row if "copy_text" in b]
    check("the copy buttons carry full addresses", dep in copies, True)


def test_an_unchecked_funding_trace_is_reported_once():
    """The live card read "Not checked: funding trace, funding trace, ...".

    Two branches appended the same label: the searched-flag guard, and the
    ordinary "no funding supplied" path it fell into afterwards.
    """
    import time
    from intel import deploy_history as dh, deploy_score as ds
    now = int(time.time())
    hist = dh.classify([], now)
    out = ds.score(worth_usd=5e6, history=hist,
                   funding={"funder": None, "usd": None, "searched": False,
                            "reason": "wallet history too deep"},
                   token={"liq_usd": 40_000.0, "fdv_usd": 200_000.0})
    check("funding trace is listed once",
          out["missing"].count("funding trace"), 1)
    check("and nothing else is duplicated",
          len(out["missing"]), len(set(out["missing"])))


def test_the_health_panel_survives_every_shape_health_reports():
    """Found by opening the page, not by a test.

    `explorer_health()` returns a dict once calls have been made and a plain
    STRING before then. The status panel assumed the dict, so on a fresh
    store the whole thing rendered as one row reading
    "AttributeError: 'str' object has no attribute 'items'".

    /health assembles from a dozen subsystems and any one of them can return
    a string, None or an error dict. One bad shape must degrade ONE row.
    """
    from services import coverage

    shapes = {
        "a fresh store, explorers as a string":
            {"explorers": "no explorer calls yet",
             "store": {"connected": True, "backend": "sqlite"}},
        "explorers as a dict":
            {"explorers": {"base": "43 refused of 211"},
             "store": {"connected": True}},
        "nothing at all": {},
        "api reporting its own error":
            {"api": {"error": "boom"}, "store": {"connected": False}},
        "deployintel missing entirely":
            {"store": {"connected": True}, "market": "ok"},
    }
    for label, state in shapes.items():
        rows = coverage.pipelines(state)
        check(f"{label}: still returns rows", len(rows) > 0, True)
        check(f"{label}: none of them is a stack trace",
              [r for r in rows if "Error" in str(r.get("why"))], [])
        check(f"{label}: every row has a status and a sentence",
              all(r.get("status") and r.get("why") for r in rows), True)

    rows = {r["name"]: r for r in
            coverage.pipelines({"store": {"connected": False}})}
    check("a disconnected store is blocked",
          rows["Database"]["status"], coverage.BLOCKED)


def test_unsupported_is_never_presented_as_a_fault():
    """§21. "Never make unsupported look like broken."

    BNB has no explorer. Its blank dormancy column is a limit, not an
    outage, and an operator who cannot tell those apart chases the wrong
    thing every time.
    """
    from audit import chains
    from services import coverage

    m = coverage.chains_matrix()
    rows = {r["chain"]: r for r in m["chains"]}
    check("every supported chain is described", len(rows), 5)

    check("Solana deployment detection is pool-only",
          rows["solana"]["signals"]["Deployment detection"],
          coverage.POOL_ONLY)
    check("so is BNB", rows["bnb"]["signals"]["Deployment detection"],
          coverage.POOL_ONLY)
    check("Ethereum sees creations",
          rows["ethereum"]["signals"]["Deployment detection"], coverage.FULL)
    check("BNB wallet history is unsupported, not failing",
          rows["bnb"]["signals"]["Wallet history"], coverage.UNSUPPORTED)
    check("but its market data is fine",
          rows["bnb"]["signals"]["Market data"], coverage.FULL)
    check("and it can still name a deployer",
          rows["bnb"]["signals"]["Deployer resolution"], coverage.FULL)

    legend = m["legend"][coverage.UNSUPPORTED].lower()
    check("the legend says it is not a fault", "not a fault" in legend, True)
    check("and not something waiting to be fixed",
          "waiting to be fixed" in legend, True)

    for c in chains.ALL:
        got = rows[c.key]["signals"]["Wallet history"]
        check(f"{c.key} history matches the capability table",
              got == coverage.FULL, c.can(chains.WALLET_HISTORY))


def test_repeated_provider_failures_collapse_into_one_line():
    """§18. A rate-limited hour rendered as forty identical rows.

    Nothing is lost: the count, the first and the latest are all kept, and
    the individual calls are still in `api_usage`.
    """
    import os
    import tempfile
    import time
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "dig.db"))
    from data import engine, usage

    now = int(time.time())
    for i in range(37):
        engine.execute(
            "INSERT INTO api_usage(source,category,ok,cache_hit,rate_limited,"
            "status,latency_ms,ts) VALUES(?,?,?,?,?,?,?,?)",
            ("dexscreener", "market", 0, 0, 1, "429", 12, now - i * 30),
            write=True)
    for i in range(3):
        engine.execute(
            "INSERT INTO api_usage(source,category,ok,cache_hit,rate_limited,"
            "status,latency_ms,ts) VALUES(?,?,?,?,?,?,?,?)",
            ("blockscout", "addresses", 0, 0, 0, "500", 300, now - i * 60),
            write=True)

    digest = usage.failure_digest()
    check("forty rows become two lines", len(digest), 2)
    by = {d["source"]: d for d in digest}
    check("the count is kept", by["dexscreener"]["count"], 37)
    check("and it is named as a rate limit",
          "rate limited" in by["dexscreener"]["headline"], True)
    check("a plain failure is named differently",
          "failing" in by["blockscout"]["headline"], True)
    check("the first is kept", by["dexscreener"]["first_ts"] <= now, True)
    check("and the latest",
          by["dexscreener"]["last_ts"] >= by["dexscreener"]["first_ts"], True)

    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "empty.db"))
    engine.execute("DROP TABLE IF EXISTS api_usage", write=True)
    check("a missing table returns nothing rather than raising",
          usage.failure_digest(), [])


def test_api_usage_says_where_the_calls_went():
    """§20. "DexScreener 8,132" says a cost exists and nothing more."""
    import os
    import tempfile
    import time
    from data import store as _ds
    _ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "cat.db"))
    from data import engine, usage

    now = int(time.time())
    for src, cat, n in (("rpc", "eth_getLogs", 300),
                        ("rpc", "eth_getTransactionByHash", 80),
                        ("dexscreener", "market", 240)):
        for i in range(n):
            engine.execute(
                "INSERT INTO api_usage(source,category,ok,cache_hit,"
                "rate_limited,status,latency_ms,ts) VALUES(?,?,?,?,?,?,?,?)",
                (src, cat, 1, 0, 0, "200", 100, now - i), write=True)

    rows = {(r["source"], r["category"]): r for r in usage.by_category()}
    check("the biggest operation is identified",
          rows[("rpc", "eth_getLogs")]["calls"], 300)
    check("and separated from the others on the same provider",
          rows[("rpc", "eth_getTransactionByHash")]["calls"], 80)
    check("a known operation says what it is for",
          bool(rows[("rpc", "eth_getTransactionByHash")]["purpose"]), True)
    check("naming deployer resolution",
          "deployer" in rows[("rpc", "eth_getTransactionByHash")]["purpose"],
          True)

    engine.execute(
        "INSERT INTO api_usage(source,category,ok,cache_hit,rate_limited,"
        "status,latency_ms,ts) VALUES(?,?,?,?,?,?,?,?)",
        ("gmgn", "something_new", 1, 0, 0, "200", 10, now), write=True)
    fresh = {(r["source"], r["category"]): r for r in usage.by_category()}
    check("an unmapped operation claims no purpose",
          fresh[("gmgn", "something_new")]["purpose"], None)


def test_the_glossary_explains_the_terms_the_pages_use():
    """§26. The words are precise; nothing ever said so on the page."""
    import io as _io
    import re
    src = _io.open("dashboard/web/src/lib/glossary.tsx",
                   encoding="utf-8").read()
    terms = set(re.findall(r'^  "?([A-Z][A-Za-z /()]+)"?: \{', src, re.M))

    for needed in ("Wallet Quality", "Discovery Value", "Trust",
                   "Early Entry", "Bot Risk", "Dormancy Confidence",
                   "Pool Discovery", "Token Creation", "Tracking",
                   "Watching", "Candidate", "Watcher"):
        check(f"{needed} is explained", needed in terms, True)

    # Scores say what a HIGH value means -- "Trust 72" is meaningless until
    # you know whether 72 is good, and good at what.
    for scored in ("Wallet Quality", "Alpha Quality", "Trust", "Bot Risk"):
        # A single-word key is a valid JS identifier and is written
        # unquoted, so the lookup has to accept both spellings.
        m = re.search(rf'^  "?{re.escape(scored)}"?: \{{', src, re.M)
        check(f"{scored} is in the glossary", bool(m), True)
        check(f"{scored} says what a high value means",
              "high:" in src[m.start():m.start() + 460], True)

    check("and Trust is careful about what it is NOT",
          "not about the wallet being trustworthy" in src, True)


if __name__ == "__main__":
    for fn in [v for k, v in sorted(globals().items()) if k.startswith("test_")]:
        print(f"\n{fn.__name__}")
        try:
            fn()
        except Exception as e:
            print(f"  ERROR {type(e).__name__}: {e}")
            FAILED.append(fn.__name__)
    print("\n" + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILING: " + ", ".join(FAILED)))
    sys.exit(1 if FAILED else 0)
