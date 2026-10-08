// Ctrl/Cmd+K: jump anywhere, find anything.
//
// Two kinds of result in one list. Pages and tabs match locally from the page
// registry, instantly and without a request. Tokens, wallets, alerts and users
// come from the same `/search` the top bar uses -- the server decides what an
// address is, because a browser guessing from the shape of a string sends half
// of them to the wrong page.
//
// No framework: a modal, an input, a list and the arrow keys.

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { Icon } from "../lib/icons";
import { usePresence } from "../lib/motion";
import { PAGES } from "../lib/nav";
import { hitHref, type SearchHit as Hit } from "./SearchBox";

interface Item {
  key: string;
  group: string;
  label: string;
  sub?: string;
  to: string;
}

const KIND_GROUP: Record<Hit["kind"], string> = {
  token: "Tokens",
  wallet: "Wallets",
  alert: "Alerts",
  scan: "Scans",
  user: "Users",
};

function pageItems(): Item[] {
  const out: Item[] = [];
  for (const p of PAGES) {
    out.push({ key: `p:${p.path}`, group: "Pages", label: p.title,
               sub: p.group, to: `/admin/${p.path}` });
    for (const [k, label] of Object.entries(p.tabs ?? {})) {
      out.push({ key: `t:${p.path}:${k}`, group: "Pages",
                 label: `${p.title} › ${label}`, sub: p.group,
                 to: `/admin/${p.path}?tab=${k}` });
    }
  }
  return out;
}

const ALL_PAGES = pageItems();

function matches(item: Item, q: string): boolean {
  const hay = `${item.label} ${item.sub ?? ""} ${
    PAGES.find((p) => item.to.startsWith(`/admin/${p.path}`) && p.path)?.keywords?.join(" ") ?? ""
  }`.toLowerCase();
  return q.split(/\s+/).every((w) => hay.includes(w));
}

export default function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [busy, setBusy] = useState(false);
  const [cursor, setCursor] = useState(0);
  const [hint, setHint] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const nav = useNavigate();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setHint(null);
        setOpen((o) => !o);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    };
    // A quick action can open the palette with a narrower prompt ("paste a
    // token"), carried on the event rather than a second component.
    const onOpen = (e: Event) => {
      setHint((e as CustomEvent<{ hint?: string }>).detail?.hint ?? null);
      setOpen(true);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("raytrack:palette", onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("raytrack:palette", onOpen);
    };
  }, []);

  useEffect(() => {
    if (open) {
      setQ("");
      setHits([]);
      setCursor(0);
      window.setTimeout(() => input.current?.focus(), 0);
    }
  }, [open]);

  // Debounced, and only once there is something worth asking about: a page
  // name is answered locally, so a server round trip per keystroke would buy
  // nothing for most of what gets typed here.
  useEffect(() => {
    const text = q.trim();
    if (text.length < 2) {
      setHits([]);
      return;
    }
    let live = true;
    const t = window.setTimeout(async () => {
      setBusy(true);
      try {
        const r = await api.get<{ results: Hit[] }>(
          `/search?q=${encodeURIComponent(text)}&limit=12`,
        );
        if (live) setHits(r.results ?? []);
      } catch {
        if (live) setHits([]);
      } finally {
        if (live) setBusy(false);
      }
    }, 220);
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [q]);

  const items = useMemo<Item[]>(() => {
    const text = q.trim().toLowerCase();
    const pages = (text ? ALL_PAGES.filter((i) => matches(i, text)) : ALL_PAGES)
      .slice(0, text ? 8 : 12);
    // Grouped by kind (Part 7) whatever order the server answered in: the
    // headings are drawn at each change of group, so an interleaved list
    // would print "Tokens" twice.
    const rank = (k: string) => {
      const i = Object.values(KIND_GROUP).indexOf(k);
      return i < 0 ? 99 : i;
    };
    const entities = hits.map((h) => ({
      key: `e:${h.kind}:${h.chain}:${h.id}`,
      group: KIND_GROUP[h.kind] ?? "Results",
      label: h.label,
      sub: [h.chain, h.sub].filter(Boolean).join(" · "),
      to: hitHref(h),
    })).sort((a, b) => rank(a.group) - rank(b.group));
    return [...entities, ...pages];
  }, [q, hits]);

  useEffect(() => setCursor(0), [items.length]);

  // Stays mounted for its exit (`data-closing`), then unmounts.
  const { mounted, closing } = usePresence(open);
  if (!mounted) return null;

  const go = (i: Item | undefined) => {
    if (!i) return;
    setOpen(false);
    nav(i.to);
  };

  let lastGroup = "";
  return (
    <div className="palette-veil" onMouseDown={() => setOpen(false)}
         data-closing={closing || undefined}>
      <div
        className="palette"
        data-closing={closing || undefined}
        role="dialog"
        aria-label="Command palette"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="palette-input">
          <Icon name="search" size={18} className="muted" />
          <input
            ref={input}
            value={q}
            placeholder={hint ?? "Jump to a page, or paste a token, wallet, symbol, alert…"}
            aria-label="Command palette search"
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setCursor((c) => Math.min(items.length - 1, c + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setCursor((c) => Math.max(0, c - 1));
              } else if (e.key === "Enter") {
                e.preventDefault();
                go(items[cursor]);
              }
            }}
          />
          {busy && <span className="muted small">searching…</span>}
          <kbd>esc</kbd>
        </div>
        <div className="palette-list">
          {items.length === 0 && (
            <div className="palette-none">
              {q.trim().length >= 2 && !busy
                ? "Nothing matches. Tokens and wallets are found by address, symbol or name."
                : "Type to search."}
            </div>
          )}
          {items.map((i, n) => {
            const head = i.group !== lastGroup;
            lastGroup = i.group;
            return (
              <div key={i.key}>
                {head && <div className="palette-group">{i.group}</div>}
                <button
                  className={`palette-item ${n === cursor ? "on" : ""}`}
                  onMouseEnter={() => setCursor(n)}
                  onClick={() => go(i)}
                >
                  <span className="palette-label">{i.label}</span>
                  {i.sub && <span className="palette-sub">{i.sub}</span>}
                </button>
              </div>
            );
          })}
        </div>
        <div className="palette-foot muted small">
          <span><kbd>↑</kbd><kbd>↓</kbd> move</span>
          <span><kbd>↵</kbd> open</span>
          <span><kbd>Ctrl</kbd>/<kbd>⌘</kbd>+<kbd>K</kbd> toggle</span>
        </div>
      </div>
    </div>
  );
}
