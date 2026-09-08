import { Link } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Dot, Freshly, Missing, Panel, Stat, Table, num,
} from "../lib/ui";

interface H {
  ok: boolean;
  store: { backend: string; connected: boolean; schema_version?: number;
           tables?: number };
  db_latency_ms: number | null; db_error: string | null;
  explorers: Record<string, string> | string;
  market: string;
  claude: { configured: boolean; note?: string };
  watches: { active: number; by_chain: Record<string, number> };
  providers_1h: Record<string, { calls: number; live: number; failures: number;
                                 rate_limited: number; avg_ms: number | null }>
                | { error: string };
  chains: { key: string; name: string; capabilities: string[];
            missing_signals: string[]; watching: number }[];
  uptime_seconds: number;
}

export default function Health() {
  const live = useLive<H>("/health", { interval: 15 });

  return (
    <>
      <div className="page-head">
        <h1>Health</h1>
        <span className="sub">counted from calls already made, never probed</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live}>
        {(d) => (
          <>
            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Bot" big
                    value={<><Dot tone="ok" /> online</>}
                    hint={`up ${Math.floor((d.uptime_seconds ?? 0) / 3600)}h`} />
              <Stat label="Active watches" value={num(d.watches?.active)}
                    to="/admin/live" big />
              <Stat label="Database"
                    value={<><Dot tone={d.store?.connected ? "ok" : "bad"} />{" "}
                      {d.store?.backend}</>}
                    hint={d.db_error ?? (d.db_latency_ms != null
                      ? `${d.db_latency_ms}ms round trip` : undefined)}
                    tone={d.db_error ? "bad" : undefined} />
              <Stat label="Schema" value={num(d.store?.schema_version)}
                    hint={`${num(d.store?.tables)} tables`} />
              <Stat label="Claude"
                    value={<><Dot tone={d.claude?.configured ? "ok" : "off"} />{" "}
                      {d.claude?.configured ? "on" : "off"}</>}
                    hint="enrichment only — watching never needs it" />
            </div>

            <div className="grid two">
              <Panel title="Explorers"
                     note="A refusal is the host having a bad minute, not a verdict on a token.">
                {typeof d.explorers === "object" ? (
                  <Table
                    dense
                    head={["Chain", "State"]}
                    rows={Object.entries(d.explorers).map(([k, v]) => [
                      <Chain chain={k} />,
                      String(v).includes("refus")
                        ? <Badge tone="warn">{String(v)}</Badge>
                        : <Badge tone="ok">{String(v)}</Badge>,
                    ])}
                  />
                ) : (
                  <p className="empty">{String(d.explorers)}</p>
                )}
                <p className="empty">{d.market}</p>
              </Panel>

              <Panel title="Providers, last hour"
                     actions={<Link to="/admin/api">detail →</Link>}>
                {"error" in (d.providers_1h ?? {}) ? (
                  <p className="empty">
                    {(d.providers_1h as { error: string }).error}
                  </p>
                ) : (
                  <Table
                    dense
                    head={["Provider", "Calls", "Live", "Fails", "429", "ms"]}
                    rows={Object.entries(
                      d.providers_1h as Record<string, {
                        calls: number; live: number; failures: number;
                        rate_limited: number; avg_ms: number | null }>,
                    ).map(([n, u]) => [
                      n, num(u.calls), num(u.live),
                      u.failures ? <span className="bad">{num(u.failures)}</span> : "0",
                      u.rate_limited ? <span className="warn">{num(u.rate_limited)}</span> : "0",
                      num(u.avg_ms),
                    ])}
                    empty="No provider call in the last hour."
                  />
                )}
              </Panel>
            </div>

            <Panel title="Chains"
                   note="Cannot look for = a signal with no free source on that chain, not one the bot looked for and did not find.">
              <Table
                head={["Chain", "Watching", "Capabilities", "Cannot look for"]}
                rows={(d.chains ?? []).map((c) => [
                  <span><Chain chain={c.key} /> {c.name}</span>,
                  num(c.watching),
                  <span className="muted small">{c.capabilities.length}</span>,
                  <Missing signals={c.missing_signals} />,
                ])}
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}
