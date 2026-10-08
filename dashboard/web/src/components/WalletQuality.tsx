// The quality engine, on screen.
//
// `services/wallet_quality.assess` returns SEPARATE verdicts -- evidence
// state, trader quality, concerns, characteristics, behaviour, signal
// quality, data confidence -- and the API has served them since .387 while
// the SPA rendered none. This file renders them, and holds to the engine's
// one rule: **they are never collapsed into one score.** Each verdict is its
// own chip, and each chip carries its WHY (the evidence that earned it) and
// its WHY NOT (what the next rung still needs), on hover in a table and on
// expand on the wallet page.
//
// A missing figure renders as its state (`DataState`), never as zero.

import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { HBars, LineChart } from "../lib/charts";
import { Badge, DataState, Panel, Prov, Table, num, pct, stamp, usd } from "../lib/ui";
import type { HorizonRow, Intel } from "../lib/walletintel";
import { dur } from "./WalletIntel";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

/** Tone per rung. A colour is a reading aid for the word beside it, never a
 *  replacement for it -- every chip still prints the verdict. */
export const QUALITY_TONES: Record<string, Record<string, Tone>> = {
  evidence: { NEW: "muted", INSUFFICIENT: "muted", EARLY_EVIDENCE: "info",
              MEASURED: "info", CONSISTENT: "ok", PROVEN: "ok", NOTABLE: "ok",
              EXCEPTIONAL: "ok" },
  // A thin-data DO NOT FOLLOW is "not yet" and is toned by `followTone`,
  // never "bad": missing history is not a bad record.
  follow: { FOLLOW: "ok", WATCH: "info", DO_NOT_FOLLOW: "bad", UNPROVEN: "muted" },
  form: { STRONG: "ok", GOOD: "ok", FLAT: "muted", WEAK: "bad", QUIET: "muted",
          UNKNOWN: "muted" },
  activity: { ACTIVE: "ok", RECENT: "info", QUIET: "muted", DORMANT: "warn",
              UNKNOWN: "muted" },
  quality: { UNPROVEN: "muted", PROMISING: "info", CONSISTENT: "ok",
             PROVEN: "ok", EXCEPTIONAL: "ok" },
  signal: { UNPROVEN: "muted", WEAK: "warn", USEFUL: "info", STRONG: "ok",
            HIGH_VALUE: "ok" },
  confidence: { INSUFFICIENT: "muted", PARTIAL: "warn", MEASURED: "info",
                VERIFIED: "ok" },
};

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/** A follow verdict's words. The thin-data DO NOT FOLLOW (basis
 *  `insufficient_evidence`) reads "not yet" and is never toned bad: missing
 *  history is not negative performance. Shared with the list pages, whose
 *  rows carry `follow_state` / `follow_basis`. */
export function followWord(f: { state?: string | null; basis?: string | null } | null | undefined): string {
  if (!f?.state) return "";
  if (f.state === "DO_NOT_FOLLOW" && f.basis === "insufficient_evidence") return "not yet";
  return word(f.state);
}

export function followTone(f: { state?: string | null; basis?: string | null } | null | undefined): Tone {
  if (!f?.state) return "muted";
  if (f.state === "DO_NOT_FOLLOW" && f.basis === "insufficient_evidence") return "muted";
  return QUALITY_TONES.follow[f.state] ?? "muted";
}

const FORM_WINDOWS: [string, string][] = [
  ["7d", "7D"], ["30d", "30D"], ["90d", "90D"], ["180d", "180D"], ["1y", "1Y"],
];

/**
 * Where to draw a chip's reasons so a scrolling table cannot clip them.
 *
 * Measured in the browser: the CSS-only card (`.chip-hover .hover-card`,
 * absolute, anchored right) opened INSIDE `.table-wrap`, whose
 * `overflow-x: auto` clipped it -- the first column's card hung 80px off
 * the wrapper's left edge and the last row's 40px off its bottom, so the
 * WHY a verdict promises was cut in half. `position: fixed` escapes the
 * wrapper -- but WHICH box a fixed element is placed against depends on
 * the ancestors (a size container or a transform makes one of them the
 * containing block, dashboard.md), so the card is drawn at viewport
 * coordinates, measured, and moved by whatever offset it actually landed
 * at. Nothing is mounted until somebody hovers.
 */
