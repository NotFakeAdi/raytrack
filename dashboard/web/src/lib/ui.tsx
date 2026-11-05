// Shared pieces, and one rule they all follow.
//
// **A missing value renders as "—", never as 0.** That is the same rule the
// Telegram cards follow and it matters more on a dashboard, because a table of
// zeros looks like a finding: a column of 0% ROI reads as "these signals do
// nothing", when the truth may be that nothing has been measured yet. `num()`
// and `pct()` return a dash for null and undefined, and only for those.

import { cloneElement, isValidElement, useCallback, useEffect, useLayoutEffect, useRef,
  useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { ApiError, api } from "./api";
import { Freshness, useAgeSeconds, type FailureCause } from "./refresh";
import { useLeave, usePresence, useReveal, useScrollFade, useSwap } from "./motion";
import { useSecondTick } from "./ticker";
import { useNickname } from "./nicknames";
import { NicknameEditor } from "../components/NicknameEditor";
import { BOX_ROWS, TableFrame } from "../components/TableFrame";
import {
  EmptyBlock, LoadingBlock, ReadFailedBlock, StaleBlock, describeFailure,
} from "../components/StateBlock";
import { toast } from "./toast";
import { signalWord } from "./words";

export function num(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

const SUB = "₀₁₂₃₄₅₆₇₈₉";

/** A number under 1 to four significant figures. Four or more zeros after
 *  the point are written as a subscript count -- 0.0₄3816 -- the way trading
 *  screens do, because "$0.00039" dropped half the digits a sub-cent price
 *  is read by, and eight zeros cannot be counted at a glance. */
function small(a: number, sig = 4): string {
  const [mant, exp] = a.toExponential(sig - 1).split("e");
  const zeros = -Number(exp) - 1;
  if (zeros < 0) return String(Number(a.toPrecision(sig)));
  const digits = mant.replace(".", "").replace(/0+$/, "") || "0";
  if (zeros >= 4) {
    return `0.0${String(zeros).split("").map((d) => SUB[Number(d)]).join("")}${digits}`;
  }
  return `0.${"0".repeat(zeros)}${digits}`;
}

/** Money. K/M/B above a thousand; cents under a hundred; four significant
 *  figures under a dollar. */
export function usd(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const s = v < 0 ? "-" : "";
  const a = Math.abs(v);
  if (a >= 1_000_000_000) return `${s}$${(a / 1_000_000_000).toFixed(2)}B`;
  if (a >= 1_000_000) return `${s}$${(a / 1_000_000).toFixed(2)}M`;
  if (a >= 1_000) return `${s}$${(a / 1_000).toFixed(1)}K`;
  if (a >= 100) return `${s}$${a.toFixed(0)}`;
  if (a >= 1) return `${s}$${a.toFixed(2)}`;
  if (a === 0) return "$0";
  return `${s}$${small(a)}`;
}

/** A WALLET'S WORTH, WITH WHETHER IT IS A FLOOR OR A TOTAL.
 *
 * CLAUDE.md: "A floor is not a total: 'at least $X'." Four surfaces
 * printed `usd(worth_usd)` bare -- the Wallets list, the comparison
 * rows, a token's observed wallets and the wallet terminal -- so a
 * figure meaning "at least this much, we could only price part of it"
 * rendered identically to a settled sum. Only Rankings got it right,
 * and its own comment claimed every other list did too, which is how
 * the other four stayed wrong.
 *
 * One component, so a fifth surface cannot get it wrong by omission.
 * The basis stays on the title either way: "≥" says there is more, and
 * the word says where the number came from. */
export const FLOOR_KINDS = ["floor", "partial", "at_least"];

export function Worth({ usd: v, kind }: {
  usd: number | null | undefined;
  kind?: string | null;
}) {
  const floor = FLOOR_KINDS.includes(String(kind ?? ""));
  return (
    <span title={kind
      ? (floor ? `at least this much — basis: ${kind}` : `basis: ${kind}`)
      : "no basis recorded"}>
      {floor && v !== null && v !== undefined ? "≥ " : ""}{usd(v)}
    </span>
  );
}

/** A token's unit price: always four significant figures, never K/M. */
export function price(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a === 0) return "$0";
  const s = v < 0 ? "-" : "";
  if (a >= 1000) return `${s}$${a.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  if (a >= 1) return `${s}$${Number(a.toPrecision(4))}`;
  return `${s}$${small(a)}`;
}

export function pct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export function ago(ts: number | null | undefined): string {
  if (!ts) return "—";
  const s = Math.max(0, Math.floor(Date.now() / 1000) - ts);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

export function clock(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function stamp(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

/** The server's `cardkit.NO_END_S`: how far ahead a watch with no end is
 *  set (owner, 2026-11-06: /watch with no length runs until /unwatch). */
export const NO_END_S = 100 * 365 * 86400;

/** A countdown that ticks. Whole seconds, because a watch ending matters.
 *  On the shared tick: forty watch cards were forty timers. */
export function Countdown({ until }: { until: number | null | undefined }) {
  useSecondTick();
  if (!until) return <span className="muted">—</span>;
  const left = Math.max(0, until - Math.floor(Date.now() / 1000));
  if (left === 0) return <span className="bad">ended</span>;
  // A watch with no end (`cardkit.endless`: half of NO_END_S, 100 years).
  if (left >= NO_END_S / 2) return <span className="mono countdown" title="runs until stopped">no end</span>;
  const d = Math.floor(left / 86400);
  const h = Math.floor((left % 86400) / 3600);
  const m = Math.floor((left % 3600) / 60);
  const s = left % 60;
  const urgent = left < 300;
  const p = (n: number) => String(n).padStart(2, "0");
  // Days past a day: "141:05:37" read as a clock time, not as six days left.
  return (
    <span className={`mono countdown ${urgent ? "warn" : ""}`} title="time left">
      {d > 0 ? `${d}d ${h}h ${p(m)}m` : `${p(h)}:${p(m)}:${p(s)}`}
    </span>
  );
}

export function short(a: string | null | undefined, head = 6, tail = 4): string {
  if (!a) return "—";
  if (a.length <= head + tail + 1) return a;
  return `${a.slice(0, head)}…${a.slice(-tail)}`;
}

// ------------------------------------------------------------- chain bits --

// One place a chain becomes a colour and a URL, for the same reason
// audit/render.py has _EXPLORERS: a link built at a call site is a link that
// gets it wrong on one page and right on the others.
/** The explorer links, from `/chains` -- the registry the BOT links to.
 *
 *  This file kept its own table, and it disagreed with `audit/chains.py`
 *  on three of the four chains it knew (solscan where the bot links to
 *  gmgn, blockscout where the bot links to etherscan and basescan) and had
 *  no Robinhood row at all, so a Robinhood address or transaction rendered
 *  as plain text with no link anywhere. Two tables of one fact, and the
 *  one a reader clicks was the copy.
 *
 *  Filled once by `loadExplorers` (called from the shell after the token
 *  check) and kept here, because `explorer()` is called from render paths
 *  that cannot await. The old table stays as the pre-load fallback so a
 *  link never vanishes while the registry is in flight -- and the moment
 *  it lands, the registry wins. */
const EXPLORERS: Record<string, { addr: string; tx: string; token: string }> = {
  solana: {
    addr: "https://solscan.io/account/",
    tx: "https://solscan.io/tx/",
    token: "https://solscan.io/token/",
  },
  ethereum: {
    addr: "https://eth.blockscout.com/address/",
    tx: "https://eth.blockscout.com/tx/",
    token: "https://eth.blockscout.com/token/",
  },
  base: {
    addr: "https://base.blockscout.com/address/",
    tx: "https://base.blockscout.com/tx/",
    token: "https://base.blockscout.com/token/",
  },
  bnb: {
    addr: "https://bscscan.com/address/",
    tx: "https://bscscan.com/tx/",
    token: "https://bscscan.com/token/",
  },
};

/** Replace the fallback table with the server's registry. Idempotent. */
export function setExplorers(
  rows: { key: string; address_url?: string; tx_url?: string;
          token_url?: string }[] | null | undefined,
): void {
  for (const r of rows ?? []) {
    if (!r?.key || !r.address_url) continue;
    EXPLORERS[r.key.toLowerCase()] = {
      addr: r.address_url,
      tx: r.tx_url || r.address_url,
      token: r.token_url || r.address_url,
    };
  }
}

export function explorer(
  chain: string | null | undefined,
  kind: "addr" | "tx" | "token",
  value: string,
): string | null {
  const row = EXPLORERS[(chain ?? "").toLowerCase()];
  return row ? row[kind] + value : null;
}

export function Chain({ chain }: { chain: string | null | undefined }) {
  const key = (chain ?? "unknown").toLowerCase();
  return <span className={`chip chain-${key}`}>{key}</span>;
}

export function Copy({ value, label }: { value: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="ghost tiny"
      title="Copy to clipboard"
      onClick={() => {
        navigator.clipboard?.writeText(value).then(
          () => {
            setDone(true);
            window.setTimeout(() => setDone(false), 1200);
          },
          () => setDone(false),
        );
      }}
    >
      {done ? "copied" : (label ?? "copy")}
    </button>
  );
}

export function TokenLink({
  chain,
  token,
  symbol,
}: {
  chain: string;
  token: string;
  symbol?: string | null;
}) {
  return (
    <Link className="entity" to={`/admin/tokens/${chain}/${token}`}>
      {symbol || short(token, 8, 4)}
    </Link>
  );
}

/**
 * A wallet link that carries WHERE IT WAS CLICKED FROM.
 *
 * A wallet opened from a whale alert and the same wallet opened from the
 * dormant list are two different questions, and the page should not have to
 * guess which one was asked. `from` travels in the query string (`?from=
 * alert:91`, `token:<ca>`, `dormant`), survives a refresh and a copied link,
 * and is resolved server-side against the record — so the caption can never
 * claim a context the store does not hold. Omitting it is safe: the page
 * falls back to inferring the previous page, and then to the wallet's own
 * first sighting.
 *
 * And it carries the wallet's NICKNAME (section 38): every list that shows a
 * wallet through here -- Wallets, rankings, candidates, Discovery, Top
 * Traders, watchers, dormant, compare -- shows the one name from
 * `lib/nicknames`, read once per session, with the short address kept
 * beside it and the full one in the tooltip, because the address is the
 * identity and a name is only a label. The pencil adds or edits it in
 * place; `edit={false}` drops the pencil where a cell is too dense for one.
 */
export function WalletLink({
  chain,
  address,
  from,
  edit = true,
}: {
  chain: string;
  address: string;
  from?: string | null;
  edit?: boolean;
}) {
  const href = `/admin/wallets/${chain}/${address}`;
  const name = useNickname(address);
  return (
    <span className="wallet-link">
      <Link className={name ? "entity named" : "entity mono"}
            title={name ? `${name} · ${address}` : address}
            to={from ? `${href}?from=${encodeURIComponent(from)}` : href}>
        {name ? (
          <>
            <span className="wl-name">{name}</span>{" "}
            <span className="wl-addr mono">{short(address, 4, 4)}</span>
          </>
        ) : short(address, 6, 4)}
      </Link>
      {edit && <NicknameEditor address={address} />}
    </span>
  );
}

// ---------------------------------------------------------------- shells --

export function Panel({
  title,
  children,
  note,
  actions,
  live,
}: {
  title: string;
  children: React.ReactNode;
  note?: string;
  actions?: React.ReactNode;
  live?: { state: Freshness; updatedAt: number | null; error?: string | null;
           cause?: FailureCause };
}) {
  // Part 2: data first, methodology one hover away. A short note is context
  // and stays in the header; a long one is an explanation and becomes an info
  // tip, so a panel header is a title and its state rather than a paragraph.
  const long = !!note && note.length > NOTE_INLINE_MAX;
  const reveal = useReveal<HTMLElement>();
  return (
    <section className="panel" ref={reveal}>
      <header>
        <h2>{title}</h2>
        {note && long && <NoteTip text={note} />}
        {live && <Freshly {...live} />}
        {note && !long && <span className="note">{note}</span>}
        {actions && <span className="panel-actions">{actions}</span>}
      </header>
      {children}
    </section>
  );
}

const NOTE_INLINE_MAX = 72;

/** An ⓘ that shows its text on hover or keyboard focus. */
export function NoteTip({ text }: { text: React.ReactNode }) {
  return (
    <i className="note-tip" tabIndex={0} role="note"
       aria-label={typeof text === "string" ? text : "About this panel"}>
      i
      <span className="note-pop">{text}</span>
    </i>
  );
}

/**
 * A card drawn at viewport coordinates, so no scrolling table can clip it.
 *
 * A CSS hover card opened inside `.table-wrap` (`overflow-x: auto`) was cut
 * at the wrapper's edges -- the reason `WalletQuality`'s chips float theirs.
 * `main` is a size container and so the containing block of a FIXED child
 * (dashboard.md), so the card is placed, measured, and moved by however far
 * it actually landed from where it was asked to go. Nothing is mounted
 * until somebody hovers or focuses.
 */
function useFloatTip(width = 300) {
  const [want, setWant] = useState<{ x: number; y: number; up: boolean } | null>(null);
  const [shift, setShift] = useState({ dx: 0, dy: 0 });
  const card = useRef<HTMLSpanElement | null>(null);
  const open = (e: React.SyntheticEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const x = Math.max(8, Math.min(r.left, window.innerWidth - width - 8));
    const up = r.bottom > window.innerHeight * 0.66;
    setShift({ dx: 0, dy: 0 });
    setWant({ x, y: up ? r.top - 4 : r.bottom + 4, up });
  };
  useLayoutEffect(() => {
    if (!want || !card.current) return;
    const got = card.current.getBoundingClientRect();
    const dx = want.x - got.left, dy = want.y - (want.up ? got.bottom : got.top);
    if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5)
      setShift((s) => ({ dx: s.dx + dx, dy: s.dy + dy }));
  }, [want]);
  const at: React.CSSProperties | null = want && {
    left: want.x + shift.dx, top: want.y + shift.dy, width,
    transform: want.up ? "translateY(-100%)" : undefined,
  };
  return { at, card, open, close: () => setWant(null) };
}

/**
 * A menu anchored to a button, drawn FIXED and portalled to <body>.
 *
 * The row "•••" menu was a `<details>` with an absolute popover: opened in
 * a boxed table it was clipped at the scroll box's edge and grew a scrollbar
 * on the last rows. Portalled, it is positioned against the viewport (not
 * against `main`, which is a size container), so nothing can clip it.
 *
 * Closes on Escape (focus back to the button) and on a press outside. A
 * press INSIDE is told apart through React's own tree (`mark` on the button
 * and the menu): a dialog the menu opened -- the Track modal, itself
 * portalled -- is inside in React's tree though not in the DOM's, and a
 * DOM `contains()` check closed the menu, and the modal with it, on the
 * first click in the modal. Scrolling or resizing re-places it.
 *
 * It LEAVES the way it came (the review, 2026-10-15, L4: the row menu
 * vanished mid-frame while every other overlay faded out). `usePresence`
 * keeps it mounted EXIT_MS; `portal` stamps `data-closing` on the menu and
 * `at` keeps the last placement, so a closing menu stays where it was.
 */
export function useAnchorPopover() {
  const [at, setAt] = useState<React.CSSProperties | null>(null);
  const last = useRef<React.CSSProperties | null>(null);
  if (at) last.current = at;
  const anchor = useRef<HTMLButtonElement | null>(null);
  const inside = useRef(false);
  const place = useCallback(() => {
    const r = anchor.current?.getBoundingClientRect();
    if (!r) return;
    const up = r.bottom > window.innerHeight * 0.66;
    setAt({
      right: Math.max(8, window.innerWidth - r.right),
      ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    });
  }, []);
  const open = at !== null;
  const { mounted, closing } = usePresence(open);
  const close = useCallback((refocus = false) => {
    setAt(null);
    if (refocus) anchor.current?.focus();
  }, []);
  useEffect(() => {
    if (!open) return;
    const away = () => {
      if (!inside.current) close();
      inside.current = false;
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(true); };
    const follow = () => place();
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    window.addEventListener("resize", follow);
    window.addEventListener("scroll", follow, true);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
      window.removeEventListener("resize", follow);
      window.removeEventListener("scroll", follow, true);
    };
  }, [open, close, place]);
  return {
    open,
    at: mounted ? at ?? last.current : null,
    anchor,
    close,
    toggle: () => (open ? close() : place()),
    /** On the button and the menu: a press there is not "outside". */
    mark: () => { inside.current = true; },
    portal: (node: React.ReactNode) => (mounted
      ? createPortal(closing && isValidElement<{ "data-closing"?: boolean }>(node)
        ? cloneElement(node, { "data-closing": true }) : node, document.body)
      : null),
  };
}

/**
 * Something with an explanation one hover -- or one keyboard focus -- away.
 * Focusable on purpose: a `title` attribute is mouse-only, and a column
 * whose meaning only a mouse can read is a column a keyboard cannot use.
 */
export function Tip({ children, tip, label, className }: {
  children: React.ReactNode;
  tip: React.ReactNode;
  /** What a screen reader hears on focus. */
  label: string;
  className?: string;
}) {
  const f = useFloatTip();
  return (
    <span className={`tip ${className ?? ""}`} tabIndex={0} aria-label={label}
          onMouseEnter={f.open} onMouseLeave={f.close}
          onFocus={f.open} onBlur={f.close}>
      {children}
      {f.at && <span className="float-card" role="tooltip" ref={f.card} style={f.at}>{tip}</span>}
    </span>
  );
}

/**
 * PROVENANCE (section 59): a figure's source, when it was read, its chain
 * and wallet or token, and how it is computed -- on hover or focus, never
 * as a label on every cell. Every line is optional and an absent one is
 * left out rather than printed as "unknown"; with none at all the value is
 * returned bare, so a figure is never decorated with nothing.
 */
export function Prov({ children, source, at, chain, subject, method, basis }: {
  children: React.ReactNode;
  /** Where the figure came from ("RayTrack ledger"). */
  source?: string | null;
  /** When it was read or built (epoch seconds). */
  at?: number | null;
  chain?: string | null;
  /** The wallet or token it is about. */
  subject?: string | null;
  /** How it is computed, one sentence (`services/metric_methods`). */
  method?: string | null;
  /** The figure's own coverage or caveat ("30D, full period"). */
  basis?: string | null;
}) {
  const lines = [
    method ? { k: "How", v: method } : null,
    source ? { k: "Source", v: source } : null,
    at ? { k: "Read", v: `${ago(at)} ago (${stamp(at)})` } : null,
    chain || subject ? { k: "Of", v: [chain, subject ? short(subject, 6, 4) : null]
      .filter(Boolean).join(" · ") } : null,
    basis ? { k: "Basis", v: basis } : null,
  ].filter(Boolean) as { k: string; v: string }[];
  if (!lines.length) return <>{children}</>;
  return (
    <Tip className="prov" label={`Where this figure comes from: ${lines.map((l) => `${l.k}: ${l.v}`).join(". ")}`}
         tip={lines.map((l) => (
           <span key={l.k} className="hc-line"><b>{l.k}</b> {l.v}</span>
         ))}>
      {children}
    </Tip>
  );
}

/**
 * The five states, said out loud.
 *
 * §4 of the brief, and the reason it is a component rather than a convention:
 * a panel that quietly keeps showing a number after its source stopped
 * answering is indistinguishable from one that is working.
 */
export function Freshly({
  state,
  updatedAt,
  error,
  cause,
}: {
  state: Freshness;
  updatedAt: number | null;
  error?: string | null;
  /** Why the read failed (`useLive`'s `cause`), for the plain words. */
  cause?: FailureCause;
}) {
  const age = useAgeSeconds(updatedAt);
  if (state === "loading") return <span className="fresh loading">loading…</span>;
  // The pill says WHY in plain words (the 2026-10-14 UX brief); the raw
  // exception -- "OperationalError(...)" cut at 60 characters -- is its
  // hover, and the panel's block folds it under Technical details.
  if (state === "error")
    return (
      <span className="fresh err" title={error ?? ""}>
        ● error — {describeFailure(error, cause).headline.toLowerCase()}
      </span>
    );
  if (state === "stale")
    return (
      <span className="fresh stale" title={error ?? ""}>
        ● STALE — last good read {age === null ? "—" : `${age}s`} ago
      </span>
    );
  if (state === "empty")
    return <span className="fresh empty">● no rows yet</span>;
  return (
    <span className="fresh live" title={`Live — updated ${age === null ? "just now" : `${age}s ago`}`}>
      <i className="fresh-dot" aria-hidden="true" />Live · {age === null ? "now" : `${age}s`}
    </span>
  );
}

export function Stat({
  label,
  value,
  hint,
  tone,
  to,
  big,
}: {
  // ReactNode, so a label can carry its own glossary definition rather than
  // repeating the wording in a `hint` that then drifts from it.
  label: React.ReactNode;
  value: React.ReactNode;
  hint?: React.ReactNode;
  tone?: "ok" | "warn" | "bad" | "muted";
  to?: string;
  big?: boolean;
}) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${big ? "big" : ""} ${tone ?? ""}`}>
        {value}
      </span>
      {hint && <span className="stat-hint">{hint}</span>}
    </>
  );
  const reveal = useReveal<HTMLElement>();
  return to ? (
    <Link className="stat linked" to={to} ref={reveal}>
      {body}
    </Link>
  ) : (
    <div className="stat" ref={reveal}>{body}</div>
  );
}

