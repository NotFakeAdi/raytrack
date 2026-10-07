// Discovery effectiveness (master spec section 27): which way RayTrack first
// met a wallet -- a Telegram /scan, a Discovery run, /toptraders, an alert --
// and how many of those wallets later proved out.
//
// `services/discovery_effectiveness` only groups and counts the cleanup's
// stored classification (the quality engine's verdicts, copied per wallet),
// so the table is as of the last Cleanup preview and says when that was.
// A wallet RayTrack never saw trade is UNKNOWN, not a miss: every rate can be
// read over everything discovered or over the wallets with a record, and the
// page defaults to the second, because the first punishes a source for wallets
// nobody has watched trade yet.

import { Link } from "react-router-dom";
import { Segmented } from "../components/Segmented";
import { HBars } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import { Body, Freshly, Panel, StaleNote, Stat, Table, Tabs, ago, num, stamp } from "../lib/ui";
import { useUrlState } from "../lib/urlstate";

type Key = "measured" | "proven" | "positive_expectancy" | "useful_signal" | "repeat_strong";

interface SourceRow {
  source: string;
  label: string;
  discovered: number;
  with_record: number;
  without_record: number;
  measured_or_better: number;
  proven_or_notable: number;
  positive_expectancy: number;
  useful_signal: number;
  repeat_strong_plays: number;
  pct_of_discovered: Record<Key, number | null>;
  pct_of_with_record: Record<Key, number | null>;
}

interface Report {
  ok: boolean;
  periods: Record<string, SourceRow[]>;
  sources: string[];
  as_of: number | null;
  classification_run: number | null;
  basis: string;
  note: string;
  definitions: Record<string, string>;
}

const PERIODS: [string, string][] = [["7d", "7D"], ["30d", "30D"], ["90d", "90D"], ["all", "All"]];

/** Column, the count field, the rate key, and its definition key. */
const COLS: [string, keyof SourceRow, Key, string][] = [
  ["Measured+", "measured_or_better", "measured", "measured_or_better"],
  ["Proven / notable", "proven_or_notable", "proven", "proven_or_notable"],
  ["Positive expectancy", "positive_expectancy", "positive_expectancy", "positive_expectancy"],
  ["Useful signal", "useful_signal", "useful_signal", "useful_signal"],
  ["Repeat strong plays", "repeat_strong_plays", "repeat_strong", "repeat_strong_plays"],
];

export default function DiscoveryEffectiveness() {
  const [period, setPeriod] = useUrlState<string>("period", "30d");
  const [basis, setBasis] = useUrlState<string>("basis", "record");
  const live = useLive<Report>("/intel/discovery-effectiveness", { interval: REFRESH.historical });
  const ofRecord = basis !== "all";

  return (
    <>
      <div className="page-head">
        <h1>Discovery effectiveness</h1>
        <span className="sub">
          Per discovery source: how many wallets it found later reached measured, proven or
          notable, positive expectancy, useful signal, or repeated across strong plays.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      <StaleNote reads={[{ what: "the effectiveness report", ...live }]} />

      <div className="filters wrap">
        <Tabs value={period} onChange={setPeriod} options={PERIODS} />
        <Segmented label="Rates over" value={ofRecord ? "record" : "all"}
                   onChange={(v) => setBasis(v)}
                   options={[["record", "wallets with a record"], ["all", "everything discovered"]]}
                   title="A wallet RayTrack never saw trade is unknown, not a miss." />
      </div>

      <Body live={live} rows={8}>
        {(d) => {
          const rows = (d.periods?.[period] ?? []).filter((r) => r.discovered > 0);
          const all = d.periods?.[period] ?? [];
          const disc = all.reduce((a, r) => a + r.discovered, 0);
          const rec = all.reduce((a, r) => a + r.with_record, 0);
          const meas = all.reduce((a, r) => a + r.measured_or_better, 0);
          const rate = (r: SourceRow, k: Key) =>
            (ofRecord ? r.pct_of_with_record : r.pct_of_discovered)?.[k] ?? null;
          return (
            <>
              {!d.classification_run && (
                <div className="gap-note warn" style={{ marginBottom: 12 }}>
                  <b>No classification run yet.</b> Every count below is 0 because nothing has
                  been classified, not because the sources found nothing.{" "}
                  <Link to="/admin/wallet-cleanup">Run a Cleanup preview</Link> first — it
                  changes no ranking.
                </div>
              )}
              <div className="stats" style={{ marginBottom: 12 }}>
                <Stat label="Discovered" value={num(disc)}
                      hint={period === "all" ? "every classified wallet" : `first seen in the last ${period}`} />
                <Stat label="With a trading record" value={num(rec)}
                      hint={`${num(disc - rec)} never seen trade — unknown, not a miss`} />
                <Stat label="Reached measured+" value={num(meas)} tone="ok" />
                <Stat label="As of" value={d.as_of ? `${ago(d.as_of)} ago` : "never"}
                      hint={d.classification_run ? `classification run #${d.classification_run}, ${stamp(d.as_of)}` : "no Cleanup preview has finished"} />
              </div>

              <Panel title="By source" note={d.basis}>
                <Table
                  dense
                  head={["Source", "Discovered", "With record",
                         ...COLS.map(([label, , , def]) => (
                           <span title={d.definitions?.[def]}>{label}</span>))]}
                  rows={rows.map((r) => [
                    <b>{r.label}</b>,
                    num(r.discovered),
                    <span title={`${num(r.without_record)} without a record`}>{num(r.with_record)}</span>,
                    ...COLS.map(([, field, k]) => {
                      const p = rate(r, k);
                      return (
                        <span>
                          {num(r[field] as number)}{" "}
                          <span className="muted small">
                            {p == null ? (ofRecord ? "· no record" : "· —") : `· ${p.toFixed(0)}%`}
                          </span>
                        </span>
                      );
                    }),
                  ])}
                  empty={d.classification_run
                    ? "No wallet was first seen in this period."
                    : "Nothing classified yet."}
                />
                <p className="muted small">{d.note}</p>
              </Panel>

              {rows.some((r) => r.with_record > 0) && (
                <Panel title={`Share reaching measured+ (${ofRecord ? "of wallets with a record" : "of everything discovered"})`}
                       note="One bar per source with at least one wallet. A source whose wallets have no record yet shows no bar — unknown, not zero.">
                  <HBars
                    rows={rows.map((r) => ({
                      label: r.label,
                      value: rate(r, "measured"),
                      hint: `${num(r.measured_or_better)} of ${num(ofRecord ? r.with_record : r.discovered)}`,
                    }))}
                    format={(v) => `${v.toFixed(0)}%`}
                  />
                </Panel>
              )}

              <details className="pipeline-detail">
                <summary>What each column counts</summary>
                <Table
                  dense
                  head={["Column", "Definition"]}
                  rows={COLS.map(([label, , , def]) => [<b>{label}</b>, d.definitions?.[def] ?? "—"])}
                />
              </details>
            </>
          );
        }}
      </Body>
    </>
  );
}
