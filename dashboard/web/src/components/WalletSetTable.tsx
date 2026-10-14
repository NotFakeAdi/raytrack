// One characteristic list: Freshies, Whales, Rich, classified Dormant --
// and (the 2026-10-09 brief) GOOD, the good-wallet roster, on Good wallets;
// since the 2026-10-10 report also WATCH (worth watching, its own research
// page since the 2026-10-11 spec), each row saying which tier and why.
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
//
// THE GOOD LAYOUT (the 2026-10-11 spec, `layout="good"`): the owner's twelve
// columns in the owner's order -- wallet, chain, quality verdict, win rate
// for the selected window, completed trades and tokens, realised P&L,
// consistency, behaviour, characteristics, data confidence, recent activity,
// Track -- and every other column `secondary` (in COLUMNS, hidden by
// default). The win rate is the server's: `horizon` goes to the list AND the
// export, and the record each row carries is the ledger's position win rate
// for that window, or the reason there is none (never a 0%).

import type { ReactNode } from "react";
import ChainTabs, { type FeatureKey } from "./ChainTabs";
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
  Badge, Body, Chain, DataState, type State, Panel, Prov, StaleNote, WalletLink,
  Worth, ago, num, usd,
} from "../lib/ui";
import { useUrlFilters, useUrlNumber } from "../lib/urlstate";

const PAGE = 50;

/** One wallet's win rate over one window (`wallet_overview._win_record`):
 *  copied from the ledger's horizon row. `win_rate` is set ONLY when the
 *  state is measured; otherwise `why` says what is missing. */
export interface WindowRecord {
  horizon: string;
  state: "measured" | "insufficient" | "not_measured" | "unavailable";
  why: string;
  win_rate: number | null;
  closed: number | null;
  graded: number | null;
  ungraded: number | null;
  winning: number | null;
  losing: number | null;
  tokens: number | null;
  realised_usd: number | null;
  days_covered: number | null;
}

/** Consistency over the whole recorded history (`_life_record`), withheld
 *  under the concern floor -- a profit factor over three trades is noise. */
export interface LifeRecord {
  state: "measured" | "insufficient" | "not_measured" | "unavailable";
  why: string;
  graded: number | null;
  tokens: number | null;
  profit_factor: number | null;
  profit_factor_note: string | null;
  outlier_share_pct: number | null;
  best_token_share_pct: number | null;
  pnl_excl_best_usd: number | null;
}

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
  activity_state?: string | null;
  lifetime_quality?: string | null;
  // Verdicts the engine may add; drawn when a row carries them.
  follow_state?: string | null;
  recent_form?: string | null;
  // GOOD only: on the roster since, the roster's quality word and its own
  // reason, and whether somebody already tracks the wallet (null when that
  // could not be read).
  good_since?: number | null;
  good_why?: string | null;
  good_label?: string | null;
  tracked?: boolean | null;
  // GOOD / WATCH: which tier the row is in, and why (the roster's reason,
  // or the verdict's evidence and realised P&L).
  tier?: "good" | "watch" | null;
  tier_why?: string | null;
  // With a `horizon`: the window's record, the lifetime consistency and the
  // newest recorded trade, from ONE batched ledger read for the page. null
  // when that read failed (the payload's `record_error` says so).
  record?: WindowRecord | null;
  lifetime?: LifeRecord | null;
  last_trade_ts?: number | null;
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
  /** GOOD / WATCH: each tier's count under the list's own chain and
   *  Tracked filter. */
  tiers?: { good: number; watch: number } | null;
  /** This list's wallets nobody tracks yet; null when unreadable. */
  not_tracked?: number | null;
  /** The window the records are for (null without one), the windows the
   *  server offers, the graded floor under which a win rate is withheld,
   *  how it is computed, and why the records are missing when they are. */
  horizon?: string | null;
  horizons?: string[];
  win_rate_min?: number;
  record_method?: string;
  record_error?: string | null;
}

const ORDER_WORDS: Record<string, string> = {
  evidence: "Evidence", worth: "Worth", realised: "Realised", recent: "Last seen",
};

/** The stored concerns that are about consistency -- one trade or one token
 *  carrying the record, a losing streak, a deep drawdown. */
const CONSISTENCY_CONCERNS = ["INCONSISTENT", "ONE_HIT", "OUTLIER_DEPENDENT",
                              "TOKEN_DEPENDENT", "HIGH_DRAWDOWN"];

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();
const plural = (n: number, one: string) => `${num(n)} ${one}${n === 1 ? "" : "s"}`;

/** A window record's reason, as the word and its why. A record the batch
 *  could not read is UNAVAILABLE with the payload's own words. `brief`: the
 *  word only, the why on hover -- for the cells beside the win rate, which
 *  already prints the same reason in full. */
