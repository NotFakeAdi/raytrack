"""Turning what the bot already produces into rows, without changing it.

This module exists so the wiring in app.py and commands.py stays two lines
each. Everything here takes a payload the bot ALREADY builds -- a judged hit, a
scan result, a command -- and writes what can be learned from it. Nothing here
computes a signal, decides a label, or influences whether an alert is sent.

That boundary is the point of Phase 2. Dormant, Freshie and Whale detection is
authoritative and untouched; this is a tape recorder pointed at it. If a
function here started deciding something, the two definitions would drift and
the older one would be the one nobody reads.

Everything is best-effort. Every entry point is wrapped, and a store that is
down costs the bot nothing but the rows.
"""
from __future__ import annotations

from audit.cardkit import cap_fits
from audit.chains import chain_for

from . import engine, repo
from .models import Trade, norm_address
from .repo import redact, safe

# Installed by app.py, called with (hit, alert_id) once a wallet alert has
# been recorded. A HOOK rather than an import, for the reason this whole
# package is additive: `data/` must not depend on `ops/`, which already
# depends on `data/`.
#
# It lives HERE, at the one place every wallet alert is written, rather
# than at the three call sites in app.py -- a caller-side hook is a hook
# that is missing from one of them within a month.
ON_ALERT = None

# The label vocabulary the judges produce, mapped to what an alert is CALLED.
# One name per card, chosen by precedence rather than by joining them, because
# "what kind of alert was this" needs a single answer to group by -- and the
# full label set is stored alongside it, so nothing is lost.
_PRECEDENCE = ("dormant_10d", "dormant_7d", "fresh", "whale", "smart_money",
               "kol", "bot", "arb", "mm")


def hit_chain(hit: dict) -> str:
    """The chain a judged hit is filed under: `audit.chains.chain_for`.

    `hit.get("chain") or "solana"` was the ONLY writer of `alerts`, and it
    filed every hit that arrived without a chain under Solana -- CUBE, a
    Base token, ended up on the Tokens page twice (12 alerts as Solana, 8 as
    Base; the owner, 2026-10-15). The token decides: an 0x mint is never
    Solana, and its EVM chain is the hit's own when it names one.
    """
    return chain_for(hit.get("mint"), hit.get("chain"))


def alert_type(labels) -> str:
    """The primary label, for grouping. 'dormant_whale' when both are present.

    Composite because that combination is the thing the bot exists to find, and
    filing it as plain "dormant" would lose exactly the distinction a
    performance table is being built to measure.
    """
    have = set(labels or [])
    dormant = bool(have & {"dormant_7d", "dormant_10d"})
    if dormant and "whale" in have:
        return "dormant_whale"
    if dormant and "fresh" in have:
        return "dormant_fresh"
    for name in _PRECEDENCE:
        if name in have:
            return "dormant" if name.startswith("dormant") else name
    return "other"


