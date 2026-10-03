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

import { useMemo, useState } from "react";

export interface Column<T> {
  key: string;
  label: React.ReactNode;
  /** What to render. Defaults to the raw value. */
  cell?: (row: T, i: number) => React.ReactNode;
  /** What to sort on. Return null/undefined for "absent". */
  sort?: (row: T) => number | string | null | undefined;
  align?: "left" | "right";
  /** Shown in the header's title attribute — what this column actually means. */
  hint?: string;
  width?: number;
  /**
   * The backend `order_by` key this column maps to, when the DATABASE can
   * order by it. Given one, the header stops sorting the fetched page and
   * asks the server to order the whole set instead.
   */
  orderKey?: string;
}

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
  columns,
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
}) {
  const [sort, setSort] = useState<{ key: string; dir: "asc" | "desc" } | null>(
    initialSort ?? null,
  );
  const [page, setPage] = useState(0);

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

  return (
    <>
      <div className="table-wrap">
        <table className={dense ? "dense sortable" : "sortable"}>
          <thead>
            <tr>
              {selectable && <th className="pick" />}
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
                return (
                  <th
                    key={c.key}
                    title={[
                      c.hint,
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
                    {c.label}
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
                    <td className="pick" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={selected?.has(key) ?? false}
                        onChange={(e) => onSelect?.(key, e.target.checked)}
                      />
                    </td>
                  )}
                  {columns.map((c) => (
                    <td key={c.key} className={c.align === "right" ? "right" : ""}>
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
