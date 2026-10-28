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
// section 7): wallet + nickname, why it is good (+ how it was found, + any
// warning), win rate for the SELECTED window (the page's 30D / 60D / 90D
// selector: value AND sort, the other two small beneath), realised P&L,
// trades and tokens, consistency, characteristics, last activity, actions
// (Track / Open / Remove) -- and every other metric `secondary`. The win
// rate is the server's: `horizon` goes to the list AND the export, and every
// row carries each window's record -- the ledger's position win rate, or the
// reason there is none (never a 0%).
//
// ROW CARDS (the visual redesign override, 2026-10-15, redesign_brief.md:
// "Definest (175.jpg) turns each row into a rounded card with paired-period
// values stacked -- the model for decision tables like Good Wallets"). The
// foundation's row-card TABLE still scrolled sideways past four columns at
// 1440 and read as the same dense table, which the owner rejected. The Good
// list is its own card list now (`GoodList`): an identicon avatar, the name
// and chain, why it qualifies on one line (full on hover), the selected
// window's win rate BIG with the other two beneath, realised, trades,
// consistency, last trade, and Track / Open / Remove -- the columns aligned
// by one grid template shared with a quiet header, and EVERYTHING on screen
// at 1440 (no sideways scroll). The secondary metrics open under a row (row
// click or the chevron); Columns still moves any of them into the row. The
// layout is measured from the list's own width (`useListMode`): one line
// when every visible column fits, a two-tier card below that, stacked cards
// with the decision figures first on a phone. Sections, the both-ways chip,
// the lapsed warning, never-0%, the export and the chooser id are unchanged.

import { type ReactNode, useCallback, useLayoutEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import ChainTabs, { type FeatureKey } from "./ChainTabs";
import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { RosterButton, RosterWarnings, type RosterWarning } from "./RosterAction";
import { Segmented } from "./Segmented";
import { EmptyBlock } from "./StateBlock";
import { TrackButton } from "./TrackWalletModal";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { CharacteristicChips, QUALITY_TONES, VerdictChip } from "./WalletQuality";
import { api, download } from "../lib/api";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { Icon } from "../lib/icons";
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
  /** A refused window's READ SPAN (win rate over `days` read), never the
   *  window's own figure -- shown only labelled with its days. */
  partial?: { win_rate: number | null; graded: number; winning: number | null;
              days: number | null } | null;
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
  /** GOOD: when the owner first opened the wallet since it joined; null =
   *  NEW (badged until opened). Absent from an older server: never new. */
  opened_at?: number | null;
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
  /** The recorded history's win rate by the same rule: shown beside a
   *  window that measured nothing, labelled Lifetime. */
  record_all?: WindowRecord | null;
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
           of: number | null;
           /** False: its walk read PART of the token's history, so the rank
            *  is within what was read (the 2026-10-15 Cali report). */
           walk_complete?: boolean | null } | null;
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
  /** The whole roster's sections (`groups` counts the P&L band's rows). */
  groups_all?: Record<string, number> | null;
  /** GOOD: the P&L band applied (null = every band), the server's bands
   *  with each one's count over the rows the other filters keep, and the
   *  wallets whose realised P&L is unknown (in no band, never $0). */
  pnl?: string | null;
  pnl_bands?: { key: string; label: string; n: number | null }[] | null;
  pnl_unknown?: number | null;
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

// ------------------------------------------------- the Good row cards --

/** The avatar's hues: the accent family only (blue, cyan, periwinkle,
 *  violet) -- green, amber and red are results and status, never identity. */
const AVATAR_HUES = ["--accent", "--cyan", "--whale", "--dormant"];

/** FNV-1a: the same address always draws the same avatar, on every page. */
function hash32(s: string, seed = 2166136261): number {
  let h = seed >>> 0;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h >>> 0;
}

/**
 * A wallet's avatar drawn from its ADDRESS (175.jpg's identicons): a 5 x 5
 * mirrored pattern in one of the accent hues on its own soft tint. It says
 * nothing about the wallet -- it is a face to find a row by again, the same
 * on every page and in both themes (the hue is a token).
 */
