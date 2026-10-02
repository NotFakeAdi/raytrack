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

import { useMemo, useState } from "react";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { SavedViews } from "../components/Workspace";
import ChainTabs from "../components/ChainTabs";
import ClearFilters from "../components/ClearFilters";
import Pager from "../components/Pager";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { type Launchpads, lpStatus, strong } from "../lib/launchpads";
import { usePeek } from "../components/QuickView";
import { Segmented } from "../components/Segmented";
import { Actionable, RiskCell, Tradeable } from "../lib/verdicts";
import { Link } from "react-router-dom";
import {
  Badge,
  Chain,
  Copy,
  Freshly,
  Panel,
  Stat,
  Table,
  WalletLink,
  ago,
  num,
  short,
  stamp,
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
  protocols?: { key: string; name: string }[];
  filter_values?: {
    tradeability: { key: string; meaning: string }[];
    risk: string[];
    actionability: string[];
  };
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
  /** Which launch platform, when one was established. Never from a name. */
  protocol?: string | null;
  protocol_confidence?: string | null;
  tradeability_state?: string;
  risk_level?: string;
  risk_flags?: string[];
  actionability?: string;
  actionability_why?: string | null;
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
  protocol?: string | null;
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
const WINDOW_HOURS: Record<string, number> = {
  "1h": 1, "6h": 6, "24h": 24, "7d": 168, "30d": 720, all: 720,
};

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



type Tab = "alerts" | "feed" | "launchpads" | "unresolved" | "deployers";

/** Rows per page on Detected and Unresolved. The pager counts the rest. */
const FEED_PAGE = 100;
/** Every filter a chip can show and Clear all removes. */
const FILTER_KEYS = ["chain", "trigger", "protocol", "tradeability", "risk",
                     "actionability", "min_score", "max_age"] as const;
/** Part 29's AGE, in seconds: how young the token is. */
const AGES: [string, string][] = [["", "Any age"], ["3600", "< 1h"],
  ["21600", "< 6h"], ["86400", "< 24h"], ["604800", "< 7d"]];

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


function lpName(lp: Launchpads | null, key?: string | null): React.ReactNode {
  if (!key) return <i className="muted">no platform</i>;
  return lp?.protocols.find((p) => p.key === key)?.name ?? key;
}

/** Where a detected launch got to, in one word. */
function AlertState({ row }: { row: Deployment }) {
  const st = (row.status ?? "RAW").toUpperCase();
  if (st === "ALERTED") return <Badge tone="ok">alerted</Badge>;
  if (st === "FILTERED")
    return (
      <Badge tone="muted" title={row.exclude_detail ?? undefined}>
        {(row.excluded ?? "filtered").replace(/_/g, " ").toLowerCase()}
      </Badge>
    );
  if (st === "ENRICHED") return <Badge tone="info">assessed</Badge>;
  if (st === "STALE") return <Badge tone="muted">expired</Badge>;
  return <Badge tone="muted">waiting</Badge>;
}

/** Part 45: the queue as an operator reads it. From `/intel/deployments/queue`. */
interface QueueView {
  queue: {
    waiting?: number;
    oldest_waiting_age?: number | null;
    arrivals_per_min?: number | null;
    throughput_per_min?: number | null;
    growing_per_min?: number;
    drain_note?: string;
    past_freshness_window?: number;
    expired_before_enrichment?: number;
    resolution_24h?: [string, string, string, string, number][];
    outcomes_24h?: {
      detected: number; enriched: number; enriched_pct: number | null;
      still_waiting: number; no_deployer_pct: number | null;
      established_pct: number | null; stale_pct: number | null;
      enrich_wait_p50: number | null; enrich_wait_p95: number | null;
      waiting_age_p50: number | null; waiting_age_p95: number | null;
      /** Part 61: did the valuable launches get assessed before going stale? */
      value_coverage?: Record<string, {
        detected: number; assessed: number; stale: number; waiting: number;
        assessed_before_stale_pct: number | null;
      }> & { low_share_of_work_pct?: number | null; bands?: Record<string, string> };
      /** Part 35: how often a chain-wide mint really was a new token. */
      creation_precision?: Record<string, {
        mints: number; confirmed: number; refuted: number; unproven: number;
        established: number; confirmed_pct: number; refuted_pct: number;
        established_pct: number;
      }>;
    };
  };
}

/** Seconds as the shortest honest duration. */
function dur(s: number | null | undefined): string {
  if (s == null) return "—";
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  return `${(s / 3600).toFixed(1)}h`;
}

const pctOf = (v: number | null | undefined) => (v == null ? "—" : `${v}%`);

export default function Deployments() {
  const [tab, setTab] = useUrlState<Tab>(
    "tab", "alerts", TABS.map((t) => t.key));
  // Time range, chain and trigger are part of the view, so they travel with
  // the URL: a refresh, a copied link and Back all reopen the same screen.
  const [window_, setWindow] = useUrlState("window", "24h", WINDOWS);
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [trigger, setTrigger] = useUrlState<string>("trigger", "");
  // Part 26: the Detected and Unresolved lists filter in the DATABASE on
  // these, and the pager counts the same filter.
  const [protocol, setProtocol] = useUrlState<string>("protocol", "");
  const [tradeability, setTradeability] = useUrlState<string>("tradeability", "");
  const [risk, setRisk] = useUrlState<string>("risk", "");
  const [actionability, setActionability] = useUrlState<string>("actionability", "");
  const [minScore, setMinScore] = useUrlState<string>("min_score", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const [, peek] = usePeek();
  // §1: details COLLAPSED by default. The panel's job is to answer the
  // question in seven lines; the full policy is one click away.
  const [showRules, setShowRules] = useState(false);
  /** B12: a discovered deployer need not have alerted to be worth seeing. */
  const [onlyAlerted, setOnlyAlerted] = useState(false);

  // Every tab through the shared live store. This page used to load once per
  // tab change and never again, so a Deployment Intel tab left open went out
  // of date with nothing on screen saying so -- and it ignored LIVE/PAUSED.
  // A tab that is not open makes no request.
  const vocabLive = useLive<Vocab>("/deployments/vocabulary", {
    interval: REFRESH.fixed,
  });
  // POLICY, NOT OBSERVATION -- so it does not need a three-minute clock.
  // The route derives this from `deploy_settings` and the trigger table;
  // nothing in it counts anything that happened, and no control on this
  // page writes it. Polling it every 180s re-read an unchanged document
  // twenty times an hour on four of the five tabs. The deployers tab
  // reads nothing from it at all, so it does not ask.
  const rulesLive = useLive<Rules>("/deployments/rules", {
    interval: REFRESH.historical,
    skip: tab === "deployers",
  });
  // ONLY WHILE THE PANEL IS OPEN, and narrowed by the page's own chain.
  //
  // This polled every thirty seconds on all five tabs for two panels
  // folded inside a collapsed `<details>` -- a clock running for something
  // nobody has looked at. And it ignored the chain filter the rest of the
  // page applies, so the one panel whose job is to explain why the table
  // is short was describing every chain while the table showed one.
  const [pipelineOpen, setPipelineOpen] = useState(false);
  const funnelLive = useLive<Funnel>(
    `/deployments/funnel?window=${window_}${chain ? `&chain=${chain}` : ""}`, {
      interval: REFRESH.active,
      skip: !pipelineOpen,
    });
  const stagesLive = useLive<Stages>(`/deployments/stages?window=${window_}`, {
    interval: REFRESH.active,
    // Inside the same folded panel, so it waits for it too.
    skip: tab !== "alerts" || !pipelineOpen,
  });

  const [maxAge, setMaxAge] = useUrlState<string>("max_age", "");
  const alertsQ = new URLSearchParams({ window: window_ });
  if (tab === "alerts") {
    if (trigger) alertsQ.set("trigger", trigger);
    if (chain) alertsQ.set("chain", chain);
    if (protocol) alertsQ.set("protocol", protocol);
    if (tradeability) alertsQ.set("tradeability", tradeability);
    if (risk) alertsQ.set("risk", risk);
    if (actionability) alertsQ.set("actionability", actionability);
    if (minScore) alertsQ.set("min_score", minScore);
    if (maxAge) alertsQ.set("max_age", maxAge);
  }
  const alertsLive = useLive<{ alerts: Alert[] }>(
    `/deployments/alerts?${alertsQ}`,
    { interval: REFRESH.active, skip: tab !== "alerts" && tab !== "launchpads" },
  );

  // Stored rows only: the route reads what the detector recorded and calls no
  // provider, so keeping this tab open costs nothing upstream.
  const lpLive = useLive<Launchpads>(
    `/deployments/launchpads?window=${window_}`,
    { interval: REFRESH.active, skip: tab !== "launchpads" },
  );

  const richQ = new URLSearchParams({ window: window_ });
  if (onlyAlerted) richQ.set("only_alerted", "true");
  if (chain) richQ.set("chain", chain);
  const richLive = useLive<{
    deployers: TopDeployer[];
    summary: Record<string, number>;
  }>(`/deployments/rich?${richQ}`, {
    interval: REFRESH.steady,
    skip: tab !== "deployers",
  });

  // Only on Unresolved, where "why did nothing resolve" is the question.
  const queueLive = useLive<QueueView>("/intel/deployments/queue", {
    interval: REFRESH.steady,
    skip: tab !== "unresolved",
  });

  const feedQ = new URLSearchParams({ window: window_, limit: String(FEED_PAGE) });
  if (tab === "launchpads") {
    // ASK THE SERVER FOR ATTRIBUTED LAUNCHES. This sent no protocol
    // predicate at all and then filtered the 100 rows that came back
    // -- ordered by detection across all five chains, where Solana
    // alone produces about 55,000 pools a day. So "Recent launches"
    // could read empty under a stat counting thousands.
    feedQ.set("protocol", "any");
    if (chain) feedQ.set("chain", chain);
  }
  if (tab !== "launchpads") {
    if (chain) feedQ.set("chain", chain);
    feedQ.set("excluded", tab === "unresolved" ? "true" : "false");
    if (protocol) feedQ.set("protocol", protocol);
    if (tradeability) feedQ.set("tradeability", tradeability);
    if (risk) feedQ.set("risk", risk);
    if (actionability) feedQ.set("actionability", actionability);
    if (minScore) feedQ.set("min_score", minScore);
    if (maxAge) feedQ.set("max_age", maxAge);
    if (offset) feedQ.set("offset", String(offset));
  }
  const feedLive = useLive<{ deployments: Deployment[]; total: number | null }>(
    `/deployments?${feedQ}`,
    {
      interval: REFRESH.active,
      skip: tab !== "feed" && tab !== "unresolved" && tab !== "launchpads",
    },
  );

  const vocab = vocabLive.data;
  const rules = rulesLive.data;
  const funnel = funnelLive.data;
  const stages = stagesLive.data;
  const alerts = alertsLive.data?.alerts ?? [];
  const launchpads = lpLive.data;
  const deployers = richLive.data?.deployers ?? [];
  const deployerStats = richLive.data?.summary ?? null;
  const feed = feedLive.data?.deployments ?? [];

  const tabLive =
    tab === "alerts"
      ? alertsLive
      : tab === "launchpads"
        ? lpLive
        : tab === "deployers"
          ? richLive
          : feedLive;
  // An error with nothing on screen is said at the top. A failed refresh over
  // data that IS showing marks its panel STALE instead of blanking it.
  const err = tabLive.state === "error" ? tabLive.error : null;
  const busy = tabLive.refreshing;
  const load = () => {
    tabLive.reload();
    funnelLive.reload();
    if (tab === "alerts") stagesLive.reload();
  };

  const triggerName = useMemo(() => {
    const m = new Map((vocab?.triggers ?? []).map((t) => [t.key, t.name]));
    return (k: string) => m.get(k) ?? k;
  }, [vocab]);

  const blindChains = (vocab?.chains ?? []).filter((c) => !c.can_wealth);

  return (
    <div className="page">
      <header className="page-head">
        <h1>Deployment Intel</h1>
        <p className="sub">
          New deployments across every supported chain, the wallet behind each
          one, and what could and could not be established about it. Detection,
          enrichment and alerting are separate stages.
        </p>
        <span className="spacer" />
        <Freshly state={tabLive.state} updatedAt={tabLive.updatedAt} error={tabLive.error} />
        <SavedViews page="deployments" />
      </header>

      {/* The page's own navigation, first: which question is this screen
          answering. A DIV, not a <nav> -- a bare `nav` rule once styled a
          second <nav> as the sidebar. */}
      <div className="filters" style={{ padding: "6px 8px" }}>
        <div className="tabs" role="tablist" aria-label="Deployment Intel views">
          {TABS.map((t) => (
            <button
              key={t.key}
              role="tab"
              aria-selected={tab === t.key}
              className={tab === t.key ? "active" : ""}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <span className="spacer" />
        <button onClick={() => void load()} disabled={busy}>
          {busy ? "Loading…" : "Refresh"}
        </button>
      </div>

      {err && <p className="error">{err}</p>}

      {/* Said once, at the top, rather than discovered from empty columns
          further down: two chains can see a deployment and never read the
          wallet that made it. */}
      {blindChains.length > 0 && (
        <p className="note muted small" style={{ margin: "0 0 12px" }}>
          {blindChains.map((c) => c.name).join(" and ")}:{" "}
          deployments are visible, but wallet wealth and history are not
          readable there — no explorer exists for them. Rows from those chains
          show a deployer and nothing about it.
        </p>
      )}

      <div className="filters">
        <div className="filter-row">
          <Segmented label="Time" value={window_} onChange={setWindow}
                     options={WINDOWS.map((w) => [w, w.toUpperCase()] as [string, string])} />
          {tab !== "launchpads" && (
            <>
              <label>Chain</label>
              <ChainTabs value={chain} onChange={setChain} />
            </>
          )}
          <span className="spacer" />
          {/* The export matches the filter. A download that quietly returned
              everything while the page showed a filtered view is a file that
              does not say what the reader thinks it says. */}
          {/* ONLY ON THE TABS IT EXPORTS. `/deployments/export` is the
              deployment ALERT list, and the menu rendered on all five
              tabs -- so pressing Export while looking at Launchpads or
              Deployers downloaded a file of something else entirely,
              under a button beside the table it does not contain. A
              download that does not say what the reader thinks it says
              is the fault the comment above this already names, in the
              other direction. */}
          {tab !== "launchpads" && tab !== "deployers" && (
          <span className="export-menu">
            <span className="export-label">Export</span>
            {(["txt", "csv", "json"] as const).map((f) => (
              <button
                key={f}
                className="ghost tiny"
                onClick={() =>
                  void download(
                    // Part 52: every filter on this page, not only the window and
                    // trigger -- a Solana, ACTIONABLE-only view used to download
                    // every chain's alerts.
                    `/deployments/export?${new URLSearchParams(
                      Object.entries({
                        fmt: f, window: window_, trigger, chain, protocol,
                        tradeability, risk, actionability, min_score: minScore,
                        max_age: maxAge,
                      }).filter(([, v]) => v !== "" && v != null) as [string, string][],
                    )}`,
                  )
                }
              >
                {f}
              </button>
            ))}
          </span>
          )}
        </div>
        {(tab === "alerts" || tab === "feed" || tab === "unresolved") && (
          <div className="filter-row">
            <span className="filter-group">
              <label>Launchpad</label>
              <select value={protocol} onChange={(e) => setProtocol(e.target.value)}>
                <option value="">All</option>
                <option value="none">none attributed</option>
                {(vocab?.protocols ?? []).map((p) => (
                  <option key={p.key} value={p.key}>{p.name}</option>
                ))}
              </select>
            </span>
            {tab === "alerts" && (
              <span className="filter-group">
                <label>Trigger</label>
                <select value={trigger} onChange={(e) => setTrigger(e.target.value)}>
                  <option value="">All</option>
                  {(vocab?.triggers ?? []).map((t) => (
                    <option key={t.key} value={t.key}>{t.name}</option>
                  ))}
                </select>
              </span>
            )}
            <Segmented label="Signal" value={minScore} onChange={setMinScore}
                       options={[["", "Any"], ["40", "40+"], ["55", "55+"], ["70", "70+"], ["85", "85+"]]} />
            <Segmented label="Age" value={maxAge} onChange={setMaxAge} options={AGES} />
          </div>
        )}
        {(tab === "alerts" || tab === "feed" || tab === "unresolved") && (
          <div className="filter-row">
            <Segmented label="Actionability" value={actionability} onChange={setActionability}
                       options={[["", "All"],
                         ...(vocab?.filter_values?.actionability ?? []).map((a) =>
                           [a, a === "INTELLIGENCE_ONLY" ? "Intel only" : a.charAt(0) + a.slice(1).toLowerCase()] as [string, string]),
                         ["NOT_DECIDED", "Not decided"]]} />
            <span className="filter-group">
              <label>Tradeability</label>
              <select value={tradeability} onChange={(e) => setTradeability(e.target.value)}>
                <option value="">All</option>
                {(vocab?.filter_values?.tradeability ?? []).map((t) => (
                  <option key={t.key} value={t.key} title={t.meaning}>
                    {t.key.replace(/_/g, " ").toLowerCase()}
                  </option>
                ))}
              </select>
            </span>
            <Segmented label="Risk" value={risk} onChange={setRisk}
                       options={[["", "All"],
                         ...(vocab?.filter_values?.risk ?? []).map((r) =>
                           [r, r.charAt(0) + r.slice(1).toLowerCase()] as [string, string]),
                         ["NOT_CHECKED", "Not checked"]]} />
            <ClearFilters keys={FILTER_KEYS} labels={{ min_score: "signal ≥", max_age: "age < s" }} />
          </div>
        )}
      </div>

      {tab === "alerts" && (
        <Panel
          title="Deployment alerts"
          note="What cleared a configured trigger and was sent to Telegram."
        >
          <Table
            empty="No deployment alerts in this window."
            head={[
              "Time",
              "Token",
              "Launchpad",
              "Trigger",
              "Signal",
              "Tradeability",
              "Risk",
              "Deployer",
              "Wealth",
              "Actionability",
              "Sent to",
              "Funder",
              "Why",
            ]}
            onRow={(i) => peek("deployment", alerts[i].chain, alerts[i].token)}
            rows={alerts.map((a) => [
              <span key="w" title={stamp(a.sent_at)}>{ago(a.sent_at)} ago</span>,
              <span key="t">
                <Chain chain={a.chain} /> ${a.symbol ?? "?"}{" "}
                {a.name ? <i className="muted">{a.name}</i> : null}{" "}
                <Copy value={a.token} />
                {a.fdv_usd || a.liq_usd ? (
                  <i className="muted small">
                    {" "}
                    {a.fdv_usd ? `FDV ${usd(a.fdv_usd)}` : ""}
                    {a.fdv_usd && a.liq_usd ? " · " : ""}
                    {a.liq_usd ? `LIQ ${usd(a.liq_usd)}` : ""}
                  </i>
                ) : null}
              </span>,
              <span key="lp">{a.protocol
                ? <Link to={`/admin/deployments/launchpads/${a.protocol}`}>
                    {(vocab?.protocols ?? []).find((p) => p.key === a.protocol)?.name ?? a.protocol}
                  </Link>
                : <i className="muted">none attributed</i>}</span>,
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
                 say whether the token can be traded, what is wrong with it,
                 and what to do -- beside it, so a 98 over an unsellable
                 token is visible at a glance rather than by opening a row. */
              <Tradeable key="tr" state={a.tradeability_state} />,
              <RiskCell key="rk" level={a.risk_level} flags={a.risk_flags} />,
              a.deployer ? (
                <span key="d">
                  <WalletLink chain={a.chain} address={a.deployer} /> <Copy value={a.deployer} />
                </span>
              ) : (
                "—"
              ),
              usd(a.deployer_worth),
              <Actionable key="ac" mode={a.actionability}
                          why={a.actionability_why} />,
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

      {/* §31/§4A. The first thing on the page, because it is the first
          question: "what exactly causes RayTrack to send me one of these?"
          Every sentence is generated from the live settings and the real
          trigger/threshold mapping — change a threshold and the wording
          changes with it. */}
      {tab === "alerts" && rules && (
        <details className="pipeline-detail">
          <summary>When will I get an alert? — the rules, thresholds and policy in force</summary>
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
        </details>
      )}

      {tab === "unresolved" && queueLive.data?.queue && (() => {
        const q = queueLive.data.queue;
        const o = q.outcomes_24h;
        // One line per chain and state: which route is failing, summed over
        // feed and launchpad. The full split is in the technical detail.
        const byChain = new Map<string, Record<string, number>>();
        for (const [c, , , st, n] of q.resolution_24h ?? []) {
          const m = byChain.get(c) ?? {};
          m[st] = (m[st] ?? 0) + n;
          byChain.set(c, m);
        }
        const states = ["DEPLOYER_RESOLVED", "HISTORY_TOO_DEEP",
                        "PROVIDER_RATE_LIMITED", "DEPLOYER_UNKNOWN"];
        const growing = (q.growing_per_min ?? 0) > 0;
        return (
          <Panel
            title="Is the queue keeping up?"
            live={queueLive}
            note="Last 24 hours of detections. Waits are what the queue actually delivered, detection to verdict."
          >
            <div className="stats" style={{ marginBottom: 10 }}>
              <Stat label="Waiting" value={num(q.waiting)}
                    hint={`oldest ${dur(q.oldest_waiting_age)}`}
                    tone={growing ? "warn" : undefined} />
              <Stat label="In / out a minute"
                    value={`${q.arrivals_per_min ?? "—"} / ${q.throughput_per_min ?? "—"}`}
                    hint={growing ? `growing by ${q.growing_per_min}/min` : "keeping up"}
                    tone={growing ? "warn" : "ok"} />
              <Stat label="Wait p50 / p95"
                    value={`${dur(o?.enrich_wait_p50)} / ${dur(o?.enrich_wait_p95)}`} />
              <Stat label="Enriched" value={pctOf(o?.enriched_pct)}
                    hint={o ? `${num(o.enriched)} of ${num(o.detected)}` : undefined} />
              <Stat label="No deployer" value={pctOf(o?.no_deployer_pct)} />
              <Stat label="Established token" value={pctOf(o?.established_pct)}
                    hint="a routine mint, not a launch" />
            </div>
            {o?.value_coverage && (
              <>
                <h3 className="sub-head">Are the valuable launches reached in time?</h3>
                <Table
                  dense
                  head={["Priority band", "Detected", "Assessed", "Lost to stale",
                         "Still waiting", "Reached in time"]}
                  rows={(["high", "medium", "low", "unscored", "launchpad"] as const)
                    .filter((k) => o.value_coverage?.[k])
                    .map((k) => {
                      const b = o.value_coverage![k] as {
                        detected: number; assessed: number; stale: number;
                        waiting: number; assessed_before_stale_pct: number | null };
                      return [
                        <b key="b">{k === "launchpad" ? "launchpad attributed" : k}
                          {o.value_coverage?.bands?.[k] ? <span className="muted small"> {o.value_coverage.bands[k]}</span> : null}</b>,
                        num(b.detected), num(b.assessed),
                        b.stale ? <span key="s" className={k === "high" ? "bad" : "warn"}>{num(b.stale)}</span> : "0",
                        num(b.waiting),
                        b.assessed_before_stale_pct == null ? "—" : `${b.assessed_before_stale_pct}%`,
                      ];
                    })}
                />
                {o.value_coverage.low_share_of_work_pct != null && (
                  <p className="note">
                    {o.value_coverage.low_share_of_work_pct}% of assessment work went to LOW-priority launches.
                  </p>
                )}
              </>
            )}
            {o?.creation_precision && Object.keys(o.creation_precision).length > 0 && (
              <>
                <h3 className="sub-head">Creation precision — chain-wide mint scan</h3>
                <Table
                  dense
                  head={["Chain", "Mints", "Proven new", "Proven existing", "Unproven", "Established"]}
                  rows={Object.entries(o.creation_precision).map(([c, v]) => [
                    <Chain key="c" chain={c} />, num(v.mints),
                    `${num(v.confirmed)} (${v.confirmed_pct}%)`,
                    `${num(v.refuted)} (${v.refuted_pct}%)`,
                    num(v.unproven),
                    `${num(v.established)} (${v.established_pct}%)`,
                  ])}
                />
              </>
            )}
            {byChain.size > 0 && (
              <Table
                dense
                head={["Chain", "Resolved", "History too deep", "Rate limited",
                       "Unknown"]}
                rows={[...byChain.entries()]
                  .sort((a, b) => (b[1].HISTORY_TOO_DEEP ?? 0) - (a[1].HISTORY_TOO_DEEP ?? 0))
                  .map(([c, m]) => [
                    <Chain key="c" chain={c} />,
                    ...states.map((st) => {
                      const n = m[st] ?? 0;
                      return st === "DEPLOYER_RESOLVED" || !n
                        ? num(n)
                        : <b key={st} className={st === "HISTORY_TOO_DEEP" ? "warn" : "bad"}>{num(n)}</b>;
                    }),
                  ])}
              />
            )}
            <details className="pipeline-detail">
              <summary>By feed and launchpad</summary>
              <Table
                dense
                head={["Chain", "Feed", "Launchpad", "State", "Count"]}
                rows={(q.resolution_24h ?? []).map(([c, src, lp, st, n]) => [
                  <Chain key="c" chain={c} />, <code key="s">{src}</code>,
                  lp === "none" ? <i key="l" className="muted">none</i> : lp,
                  st, num(n),
                ])}
              />
              {q.drain_note && <p className="note">{q.drain_note}</p>}
            </details>
          </Panel>
        );
      })()}

      {(tab === "feed" || tab === "unresolved") && (
        <Panel
          title={tab === "feed" ? "Everything detected" : "Unresolved"}
          actions={
            <Pager offset={offset} limit={FEED_PAGE}
                   total={feedLive.data?.total ?? null} onOffset={setOffset} />
          }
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
              "FDV",
              "Liq",
              "Deployer",
              tab === "unresolved"
                ? "What we could not establish"
                : "Resolution",
              "Alert",
            ]}
            onRow={(i) => peek("deployment", feed[i].chain, feed[i].token)}
            rows={feed.map((d) => [
              ago(d.detected_at),
              <span key="t">
                <Chain chain={d.chain} /> {d.symbol ? `$${d.symbol}` : <span className="muted">unnamed</span>}{" "}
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
        <>
          <Panel
            title="Launchpads"
            note="Per supported platform, from what the detector recorded. Attribution is never inferred from a token's name, website or trading route."
            live={lpLive}
          >
            {launchpads && (
              <div className="stat-row">
                <Stat
                  label="Launches"
                  value={num(
                    launchpads.protocols.reduce((a, p) => a + p.detected, 0),
                  )}
                  hint="linked to a supported platform in this window"
                />
                <Stat
                  label="Attributed"
                  value={num(
                    launchpads.protocols.reduce((a, p) => a + strong(p), 0),
                  )}
                  hint="proven by creation program or provider label"
                />
                <Stat
                  label="Alerts"
                  value={num(
                    launchpads.protocols.reduce((a, p) => a + p.alerts, 0),
                  )}
                />
                <Stat
                  label="Labels read"
                  value={num(launchpads.labels_read)}
                  hint="provider labels read for claimed Solana launches"
                />
              </div>
            )}
            <Table
              empty="No launchpad data for this window."
              head={[
                "Launchpad",
                "Chain",
                "Status",
                "Launches",
                "Per hour",
                "Attributed",
                "Alerts",
                "Last seen",
                "Confidence",
                "",
              ]}
              rows={(launchpads?.protocols ?? []).map((p) => {
                const via = p.issues_through
                  ? (launchpads?.protocols.find(
                      (o) => o.key === p.issues_through,
                    )?.name ?? p.issues_through)
                  : null;
                const st = lpStatus(p, lpLive.state === "error");
                return [
                  <span key="n">
                    <button className="linkish" onClick={() => peek("launchpad", "solana", p.key)}
                            title="Quick view">
                      <b>{p.name}</b>
                    </button>
                    {via && (
                      <>
                        <br />
                        <small className="muted">issues through {via}</small>
                      </>
                    )}
                  </span>,
                  <Chain key="c" chain="solana" />,
                  <Badge key="s" tone={st.tone} title={p.why}>
                    {st.word}
                  </Badge>,
                  num(p.detected),
                  // Launches an hour over the window picked above. "all"
                  // reads the last thirty days, so it divides by those.
                  (p.detected / (WINDOW_HOURS[window_] ?? 24)).toFixed(
                    p.detected / (WINDOW_HOURS[window_] ?? 24) >= 10 ? 0 : 1),
                  p.detected ? (
                    <span key="a">
                      {num(strong(p))}
                      <small className="muted">
                        {" "}
                        / {num(p.detected)}
                      </small>
                    </span>
                  ) : (
                    "—"
                  ),
                  num(p.alerts),
                  p.last_seen_age === null || !launchpads
                    ? "—"
                    : ago(launchpads.now - p.last_seen_age),
                  p.confidence ?? (
                    <i key="c" className="muted">
                      none
                    </i>
                  ),
                  <Link key="o" className="button-link" to={`/admin/deployments/launchpads/${p.key}`}>
                    Open
                  </Link>,
                ];
              })}
            />
            {launchpads && (
              <details className="tech">
                <summary>Why each status</summary>
                <Table
                  dense
                  head={["Launchpad", "Why"]}
                  rows={launchpads.protocols.map((p) => [
                    <b key="n">{p.name}</b>,
                    <small key="w" className="muted">
                      {p.why}
                    </small>,
                  ])}
                />
              </details>
            )}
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

          <div className="grid two">
            <Panel title="Recent launches" live={feedLive}>
              <Table
                empty="No attributed launches in this window."
                head={[
                  "Time",
                  "Launchpad",
                  "Token",
                  "Deployer",
                  "Tradeability",
                  "Alert state",
                ]}
                rows={feed
                  .filter((d) => d.protocol)
                  .slice(0, 15)
                  .map((d) => [
                    ago(d.detected_at),
                    lpName(launchpads, d.protocol),
                    <span key="t">
                      <Chain chain={d.chain} />{" "}
                      <b>{d.symbol ?? short(d.token, 5, 4)}</b>
                    </span>,
                    d.deployer ? (
                      <Copy key="d" value={d.deployer} label={short(d.deployer, 5, 4)} />
                    ) : (
                      <i key="d" className="muted">
                        unresolved
                      </i>
                    ),
                    <Tradeable key="tr" state={d.tradeability_state} />,
                    <AlertState key="as" row={d} />,
                  ])}
              />
            </Panel>
            <Panel title="Recent alerts" live={alertsLive}>
              <Table
                empty="No deployment alert was sent in this window."
                head={[
                  "Time",
                  "Launchpad",
                  "Token",
                  "Trigger",
                  "Signal",
                  "Actionability",
                ]}
                rows={alerts.slice(0, 15).map((a) => [
                  ago(a.sent_at),
                  lpName(launchpads, a.protocol),
                  <span key="t">
                    <Chain chain={a.chain} />{" "}
                    <b>{a.symbol ?? short(a.token, 5, 4)}</b>
                  </span>,
                  a.trigger.replace(/_/g, " "),
                  a.score === null ? "—" : num(a.score),
                  <Actionable
                    key="ac"
                    mode={a.actionability}
                    why={a.actionability_why}
                  />,
                ])}
              />
            </Panel>
          </div>
        </>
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
            onRow={(i) => peek("wallet", deployers[i].chain, deployers[i].deployer)}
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

      {/* Simple first, detail second. These two panels rendered under
          EVERY tab, so the Launchpads view ended in a stage funnel and a
          chain table nobody opened it for. Folded, one click away. */}
      <details className="pipeline-detail"
               onToggle={(e) => setPipelineOpen(
                 (e.currentTarget as HTMLDetailsElement).open)}>
        <summary>
          Pipeline detail — where the window went, and what detection sees
        </summary>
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
      </details>
    </div>
  );
}
