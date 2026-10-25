// The event feeds' shared anatomy: Alpha, Wallet Alerts, Tracked Alerts and
// an alert's own page (Track A of the owner's UX brief, 2026-10-14).
//
// The owner: the site "feels pale, uneven and overloaded ... exposes raw
// backend information without explaining it". Each event now says, in this
// order: WHAT happened (a word, coloured by what it means), WHO and WHICH
// TOKEN, WHY IT MATTERS (one line), DELIVERY (which room, or why not, in
// plain words) and -- only when delivery failed and something can be done --
// the OPERATOR ACTION. Raw sender text (Telegram's JSON, an exception's
// name) is never the primary words: it sits behind a hover.
//
// THE REDESIGN (owner, 2026-10-15: "the same dense, dark, table-heavy
// internal dashboard ... make visible structural changes"), modelled on the
// SIEM reference (171.jpg): the STATUS of the feed first, as a row of big
// tiles whose colour carries it (`StatusTiles`: outcome, delivery or kind,
// each a filter whose number is what pressing it lists); the categories as
// a distribution card beside the feed (`Breakdown`, also a filter); and the
// events themselves as calm cards, one per event (`EventList`), never a
// grid of lines. A tile is a filter, not a decoration: every count is the
// server's, under the other filters in force.
//
// Page-local by design: these are the feeds' pieces, not a second
// PageHeader / StateBlock / SummaryTile -- the shared ones are wave 1's.

import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { CountUp } from "./SummaryTile";
import { Badge, Chain, NoteTip, Tip, TokenLink, WalletLink, num } from "../lib/ui";
import { alertEventWord } from "../lib/words";

export type Tone = "ok" | "warn" | "bad" | "info" | "muted";
/** Category hues: what a wallet IS. Text + outline only (styles.css).
 *  `plain` is a type with no hue of its own (a KOL, a bot): the same icon
 *  and word as the rest, quiet -- it was a grey "kol" badge beside "Whale
 *  bought" (the 2026-10-15 visual QA, D4). */
export type Category = "whale" | "dormant" | "fresh" | "smart" | "plain";

const CATEGORY_ICON: Record<Category, string> = {
  whale: "◆", fresh: "▲", dormant: "◐", smart: "●", plain: "•",
};

/** WHAT happened for a judge's alert type (`data.record.alert_type`): the
 *  word and its hue. ONE reader for Wallet Alerts and the alert's page, the
 *  words from `lib/words` -- the two pages each kept a table, and neither
 *  knew "kol". */
export function alertWhat(type: string | null | undefined): [string, Category] {
  const k = String(type ?? "").toLowerCase();
  const hue: Category = k.includes("dormant") ? "dormant" : k === "whale" ? "whale"
    : k === "fresh" ? "fresh" : k === "smart_money" ? "smart" : "plain";
  return [alertEventWord(k), hue];
}

function isCategory(t: string): t is Category {
  return t in CATEGORY_ICON;
}

/** A tone the server sent, narrowed to the five a badge draws. */
export function toneOf(t: string | null | undefined): Tone {
  return t === "ok" || t === "warn" || t === "bad" || t === "info" ? t : "muted";
}

/** WHAT happened: a COLOURED WORD on every feed -- a category word in its
 *  hue with its glyph for what the wallet is (whale, dormant, fresh), a
 *  status word in its tone after a dot of it (green up, red down, amber
 *  attention, the accent for the feed's own kinds). One Alpha list drew it
 *  three ways -- filled pills, a glyph word and plain grey -- and Tracked
 *  drew pills where Wallet Alerts drew words (the feeds review, D5). */
export function WhatTag({ label, tone, title }: {
  label: ReactNode;
  tone: Tone | Category | "accent";
  title?: string;
}) {
  if (isCategory(tone))
    return (
      <span className={`signal ${tone} ev-what`} title={title}>
        {/* Decoration: the word says it. Read aloud, the alert page's h1
            was "◐Dormant whale woke WHL" (the 2026-10-15 visual QA, D24). */}
        <i aria-hidden="true">{CATEGORY_ICON[tone]}</i>
        {label}
      </span>
    );
  return <span className={`ev-what tone-${tone}`} title={title}>{label}</span>;
}

/** WHO and WHICH TOKEN, in one cell: the wallet's name (or short
 *  address), the token's symbol, the chain. */
