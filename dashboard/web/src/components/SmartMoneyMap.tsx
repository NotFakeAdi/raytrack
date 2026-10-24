// THE SMART-MONEY MAP, the token page's centrepiece (the next-level plan the
// owner approved on 2026-10-21: "which good / tracked / dormant wallets
// hold it, entry vs now, still holding or trimming, and a bubble map of
// wallets linked by a shared funder").
//
// ONE read, `services/token_map.py` behind the smart-money route: built in
// a worker thread from the store, cached per token, never a provider. This
// component draws it as:
//   * a figure strip -- holding / exits not visible / exited / their P&L --
//     the numbers counting to their value (`Ticker`);
//   * the BUBBLE MAP (SVG written here, `lib/bubblemap.ts` lays it out):
//     a bubble per wallet sized by its position, its category as rings of
//     the category hue (text + outline only, never a fill), its state in
//     the line (solid = holding, a gap = what it trimmed, dotted = exits
//     not visible, dashed hollow = out), a ripple on a bag opened in the
//     last day, and a line to a SHARED FUNDER only when the store calls
//     that funder a wallet;
//   * "Who is in": the same wallets as rows, entry -> now, the state and
//     the P&L, hovering a row lights its bubble and the other way round.
// Every figure says its basis; a figure the record cannot produce is a
// dash with its why, never 0.

import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import { Freshly, NoteTip, WalletLink, ago, num, short, usd } from "../lib/ui";
import { useNickname } from "../lib/nicknames";
import { Ticker } from "./Live";
import { EmptyBlock, LoadingBlock, NoticeBlock, ReadFailedBlock } from "./StateBlock";
import { layout, radii, type MapLink, type MapNode, type Placed } from "../lib/bubblemap";

type Cat = "good" | "tracked" | "dormant";
type Status = "holding" | "trimmed" | "exited" | "moved_out" | "bought" | "held_at_scan"
  | "not_held" | "sold_unrecorded" | "unread";

export interface MapWallet {
  wallet: string;
  cats: Cat[];
  coverage: string | null;
  roster: { label: string | null; reason: string | null;
            warnings: { kind?: string; text?: string }[] } | null;
  status: Status;
  verified: boolean;
  status_why: string | null;
  /** The ledger's reconciliation with the wallet's balance read (held /
   *  partly_held / not_held), or null with none -- the wallet page's own. */
  held_state: string | null;
  sold_pct: number | null;
  moved_pct: number | null;
  entry_mcap: number | null;
  entry_basis: string | null;
  entry_price: number | null;
  x_now: number | null;
  x_exit: number | null;
  invested_usd: number | null;
  value_usd: number | null;
  realised_usd: number | null;
  realised_state: string | null;
  unbacked_proceeds_usd: number | null;
  unrealised_usd: number | null;
  pnl_usd: number | null;
  pnl_basis: string | null;
  /** "complete", or "partial" (priced sells only / recorded buys only):
   *  shown with its basis, never in the strip's total. */
  pnl_state: "complete" | "partial" | null;
  pnl_why: string | null;
  size_usd: number | null;
  size_basis: string | null;
  first_buy_ts: number | null;
  last_ts: number | null;
  buys: number;
  sells: number;
  new: boolean;
  scan_usd: number | null;
  funders: string[];
}

export interface MapFunder {
  address: string;
  kind: string | null;
  counted: boolean;
  words: string;
  why: string | null;
  fan_out: number | null;
  wallets: string[];
}

export interface MapFigures {
  held: number;
  held_trimmed: number;
  unseen: number;
  unseen_trimmed: number;
  out: number;
  out_moved: number;
  out_not_held: number;
  pnl_usd: number | null;
  pnl_priced: number;
  pnl_if_held: number;
  pnl_partial: number;
  of: number;
}

