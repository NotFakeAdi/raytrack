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
// THE GOOD LAYOUT (`layout="good"`; the master prompt of 2026-10-14,
// section 7, which supersedes the same day's "every column visible, no
// selector"): the owner's columns in the owner's order -- wallet, chain,
// why it is good (+ how it was found, + any warning), win rate for the
// SELECTED window (the page's 30D / 60D / 90D selector: value AND sort,
// the other two small beneath), realised P&L, trades and tokens,
// consistency, behaviour, characteristics, last activity, actions (Track /
// Open / Remove) -- and every other column `secondary` (in COLUMNS, hidden
// by default). The win rate is the server's: `horizon` goes to the list
// AND the export, and every row carries each window's record -- the
// ledger's position win rate, or the reason there is none (never a 0%).

import type { ReactNode } from "react";
import ChainTabs, { type FeatureKey } from "./ChainTabs";
import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { RosterButton, RosterWarnings, type RosterWarning } from "./RosterAction";
import { Segmented } from "./Segmented";
import { TrackButton } from "./TrackWalletModal";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { CharacteristicChips, QUALITY_TONES, VerdictChip } from "./WalletQuality";
import { download } from "../lib/api";
import { filterParams } from "../lib/intel";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, DataState, type State, Panel, Prov, StaleNote, WalletLink,
  Worth, ago, num, short, usd,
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
  /** Every window (30d / 60d / 90d) from the same cached read: the Good
   *  list shows all three on each row. */
  records?: Record<string, WindowRecord | null> | null;
  lifetime?: LifeRecord | null;
  last_trade_ts?: number | null;
  // GOOD (the 2026-10-14 report): how RayTrack found the wallet -- display
  // only, the server's one decision (`wallet_overview.found_groups`). A
  // wallet found both ways is a top trader with `also_holder`.
  found_group?: "top_traders" | "holders" | "other" | string | null;
  found_label?: string | null;
  also_holder?: boolean;
  /** A top trader's best play (`wallet_overview._play_view`): the token,
   *  its rank "of" the walk's ranked count; `plays` the distinct tokens it
   *  was a top trader on. */
  play?: { token: string | null; symbol: string | null; rank: number | null;
           of: number | null } | null;
  plays?: number | null;
  /** GOOD: the member's stored warnings (`wallet_roster.warnings`) --
   *  membership is permanent, a verdict under the rule is said here. */
  good_warnings?: RosterWarning[] | null;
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
  /** GOOD: the list runs Top traders -> Notable holders -> Other, each
   *  group counted over the whole roster read (`groups`); `truncated` when
   *  that read hit `grouped_max`; `groups_error` when how each wallet was
   *  found could not be read (the list is then not divided). */
  grouped?: boolean;
  groups?: Record<string, number> | null;
  group_labels?: Record<string, string>;
  groups_error?: string | null;
  truncated?: boolean | null;
  grouped_max?: number | null;
  /** Rows per chain over the WHOLE list (every chain, the list's other
   *  filters); null when unreadable. The chain tabs offer only these. */
  chains?: Record<string, number> | null;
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
export function NoRecord({ rec, error, brief }: { rec: WindowRecord | LifeRecord | null | undefined;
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
  /** What this category is, in a sentence, above the table (none on Good:
   *  the owner, 2026-10-14, "minimize everything"). */
  blurb?: string;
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
    // Words, never a clipped upper-case "INSUFFICIENT DATA" (the
    // wallet-pages QA, M10); the reason is the cell's hover.
    cell: (r) => (r.behaviour && r.behaviour !== "UNKNOWN"
      ? <Badge tone="info">{word(r.behaviour)}</Badge>
      : <span className="muted small" title="Too few completed positions to name how it trades.">not named yet</span>) };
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

  // GOOD (master prompt, 2026-10-14, section 7): the owner's columns, in
  // the owner's order -- wallet + nickname, chain, why it is good (with how
  // it was found: "top trader on $X (#3 of 30)", and any warning: a member
  // under the rule STAYS, said here), win rate for the SELECTED window (the
  // other two small beneath; the selection drives the value AND the sort),
  // realised P&L, completed trades + tokens, consistency, behaviour,
  // characteristics, last activity, actions (Track / Open / Remove). The
  // secondary metrics are one tick away in Columns (`secondary`, `tableId`).
  const WR_WINDOWS = (d?.horizons?.length ? d.horizons : ["30d", "60d", "90d"]);
  const sel = horizon && WR_WINDOWS.includes(horizon) ? horizon : WR_WINDOWS[0];
  const recOf = (r: SetRow, h: string): WindowRecord | null | undefined =>
    r.records?.[h] ?? (h === (d?.horizon ?? "") ? r.record : undefined);
  const rateOf = (x: WindowRecord | null | undefined) =>
    (x?.state === "measured" && x.win_rate != null ? x.win_rate : null);
  // How the wallet was found, in words -- display only, the server's one
  // decision (`found_groups`), never what made it good.
  const provenance = (r: SetRow): string | null => {
    if (r.found_group === "top_traders") {
      const p = r.play;
      const tok = p?.symbol ? `$${p.symbol}` : p?.token ? short(p.token, 4, 4) : null;
      if (!tok) return "a top trader of a scanned token";
      const rank = p?.rank != null ? ` (#${p.rank}${p.of != null ? ` of ${p.of}` : ""})` : "";
      const more = (r.plays ?? 0) > 1 ? ` · +${(r.plays ?? 1) - 1} more` : "";
      return `top trader on ${tok}${rank}${more}`;
    }
    if (r.found_group === "holders") return "a notable holder a scan kept";
    return null;
  };
  const goodActions = (r: SetRow) => (
    <span className="gw-actions">
      {/* Tracked already: said, not offered again. Unknown (the tracking
          store did not answer) still offers Track. */}
      {r.tracked ? <Badge tone="ok">tracked</Badge>
        : <TrackButton chain={r.chain} address={r.wallet} onTracked={() => live.reload()} />}
      {/* The owner's order: Track / Open / Remove. */}
      <WalletRowActions chain={r.chain} address={r.wallet} />
      <RosterButton chain={r.chain} address={r.wallet} mode="remove"
                    onDone={() => live.reload()} />
    </span>
  );
  const goodColumns: Column<SetRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <span className="dw-wallet">
            {/* The chain, as a dot, only where the Chain column is left
                out (a phone: `.gw-dot`). */}
            <i className="dw-dot gw-dot" role="img" aria-label={r.chain} title={r.chain}
               style={{ background: `var(--chain-${r.chain}, var(--muted))` }} />
            <WalletLink chain={r.chain} address={r.wallet} from={from} />
          </span>
          {/* Found both ways: listed once, under Top traders. */}
          {r.also_holder && <span><Badge tone="info" title="A holder scan also kept it as a notable holder">also a holder</Badge></span>}
        </span>
      ) },
    // `wide`: on a phone the chain is the wallet cell's dot, and this
    // column's width goes to why the wallet is good (the QA's M8).
    { key: "chain", label: "Chain", wide: true,
      cell: (r) => <Chain chain={r.chain} /> },
    { key: "verdict", label: "Why it's good",
      hint: "The roster's quality word and the stored reason it qualified, how it was found (display only: how a wallet was found never makes it good), and any warning. Membership is permanent: a wallet whose record no longer meets the rule stays, warned, until it is removed by hand.",
      cell: (r) => {
        const prov = provenance(r);
        // A member kept UNDER THE RULE leads with that, in amber, and its
        // lapse reason -- the word and reason it JOINED on are history, on
        // the pill's hover (the wallet-pages QA, M6: a -$18.4K, PF 0.3
        // member led with a green "consistent" and "positive expectancy
        // +$200/trade", its lapse cut off in small text under them).
        const lapsed = !!r.good_warnings?.some((x) => x.kind === "lapsed");
        return (
          <span className="stack gw-why">
            {lapsed ? (
              <span>
                <Badge tone="warn"
                       title={`Joined as ${word(r.good_label) || "a good wallet"}${r.good_why ? `: ${r.good_why}` : ""}. Its record no longer meets the rule; it stays on Good wallets until you remove it.`}>
                  under the rule
                </Badge>
              </span>
            ) : r.good_label ? <span><Badge tone="ok">{word(r.good_label)}</Badge></span>
              : <span className="muted small">on the roster</span>}
            {!lapsed && r.good_why && <span className="small set-why" title={r.good_why}>{r.good_why}</span>}
            <RosterWarnings warnings={r.good_warnings} />
            {prov && <span className="gw-prov" title="How RayTrack found it — never what made it good">{prov}</span>}
          </span>
        );
      } },
    { key: "win_rate", label: `Win rate ${sel.toUpperCase()}`, abbr: `WR ${sel.toUpperCase()}`,
      align: "right",
      hint: `Completed positions closed in the selected window (${sel.toUpperCase()}) that made money, from the ledger; the other two windows small beneath. Sorts by the selected window. A dash: not enough completed trades in that window (hover for why) — never 0%.`,
      sort: (r) => rateOf(recOf(r, sel)),
      cell: (r) => {
        const x = recOf(r, sel);
        const v = rateOf(x);
        return (
          <span className="wr-main"
                title={v != null ? `${sel.toUpperCase()}: ${num(x!.winning)} won, ${num(x!.losing)} lost of ${num(x!.graded)} graded`
                  : `${sel.toUpperCase()}: ${x?.why || d?.record_error || "not measured"}`}>
            {v != null ? <b className={v >= 50 ? "ok" : ""}>{v.toFixed(0)}%</b>
              : <span className="muted">—</span>}
            <span className="wr-others">
              {WR_WINDOWS.filter((h) => h !== sel).map((h) => {
                const o = rateOf(recOf(r, h));
                return (
                  <span key={h} title={o != null ? undefined : (recOf(r, h)?.why || "not measured")}>
                    {h.toUpperCase()} {o != null ? `${o.toFixed(0)}%` : "—"}
                  </span>
                );
              })}
            </span>
          </span>
        );
      } },
    { key: "realised", label: "Realised P&L", abbr: "Realised", align: "right",
      hint: "Realised P&L over the whole recorded history (the stored verdict), and in the selected window beneath (the ledger now). Unknown is never $0.",
      sort: (r) => r.realised_usd ?? null,
      cell: (r) => {
        const x = recOf(r, sel);
        return (
          <span className="stack">
            {r.realised_usd != null
              ? <b className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</b>
              : <span className="muted">—</span>}
            <span className="muted small">
              {x?.realised_usd != null ? `${sel.toUpperCase()} ${usd(x.realised_usd)}` : `${sel.toUpperCase()} —`}
            </span>
          </span>
        );
      } },
    { key: "trades", label: "Trades · tokens", abbr: "Trades", align: "right",
      hint: "Completed positions whose result is known, over the recorded history, and the distinct tokens they were in.",
      sort: (r) => r.graded_positions ?? null,
      cell: (r) => (
        <span className="stack">
          <span>{r.graded_positions != null ? `${num(r.graded_positions)} closed` : "—"}</span>
          {r.lifetime?.tokens != null && (
            <span className="muted small">{plural(r.lifetime.tokens, "token")}</span>
          )}
        </span>
      ) },
    { key: "consistency", label: "Consistency",
      hint: "Profit factor, and how much of the profit the best trade carries — a wallet living on one lucky trade is not consistent.",
      sort: (r) => (r.lifetime?.state === "measured" ? r.lifetime.outlier_share_pct : null),
      cell: (r) => {
        const life = r.lifetime;
        const flags = (r.concerns ?? []).filter((c) => CONSISTENCY_CONCERNS.includes(c));
        if (life?.state !== "measured") {
          return <span className="muted small" title={life?.why || undefined}>—</span>;
        }
        return (
          <span className="stack">
            <span className="small">
              {life.profit_factor != null ? `PF ${life.profit_factor.toFixed(1)}` : "PF —"}
              {life.outlier_share_pct != null ? ` · best trade ${life.outlier_share_pct.toFixed(0)}%` : ""}
            </span>
            {flags.length > 0 && <span className="muted small">{flags.map(word).join(", ")}</span>}
          </span>
        );
      } },
    behaviour,
    { key: "characteristics", label: "Characteristics", abbr: "Traits",
      hint: "What the wallet is (dormant, freshie, whale, rich) — never how good it is.",
      cell: (r) => (r.characteristics?.length
        ? <CharacteristicChips labels={r.characteristics} />
        : <span className="muted">—</span>) },
    { key: "activity", label: "Last activity", abbr: "Last trade", align: "right",
      hint: "The newest recorded trade.",
      sort: (r) => r.last_trade_ts ?? null,
      cell: (r) => (r.last_trade_ts ? <span>{ago(r.last_trade_ts)} ago</span>
        : <span className="muted">—</span>) },
    // Secondary: one tick away in Columns, never drawn by default. Listed
    // BEFORE the actions, so a ticked column lands beside the figures and
    // Track / Open / Remove stay the last column -- after them, the owner's
    // ticked columns sat past the buttons, off the right edge (2026-10-14).
    { ...evidence, secondary: true },
    { ...quality, secondary: true },
    { ...confidence, secondary: true },
    { ...follow, secondary: true },
    { ...worth, secondary: true },
    { key: "good_since", label: "Good since", align: "right", secondary: true,
      hint: "When it joined the roster.",
      sort: (r) => r.good_since ?? null,
      cell: (r) => (r.good_since ? `${ago(r.good_since)} ago` : <span className="muted">—</span>) },
    { ...firstTx, secondary: true },
    { ...observations, secondary: true },
    { key: "actions", label: "", cell: goodActions },
  ];

  return (
    <>
      <StaleNote reads={[{ what: `the ${title.toLowerCase()} list`, ...live }]} />
      {blurb && <p className="muted small set-blurb">{blurb}</p>}
      <div className="filters wrap">
        {/* Only chains that work AND hold rows on this list (owner,
            2026-10-14: "add only chains which are valid and supported").
            No counts yet (loading, unreadable): every working chain. */}
        <ChainTabs feature={feature} value={String(f.chain)}
                   only={d?.chains ? Object.keys(d.chains).filter((k) => (d.chains?.[k] ?? 0) > 0) : undefined}
                   onChange={(v) => setF((o) => ({ ...o, chain: v }))} />
        {/* No Order on Good (the owner, 2026-10-14: "order, it's not
            needed"): the list runs best evidence first inside each
            section, and every column still sorts on a click. */}
        {!good && (
          <Segmented label="Order" value={String(f.order)}
                     onChange={(v) => setF((o) => ({ ...o, order: v }))}
                     options={orders.map((o) => [o, ORDER_WORDS[o] ?? o] as [string, string])} />
        )}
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
              // Good: the owner's columns drawn, the secondary metrics in
              // the chooser -- its own id, so a choice saved under the old
              // compact table can never hide one of the new columns.
              box={good ? true : undefined}
              tableId={good ? "good-wallets-v2" : `set-${label.toLowerCase()}`}
              rowKey={(r) => `${r.chain}:${r.wallet}`}
              onRow={(r) => peek("wallet", r.chain, r.wallet)}
              // GOOD: ONE list divided by how each wallet was found (the
              // 2026-10-14 report) -- Top traders, Notable holders, Other --
              // each header counting its group over the whole roster.
              section={good && p.grouped ? (r) => {
                const k = r.found_group ?? "other";
                return { key: k, label: <>{p.group_labels?.[k] ?? r.found_label ?? k}
                  <span className="muted"> · {num(p.groups?.[k] ?? null)}</span></> };
              } : undefined}
              empty={p.error ?? empty ?? `No wallet's stored verdict is marked ${word(label)} yet. Verdicts are written for wallets with recorded trades as the evaluator reaches them.`}
              note={[
                good ? "" : (tableNote ?? "From the stored quality verdicts — the rows the overview tile counts. A dash is unknown, never zero."),
                good && p.groups_error ? `Not divided: ${p.groups_error}.` : "",
                good && p.truncated ? `Grouped over the first ${num(p.grouped_max ?? null)} wallets of the roster only — the sections may be missing some.` : "",
              ].filter(Boolean).join(" ")}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
