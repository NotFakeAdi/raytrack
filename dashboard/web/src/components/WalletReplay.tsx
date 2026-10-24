// THE REPLAY CARD (the next-level brief, owner, 2026-10-21: "WALLET REPLAY:
// the wallet's buys/sells as markers on the token's price chart + a FOLLOW
// SIMULATOR ('if you had copied this wallet with $100 per buy' -> an equity
// curve)"). The wallet page's prominent card in the MAIN column.
//
// ONE read (`services/wallet_replay`, built off the event loop and cached):
// the picker of the wallet's traded tokens, one token's STORED candles with
// its buys (green) and sells (red) as markers sized by USD, and the
// simulator at the stake typed here. Nothing is drawn that the read did not
// carry: no candle is interpolated, a window still being fetched SAYS so
// (the markers then sit at the wallet's own fills, with no line between
// them), an unpriced trade sits on the time rail -- it has no price to be
// placed at -- and the simulator's basis and everything it left out are
// the server's words, said every time.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { Skeleton, num, pct, price, usd, StaleNote } from "../lib/ui";
import { Ticker } from "./Live";
import { ReadFailedBlock } from "./StateBlock";

interface TokenRow {
  token: string;
  symbol: string | null;
  buys: number;
  sells: number;
  priced_buys: number;
  priced_sells: number;
  transfers_out: number;
  invested_usd: number | null;
  realised_usd: number | null;
  open: boolean;
  first_ts: number | null;
  last_ts: number | null;
}

interface Marker {
  ts: number;
  side: "buy" | "sell";
  qty: number;
  usd: number | null;
  price_usd: number | null;
  mcap_usd: number | null;
  mcap_kind: string | null;
  mcap_basis: string | null;
  share_sold: number | null;
  tx: string | null;
}

interface ChartData {
  token: string;
  symbol: string | null;
  state: "ok" | "partial" | "fetching" | "queue_full" | "unavailable" | "none";
  why: string | null;
  tf: string | null;
  window: [number, number] | null;
  coverage: "whole" | "part" | null;
  candles: [number, number, number, number, number][];
  candle_step?: number;
  clipped_from?: number | null;
  markers: Marker[];
  moves: { ts: number; qty: number; internal: boolean }[];
  /** Unpriced markers DRAWN (on the time rail), and those the cut left off. */
  unpriced: number;
  unpriced_dropped?: number;
  markers_dropped: number;
  moves_total?: number;
  moves_dropped?: number;
  avg_entry_usd: number | null;
  avg_exit_usd: number | null;
  open: boolean;
  supply: number | null;
  supply_basis: string | null;
  price_now: { usd: number; at: number | null; usable: boolean; source: string | null } | null;
}

interface SimData {
  ok: boolean;
  state: "ok" | "none";
  why?: string;
  stake: number;
  staked_usd?: number;
  pnl_usd?: number;
  value_usd?: number;
  return_pct?: number | null;
  /** A bag the follower would still hold has no stored price and counts at
   *  $0: P&L, Return and Worth are FLOORS, said "at least". */
  floor?: boolean;
  open_floor?: number;
  floor_cost_usd?: number;
  buys_followed?: number;
  tokens_followed?: number;
  closed?: number;
  wins?: number;
  win_rate?: number | null;
  open_marked?: number;
  max_drawdown_usd?: number;
  max_drawdown_pct?: number | null;
  curve: { ts: number; pnl: number; staked: number; mark?: boolean; floor?: boolean }[];
  by_token?: { token: string; symbol: string | null; staked: number; pnl: number;
               return_pct: number | null; open: boolean; floor?: boolean }[];
  by_token_total?: number;
  lines: { basis: string; left_out: string[]; history: string;
           drawdown?: string; floor?: string | null };
}

interface Replay {
  ok: boolean;
  state: "ready" | "computing" | "failed";
  reason?: string;
  why?: string;
  tokens: TokenRow[];
  tokens_total: number;
  token: string | null;
  chart: ChartData | null;
  sim: SimData | null;
}

/** A width measured from the element itself (the card is narrower than the
 *  window on a desktop and the whole window on a phone). */
function useWidth<T extends HTMLElement>(): [(el: T | null) => void, number] {
  const [w, setW] = useState(0);
  const ro = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: T | null) => {
    ro.current?.disconnect();
    if (!el) return;
    setW(el.clientWidth);
    ro.current = new ResizeObserver((es) => {
      const cw = Math.round(es[0]?.contentRect.width ?? el.clientWidth);
      setW((old) => (Math.abs(old - cw) >= 1 ? cw : old));
    });
    ro.current.observe(el);
  }, []);
  useEffect(() => () => ro.current?.disconnect(), []);
  return [ref, w];
}

const shortAddr = (a: string) => `${a.slice(0, 4)}…${a.slice(-4)}`;
const symOf = (t: { symbol: string | null; token: string }) => t.symbol || shortAddr(t.token);

