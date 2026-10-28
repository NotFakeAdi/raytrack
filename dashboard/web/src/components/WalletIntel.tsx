// The wallet intelligence sections: evidence first, labels last.
//
// Every panel here follows one rule, and it is the rule the whole v33 pass
// exists for: **show the transaction, not the adjective.** "Smart money 77"
// is a summary of evidence; "$1,820 into BATON at a $412k cap, 14 minutes ago,
// signature 5xQ…" is the evidence, and only one of those can be checked.
//
// The second rule is inherited from the rest of the dashboard and matters more
// here than anywhere: a missing number renders as its REASON, never as zero.
// A wallet whose sells RayTrack cannot see does not have a realised P&L of $0
// — it has no realised P&L, and the difference is the difference between a
// ledger and a guess.

import { useEffect, useState } from "react";
import { CountUp } from "./SummaryTile";
import { Link } from "react-router-dom";
import { api } from "../lib/api";
import {
  Badge, DataState, Panel, STATE_WORD, Stat, Table, TokenLink, WalletLink, ago, explorer, num, pct, short, stamp, type State, usd,
} from "../lib/ui";
import { LineChart } from "../lib/charts";
import {
  ACTIVITY_KINDS, HEADLINE_HORIZONS, HORIZONS, stateOf,
  type ActivityRow, type Holding, type HorizonRow,
  type Intel, type OutcomeRow, type TokenRow, type TradeRow,
} from "../lib/walletintel";
import { evidenceWords } from "../lib/words";
import type { LifeRecord, WindowRecord } from "./WalletSetTable";

/** Seconds as something a person reads: "3d 4h", "22m". */
export function dur(s: number | null | undefined): string {
  if (s === null || s === undefined || Number.isNaN(s)) return "—";
  const v = Math.max(0, Math.floor(s));
  if (v < 60) return `${v}s`;
  if (v < 3600) return `${Math.floor(v / 60)}m`;
  if (v < 86400) return `${Math.floor(v / 3600)}h ${Math.floor((v % 3600) / 60)}m`;
  return `${Math.floor(v / 86400)}d ${Math.floor((v % 86400) / 3600)}h`;
}

/**
 * How completely something was measured, in the words the API uses.
 *
 * Deliberately NOT `DataState`: that component answers "how fresh is this
 * reading" (LIVE / STALE / UNAVAILABLE …), and rendering LIVE beside "8
 * trades recorded" reads as a claim about freshness where completeness was
 * meant. A missing VALUE still uses DataState — one vocabulary per question.
 */
export function Measured({ state, why }: { state: string; why?: string }) {
  const s = (state ?? "unknown").toLowerCase();
  const tone = s === "measured" ? "ok"
    : s === "partial" ? "warn"
    : s === "stale" ? "warn"
    : s === "insufficient" ? "warn" : "muted";
  // The shared table, not two cases of it. `STATE_WORD` is where §18's
  // words live and this was re-spelling two of them by hand, which is how
  // a sixth spelling gets added without anybody noticing.
  const word = STATE_WORD[s as State] ?? s;
  return <Badge tone={tone} title={why}>{word}</Badge>;
}

/** A price with its age — never a bare number pretending to be current. */
export function PriceAge({ state, age, source }: {
  state: string; age?: number | null; source?: string | null;
}) {
  const s = stateOf(state);
  if (s === "live") {
    return <span className="muted small" title={source ?? undefined}>
      {age == null || age < 30 ? "just read" : `read ${dur(age)} ago`}
    </span>;
  }
  return <DataState state={s} note={
    s === "stale"
      ? `The last stored reading is ${age != null ? dur(age) : "old"} old. Shown with its age rather than as a current price.`
      : "No stored price for this token, so it cannot be valued. This is not a value of zero."
  } />;
}

