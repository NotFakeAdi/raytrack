"""Command tests. Telegram calls are captured, not sent."""
import asyncio, os, pathlib, shutil, tempfile

TMP = tempfile.mkdtemp(prefix="raytrack_test_")
shutil.copy("wallets.json", pathlib.Path(TMP) / "wallets.json")
os.environ["DATA_DIR"] = TMP
os.environ["DB_PATH"] = str(pathlib.Path(TMP) / "t.db")
os.environ["TELEGRAM_CHAT_IDS"] = "-1004402212651,7138768024"
os.environ["TELEGRAM_ADMIN_IDS"] = "7138768024"
os.environ["PUBLIC_URL"] = ""          # keeps sync_webhook a no-op offline

import commands, store, db

sent: list[str] = []
markups: list = []


async def fake_reply(client, chat_id, text, reply_to=None, markup=None):
    sent.append(text)
    markups.append(markup)
    return {"ok": True}


tg_calls: list[tuple] = []


async def fake_tg(client, method, **payload):
    tg_calls.append((method, payload))
    return {"ok": True}


commands.reply = fake_reply
commands.tg = fake_tg
GROUP, ADMIN, STRANGER = -1004402212651, 7138768024, 999999


def msg(text, uid=ADMIN, chat=GROUP):
    return {"chat": {"id": chat, "type": "supergroup"}, "from": {"id": uid},
            "text": text, "message_id": 1}


async def run(text, uid=ADMIN, chat=GROUP):
    sent.clear(); markups.clear()
    await commands.handle(None, msg(text, uid, chat))
    return sent[-1] if sent else ""


