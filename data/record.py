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
        "conviction_score,conviction_class,position_before_usd,"
        "position_after_usd,position_change_pct,position_buys,position_sells,"
        "position_vs_cost_pct) "
        "VALUES(" + ",".join("?" * 51) + ") "
        "ON CONFLICT (chain,alert_id) DO NOTHING",
        (alert_id, hit.get("chain") or "solana",
         norm_address(hit.get("chain") or "solana", hit.get("mint") or ""),
         norm_address(hit.get("chain") or "solana", hit.get("owner") or "") or None,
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
    chain = hit.get("chain") or "solana"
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

    event_id = repo.record_watch_event(
        chain, token, wallet, kind, labels=labels,
        buy_usd=hit.get("buyUsd"), tx_hash=hit.get("sig"),
        payload={"reasons": (hit.get("reasons") or [])[:4]})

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
        "evidence": _buy_evidence(hit, price, mcap, liq),
    }] if wallet else []

    alert_id = repo.record_alert(
        chain, token, kind, symbol=hit.get("symbol"),
        watch_event_id=event_id, trigger_price=price, trigger_mcap=mcap,
        trigger_liquidity=liq, wallets=wallets, chat_id=chat_id,
        message_id=message_id,
        payload={"kind": hit.get("kind"), "reasons": (hit.get("reasons") or [])[:4]})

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
    if hit.get("sig") and wallet and hit.get("buyUsd"):
        qty = hit.get("qty")
        repo.ingest_trade(Trade(
            chain=chain, tx_hash=hit["sig"], wallet=wallet, token=token,
            side="buy", qty=qty, usd=hit.get("buyUsd"),
            price_usd=(hit["buyUsd"] / qty if qty else None),
            ts=hit.get("buyTs") or hit.get("ts") or 0,
            quote_symbol=hit.get("nativeSymbol"), source="watch"),
            mcap_usd=mcap, liq_usd=liq,
            market_ts=hit.get("ts") or repo._now(),
            market_basis="read_at_detection",
            usd_basis="alert_card")
    # The notification layer, last and best-effort. It must not be able to
    # cost the row that was just written, and it never decides anything:
    # `ops/producers.py` translates this exact hit into one signal and the
    # routing layer decides who, if anybody, hears about it.
    if ON_ALERT is not None and alert_id:
        try:
            ON_ALERT(hit, alert_id)
        except Exception as e:                               # noqa: BLE001
            # Redacted like every other error string this package
            # prints: a key in an exception message must not reach a log.
            print("[record.on_alert]", type(e).__name__, redact(e)[:120])
    return alert_id


# How many holdings of an alert-time portfolio read are kept. The read already
# happened -- the judge priced this wallet to decide whether it was a whale --
# and it was thrown away the moment the card was drawn. Keeping the top of it
# is what lets a wallet page say what the wallet HELD at the moment it was
# interesting, which no later read can reconstruct.
PORTFOLIO_KEPT = 10


