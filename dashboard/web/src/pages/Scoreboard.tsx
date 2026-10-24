// THE SIGNAL SCOREBOARD (owner, 2026-10-21, the next-level plan item 4:
// "hit rates of 2x/5x/10x by alert type, by wallet and by size over time").
// ONE question -- how good are our alerts? -- on one page: a scoreboard of
// the window's hit rates, the hit rate period by period, then by alert
// type and by buy size, and beside them the wallets whose signals ran best
// and worst. ONE control: the window (7D / 30D / 90D). Every window comes
// in the one read, so a switch costs no request: the figures count to their
// new values and the bars move from where they were.
//
// WHERE IT COMES FROM (services/scoreboard.py): STORED outcomes only -- a
// watch alert's best MEASURED horizon (`repo.measured_sql()`, so a refused
// baseline is never a measurement) and the sampled peak of a tracked buy
// the bot SENT a card for, since its own entry (a fill that is not
// credible has none). A wallet's signals are every alert that NAMED it,
// not only the largest buyer. Rebuilt on the first read after 30 minutes
// (in a daemon thread behind that read); the GET copies the table out.
// Nothing here calls a provider.
//
// HONEST FIGURES: a peak is "at least" (the best of what was sampled), so
// every multiple is "≥". A rate is over the MEASURED signals and says how
// many; unmeasured signals are counted and named, never a miss; a group
// under the meaningful sample says it is one; a period with nothing
// measured is a gap, never a 0%.

import { useEffect, useMemo } from "react";
import { Link } from "react-router-dom";
import { PageHeader } from "../components/PageHeader";
import { Segmented, type SegOption } from "../components/Segmented";
import { EmptyBlock, NoticeBlock, PartialBlock } from "../components/StateBlock";
import { Flash, Ticker } from "../components/Live";
import { WalletAvatar } from "../components/WalletSetTable";
import { RateColumns, niceTop, type RateBucket } from "../lib/charts";
import { Icon } from "../lib/icons";
import { REFRESH, useLive } from "../lib/refresh";
import { Body, Freshly, Signal, StaleNote, WalletLink, ago, num } from "../lib/ui";
import { useUrlState } from "../lib/urlstate";
import { signalWord } from "../lib/words";

const WINDOWS: [string, string][] = [["7d", "7D"], ["30d", "30D"], ["90d", "90D"]];
const WINDOW_KEYS = WINDOWS.map(([k]) => k);
const RUNGS = ["2", "5", "10"];

interface Best {
  x: number; symbol: string | null; chain: string; token: string; type: string;
  wallet: string | null; ts: number; src: "watch" | "tracked";
}
interface Rates {
  signals: number; measured: number; pending: number; unmeasured: number;
  why: Record<string, number>;
  hits: Record<string, number>;
  rates: Record<string, number | null>;
  median_x: number | null;
  best?: Best | null;
  small: boolean;
}
interface TypeRow extends Rates { type: string; src: "watch" | "tracked" }
interface SizeRow extends Rates { tier: string; label: string }
interface WalletRow extends Rates {
  chain: string; wallet: string; good: boolean | null;
  watch: number; tracked: number; last_ts: number;
  verdict: "STRONG" | "MIXED" | "WEAK" | "TOO_FEW"; verdict_why: string;
}
interface Bucket extends Rates { start: number; end: number; partial: boolean }
interface Win {
  days: number; since: number; unit: "day" | "week";
  capped_from: number | null;
  totals: Rates;
  sources: { watch: Rates; tracked: Rates };
  types: TypeRow[];
  sizes: { tiers: SizeRow[]; unsized: number; unsized_measured: number; unread: number };
  wallets: { best: WalletRow[]; worst: WalletRow[]; ranked: number; unranked: number;
             min_measured: number; best_of: number; weak_of: number };
  buckets: Bucket[];
}
interface BoardData {
  ok: boolean;
  state: "ready" | "building" | "failed";
  built_at: number | null;
  refresh_s: number;
  next_at: number | null;
  building: boolean;
  error: string | null;
  why_words: Record<string, string>;
  windows?: Record<string, Win>;
  read?: { caps: string[] };
  good_known?: boolean;
  good_error?: string | null;
}

