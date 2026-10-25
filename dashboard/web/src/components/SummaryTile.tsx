// A summary figure, conclusion first (the 2026-10-14 UX brief and the
// owner's references 166/170: "KPI cards (big value + a small delta
// chip)").
//
// `Stat` grew a value, a label and a hint that pages filled with whatever
// they had: a hint that was the basis on one page and a footnote on the
// next, and a tile row that left a hole at the end (four tiles in three
// columns). A tile here says ONE figure, what it is, what it was counted
// from (`basis`), and how it moved (`delta`, only when the change is
// known -- an unknown change draws no chip, never "0%"). The term's
// meaning is one hover away (`term`). `SummaryRow` lays tiles out without
// holes. The Command Centre keeps its own instrument (`Kpi.tsx`).

import { Children, useEffect, useLayoutEffect, useRef, useState } from "react";
import { motionMs, reducedMotion } from "../lib/motion";
import { Link } from "react-router-dom";
import { Icon } from "../lib/icons";
import { Tip } from "../lib/ui";

/** The chip a page-level tile opens with (v3, 2026-10-25: KPI cards with an
 *  identity), chosen from what the label names. Decoration, so it carries
 *  no fact the label does not -- an unknown word gets the neutral glyph. */
const ICON_WORDS: [RegExp, string][] = [
  [/p&l|profit|realised|realized|value|worth|usd|\$/i, "chart"],
  [/win rate|hit|rate/i, "target"],
  [/good|roster|proven|consistent/i, "trophy"],
  [/track|watch/i, "binoculars"],
  [/alert|event|signal|wins/i, "bell"],
  [/scan|holder|trader|found/i, "scan"],
  [/rule|warn|stale|fail|blocked|not current|negative/i, "alert"],
  [/24h|7d|today|active|live|ago|time|dca/i, "clock"],
  [/token|coin/i, "coins"],
  [/wallet|room|people|user/i, "wallet"],
];
function iconFor(label: string): string {
  return ICON_WORDS.find(([re]) => re.test(label))?.[1] ?? "layers";
}

/** A row at least this wide is not a phone's (`SummaryRow wide`). */
const WIDE_ROW = 600;

export interface Delta {
  /** The change against the previous window; null/undefined draws no chip. */
  change: number | null | undefined;
  /** How the change reads: `(n) => pct(n)`. Defaults to a signed number. */
  format?: (n: number) => string;
  /** Which way is good. Money up is "up"; failures up is "down". */
  better?: "up" | "down";
  /** What it is compared with, on hover: "vs the previous 24h". */
  vs?: string;
}

export function DeltaChip({ change, format, better = "up", vs }: Delta) {
  if (change == null || Number.isNaN(change)) return null;
  if (change === 0) return <span className="trend flat" title={vs}>no change</span>;
  const good = (change > 0) === (better === "up");
  const shown = format ? format(Math.abs(change)) : Math.abs(change).toLocaleString();
  return (
    <span className={`trend ${good ? "up" : "down"}`} title={vs}>
      {change > 0 ? "▲" : "▼"} {shown}
    </span>
  );
}

export interface SummaryTileProps {
  /** What the figure is: "Realised P&L", "Active · 24h". */
  label: string;
  /** The figure, already formatted. null/undefined draws a dash. */
  value: React.ReactNode;
  /** ONE line saying what it was counted from: "42 positions across 17 tokens". */
  basis?: React.ReactNode;
  delta?: Delta;
  /** What the label's term means, one hover or focus away. */
  term?: React.ReactNode;
  /** The whole tile opens this (a router path). */
  href?: string;
  /** Money and status only: the value's colour. */
  tone?: "ok" | "warn" | "bad" | "muted";
  /** The read has not answered yet: a skeleton where the figure goes. */
  loading?: boolean;
}

/** "$9.8K" -> ["$", "9.8", "K"]: the one number in a formatted figure. */
const FIGURE = /^([^\d-]*?)(-?\d[\d,]*(?:\.\d+)?)(.*)$/;

/**
 * A figure that COUNTS UP to itself the first time it is drawn (owner,
 * 2026-10-25: "it feels static"). Only the number moves -- "$", "K", "%" and
 * the decimals stay exactly as the page formatted them, and the last frame
 * IS the page's own string. A later change of value is shown at once (the
 * live kit's Ticker says a change; this says arrival). Nothing counts under
 * reduced motion or in a hidden tab, and a timer finishes it whatever the
 * frames do, so a figure can never be left part-way.
 */