def _buy_evidence(hit: dict, price, mcap, liq) -> dict:
    """What the judge actually saw, frozen beside the sighting.

    Immutable like the observation it rides on: this is the evidence the alert
    was made from, and a later re-read of the wallet must not be able to change
    what this alert claimed. Everything is nullable and nothing is defaulted --
    a portfolio that would not price is absent here, not a portfolio of zero.
    """
    qty = hit.get("qty")
    buy_usd = hit.get("buyUsd")
    priced = bool(hit.get("usdKnown"))
    holdings = [{"symbol": p.get("symbol"), "usd": p.get("usd"),
                 "token": p.get("mint") or p.get("address")}
                for p in (hit.get("positions") or [])[:PORTFOLIO_KEPT]
                if isinstance(p, dict)]
    return {k: v for k, v in {
        "tx_hash": hit.get("sig"),
        "buy_ts": hit.get("buyTs") or hit.get("ts"),
        "qty": qty,
        "exec_price_usd": (buy_usd / qty if buy_usd and qty else None),
        "mcap_at_detection": mcap,
        "liquidity_at_detection": liq,
        "price_at_detection": price,
        "mcap_at_watch": hit.get("mcapAtWatch"),
        "venue": hit.get("venue"),
        "kind": hit.get("kind"),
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


@safe()
def scan(result: dict, *, telegram_id=None, chat_id=None, duration_ms=None,
         ok=True, error=None) -> None:
    """A finished scan, and the tokens and wallets it turned up.

    Most holders are deliberately NOT written. A scan reads fifty wallets and
    a row for every one would make the registry a log of everyone who has ever
    held anything, most of them never referred to again.

    The NOTABLE ones are different, and they are recorded. A scan that found a
    dormant whale is a discovery in exactly the sense an alert is -- it is why
    RayTrack knows that wallet -- and leaving it out meant the permanent record
    could only ever answer "which alert introduced us", never "which scan".
    The line between them is the label: a holder the scanner flagged is one it
    had something to say about, and one it did not flag is a row in a table.
    """
    stats = (result or {}).get("stats") or {}
    token = (result or {}).get("mint") or ""
    chain = (result or {}).get("chain") or "solana"
    repo.record_scan(
        chain, token, telegram_id=telegram_id, chat_id=chat_id,
        holders_read=stats.get("scanned"), notable=stats.get("notable"),
        duration_ms=duration_ms, ok=ok, error=error,
        params={"topN": stats.get("scanned")})
    if token:
        market = (result or {}).get("market") or {}
        repo.upsert_token(chain, token,
                          symbol=(result or {}).get("symbol"),
                          decimals=((result or {}).get("token") or {}).get("decimals"),
                          # stats.uniqueOwners, not holders.owners. `holders`
                          # is the LIST of scanned holders, so .get on it threw
                          # AttributeError -- inside @safe, so every scan
                          # silently recorded no holder count and no token
                          # snapshot after it. Found by passing a real scan
                          # result through this function.
                          holder_count=stats.get("uniqueOwners"))
        if market.get("priceUsd") or market.get("marketCap"):
            cap, measure = repo.cap_of(market)
            repo.snapshot_token(chain, token, price_usd=market.get("priceUsd"),
                                mcap_usd=cap, measure=measure,
                                liquidity_usd=market.get("liquidityUsd"),
                                volume24h=market.get("volume24h"),
                                source="scan")
        # The same read carries the project's links, and every scan is a
        # read that already happened. Outside the `priceUsd or marketCap`
        # guard above on purpose: a pair can answer with its socials and
        # no usable price, and that still proves the links were checked.
        from data import deploy_store as _ds
        _ds.set_socials(chain, token, market)

        # The notable holders, into the permanent record.
        #
        # Capped, and only the flagged ones: a scan of a large token can carry
        # fifty rows and the ones worth remembering are the ones it had
        # something to say about. NOISE_TAGS are excluded the same way the card
        # excludes them -- "new_holder" is not a discovery.
        _observe_scan_holders(chain, token, (result or {}).get("symbol"),
                              (result or {}).get("holders") or [], market)


# How many flagged holders one scan may add to the registry. A scan of a large
# token can flag dozens; the point is the wallets worth remembering, and past
# this the tail is holders that cleared a threshold rather than wallets
# anybody would look at.
SCAN_OBSERVE_CAP = 25


@safe()
def _observe_scan_holders(chain, token, symbol, holders, market) -> int:
    """Write a sighting for each notable holder a scan turned up."""
    # Two sets, because there are two kinds of label that are not a discovery
    # and they live in different modules for good reasons. `NOISE_TAGS` is the
    # trading terminal a wallet used (bullx, photon) -- true, and not a finding
    # about the wallet. `HIDDEN` is what the card refuses to badge at all
    # (new_holder, normal). Imported rather than re-listed here: a third copy
    # of "labels that mean nothing" would drift from both within a month, and
    # the drift would show up as a registry quietly filling with every holder.
    from audit.classify import NOISE_TAGS
    from audit.render import HIDDEN
    from data import registry

    ignore = set(NOISE_TAGS) | set(HIDDEN)
    n = 0
    for h in holders:
        labels = [l for l in (h.get("labels") or []) if l not in ignore]
        owner = h.get("owner")
        if not labels or not owner:
            continue
        registry.observe(
            chain, owner, source="SCAN", token=token, symbol=symbol,
            event_type="holder", labels=labels,
            worth_usd=h.get("worthUsd"), worth_kind=h.get("worthKind"),
            position_state="holding",
            token_context={"mcap": (market or {}).get("marketCap"),
                           "price": (market or {}).get("priceUsd")},
            evidence={"rank": h.get("rank"), "pct": h.get("pct"),
                      "reasons": (h.get("reasons") or [])[:4],
                      "label": h.get("label")},
            data_quality=None if h.get("txExact") is None
            else ("exact" if h.get("txExact") else "partial"))
        n += 1
        if n >= SCAN_OBSERVE_CAP:
            break
    return n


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
def watch_opened(mint: str, chat_id, *, chain="solana", user_id=None,
                 symbol=None, pool=None, ends_ts=None) -> None:
    repo.upsert_token(chain, mint, symbol=symbol)
    repo.open_watch(chain, mint, chat_id, user_id=user_id, symbol=symbol,
                    pool=pool, ends_ts=ends_ts)


@safe()
def watch_closed(mint: str, chat_id, *, chain="solana") -> None:
    repo.close_watch(chain, mint, chat_id)
