// An interactive table: sortable, paginated, hoverable, clickable.
//
// §28. The rule it exists to enforce is the one every table here already
// followed by hand and would eventually stop following: **a missing value is a
// dash, never a zero, and it sorts as absent rather than as the bottom.** A
// column of zeros reads as a finding; a column where unrated wallets sank to
// the bottom reads as a ranking of the wallets we happen to know most about.
//
// Sorting is client-side and says so. It orders THE PAGE, not the database --
// which is honest for a page of 50 and would be a lie for a page of 50 out of
// 5,000, so the header says which one you are looking at and the server-side
// `order_by` is what the filter bar drives.
//
// SECTION 56, WIDE TABLES. Top Traders has twenty-five columns, and on a
// laptop the wallet scrolled out of view by the fourth: a row of numbers
// nobody could attribute. So a column can be `sticky` (the identity stays
// put while the rest scrolls), a long header can carry a short `abbr` with
// its full name and meaning on a keyboard-focusable hint, the wrap says
// which edge has more (`useScrollFade`) and the foot says how many columns
// are off screen with a button that scrolls to them, and `tableId` gives
// any table the column chooser without the page wiring one.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { scrollBehavior, useScrollFade } from "../lib/motion";
import { Tip } from "../lib/ui";

export interface Column<T> {
  key: string;
  label: React.ReactNode;
  /** What to render. Defaults to the raw value. */
  cell?: (row: T, i: number) => React.ReactNode;
  /** What to sort on. Return null/undefined for "absent". */
  sort?: (row: T) => number | string | null | undefined;
  align?: "left" | "right";
  /** What this column actually means: a focusable hint on the header. */
  hint?: string;
  /** A short header ("FWD HIT +24H") for a long label; the label and hint
   *  go in the header's tooltip. */
  abbr?: string;
  /** Keep this column in view while the table scrolls sideways. The first
   *  sticky column is pinned to the left edge: the row's identity. */
  sticky?: boolean;
  width?: number;
  /**
   * The backend `order_by` key this column maps to, when the DATABASE can
   * order by it. Given one, the header stops sorting the fetched page and
   * asks the server to order the whole set instead.
   */
  orderKey?: string;
  /**
   * Hidden by default, listed in the COLUMNS chooser (needs `tableId`). For
   * the detail a wide table keeps reachable without drawing it on every row
   * (the 2026-10-11 Good wallets spec: twelve columns first, the rest one
   * tick away instead of a sideways scroll nobody finds).
   */
  secondary?: boolean;
}

/** The chooser's baseline: every column but a `secondary` one. Module
 *  level, so the choice hook's memo does not change every render. */
const shownByDefault = (c: { secondary?: boolean }) => !c.secondary;

/**
 * Ordering done by the database rather than by this component.
 *
 * The page owns the state (it lives in the URL and is sent with the request);
 * the table only renders the arrow and calls `set`. `keys` is the list the
 * endpoint served — a column whose `orderKey` is not in it falls back to
 * sorting the page, and says so, because an arrow that claims to order ten
 * thousand rows while ordering fifty is worse than no arrow.
 */
export interface ServerSort {
  by: string;
  dir: "asc" | "desc";
  keys: string[];
  set: (by: string, dir: "asc" | "desc") => void;
}

/**
 * How many columns sit off either edge of a scrolling table, measured from
 * the header cells against the wrap (sticky ones excluded: they never
 * leave). Re-measured on scroll, on resize of the wrap or the table, and
 * whenever the rows or columns change -- one rAF per burst.
 */