function dayWords(ts: number, span: number): string {
  const d = new Date(ts * 1000);
  return span < 3 * 86400
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function whenWords(ts: number): string {
  return new Date(ts * 1000).toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function dateWords(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
}

/** While a chart's candles are being fetched the card asks again -- every
 *  20s at first, slower each time the answer comes back unchanged, and not
 *  at all after POLL_GIVE_UP unchanged answers (the review: a refused fetch
 *  is retried for 30 minutes, and every answer past BASE_TTL rebuilt the
 *  wallet's whole replay in the pool, every 90s, for as long as the tab
 *  stayed open). */
const POLL_BACKOFF_S = [20, 40, 80, 160, 300];
const POLL_GIVE_UP = 10;

function ticks(lo: number, hi: number, n: number): number[] {
  if (!(hi > lo)) return [lo];
  return Array.from({ length: n }, (_, i) => lo + ((hi - lo) * i) / (n - 1));
}

// ----------------------------------------------------------- the chart --

function PriceChart({ c, width, stalled }: { c: ChartData; width: number; stalled: boolean }) {
  const [hover, setHover] = useState<{ x: number; y: number; m?: Marker; k?: number } | null>(null);
  const phone = width < 560;
  const W = Math.max(280, width);
  const H = phone ? 240 : 320;
  const pad = { l: 8, r: phone ? 58 : 72, t: 14, b: 40 };
  const railY = H - 14;
  const priced = useMemo(() => c.markers.filter((m) => m.price_usd != null), [c]);
  const rail = c.markers.filter((m) => m.price_usd == null);
  // A candle the eye can read is a few pixels wide: at this card's width,
  // consecutive stored candles are merged (first open, highest high,
  // lowest low, last close), so a peak is never thinned away.
  const baseStep = c.candle_step ?? (c.candles.length > 1 ? c.candles[1][0] - c.candles[0][0] : 3600);
  const fit = Math.max(24, Math.floor((W - pad.l - pad.r) / 7));
  const [candles, step] = useMemo(() => {
    const src = c.candles;
    if (src.length <= fit) return [src, baseStep] as const;
    const k = Math.ceil(src.length / fit);
    const out: [number, number, number, number, number][] = [];
    for (let i = 0; i < src.length; i += k) {
      const part = src.slice(i, i + k);
      out.push([part[0][0], part[0][1], Math.max(...part.map((r) => r[2])),
                Math.min(...part.map((r) => r[3])), part[part.length - 1][4]]);
    }
    return [out, baseStep * k] as const;
  }, [c, fit, baseStep]);

  const geo = useMemo(() => {
    const xs: number[] = [];
    const ys: number[] = [];
    for (const k of candles) { xs.push(k[0]); ys.push(k[2], k[3]); }
    for (const m of c.markers) xs.push(m.ts);
    for (const m of priced) ys.push(m.price_usd as number);
    for (const v of [c.avg_entry_usd, c.avg_exit_usd]) if (v) ys.push(v);
    if (c.price_now?.usable && c.price_now.usd) ys.push(c.price_now.usd);
    let x0 = c.window?.[0] ?? Math.min(...xs);
    let x1 = c.window?.[1] ?? Math.max(...xs);
    if (!(x1 > x0)) { x0 -= 43200; x1 += 43200; }
    let y0 = Math.min(...ys);
    let y1 = Math.max(...ys);
    if (!Number.isFinite(y0) || !Number.isFinite(y1)) { y0 = 0; y1 = 1; }
    if (!(y1 > y0)) { y0 *= 0.9; y1 *= 1.1; }
    const padY = (y1 - y0) * 0.08;
    return { x0, x1, y0: Math.max(0, y0 - padY), y1: y1 + padY };
  }, [c, priced, candles]);

  const px = (x: number) => pad.l + ((x - geo.x0) / (geo.x1 - geo.x0)) * (W - pad.l - pad.r);
  const py = (y: number) => pad.t + (1 - (y - geo.y0) / (geo.y1 - geo.y0)) * (railY - 18 - pad.t);
  const bodyW = Math.max(1, Math.min(14, ((W - pad.l - pad.r) * step) / (geo.x1 - geo.x0) * 0.68));
  const maxUsd = Math.max(1, ...c.markers.map((m) => m.usd).filter((v): v is number => v != null));
  const rOf = (m: Marker) => (m.usd ? 5 + 11 * Math.sqrt(m.usd / maxUsd) : 4);
  const span = geo.x1 - geo.x0;
  const yt = ticks(geo.y0, geo.y1, phone ? 4 : 5);
  const xt = ticks(geo.x0, geo.x1, phone ? 3 : 6);
  // A level's label sits at the right end of its line unless a marker
  // covers that spot; then at the left end (a buy usually opens the chart,
  // so the right is the default).
  const labelAt = (v: number, text: string): { x: number; anchor: "start" | "end" } => {
    const y = py(v) - 5;
    const right = W - pad.r - 6;
    const left = pad.l + 4;
    const w = text.length * 6.4 + 6;
    const near = (x0: number, x1: number) => priced.some((m) => {
      const mx = px(m.ts);
      const r = rOf(m);
      return mx + r > x0 && mx - r < x1 && Math.abs(py(m.price_usd as number) - y) < r + 8;
    });
    return near(right - w, right) && !near(left, left + w)
      ? { x: left, anchor: "start" } : { x: right, anchor: "end" };
  };

  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    const y = ((e.clientY - box.top) / box.height) * H;
    let best: Marker | undefined;
    let bd = Infinity;
    for (const m of c.markers) {
      const my = m.price_usd != null ? py(m.price_usd) : railY;
      const d = Math.hypot(px(m.ts) - x, my - y);
      if (d < rOf(m) + 6 && d < bd) { bd = d; best = m; }
    }
    if (best) { setHover({ x: px(best.ts), y: best.price_usd != null ? py(best.price_usd) : railY, m: best }); return; }
    if (!candles.length || x < pad.l || x > W - pad.r) { setHover(null); return; }
    const ts = geo.x0 + ((x - pad.l) / (W - pad.l - pad.r)) * span;
    let k = 0;
    let kd = Infinity;
    candles.forEach((cd, i) => { const d = Math.abs(cd[0] + step / 2 - ts); if (d < kd) { kd = d; k = i; } });
    setHover({ x: px(candles[k][0] + step / 2), y: py(candles[k][4]), k });
  };

  const cd = hover?.k != null ? candles[hover.k] : null;
  const legend = cd
    ? { when: whenWords(cd[0]), o: cd[1], h: cd[2], l: cd[3], cl: cd[4] }
    : null;
  const lastC = candles[candles.length - 1];
  // A finer stored range holds more candles than one read draws, so the
  // read starts late (`clipped_from`): the window before it is SHADED and
  // said, never left as blank chart under the opening buys (the review).
  const clipX = c.clipped_from != null && c.clipped_from > geo.x0
    ? Math.min(W - pad.r, px(c.clipped_from)) : null;
  // What the drawn candles span, for a note that says "part of the window".
  const drawn = candles.length
    ? `${dateWords(candles[0][0])} to ${dateWords(lastC[0] + step)}` : null;
  const note = c.state === "ok" ? null
    : c.state === "fetching"
      ? (c.candles.length
        ? "More candles for this window are being fetched in the background (GeckoTerminal)."
        : "Candles for this window are being fetched in the background (GeckoTerminal); the trades sit at the wallet's own fill prices until they land.")
        + (stalled ? " This card has stopped asking; open the page again to check." : "")
      : c.state === "queue_full"
        ? `Candles not queued: ${c.why ?? "the background list is full"}.`
          + (c.candles.length ? " What is stored is drawn." : "")
        : c.candles.length
          // Candles ARE drawn: the note says how much of the window they
          // cover, never "No candles" over a chart full of them.
          ? `Stored candles cover only ${drawn} of this window${c.why ? ` (${c.why})` : ""}. `
            + "Outside that the trades sit at their own fill prices."
          : `No candles${c.why ? `: ${c.why}` : " are stored for this window"}. `
            + "The trades sit at the wallet's own fill prices.";

  return (
    <div className="wr-chart" data-has-candles={c.candles.length ? "" : undefined}>
      <div className="wr-ohlc" aria-hidden={!legend}>
        {legend ? (
          <>
            <b>{legend.when}</b>
            <span>O <i>{price(legend.o)}</i></span>
            <span>H <i>{price(legend.h)}</i></span>
            <span>L <i>{price(legend.l)}</i></span>
            <span>C <i className={legend.cl >= legend.o ? "up" : "down"}>{price(legend.cl)}</i></span>
            {c.supply != null && (
              <span title={`derived: the close times ${c.supply_basis ?? "the supply"}`}>
                MC ≈ <i>{usd(legend.cl * c.supply)}</i></span>
            )}
          </>
        ) : lastC ? (
          <>
            <b>{symOf(c)}</b>
            <span>{c.tf} candles · stored</span>
            <span>last close <i>{price(lastC[4])}</i></span>
          </>
        ) : (
          <>
            <b>{symOf(c)}</b>
            <span>the wallet's own fills</span>
          </>
        )}
      </div>
      <svg className="wr-svg" viewBox={`0 0 ${W} ${H}`} width={W} height={H}
           onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={() => setHover(null)}
           role="img"
           aria-label={`${symOf(c)}: ${c.candles.length} stored candles, ${priced.length} priced trades`}>
        {yt.map((v, i) => (
          <g key={`y${i}`}>
            <line className="wr-grid" x1={pad.l} x2={W - pad.r} y1={py(v)} y2={py(v)} />
            <text className="wr-ylab" x={W - pad.r + 6} y={py(v) + 4}>{price(v)}</text>
          </g>
        ))}
        {xt.map((v, i) => (
          <text key={`x${i}`} className="wr-xlab" x={px(v)} y={H - 2}
                textAnchor={i === 0 ? "start" : i === xt.length - 1 ? "end" : "middle"}>
            {dayWords(v, span)}
          </text>
        ))}
        <line className="wr-rail-line" x1={pad.l} x2={W - pad.r} y1={railY} y2={railY} />
        {clipX != null && clipX > pad.l + 1 && (
          <g className="wr-clip">
            <rect x={pad.l} y={pad.t} width={clipX - pad.l} height={railY - 18 - pad.t} />
            <line x1={clipX} x2={clipX} y1={pad.t} y2={railY - 18} />
            {clipX - pad.l > 90 && (
              <text x={pad.l + 6} y={pad.t + 14}>earlier candles not drawn</text>
            )}
          </g>
        )}
        <g className="wr-candles" key={`k${c.token}`}>
          {candles.map((k, i) => {
            const up = k[4] >= k[1];
            const x = px(k[0] + step / 2);
            const top = py(Math.max(k[1], k[4]));
            const bot = py(Math.min(k[1], k[4]));
            return (
              <g key={i} className={up ? "wr-up" : "wr-down"}>
                <line x1={x} x2={x} y1={py(k[2])} y2={py(k[3])} />
                <rect x={x - bodyW / 2} y={top} width={bodyW} height={Math.max(1, bot - top)} />
              </g>
            );
          })}
        </g>
        {c.avg_entry_usd != null && (
          <g className="wr-level wr-entry">
            <line x1={pad.l} x2={W - pad.r} y1={py(c.avg_entry_usd)} y2={py(c.avg_entry_usd)} />
            <LevelLabel at={labelAt(c.avg_entry_usd, `avg entry ${price(c.avg_entry_usd)}`)}
                        y={py(c.avg_entry_usd) - 5} text={`avg entry ${price(c.avg_entry_usd)}`} />
          </g>
        )}
        {c.avg_exit_usd != null && (
          <g className="wr-level wr-exit">
            <line x1={pad.l} x2={W - pad.r} y1={py(c.avg_exit_usd)} y2={py(c.avg_exit_usd)} />
            <LevelLabel at={labelAt(c.avg_exit_usd, `avg exit ${price(c.avg_exit_usd)}`)}
                        y={py(c.avg_exit_usd) - 5} text={`avg exit ${price(c.avg_exit_usd)}`} />
          </g>
        )}
        {c.price_now?.usable && c.price_now.usd != null && (
          <g className="wr-now">
            <rect x={W - pad.r + 2} y={py(c.price_now.usd) - 9} width={pad.r - 4} height={18} rx={4} />
            <text x={W - pad.r + 6} y={py(c.price_now.usd) + 4}>{price(c.price_now.usd)}</text>
          </g>
        )}
        {hover && hover.k != null && (
          <g className="wr-cross">
            <line x1={hover.x} x2={hover.x} y1={pad.t} y2={railY} />
            <line x1={pad.l} x2={W - pad.r} y1={hover.y} y2={hover.y} />
          </g>
        )}
        {c.moves.map((m, i) => (
          <rect key={`mv${i}`} className="wr-move" x={px(m.ts) - 4} y={railY - 4} width={8} height={8}
                transform={`rotate(45 ${px(m.ts)} ${railY})`}>
            <title>{`${whenWords(m.ts)} · ${num(m.qty)} tokens sent out — a transfer, not a sale`}</title>
          </rect>
        ))}
        <g key={`m${c.token}`}>
          {rail.map((m, i) => (
            <circle key={`r${i}`} className={`wr-mark wr-${m.side} wr-unpriced`}
                    cx={px(m.ts)} cy={railY} r={4} style={{ ["--i" as string]: i }} />
          ))}
          {priced.map((m, i) => (
            <circle key={`h${i}`} className={`wr-halo wr-${m.side}`} cx={px(m.ts)}
                    cy={py(m.price_usd as number)} r={rOf(m) + 4} style={{ ["--i" as string]: i }} />
          ))}
          {priced.map((m, i) => (
            <circle key={`p${i}`}
                    className={`wr-mark wr-${m.side}${hover?.m === m ? " on" : ""}`}
                    cx={px(m.ts)} cy={py(m.price_usd as number)} r={rOf(m)}
                    style={{ ["--i" as string]: i }} />
          ))}
        </g>
      </svg>
      {hover?.m && <MarkerTip m={hover.m} x={hover.x} y={hover.y} W={W} H={H} />}
      {note && (
        // Over an EMPTY chart the note floats in it; beside drawn candles it
        // sits under the chart, so it never covers them.
        <p className={`wr-state${c.candles.length ? " wr-state-under" : ""}`} data-state={c.state}>
          {c.state === "fetching" && !stalled && <span className="wr-spin" aria-hidden="true" />}
          {note}
        </p>
      )}
    </div>
  );
}

function LevelLabel({ at, y, text }: {
  at: { x: number; anchor: "start" | "end" }; y: number; text: string;
}) {
  return <text x={at.x} y={y} textAnchor={at.anchor}>{text}</text>;
}

function MarkerTip({ m, x, y, W, H }: { m: Marker; x: number; y: number; W: number; H: number }) {
  const left = Math.min(Math.max(8, x + 14), W - 236);
  const top = y > H / 2 ? Math.max(4, y - 150) : y + 14;
  return (
    <div className={`wr-tip wr-tip-${m.side}`} style={{ left, top }} role="tooltip">
      <div className="wr-tip-head">
        <b>{m.side === "buy" ? "Buy" : "Sell"}</b>
        <span>{whenWords(m.ts)}</span>
      </div>
      <dl>
        <dt>Quantity</dt><dd>{num(m.qty, m.qty < 10 ? 4 : 0)}</dd>
        <dt>USD</dt><dd>{m.usd != null ? usd(m.usd) : "unpriced"}</dd>
        <dt>Price</dt><dd>{m.price_usd != null ? price(m.price_usd) : "—"}</dd>
        {m.mcap_usd != null && (
          <><dt title={m.mcap_basis ?? undefined}>{m.mcap_kind === "recorded" ? "MC" : "MC ≈"}</dt>
            <dd title={m.mcap_basis ?? undefined}>{usd(m.mcap_usd)}</dd></>
        )}
        {m.side === "sell" && m.share_sold != null && (
          <><dt>Of the bag</dt><dd>{pct(m.share_sold * 100).replace("+", "")} sold</dd></>
        )}
      </dl>
      {m.mcap_kind === "derived" && <p className="wr-tip-foot">MC derived: price × supply</p>}
      {m.usd == null && <p className="wr-tip-foot">No price, so it sits on the time rail</p>}
    </div>
  );
}

// ------------------------------------------------------------ the sim --

function EquityCurve({ s, width }: { s: SimData; width: number }) {
  const [hi, setHi] = useState<number | null>(null);
  const pts = s.curve;
  const phone = width < 560;
  const W = Math.max(280, width);
  const H = phone ? 150 : 190;
  const pad = { l: 8, r: phone ? 58 : 72, t: 12, b: 22 };
  if (pts.length < 2) return null;
  const x0 = pts[0].ts;
  const x1 = Math.max(pts[pts.length - 1].ts, x0 + 1);
  let y0 = Math.min(0, ...pts.map((p) => p.pnl));
  let y1 = Math.max(0, ...pts.map((p) => p.pnl));
  if (!(y1 > y0)) { y0 -= 1; y1 += 1; }
  const py0 = (y1 - y0) * 0.1;
  y0 -= py0; y1 += py0;
  const px = (x: number) => pad.l + ((x - x0) / (x1 - x0)) * (W - pad.l - pad.r);
  const py = (y: number) => pad.t + (1 - (y - y0) / (y1 - y0)) * (H - pad.t - pad.b);
  // A step line: the P&L holds between followed trades (marked at the last
  // fill), then the final step is the stored-price mark.
  let d = `M${px(pts[0].ts).toFixed(1)},${py(pts[0].pnl).toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    d += ` H${px(pts[i].ts).toFixed(1)} V${py(pts[i].pnl).toFixed(1)}`;
  }
  const zero = py(0);
  const area = `${d} V${zero.toFixed(1)} H${px(pts[0].ts).toFixed(1)} Z`;
  const last = pts[pts.length - 1];
  const span = x1 - x0;
  const p = hi != null ? pts[hi] : null;
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - box.left) / box.width) * W;
    let k = 0;
    let kd = Infinity;
    pts.forEach((q, i) => { const dd = Math.abs(px(q.ts) - x); if (dd < kd) { kd = dd; k = i; } });
    setHi(k);
  };
  const cid = `wr-clip-${Math.round(zero)}`;
  return (
    <div className="wr-eq">
      <div className="wr-ohlc">
        {p ? (
          <>
            <b>{whenWords(p.ts)}</b>
            <span>P&amp;L{p.floor ? " at least" : ""} <i className={p.pnl >= 0 ? "up" : "down"}>{usd(p.pnl)}</i></span>
            <span>staked <i>{usd(p.staked)}</i></span>
            {p.mark && <span>{p.floor
              ? "marked at the newest stored prices; bags with none at $0"
              : "marked at the newest stored prices"}</span>}
          </>
        ) : (
          <><b>Follower P&amp;L over time</b><span>{num(pts.length)} points</span></>
        )}
      </div>
      <svg className="wr-svg" viewBox={`0 0 ${W} ${H}`} width={W} height={H}
           onPointerMove={onMove} onPointerDown={onMove} onPointerLeave={() => setHi(null)}
           role="img" aria-label={`Follower P&L, ending ${usd(last.pnl)}`}>
        <defs>
          <clipPath id={`${cid}-up`}><rect x={0} y={0} width={W} height={zero} /></clipPath>
          <clipPath id={`${cid}-dn`}><rect x={0} y={zero} width={W} height={Math.max(0, H - zero)} /></clipPath>
        </defs>
        {ticks(y0 + py0, y1 - py0, 3).map((v, i) => (
          <g key={i}>
            <line className="wr-grid" x1={pad.l} x2={W - pad.r} y1={py(v)} y2={py(v)} />
            <text className="wr-ylab" x={W - pad.r + 6} y={py(v) + 4}>{usd(v)}</text>
          </g>
        ))}
        <line className="wr-zero" x1={pad.l} x2={W - pad.r} y1={zero} y2={zero} />
        <g className="wr-eq-draw" key={`${s.stake}:${pts.length}:${last.pnl}`}>
          <path className="wr-area wr-area-up" d={area} clipPath={`url(#${cid}-up)`} />
          <path className="wr-area wr-area-dn" d={area} clipPath={`url(#${cid}-dn)`} />
          <path className="wr-line wr-line-up" d={d} clipPath={`url(#${cid}-up)`} />
          <path className="wr-line wr-line-dn" d={d} clipPath={`url(#${cid}-dn)`} />
        </g>
        <circle className={`wr-end ${last.pnl >= 0 ? "up" : "down"}`} cx={px(last.ts)} cy={py(last.pnl)} r={4.5} />
        {p && (
          <g className="wr-cross">
            <line x1={px(p.ts)} x2={px(p.ts)} y1={pad.t} y2={H - pad.b} />
            <circle cx={px(p.ts)} cy={py(p.pnl)} r={3.5} />
          </g>
        )}
        {[x0, x1].map((v, i) => (
          <text key={i} className="wr-xlab" x={px(v)} y={H - 4} textAnchor={i ? "end" : "start"}>
            {i ? "now" : dayWords(v, span)}
          </text>
        ))}
      </svg>
    </div>
  );
}

function SimPanel({ s, stakeText, setStakeText, width }: {
  s: SimData; stakeText: string; setStakeText: (v: string) => void; width: number;
}) {
  const ok = s.state === "ok";
  const ret = s.return_pct ?? null;
  const best = s.by_token ?? [];
  const most = Math.max(1, ...best.map((b) => Math.abs(b.pnl)));
  // A bag with no stored price counts at $0: the money tiles are floors.
  const atLeast = s.floor ? <span className="wr-atl">at least</span> : null;
  // Both counts ride every "ok" answer; one missing is unknown (NaN), and
  // then nothing is said -- never a 0 standing in for it.
  const stillOpen = Number(s.open_marked) + Number(s.open_floor);
  return (
    <div className="wr-sim">
      <div className="wr-sim-head">
        <div>
          <h3>If you had copied this wallet</h3>
          <p className="wr-sub">{s.lines.basis}</p>
        </div>
        <label className="wr-stake">
          <span className="wr-stake-k">Stake per buy</span>
          <span className="wr-stake-box">
            <span aria-hidden="true">$</span>
            <input type="number" inputMode="decimal" min={1} max={1000000} step={10}
                   value={stakeText} aria-label="Dollars copied on every priced buy"
                   onChange={(e) => setStakeText(e.target.value)} />
          </span>
        </label>
      </div>
      {!ok ? (
        <p className="wr-none">{s.why}</p>
      ) : (
        <>
          <div className="wr-kpis">
            <div className="wr-kpi wr-kpi-lead">
              {/* The word rides the label line, so every tile's figure
                  stays on one baseline. */}
              <span className="wr-k">Return{atLeast}</span>
              <Ticker className={`wr-v ${ret == null ? "" : ret >= 0 ? "up" : "down"}`}
                      value={ret} format={(v) => pct(v)} />
              <span className="wr-b">{usd(s.pnl_usd)} on {usd(s.staked_usd)} staked{s.open_floor
                ? ` · ${num(s.open_floor)} bag${s.open_floor === 1 ? "" : "s"} with no price at $0` : ""}</span>
            </div>
            <div className="wr-kpi">
              <span className="wr-k">Worth now{atLeast}</span>
              <Ticker className="wr-v" value={s.value_usd} format={(v) => usd(v)} />
              <span className="wr-b">{num(s.buys_followed)} buys copied · {num(s.tokens_followed)} tokens</span>
            </div>
            <div className="wr-kpi">
              <span className="wr-k">Win rate</span>
              {s.win_rate != null
                ? <Ticker className="wr-v" value={s.win_rate} format={(v) => `${v.toFixed(0)}%`} />
                : <span className="wr-v">—</span>}
              <span className="wr-b">{s.closed
                ? `${num(s.wins)} of ${num(s.closed)} closed round trips`
                : "no copied round trip has closed yet"}{stillOpen > 0 ? ` · ${num(stillOpen)} still open` : ""}</span>
            </div>
            <div className="wr-kpi" title={s.lines.drawdown}>
              <span className="wr-k">Drawdown at trades</span>
              <Ticker className={`wr-v${s.max_drawdown_usd != null && s.max_drawdown_usd > 0 ? " down" : ""}`}
                      value={s.max_drawdown_usd != null ? -s.max_drawdown_usd : null}
                      format={(v) => usd(v)} />
              <span className="wr-b">{s.max_drawdown_pct != null
                ? `${s.max_drawdown_pct.toFixed(1)}% of all staked; a fall between trades is not seen`
                : "a fall between trades is not seen"}</span>
            </div>
          </div>
          <div className="wr-sim-body">
            <EquityCurve s={s} width={width} />
            {best.length > 0 && (
              <ol className="wr-best" aria-label="What each token added">
                {best.map((b) => (
                  <li key={b.token}>
                    <span className="wr-best-sym">{symOf(b)}{b.floor
                      ? <i title="the follower would still hold it; no stored price under 24h, so it counts at $0">at $0</i>
                      : b.open && <i title="still held: marked at the newest stored price">open</i>}</span>
                    <span className="wr-best-bar" data-side={b.pnl >= 0 ? "up" : "down"}>
                      <i style={{ transform: `scaleX(${Math.abs(b.pnl) / most})` }} />
                    </span>
                    <b className={b.pnl >= 0 ? "up" : "down"}
                       title={b.floor ? "at least: its open bag counts at $0" : undefined}>
                      {b.floor ? "≥ " : ""}{b.pnl >= 0 ? "+" : ""}{usd(b.pnl)}</b>
                  </li>
                ))}
                {s.by_token_total != null && s.by_token_total > best.length && (
                  <li className="wr-best-more">best and worst {best.length} of {num(s.by_token_total)} tokens</li>
                )}
              </ol>
            )}
          </div>
        </>
      )}
      <div className="wr-gaps">
        {s.lines.floor && <p className="wr-gaps-floor"><b>At least:</b> {s.lines.floor}</p>}
        <p>{s.lines.history}{s.lines.drawdown && ok ? <> <b>Drawdown:</b> {s.lines.drawdown}</> : null}</p>
        {s.lines.left_out.length > 0 && (
          <p><b>Left out:</b> {s.lines.left_out.join(" · ")}.</p>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------ the card --

export function WalletReplay({ chain, address }: { chain: string; address: string }) {
  const [tok, setTok] = useUrlState<string>("rt", "");
  const [stakeText, setStakeText] = useState("100");
  const [stake, setStake] = useState(100);
  // The stake reaches the read after a pause: a request per keystroke is a
  // request per keystroke (the text-filter rule).
  useEffect(() => {
    const v = Number(stakeText);
    if (!Number.isFinite(v) || v < 1 || v > 1_000_000) return;
    const t = window.setTimeout(() => setStake(Math.round(v * 100) / 100), 450);
    return () => window.clearTimeout(t);
  }, [stakeText]);
  const path = `/wallets/${chain}/${address}/replay?stake=${stake}`
    + (tok ? `&token=${encodeURIComponent(tok)}` : "");
  const live = useLive<Replay>(path, { interval: 0 });
  const computing = live.data?.state === "computing";
  // While the build runs, and while a chart's candles are being fetched,
  // the same read is asked again (a second reader of the same path speeds
  // the one clock; it is not a second request).
  useLive<unknown>(path, { interval: 2, skip: !computing });
  const ch = live.data?.state === "ready" ? live.data.chart : null;
  // Asked again ONLY while candles are on the want-list (fetching, or a
  // full list that the next ask may get onto) -- never for "partial" /
  // "unavailable" / "none", which no wait changes -- and backed off per
  // unchanged answer, then stopped (POLL_BACKOFF_S).
  const waiting = !!ch && (ch.state === "fetching" || ch.state === "queue_full");
  const sig = ch ? `${path}#${live.data?.token}|${ch.state}|${ch.candles.length}|${ch.coverage}|${ch.tf}` : "";
  const [same, setSame] = useState<{ sig: string; n: number }>({ sig: "", n: 0 });
  // Each ANSWER counts once (`updatedAt` moves per fetch), not each render.
  useEffect(() => {
    if (!sig) return;
    setSame((o) => (o.sig === sig ? { sig, n: o.n + 1 } : { sig, n: 0 }));
  }, [live.updatedAt, sig]);
  const unchanged = same.sig === sig ? same.n : 0;
  const stalled = waiting && unchanged >= POLL_GIVE_UP;
  const pollEvery = POLL_BACKOFF_S[Math.min(unchanged, POLL_BACKOFF_S.length - 1)];
  useLive<unknown>(path, { interval: pollEvery, skip: !waiting || stalled });
  // A token or stake change keeps the last answer on screen until the new
  // one lands (it never drops to a skeleton between two answers).
  const last = useRef<Replay | null>(null);
  if (live.data?.state === "ready") last.current = live.data;
  const r = live.data?.state === "ready" ? live.data : last.current;
  const switching = r !== live.data;
  const [boxRef, width] = useWidth<HTMLDivElement>();

  if (live.data?.ok === false && !r) {
    return (
      <section className="panel wr">
        <header><h2>Trade replay</h2></header>
        <ReadFailedBlock what="the trade replay" refusal={live.data.reason ?? "the replay could not be built"}
                         onRetry={live.reload} />
      </section>
    );
  }
  if (!r) {
    if (live.state === "error") {
      return (
        <section className="panel wr">
          <header><h2>Trade replay</h2></header>
          <ReadFailedBlock what="the trade replay" error={live.error} cause={live.cause} onRetry={live.reload} />
        </section>
      );
    }
    return (
      <section className="panel wr" aria-busy="true">
        <header><h2>Trade replay</h2>
          <span className="note">{computing ? live.data?.why : "Reading the wallet's recorded trades"}</span></header>
        <Skeleton rows={6} label="Loading the trade replay" />
      </section>
    );
  }
  // Nothing traded: the card is left out (a figure the record cannot
  // produce is never drawn as an empty box).
  if (!r.tokens.length || !r.chart || !r.sim) return null;
  const c = r.chart;
  return (
    <section className="panel wr" data-switching={switching || undefined}>
      <header className="wr-head">
        <h2>Trade replay</h2>
        <span className="note">Every buy and sell on the token's own chart, and what copying them would have made</span>
        <span className="wr-count">{num(r.tokens_total)} token{r.tokens_total === 1 ? "" : "s"} traded</span>
      </header>
      <StaleNote reads={[{ what: "the trade replay", ...live }]} />
      <div className="wr-rail" role="group" aria-label="Token to replay">
        {r.tokens.map((t) => (
          <button key={t.token} type="button" className="wr-chip" aria-pressed={t.token === r.token}
                  onClick={() => setTok(t.token)}
                  title={`${t.realised_usd != null ? `realised ${usd(t.realised_usd)} · ` : ""}`
                         + `${t.invested_usd != null ? `${usd(t.invested_usd)} in priced buys · ` : ""}`
                         + `${t.buys} buys · ${t.sells} sells${t.transfers_out ? ` · ${t.transfers_out} sent out` : ""}`
                         + `${t.open ? " · still open" : ""}`}>
            <span className="wr-chip-sym">{symOf(t)}</span>
            <span className="wr-chip-fig">
              {t.realised_usd != null
                ? <i className={t.realised_usd >= 0 ? "up" : "down"}>{t.realised_usd >= 0 ? "+" : ""}{usd(t.realised_usd)}</i>
                : <i>{t.invested_usd != null ? `${usd(t.invested_usd)} in` : `${t.buys} buys`}</i>}
              {t.open && <em>open</em>}
            </span>
          </button>
        ))}
        {r.tokens_total > r.tokens.length && (
          <span className="wr-chip-more">+{num(r.tokens_total - r.tokens.length)} smaller</span>
        )}
      </div>
      <div className="wr-box" ref={boxRef}>
        {width > 0 && <PriceChart key={c.token} c={c} width={width} stalled={stalled} />}
      </div>
      <div className="wr-legend">
        <span><i className="wr-dot wr-buy" />Buy</span>
        <span><i className="wr-dot wr-sell" />Sell</span>
        <span>size = USD</span>
        {c.unpriced > 0 && <span>{num(c.unpriced)} unpriced on the time rail</span>}
        {c.moves.length > 0 && (
          <span><i className="wr-dot wr-moved" />{num(c.moves_total ?? c.moves.length)} sent out{c.moves_dropped
            ? ` (the ${num(c.moves.length)} largest drawn)` : ""}</span>
        )}
        {c.markers_dropped > 0 && (
          <span>the {num(c.markers.length)} largest trades drawn, {num(c.markers_dropped)} smaller left off{c.unpriced_dropped
            ? ` (${num(c.unpriced_dropped)} of them unpriced)` : ""}</span>
        )}
        {c.clipped_from != null && (
          <span>candles from {dateWords(c.clipped_from)}: the earlier part of the window is not drawn</span>
        )}
        {c.tf && <span className="wr-legend-src">{c.coverage === "part" ? "part of the window: " : ""}{c.tf} candles, GeckoTerminal, stored</span>}
      </div>
      <SimPanel s={r.sim} stakeText={stakeText} setStakeText={setStakeText} width={width} />
    </section>
  );
}

export default WalletReplay;
