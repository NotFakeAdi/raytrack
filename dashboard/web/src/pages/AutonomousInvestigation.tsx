// One investigation, end to end: why the engine looked, what it found, what
// changed while it watched, and what it decided.
//
// This is the page the whole subsystem is answerable on. "Why did the bot
// alert on this?" and "why did it NOT?" are the same question asked from two
// sides, and both are answered here in the engine's own order -- trigger,
// evidence, change, decision -- from stored rows. Nothing on this page calls
// a provider: a fact the investigation never recorded reads as UNKNOWN or NOT
// MEASURED, never as a zero and never as an absence of the thing itself.
//
// The timeline is the spine, and it is the CHECKPOINTS the worker already
// wrote -- never a diff computed here. A "what changed" answered by comparing
// today's reading against today's reading renders as "no changes" every time,
// which is the bug `services/scan_diff.py` records.
//
// Two reads, not one. The detail route owns the investigation; relationships
// belong to `wallet_intel` and are fetched only for a wallet subject, because
// asking the relationship reader about a pool address is a question it cannot
// answer and a request nobody needed.

import { Link, useParams } from "react-router-dom";
import { useCrumbName } from "../components/Breadcrumbs";
import { usePeek } from "../components/QuickView";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Copy, Field, Freshly, Metric, Panel, Table, WalletLink,
  ago, explorer, num, pct, price, short, stamp, usd,
} from "../lib/ui";
import {
  API, AUTO, Cost, DataFlag, Decision, InvestigationState, NextCheck, Subject,
  words, type EventRow, type Horizon, type InvestigationRow, type OutcomeDoc,
  type RelationRow,
} from "./AutonomousCommon";

/**
 * A timeline row's dot colour, borrowed from the colours the wallet page
 * already uses for the same ideas: something observed is blue, something
 * opened is the accent, a change is amber, a closure is the second accent, a
 * failure is red. A checkpoint kind with no entry gets the neutral dot rather
 * than a colour implying a meaning it does not have.
 */
const DOT: Record<string, string> = {
  TRIGGER: "observation",
  OBSERVATION: "observation",
  CHECK: "observation",
  EVIDENCE: "position_opened",
  EVIDENCE_FOUND: "position_opened",
  CHANGE: "status",
  DECISION: "position_closed",
  ALERT: "alert",
  OUTCOME: "relationship",
  ERROR: "sell",
  FAILED: "sell",
};

interface Checkpoint {
  id: number;
  ts: number;
  kind: string;
  summary: string | null;
  changed: unknown;
  snapshot: unknown;
  cost: number | null;
}

interface Detail {
  investigation: InvestigationRow;
  trigger_event: EventRow | null;
  timeline: Checkpoint[];
  timeline_truncated: boolean;
  what_changed: unknown;
  what_changed_state: string;
  what_changed_why: string | null;
  decision: {
    decision: string | null;
    why: string | null;
    at: number | null;
    alert_id: number | null;
    state: string;
  };
  next_check_at: number | null;
  cost: { spent: number | null; budget: number | null;
          remaining: number | null; unit: string };
  outcome: OutcomeDoc;
  data_state: string;
}

interface Relations {
  rows: RelationRow[];
  total: number;
  total_is_floor: boolean;
  scope: string;
  basis: string;
  data_state: string;
  why: string | null;
}

/** A decoded JSON blob as rows, without pretending to know its shape.
 *  A scalar becomes a field; anything nested keeps its JSON, because
 *  inventing a rendering for a structure the worker owns is how a page comes
 *  to show a different fact from the one that was stored. */
