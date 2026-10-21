"""The optional layer that runs after an alert has already been decided.

Order matters and is fixed:

    event -> existing detection -> dedup -> ALERT DECIDED
                                              |
                                              v
                              intelligence -> tier -> Claude -> extra text

Everything above the line is Phase 0 code and is untouched. Everything below it
is optional, bounded, and can fail without consequence: `for_alert` returns an
empty dict on any problem, and the caller renders the card exactly as it did
before Phase 4.

That is the requirement in §17 and §1 of the brief, and it is also just the
right shape -- a watcher that needs a language model to report a dormant whale
is a watcher with a new way to be silent.
"""
from __future__ import annotations

import time

from . import claude, context, tiers

try:
    from data import store as datastore
    from intel import profile
except Exception:                                   # pragma: no cover
    datastore = profile = None

# Imported SEPARATELY from the store, deliberately. Buy significance is
# arithmetic over numbers the judge already holds and must survive a store that
# will not import -- it is the half of the enrichment that has no dependencies
# and therefore no excuse for being absent.
try:
    from intel import connections, conviction, dormancy, significance, signal
except Exception:                                   # pragma: no cover
    connections = conviction = dormancy = significance = signal = None


def _ready() -> bool:
    return bool(datastore and datastore.ready() and profile)


def for_alert(hit: dict, *, allow_claude: bool = True) -> dict:
    """Enrichment for one judged alert. Always safe, often empty.

    `hit` is what watch.judge / judge_base returned. It is READ and never
    modified -- the caller still owns it, and a card built from a mutated hit
    would be Phase 4 changing what an alert says by accident.

    **The scores are computed for EVERY alert, not only the interesting ones.**
    They used to sit behind `should_enrich`, which is L2 and up, so a plain
    Freshie -- a large share of what this bot sends -- got nothing at all.
    Worse, the whole block needed a stored profile, and profiles are written
    from trades that this alert has not been recorded as yet: measured
    2026-09-08, a dormant whale holding $312k across nine positions with 412
    transactions produced exactly one line of enrichment, "Thin history", and
    the run after it produced "whale 62". The wallet was always one alert
    behind and the card never carried a number worth reading.

    Buy significance needs no profile at all -- it is arithmetic over the
    market data the judge already fetched -- so it runs first and runs always.
    The tier still gates CLAUDE, which is the expensive half and the only half
    that should be gated.
    """
    out: dict = {}
    try:
        # The one chain decider (`_chain_of`), as `for_big_buy` and the card.
        chain = _chain_of(hit)
        wallet = hit.get("owner") or ""
        labels = list(hit.get("labels") or [])
        if not wallet or not significance:
            return out

        # 1. Buy significance. No store, no profile, no network -- so this is
        #    the one part that cannot be absent, and it is the part that
        #    answers "is this buy meaningful", which the card never could.
        buy = significance.score(**buy_inputs(hit))
        out["buy"] = buy

        # 2. Wallet quality, from a CACHED profile only. §15: the alert path
        #    does not go and read a chain. Unavailable is a state with a
        #    reason attached, never a zero.
        quality = signal.wallet_quality(chain, wallet) if _ready() else {
            "available": False, "reason": "no durable store", "scores": {},
            "quality": None}
        out["quality"] = quality

        # 2a. The wallet's STORED quality verdict (section 46), for the
        #     event headline. ONE primary-key read of `wallet_verdicts`, which
        #     the wallet-alpha clock wrote; never `wallet_quality.assess` and
        #     never a ledger here -- building a verdict replays every trade.
        #     No row -> no key, and the card reads exactly as before.
        #
        #     Read UNWRAPPED (`__wrapped__`, the same one query): `for_alert`
        #     is @safe({}), so a refused read and a wallet nobody assessed
        #     both came back {}. The potential verdict below says "no record
        #     in RayTrack yet" only when the read ANSWERED -- a failed lookup
        #     is not a finding.
        if _ready():
            try:
                from data import wallet_verdicts as _wv
                read = getattr(_wv.for_alert, "__wrapped__", _wv.for_alert)
                # `strict`: None when the store did not answer -- it can drop
                # between `_ready()` and this read, and `engine.query`'s []
                # then read as "nobody assessed it" (the review).
                v = read(chain, [wallet], strict=True)
                if v is not None:
                    # Carried for `for_big_buy`, which runs later in its own
                    # thread hop and must tell "no row" from "no answer".
                    out["verdict_read"] = True
                    from data.models import norm_address as _na
                    got = v.get(_na(chain, wallet))
                    if got:
                        out["verdict"] = got
            except Exception as e:
                print("[enrich verdict]", type(e).__name__, str(e)[:80])

        # 2b. Was the wallet actually asleep, or is this how it trades?
        #
        # The most important check in the alert path. A fixed threshold cannot
        # tell a wallet that STOPPED from a wallet that is SLOW: a trader whose
        # normal pause is nine days, going quiet for eleven, was being
        # announced as DORMANT. Eleven days is its Tuesday.
        #
        # `recentTs` is already in the hit -- it is what the judge's own gap
        # walk read -- so the whole comparison costs no API call at all.
        #
        # Not for a top-up. Dormancy was decided on the FIRST buy and a top-up
        # carries none of its inputs (no recentTs, no gap), so assessing one
        # printed "💤 Dormancy unverified · no transaction before this buy was
        # visible" -- a failed check that never ran -- and stored 'unknown' in
        # alert_intel. Absent is NULL there: unknown, not a finding.
        if dormancy and _is_dormant(labels) and hit.get("kind") != "dca":
            out["dormancy"] = dormancy_of(hit, _trades_in_gap(hit))

        # 2c. A top-up's WHO follows its FIRST buy's check, read back rather
        #     than re-run: the parent card reclassified to Re-entry was being
        #     followed in its own thread by "Dormant wallet". One indexed read
        #     of what alert_intel stored for that alert, and only for a
        #     dormant-labelled top-up. Its own key, not `dormancy`: a top-up
        #     has no gap of its own, so it must not reach the 💤 line, the
        #     event score, or this alert's stored row. render.py may not read
        #     the store or import intel, so the headline is built here.
        if dormancy and _ready() and _is_dormant(labels) \
                and hit.get("kind") == "dca":
            try:
                from data import repo as datarepo
                row = datarepo.alert_dormancy_for(chain, hit.get("mint") or "",
                                                  wallet)
                if row:
                    cls = row.get("dormancy_class")
                    out["first_buy_dormancy"] = {
                        "classification": cls,
                        "confidence": row.get("dormancy_confidence"),
                        "verdict": row.get("dormancy_verdict"),
                        "gap_sec": row.get("gap_sec"),
                        "headline": dormancy.headline(
                            {"classification": cls})}
                    # A thin first-buy check -- too few past gaps, or under
                    # a week visible -- said "Dormancy unverified", so its
                    # top-up must not say "Re-entry" (owner, 2026-10-21:
                    # dormant wallets "handled with care"). The stored words
                    # (`dormancy_thin`) cover both branches; the span branch
                    # stores a ratio, so a NULL ratio beside a re_entry only
                    # answers for rows written before the column.
                    thin = row.get("dormancy_thin")
                    if not thin and cls == dormancy.RE_ENTRY \
                            and row.get("gap_ratio") is None:
                        thin = dormancy.thin_words()
                    if thin:
                        out["first_buy_dormancy"]["thin_history"] = thin
            except Exception as e:
                print("[enrich first-buy dormancy]", type(e).__name__,
                      str(e)[:80])

        # 2d. What this add did to the position it landed on.
        #
        # A top-up is a distinct intelligence event, not a smaller first buy.
        # "6 buys" is the same number for a wallet accumulating and a wallet
        # trading, and only what happened to the POSITION separates them.
        # Everything it reads was fetched once by watch.token_position, so it
        # costs nothing here.
        if conviction and (hit.get("kind") == "dca" or hit.get("position")):
            snap = hit.get("token") or {}
            worth_known = bool(hit.get("usdKnown"))
            out["conviction"] = conviction.analyse(
                add_usd=hit.get("buyUsd"),
                position=hit.get("position"),
                wallet_worth=(hit.get("usdTotal") if worth_known else None),
                worth_kind="exact" if worth_known else None,
                price_now=snap.get("price"),
                liquidity=hit.get("liquidityUsd") or snap.get("liquidity"),
                mcap=hit.get("mcap") or snap.get("mcap"),
                volume24h=snap.get("volume24h"),
                now=hit.get("ts"))

        # 3. The event score, over whichever axes actually had evidence.
        out["signal"] = signal.signal_score(
            labels=labels, buy=buy,
            quality=quality if quality.get("available") else None,
            dormancy=out.get("dormancy"))

        # 3b. The wallet's last few signals, and how they turned out.
        #
        # §13. Read from the same repo function the dashboard reads, so the
        # card and the page cannot show a different history of one wallet.
        # Alert-time and outcome fields stay apart in the row: `signal_score`
        # is what was known then, `peak_roi_pct` is what happened after.
        if _ready():
            try:
                from data import repo as datarepo
                out["history"] = datarepo.recent_signals(chain, wallet=wallet)
            except Exception as e:
                print("[enrich history]", type(e).__name__, str(e)[:80])

        # The tier still decides what may be SPENT, and reads the scores that
        # exist rather than the ones a profile might have had.
        scores = quality.get("scores") or {}
        tier = tiers.classify(labels, buy_usd=hit.get("buyUsd"),
                              scores=scores, chain=chain)
        out["tier"] = tier

        # 4. Relationship analysis -- STAGE 4, and only when the event is
        #    worth it.
        #
        # §35's staging is not decoration. `connections.for_wallet` costs about
        # six indexed queries even when it finds nothing, and running it on
        # every $250 buy took the alert path from two reads to twelve. The tier
        # is already the bot's answer to "is this event worth spending on", so
        # it is what gates this rather than a second threshold that would drift
        # away from it.
        if connections and _ready() and tier.get("tier", 0) >= tiers.L3:
            out["connections"] = connections.for_wallet(chain, wallet)
            if "fresh" in labels:
                out["freshness"] = connections.freshness(
                    chain, wallet, first_tx_ts=hit.get("firstTxTs"),
                    tx_count=hit.get("txCount"))

        # 5. A BIG or DORMANT buy's card reads its past in `for_big_buy`,
        #    NOT here: this function runs ON the event loop (`app._enrich`),
        #    and 2026-10-21's outage was store work there. The caller runs
        #    it in one thread hop per detailed / full alert
        #    (`app._enrich_big`); a compact card never pays for it.

        # 4. The model's brief -- and ONLY when a model is going to read it.
        #
        # `context.build` reaches `tools.get_wallet_summary`, which falls back
        # to `profile.build` when no cached profile exists, and that walks
        # every trade, transaction and position the wallet has. Measured
        # 2026-09-08: 47 database queries per alert, on a path that had already
        # produced its whole card from three. On SQLite that is a third of a
        # millisecond; against Postgres it is 47 round trips, and it grows with
        # the wallet rather than staying flat.
        #
        # Everything above this line is the intelligence the card prints, and
        # none of it needs this. So the expensive brief is built when the tier
        # says spend and a key exists, which is the same condition that decides
        # whether anybody will ever read it.
        if not _ready() or not allow_claude:
            return out
        if not (tiers.should_ask_claude(tier) and claude.configured()):
            return out

        ctx = context.build(chain, wallet)
        if not ctx.get("available"):
            return out
        out["context"] = ctx
        # Deterministic first, and it stands alone. If the model then fails --
        # no budget, an outage -- the card still gains this.
        out["intelligence"] = _deterministic(ctx)

        text = claude.explain_alert(ctx, labels, deep=tier.get("deep", False))
        if text:
            out["note"] = text
    except Exception as e:
        print("[enrich]", type(e).__name__, str(e)[:120])
        return out
    return out