/** Which read reached its row cap, in words (`scoreboard.build`'s caps). */
const CAP_WORDS: Record<string, string> = {
  alerts: "watch alerts",
  alert_wallets: "the wallets the alerts named",
  entries: "tracked buys",
};

/** A share as the board prints it: one decimal under 10%, whole above. */
function share(v: number): string {
  return `${v >= 10 || v === 0 ? v.toFixed(0) : v.toFixed(1)}%`;
}
/** A share that may not exist: nothing measured is a dash, never 0%. */
function shareOr(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : share(v);
}
/** The largest known share, for a scale (an unknown one draws no bar). */
function most(vs: (number | null | undefined)[]): number {
  return Math.max(0, ...vs.filter((v): v is number => typeof v === "number"));
}
/** A sampled peak: a floor, so always "≥". */
function atLeast(x: number): string {
  return `≥ ${x >= 10 ? x.toFixed(0) : x.toFixed(1)}x`;
}
function hhmm(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit", minute: "2-digit", hour12: false });
}
function day(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
}

/** Why some signals are not in the rates, as one line: "15 no price at the
 *  alert · 11 refused baseline". Built from the server's own words. */
function whyLine(r: Rates, words: Record<string, string>): string | null {
  const parts = Object.entries(r.why ?? {})
    .sort((a, b) => b[1] - a[1])
    .map(([k, n]) => `${num(n)} ${words[k] ?? k.replace(/_/g, " ")}`);
  return parts.length ? parts.join(" · ") : null;
}

// ------------------------------------------------------------ the board --

function RungCell({ rung, r }: { rung: string; r: Rates }) {
  const v = r.rates[rung];
  return (
    <div className="scb-cell scb-rung" data-rung={rung}>
      <span className="scb-label">Reached {rung}x</span>
      <Flash value={v} className="scb-fig-wrap">
        <b className="scb-fig up"><Ticker value={v} format={share} /></b>
      </Flash>
      <span className="scb-meter" aria-hidden="true">
        <i className={`rc-r${rung}`} style={{ transform: `scaleX(${v ? v / 100 : 0})` }} />
      </span>
      <span className="scb-basis">
        {r.measured ? <><b><Ticker value={r.hits[rung]} format={(n) => num(Math.round(n))} /></b> of {num(r.measured)} measured</>
          : "nothing measured yet"}
      </span>
    </div>
  );
}

function Board({ w, words }: { w: Win; words: Record<string, string> }) {
  const t = w.totals;
  const why = whyLine(t, words);
  const b = t.best;
  return (
    <section className="scb-board" aria-label="The window's hit rates">
      <div className="scb-cell scb-count">
        <span className="scb-label">Signals</span>
        <b className="scb-fig"><Ticker value={t.signals} format={(n) => num(Math.round(n))} /></b>
        <span className="scb-split">
          <span><b>{num(t.measured)}</b> measured</span>
          {t.pending > 0 && <span><b>{num(t.pending)}</b> still measuring</span>}
          {t.unmeasured > 0 && (
            <span title={why ?? undefined}><b>{num(t.unmeasured)}</b> not measurable</span>
          )}
        </span>
      </div>
      {RUNGS.map((r) => <RungCell key={r} rung={r} r={t} />)}
      <div className="scb-cell scb-best">
        <span className="scb-label">Best call</span>
        {b ? (
          <>
            <b className="scb-fig up">{atLeast(b.x)}</b>
            <span className="scb-best-line">
              <Link to={`/admin/tokens/${b.chain}/${b.token}`} className="scb-sym">
                {b.symbol ? `$${b.symbol}` : "token"}
              </Link>
              <Signal kind={b.type} />
            </span>
            <span className="scb-basis">{day(b.ts)} · {b.src === "tracked" ? "since the wallet's entry" : "since the alert"}</span>
          </>
        ) : (
          <span className="scb-basis">No measured signal in this window.</span>
        )}
      </div>
    </section>
  );
}

