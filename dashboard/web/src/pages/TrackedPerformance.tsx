// Tracked performance (owner, 2026-10-16: "add a category of tracked
// performance and put all the alerts in there with their performance, keep
// updating it every 4 hours, and add refresh button"). Every tracked buy the
// bot followed, with what its token did since -- one table over
// `services/tracked_performance`, rebuilt every 4 hours by the worker and on
// Refresh. The multiples are the 2x / 3x replies' own figures (counted from
// the market at the buy), so this page and the replies never disagree. A
// dash is unknown, never 0x.

import { useMemo, useState } from "react";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { api, ApiError } from "../lib/api";
import { useLive } from "../lib/refresh";
import { toast } from "../lib/toast";
import { Panel, Table, Tabs, TokenLink, WalletLink, ago, num, stamp, usd } from "../lib/ui";

interface PerfRow {
  id: number; chain: string; wallet: string; name: string | null;
  token: string; symbol: string | null; entry_ts: number;
  entry_mcap_usd: number | null; cost_usd: number | null; buys: number | null;
  last_mcap_usd: number | null; last_price_ts: number | null;
  multiple_now: number | null; peak_multiple: number | null;
  peak_mcap_usd: number | null; peak_ts: number | null;
  milestone_top: number | null; state: string | null;
  sold_share: number | null; realised_usd: number | null;
  exited_at: number | null; notes: string[];
}

interface Payload {
  rows: PerfRow[] | null; built_at: number | null; next_at: number | null;
  refresh_s: number; building: boolean; error: string | null;
  from_store: boolean; max_rows: number;
}

type Sort = "newest" | "peak" | "now";

const SORTS: [Sort, string][] = [["newest", "Newest buy"], ["peak", "Best peak"], ["now", "Best now"]];

function mult(v: number | null | undefined) {
  if (v == null) return "—";
  return `${v >= 10 ? v.toFixed(0) : v.toFixed(2)}x`;
}

function tone(v: number | null | undefined) {
  return v == null ? "muted" : v >= 2 ? "ok" : v < 1 ? "bad" : "";
}

/** What the wallet did with the bag: still in, part sold, or out -- and
 *  the realised money only when a sale was priced. */
function did(r: PerfRow) {
  const real = r.realised_usd != null
    ? ` · ${r.realised_usd >= 0 ? "+" : "−"}${usd(Math.abs(r.realised_usd))} realised` : "";
  if (r.exited_at) return <span>exited {ago(r.exited_at)} ago{real}</span>;
  if (r.sold_share != null && r.sold_share > 0) {
    return <span>sold {Math.round(r.sold_share * 100)}%{real}</span>;
  }
  return <span className="muted">holding</span>;
}

