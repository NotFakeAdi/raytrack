"""The loop: poll the chains, judge what is new, send what qualifies.

Runs once a minute. COLLECTION IS UNCONDITIONAL -- it does not wait for
anybody to turn alerts on, and `COLLECT_CHAINS` below says why at length:
the permanent deployment record is what every later first-ever and dormancy
verdict is built from, and an hour nobody was listening is an hour of that
record that cannot be reconstructed afterwards. Only SENDING is gated, per
chat, by `/deployintel`.

This docstring used to say the opposite -- "does nothing at all unless some
chat has turned deployment intelligence on" -- which was true of the first
version and contradicted by the comment forty lines below it in this same
file. A file that disagrees with itself about its own entry condition is
worse than one that says nothing.

The two halves stay separate for the reason §2 gives. Detection is wide and
cheap and runs once per chain regardless of how many chats are listening;
enrichment is narrow and expensive and is capped per pass. One assessment is
then measured against each interested chat's own floors, so ten chats do not
cost ten enrichments of the same deployment. `_widest` decides only what to
ENRICH; every send decision, including which trigger is named, is re-derived
from the individual chat's settings.

WHAT THIS COSTS, per pass, measured in production 2026-09-10 over 26 passes:
    detection   13 calls  (one measured collect(): 5 chains, both feeds --
                the chain-wide mint scan adds eth_blockNumber + eth_getLogs
                per EVM chain, which the old figure of 7 predates)
    enrichment  ~2.5 calls per candidate, capped at MAX_ENRICH_PER_POLL
    TOTAL       43.3 mean, 30 min, 60 max
Against GeckoTerminal's ~30/min ceiling for the pool half only, which the
detection share fits inside with room for the market reads the rest of the
bot makes.
"""
from __future__ import annotations
from audit.redact import redact

import asyncio
import time

from audit import chains
from data import deploy_store, engine
from intel import deploy_disposition as disposition
from intel import deploy_priority
from intel import deployer as deployer_intel
from intel import launchpads
from intel import deploy_funnel as funnel
from intel import deploy_resolution as disposition_rs
from intel import actionability, deploy_risk, token_validation
from services import (deploy_feed, deploy_mints, deploy_intel,
                      deploy_settings, token_check)

POLL_SECONDS = 60

# How many recent passes the throughput average is taken over. Short
# enough to react to a provider slowing down, long enough that one
# empty pass does not read as a stalled queue.
RECENT_PASSES = 10
RECENT: list = []
ARRIVED: list = []

# What the worker did last pass, for /health. A feed nobody can see the state
# of is a feed that fails silently -- which is exactly how the enrichment
# budget hid 508 skipped buyers until it was instrumented.
STATE: dict = {"last_pass_ts": None, "detected": 0, "stored": 0,
               "enriched": 0, "alerted": 0, "excluded": {}, "errors": {},
               "calls": 0, "chats": 0}


# Which chains the COLLECTOR watches, independent of anyone's settings.
#
# §7 and §8: collection is always-on and cheap; alerting is user-controlled.
# Before this, `pass_once` returned immediately when no chat had /deployintel
# enabled, and only polled chains an enabled chat had asked for -- so the
# permanent deployment record had a hole for every hour nobody was listening,
# and §41 Case H ("deployment occurs while /deployintel is OFF -- raw
# deployment may still be collected") could not pass by construction.
#
# The record is what every later first-ever and dormancy verdict is built
# from, and it cannot be assembled retroactively. So the collector runs on its
# own list and the chats decide only who hears about it.
COLLECT_CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")


# What the collector will still enrich when NOBODY is listening. Small,
# because nothing will be sent -- but not zero, because a deployer resolved
# today is what makes tomorrow's first-ever verdict true rather than
# merely observed.
IDLE_ENRICH_PER_POLL = 3

# How old a queued candidate may be and still be called FRESH when the event
# is rebuilt for enrichment. Longer than the feed's own FRESH_SECONDS because
# a row that waited three passes for the budget has not become uninteresting
# -- it has become slower to reach, which is what the queue exists to make
# survivable.
#
# NOT the queue's retirement horizon, despite the name: that is
# `deploy_store.STALE_AFTER` (24h), and it is what actually removes a
# candidate from the queue. This one only sets `ev["fresh"]`. Two constants
# share the name and neither is the other; the comment used to imply this one
# decided how long a row stayed enrichable, which it never has.
STALE_AFTER = 2 * 3600


