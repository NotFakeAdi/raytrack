"""What a wallet actually did with this token.

An entry timestamp says when someone first received it and nothing else. It
cannot separate a wallet that bought once and held from one that has been adding
all week, or from one that quietly sold most of it yesterday — three different
wallets. Nor can it give a cost basis: "the price has moved 90x since they first
appeared" is not the claim "they are up 90x", and the second is what anyone
reading this actually wants.

An associated token account exists for exactly one mint, so its signature list is
the complete record of that wallet's dealings in this token.

Cost is one enhanced-transactions call per hundred signatures, and only for the
holders the report will actually show. Past the cap the record is incomplete,
which is reported rather than papered over — a cost basis from half the buys is
worse than none.
"""

# Two enhanced-transaction calls. It was one, which put the cap exactly where an
# actively traded position stops being readable: a wallet with 36 buys is common
# and one with 120 is not rare.
MAX_PARSE = 200


def net_events(parsed: list[dict], owner: str, mint: str) -> list[dict]:
    """Net movement of one mint in and out of one wallet, per transaction.

    A single swap can carry several transfers of the same mint — routed through
    two pools, or split across accounts the wallet owns — so transfers are netted
    per transaction rather than treated as separate trades. Netting also makes a
    wallet shuffling tokens between its own accounts a non-event, which is right:
    it did not buy or sell anything.
    """
    # What each movement WAS, read from the transaction itself (.189):
    # the SOL or stables paid for a buy -- so a buy the pool's candles do not
    # reach (a launch-curve buy, before the pool the index knows existed)
    # still has a price -- and, for tokens that arrived without a trade,
    # whether it was an airdrop (one transaction handing the token to three
    # or more wallets) or a plain transfer, and from whom. Imported here, not
    # at the top: flows imports audit.watch.
    try:
        import flows as _flows
    except Exception:                                        # noqa: BLE001
        _flows = None
    events = []
    for tx in parsed or []:
        ts = (tx or {}).get("timestamp")
        if not isinstance(ts, (int, float)) or ts <= 0:
            continue

        delta = 0.0
        for t in tx.get("tokenTransfers") or []:
            if t.get("mint") != mint:
                continue
            try:
                amt = float(t.get("tokenAmount") or 0)
            except (TypeError, ValueError):
                continue
            if amt == 0:
                continue
            if t.get("toUserAccount") == owner:
                delta += amt
            if t.get("fromUserAccount") == owner:
                delta -= amt
        if delta == 0:
            continue
        ev = {
            "ts": int(ts),
            "slot": tx.get("slot") or 0,
            "amount": delta,
            # A swap is a trade. A bare transfer in is an acquisition at that
            # day's price, still a cost basis, but not someone buying.
            "swap": tx.get("type") == "SWAP",
        }
        leg = None
        if _flows is not None:
            try:
                side = "buy" if delta > 0 else "sell"
                leg = next((l for l in (_flows.read(tx, {owner}).get("legs") or [])
                            if l.get("mint") == mint and l.get("side") == side), None)
            except Exception:                                # noqa: BLE001
                leg = None
        if leg:
            ev["how"] = "trade"
            if not leg.get("unpriced"):
                ev["sol"] = float(leg.get("sol") or 0.0)
                ev["usd_quote"] = float(leg.get("usd_quote") or 0.0)
        elif delta > 0:
            ins = [t for t in tx.get("tokenTransfers") or []
                   if t.get("mint") == mint and t.get("toUserAccount")]
            receivers = {t["toUserAccount"] for t in ins}
            ev["how"] = "airdrop" if len(receivers) >= 3 else "transfer"
            mine = [t for t in ins if t.get("toUserAccount") == owner]
            if mine:
                ev["from"] = max(mine, key=lambda t: float(t.get("tokenAmount") or 0)
                                 ).get("fromUserAccount")
        else:
            ev["how"] = "transfer"
        events.append(ev)

    events.sort(key=lambda e: e["ts"])
    return events



def _summarise(parsed, owner: str, mint: str, partial: bool) -> dict | None:
    """Parsed transactions -> one holder's activity. Shared, deliberately.

    token_activity and token_activity_many both end here, so the batched path
    and the single-wallet path cannot come to different answers about the same
    transactions -- which is the one way a batching change could be wrong
    without any test noticing.
    """
    events = net_events(parsed, owner, mint)
    if not events:
        return None
    buys = [e for e in events if e["amount"] > 0]
    sells = [e for e in events if e["amount"] < 0]
    return {
        "events": events,
        "buyCount": len(buys),
        "sellCount": len(sells),
        "bought": sum(e["amount"] for e in buys),
        "sold": sum(-e["amount"] for e in sells),
        "partial": partial,
    }