/** A compact figure: small label, one value (Discovery's figure strip). */
export function Kpi({ label, value, hint, tone }: {
  label: string; value: React.ReactNode; hint?: string; tone?: "ok" | "bad";
}) {
  return (
    <div className="kpi" title={hint}>
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value${tone ? ` ${tone}` : ""}`}>{value}</span>
    </div>
  );
}

/** A dollar figure that knows why it might be missing. */
export function Money({ value, state, missing, tone }: {
  value: number | null | undefined; state?: string;
  missing?: string; tone?: boolean;
}) {
  if (value === null || value === undefined) {
    return <DataState state={stateOf(state ?? "not_measured")} note={missing} />;
  }
  const cls = tone ? (value >= 0 ? "ok" : "bad") : "";
  return <span className={cls}>{usd(value)}</span>;
}

/** A market cap, with the basis it was arrived at one hover away. */
export function Cap({ value, basis, kind }: {
  value: number | null | undefined; basis?: string | null; kind?: string;
}) {
  if (value === null || value === undefined) {
    return <span className="muted" title={basis ?? "no reading stored"}>—</span>;
  }
  // A cap worked out from a trade's price and a supply is marked "~", and
  // its basis says which supply -- it is arithmetic, not a reading.
  const derived = kind === "derived" || (!kind && !!basis?.startsWith("derived"));
  return (
    <span title={basis ?? undefined} className={derived ? "derived" : ""}>
      {usd(value)}
      {derived && <i className="muted"> ~</i>}
    </span>
  );
}

// ------------------------------------------------------------ found because --

const words = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

/**
 * FOUND BECAUSE, a short card in the wallet page's side column (the
 * redesign override, 2026-10-15: the decision beside the evidence): what
 * RayTrack saw, on which token, when, then the capital and the entry cap as
 * labelled rows -- and "last seen on" only when the latest sighting is a
 * different one. The owner, 2026-10-14: the two sighting cards (first and
 * latest) printed the same sighting twice and the page was "too
 * scattered" -- it is still ONE sighting, said once. A figure nobody
 * recorded is left out, never printed as "not read".
 */
export function FoundBecause({ chain, d }: {
  chain: string; d: Intel["discovery_context"] | undefined;
}) {
  const f = d?.found;
  const opened = d?.opened_from?.label;
  if (!f) {
    // How it was reached is a GUESS unless the server resolved where it was
    // opened from (`opened_from`, from the URL's `from=`): "may have been",
    // never "was" -- the line is a fact about our record, not the wallet.
    return (
      <Panel title="Found because">
        <p className="wd-found-none">
          No sighting is recorded — {opened
            ? `opened from ${opened}`
            : "it may have been reached by address or from a holder list"}.
        </p>
      </Panel>
    );
  }
  const latest = d?.latest;
  const other = !!latest && latest.detected_at !== f.detected_at;
  const what = (f.categories ?? []).length
    ? (f.categories ?? []).map(words).join(" · ")
    : words(f.signal ?? f.found_from_type ?? "sighting");
  const tx = f.tx_hash ? explorer(chain, "tx", f.tx_hash) : null;
  const hover = [...(f.reasons ?? []), opened ? `opened from ${opened}` : "",
                 f.filled_from ?? ""].filter(Boolean).join("\n");
  const facts: { k: string; label: string; value: React.ReactNode; title?: string }[] = [];
  if (f.capital_usd != null) {
    facts.push({ k: "capital", label: "Capital", value: usd(f.capital_usd) });
  } else if (f.scan_read?.held_usd != null) {
    facts.push({ k: "held", label: "Held at scan", value: usd(f.scan_read.held_usd),
                 title: "what the holder scan saw it holding — no buy of it is recorded" });
  }
  if (f.entry_mcap != null) {
    facts.push({ k: "mc", label: "Entry MC",
                 value: <Cap value={f.entry_mcap} basis={f.entry_mcap_basis} /> });
  }
  if (other && latest) {
    facts.push({
      k: "latest", label: "Last seen on",
      value: (
        <>
          {latest.token
            ? <TokenLink chain={chain} token={latest.token} symbol={latest.symbol} />
            : words(latest.signal ?? "a sighting")}
          {latest.detected_at ? <span className="muted"> {ago(latest.detected_at)} ago</span> : null}
        </>
      ),
    });
  }
  return (
    <Panel title="Found because">
      <p className="wd-found" title={hover || undefined}>
        <span className="qchip">{what}{f.action ? ` · ${words(f.action)}` : ""}</span>
        {f.token && <TokenLink chain={chain} token={f.token} symbol={f.symbol} />}
        {f.detected_at && <span className="muted">{ago(f.detected_at)} ago</span>}
      </p>
      {!!facts.length && (
        <dl className="wd-facts">
          {facts.map((x) => (
            <div key={x.k} title={x.title}>
              <dt>{x.label}</dt>
              <dd>{x.value}</dd>
            </div>
          ))}
        </dl>
      )}
      {(tx || f.alert_id) && (
        <p className="wd-found-links">
          {tx && <a href={tx} target="_blank" rel="noreferrer">Transaction ↗</a>}
          {f.alert_id ? <Link to={`/admin/alerts/${f.alert_id}`}>The alert →</Link> : null}
        </p>
      )}
    </Panel>
  );
}

/**
 * A dormant wallet's evidence in ONE line, above its figures (hardening
 * brief, Part 22: a wallet ranked on dormant returns leads with the
 * evidence). The full panel -- its own gaps, the quiet period, what it did
 * after -- is `DormantEvidence`, in Full analysis. Every clause is left out
 * when its figure was not recorded.
 */
export function DormantLine({ chain, d }: { chain: string; d: Intel["dormant"] | undefined }) {
  if (!d?.applies) return null;
  const g = d as Record<string, any>;
  const rx = g.reactivation ?? {};
  const tok = rx.token ?? rx.first_buy?.token;
  const buy = rx.buy_usd ?? rx.first_buy?.usd ?? null;
  const o = g.reentry_outcome;
  const mc = rx.mcap ?? o?.entry_mcap;
  return (
    <p className="wd-line">
      <Badge tone="warn">{String(g.classification ?? "dormant").toLowerCase()}</Badge>
      {g.gap_seconds != null && <span>quiet <b>{dur(g.gap_seconds)}</b></span>}
      {g.reactivated_at && <span>· woke <b>{ago(g.reactivated_at)} ago</b></span>}
      {tok && (
        <span>· first buy back{" "}
          <TokenLink chain={chain} token={tok} symbol={rx.symbol ?? rx.first_buy?.symbol} />
          {buy != null ? ` ${usd(buy)}` : ""}</span>
      )}
      {mc != null && <span>· at <b>{usd(mc)}</b> MC</span>}
      {o?.roi_pct != null && (
        <span>· return <b className={o.roi_pct >= 0 ? "ok" : "bad"}>{pct(o.roi_pct)}</b></span>
      )}
    </p>
  );
}

// ------------------------------------------------------------ the figures --

// The Good list's three windows, LONGEST first: the card names ONE window
// in its label ("Win rate · 90D", the reference's) and says the others
// beneath it, so no measured window is dropped. With none of the three
// measured, the LIFETIME record (`records.all`, the same rule and floor)
// leads instead, labelled so: QA Smart Money's card had no win rate at all
// while the Windows block under it read "Lifetime 78% of 51" (the UX
// review, 2026-10-14).
const WIN_TILES: [string, string][] = [["90d", "90D"], ["60d", "60D"], ["30d", "30D"]];
const WIN_FALLBACK: [string, string] = ["all", "Lifetime"];

const cap1 = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);


/**
 * THE SUMMARY CARD'S FIGURES (the UX pass, 2026-10-14, modelled on the
 * owner's reference 164.png: "a 2x2 of key figures"). Four KEY figures --
 * realised P&L, ONE win rate with its window, completed positions "N across
 * M tokens" and the evidence quality -- and every other measured figure in
 * ONE quiet line under them (the portfolio with its read age, the total,
 * profit factor, expectancy, best-trade share, median hold). It replaced a
 * strip of nine equal tiles under a separate header card, where nothing
 * said which number mattered.
 *
 * MEASURED figures only. The owner, 2026-10-14: "if u cant fetch then
 * simply eliminate it" -- a figure the ledger cannot produce is LEFT OUT,
 * never a tile reading "not read", and the line under it
 * (`ConfidenceLine`) says how much of the record was read. With no money
 * figure at all the card says so in one line instead of drawing zeros.
 *
 * Lifetime figures come from the ledger's lifetime row only while it is
 * measured (a truncated book is refused, not shown). The win rates and the
 * consistency ratios are the Good list's own records
 * (`wallet_overview.records_from`), so this card and the list the wallet
 * was opened from cannot print two win rates.
 *
 * Unknown is not zero, and a bag nobody saw sold is not a bag still held:
 * for a wallet whose holdings are NOT verified (alerted buys only, or a
 * backfill with no balance read -- `f.holding_verified`), the unrealised
 * half is "value if still held", so the total is "P&L if still held" with
 * the ledger's own caveat as its hint. Labelled "Total P&L" it read as
 * money made: $10K into a 5x printed +$40K for a wallet that may have sold
 * months ago. And a closed count is a finding only where RayTrack sees the
 * exits: an alerted-buys wallet's "0 closed" was never measured (`mode`).
 */
export function WalletKpis({ f, p, q, mode }: {
  f: Intel["financials"] | undefined; p: Intel["performance"] | undefined;
  q?: Intel["quality"]; mode?: string | null;
}) {
  const all = p?.horizons?.all;
  const life = all?.state === "measured" ? all : undefined;
  const lifeRec = p?.records?.lifetime as LifeRecord | undefined;
  const consistent = lifeRec?.state === "measured" ? lifeRec : undefined;
  const verified = f?.holding_verified === true;
  const money = (v: number) => (
    <span className={v >= 0 ? "ok" : "bad"}>{v > 0 ? "+" : ""}{usd(v)}</span>
  );
  // `key`: one of the card's four; the rest go in the quiet line.
  const tiles: { k: string; label: string; value: React.ReactNode; hint?: string;
                 sub?: React.ReactNode; key?: boolean }[] = [];
  const port = f?.portfolio;
  // The balance read's age is IN the figure, not only in a hover: an old
  // read looked current (the owner: "not realtime if not valid"). Past
  // the read's own freshness it says "stale" there.
  const readAge = port?.read_at
    ? <span className="wd-kpi-sub">
        {port.fresh === false && <b className="warn">stale · </b>}read {ago(port.read_at)} ago
      </span>
    : <span className="wd-kpi-sub">read at an unknown time</span>;
  if (port?.usd_total != null) {
    tiles.push({ k: "portfolio", label: "Portfolio", value: usd(port.usd_total), sub: readAge,
                 hint: `the last stored balance read${port.read_at ? `, ${ago(port.read_at)} ago` : ""}` });
  } else if (port?.floor_usd != null) {
    tiles.push({ k: "portfolio", label: "Portfolio", value: `≥ ${usd(port.floor_usd)}`, sub: readAge,
                 hint: "at least — a floor over the holdings that could be priced, not a total" });
  }
  if (life?.realised_usd != null) {
    tiles.push({ k: "realised", key: true, label: "Realised P&L", value: money(life.realised_usd),
                 sub: <span className="wd-kpi-sub">lifetime · {num(life.graded_sells ?? 0)} of {num(life.sells)} sells priced</span>,
                 hint: `lifetime, every priced sell · ${num(life.graded_sells ?? 0)} of ${num(life.sells)} sells with a known cost`
                   + (f?.unbacked_proceeds_usd
                     ? ` · ${usd(f.unbacked_proceeds_usd)} more came back from tokens whose cost was never known — proceeds, not profit`
                     : "") });
  }
  if (life?.total_pnl_usd != null && life.unrealised_usd != null) {
    tiles.push(verified
      ? { k: "total", label: "Total P&L", value: money(life.total_pnl_usd),
          hint: `realised + unrealised ${usd(life.unrealised_usd)} (open bags at stored prices)` }
      : { k: "total", label: "P&L if still held", value: money(life.total_pnl_usd),
          hint: `realised + ${usd(life.unrealised_usd)} ${f?.unrealised_label ?? "value if still held"}. ${f?.holding_note ?? "RayTrack has not verified that this wallet still holds these bags."}` });
  }
  const winRecord = ([h, label]: [string, string]) =>
    ({ label, r: p?.records?.[h] as WindowRecord | undefined });
  const wins = WIN_TILES.map(winRecord)
    .filter((x) => x.r?.state === "measured" && x.r.win_rate != null);
  if (!wins.length) {
    const life = winRecord(WIN_FALLBACK);
    if (life.r?.state === "measured" && life.r.win_rate != null) wins.push(life);
  }
  if (wins.length) {
    const [lead, ...others] = wins;
    tiles.push({
      k: "win", key: true, label: `Win rate · ${lead.label}`,
      value: `${lead.r!.win_rate!.toFixed(0)}%`,
      sub: (
        <span className="wd-kpi-sub">
          of {num(lead.r!.graded ?? 0)} completed
          {others.map(({ label, r }) => ` · ${label} ${r!.win_rate!.toFixed(0)}%`).join("")}
        </span>
      ),
      hint: wins.map(({ label, r }) => `${label}: ${r!.why}`).join("\n"),
    });
  }
  if (consistent?.profit_factor != null) {
    tiles.push({ k: "pf", label: "Profit factor", value: consistent.profit_factor.toFixed(2),
                 hint: `gross win / gross loss over ${num(consistent.graded)} graded positions` });
  }
  if (life?.expectancy_usd != null) {
    tiles.push({ k: "exp", label: "Expectancy / trade", value: money(life.expectancy_usd),
                 hint: life.expectancy_pct != null
                   ? `${pct(life.expectancy_pct)} per completed position` : "per completed position" });
  }
  // A zero is drawn only where the exits are visible (tracked, backfilled);
  // an unknown mode or an alerted-buys wallet needs a close it has seen.
  const exitsSeen = !!mode && mode !== "alerted_buys_only";
  if (life && ((life.closed_positions ?? 0) > 0 || (exitsSeen && life.tokens > 0))) {
    const closed = life.closed_positions ?? 0;
    const graded = life.graded_positions ?? 0;
    // "N across M tokens" only when M counts the tokens of those same N:
    // `graded_tokens` is over the GRADED positions, so it is said beside
    // the closed count only when every completed position was graded.
    const across = closed > 0 && graded === closed && life.graded_tokens != null
      ? life.graded_tokens : null;
    // The count is the figure; "across M tokens" its unit, a step down,
    // so a hero tile at the KPI size holds it on one line.
    tiles.push({ k: "closed", key: true, label: "Completed positions",
                 value: across != null
                   ? <>{num(closed)}<small className="wd-fig-unit"> across {num(across)} token{across === 1 ? "" : "s"}</small></>
                   : num(closed),
                 sub: across != null ? undefined : (
                   <span className="wd-kpi-sub">
                     {closed > 0
                       ? `${num(graded)} with a fully priced result`
                       : `${num(life.tokens)} token${life.tokens === 1 ? "" : "s"} traded, none closed`}
                   </span>
                 ),
                 hint: `${num(graded)} completed positions with a fully priced result, over ${num(life.tokens)} tokens traded` });
  }
  if (consistent?.outlier_share_pct != null) {
    tiles.push({ k: "best", label: "Best-trade share",
                 value: `${consistent.outlier_share_pct.toFixed(0)}%`,
                 hint: "of realised P&L carried by its single best position" });
  }
  if (life?.median_hold_seconds != null) {
    tiles.push({ k: "hold", label: "Median hold", value: dur(life.median_hold_seconds),
                 hint: "per completed position" });
  }
  // The evidence rung is a verdict ABOUT the record (how much of it there
  // is), so it is said even when no money figure is -- "Insufficient" is a
  // measured state, never a zero.
  if (q?.evidence_state) {
    const ev = q.evidence;
    tiles.push({ k: "evidence", key: true, label: "Evidence quality",
                 value: cap1(evidenceWords(q.evidence_state)),
                 hint: [`evidence rung: ${words(q.evidence_state)} (how much record backs the verdicts, never how good it is)`,
                        ...(ev?.why ?? []),
                        ev?.next ? `next: ${words(ev.next)}${ev.why_not?.length ? ` — needs ${ev.why_not.slice(0, 2).join("; ")}` : ""}` : ""]
                   .filter(Boolean).join("\n") || undefined });
  }
  if (!tiles.length) return null;
  const keyTiles = tiles.filter((t) => t.key);
  const rest = tiles.filter((t) => !t.key);
  const moneyShown = keyTiles.some((t) => t.k !== "evidence");
  return (
    <div className="wd-kpis">
      {!!keyTiles.length && (
        // `data-n`: how many key figures were measured, so the row is
        // that many columns wide (a hole is never left for a figure the
        // record could not produce).
        <div className="wd-figs" data-n={keyTiles.length}>
          {keyTiles.map((t) => (
            <div className="wd-fig" key={t.k} title={t.hint}>
              <span className="wd-fig-label">{t.label}</span>
              <span className="wd-fig-value">
                {typeof t.value === "string" ? <CountUp text={t.value} /> : t.value}
              </span>
              {t.sub}
            </div>
          ))}
        </div>
      )}
      {!moneyShown && (
        <p className="wd-none">
          No realised P&amp;L, win rate or completed position is measured for this wallet yet.
        </p>
      )}
      {!!rest.length && (
        <p className="wd-more">
          {rest.map((t) => (
            <span key={t.k} title={t.hint}>
              <i>{t.label}</i> <b>{t.value}</b>{t.sub}
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

/** The reconciliation statements that mean two figures genuinely differ --
 *  the only ones given a line on the page; the rest are in Full analysis. */
const DIFFER_KINDS = ["ledger_empty", "quantity_mismatch", "balance_disagreement"];

/**
 * ONE muted line under the figures: how much of the record they stand on
 * ("369/377 trades priced · whole history read (34d) · backfilled"). It
 * replaces the Confidence panel and the "Why these numbers differ" panel;
 * a second line appears only when a number genuinely differs.
 */
export function ConfidenceLine({ f, p, q, r }: {
  f: Intel["financials"] | undefined; p: Intel["performance"] | undefined;
  q: Intel["quality"]; r: Intel["reconciliation"];
}) {
  const days = p?.horizons?.all?.days_covered;
  const bits: string[] = [];
  if (f?.trades) bits.push(`${num(f.priced_trades)}/${num(f.trades)} trades priced`);
  if (q?.history_complete) {
    bits.push(`whole history read${days != null ? ` (${Math.round(days)}d)` : ""}`);
  } else if (days != null) {
    bits.push(`${Math.round(days)}d of history visible`);
  }
  if (q?.coverage_mode) bits.push(words(q.coverage_mode));
  if (q?.data_confidence) bits.push(`confidence ${words(q.data_confidence)}`);
  const differ = (r?.statements ?? []).find((s) => DIFFER_KINDS.includes(s.kind));
  if (!bits.length && !differ) return null;
  return (
    <div className="wd-conf">
      {!!bits.length && <p>{bits.join(" · ")}</p>}
      {differ && <p className="wd-differ" title={differ.text}>{differ.text}</p>}
    </div>
  );
}

// ------------------------------------------------------------- performance --

export function Performance({ p, horizon, onHorizon }: {
  p: Intel["performance"]; horizon: string; onHorizon: (h: string) => void;
}) {
  const rows = p.horizons ?? {};
  const cur = rows[horizon];
  return (
    <Panel title="Performance" note={p.note}
           actions={
             <span className="tabs">
               {HORIZONS.map((h) => (
                 <button key={h} className={h === horizon ? "active" : ""}
                         onClick={() => onHorizon(h)}>
                   {h.toUpperCase()}
                 </button>
               ))}
             </span>
           }>
      <div className="headline-pnl">
        {HEADLINE_HORIZONS.map((h) => <HorizonCard key={h} row={rows[h]} label={h.toUpperCase()} />)}
      </div>

      {cur && (
        <>
          {!cur.covers_full_period && cur.why && (
            <p className="rec-note">{cur.why}</p>
          )}
          <div className="stats tight">
            <Stat label="Realised" value={<Money value={cur.realised_usd} tone
                                                 state={cur.realised_state}
                                                 missing="no priced sell in this period" />} />
            <Stat label="Unrealised" value={<Money value={cur.unrealised_usd} tone
                                                   state={cur.unrealised_state}
                                                   missing="no open position this period touched could be valued" />} />
            <Stat label="Total" value={<Money value={cur.total_pnl_usd} tone />} />
            <Stat label="Volume" value={<Money value={cur.volume_usd} />}
                  hint={cur.volume_coverage != null
                    ? `${(cur.volume_coverage * 100).toFixed(0)}% of trades priced` : undefined} />
            <Stat label="Trades" value={`${num(cur.buys)} / ${num(cur.sells)}`}
                  hint="buys / sells" />
            <Stat label="Win rate"
                  value={cur.win_rate != null ? `${cur.win_rate.toFixed(0)}%` : "—"}
                  hint={`${num(cur.winning_trades)}W / ${num(cur.losing_trades)}L of measured exits`} />
            <Stat label="Average exit" value={<Money value={cur.avg_trade_usd} tone />} />
            <Stat label="Median exit" value={<Money value={cur.median_trade_usd} tone />} />
            <Stat label="Best exit"
                  value={cur.best_trade ? <Money value={cur.best_trade.usd} tone /> : "—"}
                  hint={cur.best_trade?.symbol ?? undefined} />
            <Stat label="Worst exit"
                  value={cur.worst_trade ? <Money value={cur.worst_trade.usd} tone /> : "—"}
                  hint={cur.worst_trade?.symbol ?? undefined} />
            <Stat label="Largest cost held" value={<Money value={cur.max_position_cost_usd} />} />
            <Stat label="Turnover" value={<DataState state="not_measured" note={cur.turnover_note} />} />
          </div>
        </>
      )}

      <LineChart
        points={(p.series ?? []).map((s) => ({ x: s.ts, y: s.realised_usd }))}
        format={(v) => usd(v)}
        zeroLine area grid
        note="No priced sell has been recorded, so there is no realised line to draw."
      />

      <Table
        dense
        head={["Period", "State", "Realised", "Unrealised", "Total", "Buys",
               "Sells", "Win rate", "Volume"]}
        rows={HORIZONS.map((h) => {
          const r = rows[h];
          return [
            <b className={h === horizon ? "ok" : ""}>{h.toUpperCase()}</b>,
            r ? <Measured state={r.state} why={r.why || undefined} />
              : <Measured state="not_measured" />,
            <Money value={r?.realised_usd} tone state={r?.realised_state} />,
            <Money value={r?.unrealised_usd} tone state={r?.unrealised_state} />,
            <Money value={r?.total_pnl_usd} tone />,
            num(r?.buys ?? null), num(r?.sells ?? null),
            r?.win_rate != null ? `${r.win_rate.toFixed(0)}%` : "—",
            <Money value={r?.volume_usd} />,
          ];
        })}
      />
    </Panel>
  );
}

function HorizonCard({ row, label }: { row: HorizonRow | undefined; label: string }) {
  if (!row) {
    return (
      <div className="pnl-card">
        <span className="pnl-label">{label}</span>
        <DataState state="not_measured" />
      </div>
    );
  }
  const insufficient = !row.covers_full_period;
  return (
    <div className={`pnl-card ${insufficient ? "thin" : ""}`}>
      <span className="pnl-label">{label} PnL</span>
      {insufficient ? (
        <>
          <DataState state="insufficient" note={row.why} />
          <span className="pnl-why">
            ledger covers {row.days_covered ?? 0} of {row.days_requested ?? 0} days
          </span>
          <span className="pnl-partial">
            {row.days_covered ?? 0}-day figure: <Money value={row.total_pnl_usd} tone />
          </span>
        </>
      ) : (
        <>
          <span className={`pnl-value ${(row.total_pnl_usd ?? 0) >= 0 ? "ok" : "bad"}`}>
            {row.total_pnl_usd != null ? usd(row.total_pnl_usd) : "—"}
          </span>
          <span className="pnl-split">
            realised <Money value={row.realised_usd} tone state={row.realised_state} />
            {" · "}unrealised <Money value={row.unrealised_usd} tone state={row.unrealised_state} />
          </span>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- holdings --

/** Rows the table shows before the rest are summed into the line under it. */
const OPEN_SHOWN = 8;

const sumOf = (xs: (number | null | undefined)[]) =>
  xs.reduce<number>((a, v) => a + (v ?? 0), 0);

/**
 * OPEN POSITIONS: one compact table of the bags with a usable STORED price
 * and a known cost, biggest first -- and everything else in ONE line under
 * it. The owner, 2026-10-14, of five holding cards four of which read NOT
 * MEASURED / STALE / a refresh prompt: "empty spaces ... if u cant fetch then
 * simply eliminate it, we need cumulative, not realtime if not valid".
 * Nothing here calls a provider or asks the reader to: a bag with no recent
 * stored price is COUNTED, with what it cost where that is known (a floor
 * when only part is), never valued and never shown as a row of dashes.
 *
 * Whether these are HOLDINGS is the ledger's `holding_verified`, never the
 * row source: a tracked wallet's ledger is verified (every swap is
 * delivered), an alerted-buys wallet's is what it BOUGHT. Unverified, the
 * value column is "If still held" and the caveat is always said; it used
 * to follow `source === "ledger"`, which told a tracked wallet it might
 * not hold its bags and said nothing for an unverified balance-led one.
 */
export function OpenPositions({ chain, rows, verified }: {
  chain: string; rows: Holding[] | undefined; verified: boolean;
}) {
  const held = (rows ?? []).filter((r) => r.held_state !== "not_held");
  const cashLike = (r: Holding) => !!r.native || r.cost_state === "not_applicable";
  const cash = held.filter((r) => cashLike(r) && r.value_usd != null);
  const bags = held.filter((r) => !cashLike(r));
  const priced = bags.filter((r) => r.value_usd != null && r.cost_state !== "not_measured")
    .sort((a, b) => (b.value_usd ?? 0) - (a.value_usd ?? 0));
  const shown = priced.slice(0, OPEN_SHOWN);
  const more = priced.slice(OPEN_SHOWN);
  const noCost = bags.filter((r) => r.value_usd != null && r.cost_state === "not_measured");
  const unpriced = bags.filter((r) => r.value_usd == null);
  const costed = unpriced.filter((r) => r.cost_basis_usd != null);
  const names = (xs: Holding[]) => xs.map((r) => r.symbol ?? short(r.token, 4, 4)).join(", ");
  const rest: { k: string; text: string; title?: string }[] = [];
  if (more.length) {
    rest.push({ k: "more", title: names(more),
                text: `${num(more.length)} more priced · ${usd(sumOf(more.map((r) => r.value_usd)))}` });
  }
  if (unpriced.length) {
    rest.push({ k: "unpriced", title: names(unpriced),
                text: `${num(unpriced.length)} ${shown.length || more.length ? "more " : ""}open position${unpriced.length === 1 ? "" : "s"} without a recent price`
                  + (costed.length
                    ? ` · cost ${costed.length < unpriced.length ? "at least " : ""}${usd(sumOf(costed.map((r) => r.cost_basis_usd)))}`
                    : "") });
  }
  if (noCost.length) {
    rest.push({ k: "nocost",
                title: `${names(noCost)} — no priced buy of these is in RayTrack's ledger, so the cost is unknown, not zero`,
                text: `${num(noCost.length)} held at an unknown cost · worth ${usd(sumOf(noCost.map((r) => r.value_usd)))}` });
  }
  if (cash.length) {
    rest.push({ k: "cash", text: `cash ${usd(sumOf(cash.map((r) => r.value_usd)))} (${names(cash)})` });
  }
  if (!shown.length && !rest.length) return null;
  return (
    <Panel title={`Open positions · ${num(priced.length + noCost.length + unpriced.length)}`}
           note={verified ? undefined
             : "Built from the buys RayTrack saw; it does not see this wallet's sells, so not proof it still holds them."}>
      {!!shown.length && (
        // Rows as cards (the redesign override, 2026-10-15; 175.jpg): the
        // ROI beneath the unrealised figure it is the return of, and the
        // average entry cap beside the cap now in one cell.
        <div className="wd-rows"><Table
          variant="cards"
          head={["Token", verified ? "Value" : "If still held", "Unrealised", "Avg entry → MC now", "Age"]}
          align={[undefined, "right", "right", "right", "right"]}
          rows={shown.map((r) => [
            <span title={r.discrepancy
              ? `Balance ${num(r.discrepancy.balance_qty)} vs ledger ${num(r.discrepancy.ledger_qty)}: ${r.discrepancy.why}`
              : undefined}>
              {r.token ? <TokenLink chain={chain} token={r.token} symbol={r.symbol} /> : <b>{r.symbol}</b>}
              {r.discrepancy && <i className="muted"> *</i>}
            </span>,
            <span title={`${r.price_state === "live" ? "price" : "last stored price"} read ${r.price_age != null ? `${dur(r.price_age)} ago` : "at an unknown time"}${r.price_source ? ` · ${r.price_source}` : ""}`}>
              {usd(r.value_usd)}
            </span>,
            r.unrealised_usd != null ? (
              <span className="pair">
                <b><Money value={r.unrealised_usd} tone /></b>
                {(r.roi_pct != null || (r.cost_coverage != null && r.cost_coverage < 0.95)) && (
                  <span>
                    {r.roi_pct != null ? pct(r.roi_pct) : ""}
                    {r.cost_coverage != null && r.cost_coverage < 0.95
                      && ` on ${Math.max(1, Math.round(r.cost_coverage * 100))}% costed`}
                  </span>
                )}
              </span>
            ) : <span className="muted" title={r.cost_why ?? undefined}>—</span>,
            <span className="wd-mc">
              <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />
              <span className="muted"> → </span>
              <Cap value={r.mcap_usd} basis="latest stored reading" />
            </span>,
            <span title={r.age_basis ?? undefined}>{dur(r.age_seconds)}</span>,
          ])}
        /></div>
      )}
      {!!rest.length && (
        <p className="wd-rest">
          {rest.map((x) => <span key={x.k} title={x.title}>{x.text}</span>)}
        </p>
      )}
    </Panel>
  );
}

