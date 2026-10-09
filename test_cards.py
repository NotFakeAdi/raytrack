"""Card rendering and follow-up lifecycle. Nothing is sent to Telegram."""
import os, pathlib, re, shutil, tempfile, time, asyncio

TMP = tempfile.mkdtemp(prefix="raytrack_cards_")
shutil.copy("wallets.json", pathlib.Path(TMP) / "wallets.json")
os.environ["DATA_DIR"] = TMP
os.environ["DB_PATH"] = str(pathlib.Path(TMP) / "c.db")
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_IDS", "WEBHOOK_AUTH"):
    os.environ[k] = ""

import alerts, db, store

MINT = "8R5eqpK7rQofoLnmHNsnBBADDgcGhBNCnr1Ducf2pump"
TOK = {"mint": MINT, "symbol": "OSAMA", "name": "osama",
       "price_usd": 0.0000617, "mcap": 61710, "supply": 1_000_000_000,
       "decimals": 6}
SOLPX = 100.0
plain = lambda h: re.sub(r"</?(b|code|i)>", "", h)

fails = []


def check(label, cond, got=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {label}")
    if not cond:
        fails.append(f"{label} -> {got[:160]}")


async def main():
    db.init()
    W = store.all()
    A = [a for a, w in W.items() if w["tier"] == "A"][0]
    now = int(time.time())

    print("buy card")
    db.record("s1", A, MINT, "buy", 1.64, now - 600, 16_011_230.0, "PUMP_AMM")
    pos = db.position(A, MINT)
    card = alerts.buy_card(A, TOK, 1.64, 163.0, 16_011_230.0, "PumpSwap",
                           pos, 15_270_000.0, now - 780, SOLPX)
    print(plain(card))
    check("venue shown", "PumpSwap" in card, card)
    check("token qty shown", "16.01M" in card, card)
    check("full address copyable", f"<code>{A}</code>" in card, card)
    check("mint copyable", f"<code>{MINT}</code>" in card, card)
    check("holdings shown", "15.27M" in card, card)
    check("supply share shown", "% of supply" in card, card)
    # CARD STYLE v2: "first seen" left the card (the bot's own first
    # sighting of a mint, which read as the token's age); links close it.
    check("links close the card", ">Chart</a>" in card.splitlines()[-1], card)

    print()
    print("sell card")
    db.record("s2", A, MINT, "sell", 3.10, now - 60, 16_011_230.0, "PUMP_AMM")
    pos = db.position(A, MINT)
    # The sell reads RayTrack's LEDGER of the position (before and after the
    # leg), not the legacy event log, which forgot buys after a week and
    # costed USDC buys at zero.
    import trackprefs
    change = trackprefs.position_change(
        "sell", qty=16_011_230.0, usd=310.0, held=0.0,
        before={"qty": 16_011_230.0, "cost_usd": 163.0, "realised_usd": 0.0},
        after={"qty": 0.0, "cost_usd": 0.0, "realised_usd": 147.0,
               "closed_ts": now})
    card = alerts.sell_card(A, TOK, 3.10, 310.0, 16_011_230.0, "PumpSwap",
                            pos, 0.0, now - 780, SOLPX, change=change)
    print(plain(card))
    check("the whole bag sold is a full exit", "FULL EXIT" in card
          and "Sold" in card, card)
    check("pnl computed from the ledger", "realised <b>+$147</b>" in card,
          card)
    check("with its multiple on cost", "(1.9x)" in card, card)

    print()
    print("sell with no observed buy")
    db.record("s3", A, "OTHERMINT", "sell", 2.0, now, 500.0, "JUPITER")
    pos2 = db.position(A, "OTHERMINT")
    card = alerts.sell_card(A, {**TOK, "mint": "OTHERMINT"}, 2.0, 200.0, 500.0,
                            "Jupiter", pos2, 0.0, None, SOLPX)
    check("no false pnl claimed", "opened before tracking" in card, card)

    print()
    print("follow-up lifecycle")
    db.schedule_followup(MINT, -100, 42, "buy", "OSAMA", A,
                         0.0000617, 61710, 1.64, 60)
    check("nothing due yet", db.due_followups() == [], str(db.due_followups()))
    check("counted as pending", db.pending_followups() == 1)

    with db.conn() as c:                       # fast-forward the clock
        c.execute("UPDATE followups SET due_ts=?", (int(time.time()) - 1,))
    due = db.due_followups()
    check("becomes due", len(due) == 1, str(due))

    f = due[0]
    up = alerts.followup_card(f, {**TOK, "price_usd": 0.0000617 * 1.5,
                                  "mcap": 61710 * 1.5}, SOLPX)
    print(plain(up))
    check("gain percent shown", "+50.0%" in up, up)
    check("green on gain", "🟩" in up, up)
    down = alerts.followup_card(f, {**TOK, "price_usd": 0.0000617 * 0.4,
                                    "mcap": 61710 * 0.4}, SOLPX)
    check("loss percent shown", "-60.0%" in down, down)
    check("red on loss", "🟥" in down, down)
    check("rug labelled", "rugged" in down, down)
    dead = alerts.followup_card(f, {**TOK, "price_usd": 0}, SOLPX)
    # The wording was deliberately changed to name what failed -- the lookup,
    # not the token -- so the word to look for is the new one.
    check("handles missing price", "Could not get a price" in dead, dead)

    db.close_followup(f["id"])
    check("closes cleanly", db.pending_followups() == 0)
    check("not re-served", db.due_followups() == [])

    print()
    print("FAILURES:" if fails else "ALL CARD TESTS PASS")
    for x in fails:
        print("  -", x)
    shutil.rmtree(TMP, ignore_errors=True)
    return len(fails)


# The exit status is the verdict: this printed FAILURES and exited 0.
raise SystemExit(1 if asyncio.run(main()) else 0)