@safe()
def alert_intel(alert_id: int, hit: dict, intel: dict) -> None:
    """The evidence the score was built from, frozen at alert time.

    §17 and §18 of the intelligence brief, and the second one is the reason
    this is a function rather than more columns on `alerts`: **nothing written
    here may describe the future.** Every value is one the scorer actually had
    when it ran. Outcomes are `alert_performance`, joined on alert_id, and the
    separation is what makes "does an 80+ signal perform better" answerable at
    all -- a feature row that has absorbed its own outcome answers yes and
    means nothing.

    Wrapped in @safe like everything else in this module: persistence is a side
    effect of alerting and never a precondition for it.
    """
    if not alert_id or not intel:
        return
    sig = intel.get("signal") or {}
    buy = intel.get("buy") or {}
    q = intel.get("quality") or {}
    qq = (q.get("quality") or {}) if q.get("available") else {}
    trading = (q.get("trading") or {}) if q.get("available") else {}
    ratios = buy.get("ratios") or {}
    dorm = intel.get("dormancy") or {}
    dstats = dorm.get("stats") or {}
    conv = intel.get("conviction") or {}
    cm = conv.get("metrics") or {}
    inputs = ai_inputs(hit)
    # The one decision, shared with watch_alert: an alert_intel row filed
    # under a different chain from its alert would join to nothing.
    chain = hit_chain(hit)

    engine.execute(
        "INSERT INTO alert_intel(alert_id,chain,token,wallet,signal_score,"
        "signal_band,signal_confidence,buy_significance,buy_band,"
        "buy_confidence,wallet_quality,wallet_quality_conf,buy_usd,mcap_usd,"
        "liquidity_usd,volume24h_usd,wallet_worth_usd,worth_kind,ratio_mcap,"
        "ratio_liquidity,ratio_volume,ratio_wallet,token_age_sec,age_basis,"
        "first_entry,graded_positions,win_rate,wallet_scores,reasons,"
        "inputs_used,inputs_missing,aggregate,feature_version,computed_at,"
        "dormancy_confidence,dormancy_class,dormancy_verdict,gap_sec,"
        "gap_median_sec,gap_max_sec,gap_ratio,active_days_90d,trades_in_gap,"
        "dormancy_thin,conviction_score,conviction_class,position_before_usd,"
        "position_after_usd,position_change_pct,position_buys,position_sells,"
        "position_vs_cost_pct) "
        "VALUES(" + ",".join("?" * 52) + ") "
        "ON CONFLICT (chain,alert_id) DO NOTHING",
        (alert_id, chain,
         norm_address(chain, hit.get("mint") or ""),
         norm_address(chain, hit.get("owner") or "") or None,
         sig.get("score"), sig.get("band"), sig.get("confidence"),
         buy.get("score"), buy.get("band"), buy.get("confidence"),
         qq.get("score"), qq.get("confidence"),
         inputs.get("buy_usd"), inputs.get("mcap"), inputs.get("liquidity"),
         inputs.get("volume24h"), inputs.get("wallet_worth"),
         inputs.get("worth_kind"),
         ratios.get("mcap"), ratios.get("liquidity"), ratios.get("volume"),
         ratios.get("wallet"),
         inputs.get("token_age_sec"), inputs.get("age_basis"),
         buy.get("first_entry"),
         trading.get("graded_positions"), trading.get("win_rate"),
         engine.encode({k: v.get("score") for k, v in
                        (q.get("scores") or {}).items()} or None),
         engine.encode(sig.get("reasons") or None),
         engine.encode(buy.get("inputs_used") or None),
         engine.encode(buy.get("inputs_missing") or None),
         engine.encode(intel.get("aggregate") or None),
         # From the module that OWNS the weights, not a caller's guess (.200).
         # Nothing ever set this, so every scored alert in the store claims
         # version 1 and no weight change can be told apart from another
         # afterwards -- which is the whole basis of asking whether a change
         # made the scores better. `signal_score` stamps its own version now;
         # the outer dict still wins if a caller sets one deliberately.
         (intel.get("feature_version") or sig.get("feature_version") or 1),
         repo._now(),
         dorm.get("confidence"), dorm.get("classification"),
         dorm.get("verdict"), dorm.get("gap_sec"),
         dstats.get("median_gap_sec"), dstats.get("max_gap_sec"),
         dorm.get("ratio"), dstats.get("active_days_90d"),
         dorm.get("trades_in_gap"),
         dorm.get("thin_history") or None,
         conv.get("score"), conv.get("classification"),
         cm.get("previous_position_usd"), cm.get("position_usd"),
         cm.get("position_change_pct"), cm.get("buys"), cm.get("sells"),
         cm.get("position_roi_pct")), write=True)


def ai_inputs(hit: dict) -> dict:
    """The scorer's own input mapping, reused so the stored row cannot drift
    from the score it explains. Falls back to reading the hit directly if the
    optional package is absent."""
    try:
        from ai.enrich import buy_inputs
        return buy_inputs(hit)
    except Exception:                               # pragma: no cover
        snap = hit.get("token") or {}
        return {"buy_usd": hit.get("buyUsd"), "mcap": hit.get("mcap"),
                "liquidity": snap.get("liquidity"),
                "volume24h": snap.get("volume24h"),
                "wallet_worth": hit.get("usdTotal") if hit.get("usdKnown") else None,
                "worth_kind": "exact" if hit.get("usdKnown") else None,
                "token_age_sec": None, "age_basis": None}


