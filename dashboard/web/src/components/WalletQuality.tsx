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
import type { LifeRecord, WindowRecord } from "./WalletSetTable";
import { evidenceWords } from "../lib/words";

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

/** A DO NOT FOLLOW the record decided (a bad record, not a trader) -- never
 *  the thin-data "not yet". The ONE reading the summary card's chip and its
 *  "Why it matters" sentence both take (the UX review, 2026-10-14: a 0%,
 *  -$4.8K wallet's card read a grey "unproven" while its follow verdict
 *  said do not follow, several screens down on a phone). */
export function refusesFollow(f: { state?: string | null; basis?: string | null } | null | undefined): boolean {
  return f?.state === "DO_NOT_FOLLOW" && f.basis !== "insufficient_evidence";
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
export function VerdictChip({ label, state, tone, why, missing, next, empty, text }: {
  label: string;
  state: string | null | undefined;
  tone?: Tone;
  why?: string[];
  missing?: string[];
  next?: string | null;
  /** What to say when there is no verdict at all -- the reason, not a dash. */
  empty?: string;
  /** The words to print when they are not the state's own (the thin-data
   *  DO NOT FOLLOW reads "not yet": `followWord`). */
  text?: string;
}) {
  const float = useFloat();
  if (!state) return <DataState state="not_measured" note={empty} />;
  const shown = text || word(state);
  const has = !!(why?.length || missing?.length);
  const chip = <Badge tone={tone ?? "muted"}>{shown}</Badge>;
  if (!has) return chip;
  return (
    <span className="verdict-chip" tabIndex={0} aria-label={`${label}: ${shown}`}
          onMouseEnter={float.open} onMouseLeave={float.close}
          onFocus={float.open} onBlur={float.close}>
      {chip}
      {float.at && <span className="float-card" role="tooltip" ref={float.card} style={float.at}>
        <span className="hc-line"><b>{label}: {shown}</b></span>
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

/** One verdict as a row the reader can open: state, why, and why not.
 *  A verdict never reached and never explained -- no state, no value, no
 *  reason, nothing still needed -- is LEFT OUT: Full analysis drew a NOT
 *  MEASURED row for each, the "wall of UNKNOWN" the concise page removed
 *  everywhere else (the review). A row with a reason or a "still needed"
 *  list stays, because that says something. */
function Axis({ label, state, tone, why, missing, next, children }: {
  label: string; state: string | null | undefined; tone?: Tone;
  why?: string[]; missing?: string[]; next?: string | null;
  children?: React.ReactNode;
}) {
  if (!state && children == null && !why?.length && !missing?.length) return null;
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
        {/* The summary card's word for the rung (`evidenceWords`): how
            MUCH record, never a quality word beside Trader quality's. */}
        <Axis label="Evidence" state={q.evidence_state}
              tone={QUALITY_TONES.evidence[q.evidence_state]}
              why={q.evidence?.why} missing={q.evidence?.why_not} next={q.evidence?.next}>
          <Badge tone={QUALITY_TONES.evidence[q.evidence_state] ?? "muted"}
                 title={`evidence rung: ${word(q.evidence_state)}`}>{evidenceWords(q.evidence_state)}</Badge>
        </Axis>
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
        {/* "none" is drawn only beside a reason: with no concern, no
            characteristic and nothing said about either, the row goes. */}
        {(!!q.concerns?.length || !!q.concern_detail?.length) && (
          <Axis label="Concerns" state={null}
                why={(q.concern_detail ?? []).map((c) => `${word(c.code)}: ${c.why}`)}>
            <ConcernChips codes={q.concerns} detail={q.concern_detail} />
          </Axis>
        )}
        {(() => {
          const why = (q.characteristic_detail ?? []).map((c) => `${word(c.label)}: ${c.why}`)
            .concat(q.wealth?.why && !(q.characteristics ?? []).some((c) => c === "WHALE" || c === "RICH")
              ? [`size: ${q.wealth.why}`] : [])
            .concat(q.activity?.note ? [q.activity.note] : []);
          return (!!q.characteristics?.length || !!why.length) && (
            <Axis label="Characteristics" state={null} why={why}>
              <CharacteristicChips labels={q.characteristics} detail={q.characteristic_detail} />
            </Axis>
          );
        })()}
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

// --------------------------------------------------- the page's WHY block --

/** How many of `whyLines` the summary card's "Why it matters" sentence
 *  takes; the Why block lists the ones after them, so no reason is said
 *  twice on one screen. */
export const MATTERS_LINES = 3;

/** "52 closed positions": the SIZE of the record, never a reason it is
 *  good. The summary card's "Completed positions" figure says it; as the
 *  first reason it read "Notable for 8 closed positions" on a 0%-win-rate
 *  wallet, and a promotion's "40 closed positions" sat over a Why block
 *  reading "52 closed positions" (the UX review, 2026-10-14). */
const COUNT_LINE = /^\d[\d,]*\s+closed positions?$/i;

/**
 * The page's reasons, in order: the roster's stored reason first when the
 * wallet is on it, then the engine's checkable evidence. The roster's
 * reason is often the engine's own lines joined with "; " -- seen in the
 * browser as one long bullet repeating the three under it -- so it is split
 * into its clauses and each is said once. ONE list for the summary card's
 * "Why it matters" (the first `MATTERS_LINES`) and the Why block (the rest).
 *
 * A member UNDER THE RULE gets no promotion reasons here: they are what was
 * true when it joined ("positive expectancy +$200/trade" over today's
 * -$354), and listed as reasons they read as today's. The roster chip's
 * hover keeps them. A bare position count is never a reason (`COUNT_LINE`).
 */
export function whyLines(q: Intel["quality"]): string[] {
  const reasons: string[] = [];
  const lapsed = q?.roster?.warnings?.some((w) => w.kind === "lapsed");
  const roster = q?.roster?.good && !lapsed && q.roster.reason ? q.roster.reason.split(/;\s*/) : [];
  for (const r of [...roster, ...(q?.why_notable ?? [])]) {
    const line = r.trim();
    if (line && !COUNT_LINE.test(line) && !reasons.includes(line)) reasons.push(line);
  }
  return reasons;
}

/** The concern a "code: detail" reason names (the follow verdict's and a
 *  lapse's why: "poor: expectancy -$600/position over 8 graded
 *  positions"), and the reason in words: "poor record — expectancy ...". */
const REASON_CODES: Record<string, string> = {
  poor: "POOR", inconsistent: "INCONSISTENT", deteriorating: "DETERIORATING", "one hit": "ONE_HIT",
};
export function reasonWords(line: string): { text: string; code?: string } {
  const m = /^([a-z][a-z ]*):\s*(.+)$/.exec(line.trim());
  if (!m) return { text: line.trim() };
  const code = REASON_CODES[m[1]];
  return code ? { text: `${m[1]} record — ${m[2]}`, code } : { text: `${m[1]} — ${m[2]}` };
}

/** What the summary card already said: how many of `whyLines` its "Why it
 *  matters" took, the concerns it named, and which verdict its ONE chip
 *  is (the follow or the trader-quality word, when it is one of those). */
export type Said = { lines: number; concerns: string[]; verdict?: "follow" | "trader" | null;
                     /** The roster chip's label ("CONSISTENT", "LIFETIME PROVEN"): the
                      *  trader / lifetime chip that would repeat its word is left out. */
                     roster?: string | null };

/** Which of the Why block's quality chips the roster chip's label already
 *  says: "CONSISTENT" is the trader-quality route's word, "LIFETIME X" /
 *  "X DORMANT" / "X · QUIET" the lifetime's (`wallet_roster.judge`). */
function rosterSays(label: string | null | undefined, tq?: string | null, lq?: string | null) {
  const l = (label ?? "").toUpperCase();
  return {
    trader: !!tq && l === tq.toUpperCase(),
    lifetime: !!lq && (l === `LIFETIME ${lq.toUpperCase()}` || l === `${lq.toUpperCase()} DORMANT`
                       || l.startsWith(`${lq.toUpperCase()} ·`)),
  };
}

/**
 * WHY, on the page: the reasons the summary card did not already say (at
 * most four), any concerns, and the four verdicts that decide (follow,
 * trader quality, lifetime vs recent form, characteristics), each opening
 * to its why on hover. The owner, 2026-10-14, of a bullet list, eleven
 * chips and two panels of tiles: "precise info needed, it's raw". Every
 * other verdict, with its full reasoning, is `QualityPanel` in Full
 * analysis. A verdict that was never reached draws no chip here -- never a
 * NOT MEASURED badge.
 *
 * `said` (the UX pass, 2026-10-14): what the summary card already said --
 * its first `said.lines` reasons, the concerns it named, that nothing
 * notable is proven yet, and the verdict its chip is -- so this block
 * starts after them and says no reason, concern or verdict twice (the UX
 * review: a "Concerns: low confidence" sentence sat over a "low
 * confidence" chip; "do not follow" was the card's chip, its sentence AND
 * a chip here).
 */
export function WalletWhy({ q, said = null }: { q: Intel["quality"]; said?: Said | null }) {
  if (!q || !q.evidence_state) {
    return (
      <Panel title="Reasons and verdicts">
        <p className="muted small">
          The quality engine could not read this wallet's ledger on this load — a failed
          read, not a finding.
        </p>
      </Panel>
    );
  }
  // At most four, after the ones the summary card said.
  const from = said?.lines ?? 0;
  const reasons = whyLines(q).slice(from, from + 4);
  const concerns = (q.concerns ?? []).filter((c) => !said?.concerns.includes(c));
  const next = q.why_not?.evidence;
  const lq = q.lifetime_quality?.state;
  const form = q.recent_form?.state;
  // What the summary card's roster chip already says, left out here: one
  // word, said once (the wallet-pages QA, M4: "good · consistent" over
  // "Trader consistent").
  const chip = rosterSays(said?.roster, q.trader_quality, lq);
  // The side column's card (the redesign override, 2026-10-15) is "Why it
  // qualified" only for a member that still meets the rule: a lapsed,
  // removed or never-judged wallet did not qualify NOW, and the title must
  // not say it did -- its reasons and verdicts are just that.
  const qualified = !!q.roster?.good && !q.roster.warnings?.some((w) => w.kind === "lapsed");
  return (
    <Panel title={qualified ? "Why it qualified" : "Reasons and verdicts"}>
      {reasons.length ? (
        <ul className="q-notable wd-why">
          {reasons.map((r) => <li key={r} title={r}>{r}</li>)}
        </ul>
      ) : said ? null : (
        <p className="muted small">
          Nothing notable is proven yet
          {next?.next ? ` — ${word(next.next)} needs: ${(next.missing ?? []).slice(0, 2).join("; ")}` : ""}.
        </p>
      )}
      {!!concerns.length && (
        <p className="wd-concerns">
          <span className="muted small">{concerns.length < (q.concerns ?? []).length ? "Other concerns" : "Concerns"}</span>{" "}
          <ConcernChips codes={concerns} detail={q.concern_detail} />
        </p>
      )}
      {q.excluded_from_rankings && (
        <p className="gap-note warn">
          <b>Left out of rankings:</b> {q.infrastructure?.why ?? "infrastructure"}. Kept in the store.
        </p>
      )}
      <div className="wd-verdicts">
        {/* "Follow? yes", never "Follow follow" (the QA's M4, an EVM
            wallet's FOLLOW verdict under its own label). */}
        {q.follow?.state && said?.verdict !== "follow" && (
          <span><i>Follow?</i>
            <VerdictChip label="Follow" state={q.follow.state}
                         text={q.follow.state === "FOLLOW" ? "yes" : followWord(q.follow)}
                         tone={followTone(q.follow)} why={q.follow.why} /></span>
        )}
        {q.trader_quality && said?.verdict !== "trader" && !chip.trader && (
          <span><i>Trader</i>
            <VerdictChip label="Trader quality" state={q.trader_quality}
                         tone={QUALITY_TONES.quality[q.trader_quality]}
                         why={q.quality?.why} missing={q.quality?.why_not}
                         next={q.quality?.next} /></span>
        )}
        {/* Section 29: the lifetime ladder beside the current form, so
            "proven, weak quarter" is said rather than averaged. */}
        {lq && !chip.lifetime && (
          <span><i>Lifetime</i>
            <VerdictChip label="Lifetime" state={lq}
                         tone={QUALITY_TONES.quality[lq] ?? "muted"}
                         why={[...(q.lifetime_quality?.why ?? []), ...(q.recent_form?.why ?? [])]}
                         missing={q.lifetime_quality?.why_not}
                         next={q.lifetime_quality?.next} />
            {form && (
              <Badge tone={QUALITY_TONES.form[form] ?? "muted"}>recent form {word(form)}</Badge>
            )}
          </span>
        )}
        {lq && chip.lifetime && form && (
          <span><i>Recent form</i>
            <Badge tone={QUALITY_TONES.form[form] ?? "muted"}
                   title={(q.recent_form?.why ?? []).join("\n") || undefined}>{word(form)}</Badge></span>
        )}
        {/* Labelled, so the category tags read as their own group, not as
            one more verdict pill in another style (the QA's M4). */}
        {!!q.characteristics?.length && (
          <span><i>Traits</i>
            <CharacteristicChips labels={q.characteristics} detail={q.characteristic_detail} /></span>
        )}
      </div>
    </Panel>
  );
}

/** The windows the page shows (the owner's target: 7D / 30D / 90D / 1Y /
 *  Lifetime). Every window the ledger computes stays in `RECENCY`, which
 *  Full analysis's Every window table and Recent vs lifetime chart read. */
const WINDOWS: [string, string][] = [
  ["7d", "7D"], ["30d", "30D"], ["90d", "90D"], ["1y", "1Y"], ["all", "Lifetime"],
];

const gapCell = (why?: string | null) => <span className="muted" title={why ?? undefined}>—</span>;

/**
 * A window's win rate and profit factor, by the Good list's ONE rule
 * (`performance.records`, `wallet_overview.records_from` over every page
 * window). The review: this table printed `position_win_rate` however few
 * positions were graded ("30D 100% of 2") beside a strip that refused 30D
 * for the same two lucky round trips -- two sources for one number on one
 * screen. Below the floor the cell is a dash with the record's why. The
 * win-rate floor IS the profit-factor floor (`WIN_RATE_MIN_GRADED` is
 * `CONCERN_MIN_POSITIONS`), so a measured record admits both; the
 * lifetime profit factor is the strip's own (`records.lifetime`).
 */
function windowRatios(p: Intel["performance"] | undefined, k: string, h: HorizonRow) {
  const rec = p?.records?.[k] as WindowRecord | undefined;
  const ok = rec?.state === "measured";
  const winRate = ok && rec!.win_rate != null ? (
    <span title={rec!.why}>
      {rec!.win_rate.toFixed(0)}%{" "}
      <span className="muted small">of {num(rec!.graded ?? 0)}</span>
    </span>
  ) : gapCell(rec?.why || "no win-rate record was built for this window");
  let pf: React.ReactNode;
  if (k === "all") {
    const life = p?.records?.lifetime as LifeRecord | undefined;
    pf = life?.state === "measured" && life.profit_factor != null
      ? life.profit_factor.toFixed(2)
      : gapCell(life?.state === "measured" ? life.profit_factor_note : life?.why);
  } else {
    pf = ok && h.profit_factor != null ? h.profit_factor.toFixed(2)
      : gapCell(ok ? h.profit_factor_note
        : `too few graded positions for a profit factor — ${rec?.why || "no record"}`);
  }
  return { winRate, pf };
}

/**
 * PERFORMANCE, the main column's first card (the redesign override,
 * 2026-10-15: "windows / performance chart" -- 172.jpg's performance card,
 * 176.jpg's one calm chart): the realised P&L line over time, cumulative at
 * each priced sell, over the measured WINDOWS as rows of cards -- closed,
 * win rate, realised and profit factor per window.
 *
 * MEASURED only, both halves. The line is drawn only while the ledger's
 * lifetime row is measured (a truncated book is refused, not charted) and
 * it has two priced sells; a buy moves cost, not profit. A window the
 * ledger refused (it cannot see that far back, or the book is truncated)
 * is LEFT OUT -- never answered from a shorter one and never a row of
 * dashes -- and so is a window in which no position closed. The ratios are
 * `windowRatios`: the strip's own records. With neither half, no card.
 */
export function WalletWindows({ p }: { p: Intel["performance"] | undefined }) {
  const rows = WINDOWS.map(([k, label]) => ({ k, label, h: p?.horizons?.[k] }))
    .filter((x): x is { k: string; label: string; h: HorizonRow } =>
      x.h?.state === "measured" && (x.h.closed_positions ?? 0) > 0);
  const points = p?.horizons?.all?.state === "measured"
    ? (p?.series ?? []).map((s) => ({ x: s.ts, y: s.realised_usd })) : [];
  const line = points.length >= 2;
  if (!rows.length && !line) return null;
  return (
    <Panel title="Performance over time"
           note="Measured only. The line is realised P&L at each priced sell (a buy moves cost, not profit). Realised in a window is over the completed positions closed in it; a win rate or profit factor over too few graded positions is a dash, as on the Good list.">
      {line && (
        <div className="wd-perf-chart">
          <p className="wd-perf-k">Realised P&amp;L over time</p>
          <LineChart points={points} zeroLine area grid height={150} format={(v) => usd(v)} />
        </div>
      )}
      {!!rows.length && (
        <div className="wd-rows">
          {line && <p className="wd-perf-k">By window</p>}
          {/* The window with its closed count beneath (175.jpg's paired
              values): four columns, so the row fits a phone. */}
          <Table
            variant="cards"
            head={["Window", "Win rate", "Realised", "Profit factor"]}
            align={[undefined, "right", "right", "right"]}
            rows={rows.map(({ k, label, h }) => {
              const { winRate, pf } = windowRatios(p, k, h);
              return [
                <span key={k} className="pair"
                      title={`${num(h.graded_positions ?? 0)} with a fully priced result`}>
                  <b>{label}</b>
                  <span>{num(h.closed_positions ?? 0)} closed</span>
                </span>,
                winRate,
                h.realised_positions_usd != null
                  ? <span className={h.realised_positions_usd >= 0 ? "ok" : "bad"}>{usd(h.realised_positions_usd)}</span>
                  : gapCell("no completed position in this window has a fully priced result"),
                pf,
              ];
            })}
          />
        </div>
      )}
    </Panel>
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

/**
 * EVERY WINDOW, in Full analysis: the concise page's Windows table shows
 * five; this is all of them (60D, 180D and Last 100 too), with expectancy
 * and drawdown -- the old Recency table's rows, which the concise page had
 * dropped instead of moving (the review). MEASURED rows with a close only,
 * like Windows; the win rate and profit factor are the same records
 * (`windowRatios`), so no window reads two ways on one page.
 */
export function WalletRecency({ p }: { p: Intel["performance"] | undefined }) {
  const rows = RECENCY.map(([k, label]) => ({ k, label, h: p?.horizons?.[k] }))
    .filter((x): x is { k: string; label: string; h: HorizonRow } =>
      x.h?.state === "measured" && (x.h.closed_positions ?? 0) > 0);
  if (!rows.length) return null;
  return (
    <Panel title="Every window"
           note="Measured windows with a completed position. Last 100 is counted, not dated. A window the ledger cannot cover is left out, never answered from a shorter one.">
      <Table
        dense
        head={["Window", "Graded / closed", "Realised", "Win rate", "Profit factor", "Expectancy", "Drawdown"]}
        align={[undefined, "right", "right", "right", "right", "right", "right"]}
        rows={rows.map(({ k, label, h }) => {
          const { winRate, pf } = windowRatios(p, k, h);
          return [
            <b key={k}>{label}</b>,
            `${num(h.graded_positions ?? 0)} / ${num(h.closed_positions ?? 0)}`,
            h.realised_positions_usd != null
              ? <span className={h.realised_positions_usd >= 0 ? "ok" : "bad"}>{usd(h.realised_positions_usd)}</span>
              : gapCell("no completed position in this window has a fully priced result"),
            winRate,
            pf,
            h.expectancy_usd != null
              ? <span className={h.expectancy_usd >= 0 ? "ok" : "bad"}>{usd(h.expectancy_usd)}</span>
              : gapCell("no graded position in this window"),
            h.max_drawdown_pct_of_capital != null
              ? pctOf(h.max_drawdown_pct_of_capital)
              : gapCell("no drawdown could be measured in this window"),
          ];
        })}
      />
    </Panel>
  );
}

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
 * PERFORMANCE and CONSISTENCY -- the ledger's lifetime figures the quality
 * engine compares, from the SAME horizon table as the figure strip (one
 * computation, so the two cannot disagree). In Full analysis, and MEASURED
 * figures only (owner, 2026-10-14: never a wall of UNKNOWN): a figure the
 * ledger cannot produce is left out, and a wallet with no graded position
 * -- or a truncated book, which the ledger refuses -- draws no block. The
 * per-window table is `WalletWindows`; the confidence is the one line
 * under the figure strip.
 */
export function WalletMetrics({ p, q }: {
  p: Intel["performance"]; q: Intel["quality"];
}) {
  const life: Partial<HorizonRow> = p?.horizons?.all ?? {};
  const graded = life.graded_positions ?? 0;
  if (!graded || life.state !== "measured") return null;
  const thin = graded < 5;
  // Each figure's provenance, from the quality section's one dictionary of
  // methods (services/metric_methods) -- the sentences Top Traders' column
  // hints read, so the two pages describe a profit factor one way.
  const from = (key: string, basis = `lifetime, over ${num(graded)} graded positions`): FigProv => ({
    source: q?.source ?? "RayTrack ledger", at: q?.read_at ?? null,
    method: q?.methods?.[key] ?? null, basis });
  // A figure is drawn only when its value exists; `v` is what decides.
  const fig = (label: string, v: unknown, value: React.ReactNode,
               hint?: React.ReactNode, prov?: FigProv) =>
    v === null || v === undefined ? null
      : <Figure key={label} label={label} value={value} hint={hint} prov={prov} />;
  const best = life.best_position, worst = life.worst_position;
  const perf = [
    fig("PnL", life.total_pnl_usd, <Usd v={life.total_pnl_usd} tone />,
        "realised + unrealised", from("total_pnl_usd", "lifetime, every recorded trade")),
    fig("Realised (positions)", life.realised_positions_usd, <Usd v={life.realised_positions_usd} tone />,
        `${num(graded)} graded${life.graded_cost_usd != null ? ` on ${usd(life.graded_cost_usd)}` : ""}${life.graded_roi_pct != null ? ` · ${pct(life.graded_roi_pct)}` : ""}`,
        from("graded_positions")),
    fig("Win rate", life.position_win_rate, `${life.position_win_rate?.toFixed(0)}%`,
        `${num(life.winning_positions)} won / ${num(life.losing_positions)} lost${life.breakeven_positions ? ` / ${num(life.breakeven_positions)} even` : ""}`,
        from("position_win_rate")),
    // No losing position is a FACT about the record, said in the cell.
    fig("Profit factor", life.profit_factor ?? life.profit_factor_note,
        life.profit_factor != null ? life.profit_factor.toFixed(2)
          : <span className="muted small">{life.profit_factor_note}</span>,
        life.profit_factor != null ? "gross win / gross loss" : undefined, from("profit_factor")),
    fig("Expectancy", life.expectancy_usd, <Usd v={life.expectancy_usd} tone />,
        life.expectancy_pct != null ? `${pct(life.expectancy_pct)} per position` : "per position",
        from("expectancy_usd")),
    fig("Max drawdown", life.max_drawdown_usd,
        <span className="bad">{usd(-Math.abs(life.max_drawdown_usd ?? 0))}</span>,
        life.max_drawdown_pct_of_capital != null ? `${pctOf(life.max_drawdown_pct_of_capital)} of capital` : undefined,
        from("max_drawdown_pct_of_capital")),
    fig("Max gain", life.max_gain_pct, <span className="ok">{pct(life.max_gain_pct)}</span>,
        "best return on one position", from("max_gain_pct")),
    fig("Max loss", life.max_loss_pct, <span className="bad">{pct(life.max_loss_pct)}</span>,
        life.longest_loss_streak ? `longest losing run ${life.longest_loss_streak}` : undefined,
        from("max_loss_pct")),
    // Every other figure the ledger computes, in this same panel (metrics):
    // averages AND medians of the wins and the losses, in dollars and in
    // percent, the mean return, the best and worst single positions.
    fig("Avg / median win", pair(life.avg_win_usd, life.median_win_usd, usd),
        <span className="ok">{pair(life.avg_win_usd, life.median_win_usd, usd)}</span>,
        pair(life.avg_win_pct, life.median_win_pct, pct) ?? "per winning position"),
    fig("Avg / median loss", pair(life.avg_loss_usd, life.median_loss_usd, usd),
        <span className="bad">{pair(life.avg_loss_usd, life.median_loss_usd, usd)}</span>,
        pair(life.avg_loss_pct, life.median_loss_pct, pct) ?? "per losing position"),
    fig("Avg return", life.avg_return_pct, pct(life.avg_return_pct),
        life.median_return_pct != null ? `median ${pct(life.median_return_pct)}` : "per graded position"),
    fig("Best position", best,
        best && <span className={best.usd >= 0 ? "ok" : "bad"}>{usd(best.usd)}</span>,
        best ? `${best.symbol ?? "token"}${best.return_pct != null ? ` · ${pct(best.return_pct)}` : ""}` : undefined),
    fig("Worst position", worst,
        worst && <span className={worst.usd >= 0 ? "ok" : "bad"}>{usd(worst.usd)}</span>,
        worst ? `${worst.symbol ?? "token"}${worst.return_pct != null ? ` · ${pct(worst.return_pct)}` : ""}` : undefined),
    fig("Downside deviation", life.downside_deviation_pct,
        `${life.downside_deviation_pct?.toFixed(1)}%`, "spread of returns below 0 (0 = no graded loss)"),
    fig("Positions", life.closed_positions,
        `${num(life.closed_positions ?? 0)} closed · ${num(life.open_positions ?? 0)} open`,
        `${num(life.buys)} buys · ${num(life.sells)} sells${life.ungraded_positions ? ` · ${num(life.ungraded_positions)} ungraded` : ""}${life.transferred_out_positions ? ` · ${num(life.transferred_out_positions)} sent away, not graded` : ""}`),
  ].filter(Boolean);
  const cons = [
    fig("Profitable tokens", life.profitable_tokens_pct, `${life.profitable_tokens_pct?.toFixed(0)}%`,
        `${num(life.profitable_tokens)} of ${num(life.graded_tokens)} tokens`, from("profitable_tokens_pct")),
    fig("PnL excl. best", life.pnl_excl_best_usd, <Usd v={life.pnl_excl_best_usd} tone />,
        "without its single best position", from("pnl_excl_best_usd")),
    fig("PnL excl. top 3", life.pnl_excl_top3_usd, <Usd v={life.pnl_excl_top3_usd} tone />,
        "without its three best", from("pnl_excl_top3_usd")),
    fig("Best trade share", life.outlier_share_pct, `${life.outlier_share_pct?.toFixed(0)}%`,
        "of realised PnL", from("outlier_share_pct")),
    fig("Median trade", life.median_return_pct, pct(life.median_return_pct),
        life.median_trade_usd != null ? `${usd(life.median_trade_usd)} per sell` : "per position",
        from("median_return_pct")),
    fig("Median hold", life.median_hold_seconds, dur(life.median_hold_seconds), undefined,
        from("median_hold_seconds")),
    fig("Losing tokens", life.losing_tokens_pct, `${life.losing_tokens_pct?.toFixed(0)}%`,
        `${num(life.losing_tokens ?? 0)} of ${num(life.graded_tokens)} tokens, all trades in each summed`),
    fig("Top token share", life.best_token_share_pct, `${life.best_token_share_pct?.toFixed(0)}%`,
        life.best_token ? `${life.best_token.symbol ?? "best token"} · ${usd(life.best_token.usd)}` : "of realised PnL"),
    fig("Realised without best token", life.realised_ex_top1_usd, usd(life.realised_ex_top1_usd),
        "the record with its biggest win taken out"),
    fig("Hold avg · shortest · longest", life.avg_hold_seconds,
        `${dur(life.avg_hold_seconds)} · ${dur(life.min_hold_seconds)} · ${dur(life.max_hold_seconds)}`,
        "completed positions"),
  ].filter(Boolean);
  return (
    <div className="wd-grid">
      <Panel title="Performance" note="Lifetime, over completed positions with a fully known result.">
        <div className="q-figs">{perf}</div>
        {thin && <p className="muted small">{graded} graded positions — too few to conclude from.</p>}
      </Panel>
      {!!cons.length && (
        <Panel title="Consistency" note="Is the record many trades, or one lucky one?">
          <div className="q-figs">{cons}</div>
        </Panel>
      )}
    </div>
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
 * Three charts, each one where a picture says more than the table beside it
 * (spec 49): how outcomes are distributed, how long positions are held, and
 * the recent windows against the lifetime. The realised line over time is
 * the page's Performance card (`WalletWindows`, the redesign override,
 * 2026-10-15) -- drawn once, never here as well.
 * Exact numbers stay in the tables. A chart with nothing to draw is LEFT
 * OUT (owner, 2026-10-14: never a wall of UNKNOWN), and a wallet with no
 * chart at all draws no block.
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
  // A refused window is not measured -- never its lifetime figure -- so it
  // is not a bar at all.
  const windows = RECENCY.map(([k, label]) => ({ k, label, h: p?.horizons?.[k] }))
    .filter((x) => x.h?.state === "measured" && x.h.expectancy_usd != null);
  const total = (b: { n: number }[]) => b.reduce((a, x) => a + x.n, 0);
  const panels = [
    // PER TOKEN, and labelled so. `positions.closed` is one book per token
    // -- every round trip in a token together -- so a wallet that traded
    // one token three times is one entry here.
    total(roi) > 0 && (
      <Panel key="roi" title="Outcome by token" note="Each closed token's book, by return (all round trips in a token together).">
        <Histogram buckets={roi} note="No closed token with a known cost, so no outcome to place." />
        {unknownRoi > 0 && (
          <p className="muted small">{unknownRoi} closed token{unknownRoi === 1 ? "" : "s"} with an unknown cost left out — not counted as zero.</p>
        )}
      </Panel>
    ),
    total(holds) > 0 && (
      <Panel key="hold" title="Holding span by token" note="First buy to last sell, per closed token.">
        <Histogram buckets={holds} note="No closed token with a known holding span yet." />
      </Panel>
    ),
    windows.length > 0 && (
      <Panel key="recent" title="Recent vs lifetime" note="Expectancy per completed position, so windows of different lengths compare fairly.">
        <HBars
          rows={windows.map((w) => ({
            label: w.label, value: w.h!.expectancy_usd ?? null,
            hint: w.h?.graded_positions ? `n=${w.h.graded_positions}` : undefined,
          }))}
          format={(v) => usd(v)}
          note="No window has a completed position with a known result yet." />
      </Panel>
    ),
  ].filter(Boolean);
  if (!panels.length) return null;
  return <div className="wd-grid">{panels}</div>;
}
