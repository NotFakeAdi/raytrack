// Discovery effectiveness (master spec section 27): which way RayTrack first
// met a wallet -- a Telegram /scan, a Discovery run, /toptraders, a play (a
// winner's early buy or a strong top-trader play), an alert -- and how many
// of those wallets later proved out. The any-sighting view (section 28)
// credits a wallet to every source it came through, not only the first.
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
import { Body, Freshly, Panel, StaleNote, Table, Tabs, ago, num, stamp } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { InsufficientBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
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
  /** First sighting: each wallet once, for the source that FIRST found it. */
  periods: Record<string, SourceRow[]>;
  /** Any sighting (owner section 28): each wallet for EVERY source it came
   *  through, in the period of that source's first sighting of it. */
  any_periods?: Record<string, SourceRow[]>;
  views?: Record<string, string>;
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
  // First sighting (each wallet once) or every source it came through. One
  // response carries both, so the toggle costs no request.
  const [credit, setCredit] = useUrlState<string>("credit", "first");
  const live = useLive<Report>("/intel/discovery-effectiveness", { interval: REFRESH.historical });
  const ofRecord = basis !== "all";
  const anyView = credit === "any";

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the question in
          one line, the columns one hover away. */}
      <PageHeader
        title="Discovery effectiveness"
        purpose="Which discovery source found the wallets that later proved out."
        note="Per discovery source: how many wallets it found later reached measured, proven or notable, positive expectancy, useful signal, or repeated across strong plays."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />
      <StaleNote reads={[{ what: "the effectiveness report", ...live }]} />

      <div className="filters wrap">
        <Tabs value={period} onChange={setPeriod} options={PERIODS} />
        <Segmented label="Rates over" value={ofRecord ? "record" : "all"}
                   onChange={(v) => setBasis(v)}
                   options={[["record", "wallets with a record"], ["all", "everything discovered"]]}
                   title="A wallet RayTrack never saw trade is unknown, not a miss." />
        <Segmented label="Credit each wallet to" value={anyView ? "any" : "first"}
                   onChange={(v) => setCredit(v)}
                   options={[["first", "its first sighting"], ["any", "every source it came through"]]}
                   title="First sighting counts a wallet once. Every source counts a /scan wallet later confirmed by /toptraders for both." />
      </div>

      <Body live={live} rows={8} what="the effectiveness report">
        {(d) => {
          const view = anyView && d.any_periods ? d.any_periods : d.periods;
          const rows = (view?.[period] ?? []).filter((r) => r.discovered > 0);
          const all = view?.[period] ?? [];
          const disc = all.reduce((a, r) => a + r.discovered, 0);
          const rec = all.reduce((a, r) => a + r.with_record, 0);
          const meas = all.reduce((a, r) => a + r.measured_or_better, 0);
          const rate = (r: SourceRow, k: Key) =>
            (ofRecord ? r.pct_of_with_record : r.pct_of_discovered)?.[k] ?? null;
          return (
            <>
              {/* No conclusion without a classification (the shared
                  insufficient block, the 2026-10-14 UX brief): every 0
                  below is "nothing classified", not "the sources found
                  nothing". */}
              {!d.classification_run && (
                <InsufficientBlock
                  title="No classification run yet: every count below is 0 because nothing has been classified, not because the sources found nothing"
                  missing={["a classification run"]}
                  need={<>
                    a classification — the population is classified once a day on its own, or{" "}
                    <Link to="/admin/wallet-cleanup">run a Cleanup preview</Link> to do it now (it
                    changes no ranking)
                  </>} />
              )}
              <SummaryRow label="Discovery at a glance">
                <SummaryTile label={anyView ? "Wallet × source credits" : "Discovered"} value={num(disc)}
                      basis={anyView
                        ? "a wallet counts once per source it came through, so this is more than the wallets"
                        : period === "all" ? "every classified wallet" : `first seen in the last ${period}`} />
                <SummaryTile label="With a trading record" value={num(rec)}
                      basis={`${num(disc - rec)} never seen trade — unknown, not a miss`} />
                <SummaryTile label="Reached measured+" value={num(meas)} tone="ok" />
                <SummaryTile label="As of" value={d.as_of ? `${ago(d.as_of)} ago` : "never"}
                      basis={d.classification_run ? `classification run #${d.classification_run}, ${stamp(d.as_of)}` : "no Cleanup preview has finished"} />
              </SummaryRow>

              <Panel title={anyView ? "By source — every source a wallet came through" : "By source — first sighting"}
                     note={(anyView ? d.views?.any : d.views?.first) ?? d.basis}>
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
