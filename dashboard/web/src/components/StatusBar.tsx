// The top-right strip: is the system healthy, is it live, and how fresh is
// what I am looking at.
//
// It reads /health through the shared live store, so the event bell and the
// Health page reading the same endpoint cost no extra request. Deliberately
// short: health, what is being watched, the store, the time since anything
// last refreshed, and the live controls. Everything else is a click away on
// the Health page, which is where detail belongs.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAgeSeconds, useLive, useRefresh } from "../lib/refresh";
import { Dot } from "../lib/ui";

interface Health {
  ok: boolean;
  overall?: "HEALTHY" | "DEGRADED" | "BLOCKED" | string;
  pipelines?: { name: string; status: string; why?: string }[];
  store: { backend: string; connected: boolean; schema_version?: number };
  watches: { active: number };
  db_latency_ms: number | null;
}

function useClock() {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

const OVERALL_TONE: Record<string, "ok" | "warn" | "bad"> = {
  HEALTHY: "ok",
  DEGRADED: "warn",
  BLOCKED: "bad",
};

export default function StatusBar() {
  const { paused, setPaused, refreshNow, speed, setSpeed, lastRefresh } =
    useRefresh();
  const h = useLive<Health>("/health", { interval: 20 });
  const now = useClock();
  const age = useAgeSeconds(lastRefresh);
  const d = h.data;

  const unreachable = h.state === "error";
  const tone = unreachable
    ? "bad"
    : h.state === "stale"
      ? "warn"
      : (OVERALL_TONE[d?.overall ?? ""] ?? "off");
  const troubled = (d?.pipelines ?? []).filter(
    (p) => p.status === "DEGRADED" || p.status === "BLOCKED",
  );

  return (
    <div className="statusbar">
      <Link
        className={`status-item health-pill ${tone}`}
        to="/admin/health"
        title={
          unreachable
            ? "The admin API is not answering"
            : troubled.length
              ? troubled.map((p) => `${p.name}: ${p.status} — ${p.why ?? ""}`).join("\n")
              : "Every pipeline reports healthy"
        }
      >
        <Dot tone={tone} />
        {unreachable
          ? "UNREACHABLE"
          : h.state === "stale"
            ? "STALE"
            : (d?.overall ?? "…")}
        {troubled.length > 0 && !unreachable && (
          <em className="muted"> · {troubled.length}</em>
        )}
      </Link>

      <Link className="status-item hide-narrow" to="/admin/live" title="Active watches">
        <b>{d?.watches?.active ?? "—"}</b>&nbsp;watching
      </Link>

      <Link
        className="status-item hide-narrow"
        to="/admin/database"
        title={`schema v${d?.store?.schema_version ?? "?"}`}
      >
        <Dot tone={d ? (d.store?.connected ? "ok" : "bad") : "off"} />
        {d?.store?.backend ?? "store"}
        {d?.db_latency_ms != null && <em className="muted"> {d.db_latency_ms}ms</em>}
      </Link>

      <span className="status-sep" />

      <span
        className="status-item mono muted hide-narrow"
        title="Time since the most recent successful refresh of anything on screen"
      >
        {paused ? "paused" : age === null ? "—" : `↻ ${age}s`}
      </span>

      <span className="status-item mono hide-narrow" title="Local time">
        {now.toLocaleTimeString()}
      </span>

      <div className="refresh-controls">
        <button
          className={paused ? "warn-btn" : "live-btn"}
          onClick={() => setPaused(!paused)}
          title={paused ? "Resume auto-refresh" : "Pause auto-refresh"}
        >
          {paused ? "▶ PAUSED" : "● LIVE"}
        </button>
        <select
          className="hide-narrow"
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value))}
          title="Multiplier on every panel's refresh interval"
        >
          <option value={0.5}>fast</option>
          <option value={1}>normal</option>
          <option value={3}>slow</option>
        </select>
        <button onClick={refreshNow} title="Refresh everything on screen now">
          ⟳
        </button>
      </div>
    </div>
  );
}
