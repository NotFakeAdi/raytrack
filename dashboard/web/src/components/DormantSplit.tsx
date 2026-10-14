// Section 21: GOOD / PROVEN dormants against BAD / UNPROVEN dormants.
//
// A classification of every dormant wallet, never a filter that removes one:
// the two tabs together are all of them, the store keeps every one, and there
// is no delete button here or anywhere -- a dormant wallet is classified,
// never retired. Each row names the evidence that put it on its side (its
// graded re-entries, and what the ledger says it is as a trader) and, when
// it is unproven, what would decide it.
//
// The 2026-10-14 brief adds HOW MUCH OF ITS PAST IS READ: dormant wallets'
// history is read with no age bound, and the "History read" column says
// what the backfill actually covered -- "whole history" only when the read
// reached the wallet's first transaction (the server's one predicate),
// otherwise back to which date, why it stopped and what is missing. A row
// never read says so; it is never shown as an empty history.

import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { RosterWarnings, type RosterWarning } from "./RosterAction";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { CharacteristicChips, QUALITY_TONES, VerdictChip } from "./WalletQuality";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Chain, DataState, Panel, StaleNote, WalletLink, ago, num, pct, usd,
} from "../lib/ui";
import { useUrlNumber } from "../lib/urlstate";

const PAGE = 50;

interface Row {
  chain: string;
  wallet: string;
  side: "proven" | "unproven";
  verdict: "PROVEN" | "BAD" | "CONFLICTING" | "UNPROVEN";
  decided_by: string[];
  missing: string[];
  /** A Good wallets member's stored warnings: kept on the Good / Proven
   *  side (membership is permanent), never as if it met the rule. */
  roster_warnings?: RosterWarning[] | null;
  sightings: number;
  graded: number;
  median_pct: number | null;
  positive_rate: number | null;
  cohort: string;
  last_sighting_ts: number | null;
  longest_gap_days: number | null;
  best_confidence: number | null;
  capital_usd: number | null;
  evidence_state: string | null;
  trader_quality: string | null;
  concerns: string[] | null;
  characteristics: string[] | null;
  closed_positions: number | null;
  realised_usd: number | null;
  profit_factor: number | null;
  last_trade_ts: number | null;
  /** Why RayTrack calls it dormant, one line per source. */
  dormant_why: string[];
  /** How much of its past the backfill read; null when that could not be read. */
  history: History | null;
  history_why?: string;
}

interface History {
  state: string;
  from_ts: number | null;
  to_ts: number | null;
  full: boolean;
  pages: number;
  why: string;
  missing: string[];
  trades: number | null;
  unpriced_trades: number | null;
}

type Coverage = Record<string, number>;

interface Payload {
  rows: Row[];
  total: number;
  side: string;
  counts: Record<string, number>;
  labels?: Record<string, string>;
  coverage?: Record<string, Coverage>;
  coverage_read?: boolean;
  examined: number;
  unexamined: number;
  ledger_read: boolean;
  rule: Record<string, string>;
  note: string;
}

const day = (ts: number) => new Date(ts * 1000).toISOString().slice(0, 10);

/** One coverage line, every class named -- 0 is a count here (each wallet
 *  was examined), never a missing reading. */
function coverageLine(c: Coverage | undefined): string | null {
  if (!c) return null;
  const parts = [
    `${num(c.full)} whole history`,
    `${num(c.partial)} partial`,
    `${num(c.age_bounded)} cut at the age bound`,
    `${num(c.rereading)} re-reading past the old bound`,
    `${num(c.queued)} queued`,
    `${num(c.not_read)} not read yet`,
    `${num(c.failed)} failed`,
  ];
  if (c.unreadable) parts.push(`${num(c.unreadable)} coverage unreadable`);
  return parts.join(" · ");
}

function HistoryCell({ r }: { r: Row }) {
  const h = r.history;
  if (!h) return <DataState state="unknown" note={r.history_why ?? "Coverage could not be read this time."} />;
  if (h.state === "NOT_STARTED") return <DataState state="not_measured" note={h.why} />;
  if (!h.pages && !h.full) {
    return <VerdictChip label="History read" state={h.state} tone="muted" why={[h.why]} missing={h.missing} />;
  }
  return (
    <span className="stack">
      <VerdictChip label="History read" state={h.full ? "whole history" : "partial"}
                   tone={h.full ? "ok" : "warn"} why={[h.why]} missing={h.missing} />
      <span className="small muted">
        {h.from_ts ? `${h.full ? "since" : "back to"} ${day(h.from_ts)}` : "no date read"}
        {h.unpriced_trades ? ` · ${num(h.unpriced_trades)} of ${num(h.trades)} unpriced` : ""}
      </span>
    </span>
  );
}

const VERDICT_TONE: Record<string, "ok" | "bad" | "warn" | "muted"> = {
  PROVEN: "ok", BAD: "bad", CONFLICTING: "warn", UNPROVEN: "muted",
};

