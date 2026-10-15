// The one frame every table in the dashboard is drawn in.
//
// Reported on the wallet tables: columns clipped at the right edge and a
// sideways scrollbar nobody could find -- it sat under the last row of a
// long table, and the only cue was a fade that also faded the last column.
// `DataTable` had grown jump buttons, a column count and a box for exactly
// this; the shared `ui.Table` (126 call sites, among them Discovery's
// thirteen columns, Scan History and twenty-two tables on the wallet page)
// had none of it. Both now render through this, so every table gets:
//
//   * a scroll box that says it scrolls: shadow edges on the side that has
//     more (`data-fade`, written by `useScrollFade`), a visible thin
//     scrollbar, and keyboard scrolling once it actually overflows;
//   * a tools row above it whenever columns are off screen -- chevron jumps
//     and "N more columns" -- plus the page's own tools (the Columns
//     chooser);
//   * the foot cue, "scroll for N more columns", which scrolls there.
//
// Only react, motion and icons are imported: `lib/ui.tsx` renders this, so
// importing anything from it here would be a cycle. Nothing here reveals or
// animates a row (the motion rules in `lib/motion.ts`).

import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { scrollBehavior, useScrollFade } from "../lib/motion";

/** Rows past which a table scrolls inside its own box (see `boxed`). */
export const BOX_ROWS = 12;

export interface Offscreen {
  /** Columns past the left edge (pinned ones never count) and the right. */
  left: number;
  right: number;
  /** A boxed table has more above / below. */
  up: boolean;
  down: boolean;
  /** The wrap overflows at all, either way: it is then a keyboard stop. */
  scrolls: boolean;
}

/**
 * How many columns sit off either edge of a scrolling table, measured from
 * the header cells against the wrap (sticky ones excluded: they never
 * leave). Re-measured on scroll, on resize of the wrap or the table, and
 * whenever the rows or columns change -- one rAF per burst.
 */
