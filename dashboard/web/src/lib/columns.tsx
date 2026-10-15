// Which columns a table shows, decided in ONE place.
//
// §7: "Add a COLUMNS control to dense tables. Allow the user to hide/show
// optional columns. Do NOT make every table have 25 columns by default."
//
// The complication is that density already governs this. Compact/normal/dense
// each earn a wider set, and bolting a second control on top would leave two
// things deciding one fact -- the trap CLAUDE.md names, and the reason the
// badge and the worth line disagreed for releases.
//
// So they are composed rather than stacked: density supplies the BASELINE, and
// an explicit tick or untick is an OVERRIDE remembered per table. Visibility is
// resolved by one function, `override ?? baseline`, and RESET drops the
// overrides rather than picking some third answer. A table therefore always
// has exactly one visible set and can always say why a column is in it.
//
// Per viewer, per browser: this is a display preference, so localStorage is the
// right home and a failed read is not an error. Every accessor is wrapped --
// a private window, cleared site data or a browser set to block storage throws
// on access rather than returning empty, and a thrown preference must not take
// the table down with it.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./icons";
import { usePresence } from "./motion";

const PREFIX = "raytrack.columns.";

function load(tableId: string): Record<string, boolean> {
  try {
    const raw = localStorage.getItem(PREFIX + tableId);
    const got = raw ? JSON.parse(raw) : null;
    // A stored value from an older shape must not become a column set.
    return got && typeof got === "object" && !Array.isArray(got) ? got : {};
  } catch {
    return {};
  }
}

function save(tableId: string, value: Record<string, boolean>) {
  try {
    if (Object.keys(value).length) {
      localStorage.setItem(PREFIX + tableId, JSON.stringify(value));
    } else {
      localStorage.removeItem(PREFIX + tableId);
    }
  } catch {
    /* a preference that cannot be stored is still a preference this session */
  }
}

export interface ColumnChoice<T> {
  /** The columns to render, in their declared order. */
  visible: T[];
  /** Every column that may be turned off, for the chooser to list. */
  choosable: { key: string; label: React.ReactNode; on: boolean; locked: boolean }[];
  toggle: (key: string) => void;
  reset: () => void;
  /** True when the viewer has overridden the density baseline. */
  custom: boolean;
  hiddenCount: number;
}

/**
 * @param tableId  stable per table — it is the storage key
 * @param all      every column the table knows how to draw
 * @param baseline whether density alone would show this column
 * @param locked   columns that may never be hidden (identity, actions)
 */
export function useColumnChoice<T extends { key: string; label?: React.ReactNode }>(
  tableId: string,
  all: T[],
  baseline: (col: T) => boolean,
  locked: (col: T) => boolean = () => false,
): ColumnChoice<T> {
  const [over, setOver] = useState<Record<string, boolean>>(() => load(tableId));

  const on = useCallback(
    (col: T) => (locked(col) ? true : (over[col.key] ?? baseline(col))),
    [over, baseline, locked],
  );

  const visible = useMemo(() => all.filter(on), [all, on]);

  const choosable = useMemo(
    () =>
      all.map((c) => ({
        key: c.key,
        // A column headed by an icon or an empty string still needs a name
        // in this list, or it is a tickbox for something unidentifiable.
        // An unlabelled column (the row actions) is named from its key, as
        // a label: "Actions" among Title Case items, never "actions" (the
        // wallet-pages QA, L6).
        label: typeof c.label === "string" && c.label.trim() ? c.label
          : c.key.charAt(0).toUpperCase() + c.key.slice(1),
        on: on(c),
        locked: locked(c),
      })),
    [all, on, locked],
  );

  const toggle = useCallback(
    (key: string) => {
      setOver((prev) => {
        const col = all.find((c) => c.key === key);
        if (!col || locked(col)) return prev;
        const next = { ...prev };
        const now = prev[key] ?? baseline(col);
        const wanted = !now;
        // Returning a column to what density would do drops the override
        // rather than storing a value that happens to agree — otherwise
        // changing density later would not move a column somebody had
        // "set" to the value it already had.
        if (wanted === baseline(col)) delete next[key];
        else next[key] = wanted;
        save(tableId, next);
        return next;
      });
    },
    [all, baseline, locked, tableId],
  );

  const reset = useCallback(() => {
    setOver({});
    save(tableId, {});
  }, [tableId]);

  return {
    visible,
    choosable,
    toggle,
    reset,
    custom: Object.keys(over).length > 0,
    hiddenCount: all.length - visible.length,
  };
}

