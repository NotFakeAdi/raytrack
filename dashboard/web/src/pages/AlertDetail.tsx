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
import { DeliveryCell, WhatTag, WhoCell, type Category, type Delivery, type Tone } from "../components/EventFeed";
import { HBars, Meter } from "../lib/charts";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge,
  Body,
  Chain,
  Copy,
  Field,
  Panel,
  Signal,
  StaleNote,
  Table,
  WalletLink,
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
    wallet: { final_state: string | null; basis: string | null;
              added_usd: number | null; sold_usd: number | null;
              realised_usd: number | null; checkpoints: number };
    timeline: { horizon: string; observed_at: number; state: string;
                basis: string | null; added_usd: number | null;
                sold_usd: number | null; market_pct: number | null;
                notified: number }[];
  } | null;
}

/** WHAT happened, by the judge's type (the same words as Wallet Alerts). */
const TYPE_WORD: Record<string, [string, Category | Tone]> = {
  whale: ["Whale bought", "whale"],
  dormant: ["Dormant wallet woke", "dormant"],
  fresh: ["Fresh wallet bought", "fresh"],
  dormant_whale: ["Dormant whale woke", "dormant"],
  dormant_fresh: ["Dormant fresh wallet", "dormant"],
  smart_money: ["Smart money bought", "smart"],
};

/** The judge's labels, in words a reader uses. */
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

/** The summary card: the conclusion first, every figure measured or left
 *  out. Its outcome is the LONGEST horizon that has a reading, named. */