function Sources({ w }: { w: Win }) {
  const line = (label: string, r: Rates) => (
    <span className="scb-src">
      <em>{label}</em>
      {r.measured ? (
        <>
          <b className="up">{shareOr(r.rates["2"])}</b> reached 2x
          <span className="muted"> of {num(r.measured)} measured</span>
        </>
      ) : <span className="muted">none measured</span>}
    </span>
  );
  return (
    <div className="scb-sources">
      {line("Watch alerts", w.sources.watch)}
      {line("Tracked buy cards", w.sources.tracked)}
      <span className="scb-src-note">Peaks are at least: the best of what was sampled.</span>
    </div>
  );
}

// ------------------------------------------------------------ over time --

function OverTime({ w }: { w: Win }) {
  const per = w.unit === "day" ? "day" : "week";
  const buckets: RateBucket[] = w.buckets.map((b) => ({
    key: b.start,
    label: day(b.start),
    sub: b.measured ? `${num(b.measured)}` : "none",
    measured: b.measured,
    rates: b.rates,
    small: b.small,
    partial: b.partial,
  }));
  const hint = (rb: RateBucket) => {
    const b = w.buckets.find((x) => x.start === rb.key);
    if (!b) return "";
    const span = w.unit === "day" ? day(b.start) : `${day(b.start)} – ${day(b.end - 1)}`;
    if (!b.measured) {
      if (w.capped_from && b.end <= w.capped_from) {
        return `${span}: not counted -- older than the read's row cap`;
      }
      // Only a signal still being measured is "yet": an old period's
      // unmeasured signals never will be (the review).
      const parts = [
        b.pending ? `${num(b.pending)} still being measured` : "",
        b.unmeasured ? `${num(b.unmeasured)} could not be measured` : "",
      ].filter(Boolean);
      return `${span}: nothing measured${parts.length ? ` (${num(b.signals)} signals: ${parts.join(", ")})` : ""}`;
    }
    return `${span}${b.partial ? " (part of a week)" : ""}: ${b.hits["2"]} of ${b.measured} reached 2x, `
      + `${b.hits["5"]} 5x, ${b.hits["10"]} 10x${b.small ? " · a small sample" : ""}`;
  };
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Hit rate by {per}</h2>
        <span className="scb-legend" aria-label="Legend">
          {RUNGS.map((r) => (
            <span key={r}><i className={`rc-r${r}`} aria-hidden="true" />{r}x</span>
          ))}
        </span>
      </div>
      <RateColumns buckets={buckets} rungs={RUNGS} height={230} hint={hint}
                   note="Nothing in this window." />
      <p className="scb-foot">
        Share of each {per}&apos;s measured signals that reached 2x, with the 5x and 10x
        inside it; the count under each {per} is how many were measured. A {per} drawn
        faint is a small sample; a dash, nothing measured.
      </p>
    </section>
  );
}

// ------------------------------------------------------------- by type --

/** The list's three bars, on ONE scale (`top`, the list's best 2x share
 *  rounded up), so rows compare by eye; the figure beside each is exact. */
function RungBars({ r, top }: { r: Rates; top: number }) {
  return (
    <span className="scb-rbars">
      {RUNGS.map((k) => {
        const v = r.rates[k];
        return (
          <span key={k} className="scb-rbar" data-rung={k}>
            <em>{k}x</em>
            <span className="scb-track" aria-hidden="true">
              <i className={`rc-r${k}`} style={{ transform: `scaleX(${v ? Math.min(1, v / top) : 0})` }} />
            </span>
            <b>{shareOr(v)}</b>
          </span>
        );
      })}
    </span>
  );
}