export default function DormantSplit({ side, chain }: {
  side: "proven" | "unproven"; chain: string;
}) {
  const [, peek] = usePeek();
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const q = new URLSearchParams({ side, limit: String(PAGE), offset: String(offset) });
  if (chain) q.set("chain", chain);
  const live = useLive<Payload>(`/intel/dormant/split?${q}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Payload).rows?.length,
  });
  const c = live.data?.counts ?? {};

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from="dormant" />
          <Chain chain={r.chain} />
          <RosterWarnings warnings={r.roster_warnings} />
        </span>
      ) },
    { key: "verdict", label: "Verdict",
      hint: "Hover for the evidence that decided it, why RayTrack calls it dormant, and what is still missing.",
      cell: (r) => (
        <VerdictChip label="Dormant split" state={r.verdict}
                     tone={VERDICT_TONE[r.verdict]}
                     why={[...r.decided_by, ...(r.dormant_why ?? []).map((w) => `dormant: ${w}`)]}
                     missing={r.missing} />
      ) },
    { key: "history", label: "History read",
      hint: "How much of this wallet's past the backfill has read. Whole history only when the read reached its first transaction; hover for why it stopped and what is missing.",
      cell: (r) => <HistoryCell r={r} /> },
    { key: "reentries", label: "Re-entries", align: "right",
      hint: "Dormant sightings, and how many had their outcome graded.",
      cell: (r) => <span>{num(r.sightings)} <span className="muted">· {num(r.graded)} graded</span></span> },
    { key: "median", label: "Median after", align: "right",
      hint: "The token's move 24h after each graded re-entry (a market outcome, not the wallet's P&L).",
      cell: (r) => (r.median_pct == null
        ? <DataState state="insufficient" note="No graded re-entry yet." />
        : <b className={r.median_pct >= 0 ? "ok" : "bad"}>{pct(r.median_pct)}</b>) },
    { key: "positive", label: "Positive", align: "right",
      cell: (r) => (r.positive_rate == null ? "—" : `${(r.positive_rate * 100).toFixed(0)}%`) },
    { key: "evidence", label: "Evidence",
      cell: (r) => (
        <VerdictChip label="Evidence" state={r.evidence_state}
                     tone={QUALITY_TONES.evidence[r.evidence_state ?? ""]}
                     empty="No recorded trades in the ledger to judge it on." />
      ) },
    { key: "quality", label: "Trader",
      cell: (r) => (
        <VerdictChip label="Trader quality" state={r.trader_quality}
                     tone={QUALITY_TONES.quality[r.trader_quality ?? ""]}
                     missing={r.concerns?.length ? r.concerns.map((x) => `concern: ${x.toLowerCase()}`) : undefined}
                     empty="No recorded trades in the ledger to judge it on." />
      ) },
    { key: "category", label: "Category",
      cell: (r) => <CharacteristicChips labels={r.characteristics} /> },
    { key: "realised", label: "Realised", align: "right",
      hint: "Realised over completed positions with a known result, from the ledger.",
      cell: (r) => (r.realised_usd == null
        ? <DataState state="not_measured" />
        : <span className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>) },
    { key: "gap", label: "Longest gap", align: "right",
      cell: (r) => (r.longest_gap_days == null ? "—" : `${r.longest_gap_days.toFixed(0)}d`) },
    { key: "last", label: "Last re-entry", align: "right",
      cell: (r) => (r.last_sighting_ts ? `${ago(r.last_sighting_ts)} ago` : "—") },
    // Open, and the rest behind one ⋯ -- and nothing here deletes.
    { key: "actions", label: "", cell: (r) => <WalletRowActions chain={r.chain} address={r.wallet} /> },
  ];

  return (
    <>
      <StaleNote reads={[{ what: "the dormant split", ...live }]} />
      <Panel
        title={`${live.data?.labels?.[side] ?? (side === "proven" ? "Good / Proven Dormants" : "Bad / Unproven Dormants")} · ${num(side === "proven" ? c.proven : c.unproven)}`}
        note={live.data?.note}
        actions={<>
          <ExportMenu label="Export" run={(fmt) => {
            const p = new URLSearchParams({ fmt, side });
            if (chain) p.set("chain", chain);
            return download(`/intel/dormant/split/export?${p}`);
          }} />
          <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />
        </>}
      >
        {live.data && (
          <div className="split-rule">
            <p className="small">
              <b>{side === "proven" ? "Proven" : "Bad"}:</b>{" "}
              {side === "proven" ? live.data.rule?.proven : live.data.rule?.bad}
            </p>
            {side === "unproven" && (
              <p className="small muted">
                <b>Conflicting:</b> {live.data.rule?.conflicting} <b>Unproven:</b> {live.data.rule?.unproven}
              </p>
            )}
            <p className="small muted">
              {num(c.proven)} proven · {num(c.bad)} bad · {num(c.conflicting)} conflicting ·{" "}
              {num(c.no_evidence)} with no evidence yet
              {" "}— {num(live.data.examined)} dormant wallets examined
              {live.data.unexamined ? `, ${num(live.data.unexamined)} older ones not in this pass` : ""}.
              {!live.data.ledger_read && " The ledger could not be read this time; sides rest on re-entries alone."}
            </p>
            {live.data.coverage_read === false ? (
              <p className="small muted">History coverage could not be read this time.</p>
            ) : coverageLine(live.data.coverage?.[side]) && (
              <p className="small muted">
                <b>History read:</b> {coverageLine(live.data.coverage?.[side])}.
              </p>
            )}
          </div>
        )}
        <Body live={live} rows={8}
              empty={side === "proven"
                ? "No dormant wallet has proven itself yet: none has 3+ graded re-entries that gained, or a CONSISTENT-or-better ledger. They stay on the other tab until one does."
                : "Every dormant wallet examined is proven. Nothing is unproven or bad right now."}>
          {(d) => (
            <DataTable rows={d.rows} columns={columns} dense tableId={`dormant-${side}`}
                       rowKey={(r) => `${r.chain}:${r.wallet}`}
                       onRow={(r) => peek("wallet", r.chain, r.wallet)}
                       note={side === "proven"
                         ? "Strongest trader verdict first, then the best wake-ups."
                         : "Bad first (the finding), then conflicting evidence, then wallets with no evidence yet. None is ever deleted."} />
          )}
        </Body>
      </Panel>
    </>
  );
}
