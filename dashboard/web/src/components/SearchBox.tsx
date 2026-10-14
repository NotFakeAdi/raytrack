// One box that resolves whatever is pasted into it.
//
// The server does the resolving (`/search`), because deciding whether forty
// hex digits are a token or a wallet needs the database, and a browser
// guessing from the shape of a string would send half of them to the wrong
// page. What arrives back is already labelled with its kind, and this
// component only has to know which route each kind lives at.

import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { usePresence } from "../lib/motion";

interface Hit {
  kind: "token" | "wallet" | "user" | "alert" | "scan";
  chain: string | null;
  id: string | number;
  label: string;
  sub: string;
  token?: string | null;
  chat_id?: number | string | null;
}

const KIND_TITLE: Record<string, string> = {
  token: "Tokens",
  wallet: "Wallets",
  user: "Users",
  alert: "Alerts",
  scan: "Scans",
};

// Exported: the command palette routes the same hits the same way.
export function hitHref(h: Hit): string {
  switch (h.kind) {
    case "token":
      return `/admin/tokens/${h.chain}/${h.id}`;
    case "wallet":
      return `/admin/wallets/${h.chain}/${h.id}?from=search`;
    case "alert":
      return `/admin/alerts/${h.id}`;
    case "scan": {
      // Scans used to fall through to the users route and open
      // /admin/users/<scan id>: somebody else's page, or nobody's.
      const q = new URLSearchParams({
        chat_id: String(h.chat_id ?? ""),
        chain: h.chain ?? "",
        token: h.token ?? "",
      });
      return `/admin/scans/detail?${q}`;
    }
    case "user":
      return `/admin/users/${h.id}`;
    default:
      return "/admin/";
  }
}

export type SearchHit = Hit;

const IS_MAC = typeof navigator !== "undefined" &&
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

export default function SearchBox() {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [reason, setReason] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cursor, setCursor] = useState(0);
  const nav = useNavigate();
  const box = useRef<HTMLDivElement>(null);
  // The list leaves the way it came (the review, 2026-10-15, L4: it
  // vanished mid-frame). While it leaves it keeps what it showed: picking a
  // hit clears the query, and the emptied list would say "Nothing in the
  // store matches that." on its way out.
  const drop = usePresence(open);
  const shown = useRef({ hits, reason, cursor });
  if (open) shown.current = { hits, reason, cursor };
  const view = open ? { hits, reason, cursor } : shown.current;

  // Debounced: a contract address is 42 keystrokes, and a request each would
  // be 42 queries to answer one question.
  useEffect(() => {
    const text = q.trim();
    if (text.length < 1) {
      setHits([]);
      setReason(null);
      return;
    }
    let live = true;
    const id = window.setTimeout(async () => {
      setBusy(true);
      try {
        const r = await api.get<{ results: Hit[]; reason?: string }>(
          `/search?q=${encodeURIComponent(text)}`,
        );
        if (!live) return;
        setHits(r.results ?? []);
        setReason(r.reason ?? null);
        setCursor(0);
        setOpen(true);
      } catch {
        if (live) {
          setHits([]);
          setReason("search is unavailable right now");
        }
      } finally {
        if (live) setBusy(false);
      }
    }, 220);
    return () => {
      live = false;
      window.clearTimeout(id);
    };
  }, [q]);

  useEffect(() => {
    const onAway = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onAway);
    return () => document.removeEventListener("mousedown", onAway);
  }, []);

  const go = (h: Hit) => {
    setOpen(false);
    setQ("");
    nav(hitHref(h));
  };

  return (
    <div className="search" ref={box}>
      <input
        value={q}
        placeholder="Search token, symbol, CA, wallet, alert…"
        aria-label="Search"
        onChange={(e) => setQ(e.target.value)}
        onFocus={() => hits.length && setOpen(true)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown")
            setCursor((c) => Math.min(c + 1, hits.length - 1));
          else if (e.key === "ArrowUp") setCursor((c) => Math.max(c - 1, 0));
          else if (e.key === "Enter" && hits[cursor]) go(hits[cursor]);
          else if (e.key === "Escape") setOpen(false);
        }}
      />
      {busy && <span className="search-busy">…</span>}
      {/* The palette's shortcut, where the eye already is. A Mac says ⌘. */}
      <button type="button" className="search-kbd" aria-label="Open the command palette"
              title="Jump to a page or find anything"
              onClick={() => window.dispatchEvent(new Event("raytrack:palette"))}>
        <kbd>{IS_MAC ? "⌘" : "Ctrl"}</kbd><kbd>K</kbd>
      </button>
      {drop.mounted && (
        <div className="search-drop" data-closing={drop.closing || undefined}>
          {/*
            §28: grouped by kind rather than one flat list. The keyboard still
            walks the FLAT order — `hits` stays the source of truth for the
            cursor and the headings are drawn between its runs — so grouping
            cannot put arrow-key navigation out of step with what is on screen.
            That is why this renders from indices into `hits` rather than from
            a regrouped copy.
          */}
          {view.hits.map((h, i) => (
            <div key={`${h.kind}-${h.chain}-${h.id}`}>
              {(i === 0 || view.hits[i - 1].kind !== h.kind) && (
                <div className="hit-group">
                  {KIND_TITLE[h.kind] ?? h.kind}
                  <i>{view.hits.filter((x) => x.kind === h.kind).length}</i>
                </div>
              )}
              <button
                className={i === view.cursor ? "hit on" : "hit"}
                onMouseEnter={() => setCursor(i)}
                onClick={() => go(h)}
              >
                <span className={`hit-kind ${h.kind}`}>{h.kind}</span>
                <span className="hit-label">{h.label}</span>
                <span className="hit-sub">{h.sub}</span>
                {h.chain && <span className="hit-chain">{h.chain}</span>}
              </button>
            </div>
          ))}
          {!view.hits.length && (
            // A search that found nothing SAYS nothing was found. An empty
            // dropdown is indistinguishable from a broken one.
            <div className="hit-none">
              {view.reason ?? "Nothing in the store matches that."}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