/** Where the numbers come from, and why two of them disagree (v36). */
export function ReconciliationNotes({ r }: { r?: Intel["reconciliation"] }) {
  if (!r?.statements?.length) return null;
  return (
    <Panel title="Why these numbers differ"
           note="Each figure's source, age and coverage. Provider-reported figures are never merged into RayTrack's ledger.">
      <ul className="gap-list">
        {r.statements.map((s) => (
          <li key={s.kind}><Measured state={s.state} /> {s.text}</li>
        ))}
      </ul>
    </Panel>
  );
}

/**
 * Money RayTrack shows BESIDE its ledger, never in it, in Full analysis:
 * the provider's own 30 days (GMGN on Solana), with its age, and the
 * proceeds of tokens whose cost was never known ("proceeds, not profit").
 * The old money cards printed both; the concise page dropped them rather
 * than moving them (the review). Each part only when it exists.
 */
export function OutsideLedger({ f }: { f: Intel["financials"] | undefined }) {
  const r = f?.reported;
  const unbacked = f?.unbacked_proceeds_usd;
  if (!r && !unbacked) return null;
  const bits: React.ReactNode[] = [];
  if (r) {
    if (r.realised_usd != null) bits.push(<span key="r">realised <Money value={r.realised_usd} tone /></span>);
    if (r.unrealised_usd != null) bits.push(<span key="u">unrealised <Money value={r.unrealised_usd} tone /></span>);
    if (r.net_usd != null) bits.push(<span key="n">net <Money value={r.net_usd} tone /></span>);
    if (r.win_rate != null) {
      bits.push(<span key="w">win rate <b>{r.win_rate.toFixed(0)}%</b>{r.tokens != null ? ` over ${num(r.tokens)} tokens` : ""}</span>);
    }
    if (r.avg_hold_seconds != null) bits.push(<span key="h">avg hold <b>{dur(r.avg_hold_seconds)}</b></span>);
  }
  return (
    <Panel title="Beside the ledger"
           note="Figures RayTrack reports next to its own and never adds to them.">
      {r && (
        <p className="wd-line" title={r.note}>
          <span className="muted">
            <b>Provider-reported</b> by <b>{r.source}</b> · {r.period}
            {r.read_at ? ` · read ${ago(r.read_at)} ago` : ""}:
          </span>
          {bits.length ? bits : <span className="muted">no figure given</span>}
          <span className="muted small">— the provider's own {r.period}, never added to RayTrack's.</span>
        </p>
      )}
      {!!unbacked && (
        <p className="muted small">
          {usd(unbacked)} came back from tokens whose cost was never known —
          proceeds, not counted as profit.
        </p>
      )}
    </Panel>
  );
}

