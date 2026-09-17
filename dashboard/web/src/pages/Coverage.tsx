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

  return (
    <>
      <div className="page-head">
        <h1>Coverage</h1>
        <span className="sub">
          What RayTrack can and cannot see, per chain — and what each gap in the
          store costs.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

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