DORMANT_LABELS = ("dormant_7d", "dormant_10d")

#: The card sizes that read the wallet's past (`for_big_buy`).
BIG_SIZES = ("detailed", "full")
#: Tracked entries read for the potential verdict's calls -- the Tracked
#: page's own cut (`entry_outcomes.for_wallets`' default).
CALLS_ROWS = 50


def _is_dormant(labels: list) -> bool:
    return any(l in DORMANT_LABELS for l in (labels or []))


def _chain_of(hit: dict) -> str:
    """The hit's chain by the ONE decider the card uses
    (`chains.chain_for(mint or owner, chain)`), never `x or "solana"`: a
    Base note without `chain` read the past, calls and verdict of a Solana
    identity that does not exist (CLAUDE.md, data-store.md)."""
    from audit import chains
    return chains.chain_for(hit.get("mint") or hit.get("owner"),
                            hit.get("chain"))


def dormancy_of(hit: dict, trades_in_gap: int | None) -> dict:
    """`for_alert`'s dormancy check, PURE over the judge's own `recentTs`
    (the one store read, `trades_in_gap`, is the caller's). Separate so the
    card fixtures build their 💤 line and Activity row through this very
    code: a fixture that hand-wrote "longest gap 9d" beside a 33d silence
    showed what production cannot print, and hid what it did (the review).

    `prior_max_gap_sec` is its own key, never `stats.max_gap_sec`: that one
    counts THIS silence, and the Activity row printed it as an earlier one
    ("💤 Silent 41d" over "longest gap 40d")."""
    recent, ts = hit.get("recentTs") or [], hit.get("ts") or 0
    got = dormancy.assess(
        recent, ts, gap_sec=hit.get("dormantGapSec"),
        trades_in_gap=trades_in_gap,
        history_unknown=bool(hit.get("historyUnknown")),
        tx_count=hit.get("txCount"),
        tx_count_exact=hit.get("txCountExact"),
        first_tx_ts=hit.get("firstTxTs"))
    got["prior_max_gap_sec"] = dormancy.longest_before(
        recent, ts, got.get("gap_sec"))
    return got