export function Dot({ tone }: { tone: "ok" | "warn" | "bad" | "off" }) {
  return <span className={`dot ${tone}`} />;
}

export function Badge({
  children,
  tone,
  title,
}: {
  children: React.ReactNode;
  tone?: "ok" | "warn" | "bad" | "info" | "muted";
  title?: string;
}) {
  return (
    <span className={`badge ${tone ?? "muted"}`} title={title}>
      {children}
    </span>
  );
}

/** Colour-coded label for an alert type or a wallet label. */
export function Signal({ kind }: { kind: string | null | undefined }) {
  const k = (kind ?? "").toLowerCase();
  const tone = k.includes("whale")
    ? "whale"
    : k.includes("fresh")
      ? "fresh"
      : k.includes("dormant")
        ? "dormant"
        : k.includes("smart")
          ? "smart"
          : "plain";
  const icon = tone === "whale" ? "◆" : tone === "fresh" ? "▲" : tone === "dormant" ? "◐" : "•";
  // The word, never the identifier (the 2026-10-15 visual QA, D4): the
  // type stays on hover for whoever is matching it against a log.
  return (
    <span className={`signal ${tone}`} title={kind ?? undefined}>
      <i aria-hidden="true">{icon}</i>
      {signalWord(kind)}
    </span>
  );
}