function ByType({ w, words }: { w: Win; words: Record<string, string> }) {
  const top = niceTop(most(w.types.map((t) => t.rates["2"])));
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">By alert type</h2>
        <span className="card-actions muted small">best 2x share first · bars to {top}%</span>
      </div>
      {w.types.length ? (
        <ol className="scb-type-list">
          {w.types.map((t) => (
            <li key={t.type} className="scb-type" data-small={t.small || undefined}>
              <span className="scb-type-name">
                {t.type === "tracked_buy"
                  ? <span className="signal plain"><i aria-hidden="true">◎</i>{signalWord(t.type)}</span>
                  : <Signal kind={t.type} />}
                <span className="scb-n" title={whyLine(t, words) ?? undefined}>
                  {num(t.measured)} of {num(t.signals)} measured
                  {t.small && <span className="scb-small">small sample</span>}
                </span>
              </span>
              <RungBars r={t} top={top} />
              <span className="scb-peaks">
                <span><em>median</em><b>{t.median_x !== null ? atLeast(t.median_x) : "—"}</b></span>
                <span>
                  <em>best</em>
                  {t.best ? (
                    <Link to={`/admin/tokens/${t.best.chain}/${t.best.token}`} className="up">
                      {atLeast(t.best.x)}{t.best.symbol ? ` $${t.best.symbol}` : ""}
                    </Link>
                  ) : <b>—</b>}
                </span>
              </span>
            </li>
          ))}
        </ol>
      ) : (
        <p className="muted small">No signal in this window.</p>
      )}
    </section>
  );
}

// ------------------------------------------------------------- by size --

function BySize({ w }: { w: Win }) {
  const top = niceTop(most(w.sizes.tiers.map((t) => t.rates["2"])));
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">By buy size</h2>
        <span className="card-actions muted small">columns to {top}%</span>
      </div>
      <div className="scb-size-row">
        {w.sizes.tiers.map((t) => {
          const v = t.rates["2"];
          return (
            <div key={t.tier} className="scb-size" data-small={(t.measured > 0 && t.small) || undefined}>
              <span className="scb-label">{t.label}</span>
              <b className="scb-size-fig up"><Ticker value={v} format={share} /></b>
              <span className="scb-size-sub">reached 2x</span>
              <span className="scb-col" aria-hidden="true">
                {RUNGS.map((k) => (
                  <i key={k} className={`rc-r${k}`}
                     style={{ transform: `scaleY(${t.rates[k] ? Math.min(1, (t.rates[k] as number) / top) : 0})` }} />
                ))}
              </span>
              <span className="scb-size-rungs">
                <span>5x <b>{shareOr(t.rates["5"])}</b></span>
                <span>10x <b>{shareOr(t.rates["10"])}</b></span>
              </span>
              <span className="scb-basis">
                {t.measured ? `${num(t.measured)} measured` : "none measured"}
                {t.small && t.measured > 0 ? " · small sample" : ""}
              </span>
            </div>
          );
        })}
      </div>
      <p className="scb-foot">
        Size is the alert&apos;s buy, and a tracked buy&apos;s entry cost (laddered buys added).
        {w.sizes.unsized > 0 && ` ${num(w.sizes.unsized)} signal${w.sizes.unsized === 1 ? " had" : "s had"} no priced size and sit in no tier.`}
        {w.sizes.unread > 0 && ` ${num(w.sizes.unread)} signal${w.sizes.unread === 1 ? "'s size was" : "s' sizes were"} not read (the wallet read's row cap).`}
      </p>
    </section>
  );
}

// ------------------------------------------------------------- wallets --

const VERDICT_TONE: Record<WalletRow["verdict"], string> = {
  STRONG: "ok", MIXED: "warn", WEAK: "bad", TOO_FEW: "muted",
};