def watch_size(hit: dict) -> str:
    """The card size this hit earns: `audit.render.watch_tier`, the ONE
    decider the card reads too -- never a second threshold here (ai/ may
    import audit/; audit/ never imports ai/). "compact" if it cannot say."""
    try:
        from audit import render as _render
        return _render.watch_tier(hit)
    except Exception as e:                              # pragma: no cover
        print("[enrich size]", type(e).__name__, str(e)[:80])
        return "compact"


def _dormant_now(hit: dict, out: dict) -> bool:
    """Dormancy evidence for THIS buy, as the potential verdict's
    `signals["dormant"]` reads it: a first buy the judge called dormant
    whose own check did not refute it (dormant, unread, or thin history --
    missing evidence is not a refutation)."""
    if hit.get("kind") == "dca" or not _is_dormant(hit.get("labels")):
        return False
    d = out.get("dormancy") or {}
    return bool(d.get("thin_history")) or d.get("classification") in (
        None, "dormant", "unknown")


def for_big_buy(hit: dict, intel: dict) -> dict:
    """What a DETAILED or FULL watch card adds to the payload (owner,
    2026-10-21: "if its 1k-5k, a lot detailed, if its 5k+ ... detailed
    analysis of that alert and simultaneosly use the wallet intellligence
    to judge if that wallet is good potential wallet etc. even if it has
    less trading history. I want my dormant wallets to be handled with
    care"), READ never built (intel.md):

      past       its earlier alerted buys, wake-ups and early winners --
                 `repo.wallet_past`, ONE round trip;
      calls      its tracked entries, `tracked_performance.calls_summary`
                 over `entry_outcomes.for_wallets`, ONE round trip, and
      calls_line the card's Calls row (`wallet_potential.calls_line`);
      potential  the verdict (`services.wallet_potential.potential`, pure).

    Two named, indexed, LIMITed reads and nothing else: no provider, no
    ledger, no `assess`, never `stored_record`. Run by `app._enrich_big` in
    ONE `asyncio.to_thread` hop per alert, before any room is sent to --
    never on the event loop, never per room -- and only when `watch_size`
    says detailed or full. `intel` is `for_alert`'s result, read and never
    modified. A failed read leaves its key out (unknown, never zero), and
    the potential verdict is computed only when `for_alert`'s verdict read
    ANSWERED (`verdict_read`), so "no record in RayTrack yet" is never a
    failed lookup."""
    try:
        if not _ready():
            return {}
        chain = _chain_of(hit)
        wallet = hit.get("owner") or ""
        if not wallet:
            return {}
        past = calls = None
        try:
            from data import repo as datarepo
            # Never this token, never this wake-up: a top-up's own first-buy
            # alert is already stored ("alerted on 1 token" of itself), and
            # a second watched leg of the same tx would read the first's
            # fresh alert as "woke 1x before" (the review, 2026-10-21).
            ts = hit.get("ts")
            woke = hit.get("wokeSec") if hit.get("kind") != "dca" else 0
            past = datarepo.wallet_past(
                chain, wallet, token=hit.get("mint") or None,
                before=(int(ts) - int(woke or 0)) if ts else None)
        except Exception as e:
            print("[enrich past]", type(e).__name__, str(e)[:80])
        try:
            from data import entry_outcomes as EO
            from data.models import norm_address as _na
            from services import tracked_performance as TP
            rows = EO.for_wallets(chain, [wallet], limit_each=CALLS_ROWS)
            if rows is not None:
                calls = TP.calls_summary(rows.get(_na(chain, wallet)) or [])
        except Exception as e:
            print("[enrich calls]", type(e).__name__, str(e)[:80])
        return big_payload(hit, intel or {}, past, calls)
    except Exception as e:
        print("[enrich big]", type(e).__name__, str(e)[:80])
        return {}


