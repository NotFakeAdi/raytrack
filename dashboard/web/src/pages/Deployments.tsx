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
  alerts: number;
  best_score: number | null;
  worth: number | null;
  last_seen: number;
}

const WINDOWS = ["1h", "6h", "24h", "7d", "30d", "all"];

type Tab = "alerts" | "feed" | "dismissed" | "deployers";

const TABS: { key: Tab; label: string }[] = [
  { key: "alerts", label: "Alerts" },
  { key: "feed", label: "Everything detected" },
  { key: "dismissed", label: "Dismissed" },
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
        const r = await api.get<{ deployers: TopDeployer[] }>(
          `/deployments/rich?window=${window_}`,
        );
        setDeployers(r.deployers ?? []);
      } else {
        const q = new URLSearchParams({ window: window_, limit: "200" });
        if (chain) q.set("chain", chain);
        q.set("excluded", tab === "dismissed" ? "true" : "false");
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
  }, [tab, window_, chain, trigger]);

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

      {(tab === "feed" || tab === "dismissed") && (
        <Panel
          title={tab === "feed" ? "Everything detected" : "Dismissed"}
          note={
            tab === "feed"
              ? "Every new deployment the chain-wide feed saw, alerted or not — this is the record first-ever and dormancy verdicts are built from."
              : "Deployments filtered out before any alert. Stored rather than deleted, so “why did nothing fire on this launch” is answerable."
          }
        >
          <Table
            dense
            empty={
              tab === "feed"
                ? "Nothing detected in this window."
                : "Nothing was dismissed in this window."
            }
            head={[
              "Detected",
              "Token",
              "MC",
              "Liq",
              "Deployer",
              tab === "dismissed" ? "Dismissed because" : "Confidence",
            ]}
            rows={feed.map((d) => [
              ago(d.detected_at),
              <span key="t">
                <Chain chain={d.chain} /> ${d.symbol ?? "?"}{" "}
                <Copy value={d.token} />
              </span>,
              usd(d.fdv_usd),
              usd(d.liq_usd),
              d.deployer ? (
                <span key="d">
                  {short(d.deployer)} <Copy value={d.deployer} />
                </span>
              ) : (
                <i key="d" className="muted">
                  not resolved
                </i>
              ),
              tab === "dismissed" ? (
                <span key="x">
                  <Badge tone="warn">{d.excluded}</Badge>{" "}
                  <i className="muted">{d.exclude_detail}</i>
                </span>
              ) : (
                <span key="q">
                  {d.quality ?? "—"}
                  {d.deployer_via ? (
                    <i className="muted"> via {d.deployer_via}</i>
                  ) : null}
                </span>
              ),
            ])}
          />
        </Panel>
      )}

      {tab === "deployers" && (
        <Panel
          title="Deployers"
          note="Wallets that produced an alert in this window, best signal first. A wallet appearing repeatedly is the thing worth looking at."
        >
          <Table
            empty="No deployers alerted in this window."
            head={["Deployer", "Chain", "Alerts", "Best signal", "Worth", "Last"]}
            rows={deployers.map((d) => [
              <span key="d">
                {short(d.deployer)} <Copy value={d.deployer} />
              </span>,
              <Chain key="c" chain={d.chain} />,
              num(d.alerts),
              d.best_score === null ? "—" : <b key="s">{num(d.best_score)}</b>,
              usd(d.worth),
              ago(d.last_seen),
            ])}
          />
        </Panel>
      )}

      <div className="stat-row">
        <Stat label="Alerts in window" value={num(alerts.length)} />
        <Stat label="Detected in window" value={num(feed.length)} />
        <Stat label="Deployers" value={num(deployers.length)} />
      </div>

      <p className="note">
        Detection is a new-pool feed across all five chains, so a token
        deployed with no pool is not seen. Every row records the source it came
        from rather than implying full contract-creation coverage.
      </p>
    </div>
  );
}