function useFloat() {
  const [want, setWant] = useState<{ x: number; y: number; up: boolean } | null>(null);
  const [shift, setShift] = useState<{ dx: number; dy: number }>({ dx: 0, dy: 0 });
  const card = useRef<HTMLSpanElement | null>(null);
  const width = 300;
  const open = (e: React.SyntheticEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
    // Below the chip, or above it when the chip sits in the bottom third.
    const up = r.bottom > window.innerHeight * 0.66;
    setShift({ dx: 0, dy: 0 });
    setWant({ x, y: up ? r.top - 4 : r.bottom + 4, up });
  };
  useLayoutEffect(() => {
    if (!want || !card.current) return;
    const got = card.current.getBoundingClientRect();
    const gy = want.up ? got.bottom : got.top;
    const dx = want.x - got.left, dy = want.y - gy;
    if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5)
      setShift((s) => ({ dx: s.dx + dx, dy: s.dy + dy }));
  }, [want]);
  const at: React.CSSProperties | null = want && {
    left: want.x + shift.dx, top: want.y + shift.dy, width,
    transform: want.up ? "translateY(-100%)" : undefined,
  };
  return { at, card, open, close: () => setWant(null) };
}

/**
 * One verdict, with its reasons one hover (or one keyboard focus) away.
 */
export function VerdictChip({ label, state, tone, why, missing, next, empty }: {
  label: string;
  state: string | null | undefined;
  tone?: Tone;
  why?: string[];
  missing?: string[];
  next?: string | null;
  /** What to say when there is no verdict at all -- the reason, not a dash. */
  empty?: string;
}) {
  const float = useFloat();
  if (!state) return <DataState state="not_measured" note={empty} />;
  const has = !!(why?.length || missing?.length);
  const chip = <Badge tone={tone ?? "muted"}>{word(state)}</Badge>;
  if (!has) return chip;
  return (
    <span className="verdict-chip" tabIndex={0} aria-label={`${label}: ${word(state)}`}
          onMouseEnter={float.open} onMouseLeave={float.close}
          onFocus={float.open} onBlur={float.close}>
      {chip}
      {float.at && <span className="float-card" role="tooltip" ref={float.card} style={float.at}>
        <span className="hc-line"><b>{label}: {word(state)}</b></span>
        {(why ?? []).map((w) => <span key={w} className="hc-line">+ {w}</span>)}
        {!!missing?.length && (
          <span className="hc-line caution">
            {next ? `for ${word(next)}:` : "missing:"}
          </span>
        )}
        {(missing ?? []).map((m) => <span key={m} className="hc-line caution">! {m}</span>)}
      </span>}
    </span>
  );
}

/** DORMANT / FRESHIE / WHALE / RICH. Descriptions of the wallet, not grades
 *  of it -- a whale can be a poor trader, and the chip says nothing else. */
export function CharacteristicChips({ labels, detail }: {
  labels: string[] | null | undefined;
  detail?: { label: string; why: string }[];
}) {
  if (!labels?.length) return <span className="muted small">none</span>;
  const why = (l: string) => detail?.find((d) => d.label === l)?.why;
  return (
    <span className="qchips">
      {labels.map((l) => (
        <span key={l} className={`qchip q-${l.toLowerCase()}`} title={why(l) ?? undefined}>
          {l.toLowerCase()}
        </span>
      ))}
    </span>
  );
}

export function ConcernChips({ codes, detail }: {
  codes: string[] | null | undefined;
  detail?: { code: string; why: string }[];
}) {
  if (!codes?.length) return <span className="muted small">none</span>;
  const why = (c: string) => detail?.find((d) => d.code === c)?.why;
  return (
    <span className="qchips">
      {codes.map((c) => (
        <Badge key={c} tone={c === "POOR" ? "bad" : "warn"} title={why(c)}>
          {word(c)}
        </Badge>
      ))}
    </span>
  );
}

// ------------------------------------------------------- the wallet page --

/** One verdict as a row the reader can open: state, why, and why not. */
function Axis({ label, state, tone, why, missing, next, children }: {
  label: string; state: string | null | undefined; tone?: Tone;
  why?: string[]; missing?: string[]; next?: string | null;
  children?: React.ReactNode;
}) {
  return (
    <details className="q-axis">
      <summary>
        <span className="q-axis-label">{label}</span>
        <span className="q-axis-value">
          {children ?? (state
            ? <Badge tone={tone ?? "muted"}>{word(state)}</Badge>
            : <DataState state="not_measured" />)}
        </span>
      </summary>
      <div className="q-axis-body">
        {!!why?.length && (
          <ul>{why.map((w) => <li key={w}>{w}</li>)}</ul>
        )}
        {!!missing?.length && (
          <>
            <p className="small caution">
              {next ? <>Still needed for <b>{word(next)}</b>:</> : "Still needed:"}
            </p>
            <ul className="caution">{missing.map((m) => <li key={m}>{m}</li>)}</ul>
          </>
        )}
        {!why?.length && !missing?.length && (
          <p className="muted small">No further reasoning was recorded for this verdict.</p>
        )}
      </div>
    </details>
  );
}

