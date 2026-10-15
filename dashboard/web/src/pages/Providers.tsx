// Providers: every data source, what state it is in, and what it costs.
//
// The page that existed only as a block inside /health and a tab nobody
// found. A provider is either configured, unsupported on its plan, cooling
// down after a 429, or answering — and those four are completely different
// problems that all looked like "no data" from the outside.
//
// Env var NAMES, never values. The rule the whole repository follows, and
// the reason this page can be opened in a screen share.

import { useState } from "react";
import { REFRESH, useLive } from "../lib/refresh";
import { hourWord, type HourUsage } from "../lib/providerhour";
import { Badge, Body, Freshly, Panel, Table, num } from "../lib/ui";
import { HeliusQuotaBlocks, heliusExhausted, heliusKeyName, type HeliusQuota,
         State, Verdict, words } from "./OpsCommon";
import { PageHeader } from "../components/PageHeader";
import { ProviderFailureBlock, type ProviderState } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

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
  /** DexScreener's own cooldown (`state: "cooling"`), in seconds. */
  cooling_for?: number | null;
}

interface Doc {
  providers: Provider[];
  plan: Record<string, string[]>;
  backfill_queue: Record<string, number | null>;
}

// The provider layer's own words, mapped onto §37's. `ok` is the only one
// that becomes HEALTHY: `unavailable` means no key, which must never read
// as a fault, and `unsupported` means the plan refuses — which is neither a
// fault nor a success. No key is "not set up" in the table, its note and
// the verdict alike (the qa-discovery audit, L7: three words for one state).
const AS_STATE: Record<string, string> = {
  ok: "HEALTHY",
  rate_limited: "DEGRADED",
  unsupported: "UNSUPPORTED",
  unavailable: "NOT_SET_UP",
};

/** /health `providers_1h`: each provider's calls over the last hour, or the
 *  reason that read failed. */
type Hour = Record<string, HourUsage> | { error: string };

interface Refusal {
  state: ProviderState;
  until: number | null;
  /** Where it was read: the registry NOW (a cooldown, the plan) or the
   *  last hour's calls. The tiles count each apart. */
  from: "cooldown" | "plan" | "hour";
  reason?: string;
}

/**
 * A provider that is REFUSING, as the provider block's state: cooling down
 * after a 429 (DexScreener says `cooling`), refused by its plan, or -- read
 * from the calls it was actually asked -- refusing or failing them over the
 * last hour (`hourWord`, the Command Centre's word). The registry alone
 * calls every keyless index "ok" whatever it answered, so it cannot say a
 * provider is answering (the review, M2). No key is not a refusal -- it is
 * "not set up", never a fault -- and a provider that answers is not listed.
 */
function refusal(p: Provider, readAt: number | null, hour: Record<string, HourUsage> | null):
    Refusal | null {
  // A cooldown counts from when the server answered, not from this render.
  const now = Math.floor((readAt ?? Date.now()) / 1000);
  if (p.state === "rate_limited" || p.cooldown_s)
    return { state: "rate_limited", from: "cooldown",
             until: p.cooldown_s ? now + p.cooldown_s : null };
  if (p.state === "cooling")
    return { state: "rate_limited", from: "cooldown",
             until: p.cooling_for ? now + p.cooling_for : null };
  if (p.state === "unsupported") return { state: "unsupported", from: "plan", until: null };
  const u = hour?.[p.provider];
  if (!u || !u.calls) return null;
  const word = hourWord(u);
  if (word === "RATE LIMITED")
    return { state: "rate_limited", from: "hour", until: null,
             reason: `${num(u.rate_limited)} of its ${num(u.calls)} calls in the last hour were refused for asking too often. Nothing was concluded from the refusals.` };
  if (word === "FAILING")
    return { state: "failed", from: "hour", until: null,
             reason: `${num(u.failures)} of its ${num(u.calls)} calls in the last hour failed. What is missing is not a finding about the data.` };
  return null;
}

