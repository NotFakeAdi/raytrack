// A hero instrument: a value, its direction, how old it is, and a way in.
//
// Part 14 asks every top metric for four things, and each one prevents a
// specific misreading. The value alone cannot say whether 75 is busy or dead
// (the trend), whether it is current (the age), or where the 75 came from
// (the click). A trend is only drawn from two real counts: a missing previous
// window prints nothing rather than "+100%", which is what a comparison
// against a failed read would say.

import { useId } from "react";
import { Link } from "react-router-dom";
import type { Freshness } from "../lib/refresh";
import { useAgeSeconds } from "../lib/refresh";
import { useReveal } from "../lib/motion";
import { Icon, type IconName } from "../lib/icons";

export interface Trend {
  current: number | null | undefined;
  previous: number | null | undefined;
}

export function TrendChip({ trend, label = "vs prev", invert = false }: {
  trend: Trend | null | undefined;
  label?: string;
  /** For counts where more is worse (failures). */
  invert?: boolean;
}) {
  const cur = trend?.current;
  const prev = trend?.previous;
  if (cur == null || prev == null) return null;
  if (prev === 0 && cur === 0) return <span className="trend flat">no change</span>;
  if (prev === 0) return <span className="trend up" title={`${label}: 0`}>▲ new</span>;
  const d = ((cur - prev) / prev) * 100;
  if (Math.abs(d) < 1) return <span className="trend flat" title={`${label}: ${prev}`}>≈ flat</span>;
  const up = d > 0;
  const good = invert ? !up : up;
  return (
    <span className={`trend ${good ? "up" : "down"}`} title={`${label}: ${prev.toLocaleString()}`}>
      {up ? "▲" : "▼"} {Math.abs(d) >= 1000 ? ">999" : Math.abs(d).toFixed(0)}%
    </span>
  );
}

/** A small area chart of a bucketed count. Nothing drawn for no data. */
export function Spark({ values }: { values: number[] | null | undefined }) {
  // Each instance its own gradient id: five instruments all declared
  // `kpi-fill`, and `url(#kpi-fill)` could resolve to one not rendered.
  const id = `kpi-fill-${useId().replace(/:/g, "")}`;
  if (!values || values.length < 2 || values.every((v) => v === 0)) return null;
  const w = 200;
  const h = 34;
  const max = Math.max(...values, 1);
  const step = w / (values.length - 1);
  const pts = values.map((v, i) => [i * step, h - 2 - (v / max) * (h - 6)]);
  const line = pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `${line} L${w},${h} L0,${h} Z`;
  return (
    <svg className="kpi-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none"
         role="img" aria-label="trend over the window">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          {/* Colour AND strength are the stylesheet's (`.kpi-spark stop`,
              --chart-area-alpha), so the fill follows the theme. */}
          <stop offset="0" />
          <stop offset="1" stopOpacity="0" />
        </linearGradient>
      </defs>
      <path className="area" d={area} fill={`url(#${id})`} />
      <path className="line" d={line} />
    </svg>
  );
}

function Age({ state, updatedAt }: { state: Freshness; updatedAt: number | null }) {
  const age = useAgeSeconds(updatedAt);
  if (state === "loading") return <span>loading…</span>;
  if (state === "error") return <span className="bad">UNAVAILABLE</span>;
  if (state === "stale") return <span className="warn">STALE · {age ?? "—"}s old</span>;
  return <span>updated {age == null ? "now" : `${age}s ago`}</span>;
}

export default function Kpi({
  icon, label, value, tone, trend, trendLabel, hint, series, to, live, invert,
}: {
  icon: IconName;
  label: string;
  value: React.ReactNode;
  tone?: "ok" | "warn" | "bad";
  trend?: Trend | null;
  trendLabel?: string;
  hint?: React.ReactNode;
  series?: number[] | null;
  to: string;
  live: { state: Freshness; updatedAt: number | null };
  invert?: boolean;
}) {
  // The five instruments arrive as one ripple. A data attribute, so this
  // adds no class and changes nothing about the owner's layout.
  const reveal = useReveal<HTMLAnchorElement>();
  return (
    <Link to={to} ref={reveal} className={`kpi ${tone ? `tone-${tone}` : ""}`}>
      <div className="kpi-top">
        <span className="kpi-icon"><Icon name={icon} size={16} /></span>
        <span className="kpi-label">{label}</span>
        <span className="kpi-go" aria-hidden="true">→</span>
      </div>
      <div className={`kpi-value ${tone ?? ""}`}>{value}</div>
      <div className="kpi-row">
        <TrendChip trend={trend} label={trendLabel} invert={invert} />
        {hint && <span className="kpi-hint">{hint}</span>}
      </div>
      <Spark values={series} />
      <div className="kpi-foot">
        <Age state={live.state} updatedAt={live.updatedAt} />
        <span>open</span>
      </div>
    </Link>
  );
}