function NoRecord({ rec, error, brief }: { rec: WindowRecord | LifeRecord | null | undefined;
                                           error?: string | null; brief?: boolean }) {
  if (!rec) {
    return <DataState state="unavailable" note={error ?? "The ledger read for this page did not answer."} />;
  }
  // "measured" never reaches here with a figure missing; if it ever did, the
  // cell says unknown rather than inventing one.
  const state = (rec.state === "measured" ? "unknown" : rec.state) as State;
  return (
    <span className="stack">
      <DataState state={state} note={rec.why || undefined} />
      {rec.why && !brief && <span className="muted small set-why">{rec.why}</span>}
    </span>
  );
}

export default function WalletSetTable({ label, title, defaultOrder = "evidence",
                                         blurb, from, tracked, track, empty,
                                         tableNote, controls, layout = "set",
                                         horizon, feature = "quality" }: {
  /** DORMANT, FRESHIE, WHALE or RICH: the stored characteristic. GOOD: the
   *  good-wallet roster (the 2026-10-09 brief). WATCH: worth watching. */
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
   *  so a count is the list's own (Good wallets' Tracked and Win rate). */
  controls?: (d: SetPayload | null) => ReactNode;
  /** "good": the Good wallets columns (the 2026-10-11 spec). "set": the
   *  characteristic lists, unchanged. */
  layout?: "set" | "good";
  /** The win-rate window (30d / 60d / 90d), owned by the page's URL. Sent to
   *  the list AND the export; the server recalculates from the ledger. */
  horizon?: string;
  /** Which chains the chain tabs offer: these lists are STORED VERDICTS
   *  (roster, characteristics), judged from the trades a history read
   *  stored, so "quality" -- a chain with no history path is hidden with
   *  the server's why, one with no key configured stays and is marked. */
  feature?: FeatureKey;
}) {
  const [, peek] = usePeek();
  const [f, setF] = useUrlFilters({ chain: "", order: defaultOrder });
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const scope = {
    ...(tracked && tracked !== "all" ? { tracked } : {}),
    ...(horizon ? { horizon } : {}),
  };
  const live = useLive<SetPayload>(
    `/intel/characteristic/${label}?${filterParams({ ...f, ...scope, limit: PAGE, offset })}`,
    { interval: REFRESH.slow });
  const d = live.data;
  const orders = d?.orders ?? Object.keys(ORDER_WORDS);
  const good = layout === "good";
  const H = (d?.horizon ?? horizon ?? "").toUpperCase();

  const trackCell = (r: SetRow) => (track ? (
    <span className="row">
      {/* Tracked already: said, not offered again. Unknown (the
          tracking store did not answer) still offers Track -- the
          modal reads the wallet's own state. */}
      {r.tracked ? <Badge tone="ok">tracked</Badge>
        : <TrackButton chain={r.chain} address={r.wallet} onTracked={() => live.reload()} />}
      <WalletRowActions chain={r.chain} address={r.wallet} />
    </span>
  ) : <WalletRowActions chain={r.chain} address={r.wallet} />);

  // The columns both layouts share, by key.
  const evidence: Column<SetRow> = { key: "evidence", label: "Evidence",
    hint: "How much the record can bear, from the stored verdict. Hover for what earned it.",
    cell: (r) => (
      <VerdictChip label="Evidence" state={r.evidence_state}
                   tone={QUALITY_TONES.evidence[r.evidence_state ?? ""]}
                   why={r.why}
                   empty="No evidence verdict was stored for this wallet." />
    ) };
  const quality: Column<SetRow> = { key: "quality", label: "Trader",
    hint: "Trader quality from the ledger (UNPROVEN → EXCEPTIONAL).",
    cell: (r) => (
      <VerdictChip label="Trader quality" state={r.trader_quality}
                   tone={QUALITY_TONES.quality[r.trader_quality ?? ""]}
                   missing={r.concerns?.length ? r.concerns.map((c) => `concern: ${word(c)}`) : undefined} />
    ) };
  const why: Column<SetRow> = { key: "why", label: "Why",
    hint: "The stored verdict's checkable reasons: closed positions, profit factor, profitable tokens.",
    cell: (r) => (r.why?.length
      ? <span className="small">{r.why.slice(0, 2).join(" · ")}</span>
      : <span className="muted small">nothing proven yet</span>) };
  const worth: Column<SetRow> = { key: "worth", label: "Worth", align: "right",
    hint: "The largest known figure for the wallet; a floor is marked as one.",
    cell: (r) => <Worth usd={r.worth_usd} kind={r.worth_kind} /> };
  const behaviour: Column<SetRow> = { key: "behaviour", label: "Behaviour",
    cell: (r) => (r.behaviour && r.behaviour !== "UNKNOWN"
      ? <Badge tone="info">{word(r.behaviour)}</Badge>
      : <DataState state="insufficient" note="Too few completed positions to name how it trades." />) };
  const category: Column<SetRow> = { key: "category", label: "Category",
    hint: "What the wallet is (dormant, freshie, whale, rich) — never how good it is.",
    cell: (r) => <CharacteristicChips labels={r.characteristics} /> };
  const confidence: Column<SetRow> = { key: "confidence", label: "Confidence",
    hint: "How complete the data behind the verdict is.",
    cell: (r) => (
      <VerdictChip label="Data confidence" state={r.data_confidence}
                   tone={QUALITY_TONES.confidence[r.data_confidence ?? ""]} />
    ) };
  const follow: Column<SetRow> = { key: "follow", label: "Follow",
    cell: (r: SetRow) => (r.follow_state
      ? <Badge tone={r.follow_state === "FOLLOW" ? "ok" : r.follow_state === "DO_NOT_FOLLOW" ? "bad" : "muted"}>
          {word(r.follow_state)}</Badge>
      : <span className="muted">—</span>) };
  const firstTx: Column<SetRow> = { key: "first_tx", label: "First transaction", abbr: "First tx", align: "right",
    hint: "The wallet's first transaction on chain, when its history was read.",
    cell: (r) => (r.first_tx_ts ? `${ago(r.first_tx_ts)} ago` : <span className="muted">—</span>) };
  const observations: Column<SetRow> = { key: "observations", label: "Observations", abbr: "Obs", align: "right",
    hint: "Times RayTrack saw the wallet: alerts, scans and discovery sightings.",
    cell: (r) => num(r.observations) };

  const setColumns: Column<SetRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet} from={from} />
          <Chain chain={r.chain} />
        </span>
      ) },
    // Worth watching's rows carry their tier and why.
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
    evidence,
    quality,
    why,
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
    worth,
    behaviour,
    category,
    confidence,
    ...(d?.rows?.some((r) => r.follow_state) ? [follow] : []),
    firstTx,
    { key: "seen", label: "Last seen", align: "right",
      cell: (r) => (r.last_seen ? `${ago(r.last_seen)} ago` : <span className="muted">—</span>) },
    observations,
    { key: "actions", label: "", cell: trackCell },
  ];

  // The owner's twelve, in the owner's order; the rest `secondary`. The
  // money and counts in columns 4-6 are the WINDOW's (the selector), each
  // with the lifetime beside it so a quiet month never reads as no record.
  const goodColumns: Column<SetRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      hint: "The address, and its nickname when one is set.",
      cell: (r) => <WalletLink chain={r.chain} address={r.wallet} from={from} /> },
    { key: "chain", label: "Chain", sort: (r) => r.chain,
      cell: (r) => <Chain chain={r.chain} /> },
    { key: "verdict", label: "Quality",
      hint: "The roster's quality word and why the wallet qualified — the stored verdict, the one rule (trader quality consistent or better, or a proven lifetime, not vetoed). How it was found never decides it.",
      cell: (r) => (
        <span className="stack">
          {r.good_label ? <Badge tone="ok">{word(r.good_label)}</Badge>
            : <span className="muted small">on the roster</span>}
          {r.good_why && <span className="small set-why" title={r.good_why}>{r.good_why}</span>}
          {r.good_since != null && (
            <span className="muted small">good since {ago(r.good_since)} ago</span>
          )}
        </span>
      ) },
    { key: "win_rate", label: H ? `Win rate · ${H}` : "Win rate", align: "right",
      hint: d?.record_method,
      sort: (r) => (r.record?.state === "measured" ? r.record.win_rate : null),
      cell: (r) => (r.record?.state === "measured" && r.record.win_rate != null ? (
        <span className="stack wr-cell" title={r.record.why}>
          <b>{r.record.win_rate.toFixed(0)}%</b>
          <span className="muted small">{num(r.record.winning)}W / {num(r.record.losing)}L</span>
        </span>
      ) : <NoRecord rec={r.record} error={d?.record_error} />) },
    { key: "sample", label: H ? `Completed · ${H}` : "Completed", align: "right",
      hint: "Completed positions (round trips) closed in the window: graded = result fully known, and the distinct tokens they were in. The lifetime count is the stored verdict's sample.",
      sort: (r) => r.record?.graded ?? null,
      cell: (r) => (
        <span className="stack">
          {r.record && r.record.closed != null ? (
            <span className="small">
              {num(r.record.graded)} graded of {num(r.record.closed)}
              {r.record.tokens != null ? ` · ${plural(r.record.tokens, "token")}` : ""}
            </span>
          ) : <NoRecord rec={r.record} error={d?.record_error} brief />}
          {r.graded_positions != null && (
            <span className="muted small">lifetime {num(r.graded_positions)} graded</span>
          )}
        </span>
      ) },
    { key: "realised", label: H ? `Realised · ${H}` : "Realised", align: "right",
      hint: "Realised P&L of the graded positions closed in the window, from the ledger now; the lifetime figure is the stored verdict's. Unknown is never $0.",
      sort: (r) => r.record?.realised_usd ?? null,
      cell: (r) => (
        <span className="stack">
          {r.record?.realised_usd != null ? (
            <Prov source="RayTrack ledger (now)" chain={r.chain} subject={r.wallet}
                  method="The realised result of every graded completed position that closed in the window, summed."
                  basis={`${num(r.record.graded)} graded in ${H}`}>
              <span className={r.record.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.record.realised_usd)}</span>
            </Prov>
          ) : <NoRecord rec={r.record} error={d?.record_error} brief />}
          {r.realised_usd != null && (
            <span className="muted small">lifetime {usd(r.realised_usd)}</span>
          )}
        </span>
      ) },
    { key: "consistency", label: "Consistency",
      hint: "Over the whole recorded history (the ledger now): the profit factor, and how much of the profit one trade or one token carries. Withheld under the sample a ratio needs. Concerns are the stored verdict's.",
      sort: (r) => (r.lifetime?.state === "measured" ? r.lifetime.outlier_share_pct : null),
      cell: (r) => {
        const life = r.lifetime;
        const flags = (r.concerns ?? []).filter((c) => CONSISTENCY_CONCERNS.includes(c));
        return (
          <span className="stack">
            {/* One short line per figure: on one line the cell was the
                widest in the table (469px at 1280). */}
            {life?.state === "measured" ? (
              <>
                {life.profit_factor != null
                  ? <span className="small">PF {life.profit_factor.toFixed(2)}</span>
                  : <span className="small set-why" title={life.profit_factor_note ?? undefined}>
                      PF {life.profit_factor_note ?? "undefined"}</span>}
                {life.outlier_share_pct != null && (
                  <span className="muted small">best trade {life.outlier_share_pct.toFixed(0)}% of profit</span>
                )}
                {life.best_token_share_pct != null && (
                  <span className="muted small">best token {life.best_token_share_pct.toFixed(0)}%</span>
                )}
              </>
            ) : <NoRecord rec={life} error={d?.record_error} />}
            {flags.length > 0 && (
              <span className="qchips">
                {flags.map((c) => <Badge key={c} tone="warn">{word(c)}</Badge>)}
              </span>
            )}
          </span>
        );
      } },
    behaviour,
    { ...category, label: "Characteristics" },
    confidence,
    { key: "activity", label: "Recent activity",
      hint: "The stored activity verdict (against the wallet's own rhythm) and its newest recorded trade.",
      sort: (r) => r.last_trade_ts ?? null,
      cell: (r) => (r.activity_state || r.last_trade_ts ? (
        <span className="stack">
          {r.activity_state && (
            <Badge tone={QUALITY_TONES.activity[r.activity_state] ?? "muted"}>{word(r.activity_state)}</Badge>
          )}
          {r.last_trade_ts ? <span className="muted small">last trade {ago(r.last_trade_ts)} ago</span>
            : <span className="muted small">no recorded trade</span>}
        </span>
      ) : <DataState state="unknown" note="No activity verdict and no recorded trade were read." />) },
    // Secondary: one tick away in COLUMNS, never drawn by default.
    { ...evidence, secondary: true },
    { ...quality, secondary: true },
    { ...why, label: "Why (stored)", secondary: true },
    { ...worth, secondary: true },
    { ...follow, secondary: true },
    { ...firstTx, secondary: true },
    { key: "seen", label: "Last sighting", align: "right", secondary: true,
      hint: "When RayTrack last saw the wallet anywhere (an alert, a scan) — a sighting, not a trade.",
      cell: (r) => (r.last_seen ? `${ago(r.last_seen)} ago` : <span className="muted">—</span>) },
    { ...observations, secondary: true },
    { key: "actions", label: "", cell: trackCell },
  ];

  return (
    <>
      <StaleNote reads={[{ what: `the ${title.toLowerCase()} list`, ...live }]} />
      <p className="muted small set-blurb">{blurb}</p>
      <div className="filters wrap">
        <ChainTabs feature={feature} value={String(f.chain)}
                   onChange={(v) => setF((o) => ({ ...o, chain: v }))} />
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
              columns={good ? goodColumns : setColumns}
              dense
              // The good layout scrolls in its own box even when short, so
              // the scrollbar and the ◀ ▶ jumps are on screen with the
              // pinned wallet column; its own id, so a chooser state saved
              // for the old columns never hides the new ones.
              box={good ? true : undefined}
              tableId={good ? "good-wallets" : `set-${label.toLowerCase()}`}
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
