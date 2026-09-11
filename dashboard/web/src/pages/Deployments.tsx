// Deployment Intelligence: what just launched, and who launched it.
//
// The Telegram card is deliberately short (§24) — this is where the deep
// investigation lives (§54). So the page shows things the card cannot: the
// deployments that were DISMISSED and why, the deployers behind repeat
// launches, and the record of everything the feed saw rather than only what
// cleared an alert bar.
//
// The page holds no scoring, no trigger names and no thresholds. Trigger
// labels, filter names, threshold bounds and which chains can answer what all
// come from /deployments/vocabulary, because a TypeScript copy of those stops
// matching the day one is renamed in Python — the same rule Discovery.tsx and
// the tracking panel already follow.

import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api, download } from "../lib/api";
import {
  Badge,
  Chain,
  Copy,
  Panel,
  Stat,
  Table,
  ago,
  num,
  short,
  usd,
} from "../lib/ui";

interface ChainOpt {
  key: string;
  name: string;
  can_wealth: boolean;
  can_history: boolean;
  /** B10: does this chain see the CREATION, or only a pool appearing? */
  creation_detection: boolean;
  creation_note: string | null;
}
interface Vocab {
  triggers: { key: string; name: string }[];
  filters: { key: string; name: string }[];
  thresholds: { key: string; name: string; default: number }[];
  chains: ChainOpt[];
  dormant_options: number[];
}
interface Deployment {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  deployer: string | null;
  deployed_at: number | null;
  detected_at: number;
  quality: string | null;
  deployer_via: string | null;
  factory: string | null;
  fdv_usd: number | null;
  liq_usd: number | null;
  excluded: string | null;
  exclude_detail: string | null;
  source: string;
  stage: number;
  /** §5. What was actually SEEN, what we could establish, and what the
   *  alert pipeline made of it — three separate questions. */
  kind: string | null;
  resolution: string | null;
  creation_state: string | null;
  disposition: string | null;
  status: string | null;
}
/** §19/§29. One vocabulary for tradeability, everywhere it is shown.
 *
 * NOT_CHECKED renders as its own state rather than as a blank cell: an empty
 * cell reads as a pass, and the whole point of this column is that unknown is
 * not pass. */
const TRADEABLE_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  BUYABLE_SELLABLE_VERIFIED: "ok",
  BUYABLE_ONLY: "warn",
  SELLABILITY_UNKNOWN: "warn",
  BUYABILITY_UNKNOWN: "warn",
  NO_ACTIONABLE_ROUTE: "bad",
  NO_POOL: "bad",
  TOO_ILLIQUID: "bad",
  PROVIDER_UNAVAILABLE: "muted",
  UNSUPPORTED: "muted",
  NOT_CHECKED: "muted",
};

const TRADEABLE_WORDS: Record<string, string> = {
  BUYABLE_SELLABLE_VERIFIED: "a route was quoted in both directions",
  BUYABLE_ONLY: "a buy routes; the sell leg was refused",
  SELLABILITY_UNKNOWN: "a buy routes; the sell could not be established",
  BUYABILITY_UNKNOWN: "the buy leg could not be established",
  NO_ACTIONABLE_ROUTE: "the venue reports this token cannot be traded",
  NO_POOL: "no pool yet, so there is nothing to route through",
  TOO_ILLIQUID: "the pool is too thin for a quote to mean anything",
  PROVIDER_UNAVAILABLE: "the quote provider could not be reached",
  UNSUPPORTED: "no quote path exists for this chain — not a fault",
  NOT_CHECKED: "not checked",
};

function Tradeable({ state }: { state?: string }) {
  const k = state ?? "NOT_CHECKED";
  const label =
    k === "BUYABLE_SELLABLE_VERIFIED" ? "verified"
      : k === "BUYABLE_ONLY" ? "buy only"
      : k === "NO_ACTIONABLE_ROUTE" ? "no route"
      : k === "UNSUPPORTED" ? "n/a here"
      : k === "NOT_CHECKED" ? "not checked"
      : k.toLowerCase().replace(/_/g, " ");
  return (
    <Badge tone={TRADEABLE_TONE[k] ?? "muted"} title={TRADEABLE_WORDS[k] ?? k}>
      {label}
    </Badge>
  );
}

const RISK_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  LOW: "ok", MEDIUM: "warn", HIGH: "warn", CRITICAL: "bad",
  UNKNOWN: "muted", NOT_CHECKED: "muted",
};

function RiskCell({ level, flags }: { level?: string; flags?: string[] }) {
  const k = level ?? "NOT_CHECKED";
  const hint = (flags ?? []).length
    ? (flags ?? []).join(", ")
    : k === "UNKNOWN"
      ? "checks could not be completed — this is a coverage gap, not a verdict"
      : "nothing flagged";
  return (
    <Badge tone={RISK_TONE[k] ?? "muted"} title={hint}>
      {k.toLowerCase()}
    </Badge>
  );
}


/** §5. What RayTrack is telling you to DO — not what it found. Deliberately
 *  no green tone for INTELLIGENCE_ONLY: §9 forbids success styling for
 *  anything unverified. */
