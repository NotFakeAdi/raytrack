// Part 23/89: BEST, GOOD and BAD dormant wallets, as a SYSTEM watch.
//
// Classified from graded re-entries only -- the token's move a fixed time
// after each re-entry alert -- and never on fewer than the backend's minimum.
// The rule that put a wallet in its cohort is on its row, and the page says
// plainly that this is not anybody's personal tracking list.

import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { ExportMenu, WalletActions } from "./WalletActions";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, Panel, Tabs, WalletLink, ago, num, pct, usd } from "../lib/ui";
import { useUrlNumber, useUrlState } from "../lib/urlstate";

const PAGE = 50;

interface Row {
  chain: string;
  wallet: string;
  reentries: number;
  capital_usd: number | null;
  capital_known: number;
  graded: number;
  median_pct: number | null;
  mean_pct: number | null;
  positive_rate: number | null;
  best_pct: number | null;
  worst_pct: number | null;
  last_ts: number;
  cohort: string;
  rule: string;
}

interface Payload {
  rows: Row[];
  total: number;
  counts: Record<string, number>;
  note: string;
  min_graded: number;
}

const TONE: Record<string, "ok" | "warn" | "bad" | "info"> = {
  best: "ok", good: "ok", bad: "bad", mixed: "info", insufficient: "warn",
};

export default function DormantCohorts({ cohort, chain }: { cohort: string; chain: string }) {
  const [, peek] = usePeek();
  // `horizon` is in KEEPS_PAGE -- for the wallet page, where it changes
  // what is shown about the SAME rows. Here it changes which cohorts come
  // back at all, so the page offset is invalidated and has to be named:
  // the `setOffset(0)` that used to precede `setHorizon` was a second
  // same-tick write computed from the stale URL and was simply lost.
  const [horizon, setHorizon] = useUrlState<string>(
    "horizon", "24h", ["1h", "6h", "24h"], ["offset"]);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const q = new URLSearchParams({ cohort, horizon, limit: String(PAGE), offset: String(offset) });
  if (chain) q.set("chain", chain);
  const live = useLive<Payload>(`/intel/dormant/cohorts?${q}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Payload).rows?.length,
  });
  const c = live.data?.counts ?? {};

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="Dormant cohorts" />
          <Chain chain={r.chain} />
        </span>
      ) },
    { key: "cohort", label: "Cohort",
      cell: (r) => <Badge tone={TONE[r.cohort] ?? "info"} title={r.rule}>{r.cohort}</Badge> },
    { key: "reentries", label: "Re-entries", align: "right", cell: (r) => num(r.reentries) },
    { key: "graded", label: "Graded", align: "right",
      hint: "Re-entries whose outcome at this horizon was measured.",
      cell: (r) => num(r.graded) },
    { key: "median", label: "Median outcome", align: "right",
      cell: (r) => (r.median_pct == null ? <span className="muted">not graded</span>
        : <b className={r.median_pct >= 0 ? "ok" : "bad"}>{pct(r.median_pct)}</b>) },
    { key: "positive", label: "Positive", align: "right",
      cell: (r) => (r.positive_rate == null ? <span className="muted">—</span>
        : `${(r.positive_rate * 100).toFixed(0)}%`) },
    { key: "best", label: "Best / worst", align: "right",
      cell: (r) => (r.best_pct == null ? <span className="muted">not graded</span>
        : <span>{pct(r.best_pct)} / {pct(r.worst_pct)}</span>) },
    { key: "capital", label: "Capital", align: "right",
      cell: (r) => (r.capital_usd == null ? <span className="muted">unpriced</span>
        : <span>{usd(r.capital_usd)}{r.capital_known < r.reentries
          ? <sup title={`priced for ${r.capital_known} of ${r.reentries}`}>*</sup> : null}</span>) },
    { key: "last", label: "Last re-entry", align: "right",
      cell: (r) => (r.last_ts ? `${ago(r.last_ts)} ago` : "—") },
    { key: "actions", label: "", cell: (r) => <WalletActions chain={r.chain} address={r.wallet} /> },
  ];

  return (
    <Panel
      title={`${num(live.data?.total)} wallets · best ${num(c.best)} · good ${num(c.good)} · bad ${num(c.bad)} · needs evidence ${num(c.insufficient)}`}
      note={live.data?.note}
      actions={
        <span className="row">
          <Tabs value={horizon} onChange={setHorizon}
                options={[["1h", "1h"], ["6h", "6h"], ["24h", "24h"]]} />
          {/* The whole cohort at this horizon, not the visible page. */}
          <ExportMenu label="Export" run={(fmt) => {
            const p = new URLSearchParams({ fmt, cohort, horizon });
            if (chain) p.set("chain", chain);
            return download(`/intel/dormant/cohorts/export?${p}`);
          }} />
          <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />
        </span>
      }
    >
      <Body live={live}
            empty="No dormant wallet has enough graded re-entries for this cohort yet. It fills in as re-entry alerts are graded.">
        {(d) => (
          <DataTable rows={d.rows} columns={columns} dense tableId="dormant-cohorts"
                     rowKey={(r) => `${r.chain}:${r.wallet}`}
                     onRow={(r) => peek("wallet", r.chain, r.wallet)}
                     note={`Sorted by median outcome over the whole cohort. A wallet needs ${d.min_graded}+ graded re-entries to be classified.`} />
        )}
      </Body>
    </Panel>
  );
}
