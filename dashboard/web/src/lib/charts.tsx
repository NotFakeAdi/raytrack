import { useLayoutEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { DataState, type State } from "./ui";
import { motionEase, motionMs, reducedMotion } from "./motion";
// Charts, drawn by hand in SVG.
//
// No charting library. Every one of them is 40-150KB to draw six bars, they
// all want their own theme system, and the CSP this app is served under would
// have to grow a CDN entry for the privilege. These are a few dozen lines of
// path arithmetic and they inherit the page's colours by using its variables.
//
// The rule they all share with the tables: **a gap is a gap.** A missing point
// breaks the line rather than being interpolated, and a series with nothing in
// it renders the reason instead of an empty axis. A chart that draws a
// confident line through three measurements and two guesses is the same lie as
// a table printing 0% for an unmeasured horizon.

export interface Point {
  x: number;
  y: number | null;
}

function extent(values: number[]): [number, number] {
  if (!values.length) return [0, 1];
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  return lo === hi ? [lo - 1, hi + 1] : [lo, hi];
}

// ------------------------------------------------------------ transitions --
//
// A chart draws in ONCE, on mount (the CSS `grow-x` / `grow-y` / `veil-in` in
// styles.css; none under reduced motion). When its DATA changes -- a horizon
// switched, a refresh that moved a figure -- it moves from what it showed to
// what it shows instead of snapping: a bar scales from its old size to its
// new one (FLIP, transform only, from the sizes the chart computed, so
// nothing is measured), a line fades its redraw in. A poll that brings the
// same data changes nothing and plays nothing; reduced motion plays nothing.
// Never the per-card `Spark`: a board of cards would be forty at once.

/** Every mark under the returned ref that carries `data-mark` (its key) and
 *  `data-size` (its length in percent of the track) scales from its last
 *  size to this one along `data-axis` (x | y; the transform origin is the
 *  stylesheet's). A mark that is new grows from nothing. */
function useMarkMorph<T extends HTMLElement>(sig: string) {
  const box = useRef<T | null>(null);
  const was = useRef<Map<string, number> | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) {
      was.current = null;
      return;
    }
    const marks = Array.from(el.querySelectorAll<HTMLElement>("[data-mark]"));
    const now = new Map(marks.map((m) => [m.dataset.mark ?? "", Number(m.dataset.size)]));
    const prev = was.current;
    was.current = now;
    // The first drawing is the stylesheet's entrance, not a change.
    if (!prev || reducedMotion()) return;
    const duration = motionMs("--dur-reveal", 220);
    const easing = motionEase();
    for (const m of marks) {
      const to = now.get(m.dataset.mark ?? "") ?? 0;
      const from = prev.get(m.dataset.mark ?? "") ?? 0;
      if (!(to > 0) || from === to) continue;
      const scale = m.dataset.axis === "x" ? "scaleX" : "scaleY";
      m.animate([{ transform: `${scale}(${from / to})` }, { transform: "none" }],
                { duration, easing });
    }
  }, [sig]);
  return box;
}

/** A line chart whose points changed fades its redraw in (opacity only). */
function useRedraw(sig: string) {
  const svg = useRef<SVGSVGElement | null>(null);
  const was = useRef<string | null>(null);
  useLayoutEffect(() => {
    const prev = was.current;
    was.current = svg.current ? sig : null;
    if (prev === null || prev === sig || !svg.current || reducedMotion()) return;
    svg.current.animate([{ opacity: 0.25 }, { opacity: 1 }],
                        { duration: motionMs("--dur-base", 160), easing: motionEase() });
  }, [sig]);
  return svg;
}

const sigOf = (pts: Point[]) => pts.map((p) => `${p.x}:${p.y ?? ""}`).join(",");

export function Empty({ note }: { note: string }) {
  return <p className="chart-empty">{note}</p>;
}