export function Positions({ chain, p, onReplay }: {
  chain: string; p: Intel["positions"]; onReplay: (t: string) => void;
}) {
  return (
    <div className="grid two">
      <Panel title={`Open positions · ${num(p.open?.length ?? 0)}`}
             note={p.holding_verified ? undefined
               : "Built from the buys RayTrack saw. It does not prove the wallet still holds."}>
        <Table
          dense
          head={["Token", "Qty", "Cost", "Value", "Unrealised", "Avg entry",
                 "Entry MC", "Price", "Age"]}
          onRow={(i) => { const t = p.open[i].token; if (t) onReplay(t); }}
          rows={(p.open ?? []).map((r: Holding) => [
            r.token ? <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
                    : <b>{r.symbol ?? "native"}</b>,
            num(r.qty, r.qty < 10 ? 4 : 0),
            <Money value={r.cost_basis_usd} />,
            <Money value={r.value_usd} state={r.price_state}
                   missing="no stored price" />,
            <Money value={r.unrealised_usd} tone />,
            r.avg_entry_usd != null ? `$${r.avg_entry_usd.toPrecision(3)}` : "—",
            <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} />,
            <span>
              {r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : ""}{" "}
              <PriceAge state={r.price_state} age={r.price_age} />
            </span>,
            dur(r.age_seconds),
          ])}
          empty="No open position recorded."
        />
      </Panel>
      <Panel title={`Closed positions · ${num(p.closed?.length ?? 0)}`}
             note="Fully exited, so the result is realised rather than marked.">
        <Table
          dense
          head={["Token", "Capital", "Realised", "ROI", "Held", "Avg entry MC",
                 "Avg exit MC", "Buys", "Sells"]}
          onRow={(i) => onReplay(p.closed[i].token)}
          rows={(p.closed ?? []).map((r) => [
            <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
            <Money value={r.invested_usd} />,
            // Section 31: a bag a TRANSFER emptied was not sold. With no sell
            // there is no result at all -- "sent away", never $0; with sells
            // first, what they realised stands and the rest is marked sent.
            r.closed_by === "transfer" && !r.sells
              ? <span className="muted" title={r.transfer_note ?? undefined}>
                  {r.internal_transfers ? "sent to a linked wallet" : "sent away"}
                </span>
              : r.closed_by === "transfer"
                ? <span title={r.transfer_note ?? undefined}>
                    <Money value={r.realised_usd} tone state={r.realised_state}
                           missing="no sell of this position could be priced" />
                    <span className="muted small"> · rest sent away</span>
                  </span>
                : <Money value={r.realised_usd} tone state={r.realised_state}
                         missing="no sell of this position could be priced" />,
            r.roi_pct != null ? pct(r.roi_pct) : "—",
            dur(r.hold_seconds),
            <Cap value={r.entry_mcap} basis={r.entry_mcap_basis ?? "reading recorded at the buy"} />,
            <Cap value={r.exit_mcap} basis={r.exit_mcap_basis ?? "reading recorded at the sell"} />,
            num(r.buys), num(r.sells),
          ])}
          empty="No position has closed."
        />
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------- the results --

/** Where in the token's move a buy landed (`forward_returns.entry_timing`),
 *  with its basis on hover. Unknown is UNKNOWN, never LATE. */
export function TimingBadge({ timing, basis, why }: {
  timing: string | null | undefined; basis?: string | null; why?: string | null;
}) {
  if (!timing) return <span className="muted" title={why ?? "no forward measurement stored for this buy"}>—</span>;
  const tone = timing === "EARLY" ? "ok" : timing === "LATE" ? "warn"
    : timing === "MID" ? "info" : "muted";
  return <Badge tone={tone} title={basis ?? undefined}>{timing.toLowerCase()}</Badge>;
}

/** The six columns every win/loss table on the wallet page prints. Entry
 *  timing, MFE 24h and Capture are NOT columns any more (owner, 2026-10-14,
 *  of a table whose three columns read "fetching" on nearly every row: "if
 *  u cant fetch then simply eliminate it, we need cumulative, not realtime
 *  if not valid"). A row that HAS them carries them on its token's hover; a
 *  row that does not shows nothing in their place -- never "fetching". */
const OUTCOME_HEAD = ["Token", "Capital", "Realised", "ROI", "Avg entry → exit MC", "Held"];
const OUTCOME_ALIGN: ("left" | "right" | undefined)[] =
  [undefined, "right", "right", "right", "right", "right"];
/** The market-cap column only when a row has a cap: a column that is
 *  "— → —" on every row is a figure the record cannot produce, LEFT OUT
 *  (the wallet-pages QA, L8: every row of an alerted-buys wallet). */
const MC_COL = 4;
const hasMc = (rows: OutcomeRow[]) => rows.some((r) => r.entry_mcap != null || r.exit_mcap != null);
const outcomeHead = (mc: boolean) => (mc ? OUTCOME_HEAD : OUTCOME_HEAD.filter((_, i) => i !== MC_COL));
const outcomeAlign = (mc: boolean) => (mc ? OUTCOME_ALIGN : OUTCOME_ALIGN.filter((_, i) => i !== MC_COL));

/** What else is measured about one round trip, for its token's hover: the
 *  stored entry cells and the peak while held. Only values that exist. */
function outcomeHover(r: OutcomeRow): string | undefined {
  const bits: string[] = [];
  const timing = r.timing?.value ?? r.entry?.entry_timing ?? null;
  if (timing) bits.push(`entry ${timing.toLowerCase()}`);
  if (r.mfe_24h?.value != null) bits.push(`best move in its first 24h ${pct(r.mfe_24h.value)}`);
  if (r.capture?.value != null) {
    bits.push(`the exit kept ${Math.round(r.capture.value * 100)}% of the move to the peak`);
  }
  // The highest reading while held, never below a price it traded at;
  // "at least" when that floor is all there is.
  if (r.peak_mcap != null) {
    bits.push(`peak MC ${r.peak_mcap_kind === "at_least" ? "at least " : ""}${usd(r.peak_mcap)}`);
  }
  return bits.length ? bits.join(" · ") : undefined;
}

function outcomeRow(chain: string, r: OutcomeRow, mc = true): React.ReactNode[] {
  const cells = [
    <span title={outcomeHover(r)}>
      <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
      {r.still_open && (
        <>{" "}<Badge tone="info" title="Part of this position is still open">part open</Badge></>
      )}
    </span>,
    <Money value={r.capital_usd} />,
    <span title={r.realised_state === "partial"
      ? "Part of this position had no recorded cost, so the realised figure covers the priced share only."
      : undefined}>
      <Money value={r.realised_usd} tone />
      {r.realised_state === "partial" && <i className="muted"> ~</i>}
    </span>,
    r.roi_pct != null ? pct(r.roi_pct) : "—",
    // Averages on one supply (cost-/proceeds-weighted): their ratio is the
    // price move behind the ROI beside them.
    <span className="wd-mc">
      <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} kind={r.entry_mcap_kind ?? undefined} />
      <span className="muted"> → </span>
      <Cap value={r.exit_mcap} basis={r.exit_mcap_basis ?? "reading recorded at the sell"}
           kind={r.exit_mcap_kind ?? undefined} />
    </span>,
    dur(r.hold_seconds),
  ];
  return mc ? cells : cells.filter((_, i) => i !== MC_COL);
}

/** The wins & losses rows as cards (the redesign override, 2026-10-15;
 *  175.jpg's paired values): the token with how long it was held beneath,
 *  the capital, the realised result with its ROI beneath, and the average
 *  entry -> exit caps -- four columns where the custom query's table has
 *  six. The token's hover carries what else was measured, as there. */
const WINS_HEAD = ["Token", "Capital", "Realised", "Avg entry → exit MC"];
const WINS_ALIGN: ("left" | "right" | undefined)[] = [undefined, "right", "right", "right"];
const WINS_MC = 3;

function winRow(chain: string, r: OutcomeRow, mc: boolean): React.ReactNode[] {
  const cells = [
    <span className="pair" title={outcomeHover(r)}>
      <b>
        <TokenLink chain={chain} token={r.token} symbol={r.symbol} />
        {r.still_open && (
          <>{" "}<Badge tone="info" title="Part of this position is still open">part open</Badge></>
        )}
      </b>
      {r.hold_seconds != null && <span>held {dur(r.hold_seconds)}</span>}
    </span>,
    <Money value={r.capital_usd} />,
    <span className="pair" title={r.realised_state === "partial"
      ? "Part of this position had no recorded cost, so the realised figure covers the priced share only."
      : undefined}>
      <b>
        <Money value={r.realised_usd} tone />
        {r.realised_state === "partial" && <i className="muted"> ~</i>}
      </b>
      {r.roi_pct != null && <span>{pct(r.roi_pct)}</span>}
    </span>,
    <span className="wd-mc">
      <Cap value={r.entry_mcap} basis={r.entry_mcap_basis} kind={r.entry_mcap_kind ?? undefined} />
      <span className="muted"> → </span>
      <Cap value={r.exit_mcap} basis={r.exit_mcap_basis ?? "reading recorded at the sell"}
           kind={r.exit_mcap_kind ?? undefined} />
    </span>,
  ];
  return mc ? cells : cells.filter((_, i) => i !== WINS_MC);
}

/**
 * WINS & LOSSES on the page: ONE table, the five best then the five worst
 * realised round trips, each row the cumulative stored record. The custom
 * query (period, size, order, more rows) is Full analysis's `Outcomes`.
 *
 * The page's document is always asked in P&L order (`WalletDetail`'s
 * intelligence read sends no order), so "best" and "worst" are true; Full
 * analysis's By ROI / By capital asks its own route. The note still words
 * itself from the order the server says it used (`order_by`): with the
 * By ROI order on the whole document, "best ... worst" headed ROI order.
 */
const ORDER_WORDS: Record<string, string> = {
  pnl: "by realised P&L", roi: "by ROI", capital: "by capital",
};

export function WinsLosses({ chain, o }: { chain: string; o: Intel["outcomes"] | undefined }) {
  const wins = (o?.wins ?? []).slice(0, 5);
  const losses = (o?.losses ?? []).slice(0, 5);
  if (!wins.length && !losses.length) return null;
  const by = o?.order_by ?? "pnl";
  const lead = by === "capital"
    ? `${wins.length} winning and ${losses.length} losing realised round trips, ordered by capital`
    : `The ${wins.length} best and ${losses.length} worst realised round trips ${ORDER_WORDS[by] ?? `by ${by}`}`;
  const mc = hasMc([...wins, ...losses]);
  return (
    <Panel title="Wins & losses"
           note={`${lead}.${mc ? " Market caps are averages on one supply;" : ""} Hover a token for what else was measured.`}>
      <div className="wd-rows">
        <Table variant="cards"
               head={mc ? WINS_HEAD : WINS_HEAD.filter((_, i) => i !== WINS_MC)}
               align={mc ? WINS_ALIGN : WINS_ALIGN.filter((_, i) => i !== WINS_MC)}
               rows={[...wins, ...losses].map((r) => winRow(chain, r, mc))} />
      </div>
    </Panel>
  );
}

/**
 * RECENT PLAYS on the page (owner, 2026-10-28: "I want recent trades
 * instead of wins and losses", then, of a swap-by-swap list: "full play or
 * partial holds, no transaction by transaction history"). One row per
 * TOKEN, its latest trade first, from the document's own `plays` (the
 * ledger's per-token books -- no second read): how the play stands
 * (holding / partly sold / sold all / sent out), what went in, how much of
 * what it bought it has sold, and the result. A closed play shows its
 * realised P&L; an open one its total with the realised part beneath, and
 * "if still held" while the holding is unverified. Every win and loss is
 * still in Full analysis.
 */
const PLAYS_HEAD = ["Token", "Put in", "Sold", "Result", "Held"];
const PLAYS_ALIGN: ("left" | "right" | undefined)[] = [undefined, "right", "right", "right", "right"];
const PLAYS_STEP = 10;
/** A partly sold play at or past this share of what it bought is "mostly sold". */
const MOSTLY_SOLD = 90;
const PLAY_STATE: Record<string, [string, string]> = {
  OPEN: ["holding", "ok"], PARTIAL: ["partly sold", "warn"],
  CLOSED: ["sold all", "muted"], TRANSFERRED: ["sent out", "muted"],
};

