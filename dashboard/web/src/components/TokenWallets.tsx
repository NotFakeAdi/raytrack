// What one token taught us about wallets (§15).
//
// The important property is not on screen: this reads OBSERVATIONS, never the
// watch. It keeps answering after the token is unwatched, which is the whole
// product rule — and it is why the export button belongs here rather than only
// on a live watch. The file somebody wants is usually the one for a token the
// watch has already ended on.
//
// The views are presets over one dataset rather than separate queries. A token
// has at most a few hundred observed wallets, they arrive in one batched call,
// and re-sorting them in the browser is instant where five more endpoints
// would be five more things to keep consistent.

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Column, DataTable, ScoreChip } from "../components/DataTable";
import { ExportMenu, WalletActions } from "./WalletActions";
import { exportToken } from "../lib/intel";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { useLive } from "../lib/refresh";
import { Badge, Body, Panel, Signal, WalletLink, Worth, ago, num, usd } from "../lib/ui";

interface Row {
  wallet: string;
  symbol: string | null;
  sightings: number;
  alerts: number;
  first_seen: number;
  last_seen: number;
  best_signal: number | null;
  avg_signal: number | null;
  bought_usd: number | null;
  worth_usd: number | null;
  worth_kind: string | null;
  alert_types: string[] | null;
  labels: string[] | null;
  status: string;
  quality: string | null;
  discovery_value: number | null;
  discovery_count: number | null;
  unique_tokens: number | null;
  data_quality: string | null;
  position: {
    qty: number; cost_usd: number; realised_usd: number; buys: number;
    sells: number; opened_ts: number | null; closed_ts: number | null;
  } | null;
}

type ViewKey =
  | "all" | "top_signal" | "top_quality" | "biggest_buyers" | "biggest_sellers"
  | "profit_takers" | "accumulation" | "smart_money" | "fresh" | "whale"
  | "dormant" | "top_holders";

// TWELVE BUTTONS, AND FIVE OF THEM USED TO LEAD NOWHERE IN SILENCE.
// Reported with six screenshots: "all these buttons have either
// incorrect data or a lot of empty spaces, It's like so vague."
//
// Both halves were true and they had different causes. "Smart money"
// was INCORRECT -- it filters on `labels`, which the server wrote and
// never sent, so it matched nothing on every token ever. The rest were
// VAGUE: a view that sorts by a column no wallet here has a value for
// is not a ranking, it is "All" wearing a different name and claiming
// an order it cannot justify.
//
// So every view now declares what it NEEDS (`needs`), the panel counts
// how many rows can satisfy it, and the button carries that count. A
// view with nothing to show is DISABLED with the reason on it --
// `services.md`: a checkbox that cannot fire must not exist, and the
// precedent for wanting one anyway is to print the limit rather than
// ship a dead control.
const VIEWS: { key: ViewKey; label: string; note: string;
               // What the view ranks by, when it ranks. A view whose
               // key is null on every row is turned off rather than
               // silently handing back the default order.
               needs?: (r: Row) => boolean;
               needsLabel?: string;
               filter?: (r: Row) => boolean;
               sort?: (a: Row, b: Row) => number }[] = [
  { key: "all", label: "All", note: "Every wallet this token taught us about." },
  { key: "top_signal", label: "Top signal", note: "Highest signal we ever gave it here.",
    needs: (r) => r.best_signal != null, needsLabel: "a signal score",
    sort: (a, b) => (b.best_signal ?? -1) - (a.best_signal ?? -1) },
  { key: "top_quality", label: "Top discovery", note: "Wallets most valuable to us overall, seen here.",
    needs: (r) => r.discovery_value != null, needsLabel: "a discovery score",
    sort: (a, b) => (b.discovery_value ?? -1) - (a.discovery_value ?? -1) },
  { key: "top_holders", label: "Top holders", note: "By wallet worth at the time we saw them.",
    needs: (r) => r.worth_usd != null, needsLabel: "a recorded worth",
    sort: (a, b) => (b.worth_usd ?? -1) - (a.worth_usd ?? -1) },
  { key: "biggest_buyers", label: "Biggest buyers", note: "By what we watched them spend here.",
    needs: (r) => r.bought_usd != null, needsLabel: "a priced buy",
    sort: (a, b) => (b.bought_usd ?? -1) - (a.bought_usd ?? -1) },
  { key: "biggest_sellers", label: "Biggest sellers", note: "By recorded sells on this token.",
    filter: (r) => (r.position?.sells ?? 0) > 0,
    sort: (a, b) => (b.position?.sells ?? 0) - (a.position?.sells ?? 0) },
  { key: "profit_takers", label: "Best profit takers", note: "Realised only — money actually taken off the table.",
    filter: (r) => (r.position?.realised_usd ?? 0) !== 0,
    sort: (a, b) => (b.position?.realised_usd ?? 0) - (a.position?.realised_usd ?? 0) },
  { key: "accumulation", label: "Most accumulation", note: "Most buys with the fewest sells.",
    filter: (r) => (r.position?.buys ?? 0) > 1,
    sort: (a, b) => ((b.position?.buys ?? 0) - (b.position?.sells ?? 0))
                  - ((a.position?.buys ?? 0) - (a.position?.sells ?? 0)) },
  // `alert_types` as well as `labels`, which the other three
  // label-views always had and this one did not -- so even once the
  // server started sending labels it would still have missed a wallet
  // found by a smart-money alert that carried no label of its own.
  { key: "smart_money", label: "Smart money", note: "Labelled smart money when we saw them.",
    filter: (r) => (r.labels ?? []).some((l) => l.includes("smart"))
      || (r.alert_types ?? []).some((t) => t.includes("smart")) },
  { key: "fresh", label: "Fresh", note: "New wallets at the time of the alert.",
    filter: (r) => (r.labels ?? []).some((l) => l.includes("fresh"))
      || (r.alert_types ?? []).some((t) => t.includes("fresh")) },
  { key: "whale", label: "Whale", note: "Large holders at the time.",
    filter: (r) => (r.labels ?? []).some((l) => l.includes("whale"))
      || (r.alert_types ?? []).some((t) => t.includes("whale")) },
  { key: "dormant", label: "Dormant", note: "Wallets that had gone quiet before buying here.",
    filter: (r) => (r.labels ?? []).some((l) => l.includes("dormant"))
      || (r.alert_types ?? []).some((t) => t.includes("dormant")) },
];