export default function TrackedPerformance() {
  // The table changes only on a rebuild (4 hours, or Refresh); a slow poll
  // just picks that up.
  const live = useLive<Payload>("/tracked-performance", { interval: 300 });
  const [busy, setBusy] = useState(false);
  const [sort, setSort] = useState<Sort>("newest");
  const d = live.data;
  const rows = useMemo(() => {
    const all = [...(d?.rows ?? [])];
    const key = (r: PerfRow) => (sort === "peak" ? r.peak_multiple : sort === "now"
      ? r.multiple_now : r.entry_ts) ?? -1;
    return all.sort((a, b) => key(b) - key(a));
  }, [d, sort]);
  const priced = rows.filter((r) => r.peak_multiple != null);
  const open = rows.filter((r) => !r.exited_at).length;
  const twoX = priced.filter((r) => (r.peak_multiple ?? 0) >= 2).length;
  const best = priced.reduce<PerfRow | null>(
    (b, r) => (!b || (r.peak_multiple ?? 0) > (b.peak_multiple ?? 0) ? r : b), null);

  const refresh = async () => {
    setBusy(true);
    try {
      await api.post("/tracked-performance/refresh", {});
      toast.ok("Tracked performance refreshed");
      live.reload();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const left = d?.next_at ? Math.max(0, d.next_at - Math.floor(Date.now() / 1000)) : null;
  const leftWords = left == null ? "—" : left >= 3600
    ? `${Math.floor(left / 3600)}h ${Math.floor((left % 3600) / 60)}m` : `${Math.ceil(left / 60)}m`;
  const updated = d?.built_at
    ? `updated ${ago(d.built_at)} ago · next in ${leftWords}`
    : d?.from_store ? "as last sampled · first refresh pending" : "";
  return (
    <>
      <PageHeader
        title="Tracked performance"
        purpose="Every tracked wallet's buy, and what its token did since."
        note="One row per tracked buy (a wallet's position from its first buy to its exit). Now and Peak count from the market price at the buy, the same figures the 2x / 3x replies use. The table is rebuilt every 4 hours, and Refresh re-reads the market for coins nobody sampled in that time. A dash is unknown, never 0x."
        meta={<span className="muted small">{updated}</span>}
        primary={
          <button className="primary" onClick={() => void refresh()}
                  disabled={busy || !!d?.building}>
            {busy || d?.building ? "Refreshing…" : "Refresh"}
          </button>
        }
      />
      <SummaryRow min={150}>
        <SummaryTile label="Tracked buys" value={d?.rows ? num(rows.length) : null}
                     basis={d && rows.length >= d.max_rows ? `the newest ${num(d.max_rows)}` : "every one followed"}
                     loading={!d} />
        <SummaryTile label="Still holding" value={d?.rows ? num(open) : null}
                     basis="no exit recorded" loading={!d} />
        <SummaryTile label="Reached 2x" value={d?.rows ? num(twoX) : null}
                     basis={`of ${num(priced.length)} with a priced entry`} loading={!d} />
        <SummaryTile label="Best peak" value={best ? mult(best.peak_multiple) : d?.rows ? "—" : null}
                     basis={best ? `$${best.symbol ?? "?"}` : "none priced yet"} loading={!d} />
      </SummaryRow>
      <Panel title="Every tracked buy"
             note={d?.error ? `the last refresh did not finish: ${d.error}` : "newest first unless sorted"}
             actions={<Tabs value={sort} onChange={setSort} options={SORTS} />}>
        {!d && !live.error ? <p className="muted small">Loading…</p> : live.error && !d ? (
          <p className="bad small">Tracked performance could not be read: {live.error}</p>
        ) : (
          <Table
            head={["Wallet", "Token", "Bought", "Now", "Peak", "Wallet did"]}
            empty="No tracked buy has been followed yet."
            rows={rows.map((r) => [
              <span key="w" className="stack">
                <WalletLink chain={r.chain} address={r.wallet} from="tracked-performance" />
                {r.name && <span className="muted small">{r.name}</span>}
              </span>,
              <TokenLink key="t" chain={r.chain} token={r.token} symbol={r.symbol} />,
              <span key="b" className="stack" title={stamp(r.entry_ts)}>
                <span>{r.entry_mcap_usd != null ? `${usd(r.entry_mcap_usd)} mc` : "—"}</span>
                <span className="muted small">
                  {ago(r.entry_ts)} ago{r.cost_usd != null ? ` · ${usd(r.cost_usd)}` : ""}
                  {(r.buys ?? 1) > 1 ? ` · ${r.buys} buys` : ""}
                </span>
              </span>,
              <span key="n" className="stack" title={r.notes.join("\n") || undefined}>
                <b className={tone(r.multiple_now)}>{mult(r.multiple_now)}</b>
                <span className="muted small">
                  {r.last_mcap_usd != null ? `${usd(r.last_mcap_usd)} mc` : "—"}
                  {r.last_price_ts ? ` · ${ago(r.last_price_ts)} ago` : ""}
                </span>
              </span>,
              <span key="p" className="stack">
                <b className={tone(r.peak_multiple)}>{mult(r.peak_multiple)}</b>
                <span className="muted small">
                  {r.peak_mcap_usd != null ? `at least ${usd(r.peak_mcap_usd)} mc` : "—"}
                </span>
              </span>,
              <span key="d">{did(r)}</span>,
            ])}
          />
        )}
      </Panel>
    </>
  );
}