/**
 * WHY THIS WALLET MATTERS, then every verdict beside its reasons.
 *
 * The summary is `why_notable` -- the engine's positive evidence, each line
 * checkable -- and when there is none it says what is missing rather than
 * leaving a hole that reads as "nothing good".
 */
export function QualityPanel({ q, generatedAt }: {
  q: Intel["quality"]; generatedAt?: number | null;
}) {
  if (!q || !q.evidence_state) {
    return (
      <Panel title="Why this wallet matters">
        <p className="empty">
          The quality engine could not read this wallet's ledger on this load, so
          no verdict is shown. That is a failed read, not a finding.
        </p>
      </Panel>
    );
  }
  const notable = q.why_notable ?? [];
  const nextEvidence = q.why_not?.evidence;
  return (
    <Panel title="Why this wallet matters"
           note="Separate verdicts, never one score. Open any row for its evidence."
           actions={<Provenance q={q} generatedAt={generatedAt} />}>
      <div className="q-why">
        {notable.length ? (
          <ul className="q-notable">
            {notable.map((w) => <li key={w}>{w}</li>)}
          </ul>
        ) : (
          <p className="muted">
            Nothing notable is proven yet.
            {nextEvidence?.next
              ? ` To reach ${word(nextEvidence.next)} it needs: ${(nextEvidence.missing ?? []).slice(0, 3).join("; ")}.`
              : ""}
          </p>
        )}
        {q.excluded_from_rankings && (
          <p className="gap-note warn">
            <b>Left out of rankings:</b> {q.infrastructure?.why ?? "infrastructure"}. Kept in the store.
          </p>
        )}
      </div>
      <div className="q-axes">
        {/* Section 25: the decision, first. DO NOT FOLLOW is as useful as
            FOLLOW; the thin-data kind reads "not yet", never bad. */}
        <Axis label="Follow?" state={q.follow?.state} tone={followTone(q.follow)}
              why={q.follow?.why}>
          {q.follow?.state
            ? <Badge tone={followTone(q.follow)}>{followWord(q.follow)}</Badge>
            : undefined}
        </Axis>
        <Axis label="Evidence" state={q.evidence_state}
              tone={QUALITY_TONES.evidence[q.evidence_state]}
              why={q.evidence?.why} missing={q.evidence?.why_not} next={q.evidence?.next} />
        <Axis label="Trader quality" state={q.trader_quality}
              tone={QUALITY_TONES.quality[q.trader_quality ?? ""]}
              why={q.quality?.why} missing={q.quality?.why_not} next={q.quality?.next} />
        {/* Section 29: the lifetime ladder (no form gates) beside the current
            form, so "proven, weak quarter" is said rather than averaged. */}
        <Axis label="Lifetime vs recent form" state={q.lifetime_quality?.state}
              why={[...(q.lifetime_quality?.why ?? []), ...(q.recent_form?.why ?? []),
                    ...FORM_WINDOWS.filter(([k]) => q.recent_form?.windows?.[k])
                      .map(([k, label]) => {
                        const w = q.recent_form!.windows[k];
                        return `${label}: ${word(w.state)}${w.why ? ` — ${w.why}` : ""}`;
                      })]}
              missing={q.lifetime_quality?.why_not} next={q.lifetime_quality?.next}>
          {q.lifetime_quality?.state ? (
            <span className="qchips">
              <Badge tone={QUALITY_TONES.quality[q.lifetime_quality.state] ?? "muted"}>
                lifetime {word(q.lifetime_quality.state)}
              </Badge>
              {q.recent_form?.state && (
                <Badge tone={QUALITY_TONES.form[q.recent_form.state] ?? "muted"}>
                  recent form {word(q.recent_form.state)}
                </Badge>
              )}
            </span>
          ) : undefined}
        </Axis>
        <Axis label="Concerns" state={null}
              why={(q.concern_detail ?? []).map((c) => `${word(c.code)}: ${c.why}`)}>
          <ConcernChips codes={q.concerns} detail={q.concern_detail} />
        </Axis>
        <Axis label="Characteristics" state={null}
              why={(q.characteristic_detail ?? []).map((c) => `${word(c.label)}: ${c.why}`)
                .concat(q.wealth?.why && !(q.characteristics ?? []).some((c) => c === "WHALE" || c === "RICH")
                  ? [`size: ${q.wealth.why}`] : [])
                .concat(q.activity?.note ? [q.activity.note] : [])}>
          <CharacteristicChips labels={q.characteristics} detail={q.characteristic_detail} />
        </Axis>
        <Axis label="Behaviour" state={q.behaviour ?? null} tone="info"
              why={q.behaviour_detail?.evidence}
              missing={q.behaviour_detail?.unavailable} />
        <Axis label="Signal quality" state={q.signal_quality}
              tone={QUALITY_TONES.signal[q.signal_quality ?? ""]}
              why={q.signal?.why} />
        <Axis label="Data confidence" state={q.data_confidence}
              tone={QUALITY_TONES.confidence[q.data_confidence ?? ""]}
              why={q.confidence?.why} />
        <Axis label="90-day form" state={q.form_90d?.state}
              tone={q.form_90d?.state === "POSITIVE" ? "ok"
                : q.form_90d?.state === "NEGATIVE" ? "bad" : "muted"}
              why={q.form_90d?.why ? [q.form_90d.why] : []} />
        {/* Section 23: when it last traded, never how well. */}
        <Axis label="Current activity" state={q.activity?.state}
              tone={QUALITY_TONES.activity[q.activity?.state ?? ""]}
              why={q.activity?.why ? [q.activity.why] : []} />
      </div>
    </Panel>
  );
}