export function TokenWallets({ chain, token }: { chain: string; token: string }) {
  const nav = useNavigate();
  const [view, setView] = useState<ViewKey>("all");
  // THE ROUTE SENDS THE SIZE OF THE SET. The note below used to read
  // "N of M observed wallets", with M the length of this page -- so the
  // 300 asked for here was the largest number any token could show, and
  // a token with 900 observed wallets read 300 forever. A page-size
  // constant doing duty as a metric.
  const live = useLive<{ rows: Row[]; total?: number | null;
                         truncated?: boolean }>(
    `/intel/tokens/${chain}/${token}/wallets?limit=300`,
    { interval: 90, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );

  const spec = VIEWS.find((v) => v.key === view)!;
  const rows = useMemo(() => {
    const all = live.data?.rows ?? [];
    const kept = spec.filter ? all.filter(spec.filter) : [...all];
    return spec.sort ? kept.sort(spec.sort) : kept;
  }, [live.data, spec]);

  // WHAT EACH BUTTON WOULD ACTUALLY SHOW, counted before it is pressed.
  // `n` is how many rows match; `why` is set when the view cannot say
  // anything here, and the two reasons are deliberately different
  // sentences -- "no wallet is labelled this" is a finding, "nothing
  // here has a discovery score" is a gap in what we measured, and a
  // button that renders them the same way is the vagueness reported.
  const counts = useMemo(() => {
    const all = live.data?.rows ?? [];
    const out: Record<string, { n: number; why: string | null }> = {};
    for (const v of VIEWS) {
      const kept = v.filter ? all.filter(v.filter) : all;
      const usable = v.needs ? kept.filter(v.needs) : kept;
      out[v.key] = {
        n: v.needs ? usable.length : kept.length,
        why: !all.length ? null
          : v.needs && usable.length === 0
            ? `no wallet here has ${v.needsLabel}`
            : kept.length === 0 ? "no wallet here matches it" : null,
      };
    }
    return out;
  }, [live.data]);

  const allColumns: Column<Row>[] = [
    {
      key: "wallet",
      label: "Wallet",
      cell: (r) => <WalletLink chain={chain} address={r.wallet}
                               from={`token:${token}`} />,
      sort: (r) => r.wallet,
    },
    {
      key: "status",
      label: "Status",
      cell: (r) => (
        <Badge tone={r.status === "WATCHER" ? "ok" : "info"}>
          {(r.status ?? "OBSERVED").toLowerCase()}
        </Badge>
      ),
      sort: (r) => r.status,
    },
    {
      key: "found_as",
      label: "Found as",
      cell: (r) => <Signal kind={(r.alert_types ?? [])[0]
                ?? (r.labels ?? [])[0] ?? "scan"} />,
    },
    {
      key: "best_signal",
      label: "Signal",
      align: "right",
      cell: (r) => (
        <ScoreChip
          value={r.best_signal}
          lines={[`average ${r.avg_signal?.toFixed(0) ?? "—"} over ${r.sightings} sighting(s)`]}
        />
      ),
      sort: (r) => r.best_signal,
    },
    {
      key: "discovery_value",
      label: "Discovery",
      align: "right",
      hint: "This wallet's value to us overall, not just on this token.",
      cell: (r) => (
        <ScoreChip
          value={r.discovery_value}
          lines={[`${r.discovery_count ?? 0} sightings across ${r.unique_tokens ?? 0} tokens`]}
        />
      ),
      sort: (r) => r.discovery_value,
    },
    {
      key: "bought_usd",
      label: "Bought",
      align: "right",
      cell: (r) => usd(r.bought_usd),
      sort: (r) => r.bought_usd,
    },
    {
      key: "worth_usd",
      label: "Worth",
      align: "right",
      cell: (r) => <Worth usd={r.worth_usd} kind={r.worth_kind} />,
      sort: (r) => r.worth_usd,
    },
    {
      key: "position",
      label: "Position",
      align: "right",
      hint: "Buys and sells derived for this wallet on this token.",
      cell: (r) =>
        r.position ? (
          <span>
            {num(r.position.buys)}b / {num(r.position.sells)}s
            {r.position.closed_ts ? <em className="muted small"> closed</em> : null}
          </span>
        ) : (
          <span className="muted">no position recorded</span>
        ),
      sort: (r) => r.position?.buys ?? null,
    },
    {
      key: "realised",
      label: "Realised",
      align: "right",
      cell: (r) =>
        r.position ? (
          <span className={r.position.realised_usd >= 0 ? "ok" : "bad"}>
            {usd(r.position.realised_usd)}
          </span>
        ) : (
          <span className="muted">—</span>
        ),
      sort: (r) => r.position?.realised_usd ?? null,
    },
    {
      key: "sightings",
      label: "Seen",
      align: "right",
      cell: (r) => (
        <span title={`first seen ${ago(r.first_seen)} ago`}>
          {num(r.sightings)}× · {ago(r.last_seen)} ago
        </span>
      ),
      sort: (r) => r.last_seen,
    },
    {
      key: "actions",
      label: "",
      cell: (r) => (
        <WalletActions chain={chain} address={r.wallet}
                       status={r.status as never} onDone={live.reload} />
      ),
    },
  ];

  // §7: 23 columns is a lot for a panel inside another page.
  const choice = useColumnChoice<Column<Row>>(
    "token-wallets", allColumns, () => true,
    (c) => c.key === "wallet" || c.key === "actions",
  );

  return (
    <Panel
      title="Wallet intelligence"
      note="Read from the permanent record, not from the watch — this keeps answering after the token is unwatched."
      actions={<ExportMenu label={view === "all" ? "Export wallets" : `Export ${spec.label.toLowerCase()}`}
                           run={(f) => exportToken(chain, token, f, view)} />}
    >
      <div className="filters wrap">
        {VIEWS.map((v) => {
          const c = counts[v.key] ?? { n: 0, why: null };
          // Disabled, not hidden. Somebody looking for "Smart money"
          // needs to find out it found nobody here, not to wonder
          // where the button went.
          const off = !!c.why && v.key !== view;
          return (
            <button
              key={v.key}
              disabled={off}
              className={view === v.key ? "active tiny" : "tiny"}
              title={c.why ? `${v.note} — ${c.why}` : v.note}
              onClick={() => setView(v.key)}
            >
              {v.label}
              {live.data?.rows?.length ? (
                <span className="muted"> {c.why ? "0" : c.n}</span>
              ) : null}
            </button>
          );
        })}
      </div>
      <div className="filters compact">
        <p className="muted small" style={{ margin: 0, flex: "1 1 auto" }}>
          {spec.note}
        </p>
        <ColumnChooser choice={choice} />
      </div>

      <Body
        live={live}
        empty="No wallet has been observed on this token yet. They arrive as alerts fire and as scans flag holders."
      >
        {() =>
          rows.length ? (
            <DataTable
              rows={rows}
              columns={choice.visible}
              dense
              pageSize={25}
              rowKey={(r) => r.wallet}
              onRow={(r) => nav(`/admin/wallets/${chain}/${r.wallet}`
                                + `?from=token:${token}`)}
              note={`${rows.length} of ${live.data?.rows?.length ?? 0} `
                    + `loaded wallets match this view`
                    + (live.data?.truncated
                       ? `, and this token has ${live.data.total} observed `
                         + `in all — the newest 300 by signal are read here.`
                       : live.data?.total != null
                         ? `, which is every wallet observed on it.`
                         : `.`)}
            />
          ) : (
            <p className="empty">
              {counts[spec.key]?.why === `no wallet here has ${spec.needsLabel}`
                ? <>This view ranks by <b>{spec.needsLabel}</b>, and no wallet
                    on this token has one — so there is no order to show. That
                    is a gap in what we measured, not a finding about these
                    wallets.</>
                : <>No wallet here matches “{spec.label}”. That is a statement
                    about this view, not about the token.</>}
              {" "}“All” shows {live.data?.rows?.length ?? 0}.
            </p>
          )
        }
      </Body>
    </Panel>
  );
}