async def main():
    db.init()
    fails = []

    def check(label, cond, got=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {label}")
        if not cond:
            fails.append(f"{label} -> {got[:120]}")

    a0, b0 = store.counts()
    print(f"seeded: {a0} A / {b0} B\n")

    print("read-only")
    r = await run("/status");   check("/status reports counts", f"{a0 + b0}" in r, r)
    r = await run("/list a");   check("/list a filters A-tier", "A-tier" in r, r)
    r = await run("/top");      check("/top ranks", "Most profitable" in r, r)
    check("/top shows full addresses", any(len(l) > 40 for l in r.splitlines()), r)
    r = await run("/list a 2"); check("/list paginates", "page 2/" in r, r)
    check("/list has copyable address", "<code>" in r and "…" not in r.split("<code>")[1], r)
    print()
    print("arrow pagination")
    r = await run("/list a")
    kb = markups[-1]
    check("page 1 has keyboard", bool(kb), str(kb))
    btns = kb["inline_keyboard"][0] if kb else []
    check("page 1 no back arrow", not any(b["text"] == "◀" for b in btns), str(btns))
    check("page 1 has forward arrow", any(b["text"] == "▶" for b in btns), str(btns))
    fwd = next(b for b in btns if b["text"] == "▶")
    check("callback data < 64 bytes", len(fwd["callback_data"].encode()) < 64,
          fwd["callback_data"])

    tg_calls.clear()
    await commands.handle_callback(None, {"id": "cb1", "data": fwd["callback_data"],
                                          "message": {"chat": {"id": GROUP},
                                                      "message_id": 42}})
    methods = [m for m, _ in tg_calls]
    check("callback answered", "answerCallbackQuery" in methods, str(methods))
    check("edits in place", "editMessageText" in methods, str(methods))
    edit = next(pl for m, pl in tg_calls if m == "editMessageText")
    check("edit targets same msg", edit["message_id"] == 42, str(edit.get("message_id")))
    check("edit shows page 2", "page 2/" in edit["text"], edit["text"][:80])
    ebtns = edit["reply_markup"]["inline_keyboard"][0]
    check("page 2 has both arrows",
          any(b["text"] == "◀" for b in ebtns) and any(b["text"] == "▶" for b in ebtns),
          str(ebtns))

    tg_calls.clear()
    await commands.handle_callback(None, {"id": "cb2", "data": "p|list|A|99",
                                          "message": {"chat": {"id": GROUP},
                                                      "message_id": 42}})
    edit = next(pl for m, pl in tg_calls if m == "editMessageText")
    check("overflow clamps to last", "page 3/3" in edit["text"], edit["text"][:80])
    lbtns = edit["reply_markup"]["inline_keyboard"][0]
    check("last page no forward arrow",
          not any(b["text"] == "▶" for b in lbtns), str(lbtns))

    tg_calls.clear()
    await commands.handle_callback(None, {"id": "cb3", "data": "garbage",
                                          "message": {"chat": {"id": GROUP},
                                                      "message_id": 42}})
    check("bad callback ignored safely",
          [m for m, _ in tg_calls] == ["answerCallbackQuery"], str(tg_calls))
    # .156: values first, the knob names and their meaning behind Advanced.
    r = await run("/settings"); check("/settings shows this chat's values",
                                      "SETTINGS" in r and "/set" in r, r)
    # Help is a panel of sections now, not a flat list of slash commands.
    # CARD SYSTEM v3 (owner 2026-10-10: "all these alert cards aren't
    # looking good ... design it like a pro"): line 1 is "📖 HELP".
    r = await run("/help")
    check("/help opens the help panel", r.startswith("📖 <b>HELP</b>"), r)
    # .386 retired launch tracking and .387 regrouped /help, so the four
    # jobs are these now -- and the retired one must stay gone.
    check("/help names the four jobs",
          all(w in r for w in ("Tracking", "Wallets", "Auditing", "Watching"))
          and "Deployments" not in r, r)

    # Retired commands. /id, /tier and /mute were removed from the bot; they
    # must stay silent rather than raise or reply with a half-working answer.
    for gone in ("/id", "/tier DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 B",
                 "/mute 5", "/unmute"):
        r = await run(gone)
        check(f"retired {gone.split()[0]} stays silent", r == "", r)

    print("\nmutation + authorisation")
    # add, remove and set act on the ROOM they are typed in (commands.py,
    # ADMIN_ONLY): any member of an unlocked room manages that room's list and
    # thresholds. What must hold is that a LOCKED room cannot, and that the
    # owner-only commands stay owner-only.
    NEW = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
    LOCKED = -1
    r = await run(f"/add {NEW} A", uid=STRANGER, chat=LOCKED)
    # The first message a locked room sends gets the greeting; later ones the
    # shorter lock notice. Either way it is a refusal, never the command.
    notice = lambda r: "locked" in r or "private bot" in r  # noqa: E731
    check("a locked room cannot /add", notice(r) and "added" not in r, r)
    check("wallet not added from a locked room", NEW not in store.all())

    r = await run("/newcode", uid=STRANGER)
    check("owner-only command refused to a member", "not for you" in r, r)

    # .154: /add saves a NAMED wallet in the sender's own list -- no tier,
    # no shared registry -- and a group only hears that it was saved.
    import personal
    r = await run(f"/add {NEW} Friend", uid=STRANGER)
    check("a member of an unlocked room can /add to their own list",
          "private" in r.lower() or "saved" in r.lower(), r)
    check("saved to that person's list", personal.get(GROUP, STRANGER, NEW) is not None)
    check("not to anybody else's", personal.get(GROUP, ADMIN, NEW) is None)
    check("and not to the shared registry", store.get(NEW) is None)
    check("persisted to disk",
          NEW in open(pathlib.Path(TMP) / "personal_wallets.json", encoding="utf8").read())

    r = await run(f"/add {NEW} Friend", uid=STRANGER)
    check("adding it again keeps one entry",
          len(personal.listing(GROUP, STRANGER)) == 1)
    r = await run("/add notanaddress"); check("bad address rejected", "usage" in r.lower(), r)

    r = await run(f"/remove {NEW}", uid=STRANGER)
    check("/remove takes it off the sender's own list", "Removed" in r, r)
    r = await run("/remove DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPBnot")
    check("/remove of an address nobody tracks does not claim success",
          "Removed" not in r, r)

    print("\nsettings")
    import config
    before = config.MIN_BUY_SOL
    r = await run("/set min_buy_sol 2.5")
    check("/set updates this room's value", "is now <b>2.5</b> here" in r, r)
    check("and does not rewrite the global default", config.MIN_BUY_SOL == before,
          str(config.MIN_BUY_SOL))
    r = await run("/settings")
    check("/settings shows this chat's thresholds", "this chat" in r, r)

    r = await run("/set nonsense 5"); check("unknown key rejected", "unknown setting" in r, r)
    r = await run("/set min_buy_sol abc"); check("bad value rejected", "not a valid" in r, r)

    print("\nchat scoping")
    r = await run("/status", uid=STRANGER, chat=LOCKED)
    check("a locked room gets a lock notice, not the command",
          notice(r) and f"{a0 + b0}" not in r, r)
    r = await run("/set min_buy_sol 9", uid=STRANGER, chat=LOCKED)
    check("and cannot change settings", notice(r) and "is now" not in r, r)

    # Buttons outlive access: a list button pressed in a locked room (an old
    # message, or data sent by a custom client) is acknowledged and nothing
    # else -- it must not page through the tracked wallets there.
    tg_calls.clear(); sent.clear()
    await commands.handle_callback(None, {
        "id": "cbL", "data": "p|list|A|1",
        "from": {"id": STRANGER},
        "message": {"chat": {"id": LOCKED}, "message_id": 7}})
    check("a callback in a locked room only acknowledges the press",
          [m for m, _ in tg_calls] == ["answerCallbackQuery"] and not sent,
          str(tg_calls))
    tg_calls.clear()
    await commands.handle_callback(None, {
        "id": "cbO", "data": "p|list|A|1",
        "from": {"id": ADMIN},
        "message": {"chat": {"id": LOCKED}, "message_id": 7}})
    check("the owner's press is not blocked by the room's lock",
          "editMessageText" in [m for m, _ in tg_calls], str(tg_calls))

    print()
    print("bulk scan (owner, 2026-10-17)")
    X = commands.extract_all_token_addresses
    SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
    PUMP = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
    EVM = "0xf280B16EF293D8e534e370794ef26bF312694126"
    check("newlines, commas and spaces", X(f"{SOL}\n{PUMP}, {EVM}") == [SOL, PUMP, EVM])
    check("inside DexScreener / pump.fun / explorer URLs",
          X(f"https://dexscreener.com/solana/{SOL}?x=1 https://pump.fun/coin/{PUMP} "
            f"https://basescan.org/token/{EVM}") == [SOL, PUMP, EVM])
    check("deduplicated in paste order (EVM case-folded)",
          X(f"{EVM} {SOL} {EVM.lower()} {SOL}") == [EVM, SOL])
    check("one address in, one out", X(SOL) == [SOL])
    check("no address, none", X("gm frens, what is up") == [])
    bulk_calls = []

    async def fake_bulk(client, chat, uid, mid, addrs, mode, who):
        bulk_calls.append((list(addrs), mode, who))
    real_bulk = commands._bulk_scan_start
    commands._bulk_scan_start = fake_bulk
    try:
        await run(f"{SOL}\n{PUMP}")
        await asyncio.sleep(0)
        check("an admin pasting two contracts queues ONE bulk scan, mode both",
              bulk_calls[-1:] == [([SOL, PUMP], "both", "7138768024")], str(bulk_calls))
        n = len(bulk_calls)
        await run(f"/scan {SOL} {EVM} notable")
        await asyncio.sleep(0)
        check("/scan with two contracts is a bulk scan in the mode asked",
              len(bulk_calls) == n + 1 and bulk_calls[-1][:2] == ([SOL, EVM], "notable"),
              str(bulk_calls))
        r = await run(f"/scan {SOL} {PUMP}", uid=STRANGER)
        await asyncio.sleep(0)
        check("a non-admin's multi-contract /scan is refused, nothing queued",
              "for the bot's admins" in r and len(bulk_calls) == n + 1, r)
    finally:
        commands._bulk_scan_start = real_bulk

    print()
    if fails:
        print("FAILURES:")
        for f in fails:
            print("  -", f)
    else:
        print("ALL COMMAND TESTS PASS")
    shutil.rmtree(TMP, ignore_errors=True)
    return len(fails)


# The exit status is the verdict. This script used to print FAILURES and exit
# 0, so a runner reading exit codes counted a failing suite as a passing one.
raise SystemExit(1 if asyncio.run(main()) else 0)