function AlertSummary({ a }: { a: Alert }) {
  const i = a.intel;
  const [word, tone] = TYPE_WORD[a.alert_type] ?? [a.alert_type.replace(/_/g, " "), "muted"];
  const ws = [...(a.wallets ?? [])].sort((x, y) => (y.buy_usd ?? -1) - (x.buy_usd ?? -1));
  const lead = ws[0];
  const buy = i?.buy_usd ?? lead?.buy_usd ?? null;
  const measured = HORIZONS
    .map((h) => (a.performance ?? []).find((p) => p.horizon === h && p.status === "ok" && p.pct_change != null))
    .filter(Boolean)
    .pop();
  // One sentence: the scorer's first positive reason, else its first one,
  // else the judge's own facts as stored on the alert -- never the "no
  // snapshot" note, which the evidence below already says.
  const reason = i?.reasons?.find((r) => r.sign === "+") ?? i?.reasons?.[0];
  const facts = factsSentence(lead, buy, a.trigger_mcap);
  return (
    <section className="detail-head ad-head">
      <div className="ad-id">
        <span className="ad-over">Wallet alert · {stamp(a.triggered_at)}</span>
        <h1>
          <WhatTag label={word} tone={tone} />{" "}
          <span className="ad-sym">{a.symbol ?? short(a.token, 8, 6)}</span>
        </h1>
        <div className="addr">
          <Chain chain={a.chain} />
          <code title={a.token}>{short(a.token, 8, 6)}</code>
          <Copy value={a.token} />
        </div>
      </div>
      <div className="detail-actions">
        <Link to={`/admin/tokens/${a.chain}/${a.token}`}>
          <button>Token</button>
        </Link>
        {explorer(a.chain, "token", a.token) && (
          <a href={explorer(a.chain, "token", a.token)!}
             target="_blank" rel="noreferrer">
            <button>Explorer</button>
          </a>
        )}
      </div>
      {/* MEASURED FIGURES ONLY: a value the record does not hold is left
          out, never a dash (the concise-page rule). */}
      <div className="ad-figs">
        {buy != null && (
          <div className="ad-fig">
            <span className="stat-label">Buy</span>
            <span className="ad-fig-v">{usd(buy)}</span>
          </div>
        )}
        {a.trigger_mcap != null && (
          <div className="ad-fig">
            <span className="stat-label">Market cap at the alert</span>
            <span className="ad-fig-v">{usd(a.trigger_mcap)}</span>
          </div>
        )}
        {measured && (
          <div className="ad-fig">
            <span className="stat-label">Token after {measured.horizon}</span>
            <span className={`ad-fig-v ${measured.pct_change! >= 0 ? "ok" : "bad"}`}>{pct(measured.pct_change)}</span>
          </div>
        )}
        {a.peak_roi_pct != null && (
          <div className="ad-fig">
            <span className="stat-label">Peak sampled</span>
            <span className="ad-fig-v">{pct(a.peak_roi_pct)}</span>
          </div>
        )}
        {i?.signal_score != null && (
          <div className="ad-fig">
            <span className="stat-label">Signal</span>
            <span className="ad-fig-v">{i.signal_score.toFixed(0)}</span>
            {i.signal_band && <span className="stat-hint">{i.signal_band}</span>}
          </div>
        )}
      </div>
      <div className="ad-why">
        <span className="ad-over">Why it matters</span>
        <p>
          {reason
            ? <>{reason.text}{reason.basis ? <span className="muted"> ({reason.basis})</span> : null}</>
            : facts ?? <span className="muted">{a.intel_note}.</span>}
        </p>
      </div>
      <div className="ad-meta">
        <span className="ad-meta-item">
          <span className="ad-over">Who</span>
          {lead
            ? <WhoCell chain={a.chain} wallet={lead.wallet} from={`alert:${a.id}`}
                       more={ws.length > 1 ? <span className="muted small">+{ws.length - 1} more below</span> : null} />
            : <span className="muted">no wallet on record</span>}
        </span>
        <span className="ad-meta-item">
          <span className="ad-over">Delivery</span>
          <DeliveryCell d={a.delivery} />
        </span>
      </div>
    </section>
  );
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
        return (
          <>
            <AlertSummary a={a} />

            {/* THE REASON COMES FROM THE SERVER, because it depends on
                the alert's KIND. This asserted one reason for every
                absent snapshot -- "fired before the scoring layer
                shipped, or could not be written" -- and `alert_intel`
                has one writer, the watch path. A deployment or engine
                alert has never had a snapshot and never will, so the
                sentence sent an operator looking for a fault that does
                not exist. */}
            {!i && (
              <div className="gap-note">
                {a.intel_note}.
              </div>
            )}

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
                      `inputs_missing` are dimensions that could NOT BE READ
                      when it fired (intel/significance.py drops them, never
                      scores them zero): FAILED in the block's words, not
                      Missing, which says never collected (the adopt review,
                      2026-10-15). */}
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

            <Panel title="Wallets on this alert">
              <Table
                head={["Wallet", "Labels", "Bought", "Worth", "Basis"]}
                rows={(a.wallets ?? []).map((w) => [
                  <WalletLink chain={a.chain} address={w.wallet}
                              from={`alert:${a.id}`} />,
                  (w.labels ?? []).map((l) => (
                    <Badge key={l} tone="info">{l}</Badge>
                  )),
                  usd(w.buy_usd),
                  usd(w.worth_usd),
                  w.worth_kind ?? "—",
                ])}
              />
            </Panel>

            {/* Market and wallet outcome, deliberately apart. */}
            <div className="grid two">
              {/* A HORIZON NOTHING SAMPLES IS NOT AN UNREAD ONE. Only two
                  of the six are scheduled -- a budget cut made when every
                  alert cost six passive market reads -- and the other four
                  printed a bare dash, which means "we have no row" and
                  reads as "we looked and found nothing". Four rows of it,
                  on every alert, for ever. The server says which are
                  scheduled, because the set is a budget decision that can
                  change and a copy here would drift. */}
              <Panel title="Market outcome"
                     note={scheduled
                       ? `Extremes at the sampled horizons. Only ${scheduled.join(" and ")} are scheduled; the rest are listed so the gap is visible, not hidden.`
                       : "Extremes of the six sampled horizons, not continuous highs."}>
                <Table
                  dense
                  head={["Horizon", "Move", "Measured"]}
                  rows={HORIZONS.map((h) => {
                    const row = (a.performance ?? []).find((p) => p.horizon === h);
                    const ok = row?.status === "ok" && row.pct_change != null;
                    const off = !!scheduled && !scheduled.includes(h);
                    return [
                      h,
                      ok ? (
                        <span className={row!.pct_change! >= 0 ? "ok" : "bad"}>
                          {pct(row!.pct_change)}
                        </span>
                      ) : off && !row ? (
                        <DataState state="not_measured"
                                   note="this horizon is not scheduled, so nothing has ever sampled it" />
                      ) : (
                        <span className="muted">
                          {row ? (row.status === "pending" ? "pending" : "unreadable") : "—"}
                        </span>
                      ),
                      row?.measured_at ? clock(row.measured_at)
                        : off ? <span className="muted small">not scheduled</span>
                        : "—",
                    ];
                  })}
                />
                <div style={{ marginTop: 8 }}>
                  <Field label="Peak sampled ROI" value={pct(a.peak_roi_pct)} />
                  <Field label="Max drawdown" value={pct(a.max_drawdown_pct)} />
                </div>
              </Panel>

              {a.postmortem?.available && (
                <Panel title={a.postmortem.poor_outcome ? "Postmortem" : "Postmortem — outcome was not poor"}
                       note={a.postmortem.note}>
                  {a.postmortem.findings?.length ? (
                    <ul className="plain">
                      {a.postmortem.findings.map((f) => (
                        <li key={f.kind}><b>{f.kind}</b> — {f.evidence}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted">
                      {a.postmortem.poor_outcome
                        ? "No finding the stored record supports — nothing is guessed."
                        : "Nothing to explain: the outcome was not poor."}
                    </p>
                  )}
                </Panel>
              )}

              <Panel title="Wallet outcome"
                     note="What the buyer did, which is not what the chart did.">
                <Body live={out} what="the wallet outcome" empty="No follow-up recorded yet."
                      checked="what the buyer did after the alert">
                  {(o) =>
                    o.outcome ? (
                      <>
                        <Field label="Final state"
                               value={o.outcome.wallet.final_state ?? "—"} />
                        <Field label="Added" value={usd(o.outcome.wallet.added_usd)} />
                        <Field label="Sold" value={usd(o.outcome.wallet.sold_usd)} />
                        <Field label="Realised"
                               value={usd(o.outcome.wallet.realised_usd)} />
                        {o.outcome.wallet.basis &&
                          o.outcome.wallet.final_state === "unknown" && (
                            <p className="empty">{o.outcome.wallet.basis}</p>
                          )}
                        <ul className="timeline" style={{ marginTop: 10 }}>
                          {o.outcome.timeline.map((t) => (
                            <li key={t.horizon} className={t.state}>
                              <span className="t-when">{t.horizon}</span>
                              <span>{t.state}</span>
                              {t.added_usd ? <span className="ok">+{usd(t.added_usd)}</span> : null}
                              {t.sold_usd ? <span className="bad">−{usd(t.sold_usd)}</span> : null}
                              <span className="muted">
                                {t.market_pct != null ? `token ${pct(t.market_pct)}` : ""}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </>
                    ) : (
                      <EmptyBlock title="No follow-up recorded yet."
                                  checked="what the buyer did after the alert"
                                  at={out.updatedAt} />
                    )
                  }
                </Body>
              </Panel>
            </div>

            <Panel title="Other alerts on this token">
              <Table
                dense
                head={["When", "Type", "Wallets", "Peak"]}
                rows={(a.neighbours ?? []).map((n) => [
                  <Link to={`/admin/alerts/${n.id}`}>{stamp(n.triggered_at)}</Link>,
                  <Signal kind={n.alert_type} />,
                  num((n as unknown as { wallets_involved: number }).wallets_involved),
                  n.peak_roi_pct != null ? pct(n.peak_roi_pct)
                    : <span className="muted">pending</span>,
                ])}
                empty="This is the only alert on this token."
              />
            </Panel>

            {/* Technical detail, collapsed (Track A: raw detail only when
                needed). The scores stay apart, never one number. */}
            <details className="run-more">
              <summary>Scores and the market at the alert</summary>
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
