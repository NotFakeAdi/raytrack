// The top-right strip: is the system healthy, is it live, and how fresh is
// what I am looking at.
//
// It reads /health through the shared live store, so the event bell and the
// Health page reading the same endpoint cost no extra request. Deliberately
// short: health, what is being watched, the store, the time since anything
// last refreshed, and the live controls. Everything else is a click away on
// the Health page, which is where detail belongs.

import { Link } from "react-router-dom";
import { useAgeSeconds, useLive, useRefresh } from "../lib/refresh";
import { useSecondTick } from "../lib/ticker";
import { Dot, useAnchorPopover } from "../lib/ui";
import { Icon } from "../lib/icons";

interface Health {
  ok: boolean;
  overall?: "HEALTHY" | "DEGRADED" | "BLOCKED" | string;
  pipelines?: { name: string; status: string; why?: string }[];
  store: { backend: string; connected: boolean; schema_version?: number };
  /** `watch_service.counts()`, in memory. `alerting` = the live seats that
   *  can send a buyer alert (Solana, Ethereum, Base); absent from an older
   *  server, which sent `active` (every seat) alone. */
  watches: { active: number; alerting?: number; cannot_alert?: number;
             alerting_by_chain?: Record<string, number>;
             /** Whether the main Helius webhook -- what a Solana watch hears
              *  buys through -- took its last push; null = not known. */
             solana_feed?: "synced" | "failed" | null };
  db_latency_ms: number | null;
  release?: string | null;
}

// The release this tab loaded with: the first one /health reported. A tab
// open across a deploy keeps running the old bundle, so when the server's
// release changes the bar offers a reload rather than showing old pages as
// if they were the new release.
let loadedRelease: string | null = null;

// The clock rides the shared one-second tick (`ticker.ts`) -- the same beat
// as every freshness label on the page -- rather than a timer of its own.
function useClock() {
  useSecondTick();
  return new Date();
}

// The server's words are SHOUTED ("HEALTHY"); the cluster says them in
// sentence case (the redesign override, 2026-10-15: caps are for the tiny
// status pills only). The word itself is unchanged.
const said = (s: string) => s.charAt(0) + s.slice(1).toLowerCase();

const OVERALL_TONE: Record<string, "ok" | "warn" | "bad"> = {
  HEALTHY: "ok",
  DEGRADED: "warn",
  BLOCKED: "bad",
};

/** `place`: "top" -- the pills in the top bar (a phone: the sidebar is a
 *  drawer there); "side" -- the same signals as the quiet status card at the
 *  foot of the sidebar (owner, 2026-10-24, the references: the top bar is
 *  search, notifications, theme and the account; status sits in the
 *  sidebar). The stylesheet shows ONE of the two per width, so the app
 *  never says its health twice. Same read (`/health`), same clock. */