export function Table({
  head,
  rows,
  empty = "Nothing recorded yet.",
  onRow,
  dense,
  stickyFirst,
  box,
  align,
  wrap,
  label,
  variant,
}: {
  head: React.ReactNode[];
  rows: React.ReactNode[][];
  empty?: string;
  /** Makes the whole row clickable. §33: important tables are not dead ends. */
  onRow?: (i: number) => void;
  dense?: boolean;
  /** Section 56: keep the first column (the row's identity) in view while
   *  the rest scrolls sideways. Default: on for six columns or more -- only
   *  6 of 126 tables passed it, and the reported wallet tables were not
   *  among them. */
  stickyFirst?: boolean;
  /** Scroll inside a fixed-height box with the header pinned. Default: a
   *  long table (`BOX_ROWS`) that is also wide (8+ columns). A narrow table
   *  cannot scroll sideways, so it has no scrollbar to lose under row fifty
   *  and keeps its natural height. */
  box?: boolean;
  /** Per column: "right" for numbers, so a column of figures lines up. */
  align?: ("left" | "right" | undefined)[];
  /** Per column: true for prose, which wraps at a readable width instead of
   *  running the table several screens wide. */
  wrap?: (boolean | undefined)[];
  /** What a screen reader hears when the scroll box takes focus. */
  label?: string;
  /** "cards": each row a rounded card (DataTable's `variant`, 175.jpg). */
  variant?: "cards";
}) {
  if (!rows.length) return <p className="empty">{empty}</p>;
  const pinFirst = stickyFirst ?? head.length >= 6;
  const boxed = box ?? (rows.length > BOX_ROWS && head.length >= 8);
  const cls = (j: number, cell = false) => [
    pinFirst && j === 0 ? "sticky-col" : "",
    align?.[j] === "right" ? "right" : "",
    cell && wrap?.[j] ? "wrap" : "",
  ].join(" ").trim() || undefined;
  return (
    // The same frame as DataTable: a scroll box that says it scrolls
    // (shadow edges, a visible scrollbar, keyboard focus once it
    // overflows), jumps above it and the "N more columns" cue below.
    <TableFrame boxed={boxed} deps={[rows, head.length]} label={label}>
      <table className={[dense ? "dense" : "", variant === "cards" ? "row-cards" : ""]
                          .join(" ").trim() || undefined}>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i} className={cls(i)}>
                {/* A long header ellipsizes; its full name is the title. */}
                {typeof h === "string" ? <span className="th-label" title={h}>{h}</span> : h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr
              key={i}
              className={onRow ? "clickable" : undefined}
              // A click on a link, a Copy button or a select INSIDE a
              // clickable row belongs to that control. Without this, copying
              // an address from a row also navigated away from the list.
              onClick={onRow ? (e) => {
                if ((e.target as HTMLElement).closest("a,button,input,select,label,summary"))
                  return;
                onRow(i);
              } : undefined}
              // Reachable by keyboard: Enter or Space on the row itself.
              tabIndex={onRow ? 0 : undefined}
              onKeyDown={onRow ? (e) => {
                if (e.target !== e.currentTarget) return;
                if (e.key !== "Enter" && e.key !== " ") return;
                e.preventDefault();
                onRow(i);
              } : undefined}
            >
              {r.map((c, j) => (
                <td key={j} className={cls(j, true)}>{c}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </TableFrame>
  );
}

/** The same two states `Body` draws, for a page that holds its own data.
 *
 *  This was the word "Loading…" pulsing -- the one placeholder here that was
 *  not shaped like what it stood for, and the one animation that ignored
 *  `prefers-reduced-motion` -- and its error was the raw exception text in
 *  the sentence. Now: the shaped skeleton, and the error behind a disclosure
 *  like every other panel's. */
export function Loading({ error, rows = 4, what, cause, onRetry }: {
  error?: string | null;
  rows?: number;
  /** The read, in the reader's words, for the failure's sentence. */
  what?: string;
  cause?: FailureCause;
  onRetry?: () => void;
}) {
  // The 2026-10-14 UX brief: a failure is the structured block -- what
  // failed, why in plain words, what to do -- classified from its cause
  // (a hand-fetched read has only its text, and only our own strings are
  // read from it), with the raw text folded under Technical details.
  if (error)
    return <ReadFailedBlock what={what} error={error} cause={cause} onRetry={onRetry} />;
  return <Skeleton rows={rows} />;
}

/** A placeholder shaped like the rows it stands for. It reserves their
 *  height, so nothing jumps when the data lands. ONE skeleton: the state
 *  block's (`components/StateBlock.tsx`). */
export function Skeleton({ rows = 4, label }: { rows?: number; label?: string }) {
  return <LoadingBlock rows={rows} label={label} />;
}

/** One read a page is showing, as `StaleNote` needs it. A `useLive` result
 *  fits as it is; a page that fetches by hand fills it in itself. */
export interface ShownRead {
  /** What it is, in the reader's words: "the wallet document". */
  what: string;
  state: Freshness;
  /** Milliseconds, as the live store keeps it: the last GOOD read. */
  updatedAt: number | null;
  error?: string | null;
  /** Why it failed (`useLive`'s `cause`), for the plain sentence. */
  cause?: FailureCause;
  reload?: () => void;
}

/**
 * §39: a page whose refresh FAILED says so above the figures it kept.
 *
 * The live store keeps the last good answer when a refresh fails -- STALE,
 * never zeros -- and `Body` goes on rendering it, which is right. But on a
 * page with no `Freshly` strip (the wallet page, an alert, Activity's
 * provider table, Discovery's ledger) nothing said the numbers had stopped
 * moving: a figure from twenty minutes ago looked exactly like one from now.
 *
 * Renders nothing unless at least one read is stale. Names which ones, how
 * old the oldest is, and offers one Retry for all of them -- as the Stale
 * state block (the 2026-10-14 UX brief), the raw errors folded under its
 * Technical details.
 */
export function StaleNote({ reads }: { reads: ShownRead[] }) {
  const stale = reads.filter((r) => r.state === "stale");
  if (!stale.length) return null;
  // A stale read always had a good one before it (no data at all is ERROR,
  // which `Body` draws), so `updatedAt` is there; the block says "its age
  // is not known" rather than a zero if it ever is not.
  const ages = stale.map((r) => r.updatedAt).filter((t): t is number => !!t);
  const oldest = ages.length ? Math.min(...ages) : null;
  const errors = stale.filter((r) => r.error).map((r) => `${r.what}: ${r.error}`);
  const retry = stale.filter((r) => r.reload);
  // One cause only when there is one read to name it for: two reads that
  // failed differently get "failed", not the first one's reason.
  const one = stale.length === 1 ? stale[0] : null;
  return (
    <div className="stale-note">
      <StaleBlock what={stale.map((r) => r.what).join(" and ")} updatedAt={oldest}
                  refresh="failed" error={errors.join("\n") || null}
                  cause={one ? one.cause ?? null : null}
                  onRetry={retry.length ? () => retry.forEach((r) => r.reload?.()) : undefined} />
    </div>
  );
}

/** The body of a panel while it has nothing to show, said precisely. */
export function Body<T>({
  live,
  children,
  empty,
  rows = 4,
  what,
  checked,
  why,
  action,
}: {
  live: {
    data: T | null;
    error: string | null;
    state: Freshness;
    reload?: () => void;
    /** Why it failed (`useLive` passes it), for the plain sentence. */
    cause?: FailureCause;
    /** When the read answered (epoch ms), for the empty block's line. */
    updatedAt?: number | null;
  };
  children: (data: T) => React.ReactNode;
  /** The empty block's conclusion: "No token matches these filters." */
  empty?: string;
  /** Roughly how tall this panel will be, so the placeholder is not a lie. */
  rows?: number;
  /** The read, in the reader's words ("the token list"): "Could not load
   *  the token list", and what a screen reader hears while it loads. */
  what?: string;
  /** What an empty answer looked at, said under the empty sentence. */
  checked?: React.ReactNode;
  /** Why nothing is there, its own line. Without it pages packed the
   *  reason and the next step into `checked` ("CHECKED every scored wallet
   *  against the bar -- open All considered to see...", the adopt review,
   *  2026-10-15), naming a tab by a label it does not have. */
  why?: React.ReactNode;
  /** One next step: a button or a link. */
  action?: React.ReactNode;
}) {
  if (live.data === null)
    return live.error ? (
      // §35: every error gets a retry, and the raw text goes BEHIND a
      // disclosure rather than into the sentence. "Could not load:
      // HTTPError 502 <html>…" is a stack trace shown to somebody who wanted
      // to know whether to wait or to go and fix something. The 2026-10-14
      // UX brief: and the sentence says WHY in plain words, from the read's
      // cause -- a timeout, the server down, a refusal -- never guessed from
      // the text, so our own server's error is never blamed on a provider.
      <ReadFailedBlock what={what ?? "this panel"} error={live.error}
                       cause={live.cause} onRetry={live.reload} />
    ) : (
      // A shaped placeholder rather than the word "Loading". It reserves the
      // height the content will take, so a panel does not jump the page when
      // it arrives, and it reads as "this is coming" instead of as a state.
      <Skeleton rows={rows} label={what ? `Loading ${what}` : undefined} />
    );
  // A 200 THAT SAYS `ok: false` IS A REFUSAL, not an empty result.
  //
  // Every service in `services/` answers a read it could not make with
  // `{"ok": false, "reason": ...}` and an HTTP 200 -- "no durable store",
  // "wallet intelligence is unavailable", "no such user". `Body` saw a
  // successful response with no rows in it, so a store that was DOWN
  // rendered as "no wallet is smart", "nothing recorded yet", "this table
  // is empty": the page inventing a finding out of its own failure to
  // read, which is the oldest rule in this codebase.
  //
  // Shown with the server's own reason and a retry, like any other error.
  const refused = live.data as unknown as
    { ok?: boolean; reason?: string } | null;
  if (refused && refused.ok === false)
    return (
      <ReadFailedBlock what={what ?? "this panel"}
                       refusal={refused.reason ?? "the server refused"}
                       onRetry={live.reload} />
    );
  // The read SUCCEEDED with nothing in it: the empty block says what was
  // checked and when, so an empty list never reads as a failure.
  if (live.state === "empty")
    return <EmptyBlock title={empty ?? "Nothing recorded yet."} checked={checked}
                       why={why} action={action} at={live.updatedAt} />;
  return <>{children(live.data)}</>;
}

// A count that is too small to draw a conclusion from is LABELLED, not hidden.
// Hiding it would leave a reader wondering why a signal vanished; showing it
// bare would let three data points set the tone.
export function Sample({ n, meaningful }: { n: number; meaningful: boolean }) {
  return (
    <span className={meaningful ? "sample" : "sample thin"}>
      {n}
      {meaningful ? "" : " · too few to conclude"}
    </span>
  );
}

export function Confirm({
  label,
  onConfirm,
  warning = "This cannot be undone.",
}: {
  label: string;
  onConfirm: () => void;
  warning?: string;
}) {
  const [armed, setArmed] = useState(false);
  if (!armed)
    return (
      <button className="danger" onClick={(e) => {
        e.stopPropagation();
        setArmed(true);
      }}>
        {label}
      </button>
    );
  return (
    <Armed label={label} warning={warning} onCancel={() => setArmed(false)}
           onConfirm={() => {
             setArmed(false);
             onConfirm();
           }} />
  );
}

/** The armed "Sure?" row. Cancel puts the button back the way the row
 *  arrived (the review, 2026-10-15, L4: it rose in and snapped back):
 *  `useLeave` plays the exit, then disarms. Its own component so the hook's
 *  state goes with it -- every arming starts fresh. Yes acts at once; a
 *  leaving row takes no second press, by mouse or key. */
function Armed({ label, warning, onConfirm, onCancel }: {
  label: string; warning: string; onConfirm: () => void; onCancel: () => void;
}) {
  const { leaving, leave } = useLeave(onCancel);
  return (
    <span className="confirm" data-closing={leaving || undefined}
          onClick={(e) => e.stopPropagation()}>
      <span>Sure? {warning}</span>
      <button className="danger" onClick={() => { if (!leaving) onConfirm(); }}>
        Yes, {label.toLowerCase()}
      </button>
      <button onClick={leave}>Cancel</button>
    </span>
  );
}

/**
 * A button that performs a real operation and reports what happened.
 *
 * §34: no button that only looks functional. This one shows "working…", then
 * the server's own answer -- including a refusal, which is a result and not a
 * silence.
 */
export function Action({
  label,
  path,
  body,
  onDone,
  confirm,
  danger,
  disabledWhy,
}: {
  label: string;
  path: string;
  body: unknown;
  onDone?: () => void;
  confirm?: string;
  /** Why this cannot be pressed. A control that the server would refuse
   *  must not be offered -- `services.md`: a checkbox that cannot fire
   *  must not exist -- and the reason belongs ON it, not in a sentence
   *  somewhere else on the page claiming it still works. */
  disabledWhy?: string;
  danger?: boolean;
}) {
  const [state, setState] = useState<"idle" | "busy" | "ok" | "fail">("idle");
  const [msg, setMsg] = useState<string | null>(null);

  const run = async () => {
    setState("busy");
    setMsg(null);
    try {
      const res = await api.post<{ ok?: boolean; reason?: string }>(path, body);
      if (res?.ok === false) {
        setState("fail");
        setMsg(res.reason ?? "refused");
        toast.err(`${label}: ${res.reason ?? "refused"}`);
      } else {
        setState("ok");
        // Said in the shared region too: `onDone` often reloads the list
        // and the row this "done" sits on leaves with it.
        toast.ok(`${label}: done`);
        onDone?.();
        window.setTimeout(() => setState("idle"), 2500);
      }
    } catch (e) {
      setState("fail");
      const why = e instanceof ApiError ? e.message : String(e);
      setMsg(why);
      toast.err(`${label}: ${why}`);
    }
  };

  if (state === "busy")
    return <span className="action busy">{label.toLowerCase()}…</span>;
  if (state === "ok") return <span className="action done">done</span>;
  if (state === "fail")
    return (
      <span className="action failed" title={msg ?? ""}>
        failed — {msg?.slice(0, 48)}{" "}
        <button className="ghost tiny" onClick={() => setState("idle")}>
          retry
        </button>
      </span>
    );
  if (confirm)
    return <Confirm label={label} onConfirm={run} warning={confirm} />;
  return (
    <button className={danger ? "danger" : ""}
            disabled={!!disabledWhy} title={disabledWhy}
            onClick={(e) => {
      e.stopPropagation();
      run();
    }}>
      {label}
    </button>
  );
}

export function Tabs<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: readonly (T | [T, string])[];
}) {
  const fade = useScrollFade<HTMLDivElement>();
  // The lit tab glides and the content it switches fades in (the
  // 2026-10-14 UX brief's motion pass) -- no page had to be edited.
  const swap = useSwap<HTMLDivElement>(value);
  const ref = useCallback((el: HTMLDivElement | null) => {
    fade(el);
    swap(el);
  }, [fade, swap]);
  return (
    <div className="tabs" ref={ref}>
      {options.map((o) => {
        const [v, label] = Array.isArray(o) ? o : [o, o];
        return (
          <button
            key={v}
            className={v === value ? "active" : ""}
            onClick={() => onChange(v)}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}

export function Field({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="field">
      <span className="field-label">{label}</span>
      <span className="field-value">{value}</span>
    </div>
  );
}

/** What a chain cannot look for, said rather than left as an absence. */
export function Missing({ signals }: { signals: string[] | undefined }) {
  if (!signals?.length) return <span className="ok small">all signals</span>;
  return (
    <Badge
      tone="warn"
      title="This chain has no free source for these, so the bot does not look for them. It is not that it looked and found nothing."
    >
      no {signals.join(", ")}
    </Badge>
  );
}

// ---------------------------------------------------------------- §18 ----
//
// ONE vocabulary for "we do not have this", and one place that decides how
// each word looks.
//
// The rule it enforces is the oldest one in this codebase: a blank cell, a
// dash and a zero are three different claims, and only one of them is ever
// true of an unread number. Pages were each choosing their own wording --
// "none", "n/a", "not judged", "—", "0" -- so an operator could not learn
// what any of them meant, and two pages describing one fact differently is
// how "dismissed" came to cover four unrelated states.
//
// Nothing here is decorative. Every word answers a different question:
//
//   LIVE               read just now, and it worked
//   STALE              the last read failed; this is older than it looks
//   UNKNOWN            we have no value and no reason to offer
//   NOT MEASURED       nothing has ever collected this. NOT zero.
//   UNAVAILABLE        a provider could not answer, this time
//   UNSUPPORTED        this chain or provider cannot ever answer it
//   INSUFFICIENT DATA  some data exists; not enough for the number to mean
//                      anything
//   RATE LIMITED       refused for asking too often. No conclusion drawn.
//   NO ROUTE           no trading route could be established
//   NOT APPLICABLE     the question does not apply to this row at all. NOT a
//                      failure to measure -- the native coin has no cost
//                      basis because it is what trades are PAID WITH.

export type State =
  | "live"
  | "stale"
  | "unknown"
  | "not_measured"
  | "unavailable"
  | "unsupported"
  | "insufficient"
  | "rate_limited"
  | "no_route"
  | "not_applicable";

export const STATE_WORD: Record<State, string> = {
  live: "LIVE",
  stale: "STALE",
  unknown: "UNKNOWN",
  not_measured: "NOT MEASURED",
  unavailable: "UNAVAILABLE",
  unsupported: "UNSUPPORTED",
  insufficient: "INSUFFICIENT DATA",
  rate_limited: "RATE LIMITED",
  no_route: "NO ROUTE",
  not_applicable: "NOT APPLICABLE",
};

export const STATE_WHY: Record<State, string> = {
  live: "Read successfully just now.",
  stale: "The last refresh failed. What is shown is older than it looks.",
  unknown: "No value, and no reason recorded for why not.",
  not_measured: "Nothing has ever collected this. It is not zero.",
  unavailable: "A provider could not answer this time. Worth asking again.",
  unsupported: "This chain or provider cannot supply it, and never will. A limit, not a fault.",
  insufficient: "Some data exists, but not enough for the number to mean anything.",
  rate_limited: "A provider refused us for asking too often. Nothing was concluded.",
  no_route: "No trading route could be established.",
  not_applicable: "This does not apply to this row. Nothing failed, and there is nothing to collect.",
};

const STATE_TONE: Record<State, "ok" | "warn" | "bad" | "info" | "muted"> = {
  not_applicable: "muted",
  live: "ok",
  stale: "warn",
  unknown: "muted",
  not_measured: "muted",
  unavailable: "warn",
  // Deliberately NOT a warning. An unsupported chain is not a fault waiting
  // to be fixed, and colouring it like one sends an operator chasing it.
  unsupported: "muted",
  insufficient: "muted",
  rate_limited: "warn",
  no_route: "bad",
};

/** One of the nine words, with its explanation on hover. */
export function DataState({ state, note }: { state: State; note?: string }) {
  return (
    <Badge tone={STATE_TONE[state]} title={note ?? STATE_WHY[state]}>
      {STATE_WORD[state]}
    </Badge>
  );
}

/**
 * A number, or the reason there isn't one — never a zero standing in for a
 * missing reading.
 *
 * `value` null and no `missing` given is UNKNOWN rather than a bare dash,
 * because a dash on its own is exactly the ambiguity this file is here to
 * remove. Pass `missing` whenever the reason is known.
 */
export function Metric({
  value,
  missing = "unknown",
  format = (v: number) => num(v),
  suffix,
}: {
  value: number | null | undefined;
  missing?: State;
  format?: (v: number) => string;
  suffix?: string;
}) {
  if (value == null) return <DataState state={missing} />;
  return (
    <span>
      {format(value)}
      {suffix}
    </span>
  );
}

/**
 * A score with its sample size, refusing to look confident on thin evidence.
 *
 * §27: an insufficient sample must never render as a bad score. A wallet with
 * three trades and a wallet with a two-year losing record are different
 * findings, and a bare number cannot tell them apart.
 */
export function Score({
  value,
  sample,
  min = 5,
}: {
  value: number | null | undefined;
  sample?: number | null;
  min?: number;
}) {
  if (value == null) return <DataState state="not_measured" />;
  const thin = sample != null && sample < min;
  return (
    <span className={`score ${thin ? "thin" : ""}`}
          title={thin
            ? `Computed from ${sample} samples, under the ${min} this needs to mean much.`
            : undefined}>
      {Math.round(value)}
      {thin && <i className="muted"> · thin</i>}
    </span>
  );
}