@safe()
def watch_alert(hit: dict, *, chat_id=None, message_id=None,
                intel: dict | None = None) -> int | None:
    """One judged buy that earned a card.

    `hit` is exactly what watch.judge / judge_base returned and app.py is about
    to render -- read, never modified.

    The trigger price and market cap are taken only when the card actually has
    them. A card that could not read a market cap must not persist one: every
    performance number afterwards is computed against this row, and a
    fabricated baseline turns "we could not measure it" into a measurement.
    """
    chain = hit_chain(hit)
    token = hit.get("mint") or ""
    wallet = hit.get("owner") or ""
    if not token:
        return None

    labels = list(hit.get("labels") or [])
    kind = alert_type(labels)

    snap = hit.get("token") or {}
    mcap = hit.get("mcap") or snap.get("mcap")
    # `price`, not `price_usd`. watch._token_snapshot returns
    # {mcap, price, liquidity, volume24h, change24h, pairCreatedAt} and no hit
    # has ever carried `priceUsd` or `token.price_usd`, so this read None every
    # single time -- measured 2026-09-08 against a hit with a live price in it.
    # The consequence was silent and total: with no trigger price, every
    # horizon in `alert_performance` fell back to market cap, so a token whose
    # cap could not be read was recorded as unmeasurable while its price sat
    # one key away.
    price = hit.get("priceUsd") or snap.get("price")
    liq = hit.get("liquidityUsd") or snap.get("liquidity")
    # A cap that cannot be this token's at this buy is not a baseline, and
    # the price and liquidity beside it came off the same row: none of the
    # three is stored ($Dacity, 2026-10-21: a child token's $3.5k cap under
    # a $5.0k buy measured "+391,800%"). The judge drops such a reading at
    # the source (`watch._market_reading`); this holds any hit that did not
    # pass through it. The rejected reading is kept as EVIDENCE only.
    misread = hit.get("marketMisread")
    if mcap and not cap_fits(mcap, hit.get("buyUsd")):
        misread = misread or {"source": snap.get("source") or "market index",
                              "cap": mcap,
                              "pairAddress": snap.get("pairAddress"),
                              "quoteSide": snap.get("quoteSide"),
                              "buyUsd": hit.get("buyUsd")}
        mcap = price = liq = None

    # `sent_to`: a buy delivered to ANOTHER wallet (`flows.destination_buy`,
    # the $FTR report) is the payer's, and the event keeps where the tokens
    # went -- the payer's own balance will never show them.
    event_id = repo.record_watch_event(
        chain, token, wallet, kind, labels=labels,
        buy_usd=hit.get("buyUsd"), tx_hash=hit.get("sig"),
        payload={"reasons": (hit.get("reasons") or [])[:4],
                 **({"sent_to": hit["recipient"]}
                    if hit.get("recipient") else {})})

    # The wallet as the card understands it, so the alert row can be read back
    # without re-deriving anything. worth_kind carries the honesty: 'floor' and
    # 'exact' are different claims and a dashboard must not average them as if
    # they were the same.
    wallets = [{
        "wallet": wallet,
        "labels": labels,
        "buy_usd": hit.get("buyUsd"),
        "worth_usd": hit.get("usdTotal") if hit.get("usdKnown") else None,
        "worth_kind": "exact" if hit.get("usdKnown") else (
            "floor" if hit.get("solOnlyUsd") or hit.get("pricedTokensUsd")
            else "unknown"),
        "event_type": "ADD" if hit.get("kind") == "dca" else "BUY",
        "evidence": _buy_evidence(hit, price, mcap, liq, misread),
    }] if wallet else []

    alert_id = repo.record_alert(
        chain, token, kind, symbol=hit.get("symbol"),
        watch_event_id=event_id, trigger_price=price, trigger_mcap=mcap,
        trigger_liquidity=liq, wallets=wallets, chat_id=chat_id,
        message_id=message_id,
        payload={"kind": hit.get("kind"),
                 "reasons": (hit.get("reasons") or [])[:4],
                 **_own_buy(hit)})

    # The alert-time evidence, written from inside rather than by the caller.
    # Two call sites in app.py record alerts; a snapshot the caller has to
    # remember is a snapshot that is missing from one of them within a month.
    if alert_id and intel:
        alert_intel(alert_id, hit, intel)

    # The wallet and token themselves, so the entity tables fill in from normal
    # traffic rather than needing a backfill job.
    if wallet:
        repo.upsert_wallet(
            chain, wallet,
            tx_count=hit.get("txCount"), tx_count_exact=hit.get("txCountExact"),
            first_tx_ts=hit.get("firstTxTs"),
            worth_usd=hit.get("usdTotal") if hit.get("usdKnown") else None,
            worth_kind="exact" if hit.get("usdKnown") else None,
            position_count=hit.get("positionCount"))
        for label in labels:
            repo.put_classification(chain, wallet, label, "judge")
    repo.upsert_token(chain, token, symbol=hit.get("symbol"))

    # The buy itself, as a trade. usd only when the card had it -- a buy whose
    # quote side would not price is a real trade with an unknown value, and
    # storing zero would make it a free purchase in every position built later.
    #
    # The market travels with it, labelled `read_at_detection`: the snapshot
    # was taken by the judge seconds after the fill, which is close enough to
    # be worth keeping and NOT the same claim as a market cap measured at the
    # moment of execution. The wallet page prints the basis beside the number,
    # because "MC at entry" and "the cap when we noticed" are the two figures
    # §25 forbids substituting for one another.
    if wallet and hit.get("kind") == "dca":
        # A top-up is the window's CLIPS, each under its own signature and
        # chain time. It was one row: the window's summed usd and qty under
        # its LAST signature, at the note's clock time -- and the per-
        # signature writers (the tracked feed, the history backfill) then
        # added the window's other clips under theirs, so both were in
        # `trades`: the ledger's bag and every follow-up's "ADDED" counted
        # them twice ($Dacity, 2026-10-21: "ADDED $12.5k · Buys 3" for three
        # $2.5k buys). `buyUsd` stays the card's sum; it is never a row.
        _clip_trades(hit, chain, token, wallet, mcap, liq)
    elif hit.get("sig") and wallet and hit.get("buyUsd"):
        # Not beside a FLOOR: a floor's usd leaves an unpriced part out while
        # its qty does not, so usd / qty would store a price below what was
        # paid. (Top-ups, where floors came from, are the branch above.)
        qty = None if hit.get("buyUsdIsFloor") else hit.get("qty")
        # Nor beside clips that went to DIFFERENT places (`recipientMixed`:
        # some delivered to another wallet, some not): how much of the sum
        # this wallet kept is unknown, and a quantity would claim it all.
        if hit.get("recipientMixed"):
            qty = None
        repo.ingest_trade(Trade(
            chain=chain, tx_hash=hit["sig"], wallet=wallet, token=token,
            side="buy", qty=qty, usd=hit.get("buyUsd"),
            price_usd=(hit["buyUsd"] / qty if qty else None),
            ts=hit.get("buyTs") or hit.get("ts") or 0,
            quote_symbol=hit.get("nativeSymbol"), source="watch"),
            mcap_usd=mcap, liq_usd=liq,
            market_ts=hit.get("ts") or repo._now(),
            market_basis="read_at_detection",
            usd_basis="alert_card",
            # Delivered to another wallet (`flows.destination_buy`): the
            # ledger's replay takes it straight back out of the payer's
            # bag -- it never held these tokens.
            recipient=hit.get("recipient"))
    # The notification layer, last and best-effort. It must not be able to
    # cost the row that was just written, and it never decides anything:
    # `ops/producers.py` translates this exact hit into one signal and the
    # routing layer decides who, if anybody, hears about it.
    if ON_ALERT is not None and alert_id:
        try:
            # With the room card's enrichment (the home copy is that card),
            # as a copy: `hit` stays read-only.
            ON_ALERT({**hit, "intel": intel or hit.get("intel") or {}},
                     alert_id)
        except Exception as e:                               # noqa: BLE001
            # Redacted like every other error string this package
            # prints: a key in an exception message must not reach a log.
            print("[record.on_alert]", type(e).__name__, redact(e)[:120])
    return alert_id