export function useOffscreen(deps: unknown[]) {
  const wrap = useRef<HTMLDivElement | null>(null);
  const [off, setOff] = useState<Offscreen>(
    { left: 0, right: 0, up: false, down: false, scrolls: false });
  const frame = useRef(0);
  const later = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const measure = useCallback(() => {
    cancelAnimationFrame(frame.current);
    clearTimeout(later.current);
    // rAF batches a burst of scroll events -- but a page that is not being
    // drawn (a background tab, a hidden pane) gets no frames at all, and
    // the jump buttons then never appeared. The timeout is the fallback;
    // running twice is harmless (the state write is guarded).
    const run = () => {
      const el = wrap.current;
      if (!el) return;
      // Vertical too: a boxed table scrolls inside itself (`box`), and the
      // up/down jump buttons need to know which way there is more.
      const up = el.scrollTop > 1;
      const down = el.scrollTop + el.clientHeight < el.scrollHeight - 1;
      const wide = el.scrollWidth - el.clientWidth > 1;
      const scrolls = wide || el.scrollHeight - el.clientHeight > 1;
      const same = (o: Offscreen, n: Offscreen) => o.left === n.left && o.right === n.right
        && o.up === n.up && o.down === n.down && o.scrolls === n.scrolls;
      if (!wide) {
        const next = { left: 0, right: 0, up, down, scrolls };
        setOff((o) => (same(o, next) ? o : next));
        return;
      }
      const box = el.getBoundingClientRect();
      const ths = Array.from(el.querySelectorAll<HTMLElement>("thead th"));
      const pinned = ths.filter((th) => th.classList.contains("sticky-col")
                                        || th.classList.contains("sticky-pick"));
      const edge = pinned.reduce((m, th) => Math.max(m, th.getBoundingClientRect().right),
                                 box.left);
      // A column BEFORE the first pinned one (Recent changes' When, left of
      // its sticky Wallet) scrolls off the box's own edge, never under the
      // pin: measured against the pin it read "← 1 column back" on a table
      // at its first column (the wallet-pages QA, L12).
      const firstPin = pinned.length ? ths.indexOf(pinned[0]) : -1;
      let left = 0, right = 0;
      ths.forEach((th, i) => {
        if (pinned.includes(th)) return;
        const r = th.getBoundingClientRect();
        // A column left out on this width (`.col-wide` on a phone) has no
        // box: it is not off either edge, it is not drawn ("2 columns
        // back" on a table scrolled to its start).
        if (r.width === 0) return;
        if (r.right > box.right + 1) right += 1;
        else if (r.left < (i < firstPin ? box.left : edge) - 1) left += 1;
      });
      const next = { left, right, up, down, scrolls };
      setOff((o) => (same(o, next) ? o : next));
    };
    frame.current = requestAnimationFrame(run);
    later.current = setTimeout(run, 160);
  }, []);
  const fade = useScrollFade<HTMLDivElement>();
  const cleanup = useRef<(() => void) | null>(null);
  const ref = useCallback((el: HTMLDivElement | null) => {
    fade(el);
    cleanup.current?.();
    cleanup.current = null;
    wrap.current = el;
    if (!el) return;
    el.addEventListener("scroll", measure, { passive: true });
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    measure();
    cleanup.current = () => {
      el.removeEventListener("scroll", measure);
      ro?.disconnect();
      cancelAnimationFrame(frame.current);
      clearTimeout(later.current);
    };
  }, [fade, measure]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(measure, deps);
  const scroll = (dir: 1 | -1) =>
    // `scrollBehavior()`: a jump under reduced motion, never a hard-coded
    // smooth scroll (the section 44 guard).
    wrap.current?.scrollBy({ left: dir * wrap.current.clientWidth * 0.75,
                             behavior: scrollBehavior() });
  const edge = (to: "top" | "bottom") => {
    const el = wrap.current;
    if (el) el.scrollTo({ top: to === "top" ? 0 : el.scrollHeight,
                          behavior: scrollBehavior() });
  };
  return { ref, off, scroll, edge };
}

const cols = (n: number) => `${n} column${n === 1 ? "" : "s"}`;

/**
 * `.table-frame > .table-tools? > .table-scroll > .table-wrap > table`,
 * then `.table-foot`. The table itself is the caller's `children`.
 */
export function TableFrame({
  boxed,
  deps,
  label,
  tools,
  foot,
  children,
}: {
  /** Scroll inside a fixed-height box, both ways, header pinned. */
  boxed: boolean;
  /** What changes the table's size: rows, column count. */
  deps: unknown[];
  /** What a screen reader hears when the scroll box takes focus. */
  label?: string;
  /** The page's own tools, at the right of the tools row (Columns). */
  tools?: React.ReactNode;
  /** Notes and the pager, after the scroll cues. */
  foot?: React.ReactNode;
  children: React.ReactNode;
}) {
  const over = useOffscreen(deps);
  const o = over.off;
  const sideways = o.left > 0 || o.right > 0;
  const vertical = boxed && (o.up || o.down);
  // THE TOOLS ROW SHOWS WHENEVER COLUMNS ARE OFF SCREEN, not only on a
  // boxed table: a twelve-row table that scrolls sideways needs the jumps
  // as much as a fifty-row one. And ALWAYS on a boxed table or one with
  // its own tools (Columns): the owner (2026-10-14) asked for the scroll
  // controls to be visible even when everything fits -- each arrow is
  // then disabled, saying it is at that edge.
  const showNav = sideways || vertical || boxed || !!tools;
  return (
    <div className="table-frame">
      {(showNav || tools) && (
        <div className="table-tools">
          {showNav && (
            // JUMPS, for a mouse with no sideways wheel and a box whose
            // scrollbars are easy to miss. Each is disabled when there is
            // nothing that way.
            <span className="table-nav" role="group" aria-label="Move around the table">
              <button type="button" className="ghost tiny icon-only" disabled={!o.left}
                      aria-label="Scroll left"
                      title={o.left ? `${cols(o.left)} to the left` : "At the left edge"}
                      onClick={() => over.scroll(-1)}>
                <Icon name="chevronLeft" size={14} />
              </button>
              <button type="button" className="ghost tiny icon-only" disabled={!o.right}
                      aria-label="Scroll right"
                      title={o.right ? `${o.right} more ${o.right === 1 ? "column" : "columns"} to the right` : "At the right edge"}
                      onClick={() => over.scroll(1)}>
                <Icon name="chevronRight" size={14} />
              </button>
              {boxed && (
                <>
                  <button type="button" className="ghost tiny icon-only" disabled={!o.up}
                          aria-label="Jump to the top" title="First row"
                          onClick={() => over.edge("top")}>
                    <Icon name="chevronUp" size={14} />
                  </button>
                  <button type="button" className="ghost tiny icon-only" disabled={!o.down}
                          aria-label="Jump to the bottom" title="Last row"
                          onClick={() => over.edge("bottom")}>
                    <Icon name="chevronDown" size={14} />
                  </button>
                </>
              )}
              {o.right > 0 && (
                <span className="table-more">{o.right} more {o.right === 1 ? "column" : "columns"} →</span>
              )}
            </span>
          )}
          {tools && <span className="table-own-tools">{tools}</span>}
        </div>
      )}
      <div className="table-scroll">
        {/* A focus stop ONLY when it overflows: then arrow keys and
            Shift+wheel move it. A table that fits is not a control. */}
        <div className={boxed ? "table-wrap box" : "table-wrap"} ref={over.ref}
             tabIndex={o.scrolls ? 0 : undefined}
             role={o.scrolls ? "region" : undefined}
             aria-label={o.scrolls ? (label ?? "Table; scrolls to show every column") : undefined}>
          {children}
        </div>
      </div>
      <div className="table-foot">
        {/* THE SCROLL CUE, said in words and pressable: the shadow on the
            right edge shows there is more, this says how much and goes
            there. Absent when the table fits. */}
        {over.off.left > 0 && (
          <button type="button" className="ghost tiny scroll-cue"
                  onClick={() => over.scroll(-1)}>
            ← {cols(over.off.left)} back
          </button>
        )}
        {over.off.right > 0 && (
          <button type="button" className="ghost tiny scroll-cue more"
                  onClick={() => over.scroll(1)}>
            scroll for {over.off.right} more column{over.off.right === 1 ? "" : "s"} →
          </button>
        )}
        {foot}
      </div>
    </div>
  );
}