def big_payload(hit: dict, intel: dict, past: dict | None,
                calls: dict | None) -> dict:
    """`for_big_buy`'s PURE half, over what its two reads returned (None =
    the read failed): the keys a DETAIL card reads. Separate so the card
    gallery's fixtures build their payload through this very function --
    a fixture carrying a key production never sends looks finished where
    the live card does not (owner, cards judged on live Telegram).

    `potential` only when `for_alert`'s verdict read ANSWERED
    (`verdict_read`): with no answer, "no record in RayTrack yet" would be
    a failed lookup printed as a finding."""
    from services import wallet_potential as WP
    got: dict = {}
    if past is not None:
        got["past"] = past
    if calls is not None:
        got["calls"] = calls
        line = WP.calls_line(calls)
        if line:
            got["calls_line"] = line
    if (intel or {}).get("verdict_read"):
        signals = {"dormant": _dormant_now(hit, intel)}
        if past is not None:
            signals["early_winners"] = past.get("early_winners")
        word, reason = WP.potential(intel.get("verdict"), calls, signals)
        got["potential"] = {"word": word, "reason": reason}
    return got


def _trades_in_gap(hit: dict) -> int | None:
    """Meaningful trades this wallet made DURING the supposed quiet period.

    §11, and it is decisive rather than a score adjustment: trading inside the
    gap means there was no gap. Read from the trades the bot has recorded, so
    it costs a single indexed query and no provider call.

    Returns None when there is no store to ask -- which is not zero. "We did
    not look" and "it did nothing" are the distinction this whole module turns
    on, and collapsing them here would undo it.
    """
    gap = hit.get("dormantGapSec")
    wallet, chain = hit.get("owner"), _chain_of(hit)
    entry = hit.get("ts")
    if not (gap and wallet and entry) or not _ready():
        return None
    try:
        from data import engine
        from data.models import norm_address
        return engine.scalar(
            "SELECT COUNT(*) AS n FROM trades WHERE chain=? AND wallet=? "
            "AND ts>? AND ts<?",
            (chain, norm_address(chain, wallet), int(entry - gap), int(entry)),
            default=None)
    except Exception as e:                          # pragma: no cover
        print("[enrich gap trades]", type(e).__name__, str(e)[:80])
        return None