def _window_clips(hit: dict) -> tuple[list[dict], int]:
    """A top-up's clips that carry a signature -- the swaps it can store as
    trades and the swaps its card can be said to have told -- and how many
    of the window's swaps have no such clip.

    The LAST clip of a window held before clips carried a signature is
    provably the note's own `sig` (`watch._hold` appends the clip and sets
    `lastSig` together) whenever the list was not cut (as many clips as
    `buys`). Every other unsigned clip, and every clip cut past
    `watch.CLIPS_KEPT`, is a swap the top-up stores NO row for: on an
    untracked wallet nothing else may store it either, so a follow-up whose
    period holds this window says "at least" (`clips_unstored`)."""
    clips = [c for c in (hit.get("clips") or []) if isinstance(c, dict)]
    if (clips and not clips[-1].get("sig") and hit.get("sig")
            and len(clips) == int(hit.get("buys") or 0)):
        clips[-1] = {**clips[-1], "sig": hit["sig"]}
    signed = [c for c in clips if c.get("sig")]
    held = max(int(hit.get("buys") or 0),
               len(clips) + int(hit.get("clipsCut") or 0))
    return signed, max(0, held - len(signed))


def _own_buy(hit: dict) -> dict:
    """The alert's OWN buy, frozen on the alert row (`alerts.payload`), so
    its follow-ups read it from the alert and never guess it from the
    trades near the alert's time.

    `buy_qty`: what the card's buy got -- a first buy's swap, a top-up's
    whole window (every clip, the cut ones too; None when any clip's
    quantity was unknown). `data.followup` measures the share sold from it.
    It read "the latest buy stamped at or before the alert", which was the
    window's sum while a top-up was one row and is only its LAST clip now
    that each clip is a trade at its chain time: a 300k sell after a
    three-clip top-up read "SOLD 168%" where 56% was true.

    `told_sigs`: the swaps the card told -- a first buy's signature, a
    top-up's clips'. An OLDER alert's follow-up in the same room leaves
    exactly those out of its news, never every buy after this card
    (`data.followup._told`).

    `clips_unstored`: the window's swaps with no row from the top-up (see
    `_window_clips`); an older alert's ADDED is then a floor."""
    sigs, out = [], {"buy_qty": hit.get("qty")}
    if hit.get("kind") == "dca":
        signed, unstored = _window_clips(hit)
        sigs = [c["sig"] for c in signed]
        if unstored:
            out["clips_unstored"] = unstored
    if hit.get("sig"):
        sigs.append(hit["sig"])
    out["told_sigs"] = list(dict.fromkeys(sigs))
    return out


