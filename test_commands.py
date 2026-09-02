"""Command tests. Telegram calls are captured, not sent."""
import asyncio, json, os, pathlib, shutil, tempfile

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
    r = await run("/settings"); check("/settings shows knobs", "min_buy_sol" in r, r)
    r = await run("/id");       check("/id returns chat id", str(GROUP) in r, r)
    r = await run("/help");     check("/help lists commands", "/check" in r, r)

    print("\nmutation + authorisation")
    NEW = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
    r = await run(f"/add {NEW} A", uid=STRANGER)
    check("stranger cannot /add", "not authorised" in r, r)
    check("wallet not added", NEW not in store.all())

    r = await run(f"/add {NEW} A")
    check("admin can /add", "added as A-tier" in r, r)
    check("store updated", store.get(NEW) is not None)
    check("persisted to disk",
          NEW in open(pathlib.Path(TMP) / "wallets.json", encoding="utf8").read())

    r = await run(f"/add {NEW} A"); check("duplicate rejected", "already tracked" in r, r)
    r = await run("/add notanaddress"); check("bad address rejected", "usage" in r, r)

    r = await run(f"/tier {NEW} B"); check("/tier moves tier", "moved to B-tier" in r, r)
    check("tier really changed", store.get(NEW)["tier"] == "B")

    r = await run(f"/remove {NEW}"); check("/remove works", "removed" in r, r)
    check("gone from store", store.get(NEW) is None)

    print("\nsettings + mute")
    r = await run("/set min_buy_sol 2.5")
    check("/set updates value", "min_buy_sol = 2.5" in r, r)
    import config
    check("config live-updated", config.MIN_BUY_SOL == 2.5)
    store.reload(); store.load_settings()
    check("survives reload", config.MIN_BUY_SOL == 2.5)

    r = await run("/set nonsense 5"); check("unknown key rejected", "unknown setting" in r, r)
    r = await run("/set min_buy_sol abc"); check("bad value rejected", "not a valid" in r, r)

    r = await run("/mute 5"); check("/mute engages", "muted for 5" in r, r)
    check("store.muted() > 0", store.muted() > 0)
    import alerts
    check("muted blocks alerts", await alerts.send(None, "x", "m") is False)
    r = await run("/unmute"); check("/unmute resumes", "resumed" in r, r)
    check("store.muted() == 0", store.muted() == 0)

    r = await run("/mute 5", uid=STRANGER); check("stranger cannot /mute", "not authorised" in r, r)

    print("\nchat scoping")
    sent.clear()
    await commands.handle(None, msg("/status", uid=STRANGER, chat=-1))
    check("ignores unknown chat", not sent)

    print()
    if fails:
        print("FAILURES:")
        for f in fails:
            print("  -", f)
    else:
        print("ALL COMMAND TESTS PASS")
    shutil.rmtree(TMP, ignore_errors=True)


asyncio.run(main())