/** Where the figures came from, when, and how far to trust them -- one
 *  hover, not a label on every cell. The shared `Prov` (lib/ui), so this
 *  panel, Top Traders' cells and the overview say it the same way. */
function Provenance({ q, generatedAt }: { q: Intel["quality"]; generatedAt?: number | null }) {
  const basis = [
    q?.coverage_mode ? `Coverage ${word(q.coverage_mode)}${q.history_complete ? ", whole history read" : ""}.` : null,
    q?.observed_from ? `Visible from ${stamp(q.observed_from)}.` : null,
    q?.data_confidence ? `Confidence ${word(q.data_confidence)}.` : null,
  ].filter(Boolean).join(" ");
  return (
    <span className="provenance">
      <Prov source={`${q?.source ?? "the RayTrack ledger"} (recorded trades), compared by the quality engine`}
            at={generatedAt ?? q?.read_at ?? null}
            method="Separate verdicts over the ledger's own figures -- never one score."
            basis={basis || null}>
        <span className="muted small">ledger · {word(q?.data_confidence) || "unknown"}</span>
      </Prov>
    </span>
  );
}

// ------------------------------------------------- performance sections --

// Every window the ledger computes (owner: 7D, 30D, 90D primary, 180D, 1Y,
// the last 100 completed positions, lifetime). 60D sits beside 30D and is
// never answered by it; Last 100 is counted, not dated.
const RECENCY: [string, string][] = [
  ["7d", "7D"], ["30d", "30D"], ["60d", "60D"], ["90d", "90D"],
  ["180d", "180D"], ["1y", "1Y"], ["last100", "Last 100"], ["all", "Lifetime"],
];

/** "$1.2K / $800", each half its own state: an average with no median is
 *  still half a figure, never a zero. */
function pair(a: number | null | undefined, b: number | null | undefined,
              fmt: (v: number) => string) {
  if (a == null && b == null) return null;
  return `${a != null ? fmt(a) : "—"} / ${b != null ? fmt(b) : "—"}`;
}

/** A share of capital, with a decimal while it is small: a $150 drawdown
 *  on $45K printed "0%", which reads as no drawdown at all. */
const pctOf = (v: number) => `${v < 10 ? v.toFixed(1) : v.toFixed(0)}%`;

/** A dollar figure, or its state. */
function Usd({ v, tone, state = "not_measured", note }: {
  v: number | null | undefined; tone?: boolean;
  state?: "not_measured" | "insufficient"; note?: string;
}) {
  if (v === null || v === undefined) return <DataState state={state} note={note} />;
  return <span className={tone ? (v >= 0 ? "ok" : "bad") : ""}>{usd(v)}</span>;
}

/** Where one figure came from and how it is computed (section 59). */
interface FigProv { source?: string | null; at?: number | null;
                    method?: string | null; basis?: string | null }

function Figure({ label, value, hint, prov }: {
  label: string; value: React.ReactNode; hint?: React.ReactNode; prov?: FigProv;
}) {
  return (
    <div className="q-fig">
      <span className="q-fig-label">{label}</span>
      <span className="q-fig-value">{prov ? <Prov {...prov}>{value}</Prov> : value}</span>
      {hint && <span className="q-fig-hint">{hint}</span>}
    </div>
  );
}

