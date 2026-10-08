// Every top wallet Discovery has found, once each (.172).
//
// The Wallets page's default view. The general inventory lists every wallet
// RayTrack ever glimpsed and most of its columns were dashes; these are the
// wallets the top-wallet rule kept, with what the scan read, why each one
// qualified, and what RayTrack has since learned of its trades.

import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, Panel, TokenLink, WalletLink, ago, num, usd } from "../lib/ui";
import { useUrlNumber, useUrlState } from "../lib/urlstate";

interface Row {
  chain: string; wallet: string; run_id: number;
  found_on: { token: string; symbol: string | null };
  found_at: number; runs: number; categories: string[]; because: string | null;
  category?: string | null;
  worth_usd: number | null; position_usd: number | null; stable_usd: number | null;
  trades: number; last_trade_ts: number | null; realised_usd: number | null;
  open_positions: number | null; history: string; evidence: string | null;
}

const PAGE = 50;
const HISTORY: Record<string, [string, "ok" | "warn" | "muted" | "info" | "bad"]> = {
  COMPLETE: ["history read", "ok"], PARTIAL: ["history part-read", "info"],
  RUNNING: ["reading…", "warn"], QUEUED: ["queued", "warn"],
  FAILED: ["read failed", "bad"], RATE_LIMITED: ["rate-limited", "warn"],
  NOT_STARTED: ["not read", "muted"],
};

export default function DiscoveredWallets({ chain }: { chain: string }) {
  const [, peek] = usePeek();
  // `clears: ["doff"]` because this list's pager is not spelled `offset`
  // (two lists share this URL), so the automatic reset could not see it.
  // The old `set: (by) => { setOffset(0); setOrder(by); }` was two
  // same-tick URL writes and the second computed from the params of the
  // last render, so the reset was dropped and changing the sort left you
  // on page 4 of a different ordering.
  const [order, setOrder] = useUrlState<string>(
    "dorder", "recent", ["recent", "worth", "position", "trades", "realised"],
    ["doff"]);
  const [offset, setOffset] = useUrlNumber("doff", 0);
  const q = new URLSearchParams({ order, limit: String(PAGE), offset: String(offset) });
  if (chain) q.set("chain", chain);
  const live = useLive<{ rows: Row[]; total: number }>(`/discovery/wallets?${q}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as { rows: Row[] }).rows?.length,
  });

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from={`discovery:${r.run_id}`} />
          <Chain chain={r.chain} />
        </span>
      ) },
    { key: "why", label: "Why",
      cell: (r) => r.category
        ? <Badge tone="info" title={r.because ?? ""}>{r.category.replace(/_/g, " ")}</Badge>
        : <span className="muted small" title="under $20K, and not dormant or fresh, by today's rule">not a top wallet</span> },
    { key: "found", label: "Found on",
      cell: (r) => (
        <span>
          <TokenLink chain={r.chain} token={r.found_on.token} symbol={r.found_on.symbol} />
          <span className="muted small"> · {ago(r.found_at)} ago{r.runs > 1 ? ` · ${r.runs} scans` : ""}</span>
        </span>
      ) },
    { key: "worth", label: "Worth", align: "right", orderKey: "worth",
      cell: (r) => (r.worth_usd != null ? usd(r.worth_usd) : <span className="muted small">not read</span>) },
    { key: "position", label: "Holding", align: "right", orderKey: "position",
      cell: (r) => (r.position_usd != null ? usd(r.position_usd) : <span className="muted small">not read</span>) },
    { key: "trades", label: "Trades", align: "right", orderKey: "trades",
      cell: (r) => (r.trades ? num(r.trades) : <span className="muted small">none yet</span>) },
    { key: "realised", label: "Realised", align: "right", orderKey: "realised",
      cell: (r) => (r.realised_usd != null
        ? <span className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
        : <span className="muted small">{r.trades ? "cost unknown" : "—"}</span>) },
    { key: "history", label: "History",
      cell: (r) => {
        const [t, tone] = HISTORY[r.history] ?? [r.history.toLowerCase(), "muted"];
        return <Badge tone={tone}>{t}</Badge>;
      } },
    { key: "actions", label: "", cell: (r) => <WalletRowActions chain={r.chain} address={r.wallet} /> },
  ];

  return (
    <Panel
      title={`${num(live.data?.total)} top wallets from Discovery`}
      note="Every wallet a Discovery scan kept as a top wallet — freshie, dormant, whale, or $100K+ in wallet, holding or stables — once each, from its latest scan. Opening one reads its history if it has not been read."
      actions={<>
        {/* THE DEFAULT VIEW'S OWN EXPORT. The page opens here, and its
            only menu exported the OTHER view -- a file about different
            wallets from the screen it was pressed on. Same chain and
            order as this list, every row rather than this page. */}
        <ExportMenu label="Export" run={(fmt) => {
          const p = new URLSearchParams({ fmt, order });
          if (chain) p.set("chain", chain);
          return download(`/discovery/wallets/export?${p}`);
        }} />
        <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />
      </>}
    >
      <Body live={live}
            empty="No top wallets yet. Run a Discovery scan on a contract; the wallets it keeps land here.">
        {(d) => (
          <DataTable
            rows={d.rows} columns={columns} dense tableId="discovered-wallets"
            rowKey={(r) => `${r.chain}:${r.wallet}`}
            onRow={(r) => peek("wallet", r.chain, r.wallet)}
            serverSort={{ by: order, dir: "desc",
                          // "recent" included, so there IS a way back to
                          // the default. Clicking a sorted column used to
                          // cycle between the four value sorts only, and
                          // "newest first" was reachable solely by editing
                          // the URL or reloading the page.
                          keys: ["recent", "worth", "position", "trades", "realised"],
                          set: setOrder }}
            note="Sorted over every top wallet, not just this page. Newest first by default."
          />
        )}
      </Body>
    </Panel>
  );
}
