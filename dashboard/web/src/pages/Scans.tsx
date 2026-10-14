// Scan History: every scan, from Telegram or the dashboard, in ONE ledger.
//
// It read a `scans` table that nothing wrote, so it said "No scan recorded"
// while /scan ran every day. It now reads discovery_runs -- the same rows
// Discovery reads -- newest first, failed scans included. Opening a row shows
// the STORED result; it never starts a new scan.

import { useNavigate } from "react-router-dom";
import Pager from "../components/Pager";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, Freshly, Panel, Table, TokenLink, ago, num, short } from "../lib/ui";
import ChainOptions from "../components/ChainOptions";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";
import { OUTCOME_TONE, type ScanOutcome } from "../components/ScanProgress";

export interface LedgerRun {
  id: number; chain: string; token: string; symbol: string | null;
  started_at: number; status: string; source: string;
  telegram_id: number | null; telegram_username: string | null;
  telegram_name: string | null; chat_id: number | null; chat_type: string | null;
  holders_read: number | null; notable: number | null; enriched: number | null;
  usable: number | null; needs_evidence: number | null; excluded: number;
  duration_ms: number | null; error: string | null;
  /** The scan's outcome in the one vocabulary, with its ONE sentence when
   *  it is not a plain complete read (`query_service.scans`). */
  outcome?: ScanOutcome | null;
  categories?: Record<string, number> | null;
  what_changed?: { available: boolean; reason?: string | null;
                   counts?: Record<string, number> } | null;
}

const PAGE = 25;
const FILTER_KEYS = ["chain", "result", "source"] as const;

/** Who asked: the Telegram username when there is one, else the durable id. */
export function Who({ r }: { r: LedgerRun }) {
  if (r.source === "TOPTRADERS") return <span className="muted">top traders</span>;
  if (r.source !== "TELEGRAM") return <span className="muted">dashboard</span>;
  if (r.telegram_username) return <span title={`Telegram id ${r.telegram_id}`}>@{r.telegram_username}</span>;
  if (r.telegram_name) return <span title={`Telegram id ${r.telegram_id}`}>{r.telegram_name}</span>;
  return r.telegram_id
    ? <span className="mono small">{r.telegram_id}</span>
    : <span className="muted">unknown user</span>;
}

/** The scan-to-scan diff, in a few words. Only Telegram scans have one. */
export function Changed({ r }: { r: LedgerRun }) {
  const d = r.what_changed;
  if (!d) return <span className="muted">not compared</span>;
  if (!d.available) return <span className="muted" title={d.reason ?? ""}>first scan / baseline</span>;
  const c = d.counts ?? {};
  const bits = [["new", "+"], ["gone", "−"], ["upsized", "▲"], ["reduced", "▼"]]
    .filter(([k]) => c[k]).map(([k, s]) => `${s}${c[k]} ${k}`);
  return bits.length ? <span>{bits.join(" · ")}</span> : <span className="muted">no change</span>;
}