/**
 * PERFORMANCE, CONSISTENCY, RECENCY and CONFIDENCE -- the ledger's figures
 * the quality engine compares, from the SAME horizon table as the P&L panel
 * above (one computation, so the two cannot disagree).
 */
export function WalletMetrics({ p, q }: {
  p: Intel["performance"]; q: Intel["quality"];
}) {
  const life: Partial<HorizonRow> = p?.horizons?.all ?? {};
  const graded = life.graded_positions ?? 0;
  const thin = graded < 5;
  // Each figure's provenance, from the quality section's one dictionary of
  // methods (services/metric_methods) -- the sentences Top Traders' column
  // hints read, so the two pages describe a profit factor one way.
  const from = (key: string, basis = `lifetime, over ${num(graded)} graded positions`): FigProv => ({
    source: q?.source ?? "RayTrack ledger", at: q?.read_at ?? null,
    method: q?.methods?.[key] ?? null, basis });
  return (
    <>
      <div className="grid two">
        <Panel title="Performance" note="Lifetime, over completed positions with a fully known result.">
          {!graded ? (
            <p className="empty">
              No completed position with a known result yet
              {life.closed_positions ? ` (${num(life.closed_positions)} closed, cost unknown)` : ""},
              so there is no performance to measure. Not a zero.
            </p>
          ) : (
            <div className="q-figs">
              <Figure label="PnL" value={<Usd v={life.total_pnl_usd} tone />}
                      hint="realised + unrealised"
                      prov={from("total_pnl_usd", "lifetime, every recorded trade")} />
              <Figure label="Realised (positions)" value={<Usd v={life.realised_positions_usd} tone />}
                      hint={`${num(graded)} graded${life.graded_cost_usd != null ? ` on ${usd(life.graded_cost_usd)}` : ""}${life.graded_roi_pct != null ? ` · ${pct(life.graded_roi_pct)}` : ""}`} prov={from("graded_positions")} />
              <Figure label="Win rate"
                      value={life.position_win_rate != null ? `${life.position_win_rate.toFixed(0)}%` : <DataState state="insufficient" />}
                      hint={`${num(life.winning_positions)} won / ${num(life.losing_positions)} lost${life.breakeven_positions ? ` / ${num(life.breakeven_positions)} even` : ""}`}
                      prov={from("position_win_rate")} />
              <Figure label="Profit factor"
                      value={life.profit_factor != null ? life.profit_factor.toFixed(2)
                        : <span className="muted small" title={life.profit_factor_note ?? undefined}>undefined</span>}
                      hint={life.profit_factor == null ? life.profit_factor_note ?? undefined : "gross win / gross loss"}
                      prov={from("profit_factor")} />
              <Figure label="Expectancy" value={<Usd v={life.expectancy_usd} tone />}
                      hint={life.expectancy_pct != null ? `${pct(life.expectancy_pct)} per position` : "per position"}
                      prov={from("expectancy_usd")} />
              <Figure label="Max drawdown"
                      value={life.max_drawdown_usd != null ? <span className="bad">{usd(-Math.abs(life.max_drawdown_usd))}</span> : <DataState state="insufficient" />}
                      hint={life.max_drawdown_pct_of_capital != null ? `${pctOf(life.max_drawdown_pct_of_capital)} of capital` : undefined}
                      prov={from("max_drawdown_pct_of_capital")} />
              <Figure label="Max gain" value={life.max_gain_pct != null ? <span className="ok">{pct(life.max_gain_pct)}</span> : <DataState state="insufficient" />}
                      hint="best return on one position" prov={from("max_gain_pct")} />
              <Figure label="Max loss" value={life.max_loss_pct != null ? <span className="bad">{pct(life.max_loss_pct)}</span> : <DataState state="insufficient" />}
                      hint={life.longest_loss_streak ? `longest losing run ${life.longest_loss_streak}` : undefined}
                      prov={from("max_loss_pct")} />
              {/* Every other figure the ledger computes, in this same panel
                  (metrics): averages AND medians of the wins and the losses,
                  in dollars and in percent, the mean return, the best and
                  worst single positions, the downside spread. */}
              <Figure label="Avg / median win"
                      value={pair(life.avg_win_usd, life.median_win_usd, usd) != null
                        ? <span className="ok">{pair(life.avg_win_usd, life.median_win_usd, usd)}</span>
                        : <DataState state="insufficient" note="No winning position yet." />}
                      hint={pair(life.avg_win_pct, life.median_win_pct, pct) ?? "per winning position"} />
              <Figure label="Avg / median loss"
                      value={pair(life.avg_loss_usd, life.median_loss_usd, usd) != null
                        ? <span className="bad">{pair(life.avg_loss_usd, life.median_loss_usd, usd)}</span>
                        : <DataState state="insufficient" note="No losing position yet." />}
                      hint={pair(life.avg_loss_pct, life.median_loss_pct, pct) ?? "per losing position"} />
              <Figure label="Avg return"
                      value={life.avg_return_pct != null ? pct(life.avg_return_pct) : <DataState state="insufficient" />}
                      hint={life.median_return_pct != null ? `median ${pct(life.median_return_pct)}` : "per graded position"} />
              <Figure label="Best position"
                      value={life.best_position ? <span className={life.best_position.usd >= 0 ? "ok" : "bad"}>{usd(life.best_position.usd)}</span> : <DataState state="insufficient" />}
                      hint={life.best_position ? `${life.best_position.symbol ?? "token"}${life.best_position.return_pct != null ? ` · ${pct(life.best_position.return_pct)}` : ""}` : undefined} />
              <Figure label="Worst position"
                      value={life.worst_position ? <span className={life.worst_position.usd >= 0 ? "ok" : "bad"}>{usd(life.worst_position.usd)}</span> : <DataState state="insufficient" />}
                      hint={life.worst_position ? `${life.worst_position.symbol ?? "token"}${life.worst_position.return_pct != null ? ` · ${pct(life.worst_position.return_pct)}` : ""}` : undefined} />
              <Figure label="Downside deviation"
                      value={life.downside_deviation_pct != null ? `${life.downside_deviation_pct.toFixed(1)}%` : <DataState state="insufficient" />}
                      hint="spread of returns below 0 (0 = no graded loss)" />
              <Figure label="Positions"
                      value={`${num(life.closed_positions ?? 0)} closed · ${num(life.open_positions ?? 0)} open`}
                      hint={`${num(life.buys)} buys · ${num(life.sells)} sells${life.ungraded_positions ? ` · ${num(life.ungraded_positions)} ungraded` : ""}${life.transferred_out_positions ? ` · ${num(life.transferred_out_positions)} sent away, not graded` : ""}`} />
            </div>
          )}
          {thin && !!graded && (
            <p className="muted small">{graded} graded positions — too few to conclude from.</p>
          )}
        </Panel>
        <Panel title="Consistency" note="Is the record many trades, or one lucky one?">
          {!graded ? (
            <p className="empty">Consistency needs completed positions with a known result.</p>
          ) : (
            <div className="q-figs">
              <Figure label="Profitable tokens"
                      value={life.profitable_tokens_pct != null ? `${life.profitable_tokens_pct.toFixed(0)}%` : <DataState state="insufficient" />}
                      hint={`${num(life.profitable_tokens)} of ${num(life.graded_tokens)} tokens`}
                      prov={from("profitable_tokens_pct")} />
              <Figure label="PnL excl. best"
                      value={<Usd v={life.pnl_excl_best_usd} tone state="insufficient"
                                  note="Needs at least two graded positions." />}
                      hint="without its single best position" prov={from("pnl_excl_best_usd")} />
              <Figure label="PnL excl. top 3"
                      value={<Usd v={life.pnl_excl_top3_usd} tone state="insufficient"
                                  note="Needs at least four graded positions." />}
                      hint="without its three best" prov={from("pnl_excl_top3_usd")} />
              <Figure label="Best trade share"
                      value={life.outlier_share_pct != null ? `${life.outlier_share_pct.toFixed(0)}%` : <DataState state="insufficient" />}
                      hint="of realised PnL" prov={from("outlier_share_pct")} />
              <Figure label="Median trade"
                      value={life.median_return_pct != null ? pct(life.median_return_pct) : <DataState state="insufficient" />}
                      hint={life.median_trade_usd != null ? `${usd(life.median_trade_usd)} per sell` : "per position"}
                      prov={from("median_return_pct")} />
              <Figure label="Median hold" value={dur(life.median_hold_seconds)}
                      prov={from("median_hold_seconds")} />
              <Figure label="Losing tokens"
                      value={life.losing_tokens_pct != null ? `${life.losing_tokens_pct.toFixed(0)}%` : <DataState state="insufficient" />}
                      hint={`${num(life.losing_tokens ?? 0)} of ${num(life.graded_tokens)} tokens, all trades in each summed`} />
              <Figure label="Top token share"
                      value={life.best_token_share_pct != null ? `${life.best_token_share_pct.toFixed(0)}%` : <DataState state="insufficient" note="Only while the best token and the total are both profits." />}
                      hint={life.best_token ? `${life.best_token.symbol ?? "best token"} · ${usd(life.best_token.usd)}` : "of realised PnL"} />
              <Figure label="Hold avg · shortest · longest"
                      value={`${dur(life.avg_hold_seconds)} · ${dur(life.min_hold_seconds)} · ${dur(life.max_hold_seconds)}`}
                      hint="completed positions" />
            </div>
          )}
        </Panel>
      </div>
      <Panel title="Recency" note="The same figures per window, side by side. A window the ledger cannot cover is refused, never answered from a shorter one.">
        <Table
          dense
          head={["Window", "State", "Closed", "Realised", "Win rate", "Profit factor", "Expectancy", "Drawdown"]}
          rows={RECENCY.filter(([k]) => p?.horizons?.[k]).map(([k, label]) => {
            const h = p.horizons[k];
            const measured = h.state === "measured";
            // A REFUSED WINDOW SHOWS NO FIGURES. Seen in the browser: a
            // wallet visible for 175 days printed its lifetime numbers in
            // the 180D and 1Y rows under "insufficient" -- 60D answered
            // with 30D, which the ledger refuses and this table must too.
            const usable = measured || h.state === "partial";
            // One state per row (the badge, with its reason on hover), not
            // the same words repeated in every cell of it.
            const gap = <span className="muted" title={h.why || undefined}>—</span>;
            return [
              <b>{label}</b>,
              <Badge tone={measured ? "ok" : h.state === "partial" ? "warn" : "muted"} title={h.why || undefined}>
                {word(h.state)}
              </Badge>,
              usable ? `${num(h.graded_positions ?? 0)} / ${num(h.closed_positions ?? 0)}` : gap,
              usable ? <Usd v={h.realised_positions_usd} tone note={h.why} /> : gap,
              !usable ? gap : h.position_win_rate != null ? `${h.position_win_rate.toFixed(0)}%` : "—",
              !usable ? gap : h.profit_factor != null ? h.profit_factor.toFixed(2) : "—",
              usable ? <Usd v={h.expectancy_usd} tone note={h.why} /> : gap,
              !usable ? gap : h.max_drawdown_pct_of_capital != null ? pctOf(h.max_drawdown_pct_of_capital) : "—",
            ];
          })}
          empty="The ledger returned no windows for this wallet."
        />
        <p className="muted small">Closed is graded / completed positions in the window. A dash is a figure the window's positions cannot produce yet.</p>
      </Panel>
      <Panel title="Confidence" note="How much of the record behind every figure above could be read.">
        <div className="q-figs">
          <Figure label="Sample" value={`${num(graded)} graded`}
                  hint={`${num(life.closed_positions ?? 0)} completed · ${num(life.graded_tokens ?? 0)} tokens`} />
          <Figure label="Days visible"
                  value={life.days_covered != null ? `${Math.round(life.days_covered)}d` : <DataState state="not_measured" />}
                  hint={q?.history_complete ? "whole history read" : "since RayTrack could see it"} />
          <Figure label="Completeness"
                  value={q?.data_confidence
                    ? <Badge tone={QUALITY_TONES.confidence[q.data_confidence] ?? "muted"}>{word(q.data_confidence)}</Badge>
                    : <DataState state="not_measured" />}
                  hint={q?.coverage_mode ? word(q.coverage_mode) : undefined} />
        </div>
        {!!q?.confidence?.why?.length && (
          <ul className="small muted q-list">
            {q.confidence.why.map((w) => <li key={w}>{w}</li>)}
          </ul>
        )}
      </Panel>
    </>
  );
}

