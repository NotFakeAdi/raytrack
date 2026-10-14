// What RayTrack actually holds — and what each gap costs.
//
// This page exists because a score that says "not enough evidence" is
// indistinguishable from one that looked and found nothing unremarkable. Every
// dash on the Wallets page has a reason, and the reason is almost always a
// table with no writer. Naming it here turns "the bot score is always blank"
// from a suspected bug into a known gap with a number attached.
//
// Measured from row counts, never from configuration. A table reported empty
// is empty.

import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel, Table, num, stamp } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

interface TableRow {
  table: string;
  rows: number | null;
  written_by: string;
  affects: string;
  state: string;
}

interface ChainRow {
  chain: string;
  name: string;
  signals: Record<string, string>;
  why: string | null;
}
interface Payload {
  by_chain?: {
    chains: ChainRow[];
    signals: string[];
    legend: Record<string, string>;
  };
  tables: TableRow[];
  limits: string[];
  generated_at: number;
  note: string;
}

export default function Coverage() {
  const live = useLive<Payload>("/intel/coverage", { interval: REFRESH.historical });

  // The conclusion before the evidence (the 2026-10-14 UX brief): how many
  // of the tables the intelligence reads hold anything, and what is empty.
  const tables = live.data?.tables ?? null;
  const filled = tables ? tables.filter((t) => t.state === "HIGH").length : null;
  // EMPTY IS COUNTED ZERO, never "not HIGH": the server also sends UNREAD,
  // a count that FAILED (services/coverage.py), and "not HIGH" reported a
  // failed read as an empty table -- a finding made from our own failure
  // (the brief's review, L2). A failed count is its own tile, in red.
  const empty = tables ? tables.filter((t) => t.state === "NONE") : null;
  const unread = tables ? tables.filter((t) => t.state === "UNREAD") : null;
  const names = (xs: TableRow[]) => xs.slice(0, 3).map((t) => t.table).join(", ")
    + (xs.length > 3 ? ` and ${xs.length - 3} more` : "");
  const chains = live.data?.by_chain?.chains ?? null;
  const fullChains = chains && live.data?.by_chain
    ? chains.filter((c) => live.data!.by_chain!.signals.every((sig) => c.signals[sig] === "FULL"))
    : null;
  const waiting = live.data === null && !live.error;

  return (
    <>
      <PageHeader
        title="Coverage"
        purpose="What RayTrack can and cannot see, per chain, and what each empty table costs."
        note="Measured from row counts, never from configuration: a table reported empty is empty. An empty table is not a fault in the scorers that depend on it -- they correctly return “not enough evidence”, and would be wrong to return anything else. This page is how that tells apart from a wallet that was examined and found unremarkable."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      <SummaryRow label="Coverage at a glance">
        <SummaryTile label="Tables with rows" loading={waiting}
                     value={filled == null ? null : `${num(filled)} of ${num(tables!.length)}`}
                     basis="tables the intelligence reads" />
        <SummaryTile label="Empty tables" loading={waiting}
                     value={empty == null ? null : num(empty.length)}
                     // A gap with a number attached, not a fault (the note):
                     // amber, never the red of a failure.
                     tone={empty && empty.length ? "warn" : undefined}
                     basis={empty && empty.length ? names(empty)
                       : empty && !unread?.length ? "every table has a writer that has written"
                         : empty ? "no table counted empty" : undefined} />
        {unread && unread.length > 0 && (
          <SummaryTile label="Not counted" value={num(unread.length)} tone="bad"
                       basis={`the count failed, so not known to be empty: ${names(unread)}`} />
        )}
        <SummaryTile label="Chains fully covered" loading={waiting}
                     value={fullChains == null ? null
                       : `${num(fullChains.length)} of ${num(chains!.length)}`}
                     basis={fullChains && chains && fullChains.length < chains.length
                       ? "the per-chain table says which signal each lacks"
                       : fullChains ? "every signal on every chain" : undefined} />
      </SummaryRow>

      {/* §21. UNSUPPORTED is not BROKEN, and the legend says so in as many
          words — this is the page where that distinction has to be made,
          because every blank column elsewhere traces back to a row here. */}
      {live.data?.by_chain && (
        <Panel
          title="Per chain"
          note="What each chain can answer. Read from the capability table the code itself consults, not restated here."
        >
          <Table
            dense
            head={["Chain", ...live.data.by_chain.signals]}
            rows={live.data.by_chain.chains.map((c) => [
              <span key="c" title={c.why ?? undefined}>
                <b>{c.name}</b>
              </span>,
              ...live.data!.by_chain!.signals.map((sig) => {
                const v = c.signals[sig];
                return (
                  <Badge
                    key={sig}
                    tone={
                      v === "FULL" ? "ok" : v === "POOL ONLY" ? "warn" : "muted"
                    }
                    title={live.data!.by_chain!.legend[v]}
                  >
                    {v}
                  </Badge>
                );
              }),
            ])}
          />
          <div className="legend">
            {Object.entries(live.data.by_chain.legend).map(([k, v]) => (
              <span key={k}>
                <Badge
                  tone={k === "FULL" ? "ok" : k === "POOL ONLY" ? "warn" : "muted"}
                >
                  {k}
                </Badge>{" "}
                {v}
              </span>
            ))}
          </div>
          {live.data.by_chain.chains
            .filter((c) => c.why)
            .map((c) => (
              <p key={c.chain} className="note">
                <b>{c.name}</b>: {c.why}
              </p>
            ))}
        </Panel>
      )}

      <Body live={live} what="the coverage report">
        {(d) => (
          <>
            {d.limits.length > 0 && (
              <div className="gap-note">
                <b>What this means for the intelligence:</b>
                <ul>
                  {d.limits.map((l) => (
                    <li key={l}>{l}</li>
                  ))}
                </ul>
              </div>
            )}

            <Panel
              title="Tables"
              note={d.note}
              actions={<span className="note">read {stamp(d.generated_at)}</span>}
            >
              <Table
                head={["", "Table", "Rows", "Written by", "What it feeds"]}
                // The tiles' words and tones (the review, L2): an empty table
                // is a gap in amber, a count that failed is "not counted" in
                // red -- this badged every row that was not HIGH red "empty".
                rows={d.tables.map((t) => [
                  <Badge tone={t.state === "HIGH" ? "ok" : t.state === "UNREAD" ? "bad" : "warn"}>
                    {t.state === "HIGH" ? "filled" : t.state === "UNREAD" ? "not counted" : "empty"}
                  </Badge>,
                  <code>{t.table}</code>,
                  <b className={t.rows == null ? "bad" : t.rows ? "" : "warn"}>{num(t.rows)}</b>,
                  <span className={t.written_by.startsWith("nothing") ? "warn small" : "small"}>
                    {t.written_by}
                  </span>,
                  <span className="muted small">{t.affects}</span>,
                ])}
              />
            </Panel>

            {/* "How to read this" was a panel of explanation at the foot of
                the page; it is the header's note now, one hover away. */}
          </>
        )}
      </Body>
    </>
  );
}
