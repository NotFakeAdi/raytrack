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
// The summary strip (`FeedTiles`, the SIEM reference's severity tiles) is a
// FILTER, not a decoration: every tile's number is what pressing it lists,
// counted by the server under the other filters in force.
//
// Page-local by design: these are the feeds' pieces, not a second
// PageHeader / StateBlock / SummaryTile -- the shared ones are wave 1's.

import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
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

/** WHAT happened: a word, coloured by its meaning -- a status badge for
 *  money and delivery (green up, red down, amber attention), a category
 *  word in its hue for what the wallet is (whale, dormant, fresh). */
export function WhatTag({ label, tone, title }: {
  label: ReactNode;
  tone: Tone | Category;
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
  return <Badge tone={tone} title={title}>{label}</Badge>;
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
      {d.reason && !quiet && (
        <span className="ev-deliv-why">
          {d.reason}{d.transient ? " — later cards still go out" : ""}
        </span>
      )}
      {d.action && <span className="ev-deliv-act">{d.action}</span>}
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

/** The events as a list sized by its OWN width (`container: evlist`, so a
 *  collapsed sidebar or a narrow panel is measured, not the viewport): one
 *  line per event with the columns lined up like a table when there is
 *  room, two lines (what happened, then why and where it went) in the
 *  middle, one card per event on a phone. A five-column table at 375px hid
 *  the delivery column off-screen (seen 2026-10-14), and delivery is the
 *  half of an event an operator acts on. The columns are flex cells that
 *  share what is left FROM ZERO, so no width overflows sideways -- fixed
 *  minimums summing to ~900px pushed every page between 761 and 966px
 *  wide off the screen (the Track A review). `hide` drops a column the
 *  reader switched off (Wallet Alerts' Columns): never drawn, header too. */
export function EventList({ rows, label, auxHead = "", aux = "link", hide = [] }: {
  rows: EventRow[];
  label: string;
  auxHead?: string;
  /** The trailing column's width: a short link, or a figure with a line
   *  under it. Left out when no row has one. */
  aux?: "link" | "figure";
  hide?: Slot[];
}) {
  const off = new Set<Slot>(hide);
  if (!rows.some((r) => r.aux != null)) off.add("aux");
  const cell = (slot: Slot, node: ReactNode) =>
    off.has(slot) ? null : <span className={`ev-c-${slot}`}>{node}</span>;
  // The line break the two-line layout wraps at (after WHO); hidden on one
  // line and in the card.
  const br = <span className="ev-br" aria-hidden="true" />;
  return (
    <ul className={`ev-list aux-${aux}`} aria-label={label}>
      <li className="ev-list-head" aria-hidden="true">
        {cell("when", "When")}
        {cell("what", "What happened")}
        {cell("who", "Wallet · token")}
        {br}
        {cell("why", "Why it matters")}
        {cell("deliv", "Delivery")}
        {cell("aux", auxHead)}
      </li>
      {rows.map((r) => (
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
          {cell("when", r.when)}
          {cell("what", r.what)}
          {cell("who", r.who)}
          {br}
          {cell("why", r.why)}
          {cell("deliv", r.delivery)}
          {cell("aux", r.aux)}
        </li>
      ))}
    </ul>
  );
}

/** One summary tile: a count that is also a filter. */
export interface Tile {
  key: string;
  label: string;
  /** null / undefined: not counted (never drawn as 0). */
  n: number | null | undefined;
  tone?: Tone | Category | "accent";
  hint?: string;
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
}

/** The summary strip: counts by kind and by delivery for the window, each
 *  a filter. Pressing the lit tile clears it. The strip GROWS to fill its
 *  rows -- each group by its number of tiles, so a tile is about as wide
 *  in either group -- because a wrapped strip that does not grow leaves
 *  holes (2 / 2 / 1 tiles and 100px of nothing at 375, the review). */
export function FeedTiles({ groups }: { groups: TileGroup[] }) {
  return (
    <div className="ev-tiles">
      {groups.map((g) => (
        <div className="ev-tile-group" role="group" aria-label={g.label} key={g.label}
             style={{ flexGrow: g.tiles.length }}>
          <span className="ev-tile-head">
            {g.label}
            {g.note && <NoteTip text={g.note} />}
          </span>
          <TileRow n={g.tiles.length} labels={g.tiles.map((t) => t.label).join("|")}>
            {g.tiles.map((t) => {
              const on = g.value === t.key;
              return (
                <button
                  type="button"
                  key={t.key || "all"}
                  className={`ev-tile tone-${t.tone ?? "plain"}${on ? " on" : ""}`}
                  aria-pressed={on}
                  disabled={!!t.disabled}
                  title={t.disabled ?? t.hint}
                  onClick={() => g.onPick(on && t.key ? "" : t.key)}
                >
                  <span className="ev-tile-label">{t.label}</span>
                  <span className="ev-tile-n">{t.n == null ? "—" : num(t.n)}</span>
                </button>
              );
            })}
          </TileRow>
        </div>
      ))}
    </div>
  );
}

/** A group's tiles, WRAPPED EVENLY (the 2026-10-15 visual QA, D20). Left
 *  to flex, ten tiles wrapped 9 + 1 at 1440 -- CONFLUENCE alone on a
 *  full-width second row -- and seven wrapped 5 + 2 at 768, the last two
 *  stretched. While the tiles fit on one line nothing changes (each at its
 *  own width); once they wrap, the row takes the FEWEST lines whose equal
 *  columns hold the widest tile, spread evenly (10: 5 + 5; 7: 4 + 3), and a
 *  short last line's tiles grow to fill it, as `SummaryRow` does. Measured
 *  from the row and the labels' own widths (a label never wraps), on a
 *  width change only -- never a clock. */
function TileRow({ n, labels, children }: { n: number; labels: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [per, setPer] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || n < 2) return;
    const fit = () => {
      const tiles = [...el.children] as HTMLElement[];
      if (!tiles.length) return;
      const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
      // A tile's natural width: its widest line plus its own padding and
      // border (the label and the figure are flex-start: never stretched).
      const natural = tiles.map((t) => {
        const cs = getComputedStyle(t);
        const pad = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight)
          + parseFloat(cs.borderLeftWidth) + parseFloat(cs.borderRightWidth);
        const inner = Math.max(0, ...[...t.children].map((c) => (c as HTMLElement).offsetWidth));
        return Math.max(parseFloat(cs.minWidth) || 0, inner + pad);
      });
      const w = el.clientWidth;
      if (natural.reduce((a, b) => a + b, 0) + gap * (natural.length - 1) <= w) {
        setPer(0);
        return;
      }
      const widest = Math.max(...natural);
      let cols = 1;
      for (let rows = 2; rows <= natural.length; rows++) {
        const c = Math.ceil(natural.length / rows);
        if (c * widest + (c - 1) * gap <= w) { cols = c; break; }
      }
      setPer(cols);
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [n, labels]);
  return (
    <div className={`ev-tile-row${per ? " even" : ""}`} ref={ref}
         style={per ? ({ "--per": per } as React.CSSProperties) : undefined}>
      {children}
    </div>
  );
}