export default function StatusBar({ place = "top" }: { place?: "top" | "side" }) {
  const { paused, setPaused, refreshNow, speed, setSpeed, lastRefresh } =
    useRefresh();
  const h = useLive<Health>("/health", { interval: 20 });
  const now = useClock();
  const menu = useAnchorPopover();
  const age = useAgeSeconds(lastRefresh);
  const d = h.data;
  if (d?.release && !loadedRelease) loadedRelease = d.release;
  const outdated = !!(d?.release && loadedRelease && d.release !== loadedRelease);

  const unreachable = h.state === "error";
  const tone = unreachable
    ? "bad"
    : h.state === "stale"
      ? "warn"
      : (OVERALL_TONE[d?.overall ?? ""] ?? "off");
  const solanaFeedDown = d?.watches?.solana_feed === "failed"
    && (d.watches.alerting_by_chain?.solana ?? 0) > 0;
  const troubled = (d?.pipelines ?? []).filter(
    (p) => p.status === "DEGRADED" || p.status === "BLOCKED",
  );

  const utc = now.toISOString().slice(11, 19);
  const local = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  return (
    <div className={`statusbar at-${place}`}>
      {outdated && (
        <button className="status-item status-pill warn" onClick={() => window.location.reload()}
                title={`This tab runs ${loadedRelease}; the server is on ${d?.release}.`}>
          ↻ Updated to {d?.release?.split(".").slice(-1)[0]} — reload
        </button>
      )}
      <Link
        className={`status-item status-pill health-pill ${tone}`}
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
          ? "Unreachable"
          : h.state === "stale"
            ? "Stale"
            : (d?.overall ? said(d.overall) : "…")}
        {troubled.length > 0 && !unreachable && (
          <em className="muted"> · {troubled.length}</em>
        )}
      </Link>

      {/* The Solana feed failing is a WARNING, so it stays in the bar;
          everything else that used to sit here is in the Status menu. */}
      {solanaFeedDown && (
        <Link className="status-item status-pill warn" to="/admin/live"
              title="The Solana webhook's last push failed: a Solana watch started since may hear no buys until it syncs.">
          Solana feed down
        </Link>
      )}

      <div className="refresh-controls">
        <button
          className={paused ? "warn-btn" : "live-btn"}
          onClick={() => setPaused(!paused)}
          title={paused ? "Resume auto-refresh" : "Pause auto-refresh"}
          aria-pressed={paused}
        >
          {paused ? <><Icon name="play" size={13} /> Paused</>
                  : <><span className="dot ok pulse" /> Live</>}
        </button>
        {/* ONE MENU for the detail (owner, 2026-10-24: the bar "exposes raw
            backend values"): the alerting watches, the store and its
            latency, both clocks, the refresh speed and refresh-now were
            eight items on every page. Same links, same figures, one press
            away. */}
        <button ref={menu.anchor} className="icon-btn" title="Status details"
                aria-label="Status details" aria-haspopup="menu" aria-expanded={menu.open}
                onMouseDown={menu.mark} onClick={menu.toggle}>
          <Icon name="more" size={15} />
        </button>
      </div>
      {menu.portal(
        <div className="row-menu-pop status-menu" role="menu" aria-label="Status details"
             style={menu.at ?? undefined} onMouseDown={menu.mark}>
          {/* ONE HONEST COUNT (owner, 2026-10-21: "it feels like the
              watchlist is rigged"): the alerting seats, the same rows the
              Watchboard opens on. A Solana seat is "alerting" by its chain;
              whether the webhook took the push that carries its mint is a
              separate fact, said here when it failed. */}
          <Link className={`status-row${solanaFeedDown ? " warn" : ""}`} to="/admin/live"
                onClick={() => menu.close()}
                title={d?.watches
                  ? `Watches that can send a buyer alert${d.watches.cannot_alert
                      ? ` · ${d.watches.cannot_alert} more placed where nothing can alert` : ""}. Engine watches (no buyer alerts) are on the Watchboard.`
                  : "Alerting watches"}>
            <span>Watches</span>
            <span><b>{d?.watches ? (d.watches.alerting ?? d.watches.active) : "—"}</b>&nbsp;
              {d?.watches && d.watches.alerting == null ? "watching" : "alerting"}
              {solanaFeedDown && <em className="muted"> · Solana feed down</em>}</span>
          </Link>
          <Link className="status-row" to="/admin/database" onClick={() => menu.close()}
                title={`schema v${d?.store?.schema_version ?? "?"}`}>
            <span>Database</span>
            <span><Dot tone={d ? (d.store?.connected ? "ok" : "bad") : "off"} />
              {d?.store?.backend ?? "store"}
              {d?.db_latency_ms != null && <em className="muted"> {d.db_latency_ms}ms</em>}</span>
          </Link>
          <div className="status-row" title={`Local ${now.toLocaleString()}`}>
            <span>Time</span>
            <span><b>{utc} UTC</b> · {local} local</span>
          </div>
          <div className="status-row">
            <span>Last refresh</span>
            <span>{paused ? "auto-refresh paused" : age === null ? "—" : `${age}s ago`}</span>
          </div>
          <label className="status-row">
            <span>Refresh speed</span>
            <select
              value={speed}
              onChange={(e) => setSpeed(Number(e.target.value))}
              title="Multiplier on every panel's refresh interval"
              aria-label="Refresh speed"
            >
              <option value={0.5}>fast</option>
              <option value={1}>normal</option>
              <option value={3}>slow</option>
            </select>
          </label>
          <button className="status-row status-refresh" onClick={() => { refreshNow(); menu.close(); }}
                  title="Refresh everything on screen now">
            <span>Refresh everything now</span><Icon name="refresh" size={14} />
          </button>
        </div>,
      )}
    </div>
  );
}
