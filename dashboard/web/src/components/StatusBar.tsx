// The top-right strip: is the bot up, is anything refusing, and is this page
// still refreshing.
//
// It polls /health on a slow timer of its own (20s). Everything an operator
// needs to know before trusting the rest of the screen is here, so it must not
// be one of the things that goes quiet when a page is misbehaving.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useLive, useRefresh } from "../lib/refresh";
import { Dot } from "../lib/ui";

interface Health {
  ok: boolean;
  store: { backend: string; connected: boolean; schema_version?: number };
  explorers: Record<string, string> | string;
  market: string;
  claude: { configured: boolean };
  watches: { active: number };
  db_latency_ms: number | null;
  uptime_seconds: number;
  server_time: number;
}

function useNow() {
  const [now, setNow] = useState(new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}

export default function StatusBar() {
  const { paused, setPaused, refreshNow, speed, setSpeed } = useRefresh();
  const h = useLive<Health>("/health", { interval: 20 });
  const now = useNow();
  const d = h.data;

  // Explorers that are refusing, counted from calls already made. Not a probe:
  // a status bar that fires requests to decide whether requests are working is
  // its own outage.
  let refusing = 0;
  if (d && typeof d.explorers === "object")
    refusing = Object.values(d.explorers).filter((v) =>
      String(v).includes("refus"),
    ).length;

  const storeOk = !!d?.store?.connected;
  const botTone = h.state === "error" ? "bad" : h.state === "stale" ? "warn" : "ok";

  return (
    <div className="statusbar">
      <span className="status-item" title="Admin API reachability">
        <Dot tone={botTone} />
        {h.state === "error"
          ? "unreachable"
          : h.state === "stale"
            ? "stale"
            : "bot online"}
      </span>

      <Link className="status-item" to="/admin/live" title="Active watches">
        <b>{d?.watches?.active ?? "—"}</b> watching
      </Link>

      <Link
        className="status-item"
        to="/admin/health"
        title={
          typeof d?.explorers === "object"
            ? Object.entries(d.explorers)
                .map(([k, v]) => `${k}: ${v}`)
                .join("\n")
            : String(d?.explorers ?? "")
        }
      >
        <Dot tone={refusing ? "warn" : "ok"} />
        explorers {refusing ? `${refusing} refusing` : "ok"}
      </Link>

      <Link
        className="status-item"
        to="/admin/database"
        title={`schema v${d?.store?.schema_version ?? "?"} · ${d?.db_latency_ms ?? "?"}ms`}
      >
        <Dot tone={storeOk ? "ok" : "bad"} />
        {d?.store?.backend ?? "store"}
        {d?.db_latency_ms != null && (
          <em className="muted"> {d.db_latency_ms}ms</em>
        )}
      </Link>

      <span className="status-item muted" title="Claude enrichment is optional">
        <Dot tone={d?.claude?.configured ? "ok" : "off"} />
        claude {d?.claude?.configured ? "on" : "off"}
      </span>

      <span className="status-sep" />

      <span className="status-item mono" title="Local time">
        {now.toLocaleTimeString()}
      </span>

      <div className="refresh-controls">
        <button
          className={paused ? "warn-btn" : ""}
          onClick={() => setPaused(!paused)}
          title={paused ? "Resume auto-refresh" : "Pause auto-refresh"}
        >
          {paused ? "▶ paused" : "❚❚ live"}
        </button>
        <select
          value={speed}
          onChange={(e) => setSpeed(Number(e.target.value))}
          title="Multiplier on every page's own refresh interval"
        >
          <option value={0.5}>fast</option>
          <option value={1}>normal</option>
          <option value={3}>slow</option>
        </select>
        <button onClick={refreshNow} title="Refresh every panel now">
          ⟳
        </button>
      </div>
    </div>
  );
}
