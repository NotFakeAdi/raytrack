// One characteristic list: Freshies, Whales, Rich, classified Dormant --
// and (the 2026-10-09 brief) GOOD, the good-wallet roster, on Good wallets;
// since the 2026-10-10 report also WATCH (worth watching) and GOOD_OR_WATCH
// (both tiers), each row saying which tier and why.
//
// Section 69. The overview's characteristic tiles counted wallets no page
// could list -- the count was decided live over the registry and the lists
// that existed (Discovery's groups, a min-worth filter on the inventory)
// were different sets. This list reads `/intel/characteristic/{label}`,
// which is the SAME stored verdicts (`wallet_verdicts`) the tile counts, so
// the tile's number is this list's total. Freshies.tsx, Whales.tsx and the
// Dormant page's Classified view are this component with a label.
//
// What a wallet IS (fresh, whale, rich, dormant) says nothing about how
// good it is, so the evidence and the trader verdict sit beside the label
// with their reasons -- never a single score.

import type { ReactNode } from "react";
import ChainTabs from "./ChainTabs";
import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { Segmented } from "./Segmented";
import { TrackButton } from "./TrackWalletModal";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { CharacteristicChips, QUALITY_TONES, VerdictChip } from "./WalletQuality";
import { download } from "../lib/api";
import { filterParams } from "../lib/intel";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, DataState, Panel, Prov, StaleNote, WalletLink,
  Worth, ago, num, usd,
} from "../lib/ui";
import { useUrlFilters, useUrlNumber } from "../lib/urlstate";

const PAGE = 50;

export interface SetRow {
  chain: string;
  wallet: string;
  nickname?: string | null;
  evidence_state: string | null;
  trader_quality: string | null;
  signal_quality: string | null;
  data_confidence: string | null;
  characteristics: string[];
  concerns: string[];
  behaviour: string | null;
  why: string[];
  realised_usd: number | null;
  realised_state: string | null;
  graded_positions: number | null;
  coverage_mode: string | null;
  history_complete: boolean;
  assessed_at: number | null;
  worth_usd: number | null;
  worth_kind: string | null;
  first_seen: number | null;
  last_seen: number | null;
  observations: number | null;
  tx_count: number | null;
  first_tx_ts: number | null;
  // Verdicts the engine may add; drawn when a row carries them.
  follow_state?: string | null;
  recent_form?: string | null;
  // GOOD only: on the roster since, the roster's own reason, and whether
  // somebody already tracks the wallet (null when that could not be read).
  good_since?: number | null;
  good_why?: string | null;
  tracked?: boolean | null;
  // GOOD / WATCH / GOOD_OR_WATCH: which tier the row is in, and why (the
  // roster's reason, or the verdict's evidence and realised P&L).
  tier?: "good" | "watch" | null;
  tier_why?: string | null;
}

export interface SetPayload {
  ok?: boolean;
  rows: SetRow[];
  total: number;
  label: string;
  orders?: string[];
  source?: string;
  note?: string;
  error?: string;
  /** GOOD / WATCH / GOOD_OR_WATCH: each tier's count under the list's own
   *  chain and Tracked filter -- the numbers its tier chips show. */
  tiers?: { good: number; watch: number; all: number } | null;
  /** This list's wallets nobody tracks yet; null when unreadable. */
  not_tracked?: number | null;
}

const ORDER_WORDS: Record<string, string> = {
  evidence: "Evidence", worth: "Worth", realised: "Realised", recent: "Last seen",
};

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