function playRow(chain: string, r: TokenRow, verified: boolean): React.ReactNode[] {
  const noBuy = !r.buys;
  // The owner's screenshot (2026-10-28): "sold all" over "0 buys", and
  // "partly sold" over "100%". A play with no recorded buy sold what it got
  // some other way -- never "all" of anything; and a share is ROUNDED DOWN,
  // so an open bag never reads 100%, with 90%+ called "mostly sold".
  const [word, tone] = noBuy ? ["sold · no buy on record", "muted"]
    : r.status === "PARTIAL" && (r.sold_pct ?? 0) >= MOSTLY_SOLD ? ["mostly sold", "warn"]
    : PLAY_STATE[r.status] ?? [r.status.toLowerCase(), "muted"];
  const open = r.status === "OPEN" || r.status === "PARTIAL";
  const when = r.last_ts ?? r.last_sell_ts ?? r.first_buy_ts;
  const sold = noBuy ? null
    : r.status === "CLOSED" ? "all"
    : r.sold_more_than_bought ? "more than bought"
    : r.sold_pct == null ? null
    : r.sold_pct <= 0 ? "none" : `${Math.floor(r.sold_pct)}%`;
  return [
    <span className="pair">
      <b><TokenLink chain={chain} token={r.token} symbol={r.symbol} /></b>
      <span>
        <span className={tone}>{word}</span>
        {when ? <span title={stamp(when)}>{` · ${ago(when)} ago`}</span> : null}
      </span>
    </span>,
    <span className="pair">
      <b>{noBuy
        ? <span className="muted" title="No buy of this token is recorded: it came in some other way, or before RayTrack's record">no buy on record</span>
        : <Money value={r.capital_usd} state="not_measured"
                 missing="no buy of it could be priced — the quantities are exact, the cost is not" />}</b>
      {!noBuy && <span>{`${num(r.buys)} buy${r.buys === 1 ? "" : "s"}`}</span>}
    </span>,
    <span className="pair" title={r.sold_more_than_bought
      ? "It sold more than its recorded buys: some of it was held before RayTrack's record, so no share is claimed"
      : "Of the quantity it bought"}>
      <b>{sold ?? <span className="muted">—</span>}</b>
      <span>{`${num(r.sells)} sell${r.sells === 1 ? "" : "s"}`}</span>
    </span>,
    open
      ? <span className="pair" title={verified ? undefined
          : "The holding is not verified from a balance read: the open part is valued as if still held"}>
          <b><Money value={r.total_pnl_usd} tone state={r.price_state}
                    missing="no stored price for what it still holds" /></b>
          <span>{r.realised_usd != null && r.sells ? `realised ${usd(r.realised_usd)}`
                 : verified ? "open" : "if still held"}</span>
        </span>
      : <span className="pair">
          <b><Money value={r.realised_usd} tone state={r.realised_state}
                    missing="no sell of it could be priced" /></b>
          {r.roi_pct != null && <span>{pct(r.roi_pct)}</span>}
        </span>,
    r.hold_seconds != null ? dur(r.hold_seconds) : <span className="muted">—</span>,
  ];
}

export function RecentPlays({ chain, p, verified }: {
  chain: string; p: Intel["plays"] | undefined; verified: boolean;
}) {
  const [shown, setShown] = useState(PLAYS_STEP);
  const rows = p?.rows ?? [];
  if (!rows.length) return null;
  const total = p?.total ?? rows.length;
  const visible = rows.slice(0, shown);
  return (
    <Panel title="Recent plays"
           note={`${num(visible.length)} of the ${num(total)} tokens it traded, latest trade first: each one whole, not trade by trade.`}
           actions={shown < rows.length
             ? <button type="button" className="ghost tiny" onClick={() => setShown((n) => n + PLAYS_STEP)}>
                 Show {num(Math.min(PLAYS_STEP, rows.length - shown))} more
               </button>
             : undefined}>
      <div className="wd-rows">
        <Table variant="cards" head={PLAYS_HEAD} align={PLAYS_ALIGN}
               rows={visible.map((r) => playRow(chain, r, verified))} />
      </div>
    </Panel>
  );
}

export function Outcomes({ chain, o: stored, order, onOrder, address }: {
  chain: string; o: Intel["outcomes"]; order: string;
  onOrder: (v: string) => void; address?: string;
}) {
  // The custom query: since when, a capital floor, how many, the order.
  // Off by default (the page's own list, in P&L order); any choice asks
  // the server for that slice -- an order too, so By ROI re-sorts this
  // table and never the page's Wins & losses above.
  const [period, setPeriod] = useState("all");
  const [minCap, setMinCap] = useState("");
  const [limit, setLimit] = useState("10");
  const [q, setQ] = useState<Intel["outcomes"] | null>(null);
  const custom = period !== "all" || !!minCap || limit !== "10" || order !== "pnl";
  useEffect(() => {
    if (!custom || !address) { setQ(null); return; }
    const days: Record<string, number> = { "7d": 7, "30d": 30, "90d": 90 };
    const p = new URLSearchParams({ order, limit });
    if (days[period]) p.set("since", String(Math.floor(Date.now() / 1000) - days[period] * 86400));
    if (minCap) p.set("min_capital", minCap);
    api.get<Intel["outcomes"]>(`/wallets/${chain}/${address}/outcomes?${p}`)
      .then(setQ).catch(() => setQ(null));
  }, [custom, period, minCap, limit, order, chain, address]);
  const o = (custom && q) ? q : stored;
  // One column set for both tables, from either's caps.
  const mc = hasMc([...(o.wins ?? []), ...(o.losses ?? [])]);
  return (
    <Panel
      title="Every win and loss"
      note={o.note}
      actions={
        <span className="row">
          <select value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Realised since">
            <option value="all">all time</option>
            <option value="7d">last 7d</option>
            <option value="30d">last 30d</option>
            <option value="90d">last 90d</option>
          </select>
          <select value={minCap} onChange={(e) => setMinCap(e.target.value)} aria-label="Minimum capital">
            <option value="">any size</option>
            <option value="100">$100+ in</option>
            <option value="1000">$1K+ in</option>
            <option value="10000">$10K+ in</option>
          </select>
          <select value={limit} onChange={(e) => setLimit(e.target.value)} aria-label="How many">
            <option value="5">top 5</option>
            <option value="10">top 10</option>
            <option value="20">top 20</option>
          </select>
          <span className="tabs">
            {[["pnl", "By PnL"], ["roi", "By ROI"], ["capital", "By capital"]].map(([v, l]) => (
              <button key={v} className={order === v ? "active" : ""}
                      onClick={() => onOrder(v)}>{l}</button>
            ))}
          </span>
        </span>
      }
    >
      <h4 className="ok">Wins</h4>
      <Table dense head={outcomeHead(mc)} align={outcomeAlign(mc)}
             rows={(o.wins ?? []).map((r) => outcomeRow(chain, r, mc))}
             empty="No position has been sold at a profit that could be priced." />
      <h4 className="bad">Losses</h4>
      <Table dense head={outcomeHead(mc)} align={outcomeAlign(mc)}
             rows={(o.losses ?? []).map((r) => outcomeRow(chain, r, mc))}
             empty="No position has been sold at a loss that could be priced." />
    </Panel>
  );
}

export function TokenPerformance({ chain, t, onReplay, actions }: {
  chain: string; t: Intel["token_performance"];
  onReplay: (token: string) => void; actions?: React.ReactNode;
}) {
  return (
    <Panel title="Token performance"
           note="Every token this wallet has a recorded trade in."
           actions={actions}>
      <Table
        dense
        head={["Token", "Status", "Buys", "Sells", "Capital", "Realised",
               "Unrealised", "Total", "ROI", "First buy", "Last sell", "Held"]}
        onRow={(i) => onReplay((t.rows ?? [])[i].token)}
        rows={(t.rows ?? []).map((r: TokenRow) => [
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          <Badge tone={r.status === "CLOSED" ? "muted" : r.status === "OPEN" ? "ok" : "info"}>
            {r.status.toLowerCase()}
          </Badge>,
          num(r.buys), num(r.sells),
          <Money value={r.capital_usd} />,
          <Money value={r.realised_usd} tone state={r.realised_state}
                 missing="nothing sold, or no sell could be priced" />,
          r.status === "CLOSED" || r.status === "TRANSFERRED"
            ? <span className="muted" title={r.status === "TRANSFERRED"
                ? "Sent to another wallet, not sold: nothing is held here, so there is nothing to mark"
                : "Nothing is held, so there is nothing to mark"}>—</span>
            : <Money value={r.unrealised_usd} tone state={r.price_state}
                     missing="no stored price for this token" />,
          <Money value={r.total_pnl_usd} tone />,
          r.roi_pct != null ? pct(r.roi_pct) : "—",
          r.first_buy_ts ? `${ago(r.first_buy_ts)} ago` : "—",
          r.last_sell_ts ? `${ago(r.last_sell_ts)} ago` : "—",
          dur(r.hold_seconds),
        ])}
        empty="No recorded trade for this wallet."
      />
    </Panel>
  );
}

// ----------------------------------------------------------------- ledger --

export function TradeLedger({ chain, t, filters, actions }: {
  chain: string; t: Intel["trades"]; filters?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <Panel
      title="Trade activity"
      note="Actual buys and sells, with what the position looked like around each."
      actions={actions}
    >
      {filters}
      <Table
        dense
        head={["When", "Action", "Token", "Amount", "USD", "Price", "MC",
               "Position after", "Realised", "Venue", "Tx"]}
        rows={(t.rows ?? []).map((r: TradeRow) => [
          <span title={stamp(r.ts)}>{ago(r.ts)} ago</span>,
          <Badge tone={r.side === "buy" ? "ok" : "warn"}>{r.action}</Badge>,
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          num(r.qty, r.qty < 10 ? 4 : 0),
          <Money value={r.usd} state="not_measured"
                 missing={r.usd_basis === "unpriced_payment"
                   ? "paid in a token nothing would price — the quantity is exact, the cost is not"
                   : "no price was available for this trade"} />,
          r.price_usd != null ? `$${r.price_usd.toPrecision(3)}` : "—",
          <Cap value={r.mcap_usd} basis={r.mcap_basis} kind={r.mcap_kind} />,
          num(r.position_after, r.position_after < 10 ? 4 : 0),
          r.side === "sell"
            ? <Money value={r.realised_usd} tone
                     missing="this sell could not be valued" />
            : <span className="muted" title="A buy realises nothing — it moves cost, not profit">—</span>,
          r.venue ?? <span className="muted">—</span>,
          r.tx_hash
            ? (explorer(chain, "tx", r.tx_hash)
                ? <a href={explorer(chain, "tx", r.tx_hash)!} target="_blank"
                     rel="noreferrer" className="mono small">{short(r.tx_hash, 4, 4)}</a>
                : <code className="mono small">{short(r.tx_hash, 4, 4)}</code>)
            : "—",
        ])}
        empty="No trade recorded for this wallet."
      />
      {t.truncated && (
        <p className="muted small">
          This wallet has more recorded trades than the ledger reads in one
          pass. The oldest are kept, because the accounting replays forward.
        </p>
      )}
    </Panel>
  );
}


// ------------------------------------------------------- freshie / dormant --