const ACT_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  ACTIONABLE: "ok",
  INTELLIGENCE_ONLY: "muted",
  BLOCKED: "bad",
  NOT_CHECKED: "muted",
};
const ACT_WORDS: Record<string, string> = {
  ACTIONABLE: "a route was verified and the risk policy passed",
  INTELLIGENCE_ONLY: "worth recording, not something to act on",
  BLOCKED: "a confirmed condition or your policy refused it",
  NOT_CHECKED: "not evaluated",
};

function Actionable({ mode, why }: { mode?: string; why?: string | null }) {
  const k = mode ?? "NOT_CHECKED";
  return (
    <Badge tone={ACT_TONE[k] ?? "muted"} title={why || ACT_WORDS[k] || k}>
      {k === "INTELLIGENCE_ONLY" ? "intel only" : k.toLowerCase()}
    </Badge>
  );
}


interface Alert {
  actionability?: string;
  actionability_why?: string | null;
  /** §15: one row per (deployment, trigger); these are the chats
   *  it went to. `delivered` counts the ones with a message id --
   *  a row written by a FAILED send has none. */
  chats?: number;
  delivered?: number;
  deliveries?: { chat_id: number; message_id: number | null;
                 delivered: boolean }[];
  name?: string | null;
  fdv_usd?: number | null;
  liq_usd?: number | null;
  tradeability_state?: string;
  risk_level?: string;
  risk_flags?: string[];
  funnel_stage?: string | null;
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  trigger: string;
  score: number | null;
  band: string | null;
  deployer: string | null;
  deployer_worth: number | null;
  funder: string | null;
  funder_worth: number | null;
  funding_usd: number | null;
  dormancy_days: number | null;
  dormancy_conf: number | null;
  prior_deploys: number | null;
  quality: string | null;
  sent_at: number;
  evidence: { why?: string[]; missing?: string[] } | null;
}
interface TopDeployer {
  chain: string;
  deployer: string;
  deployments: number;
  alerts: number;
  alerted: boolean;
  repeat: boolean;
  first_deploy: number | null;
  latest_deploy: number | null;
  best_score: number | null;
  worth: number | null;
  dormancy_days: number | null;
  resolution: string | null;
  creation_state: string | null;
  last_seen: number;
}
/** B14: the stages between "seen" and "sent". */
/** §13. The ORDERED stage walk, distinct from `Funnel` above: that one
 *  counts detected/resolved/enriched/alerted, this one says where a
 *  deployment's progress ENDED, including the tradeability and risk-gate
 *  stages that predate neither. */
interface Stages {
  total: number;
  stages: {
    stage: string; meaning: string; reached: number;
    stopped_here: number; pct_of_total: number | null;
  }[];
  note: string;
}

interface Funnel {
  detected: number;
  deployer_resolved: number;
  deployer_unknown: number;
  enriched: number;
  alerted: number;
  not_evaluable: number;
  evaluable: number;
  resolution: Record<string, number>;
  disposition: Record<string, number>;
  excluded: Record<string, number>;
  by_event: Record<string, number>;
  by_creation_state: Record<string, number>;
  states: Record<string, { label: string; evaluable: boolean }>;
}

const WINDOWS = ["1h", "6h", "24h", "7d", "30d", "all"];

/** §31. Everything below is DERIVED server-side from the live settings and
 *  the same trigger/threshold mapping the pipeline decides with, so the page
 *  cannot describe a rule the code does not follow. */
interface Rules {
  enabled: boolean;
  headline: string;
  chains: {
    key: string;
    name: string;
    selected: boolean;
    limitation: string | null;
  }[];
  thresholds: {
    key: string;
    name: string;
    display: string;
    applies_to: string[];
    applies_to_all: boolean;
  }[];
  triggers: {
    key: string;
    name: string;
    enabled: boolean;
    /** The one-line premise: what this rule is looking for. */
    premise: string;
    /** The live thresholds this rule actually consults, in words. */
    conditions: string[];
    sentence: string;
    not_applicable: string[];
    pending?: string;
  }[];
  filters: { key: string; name: string; enabled: boolean }[];
  will_not_alert: string[];
  steps?: { stage: string; text: string; detail?: string }[];
  modes?: { mode: string; label: string; sends: boolean;
            when: string[] }[];
  risk?: {
    policy: { key: string; name: string; value: unknown; default: unknown;
              why: string; blocks: string | null }[];
    coverage: { chain: string; tradeability: string }[];
    lp_note: string;
    never_says: string[];
  };
  vocabulary: {
    disposition: Record<string, { plain: string }>;
    resolution: Record<
      string,
      { plain: string; outlook: string; evaluable: boolean }
    >;
    events: Record<string, string>;
  };
}

/** One supported launchpad, as the detector recorded it (Part H2). */
interface LaunchpadRow {
  key: string;
  name: string;
  state: string;
  detected: number;
  alerts: number;
  /** The best attribution tier seen in the window, or null if none. */
  confidence: string | null;
  /** A front end that issues through another platform's program. */
  issues_through: string | null;
  /** Seconds since the last attributed launch, or null. */
  last_seen_age: number | null;
  attribution: string;
  why: string;
}
interface Launchpads {
  now: number;
  protocols: LaunchpadRow[];
  unmatched_labels: Record<string, number>;
  labels_read: number;
}