export interface MapPayload {
  ok: boolean;
  reason?: string;
  building?: boolean;
  chain: string;
  token: string;
  symbol: string | null;
  built_at: number;
  ttl_s: number;
  now: { mcap_usd: number | null; price_usd: number | null; at: number | null;
         age_s: number | null; state: string; usable: boolean };
  wallets: MapWallet[];
  not_drawn: number;
  not_booked: number;
  funders: MapFunder[];
  funding_cut: boolean;
  counts: Record<string, number>;
  /** The strip, decided by the server (`token_map.figures`): every wallet
   *  in exactly one of held / unseen / out; the P&L total over COMPLETE
   *  figures only. */
  figures: MapFigures;
  checked: { traders: number; traders_more: boolean; trader_max: number;
             tracked_cut?: boolean; tracked_max?: number;
             holders: number | null; scan_at: number | null };
  unread: string[];
  basis: string;
}

/** The map's own clock. The server caches a build for its TTL, so a
 *  faster clock would only re-read the same copy. */
export const MAP_INTERVAL_S = 60;

const CAT_WORD: Record<Cat, string> = { good: "Good", tracked: "Tracked", dormant: "Dormant" };

const STATUS_WORD: Record<Status, string> = {
  holding: "Holding", trimmed: "Trimmed", exited: "Exited", moved_out: "Moved out",
  bought: "Bought", held_at_scan: "Held at scan", not_held: "Not held now",
  sold_unrecorded: "Sold more than recorded", unread: "Not read",
};

function statusText(w: MapWallet): string {
  if (w.status === "trimmed") {
    const base = w.sold_pct ? `Trimmed ${Math.round(w.sold_pct)}%`
      : w.moved_pct ? `Moved ${Math.round(w.moved_pct)}% out`
      : w.held_state === "partly_held" ? "Holds less than recorded" : "Trimmed";
    // A trim whose holding is not verified is not "holding": the rest may
    // have gone since, unseen.
    return w.verified ? base : `${base} · exits not visible`;
  }
  if (w.status === "exited") return w.x_exit ? `Exited at ${mult(w.x_exit)}` : "Exited";
  if (w.status === "bought") return "Bought · exits not visible";
  return STATUS_WORD[w.status] ?? w.status;
}

/** Out of the bag (its sale, a move, or gone from a balance read). */
function isOut(w: MapWallet): boolean {
  return w.status === "exited" || w.status === "moved_out" || w.status === "not_held";
}

/** Its own sales are the figure to show: out, or sold more than recorded. */
function byExit(w: MapWallet): boolean {
  return w.status === "exited" || w.status === "moved_out" || w.status === "sold_unrecorded";
}

function mult(x: number | null | undefined): string {
  if (x === null || x === undefined || !Number.isFinite(x)) return "—";
  return `${x >= 10 ? x.toFixed(1) : x.toFixed(2)}x`;
}