export default function Providers() {
  const live = useLive<Doc>("/providers", { interval: REFRESH.steady });
  // The per-provider table is the raw diagnostics: folded, and rendered
  // only while open.
  const [every, setEvery] = useState(false);
  const [plan, setPlan] = useState(false);
  // HELIUS'S ALLOWANCE lives on /health (audit/helius_quota), not on the
  // provider registry's row -- which said "ok" while the key answered "max
  // usage reached". The status bar polls /health every 20s on every page,
  // so the SAME path and interval here are one request, not a new clock.
  // The same read carries the last hour's calls per provider
  // (`providers_1h`), which is what "answering" is measured from.
  const health = useLive<{ providers?: { helius_quota?: HeliusQuota };
                           providers_1h?: Hour }>(
    "/health", { interval: 20 });
  const helius = heliusExhausted(health.data?.providers?.helius_quota);
  const h1 = health.data?.providers_1h;
  const hour = h1 && !("error" in h1) ? h1 as Record<string, HourUsage> : null;
  // The verdict waits for BOTH reads (the review, L1): drawn from /providers
  // alone it said "All configured providers answering" with Helius out of
  // credits until /health landed -- or for good, had that read failed. A
  // /health that failed outright (or could not count the hour) is drawn as
  // what it is: only cooldowns and plan refusals are known.
  const hourKnown = hour !== null;
  const healthIn = health.data != null || health.state === "error";
  const rows = live.data?.providers ?? null;
  const judged = (rows ?? []).filter((p) => p.configured
    // A used-up Helius key is named by its own block, once.
    && !(p.provider === "helius" && helius.length))
    .map((p) => ({ p, r: refusal(p, live.updatedAt, hour) }));
  const refusing = judged.filter((j) => j.r);
  const calm = judged.filter((j) => !j.r).map((j) => j.p);
  const used = (p: Provider) => (hour?.[p.provider]?.calls ?? 0) > 0;
  // ANSWERING IS MEASURED: called in the last hour, and most of it came back.
  const answering = calm.filter((p) => used(p) && hourWord(hour![p.provider]) === "OK");
  const shaky = calm.filter((p) => used(p) && hourWord(hour![p.provider]) === "DEGRADED");
  // Not called in the last hour: nothing measured, so neither answering
  // nor refusing.
  const idle = calm.filter((p) => !used(p));
  const unset = (rows ?? []).filter((p) => !p.configured);
  const names = [...helius.map(heliusKeyName), ...refusing.map((j) => j.p.provider)];
  const list = (xs: Provider[]) => xs.map((p) => p.provider).join(", ");

  return (
    <div className="page">
      {/* The shared header; the env-var rule one hover away. */}
      <PageHeader
        title="Providers"
        note="Env var names only — a key's value never leaves the process. Configured and quota are read in this process: what this bot has spent since it started, not a reading from each provider's own dashboard. Nothing here calls a provider."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      {/* THE CONCLUSION FIRST (the 2026-10-14 UX brief: "All providers
          answering" / "2 providers refusing: ..."), counted from the same
          rows the table below draws -- configured providers only, because
          no key is "not set up", never a refusal. Each refusing provider is
          the shared provider block: named by the payload, its state in
          plain words, when calls resume. */}
      {rows && healthIn && (
        <>
          <Verdict
            tone={helius.length || refusing.some((j) => j.r!.state === "failed") ? "bad"
              : refusing.length || shaky.length ? "warn"
                : !hourKnown ? "muted" : answering.length ? "ok" : "muted"}
            icon={names.length || shaky.length ? "alert" : "plug"}
            title={names.length
              ? `${names.length} provider${names.length === 1 ? "" : "s"} refusing: ${names.join(", ")}`
              : !hourKnown ? "No provider is cooling down or refused by its plan"
                : shaky.length
                  ? `${shaky.length} provider${shaky.length === 1 ? "" : "s"} failing some calls: ${list(shaky)}`
                  : answering.length && !idle.length ? "All configured providers answering"
                    : answering.length ? "Every provider called in the last hour answered"
                      : judged.length ? "No provider was called in the last hour"
                        : "No provider is configured"}>
            <p className="sb-line sb-hint">
              {hourKnown
                ? `${num(answering.length)} answering in the last hour`
                : "Whether each one is answering is not known: the last hour's calls could not be read"}
              {names.length ? `, ${num(names.length)} refusing` : ""}
              {shaky.length
                ? `; ${num(shaky.length)} answering with some calls failing (${shaky.map((p) =>
                    `${p.provider}: ${num(hour![p.provider].failures)} of ${num(hour![p.provider].calls)}`).join(", ")})`
                : ""}
              {/* COUNTS, the names one hover away (the qa-discovery audit,
                  M10: the line was a run-on list of thirteen provider ids);
                  every one is a row of "Every provider" below. */}
              {hourKnown && idle.length
                ? <>; <span className="has-tip" title={list(idle)}>{num(idle.length)} not called in the last hour</span>, so not judged</>
                : ""}
              {unset.length
                ? <>; <span className="has-tip" title={list(unset)}>{num(unset.length)} not set up</span> (no key, so nothing is asked of {unset.length === 1 ? "it" : "them"})</>
                : ""}.
            </p>
          </Verdict>
          <HeliusQuotaBlocks q={health.data?.providers?.helius_quota} />
          {refusing.length > 0 && (
            <div className="verdict-stack">
              {refusing.map(({ p, r }) => (
                <ProviderFailureBlock key={p.provider} provider={p.provider}
                                      state={r!.state} until={r!.until}
                                      reason={r!.state === "unsupported" && p.unsupported?.length
                                        ? `Its plan refuses: ${p.unsupported.join(", ")}. A limit of the provider, not a fault.`
                                        : r!.reason}
                                      action={r!.from === "hour"
                                        ? "API Usage lists the refused calls." : undefined}
                                      details={p.last_error ?? null} />
              ))}
            </div>
          )}
        </>
      )}

      <Panel title="State">
        <Body live={live} what="the provider list">
          {(d) => {
            const on = d.providers.filter((p) => p.configured);
            // The SAME reading as the verdict above (`refusal`): these
            // counted `cooldown_s` only, and said "Cooling down 0" under
            // "dexscreener refusing" -- a keyless index cools down by
            // `state`, not by a cooldown field (seen in this track's QA).
            // Each tile counts one SOURCE of the refusal, so the three add
            // up to the verdict's providers (a used-up Helius key apart:
            // its block says it).
            const by = (from: Refusal["from"]) => d.providers.filter(
              (p) => p.configured && !(p.provider === "helius" && helius.length)
                && refusal(p, live.updatedAt, hour)?.from === from);
            const cooling = by("cooldown");
            const unsupported = by("plan");
            const lastHour = by("hour");
            return (
              // min 130 in a panel (here and on every System page): a phone
              // leaves a panel ~300px, and at the row's default 160 every
              // short figure took a row of its own (seen in this track's QA).
              <SummaryRow label="Providers at a glance" min={130}>
                <SummaryTile label="Configured" value={on.length}
                             basis={`${d.providers.length} known`} />
                {/* A zero is plain, never green (L7: two zeros green, one
                    plain); only a count that needs a look carries a tone. */}
                <SummaryTile label="Cooling down" value={cooling.length}
                             tone={cooling.length ? "warn" : undefined}
                             basis="rate limited; the fallback is in use" />
                <SummaryTile label="Refused by plan" value={unsupported.length}
                             tone={unsupported.length ? "warn" : undefined} />
                {/* Unknown is not zero: no hour read, no figure. */}
                <SummaryTile label="Refusing calls · 1h" loading={!healthIn}
                             value={hourKnown ? lastHour.length : null}
                             tone={lastHour.length ? "warn" : undefined}
                             basis={hourKnown ? "429s, or most calls failing, in the last hour"
                               : "the last hour's calls could not be read"} />
                <SummaryTile label="Backfill queue"
                             value={num(d.backfill_queue?.queue_depth ?? null)}
                             basis="bounded wallet-history jobs waiting" />
              </SummaryRow>
            );
          }}
        </Body>
      </Panel>

      <details className="run-more diag" open={every}
               onToggle={(e) => setEvery((e.target as HTMLDetailsElement).open)}>
        <summary>
          Every provider: state, env var names, today's calls, cooldowns and the last error
          {rows && <span className="diag-sum"> · {num(rows.length)} known</span>}
        </summary>
        {every && (
      <Panel title="Every provider"
             note="Not set up means no key is set — not that the provider is down">
        <Body live={live} what="the provider list">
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
                // No key: nothing is asked of it, said the same way for
                // every such row (L7: "—" for one, "0" for the rest).
                !p.configured
                  ? <span className="muted" title="No key is set, so nothing is asked of it">—</span>
                  : p.calls_today != null ? num(p.calls_today) : <span className="muted">—</span>,
                p.remaining_today != null ? num(p.remaining_today) : <span className="muted">—</span>,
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
        )}
      </details>

      {/* THE ROUTING PLAN IS A DIAGNOSTIC (the qa-discovery audit, M10: the
          page's biggest open section was raw routing keys -- "solana:history",
          "primary:helius → secondary:solscan" -- against the brief's "raw
          details only when necessary, collapsed"). Folded like Every
          provider; its order wraps, so a phone never scrolls for it. */}
      <details className="run-more diag" open={plan}
               onToggle={(e) => setPlan((e.target as HTMLDetailsElement).open)}>
        <summary>
          Who answers what: the order each chain and data kind is tried in
          {live.data?.plan && <span className="diag-sum"> · {num(Object.keys(live.data.plan).length)} routes</span>}
        </summary>
        {plan && (
      <Panel title="Who answers what"
             note="The order each chain and data kind is tried in">
        <Body live={live} what="the provider plan" empty="No plan is registered.">
          {(d) => (
            <Table
              head={["Chain and kind", "Order"]}
              wrap={[false, true]}
              empty="No plan is registered."
              rows={Object.entries(d.plan ?? {}).map(([k, v]) => [
                <code>{k}</code>,
                <span className="muted">{words(v.join(" → "))}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
        )}
      </details>
    </div>
  );
}