export function WhoCell({ chain, wallet, token, symbol, from, more }: {
  chain: string;
  wallet?: string | null;
  token?: string | null;
  symbol?: string | null;
  from?: string;
  /** "+2 more wallets" and the like, after the wallet. */
  more?: ReactNode;
}) {
  // "on TOKEN · CHAIN" is ONE unit (`.ev-who-t`): it sits after the wallet
  // or wraps under it WHOLE, so the chain pill never drops alone under a
  // nicknamed wallet while staying inline for an unnamed one (the
  // 2026-10-15 visual QA, D8).
  const pill = <Chain chain={chain} />;
  return (
    <span className="ev-who">
      {wallet ? <WalletLink chain={chain} address={wallet} from={from} edit={false} /> : null}
      {more}
      {token ? (
        <span className="ev-who-t">
          {wallet ? <span className="ev-on">on</span> : null}
          <TokenLink chain={chain} token={token} symbol={symbol} />
          {pill}
        </span>
      ) : pill}
    </span>
  );
}

/** The Good roster's word for a wallet, short, for a WHY line. A member
 *  whose record no longer meets the Good rule is a LAPSED Good wallet: said
 *  in those words, quietly, with the rule and what it means one hover away
 *  (the 2026-10-15 visual QA, D11). It read "good wallet · under the rule"
 *  in amber on dozens of rows -- never saying which rule, a warning stapled
 *  to a compliment, and long enough to wrap the cell. */
export function GoodWord({ roster }: {
  roster: { label: string; under_rule: boolean } | null | undefined;
}) {
  if (!roster) return null;
  return roster.under_rule
    ? <span className="ev-good lapsed" tabIndex={0}
            title={`Lapsed: kept on Good wallets (as ${roster.label}), but its record no longer meets the Good-wallet rule. Membership stays until you remove it; the wallet page says which part of the rule it misses.`}>
        lapsed Good wallet
      </span>
    : <span className="ev-good ok" title="On Good wallets">Good wallet · {roster.label}</span>;
}

/** Where an event went, as the services say it (`tracked_feed.delivery`,
 *  `query_service.alert_delivery`, `wallet_intel.alpha_delivery`). */
export interface Delivery {
  state: string;
  word: string;
  tone: string;
  reason: string | null;
  action?: string | null;
  /** Telegram's side or the network: later cards still go out. */
  transient?: boolean;
  /** What the sender stored, word for word: behind a hover, never the
   *  primary text. */
  detail?: string | null;
  room_label?: string | null;
}

/** DELIVERY: the word and the room, the reason in plain words, and the
 *  operator's action when one exists. */
export function DeliveryCell({ d, room }: { d: Delivery | null | undefined; room?: string | null }) {
  if (!d) return <span className="muted">—</span>;
  const where = room ?? d.room_label;
  // A FEED-ONLY event's reason is its kind's, the same on every row ("seen
  // in a holder scan; a sighting is not an alert card", eighteen times in a
  // row on Alpha, doubling each row and burying the signal: the 2026-10-15
  // visual QA, D19). It is the badge's hover; the Delivery tiles' (i) says
  // what Feed only means. A card's reason is about THAT card and stays.
  const quiet = d.state === "feed";
  return (
    <span className={`ev-deliv ev-${d.state}`}>
      <span className="ev-deliv-top">
        <Badge tone={toneOf(d.tone)} title={quiet ? d.reason ?? undefined : undefined}>{d.word}</Badge>
        {where && <span className="ev-room">{d.state === "sent" ? "to " : "for "}{where}</span>}
        {d.detail && (
          <Tip className="ev-raw" label={`What was stored: ${d.detail}`}
               tip={<span className="ev-raw-pop"><b>Stored as</b><code>{d.detail}</code></span>}>
            details
          </Tip>
        )}
      </span>
      {/* At most two lines of reason and one of action on a card (the
          stylesheet clamps them), the whole of each on hover: a reason in
          full was four or five lines, every failed card 150px tall (the
          feeds review, D2). The delivery problems card above the list says
          every room's reason and action in full. */}
      {d.reason && !quiet && (
        <span className="ev-deliv-why"
              title={`${d.reason}${d.transient ? " — later cards still go out" : ""}`}>
          {d.reason}{d.transient ? " — later cards still go out" : ""}
        </span>
      )}
      {d.action && <span className="ev-deliv-act" title={d.action}>{d.action}</span>}
    </span>
  );
}

