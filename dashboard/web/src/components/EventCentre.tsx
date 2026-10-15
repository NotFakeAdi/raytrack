// The bell: things worth an operator's attention, and nothing else.
//
// Derived from `/health`, which the status bar already reads -- the shared
// live store means this costs no extra request. An event is a pipeline that is
// DEGRADED or BLOCKED right now, or a store that is not answering. Routine
// errors are not events: one 429 is weather, and a bell that rings for weather
// is a bell nobody looks at.
//
// Read and cleared state is local to this browser. A cleared event stays
// cleared while the condition persists; if it resolves and later returns, it
// rings again -- a recurrence is news, a continuation is not.

import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../lib/icons";
import { useLive } from "../lib/refresh";
import { usePresence } from "../lib/motion";

interface Pipeline {
  name: string;
  status: "HEALTHY" | "DEGRADED" | "BLOCKED" | "UNSUPPORTED" | string;
  why?: string;
}

interface Health {
  overall?: string;
  pipelines?: Pipeline[];
  /** Conditions the server judged worth a bell: queues, workers, sends. */
  events?: { id: string; tone: "bad" | "warn"; title: string; why: string; to: string }[];
  store?: {
    connected: boolean; backend?: string;
    disk?: { state?: string; free_mb?: number; wal_mb?: number;
             wal_limit_mb?: number; wal_runaway?: boolean | null };
  };
  db_error?: string | null;
}

interface Event {
  id: string;
  tone: "bad" | "warn";
  title: string;
  why: string;
  to: string;
}

const KEY = "raytrack.events";

interface Memory {
  firstSeen: Record<string, number>;
  read: string[];
  cleared: string[];
}

function load(): Memory {
  try {
    const m = JSON.parse(localStorage.getItem(KEY) ?? "") as Memory;
    return { firstSeen: m.firstSeen ?? {}, read: m.read ?? [], cleared: m.cleared ?? [] };
  } catch {
    return { firstSeen: {}, read: [], cleared: [] };
  }
}

function save(m: Memory) {
  try {
    localStorage.setItem(KEY, JSON.stringify(m));
  } catch {
    /* storage blocked: the bell still works for this session */
  }
}

function derive(h: Health | null): Event[] {
  if (!h) return [];
  const out: Event[] = [];
  if (h.store && !h.store.connected) {
    out.push({ id: "store:down", tone: "bad", title: "Database not connected",
               why: h.db_error ?? "The store has no working connection.",
               to: "/admin/database" });
  }
  // THE VOLUME. A full disk fails every write and each failure surfaces as
  // its caller's own sentence ("Tracking could not be saved."), so the bell
  // has to name the disk itself -- from the reading /health already carries.
  const disk = h.store?.disk;
  if (disk?.state === "FULL" || disk?.state === "LOW") {
    out.push({ id: `disk:${disk.state}`, tone: disk.state === "FULL" ? "bad" : "warn",
               title: disk.state === "FULL" ? "Volume full: writes are failing"
                                            : "Volume running low",
               why: `${disk.free_mb ?? "?"} MB free.`, to: "/admin/database" });
  }
  if (disk?.wal_runaway) {
    out.push({ id: "disk:wal", tone: "warn", title: "Write-ahead log runaway",
               why: `${disk.wal_mb ?? "?"} MB, over its ${disk.wal_limit_mb ?? "?"} MB limit.`,
               to: "/admin/database" });
  }
  for (const e of h.events ?? []) out.push(e);
  for (const p of h.pipelines ?? []) {
    if (p.status !== "DEGRADED" && p.status !== "BLOCKED") continue;
    out.push({
      id: `pipe:${p.name}:${p.status}`,
      tone: p.status === "BLOCKED" ? "bad" : "warn",
      title: `${p.name} ${p.status.toLowerCase()}`,
      why: p.why ?? "",
      to: "/admin/health",
    });
  }
  return out;
}

function since(ts: number | undefined): string {
  if (!ts) return "";
  const s = Math.max(0, Math.round((Date.now() - ts) / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.round(s / 60)}m`;
  return `${Math.round(s / 3600)}h`;
}

export default function EventCentre() {
  const h = useLive<Health>("/health", { interval: 20 });
  const [open, setOpen] = useState(false);
  // It leaves the way it came (the review, 2026-10-15, L4).
  const drop = usePresence(open);
  const [mem, setMem] = useState<Memory>(load);
  const box = useRef<HTMLDivElement>(null);

  const events = useMemo(() => derive(h.data), [h.data]);

  // Record first sighting; forget read/cleared marks for conditions that have
  // resolved, so a recurrence rings again.
  useEffect(() => {
    if (!h.data) return;
    const ids = new Set(events.map((e) => e.id));
    const next: Memory = {
      firstSeen: Object.fromEntries(
        [...ids].map((id) => [id, mem.firstSeen[id] ?? Date.now()]),
      ),
      read: mem.read.filter((id) => ids.has(id)),
      cleared: mem.cleared.filter((id) => ids.has(id)),
    };
    if (JSON.stringify(next) !== JSON.stringify(mem)) {
      setMem(next);
      save(next);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [events, h.data]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  const visible = events.filter((e) => !mem.cleared.includes(e.id));
  const unread = visible.filter((e) => !mem.read.includes(e.id));
  const worst = unread.some((e) => e.tone === "bad") ? "bad" : unread.length ? "warn" : "";

  const update = (m: Memory) => {
    setMem(m);
    save(m);
  };

  return (
    <div className="events" ref={box}>
      <button
        className={`bell round ${worst}`}
        onClick={() => setOpen((o) => !o)}
        title={unread.length ? `${unread.length} unread system event(s)` : "No unread system events"}
        aria-label="System events"
      >
        <Icon name="bell" size={16} />
        {unread.length > 0 && <span className="bell-count">{unread.length}</span>}
      </button>
      {drop.mounted && (
        <div className="events-drop" data-closing={drop.closing || undefined}>
          <div className="events-head">
            <b>System events</b>
            <span className="spacer" />
            <button
              disabled={!unread.length}
              onClick={() => update({ ...mem, read: [...new Set([...mem.read, ...visible.map((e) => e.id)])] })}
            >
              Mark read
            </button>
            <button
              disabled={!visible.length}
              onClick={() => update({ ...mem, cleared: [...new Set([...mem.cleared, ...visible.map((e) => e.id)])] })}
            >
              Clear
            </button>
          </div>
          {h.state === "error" && (
            <div className="events-row bad">
              <b>Health unreachable</b>
              <span className="muted">The admin API is not answering, so nothing below is current.</span>
            </div>
          )}
          {visible.length === 0 && h.state !== "error" && (
            <div className="events-empty muted">
              {h.data ? "Nothing needs attention." : "Checking…"}
            </div>
          )}
          {visible.map((e) => (
            <Link
              key={e.id}
              to={e.to}
              className={`events-row ${e.tone} ${mem.read.includes(e.id) ? "read" : ""}`}
              onClick={() => setOpen(false)}
            >
              <span className="events-title">
                {e.title}
                <em className="muted"> · {since(mem.firstSeen[e.id])}</em>
              </span>
              {e.why && <span className="events-why">{e.why}</span>}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