def _clip_trades(hit: dict, chain: str, token: str, wallet: str,
                 mcap, liq) -> int:
    """A top-up's clips as trades: one row per transaction, under its own
    signature.

    The same key every per-signature writer uses (chain, tx_hash, wallet,
    token, side), so whichever writer lands first owns the row and the
    others are no-ops -- never a window sum beside the swaps it summed.
    A clip nobody could price is a trade with an UNKNOWN value (usd None,
    quantity kept), never a free purchase. A clip with no signature (a
    window held before clips carried one) gets no row from here: the
    per-signature writers own it, and nothing is stored twice -- except
    the LAST clip of such a window, which is provably the note's own `sig`
    (`_hold` appends the clip and sets `lastSig` together) whenever the
    list was not cut (as many clips as `buys`).

    The market reading is the note's, stamped with the note's time
    (`market_ts`): readers decide how near a buy it is (`forward_returns.
    entry_context`, `repo._hook_market`), never this.
    """
    signed, _ = _window_clips(hit)
    # Clips that went to DIFFERENT places (`recipientMixed`: some delivered
    # to another wallet, some kept): how much of each this wallet kept is
    # unknown, so no clip claims a quantity -- main's one-row rule, per
    # clip. The wf/integrate-3 merge put this branch in front of that rule
    # and stored the clips' quantities as the payer's.
    mixed = bool(hit.get("recipientMixed"))
    # ONE row per transaction, the store's key: an EVM buy routed through
    # two watched pools is two pool logs -- two clips -- under one hash, and
    # a row per clip would keep the first and drop the second as a
    # duplicate. Summed per signature; a part nobody priced (or sized)
    # makes that transaction's figure unknown, never a smaller one.
    by_sig: dict = {}
    for c in signed:
        # A clip held unpriced, or a zero nobody flagged, is an UNKNOWN
        # value -- a stored 0 would be a free purchase in every position.
        usd = None if c.get("unpriced") else (c.get("usd") or None)
        q = None if mixed else c.get("qty")
        ts = int(c.get("ts") or hit.get("ts") or 0)
        got = by_sig.get(c["sig"])
        if got is None:
            by_sig[c["sig"]] = {"usd": usd, "qty": q, "ts": ts}
            continue
        got["usd"] = (got["usd"] + usd if got["usd"] is not None
                      and usd is not None else None)
        got["qty"] = (got["qty"] + q if got["qty"] is not None
                      and q is not None else None)
        got["ts"] = min(got["ts"], ts) if got["ts"] and ts else got["ts"] or ts
    trades = []
    for sig, t in by_sig.items():
        usd, q = t["usd"], t["qty"]
        trades.append(Trade(
            chain=chain, tx_hash=sig, wallet=wallet, token=token,
            side="buy", qty=q, usd=usd,
            price_usd=(usd / q if usd and q else None),
            ts=t["ts"], quote_symbol=hit.get("nativeSymbol"),
            source="watch"))
    if not trades:
        return 0
    return repo.ingest_trades(
        trades, mcap_usd=mcap, liq_usd=liq,
        market_ts=hit.get("ts") or repo._now(),
        market_basis="read_at_detection", usd_basis="alert_card",
        # Every clip delivered to ONE other wallet (`flows.destination_buy`,
        # the $FTR rule): the ledger's replay takes each straight back out
        # of the payer's bag. Dropped in the wf/integrate-3 merge, a
        # delivered top-up of two $2.5k clips left the payer holding 2,000
        # tokens at $5,000 that it never held.
        recipient=hit.get("recipient"))