function signed(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : "−"}${usd(Math.abs(v))}`;
}

function tone(v: number | null | undefined): string {
  return v === null || v === undefined ? "" : v >= 0 ? "up" : "down";
}

const UNSEEN: Status[] = ["bought", "held_at_scan", "sold_unrecorded", "unread"];
const OUT: Status[] = ["exited", "moved_out", "not_held"];

/** A wallet whose line is DOTTED: exits not visible -- an unseen state,
 *  or a trim whose holding is not verified. */
function unseen(w: MapWallet): boolean {
  return UNSEEN.includes(w.status) || (w.status === "trimmed" && !w.verified);
}

/** The figure strip: the SERVER's figures (`token_map.figures`), drawn.
 *  Every caveat is visible text that wraps on a phone, never a hover-only
 *  title cut off by an ellipsis. */
function Figures({ d }: { d: MapPayload }) {
  const f = d.figures;
  const count = (n: number) => num(Math.round(n));
  const outWhy = [f.out_moved ? `${num(f.out_moved)} moved out` : "",
                  f.out_not_held ? `${num(f.out_not_held)} gone from a balance read` : ""]
    .filter(Boolean).join(" · ");
  const pnlWhy = f.pnl_usd === null
    ? (f.pnl_partial ? `nothing fully priced · ${num(f.pnl_partial)} priced in part` : "nothing priced")
    : [`${num(f.pnl_priced)} of ${num(f.of)} priced`,
       f.pnl_if_held ? `${num(f.pnl_if_held)} if still held` : "",
       f.pnl_partial ? `${num(f.pnl_partial)} priced in part, not in the total` : ""]
      .filter(Boolean).join(" · ");
  return (
    <div className="smm-figs" role="group" aria-label="Who is in, in figures">
      <div className="smm-fig">
        <em>Holding</em>
        <b><Ticker value={f.held} format={count} /></b>
        <span>{f.held_trimmed ? `${num(f.held_trimmed)} of them trimmed` : "exits visible"}</span>
      </div>
      <div className="smm-fig">
        <em>Exits not visible</em>
        <b><Ticker value={f.unseen} format={count} /></b>
        <span>{f.unseen_trimmed ? `incl. ${num(f.unseen_trimmed)} trimmed` : "alerted buys or a scan"}</span>
      </div>
      <div className="smm-fig">
        <em>Out</em>
        <b><Ticker value={f.out} format={count} /></b>
        <span>{outWhy || "sold their bag"}</span>
      </div>
      <div className="smm-fig">
        <em>Their P&amp;L here</em>
        <b className={tone(f.pnl_usd)}><Ticker value={f.pnl_usd} format={signed} /></b>
        <span>{pnlWhy}</span>
      </div>
    </div>
  );
}

/** A wallet's rings: the first category on the disc, any others outside
 *  it, a trimmed share as a gap cut out of the line. Shared by the map
 *  and each row's glyph, so a row and its bubble look the same. */
function Rings({ w, r }: { w: MapWallet; r: number }) {
  const first = w.cats[0] ?? "tracked";
  const sold = w.status === "trimmed"
    ? Math.min(95, Math.max(5, w.sold_pct ?? w.moved_pct ?? 0)) : 0;
  return (
    <>
      {w.cats.slice(1).map((c, j) => (
        <circle key={c} className={`smm-ring cat-${c}`} r={r + 3.5 * (j + 1)} />
      ))}
      <circle className={`smm-disc cat-${first}`} r={r} />
      {sold > 0 && (
        // The part it SOLD, cut out of its own outline (a
        // quantity share, from the ledger), starting at twelve o'clock.
        <circle className="smm-sold" r={r} pathLength={100}
                strokeDasharray={`${sold} ${100 - sold}`}
                transform="rotate(-90)" />
      )}
    </>
  );
}

function Glyph({ w }: { w: MapWallet }) {
  const extra = Math.max(0, w.cats.length - 1) * 3.5;
  const box = 11 + extra + 2;
  return (
    <svg className="smm-glyph" viewBox={`${-box} ${-box} ${box * 2} ${box * 2}`}
         aria-hidden="true" data-status={w.status} data-unseen={unseen(w) ? "" : undefined}>
      <Rings w={w} r={11} />
    </svg>
  );
}

function CatTags({ w }: { w: MapWallet }) {
  return (
    <span className="smm-tags">
      {w.cats.map((c) => (
        <span key={c} className={`smm-tag cat-${c}`}
              title={c === "good" && w.roster
                ? `${w.roster.label ?? "Good"}${w.roster.reason ? ` — ${w.roster.reason}` : ""}`
                : undefined}>
          {c === "good" && w.roster?.label ? `Good · ${titleCase(w.roster.label)}` : CAT_WORD[c]}
        </span>
      ))}
      {w.roster?.warnings?.length ? (
        <span className="smm-tag warn" title={w.roster.warnings.map((x) => x.text).join("; ")}>
          under the rule
        </span>
      ) : null}
    </span>
  );
}

function titleCase(s: string): string {
  return s.toLowerCase().replace(/(^|\s)\S/g, (m) => m.toUpperCase());
}

/** Entry -> now (or -> exit), on the cap scale. */
function Move({ w, now }: { w: MapWallet; now: number | null }) {
  if (w.status === "held_at_scan")
    return <span className="smm-move muted">{w.scan_usd !== null ? `${usd(w.scan_usd)} at the scan` : "no trade recorded"}</span>;
  const out = byExit(w);
  const exitCap = w.entry_mcap !== null && w.x_exit !== null ? w.entry_mcap * w.x_exit : null;
  return (
    <span className="smm-move" title={w.entry_basis ?? undefined}>
      <span className="smm-cap">{usd(w.entry_mcap)}</span>
      <span className="smm-arrow" aria-hidden="true">→</span>
      <span className="smm-cap">{out && exitCap !== null ? usd(exitCap) : usd(now)}</span>
      <b className={`smm-x ${out ? tone((w.x_exit ?? 1) - 1) : tone((w.x_now ?? 1) - 1)}`}
         title={out ? "its average sale over its average entry" : "the newest stored price over its average entry"}>
        {out ? mult(w.x_exit) : mult(w.x_now)}
      </b>
    </span>
  );
}

function Pnl({ w }: { w: MapWallet }) {
  if (w.pnl_usd === null)
    return <span className="smm-pnl"><b className="muted">—</b><small>{w.pnl_why ?? "not priced"}</small></span>;
  return (
    <span className="smm-pnl">
      <b className={tone(w.pnl_usd)}>{signed(w.pnl_usd)}</b>
      <small>{w.pnl_basis}</small>
    </span>
  );
}

/** The card that opens over a bubble: everything the row says, plus why. */
function HoverCard({ w, d, style }: { w: MapWallet; d: MapPayload; style: CSSProperties }) {
  const shared = d.funders.filter((f) => f.counted && f.wallets.includes(w.wallet));
  return (
    <div className="smm-card" style={style} role="tooltip">
      <div className="smm-card-head">
        <Glyph w={w} />
        <div>
          <WalletLink chain={d.chain} address={w.wallet} edit={false} />
          <CatTags w={w} />
        </div>
      </div>
      <dl className="smm-card-rows">
        <div><dt>State</dt><dd><span className="smm-st" data-status={w.status}
                                      data-unseen={unseen(w) ? "" : undefined}>{statusText(w)}</span></dd></div>
        <div><dt>Entry → {byExit(w) ? "exit" : "now"}</dt>
          <dd><Move w={w} now={d.now.mcap_usd} /></dd></div>
        <div><dt>P&amp;L here</dt><dd><Pnl w={w} /></dd></div>
        <div><dt>Size</dt><dd>{w.size_usd !== null ? `${usd(w.size_usd)} · ${w.size_basis}` : "unknown"}</dd></div>
        {w.first_buy_ts && <div><dt>First buy</dt><dd>{ago(w.first_buy_ts)} ago · {num(w.buys)} buy{w.buys === 1 ? "" : "s"}, {num(w.sells)} sell{w.sells === 1 ? "" : "s"}</dd></div>}
        {shared.length > 0 && (
          <div><dt>Shared funder</dt>
            <dd>{shared.map((f) => `${short(f.address, 4, 4)} (${f.wallets.length} here)`).join(", ")}</dd></div>
        )}
      </dl>
      {w.status_why && <p className="smm-card-why">{w.status_why}</p>}
      <Link className="smm-card-open" to={`/admin/wallets/${d.chain}/${w.wallet}`}>Open wallet →</Link>
    </div>
  );
}

function useBox(): [React.RefObject<HTMLDivElement>, { w: number; h: number }] {
  const ref = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 640, h: 420 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => {
      const w = Math.max(240, Math.round(el.clientWidth));
      // About as tall as the list beside it on a desktop; squarer on a
      // phone, where the list stacks under it.
      const h = Math.round(Math.min(520, Math.max(320, w * (w < 560 ? 0.98 : 0.76))));
      setBox((b) => (Math.abs(b.w - w) < 2 && b.h === h ? b : { w, h }));
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, box];
}

function NodeLabel({ w, r }: { w: MapWallet; r: number }) {
  const name = useNickname(w.wallet);
  if (r < 17) return null;
  const x = byExit(w) ? w.x_exit : w.x_now;
  const top = w.status === "held_at_scan" ? "scan" : mult(x);
  return (
    <>
      <text className={`smm-x ${w.status === "held_at_scan" ? "" : tone((x ?? 1) - 1)}`}
            y={r >= 30 ? -3 : 4} textAnchor="middle">{top}</text>
      {r >= 30 && (
        <text className="smm-sub" y={13} textAnchor="middle">
          {name ? (name.length > 10 ? `${name.slice(0, 9)}…` : name) : short(w.wallet, 3, 3)}
        </text>
      )}
    </>
  );
}

function Bubbles({ d, focus, setFocus }: {
  d: MapPayload; focus: string | null; setFocus: (id: string | null) => void;
}) {
  const [ref, box] = useBox();
  const navigate = useNavigate();
  const shown = d.wallets;
  // Memoised on the payload: a hover re-renders this, and a new array per
  // render would re-run the layout under the pointer.
  const funders = useMemo(() => d.funders.filter((f) => f.counted), [d.funders]);
  // The last layout, as fractions of its box. The next one STARTS there, so
  // a refresh that resizes bubbles only nudges them: a start slot by size
  // rank swapped two bubbles whenever their bags changed rank.
  const last = useRef<Map<string, { fx: number; fy: number }>>(new Map());
  // Whether the press now ending began as a touch (a touch shows the card
  // first; a mouse opens the wallet at once).
  const touched = useRef(false);

  const placed = useMemo(() => {
    const rs = radii(shown.map((w) => w.size_usd), box.w, box.h);
    const nodes: MapNode[] = shown.map((w, i) => ({
      id: w.wallet, r: rs[i] + Math.max(0, w.cats.length - 1) * 3.5, kind: "wallet" as const }));
    const ids = new Set(shown.map((w) => w.wallet));
    const links: MapLink[] = [];
    for (const f of funders) {
      const mine = f.wallets.filter((x) => ids.has(x));
      if (mine.length < 2) continue;
      nodes.push({ id: `f:${f.address}`, r: 8, kind: "funder" });
      for (const x of mine) links.push({ a: `f:${f.address}`, b: x });
    }
    const prev = new Map<string, Placed>();
    for (const n of nodes) {
      const p = last.current.get(n.id);
      if (p) prev.set(n.id, { x: p.fx * box.w, y: p.fy * box.h });
    }
    const pos = layout(nodes, links, box.w, box.h, undefined, prev);
    const r = new Map(shown.map((w, i) => [w.wallet, rs[i]]));
    return { pos, links, r };
  }, [shown, funders, box.w, box.h]);
  useEffect(() => {
    const m = new Map<string, { fx: number; fy: number }>();
    placed.pos.forEach((p, id) => m.set(id, { fx: p.x / box.w, fy: p.y / box.h }));
    last.current = m;
  }, [placed, box.w, box.h]);

  // What lights with the focus: the wallet, the funders it shares and every
  // wallet on them (a funder in focus lights its wallets).
  const lit = useMemo(() => {
    if (!focus) return null;
    const on = new Set<string>([focus]);
    for (const l of placed.links) {
      if (l.a === focus || l.b === focus) { on.add(l.a); on.add(l.b); }
    }
    for (const l of placed.links) if (on.has(l.a) && l.a.startsWith("f:")) on.add(l.b);
    return on;
  }, [focus, placed.links]);

  const fw = focus ? shown.find((w) => w.wallet === focus) ?? null : null;
  const fp = fw ? placed.pos.get(fw.wallet) : null;
  const cardW = Math.min(300, box.w - 16);
  const cardStyle: CSSProperties | null = fw && fp ? {
    left: Math.max(8, Math.min(box.w - cardW - 8, fp.x - cardW / 2)),
    width: cardW,
    ...(fp.y < box.h / 2
      ? { top: fp.y + (placed.r.get(fw.wallet) ?? 12) + 14 }
      : { top: fp.y - (placed.r.get(fw.wallet) ?? 12) - 14, transform: "translateY(-100%)" }),
  } : null;

  return (
    <div className="smm-figure" ref={ref} data-focusing={focus ? "" : undefined}
         onMouseLeave={() => setFocus(null)}>
      <svg className="smm-svg" width={box.w} height={box.h} viewBox={`0 0 ${box.w} ${box.h}`}
           role="img" aria-label={`Bubble map of ${shown.length} wallets in this token, linked by shared funders`}>
        <g>
          {placed.links.map((l, k) => {
            const a = placed.pos.get(l.a);
            const b = placed.pos.get(l.b);
            if (!a || !b) return null;
            return (
              <line key={`${l.a}-${l.b}`} className="smm-link" pathLength={1}
                    data-lit={lit && lit.has(l.a) && lit.has(l.b) ? "" : undefined}
                    data-dim={lit && !(lit.has(l.a) && lit.has(l.b)) ? "" : undefined}
                    style={{ "--i": k } as CSSProperties}
                    x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
            );
          })}
        </g>
        {funders.map((f) => {
          const p = placed.pos.get(`f:${f.address}`);
          if (!p) return null;
          const id = `f:${f.address}`;
          return (
            <g key={id} className="smm-fnode" style={{ transform: `translate(${p.x}px, ${p.y}px)` }}
               data-dim={lit && !lit.has(id) ? "" : undefined}
               onMouseEnter={() => setFocus(id)}>
              <title>{`Shared funder ${short(f.address, 4, 4)} — funded ${f.wallets.length} of these wallets${f.fan_out ? ` (at least ${f.fan_out} stored wallets in all)` : ""}. Its stored kind is a wallet; shared funding is not common ownership.`}</title>
              <rect x={-7} y={-7} width={14} height={14} rx={2.5} transform="rotate(45)" />
            </g>
          );
        })}
        {shown.map((w, k) => {
          const p = placed.pos.get(w.wallet);
          const r = placed.r.get(w.wallet) ?? 12;
          if (!p) return null;
          const href = `/admin/wallets/${d.chain}/${w.wallet}`;
          return (
            <g key={w.wallet} className="smm-node" data-status={w.status}
               data-unseen={unseen(w) ? "" : undefined}
               data-focus={focus === w.wallet ? "" : undefined}
               data-dim={lit && !lit.has(w.wallet) ? "" : undefined}
               style={{ transform: `translate(${p.x}px, ${p.y}px)` }}>
              {/* A REAL link: a middle click, a modified click and the
                  context menu are the browser's (a new tab); only a plain
                  primary click is handled here -- any button used to leave
                  the page, a right click included. */}
              <a href={href} className="smm-hit"
                 aria-label={`${short(w.wallet, 4, 4)}: ${w.cats.map((c) => CAT_WORD[c]).join(", ")}; ${statusText(w)}`}
                 onMouseEnter={() => setFocus(w.wallet)}
                 onFocus={() => setFocus(w.wallet)}
                 onBlur={() => setFocus(null)}
                 onPointerDown={(e) => { touched.current = e.pointerType === "touch"; }}
                 onClick={(e) => {
                   if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                   e.preventDefault();
                   // A touch shows the card first; the second touch (or the
                   // card's link) opens the wallet. A mouse opens it at once.
                   if (touched.current && focus !== w.wallet) { setFocus(w.wallet); return; }
                   navigate(href);
                 }}>
                <g className="smm-pop" style={{ "--i": k } as CSSProperties}>
                  {w.new && <circle className="smm-ping" r={r} />}
                  <Rings w={w} r={r} />
                  <NodeLabel w={w} r={r} />
                </g>
              </a>
            </g>
          );
        })}
      </svg>
      {fw && cardStyle && <HoverCard w={fw} d={d} style={cardStyle} />}
    </div>
  );
}

function Legend({ d }: { d: MapPayload }) {
  const has = (s: Status[]) => d.wallets.some((w) => s.includes(w.status));
  return (
    <ul className="smm-legend" aria-label="How to read the map">
      <li><i className="lg-ring cat-good" />Good roster</li>
      <li><i className="lg-ring cat-tracked" />Tracked</li>
      <li><i className="lg-ring cat-dormant" />Dormant</li>
      <li><i className="lg-ring" />Holding{has(["trimmed"]) ? " · a gap in the ring = share sold" : ""}</li>
      {d.wallets.some(unseen) && <li><i className="lg-ring dotted" />Exits not visible</li>}
      {has(OUT) && <li><i className="lg-ring dashed" />Out</li>}
      {d.funders.some((f) => f.counted) && <li><i className="lg-funder" />Shared funder (a wallet)</li>}
      {d.wallets.some((w) => w.new) && <li><i className="lg-ping" />Bought in the last day</li>}
      <li>
        Size = position value now, else its cost{d.wallets.some((w) => w.size_basis === "at the scan") ? ", else the scan's value" : ""}
      </li>
    </ul>
  );
}

function Row({ w, d, focus, setFocus }: {
  w: MapWallet; d: MapPayload; focus: string | null; setFocus: (id: string | null) => void;
}) {
  return (
    <li className="smm-row" data-status={w.status}
        data-focus={focus === w.wallet ? "" : undefined}
        onMouseEnter={() => setFocus(w.wallet)}
        onFocusCapture={() => setFocus(w.wallet)}>
      <Glyph w={w} />
      <div className="smm-who">
        <WalletLink chain={d.chain} address={w.wallet} edit={false} />
        <CatTags w={w} />
      </div>
      <Pnl w={w} />
      <div className="smm-line">
        <Move w={w} now={d.now.mcap_usd} />
        <span className="smm-st" data-status={w.status} data-unseen={unseen(w) ? "" : undefined}
              title={w.status_why ?? undefined}>
          {statusText(w)}
        </span>
        {w.new && <span className="smm-new" title="its first buy here was in the last day">New</span>}
      </div>
    </li>
  );
}

function Foot({ d }: { d: MapPayload }) {
  const notCounted = d.funders.filter((f) => !f.counted);
  const byWords = new Map<string, number>();
  for (const f of notCounted) byWords.set(f.words, (byWords.get(f.words) ?? 0) + 1);
  const ck = d.checked;
  return (
    <footer className="smm-foot">
      {notCounted.length > 0 && (
        <p className="smm-foot-line">
          <b>{num(notCounted.length)} shared funder{notCounted.length === 1 ? "" : "s"} not drawn:</b>{" "}
          {[...byWords.entries()].map(([words, n]) => `${n} ${words.replace(/^linked through /, "").replace(/ -- not counted$/, "")}`).join("; ")}
          {" "}— only a funder stored as a wallet links anybody.
        </p>
      )}
      {d.funding_cut && (
        <p className="smm-foot-line">The funding record was read in part: links shown are at least these.</p>
      )}
      <p className="smm-foot-line muted">
        Checked {num(ck.traders)}{ck.traders_more ? ` newest (of more)` : ""} wallet{ck.traders === 1 ? "" : "s"} that traded it
        {ck.holders !== null ? ` and the newest holder scan's ${num(ck.holders)} holder${ck.holders === 1 ? "" : "s"}${ck.scan_at ? ` (${ago(ck.scan_at)} ago)` : ""}` : ""}
        {" "}against the good roster, the tracking lists and the dormant record
        {d.not_drawn > 0 ? ` · ${num(d.not_drawn)} smaller not drawn` : ""}
        {d.not_booked > 0 ? ` · ${num(d.not_booked)} more not read` : ""}
        {" "}· built {ago(d.built_at)} ago <NoteTip text={d.basis} />
      </p>
    </footer>
  );
}

