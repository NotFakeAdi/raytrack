// What a listed watch can DO, said the same way on every page.
//
// The owner, 2026-10-21: "it feels like the watchlist is rigged and not
// working properly with alerts". Three kinds of watch were drawn as one --
// a green "Watching", a countdown and "0 alerts" -- and only one of them can
// ever send a buyer alert. The server decides which (`watch_service.can_alert`
// and its ENGINE rows); this file only says it, so the Watchboard, Watches,
// the token page and the Tokens list cannot word it four ways.
//
//   alerting      a live /watch seat on Solana, Ethereum or Base
//   cannot_alert  a seat on BNB or Robinhood: placed and priced, never swept
//   engine        the wallet engine measuring a tracked wallet's buy: never on
//                 the webhook, never judged, so no buyer alert by design

import { Badge } from "../lib/ui";

export type WatchKind = "alerting" | "cannot_alert" | "engine";

/** The server's sentence (`watch_service.ENGINE_NOTE`), for a payload from
 *  before it carried one. A test holds the two equal. */
export const ENGINE_NOTE = "engine · measures outcomes, no buyer alerts";

/** A row's kind: the server's, else read from its source (an older server
 *  sent `source` and no `kind`). */
export function kindOf(w: { kind?: string | null; source?: string | null }): WatchKind {
  if (w.kind === "alerting" || w.kind === "cannot_alert" || w.kind === "engine") return w.kind;
  return w.source === "engine" ? "engine" : "alerting";
}

/** The tag every surface draws beside a watch. */
export function WatchKindTag({ kind, rooms, chain, note }: {
  kind: WatchKind; rooms?: number | null; chain?: string | null; note?: string | null;
}) {
  if (kind === "engine") {
    return (
      <Badge tone="muted"
             title="Opened by the wallet engine when a tracked wallet bought. It records what the token did next; it is not on the webhook and is never judged, so it sends no buyer alert.">
        {note || ENGINE_NOTE}
      </Badge>
    );
  }
  if (kind === "cannot_alert") {
    return (
      <Badge tone="warn"
             title={`${chain ?? "This chain"} has no wallet history, so nothing sweeps it for buys: the watch tracks price and stays listed, but it cannot alert on a wallet.`}>
        placed · cannot alert
      </Badge>
    );
  }
  return (
    // What the tag rests on, said in its tip (the watchlist review,
    // 2026-10-21): the chain is swept, and on Solana that sweep is the Helius
    // webhook -- the top bar says when its last push failed.
    <Badge tone="ok"
           title={chain === "solana"
             ? "A live /watch seat on Solana: buys reach the bot through the Helius webhook, and a judged buy is sent to the rooms that hold it. The top bar says when the webhook's last push failed."
             : "A live /watch seat on a chain the poller sweeps for buys: a judged buy here is sent to the rooms that hold it."}>
      alerting{rooms != null ? ` · ${rooms} room${rooms === 1 ? "" : "s"}` : ""}
    </Badge>
  );
}

/** Alerts on a watch that can never alert are n/a -- never a 0, which would
 *  read as "watched and nothing happened". */
export function AlertsCell({ kind, alerts }: { kind: WatchKind; alerts: number | null | undefined }) {
  if (kind === "engine") {
    return <span className="muted" title="An engine watch sends no buyer alerts, so there is no count to show.">n/a</span>;
  }
  if (alerts == null) return <span className="muted" title="The count was not in the answer.">—</span>;
  return alerts ? <b>{alerts.toLocaleString()}</b> : <>0</>;
}