/** A small inline line, no axes. For a KPI card or a table cell. */
export function Spark({
  points,
  width = 120,
  height = 30,
  tone = "accent",
}: {
  points: (number | null)[];
  width?: number;
  height?: number;
  tone?: "accent" | "ok" | "bad";
}) {
  const real = points.filter((p): p is number => p !== null);
  if (real.length < 2) return <span className="muted small">—</span>;
  const [lo, hi] = extent(real);
  const step = width / Math.max(1, points.length - 1);
  const y = (v: number) => height - ((v - lo) / (hi - lo)) * (height - 2) - 1;

  // Broken into runs so a null leaves a gap rather than a straight line
  // across the hole.
  const runs: string[] = [];
  let cur: string[] = [];
  points.forEach((p, i) => {
    if (p === null) {
      if (cur.length > 1) runs.push(cur.join(" "));
      cur = [];
      return;
    }
    cur.push(`${cur.length ? "L" : "M"}${(i * step).toFixed(1)},${y(p).toFixed(1)}`);
  });
  if (cur.length > 1) runs.push(cur.join(" "));

  return (
    <svg className={`spark tone-${tone}`} width={width} height={height}
         viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none">
      {runs.map((d, i) => (
        <path key={i} d={d} fill="none" strokeWidth="1.5" />
      ))}
    </svg>
  );
}

/** A time series with a baseline and value labels at the ends. */
export function LineChart({
  points,
  height = 130,
  format = (v: number) => v.toFixed(0),
  zeroLine = false,
  note,
  markers = [],
  area = false,
  grid = false,
  xLabel,
}: {
  points: Point[];
  height?: number;
  format?: (v: number) => string;
  zeroLine?: boolean;
  note?: string;
  /** Vertical ticks at moments that really happened (an alert, a detection).
   *  Only drawn inside the plotted range; nothing is interpolated. */
  markers?: { x: number; label: string; kind?: string }[];
  /** A soft fill under each RUN of the line (the DataFlow reference's area
   *  chart, 2026-10-24) -- a gap stays a gap: no fill bridges it. */
  area?: boolean;
  /** Three quiet gridlines with their values on the left edge (the Option
   *  Tracker reference's scale), so the line reads as an amount. */
  grid?: boolean;
  /** The first and last x in words under the chart ("Sep 25" .. "Oct 24"). */
  xLabel?: (x: number) => string;
}) {
  const svg = useRedraw(sigOf(points));
  const real = points.filter((p) => p.y !== null) as { x: number; y: number }[];
  if (real.length < 2)
    return <Empty note={note ?? "Not enough readings to draw a line yet."} />;

  const W = 600;
  const H = height;
  const pad = { l: 4, r: 4, t: 8, b: 14 };
  const xs = real.map((p) => p.x);
  const ys = real.map((p) => p.y);
  const [x0, x1] = extent(xs);
  let [lo, hi] = extent(ys);
  if (zeroLine) {
    lo = Math.min(lo, 0);
    hi = Math.max(hi, 0);
  }
  const px = (x: number) =>
    pad.l + ((x - x0) / (x1 - x0)) * (W - pad.l - pad.r);
  const py = (y: number) =>
    pad.t + (1 - (y - lo) / (hi - lo)) * (H - pad.t - pad.b);

  const runs: string[] = [];
  const fills: string[] = [];
  const base = py(zeroLine && lo < 0 && hi > 0 ? 0 : lo);
  let cur: string[] = [];
  let curX: number[] = [];
  const flush = () => {
    if (cur.length > 1) {
      runs.push(cur.join(" "));
      fills.push(`${cur.join(" ")} L${curX[curX.length - 1].toFixed(1)},${base.toFixed(1)} L${curX[0].toFixed(1)},${base.toFixed(1)} Z`);
    }
    cur = [];
    curX = [];
  };
  points.forEach((p) => {
    if (p.y === null) {
      flush();
      return;
    }
    cur.push(`${cur.length ? "L" : "M"}${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`);
    curX.push(px(p.x));
  });
  flush();
  // The scale: top, middle, bottom of the plotted range.
  const ticks = grid ? [hi, (hi + lo) / 2, lo] : [];

  const last = real[real.length - 1];
  const rising = last.y >= real[0].y;

  return (
    <div className={`chart${grid ? " chart-grid" : ""}`}>
      {grid && (
        <div className="chart-ticks" aria-hidden="true">
          {ticks.map((t, i) => (
            <span key={i} style={{ top: `${(py(t) / H) * 100}%` }}>{format(t)}</span>
          ))}
        </div>
      )}
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" ref={svg}
           className={rising ? "line-up" : "line-down"}>
        {ticks.map((t, i) => (
          <line key={`g${i}`} x1={pad.l} x2={W - pad.r} y1={py(t)} y2={py(t)}
                className="gridline" />
        ))}
        {zeroLine && lo < 0 && hi > 0 && (
          <line x1={pad.l} x2={W - pad.r} y1={py(0)} y2={py(0)}
                className="axis" />
        )}
        {area && fills.map((d, i) => (
          <path key={`a${i}`} d={d} className="series-area" />
        ))}
        {runs.map((d, i) => (
          // pathLength 1: the draw-in (styles.css `line-draw`) traces the
          // line whatever its pixel length.
          <path key={i} d={d} fill="none" strokeWidth="1.8" className="series" pathLength={1} />
        ))}
        {markers.filter((m) => m.x >= x0 && m.x <= x1).map((m, i) => (
          <line key={`m${i}`} x1={px(m.x)} x2={px(m.x)} y1={pad.t} y2={H - pad.b}
                className={`marker marker-${m.kind ?? "event"}`}>
            <title>{m.label}</title>
          </line>
        ))}
      </svg>
      <div className="chart-legend">
        <span className="muted">{xLabel ? `${xLabel(real[0].x)} · ` : ""}{format(real[0].y)}</span>
        <span className={rising ? "ok" : "bad"}>{xLabel ? `${xLabel(last.x)} · ` : ""}{format(last.y)}</span>
      </div>
    </div>
  );
}

