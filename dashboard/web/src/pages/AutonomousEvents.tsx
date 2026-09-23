// Everything the engine has filed, newest first.
//
// One row per FACT, not per delivery. The same pool creation seen by the
// poller, again by a retry after a restart and again by a backfill is one row
// with a seen count of three -- so this table is deliberately shorter than
// the number of messages the engine processed, and the Seen column is where
// that difference is visible. Three rows there would be the duplicate-alert
// failure made visible one layer too late.
//
// Every row also carries the two things a raw event log usually loses: the
// STATE the cheap filter put it in, and WHY. A FILTERED event with no reason
// is a gap in the engine, and it is shown as one rather than as a blank.
//
// And every row carries the engine's OWN data state for its figures. A price
// that could not be read is UNAVAILABLE, never a zero and never an unpriced
// trade rendered as a free one.

import { Link } from "react-router-dom";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { usePeek } from "../components/QuickView";
import { useLive } from "../lib/refresh";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import {
  Body, Chain, Copy, Freshly, Metric, Panel, Stat, Table, WalletLink, ago,
  explorer, num, short, stamp, usd,
} from "../lib/ui";
import {
  API, AUTO, DataFlag, EVENT_STATES, EVENT_TYPES, EventState, Rows, options,
  words, type Counts, type EventRow, type Page,
} from "./AutonomousCommon";

const FILTER_KEYS = ["chain", "type", "state"] as const;
const FILTER_LABELS = { type: "event type" };
const PAGE = 100;

interface Doc extends Page<EventRow> {
  /** By state, over the same filters minus state. */
  counts: Counts | null;
  types: string[];
  states: string[];
}

