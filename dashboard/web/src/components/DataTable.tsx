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
// any table the column chooser without the page wiring one. The scroll box,
// its shadow edges, the jump buttons and the foot cue are `TableFrame`'s,
// shared with `ui.Table`, so the two kinds of table can no longer drift.

import { Fragment, useMemo, useState } from "react";
import { ColumnChooser, useColumnChoice } from "../lib/columns";
import { Tip } from "../lib/ui";
import { BOX_ROWS, TableFrame } from "./TableFrame";

export { BOX_ROWS };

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
  /** Prose ("why it surfaced"): the cell wraps at a readable width instead
   *  of running the table several screens wide on one line. */
  wrap?: boolean;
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
  /**
   * Drawn only where the page has room (`.col-wide`, hidden on a phone-width
   * page): supporting detail that would otherwise push the columns a person
   * DECIDES on off a 375px screen (the wallet-pages QA, M8: All wallets
   * showed Wallet, Found as and a cut verdict; the figures were four
   * columns away). The row's identity and actions never take it.
   */
  wide?: boolean;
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
  section,
  variant,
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
  /**
   * ONE list divided into sections (Good wallets by how each wallet was
   * found, the 2026-10-14 report): a full-width header row opens each
   * section, in the order the sections first appear in `rows` (the
   * server's). A column sort orders the rows INSIDE each section; it never
   * interleaves them.
   */
  section?: (row: T) => { key: string; label: React.ReactNode } | null;
  /**
   * "cards": each row is a rounded card with room between them (175.jpg,
   * the redesign brief's model for decision lists like Good wallets). The
   * columns, sort, sections and pinned identity are unchanged.
   */
  variant?: "cards";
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

  // Sections keep the server's order between them, whatever the sort did
  // inside each (a stable sort on each row's section's first appearance).
  const ordered = useMemo(() => {
    if (!section) return sorted;
    const first = new Map<string, number>();
    rows.forEach((r) => {
      const k = section(r)?.key ?? "";
      if (!first.has(k)) first.set(k, first.size);
    });
    return [...sorted].sort((a, b) =>
      (first.get(section(a)?.key ?? "") ?? 0) - (first.get(section(b)?.key ?? "") ?? 0));
  }, [sorted, rows, section]);

  const pages = pageSize ? Math.ceil(ordered.length / pageSize) : 1;
  const clamped = Math.min(page, Math.max(0, pages - 1));
  const view = pageSize
    ? ordered.slice(clamped * pageSize, (clamped + 1) * pageSize)
    : ordered;

  if (!rows.length) return <p className="empty">{empty}</p>;

  const pinned = (c: Column<T>) => (c.key === stickyKey ? "sticky-col" : "");
  const wideOnly = (c: Column<T>) => (c.wide && c.key !== stickyKey && c.key !== "actions"
    ? "col-wide" : "");
  const boxed = box ?? view.length > BOX_ROWS;
  const foot = (
    <>
      {note && <span className="note">{note}</span>}
      {/*
        Two different claims, and printing the wrong one is the bug this
        whole feature exists to fix. The server note may only appear when
        the ordering really did come back from the database.
      */}
      {serverSort?.keys?.length ? (
        // Said in the reader's words, not the backend's (the wallet-pages
        // QA, M9: "ordered by the database").
        <span className="note">
          sorted over every matching row, not just this page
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
    </>
  );
  return (
    // The scroll box, the jumps, the shadow edges and the foot cue are the
    // frame's -- the same ones `ui.Table` draws.
    <TableFrame boxed={boxed} deps={[rows, columns.length]} foot={foot}
                tools={tableId ? <ColumnChooser choice={choice} /> : undefined}>
        <table className={[dense ? "dense" : "", "sortable",
                           selectable && stickyKey ? "has-pick" : "",
                           variant === "cards" ? "row-cards" : ""].join(" ")}>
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
                // A header too long for its column ellipsizes inside
                // `.th-label`; a plain string keeps its full name on the
                // label's own title (an explained one has its Tip).
                const plain = !explained && typeof c.label === "string" ? c.label : undefined;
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
                      wideOnly(c),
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
                    <span className="th-label" title={plain}>{head}</span>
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
              const sec = section?.(r) ?? null;
              const opens = !!sec && (i === 0 || section!(view[i - 1])?.key !== sec.key);
              return (
                <Fragment key={key}>
                {opens && (
                  <tr className="table-section">
                    <td colSpan={columns.length + (selectable ? 1 : 0)}>
                      <span className="table-section-label">{sec!.label}</span>
                    </td>
                  </tr>
                )}
                <tr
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
                  // A row that opens something is reachable by keyboard:
                  // Enter or Space on the ROW itself (a focused link or
                  // button inside keeps its own keys).
                  tabIndex={onRow ? 0 : undefined}
                  onKeyDown={onRow ? (e) => {
                    if (e.target !== e.currentTarget) return;
                    if (e.key !== "Enter" && e.key !== " ") return;
                    e.preventDefault();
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
                        className={[c.align === "right" ? "right" : "", c.wrap ? "wrap" : "",
                                    pinned(c), wideOnly(c)].join(" ").trim() || undefined}>
                      {c.cell ? c.cell(r, i) : String((r as never)[c.key] ?? "—")}
                    </td>
                  ))}
                </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
    </TableFrame>
  );
}

/**
 * A number with its reasoning one hover away.
 *
 * §28: an operator must not have to open a wallet to find out what an 84
 * means. The reasons are a `Tip`: a fixed card drawn only while somebody
 * hovers or focuses the figure, so it survives a scrolling table cell and a
 * 200-row page mounts none of them.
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
  const figure = (
    <>
      <b className={tone}>
        {value.toFixed(0)}
        {suffix}
      </b>
      {band && <em className="band"> {band.toLowerCase()}</em>}
    </>
  );
  if (!lines?.length && !cautions?.length) return <span className="chip-hover">{figure}</span>;
  // THE REASONS FLOAT (`Tip`, a fixed card), never `position: absolute`:
  // the absolute card opened INSIDE the boxed table's scroll box, was cut at
  // its edge and grew a scrollbar on the last rows (the Wallets page's
  // Discovery, Best, Smart $ and Bot columns). Nothing is mounted until
  // somebody hovers or focuses, so a 200-row page still costs nothing.
  return (
    <Tip className="chip-hover"
         label={`${value.toFixed(0)}${suffix ?? ""}: ${[...(lines ?? []), ...(cautions ?? [])].join("; ")}`}
         tip={<>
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
         </>}>
      {figure}
    </Tip>
  );
}
