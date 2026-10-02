import { DataState, type State } from "./ui";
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
}: {
  points: Point[];
  height?: number;
  format?: (v: number) => string;
  zeroLine?: boolean;
  note?: string;
  /** Vertical ticks at moments that really happened (an alert, a detection).
   *  Only drawn inside the plotted range; nothing is interpolated. */
  markers?: { x: number; label: string; kind?: string }[];
}) {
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
  let cur: string[] = [];
  points.forEach((p) => {
    if (p.y === null) {
      if (cur.length > 1) runs.push(cur.join(" "));
      cur = [];
      return;
    }
    cur.push(`${cur.length ? "L" : "M"}${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`);
  });
  if (cur.length > 1) runs.push(cur.join(" "));

  const last = real[real.length - 1];
  const rising = last.y >= real[0].y;

  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none"
           className={rising ? "line-up" : "line-down"}>
        {zeroLine && lo < 0 && hi > 0 && (
          <line x1={pad.l} x2={W - pad.r} y1={py(0)} y2={py(0)}
                className="axis" />
        )}
        {runs.map((d, i) => (
          <path key={i} d={d} fill="none" strokeWidth="1.8" className="series" />
        ))}
        {markers.filter((m) => m.x >= x0 && m.x <= x1).map((m, i) => (
          <line key={`m${i}`} x1={px(m.x)} x2={px(m.x)} y1={pad.t} y2={H - pad.b}
                className={`marker marker-${m.kind ?? "event"}`}>
            <title>{m.label}</title>
          </line>
        ))}
      </svg>
      <div className="chart-legend">
        <span className="muted">{format(real[0].y)}</span>
        <span className={rising ? "ok" : "bad"}>{format(last.y)}</span>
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
}: {
  buckets: { x: number; values: Record<string, number> }[];
  keys: string[];
  height?: number;
  label?: (x: number) => string;
  note?: string;
}) {
  if (!buckets.length) return <Empty note={note ?? "Nothing in this window."} />;
  const totals = buckets.map((b) =>
    keys.reduce((a, k) => a + (b.values[k] ?? 0), 0),
  );
  const max = Math.max(1, ...totals);
  const gap = buckets.length > 40 ? 0.5 : 2;

  return (
    <div className="chart">
      <div className="bars" style={{ height }}>
        {buckets.map((b, i) => (
          <div className="bar-col" key={b.x} style={{ marginInline: gap / 2 }}
               title={`${label ? label(b.x) : b.x}: ${totals[i]}`}>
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
    </div>
  );
}

/** Horizontal comparison bars. Negative values run left, positive right. */
export function HBars({
  rows,
  format = (v: number) => v.toFixed(0),
  note,
}: {
  rows: { label: string; value: number | null; hint?: string }[];
  format?: (v: number) => string;
  note?: string;
}) {
  const real = rows.filter((r) => r.value !== null) as {
    label: string;
    value: number;
    hint?: string;
  }[];
  if (!real.length) return <Empty note={note ?? "Nothing measured yet."} />;
  const max = Math.max(...real.map((r) => Math.abs(r.value)), 1);
  const anyNegative = real.some((r) => r.value < 0);

  return (
    <div className="hbars">
      {rows.map((r) => (
        <div className="hbar-row" key={r.label}>
          <span className="hbar-label" title={r.label}>{r.label}</span>
          <span className="hbar-track">
            {r.value === null ? (
              // Not a zero-length bar. A zero-length bar is a measurement.
              <span className="hbar-unknown">not measured</span>
            ) : (
              <span
                className={`hbar-fill ${r.value < 0 ? "neg" : "pos"}`}
                style={{
                  width: `${(Math.abs(r.value) / max) * (anyNegative ? 50 : 100)}%`,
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
        </div>
      ))}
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
  if (value === null || value === undefined)
    return (
      <div className="meter">
        <span className="meter-label">{label}</span>
        <span className="meter-none"><DataState state={missing} /></span>
      </div>
    );
  const tone = value >= 70 ? "high" : value >= 40 ? "mid" : "low";
  return (
    <div className="meter" title={hint}>
      <span className="meter-label">{label}</span>
      <span className="meter-track">
        <span className={`meter-fill ${tone}`} style={{ width: `${value}%` }} />
      </span>
      <span className="meter-value">{value.toFixed(0)}</span>
    </div>
  );
}

export function slug(s: string): string {
  return s.replace(/[^a-z0-9]+/gi, "-").toLowerCase();
}