export default function SmartMoneyMap({ chain, token, symbol }: {
  chain: string; token: string; symbol: string | null;
}) {
  const live = useLive<MapPayload>(`/tokens/${chain}/${token}/smart-money`,
                                   { interval: MAP_INTERVAL_S });
  const [focus, setFocus] = useState<string | null>(null);
  const d = live.data;
  const name = symbol ? `$${symbol}` : "this token";

  let body: ReactNode;
  if (!d) {
    body = live.error
      ? <ReadFailedBlock what="the smart-money map" error={live.error} cause={live.cause}
                         onRetry={live.reload} />
      : <LoadingBlock rows={8} label="Building the smart-money map" />;
  } else if (d.building) {
    body = <LoadingBlock rows={8} label="Building the smart-money map" />;
  } else if (!d.ok) {
    body = <ReadFailedBlock what="the smart-money map" refusal={d.reason ?? "the server refused"}
                            onRetry={live.reload} />;
  } else if (!d.wallets.length) {
    body = (
      <EmptyBlock
        title={`No good, tracked or dormant wallet is in ${name}`}
        checked={`the ${num(d.checked.traders)}${d.checked.traders_more ? "+" : ""} wallets RayTrack recorded trading it${d.checked.holders !== null ? ` and the newest holder scan's ${num(d.checked.holders)} holders` : ""}, against the good roster, the tracking lists and the dormant record`}
        why={d.unread.length
          ? `Could not read ${d.unread.join(" or ")}, so this is not a finding.`
          : "RayTrack records every trade of tracked wallets and the alerted buys of the rest; a wallet it never saw trade here is not on this map."} />
    );
  } else {
    body = (
      <>
        {d.unread.length > 0 && (
          <NoticeBlock kind="partial" tone="warn" icon="alert"
                       title={`Could not read ${d.unread.join(" or ")}`}>
            Wallets that depend on it may be missing from this map; nothing here is
            concluded from the gap.
          </NoticeBlock>
        )}
        <Figures d={d} />
        <div className="smm-grid">
          <div className="smm-mapcol">
            <Bubbles d={d} focus={focus} setFocus={setFocus} />
            <Legend d={d} />
          </div>
          <div className="smm-listcol">
            <h3 className="smm-list-title">Who is in <span className="muted">· largest position first</span></h3>
            <ol className="smm-list" onMouseLeave={() => setFocus(null)}>
              {d.wallets.map((w) => (
                <Row key={w.wallet} w={w} d={d} focus={focus} setFocus={setFocus} />
              ))}
            </ol>
          </div>
        </div>
        <Foot d={d} />
      </>
    );
  }

  const c = d?.ok ? d.counts : null;
  return (
    <section className="card smm" aria-labelledby="smm-title">
      <header className="smm-head">
        <div className="smm-titles">
          <p className="smm-over">Smart money</p>
          <h2 id="smm-title" className="smm-title">Who is in {name}</h2>
          {c && d && d.wallets.length > 0 && (
            <p className="smm-sum">
              <span className="smm-count cat-good">{num(c.good)} good</span>
              <span className="smm-count cat-tracked">{num(c.tracked)} tracked</span>
              <span className="smm-count cat-dormant">{num(c.dormant)} dormant</span>
              <span className="muted">
                {d.now.mcap_usd !== null
                  ? <>· now {usd(d.now.mcap_usd)}{d.now.age_s !== null ? ` (${ago(d.now.at)} ago)` : ""}</>
                  : "· no stored market cap"}
              </span>
            </p>
          )}
        </div>
        {/* The map's own pill, beside the read it describes: a refresh
            that fails keeps the last map and says STALE, never zeros. */}
        {d?.ok && (
          <Freshly state={live.state} updatedAt={live.updatedAt}
                   error={live.error} cause={live.cause} />
        )}
      </header>
      {body}
    </section>
  );
}