async def collect(client, *, now=None) -> dict:
    """Stage A: what was deployed. Runs whether or not anybody is listening.

    Two feeds, merged onto one row per (chain, token) by
    `deploy_store.record_deployment`:

        rpc_first_mint   chain-wide token creation, needs no pool (§1)
        gt_new_pools     new pools, which catch what the mint scan cannot

    Each row is scored for priority from local data only, so the enrichment
    budget can buy the best candidates rather than the first to arrive.
    """
    now = int(now or time.time())
    out = {"detected": 0, "stored": 0, "touched": 0, "calls": 0, "errors": {},
           "by_source": {}, "chains": 0}

    events: list[dict] = []
    pending_cursor: dict = {}
    skipped_backlog: dict = {}
    for key in COLLECT_CHAINS:
        ch = chains.get(key)
        if not ch:
            continue
        out["chains"] += 1

        # The creation scan first: it sees a launch before a pool exists, so
        # when both feeds have the token this is the one that set its time.
        if deploy_mints.supported(ch):
            res = await deploy_mints.poll(client, ch)
            out["calls"] += res.get("calls") or 0
            if res.get("error"):
                out["errors"][f"{key}:mints"] = res["error"]
            got = res.get("events") or []
            events.extend(got)
            # Held until the rows are written, below. A cursor that steps past
            # a range whose rows never landed loses those blocks for good.
            if res.get("advance_to") is not None:
                pending_cursor[key] = res["advance_to"]
            if res.get("skipped_blocks"):
                skipped_backlog[key] = res["skipped_blocks"]
            for e in got:
                src = e.get("source") or "unknown"
                out["by_source"][src] = out["by_source"].get(src, 0) + 1

        if ch.can(chains.DEPLOY_FEED):
            await asyncio.sleep(deploy_feed.PAGE_PAUSE)
            res = await deploy_feed.poll(client, ch)
            out["calls"] += res.get("calls") or 0
            if res.get("error"):
                out["errors"][f"{key}:pools"] = res["error"]
            got = res.get("events") or []
            events.extend(got)
            for e in got:
                src = e.get("source") or "unknown"
                out["by_source"][src] = out["by_source"].get(src, 0) + 1

    out["detected"] = len(events)

    # `stored` used to count every upsert that returned an id -- which is all
    # of them -- so it was always exactly equal to `detected` and said nothing.
    # The row count either side of the loop is what "new candidates" means, and
    # it is also the arrival rate the drain estimate needs.
    #
    # Bracketed by id rather than by two whole-table COUNT(*)s. Nothing ever
    # deletes a deployment -- the record is the product -- so the table only
    # grows, and on Postgres a COUNT(*) is a scan of all of it, twice a pass,
    # getting slower every day. Rows past the highest id seen before the loop
    # are exactly the rows the loop added: the same number, read from the
    # primary key.
    before = engine.scalar("SELECT MAX(id) AS n FROM deployments") or 0
    unwritten: set = set()

    for ev in events:
        # The mint feed knows the transaction that created the supply, so the
        # sender is one call away rather than three -- but even that is not
        # spent here. Priority is scored from what is already local, and the
        # deployer it looks up is whichever earlier pass resolved.
        known = deploy_store.deployer_of(ev["chain"], ev["token"])
        stats = deploy_intel.priority_stats(ev, known)
        pri = deploy_priority.score(stats)
        # A5: when this chain stops being able to name a deployer for this
        # candidate. Stamped at COLLECTION, from the chain's own log
        # lookback, so the queue can see what is about to become
        # unresolvable rather than discovering it afterwards.
        ev["resolve_by"] = disposition_rs.expires_at(
            chains.get(ev["chain"]), ev.get("detected_at"))
        # A creation verdict the scan proved from the chain's own state
        # travels with the row, so enrichment never has to ask again -- on
        # Robinhood it could not: the state is gone within minutes.
        proven = ({"creation_state": ev["creation_state"]}
                  if ev.get("creation_state") else None)
        if deploy_store.record_deployment(
                ev, proven, stage=1, priority=pri.score,
                priority_why=pri.as_dict(),
                # The venue is free on the event, so every detection gets the
                # platform it can support -- WEAK, never upgrading anything.
                # A re-poll of an already-attributed pool cannot downgrade it:
                # `record_deployment` keeps the stronger stored verdict.
                protocol=launchpads.attribute(venue=ev.get("dex"))):
            out["touched"] += 1
        else:
            # @safe swallowed a write. Do not step the cursor past a range
            # whose rows are not in the store.
            unwritten.add(ev.get("chain"))
    out["stored"] = int(engine.scalar(
        "SELECT COUNT(*) AS n FROM deployments WHERE id > ?",
        (int(before),)) or 0)

    for key, block in pending_cursor.items():
        if key in unwritten:
            out["errors"][f"{key}:cursor"] = "held; a row failed to store"
            continue
        deploy_mints.advance(key, block, note=f"{out['touched']} stored")
    for key, skipped in skipped_backlog.items():
        # Said out loud, on the pass that did it: a scan that jumped days of
        # backlog is not the same as one that read them.
        out["errors"][f"{key}:backlog"] = (
            f"{skipped:,} blocks skipped: the scan was more than "
            f"{deploy_mints.MAX_BACKLOG_SECONDS // 3600}h behind the head")
    return out


# How many times a candidate's deployer lookup may be tried in all, when a
# provider refused it. Matches `claim_for_enrichment`'s default limit, so a
# row is never parked as FAILED with no claim left to retry it.
RESOLVE_ATTEMPTS = 3


# Installed by app.py, called with (alert, trigger, deployment_id) once a
# deployment card has actually been delivered. A hook rather than an
# import: `services/` does not depend on `ops/`.
ON_SENT = None