/** Several series on ONE scale, with a key -- realised beside total P&L, so
 *  the gap between them (what is still open) reads at a glance. Each series
 *  breaks at its own nulls: a day that could not be priced is a gap in that
 *  line, never a drop to zero, and a series with fewer than two readings is
 *  named in the key as "not enough readings" rather than drawn. */
export function Lines({
  series,
  height = 150,
  format = (v: number) => v.toFixed(0),
  zeroLine = false,
  note,
}: {
  series: { key: string; label: string; tone: "accent" | "ok" | "warn" | "info";
            points: Point[] }[];
  height?: number;
  format?: (v: number) => string;
  zeroLine?: boolean;
  note?: string;
}) {
  const svg = useRedraw(series.map((s) => `${s.key}=${sigOf(s.points)}`).join("|"));
  const realOf = (pts: Point[]) =>
    pts.filter((p) => p.y !== null) as { x: number; y: number }[];
  const drawn = series.filter((s) => realOf(s.points).length >= 2);
  if (!drawn.length)
    return <Empty note={note ?? "Not enough readings to draw a line yet."} />;

  const W = 600;
  const H = height;
  const pad = { l: 4, r: 4, t: 8, b: 14 };
  const all = drawn.flatMap((s) => realOf(s.points));
  const [x0, x1] = extent(all.map((p) => p.x));
  let [lo, hi] = extent(all.map((p) => p.y));
  if (zeroLine) {
    lo = Math.min(lo, 0);
    hi = Math.max(hi, 0);
  }
  const px = (x: number) => pad.l + ((x - x0) / (x1 - x0)) * (W - pad.l - pad.r);
  const py = (y: number) => pad.t + (1 - (y - lo) / (hi - lo)) * (H - pad.t - pad.b);
  const runsOf = (pts: Point[]) => {
    const runs: string[] = [];
    let cur: string[] = [];
    pts.forEach((p) => {
      if (p.y === null) {
        if (cur.length > 1) runs.push(cur.join(" "));
        cur = [];
        return;
      }
      cur.push(`${cur.length ? "L" : "M"}${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`);
    });
    if (cur.length > 1) runs.push(cur.join(" "));
    return runs;
  };

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" ref={svg}>
        {zeroLine && lo < 0 && hi > 0 && (
          <line x1={pad.l} x2={W - pad.r} y1={py(0)} y2={py(0)} className="axis" />
        )}
        {drawn.map((s) => runsOf(s.points).map((d, i) => (
          <path key={`${s.key}${i}`} d={d} fill="none" strokeWidth="1.8" pathLength={1}
                className={`lines-series tone-${s.tone}`} />
        )))}
      </svg>
      <div className="chart-key lines-key">
        {series.map((s) => {
          const r = realOf(s.points);
          const last = r.length ? r[r.length - 1].y : null;
          return (
            <span key={s.key}>
              <i className={`key tone-${s.tone}`} />
              {s.label}{" "}
              {r.length >= 2 && last !== null
                ? <b>{format(last)}</b>
                : <em className="muted">not enough readings</em>}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/** Stacked bars over time. Series keys become the stack, in the order given. */
export function StackedBars({
  buckets,
  keys,
  height = 120,
  label,
  note,
  legend,
  peak,
}: {
  buckets: { x: number; values: Record<string, number> }[];
  keys: string[];
  height?: number;
  label?: (x: number) => string;
  note?: string;
  /** Each key in words: drawn as a key under the bars, its colour and its
   *  total over the window, and named in every column's hover. Without one
   *  a stack is colour bands nobody can read (the 2026-10-15 visual QA, D6:
   *  Alerts per day had no legend, no scale and no values). */
  legend?: Record<string, string>;
  /** The scale: the tallest column in words ("41 alerts on the busiest
   *  day"), over the bars. */
  peak?: (max: number) => string;
}) {
  const totals = buckets.map((b) =>
    keys.reduce((a, k) => a + (b.values[k] ?? 0), 0),
  );
  const max = Math.max(1, ...totals);
  // A column moves as a whole (its stack's height), never segment by
  // segment: a scaled lower segment would slide under the one above it.
  const size = (i: number) => (totals[i] / max) * 100;
  const bars = useMarkMorph<HTMLDivElement>(
    buckets.map((b, i) => `${b.x}:${size(i).toFixed(2)}`).join(","));
  if (!buckets.length) return <Empty note={note ?? "Nothing in this window."} />;
  const gap = buckets.length > 40 ? 0.5 : 2;
  const sums = keys.map((k) => buckets.reduce((a, b) => a + (b.values[k] ?? 0), 0));
  const parts = (b: { values: Record<string, number> }) => legend
    ? keys.filter((k) => b.values[k]).map((k) => `${legend[k] ?? k} ${b.values[k]}`).join(" · ")
    : "";

  return (
    <div className="chart">
      {peak && <div className="chart-legend bars-scale"><span>{peak(max)}</span></div>}
      <div className="bars" style={{ height }} ref={bars}>
        {buckets.map((b, i) => (
          <div className="bar-col" key={b.x} style={{ marginInline: gap / 2 }}
               data-mark={b.x} data-size={size(i)} data-axis="y"
               title={`${label ? label(b.x) : b.x}: ${totals[i]}${parts(b) ? ` — ${parts(b)}` : ""}`}>
            {keys.map((k) => {
              const v = b.values[k] ?? 0;
              if (!v) return null;
              return (
                <div key={k} className={`bar seg-${slug(k)}`}
                     style={{ height: `${(v / max) * 100}%` }} />
              );
            })}
          </div>
        ))}
      </div>
      {label && (
        <div className="chart-legend">
          <span className="muted">{label(buckets[0].x)}</span>
          <span className="muted">{label(buckets[buckets.length - 1].x)}</span>
        </div>
      )}
      {legend && (
        <div className="chart-key bars-key">
          {keys.map((k, i) => (
            <span key={k}>
              <i className={`key seg-${slug(k)}`} />
              {legend[k] ?? k} <b>{sums[i]}</b>
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/** One column of `RateColumns`: a period and its hit rates per rung. */
export interface RateBucket {
  key: string | number;
  /** Under the column: the period ("Oct 14"). */
  label: string;
  /** Under the label: what it was counted over ("64 measured"). */
  sub?: string;
  /** Measured signals in the period. 0 is a GAP, drawn as one, never a 0%. */
  measured: number;
  /** Rung ("2", "5", "10") -> percent of the measured that reached it. */
  rates: Record<string, number | null>;
  /** Under the meaningful sample: drawn quieter, and said on hover. */
  small?: boolean;
  /** A period the window cuts (the oldest): said on hover. */
  partial?: boolean;
}

/** The scale's top for a set of percentages: the next round step up, so a
 *  20% best reads as a fifth of 25%-or-so, never as a sliver of 100%. */
export function niceTop(v: number): number {
  for (const t of [10, 20, 25, 40, 50, 60, 80, 100]) if (v <= t) return t;
  return 100;
}

/**
 * HIT RATES OVER TIME (the Signal Scoreboard, 2026-10-21): one column per
 * period, NESTED -- every 10x is a 5x and every 5x a 2x, so the 5x and 10x
 * fills stand inside the 2x one from the floor, darker as the rung rises.
 * The 2x share is written over each column. A period with nothing measured
 * is a dashed gap with a dash, never a 0% bar. Bars move by FLIP when the
 * data changes (a window switch), like every chart here.
 */
export function RateColumns({
  buckets,
  rungs,
  height = 220,
  note,
  hint,
}: {
  buckets: RateBucket[];
  /** Lowest first ("2", "5", "10"): the first is the column's height. */
  rungs: string[];
  height?: number;
  note?: string;
  /** The column's hover, in the page's words. */
  hint?: (b: RateBucket) => string;
}) {
  const lead = rungs[0];
  const top = niceTop(Math.max(0, ...buckets.map((b) => b.rates[lead] ?? 0)));
  const size = (v: number | null | undefined) => (v ? (v / top) * 100 : 0);
  const box = useMarkMorph<HTMLDivElement>(buckets.map((b) =>
    rungs.map((r) => `${b.key}:${r}:${size(b.rates[r]).toFixed(2)}`).join(",")).join(";"));
  if (!buckets.length) return <Empty note={note ?? "Nothing in this window."} />;
  const ticks = [0, top / 2, top];
  // Where columns get narrow (a phone, 13 weeks) only every `step`-th
  // period keeps its date, counted back from the newest so it always has one.
  const step = Math.max(1, Math.ceil(buckets.length / 6));
  return (
    <div className="ratecols" ref={box}>
      <div className="rc-plot" style={{ height }}>
        <div className="rc-grid" aria-hidden="true">
          {ticks.map((t) => (
            <span key={t} style={{ bottom: `${(t / top) * 100}%` }}><em>{t}%</em></span>
          ))}
        </div>
        <div className="rc-cols">
          {buckets.map((b) => {
            const v = b.rates[lead];
            const empty = !b.measured;
            return (
              <div className="rc-col" key={b.key} data-empty={empty || undefined}
                   data-small={(!empty && b.small) || undefined}
                   title={hint ? hint(b) : undefined}>
                {/* Lifted by its own height -- the column's -- so the figure
                    rides the bar's top on a transform, never on `bottom`. */}
                <span className="rc-val" style={{ transform: `translateY(-${size(v)}%)` }}>
                  {empty || v === null || v === undefined ? "—"
                    : `${v >= 10 || v === 0 ? v.toFixed(0) : v.toFixed(1)}%`}
                </span>
                <div className="rc-bar">
                  {!empty && rungs.map((r) => {
                    const s = size(b.rates[r]);
                    if (!(s > 0)) return null;
                    return (
                      <i key={r} className={`rc-fill rc-r${r}`} style={{ height: `${s}%` }}
                         data-mark={`${b.key}:${r}`} data-size={s} data-axis="y" />
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>
      <div className="rc-axis" aria-hidden="true">
        {buckets.map((b, i) => (
          <span key={b.key} data-tick={(buckets.length - 1 - i) % step === 0 || undefined}>
            <b>{b.label}</b>
            {b.sub && <em>{b.sub}</em>}
          </span>
        ))}
      </div>
    </div>
  );
}

/** Horizontal comparison bars. Negative values run left, positive right. */
export function HBars({
  rows,
  format = (v: number) => v.toFixed(0),
  note,
  max: fixedMax,
}: {
  /** `href`: the row is a link to it, the whole row the target (owner,
   *  2026-10-27: Good wallets' bars "should be clickable"). */
  rows: { label: string; value: number | null; hint?: string; href?: string }[];
  format?: (v: number) => string;
  note?: string;
  /** A FIXED scale (100 for a rate): without it the longest bar fills the
   *  track, so 60% would read as full. */
  max?: number;
}) {
  const real = rows.filter((r) => r.value !== null) as {
    label: string;
    value: number;
    hint?: string;
  }[];
  const max = fixedMax ?? Math.max(...real.map((r) => Math.abs(r.value)), 1);
  const anyNegative = real.some((r) => r.value < 0);
  const width = (v: number) => (Math.abs(v) / max) * (anyNegative ? 50 : 100);
  // The side is part of the key: a bar that crossed zero grows on its new
  // side rather than scaling through the middle.
  const markOf = (label: string, v: number) => `${label}${v < 0 ? "-" : "+"}`;
  const box = useMarkMorph<HTMLDivElement>(
    real.map((r) => `${markOf(r.label, r.value)}:${width(r.value).toFixed(2)}`).join(","));
  if (!real.length) return <Empty note={note ?? "Nothing measured yet."} />;

  return (
    <div className="hbars" ref={box}>
      {rows.map((r) => {
        const body = (<>
          <span className="hbar-label" title={r.label}>{r.label}</span>
          <span className="hbar-track">
            {r.value === null ? (
              // Not a zero-length bar. A zero-length bar is a measurement.
              <span className="hbar-unknown">not measured</span>
            ) : (
              <span
                className={`hbar-fill ${r.value < 0 ? "neg" : "pos"}`}
                data-mark={markOf(r.label, r.value)}
                data-size={width(r.value)} data-axis="x"
                style={{
                  width: `${width(r.value)}%`,
                  marginLeft: anyNegative && r.value >= 0 ? "50%" : undefined,
                  marginRight: anyNegative && r.value < 0 ? "50%" : undefined,
                }}
              />
            )}
          </span>
          <span className="hbar-value">
            {r.value === null ? "—" : format(r.value)}
            {r.hint && <em className="muted small"> {r.hint}</em>}
          </span>
        </>);
        return r.href
          ? <Link className="hbar-row hbar-link" key={r.href} to={r.href}
                  aria-label={`Open ${r.label}`}>{body}</Link>
          : <div className="hbar-row" key={r.label}>{body}</div>;
      })}
    </div>
  );
}

/** A 0-100 meter, used for scores. Null renders as its §18 state, never 0.
 *
 *  It used to render the words "not judged", which `lib/ui.tsx` names
 *  explicitly as one of the five private spellings the §18 vocabulary was
 *  written to replace -- and the same null rendered as a ScoreChip dash two
 *  columns away on the same page. `missing` lets a caller say WHICH kind of
 *  absence it is; the default, INSUFFICIENT DATA, is what "not judged"
 *  was reaching for. */
export function Meter({
  value,
  label,
  hint,
  missing = "insufficient",
}: {
  value: number | null | undefined;
  label: string;
  hint?: string;
  missing?: State;
}) {
  const box = useMarkMorph<HTMLDivElement>(value == null ? "" : value.toFixed(2));
  if (value === null || value === undefined)
    return (
      <div className="meter" ref={box}>
        <span className="meter-label">{label}</span>
        <span className="meter-none"><DataState state={missing} /></span>
      </div>
    );
  const tone = value >= 70 ? "high" : value >= 40 ? "mid" : "low";
  return (
    <div className="meter" title={hint} ref={box}>
      <span className="meter-label">{label}</span>
      <span className="meter-track">
        <span className={`meter-fill ${tone}`} style={{ width: `${value}%` }}
              data-mark="v" data-size={value} data-axis="x" />
      </span>
      <span className="meter-value">{value.toFixed(0)}</span>
    </div>
  );
}

export function slug(s: string): string {
  return s.replace(/[^a-z0-9]+/gi, "-").toLowerCase();
}
