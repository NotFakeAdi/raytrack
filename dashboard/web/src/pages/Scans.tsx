// Scan History: every scan, from Telegram or the dashboard, in ONE ledger.
//
// It read a `scans` table that nothing wrote, so it said "No scan recorded"
// while /scan ran every day. It now reads discovery_runs -- the same rows
// Discovery reads -- newest first, failed scans included. Opening a row shows
// the STORED result; it never starts a new scan.

import { Link, useNavigate } from "react-router-dom";
import Pager from "../components/Pager";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, Freshly, Panel, Table, TokenLink, ago, num, short } from "../lib/ui";
import { HeadCount, PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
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
  // No `isEmpty`: an empty ledger is the page's own block below (what was
  // checked, and where a scan comes from), not Body's generic sentence.
  const live = useLive<{ scans: LedgerRun[]; total: number }>(`/scans?${p}`, {
    interval: REFRESH.steady,
  });
  // The conclusion first, then what was looked at and where a scan comes
  // from (the 2026-10-14 UX brief: an empty list says what was checked).
  const filtered = !!(chain || okOnly);
  const emptyTitle = filtered ? "No scan matches these filters."
    : source === "TELEGRAM" ? "No Telegram scan in the last 30 days."
      : source === "DASHBOARD" ? "No dashboard scan in the last 30 days."
        : "No scan in the last 30 days.";
  const checked = `${source === "TELEGRAM" ? "Telegram scans"
    : source === "DASHBOARD" ? "dashboard scans"
      : source === "TOPTRADERS" ? "top-trader walks" : "every scan, Telegram and dashboard"
  }, last 30 days${filtered ? ", with the filters above" : ""}`;
  const emptyWhy = source === "DASHBOARD"
    ? "A scan run from Discovery lands here."
    : "A /scan <CA> in any chat, or a scan from Discovery, lands here.";

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the purpose is the
          registry's, the count and the ONE live pill beside the title, and
          the one thing this page leads to -- running a scan -- as its
          primary action. */}
      <PageHeader
        title="Scan History"
        note="Telegram /scan and dashboard scans land in the one ledger Discovery reads, failed scans included. Opening a row shows the stored result; it never starts a new scan."
        meta={<>
          <HeadCount n={live.data?.total} label="in 30 days" />
          <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                   cause={live.cause} />
        </>}
        primary={<Link className="button-link primary" to="/admin/discovery">Scan a token</Link>}
      />

      {/* LABELLED FILTER FIELDS (the redesign, 2026-10-15; 172.jpg's
          Period / Granularity / P&L / Status): each word above its 40px
          field, one band. */}
      <div className="filters scan-filters">
        <div className="lfields">
          <label className="lfield"><span>Source</span>
            <select value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">All sources</option>
              <option value="TELEGRAM">Telegram</option>
              <option value="DASHBOARD">Dashboard</option>
              <option value="TOPTRADERS">Top traders</option>
            </select>
          </label>
          <label className="lfield"><span>Chain</span>
            <select value={chain} onChange={(e) => setChain(e.target.value)}>
              <option value="">All chains</option>
              <ChainOptions />
            </select>
          </label>
          <label className="lfield"><span>Result</span>
            <select value={okOnly} onChange={(e) => setOkOnly(e.target.value)}>
              <option value="">Any result</option>
              <option value="true">Succeeded</option>
              <option value="false">Failed</option>
            </select>
          </label>
          <label className="lfield"><span>Order</span>
            <select value={order} onChange={(e) => setOrder(e.target.value)}>
              <option value="asc">#1 first</option>
              <option value="desc">Newest first</option>
            </select>
          </label>
        </div>
        <ClearFilters keys={FILTER_KEYS} />
      </div>

      {/* The count is the header's (unknown is no count, never "— scans").
          No pager before the first answer or over a failed one. */}
      <Panel title="Scans · last 30 days"
             note="Opening a row shows the stored result. It never starts a new scan."
             actions={live.data
               ? <Pager offset={offset} limit={PAGE} total={live.data.total ?? null}
                        onOffset={setOffset} />
               : undefined}>
        <Body live={live} what="the scan history">
          {(d) => !d.scans?.length ? (
            <EmptyBlock title={emptyTitle} checked={checked} why={emptyWhy}
                        at={live.updatedAt} />
          ) : (
            // `scan-table`: on a phone each row card stacks -- token and its
            // pill, then when, then top wallets beside Open -- so the outcome
            // AND the way in are on screen; the five columns sat behind "3
            // more columns" at 375 and Open was off the edge (rd-command).
            <div className="scan-table">
            <Table
              // ONE CLEAN TABLE OF SCANS (the redesign, 2026-10-15): five
              // columns in row cards, nothing behind a sideways scroll at
              // 1024. The token says its symbol, short contract and chain;
              // When carries who asked, how long it took and what changed
              // since that room's last scan; Top wallets carries the
              // categories. Status is the pill, second -- what and how it
              // ended first, so a phone sees the outcome without scrolling
              // (M11) -- and Open, last, is the visible way in.
              // (Before it, the qa-discovery audit's M11 had cut 13 columns
              // to nine, the outcome first.)
              variant="cards"
              head={["Token", "Status", "When", "Top wallets", ""]}
              align={[, , , "right", "right"]}
              label="Scan history"
              // Every run opens on its run page -- a walk too: the page reads
              // `run.kind` and heads a walk as the walk of its scan, with its
              // traders and no holder section. (The Top traders tab lists
              // good wallets now, not walks: the 2026-10-14 report.)
              onRow={(i) => nav(`/admin/discovery?run=${d.scans[i].id}`)}
              rows={d.scans.map((s) => [
                // A token with no symbol is its address ONCE (L5: the cell
                // repeated the truncated contract beside a CA column).
                // The symbol, then its chain and short contract under it: one
                // narrow column, so Open stays in view at 1024.
                <span key="t" className="scan-token">
                  <TokenLink chain={s.chain} token={s.token} symbol={s.symbol} />
                  <span className="scan-sym">
                    <Chain chain={s.chain} />
                    {s.symbol && <span className="mono small muted" title={s.token}>{short(s.token, 4, 4)}</span>}
                  </span>
                </span>,
                // THE OUTCOME'S WORD, its sentence on hover (the Track D
                // review, D7: this printed the raw exception cut at 28
                // characters). The raw text is on the run's page, folded.
                <Status key="st" s={s} />,
                // WHEN, and who asked on the line under it -- the person for
                // a Telegram scan, the place otherwise -- with how long it
                // took. The run number is the hover and Open's name.
                <span key="when" className="stack" title={`run #${s.id}`}>
                  <span>{ago(s.started_at)} ago <span className="muted small">· <Took ms={s.duration_ms} /></span></span>
                  <span className="muted small">
                    {s.source === "TELEGRAM" ? <><Who r={s} /> via Telegram</>
                      : s.source === "TOPTRADERS" ? "Top traders" : "Dashboard"}
                  </span>
                  {/* Only a Telegram scan is compared with the room's last
                      one; a dashboard scan says nothing here rather than
                      "not compared" on every row. */}
                  {s.what_changed && <span className="small"><Changed r={s} /></span>}
                </span>,
                // ONE quiet dash for a figure the run never recorded (L5:
                // "not read", "not recorded", "not recorded" on one row).
                <span key="n" className="pair">
                  {s.notable != null
                    ? <span title={s.holders_read != null ? `of ${num(s.holders_read)} holders read` : undefined}>
                        <b>{num(s.notable)}</b>
                        {s.holders_read != null && <span className="muted small"> of {num(s.holders_read)}</span>}
                      </span>
                    : <Unrecorded why={s.holders_read != null
                        ? `${num(s.holders_read)} holders read; top wallets not recorded`
                        : "not recorded for this run"} />}
                  {s.categories && Object.values(s.categories).some((v) => (v ?? 0) > 0)
                    && <Cats c={s.categories} />}
                </span>,
                <Link key="open" className="button-link tiny" aria-label={`Open run #${s.id}`}
                      to={`/admin/discovery?run=${s.id}`}>Open</Link>,
              ])}
            />
            </div>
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
  // Every status is a pill (L5: "done" was plain green text beside pills).
  if (s.status === "running") return <Badge tone="info">running</Badge>;
  if (!o || (o.code === "COMPLETE" && s.status === "done")) {
    return s.status === "done" ? <Badge tone="ok">done</Badge>
      : <Badge tone="bad" title="Open the run for what happened">{s.status}</Badge>;
  }
  return (
    <Badge tone={OUTCOME_TONE[o.code] ?? (s.status === "failed" ? "bad" : "muted")}
           title={o.sentence ?? undefined}>
      {o.label ?? o.code}
    </Badge>
  );
}

/** A figure the run never recorded: one quiet dash, the why on hover. */
function Unrecorded({ why }: { why: string }) {
  return <span className="muted unread" title={why} aria-label={why}>—</span>;
}

/** How long the scan took, one way for every row (L5: "0.0s" on one row,
 *  "not timed" on another). Under a tenth of a second is said so; a run
 *  with no time is the quiet dash. */
function Took({ ms }: { ms: number | null }) {
  if (ms == null) return <Unrecorded why="not timed" />;
  if (ms < 100) return <span title={`${ms} ms`}>&lt;0.1s</span>;
  return <>{(ms / 1000).toFixed(1)}s</>;
}

/** Whales / dormants / freshies the run found, as the ledger recorded them.
 *  Runs from before cohorts were counted say so rather than showing zeros. */
function Cats({ c }: { c?: Record<string, number> | null }) {
  if (!c) return <Unrecorded why="categories not recorded for this run" />;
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
