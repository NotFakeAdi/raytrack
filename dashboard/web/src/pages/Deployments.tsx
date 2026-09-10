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
interface Alert {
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
    sentence: string;
    not_applicable: string[];
    pending?: string;
  }[];
  filters: { key: string; name: string; enabled: boolean }[];
  will_not_alert: string[];
  vocabulary: {
    disposition: Record<string, { plain: string }>;
    resolution: Record<
      string,
      { plain: string; outlook: string; evaluable: boolean }
    >;
    events: Record<string, string>;
  };
}

type Tab = "alerts" | "feed" | "unresolved" | "deployers";

const TABS: { key: Tab; label: string }[] = [
  { key: "alerts", label: "Alerts" },
  { key: "feed", label: "Detected" },
  // §6. "Dismissed" said the system had judged these and refused them. Most
  // of them it could not read at all, which is a different thing entirely
  // and the one an operator most needs to tell apart.
  { key: "unresolved", label: "Unresolved" },
  { key: "deployers", label: "Deployers" },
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
  const [funnel, setFunnel] = useState<Funnel | null>(null);
  const [deployerStats, setDeployerStats] = useState<Record<
    string,
    number
  > | null>(null);
  const [rules, setRules] = useState<Rules | null>(null);
  const [showRules, setShowRules] = useState(true);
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
        {tab !== "alerts" && tab !== "deployers" && (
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
              {showRules ? "Hide rules" : "Show rules"}
            </button>
          }
        >
          {showRules && (
            <>
              <div className="rulebook">
                {rules.triggers.map((t) => (
                  <div
                    key={t.key}
                    className={`rule ${t.enabled && !t.pending ? "on" : "off"}`}
                  >
                    <h4>
                      {t.enabled && !t.pending ? "✅" : t.pending ? "⏳" : "⬜"}{" "}
                      {t.name}
                    </h4>
                    {t.pending ? (
                      <p className="muted">
                        Not built yet — {t.pending}. It cannot fire, so it is
                        shown here rather than hidden.
                      </p>
                    ) : t.enabled ? (
                      <p>{t.sentence}</p>
                    ) : (
                      <p className="muted">
                        Switched off for this chat, so nothing of this kind
                        will be sent.
                      </p>
                    )}
                    {t.enabled && t.not_applicable.length > 0 && (
                      <p className="muted small">
                        Does not apply to this trigger:{" "}
                        {t.not_applicable.join(", ")}.
                      </p>
                    )}
                  </div>
                ))}
              </div>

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
                        <i key="a" className="muted">
                          every trigger
                        </i>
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
              "Deployer",
              "Worth",
              "Funder",
              "Why",
            ]}
            rows={alerts.map((a) => [
              ago(a.sent_at),
              <span key="t">
                <Chain chain={a.chain} /> ${a.symbol ?? "?"}{" "}
                <Copy value={a.token} />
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
              (() => {
                const raw = d.exclude_detail || "";
                const i = raw.indexOf(":");
                const state =
                  d.resolution ?? (i > 0 ? raw.slice(0, i) : null);
                const v = state ? rules?.vocabulary?.resolution?.[state] : null;
                if (!state)
                  return (
                    <i key="r" className="muted">
                      pending
                    </i>
                  );
                return (
                  <span key="r" title={state}>
                    <Badge tone={v?.evaluable ? "ok" : "warn"}>
                      {v?.plain ?? state}
                    </Badge>
                    {v && !v.evaluable && (
                      <i className="muted"> {v.outlook}</i>
                    )}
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