export function WalletAvatar({ address, size = "md" }: { address: string; size?: "sm" | "md" }) {
  const a = hash32(address);
  const b = hash32(address, a ^ 0x9e3779b9);
  const cells: [number, number][] = [];
  for (let y = 0; y < 5; y += 1) {
    for (let x = 0; x < 3; x += 1) {
      if ((b >>> (y * 3 + x)) & 1) {
        cells.push([x, y]);
        if (x < 2) cells.push([4 - x, y]);
      }
    }
  }
  // Never a blank tile: an empty draw keeps the middle column.
  if (!cells.length) for (let y = 1; y < 4; y += 1) cells.push([2, y]);
  return (
    <span className={`gw-avatar${size === "sm" ? " sm" : ""}`} aria-hidden="true"
          style={{ color: `var(${AVATAR_HUES[a % AVATAR_HUES.length]})` }}>
      <svg viewBox="-1 -1 7 7" width="100%" height="100%" focusable="false">
        {cells.map(([x, y]) => (
          <rect key={`${x}.${y}`} x={x} y={y} width="1" height="1" rx="0.18" fill="currentColor" />
        ))}
      </svg>
    </span>
  );
}

type GoodSort = { key: string; dir: "asc" | "desc" };
type ListMode = "wide" | "medium" | "narrow";

/** Each figure's track in the one-line row: [min px, fr share]. Fixed
 *  tracks keep every row's grid identical, so the figures line up down the
 *  list without a table, and the wallet takes what is left. "Why it's good"
 *  is no track at all: on a wide list it is the row's SECOND line, the full
 *  width under the figures (eight columns and a reason never fitted 1440 --
 *  the reason got 170px and three clamped lines). */
const GOOD_TRACKS: Record<string, [number, number?]> = {
  // actions: Track (or "tracked"), Open and Remove measured 199px in 192
  // and spilled 7px left onto Good since (owner, 2026-10-27: "scrambled");
  // the wallet's minimum gives the room back (it grows with the list).
  wallet: [212, 1], win_rate: [116], realised: [108], trades: [88],
  consistency: [104], activity: [88], behaviour: [100], evidence: [112],
  quality: [112], confidence: [112], follow: [100], worth: [100],
  good_since: [92], first_tx: [92], observations: [72], actions: [206],
};
/** A good wallet the owner has not opened since it joined (owner,
 *  2026-10-27): `opened_at` sent and null. Absent (an older server, or not
 *  a roster row) is never new. */
export const isNewGood = (r: SetRow) => "opened_at" in r && r.opened_at == null;

/** The chevron's track, the gap between tracks and the row's own side room
 *  (`.gw-row` in styles.css, which these mirror). */
const CHEV_W = 30;
const ROW_GAP = 10;
const ROW_PAD = 14;
/** Under this the row is a phone card: identity, then the figures. */
const NARROW_MAX = 600;

/** The row's tracks for the visible columns, and the width they need: the
 *  list goes to one line only when the row fits WHOLE -- never a sideways
 *  scroll. */
function goodGrid(visible: Column<SetRow>[]) {
  const keys = visible.map((c) => c.key).filter((k) => k !== "verdict");
  const mins = keys.map((k) => (GOOD_TRACKS[k] ?? [100])[0]);
  const template = [...keys.map((k) => {
    const [min, fr] = GOOD_TRACKS[k] ?? [100];
    return fr ? `minmax(${min}px, ${fr}fr)` : `${min}px`;
  }), `${CHEV_W}px`].join(" ");
  const need = mins.reduce((a, b) => a + b, 0) + CHEV_W + ROW_GAP * keys.length + ROW_PAD * 2;
  return { template, need };
}

/** One line when every visible column fits the list's OWN width, a two-tier
 *  card below that, a phone card under `NARROW_MAX`. Measured like
 *  `SummaryRow` (the sidebar collapses, so the viewport cannot know), before
 *  paint, and again only when the width changes -- not a clock. */
