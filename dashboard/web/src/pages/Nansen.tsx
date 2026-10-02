// The optional Nansen layer: whether it is on, what it has asked for, what
// that was quoted, and where it disagrees with RayTrack's own record.
//
// Two things this page refuses to do, both of which would be easy and both
// of which would make it useless:
//
//   · It never shows a dollar figure. Nansen bills in credits and the
//     credit-to-dollar rate belongs to a plan the server cannot read, so a
//     dollar total here would be invented — on the one page whose entire
//     job is to be trusted about cost.
//   · It never resolves a disagreement. Two sources differing is the
//     finding; picking the newer or the paid one would make every RayTrack
//     figure it touches unfalsifiable.
//
// "off" and "on but finding nothing" are shown as different states, which
// is the failure this repo has paid for more than once.
//
// TWO reads on their own paths: `/nansen/health` and `/nansen/usage`. Two
// paths, not two clocks on one path.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/nansen";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const RECON_TONE: Record<string, Tone> = {
  AGREE: "ok",
  DISAGREE: "warn",
  CONFLICT: "bad",
  NANSEN_ONLY: "info",
  RAYTRACK_ONLY: "muted",
  UNAVAILABLE: "muted",
};

interface HealthDoc {
  ok: boolean;
  enabled: boolean;
  configured: boolean;
  why_off: string | null;
  state: string;
  why: string | null;
  env: string[] | null;
  passes: number;
  last_pass_ts: number | null;
  last_pass_ms: number | null;
  errors: number;
  last_error: string | null;
  cooldown_s: number | null;
  allowlist: string[] | null;
  chains: string[] | null;
  counters: Record<string, unknown> | null;
  spent_today: { calls?: number; ok?: number; credits?: number | null;
                 cached?: number } | null;
  ledger: { last_request?: number | null; last_success?: number | null;
            last_error?: string | null; facts?: number;
            labels?: number } | null;
  endpoints: Record<string, { path: string; point_in_time: string;
                              subject: string; gives: string;
                              timeframes: string[];
                              /** Whether anything in the bot calls it.
                               *  Registered and called are different
                               *  facts, and seven were only the first. */
                              wired?: boolean }> | null;
  point_in_time_meaning: Record<string, string> | null;
  day_granularity: string;
  coverage_from: Record<string, string> | null;
  evidence_note: string;
  never_blended: string;
  state_: string;
}

interface UsageDoc {
  ok: boolean;
  window_hours: number;
  totals: Record<string, number> | null;
  by_endpoint: Record<string, {
    requests: number; cache_hits: number; credits: number | null;
    avg_latency_ms: number | null; by_state: Record<string, number>;
  }> | null;
  by_chain: Record<string, number> | null;
  credits: number | null;
  dollars: null;
  why_no_dollars: string;
  settings: Record<string, number> | null;
  counters: {
    remaining?: number | null; plan_notice?: string | null;
    exhausted?: boolean; day_credits?: number;
    day_credit_ceiling?: number | null;
    measured_costs?: Record<string, number> | null;
    cost_note?: string; plan_note?: string;
  } | null;
  refusals: Record<string, string> | null;
}

