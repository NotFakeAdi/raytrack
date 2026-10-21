// One alert: why it fired, and what happened next.
//
// Track A of the owner's UX brief (2026-10-14): the page opens on ONE
// summary card -- WHAT happened (the type as a word in its hue), the token,
// the measured figures only (left out when unknown, never a dash wall), WHY
// IT MATTERS in one sentence, WHO bought and where the card was DELIVERED.
// The evidence follows; the alert-time scores and the market snapshot are
// one click away, collapsed.
//
// The scores here are the ALERT-TIME snapshot, read from the same row the
// Telegram card was built from. Recomputing them would score a week-old alert
// against today's market data, and this page -- which looks authoritative --
// would be the one that was wrong.

import { Link, useParams } from "react-router-dom";
import { DeliveryCell, WhatTag, WhoCell, alertWhat, type Delivery } from "../components/EventFeed";
import { signalWord } from "../lib/words";
import { HBars, Meter } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge,
  Body,
  Chain,
  Copy,
  Field,
  NoteTip,
  Panel,
  Signal,
  StaleNote,
  Table,
  WalletLink,
  ago,
  clock,
  explorer,
  num,
  pct,
  short,
  DataState,
  stamp,
  usd,
} from "../lib/ui";
import { EmptyBlock, PartialBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

const HORIZONS = ["5m", "15m", "30m", "1h", "6h", "24h"];

interface Intel {
  signal_score: number | null; signal_band: string | null;
  signal_confidence: string | null;
  buy_significance: number | null; buy_band: string | null;
  wallet_quality: number | null;
  buy_usd: number | null; mcap_usd: number | null; liquidity_usd: number | null;
  volume24h_usd: number | null; wallet_worth_usd: number | null;
  worth_kind: string | null;
  ratio_mcap: number | null; ratio_liquidity: number | null;
  ratio_volume: number | null; ratio_wallet: number | null;
  token_age_sec: number | null; age_basis: string | null;
  first_entry: number | null; graded_positions: number | null;
  win_rate: number | null;
  wallet_scores: Record<string, number | null> | null;
  dormancy_confidence: number | null; dormancy_class: string | null;
  dormancy_verdict: string | null;
  gap_sec: number | null; gap_median_sec: number | null;
  gap_max_sec: number | null; gap_ratio: number | null;
  active_days_90d: number | null; trades_in_gap: number | null;
  reasons: { sign: string; text: string; basis?: string }[] | null;
  inputs_used: string[] | null; inputs_missing: string[] | null;
}

interface Alert {
  id: number; chain: string; token: string; symbol: string | null;
  alert_type: string; triggered_at: number;
  trigger_price: number | null; trigger_mcap: number | null;
  trigger_liquidity: number | null;
  dormant_count: number; freshie_count: number; whale_count: number;
  smart_money_count: number; wallets_involved: number;
  peak_roi_pct: number | null; max_drawdown_pct: number | null;
  wallets: { wallet: string; labels: string[]; buy_usd: number | null;
             worth_usd: number | null; worth_kind: string | null }[];
  performance: { horizon: string; status: string; pct_change: number | null;
                 measured_at: number | null }[];
  neighbours: { id: number; alert_type: string; triggered_at: number;
                peak_roi_pct: number | null }[];
  /** Part 38: evidence-only postmortem. Absent on older API responses. */
  postmortem?: {
    available: boolean; poor_outcome?: boolean; why?: string;
    outcome?: { pct_24h: number | null; peak_roi_pct: number | null;
                horizons_measured: number };
    findings?: { kind: string; evidence: string }[];
    note?: string;
  };
  token_row: { symbol: string | null; name: string | null } | null;
  /** Where the card went (`query_service.alert_delivery`). */
  delivery?: Delivery;
  wallet_scores: Record<string, Record<string, { score: number }>>;
  intel: Intel | null;
  intel_note: string;
}

interface Outcome {
  outcome: {
    market: { by_horizon: Record<string, number | null>;
              peak_sampled_roi: number | null; max_drawdown: number | null;
              basis: string };
    // `added_floor`: buys nobody priced, or swaps a top-up stored no trade
    // for, so `added_usd` is a floor -- the card says "AT LEAST" from the
    // same checkpoint (`followup._floor`). Absent on an older server.
    wallet: { final_state: string | null; basis: string | null;
              added_usd: number | null; added_floor?: boolean;
              sold_usd: number | null;
              realised_usd: number | null; checkpoints: number };
    timeline: { horizon: string; observed_at: number; state: string;
                basis: string | null; added_usd: number | null;
                added_floor?: boolean;
                sold_usd: number | null; market_pct: number | null;
                notified: number }[];
  } | null;
}

/** The judge's labels, in words a reader uses, for the facts sentence. */
const LABEL_WORDS: Record<string, string> = {
  dormant_10d: "asleep 10+ days", dormant_7d: "asleep 7+ days",
  fresh: "newly created", smart_money: "smart money",
};

/** "A whale worth $2.40M, asleep 10+ days, bought $38.0K at a $5.20M
 *  market cap." -- only the parts the alert stored; None with none. */
function factsSentence(lead: Alert["wallets"][number] | undefined,
                       buy: number | null, mcap: number | null): string | null {
  if (!lead && buy == null) return null;
  const labels = lead?.labels ?? [];
  const who = labels.includes("whale") ? "A whale" : "A wallet";
  const worth = lead?.worth_usd != null
    ? ` worth ${lead.worth_kind && lead.worth_kind !== "exact" ? "at least " : ""}${usd(lead.worth_usd)}`
    : "";
  const traits = labels.map((l) => LABEL_WORDS[l]).filter(Boolean);
  const bought = buy != null ? ` bought ${usd(buy)}` : " bought";
  const at = mcap != null ? ` at a ${usd(mcap)} market cap` : "";
  return `${who}${worth}${traits.length ? `, ${traits.join(", ")},` : ""}${bought}${at}.`;
}

/** The longest horizon that has a reading: the alert's outcome so far. */
function measuredOf(a: Alert) {
  return HORIZONS
    .map((h) => (a.performance ?? []).find((p) => p.horizon === h && p.status === "ok" && p.pct_change != null))
    .filter(Boolean)
    .pop();
}

/** One horizon's reading: the move when measured, else the word for why not
 *  -- ONE reader for the chart and the outcome card's horizon chips, so the
 *  two can never word the same missing reading differently. */
function readingOf(a: Alert, h: string): { h: string; v: number | null; word: string } {
  const row = (a.performance ?? []).find((p) => p.horizon === h);
  const ok = row?.status === "ok" && row.pct_change != null;
  return { h, v: ok ? row!.pct_change : null,
           word: row ? statusWord(row.status) : "no reading yet" };
}

/** Why a stored horizon has no move -- ONE word set for the chips, the chart
 *  and the horizon table. 'bad_baseline' (`repo.record_performance`) is a
 *  market that WAS read, measured from nothing because the alert's own cap
 *  could not hold its buy ($Dacity, 2026-10-21): "no baseline", never
 *  "unreadable" -- that would turn a read that worked into a failed one. */
const NO_BASELINE = "no baseline";
const NO_BASELINE_WHY =
  "Not measured: the market cap stored at the alert could not hold the alert's own buy, so no move is measured from it. The readings themselves were taken.";

function statusWord(status: string | null | undefined): string {
  return status === "pending" ? "pending" : status === "bad_baseline" ? NO_BASELINE : "unreadable";
}

/** The alert's baseline was refused: every horizon read after it is
 *  'bad_baseline' (the rule is per alert -- its cap against its buy). */
function baselineRefused(a: Alert): boolean {
  return (a.performance ?? []).some((p) => p.status === "bad_baseline");
}

/** THE HERO (the redesign, 2026-10-15, modelled on the owner's reference
 *  164.png): ONE card that says what happened and what came of it. Left:
 *  the overline, the token as the title with WHAT happened beside it, the
 *  chain and address, WHY IT MATTERS in one sentence, WHO bought and where
 *  the card was DELIVERED, and the two ways out as equal actions. Right:
 *  the result so far -- the token's move at the longest measured horizon,
 *  coloured as a result, its peak under it -- or, unmeasured, said so. */
function AlertSummary({ a, shown }: { a: Alert; shown: string[] }) {
  const i = a.intel;
  const [word, tone] = alertWhat(a.alert_type);
  const ws = [...(a.wallets ?? [])].sort((x, y) => (y.buy_usd ?? -1) - (x.buy_usd ?? -1));
  const lead = ws[0];
  const buy = i?.buy_usd ?? lead?.buy_usd ?? null;
  const measured = measuredOf(a);
  const verdict = a.postmortem?.available ? verdictOf(a.postmortem) : null;
  // A RANGE NEEDS TWO READINGS. The extremes are running values over the
  // sampled horizons (`repo._update_extremes`), so over ONE reading the
  // peak is that reading and the drawdown is 0.0% by construction -- alert
  // #4, 1h pending and 24h in, showed "Max drawdown 0.0%" as a peer of the
  // peak, a measurement nobody made (the feeds review, D4).
  const sampled = (a.performance ?? []).filter((p) => p.status === "ok" && p.pct_change != null).length;
  // One sentence: the scorer's first positive reason, else its first one,
  // else the judge's own facts as stored on the alert -- never the "no
  // snapshot" note, which the evidence below already says.
  const reason = i?.reasons?.find((r) => r.sign === "+") ?? i?.reasons?.[0];
  const facts = factsSentence(lead, buy, a.trigger_mcap);
  const ex = explorer(a.chain, "token", a.token);
  return (
    <>
    <section className="card ad-hero">
      <div className="ad-id">
        <span className="ad-over">Wallet alert · {stamp(a.triggered_at)}</span>
        <h1>
          <span className="ad-sym">{a.symbol ?? short(a.token, 8, 6)}</span>{" "}
          <WhatTag label={word} tone={tone} />
        </h1>
        <div className="addr">
          <Chain chain={a.chain} />
          <code title={a.token}>{short(a.token, 8, 6)}</code>
          <Copy value={a.token} />
        </div>
        <div className="ad-why">
          <span className="ad-over">Why it matters</span>
          <p>
            {reason
              ? <>{reason.text}{reason.basis ? <span className="muted"> ({reason.basis})</span> : null}</>
              : facts ?? <span className="muted">{sentence(a.intel_note)}</span>}
          </p>
        </div>
        <div className="ad-meta">
          <span className="ad-meta-item">
            <span className="ad-over">Who</span>
            {lead
              ? <WhoCell chain={a.chain} wallet={lead.wallet} from={`alert:${a.id}`}
                         more={ws.length > 1 ? <span className="muted small">+{ws.length - 1} more beside</span> : null} />
              : <span className="muted">no wallet on record</span>}
          </span>
          <span className="ad-meta-item">
            <span className="ad-over">Delivery</span>
            <DeliveryCell d={a.delivery} />
          </span>
        </div>
        <div className="ad-actions">
          <Link className="button-link primary" to={`/admin/tokens/${a.chain}/${a.token}`}>Open the token</Link>
          {ex && <a className="button-link" href={ex} target="_blank" rel="noreferrer">Explorer ↗</a>}
        </div>
      </div>
      {/* THE OUTCOME CARD (the redesign: "a clear outcome card"): the
          postmortem's verdict as ONE chip (the same decision as the market
          card's line, `verdictOf`), the LONGEST horizon with a reading as
          the figure, every sampled horizon as a chip (Mission Control's
          status chips, 174.jpg) -- a horizon with no reading says why, never
          0% -- and the sampled extremes as a pair under it. Peak and
          drawdown live here only; the market card no longer repeats them. */}
      <div className={`ad-result${measured ? (measured.pct_change! >= 0 ? " up" : " down") : ""}`}>
        <div className="ad-result-head">
          <span className="ad-over">Outcome</span>
          {verdict && <Badge tone={VERDICT_CHIP[verdict][1]}>{VERDICT_CHIP[verdict][0]}</Badge>}
          {a.postmortem?.available && a.postmortem.note && <NoteTip text={a.postmortem.note} />}
        </div>
        {measured ? (
          <>
            <span className={`ad-result-v ${measured.pct_change! >= 0 ? "ok" : "bad"}`}>{pct(measured.pct_change)}</span>
            <span className="ad-result-sub">
              the token, {measured.horizon} after the alert
              {verdict && verdictBasis(a.postmortem!) ? ` · ${verdictBasis(a.postmortem!)}` : ""}
            </span>
          </>
        ) : baselineRefused(a) ? (
          <>
            <span className="ad-result-v muted">Not measured</span>
            <span className="ad-result-sub">{NO_BASELINE}: the alert's cap could not hold its buy</span>
          </>
        ) : (
          <span className="ad-result-v muted">Not measured yet</span>
        )}
        {shown.length > 0 && (
          <ul className="ad-hz" aria-label="Each sampled horizon">
            {shown.map((h) => {
              const r = readingOf(a, h);
              return (
                <li key={h} className={r.v == null ? "none" : r.v >= 0 ? "up" : "down"}>
                  <span>{h}</span><b>{r.v != null ? pct(r.v) : r.word}</b>
                </li>
              );
            })}
          </ul>
        )}
        {sampled >= 2 && (a.peak_roi_pct != null || a.max_drawdown_pct != null) ? (
          <div className="ad-result-pair">
            {a.peak_roi_pct != null && <div><span>Peak sampled</span><b>{pct(a.peak_roi_pct)}</b></div>}
            {a.max_drawdown_pct != null && <div><span>Max drawdown sampled</span><b>{pct(a.max_drawdown_pct)}</b></div>}
          </div>
        ) : !measured && !baselineRefused(a) ? (
          <span className="ad-result-sub">No peak sampled yet</span>
        ) : null}
      </div>
    </section>
    {/* MEASURED FIGURES ONLY, as the KPI row under the hero: a value the
        record does not hold is left out, never a dash (the concise-page
        rule). */}
    {(buy != null || a.trigger_mcap != null || a.trigger_liquidity != null || i?.signal_score != null) && (
      <SummaryRow label="This alert at a glance" min={150}>
        {buy != null && (
          <SummaryTile label="Buy" value={usd(buy)}
                       basis={lead?.worth_usd != null
                         ? `by a wallet worth ${lead.worth_kind && lead.worth_kind !== "exact" ? "at least " : ""}${usd(lead.worth_usd)}`
                         : undefined} />
        )}
        {a.trigger_mcap != null && (
          <SummaryTile label="Market cap at the alert" value={usd(a.trigger_mcap)}
                       basis={buy != null && a.trigger_mcap > 0
                         ? `the buy was ${ratio(buy / a.trigger_mcap)} of it` : undefined} />
        )}
        {a.trigger_liquidity != null && (
          <SummaryTile label="Liquidity at the alert" value={usd(a.trigger_liquidity)} />
        )}
        {i?.signal_score != null && (
          <SummaryTile label="Signal" value={i.signal_score.toFixed(0)}
                       basis={i.signal_band ?? undefined} />
        )}
      </SummaryRow>
    )}
    </>
  );
}

/** THE CHART on the outcome card: the token's move at each horizon shown,
 *  a bar from the alert's price (the zero line) up or down, its value at
 *  its end; a horizon with no reading is a word on the zero line ("pending",
 *  "unreadable"), never a bar of nought. Nothing measured: no chart, the
 *  verdict line above says so. */
function MoveChart({ points }: { points: { h: string; v: number | null; word: string }[] }) {
  const vals = points.map((p) => p.v).filter((v): v is number => v != null);
  if (!vals.length) return null;
  const hi = Math.max(0, ...vals);
  const lo = Math.min(0, ...vals);
  const span = hi - lo || 1;
  const zero = (hi / span) * 100;
  const said = points.map((p) => `${p.h} ${p.v != null ? pct(p.v) : p.word}`).join(", ");
  return (
    <div className="mv-chart" role="img" aria-label={`The token's move after the alert: ${said}`}>
      <div className="mv-plot">
        <span className="mv-zero" style={{ top: `${zero}%` }}><em>at the alert</em></span>
        {points.map((p) => (
          <div className="mv-col" key={p.h}>
            {p.v != null ? (
              <span className={`mv-bar ${p.v >= 0 ? "up" : "down"}`}
                    style={{ top: `${p.v >= 0 ? zero - (p.v / span) * 100 : zero}%`,
                             height: `${Math.max(0.6, (Math.abs(p.v) / span) * 100)}%` }}>
                <b className="mv-val">{pct(p.v)}</b>
              </span>
            ) : (
              <span className="mv-none" style={{ top: `${zero}%` }}>{p.word}</span>
            )}
          </div>
        ))}
      </div>
      <div className="mv-axis">{points.map((p) => <span key={p.h}>{p.h}</span>)}</div>
    </div>
  );
}

/** A server note as a sentence: capitalised, one full stop. */
function sentence(s: string | null | undefined): string {
  const t = (s ?? "").trim().replace(/\.+$/, "");
  return t ? `${t.charAt(0).toUpperCase()}${t.slice(1)}.` : "";
}

/** "1 horizon" / "2 horizons". */
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** A postmortem finding's kind (`signal_review.postmortem`), in words. */
const FINDING_WORDS: Record<string, string> = {
  "insufficient data": "Too few readings to explain it",
  "provider error": "Price reads failed",
  "liquidity collapse": "Liquidity collapsed",
  "no follow-through": "No follow-through",
  "wallet exit": "The buyer sold",
};

/** The postmortem's verdict, decided ONCE: the outcome card's chip and the
 *  market card's line both read it (two places deciding one fact drift).
 *  No horizon measured, a poor outcome, not judged until the 24h reading is
 *  in, else not poor. */
type Verdict = "none" | "poor" | "early" | "fine";
function verdictOf(pm: NonNullable<Alert["postmortem"]>): Verdict {
  const o = pm.outcome;
  if (!(o?.horizons_measured ?? 0)) return "none";
  if (pm.poor_outcome) return "poor";
  // "Not poor" needs the reading that could have made it poor: the 24h
  // move (`signal_review.POOR_24H`). With only an early horizon in, a peak
  // above the bar does not clear an alert that may still fall -- "not a
  // poor outcome" over one measured horizon was the D14 verdict again.
  if (o?.pct_24h == null) return "early";
  return "fine";
}

/** The verdict as the outcome card's chip: green and red are results. */
const VERDICT_CHIP: Record<Verdict, [string, "ok" | "bad" | "muted"]> = {
  none: ["Not judged yet", "muted"], early: ["Not judged yet", "muted"],
  poor: ["Poor outcome", "bad"], fine: ["Not a poor outcome", "ok"],
};

/** What the verdict rests on, beside the outcome card's figure (D14: never
 *  a verdict over "insufficient data"). The figures themselves are the
 *  card's -- the figure, a chip per horizon -- so this says only the BASIS:
 *  the market card's first line repeated them right under the card ("Not a
 *  poor outcome: +160.0% at 24h, peak +160.0% (1 measured horizon)"; the
 *  feeds review, D4). */
function verdictBasis(pm: NonNullable<Alert["postmortem"]>): string | null {
  const n = pm.outcome?.horizons_measured ?? 0;
  const v = verdictOf(pm);
  if (v === "none") return null;
  if (v === "early") return `not judged until the 24h reading is in (${plural(n, "measured horizon")})`;
  return `judged on ${plural(n, "measured horizon")}`;
}

function ratio(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  const p = v * 100;
  if (p >= 10) return `${p.toFixed(0)}%`;
  if (p >= 1) return `${p.toFixed(1)}%`;
  if (p >= 0.01) return `${p.toFixed(2)}%`;
  return `${p.toFixed(4)}%`;
}

export default function AlertDetail() {
  const { id } = useParams();
  const live = useLive<{ ok: boolean; alert: Alert;
                         /** The read answered: no alert has this id. */
                         not_found?: boolean;
                         /** Which of the six are actually sampled. */
                         scheduled_horizons?: string[] }>(`/alerts/${id}`, {
    interval: REFRESH.fixed,
  });
  const out = useLive<Outcome>(`/alerts/${id}/outcome`, { interval: REFRESH.slow });
  // A read that ANSWERED "no such alert" is a finding, not a failure: the
  // server says so with `not_found`. `Body` draws every `ok: false` as
  // "Could not read the alert" with a Retry that can never succeed, and the
  // empty block that was inside it (on `!d.alert`) could never be reached
  // -- an ok answer always has its alert (the adopt review, 2026-10-15,
  // /admin/alerts/99999).
  const gone = live.data?.ok === false && live.data.not_found === true;

  return (
    <>
    {/* The outcome re-reads every few minutes and the page has no
        freshness strip, so a failed re-read left the wallet's follow-up
        looking current. Said only when it happens. */}
    <StaleNote reads={[
      { what: "the alert", ...live },
      { what: "the wallet outcome", ...out },
    ]} />
    {gone ? (
      // The shared empty block (the 2026-10-14 UX brief): what was looked
      // for, why nothing is there, and the way back.
      <EmptyBlock title="No such alert."
                  checked={`the stored wallet alerts, for alert #${id}`}
                  why="Nothing is stored under this id; the link may be wrong."
                  action={<Link className="button-link tiny" to="/admin/alerts">Wallet alerts</Link>}
                  at={live.updatedAt} />
    ) : (
    <Body live={live} what="the alert">
      {(d) => {
        const a = d.alert;
        const scheduled = d.scheduled_horizons;
        const i = a.intel;
        // ONLY THE HORIZONS THAT ARE SAMPLED (D5). Two of the six are
        // scheduled -- a budget cut made when every alert cost six passive
        // market reads -- and four rows of "NOT MEASURED / not scheduled" on
        // every alert were controls' worth of nothing. A horizon with a
        // stored row (an older alert, a tracking read) is listed whatever
        // the schedule; the note names the schedule, which the server sends
        // because it is a budget decision a copy here would miss.
        const shown = HORIZONS.filter((h) => !scheduled || scheduled.includes(h)
          || (a.performance ?? []).some((p) => p.horizon === h));
        const rowOf = (h: string) => (a.performance ?? []).find((p) => p.horizon === h);
        const measured = measuredOf(a);
        return (
          <>
            <AlertSummary a={a} shown={shown} />

            {/* No snapshot: the server's reason is a DIAGNOSTIC, so it is
                in the collapsed technical details below, not a raw
                lower-case sentence across the page between the summary
                and the wallets (the 2026-10-15 visual QA, D13). */}

            {/* MAIN + SIDE (the redesign, 2026-10-15): the outcome -- the
                market's, with its chart, then the buyer's -- and the
                evidence in the main column; who was on the alert and the
                token's other alerts beside it. */}
            <div className="page-grid with-side">
              <div>
                {/* THE MARKET CARD: the chart, then each horizon's reading,
                    then the postmortem's findings. The verdict, its basis and
                    the postmortem's note are the outcome card's, at the top
                    of the page -- said once (the feeds review, D4: this
                    card's first line repeated the outcome card's figures). */}
                <Panel title="Market outcome"
                       note={scheduled
                         ? `Extremes at the sampled horizons, not continuous highs. Only ${scheduled.join(" and ")} are sampled.`
                         : "Extremes of the sampled horizons, not continuous highs."}>
                  {!measured && (
                    <p className="pm-verdict">
                      {baselineRefused(a) ? NO_BASELINE_WHY : "Not measured yet: no horizon has a reading."}
                    </p>
                  )}
                  <MoveChart points={shown.map((h) => readingOf(a, h))} />
                  <Table
                    dense
                    head={["Horizon", "Move", "Measured"]}
                    rows={HORIZONS
                      .filter((h) => !scheduled || scheduled.includes(h)
                        || (a.performance ?? []).some((p) => p.horizon === h))
                      .map((h) => {
                      const row = rowOf(h);
                      const ok = row?.status === "ok" && row.pct_change != null;
                      return [
                        h,
                        ok ? (
                          <span className={row!.pct_change! >= 0 ? "ok" : "bad"}>
                            {pct(row!.pct_change)}
                          </span>
                        ) : (
                          <span className="muted">
                            {row ? statusWord(row.status) : "—"}
                          </span>
                        ),
                        row?.measured_at ? clock(row.measured_at) : "—",
                      ];
                    })}
                  />
                  {/* Peak and drawdown are the outcome card's pair, at the
                      top of the page: said once. Each postmortem finding,
                      in words (D14). */}
                  {a.postmortem?.available && a.postmortem.findings?.length ? (
                    <ul className="plain ad-findings">
                      {a.postmortem.findings.map((f) => (
                        <li key={f.kind}><b>{FINDING_WORDS[f.kind] ?? sentence(f.kind).replace(/\.$/, "")}</b>: {f.evidence}</li>
                      ))}
                    </ul>
                  ) : null}
                </Panel>

                {/* Market and wallet outcome, deliberately apart: what the
                    buyer did is not what the chart did. Stacked, each at its
                    own height (D12: the wallet outcome wrapped alone into a
                    half-width column under a stretched postmortem). */}
                <Panel title="Wallet outcome"
                       note="What the buyer did, which is not what the chart did.">
                  <Body live={out} what="the wallet outcome" empty="No follow-up recorded yet."
                        checked="what the buyer did after the alert">
                    {(o) => {
                      const w = o.outcome?.wallet;
                      // FOUR DASHES SAID NOTHING (D12): not measured yet, no
                      // entry record, or unreadable were all "—". A follow-up
                      // checkpoint is taken after each measured horizon; with
                      // none taken, or none that measured anything, the panel
                      // says so instead of drawing the empty fields.
                      const measured = !!w && (w.final_state != null || w.added_usd != null
                        || w.sold_usd != null || w.realised_usd != null);
                      if (!o.outcome || !w || !w.checkpoints)
                        return (
                          <EmptyBlock title="Not measured yet."
                                      checked="the follow-up checkpoints on the buyer's wallet after this alert"
                                      why="A checkpoint looks at what the buyer did once a horizon is measured; none has been recorded for this alert yet. Not a finding about the buyer."
                                      at={out.updatedAt} />
                        );
                      if (!measured)
                        return (
                          <EmptyBlock title="The buyer's moves could not be read."
                                      checked={`${plural(w.checkpoints, "follow-up checkpoint")} on the buyer's wallet`}
                                      why={w.basis ? sentence(w.basis) : "The checkpoints ran but recorded no state, size or sale. Unknown, not zero."}
                                      at={out.updatedAt} />
                        );
                      return (
                        <>
                          <div className="ad-minis four">
                            <div><span>Final state</span><b>{w.final_state ?? "—"}</b></div>
                            {/* A floor says so, as the card's "AT LEAST" does:
                                the two read one checkpoint and printed "Added
                                $X" here beside "AT LEAST $X" there. */}
                            <div><span>Added</span><b>{w.added_floor && w.added_usd != null ? `at least ${usd(w.added_usd)}` : usd(w.added_usd)}</b></div>
                            <div><span>Sold</span><b>{usd(w.sold_usd)}</b></div>
                            <div><span>Realised</span><b>{usd(w.realised_usd)}</b></div>
                          </div>
                          {w.basis && w.final_state === "unknown" && (
                            <p className="muted small">{sentence(w.basis)}</p>
                          )}
                          <ul className="timeline" style={{ marginTop: 10 }}>
                            {o.outcome.timeline.map((t) => (
                              <li key={t.horizon} className={t.state}>
                                <span className="t-when">{t.horizon}</span>
                                <span>{t.state}</span>
                                {t.added_usd ? <span className="ok">{t.added_floor ? "at least " : ""}+{usd(t.added_usd)}</span> : null}
                                {t.sold_usd ? <span className="bad">−{usd(t.sold_usd)}</span> : null}
                                <span className="muted">
                                  {t.market_pct != null ? `token ${pct(t.market_pct)}` : ""}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </>
                      );
                    }}
                  </Body>
                </Panel>

                {/* Only with a snapshot: without one these were two empty
                    panels under the note above that already says why. */}
                {i && (
                  <div className="grid two">
                    <Panel title="Why it fired"
                           note="The judge's decision, then the arithmetic on top of it.">
                      {i?.reasons?.length ? (
                        <ul className="timeline">
                          {i.reasons.map((r, n) => (
                            <li key={n}>
                              <span className={r.sign === "+" ? "ok" : r.sign === "−" ? "bad" : "muted"}>
                                {r.sign}
                              </span>
                              <span>{r.text}</span>
                              {r.basis && <em className="muted small">({r.basis})</em>}
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <EmptyBlock title="No stored reasoning for this alert."
                                    checked="the scorer's snapshot, taken when it fired" />
                      )}
                      {/* A score built on part of its inputs says which part
                          (the shared partial block, the 2026-10-14 UX brief).
                          `inputs_missing` are dimensions that could NOT BE
                          READ when it fired (intel/significance.py drops
                          them, never scores them zero): FAILED in the block's
                          words, not Missing, which says never collected (the
                          adopt review, 2026-10-15). */}
                      {i?.inputs_missing?.length ? (
                        <PartialBlock title="Scored without part of its inputs"
                                      read={i.inputs_used?.length ? i.inputs_used : undefined}
                                      failed={i.inputs_missing}
                                      note="Those could not be read at the time; the reasons above are over the rest." />
                      ) : null}
                    </Panel>

                    <Panel title="Buy significance"
                           note="How large the buy was relative to everything it could be measured against.">
                      <HBars
                        rows={[
                          { label: "of market cap", value: i?.ratio_mcap != null ? i.ratio_mcap * 100 : null },
                          { label: "of liquidity", value: i?.ratio_liquidity != null ? i.ratio_liquidity * 100 : null },
                          { label: "of 24h volume", value: i?.ratio_volume != null ? i.ratio_volume * 100 : null },
                          { label: "of the wallet", value: i?.ratio_wallet != null ? i.ratio_wallet * 100 : null },
                        ]}
                        format={(v) => `${v < 0.01 ? v.toFixed(4) : v.toFixed(2)}%`}
                        note="Nothing about this buy could be measured against the token."
                      />
                      <div style={{ marginTop: 10 }}>
                        <Field label="First entry"
                               value={i?.first_entry == null
                                 ? <DataState state="not_measured" />
                                 : i.first_entry ? "yes" : "no — a top-up"} />
                        <Field label="Wallet worth"
                               value={`${usd(i?.wallet_worth_usd ?? null)}${
                                 i?.worth_kind && i.worth_kind !== "exact"
                                   ? ` (${i.worth_kind})` : ""}`} />
                        <Field label="Token age at alert"
                               value={i?.token_age_sec != null
                                 ? `${Math.round(i.token_age_sec / 60)}m` : "—"} />
                        {i?.age_basis && (
                          <Field label="Age basis"
                                 value={<em className="muted small">{i.age_basis}</em>} />
                        )}
                      </div>
                    </Panel>
                  </div>
                )}

                {i?.dormancy_confidence != null && (
                  <Panel
                    title="Was the wallet actually asleep?"
                    note="The current gap against this wallet's OWN history. A fixed threshold cannot tell a wallet that stopped from one that is slow."
                  >
                    <div className="grid three">
                      <div>
                        <Field label="Verdict"
                               value={<b>{(i.dormancy_class ?? "").replace(/_/g, " ")}</b>} />
                        <Field label="Confidence"
                               value={`${i.dormancy_confidence.toFixed(0)}/100 · ${i.dormancy_verdict ?? ""}`} />
                        <Field label="Trades during the gap"
                               value={i.trades_in_gap == null
                                 ? <em className="muted">not checked</em>
                                 : i.trades_in_gap === 0 ? "none — it was asleep"
                                   : <span className="bad">{i.trades_in_gap} — it kept trading</span>} />
                      </div>
                      <div>
                        <Field label="This gap"
                               value={i.gap_sec != null ? `${Math.round(i.gap_sec / 86400)}d` : "—"} />
                        <Field label="Its typical gap"
                               value={i.gap_median_sec != null ? `${Math.round(i.gap_median_sec / 86400)}d` : "—"} />
                        <Field label="Its longest ever"
                               value={i.gap_max_sec != null ? `${Math.round(i.gap_max_sec / 86400)}d` : "—"} />
                      </div>
                      <div>
                        <Field label="Ratio to normal"
                               value={i.gap_ratio != null ? `${i.gap_ratio.toFixed(1)}x` : "—"} />
                        <Field label="Active days in 90"
                               value={num(i.active_days_90d)} />
                      </div>
                    </div>
                  </Panel>
                )}
              </div>

              <aside>
                {/* ONE TILE PER WALLET in the side column (the redesign,
                    2026-10-15): who, its labels under the name in words, and
                    on the right what it bought and what it is worth, how
                    the worth was read under it. The three-column table
                    scrolled sideways at this width -- "1 more column", the
                    worth a swipe away, which is D25 again. */}
                <Panel title="Wallets on this alert">
                  {(a.wallets ?? []).length ? (
                    <ul className="ad-wallets">
                      {(a.wallets ?? []).map((w) => (
                        <li key={w.wallet}>
                          {/* The name on its OWN row: beside the figures, in
                              a ~300px column, the short address broke away
                              from the nickname onto a line of its own. */}
                          <span className="ad-wal">
                            <WalletLink chain={a.chain} address={w.wallet}
                                        from={`alert:${a.id}`} />
                          </span>
                          {/* Words, not the judges' identifiers ("dormant_10d"; D4). */}
                          {(w.labels ?? []).length ? (
                            <span className="ad-wal-tags">
                              {(w.labels ?? []).map((l) => (
                                <Badge key={l} tone="info" title={l}>{signalWord(l)}</Badge>
                              ))}
                            </span>
                          ) : <span />}
                          <span className="ad-worth">
                            <span className="ad-bought"><em>Bought</em> {usd(w.buy_usd)}</span>
                            <span><em>Worth</em> {usd(w.worth_usd)}</span>
                            {w.worth_kind && (
                              <span className="ad-basis" title="How the worth was read">{w.worth_kind}</span>
                            )}
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="empty">No wallet is stored on this alert.</p>
                  )}
                </Panel>

                {/* The token's other alerts as a short list of cards: the
                    type, when, how many wallets and the peak -- each a way
                    to that alert. */}
                <Panel title="Other alerts on this token">
                  {(a.neighbours ?? []).length ? (
                    <ul className="ad-near">
                      {(a.neighbours ?? []).map((n) => (
                        <li key={n.id}>
                          <Link to={`/admin/alerts/${n.id}`} title={stamp(n.triggered_at)}>
                            <Signal kind={n.alert_type} />
                            <span className="ad-near-when">{ago(n.triggered_at)} ago</span>
                          </Link>
                          <span className="ad-near-fig">
                            {num((n as unknown as { wallets_involved: number }).wallets_involved)} wallet{(n as unknown as { wallets_involved: number }).wallets_involved === 1 ? "" : "s"}
                            {" · "}
                            {n.peak_roi_pct != null ? `peak ${pct(n.peak_roi_pct)}`
                              : <span className="muted">peak pending</span>}
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="empty">This is the only alert on this token.</p>
                  )}
                </Panel>
              </aside>
            </div>

            {/* Technical detail, collapsed (Track A: raw detail only when
                needed). The scores stay apart, never one number. */}
            <details className="run-more">
              <summary>Scores and the market at the alert</summary>
            {/* THE REASON COMES FROM THE SERVER, because it depends on
                the alert's KIND. This asserted one reason for every
                absent snapshot -- "fired before the scoring layer
                shipped, or could not be written" -- and `alert_intel`
                has one writer, the watch path. A deployment or engine
                alert has never had a snapshot and never will, so the
                sentence sent an operator looking for a fault that does
                not exist. Here, beside the scores it explains (D13). */}
            {!i && <p className="muted small">{sentence(a.intel_note)}</p>}
            {/* The three scores, never collapsed into one. The shared
                tiles (the 2026-10-14 UX brief): the figure, then ONE basis
                line, balanced without a hole. */}
            <SummaryRow label="Scores at the alert">
              <SummaryTile
                label="Signal score"
                value={i?.signal_score != null ? i.signal_score.toFixed(0) : "—"}
                basis={i?.signal_band ?? "not scored — see below"}
                tone={
                  i?.signal_score == null ? "muted"
                    : i.signal_score >= 70 ? "ok"
                      : i.signal_score >= 55 ? undefined : "warn"
                }
              />
              <SummaryTile label="Buy significance"
                    value={i?.buy_significance != null
                      ? i.buy_significance.toFixed(0) : "—"}
                    basis={i?.buy_band ?? undefined} />
              {/* NAMED FOR WHEN IT WAS TAKEN. The wallet page has a
                  "Wallet Quality" too and it is the LIVE score; this is
                  the snapshot the scorer held when the alert fired. Both
                  are right and they are different numbers, so one label
                  on both was a page contradicting the page it links to --
                  which `dashboard.md` records as worse than omitting the
                  number. */}
              <SummaryTile label="Wallet quality then"
                    value={i?.wallet_quality != null
                      ? i.wallet_quality.toFixed(0) : "—"}
                    basis={i?.wallet_quality == null
                      ? "not enough history to judge when it fired"
                      : "as the scorer had it at the moment of the alert — "
                        + "the wallet's page shows what it is now"} />
              <SummaryTile
                label="Dormancy"
                value={i?.dormancy_confidence != null
                  ? i.dormancy_confidence.toFixed(0) : "—"}
                // "Not a dormant alert" only when it is not one: a dormant
                // buy with no stored check said it was not (seen 2026-10-14).
                basis={i?.dormancy_verdict ?? (a.dormant_count > 0
                  ? "dormancy not checked at the alert" : "not a dormant alert")}
                tone={
                  i?.dormancy_confidence == null ? "muted"
                    : i.dormancy_confidence >= 70 ? "ok"
                      : i.dormancy_confidence >= 40 ? "warn" : "bad"
                }
              />
              <SummaryTile label="Confidence"
                    value={i?.signal_confidence ?? "—"} />
              <SummaryTile label="Buy" value={usd(i?.buy_usd ?? null)} />
              <SummaryTile label="D / F / W"
                    value={`${a.dormant_count}/${a.freshie_count}/${a.whale_count}`}
                    basis={`${a.wallets_involved} wallets`}
                    term="Dormant / fresh / whale wallets on this alert." />
            </SummaryRow>

            <div className="grid two">
              <Panel title="Trigger snapshot"
                     note="What the market looked like at the moment of the alert.">
                <Field label="Market cap" value={usd(a.trigger_mcap)} />
                <Field label="Liquidity" value={usd(a.trigger_liquidity)} />
                <Field label="Price" value={a.trigger_price != null
                  ? `$${a.trigger_price.toPrecision(3)}` : "—"} />
                <Field label="24h volume" value={usd(i?.volume24h_usd ?? null)} />
                <Field label="Buy / market cap" value={ratio(i?.ratio_mcap)} />
                <Field label="Buy / liquidity" value={ratio(i?.ratio_liquidity)} />
              </Panel>

              <Panel title="Wallet scores at alert time"
                     note="A missing score means there was not enough history to judge — not a score of zero.">
                {i?.wallet_scores && Object.keys(i.wallet_scores).length ? (
                  Object.entries(i.wallet_scores).map(([k, v]) => (
                    <Meter key={k} label={k.replace(/_/g, " ")} value={v} />
                  ))
                ) : (
                  <EmptyBlock title="No wallet score was stored."
                              why="The wallet had no computed profile when this alert fired — not a score of zero." />
                )}
                {i?.win_rate != null && (
                  <Field label="Win rate"
                         value={`${i.win_rate.toFixed(0)}% over ${num(i.graded_positions)} closed`} />
                )}
              </Panel>
            </div>

            </details>
          </>
        );
      }}
    </Body>
    )}
    </>
  );
}
