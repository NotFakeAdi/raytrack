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
    # The tracked trade card (owner 2026-10-14, "take reference from second
    # image"): the event with its venue, the 👤 wallet line, a SENTENCE of
    # what happened, what it holds, the market, the links and the CA; the
    # wallet is the 📋 Copy wallet button. No quote box.
    check("the event leads, with its venue",
          card.startswith("🟢 <b>BUY</b> <a ")
          and card.splitlines()[0].endswith(" on PumpSwap"), card)
    check("the wallet is linked on line 2", A[:6] in card.splitlines()[1],
          card)
    check("wallet copyable",
          alerts.alert_buttons(-1, MINT, A)["inline_keyboard"][0][0][
              "copy_text"]["text"] == A, card)
    # CHANGED (owner, 2026-10-21: "Cant even copy buyers address but only
    # meme ca" -- the 📋 button is copy_text, which not every client has):
    # the buyer's full address in <code>, labelled, under the CA.
    check("mint copyable", card.splitlines()[-2] == f"<code>{MINT}</code>",
          card)
    check("wallet copyable on every client, labelled",
          card.splitlines()[-1] == f"Wallet <code>{A}</code>", card)
    check("what happened, as a sentence",
          " swapped 1.64 SOL ($163) for 16M $OSAMA @ $0.0000102" in card, card)
    check("holdings shown", "✊ Holds 15.3M $OSAMA" in card, card)
    check("supply share shown", "% of supply" in card, card)
    check("no quote box", "<blockquote>" not in card, card)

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
    # CHANGED for the tracked trade card (owner 2026-10-14): line 1 says
    # SOLD ALL; what it realised and the multiple on what cost are the 💸
    # line under the sentence; nothing kept is no Kept line.
    check("the whole bag sold is a full exit",
          card.startswith("🔴 <b>SOLD ALL</b> ") and "✊ Kept" not in card,
          card)
    check("pnl computed from the ledger", "💸 Realised +$147" in card, card)
    check("with its multiple on cost", "1.9x on $163 cost" in card, card)

    print()
    print("sell with no observed buy")
    db.record("s3", A, "OTHERMINT", "sell", 2.0, now, 500.0, "JUPITER")
    pos2 = db.position(A, "OTHERMINT")
    card = alerts.sell_card(A, {**TOK, "mint": "OTHERMINT"}, 2.0, 200.0, 500.0,
                            "Jupiter", pos2, 0.0, None, SOLPX)
    check("no false pnl claimed",
          "Realised <i>unknown, no open bag on record</i>" in card, card)

    print()
    # CARD STYLE v2 (the owner: "any card we get, I dont want too long info.
    # Be precise ... at least let me copy the buyer"): the watch alert is a
    # glance -- no fold, the buyer and the CA whole in <code>.
    print("watch alert, first buy and top-up")
    from audit import render
    hit = {"kind": "major", "chain": "solana", "owner": A, "mint": MINT,
           "sig": "s1", "symbol": "OSAMA", "labels": ["dormant_10d", "whale"],
           "reasons": ["silent for 33 days before this"], "buyUsd": 1000.0,
           "mcap": 4_900_000, "mcapAtWatch": 3_100_000, "priorTxs": 35,
           "heldBefore": 158.0, "usdKnown": True, "usdTotal": 312_000,
           "positionCount": 9, "positions": [], "gmgn": None,
           "token": {"liquidity": 332_000, "change24h": 45.0},
           "intel": {"dormancy": {"confidence": 98.0, "verdict": "verified",
                                  "classification": "dormant",
                                  "gap_sec": 33 * 86400,
                                  "stats": {"median_gap_sec": 7200}},
                     "buy": {"score": 54}, "signal": {"score": 59},
                     "quality": {"available": True}}}
    # CHANGED (owner, 2026-10-21: "If a wallet aped 1k, it should pop a
    # decent alert with decent history ... if its 1k-5k, a lot detailed",
    # and "Cant even copy buyers address but only meme ca"): under $1k and
    # awake, the v3 glance -- nine lines and the buyer's Wallet <code> copy
    # line, ONE quote; this $1k dormant buy (and its $1k top-up) is a
    # DETAIL card -- still no fold, at most twenty lines, the panel and up
    # to two titled boxes. Every one hands over the buyer whole.
    small = {**hit, "buyUsd": 640.0, "labels": ["whale"],
             "intel": {k: v for k, v in hit["intel"].items()
                       if k != "dormancy"}}
    for name, card, most, quotes in (
            ("first buy", render.watch_alert(small), 10, (1,)),
            ("top-up", render.watch_dca({**small, "kind": "dca",
                                         "nth": 36}), 10, (1,)),
            ("$1k dormant first buy", render.watch_alert(hit), 21,
             (1, 2, 3)),
            ("$1k top-up", render.watch_dca({**hit, "kind": "dca",
                                             "nth": 36}), 21, (1, 2, 3))):
        shown = re.sub(r"<[^>]+>", "", card)
        print(shown)
        rows = [l for l in shown.split("\n") if l.strip()]
        check(f"{name}: a glance ({len(rows)} lines)", len(rows) <= most,
              card)
        check(f"{name}: the buyer linked on line 2",
              A[:6] in card.splitlines()[1], card)
        check(f"{name}: the CA whole", f"CA <code>{MINT}</code>" in card, card)
        check(f"{name}: the buyer whole, to copy",
              f"Wallet <code>{A}</code>" in card, card)
        check(f"{name}: no fold, one quote of numbers",
              ("<blockquote expandable" not in card,
               card.count("<blockquote>") in quotes) == (True, True), card)
    check("the dormancy is the why line",
          "💤 Silent 33d (usually 2h) · verified"
          in render.watch_alert(hit), render.watch_alert(hit))

    print()
    # THE /scan CARD'S TRADERS LINE (the 2026-10-15 Cali report): a recent
    # walk that read PART of the history is said as that, never "top 30";
    # a complete one -- or a walk still to come -- is byte-identical.
    print("scan card traders line")
    pool30 = {"size": 30, "basis": "verified_mcap"}
    check("a walk still to come: byte-identical",
          render.scan_top_traders_line({"recent": False, "pool": pool30})
          == "Its <b>top 30 traders</b> are being read in the background · "
             "good wallets are reported in the home group")
    done_line = ("Its <b>top 30 traders</b> were read in the last half hour · "
                 "good wallets are reported in the home group")
    check("a complete recent walk: byte-identical",
          render.scan_top_traders_line({"recent": True, "pool": pool30})
          == done_line
          and render.scan_top_traders_line(
              {"recent": True, "pool": pool30,
               "scope": {"complete": True, "read": 80, "seen": 80}})
          == done_line)
    part = render.scan_top_traders_line(
        {"recent": True, "pool": pool30,
         "scope": {"complete": False, "read": 1000, "seen": 10000,
                   "seen_floor": True}})
    check("a partial recent walk says what it read, never top 30",
          ("top 30" not in part and "1,000 of at least 10,000" in part
           and "partial" in part), part)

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
    # CHANGED for CARD SYSTEM v3 (owner 2026-10-10: "design it like a
    # pro"): the move is line 1 in the system's one arrow format (▲ / ▼),
    # not a coloured square.
    check("gain percent shown", "▲ 50%</b>" in up.split("\n")[0], up)
    down = alerts.followup_card(f, {**TOK, "price_usd": 0.0000617 * 0.4,
                                    "mcap": 61710 * 0.4}, SOLPX)
    check("loss percent shown", "▼ 60%</b>" in down.split("\n")[0], down)
    check("rug labelled", "RUGGED ▼ 60%" in down, down)
    dead = alerts.followup_card(f, {**TOK, "price_usd": 0}, SOLPX)
    # Name what failed -- the lookup, not the token.
    check("handles missing price",
          "Token <i>price could not be read just now</i>" in dead, dead)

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