export default function Nansen() {
  const health = useLive<HealthDoc>(`${API}/health`,
                                    { interval: REFRESH.steady });
  const usage = useLive<UsageDoc>(`${API}/usage?hours=24`,
                                  { interval: REFRESH.steady });
  const recon = useLive<{ rows: Array<Record<string, unknown>>;
                          by_state: Record<string, number> | null;
                          meaning: Record<string, string> | null;
                          never_blended: string }>(
    `${API}/reconciliations?limit=50`, { interval: REFRESH.slow });

  return (
    <>
      <div className="page-head">
        <h1>Nansen</h1>
        <span className="sub">
          An optional enrichment layer. It adds evidence; it never replaces
          this bot's own record and cannot send an alert.
        </span>
        <span className="spacer" />
        <Freshly state={health.state} updatedAt={health.updatedAt}
                 error={health.error} />
      </div>

      <Body live={health} rows={5}>
        {(d) => (
          <>
            <Panel
              title="State"
              note="Switched off and not configured are different answers."
            >
              <div className="stats">
                <Stat label="Layer" big
                      tone={d.enabled ? undefined : "warn"}
                      value={<span>{d.enabled ? "on" : "off"}</span>}
                      hint={d.enabled ? "requests may be made"
                        : "no request is made"} />
                <Stat label="Key"
                      value={<span>{d.configured ? "set" : "not set"}</span>}
                      hint={(d.env ?? []).join(" or ")} />
                <Stat label="Passes" value={<span>{num(d.passes)}</span>}
                      hint={d.last_pass_ts ? ago(d.last_pass_ts) : "none yet"} />
                <Stat label="Errors"
                      tone={d.errors ? "warn" : undefined}
                      value={<span>{num(d.errors)}</span>}
                      hint={d.last_error ?? "none"} />
                <Stat label="Stored facts"
                      value={<span>{num(d.ledger?.facts ?? 0)}</span>}
                      hint={`${num(d.ledger?.labels ?? 0)} labels`} />
              </div>
              {!d.enabled && <p className="col-note">{d.why_off ?? d.why}</p>}
              {!!d.cooldown_s && (
                <p className="col-note">
                  Cooling down for {d.cooldown_s}s after a rate limit.
                </p>
              )}
              <p className="col-note">{d.evidence_note}</p>
            </Panel>

            {/* REGISTERED, not "in use". Seven of these are wrapped,
                TTL'd and budgeted with no caller anywhere, and the panel
                claimed all thirteen were being used -- on a paid provider,
                which is where that claim matters most. The server says
                which are wired. */}
            <Panel
              title="Endpoints registered"
              note="Each one verified against the live documentation, not from memory. “Wired” means something in the bot actually calls it."
            >
              <Table
                dense
                head={["Endpoint", "Wired", "Path", "About", "Historical", "Windows"]}
                rows={Object.entries(d.endpoints ?? {}).map(([k, v]) => [
                  <b key="k">{words(k)}</b>,
                  <Badge key="w" tone={v.wired ? "ok" : "muted"}
                         title={v.wired
                           ? "something in the bot calls this"
                           : "registered and budgeted, but nothing calls it yet"}>
                    {v.wired ? "wired" : "not called"}
                  </Badge>,
                  <span key="p" className="mono col-note">{v.path}</span>,
                  <span key="s">{v.subject}</span>,
                  // The distinction §13 turns on: an endpoint that can
                  // reconstruct a past day, and one that only knows now.
                  <Badge key="t"
                         tone={v.point_in_time === "POINT_IN_TIME"
                           ? "info" : "muted"}
                         title={(d.point_in_time_meaning ?? {})[
                           v.point_in_time] ?? ""}>
                    {v.point_in_time === "POINT_IN_TIME"
                      ? "as-of a day" : "now only"}
                  </Badge>,
                  <span key="w" className="col-note">
                    {(v.timeframes ?? []).join(", ") || "—"}
                  </span>,
                ])}
                empty="No endpoint is registered."
              />
              <p className="col-note">{d.day_granularity}</p>
            </Panel>
          </>
        )}
      </Body>

      <Body live={usage} rows={4}>
        {(u) => (
          <Panel
            title="What it has asked for"
            note="Requests and credits. Never a dollar figure — see below."
          >
            <div className="stats">
              <Stat label="Requests" big
                    value={<span>{num(u.totals?.requests ?? 0)}</span>}
                    hint={`last ${u.window_hours}h`} />
              <Stat label="Answered from storage"
                    value={<span>{num(u.totals?.cache_hits ?? 0)}</span>}
                    hint="requests not made" />
              <Stat label="Failed"
                    tone={(u.totals?.failed ?? 0) ? "warn" : undefined}
                    value={<span>{num(u.totals?.failed ?? 0)}</span>} />
              <Stat label="Rate limited"
                    value={<span>{num(u.totals?.rate_limited ?? 0)}</span>} />
              {/* Credits, or an honest blank. A credit total of zero over a
                  hundred calls would be a claim that they were free. */}
              <Stat label="Credits quoted"
                    value={<span>{u.credits == null ? "not quoted"
                      : u.credits.toFixed(2)}</span>}
                    hint="by the provider, per call" />
            </div>
            <Table
              dense
              head={["Endpoint", "Requests", "From storage", "Credits",
                     "Avg latency"]}
              rows={Object.entries(u.by_endpoint ?? {})
                .sort((a, b) => b[1].requests - a[1].requests)
                .map(([k, v]) => [
                  <b key="k">{words(k)}</b>,
                  <span key="r">{num(v.requests)}</span>,
                  <span key="c" className="muted">{num(v.cache_hits)}</span>,
                  <span key="x">{v.credits == null ? "—"
                    : v.credits.toFixed(2)}</span>,
                  <span key="l" className="muted">
                    {v.avg_latency_ms == null ? "—"
                      : `${Math.round(v.avg_latency_ms)}ms`}
                  </span>,
                ])}
              empty="Nothing has been requested in this window."
            />
            {!!u.by_chain && Object.keys(u.by_chain).length > 0 && (
              <Table
                dense
                head={["Chain", "Requests"]}
                rows={Object.entries(u.by_chain).map(([c, n]) => [
                  <span key="c">{c}</span>, <span key="n">{num(n)}</span>,
                ])}
              />
            )}
            {/* The balance the PROVIDER reports, not one this process
                counted. It survives a restart and accounts for credits
                spent elsewhere, which is why it is the number shown. */}
            <div className="stats">
              <Stat label="Credits remaining" big
                    tone={u.counters?.exhausted ? "warn" : undefined}
                    value={<span>{u.counters?.remaining == null
                      ? "not yet known"
                      : Math.round(u.counters.remaining)}</span>}
                    hint="reported by the provider on its own responses" />
              <Stat label="Spent today"
                    value={<span>{Math.round(
                      Number(u.counters?.day_credits ?? 0))}</span>}
                    hint={`of a ${u.counters?.day_credit_ceiling
                      ?? "—"} credit ceiling`} />
            </div>
            {u.counters?.plan_notice && (
              <p className="col-note">{u.counters.plan_notice}</p>
            )}
            <p className="col-note">{u.counters?.plan_note}</p>
            <Table
              dense
              head={["Endpoint", "Credits per call"]}
              rows={Object.entries(u.counters?.measured_costs ?? {})
                .sort((a, b) => b[1] - a[1])
                .map(([k, v]) => [
                  <span key="k">{words(k)}</span>,
                  <b key="v">{v}</b>,
                ])}
              empty="No cost has been measured yet."
            />
            <p className="col-note">{u.counters?.cost_note}</p>
            <div className="gap-note">
              <b>No dollar figure appears on this page.</b>{" "}
              {u.why_no_dollars}
            </div>
            <Table
              dense
              head={["Ceiling", "Value"]}
              rows={Object.entries(u.settings ?? {}).map(([k, v]) => [
                <span key="k" className="col-note">{words(k)}</span>,
                <span key="v">{v || "no limit"}</span>,
              ])}
            />
          </Panel>
        )}
      </Body>

      <Body live={recon} rows={4}>
        {(r) => (
          <Panel
            title="Where the two sources differ"
            note="Recorded, never resolved. There is no winner column."
          >
            <div className="stats">
              {Object.entries(r.by_state ?? {}).map(([k, n]) => (
                <Stat key={k} label={words(k)}
                      value={<span>{num(n)}</span>}
                      hint={(r.meaning ?? {})[k] ?? ""} />
              ))}
            </div>
            <Table
              dense
              head={["Subject", "Field", "RayTrack", "Nansen", "Verdict",
                     "Seen"]}
              rows={(r.rows ?? []).map((row, i) => [
                <span key="s" className="mono">
                  {String(row.subject ?? "").slice(0, 10)}…
                </span>,
                <span key="f">{words(String(row.field ?? ""))}</span>,
                <span key="rt">
                  {String(row.raytrack_text ?? row.raytrack_value ?? "—")}
                </span>,
                <span key="nn">
                  {String(row.nansen_text ?? row.nansen_value ?? "—")}
                </span>,
                <Badge key="v"
                       tone={RECON_TONE[String(row.state)] ?? "muted"}
                       title={String(row.why ?? "")}>
                  {words(String(row.state ?? ""))}
                </Badge>,
                <span key={`t${i}`} className="muted">
                  {ago(Number(row.nansen_retrieved_at) || null)}
                </span>,
              ])}
              empty="Nothing has been compared yet."
            />
            <p className="col-note">{r.never_blended}</p>
          </Panel>
        )}
      </Body>
    </>
  );
}