function WalletRows({ rows, start }: { rows: WalletRow[]; start: number }) {
  return (
    <ol className="scb-wallets">
      {rows.map((w, i) => (
        <li key={`${w.chain}:${w.wallet}`} className="scb-wallet">
          <span className="scb-rank">{start + i}</span>
          <WalletAvatar address={w.wallet} size="sm" />
          <span className="scb-who">
            <WalletLink chain={w.chain} address={w.wallet} edit={false} from="scoreboard" />
            <span className="scb-tags">
              {w.good && <span className="chip scb-good">Good</span>}
              {w.tracked > 0 && <span className="chip">{num(w.tracked)} tracked</span>}
              {w.watch > 0 && <span className="chip">{num(w.watch)} alerts</span>}
              <span className={`badge ${VERDICT_TONE[w.verdict]}`} title={w.verdict_why}>
                {w.verdict === "TOO_FEW" ? "too few" : w.verdict.toLowerCase()}
              </span>
            </span>
          </span>
          <span className="scb-wfig">
            <b className={w.rates["2"] ? "up" : undefined}>{shareOr(w.rates["2"])}</b>
            <em>{num(w.hits["2"])} of {num(w.measured)} ran 2x</em>
          </span>
        </li>
      ))}
    </ol>
  );
}

/** The roster could not be read: no wallet here can be called Good, and
 *  that is unknown -- never the same picture as "not on the roster". */
function RosterUnread({ known }: { known: boolean | undefined }) {
  if (known !== false) return null;
  return (
    <p className="scb-roster-unread" role="note">
      <Icon name="alert" size={14} /> The good-wallet roster could not be read, so no
      wallet below is marked Good. That is unknown, not &quot;not good&quot;.
    </p>
  );
}

function Wallets({ w, goodKnown }: { w: Win; goodKnown: boolean | undefined }) {
  const ws = w.wallets;
  if (!ws.ranked) {
    return (
      <section className="card">
        <div className="card-head"><h2 className="card-title">Wallets</h2></div>
        <p className="muted small">
          No wallet has {ws.min_measured} measured signals in this window yet
          {ws.unranked ? ` (${num(ws.unranked)} with fewer)` : ""}.
        </p>
      </section>
    );
  }
  // Best is the strong or mixed records, weakest the weak ones -- never
  // one ranking cut in half (the review: an 18% "weak" wallet was Best #8).
  return (
    <>
      <RosterUnread known={goodKnown} />
      <section className="card">
        <div className="card-head">
          <h2 className="card-title"><Icon name="trophy" size={16} /> Best wallets</h2>
          <span className="card-actions muted small">strong or mixed record</span>
        </div>
        {ws.best.length > 0 ? <WalletRows rows={ws.best} start={1} />
          : <p className="muted small">No ranked wallet has a strong or mixed record in this window.</p>}
      </section>
      {ws.worst.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Weakest wallets</h2>
            <span className="card-actions muted small">weak record, weakest first</span>
          </div>
          <WalletRows rows={ws.worst} start={1} />
        </section>
      )}
      <p className="scb-foot scb-side-foot">
        Ranked by how often a wallet&apos;s signals -- every alert that named it, not only
        its largest buyer, and its own carded tracked buys -- reached 2x, among the{" "}
        {num(ws.ranked)} with {ws.min_measured}+ measured: {num(ws.best_of)} strong or
        mixed, {num(ws.weak_of)} weak
        {ws.unranked ? `; ${num(ws.unranked)} have fewer and are not ranked` : ""}.
      </p>
    </>
  );
}

// ---------------------------------------------------------------- page --

