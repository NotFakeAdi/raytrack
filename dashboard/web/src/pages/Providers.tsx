// Providers: every data source, what state it is in, and what it costs.
//
// The page that existed only as a block inside /health and a tab nobody
// found. A provider is either configured, unsupported on its plan, cooling
// down after a 429, or answering — and those four are completely different
// problems that all looked like "no data" from the outside.
//
// Env var NAMES, never values. The rule the whole repository follows, and
// the reason this page can be opened in a screen share.

import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Panel, Stat, Table, num } from "../lib/ui";
import { State, words } from "./OpsCommon";

interface Provider {
  provider: string;
  configured: boolean;
  env: string[];
  state: string;
  cooldown_s?: number | null;
  calls_today?: number | null;
  remaining_today?: number | null;
  day_budget?: number | null;
  last_error?: string | null;
  unsupported?: string[];
  integrated?: boolean;
  would_add?: string;
}

interface Doc {
  providers: Provider[];
  plan: Record<string, string[]>;
  backfill_queue: Record<string, number | null>;
}

// The provider layer's own words, mapped onto §37's. `ok` is the only one
// that becomes HEALTHY: `unavailable` means no key, which is
// NOT_CONFIGURED and must never read as a fault, and `unsupported` means
// the plan refuses — which is neither a fault nor a success.
const AS_STATE: Record<string, string> = {
  ok: "HEALTHY",
  rate_limited: "DEGRADED",
  unsupported: "UNSUPPORTED",
  unavailable: "NOT_CONFIGURED",
};

export default function Providers() {
  const live = useLive<Doc>("/providers", { interval: REFRESH.steady });

  return (
    <div className="page">
      <header className="page-head">
        <h1>Providers</h1>
        <p className="sub">
          Configured, cooling down, refused by the plan, or answering. Env
          var names only — a key's value never leaves the process.
        </p>
      </header>

      <Panel title="State" live={live}>
        <Body live={live}>
          {(d) => {
            const on = d.providers.filter((p) => p.configured);
            const cooling = d.providers.filter((p) => p.cooldown_s);
            const unsupported = d.providers.filter(
              (p) => p.state === "unsupported");
            return (
              <div className="kpis">
                <Stat label="Configured" big value={on.length}
                      hint={`${d.providers.length} known`} />
                <Stat label="Cooling down" value={cooling.length}
                      tone={cooling.length ? "warn" : "ok"}
                      hint="rate limited; the fallback is in use" />
                <Stat label="Refused by plan" value={unsupported.length}
                      tone={unsupported.length ? "warn" : undefined} />
                <Stat label="Backfill queue"
                      value={num(d.backfill_queue?.queue_depth ?? null)}
                      hint="bounded wallet-history jobs waiting" />
              </div>
            );
          }}
        </Body>
      </Panel>

      <Panel title="Every provider"
             note="Unavailable means no key is set — not that the provider is down">
        <Body live={live}>
          {(d) => (
            <Table
              head={["Provider", "State", "Env", "Today", "Remaining",
                     "Cooldown", "Last error"]}
              rows={d.providers.map((p) => [
                <>
                  {p.provider}
                  {p.integrated === false && (
                    <Badge tone="muted" title={p.would_add}>not wired</Badge>
                  )}
                </>,
                <State value={AS_STATE[p.state] ?? p.state.toUpperCase()}
                       title={p.unsupported?.length
                         ? `unsupported: ${p.unsupported.join(", ")}`
                         : undefined} />,
                <code className="muted">{p.env.join(", ")}</code>,
                p.calls_today ?? <span className="muted">—</span>,
                p.remaining_today ?? <span className="muted">—</span>,
                p.cooldown_s
                  ? <span className="warn">{p.cooldown_s}s</span>
                  : <span className="muted">—</span>,
                p.last_error
                  ? <span className="muted" title={p.last_error}>
                      {p.last_error.slice(0, 48)}
                    </span>
                  : <span className="muted">—</span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="Who answers what"
             note="The order each chain and data kind is tried in">
        <Body live={live} empty="No plan is registered.">
          {(d) => (
            <Table
              head={["Chain and kind", "Order"]}
              empty="No plan is registered."
              rows={Object.entries(d.plan ?? {}).map(([k, v]) => [
                <code>{k}</code>,
                <span className="muted">{words(v.join(" → "))}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}