function Blob({ value, empty }: { value: unknown; empty: string }) {
  if (value === null || value === undefined)
    return <p className="empty">{empty}</p>;
  if (typeof value !== "object")
    return <p className="lead-line">{String(value)}</p>;
  const entries = Object.entries(value as Record<string, unknown>);
  if (!entries.length) return <p className="empty">{empty}</p>;
  return (
    <>
      {entries.map(([k, v]) => (
        <Field
          key={k}
          label={words(k)}
          value={
            v === null || v === undefined ? (
              // A recorded null is a recorded UNKNOWN, not a zero and not an
              // absence of the thing it names.
              <DataFlag state="UNKNOWN" />
            ) : typeof v === "object" ? (
              <details>
                <summary className="small muted">
                  {Array.isArray(v) ? `${v.length} items` : "detail"}
                </summary>
                <code className="small">{JSON.stringify(v, null, 1)}</code>
              </details>
            ) : typeof v === "boolean" ? (
              <Badge tone={v ? "ok" : "muted"}>{v ? "yes" : "no"}</Badge>
            ) : (
              String(v)
            )
          }
        />
      ))}
    </>
  );
}

export default function AutonomousInvestigation() {
  const { id = "" } = useParams();
  const [, peek] = usePeek();
  const live = useLive<Detail>(`${API}/investigations/${id}`, {
    interval: REFRESH.steady,
    skip: !id,
  });
  const inv = live.data?.investigation;
  const isWallet = (inv?.entity_type ?? "").toUpperCase() === "WALLET";

  // The relationship reader is a WALLET reader. Asking it about a pool or a
  // token would be a request that cannot answer, so it is skipped rather than
  // sent and its panel says why instead of showing an empty table.
  const rel = useLive<Relations>(
    `${API}/relationships?chain=${inv?.chain ?? ""}&wallet=${inv?.entity_id ?? ""}&limit=25`,
    { interval: REFRESH.slow, skip: !isWallet || !inv?.chain || !inv?.entity_id },
  );

  useCrumbName(`${AUTO}/investigations/${id}`,
               inv ? short(inv.entity_id, 6, 4) : null);

  return (
    <>
      <div className="page-head">
        <h1>{inv ? short(inv.entity_id, 8, 6) : `Investigation #${id}`}</h1>
        <span className="sub">
          {inv ? (
            <>
              <Chain chain={inv.chain} /> {words(inv.entity_type, "subject")} ·
              investigation #{inv.id}
            </>
          ) : (
            "Why the engine looked, what it found, and what it decided"
          )}
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={12}>
        {(x) => {
          // THE ROUTE RETURNS A FLAT DOCUMENT AND THIS PAGE WAS WRITTEN
          // AGAINST NESTED OBJECTS, so every open read `.decision` off
          // `undefined` and crashed to the error boundary -- the detail
          // page for the whole autonomous subsystem, unopenable, for as
          // long as it has existed.
          //
          // Normalised once here rather than at the twenty call sites
          // below, and tolerant of BOTH shapes: the flat keys are the
          // route's published contract and nothing else should have to
          // change for this page to work.
          const doc = x as unknown as Record<string, unknown>;
          const i = (x.investigation ?? doc) as InvestigationRow;
          const t = (x.trigger_event ?? doc.trigger ?? null) as EventRow | null;
          const decision = (typeof doc.decision === "object" && doc.decision
            ? doc.decision
            : {
                decision: (doc.decision as string) ?? null,
                why: (doc.decision_why as string) ?? null,
                at: (doc.decided_at as number) ?? null,
                alert_id: (doc.alert_id as number) ?? null,
                // Not "no decision yet" dressed as a reading: an
                // investigation that has not decided is NOT APPLICABLE
                // on this axis, which is the §18 word for it.
                state: doc.decision ? "CURRENT" : "NOT APPLICABLE",
              }) as Detail["decision"];
          const budget = doc.cost_budget as number | null | undefined;
          const spent = doc.cost_spent as number | null | undefined;
          const cost = (doc.cost ?? {
            spent: spent ?? null,
            budget: budget ?? null,
            // UNKNOWN, not zero. A budget nobody set does not make the
            // remainder nothing.
            remaining: budget == null ? null
              : Math.round((budget - (spent ?? 0)) * 10000) / 10000,
            unit: "provider calls",
          }) as Detail["cost"];
          const horizons = Object.entries(x.outcome.horizons ?? {}) as
            [string, Horizon][];
          return (
            <>
              <div className="page-actions">
                <InvestigationState status={i.status} />
                <Decision decision={decision.decision} />
                {isWallet ? (
                  <button className="ghost"
                          onClick={() => peek("wallet", i.chain, i.entity_id)}>
                    Wallet quick view
                  </button>
                ) : (
                  <Link to={`/admin/tokens/${i.chain}/${i.entity_id}`}>
                    <button>Token page</button>
                  </Link>
                )}
                {explorer(i.chain, isWallet ? "addr" : "token", i.entity_id) && (
                  <a className="button-link"
                     href={explorer(i.chain, isWallet ? "addr" : "token", i.entity_id)!}
                     target="_blank" rel="noreferrer">
                    Explorer ↗
                  </a>
                )}
                <Copy value={i.entity_id} label="Copy address" />
                {decision.alert_id ? (
                  <Link to={`/admin/alerts?peek=alert:${i.chain}:${decision.alert_id}`}>
                    <button className="ghost">Alert #{decision.alert_id}</button>
                  </Link>
                ) : null}
                <Link to={`${AUTO}/investigations?chain=${i.chain}&reason=${i.reason}`}>
                  <button className="ghost">Same reason</button>
                </Link>
              </div>

              {i.error && (
                <div className="gap-note">
                  <b>This investigation stopped with an error.</b> {i.error} What
                  follows is what it had gathered by then — a partial picture,
                  and not a conclusion.
                </div>
              )}

              <div className="grid two">
                <Panel
                  title="Why the engine looked"
                  note="Recorded when the investigation opened, never re-derived from what was found later."
                >
                  <p className="lead-line">
                    <Badge tone="info">{words(i.reason)}</Badge>{" "}
                    {i.decision_why && i.decision
                      ? "The reason it opened; the decision and its reasoning are below."
                      : "This is why it opened. It is not a finding."}
                  </p>
                  <Field label="Subject"
                         value={<Subject kind={i.entity_type} id={i.entity_id}
                                         chain={i.chain}
                                         symbol={i.symbol} />} />
                  <Field label="Kind" value={words(i.entity_type)} />
                  <Field label="Chain" value={<Chain chain={i.chain} />} />
                  <Field label="Priority" value={<Metric value={i.priority} />} />
                  <Field label="Opened"
                         value={`${stamp(i.created_at)} · ${ago(i.created_at)} ago`} />
                  <Field label="First worked"
                         value={i.started_at
                           ? `${stamp(i.started_at)} · ${ago(i.started_at)} ago`
                           : "queued; never picked up"} />
                  <Field label="Key"
                         value={<code className="mono small"
                                      title="the deterministic key that keeps this one investigation per subject">
                           {short(i.investigation_key, 10, 6)}
                         </code>} />
                </Panel>

                <Panel
                  title="Trigger"
                  note="The one event that opened this. Later events about the same subject join it rather than opening rivals."
                >
                  {t ? (
                    <>
                      <Field label="Event" value={words(t.event_type)} />
                      <Field label="When"
                             value={`${stamp(t.ts)} · ${ago(t.ts)} ago`} />
                      <Field label="Filed"
                             value={t.observed_at
                               ? `${stamp(t.observed_at)}${
                                   t.observed_at - t.ts > 60
                                     ? ` · ${ago(t.ts)} after it happened` : ""}`
                               : "not recorded"} />
                      <Field label="Source" value={words(t.source, "not recorded")} />
                      <Field label="Quality"
                             value={<span>
                               <DataFlag state={t.data_state} />
                               {t.confidence ? (
                                 <em className="muted small"> {words(t.confidence)}</em>
                               ) : null}
                             </span>} />
                      <Field label="Size"
                             value={t.usd_value == null
                               ? <span className="muted">unpriced — the payment could not be valued, which is not a payment of nothing</span>
                               : usd(t.usd_value)} />
                      <Field label="Wallet"
                             value={t.wallet
                               ? <WalletLink chain={t.chain} address={t.wallet}
                                             from="autonomous" />
                               : "not a wallet event"} />
                      <Field label="Transaction"
                             value={t.tx_hash
                               ? (explorer(t.chain, "tx", t.tx_hash)
                                   ? <a href={explorer(t.chain, "tx", t.tx_hash)!}
                                        target="_blank" rel="noreferrer">
                                       {short(t.tx_hash, 8, 6)} ↗
                                     </a>
                                   : short(t.tx_hash, 8, 6))
                               : "no transaction — a stateful observation, not an on-chain event"} />
                    </>
                  ) : (
                    <p className="empty">
                      {i.trigger_event_id
                        ? "The triggering event is no longer on file. The investigation is still valid — its reason, evidence and timeline are its own rows — but the event that opened it has been aged out of the event table."
                        : "No triggering event is recorded. This investigation was opened by something other than a single event."}
                    </p>
                  )}
                </Panel>
              </div>

              <Panel
                title="Timeline"
                note="The checkpoints the worker wrote, in the order it wrote them."
                actions={
                  <Link to={`${AUTO}/events?${new URLSearchParams({ chain: i.chain })}`}>
                    Events →
                  </Link>
                }
              >
                {x.timeline_truncated && (
                  <div className="gap-note">
                    Only the most recent checkpoints are shown. The earlier
                    ones exist and were left off this page, not lost.
                  </div>
                )}
                {x.timeline.length ? (
                  <ul className="timeline">
                    {/* The trigger first, so the spine starts where the
                        engine did rather than at its first re-check. */}
                    {t && (
                      <li className={DOT.TRIGGER}>
                        <span className="t-when" title={stamp(t.ts)}>
                          {ago(t.ts)} ago
                        </span>
                        <span className="t-kind">trigger</span>
                        <b>{words(t.event_type)}</b>
                        <span className="muted small">
                          filed from {words(t.source, "an unrecorded source")}
                        </span>
                      </li>
                    )}
                    {x.timeline.map((c) => (
                      <li key={c.id} className={DOT[(c.kind ?? "").toUpperCase()] ?? ""}>
                        <span className="t-when" title={stamp(c.ts)}>
                          {ago(c.ts)} ago
                        </span>
                        <span className="t-kind">{words(c.kind)}</span>
                        <b>{c.summary ?? words(c.kind, "checkpoint")}</b>
                        {c.changed && typeof c.changed === "object" ? (
                          <span className="small">
                            {Object.entries(c.changed as Record<string, unknown>)
                              .slice(0, 6)
                              .map(([k, v]) => (
                                <span key={k} className="chip" title={k}>
                                  {words(k)}:{" "}
                                  {v === null || v === undefined ? "unknown"
                                    : typeof v === "object" ? "changed"
                                      : String(v)}
                                </span>
                              ))}
                          </span>
                        ) : null}
                        {c.cost ? (
                          <span className="muted small"
                                title="provider calls this step spent">
                            {num(c.cost)} calls
                          </span>
                        ) : null}
                      </li>
                    ))}
                    {decision.at && (
                      <li className={DOT.DECISION}>
                        <span className="t-when" title={stamp(decision.at)}>
                          {ago(decision.at)} ago
                        </span>
                        <span className="t-kind">decision</span>
                        <b>{words(decision.decision)}</b>
                        <span className="muted small">
                          {decision.why ?? "no reasoning was recorded"}
                        </span>
                      </li>
                    )}
                  </ul>
                ) : (
                  <p className="empty">
                    No checkpoint has been written for this investigation. It
                    has been opened, not worked — the first checkpoint is
                    written when the worker reaches it.
                  </p>
                )}
              </Panel>

              <div className="grid two">
                <Panel
                  title="What changed"
                  note="The most recent diff the worker computed, never one derived at read time."
                >
                  {x.what_changed_state === "NOT_MEASURED" ? (
                    <p className="empty">
                      <DataFlag state={x.what_changed_state} />{" "}
                      {x.what_changed_why
                        ?? "This has not been checked a second time, so there is nothing to compare against."}{" "}
                      That is not the same as nothing having changed.
                    </p>
                  ) : (
                    <Blob
                      value={x.what_changed}
                      empty="The last checkpoint recorded no diff. Nothing measurable moved between the last two looks."
                    />
                  )}
                </Panel>

                <Panel
                  title="Decision"
                  note="A decision is not a send. Sending is the existing alert gate's, with its own rules about which room asked for what."
                >
                  <p className="lead-line">
                    <Decision decision={decision.decision} />{" "}
                    {decision.why
                      ?? (decision.decision
                        ? "no reasoning was recorded for this decision"
                        : "still open — nothing has been decided")}
                  </p>
                  <Field label="State" value={<DataFlag state={decision.state} />} />
                  <Field label="Decided"
                         value={decision.at
                           ? `${stamp(decision.at)} · ${ago(decision.at)} ago`
                           : "not decided"} />
                  <Field label="Handed to the gate"
                         value={decision.alert_id
                           ? <Link to={`/admin/alerts?peek=alert:${i.chain}:${decision.alert_id}`}>
                               alert #{decision.alert_id}
                             </Link>
                           : decision.decision === "ALERT"
                             ? "decided ALERT — the gate has not acted on it yet"
                             : "no; this decision did not ask for one"} />
                  <Field label="Looks"
                         value={<span title="observations recorded against this investigation">
                           {num(i.observations)}
                         </span>} />
                  <Field label="Attempts" value={<Metric value={i.attempt_count} />} />
                </Panel>
              </div>

              <div className="grid two">
                <Panel
                  title="Evidence"
                  note="Exactly what the worker recorded. Nothing here is computed by this page."
                >
                  <Blob
                    value={i.evidence}
                    empty="No evidence has been recorded. That is what INSUFFICIENT EVIDENCE means when it is the state above — the engine looked and did not find enough to say anything, which is not a finding that there was nothing to find."
                  />
                </Panel>

                <Panel
                  title="Market as the engine read it"
                  note="The reading taken at the trigger, not a fresh one. Opening this page calls no provider."
                >
                  {t ? (
                    <>
                      <Field label="Price"
                             value={t.price_usd == null
                               ? <DataFlag state={t.data_state} />
                               : price(t.price_usd)} />
                      <Field label="Market cap"
                             value={t.market_cap_usd == null
                               ? <DataFlag state={t.data_state} />
                               : usd(t.market_cap_usd)} />
                      <Field label="Liquidity"
                             value={t.liquidity_usd == null
                               ? <DataFlag state={t.data_state} />
                               : usd(t.liquidity_usd)} />
                      <Field label="Venue" value={words(t.venue, "not attributed")} />
                      <Field label="Launchpad"
                             value={words(t.launchpad, "not attributed")} />
                      <Field label="Read at"
                             value={t.observed_at
                               ? `${stamp(t.observed_at)} · ${ago(t.observed_at)} ago`
                               : "not recorded"} />
                    </>
                  ) : (
                    <p className="empty">
                      No market reading is on file: the triggering event that
                      would have carried it is gone. The figures are unread,
                      not zero — the token page holds the current ones.
                    </p>
                  )}
                </Panel>
              </div>

              <div className="grid two">
                <Panel
                  title="Relationships"
                  note={rel.data?.basis
                    ? `Read from ${rel.data.basis}. The engine builds none of its own.`
                    : "Read through the reader that owns them. The engine builds none of its own."}
                >
                  {!isWallet ? (
                    <p className="empty">
                      Relationships are a question about a wallet, and this
                      investigation's subject is a{" "}
                      {words(i.entity_type, "subject")}. Nothing was asked, so
                      nothing is missing.
                    </p>
                  ) : rel.error && !rel.data ? (
                    <p className="empty">
                      The relationship reader could not be reached. What is on
                      file is unknown from here, not empty.
                    </p>
                  ) : !rel.data ? (
                    <p className="empty skeleton">Loading…</p>
                  ) : rel.data.rows.length ? (
                    <>
                      <Table
                        dense
                        head={["Counterparty", "Kind", "Score", "Confidence", "Last seen"]}
                        rows={rel.data.rows.map((r) => [
                          <WalletLink key="c" chain={i.chain} address={r.other}
                                      from="autonomous" />,
                          words(r.kind),
                          <Metric key="s" value={r.score} missing="not_measured" />,
                          r.confidence
                            ? words(r.confidence)
                            : <span key="cf" className="muted">not scored</span>,
                          r.last_seen
                            ? <span key="l" title={stamp(r.last_seen)}>
                                {ago(r.last_seen)} ago
                              </span>
                            : <span key="l" className="muted">—</span>,
                        ])}
                      />
                      {rel.data.total_is_floor && (
                        <p className="col-note">
                          At least {num(rel.data.total)} — the page limit was
                          reached, so this is a floor and not a total.
                        </p>
                      )}
                    </>
                  ) : (
                    <p className="empty">
                      {rel.data.why
                        ?? "No relationship is stored for this wallet."}{" "}
                      A shared exchange is not a relationship, and is excluded
                      on purpose.
                    </p>
                  )}
                </Panel>

                <Panel
                  title="State, schedule and cost"
                  note="Cost is provider calls. This bot runs on free tiers; the budget is an allowance, not a bill."
                >
                  <Field label="State" value={<InvestigationState status={i.status} />} />
                  <Field label="Next check"
                         value={<span>
                           <NextCheck at={x.next_check_at} status={i.status} />
                           {x.next_check_at ? (
                             <em className="muted small"> {stamp(x.next_check_at)}</em>
                           ) : null}
                         </span>} />
                  <Field label="Cost"
                         value={<Cost spent={cost.spent} budget={cost.budget} />} />
                  <Field label="Remaining"
                         value={cost.remaining == null
                           ? <DataFlag state="UNKNOWN" />
                           : `${num(cost.remaining)} ${cost.unit}`} />
                  <Field label="Last updated"
                         value={i.updated_at
                           ? `${stamp(i.updated_at)} · ${ago(i.updated_at)} ago`
                           : "never updated since it was opened"} />
                </Panel>
              </div>

              <Panel
                title="Outcome"
                note="From alert_performance, which this subsystem reads and never writes."
              >
                <p className="lead-line">
                  <DataFlag state={x.outcome.data_state} />{" "}
                  {x.outcome.why
                    ?? (horizons.length
                      ? `${num(x.outcome.measured)} of ${num(x.outcome.scheduled)} scheduled horizons measured.`
                      : "No horizon reading is on file.")}
                </p>
                <Table
                  dense
                  head={["Horizon", "Move", "Price", "Market cap", "Measured"]}
                  empty="No horizon has been measured. A scheduled horizon that has not come due is not a flat result, and an unmeasured one is not a loss."
                  rows={horizons.map(([h, v]) => [
                    h,
                    v.pct_change == null
                      ? <DataFlag key="m" state={x.outcome.data_state} />
                      : <span key="m" className={v.pct_change >= 0 ? "ok" : "bad"}>
                          {pct(v.pct_change)}
                        </span>,
                    v.price_usd == null
                      ? <DataFlag key="p" state="NOT_MEASURED" />
                      : price(v.price_usd),
                    v.mcap_usd == null
                      ? <DataFlag key="c" state="NOT_MEASURED" />
                      : usd(v.mcap_usd),
                    v.measured_at
                      ? <span key="w" title={stamp(v.measured_at)}>
                          {ago(v.measured_at)} ago
                        </span>
                      : <span key="w" className="muted">not yet</span>,
                  ])}
                />
                {x.outcome.measured_by && (
                  <p className="col-note">
                    Measured means <code>{x.outcome.measured_by}</code> — the
                    store's own definition, never a status literal typed here.
                  </p>
                )}
              </Panel>
            </>
          );
        }}
      </Body>
    </>
  );
}