/** A column of the event list. `aux` is the trailing one: Alpha's
 *  "alert →", Wallet Alerts' outcome. */
export type Slot = "when" | "what" | "who" | "why" | "deliv" | "aux";

/** One event, in the anatomy's order. */
export interface EventRow {
  key: string | number;
  when?: ReactNode;
  what: ReactNode;
  who: ReactNode;
  why?: ReactNode;
  delivery?: ReactNode;
  /** The trailing column: a link ("alert →") or a figure (an outcome). */
  aux?: ReactNode;
  /** The row's own destination: a click or Enter on the row (never on a
   *  link or button inside it). */
  onOpen?: () => void;
  /** Not yet seen by the reader (Alpha's watermark): an accent edge. */
  unread?: boolean;
}

/** The events, ONE TWO-LINE CARD EACH (the redesign, 2026-10-15; 171.jpg's
 *  work list, 175.jpg's rows as cards). Line 1: what happened (the coloured
 *  word), then who and which token. Line 2: when, then why it matters.
 *  Delivery and the trailing figure stand at the right, the same x on every
 *  card. The columns are the LIST's (`subgrid`): the delivery column is as
 *  wide as the widest delivery on the page, capped, and the figure's as its
 *  widest figure -- a fixed 216px delivery and 64px trailing track left
 *  "what / who / why" ~300px at 1440, wrapping every line into 110-154px
 *  cards, 2 on a screen (the feeds review, D2). Sized by the list's OWN
 *  width (`container: evlist`): under 600px the card stacks line 1, line 2,
 *  then delivery and the figure. The content column shares what is left
 *  FROM ZERO, so no width can push the page sideways (the Track A review).
 *  `hide` drops a column the reader switched off (Wallet Alerts' Columns):
 *  never drawn, its track closed. `aux="overlay"` is a trailing ACTION
 *  only (Tracked's hover "only"): no track of its own, it sits over the
 *  card's corner -- a 64px track held for a hover button stayed empty. */