export default function WalletSetTable({ label, title, defaultOrder = "evidence",
                                         blurb, from, tracked, track, empty,
                                         tableNote, controls }: {
  /** DORMANT, FRESHIE, WHALE or RICH: the stored characteristic. GOOD: the
   *  good-wallet roster (the 2026-10-09 brief). */
  label: string;
  title: string;
  defaultOrder?: string;
  /** What this category is, in a sentence, above the table. */
  blurb: string;
  /** The `from=` context a wallet page opened from here carries. */
  from: string;
  /** The Tracked filter, owned by the page (its URL key): "no" lists only
   *  the wallets nobody tracks yet. Passed to the list AND its export, so
   *  the file is the screen. Absent or "all" sends nothing. */
  tracked?: string;
  /** A Track button on every row nobody tracks yet (Good wallets). */
  track?: boolean;
  /** The empty list's reason, when the generic one is wrong for the list. */
  empty?: string;
  /** The line under the table, when the generic one is wrong for the list. */
  tableNote?: string;
  /** More filters beside chain and order, drawn from THIS list's payload,
   *  so a chip's count is the list's own (Good wallets' tier chips). */
  controls?: (d: SetPayload | null) => ReactNode;
}) {
  const [, peek] = usePeek();
  const [f, setF] = useUrlFilters({ chain: "", order: defaultOrder });
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const scope = tracked && tracked !== "all" ? { tracked } : {};
  const live = useLive<SetPayload>(
    `/intel/characteristic/${label}?${filterParams({ ...f, ...scope, limit: PAGE, offset })}`,
    { interval: REFRESH.slow });
  const d = live.data;
  const orders = d?.orders ?? Object.keys(ORDER_WORDS);

  const columns: Column<SetRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from={from} />
          <Chain chain={r.chain} />
        </span>
      ) },
    // Good wallets' two tiers: which one, and why, on every row.
    ...(d?.rows?.some((r) => r.tier) ? [{
      key: "tier", label: "Tier",
      hint: "Good: on the good-wallet roster (announced to the Home group). Worth watching: measured, profitable, not vetoed, not good yet (never announced).",
      cell: (r: SetRow) => (r.tier ? (
        <span className="stack">
          <Badge tone={r.tier === "good" ? "ok" : "info"}>
            {r.tier === "good" ? "good" : "worth watching"}</Badge>
          {r.tier_why && <span className="muted small">{r.tier_why}</span>}
        </span>
      ) : <span className="muted">—</span>),
    }] : []),
    { key: "evidence", label: "Evidence",
      hint: "How much the record can bear, from the stored verdict. Hover for what earned it.",
      cell: (r) => (
        <VerdictChip label="Evidence" state={r.evidence_state}
                     tone={QUALITY_TONES.evidence[r.evidence_state ?? ""]}
                     why={r.why}
                     empty="No evidence verdict was stored for this wallet." />
      ) },
    { key: "quality", label: "Trader",
      hint: "Trader quality from the ledger (UNPROVEN → EXCEPTIONAL).",
      cell: (r) => (
        <VerdictChip label="Trader quality" state={r.trader_quality}
                     tone={QUALITY_TONES.quality[r.trader_quality ?? ""]}
                     missing={r.concerns?.length ? r.concerns.map((c) => `concern: ${word(c)}`) : undefined} />
      ) },
    { key: "why", label: "Why",
      hint: "The stored verdict's checkable reasons: closed positions, profit factor, profitable tokens.",
      cell: (r) => (r.why?.length
        ? <span className="small">{r.why.slice(0, 2).join(" · ")}</span>
        : <span className="muted small">nothing proven yet</span>) },
    { key: "realised", label: "Realised", align: "right",
      hint: "Lifetime realised P&L as the ledger measured it when the verdict was stored. Unknown is never $0.",
      cell: (r) => (r.realised_usd == null
        ? <DataState state="not_measured" />
        : <Prov source="RayTrack ledger (stored verdict)" at={r.assessed_at}
                chain={r.chain} subject={r.wallet}
                method="Proceeds minus weighted-average cost of every sell, over the priced share of each bag."
                basis={r.realised_state ? `realised ${word(r.realised_state)}` : null}>
            <span className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
          </Prov>) },
    { key: "sample", label: "Sample", abbr: "Graded", align: "right",
      hint: "Completed positions whose result is fully known — the sample behind every verdict on the row.",
      cell: (r) => num(r.graded_positions) },
    { key: "worth", label: "Worth", align: "right",
      hint: "The largest known figure for the wallet; a floor is marked as one.",
      cell: (r) => <Worth usd={r.worth_usd} kind={r.worth_kind} /> },
    { key: "behaviour", label: "Behaviour",
      cell: (r) => (r.behaviour && r.behaviour !== "UNKNOWN"
        ? <Badge tone="info">{word(r.behaviour)}</Badge>
        : <DataState state="insufficient" note="Too few completed positions to name how it trades." />) },
    { key: "category", label: "Category",
      cell: (r) => <CharacteristicChips labels={r.characteristics} /> },
    { key: "confidence", label: "Confidence",
      cell: (r) => (
        <VerdictChip label="Data confidence" state={r.data_confidence}
                     tone={QUALITY_TONES.confidence[r.data_confidence ?? ""]} />
      ) },
    ...(d?.rows?.some((r) => r.follow_state) ? [{
      key: "follow", label: "Follow",
      cell: (r: SetRow) => (r.follow_state
        ? <Badge tone={r.follow_state === "FOLLOW" ? "ok" : r.follow_state === "DO_NOT_FOLLOW" ? "bad" : "muted"}>
            {word(r.follow_state)}</Badge>
        : <span className="muted">—</span>),
    }] : []),
    { key: "first_tx", label: "First transaction", abbr: "First tx", align: "right",
      hint: "The wallet's first transaction on chain, when its history was read.",
      cell: (r) => (r.first_tx_ts ? `${ago(r.first_tx_ts)} ago` : <span className="muted">—</span>) },
    { key: "seen", label: "Last seen", align: "right",
      cell: (r) => (r.last_seen ? `${ago(r.last_seen)} ago` : <span className="muted">—</span>) },
    { key: "observations", label: "Observations", abbr: "Obs", align: "right",
      hint: "Times RayTrack saw the wallet: alerts, scans and discovery sightings.",
      cell: (r) => num(r.observations) },
    { key: "actions", label: "",
      cell: (r) => (track ? (
        <span className="row">
          {/* Tracked already: said, not offered again. Unknown (the
              tracking store did not answer) still offers Track -- the
              modal reads the wallet's own state. */}
          {r.tracked ? <Badge tone="ok">tracked</Badge>
            : <TrackButton chain={r.chain} address={r.wallet} onTracked={() => live.reload()} />}
          <WalletRowActions chain={r.chain} address={r.wallet} />
        </span>
      ) : <WalletRowActions chain={r.chain} address={r.wallet} />) },
  ];

  return (
    <>
      <StaleNote reads={[{ what: `the ${title.toLowerCase()} list`, ...live }]} />
      <p className="muted small set-blurb">{blurb}</p>
      <div className="filters wrap">
        <ChainTabs value={String(f.chain)} onChange={(v) => setF((o) => ({ ...o, chain: v }))} />
        <Segmented label="Order" value={String(f.order)}
                   onChange={(v) => setF((o) => ({ ...o, order: v }))}
                   options={orders.map((o) => [o, ORDER_WORDS[o] ?? o] as [string, string])} />
        {controls?.(d ?? null)}
      </div>
      <Panel
        title={`${num(d?.total ?? null)} ${title.toLowerCase()}`}
        note={d?.note}
        live={{ state: live.state, updatedAt: live.updatedAt, error: live.error }}
        actions={<>
          {/* The page's filters minus paging: the file is every wallet the
              list counts, not the fifty on screen. */}
          <ExportMenu label="Export" run={(fmt) => {
            const p = filterParams({ ...f, ...scope, fmt });
            return download(`/intel/characteristic/${label}/export?${p}`);
          }} />
          <Pager offset={offset} limit={PAGE} total={d ? d.total : null}
                 onOffset={setOffset} />
        </>}
      >
        <Body live={live} rows={8}>
          {(p) => (
            <DataTable
              rows={p.rows}
              columns={columns}
              dense
              tableId={`set-${label.toLowerCase()}`}
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              onRow={(r) => peek("wallet", r.chain, r.wallet)}
              empty={p.error ?? empty ?? `No wallet's stored verdict is marked ${word(label)} yet. Verdicts are written for wallets with recorded trades as the evaluator reaches them.`}
              note={tableNote ?? "From the stored quality verdicts — the rows the overview tile counts. A dash is unknown, never zero."}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
