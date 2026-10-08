// One place an action's result is announced: `toast.ok(msg)` / `toast.err(msg)`.
//
// Inline feedback (`.action.done` beside a button) is right while the row it
// sits on stays -- and silent the moment it does not. Tracking a candidate
// reloads the inbox and the row leaves, taking its "tracked" with it, so the
// press looked like nothing happened. A toast outlives the row.
//
// ONE live region, mounted once in the shell (`<Toaster />` in App.tsx), so a
// screen reader hears every result from one place rather than from whichever
// panel happened to render it. No context and no provider: a module-level
// store any component can call into, the same shape as the shared ticker.
//
// Quick and bounded: at most MAX on screen, success leaves after OK_MS, an
// error stays longer and can be dismissed. Enter and exit move opacity and
// transform only (styles.css, `toast-in` / `toast-out`), and the global
// reduced-motion guard finishes both at once.

import { useEffect, useState } from "react";
import { EXIT_MS, reducedMotion } from "./motion";

export type ToastTone = "ok" | "err";

interface Item {
  id: number;
  tone: ToastTone;
  msg: string;
  leaving: boolean;
}

const MAX = 4;
const OK_MS = 3200;
const ERR_MS = 7000;

let items: Item[] = [];
let seq = 0;
const listeners = new Set<(next: Item[]) => void>();

function emit() {
  for (const l of listeners) l(items);
}

function push(tone: ToastTone, msg: string, ms: number): number {
  const id = ++seq;
  // The oldest goes when a fifth arrives: a burst of results must not stack
  // up the side of the screen.
  items = [...items.filter((t) => !t.leaving).slice(-(MAX - 1)),
           { id, tone, msg, leaving: false }];
  emit();
  window.setTimeout(() => dismiss(id), ms);
  return id;
}

/** Take one away, with its exit. Safe to call twice. */
export function dismiss(id: number) {
  if (!items.some((t) => t.id === id && !t.leaving)) return;
  const gone = () => {
    items = items.filter((t) => t.id !== id);
    emit();
  };
  if (reducedMotion()) {
    gone();
    return;
  }
  items = items.map((t) => (t.id === id ? { ...t, leaving: true } : t));
  emit();
  window.setTimeout(gone, EXIT_MS);
}

export const toast = {
  ok: (msg: string) => push("ok", msg, OK_MS),
  err: (msg: string) => push("err", msg, ERR_MS),
};

/** The region. Mount ONCE, outside `main`. */
export function Toaster() {
  const [list, setList] = useState<Item[]>(items);
  useEffect(() => {
    listeners.add(setList);
    setList(items);
    return () => {
      listeners.delete(setList);
    };
  }, []);
  return (
    <div className="toasts" role="status" aria-live="polite" aria-relevant="additions">
      {list.map((t) => (
        <div key={t.id} className={`toast ${t.tone}`}
             data-leaving={t.leaving || undefined}>
          {/* The tone is said, not only coloured: a red edge is nothing
              to a screen reader or to anyone who cannot tell it apart. */}
          <span className="toast-mark" aria-hidden="true">{t.tone === "err" ? "!" : "✓"}</span>
          <span className="toast-msg">
            <span className="toast-sr">{t.tone === "err" ? "Error: " : "Done: "}</span>
            {t.msg}
          </span>
          <button className="toast-x" aria-label="Dismiss" onClick={() => dismiss(t.id)}>
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