export default function AutonomousEvents() {
  const [chain] = useUrlState<string>("chain", "");
  const [type, setType] = useUrlState<string>("type", "");
  const [state, setState] = useUrlState<string>("state", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);

  const q = new URLSearchParams({ limit: String(PAGE) });
  if (chain) q.set("chain", chain);
  if (type) q.set("type", type);
  if (state) q.set("state", state);
  if (offset) q.set("offset", String(offset));

  const live = useLive<Doc>(`${API}/events?${q}`, { interval: 30 });
  const d = live.data;
  const [, peek] = usePeek();

  /** What an event is about: the token if it has one, else the pool, else the
   *  wallet. An event with no subject at all is a normalising bug, and says
   *  so rather than rendering as a blank cell. */
  const subject = (e: EventRow) => {
    const ca = e.token ?? e.contract;
    if (ca)
      return (
        <Link className="entity" to={`/admin/tokens/${e.chain}/${ca}`}>
          {short(ca, 6, 4)}
        </Link>
      );
    if (e.pool)
      return (
        <span className="mono small" title={`pool ${e.pool}`}>
          {short(e.pool, 6, 4)}
        </span>
      );
    if (e.wallet)
      return <WalletLink chain={e.chain} address={e.wallet} from="autonomous" />;
    return <span className="muted">no subject recorded</span>;
  };

  return (
    <>
      <div className="page-head">
        <h1>Engine Events</h1>
        <span className="sub">
          What the engine saw. One row per fact, however many times it arrived.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Matching" big value={<Metric value={d?.total} />}
              hint="for these filters" />
        {(d?.states?.length ? d.states : EVENT_STATES).map((s) => (
          <Stat
            key={s}
            label={words(s)}
            value={<Metric value={d ? (d.counts ? (d.counts[s] ?? 0) : null) : null} />}
            to={`${AUTO}/events?state=${s}${chain ? `&chain=${chain}` : ""}`}
            hint={s === "FILTERED" ? "the cheap gate said no, with a reason"
              : s === "PROMOTED" ? "earned an investigation"
                : "filed, not yet triaged"}
          />
        ))}
      </div>

      <div className="filters">
        <Segmented label="State" value={state} onChange={setState}
                   options={options(d?.states, EVENT_STATES)} />
        <span className="filter-group">
          <label htmlFor="ev-type">Type</label>
          <select id="ev-type" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All types</option>
            {(d?.types?.length ? d.types : EVENT_TYPES).map((t) => (
              <option key={t} value={t}>{words(t)}</option>
            ))}
          </select>
        </span>
        <ChainTabs />
        <span className="spacer" />
        <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
        <Pager offset={offset} limit={PAGE} total={d?.total} onOffset={setOffset} />
      </div>

      <Panel title="Events">
        <Body live={live} rows={10}>
          {(doc) => (
            <Rows
              doc={doc}
              empty={
                <div className="empty-explained">
                  <span className="empty-title">
                    No event matches these filters.
                  </span>
                  <p>
                    <b>This is not evidence that nothing happened.</b> The
                    engine files what its watchers report, so an empty list
                    means either no watcher covers this, or the ones that do
                    have not answered.
                  </p>
                  <p className="muted">
                    {doc.why ?? "Check the watchers before reading the chain as quiet."}{" "}
                    A degraded source produces an empty table that looks
                    exactly like a calm market.
                  </p>
                  <div className="page-actions">
                    <Link className="button-link primary" to={`${AUTO}/watchers`}>
                      Watchers
                    </Link>
                    <Link className="button-link" to={`${AUTO}/health`}>
                      Engine health
                    </Link>
                  </div>
                </div>
              }
            >
              {(rows) => (
                <Table
                  dense
                  head={[
                    "When", "Chain", "Type", "Subject", "Size", "Where",
                    "Source", "Quality", "Priority", "State", "Seen", "",
                  ]}
                  rows={rows.map((e) => [
                    <span key="w" title={`event ${stamp(e.ts)}${
                      e.observed_at ? ` · filed ${stamp(e.observed_at)}` : ""}`}>
                      {ago(e.ts)} ago
                    </span>,
                    <Chain key="c" chain={e.chain} />,
                    <span key="t" className="small">{words(e.event_type)}</span>,
                    <span key="s">
                      {subject(e)}
                      {e.action ? <em className="muted small"> {words(e.action)}</em> : null}
                    </span>,
                    // A null usd_value is not a free trade. It is a payment
                    // the pricer could not value, and the quality column
                    // beside it says which.
                    e.usd_value == null ? (
                      <span key="v" className="muted small">unpriced</span>
                    ) : (
                      <span key="v">{usd(e.usd_value)}</span>
                    ),
                    <span key="p" className="small">
                      {e.launchpad ? words(e.launchpad) : e.venue ? words(e.venue)
                        : <span className="muted">not attributed</span>}
                    </span>,
                    <span key="src" className="small" title={`event key ${e.event_key}`}>
                      {words(e.source, "unknown")}
                    </span>,
                    <span key="q">
                      <DataFlag state={e.data_state} />
                      {e.confidence ? (
                        <em className="muted small"> {words(e.confidence)}</em>
                      ) : null}
                    </span>,
                    <Metric key="pr" value={e.priority} />,
                    <EventState key="st" state={e.state} why={
                      e.state === "FILTERED"
                        ? (e.filtered_why
                            ?? "filtered with no reason recorded — that is a gap in the engine, not a reason")
                        : e.filtered_why
                    } />,
                    // 1 is the common case and shown plainly; anything higher
                    // is the dedupe doing its job and worth pointing at.
                    (e.seen_count ?? 1) > 1 ? (
                      <span key="n" title={`last re-delivery ${
                        e.last_seen_at ? stamp(e.last_seen_at) : "not recorded"}`}>
                        ×{num(e.seen_count)}
                      </span>
                    ) : (
                      <span key="n" className="muted">1</span>
                    ),
                    <span key="a" className="row-actions">
                      {e.wallet ? (
                        <button className="ghost tiny"
                                onClick={() => peek("wallet", e.chain, e.wallet!)}>
                          wallet
                        </button>
                      ) : null}
                      {e.tx_hash && explorer(e.chain, "tx", e.tx_hash) ? (
                        <a className="ghost tiny" href={explorer(e.chain, "tx", e.tx_hash)!}
                           target="_blank" rel="noreferrer" title={e.tx_hash}>
                          tx ↗
                        </a>
                      ) : null}
                      {e.token ?? e.contract ? (
                        <Copy value={(e.token ?? e.contract)!} label="CA" />
                      ) : null}
                    </span>,
                  ])}
                />
              )}
            </Rows>
          )}
        </Body>
      </Panel>

      <p className="col-note">
        An event is a record of something seen, never a judgement. The
        judgement is an investigation, and only a PROMOTED event has one.
      </p>
    </>
  );
}