function useOffscreen(deps: unknown[]) {
  const wrap = useRef<HTMLDivElement | null>(null);
  const [off, setOff] = useState({ left: 0, right: 0, up: false, down: false });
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
      if (el.scrollWidth - el.clientWidth <= 1) {
        setOff((o) => (o.left || o.right || o.up !== up || o.down !== down
          ? { left: 0, right: 0, up, down } : o));
        return;
      }
      const box = el.getBoundingClientRect();
      const ths = Array.from(el.querySelectorAll<HTMLElement>("thead th"));
      const pinned = ths.filter((th) => th.classList.contains("sticky-col")
                                        || th.classList.contains("sticky-pick"));
      const edge = pinned.reduce((m, th) => Math.max(m, th.getBoundingClientRect().right),
                                 box.left);
      let left = 0, right = 0;
      for (const th of ths) {
        if (pinned.includes(th)) continue;
        const r = th.getBoundingClientRect();
        if (r.right > box.right + 1) right += 1;
        else if (r.left < edge - 1) left += 1;
      }
      setOff((o) => (o.left === left && o.right === right && o.up === up
        && o.down === down ? o : { left, right, up, down }));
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

/** Rows past which a table scrolls inside its own box (see `box`). */
export const BOX_ROWS = 12;

export function DataTable<T>({
  rows,
  columns: given,
  onRow,
  empty = "Nothing recorded yet.",
  pageSize = 0,
  dense,
  initialSort,
  selectable,
  selected,
  onSelect,
  rowKey,
  note,
  serverSort,
  tableId,
  box,
}: {
  rows: T[];
  columns: Column<T>[];
  onRow?: (row: T, i: number) => void;
  empty?: string;
  /** 0 disables pagination. */
  pageSize?: number;
  dense?: boolean;
  initialSort?: { key: string; dir: "asc" | "desc" };
  selectable?: boolean;
  selected?: Set<string>;
  onSelect?: (key: string, on: boolean) => void;
  rowKey?: (row: T) => string;
  note?: string;
  serverSort?: ServerSort;
  /**
   * Give the table its own COLUMNS control, remembered per browser under
   * this id. Sticky columns and the row's actions can never be hidden: a
   * row nobody can identify or act on is not a shorter table, it is a
   * broken one. A page that already runs `useColumnChoice` leaves it unset.
   */
  tableId?: string;
  /**
   * Scroll INSIDE the table's own box, both ways: a fixed height with the
   * header row pinned to the top and the identity column to the left, and
   * jump buttons above it. Default: on for any table longer than
   * `BOX_ROWS`, because the sideways scrollbar of a fifty-row table sat
   * under row fifty -- "I still can't see what's in the right" (Top
   * Traders, reported with a screenshot).
   */
  box?: boolean;
}) {
  const [sort, setSort] = useState<{ key: string; dir: "asc" | "desc" } | null>(
    initialSort ?? null,
  );
  const [page, setPage] = useState(0);
  // Always called (a hook), used only when the table has an id.
  const choice = useColumnChoice<Column<T>>(
    tableId ?? "", given, shownByDefault,
    (c) => !!c.sticky || c.key === "actions",
  );
  const columns = tableId ? choice.visible : given;
  const stickyKey = columns.find((c) => c.sticky)?.key;
  const over = useOffscreen([rows, columns.length]);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    if (!col?.sort) return rows;
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const x = col.sort!(a);
      const y = col.sort!(b);
      // Absent always sinks, whichever way the column is sorted. "We do not
      // know" is not a small number and must not win a descending sort.
      if (x === null || x === undefined) return y === null || y === undefined ? 0 : 1;
      if (y === null || y === undefined) return -1;
      if (typeof x === "string" || typeof y === "string")
        return String(x).localeCompare(String(y)) * dir;
      return (Number(x) - Number(y)) * dir;
    });
  }, [rows, sort, columns]);

  const pages = pageSize ? Math.ceil(sorted.length / pageSize) : 1;
  const clamped = Math.min(page, Math.max(0, pages - 1));
  const view = pageSize
    ? sorted.slice(clamped * pageSize, (clamped + 1) * pageSize)
    : sorted;

  if (!rows.length) return <p className="empty">{empty}</p>;

  const pinned = (c: Column<T>) => (c.key === stickyKey ? "sticky-col" : "");
  const boxed = box ?? view.length > BOX_ROWS;
  const o = over.off;
  const canMove = o.left > 0 || o.right > 0 || o.up || o.down;
  return (
    <>
      {(tableId || (boxed && canMove)) && (
        <div className="table-tools">
          {boxed && canMove && (
            // JUMPS, for a mouse with no sideways wheel and a box whose
            // scrollbars are easy to miss. Each is disabled when there is
            // nothing that way.
            <span className="table-nav" role="group" aria-label="Move around the table">
              <button type="button" className="ghost tiny" disabled={!o.left}
                      aria-label="Scroll left" title={o.left ? `${o.left} column${o.left === 1 ? "" : "s"} to the left` : "At the left edge"}
                      onClick={() => over.scroll(-1)}>◀</button>
              <button type="button" className="ghost tiny" disabled={!o.right}
                      aria-label="Scroll right" title={o.right ? `${o.right} more column${o.right === 1 ? "" : "s"} to the right` : "At the right edge"}
                      onClick={() => over.scroll(1)}>▶</button>
              <button type="button" className="ghost tiny" disabled={!o.up}
                      aria-label="Jump to the top" title="First row"
                      onClick={() => over.edge("top")}>▲</button>
              <button type="button" className="ghost tiny" disabled={!o.down}
                      aria-label="Jump to the bottom" title="Last row"
                      onClick={() => over.edge("bottom")}>▼</button>
              {o.right > 0 && (
                <span className="muted small">{o.right} more column{o.right === 1 ? "" : "s"} →</span>
              )}
            </span>
          )}
          {tableId && <ColumnChooser choice={choice} />}
        </div>
      )}
      <div className={boxed ? "table-wrap box" : "table-wrap"} ref={over.ref}>
        <table className={[dense ? "dense" : "", "sortable",
                           selectable && stickyKey ? "has-pick" : ""].join(" ")}>
          <thead>
            <tr>
              {selectable && <th className={stickyKey ? "pick sticky-pick" : "pick"} />}
              {columns.map((c) => {
                // A column the database can order by is driven by the query,
                // whatever local sort the page also knows how to do.
                const onServer =
                  !!c.orderKey && !!serverSort?.keys?.includes(c.orderKey);
                const active = onServer
                  ? serverSort!.by === c.orderKey
                  : sort?.key === c.key;
                const dir = onServer ? serverSort!.dir : sort?.dir;
                const clickable = onServer || !!c.sort;
                // A SORT THAT ONLY TOUCHES THIS PAGE SAYS SO BEFORE IT
                // IS PRESSED. The two kinds looked identical until
                // clicked, and the difference matters: ordering the
                // whole table by Smart $ shows the best wallets in the
                // store, while ordering by Txs shows the best of the
                // hundred rows already fetched -- which on page 1 of
                // 3,654 is a different answer to the same question.
                const pageOnly = clickable && !onServer;
                // The full name and meaning on a focusable hint (the dotted
                // underline says one is there); the native title keeps only
                // what the sort does, so hovering never shows the hint twice.
                const named = typeof c.label === "string" && c.label ? c.label : c.key;
                const explained = !!(c.hint || (c.abbr && c.abbr !== c.label));
                const head = explained ? (
                  <Tip label={`${named}${c.hint ? `: ${c.hint}` : ""}`}
                       tip={<><span className="hc-line"><b>{named}</b></span>
                         {c.hint && <span className="hc-line">{c.hint}</span>}</>}>
                    <span className="th-hint">{c.abbr ?? c.label}</span>
                  </Tip>
                ) : c.label;
                return (
                  <th
                    key={c.key}
                    title={[
                      explained ? null : c.hint,
                      pageOnly
                        ? "Sorts the rows on this page only — the database "
                          + "cannot order by this column."
                        : onServer
                          ? "Orders the whole list in the database."
                          : null,
                    ].filter(Boolean).join(" ") || undefined}
                    style={c.width ? { width: c.width } : undefined}
                    className={[
                      c.align === "right" ? "right" : "",
                      clickable ? "sortable-th" : "",
                      onServer ? "server-sorted" : "",
                      pageOnly ? "page-sorted" : "",
                      active ? `sorted ${dir}` : "",
                      pinned(c),
                    ].join(" ")}
                    onClick={
                      onServer
                        ? () =>
                            serverSort!.set(
                              c.orderKey!,
                              // Biggest first on a new column: that is what
                              // every one of these lists is read for. A second
                              // click on the same column turns it round.
                              active && serverSort!.dir === "desc" ? "asc" : "desc",
                            )
                        : c.sort
                          ? () =>
                              setSort((s) =>
                                s?.key === c.key
                                  ? { key: c.key, dir: s.dir === "asc" ? "desc" : "asc" }
                                  : { key: c.key, dir: "desc" },
                              )
                          : undefined
                    }
                  >
                    {head}
                    {clickable && (
                      <i className="sort-mark">
                        {active ? (dir === "asc" ? "▲" : "▼") : "⇅"}
                      </i>
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {view.map((r, i) => {
              const key = rowKey?.(r) ?? String(i);
              return (
                <tr
                  key={key}
                  className={onRow ? "clickable" : ""}
                  // A click on a link, button or checkbox INSIDE the row
                  // belongs to that control -- the same guard ui.Table has.
                  // Without it, following a token link in a clickable row
                  // also fired the row and opened a quick view over it.
                  onClick={onRow ? (e) => {
                    if ((e.target as HTMLElement).closest("a,button,input,select,label,summary"))
                      return;
                    onRow(r, i);
                  } : undefined}
                >
                  {selectable && (
                    <td className={stickyKey ? "pick sticky-pick" : "pick"}
                        onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={selected?.has(key) ?? false}
                        onChange={(e) => onSelect?.(key, e.target.checked)}
                      />
                    </td>
                  )}
                  {columns.map((c) => (
                    <td key={c.key}
                        className={[c.align === "right" ? "right" : "", pinned(c)].join(" ").trim()
                          || undefined}>
                      {c.cell ? c.cell(r, i) : String((r as never)[c.key] ?? "—")}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="table-foot">
        {/* THE SCROLL CUE, said in words and pressable: the fade on the
            right edge shows there is more, this says how much and goes
            there. Absent when the table fits. */}
        {over.off.left > 0 && (
          <button type="button" className="ghost tiny scroll-cue"
                  onClick={() => over.scroll(-1)}>
            ← {over.off.left} column{over.off.left === 1 ? "" : "s"} back
          </button>
        )}
        {over.off.right > 0 && (
          <button type="button" className="ghost tiny scroll-cue more"
                  onClick={() => over.scroll(1)}>
            scroll for {over.off.right} more column{over.off.right === 1 ? "" : "s"} →
          </button>
        )}
        {note && <span className="note">{note}</span>}
        {/*
          Two different claims, and printing the wrong one is the bug this
          whole feature exists to fix. The server note may only appear when
          the ordering really did come back from the database.
        */}
        {serverSort?.keys?.length ? (
          <span className="note">
            ordered by the database — every matching row, not just this page
          </span>
        ) : null}
        {sort && (
          <span className="note">
            sorted on this page only — the filter bar orders the whole set
          </span>
        )}
        {pages > 1 && (
          <span className="pager">
            <button disabled={clamped === 0} onClick={() => setPage(clamped - 1)}>
              ←
            </button>
            <span>
              {clamped + 1} / {pages}
            </span>
            <button
              disabled={clamped >= pages - 1}
              onClick={() => setPage(clamped + 1)}
            >
              →
            </button>
          </span>
        )}
      </div>
    </>
  );
}

/**
 * A number with its reasoning one hover away.
 *
 * §28: an operator must not have to open a wallet to find out what an 84
 * means. The panel is plain CSS on :hover rather than a portal — it has to
 * survive inside a table cell, and a mounted popover per row on a 200-row page
 * is 200 listeners for a thing nobody hovered.
 */
export function ScoreChip({
  value,
  band,
  lines,
  cautions,
  suffix,
  good = 70,
  poor = 40,
  absent = "not enough evidence to judge",
}: {
  value: number | null | undefined;
  band?: string | null;
  lines?: string[];
  cautions?: string[];
  suffix?: string;
  good?: number;
  poor?: number;
  absent?: string;
}) {
  if (value === null || value === undefined)
    return (
      <span className="muted" title={absent}>
        —
      </span>
    );
  const tone = value >= good ? "ok" : value <= poor ? "warn" : "";
  return (
    <span className="chip-hover">
      <b className={tone}>
        {value.toFixed(0)}
        {suffix}
      </b>
      {band && <em className="band"> {band.toLowerCase()}</em>}
      {(lines?.length || cautions?.length) && (
        <span className="hover-card">
          {lines?.map((l, i) => (
            <span key={i} className="hc-line">
              + {l}
            </span>
          ))}
          {cautions?.map((l, i) => (
            <span key={`c${i}`} className="hc-line caution">
              ! {l}
            </span>
          ))}
        </span>
      )}
    </span>
  );
}
