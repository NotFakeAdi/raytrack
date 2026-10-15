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
import { Badge, Body, Dot, Freshly, Panel, Table, num } from "../lib/ui";
import { HeliusQuotaBlocks, heliusExhausted, heliusKeyName, type HeliusQuota,
         State, Verdict, words } from "./OpsCommon";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock, ProviderFailureBlock, type ProviderState } from "../components/StateBlock";
import { ProgressBar } from "../components/ProgressBar";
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

type Tone = "ok" | "warn" | "bad" | "muted";

/**
 * ONE provider, ONE card (the redesign, 2026-10-15: Mission Control's
 * status tiles, 174.jpg). Its status as a chip -- from the SAME reading the
 * verdict counts (`refusal`, `hourWord`) -- then what it did in the last
 * hour, what it has spent today against its day's budget when it has one
 * (the real fraction, never a guess), and the env var NAMES it reads.
 */
function ProviderCard({ p, status, tone, hour, resumes, exhausted }: {
  p: Provider;
  status: string;
  tone: Tone;
  hour: HourUsage | null | undefined;
  resumes: number | null;
  exhausted: boolean;
}) {
  const budget = p.day_budget != null && p.remaining_today != null && p.day_budget > 0
    ? { used: Math.max(0, p.day_budget - p.remaining_today), of: p.day_budget } : null;
  return (
    <div className={`pv-card svc svc-${tone === "ok" || tone === "muted" ? "ok" : tone}`}>
      <div className="svc-head">
        <b>{p.provider}</b>
        {p.integrated === false && <Badge tone="muted" title={p.would_add}>not wired</Badge>}
        <Badge tone={tone}>{status}</Badge>
      </div>
      {(hour?.calls || p.calls_today != null) && (
      <dl className="pv-figs">
        {/* Not called is the chip's word ("Not called · 1h"), and the
            card said it twice (the review, D5): a figure only for calls. */}
        {hour?.calls ? (
          <div><dt>Last hour</dt>
            <dd>{num(hour.calls)} calls{hour.failures ? <>, <span className="bad">{num(hour.failures)} failed</span></> : ""}
              {hour.rate_limited ? <>, <span className="warn">{num(hour.rate_limited)} refused</span></> : ""}</dd></div>
        ) : null}
        {/* Today only where this process counts it: a keyless index has
            no day's count, and a dash on every card said nothing. */}
        {p.calls_today != null && (
          <div><dt>Today</dt><dd>{num(p.calls_today)} calls</dd></div>
        )}
      </dl>
      )}
      {budget && (
        <div className="svc-meter">
          <ProgressBar value={budget.used} max={budget.of} size="sm"
                       tone={budget.used >= budget.of ? "bad" : budget.used / budget.of > 0.8 ? "warn" : "accent"}
                       label={`${p.provider}: today's budget used`}
                       valueText={`${num(budget.used)} of ${num(budget.of)}`} />
          <span>{num(p.remaining_today)} of {num(budget.of)} left today</span>
        </div>
      )}
      {(resumes != null || exhausted) && (
        <p className="pv-note">{exhausted ? "Allowance used up: its block above says when it is checked."
          : `Cooling down; calls resume ${new Date(resumes! * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.`}</p>
      )}
      {p.env.length > 0 && (
        <code className="pv-env" title="Env var names only, never a value">{p.env.join(" · ")}</code>
      )}
    </div>
  );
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
  const verdictTone = helius.length || refusing.some((j) => j.r!.state === "failed") ? "bad"
    : refusing.length || shaky.length ? "warn"
      : !hourKnown ? "muted" : answering.length ? "ok" : "muted";

  // EACH CONFIGURED PROVIDER'S STATUS, from the verdict's own sets -- the
  // cards, the tally and the verdict cannot disagree. Problems first.
  const nowS = Math.floor((live.updatedAt ?? Date.now()) / 1000);
  const cards = (rows ?? []).filter((p) => p.configured).map((p) => {
    const exhausted = p.provider === "helius" && helius.length > 0;
    const r = refusing.find((j) => j.p === p)?.r ?? null;
    const [status, tone, rank]: [string, Tone, number] = exhausted ? ["Allowance used up", "bad", 0]
      : r?.state === "failed" ? ["Failing", "bad", 0]
        : r?.state === "rate_limited" ? ["Rate limited", "warn", 1]
          : r?.state === "unsupported" ? ["Refused by plan", "warn", 1]
            : shaky.includes(p) ? ["Some calls failing", "warn", 2]
              : answering.includes(p) ? ["Answering", "ok", 3]
                : !hourKnown ? ["Not judged", "muted", 4]
                  : ["Not called · 1h", "muted", 4];
    const resumes = r?.until ?? null;
    return { p, status, tone, rank, resumes: resumes && resumes > nowS ? resumes : null, exhausted };
  }).sort((a, b) => a.rank - b.rank);
  const tally: [string, Tone, number][] = [
    ["Answering", "ok", answering.length],
    ["Refusing", "warn", names.length],
    ["Some calls failing", "warn", shaky.length],
    ["Not called", "muted", hourKnown ? idle.length : 0],
  ];
  // The tally is over the CONFIGURED providers: no key is "not set up",
  // never a status of a provider in use -- those are their own list below.
  const configured = (rows ?? []).filter((p) => p.configured).length;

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
          rows the cards below draw -- configured providers only, because
          no key is "not set up", never a refusal. As the verdict CARD (the
          redesign, 2026-10-15): the one sentence, and every known provider
          counted by status beside it. Each refusing provider is then the
          shared provider block: named by the payload, its state in plain
          words, when calls resume. */}
      {rows && healthIn && (
        <>
          <section className={`card vh vh-${verdictTone}`} aria-label="Provider verdict">
            <div className="vh-main">
              <p className={`vh-word ${verdictTone}`}>
                {names.length ? "Refusing" : shaky.length ? "Some failing"
                  : !hourKnown ? "Not measured" : answering.length ? "Answering" : "Quiet"}
              </p>
              <Verdict
                tone={verdictTone}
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
                {/* ONLY WHAT THE TALLY BESIDE IT CANNOT SAY (the rd-command
                    review, D5): this line counted answering, refusing and
                    failing again, beside the legend that counts them, above
                    the cards that show them. The not-called and not-set-up
                    names stay one hover away. */}
                {(!hourKnown || idle.length > 0 || unset.length > 0) && (
                <p className="sb-line sb-hint">
                  {hourKnown ? "" : "Whether each one is answering is not known: the last hour's calls could not be read"}
                  {/* COUNTS, the names one hover away (the qa-discovery audit,
                      M10: the line was a run-on list of thirteen provider ids);
                      every one is a card or a chip below. */}
                  {hourKnown && idle.length
                    ? <><span className="has-tip" title={list(idle)}>{num(idle.length)} not called in the last hour</span>, so not judged</>
                    : ""}
                  {unset.length
                    ? <>{!hourKnown || idle.length ? "; " : ""}<span className="has-tip" title={list(unset)}>{num(unset.length)} not set up</span> (no key, so nothing is asked of {unset.length === 1 ? "it" : "them"})</>
                    : ""}
                  .
                </p>
                )}
              </Verdict>
            </div>
            <div className="vh-tally">
              <div className="vh-count">
                {/* ANSWERED, not "answering": a provider failing SOME calls
                    still answered the rest, and "1 of 5 answering" beside
                    "blockscout: 3 of 4 answered" read as four silent (the
                    review, D6). The legend splits the two. */}
                <b>{hourKnown ? answering.length + shaky.length : "—"}</b><span> of {num(configured)} configured answered · 1h</span>
              </div>
              <div className="vh-bar" role="img"
                   aria-label={tally.filter(([, , n]) => n).map(([w, , n]) => `${n} ${w.toLowerCase()}`).join(", ")}>
                {tally.filter(([, , n]) => n).map(([w, t, n]) => (
                  <span key={w} className={`vh-seg ${t}`} style={{ flexGrow: n }} />
                ))}
              </div>
              <ul className="vh-legend">
                {tally.filter(([, , n]) => n).map(([w, t, n]) => (
                  <li key={w}><Dot tone={t === "muted" ? "off" : t as "ok" | "warn" | "bad"} />{w} <b>{n}</b></li>
                ))}
              </ul>
            </div>
          </section>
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

      {/* THE KPI ROW (the redesign): the figures on the page itself, not in
          a "State" panel around them. */}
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
            <>
              <SummaryRow label="Providers at a glance" min={150}>
                <SummaryTile label="Configured" value={on.length}
                             basis={`${d.providers.length} known`} />
                {/* A zero is plain, never green (L7: two zeros green, one
                    plain); only a count that needs a look carries a tone. */}
                <SummaryTile label="Cooling down" value={cooling.length}
                             tone={cooling.length ? "warn" : undefined}
                             basis="rate limited; the fallback is in use" />
                <SummaryTile label="Refused by plan" value={unsupported.length}
                             tone={unsupported.length ? "warn" : undefined}
                             basis="the provider's limit, not a fault" />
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

              {/* THE WORKING AREA: one card per configured provider, problems
                  first, then the ones with no key as one quiet list. */}
              <section className="card">
                <div className="card-head">
                  <h2 className="card-title">Configured providers</h2>
                </div>
                {cards.length ? (
                  <div className="svc-grid pv-grid">
                    {cards.map((c) => (
                      <ProviderCard key={c.p.provider} p={c.p} status={c.status} tone={c.tone}
                                    hour={hour ? hour[c.p.provider] : null}
                                    resumes={c.resumes} exhausted={c.exhausted} />
                    ))}
                  </div>
                ) : (
                  <EmptyBlock title="No provider is configured."
                              checked="every provider the registry knows" />
                )}
              </section>
              {unset.length > 0 && (
                <section className="card">
                  <div className="card-head">
                    <h2 className="card-title">Not set up</h2>
                    <span className="muted small">No key is set, so nothing is asked of these. Not a fault.</span>
                  </div>
                  <ul className="pv-unset">
                    {unset.map((p) => (
                      <li key={p.provider} title={p.would_add ?? undefined}>
                        <b>{p.provider}</b>
                        <code>{p.env.join(" or ")}</code>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </>
          );
        }}
      </Body>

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