export function FreshieEvidence({ chain, f }: { chain: string; f: Intel["freshie"] }) {
  const g = f as Record<string, any>;
  return (
    <Panel title="Fresh wallet evidence"
           note={String(g.why ?? "")}
           actions={<Badge tone={f.applies ? "warn" : "muted"}>
             {f.applies ? "labelled fresh" : "not labelled fresh"}
           </Badge>}>
      <Table
        dense
        head={["What", "When", "Detail"]}
        rows={[
          ["First observed by RayTrack", g.first_observed ? stamp(g.first_observed) : "—", "the first sighting"],
          ["First transaction", g.first_transaction ? stamp(g.first_transaction) : "—",
           // A basis nobody recorded is UNKNOWN, not "not read" -- the
           // page has no idea whether anybody tried.
           g.first_transaction_basis ?? STATE_WORD.unknown],
          ["First funding", g.first_funding?.ts ? stamp(g.first_funding.ts) : "—",
           g.first_funding ? (
             <span>
               <WalletLink chain={chain} address={g.first_funding.src} />
               {" "}{usd(g.first_funding.usd)}
               {g.first_funding.is_exchange ? <Badge tone="muted">exchange</Badge> : null}
             </span>
           ) : "no funding edge recorded"],
          ["First token interaction",
           g.first_token_interaction?.ts ? stamp(g.first_token_interaction.ts) : "—",
           g.first_token_interaction
             ? <TokenLink chain={chain} token={g.first_token_interaction.token} symbol={null} />
             : "none recorded"],
          ["First buy", g.first_buy?.ts ? stamp(g.first_buy.ts) : "—",
           g.first_buy ? (
             <span>
               <TokenLink chain={chain} token={g.first_buy.token} symbol={g.first_buy.symbol} />
               {" "}{usd(g.first_buy.usd)} · {num(g.first_buy.qty)} tokens
             </span>
           ) : "no buy recorded"],
          ["Wallet age at first buy", dur(g.wallet_age_at_first_buy), "how new it was when it bought"],
          ["Funding → first trade", dur(g.funding_to_first_trade_seconds),
           "how long the money sat before it was used"],
        ]}
      />
      {!!(g.subsequent ?? []).length && (
        <>
          <h4>What it did next</h4>
          <ul className="timeline">
            {(g.subsequent ?? []).map((e: any, i: number) => (
              <li key={i} className={e.side}>
                <span className="t-when">{stamp(e.ts)}</span>
                <span className="t-kind">{e.side}</span>
                <TokenLink chain={chain} token={e.token} symbol={e.symbol} />
                <span>{usd(e.usd)}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}

export function DormantEvidence({ chain, d }: { chain: string; d: Intel["dormant"] }) {
  const g = d as Record<string, any>;
  if (!d.applies) {
    return (
      <Panel title="Dormancy evidence">
        <p className="empty">{String(g.why ?? "No dormancy assessment recorded.")}</p>
      </Panel>
    );
  }
  return (
    <Panel title="Dormancy evidence" note={String(g.note ?? "")}
           actions={<Badge tone="warn">{String(g.classification ?? "dormant").toLowerCase()}</Badge>}>
      <div className="dormancy-line">
        <span><b>Last active</b><br />{g.last_active ? stamp(g.last_active) : "—"}</span>
        <span className="arrow">↓</span>
        <span><b>Quiet for</b><br />{dur(g.gap_seconds)}</span>
        <span className="arrow">↓</span>
        <span><b>Reactivated</b><br />{g.reactivated_at ? stamp(g.reactivated_at) : "—"}</span>
        <span className="arrow">↓</span>
        <span>
          <b>First buy back</b><br />
          {/* Both dormancy paths: the alert's (token, buy_usd) and the one
              reconstructed from history (first_buy). Only the first was read,
              so a reconstructed wallet always showed "—" here. */}
          {(g.reactivation?.token ?? g.reactivation?.first_buy?.token) ? (
            <>
              <TokenLink chain={chain}
                         token={g.reactivation.token ?? g.reactivation.first_buy.token}
                         symbol={g.reactivation.symbol ?? g.reactivation.first_buy?.symbol} />{" "}
              {usd(g.reactivation.buy_usd ?? g.reactivation.first_buy?.usd ?? null)}
              {g.reactivation?.delay_to_buy_seconds != null && (
                <span className="muted small"> · {g.reactivation.delay_to_buy_seconds < 60
                  ? "bought on waking" : `${dur(g.reactivation.delay_to_buy_seconds)} after waking`}</span>
              )}
            </>
          ) : <span className="muted">no buy recorded after waking</span>}
        </span>
      </div>
      {(() => {
        const o = g.reentry_outcome;
        const mc = g.reactivation?.mcap ?? o?.entry_mcap;
        return (
          <div className="fin-line">
            <span className="fin-kv"><span className="muted">Entry MC</span> <b>
              {mc != null ? usd(mc) : <span className="muted">not recorded</span>}</b></span>
            {o ? (
              <>
                <span className="fin-kv"><span className="muted">Put in</span> <b>{o.invested_usd != null ? usd(o.invested_usd) : "cost unknown"}</b></span>
                <span className="fin-kv"><span className="muted">Realised</span> <b className={(o.realised_usd ?? 0) >= 0 ? "ok" : "bad"}>{o.realised_usd != null ? usd(o.realised_usd) : "unknown"}</b></span>
                <span className="fin-kv"><span className="muted">Unrealised</span> <b className={(o.unrealised_usd ?? 0) >= 0 ? "ok" : "bad"}>{o.unrealised_usd != null ? usd(o.unrealised_usd) : o.open ? "unpriced" : "closed"}</b></span>
                <span className="fin-kv"><span className="muted">Return</span> <b className={(o.roi_pct ?? 0) >= 0 ? "ok" : "bad"}>{o.roi_pct != null ? pct(o.roi_pct) : "not measurable"}</b></span>
                <span className="fin-kv"><span className="muted">{num(o.buys)}b / {num(o.sells)}s · {o.open ? "open" : "closed"}</span></span>
              </>
            ) : (
              <span className="muted small">No position in the re-entry token is in RayTrack's ledger, so its return is not known.</span>
            )}
          </div>
        );
      })()}
      {g.reentry_method && <p className="small muted" style={{ margin: "2px 0 8px" }}>{String(g.reentry_method)}</p>}
      <div className="stats tight">
        <Stat label="Its usual gap" value={dur(g.median_gap_seconds)}
              hint="median between this wallet's own wakings" />
        <Stat label="Its longest gap" value={dur(g.max_gap_seconds)} />
        <Stat label="Ratio" value={g.gap_ratio != null ? `${Number(g.gap_ratio).toFixed(1)}×` : "—"}
              hint="this silence against its own median" />
        <Stat label="Confidence"
              value={g.confidence != null ? `${(Number(g.confidence) * 100).toFixed(0)}%` : "not assessed"} />
        <Stat label="Active days (90d)" value={num(g.active_days_90d)} />
        <Stat label="Trades during the gap" value={num(g.trades_in_gap)}
              hint="trading during the silence disqualifies dormancy" />
      </div>
      <div className="grid two">
        <div>
          <h4>During the quiet period</h4>
          <Table
            dense
            head={["When", "What", "Detail"]}
            rows={[
              /* THE SERVER SAYS WHICH WAY. This compared `f.dst` with
                 `d.address`, and `d` is the DORMANCY object -- it has no
                 address on it -- so the test was false on every row and
                 every funding edge read "out to", with the wallet's own
                 address printed as the counterparty on the inbound ones.
                 Being funded during a quiet period and sending money out
                 during one say opposite things about the silence. */
              ...(g.during_funding ?? []).map((f: any) => [
                stamp(f.ts), "funding",
                <span>
                  {f.direction === "in" ? "in from " : "out to "}
                  <WalletLink chain={chain}
                              address={f.counterparty ?? f.src ?? f.dst} />
                  {" "}{usd(f.usd)}
                </span>,
              ]),
              ...(g.during_transfers ?? []).map((t: any) => [
                stamp(t.ts), t.kind ?? "transfer",
                <TokenLink chain={chain} token={t.token} symbol={null} />,
              ]),
            ]}
            empty="Nothing recorded during the silence — which is what a real dormancy looks like."
          />
        </div>
        <div>
          <h4>After it woke up</h4>
          <Table
            dense
            head={["When", "Side", "Token", "USD"]}
            rows={(g.after ?? []).map((e: any) => [
              stamp(e.ts), e.side,
              <TokenLink chain={chain} token={e.token} symbol={e.symbol} />,
              usd(e.usd),
            ])}
            empty="No trade recorded after the alert."
          />
        </div>
      </div>
    </Panel>
  );
}

// ---------------------------------------------------------------- inflows --

export function Inflows({ chain, i }: { chain: string; i: Intel["inflows"] }) {
  const s = i.summary ?? {};
  return (
    <Panel title="Airdrops, claims and transfers in"
           note={i.note ?? i.why}>
      {i.state === "not_measured" ? (
        <p className="empty">{i.why}</p>
      ) : (
        <>
          <div className="stats tight">
            <Stat label="Free value received"
                  value={<Money value={s.free_value_received_usd as number} />}
                  hint={`${num(s.free_events as number)} airdrops, claims or mints`} />
            <Stat label="Free assets now"
                  value={<Money value={s.free_value_now_usd as number} />}
                  hint={s.free_unpriced_count
                    ? `${num(s.free_unpriced_count as number)} could not be priced` : undefined} />
            <Stat label="Transferred in"
                  value={<Money value={s.transferred_in_usd as number} />}
                  hint="origin not established — not counted as free value" />
            <Stat label="Realised from unbacked"
                  value={<Money value={s.realised_from_unbacked_usd as number} />}
                  hint="proceeds from tokens whose cost was never known" />
          </div>
          <Table
            dense
            head={["When", "Type", "Token", "Amount", "Value then", "Value now",
                   "Counterparty", "Why", "Tx"]}
            rows={(i.rows ?? []).map((r) => [
              <span title={stamp(r.ts)}>{ago(r.ts)} ago</span>,
              <Badge tone={r.kind === "airdrop" ? "info"
                : r.direction === "out" ? "muted" : "warn"}>
                {r.kind.replace(/_/g, " ")}
              </Badge>,
              <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
              num(r.amount, 0),
              <Money value={r.value_at_event_usd} missing="nothing priced it at the time" />,
              <Money value={r.current_value_usd} state={r.price_state}
                     missing="no stored price" />,
              r.counterparty ? <WalletLink chain={chain} address={r.counterparty} /> : "—",
              <span className="muted small">{r.why}</span>,
              r.tx_hash && explorer(chain, "tx", r.tx_hash)
                ? <a href={explorer(chain, "tx", r.tx_hash)!} target="_blank"
                     rel="noreferrer" className="mono small">{short(r.tx_hash, 4, 4)}</a>
                : "—",
            ])}
            empty="No transfer recorded."
          />
          {!!(i as { dust_hidden?: number }).dust_hidden && (
            <p className="muted small" style={{ margin: "6px 0 0" }}>
              {num((i as { dust_hidden?: number }).dust_hidden ?? 0)} transfers under $10 not listed — dust
              and spam airdrops. Their value is still in the totals above.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}

// -------------------------------------------------------------- behaviour --

export function Behaviour({ b }: { b: Intel["behaviour"] }) {
  const e = b.entry, x = b.exit, s = b.size;
  // Size and conviction (metrics): "$100 10x is not $20,000 3x", so how big
  // it buys and sells sits beside how it enters and exits, in these same two
  // panels. An unpriced trade has no size and is counted apart, never as $0.
  const p90 = (d?: { p90: number | null; max: number | null }) =>
    d && (d.p90 != null || d.max != null)
      ? `p90 ${d.p90 != null ? usd(d.p90) : "—"} · max ${d.max != null ? usd(d.max) : "—"}`
      : undefined;
  return (
    <div className="grid two">
      <Panel title="Entry behaviour" note={e.note}>
        <div className="stats tight">
          <Stat label="Median entry MC" value={<Money value={e.median_mcap} />}
                hint={`over ${num(e.measured)} positions with a known cap`} />
          <Stat label="Average entry MC" value={<Money value={e.avg_mcap} />} />
          <Stat label="Median liquidity" value={<Money value={e.median_liquidity} />} />
          <Stat label="Median position" value={<Money value={e.median_position_usd} />} />
          <Stat label="Average position" value={<Money value={e.avg_position_usd} />} />
          {s && (<>
            <Stat label="Median buy" value={<Money value={s.buy_usd.median} />}
                  hint={`avg ${s.buy_usd.avg != null ? usd(s.buy_usd.avg) : "—"} · ${num(s.buy_usd.n)} priced buys${s.unpriced_buys ? `, ${num(s.unpriced_buys)} unpriced` : ""}`} />
            <Stat label="Largest buys" value={p90(s.buy_usd) ?? "—"} />
            <Stat label="Buys per position"
                  value={s.avg_buys_per_position != null ? s.avg_buys_per_position.toFixed(1) : "—"}
                  hint={s.scaled_in_pct != null ? `${s.scaled_in_pct.toFixed(0)}% of ${num(s.positions)} completed positions scaled in` : "scaling in"} />
          </>)}
        </div>
        {s && (
          <Table
            dense
            head={["Position size", "Positions", "Share", "Realised", "Median return"]}
            rows={Object.values(s.bands ?? {}).map((v) => [
              v.ceiling_usd != null ? `${usd(v.floor_usd)}–${usd(v.ceiling_usd)}` : `${usd(v.floor_usd)}+`,
              num(v.count),
              v.pct != null ? `${v.pct.toFixed(0)}%` : "—",
              v.graded ? <Money value={v.realised_usd} tone /> : <span className="muted" title="No completed position in this band has a known result.">—</span>,
              v.median_return_pct != null ? pct(v.median_return_pct) : "—",
            ])}
            empty="No completed position has a known size."
          />
        )}
        <Table
          dense
          head={["Bought below", "Positions", "Share"]}
          rows={Object.entries(e.bands ?? {}).map(([k, v]) => [
            `$${k.toUpperCase()} market cap`,
            num(v.count),
            v.pct != null ? `${v.pct.toFixed(0)}%` : "—",
          ])}
          empty="No entry market cap is recorded."
        />
      </Panel>
      <Panel title="Exit behaviour" note={x.note}>
        <div className="stats tight">
          <Stat label="Median hold" value={dur(x.median_hold_seconds)} />
          <Stat label="Average hold" value={dur(x.avg_hold_seconds)} />
          <Stat label="Median exit MC" value={<Money value={x.median_exit_mcap} />} />
          <Stat label="Typical multiple"
                value={x.typical_multiple != null ? `${x.typical_multiple.toFixed(2)}×` : "—"}
                hint={`over ${num(x.multiples_measured)} priced round trips`} />
          <Stat label="Average sell size"
                value={x.avg_sell_share != null ? `${(x.avg_sell_share * 100).toFixed(0)}%` : "—"}
                hint="share of the position sold each time" />
          <Stat label="Full exits" value={num(x.full_exits)}
                hint={`${num(x.partial_exits)} positions partly sold`} />
          <Stat label="Largest position" value={<Money value={x.largest_position_usd} />} />
          {s && (<>
            <Stat label="Median sell" value={<Money value={s.sell_usd.median} />}
                  hint={`avg ${s.sell_usd.avg != null ? usd(s.sell_usd.avg) : "—"} · ${num(s.sell_usd.n)} priced sells${s.unpriced_sells ? `, ${num(s.unpriced_sells)} unpriced` : ""}`} />
            <Stat label="Largest sells" value={p90(s.sell_usd) ?? "—"} />
            <Stat label="Sells per position"
                  value={s.avg_sells_per_position != null ? s.avg_sells_per_position.toFixed(1) : "—"}
                  hint={s.scaled_out_pct != null ? `${s.scaled_out_pct.toFixed(0)}% scaled out over several sells` : "scaling out"} />
          </>)}
        </div>
        <Table
          dense
          head={["Exited at or above", "Positions"]}
          rows={Object.entries(x.ladder ?? {}).map(([k, v]) => [k, num(v)])}
          empty="No round trip could be priced on both sides."
        />
      </Panel>
    </div>
  );
}

// ------------------------------------------------- funding, relationships --

export function Funding({ chain, f, r }: {
  chain: string; f: Intel["funding"]; r: Intel["relationships"];
}) {
  return (
    <div className="grid two">
      <Panel title="Funding" note={f.note ?? f.why}>
        {f.state === "not_measured" ? (
          <p className="empty">{f.why}</p>
        ) : (
          <Table
            dense
            head={["Direction", "Counterparty", "Transfers", "Amount", "USD",
                   "First", "Last", "What it is"]}
            rows={(f.counterparties ?? []).map((c) => [
              <Badge tone={c.direction === "in" ? "info" : "muted"}>{c.direction}</Badge>,
              <span>
                <WalletLink chain={chain} address={c.wallet} />
                {c.is_exchange && <Badge tone="muted">exchange</Badge>}
                {(c.labels ?? []).map((l) => (
                  <Badge key={l.label} tone="muted" title={`per ${l.source}`}>{l.label}</Badge>
                ))}
              </span>,
              num(c.transfers),
              `${num(c.amount, 2)} ${c.assets.join("/")}`,
              <span title={c.usd_partial ? "Some of these transfers could not be valued" : undefined}>
                <Money value={c.usd} />{c.usd_partial ? <i className="muted"> ~</i> : null}
              </span>,
              `${ago(c.first_seen)} ago`,
              `${ago(c.last_seen)} ago`,
              <span className="muted small">{c.relationship}</span>,
            ])}
            empty="No funding edge recorded."
          />
        )}
      </Panel>
      <Panel title="Relationships" note={r.note}>
        <Table
          dense
          head={["Wallet", "Mechanism", "Strength", "Confidence", "Last seen"]}
          rows={(r.rows ?? []).map((x) => [
            <WalletLink chain={chain} address={x.wallet} />,
            x.kind.replace(/_/g, " "),
            x.score?.toFixed(2) ?? "—",
            <Badge tone={x.confidence === "strong" ? "warn" : "muted"}>{x.confidence}</Badge>,
            x.last_seen ? `${ago(x.last_seen)} ago` : "—",
          ])}
          empty="No observed relationship. Common ownership is never claimed."
        />
        {!!(r.shared_activity ?? []).length && (
          <>
            <h4>Shared activity</h4>
            <Table
              dense
              head={["Wallet", "Tokens in common", "Last seen"]}
              rows={(r.shared_activity ?? []).map((s) => [
                <WalletLink chain={chain} address={s.wallet} />,
                num(s.tokens),
                `${ago(s.last_seen)} ago`,
              ])}
            />
            <p className="muted small">
              Seen on the same tokens. That is shared activity, not ownership —
              a busy launch puts hundreds of unrelated wallets in this table.
            </p>
          </>
        )}
      </Panel>
    </div>
  );
}

// ------------------------------------------------------------------ alerts --

export function AlertHistory({ chain, a, from }: {
  chain: string; a: Intel["alerts"]; from?: string;
}) {
  // The cards it raised as a TRACKED wallet, in this same slot (the layout is
  // the owner's; nothing is added beside it). They live in their own ledger,
  // so this panel told a tracked wallet's page "never been on an alert"
  // while the owner held its BUY card.
  const tr = a.tracked;
  const trRows = tr?.rows ?? [];
  return (
    <Panel
      title="Alert history"
      note={a.note}
      actions={(a.by_type ?? []).map((t) => (
        <Badge key={t.alert_type} tone="muted">{t.alert_type} · {t.n}</Badge>
      ))}
    >
      <h4 className="ta-sub">
        As a tracked wallet{tr ? ` · ${num(tr.total)} card${tr.total === 1 ? "" : "s"}` : ""}
        {tr && tr.total > 0 && <> · <Link to={tr.link}>All in Tracked Alerts →</Link></>}
      </h4>
      {tr === null || tr === undefined
        ? <p className="muted small">Its tracked-wallet cards could not be read.</p>
        : (
          <Table
            dense
            head={["When", "Card", "Token", "Size", "MC", "Room", "Status"]}
            rows={trRows.map((r) => [
              <span title={stamp(r.created_at)}>{ago(r.created_at)} ago</span>,
              <Badge tone={r.group === "entry" ? "ok" : r.group === "exit" ? "bad" : "info"}>
                {r.kind_label}
              </Badge>,
              <TokenLink chain={r.chain} token={r.token} symbol={r.symbol} />,
              r.kind === "multiple" ? <span className="muted">—</span>
                : r.usd === null ? <span className="muted" title="never $0">unpriced</span>
                : usd(r.usd),
              usd(r.mcap_usd),
              r.room_label,
              r.sent ? <Badge tone="ok">Sent</Badge>
                : <span title={r.status}><Badge tone="warn">Not sent</Badge> <span className="muted small">{r.why ?? r.status}</span></span>,
            ])}
            empty="No tracked-wallet card recorded for it. Cards are recorded from this release on."
          />
        )}
      <h4 className="ta-sub">On watched-token alerts</h4>
      <Table
        dense
        head={["When", "Type", "Token", "Bought", "MC at alert", "Signal",
               "Peak", "Outcome"]}
        rows={(a.rows ?? []).map((r) => [
          <Link to={`/admin/alerts/${r.id}${from ? `?from=${encodeURIComponent(from)}` : ""}`}>
            {ago(r.triggered_at)} ago
          </Link>,
          <Badge tone="info">{r.alert_type}</Badge>,
          <TokenLink chain={chain} token={r.token} symbol={r.symbol} />,
          <Money value={r.buy_usd} />,
          <Cap value={r.trigger_mcap} basis="the reading taken when the alert fired" />,
          r.signal_score != null ? r.signal_score.toFixed(0) : <span className="muted">—</span>,
          r.peak_roi_pct != null ? pct(r.peak_roi_pct as number) : <span className="muted">not measured</span>,
          r.outcome_pct != null
            ? <span className={(r.outcome_pct as number) >= 0 ? "ok" : "bad"}
                    title={`at ${r.outcome_horizon}`}>{pct(r.outcome_pct as number)}</span>
            : <span className="muted">pending</span>,
        ])}
        empty="No watched-token alert has named this wallet."
      />
    </Panel>
  );
}

// --------------------------------------------------------------- coverage --

// v35. The one control that can spend provider calls from this page, and only
// because a person pressed it: the GETs stay stored reads. The server dedupes,
// so a second press is the same job, not a second backfill.
function BackfillButton({ chain, address }: { chain: string; address: string }) {
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<string | null>(null);
  const go = async () => {
    setBusy(true);
    try {
      const r = await api.post<{ state: string; why?: string; requeued?: boolean }>(
        `/wallets/${chain}/${address}/backfill`, {});
      setSaid(r.requeued === false && r.why ? r.why
        : `${r.state.toLowerCase()} — this page fills in as the history arrives`);
    } catch (e) {
      setSaid(`could not queue: ${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="muted small">
      <button className="btn small" disabled={busy} onClick={go}
              title="Read this wallet's past from a provider: bounded, one job, priority 1">
        {busy ? "Queueing…" : "Backfill history"}
      </button>{said ? ` ${said}` : ""}
    </span>
  );
}

export function Coverage({ c, chain, address }: {
  c: Intel["coverage"]; chain: string; address: string;
}) {
  return (
    <Panel title="Data coverage" note={c.note}
           actions={<BackfillButton chain={chain} address={address} />}>
      <Table
        dense
        head={["What", "State", "What we actually hold"]}
        rows={Object.entries(c.components ?? {}).map(([k, v]) => [
          <b>{k.replace(/_/g, " ")}</b>,
          <Measured state={v.state} />,
          <span className="muted small">{v.detail}</span>,
        ])}
      />
      <div className="stats tight">
        <Stat label="Last indexed event"
              value={c.last_indexed_event ? `${ago(c.last_indexed_event)} ago` : "—"} />
        <Stat label="Ledger" value={c.ledger_truncated ? "truncated" : "complete"}
              hint={c.ledger_truncated
                ? "this wallet has more trades than one pass reads"
                : "every recorded trade was replayed"} />
        <Stat label="Coverage mode" value={c.coverage_mode.replace(/_/g, " ")} />
      </div>
      {!!(c.gaps ?? []).length && (
        <ul className="gap-list">
          {c.gaps.map((g) => <li key={g}>{g}</li>)}
        </ul>
      )}
    </Panel>
  );
}

// --------------------------------------------------------------- activity --

export function Activity({ chain, a, kind, onKind }: {
  chain: string; a: Intel["activity"]; kind: string; onKind: (k: string) => void;
}) {
  return (
    <Panel
      title="Everything, on one clock"
      note="Trades, transfers, funding and alerts together."
      actions={
        <select value={kind} onChange={(e) => onKind(e.target.value)}
                aria-label="Filter activity">
          <option value="">every kind</option>
          {ACTIVITY_KINDS.map((k) => (
            <option key={k} value={k}>{k.toLowerCase()}</option>
          ))}
        </select>
      }
    >
      <ul className="timeline">
        {(a.rows ?? []).map((e: ActivityRow, i) => (
          <li key={i} className={e.kind.toLowerCase()}>
            <span className="t-when" title={stamp(e.ts)}>{ago(e.ts)} ago</span>
            <span className="t-kind">{e.kind.toLowerCase()}</span>
            {e.token ? (
              <TokenLink chain={chain} token={e.token} symbol={e.symbol} />
            ) : e.symbol ? <span>{e.symbol}</span> : null}
            {e.amount != null && <span className="muted">{num(e.amount, 0)}</span>}
            {e.usd != null && <span>{usd(e.usd)}</span>}
            <span className="muted">{e.detail}</span>
            {e.counterparty && <WalletLink chain={chain} address={e.counterparty} />}
            {e.alert_id ? <Link to={`/admin/alerts/${e.alert_id}`}>open alert</Link> : null}
          </li>
        ))}
        {!(a.rows ?? []).length && (
          <li className="empty">Nothing recorded for this wallet yet.</li>
        )}
      </ul>
    </Panel>
  );
}

function share(l: { value: number | null; why: string; sample: number }) {
  return l.value == null
    ? <span className="muted" title={l.why}>{l.why || "not measured"}</span>
    : <span>{(l.value * 100).toFixed(0)}% <span className="muted">of {l.sample}</span></span>;
}

/** Part 24: how it trades, beside the entry/exit behaviour. No score. */
export function WalletDNAPanel({ d }: { d?: import("../lib/walletintel").WalletDNA }) {
  if (!d) return null;
  return (
    <Panel title="Wallet DNA" note={d.note}>
      <div className="stats tight">
        <Stat label="Builds positions (DCA)" value={share(d.dca_share)}
              hint="share of positions bought in more than one buy" />
        <Stat label="Sells in parts" value={share(d.partial_exit_share)}
              hint="of positions it has sold from, the share still partly held" />
        <Stat label="Re-entries" value={num(d.reentries.value)}
              hint="buys of a token after selling out of it" />
        <Stat label="Concentration"
              value={d.concentration.value == null
                ? <span className="muted">{d.concentration.why}</span>
                : `${(d.concentration.value * 100).toFixed(0)}% in one`}
              hint="largest open position's cost over all open cost" />
        <Stat label="Recent activity"
              value={`${num(d.recent.trades_7d)} / ${num(d.recent.trades_30d)}`}
              hint="trades in the last 7 / 30 days" />
        <Stat label="Chains" value={d.chains.map((c) => `${c.chain} ${c.trades}`).join(" · ") || "—"} />
        <Stat label="Funding"
              value={d.funding.edges
                ? `${num(d.funding.edges)} in · ${num(d.funding.from_exchange)} from exchanges`
                : <span className="muted">no funding recorded</span>} />
        <Stat label="Launchpads" value={<span className="muted">{d.launchpads.why}</span>} />
      </div>
    </Panel>
  );
}

/** Part 25: the latest activity against its own baseline. */
export function BehaviourChangePanel({ b }: { b?: import("../lib/walletintel").BehaviourChange }) {
  if (!b) return null;
  return (
    <Panel title="Behaviour change" note={b.note}>
      {b.changes.length ? (
        <Table
          dense
          head={["What changed", "Baseline", "Now", "Deviation", "Sample", "When"]}
          rows={b.changes.map((c) => [
            c.kind, c.baseline, c.current, <b key="d">{c.deviation}</b>,
            num(c.sample), `${ago(c.ts)} ago`,
          ])}
        />
      ) : (
        <p className="muted">{b.why}</p>
      )}
    </Panel>
  );
}

/** Part 27: repeated timing, labelled as an observed pattern -- nothing more. */
export function LeaderFollowerPanel({ chain, l }: {
  chain: string; l?: import("../lib/walletintel").LeaderFollower;
}) {
  if (!l) return null;
  const rows = [
    ...l.followers.map((r) => ({ ...r, dir: "follows it" })),
    ...l.leaders.map((r) => ({ ...r, dir: "it follows" })),
  ];
  return (
    <Panel title="Leader / follower" note={l.note}>
      <Table
        dense
        head={["Wallet", "Pattern", "Shared tokens", "Median delay", "Consistency"]}
        rows={rows.map((r) => [
          <WalletLink key="w" chain={chain} address={r.wallet} from="Leader/follower" />,
          <span key="p">{r.dir} <span className="muted">· observed</span></span>,
          num(r.shared_tokens), dur(r.median_delay_s),
          r.consistency != null ? `${(r.consistency * 100).toFixed(0)}%` : "—",
        ])}
        empty={`No wallet repeated the timing on ${l.min_shared}+ of the ${l.tokens_examined} tokens examined.`}
      />
    </Panel>
  );
}



/**
 * P&L for a period or a custom range (.171). One summary instead of a grid of
 * cards plus an eight-row table: the known figures are shown, and what the
 * ledger cannot measure is said once, in a sentence.
 */
export function PnlPanel({ chain, address, p, horizon, onHorizon }: {
  chain: string; address: string; p: Intel["performance"];
  horizon: string; onHorizon: (h: string) => void;
}) {
  const [custom, setCustom] = useState(false);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [win, setWin] = useState<import("../lib/walletintel").PnlWindow | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    if (!from) return;
    setBusy(true); setErr(null);
    try {
      const q = new URLSearchParams({ since: String(Math.floor(new Date(from).getTime() / 1000)) });
      if (to) q.set("until", String(Math.floor(new Date(to).getTime() / 1000) + 86399));
      setWin(await api.get(`/wallets/${chain}/${address}/pnl?${q}`));
    } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const h = p.horizons?.[horizon];
  // A named period's win rate is the page's ONE record for that window
  // (`performance.records`, the Good list's rule and floor) -- never the
  // ledger row's sell count. The wallet-pages QA (M5): for the same 4
  // closes in 30D this panel said "75% of 4" while Windows and Every window
  // refused 30D with a dash. A custom range has no record: it counts its
  // profitable SELLS and says so.
  const rec = p.records?.[horizon] as WindowRecord | undefined;
  const view = custom && win ? {
    realised: win.realised_usd, unrealised: win.unrealised_usd, total: win.total_pnl_usd,
    volume: win.volume_usd, buys: win.buys, sells: win.sells, graded: win.graded_sells,
    ungraded: win.ungraded_sells, proceeds: win.proceeds_usd, capital: win.capital_usd,
    winRate: win.win_rate, best: win.best_exit, worst: win.worst_exit,
    unrealisedWhy: win.unrealised_why, state: "measured", why: "",
  } : h ? {
    realised: h.realised_usd, unrealised: h.unrealised_usd, total: h.total_pnl_usd,
    volume: h.volume_usd, buys: h.buys, sells: h.sells, graded: h.graded_sells ?? 0,
    ungraded: (h.sells ?? 0) - (h.graded_sells ?? 0), proceeds: null, capital: null,
    winRate: h.win_rate,
    best: h.best_trade ? { token: h.best_trade.token, symbol: h.best_trade.symbol, usd: h.best_trade.usd, ts: h.best_trade.ts } : null,
    worst: h.worst_trade ? { token: h.worst_trade.token, symbol: h.worst_trade.symbol, usd: h.worst_trade.usd, ts: h.worst_trade.ts } : null,
    unrealisedWhy: "", state: h.state, why: h.why,
  } : null;
  const box = (label: string, v: React.ReactNode, hint?: string) => (
    <div className="fin-big"><span className="fin-label">{label}</span>
      <span className="fin-value">{v}</span>{hint && <span className="muted small">{hint}</span>}</div>
  );
  return (
    <Panel title="P&L" note={p.note}
           actions={
             <span className="tabs">
               {HORIZONS.map((x) => (
                 <button key={x} className={!custom && x === horizon ? "active" : ""}
                         onClick={() => { setCustom(false); onHorizon(x); }}>{x.toUpperCase()}</button>
               ))}
               <button className={custom ? "active" : ""} onClick={() => setCustom(true)}>Custom</button>
             </span>
           }>
      {custom && (
        <div className="filters" style={{ marginBottom: 10 }}>
          <label>From</label>
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          <label>To</label>
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
          <button className="primary" disabled={!from || busy} onClick={run}>
            {busy ? "working…" : "Show P&L"}
          </button>
          <span className="muted small">leave “To” empty for up to now</span>
          {err && <span className="bad small">{err}</span>}
        </div>
      )}
      {!view ? (
        <p className="muted">{custom ? "Pick a date range and press Show P&L." : "No figures for this period."}</p>
      ) : (
        <>
          {/* Every reason the server wrote, not only the refusal (.201).
              `horizons` writes a `why` for three states: the refusal, "no
              recorded trade in this period", and -- the one that answers the
              report "it shows same data for 30d, 90d" -- "the wallet's whole
              history was read, it is N days old, so this period covers all of
              it". The last two were computed, shipped and dropped here, so
              every window looked identically broken with nothing saying why. */}
          {view.why && <div className="gap-note">{view.why}</div>}
          <div className="fin-hero">
            {box("Total P&L", <Money value={view.total} tone missing="needs a known cost" />)}
            {/* A coverage hint needs something to cover: "0 of 0 sells with
                a known cost" beside the words "no sells" reads as a broken
                denominator rather than as nothing having been sold (.201). */}
            {box("Realised", view.realised != null ? <Money value={view.realised} tone />
                   : <span className="muted small">{view.sells ? "cost of the sold tokens unknown" : "no sells"}</span>,
                 view.sells ? `${num(view.graded)} of ${num(view.sells)} sells with a known cost` : undefined)}
            {/* Said on the figure, not only in the panel subtitle: this is
                what the open bags are worth NOW, so it does not move when the
                window does -- half of why two windows look identical. */}
            {box("Unrealised", view.unrealised != null ? <Money value={view.unrealised} tone />
                   : <span className="muted small">{view.unrealisedWhy || "no open position with cost and price"}</span>,
                 view.unrealised != null ? "open bags, valued now" : undefined)}
            {box("Trades", `${num(view.buys)} / ${num(view.sells)}`, "buys / sells")}
          </div>
          <div className="fin-line">
            <span className="fin-kv"><span className="muted">Volume</span> <b>{view.volume != null ? usd(view.volume) : "unpriced"}</b></span>
            {view.capital != null && <span className="fin-kv"><span className="muted">Bought</span> <b>{usd(view.capital)}</b></span>}
            {view.proceeds != null && <span className="fin-kv"><span className="muted">Sold for</span> <b>{usd(view.proceeds)}</b></span>}
            {custom ? (
              <span className="fin-kv"><span className="muted">Profitable sells</span> <b>{view.winRate != null ? `${view.winRate.toFixed(0)}%` : view.graded ? "—" : "no graded exits"}</b>
                {view.winRate != null && <span className="muted small"> of {num(view.graded)} priced sells</span>}</span>
            ) : (
              <span className="fin-kv"
                    title={rec?.why || "no win-rate record is kept for this window"}>
                <span className="muted">Win rate</span>{" "}
                <b>{rec?.state === "measured" && rec.win_rate != null ? `${rec.win_rate.toFixed(0)}%` : "—"}</b>
                {rec?.state === "measured" && rec.win_rate != null && (
                  <span className="muted small"> of {num(rec.graded ?? 0)} positions</span>
                )}
              </span>
            )}
            {view.best && <span className="fin-kv"><span className="muted">Best exit</span> <b className="ok">{usd(view.best.usd)}</b> {view.best.symbol ?? ""}</span>}
            {view.worst && !(view.best && view.best.token === view.worst.token && view.best.usd === view.worst.usd) && (
              <span className="fin-kv"><span className="muted">Worst exit</span> <b className={(view.worst.usd ?? 0) >= 0 ? "ok" : "bad"}>{usd(view.worst.usd)}</b> {view.worst.symbol ?? ""}</span>)}
          </div>
          {view.ungraded > 0 && (
            <p className="muted small">
              {num(view.ungraded)} sell{view.ungraded === 1 ? "" : "s"} came from tokens whose buy RayTrack never
              saw, so {view.ungraded === 1 ? "its" : "their"} profit is unknown — counted as proceeds, not P&amp;L.
            </p>
          )}
        </>
      )}
    </Panel>
  );
}