// ---------------------------------------------------------------- charts --

/** Bars from a fixed set of buckets. Plain divs, the page's own colours. */
function Histogram({ buckets, note }: {
  buckets: { label: string; n: number; tone: "pos" | "neg" | "mid" }[];
  note: string;
}) {
  const max = Math.max(1, ...buckets.map((b) => b.n));
  const total = buckets.reduce((a, b) => a + b.n, 0);
  if (!total) return <p className="chart-empty">{note}</p>;
  return (
    <div className="histo" role="img"
         aria-label={buckets.map((b) => `${b.label}: ${b.n}`).join(", ")}>
      {buckets.map((b) => (
        <div key={b.label} className="histo-col" title={`${b.label}: ${b.n} of ${total}`}>
          <span className="histo-n">{b.n || ""}</span>
          <span className={`histo-bar ${b.tone}`} style={{ height: `${(b.n / max) * 100}%` }} />
          <span className="histo-label">{b.label}</span>
        </div>
      ))}
    </div>
  );
}

const ROI_BUCKETS: [string, number, number, "pos" | "neg" | "mid"][] = [
  ["≤−50%", -Infinity, -50, "neg"], ["−50…−20", -50, -20, "neg"],
  ["−20…0", -20, 0, "neg"], ["0…+20", 0, 20, "pos"], ["+20…+50", 20, 50, "pos"],
  ["+50…+100", 50, 100, "pos"], ["+100…+300", 100, 300, "pos"],
  [">+300%", 300, Infinity, "pos"],
];
const HOLD_BUCKETS: [string, number, number][] = [
  ["<5m", 0, 300], ["5m–1h", 300, 3600], ["1–6h", 3600, 21600],
  ["6–24h", 21600, 86400], ["1–7d", 86400, 604800], ["7–30d", 604800, 2592000],
  [">30d", 2592000, Infinity],
];