export function CountUp({ text }: { text: string }) {
  const m = FIGURE.exec(text);
  const target = m ? parseFloat(m[2].replace(/,/g, "")) : NaN;
  const counts = !!m && Number.isFinite(target) && target !== 0;
  const fmt = (v: number) => {
    if (!m) return text;
    const dec = (m[2].split(".")[1] ?? "").length;
    const body = m[2].includes(",")
      ? v.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec })
      : v.toFixed(dec);
    return m[1] + body + m[3];
  };
  const first = useRef(true);
  const [shown, setShown] = useState(() =>
    counts && !reducedMotion() && !document.hidden ? fmt(0) : text);
  useEffect(() => {
    if (!first.current || !counts || reducedMotion() || document.hidden) {
      first.current = false;
      setShown(text);
      return;
    }
    first.current = false;
    const dur = motionMs("--dur-tick", 900);
    const t0 = performance.now();
    let raf = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / dur);
      setShown(k < 1 ? fmt(target * (1 - Math.pow(1 - k, 3))) : text);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    const done = window.setTimeout(() => setShown(text), dur + 120);
    return () => { cancelAnimationFrame(raf); window.clearTimeout(done); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return <>{shown}</>;
}

export function SummaryTile({ label, value, basis, delta, term, href, tone, loading }: SummaryTileProps) {
  return (
    <div className={`sum-tile${href ? " linked" : ""}`}>
      <div className="sum-head">
        <span className={`sum-icon${tone && tone !== "muted" ? ` ${tone}` : ""}`} aria-hidden="true">
          <Icon name={iconFor(label)} size={16} />
        </span>
        {href
          ? <Link className="sum-label sum-link" to={href}>{label}</Link>
          : <span className="sum-label">{label}</span>}
        {term && (
          <Tip tip={term} label={`What "${label}" means`} className="sum-term">
            <span className="note-tip" aria-hidden="true">i</span>
          </Tip>
        )}
      </div>
      <div className="sum-value-row">
        <span className={`sum-value${tone ? ` ${tone}` : ""}`}>
          {loading ? <span className="skel-row" aria-label="Loading" />
            : typeof value === "string" || typeof value === "number"
              ? <CountUp text={String(value)} /> : value ?? "—"}
        </span>
        {!loading && delta && <DeltaChip {...delta} />}
      </div>
      {basis && <span className="sum-basis">{basis}</span>}
    </div>
  );
}

/**
 * Tiles in rows without holes. The column count is BALANCED from the row's
 * own width -- the most that fit at `min` px, then as few rows as that
 * allows, spread evenly (4 tiles: 4, or 2 + 2, never 3 + 1) -- and a short
 * last row's tiles grow to fill it. Measured from the row, not the
 * viewport: `main` changes width when the sidebar collapses.
 */
export function SummaryRow({ children, min = 160, wide, label }: {
  children: React.ReactNode;
  /** The narrowest a tile may be, in px. */
  min?: number;
  /** The narrowest a tile may be once the row is wider than a phone
   *  (WIDE_ROW), where a tile pads more: one `min` cannot keep a phone's
   *  two-by-two AND stop four cramped tiles at 1024 (the rd-command
   *  review, D7). Defaults to `min`. */
  wide?: number;
  /** What the row summarises, for a screen reader. */
  label?: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const n = Children.toArray(children).length;
  const [cols, setCols] = useState(Math.max(1, n));
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || n === 0) return;
    const fit = () => {
      const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
      const least = wide != null && el.clientWidth >= WIDE_ROW ? wide : min;
      const most = Math.max(1, Math.floor((el.clientWidth + gap) / (least + gap)));
      const rows = Math.ceil(n / Math.min(n, most));
      setCols(Math.ceil(n / rows));
    };
    fit();
    // Not a clock: it fires when the row's width changes, and only then.
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [n, min, wide]);
  return (
    <div className="sum-row" ref={ref} role={label ? "group" : undefined} aria-label={label}
         style={{ "--cols": cols } as React.CSSProperties}>
      {children}
    </div>
  );
}

export default SummaryTile;