async def token_activity_many(helius, rows: list[dict], mint: str) -> None:
    """Trade history for many holders, in as few calls as the API allows.

    One call per holder was costing a scan 50 of its 64 requests to this
    endpoint, and Helius parses a hundred signatures per request whoever they
    belong to. So the signatures are pooled across every holder, deduplicated,
    and fetched together -- then handed back out by owner, which net_events
    already filters on.

    Deduplication is not incidental. Holders that bought in the same bundle
    share transactions, and those are exactly the wallets a scan is looking
    for, so the tokens most worth scanning are the ones this saves most on.

    Sets row["activity"] in place, None where there is nothing to say -- the
    same value token_activity returns for a holder whose history will not read.
    """
    want: dict[str, list] = {}
    for r in rows:
        sigs = [x.get("signature") for x in (r.get("sigs") or []) if x.get("signature")]
        # Oldest first, so a truncated read keeps the buys that establish the
        # basis rather than a tail of recent noise with no purchase behind it.
        r["_ordered"] = list(reversed(sigs))[:MAX_PARSE]
        r["_partial"] = len(sigs) > MAX_PARSE
        for sig in r["_ordered"]:
            want.setdefault(sig, [])

    if not want:
        for r in rows:
            r["activity"] = None
        return

    by_sig: dict[str, dict] = {}
    try:
        parsed = await helius.parse_transactions(list(want))
        for tx in parsed or []:
            if tx.get("signature"):
                by_sig[tx["signature"]] = tx
    except Exception as e:
        print("[activity]", type(e).__name__, str(e)[:80])

    for r in rows:
        mine = [by_sig[sig] for sig in r.pop("_ordered", []) if sig in by_sig]
        partial = r.pop("_partial", False)
        try:
            r["activity"] = _summarise(mine, r["owner"], mint, partial) if mine else None
        except Exception:
            r["activity"] = None


async def token_activity(helius, *, sigs, owner: str, mint: str) -> dict | None:
    """Never raises. A holder whose history cannot be read reports an unknown
    history and the rest of the row still works.
    """
    signatures = [s.get("signature") for s in (sigs or []) if s.get("signature")]
    if not signatures:
        return None

    # Oldest first, so a truncated read keeps the buys that establish the basis
    # rather than a tail of recent noise with no purchase behind it.
    ordered = list(reversed(signatures))
    partial = len(ordered) > MAX_PARSE

    try:
        parsed = await helius.parse_transactions(ordered[:MAX_PARSE])
        return _summarise(parsed, owner, mint, partial)
    except Exception:
        return None


def value_activity(activity: dict | None, price_at, *, balance: float, spot: float | None) -> dict | None:
    """Cost basis, proceeds and the resulting profit, in dollars.

    Each event is valued at the price when it happened, so a wallet that added at
    $40k and again at $2M has a basis between the two rather than at whichever we
    happened to look at. Returns None when the history is incomplete or the
    prices are not there — a confident wrong P&L next to someone's wallet is the
    worst thing on the page.
    """
    if not activity or activity.get("partial") or not price_at:
        return None

    cost = proceeds = priced_in = 0.0
    # The position is tracked as well as the totals, because floating profit is
    # about what they still hold. A wallet that bought $100k, sold $90k and sits
    # on the rest has a floating number measured against the rest — charging it
    # the whole original cost shows a loss that was banked as profit weeks ago.
    held_amt = held_cost = 0.0

    for e in activity["events"]:
        px = price_at(e["ts"])
        if not px:
            continue
        if e["amount"] > 0:
            cost += e["amount"] * px
            priced_in += e["amount"]
            held_amt += e["amount"]
            held_cost += e["amount"] * px
        else:
            proceeds += -e["amount"] * px
            out = min(-e["amount"], held_amt)
            if held_amt > 0 and out > 0:
                held_cost -= (held_cost / held_amt) * out
                held_amt -= out

    # Most of what they acquired has to be priced for the basis to mean anything.
    if cost <= 0 or priced_in < activity["bought"] * 0.9:
        return None
    if not spot or spot <= 0:
        return None

    holding_usd = balance * spot
    net = proceeds + holding_usd - cost

    # Priced off the average cost of the remaining position rather than the
    # walk's leftover amount: an unpriceable transfer or a truncated read leaves
    # the walk holding a different number of tokens than the chain says, and the
    # chain is right about the balance.
    avg_open = (held_cost / held_amt) if held_amt > 0 else (cost / priced_in)
    open_cost = avg_open * balance
    floating = holding_usd - open_cost

    return {
        "costUsd": cost,
        "proceedsUsd": proceeds,
        "holdingUsd": holding_usd,
        "openCostUsd": open_cost,
        "floatingUsd": floating,
        "floatingPct": (floating / open_cost * 100) if open_cost > 0 else None,
        "netUsd": net,
        "netPct": net / cost * 100,
        # Divided by what was actually priced, not everything received, or an
        # unpriced airdrop drags the average toward zero and reads as free.
        "avgPrice": cost / priced_in,
        "realisedUsd": proceeds,
        "hasSold": activity["sellCount"] > 0,
    }