# How many holdings of an alert-time portfolio read are kept. The read already
# happened -- the judge priced this wallet to decide whether it was a whale --
# and it was thrown away the moment the card was drawn. Keeping the top of it
# is what lets a wallet page say what the wallet HELD at the moment it was
# interesting, which no later read can reconstruct.
PORTFOLIO_KEPT = 10


def _buy_evidence(hit: dict, price, mcap, liq, misread=None) -> dict:
    """What the judge actually saw, frozen beside the sighting.

    Immutable like the observation it rides on: this is the evidence the alert
    was made from, and a later re-read of the wallet must not be able to change
    what this alert claimed. Everything is nullable and nothing is defaulted --
    a portfolio that would not price is absent here, not a portfolio of zero.
    """
    qty = hit.get("qty")
    buy_usd = hit.get("buyUsd")
    priced = bool(hit.get("usdKnown"))
    # WHICH index and pair the reading came from, only beside a reading
    # that was kept. Without them the $Dacity misread (owner, 2026-10-21)
    # could not be traced from the stored alert. A dropped reading is
    # `market_misread`: what was rejected, never a figure that was used.
    kept = (hit.get("token") or {}) if (mcap or price) else {}
    holdings = [{"symbol": p.get("symbol"), "usd": p.get("usd"),
                 "token": p.get("mint") or p.get("address")}
                for p in (hit.get("positions") or [])[:PORTFOLIO_KEPT]
                if isinstance(p, dict)]
    return {k: v for k, v in {
        "tx_hash": hit.get("sig"),
        "buy_ts": hit.get("buyTs") or hit.get("ts"),
        "qty": qty,
        # None over a floor (a top-up with an unpriced clip): its usd leaves
        # that clip out and its qty does not, so the ratio understates.
        "exec_price_usd": (buy_usd / qty if buy_usd and qty
                           and not hit.get("buyUsdIsFloor") else None),
        "mcap_at_detection": mcap,
        "liquidity_at_detection": liq,
        "price_at_detection": price,
        "market_source": kept.get("source"),
        "market_pair": kept.get("pairAddress"),
        "market_quote_side": kept.get("quoteSide"),
        "cap_is_fdv": kept.get("capIsFdv") if mcap else None,
        "market_replaced": kept.get("replaced"),
        "market_misread": misread or None,
        "mcap_at_watch": hit.get("mcapAtWatch"),
        "venue": hit.get("venue"),
        "kind": hit.get("kind"),
        # A top-up's swaps: stored as their own trades, and how many the
        # window held past the kept list (no row from the top-up for those).
        "clips": len(hit.get("clips") or []) or None,
        "clips_cut": hit.get("clipsCut") or None,
        "reasons": [r[:160] for r in (hit.get("reasons") or [])[:4]] or None,
        "first_tx_ts": hit.get("firstTxTs"),
        "last_tx_ts": hit.get("lastTxTs"),
        "tx_count": hit.get("txCount"),
        "tx_count_exact": hit.get("txCountExact"),
        "dormant_gap_sec": hit.get("dormantGapSec"),
        "woke_sec": hit.get("wokeSec"),
        "history_unknown": hit.get("historyUnknown") or None,
        "native_symbol": hit.get("nativeSymbol"),
        "portfolio": ({"read_at": hit.get("ts"),
                       "usd_total": hit.get("usdTotal") if priced else None,
                       "priced": priced,
                       "position_count": hit.get("positionCount"),
                       "unpriced_count": hit.get("unpricedCount"),
                       "holdings": holdings}
                      if holdings or priced else None),
    }.items() if v is not None}