export default function Scoreboard() {
  const [win, setWin] = useUrlState<string>("window", "30d", WINDOW_KEYS);
  const live = useLive<BoardData>("/scoreboard", { interval: REFRESH.slow });
  const board = live.data;
  const building = board?.state === "building";
  // The first build of a process runs behind its first read: ask again soon.
  const reload = live.reload;
  useEffect(() => {
    if (!building) return undefined;
    const t = window.setTimeout(reload, 3000);
    return () => window.clearTimeout(t);
  }, [building, reload, live.updatedAt]);

  const w = board?.windows?.[win] ?? null;
  const options: SegOption[] = useMemo(() => WINDOWS.map(([k, label]) => {
    const n = board?.windows?.[k]?.totals.signals;
    return [k, <span className="seg-n-wrap" key={k}>
      {label}{n !== undefined && <span className="seg-n">{num(n)}</span>}
    </span>];
  }), [board]);

  return (
    <div className="page">
      <PageHeader
        note={
          <>
            A signal is a watch alert (its best measured horizon against its own
            trigger price) or a tracked buy the bot sent a card for (its best
            stored price since the wallet&apos;s entry). A peak is the best of what
            was sampled, so it is at least that. Rates are over measured signals
            only; a signal still being measured, or one that cannot be (no price at
            the alert, a refused baseline, a reading that could not be compared, an
            unpriced or implausible fill, a buy never priced while it was followed),
            is counted and never a miss. Built from stored outcomes, and rebuilt on
            the first read after 30 minutes.
          </>
        }
        meta={<Freshly state={live.state} updatedAt={live.updatedAt}
                       error={live.error} cause={live.cause} />}
      />

      <div className="scb-bar">
        <Segmented label="Window" value={win} onChange={setWin} options={options} />
        {board?.built_at && (
          <span className="scb-built">
            <Icon name="clock" size={14} /> Built {hhmm(board.built_at)} ({ago(board.built_at)} ago)
            {board.building ? " · rebuilding now"
              : board.next_at ? ` · a read after ${hhmm(board.next_at)} rebuilds it` : ""}
          </span>
        )}
      </div>

      <StaleNote reads={[{ what: "the scoreboard", state: live.state, updatedAt: live.updatedAt,
                           error: live.error, cause: live.cause, reload: live.reload }]} />
      {board?.error && board.windows && (
        <PartialBlock title="The last rebuild failed; this is the table before it"
                      read={[`the table built at ${board.built_at ? hhmm(board.built_at) : "—"}`]}
                      failed={["the newest rebuild"]}
                      details={board.error} onRetry={live.reload} />
      )}

      <Body live={live} what="the scoreboard" rows={8}>
        {(d) => {
          if (d.state === "building" || (!d.windows && d.building)) {
            return (
              <NoticeBlock tone="info" icon="clock" title="Building the scoreboard"
                           actions={null}>
                The first table of this process is being counted from stored outcomes.
                It appears here in a moment.
              </NoticeBlock>
            );
          }
          if (!d.windows || !w) {
            return (
              <NoticeBlock tone="bad" icon="alert" title="The scoreboard could not be built"
                           actions={<button type="button" onClick={live.reload}>Retry</button>}>
                {d.error ?? "The build failed."} It is tried again within five minutes.
              </NoticeBlock>
            );
          }
          if (!w.totals.signals) {
            return (
              <EmptyBlock title="No signal in this window."
                          checked={`watch alerts and tracked buys since ${day(w.since)}`}
                          why="A signal appears here once the bot sends an alert or a tracked wallet buys." />
            );
          }
          return (
            <>
              {w.capped_from && (
                <PartialBlock title="Only the newest signals are counted"
                              read={[`signals since ${day(w.capped_from)}`]}
                              failed={[`signals between ${day(w.since)} and ${day(w.capped_from)}`]}
                              note={`The read of ${(d.read?.caps ?? []).map((c) => CAP_WORDS[c] ?? c).join(" and ") || "signals"} stopped at its row cap; every figure here is over the signals since ${day(w.capped_from)} only.`} />
              )}
              <Board w={w} words={d.why_words} />
              <Sources w={w} />
              <div className="page-grid with-side scb-grid">
                <div className="scb-main">
                  <OverTime w={w} />
                  <ByType w={w} words={d.why_words} />
                  <BySize w={w} />
                </div>
                <aside className="scb-aside">
                  <Wallets w={w} goodKnown={d.good_known} />
                </aside>
              </div>
            </>
          );
        }}
      </Body>
    </div>
  );
}