export function EventList({ rows, label, auxHead = "", aux = "link", hide = [] }: {
  rows: EventRow[];
  label: string;
  auxHead?: string;
  /** The trailing slot: a short link, a figure with a line under it, or an
   *  action over the card's corner. Left out when no row has one. */
  aux?: "link" | "figure" | "overlay";
  hide?: Slot[];
}) {
  const off = new Set<Slot>(hide);
  if (!rows.some((r) => r.aux != null)) off.add("aux");
  const cell = (slot: Slot, node: ReactNode) =>
    off.has(slot) || node == null ? null : <span className={`ev-c-${slot}`}>{node}</span>;
  // A switched-off column closes its track (`no-deliv`, `no-aux`), so the
  // cards' right edge keeps its rhythm instead of an empty gutter.
  const closed = (["deliv", "aux"] as Slot[]).filter((s) => off.has(s)).map((s) => ` no-${s}`).join("");
  return (
    <div className="ev-feed">
      <ul className={`ev-list aux-${aux}${closed}`} aria-label={label}>
        <li className="ev-list-head" aria-hidden="true">
          <span className="ev-l1">What happened</span>
          {off.has("deliv") ? null : <span className="ev-c-deliv">Delivery</span>}
          {off.has("aux") || aux === "overlay" ? null : <span className="ev-c-aux">{auxHead}</span>}
        </li>
        {rows.map((r) => {
          const when = cell("when", r.when);
          const why = cell("why", r.why);
          return (
            <li
              key={r.key}
              className={`ev-item${r.onOpen ? " clickable" : ""}${r.unread ? " unread" : ""}`}
              tabIndex={r.onOpen ? 0 : undefined}
              onClick={r.onOpen ? (ev) => {
                if ((ev.target as HTMLElement).closest("a,button,input,label,summary")) return;
                r.onOpen!();
              } : undefined}
              onKeyDown={r.onOpen ? (ev) => {
                if (ev.target !== ev.currentTarget) return;
                if (ev.key !== "Enter" && ev.key !== " ") return;
                ev.preventDefault();
                r.onOpen!();
              } : undefined}
            >
              <span className="ev-l1">{cell("what", r.what)}{cell("who", r.who)}</span>
              {(when || why) && <span className="ev-l2">{when}{why}</span>}
              {cell("deliv", r.delivery)}
              {cell("aux", r.aux)}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** One tile: a count that is also a filter. */
export interface Tile {
  key: string;
  label: string;
  /** null / undefined: not counted (never drawn as 0). */
  n: number | null | undefined;
  tone?: Tone | Category | "accent";
  /** ONE quiet line under the figure; default: its share of the total. */
  basis?: ReactNode;
  hint?: string;
  /** What the tile means, one hover or focus away (an (i) on the tile). */
  term?: string;
  /** The tile's mark: a glyph from `GLYPHS`; default from its tone. */
  icon?: Glyph;
  /** Why this filter cannot list anything now: drawn disabled, saying so. */
  disabled?: string;
}

export interface TileGroup {
  label: string;
  /** The filter value in force; "" is "all". */
  value: string;
  onPick: (v: string) => void;
  tiles: Tile[];
  note?: string;
  /** What the shares are of (the "all" count); unknown draws no share. */
  total?: number | null;
}

/** The tiles' marks: stroke paths on a 24px box, drawn like lib/icons. */
const GLYPHS = {
  all: ["m12 3 9 5-9 5-9-5z", "m3 13 9 5 9-5"],
  up: ["M7 17 17 7", "M8.5 7H17v8.5"],
  down: ["M7 7l10 10", "M17 8.5V17H8.5"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  cross: ["M7 7l10 10", "M17 7 7 17"],
  held: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M10 9v6", "M14 9v6"],
  clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  dash: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M8.5 12h7"],
  bolt: ["M13 3 5 13h6l-1 8 8-10h-6z"],
  send: ["M21 3 10 14", "M21 3l-7 18-4-7-7-4z"],
  feed: ["M8 6h13", "M8 12h13", "M8 18h13", "M3.5 6h.01", "M3.5 12h.01", "M3.5 18h.01"],
  link: ["M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1", "M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"],
  star: ["M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"],
} as const;
export type Glyph = keyof typeof GLYPHS;

const TONE_GLYPH: Record<string, Glyph> = {
  accent: "all", ok: "check", bad: "cross", warn: "clock", info: "bolt", muted: "dash",
};

/** A tile's mark: its glyph in a soft square of its tone; a category keeps
 *  its own glyph in its hue (text, never a fill). */
function TileMark({ tile }: { tile: Tile }) {
  const tone = tile.tone ?? "muted";
  if (isCategory(tone) && !tile.icon)
    return <span className="sv-icon cat" aria-hidden="true">{CATEGORY_ICON[tone]}</span>;
  const d = GLYPHS[tile.icon ?? TONE_GLYPH[tone] ?? "dash"];
  return (
    <span className="sv-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
           strokeWidth={1.9} strokeLinecap="round" strokeLinejoin="round">
        {d.map((p) => <path key={p} d={p} />)}
      </svg>
    </span>
  );
}

/** "34% of 41": a count's share of the group's total, when both are known. */
function shareOf(n: number | null | undefined, total: number | null | undefined): number | null {
  if (n == null || total == null || total <= 0) return null;
  return Math.min(1, Math.max(0, n / total));
}

/** The status row's three sizes, from the ROW's own width (a collapsed
 *  sidebar is measured, not guessed). WIDE: the full tile -- mark, label,
 *  32px count, share, bar -- 200px or more each (156px clipped "All alerts"
 *  to "All a"). COMPACT (600-1099px, a laptop beside a sidebar): no mark
 *  square, a 24px count, 116px or more each, so five tiles stay ONE row --
 *  at 1024 they wrapped 3 + 2 and 2 x 2 into 345px of tiles, and no feed
 *  item was on the first screen (the 2026-10-15 feeds review, D1). PHONE
 *  (under 600px): two across, the count BESIDE the label and no bar, ~60px
 *  a tile -- five stacked tiles took 426px, 2.2 screens before the first
 *  card (D3). */
type TileSize = "wide" | "compact" | "phone";
const TILE_MIN: Record<TileSize, number> = { wide: 200, compact: 116, phone: 150 };
const sizeOf = (w: number): TileSize => (w < 600 ? "phone" : w < 1100 ? "compact" : "wide");

/** THE STATUS ROW (the SIEM reference's severity tiles, 171.jpg): three to
 *  six big tiles -- a mark in the status colour, the label, a 32px count,
 *  its share of the total on a quiet line and as a bar. Each tile is a
 *  filter (pressing the lit one clears it); the press target is the label's
 *  button stretched over the tile, so a tile's (i) can still be focused.
 *  The columns BALANCE from the count (4: one row of four, never 3 + 1; 6:
 *  three and three on a laptop), the same rule as `SummaryRow`. */
export function StatusTiles({ label, value, onPick, tiles, note, total }: TileGroup) {
  const ref = useRef<HTMLDivElement | null>(null);
  const n = tiles.length;
  const [cols, setCols] = useState(Math.max(1, n));
  const [size, setSize] = useState<TileSize>("wide");
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || n === 0) return;
    const fit = () => {
      const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
      const s = sizeOf(el.clientWidth);
      const most = Math.max(1, Math.floor((el.clientWidth + gap) / (TILE_MIN[s] + gap)));
      const rows = Math.ceil(n / Math.min(n, most));
      setSize(s);
      setCols(Math.ceil(n / rows));
    };
    fit();
    // Not a clock: it fires when the row's width changes, and only then.
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
    // `size` re-runs the fit once the new size's class (and its gap) is on.
  }, [n, size]);
  return (
    <div className={`sv-row ${size}`} role="group" aria-label={label} ref={ref}
         style={{ "--cols": cols } as CSSProperties}>
      {tiles.map((t, i) => {
        const on = value === t.key;
        const share = t.key ? shareOf(t.n, total) : null;
        // The group's note rides the first tile's (i): the strip has no
        // heading of its own (the brief: no label above a label).
        const term = t.term ?? (i === 0 ? note : undefined);
        return (
          <div key={t.key || "all"}
               className={`sv-tile tone-${t.tone ?? "muted"}${on ? " on" : ""}${t.disabled ? " off" : ""}`}>
            <div className="sv-head">
              <TileMark tile={t} />
              <button type="button" className="sv-hit" aria-pressed={on}
                      disabled={!!t.disabled} title={t.disabled ?? t.hint}
                      onClick={() => onPick(on && t.key ? "" : t.key)}>
                {t.label}
              </button>
              {term && <NoteTip text={term} />}
            </div>
            <span className="sv-n">{t.n == null ? "—" : <CountUp text={num(t.n)} />}</span>
            <span className="sv-basis">
              {t.disabled ?? t.basis ?? (share != null
                ? `${Math.round(share * 100)}% of ${num(total)}` : t.hint)}
            </span>
            {share != null && !t.disabled && (
              <span className="sv-bar" aria-hidden="true">
                <i style={{ transform: `scaleX(${share})` }} />
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** THE BREAKDOWN CARD (the SIEM reference's severity distribution, beside
 *  the list): one row per category -- its mark, its word, its count and a
 *  bar of its share of the total. A row is a filter like a tile; "Show all"
 *  in the card's head clears it. Rows the server counted none for are the
 *  caller's to leave out. */
export function Breakdown({ title, label, value, onPick, tiles, note, total, foot }: TileGroup & {
  title: string;
  /** A line under the rows: what the counts are over. */
  foot?: ReactNode;
}) {
  return (
    <section className="card" aria-label={label}>
      <div className="card-head">
        <h2 className="card-title">{title}</h2>
        {note && <NoteTip text={note} />}
        {value && (
          <span className="card-actions">
            <button type="button" className="ghost tiny" onClick={() => onPick("")}>Show all</button>
          </span>
        )}
      </div>
      <ul className="bd-list">
        {tiles.map((t) => {
          const on = value === t.key;
          const share = shareOf(t.n, total);
          const tone = t.tone ?? "muted";
          return (
            <li key={t.key || "all"}>
              <button type="button" className={`bd-row tone-${tone}${on ? " on" : ""}`}
                      aria-pressed={on} disabled={!!t.disabled} title={t.disabled ?? t.hint}
                      onClick={() => onPick(on ? "" : t.key)}>
                <span className="bd-label">
                  <i className="bd-mark" aria-hidden="true">
                    {isCategory(tone) ? CATEGORY_ICON[tone] : null}
                  </i>
                  {t.label}
                </span>
                <span className="bd-n">{t.disabled ? "—" : t.n == null ? "—" : num(t.n)}</span>
                <span className="bd-bar" aria-hidden="true">
                  {share != null && !t.disabled && <i style={{ transform: `scaleX(${share})` }} />}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      {foot && <p className="bd-foot">{foot}</p>}
    </section>
  );
}