# `scan()` AND `_observe_scan_holders()` WERE REMOVED HERE.
#
# They wrote the `scans` table, which nothing may read -- and nothing called
# them, which is why that went unnoticed for nine months: a dead writer
# feeding a dead table looks exactly like a working pair. Every surface that
# read `scans` showed zero while the bot ran scans all day.
#
# `services.wallet_discovery.record_scan` is the live path, wired as the
# `audit.command.record_scan` hook, and it covers what these did: the run
# goes into `discovery_runs`, `analyse` calls `registry.observe` for every
# qualified holder, `run_pipeline` writes the token's holder count, and
# `services.token_read` calls `set_socials`. Nothing was lost by deleting
# them; something was gained, because the next person reaching for a scan
# writer will not find a plausible wrong one.

@safe()
def command(name: str, *, telegram_id=None, chat_id=None, username=None,
            chain=None, entity=None, ok=True, error=None,
            duration_ms=None) -> None:
    """One command. The verb, who ran it, and the address if there was one.

    Never the message text. The dashboard question is who uses the bot and what
    for; that needs an id and a verb, and storing the rest would be collecting
    data nobody asked to have kept.
    """
    if telegram_id:
        repo.touch_user(telegram_id, username)
    repo.record_command(name, telegram_id=telegram_id, chat_id=chat_id,
                        chain=chain, entity=entity, ok=ok, error=error,
                        duration_ms=duration_ms)


@safe()
def watch_opened(mint: str, chat_id, *, chain=None, user_id=None,
                 symbol=None, pool=None, ends_ts=None) -> None:
    # No `chain="solana"` default: an 0x watch opened without one was a
    # Solana watch_target beside the Base one the poller reads.
    chain = chain_for(mint, chain)
    repo.upsert_token(chain, mint, symbol=symbol)
    repo.open_watch(chain, mint, chat_id, user_id=user_id, symbol=symbol,
                    pool=pool, ends_ts=ends_ts)


@safe()
def watch_closed(mint: str, chat_id, *, chain=None, ended_ts=None) -> None:
    # `ended_ts`: an EXPIRED seat ends at its own `until`, not when the
    # worker got round to recording it (`watch_service.close_expired`).
    repo.close_watch(chain_for(mint, chain), mint, chat_id, ended_ts=ended_ts)