async def pass_once(client, *, send=None, now: int | None = None,
                    helius=None) -> dict:
    """One full cycle: collect, then enrich the best of what is waiting.

    The two halves are deliberately independent. Collection runs on every
    pass; enrichment spends a bounded budget on the highest-priority rows in
    the queue, whether they arrived this minute or three passes ago (§23).
    """
    now = int(now or time.time())
    out = {"detected": 0, "stored": 0, "enriched": 0, "alerted": 0,
           "excluded": {}, "errors": {}, "calls": 0, "chats": 0,
           "queued": 0, "failed": 0, "by_source": {},
           # §3/§4: why nothing was sent, at both levels.
           "dispositions": {}, "per_chat": {}, "chat_rejections": {},
           # §5: attempts and outcomes kept apart from each other.
           # §B5: what each tier actually processed, so the economics are
           # visible rather than inferred from the total.
           "tier2": 0, "tier3": 0, "cheap_rejected": 0,
           "send_attempts": 0, "send_success": 0, "send_failure": 0,
           "send_skipped": 0, "send_failure_reasons": [],
           "duplicate_suppressed": 0, "stale_retired": 0,
           # §2/§9: what the token validation and the risk gate did.
           "validated": 0, "risk_blocked": 0, "intel_only": 0,
           "tradeability": {}, "risk_levels": {}, "actionability": {},
           "touched": 0, "enrich_seconds": 0.0,
           # Deployer lookups a provider refused, sent back for another try
           # rather than closed as "could not be identified".
           "retry_scheduled": 0,
           # Funding traces this pass, split the way the score splits them:
           # a funder found, a search that found none, and a search that
           # could not be completed -- which is not "unfunded".
           "funding": {"traced": 0, "found": 0, "no_funder": 0,
                       "not_searched": 0}}

    # --- Stage A: always-on -------------------------------------------
    got = await collect(client, now=now)
    for k in ("detected", "stored", "touched", "calls"):
        out[k] += got.get(k) or 0
    out["errors"].update(got.get("errors") or {})
    out["by_source"] = got.get("by_source") or {}

    chats = deploy_settings.enabled_chats()
    out["chats"] = len(chats)

    # --- Stage B: bounded, prioritised, resumable ----------------------
    # The widest settings any listening chat has, used for the ONE assessment
    # per deployment. Filters are unioned permissively -- a filter is applied
    # per chat afterwards, and excluding here on the strictest chat's behalf
    # would hide a deployment from a chat that wanted it.
    #
    # With nobody listening it is still worth enriching a little: the record
    # is the product, and a deployer resolved today is what makes tomorrow's
    # first-ever verdict true. Bounded far lower, because nothing will be sent.
    widest = _widest(chats) if chats else deploy_settings.defaults()
    budget = (deploy_intel.MAX_ENRICH_PER_POLL if chats
              else IDLE_ENRICH_PER_POLL)

    # Retired BEFORE the claim, so the count is the number retired THIS PASS.
    # `out["stale_retired"]` used to be assigned the queue's total STALE row
    # count -- a cumulative figure wearing a per-pass name, which could only
    # ever go up and read as though one pass had retired thousands of rows.
    # `claim_for_enrichment` retires too; calling it first means that one finds
    # nothing left, which is what idempotent means here.
    out["stale_retired"] = deploy_store.retire_stale(now=now)

    # Judged in bulk, before a single slot is spent on them.
    #
    # Measured live: 13 of 36 claimed candidates -- 36% of the budget -- were
    # dismissed by `free_exclusion` before any provider call, while 6,025
    # rows already past the freshness window waited in the queue to do the
    # same thing again. Each of those was a slot a real candidate did not
    # get, on a queue growing 26 a minute.
    #
    # The verdicts are the ones `free_exclusion` would have reached, applied
    # where they cost one UPDATE instead of one claim. Nothing is discarded:
    # the row keeps its evidence and leaves the queue FILTERED with its
    # reason, which is what the funnel and the unresolved view read.
    out["free_swept"] = deploy_store.sweep_free_rejections(
        fresh_within=STALE_AFTER, min_liq_usd=deploy_feed.MIN_LIQ_USD,
        now=now)
    # A chain whose resolver host is parked cannot be served this pass, and
    # a candidate claimed into that refusal spends a slot and one of its
    # three attempts to learn what the cooldown already knew. Measured
    # 2026-09-12: 84 of 288 assessed candidates came back
    # PROVIDER_RATE_LIMITED, and production had skipped 1,594 calls that way.
    parked = tuple(c for c in COLLECT_CHAINS
                   if deployer_intel.cooling_for_chain(c) > 0)
    out["parked_chains"] = list(parked)
    out["parked_skipped"] = 0
    # The pass's own clock, not the wall clock: `last_attempt` is written from
    # it and the retry backoff is measured against it, so a pass that took a
    # few seconds must not make its own retries look a few seconds younger.
    claimed = deploy_store.claim_for_enrichment(limit=budget,
                                                skip_chains=parked, now=now)
    out["queued"] = len(claimed)

    # §A2: the provider's launchpad label, read for the CLAIMED Solana rows
    # that do not have one yet. The pool feed never carried it -- every live
    # event arrived with launchpad=None -- so `attribute()` had only ever run
    # on creation programs, and Jupiter Studio, which has no program, could
    # never be attributed at all. One batched read per eight mints on a
    # provider already in use (the batch size is the one `market` measured),
    # on at most `budget` rows a pass: five calls, not one per detection.
    want = [r["token"] for r in claimed
            if r.get("chain") == "solana" and not r.get("launchpad_label")]
    out["labels_fetched"] = 0
    if want:
        try:
            from audit import market as _market
            got = await _market.jupiter_markets(client, want)
            for r in claimed:
                lab = (got.get(r["token"]) or {}).get("launchpad")
                if lab:
                    r["launchpad_label"] = lab
                    out["labels_fetched"] += 1
        except Exception as e:                               # noqa: BLE001
            # A label is evidence we did not get, never a reason to stop.
            out["errors"]["launchpad_labels"] = f"{type(e).__name__}"

    # The host usually parks PARTWAY through a pass: the first Solana
    # candidate takes the 429 and every one after it in the same batch would
    # be refused locally, having asked nobody. Handing those rows straight
    # back cost more than it saved -- measured on production, enrichment fell
    # from 32.6 to 17.4 a pass because the slot returned to the queue and
    # nothing refilled it. The cooldown is 15 seconds and a pass runs for 20
    # to 60, so a parked row goes to the BACK of this pass's list instead,
    # once. By the time it comes round again the host has usually reopened
    # and it gets the real lookup it was claimed for; if it is still parked,
    # only then does it go back to the queue with its attempts intact.
    pending = list(claimed)
    deferred: set = set()
    out["topped_up"] = 0
    while pending:
        row = pending.pop(0)
        if deployer_intel.cooling_for_chain(row["chain"]) > 0:
            if row["id"] not in deferred and pending:
                deferred.add(row["id"])
                pending.append(row)
                continue
            deploy_store.release(row["id"])
            out["parked_skipped"] += 1
            # ...and the slot goes to a candidate on a chain that CAN answer,
            # which is the half the cooldown's docstring promised and neither
            # release nor deferral delivered: 13 of every 36 slots were being
            # handed back, so enrichment ran at 19 a pass against a budget of
            # 36 while arrivals climbed to 37 a minute and the queue grew.
            # Bounded by the budget, so a pass can never assess more than it
            # claimed however long a host stays parked.
            if out["topped_up"] < budget:
                spare = deploy_store.claim_for_enrichment(
                    limit=1, now=now, skip_chains=tuple(
                        c for c in COLLECT_CHAINS
                        if deployer_intel.cooling_for_chain(c) > 0))
                out["topped_up"] += len(spare)
                pending.extend(spare)
            continue

        # `tradeable` and `fresh` are DERIVED, not stored -- the feed computed
        # them at poll time from fields that never reach the table. Rebuilding
        # the event from the row without them made every claimed candidate
        # look untradeable, so a $3.1M pool was dismissed as having no
        # liquidity. Recomputed here from the same thresholds the feed uses,
        # rather than adding two columns that would then have to be kept true.
        ts = row.get("deployed_at") or row.get("detected_at")
        age = (now - int(ts)) if ts else None
        ev = {"chain": row["chain"], "token": row["token"],
              "pool": row.get("pool"), "symbol": row.get("symbol"),
              "name": row.get("name"), "source": row.get("source"),
              "kind": row.get("kind"), "liq_usd": row.get("liq_usd"),
              "fdv_usd": row.get("fdv_usd"),
              "deploy_tx": row.get("deploy_tx"),
              # A2: the facts detection captured, carried back onto the event
              # so enrichment never has to rediscover them. Without these the
              # rebuilt event lost the block and the mint count, and the
              # exact-transaction route could not run at all.
              "block": row.get("deploy_block"),
              "mint_to": row.get("mint_to"),
              "mint_logs": row.get("mint_logs"),
              # The free creation evidence, carried back for the same reason
              # `mint_logs` is: without it the rebuilt event cannot tell
              # routine minting from a launch, and the claim path would spend
              # the explorer call the sweep already knows it can skip.
              "mint_txs": row.get("mint_txs"),
              "mint_blocks": row.get("mint_blocks"),
              # §A3: the free rejection reads this. Without it on the rebuilt
              # event, every established token would be enriched again.
              "mint_windows": row.get("mint_windows"),
              # §C2: the venue and provider label, carried back so a claimed
              # candidate is attributed on everything detection saw.
              "dex": row.get("venue"),
              "launchpad": row.get("launchpad_label"),
              "first_mint_tx": row.get("first_mint_tx"),
              "creation_state": row.get("creation_state"),
              "resolve_by": row.get("resolve_by"),
              "deployed_at": row.get("deployed_at"),
              "detected_at": row.get("detected_at"),
              "age_seconds": age,
              "tradeable": (row.get("liq_usd") or 0) >= deploy_feed.MIN_LIQ_USD,
              # A queued row is by definition not brand new -- it waited for
              # the budget. Freshness is judged against the ALERT window in
              # `deploy_intel`, so what matters here is only that a row which
              # waited is not thrown away for having waited.
              "fresh": age is None or age <= STALE_AFTER}
        started = time.monotonic()
        try:
            a = await deploy_intel.assess(client, ev, widest, now=now,
                                          helius=helius)
            out["enrich_seconds"] += time.monotonic() - started
        except Exception as e:                       # noqa: BLE001
            # §36: a provider failing is not "no deployment". The row keeps
            # its raw facts and its attempt count, and comes back later.
            deploy_store.mark(row["id"], deploy_store.FAILED,
                              error=f"{type(e).__name__}: {redact(e)[:120]}")
            out["failed"] += 1
            out["dispositions"][disposition.ENRICH_FAILED] = \
                out["dispositions"].get(disposition.ENRICH_FAILED, 0) + 1
            continue

        out["calls"] += a.get("calls") or 0
        if a.get("stage", 1) >= 3:
            out["enriched"] += 1
        fund = a.get("funding")
        if isinstance(fund, dict):
            fo = out["funding"]
            fo["traced"] += 1
            if fund.get("funder"):
                fo["found"] += 1
            elif fund.get("searched"):
                fo["no_funder"] += 1
            else:
                fo["not_searched"] += 1
        code = (a.get("excluded") or (None,))[0]
        if code:
            out["excluded"][code] = out["excluded"].get(code, 0) + 1
            if code in ("ESTABLISHED_TOKEN", "NOT_TRADEABLE", "STALE"):
                out["cheap_rejected"] += 1
        tier = a.get("tier")
        if tier == 3:
            out["tier3"] += 1
        elif tier == 2:
            out["tier2"] += 1

        # A provider refusing is not a verdict. A rate-limited or failed
        # deployer lookup was stored FILTERED as NO_DEPLOYER -- final -- though
        # `deploy_resolution.RETRYABLE` exists for exactly this and the RPC
        # cooldown's own docstring said the candidate "is retried". It never
        # was: every candidate claimed inside a 15-second cooldown became a
        # permanent "could not be identified".
        #
        # Decided BEFORE the row is written: `record_deployment(excluded=...)`
        # stores FILTERED and status only moves forward, and a stamped
        # exclusion would outlive a later successful retry. So a retried row
        # keeps its resolution state and no exclusion, as FAILED -- the queue's
        # existing retry path: backoff from 15 minutes, bounded by the claim's
        # attempt limit, still inside the 2-hour freshness window. A history
        # too deep to page is a real limit, not a refusal, and stays final.
        res_ = a.get("resolution") or {}
        state_ = res_.get("resolution") or disposition_rs.classify(
            res_.get("reason"))
        # A provider's refusal only. RETRYABLE also holds PENDING -- "not
        # tried yet" -- which is not a refusal, and an assessment that came
        # back with no resolution at all must not be re-queued as one.
        retry_ = (code == "NO_DEPLOYER"
                  and state_ in (disposition_rs.RATE_LIMITED,
                                 disposition_rs.PROVIDER_ERROR)
                  and int(row.get("attempts") or 0) + 1 < RESOLVE_ATTEMPTS)
        dep_id = deploy_store.record_deployment(
            ev, a.get("resolution"),
            excluded=None if retry_ else a.get("excluded"),
            stage=a.get("stage", 1),
            status=deploy_store.FAILED if retry_ else None,
            protocol=a.get("protocol")) or row["id"]
        if a.get("excluded"):
            # Stamped before it leaves, exactly like a candidate that survives.
            #
            # It was not, and `assessed_at` is what the diagnostic uses to tell
            # a row it can explain from a row written before the assessment
            # columns existed. So every excluded candidate was reported as an
            # unassessed legacy row: 66 of the last 100 live, when in fact all
            # 66 had been assessed minutes earlier and their verdict -- STALE
            # or NO_DEPLOYER -- was the most useful thing in the panel.
            xcode, xwhy = disposition.candidate(a, enabled_chats=len(chats))
            deploy_store.record_assessment(dep_id, a, xcode, xwhy, now=now)
            if retry_:
                deploy_store.mark(dep_id, deploy_store.FAILED,
                                  error=f"{code}: {state_}")
                out["retry_scheduled"] += 1
                continue
            deploy_store.mark(dep_id, deploy_store.FILTERED, error=code)
            continue
        deploy_store.mark(dep_id, deploy_store.ENRICHED)

        # What happened to the CANDIDATE, before anybody's settings. Recorded
        # for every enriched row, so `enriched: 12, alerted: 0` is a sentence
        # rather than a mystery (§3).
        code, why = disposition.candidate(a, enabled_chats=len(chats))
        out["dispositions"][code] = out["dispositions"].get(code, 0) + 1
        # ...and persisted on the row, not only counted in this pass's totals.
        # The counters die with the process; the diagnostic reads the store.
        deploy_store.record_assessment(dep_id, a, code, why, now=now)

        # §13: how far this deployment got, before any chat's policy applies.
        deploy_store.record_funnel(
            dep_id,
            funnel.INTELLIGENCE_READY
            if (a.get("score") or {}).get("value") is not None
            else funnel.DEPLOYER_RESOLVED, why)

        # The token validation is computed ONCE per deployment, and only for a
        # candidate at least one chat would otherwise alert on. It costs two
        # provider calls, and a token nobody was going to be told about is not
        # worth spending them on -- which is also why it sits here rather than
        # in `assess`, where it would run 36 times a minute instead of twice.
        validation = risk = None

        sent_any = False
        for c in chats:
            # Per chat, independently. `widest` decided what to ENRICH; it
            # must not decide what to send, which is the §4 conflation --
            # two chats can legitimately disagree about the same candidate.
            #
            # Including which trigger this is. `a["trigger"]` was named under
            # the union of every chat's triggers and is the first match in
            # priority order, so a launch that is both dormant and rich was
            # stamped `dormant_deploy` and a chat with dormant off but rich on
            # got TRIGGER_DISABLED for a card it had asked for. Re-named here
            # from what enrichment already resolved -- arithmetic, not a
            # second assessment.
            trigger = deploy_intel.trigger_for(a, c["settings"])
            dup = bool(trigger) and deploy_store.already_alerted(
                dep_id, c["chat_id"], trigger)
            verdict, why = disposition.for_chat(a, c["settings"],
                                                already_sent=dup,
                                                trigger=trigger)
            key = f"chat:{c['chat_id']}"
            out["per_chat"].setdefault(key, {})
            out["per_chat"][key][verdict] = \
                out["per_chat"][key].get(verdict, 0) + 1
            if verdict != disposition.WOULD_ALERT:
                out["chat_rejections"][verdict] = \
                    out["chat_rejections"].get(verdict, 0) + 1
                if verdict == disposition.DUPLICATE:
                    out["duplicate_suppressed"] += 1
                continue

            # --- §2/§3: can this token actually be traded? ----------------
            #
            # Everything above judged the DEPLOYER. Nothing has yet asked
            # whether the thing it launched can be bought and sold, and those
            # are separate questions -- which is exactly how a 98/100 came to
            # be printed over a token with no exit.
            if validation is None:
                try:
                    validation = await token_check.validate(
                        client, ev, resolution=a.get("resolution"),
                        helius=helius)
                except Exception as e:                       # noqa: BLE001
                    # A check that fell over is UNKNOWN, never a pass. The
                    # gate then treats it as unproven rather than as clearance,
                    # which is the one invariant this whole pass turns on.
                    validation = token_validation.empty(
                        ev.get("chain"), token_validation.PROVIDER_UNAVAILABLE)
                    validation["tradeability"]["quote_error"] = (
                        f"{type(e).__name__}: {redact(e)[:80]}")
                risk = deploy_risk.assess(validation, event=ev)
                state = validation["tradeability"]["state"]
                out["validated"] += 1
                out["tradeability"][state] = out["tradeability"].get(state, 0) + 1
                out["risk_levels"][risk["risk_level"]] =                     out["risk_levels"].get(risk["risk_level"], 0) + 1
                deploy_store.record_validation(dep_id, validation, risk)
                deploy_store.record_funnel(dep_id, funnel.SECURITY_CHECKED,
                                           risk["risk_level"])
            a["validation"], a["risk"] = validation, risk
            # Flattened here, in services/, because `audit/` imports
            # nothing from `intel/` and the card must not be the place
            # that breaks the one layering rule this package has.
            a["validation_view"] = token_validation.card_view(
                validation, risk)

            policy = c["settings"].get("risk") or {}
            allowed, code, rwhy = deploy_risk.gate(risk, validation, policy)

            # §5. What RayTrack is TELLING you, which is not the same as what
            # it found. A verified route on a chain that can verify is
            # actionable; an unverified one on that same chain is a real gap
            # and is held back; a chain with no quote path at all is
            # intelligence-only and says so rather than being dressed as a
            # trade. `SIGNAL 98 · TRADEABLE: not checked` was accurate in
            # every field and told an operator nothing about what to do.
            mode, mcode, mwhy = actionability.decide(
                validation, risk, policy, chain=ev.get("chain"),
                gate_ok=allowed, gate_code=code, gate_why=rwhy)
            a["actionability"] = actionability.summary(mode)
            a["actionability"]["why"] = mwhy
            out["actionability"][mode] = out["actionability"].get(mode, 0) + 1
            deploy_store.record_actionability(dep_id, mode, mcode, mwhy)

            if not actionability.will_send(mode, policy):
                # §6: nothing is discarded. The deployment, the deployer, the
                # score, the validation and the risk are all already stored --
                # this decides DELIVERY, and only delivery.
                out["per_chat"][key].pop(verdict, None)
                out["per_chat"][key][mcode] =                     out["per_chat"][key].get(mcode, 0) + 1
                out["chat_rejections"][mcode] =                     out["chat_rejections"].get(mcode, 0) + 1
                if mode == actionability.BLOCKED:
                    out["risk_blocked"] += 1
                else:
                    out["intel_only"] += 1
                deploy_store.record_funnel(dep_id, funnel.RISK_GATE_PASSED
                                           if allowed else funnel.SIGNAL_PASSED,
                                           mwhy)
                continue
            deploy_store.record_funnel(dep_id, funnel.ACTIONABILITY_PASSED, mwhy)

            if not allowed:
                # BLOCKED, not dismissed. The deployment, the deployer, the
                # score and this validation are all already in the store --
                # §16 is explicit that gating the alert must not discard the
                # intelligence, because they are two different products.
                out["per_chat"][key].pop(verdict, None)
                out["per_chat"][key][code] = out["per_chat"][key].get(code, 0) + 1
                out["chat_rejections"][code] = (
                    out["chat_rejections"].get(code, 0) + 1)
                out["risk_blocked"] += 1
                deploy_store.record_funnel(dep_id, funnel.SIGNAL_PASSED, rwhy)
                continue
            deploy_store.record_funnel(dep_id, funnel.RISK_GATE_PASSED, rwhy)

            out["send_attempts"] += 1
            result, err = await _send_one(send, c["chat_id"], a, dep_id,
                                          trigger)
            if result == SEND_OK:
                out["send_success"] += 1
                out["alerted"] += 1
                sent_any = True
                deploy_store.record_funnel(dep_id, funnel.SENT, "delivered")
                # The notification layer, AFTER delivery and only on
                # delivery. A launch the risk gate blocked or the
                # actionability gate held back never reaches here, so
                # routing cannot alert on something this worker decided
                # not to send.
                if ON_SENT is not None:
                    try:
                        ON_SENT(a, trigger, dep_id)
                    except Exception as e:                   # noqa: BLE001
                        # `redact`, not `str`. A provider key can be in
                        # an exception message, and this module is on the
                        # list a test checks for exactly that.
                        print("[deploy.on_sent]", type(e).__name__,
                              redact(e)[:120])
            elif result == SEND_FAILED:
                # NOT counted as an alert. This is the whole point of §5: a
                # Telegram failure used to increment `alerted` exactly as a
                # delivered card did.
                out["send_failure"] += 1
                out["send_failure_reasons"].append(err)
                out["chat_rejections"][disposition.SEND_FAILED] = \
                    out["chat_rejections"].get(disposition.SEND_FAILED, 0) + 1
            else:
                out["send_skipped"] += 1
        if sent_any:
            deploy_store.mark(dep_id, deploy_store.ALERTED)

    # Recent throughput, measured. A drain estimate that divides the backlog
    # by a hardcoded budget describes the config, not the system -- §1E asks
    # for the rate the passes actually achieved.
    RECENT.append(out["enriched"])
    del RECENT[:-RECENT_PASSES]
    rate = (sum(RECENT) / len(RECENT)) if RECENT else 0.0
    # ARRIVALS is measured the same way, over the same window. Without it the
    # drain estimate answers "how long if nothing else arrives" -- which read
    # 311 minutes in production while the backlog grew every one of them.
    ARRIVED.append(out["stored"])
    del ARRIVED[:-RECENT_PASSES]
    arate = (sum(ARRIVED) / len(ARRIVED)) if ARRIVED else 0.0
    per_min = 60.0 / max(1, POLL_SECONDS)
    out["throughput_per_pass"] = round(rate, 2)
    out["arrivals_per_pass"] = round(arate, 2)
    out["queue"] = deploy_store.queue_health(
        now=now, throughput=rate * per_min, arrivals=arate * per_min,
        # So the panel can say how many rows will be excluded as STALE the
        # moment they are claimed. `data/` must not import this constant, and
        # it is this module's window, not the store's retirement horizon.
        fresh_within=STALE_AFTER)
    out["stale_total"] = out["queue"].get("STALE", 0)

    STATE.update(out)
    STATE["last_pass_ts"] = now
    return out