def buy_inputs(hit: dict) -> dict:
    """Translate a judge `hit` into significance.score's arguments.

    One function, because the mapping is the fiddly part: the market snapshot
    keys are `price`/`liquidity`/`volume24h`/`pairCreatedAt`, the wallet worth
    is only trustworthy when `usdKnown`, and "is this a first entry" is spelled
    two different ways by the two judges. Getting any of it wrong produces a
    plausible score from the wrong numbers, which is the worst outcome
    available here.
    """
    snap = hit.get("token") or {}
    worth_known = bool(hit.get("usdKnown"))
    worth = hit.get("usdTotal") if worth_known else (
        hit.get("solOnlyUsd") or hit.get("pricedTokensUsd"))

    # `pairCreatedAt` is milliseconds and is the POOL's creation, not the
    # token's launch. Named as such so nothing downstream can print it as an
    # age the bot did not measure.
    age_sec, basis = None, None
    created = snap.get("pairCreatedAt")
    if created:
        try:
            age_sec = max(0.0, time.time() - float(created) / 1000.0)
            basis = "time since the pool was created, not since launch"
        except (TypeError, ValueError):
            age_sec = None

    held = hit.get("heldBefore")
    prior = hit.get("priorTxs")

    # A top-up KNOWS it is not a first entry, whatever the first-buy fields
    # say. `heldBefore` and `priorTxs` are set by the first-buy judge and are
    # absent on a DCA hit, so buy significance was reporting "not read:
    # position" on every add -- about the one event where the answer is
    # certain. The position walk settles it: buys past the first mean there
    # was something to add to.
    if held is None and prior is None:
        pos = hit.get("position") or {}
        if hit.get("kind") == "dca" or (pos.get("buys") or 0) > 1:
            held = True
        elif pos.get("buys") == 1 and not pos.get("sells"):
            held = False
    return {
        "buy_usd": hit.get("buyUsd"),
        "mcap": hit.get("mcap") or snap.get("mcap"),
        "liquidity": hit.get("liquidityUsd") or snap.get("liquidity"),
        "volume24h": snap.get("volume24h"),
        "wallet_worth": worth,
        "worth_kind": "exact" if worth_known else ("floor" if worth else None),
        "held_before": held,
        "prior_txs": prior,
        "position_usd": (hit.get("position") or {}).get("valueUsd")
                        if isinstance(hit.get("position"), dict) else None,
        "token_age_sec": age_sec,
        "age_basis": basis,
    }