// The same words `/deployerstatus` uses, and the same colours as its dots:
// a verdict the bot calls green is not amber here.
const LP_TONE: Record<string, "ok" | "warn" | "muted"> = {
  VERIFIED: "ok",
  PROVIDER_CONFIRMED: "ok",
  PARTIAL: "warn",
  NOT_DETECTED: "warn",
  UNVERIFIED: "muted",
  UNSUPPORTED: "muted",
};

type Tab = "alerts" | "feed" | "launchpads" | "unresolved" | "deployers";

const TABS: { key: Tab; label: string }[] = [
  { key: "alerts", label: "Alerts" },
  { key: "feed", label: "Detected" },
  { key: "launchpads", label: "Launchpads" },
  { key: "deployers", label: "Deployers" },
  // §6. "Dismissed" said the system had judged these and refused them. Most
  // of them it could not read at all, which is a different thing entirely
  // and the one an operator most needs to tell apart.
  { key: "unresolved", label: "Unresolved" },
];

export default function Deployments() {
  const [vocab, setVocab] = useState<Vocab | null>(null);
  const [tab, setTab] = useState<Tab>("alerts");
  const [window_, setWindow] = useState("24h");
  const [chain, setChain] = useState("");
  const [trigger, setTrigger] = useState("");
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [feed, setFeed] = useState<Deployment[]>([]);
  const [deployers, setDeployers] = useState<TopDeployer[]>([]);
  const [launchpads, setLaunchpads] = useState<Launchpads | null>(null);
  const [funnel, setFunnel] = useState<Funnel | null>(null);
  const [stages, setStages] = useState<Stages | null>(null);
  const [deployerStats, setDeployerStats] = useState<Record<
    string,
    number
  > | null>(null);
  const [rules, setRules] = useState<Rules | null>(null);
  // §1: details COLLAPSED by default. The panel's job is to answer the
  // question in seven lines; the full policy is one click away.
  const [showRules, setShowRules] = useState(false);
  /** B12: a discovered deployer need not have alerted to be worth seeing. */
  const [onlyAlerted, setOnlyAlerted] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .get<Vocab>("/deployments/vocabulary")
      .then(setVocab)
      .catch((e: ApiError) => setErr(e.message));
  }, []);

  const load = useCallback(async () => {
    setBusy(true);
    setErr(null);
    try {
      if (tab === "alerts") {
        const q = new URLSearchParams({ window: window_ });
        if (trigger) q.set("trigger", trigger);
        const r = await api.get<{ alerts: Alert[] }>(
          `/deployments/alerts?${q}`,
        );
        setAlerts(r.alerts ?? []);
      } else if (tab === "launchpads") {
        // Stored rows only: the route reads what the detector recorded and
        // calls no provider, so opening this tab costs nothing upstream.
        const r = await api.get<Launchpads>(
          `/deployments/launchpads?window=${window_}`,
        );
        setLaunchpads(r);
      } else if (tab === "deployers") {
        const q = new URLSearchParams({ window: window_ });
        if (onlyAlerted) q.set("only_alerted", "true");
        if (chain) q.set("chain", chain);
        const r = await api.get<{
          deployers: TopDeployer[];
          summary: Record<string, number>;
        }>(`/deployments/rich?${q}`);
        setDeployers(r.deployers ?? []);
        setDeployerStats(r.summary ?? null);
      } else {
        const q = new URLSearchParams({ window: window_, limit: "200" });
        if (chain) q.set("chain", chain);
        q.set("excluded", tab === "unresolved" ? "true" : "false");
        const r = await api.get<{ deployments: Deployment[] }>(
          `/deployments?${q}`,
        );
        setFeed(r.deployments ?? []);
      }
    } catch (e) {
      // A failed refresh shows STALE and an error, never zeros — an empty
      // table and an unreachable server must not look the same.
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [tab, window_, chain, trigger, onlyAlerted]);

  // The funnel is window-scoped and cheap, and it is the first thing an
  // operator needs when the alert list is empty — so it loads alongside
  // whichever tab is open rather than being a tab of its own.
  useEffect(() => {
    api
      .get<Rules>("/deployments/rules")
      .then(setRules)
      .catch(() => setRules(null));
  }, []);

  useEffect(() => {
    api
      .get<Funnel>(`/deployments/funnel?window=${window_}`)
      .then(setFunnel)
      .catch(() => setFunnel(null));
    api
      .get<Stages>(`/deployments/stages?window=${window_}`)
      .then(setStages)
      .catch(() => setStages(null));
  }, [window_]);

  useEffect(() => {
    void load();
  }, [load]);

  const triggerName = useMemo(() => {
    const m = new Map((vocab?.triggers ?? []).map((t) => [t.key, t.name]));
    return (k: string) => m.get(k) ?? k;
  }, [vocab]);

  const blindChains = (vocab?.chains ?? []).filter((c) => !c.can_wealth);

  return (
    <div className="page">
      <header className="page-head">
        <h1>Deployment Intelligence</h1>
        <p className="sub">
          New deployments across every supported chain, the wallet behind each
          one, and what we could and could not establish about it.
        </p>
      </header>

      {err && <p className="error">{err}</p>}

      {/* Said once, at the top, rather than discovered from empty columns
          further down: two chains can see a deployment and never read the
          wallet that made it. */}
      {blindChains.length > 0 && (
        <p className="note">
          {blindChains.map((c) => c.name).join(" and ")}:{" "}
          deployments are visible, but wallet wealth and history are not
          readable there — no explorer exists for them. Rows from those chains
          show a deployer and nothing about it.
        </p>
      )}

      <div className="filters">
        <label>
          Window
          <select value={window_} onChange={(e) => setWindow(e.target.value)}>
            {WINDOWS.map((w) => (
              <option key={w} value={w}>
                {w}
              </option>
            ))}
          </select>
        </label>
        {tab !== "alerts" && tab !== "deployers" && tab !== "launchpads" && (
          <label>
            Chain
            <select value={chain} onChange={(e) => setChain(e.target.value)}>
              <option value="">All</option>
              {(vocab?.chains ?? []).map((c) => (
                <option key={c.key} value={c.key}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {tab === "alerts" && (
          <label>
            Trigger
            <select value={trigger} onChange={(e) => setTrigger(e.target.value)}>
              <option value="">All</option>
              {(vocab?.triggers ?? []).map((t) => (
                <option key={t.key} value={t.key}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <button onClick={() => void load()} disabled={busy}>
          {busy ? "Loading…" : "Refresh"}
        </button>
        <span className="spacer" />
        {/* The export matches the filter. A download that quietly returned
            everything while the page showed a filtered view is a file that
            does not say what the reader thinks it says. */}
        {(["txt", "csv", "json"] as const).map((f) => (
          <button
            key={f}
            className="ghost"
            onClick={() =>
              void download(
                `/deployments/export?fmt=${f}&window=${window_}` +
                  (trigger ? `&trigger=${trigger}` : ""),
              )
            }
          >
            {f.toUpperCase()}
          </button>
        ))}
      </div>

      {/* A DIV, not a <nav>. The stylesheet has a bare `nav { ... }` rule for
          the sidebar — column direction, 100vh, a right border, sticky — and a
          second <nav> on the page inherited all of it, so these four buttons
          rendered as a full-width stack instead of a tab strip. Nothing
          errored and tsc was perfectly happy; it only showed up in a
          screenshot. The active class is `active`, which is what
          `.tabs button.active` actually styles — `on` matched no rule, so the
          selected tab was not highlighted either. */}
      <div className="tabs">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={tab === t.key ? "active" : ""}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* §31/§4A. The first thing on the page, because it is the first
          question: "what exactly causes RayTrack to send me one of these?"
          Every sentence is generated from the live settings and the real
          trigger/threshold mapping — change a threshold and the wording
          changes with it. */}
      {tab === "alerts" && rules && (
        <Panel
          title="When will I get an alert?"
          note={rules.headline}
          actions={
            <button className="ghost" onClick={() => setShowRules(!showRules)}>
              {showRules ? "Hide details" : "Show details"}
            </button>
          }
        >
          {/* §4. Seven short conditions and a table, in place of five cards
              of prose. The prose was accurate and nobody read it: §1 says an
              operator must not have to read a paragraph to learn whether a
              rule is on. Every value here is still GENERATED from the live
              settings -- only the shape changed. */}
          <div>
            <div>
              <h4>What has to happen</h4>
              <ol className="steps two-up">
                {(rules.steps ?? []).map((st, i) => (
                  <li key={i} title={st.detail}>
                    {st.text}
                    {st.detail && <i className="muted"> ⓘ</i>}
                  </li>
                ))}
              </ol>
            </div>
            <div>
              <h4>Your rules</h4>
              <Table
                dense
                head={["Rule", "State", "What it looks for", "Requires"]}
                rows={rules.triggers.map((t) => [
                  <b key="n" title={t.sentence}>{t.name}</b>,
                  t.pending ? (
                    <Badge key="s" tone="muted"
                           title={`Not built yet — ${t.pending}. Shown rather than hidden, because a rule that cannot fire must not look like one that simply has not.`}>
                      CANNOT FIRE
                    </Badge>
                  ) : t.enabled ? (
                    <Badge key="s" tone="ok">ON</Badge>
                  ) : (
                    <Badge key="s" tone="muted">OFF</Badge>
                  ),
                  <span key="p" className="small">{t.premise}</span>,
                  t.pending ? (
                    <i key="c" className="muted">nothing feeds it yet</i>
                  ) : t.conditions?.length ? (
                    <span key="c" className="small">
                      {t.conditions.join("; ")}
                    </span>
                  ) : (
                    <i key="c" className="muted">no threshold applies</i>
                  ),
                ])}
              />
            </div>
          </div>

          {/* The one policy line that is the same for every rule, so it is
              said once rather than repeated down a column. */}
          {rules.risk && (
            <p className="note">
              Route checks:{" "}
              {rules.risk.coverage
                .map((c) => `${c.chain} — ${c.tradeability}`)
                .join(" · ")}
              . {rules.risk.lp_note}
            </p>
          )}

          {showRules && (
            <>
              <div className="split">
                <div>
                  <h4>Your thresholds</h4>
                  <Table
                    dense
                    head={["Setting", "Value", "Applies to"]}
                    rows={rules.thresholds.map((t) => [
                      t.name,
                      <b key="v">{t.display}</b>,
                      t.applies_to_all ? (
                        <i key="a" className="muted">every trigger</i>
                      ) : (
                        t.applies_to.join(", ")
                      ),
                    ])}
                  />
                </div>
                <div>
                  <h4>What will not alert</h4>
                  <ul className="reasons">
                    {rules.will_not_alert.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              </div>

              {/* §14. What actually reaches Telegram, in three outcomes,
                  generated from the live policy rather than written as page
                  copy -- the copy here has drifted twice already. */}
              {rules.modes && (
                <div className="rulebook">
                  {rules.modes.map((m) => (
                    <div key={m.mode}
                         className={`rule ${m.sends ? "on" : "off"}`}>
                      <h4>
                        {m.label}
                        {m.sends ? "" : " — not sent to Telegram"}
                      </h4>
                      <ul className="reasons">
                        {m.when.map((w, i) => <li key={i}>{w}</li>)}
                      </ul>
                    </div>
                  ))}
                </div>
              )}

              {rules.risk && (
                <div>
                  <h4>Tradeability and risk policy</h4>
                  <Table
                    dense
                    head={["Setting", "Value", "Blocks"]}
                    rows={rules.risk.policy.map((r) => [
                      <span key="n" title={r.why}>{r.name}</span>,
                      <b key="v">{String(r.value)}</b>,
                      r.blocks ?? <i key="b" className="muted">nothing</i>,
                    ])}
                  />
                  <p className="note">
                    This page never says {rules.risk.never_says.join(", ")}.
                    Security is evidence, not a guarantee.
                  </p>
                </div>
              )}

              {rules.chains.some((c) => c.selected && c.limitation) && (
                <p className="note">
                  {rules.chains
                    .filter((c) => c.selected && c.limitation)
                    .map((c) => `${c.name}: ${c.limitation}`)
                    .join(" · ")}
                </p>
              )}
            </>
          )}
        </Panel>
      )}

      {/* §13. "No alert" is not an answer; "stopped at X" is. Ordered, so
          the drop-off between two adjacent stages is readable without
          knowing what either one means. */}
      {tab === "alerts" && stages && stages.total > 0 && (
        <Panel title="Where deployments stop" note={stages.note}>
          <Table
            dense
            head={["Stage", "What it means", "Reached", "Stopped here", "%"]}
            rows={stages.stages.map((st) => [
              <b key="s">{st.stage.toLowerCase().replace(/_/g, " ")}</b>,
              <i key="m" className="muted">{st.meaning}</i>,
              num(st.reached),
              st.stopped_here
                ? <span key="x" className="bad">{num(st.stopped_here)}</span>
                : <span key="x" className="muted">0</span>,
              st.pct_of_total != null ? `${st.pct_of_total}%` : "—",
            ])}
          />
        </Panel>
      )}

      {tab === "alerts" && (
        <Panel
          title="Deployment alerts"
          note="What cleared a configured trigger and was sent to Telegram."
        >
          <Table
            empty="No deployment alerts in this window."
            head={[
              "When",
              "Token",
              "Trigger",
              "Signal",
              "Alert",
              "Tradeable",
              "Risk",
              "Sent to",
              "Deployer",
              "Worth",
              "Funder",
              "Why",
            ]}
            rows={alerts.map((a) => [
              ago(a.sent_at),
              <span key="t">
                <Chain chain={a.chain} /> ${a.symbol ?? "?"}{" "}
                {a.name ? <i className="muted">{a.name}</i> : null}{" "}
                <Copy value={a.token} />
                {a.fdv_usd || a.liq_usd ? (
                  <i className="muted small">
                    {" "}
                    {a.fdv_usd ? `MC ${usd(a.fdv_usd)}` : ""}
                    {a.fdv_usd && a.liq_usd ? " · " : ""}
                    {a.liq_usd ? `LIQ ${usd(a.liq_usd)}` : ""}
                  </i>
                ) : null}
              </span>,
              <Badge key="g" tone="info">
                {triggerName(a.trigger)}
              </Badge>,
              a.score === null ? (
                "—"
              ) : (
                <span key="s">
                  <b>{num(a.score)}</b> {a.band ?? ""}
                </span>
              ),
              /* §11: the signal says how interesting the DEPLOYER is. These
                 two say whether the token can be traded and what is wrong
                 with it, and they sit beside it so a 98 over an unsellable
                 token is visible at a glance rather than by opening a row. */
              <Actionable key="ac" mode={a.actionability}
                          why={a.actionability_why} />,
              <Tradeable key="tr" state={a.tradeability_state} />,
              <RiskCell key="rk" level={a.risk_level} flags={a.risk_flags} />,
              /* §15: two chats receiving one finding is one alert delivered
                 twice, which the flat table rendered as two deployments. */
              <span key="ch" title={(a.deliveries ?? [])
                .map((d) => `${d.chat_id}${d.delivered ? "" : " (failed)"}`)
                .join(", ")}>
                {a.chats && a.chats > 1
                  ? `${a.delivered ?? 0}/${a.chats} chats`
                  : a.delivered === 0
                    ? <i className="bad">not delivered</i>
                    : "1 chat"}
              </span>,
              a.deployer ? (
                <span key="d">
                  {short(a.deployer)} <Copy value={a.deployer} />
                </span>
              ) : (
                "—"
              ),
              usd(a.deployer_worth),
              a.funder ? (
                <span key="f">
                  {short(a.funder)} <Copy value={a.funder} />
                  {a.funding_usd ? ` · ${usd(a.funding_usd)}` : ""}
                </span>
              ) : (
                "—"
              ),
              <span key="w" className="why">
                {(a.evidence?.why ?? []).slice(0, 2).join(" · ") || "—"}
                {a.evidence?.missing?.length ? (
                  <i className="muted">
                    {" "}
                    (not checked: {a.evidence.missing.join(", ")})
                  </i>
                ) : null}
              </span>,
            ])}
          />
        </Panel>
      )}

      {(tab === "feed" || tab === "unresolved") && (
        <Panel
          title={tab === "feed" ? "Everything detected" : "Unresolved"}
          note={
            tab === "feed"
              ? "Every new deployment the chain-wide feed saw, alerted or not — this is the record first-ever and dormancy verdicts are built from."
              : "Deployments RayTrack could not fully read, or that were filtered before any alert was considered. Most of these were never judged — they were unreadable. Nothing is deleted."
          }
        >
          <Table
            dense
            empty={
              tab === "feed"
                ? "Nothing detected in this window."
                : "Everything in this window was readable."
            }
            head={[
              "Detected",
              "Token",
              "Event",
              "MC",
              "Liq",
              "Deployer",
              tab === "unresolved"
                ? "What we could not establish"
                : "Resolution",
              "Alert",
            ]}
            rows={feed.map((d) => [
              ago(d.detected_at),
              <span key="t">
                <Chain chain={d.chain} /> ${d.symbol ?? "?"}{" "}
                <Copy value={d.token} />
              </span>,
              // §5. A mint, a pool and a confirmed creation are three
              // different events and were all called "deployments".
              <Badge
                key="e"
                tone={
                  d.kind === "token_creation"
                    ? "ok"
                    : d.kind === "pool_created"
                      ? "info"
                      : "muted"
                }
                title={rules?.vocabulary?.events?.[d.kind ?? ""] ?? undefined}
              >
                {(d.kind ?? "unknown").replace(/_/g, " ").toUpperCase()}
              </Badge>,
              usd(d.fdv_usd),
              usd(d.liq_usd),
              d.deployer ? (
                <span key="d">
                  {short(d.deployer)} <Copy value={d.deployer} />
                </span>
              ) : (
                <i key="d" className="muted">
                  not identified
                </i>
              ),
              // The plain sentence first, the code in the tooltip (§1).
              //
              // Order matters, and getting it wrong was visible on screen:
              // this used to read `resolution` and then guess a code out of
              // whatever preceded the first colon of `exclude_detail`. An
              // ESTABLISHED_TOKEN row has a plain-English detail with no
              // colon in it, so the guess produced nothing and the cell said
              // "pending" -- on a row whose neighbouring column already said
              // "An existing token minting, not a new launch". Two columns
              // contradicting each other about one row.
              //
              // The stored CODE is the answer wherever there is one. The
              // colon parse survives only as the last resort for rows written
              // before `excluded` was a column, and it can no longer invent a
              // state out of a sentence that merely contains a colon.
              (() => {
                const raw = d.exclude_detail || "";
                const head = raw.split(":")[0];
                const legacy =
                  head && /^[A-Z][A-Z_]+$/.test(head) ? head : null;
                const state = d.resolution ?? d.excluded ?? legacy;
                if (!state)
                  return (
                    <i key="r" className="muted" title="This candidate has not been assessed yet.">
                      not assessed yet
                    </i>
                  );
                const v = rules?.vocabulary?.resolution?.[state];
                // A RESOLUTION state says what the deployer lookup did. An
                // EXCLUSION code says why the candidate was dropped -- and
                // the Alert column already prints that, so repeating it here
                // gave every row two identical cells. When the lookup never
                // ran, the honest answer to "what could not be established"
                // is that nobody looked, and the reason is a hover away.
                if (!v)
                  return (
                    <span key="r" className="muted"
                          title={`${state}${raw ? ` — ${raw}` : ""}`}>
                      no deployer lookup was attempted
                    </span>
                  );
                return (
                  <span key="r" title={`${state}${raw ? ` — ${raw}` : ""}`}>
                    <Badge tone={v.evaluable ? "ok" : "warn"}>{v.plain}</Badge>
                    {v.outlook ? <i className="muted"> {v.outlook}</i> : null}
                  </span>
                );
              })(),
              // §29: never render a provider failure as an alert decision.
              (() => {
                const dis = d.disposition;
                if (d.status === "ALERTED")
                  return (
                    <Badge key="a" tone="ok">
                      Sent
                    </Badge>
                  );
                if (!dis)
                  return (
                    <i key="a" className="muted">
                      not evaluated
                    </i>
                  );
                const v = rules?.vocabulary?.disposition?.[dis];
                return (
                  <span key="a" title={dis}>
                    <Badge tone={dis === "WOULD_ALERT" ? "ok" : "muted"}>
                      {v?.plain ?? dis}
                    </Badge>
                  </span>
                );
              })(),
            ])}
          />
        </Panel>
      )}

      {tab === "launchpads" && (
        <Panel
          title="Launchpads"
          note="Which platform each launch came from, and how sure we are. Read from what the detector recorded — nothing here is inferred from a token's name or website."
        >
          {launchpads && (
            <div className="stat-row">
              <Stat
                label="Attributed"
                value={num(
                  launchpads.protocols.reduce((a, p) => a + p.detected, 0),
                )}
                hint="launches attributed to a supported platform in this window"
              />
              <Stat
                label="Provider labels read"
                value={num(launchpads.labels_read)}
                hint="a label is read for every claimed Solana launch"
              />
              <Stat
                label="Unrecognised labels"
                value={num(
                  Object.values(launchpads.unmatched_labels).reduce(
                    (a, n) => a + n,
                    0,
                  ),
                )}
                hint="labels a provider gave that no supported platform matches"
              />
            </div>
          )}
          <Table
            empty="No launchpad data for this window."
            head={[
              "Launchpad",
              "State",
              "Launches",
              "Alerts",
              "Confidence",
              "Last seen",
              "Why",
            ]}
            rows={(launchpads?.protocols ?? []).map((p) => {
              const via = p.issues_through
                ? (launchpads?.protocols.find(
                    (o) => o.key === p.issues_through,
                  )?.name ?? p.issues_through)
                : null;
              return [
                <span key="n">
                  <b>{p.name}</b>
                  {via && (
                    <>
                      <br />
                      <small className="muted">issues through {via}</small>
                    </>
                  )}
                </span>,
                <Badge key="s" tone={LP_TONE[p.state] ?? "muted"}>
                  {p.state.replace(/_/g, " ")}
                </Badge>,
                num(p.detected),
                num(p.alerts),
                p.confidence ?? (
                  <i key="c" className="muted">
                    —
                  </i>
                ),
                p.last_seen_age === null || !launchpads
                  ? "—"
                  : ago(launchpads.now - p.last_seen_age),
                <small key="w" className="muted">
                  {p.why}
                </small>,
              ];
            })}
          />
          {launchpads &&
            Object.keys(launchpads.unmatched_labels).length > 0 && (
              <p className="note">
                Labels no supported platform matches:{" "}
                {Object.entries(launchpads.unmatched_labels)
                  .sort((a, b) => b[1] - a[1])
                  .map(([k, n]) => `${k} (${num(n)})`)
                  .join(", ")}
                . These launches are recorded with no platform rather than
                guessed at.
              </p>
            )}
        </Panel>
      )}

      {tab === "deployers" && (
        <Panel
          title="Discovered deployers"
          note="Every wallet the feed has seen deploy, whether or not it ever produced an alert. A wallet appearing repeatedly is the thing worth looking at."
        >
          {/* §7. The header an operator reads before the table: how many
              wallets, how many came back, how many we could not identify.
              Counted over the window rather than over the visible rows. */}
          {deployerStats && (
            <div className="stat-row">
              <Stat
                label="Unique deployers"
                value={num(deployerStats.unique_deployers)}
              />
              <Stat label="Repeat" value={num(deployerStats.repeat)} />
              <Stat label="Rich" value={num(deployerStats.rich)} />
              <Stat label="Dormant" value={num(deployerStats.dormant)} />
              <Stat label="Alerted" value={num(deployerStats.alerted)} />
              <Stat
                label="Unidentified deployments"
                value={num(deployerStats.unresolved_deployments)}
                hint="deployments whose wallet we could not establish — not wallets"
              />
            </div>
          )}
          <div className="filters">
            <label className="check">
              <input
                type="checkbox"
                checked={onlyAlerted}
                onChange={(e) => setOnlyAlerted(e.target.checked)}
              />
              Only ones that alerted
            </label>
            <span className="note">
              This tab used to show only wallets that had produced an alert,
              so with zero alerts it was empty while thousands of discovered
              deployers sat in the record.
            </span>
          </div>
          <Table
            empty="No deployers discovered in this window."
            head={[
              "Deployer",
              "Chain",
              "Deploys",
              "First",
              "Latest",
              "Alerts",
              "Best signal",
              "Wealth",
              "Resolution",
            ]}
            rows={deployers.map((d) => [
              <span key="d">
                {short(d.deployer)} <Copy value={d.deployer} />
                {d.repeat && (
                  <Badge tone="info" title="more than one deployment on record">
                    REPEAT ×{num(d.deployments)}
                  </Badge>
                )}
              </span>,
              <Chain key="c" chain={d.chain} />,
              num(d.deployments),
              ago(d.first_deploy),
              ago(d.latest_deploy),
              d.alerted ? (
                <Badge key="a" tone="ok">
                  {num(d.alerts)}
                </Badge>
              ) : (
                <i key="a" className="muted">
                  none
                </i>
              ),
              d.best_score === null ? (
                <i key="s" className="muted">
                  not scored
                </i>
              ) : (
                <b key="s">{num(d.best_score)}</b>
              ),
              // Unknown is not zero: a wallet nobody priced is not a poor one.
              d.worth === null ? (
                <i key="w" className="muted">
                  not measured
                </i>
              ) : (
                usd(d.worth)
              ),
              <span key="r">
                {d.resolution ? (
                  <Badge
                    tone={
                      d.resolution === "DEPLOYER_RESOLVED" ? "ok" : "warn"
                    }
                  >
                    {d.resolution}
                  </Badge>
                ) : (
                  <i className="muted">pending</i>
                )}
                {d.creation_state === "CREATION_CONFIRMED" && (
                  <Badge tone="ok" title="the creation transaction is established">
                    CREATION
                  </Badge>
                )}
              </span>,
            ])}
          />
        </Panel>
      )}

      {/* B14. "deployers = 0" used to be read off "alerts = 0", which
          conflates a system that judged everything and found nothing worth
          sending with one that never got far enough to judge. These are the
          stages between. */}
      {funnel && (
        <Panel
          title="Where the window went"
          note="Every stage between a deployment being seen and a card being sent."
        >
          <div className="stat-row">
            <Stat label="Detected" value={num(funnel.detected)} />
            <Stat
              label="Deployer resolved"
              value={num(funnel.deployer_resolved)}
            />
            <Stat
              label="Deployer unknown"
              value={num(funnel.deployer_unknown)}
            />
            <Stat label="Enriched" value={num(funnel.enriched)} />
            <Stat label="Alerted" value={num(funnel.alerted)} />
          </div>
          {funnel.not_evaluable > 0 && (
            <p className="note">
              <b>{num(funnel.not_evaluable)}</b> of these were never evaluable
              — the pipeline could not read enough to reach a verdict, so
              their absence from the alert list is a coverage gap rather than a
              decision. {num(funnel.evaluable)} were evaluable.
            </p>
          )}
          {/* §C5. Three different events. Calling a routine mint a
              deployment is what put USDC in the record, so the page names
              what was actually seen rather than totalling them as one. */}
          <h4>What kind of event these were</h4>
          <Table
            dense
            empty="Nothing detected in this window."
            head={["Event", "Count", "What it means"]}
            rows={Object.entries(funnel.by_event ?? {}).map(([k, n]) => [
              <Badge
                key="e"
                tone={
                  k === "token_creation"
                    ? "ok"
                    : k === "pool_created"
                      ? "info"
                      : "muted"
                }
              >
                {k.toUpperCase()}
              </Badge>,
              num(n),
              k === "token_creation"
                ? "established as the transaction that created the token"
                : k === "pool_created"
                  ? "a pool appeared; says nothing about when the token was made"
                  : "a zero-address mint — evidence, not yet a verdict",
            ])}
          />
          {Object.keys(funnel.by_creation_state ?? {}).length > 0 && (
            <Table
              dense
              head={["Creation evidence", "Count"]}
              rows={Object.entries(funnel.by_creation_state ?? {}).map(
                ([k, n]) => [
                  <Badge
                    key="c"
                    tone={
                      k === "CREATION_CONFIRMED"
                        ? "ok"
                        : k === "CREATION_REFUTED"
                          ? "bad"
                          : "muted"
                    }
                  >
                    {k}
                  </Badge>,
                  num(n),
                ],
              )}
            />
          )}
          <h4>Why a deployer is unknown</h4>
          <Table
            dense
            empty="Every deployment resolved."
            head={["State", "Count", "Is this a verdict?"]}
            rows={Object.entries(funnel.resolution ?? {})
              .filter(([k]) => k !== "DEPLOYER_RESOLVED")
              .map(([k, n]) => [
                <span key="s">
                  <Badge tone={funnel.states?.[k]?.evaluable ? "warn" : "bad"}>
                    {k}
                  </Badge>{" "}
                  <i className="muted">{funnel.states?.[k]?.label ?? ""}</i>
                </span>,
                num(n),
                funnel.states?.[k]?.evaluable
                  ? "yes — a finding"
                  : "no — a coverage gap",
              ])}
          />
          {/* Not "why a RESOLVED deployment did not alert": the disposition
              of an unresolved row is NO_DEPLOYER, so that heading described a
              table containing rows it excluded by name. The two questions are
              already split above; this is the whole candidate outcome. */}
          <h4>What happened to each candidate</h4>
          <Table
            dense
            empty="Nothing reached a verdict in this window."
            head={["Outcome", "Count"]}
            rows={Object.entries(funnel.disposition ?? {}).map(([k, n]) => [
              <Badge key="d" tone={k === "WOULD_ALERT" ? "ok" : "muted"}>
                {k}
              </Badge>,
              num(n),
            ])}
          />
        </Panel>
      )}

      {/* B10. This said "a new-pool feed across all five chains", which
          stopped being true when the chain-wide creation scan shipped and
          was never corrected — three chains detect the creation itself now,
          and two genuinely cannot. Built from the vocabulary's own
          capability flags rather than a sentence, so it cannot go stale
          again the way the sentence did. */}
      <Panel
        title="What detection actually sees"
        note="Two different events, and the difference matters: a creation is seen before anyone can buy, a pool only once they can."
      >
        <Table
          dense
          head={["Chain", "Detection", "What that means"]}
          rows={(vocab?.chains ?? []).map((c) => [
            <Chain key="c" chain={c.key} />,
            c.creation_detection ? (
              <Badge key="d" tone="ok">
                TOKEN_CREATION
              </Badge>
            ) : (
              <Badge key="d" tone="info">
                POOL_DISCOVERY
              </Badge>
            ),
            c.creation_detection
              ? "the launch is seen at creation, before a pool exists"
              : c.creation_note ||
                "no free source can watch this chain for creations; launches are seen when a pool appears",
          ])}
        />
      </Panel>
    </div>
  );
}
