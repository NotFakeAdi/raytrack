// Tracked performance (owner, 2026-10-16: "add a category of tracked
// performance and put all the alerts in there with their performance, keep
// updating it every 4 hours, and add refresh button"; then "every tracked
// buy should come under a respective wallet when I click, it shows if that
// wallet is performing, alerts, peak, median, and verdict based on alerts").
// One row per WALLET -- its alerts, 2x hits, median and best peak, median
// now, realised and the verdict on its alerts (`tracked_performance.verdict`,
// the one place it is decided) -- and a click opens that wallet's buys.
// Rebuilt every 4 hours by the worker and on Refresh. The multiples are the
// 2x / 3x replies' own figures (counted from the market at the buy), so this
// page and the replies never disagree. A dash is unknown, never 0x.

import { useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { PageHeader } from "../components/PageHeader";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import { api, ApiError } from "../lib/api";
import { useLive } from "../lib/refresh";
import { toast } from "../lib/toast";
import { Badge, Panel, Table, Tabs, TokenLink, WalletLink, ago, num, stamp, usd } from "../lib/ui";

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

type Verdict = "STRONG" | "MIXED" | "WEAK" | "TOO_FEW" | "NO_BUYS";

interface WalletPerf {
  chain: string; wallet: string; name: string | null;
  alerts: number; priced: number; hit_2x: number;
  median_peak: number | null; best_peak: number | null; best_symbol: string | null;
  median_now: number | null; holding: number;
  realised_usd: number | null; realised_unknown: number;
  last_alert_ts: number; verdict: Verdict; verdict_why: string; entries: number[];
}

interface Payload {
  rows: PerfRow[] | null; wallets: WalletPerf[] | null;
  built_at: number | null; next_at: number | null;
  refresh_s: number; building: boolean; error: string | null;
  from_store: boolean; max_per_wallet: number; tracked?: number | null;
}

type Sort = "verdict" | "alerts" | "newest";

const SORTS: [Sort, string][] = [["verdict", "Best on alerts"], ["alerts", "Most alerts"], ["newest", "Newest alert"]];

const VERDICT: Record<Verdict, [string, "ok" | "info" | "bad" | "muted"]> = {
  STRONG: ["performing", "ok"], MIXED: ["mixed", "info"],
  WEAK: ["not performing", "bad"], TOO_FEW: ["too few alerts", "muted"],
  NO_BUYS: ["no buys yet", "muted"],
};

function mult(v: number | null | undefined) {
  if (v == null) return "—";
  return `${v >= 10 ? v.toFixed(0) : v.toFixed(2)}x`;
}

function tone(v: number | null | undefined) {
  return v == null ? "muted" : v >= 2 ? "ok" : v < 1 ? "bad" : "";
}

function signedUsd(v: number) {
  return `${v >= 0 ? "+" : "−"}${usd(Math.abs(v))}`;
}

/** What the wallet did with the bag: still in, part sold, or out -- and
 *  the realised money only when a sale was priced. */
function did(r: PerfRow) {
  const real = r.realised_usd != null ? ` · ${signedUsd(r.realised_usd)} realised` : "";
  if (r.exited_at) return <span>exited {ago(r.exited_at)} ago{real}</span>;
  if (r.sold_share != null && r.sold_share > 0) {
    return <span>sold {Math.round(r.sold_share * 100)}%{real}</span>;
  }
  return <span className="muted">holding</span>;
}

/** A figure in the wallet row: the value, its label under it. */
function Fig({ label, children, title }: { label: string; children: React.ReactNode; title?: string }) {
  return (
    <span className="tp-fig" title={title}>
      <b>{children}</b>
      <span className="muted small">{label}</span>
    </span>
  );
}

function WalletBuys({ rows }: { rows: PerfRow[] }) {
  return (
    <Table
      head={["Token", "Bought", "Now", "Peak", "Wallet did"]}
      empty="No buy recorded."
      rows={rows.map((r) => [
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
  );
}

/** REMOVE, asked first (owner, 2026-10-16: "add a remove wallet button on
 *  individual row, what its gonna do is ask me a popup from where I wanna
 *  remove"). Lists the tracking rooms this wallet is tracked in (the Track
 *  modal's own read) and removes it from the one pressed, through the same
 *  route Track uses (`tracking: false`). Its past alerts stay on this page. */
function RemoveDialog({ w, onClose, onDone }: {
  w: WalletPerf; onClose: () => void; onDone: () => void;
}) {
  const path = `/wallets/${w.chain}/${w.wallet}/track`;
  const state = useLive<{ entries: { room: string; room_label: string }[] }>(path);
  const [busy, setBusy] = useState<string | null>(null);
  const remove = async (room: string, label: string) => {
    setBusy(room);
    try {
      // Remove = gone from the list (owner, 2026-10-21), its record kept.
      await api.post(path, { remove: true, room });
      toast.ok(`Removed ${w.name ?? "the wallet"} from ${label}`);
      onDone();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };
  const rooms = state.data?.entries ?? [];
  // Portalled: `main` is a container, so a fixed overlay inside it would be
  // boxed into the page column (the Track modal does the same).
  return createPortal(
    <div className="tw-scrim" role="presentation" onClick={onClose}>
      <div className="tw-modal tp-remove" role="dialog" aria-modal="true"
           aria-label="Remove tracked wallet" onClick={(e) => e.stopPropagation()}
           onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
        <h3>Remove {w.name ?? "this wallet"} from tracking</h3>
        <p className="muted small">
          Pick where to remove it from. It leaves that list and its alerts stop
          there; everything RayTrack recorded about it is kept, and Good wallets
          still judges it on that record.
        </p>
        {!state.data && !state.error ? <p className="muted small">Reading where it is tracked…</p>
          : state.error ? <p className="bad small">Could not read where it is tracked: {state.error}</p>
          : !rooms.length ? <p className="muted small">It is not tracked in any of your rooms now.</p>
          : (
            <div className="tp-remove-rooms">
              {rooms.map((r) => (
                <button key={r.room} className="danger" disabled={!!busy}
                        onClick={() => void remove(r.room, r.room_label)}>
                  {busy === r.room ? "Removing…" : `Remove from ${r.room_label}`}
                </button>
              ))}
            </div>
          )}
        <div className="tp-remove-foot">
          <button onClick={onClose} disabled={!!busy}>Cancel</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

export default function TrackedPerformance() {
  // The table changes only on a rebuild (4 hours, or Refresh); a slow poll
  // just picks that up.
  const live = useLive<Payload>("/tracked-performance", { interval: 300 });
  const [busy, setBusy] = useState(false);
  const [sort, setSort] = useState<Sort>("verdict");
  const [removing, setRemoving] = useState<WalletPerf | null>(null);
  const d = live.data;
  const rows = useMemo(() => d?.rows ?? [], [d]);
  const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
  const wallets = useMemo(() => {
    const all = [...(d?.wallets ?? [])];
    if (sort === "alerts") all.sort((a, b) => b.alerts - a.alerts);
    if (sort === "newest") all.sort((a, b) => b.last_alert_ts - a.last_alert_ts);
    return all;
  }, [d, sort]);
  const priced = rows.filter((r) => r.peak_multiple != null);
  const twoX = priced.filter((r) => (r.peak_multiple ?? 0) >= 2).length;
  const strong = wallets.filter((w) => w.verdict === "STRONG").length;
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
        purpose="Every tracked wallet, judged on how its alerts did."
        note="One row per tracked wallet: its alerts (each a buy it was tracked for), how many reached 2x, the median and best peak, the median now and its realised P&L. The verdict is over its alerts whose buy was priced: performing when 40% or more reached 2x or the median peak is 2x+, mixed from 20% and a 1.3x median, and too few to judge under 3. Click a wallet for its buys. Now and Peak count from the market price at the buy, the same figures the 2x / 3x replies use. Rebuilt every 4 hours; Refresh re-reads the market now. A dash is unknown, never 0x."
        meta={<span className="muted small">{updated}</span>}
        primary={
          <button className="primary" onClick={() => void refresh()}
                  disabled={busy || !!d?.building}>
            {busy || d?.building ? "Refreshing…" : "Refresh"}
          </button>
        }
      />
      <SummaryRow min={150}>
        <SummaryTile label="Tracked wallets" value={d?.wallets ? num(wallets.length) : null}
                     basis={`${num(strong)} performing on their alerts`} loading={!d} />
        <SummaryTile label="Alerts" value={d?.rows ? num(rows.length) : null}
                     basis={`each wallet's newest ${num(d?.max_per_wallet ?? 100)} buys`}
                     loading={!d} />
        <SummaryTile label="Reached 2x" value={d?.rows ? num(twoX) : null}
                     basis={`of ${num(priced.length)} with a priced buy`} loading={!d} />
        <SummaryTile label="Best peak" value={best ? mult(best.peak_multiple) : d?.rows ? "—" : null}
                     basis={best ? `$${best.symbol ?? "?"}` : "none priced yet"} loading={!d} />
      </SummaryRow>
      <Panel title="Tracked wallets"
             note={d?.error ? `the last refresh did not finish: ${d.error}` : "click a wallet for its buys"}
             actions={<Tabs value={sort} onChange={setSort} options={SORTS} />}>
        {!d && !live.error ? <p className="muted small">Loading…</p> : live.error && !d ? (
          <p className="bad small">Tracked performance could not be read: {live.error}</p>
        ) : !wallets.length ? (
          <p className="muted small">No tracked buy has been followed yet.</p>
        ) : (
          <div className="tp-list">
            {wallets.map((w) => {
              const [word, vt] = VERDICT[w.verdict];
              const buys = w.entries.map((id) => byId.get(id)).filter((r): r is PerfRow => !!r);
              return (
                <details key={`${w.chain}:${w.wallet}`} className="tp-wallet">
                  <summary>
                    <span className="tp-who">
                      <WalletLink chain={w.chain} address={w.wallet} from="tracked-performance" />
                      <span className="muted small">last alert {ago(w.last_alert_ts)} ago</span>
                    </span>
                    <span className="tp-verdict" title={w.verdict_why}>
                      <Badge tone={vt}>{word}</Badge>
                      <span className="muted small">{w.verdict_why}</span>
                    </span>
                    <span className="tp-figs">
                      <Fig label="alerts">{num(w.alerts)}</Fig>
                      <Fig label="reached 2x" title={`of ${w.priced} with a priced buy`}>
                        {w.priced ? `${num(w.hit_2x)} of ${num(w.priced)}` : "—"}
                      </Fig>
                      <Fig label="median peak"><span className={tone(w.median_peak)}>{mult(w.median_peak)}</span></Fig>
                      <Fig label={w.best_symbol ? `best · $${w.best_symbol}` : "best peak"}>
                        <span className={tone(w.best_peak)}>{mult(w.best_peak)}</span>
                      </Fig>
                      <Fig label="median now"><span className={tone(w.median_now)}>{mult(w.median_now)}</span></Fig>
                      <Fig label={w.realised_unknown ? `realised · ${w.realised_unknown} unpriced` : "realised"}
                           title={w.realised_unknown ? `${w.realised_unknown} sale(s) could not be priced, so this is over the priced ones only` : undefined}>
                        {w.realised_usd != null
                          ? <span className={w.realised_usd >= 0 ? "ok" : "bad"}>{signedUsd(w.realised_usd)}</span>
                          : "—"}
                      </Fig>
                    </span>
                  </summary>
                  <div className="tp-buys">
                    <div className="tp-acts">
                      <button className="tiny danger" onClick={() => setRemoving(w)}>Remove wallet…</button>
                    </div>
                    <WalletBuys rows={buys} />
                  </div>
                </details>
              );
            })}
          </div>
        )}
      </Panel>
      {removing && (
        <RemoveDialog w={removing} onClose={() => setRemoving(null)}
                      onDone={() => { setRemoving(null); live.reload(); }} />
      )}
    </>
  );
}