function useListMode(need: number): [(el: HTMLDivElement | null) => void, ListMode] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [mode, setMode] = useState<ListMode>("wide");
  useLayoutEffect(() => {
    if (!el) return;
    const fit = () => {
      const w = el.clientWidth;
      if (!w) return;
      const next: ListMode = w >= need ? "wide" : w >= NARROW_MAX ? "medium" : "narrow";
      setMode((m) => (m === next ? m : next));
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [el, need]);
  return [setEl, mode];
}

/** A column's name for a label or a menu: the label when it is a word. */
const nameOf = (c: Column<SetRow>) =>
  (typeof c.label === "string" && c.label ? c.label : c.key.charAt(0).toUpperCase() + c.key.slice(1));

const AREA: Record<string, string> = { wallet: "ident", verdict: "why", actions: "acts" };

/**
 * The roster as row cards. `columns` are the visible ones (the chooser's
 * choice), `all` every Good column: what is not in the row is in the row's
 * detail, so nothing the chooser can name is ever out of reach.
 */
function GoodList({ p, columns, all, mode, sort, onSort, detail, empty }: {
  p: SetPayload;
  columns: Column<SetRow>[];
  all: Column<SetRow>[];
  mode: ListMode;
  sort: GoodSort | null;
  onSort: (s: GoodSort | null) => void;
  /** The row's evidence in full: reasons, warnings, each window's why. */
  detail: (r: SetRow) => ReactNode;
  empty: string;
}) {
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());
  const toggle = useCallback((k: string) => setOpen((o) => {
    const n = new Set(o);
    if (n.has(k)) n.delete(k); else n.add(k);
    return n;
  }), []);
  // Expanding a NEW row's details is opening it too (owner, 2026-10-27:
  // "I opened this wallet but it didnt turn from blue to grey"): the badge
  // goes at once here and the server is told, as the wallet page does.
  const [seen, setSeen] = useState<ReadonlySet<string>>(() => new Set());
  const markSeen = useCallback((r: SetRow) => {
    const k = `${r.chain}:${r.wallet}`;
    setSeen((s) => new Set(s).add(k));
    api.post(`/wallets/${r.chain}/${r.wallet}/roster/opened`, {}).catch(() => undefined);
  }, []);
  const fresh = (r: SetRow) => isNewGood(r) && !seen.has(`${r.chain}:${r.wallet}`);
  const ident = columns.find((c) => c.key === "wallet");
  const why = columns.find((c) => c.key === "verdict");
  const acts = columns.find((c) => c.key === "actions");
  const figs = columns.filter((c) => !(c.key in AREA));
  const inline = [ident, why, ...figs, acts].filter((c): c is Column<SetRow> => !!c);
  const shown = new Set(inline.map((c) => c.key));
  const hidden = all.filter((c) => !shown.has(c.key) && c.key !== "actions");
  const { template } = goodGrid(columns);

  // A sort orders the rows INSIDE each section, never across them (the
  // 2026-10-14 report): the sections keep the server's order, and a value
  // the record does not hold sinks whichever way the sort runs -- "we do
  // not know" is not a small number.
  const groups = useMemo(() => {
    const col = sort ? all.find((c) => c.key === sort.key) : undefined;
    const dir = sort?.dir === "asc" ? 1 : -1;
    const rows = col?.sort ? [...p.rows].sort((a, b) => {
      const x = col.sort!(a);
      const y = col.sort!(b);
      if (x == null) return y == null ? 0 : 1;
      if (y == null) return -1;
      if (typeof x === "string" || typeof y === "string") return String(x).localeCompare(String(y)) * dir;
      return (Number(x) - Number(y)) * dir;
    }) : p.rows;
    const out: { key: string; rows: SetRow[] }[] = [];
    for (const r of rows) {
      const k = p.grouped ? (r.found_group ?? "other") : "";
      let g = out.find((x) => x.key === k);
      if (!g) {
        g = { key: k, rows: [] };
        out.push(g);
      }
      g.rows.push(r);
    }
    // The server's section order, whatever the sort did inside each.
    const first = new Map<string, number>();
    p.rows.forEach((r) => {
      const k = p.grouped ? (r.found_group ?? "other") : "";
      if (!first.has(k)) first.set(k, first.size);
    });
    return out.sort((a, b) => (first.get(a.key) ?? 0) - (first.get(b.key) ?? 0));
  }, [p.rows, p.grouped, sort, all]);

  if (!p.rows.length) return <EmptyBlock title={empty} />;
  return (
    <div className="gw-list" data-mode={mode}
         style={{ "--gw-cols": template } as React.CSSProperties}>
      {mode === "wide" && (
        // The quiet head: the same template as every row, so it IS the
        // column header; a sortable figure says so with its mark.
        <div className="gw-head">
          {inline.filter((c) => c !== why).map((c) => {
            const right = c.align === "right" ? " right" : "";
            if (!c.sort) {
              return <span key={c.key} className={`gw-th${right}`} title={c.hint}>{c.label}</span>;
            }
            const on = sort?.key === c.key;
            return (
              <button key={c.key} type="button" className={`gw-th${right}${on ? " on" : ""}`}
                      title={c.hint} aria-pressed={on}
                      onClick={() => onSort(!on ? { key: c.key, dir: "desc" }
                        : sort!.dir === "desc" ? { key: c.key, dir: "asc" } : null)}>
                {c.label}
                <i className="sort-mark">{on ? (sort!.dir === "asc" ? "▲" : "▼") : "⇅"}</i>
              </button>
            );
          })}
          <span />
        </div>
      )}
      {groups.map((g) => (
        <section key={g.key || "all"} className="gw-group"
                 aria-label={g.key ? (p.group_labels?.[g.key] ?? g.key) : "Good wallets"}>
          {g.key && (
            <h3 className="gw-group-title">
              {p.group_labels?.[g.key] ?? g.rows[0]?.found_label ?? g.key}
              <span className="gw-group-count">{num(p.groups?.[g.key] ?? null)}</span>
            </h3>
          )}
          <ul className="gw-rows">
            {g.rows.map((r) => {
              const k = `${r.chain}:${r.wallet}`;
              const isOpen = open.has(k);
              const id = `gw-more-${r.chain}-${r.wallet}`;
              return (
                <li key={k} className={`gw-row${isOpen ? " open" : ""}${fresh(r) ? " is-new" : ""}`}
                    // The row opens its detail. A press on a link, a button
                    // or a field belongs to that control, and a press inside
                    // a PORTALLED dialog (Track, Remove) bubbles here through
                    // React without being inside this row's DOM: neither is
                    // the row's.
                    onClick={(e) => {
                      const t = e.target as HTMLElement;
                      if (!e.currentTarget.contains(t)) return;
                      if (t.closest("a,button,input,select,label,summary,.gw-detail")) return;
                      if (!isOpen && fresh(r)) markSeen(r);
                      toggle(k);
                    }}>
                  {ident && <div className="gw-ident-cell">{ident.cell?.(r, 0)}</div>}
                  {why && <div className="gw-why-cell">{why.cell?.(r, 0)}</div>}
                  <div className="gw-figs">
                    {figs.map((c) => (
                      <div key={c.key} className={`gw-cell${c.align === "right" ? " right" : ""}`}>
                        <span className="gw-cell-label">{nameOf(c)}</span>
                        {c.cell ? c.cell(r, 0) : <span className="muted">—</span>}
                      </div>
                    ))}
                  </div>
                  {acts && <div className="gw-acts-cell">{acts.cell?.(r, 0)}</div>}
                  <button type="button" className="ghost tiny icon-only gw-chev"
                          aria-expanded={isOpen} aria-controls={id}
                          aria-label={isOpen ? "Hide this wallet's details" : "Show this wallet's details"}
                          title={isOpen ? "Hide details" : "Every other figure for this wallet"}
                          onClick={() => { if (!isOpen && fresh(r)) markSeen(r); toggle(k); }}>
                    <Icon name="chevronDown" size={16} />
                  </button>
                  {isOpen && (
                    <div className="gw-detail" id={id}>
                      <div className="gw-detail-main">{detail(r)}</div>
                      {hidden.length > 0 && (
                        <dl className="gw-facts">
                          {hidden.map((c) => (
                            <div key={c.key} className="gw-fact">
                              <dt>{nameOf(c)}</dt>
                              <dd>{c.cell ? c.cell(r, 0) : "—"}</dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}

export default function WalletSetTable({ label, title, defaultOrder = "evidence",
                                         blurb, from, tracked, track, empty,
                                         tableNote, controls, lead, layout = "set",
                                         horizon, pnl, bands, feature = "quality" }: {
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
  /** What the page draws ABOVE the list from the list's own payload (Good
   *  wallets' figures row: the median win rate is this read's rows). */
  lead?: (d: SetPayload | null) => ReactNode;
  /** "good": the Good wallets row cards (the 2026-10-15 redesign). "set":
   *  the characteristic lists, unchanged. */
  layout?: "set" | "good";
  /** The win-rate window (30d / 60d / 90d), owned by the page's URL. Sent to
   *  the list AND the export; the server recalculates from the ledger. */
  horizon?: string;
  /** The P&L band (Good wallets' strip), owned by the page's URL. Sent to
   *  the list AND the export, so the file is the band on screen. */
  pnl?: string;
  /** What the page draws at the top of the list's card from the list's own
   *  payload (Good wallets' P&L band strip), above the labelled fields. */
  bands?: (d: SetPayload | null) => ReactNode;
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
    ...(pnl ? { pnl } : {}),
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

  // GOOD (master prompt, 2026-10-14, section 7; the row cards of the
  // 2026-10-15 redesign): the owner's figures in the owner's order --
  // wallet (avatar, nickname, chain, characteristics), why it is good (the
  // roster's word and reason, how it was found: "top trader on $X (#3 of
  // 30)", and any warning: a member under the rule STAYS, said here), win
  // rate for the SELECTED window (the other two small beneath; the
  // selection drives the value AND the sort), realised P&L, completed
  // trades + tokens, consistency, last activity, actions (Track / Open /
  // Remove). The secondary metrics are in each row's detail, and one tick
  // away in Columns (`secondary`, `tableId`).
  const WR_WINDOWS = (d?.horizons?.length ? d.horizons : ["30d", "60d", "90d"]);
  const sel = horizon && WR_WINDOWS.includes(horizon) ? horizon : WR_WINDOWS[0];
  const SEL = sel.toUpperCase();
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
      // A partial walk's rank is within what it read, never the token's.
      const rank = p?.rank != null
        ? ` (#${p.rank}${p.of != null ? ` of ${p.of}` : ""}${p.walk_complete === false ? " in a partial read" : ""})`
        : "";
      const more = (r.plays ?? 0) > 1 ? ` · +${(r.plays ?? 1) - 1} more` : "";
      return `top trader on ${tok}${rank}${more}`;
    }
    if (r.found_group === "holders") return "a notable holder a scan kept";
    return null;
  };
  const lapsedOf = (r: SetRow) => !!r.good_warnings?.some((x) => x.kind === "lapsed");
  const goodActions = (r: SetRow) => (
    <span className="gw-acts">
      {/* Tracked already: said, not offered again. Unknown (the tracking
          store did not answer) still offers Track. Track is the row's ONE
          primary action -- the decision this page exists for. */}
      {r.tracked ? <Badge tone="ok">tracked</Badge>
        : <TrackButton chain={r.chain} address={r.wallet} className="tiny primary" label="Track"
                       onTracked={() => live.reload()} />}
      {/* The owner's order: Track / Open / Remove. Open carries where it
          was opened from, as the name's own link does. */}
      <Link className="button-link tiny" title="Open the wallet's page"
            to={`/admin/wallets/${r.chain}/${r.wallet}?from=${encodeURIComponent(from)}`}>
        Open
      </Link>
      <RosterButton chain={r.chain} address={r.wallet} mode="remove" label="Remove"
                    onDone={() => live.reload()} />
    </span>
  );
  const goodColumns: Column<SetRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="gw-ident">
          <WalletAvatar address={r.wallet} />
          <span className="gw-ident-text">
            <WalletLink chain={r.chain} address={r.wallet} from={from} />
            <span className="gw-ident-sub">
              {isNewGood(r) && (
                <span className="gw-new" title="Joined Good wallets and not opened yet. Opening the wallet clears it.">New</span>
              )}
              <Chain chain={r.chain} />
              {/* Found both ways: listed once, under Top traders. */}
              {r.also_holder && <Badge tone="info" title="A holder scan also kept it as a notable holder">also a holder</Badge>}
              {/* What the wallet IS (dormant, freshie, whale, rich) --
                  never how good it is. */}
              {r.characteristics?.length ? <CharacteristicChips labels={r.characteristics} /> : null}
            </span>
          </span>
        </span>
      ) },
    { key: "verdict", label: "Why it's good",
      hint: "The roster's quality word and the stored reason it qualified (full on hover), how it was found (display only: how a wallet was found never makes it good), and any warning. Membership is permanent: a wallet whose record no longer meets the rule stays, warned, until it is removed by hand.",
      cell: (r) => {
        const prov = provenance(r);
        // A member kept UNDER THE RULE leads with that, in amber, and its
        // lapse reason -- the word and reason it JOINED on are history, on
        // the pill's hover (the wallet-pages QA, M6: a -$18.4K, PF 0.3
        // member led with a green "consistent" and "positive expectancy
        // +$200/trade", its lapse cut off in small text under them).
        const lapsed = lapsedOf(r);
        return (
          <span className="gw-why">
            <span className="gw-why-head">
              {lapsed ? (
                <Badge tone="warn"
                       title={`Joined as ${word(r.good_label) || "a good wallet"}${r.good_why ? `: ${r.good_why}` : ""}. Its record no longer meets the rule; it stays on Good wallets until you remove it.`}>
                  under the rule
                </Badge>
              ) : r.good_label ? <Badge tone="ok">{word(r.good_label)}</Badge>
                : <span className="muted small">on the roster</span>}
              {prov && <span className="gw-src" title={`${prov} — how RayTrack found it, never what made it good`}>{prov}</span>}
            </span>
            {/* ONE line, the whole reason on hover (and in the row's detail). */}
            {!lapsed && r.good_why && <span className="gw-reason" title={r.good_why}>{r.good_why}</span>}
            <RosterWarnings warnings={r.good_warnings} />
          </span>
        );
      } },
    { key: "win_rate", label: `Win rate ${sel.toUpperCase()}`, abbr: `WR ${SEL}`,
      align: "right",
      hint: `Completed positions closed in the selected window (${SEL}) that made money, from the ledger; the other two windows small beneath. Sorts by the selected window. Under the win-rate floor the window's tally is shown instead ("1 of 2 won"), never a percent; a dash: nothing closed there (hover for why) — never 0%.`,
      sort: (r) => rateOf(recOf(r, sel)),
      cell: (r) => {
        const x = recOf(r, sel);
        const v = rateOf(x);
        // NO EMPTY SPACES (owner, 2026-10-28: "winrate needs fixing and
        // formatting ... I dont want empty spaces"): only MEASURED windows
        // are listed beneath, each a whole item that wraps rather than
        // being cut ("90D 5..."), and a window that measured nothing is
        // left out instead of printed as "60D —".
        const others = WR_WINDOWS.filter((h) => h !== sel)
          .map((h) => ({ h, o: rateOf(recOf(r, h)), rec: recOf(r, h) }))
          .filter((w) => w.o != null);
        const lifeAll = r.record_all ?? null;
        const life = rateOf(lifeAll);
        // The selected window unmeasured (a quiet member): the big figure is
        // the best record there IS -- a longer window, else the lifetime --
        // drawn in the quieter tone and LABELLED with its basis, never
        // passed off as the selected window.
        const alt = v != null ? null
          : others.length ? { label: others[others.length - 1].h.toUpperCase(),
                              o: others[others.length - 1].o!, rec: others[others.length - 1].rec }
          : life != null ? { label: "Lifetime", o: life, rec: lifeAll } : null;
        const rest = alt && alt.label !== "Lifetime"
          ? others.filter((w) => w.h.toUpperCase() !== alt.label) : others;
        // The selected window's closes UNDER the win-rate floor (owner,
        // 2026-10-28: "please add 30 days winrate as well" over "90D · no
        // 30D" on wallets with a 30D realised): its tally, never a percent
        // -- the record refuses "100% of 2" and the page agrees with it.
        // A window the ledger REFUSED for coverage (seen 20 days, not 30) has
        // no tally, but the span it saw may: its days said beside it, so it
        // is never read as the full window's.
        const part = (x as { partial?: { win_rate: number; days: number } | null } | null)?.partial;
        const thin = v != null ? null
          : x?.graded ? `${SEL} ${num(x.winning)} of ${num(x.graded)} won`
          : part ? `${SEL} ${part.win_rate.toFixed(0)}% · ${part.days}d seen` : null;
        const tally = (rec: typeof x) => rec ? `${num(rec.winning)} won, ${num(rec.losing)} lost of ${num(rec.graded)} graded` : "";
        return (
          // The decision figure, BIG (175.jpg's leading value); the other
          // measured windows small beneath it.
          <span className="pair gw-wr"
                title={v != null ? `${SEL}: ${tally(x)}`
                  : `${SEL}: ${(x?.why || d?.record_error || "not measured").replace(/\.$/, "")}`
                    + (alt ? `. ${alt.label}: ${tally(alt.rec)}` : "")}>
            {v != null ? <b>{v.toFixed(0)}%</b>
              : alt ? <b className="gw-alt">{alt.o.toFixed(0)}%</b>
              : <b className="gw-none"><span className="muted">—</span></b>}
            {/* Nothing measured anywhere: the dash alone, its why on hover. */}
            {(alt || thin || rest.length > 0) && (
              <span className="gw-wr-more">
                {alt && <i className="gw-basis">{alt.label}{thin ? "" : ` · no ${SEL}`}</i>}
                {thin && <i className="gw-thin">{thin}</i>}
                {rest.map((w) => <i key={w.h}>{`${w.h.toUpperCase()} ${w.o!.toFixed(0)}%`}</i>)}
              </span>
            )}
          </span>
        );
      } },
    { key: "realised", label: "Realised P&L", abbr: "Realised", align: "right",
      hint: "Realised P&L over the whole recorded history (the stored verdict), and in the selected window beneath (the ledger now). Unknown is never $0.",
      sort: (r) => r.realised_usd ?? null,
      cell: (r) => {
        const x = recOf(r, sel);
        return (
          <span className="pair">
            {r.realised_usd != null
              ? <b className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</b>
              : <b><span className="muted">—</span></b>}
            {/* The window's figure only when measured: "30D —" was an empty
                space (owner, 2026-10-28). */}
            {x?.realised_usd != null && <span>{`${SEL} ${usd(x.realised_usd)}`}</span>}
          </span>
        );
      } },
    { key: "trades", label: "Trades", align: "right",
      hint: "Completed positions whose result is known, over the recorded history, and the distinct tokens they were in.",
      sort: (r) => r.graded_positions ?? null,
      cell: (r) => (
        <span className="pair">
          <b>{r.graded_positions != null ? `${num(r.graded_positions)} closed` : "—"}</b>
          <span>{r.lifetime?.tokens != null ? plural(r.lifetime.tokens, "token") : "tokens —"}</span>
        </span>
      ) },
    { key: "consistency", label: "Consistency", align: "right",
      hint: "Profit factor, and how much of the profit the best trade carries — a wallet living on one lucky trade is not consistent. Sorts by profit factor.",
      sort: (r) => (r.lifetime?.state === "measured" ? r.lifetime.profit_factor : null),
      cell: (r) => {
        const life = r.lifetime;
        const flags = (r.concerns ?? []).filter((c) => CONSISTENCY_CONCERNS.includes(c));
        if (life?.state !== "measured") {
          return <span className="muted small" title={life?.why || undefined}>—</span>;
        }
        return (
          <span className="pair" title={flags.length ? `Concerns: ${flags.map(word).join(", ")}` : undefined}>
            <b>{life.profit_factor != null ? `PF ${life.profit_factor.toFixed(1)}` : "PF —"}</b>
            <span className={flags.length ? "warn" : undefined}>
              {flags.length ? flags.map(word).join(", ")
                : life.outlier_share_pct != null ? `best trade ${life.outlier_share_pct.toFixed(0)}%` : "best trade —"}
            </span>
          </span>
        );
      } },
    { key: "activity", label: "Last trade", align: "right",
      hint: "The newest recorded trade, and what the stored verdict calls its activity.",
      sort: (r) => r.last_trade_ts ?? null,
      cell: (r) => (
        <span className="pair">
          {r.last_trade_ts ? <b>{ago(r.last_trade_ts)} ago</b> : <b><span className="muted">—</span></b>}
          <span>{r.activity_state && r.activity_state !== "UNKNOWN" ? word(r.activity_state) : "activity —"}</span>
        </span>
      ) },
    // Secondary: in each row's detail, and one tick away in Columns. Listed
    // BEFORE the actions, so a ticked column lands beside the figures and
    // Track / Open / Remove stay the row's last cell.
    { ...behaviour, secondary: true },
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

  // The row's evidence in full, under it (row click or the chevron): the
  // reason unclamped, how it was found, every warning, and each window's
  // own answer -- the "why" a dash or a figure stands for.
  const goodDetail = (r: SetRow) => {
    const prov = provenance(r);
    const lapsed = lapsedOf(r);
    return (
      <>
        <p className="gw-detail-line">
          <span className="gw-detail-key">{lapsed ? "Joined as" : "Why it qualified"}</span>
          {word(r.good_label) || "good"}{r.good_why ? ` — ${r.good_why}` : ""}
        </p>
        {r.good_warnings?.length ? (
          <p className="gw-detail-line">
            <span className="gw-detail-key">Warning</span>
            <RosterWarnings warnings={r.good_warnings} />
          </p>
        ) : null}
        <p className="gw-detail-line">
          <span className="gw-detail-key">Found as</span>
          {prov ?? (r.found_label ? word(r.found_label) : "another way (tracked, a watch alert, an early buyer or a candidate)")}
          {r.also_holder ? " · also a notable holder" : ""}
        </p>
        <p className="gw-detail-line">
          <span className="gw-detail-key">Win rate</span>
          <span className="gw-detail-windows">
            {WR_WINDOWS.map((h) => {
              const x = recOf(r, h);
              const v = rateOf(x);
              return (
                <span key={h}>
                  <b>{h.toUpperCase()}</b>{" "}
                  {v != null ? `${v.toFixed(0)}% — ${num(x!.winning)} won of ${num(x!.graded)}`
                    : (x?.why || d?.record_error || "not measured")}
                </span>
              );
            })}
          </span>
        </p>
        <p className="gw-detail-line gw-detail-acts">
          <button type="button" className="tiny" onClick={() => peek("wallet", r.chain, r.wallet)}>
            Quick view
          </button>
        </p>
      </>
    );
  };

  // Good: the owner's figures drawn, the secondary metrics in the chooser
  // -- its own id, so a choice saved under the old compact table can never
  // hide one of the new columns. Always called (a hook); only Good uses it.
  const choice = useColumnChoice<Column<SetRow>>(
    good ? "good-wallets-v2" : "", goodColumns, (c) => !c.secondary,
    (c) => !!c.sticky || c.key === "actions");
  const [gsort, setGsort] = useState<GoodSort | null>(null);
  const { need } = goodGrid(choice.visible);
  const [measure, mode] = useListMode(need);
  const sortable = goodColumns.filter((c) => c.sort);
  const sortName = (k: string) => nameOf(goodColumns.find((c) => c.key === k) ?? { key: k, label: k });

  if (good) {
    return (
      <>
        <StaleNote reads={[{ what: `the ${title.toLowerCase()} list`, ...live }]} />
        {lead?.(d ?? null)}
        <Panel
          title="Roster"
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
          <div className="gw-body" ref={measure}>
            {bands?.(d ?? null)}
            {/* The labelled fields (172.jpg): the window, the chain, the
                order; Columns on the right. Outside the read's Body, so a
                30D -> 60D switch never takes the controls away while the
                new window loads. No Order control (the owner, 2026-10-14:
                "order, it's not needed"): the list runs best evidence first
                inside each section, and Sort reorders the page in place. */}
            <div className="gw-toolbar">
              {controls?.(d ?? null)}
              {/* Only chains that work AND hold rows on this list (owner,
                  2026-10-14: "add only chains which are valid and
                  supported"). No counts yet (loading, unreadable): every
                  working chain. */}
              {/* Labelled only while the strip is drawn (`.gw-chain:has(.tabs)`):
                  ChainTabs leaves itself out for a list on one working chain. */}
              <div className="lfield gw-chain">
                <span>Chain</span>
                <ChainTabs feature={feature} value={String(f.chain)}
                           only={d?.chains ? Object.keys(d.chains).filter((k) => (d.chains?.[k] ?? 0) > 0) : undefined}
                           onChange={(v) => setF((o) => ({ ...o, chain: v }))} />
              </div>
              <label className="lfield gw-sort">
                <span>Sort</span>
                <select value={gsort ? `${gsort.key}:${gsort.dir}` : ""}
                        onChange={(e) => {
                          const [key, dir] = e.target.value.split(":");
                          setGsort(key ? { key, dir: dir === "asc" ? "asc" : "desc" } : null);
                        }}>
                  <option value="">How it was found</option>
                  {sortable.map((c) => (
                    <option key={c.key} value={`${c.key}:desc`}>{nameOf(c)}{c.key === "activity" ? " — newest" : " — highest"}</option>
                  ))}
                  {gsort?.dir === "asc" && (
                    <option value={`${gsort.key}:asc`}>{sortName(gsort.key)} — lowest</option>
                  )}
                </select>
              </label>
              <span className="gw-tools-end"><ColumnChooser choice={choice} /></span>
            </div>
            <Body live={live} rows={8}>
              {(p) => (
                <>
                  <GoodList p={p} columns={choice.visible} all={goodColumns} mode={mode}
                            sort={gsort} onSort={setGsort} detail={goodDetail}
                            empty={p.error ?? empty ?? "No wallet is on the good-wallet roster yet."} />
                  {(p.groups_error || p.truncated || (gsort && p.total > p.rows.length)) && (
                    <p className="gw-foot">
                      {[
                        p.groups_error ? `Not divided: ${p.groups_error}.` : "",
                        p.truncated ? `Grouped over the first ${num(p.grouped_max ?? null)} wallets of the roster only — the sections may be missing some.` : "",
                        gsort && p.total > p.rows.length ? `Sorted within this page of ${num(p.rows.length)}; the pager keeps the roster's order.` : "",
                      ].filter(Boolean).join(" ")}
                    </p>
                  )}
                </>
              )}
            </Body>
          </div>
        </Panel>
      </>
    );
  }

  return (
    <>
      <StaleNote reads={[{ what: `the ${title.toLowerCase()} list`, ...live }]} />
      {lead?.(d ?? null)}
      {blurb && <p className="muted small set-blurb">{blurb}</p>}
      <div className="filters wrap">
        {/* Only chains that work AND hold rows on this list (owner,
            2026-10-14: "add only chains which are valid and supported").
            No counts yet (loading, unreadable): every working chain. */}
        <ChainTabs feature={feature} value={String(f.chain)}
                   only={d?.chains ? Object.keys(d.chains).filter((k) => (d.chains?.[k] ?? 0) > 0) : undefined}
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
              columns={setColumns}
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
