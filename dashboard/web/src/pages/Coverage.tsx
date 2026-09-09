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

import { useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel, Table, num, stamp } from "../lib/ui";

interface TableRow {
  table: string;
  rows: number | null;
  written_by: string;
  affects: string;
  state: string;
}

interface Payload {
  tables: TableRow[];
  limits: string[];
  generated_at: number;
  note: string;
}

export default function Coverage() {
  const live = useLive<Payload>("/intel/coverage", { interval: 120 });

  return (
    <>
      <div className="page-head">
        <h1>Data coverage</h1>
        <span className="sub">what the store holds, and what each gap costs</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live}>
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
                rows={d.tables.map((t) => [
                  <Badge tone={t.state === "HIGH" ? "ok" : "bad"}>
                    {t.state === "HIGH" ? "filled" : "empty"}
                  </Badge>,
                  <code>{t.table}</code>,
                  <b className={t.rows ? "" : "bad"}>{num(t.rows)}</b>,
                  <span className={t.written_by.startsWith("nothing") ? "warn small" : "small"}>
                    {t.written_by}
                  </span>,
                  <span className="muted small">{t.affects}</span>,
                ])}
              />
            </Panel>

            <Panel title="How to read this">
              <p className="muted small">
                An empty table is not a fault in the scorers that depend on it.
                They correctly return “not enough evidence”, and would be wrong
                to return anything else. What was missing until now was any way
                to tell that apart from a wallet that was examined and found
                unremarkable — which is the whole reason this page exists rather
                than a comment in the code.
              </p>
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}