/** Close an open popover on a press outside every one of `boxes`, or on
    Escape.

    A transparent full-screen scrim did this until the owner's report
    (2026-10-14, Good wallets: "it adds removes columns, but I cant scroll
    left right or up down"). The scrim sat OVER the table, so while the
    list was open the wheel, the trackpad, the scrollbar and the jump
    arrows all landed on it: the columns just ticked on could not be
    scrolled into view. A document listener closes on the same outside
    press and lets every scroll through. */
export function useDismiss(open: boolean, close: () => void,
                           boxes: React.RefObject<HTMLElement | null>[]) {
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!boxes.some((b) => b.current?.contains(t))) close();
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, close, ...boxes]);
}

/** The COLUMNS button and its list.

    The list is a panel docked at the right of the window, and while it is
    open the page makes room for it (`data-cols-open` on <html> widens
    main's right padding) -- it covers nothing. It used to drop down over
    the table's right end, and the owner (2026-10-14, after the scrim fix:
    "stilll can't scroll lefr right, top bottom") could not see a ticked
    column: it appeared under the list, and the list scrolled WITH the
    table, so no scroll ever uncovered it. Now a ticked column shows at
    once, or the table overflows and scrolls to it like any wide table.
    Portalled to <body>: `main` is a size container, which would make it
    the containing block of anything fixed inside it. It slides in from
    the edge it is docked to and leaves the same way (`usePresence`: kept
    mounted EXIT_MS with `data-closing`), like the quick view.

    The page keeps its room until the drawer has LEFT, and focus leaves
    the drawer before it is hidden (the review, 2026-10-15, L2): the room
    went at the press, so for 120ms the sliding drawer lay over the widened
    table, and Escape from a checkbox set `aria-hidden` on the drawer that
    still held focus -- which then fell to <body>, not the Columns button. */
export function ColumnChooser<T>({ choice }: { choice: ColumnChoice<T> }) {
  const [open, setOpen] = useState(false);
  const { mounted, closing } = usePresence(open);
  const box = useRef<HTMLDivElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const close = useCallback(() => {
    if (panel.current?.contains(document.activeElement)) trigger.current?.focus();
    setOpen(false);
  }, []);
  // A list that only closes from its own button is one people leave open
  // over the data; a press anywhere else closes it (never a scrim).
  useDismiss(open, close, [box, panel]);
  useEffect(() => {
    if (!mounted) return;
    const root = document.documentElement;
    root.setAttribute("data-cols-open", "");
    return () => root.removeAttribute("data-cols-open");
  }, [mounted]);
  return (
    <div className="col-chooser" ref={box}>
      <button
        type="button"
        ref={trigger}
        className={choice.custom ? "chip on" : "chip"}
        onClick={() => (open ? close() : setOpen(true))}
        title="Choose which columns this table shows"
        aria-expanded={open}
      >
        <Icon name="columns" size={13} />
        Columns
        {choice.hiddenCount > 0 && <i> · {choice.hiddenCount} hidden</i>}
      </button>
      {mounted && createPortal(
        <>
          <div className="col-menu col-drawer" ref={panel} role="dialog"
               aria-label="Choose columns" data-closing={closing || undefined}
               aria-hidden={closing || undefined}>
            <div className="col-menu-head">
              <span>Columns</span>
              <button type="button" onClick={choice.reset} disabled={!choice.custom}>
                Reset
              </button>
            </div>
            {choice.choosable.map((c) => (
              <label key={c.key} className={c.locked ? "col-row locked" : "col-row"}>
                <input
                  type="checkbox"
                  checked={c.on}
                  disabled={c.locked}
                  onChange={() => choice.toggle(c.key)}
                />
                <span>{c.label}</span>
                {c.locked && <i>always</i>}
              </label>
            ))}
            {/* Named where it lives: "Density" read as a control this page
                lacked (the wallet-pages QA, L6). */}
            <p className="col-note">
              Row density (in the admin menu, top right) sets the starting
              point; a tick here overrides it for this browser.
            </p>
          </div>
        </>, document.body
      )}
    </div>
  );
}