/**
 * Four charts, each one where a picture says more than the table beside it
 * (spec 49): the realised line over time, how outcomes are distributed, how
 * long positions are held, and the recent windows against the lifetime.
 * Exact numbers stay in the tables above.
 */
export function WalletCharts({ p, positions }: {
  p: Intel["performance"]; positions: Intel["positions"] | undefined;
}) {
  const closed = useMemo(() => positions?.closed ?? [], [positions]);
  const roi = useMemo(() => ROI_BUCKETS.map(([label, lo, hi, tone]) => ({
    label, tone,
    n: closed.filter((c) => c.roi_pct != null
      && (lo === -Infinity ? c.roi_pct <= hi : c.roi_pct > lo && c.roi_pct <= hi)).length,
  })), [closed]);
  const holds = useMemo(() => HOLD_BUCKETS.map(([label, lo, hi]) => ({
    label, tone: "mid" as const,
    n: closed.filter((c) => c.hold_seconds != null && c.hold_seconds >= lo
      && c.hold_seconds < hi).length,
  })), [closed]);
  const unknownRoi = closed.filter((c) => c.roi_pct == null).length;
  const windows = RECENCY.map(([k, label]) => ({ k, label, h: p?.horizons?.[k] }))
    .filter((x) => x.h);
  return (
    <div className="grid two">
      <Panel title="Realised P&L over time" note="Cumulative, at each priced sell. A buy moves cost, not profit.">
        <LineChart
          points={(p?.series ?? []).map((s) => ({ x: s.ts, y: s.realised_usd }))}
          zeroLine format={(v) => usd(v)}
          note="Fewer than two priced sells, so there is no line to draw yet." />
      </Panel>
      {/* PER TOKEN, and labelled so. `positions.closed` is one book per
          token -- every round trip in a token together -- so a wallet that
          traded one token three times is one entry here, and its span runs
          from the first buy to the last sell. Said on the chart rather than
          passed off as a per-trade distribution. */}
      <Panel title="Outcome by token" note="Each closed token's book, by return (all round trips in a token together).">
        <Histogram buckets={roi}
                   note="No closed token with a known cost, so no outcome to place." />
        {unknownRoi > 0 && (
          <p className="muted small">{unknownRoi} closed token{unknownRoi === 1 ? "" : "s"} with an unknown cost left out — not counted as zero.</p>
        )}
      </Panel>
      <Panel title="Holding span by token" note="First buy to last sell, per closed token.">
        <Histogram buckets={holds}
                   note="No closed token with a known holding span yet." />
        {p?.horizons?.all?.median_hold_seconds != null && (
          <p className="muted small">
            Median hold per completed position (from the ledger): {dur(p.horizons.all.median_hold_seconds)}.
          </p>
        )}
      </Panel>
      <Panel title="Recent vs lifetime" note="Expectancy per completed position, so windows of different lengths compare fairly.">
        <HBars
          rows={windows.map((w) => ({
            label: w.label,
            // A refused window is not measured -- never its lifetime figure.
            value: w.h && (w.h.state === "measured" || w.h.state === "partial")
              ? (w.h.expectancy_usd ?? null) : null,
            hint: w.h && w.h.state !== "measured" && w.h.state !== "partial"
              ? "refused" : w.h?.graded_positions ? `n=${w.h.graded_positions}` : undefined,
          }))}
          format={(v) => usd(v)}
          note="No window has a completed position with a known result yet." />
      </Panel>
    </div>
  );
}