export default function Scans() {
  const nav = useNavigate();
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [okOnly, setOkOnly] = useUrlState<string>("result", "");
  const [source, setSource] = useUrlState<string>("source", "");
  const [order, setOrder] = useUrlState<string>("order", "asc", ["asc", "desc"]);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const p = new URLSearchParams({ days: "30", limit: String(PAGE), offset: String(offset), order });
  if (chain) p.set("chain", chain);
  if (okOnly) p.set("ok", okOnly);
  if (source) p.set("source", source);
  const live = useLive<{ scans: LedgerRun[]; total: number }>(`/scans?${p}`, {
    interval: REFRESH.steady,
    isEmpty: (d) => !(d as { scans: LedgerRun[] }).scans?.length,
  });
  const empty = source === "TELEGRAM"
    ? "No Telegram scans in the last 30 days. A /scan <CA> in any chat lands here."
    : source === "DASHBOARD"
      ? "No dashboard scans in the last 30 days. Run one from Discovery."
      : "No scans in the last 30 days, from Telegram or the dashboard.";

  return (
    <>
      <div className="page-head">
        <h1>Scan History</h1>
        <span className="sub">every scan — Telegram and dashboard — who asked, and what it found</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters">
        <label>Source</label>
        <select value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">all</option>
          <option value="TELEGRAM">Telegram</option>
          <option value="DASHBOARD">Dashboard</option>
          <option value="TOPTRADERS">Top traders</option>
        </select>
        <label>Chain</label>
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          <ChainOptions />
        </select>
        <label>Result</label>
        <select value={okOnly} onChange={(e) => setOkOnly(e.target.value)}>
          <option value="">any</option>
          <option value="true">succeeded</option>
          <option value="false">failed</option>
        </select>
        <label>Order</label>
        <select value={order} onChange={(e) => setOrder(e.target.value)}>
          <option value="asc">#1 first</option>
          <option value="desc">newest first</option>
        </select>
        <ClearFilters keys={FILTER_KEYS} />
      </div>

      <Panel title={`${num(live.data?.total)} scans`}
             note="Opening a row shows the stored result. It never starts a new scan."
             actions={<Pager offset={offset} limit={PAGE} total={live.data?.total ?? null}
                             onOffset={setOffset} />}>
        <Body live={live} empty={empty}>
          {(d) => (
            <Table
              head={["Run", "When", "Source", "User", "Token", "CA", "Chain", "Status",
                     "Holders read", "Notable", "Categories", "Took", "What changed"]}
              // Counts line up on the right; "What changed" wraps rather
              // than widening a thirteen-column table.
              align={[, , , , , , , , "right", "right", , "right"]}
              wrap={[, , , , , , , , , , , , true]}
              label="Scan history; scrolls to show every column"
              // Every run opens on its run page -- a walk too: the page reads
              // `run.kind` and heads a walk as the walk of its scan, with its
              // traders and no holder section. (The Top traders tab lists
              // good wallets now, not walks: the 2026-10-14 report.)
              onRow={(i) => nav(`/admin/discovery?run=${d.scans[i].id}`)}
              rows={d.scans.map((s) => [
                `#${s.id}`,
                `${ago(s.started_at)} ago`,
                <Badge key="s" tone={s.source === "TELEGRAM" ? "info" : "muted"}>
                  {s.source === "TELEGRAM" ? "Telegram"
                    : s.source === "TOPTRADERS" ? "Top traders" : "Dashboard"}</Badge>,
                <Who key="w" r={s} />,
                <TokenLink key="t" chain={s.chain} token={s.token} symbol={s.symbol} />,
                <span key="ca" className="mono small muted" title={s.token}>{short(s.token, 4, 4)}</span>,
                <Chain key="c" chain={s.chain} />,
                // THE OUTCOME'S WORD, its sentence on hover (the Track D
                // review, D7: this printed the raw exception cut at 28
                // characters). The raw text is on the run's page, folded.
                <Status key="st" s={s} />,
                s.holders_read != null ? num(s.holders_read) : <span className="muted">not read</span>,
                s.notable != null ? num(s.notable) : <span className="muted">not recorded</span>,
                <Cats key="cat" c={s.categories} />,
                s.duration_ms ? `${(s.duration_ms / 1000).toFixed(1)}s` : <span className="muted">not timed</span>,
                <Changed key="ch" r={s} />,
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}

/** A run's status as its outcome's word -- complete, partial, provider
 *  refused, quota or key... -- with the one sentence on hover. An older
 *  payload without an outcome keeps the plain status word, never the raw
 *  exception text. */
function Status({ s }: { s: LedgerRun }) {
  const o = s.outcome;
  if (s.status === "running") return <span className="muted">running</span>;
  if (!o || (o.code === "COMPLETE" && s.status === "done")) {
    return s.status === "done" ? <span className="ok">done</span>
      : <Badge tone="bad" title="Open the run for what happened">{s.status}</Badge>;
  }
  return (
    <Badge tone={OUTCOME_TONE[o.code] ?? (s.status === "failed" ? "bad" : "muted")}
           title={o.sentence ?? undefined}>
      {o.label ?? o.code}
    </Badge>
  );
}

/** Whales / dormants / freshies the run found, as the ledger recorded them.
 *  Runs from before cohorts were counted say so rather than showing zeros. */
function Cats({ c }: { c?: Record<string, number> | null }) {
  if (!c) return <span className="muted small">not recorded</span>;
  // Category TAGS in the category colours, not emoji: an emoji renders in
  // a different style on every platform and is the one thing on the page
  // that does not look like the rest of it.
  const parts = (["whale", "dormant", "freshie"] as const)
    .filter((k) => (c[k] ?? 0) > 0);
  return parts.length ? (
    <span className="qchips" title="whales · dormants · freshies">
      {parts.map((k) => (
        <span key={k} className={`qchip q-${k}`}>{k} {c[k]}</span>
      ))}
    </span>
  ) : <span className="muted small">none</span>;
}
