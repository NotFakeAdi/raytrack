// One feed component, used by Overview, the Watchboard and the Activity page.
//
// §33: nothing here is a dead end. Every row knows which page it belongs to
// and the mapping lives in one place -- an event kind that nothing can click
// through to would be a row an operator can see and not investigate, which is
// the whole failure the drill-down rule exists to prevent.

import { useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import { Badge, Body, Chain, Freshly, clock, short, usd } from "../lib/ui";

export interface Event {
  kind: string;
  ts: number;
  chain: string | null;
  title: string;
  label: string;
  detail: string;
  usd?: number | null;
  ok?: boolean;
  target: string | number;
  token?: string;
  wallet?: string;
  /** Grouped provider errors: how many identical failures this row stands for. */
  count?: number;
}

const ICON: Record<string, string> = {
  alert: "!",
  signal: "◈",
  watch_started: "◉",
  watch_stopped: "◌",
  scan: "⌕",
  command: "›",
  provider_error: "⚠",
  trade: "⇄",
};

export function eventHref(e: Event): string | null {
  switch (e.kind) {
    case "alert":
      return `/admin/alerts/${e.target}`;
    case "signal":
    case "watch_started":
    case "watch_stopped":
    case "scan":
      return e.chain && e.token
        ? `/admin/tokens/${e.chain}/${e.token}`
        : "/admin/tokens";
    case "trade":
      return e.chain && e.wallet
        ? `/admin/wallets/${e.chain}/${e.wallet}`
        : "/admin/wallets";
    case "command":
      return `/admin/users/${e.target}`;
    case "provider_error":
      return "/admin/api";
    default:
      return null;
  }
}

function tone(e: Event): "ok" | "warn" | "bad" | "info" | "muted" {
  if (e.kind === "provider_error") return "bad";
  if (e.ok === false) return "warn";
  if (e.kind === "alert") return "info";
  return "muted";
}

export default function ActivityFeed({
  limit = 40,
  interval = 10,
  title = "Live activity",
  compact,
  query = "",
  pill = true,
}: {
  limit?: number;
  interval?: number;
  title?: string;
  compact?: boolean;
  /** The live pill on the panel. Off where the page's header already
   *  draws the pill for this SAME read (Activity: one read, one pill). */
  pill?: boolean;
  /** Extra filters (`&chain=…&kinds=…`), already encoded. The page that owns
   *  the filters passes the same string to its own read, so the two share
   *  one request in the live store. */
  query?: string;
}) {
  const nav = useNavigate();
  const live = useLive<{ events: Event[] }>(`/activity?limit=${limit}${query}`, {
    interval,
    isEmpty: (d) => !(d as { events: Event[] }).events?.length,
  });

  return (
    <section className="panel feed-panel">
      <header>
        <h2>{title}</h2>
        {pill && (
          <Freshly
            state={live.state}
            updatedAt={live.updatedAt}
            error={live.error}
          />
        )}
      </header>
      <Body
        live={live}
        what="the activity feed"
        empty={query
          ? "Nothing matches these filters in this window. Nothing is broken — widen the time range or clear a filter."
          : "Nothing has happened in the last 24 hours. The bot records alerts, scans, watches and provider failures here as they occur."}
      >
        {(d) => (
          <ol className={`feed ${compact ? "compact" : ""}`}>
            {d.events.map((e, i) => {
              const to = eventHref(e);
              return (
                <li
                  key={`${e.kind}-${e.ts}-${i}`}
                  className={`feed-row k-${e.kind} ${to ? "clickable" : ""}`}
                  onClick={to ? () => nav(to) : undefined}
                >
                  <span className="feed-time mono">{clock(e.ts)}</span>
                  <span className={`feed-icon ${e.kind}`}>
                    {ICON[e.kind] ?? "•"}
                  </span>
                  <Badge tone={tone(e)}>{e.label}</Badge>
                  {e.count != null && e.count > 1 && (
                    <b className="warn" title="identical failures, grouped">× {e.count}</b>
                  )}
                  {e.chain && <Chain chain={e.chain} />}
                  <span className="feed-title">{e.title}</span>
                  <span className="feed-detail">
                    {e.detail?.length > 26 ? short(e.detail, 10, 6) : e.detail}
                  </span>
                  <span className="feed-usd">
                    {e.usd != null ? usd(e.usd) : ""}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </Body>
    </section>
  );
}