def _widest(chats: list[dict]) -> dict:
    """One settings dict permissive enough to assess for every listening chat.

    Thresholds take the LOWEST any chat set, so a deployment is never
    discarded before the chat with the lowest floor gets to see it. Filters
    take the loosest for the same reason -- the per-chat check afterwards is
    what actually enforces each room's choices.
    """
    base = deploy_settings.defaults()
    base["triggers"] = {k: any(c["settings"]["triggers"].get(k)
                               for c in chats) for k in deploy_settings.TRIGGERS}
    base["filters"] = {k: all(c["settings"]["filters"].get(k)
                              for c in chats) for k in deploy_settings.FILTERS}
    th = {}
    for k in deploy_settings.THRESHOLDS:
        vals = [float(c["settings"]["thresholds"].get(k) or 0) for c in chats]
        th[k] = min(vals) if vals else base["thresholds"][k]
    base["thresholds"] = th
    return base


# What a send attempt actually did. Returned rather than swallowed, because
# the previous version caught the Telegram exception, logged it, and returned
# None -- and the caller then did `out["alerted"] += 1` regardless. A failed
# send was indistinguishable from a delivered card in every number we had.
SEND_OK = "sent"
SEND_FAILED = "failed"
SEND_SKIPPED = "skipped"


async def _send_one(send, chat_id, a: dict, dep_id: int,
                    trigger: str) -> tuple[str, str | None]:
    """Render, send, and freeze what the scorer knew (§33).

    Returns (result, error). The alert row is written EITHER WAY -- what we
    concluded is worth keeping even when Telegram refused it -- but the row
    carries `message_id=None` on a failure, which is how a later pass can tell
    a delivered card from a recorded one.
    """
    from audit import render
    ev, res = a.get("event") or {}, a.get("resolution") or {}
    fund, sc = a.get("funding") or {}, a.get("score") or {}
    hist = a.get("history") or {}
    text = render.deploy_alert(a)
    kb = render.deploy_keyboard(a)

    mid, result, err = None, SEND_OK, None
    if send is None:
        result = SEND_SKIPPED
    else:
        try:
            mid = await send(chat_id, text, kb)
            # `tg()` RETURNS {"ok": false, ...} on a refusal rather than
            # raising, so an exception handler alone never sees a rejected
            # message. The same bug cost the follow-up worker a week of
            # silently dropped updates; checked here for the same reason.
            if isinstance(mid, dict):
                if mid.get("ok") is False:
                    result, err = SEND_FAILED, str(
                        mid.get("description") or "telegram refused")
                    mid = None
                else:
                    mid = ((mid.get("result") or {}).get("message_id")
                           if mid.get("result") else mid.get("message_id"))
            if mid is None:
                # A callback that returned nothing did not deliver anything.
                #
                # The dict branch above only fires for a callback that hands
                # back the RAW Telegram response. The one production actually
                # passes -- `app._send_deploy_card` -- unwraps it first:
                #
                #     return ((r or {}).get("result") or {}).get("message_id")
                #
                # and on a refusal `r` is {"ok": false, "description": ...},
                # so `result` is absent and it returns None. `isinstance(None,
                # dict)` is False, no exception was raised, and every refused
                # card was therefore counted as delivered: `send_success += 1`,
                # `alerted += 1`, and the row marked ALERTED. That is the exact
                # §5 accounting bug the dict check was written to close, still
                # open through the only callback that matters. Telegram does
                # not deliver a message without giving it an id, so no id is a
                # failure whichever shape the callback returns.
                result, err = SEND_FAILED, (err or "no message id returned")
        except Exception as e:                               # noqa: BLE001
            result, err = SEND_FAILED, f"{type(e).__name__}: {redact(e)[:100]}"
            print("[deployintel send]", err)

    deploy_store.record_alert(
        dep_id, chain=ev.get("chain"), token=ev.get("token"), chat_id=chat_id,
        trigger=trigger, score=sc.get("value"), band=sc.get("band"),
        deployer=res.get("deployer"), deployer_worth=a.get("worth"),
        funder=fund.get("funder"), funder_worth=fund.get("funder_worth"),
        funding_usd=fund.get("usd"), funding_gap_s=fund.get("gap_seconds"),
        dormancy_days=hist.get("gap_days"),
        dormancy_conf=hist.get("confidence"),
        prior_deploys=hist.get("prior_deploys"),
        evidence={"why": sc.get("why"), "axes": sc.get("axes"),
                  "missing": sc.get("missing"),
                  "classification": hist.get("classification"),
                  "deployer_quality": res.get("quality"),
                  "deployer_via": res.get("via"),
                  "source": ev.get("source"),
                  "send_result": result, "send_error": err},
        quality=res.get("quality"), message_id=mid)

    # And into the ONE gradeable alert ledger (.200). `deployment_alerts` is
    # the deployment pipeline's own record and has no horizon schedule and no
    # join to `alert_performance`, so every deployment alert this bot has ever
    # sent was ungraded -- the outcome half of the loop simply did not exist
    # for them, while every buy alert has been measured since `.138`.
    # `repo.record_alert` schedules the horizons itself, so this is the whole
    # of the wiring.
    #
    # Only a SENT alert: grading a card Telegram refused would measure a
    # prediction nobody received, which is worse than not measuring it. The
    # trigger figures stay NULL when the event did not carry them -- a
    # pct_change computed against a fabricated trigger looks like a
    # measurement and is not one.
    if result == SEND_OK:
        try:
            from data import repo as _repo
            _repo.record_alert(
                ev.get("chain"), ev.get("token"), "deployment",
                symbol=ev.get("symbol"), chat_id=chat_id, message_id=mid,
                trigger_mcap=ev.get("fdv_usd"),
                trigger_liquidity=ev.get("liq_usd"),
                payload={"trigger": trigger, "score": sc.get("value"),
                         "band": sc.get("band"),
                         "deployer": res.get("deployer"),
                         "source": ev.get("source")})
        except Exception as e:                               # noqa: BLE001
            # redact, like every other sink in this module: an exception from
            # the store can carry a URL a key was in.
            print("[deployintel grade]", type(e).__name__, redact(e)[:100])
    return result, err


# THERE IS NO LOOP IN THIS MODULE, DELIBERATELY.
#
# There used to be a `worker(client_factory, send)` here: a second
# once-a-minute loop calling `pass_once`, with nothing anywhere importing or
# starting it. `app.deployintel_worker` is and always was the live one, and it
# opens its own client because it also needs a Helius client for the Solana
# wealth read, which a generic `client_factory` cannot supply.
#
# A dead loop beside a live one is not free. It drifted -- it carried its own
# copy of the "is anyone listening" gate long after the live path stopped
# gating on that -- and anyone wiring it up "because it looks like the entry
# point" would have had two loops claiming from the same queue and two chances
# to send the same card. `test_there_is_exactly_one_deployment_loop` fails if a
# second one reappears.
#
# `pass_once` is the entry point. Call it from a loop you own.


def health() -> dict:
    """What the last pass did, for /health."""
    return dict(STATE)