def _deterministic(ctx: dict) -> dict:
    """The part of the enrichment that needs no model at all.

    Everything here was computed by intel/ and is simply selected. It is what
    an alert gains from Phase 3 regardless of whether Phase 4's model layer is
    switched on -- which is most of the value, and all of the reliability.
    """
    scores = ctx.get("scores") or {}
    pnl = ctx.get("pnl") or {}
    trading = ctx.get("trading") or {}
    quality = ctx.get("data_coverage") or {}

    picked = {}
    for name in ("smart_money", "bot", "trader", "whale", "kol_like"):
        s = scores.get(name)
        if s and s.get("score") is not None:
            picked[name] = {"score": s["score"], "confidence": s["confidence"]}

    return {
        "scores": picked or None,
        "win_rate": trading.get("win_rate"),
        "graded_positions": trading.get("graded_positions"),
        "realised_usd": pnl.get("realised_usd"),
        "trade_count": trading.get("trade_count"),
        "first_funder": (ctx.get("funding") or {}).get("hops", [{}])[0].get("from")
                        if (ctx.get("funding") or {}).get("hops") else None,
        # Carried onto the card so a reader can weigh the rest of it. A win
        # rate over four positions and one over four hundred look identical
        # without this.
        "quality": quality.get("level"),
        "missing": (ctx.get("missing") or [])[:2],
    }


def for_wallet(chain: str, wallet: str, *, deep: bool = False) -> dict:
    """A full explanation, for `/walletcheck` or a dashboard panel.

    On-demand rather than realtime, so it may spend more: this is somebody
    waiting for an answer, not a card racing a webhook.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    ctx = context.build(chain, wallet)
    if not ctx.get("available"):
        return {"ok": False, "reason": ctx.get("reason") or "no data"}
    out = {"ok": True, "context": ctx, "intelligence": _deterministic(ctx)}
    if claude.configured():
        out["explanation"] = claude.explain_scores(ctx)
    return out


def compare(chain: str, a: str, b: str) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from intel import relations
    ctx_a, ctx_b = context.build(chain, a), context.build(chain, b)
    links = relations.between(chain, a, b)
    strength = relations.strength(links)
    out = {"ok": True, "a": ctx_a, "b": ctx_b, "relationship": strength}
    if claude.configured():
        out["explanation"] = claude.compare(ctx_a, ctx_b, strength)
    return out
