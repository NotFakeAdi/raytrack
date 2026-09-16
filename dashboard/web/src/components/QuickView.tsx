// Slide-over quick views, for the lists an operator scans fast.
//
// Part 35 / Part 5. A deployment row, a token, a wallet, an alert or a
// launchpad is opened dozens of times an hour to decide one thing: is this
// worth the full page. The full page is a navigation away and back; this is a
// glance that keeps the list, its filters and its scroll position exactly
// where they were. It never replaces the detail page -- the first action in
// every drawer is "Open".
//
// What is open lives in the URL (`?peek=kind:chain:id`), so Back and a copied
// link keep it. Mounted ONCE, in the app shell, so any page can open any kind.
// Reads the same routes the detail pages read, through the shared live store,
// so a peek followed by opening the page is one request -- and no drawer ever
// reaches a provider: every route here is a stored read.

import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { exportToken, exportWallet, type Status } from "../lib/intel";
import { ExportMenu, StatusControl } from "./WalletActions";
import { PinButton } from "./Workspace";
import {
  Badge, Chain, Copy, Field, WalletLink, ago, explorer, num, short, usd,
} from "../lib/ui";

export type PeekKind = "token" | "wallet" | "alert" | "deployment" | "launchpad";
const KINDS: PeekKind[] = ["token", "wallet", "alert", "deployment", "launchpad"];

export function usePeek(): [
  { kind: PeekKind; chain: string; id: string } | null,
  (kind: PeekKind, chain: string, id: string) => void,
  () => void,
] {
  const [raw, setRaw] = useUrlState<string>("peek", "");
  const [kind, chain, ...rest] = raw.split(":");
  const open = raw && (KINDS as string[]).includes(kind) && chain && rest.length
    ? { kind: kind as PeekKind, chain, id: rest.join(":") }
    : null;
  return [open, (k, c, id) => setRaw(`${k}:${c}:${id}`), () => setRaw("")];
}

function Drawer({ title, onClose, children }: {
  title: React.ReactNode; onClose: () => void; children: React.ReactNode;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <>
      <div className="peek-veil" onClick={onClose} />
      <aside className="peek" role="dialog" aria-modal="true">
        <header className="peek-head">
          <div className="peek-title">{title}</div>
          <button ref={closeRef} className="ghost tiny" onClick={onClose}
                  aria-label="Close quick view">✕</button>
        </header>
        <div className="peek-body">{children}</div>
      </aside>
    </>
  );
}

const words = (v: string | null | undefined, fallback: string) =>
  v ? v.replace(/_/g, " ").toLowerCase() : fallback;

function Explorer({ chain, kind, value }: {
  chain: string; kind: "addr" | "token" | "tx"; value: string;
}) {
  const url = explorer(chain, kind, value);
  return url ? (
    <a className="button-link" href={url} target="_blank" rel="noreferrer">Explorer ↗</a>
  ) : null;
}

function Pending({ error }: { error: string | null }) {
  return <p className="muted">{error ? "Could not load this quick view." : "Loading…"}</p>;
}

// --------------------------------------------------------------- token ----

interface Reading { mcap: number | null; liquidity: number | null; at: number | null;
                    source: string; measure?: string; freshness?: string }
interface TokenPeek {
  ok: boolean; reason?: string; chain: string; token: string;
  identity: { symbol: string | null; name: string | null; holder_count: number | null };
  market: { latest: Reading | null; at_first_alert: Reading | null } | null;
  alert_count: number;
  watch: { until: number } | null;
  deployment: {
    detected_at: number; protocol: string | null; protocol_confidence: string | null;
    deployer: string | null; resolution: string | null; score: number | null;
    tradeability: string | null; risk_level: string | null;
    actionability: string | null; actionability_why: string | null;
  } | null;
}

function TokenBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<TokenPeek>(`/tokens/${chain}/${token}`, { interval: REFRESH.active });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "Nothing stored for this token."}</p>;
  const now = d.market?.latest ?? null;
  const dep = d.deployment;
  const label = d.identity.symbol ? `$${d.identity.symbol}` : "Unnamed token";
  return (
    <>
      <h3 className="peek-name">
        {label}
        {d.identity.name && <span className="dim small"> {d.identity.name}</span>}
      </h3>
      <div className="addr small">
        <Chain chain={d.chain} /> <code>{short(d.token, 8, 6)}</code> <Copy value={d.token} />
      </div>
      <Field label="Market cap" value={now?.mcap != null
        ? <>{usd(now.mcap)} <span className="muted small">
            {now.at ? `${ago(now.at)} ago` : ""}{now.freshness === "STALE" ? " · stale" : ""}
          </span></>
        : "not measured"} />
      <Field label="Liquidity" value={now?.liquidity != null ? usd(now.liquidity) : "not measured"} />
      <Field label="MC at first alert" value={d.market?.at_first_alert?.mcap != null
        ? usd(d.market.at_first_alert.mcap) : "no alert recorded"} />
      <Field label="Holders" value={d.identity.holder_count != null
        ? num(d.identity.holder_count) : "not read"} />
      <Field label="Wallet alerts" value={num(d.alert_count)} />
      <Field label="Watch" value={d.watch ? <Badge tone="ok">watching</Badge> : "not watched"} />
      {dep ? (
        <>
          <h4>Deployment</h4>
          <Field label="Launchpad" value={dep.protocol
            ? `${dep.protocol}${dep.protocol_confidence ? ` · ${dep.protocol_confidence.toLowerCase()}` : ""}`
            : "not attributed"} />
          <Field label="Deployer" value={dep.deployer
            ? <WalletLink chain={chain} address={dep.deployer} />
            : words(dep.resolution, "not resolved")} />
          <Field label="Signal" value={dep.score != null ? dep.score.toFixed(0) : "not scored"} />
          <Field label="Tradeability" value={words(dep.tradeability, "not checked")} />
          <Field label="Risk" value={words(dep.risk_level, "not checked")} />
          <Field label="Actionability" value={dep.actionability
            ? <span title={dep.actionability_why ?? undefined}>{words(dep.actionability, "")}</span>
            : "not decided"} />
        </>
      ) : (
        <p className="muted small">Detection has no deployment record for this token.</p>
      )}
      <div className="peek-actions">
        <Link to={`/admin/tokens/${chain}/${token}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${chain}/${token}#tracking`}><button className="ghost">Watch / Track</button></Link>
        <Link to={`/admin/alerts?q=${encodeURIComponent(token)}`}><button className="ghost">Alerts</button></Link>
        {dep && <Link to={`/admin/deployments/${chain}/${token}`}><button className="ghost">Deployment</button></Link>}
        <Copy value={token} label="Copy CA" />
        <Explorer chain={chain} kind="token" value={token} />
        <PinButton entity={{ kind: "token", href: `/admin/tokens/${chain}/${token}`,
                             label, chain }} />
      </div>
      <ExportMenu label="Holders" run={(f) => exportToken(chain, token, f)} />
    </>
  );
}

// -------------------------------------------------------------- wallet ----

interface WalletPeek {
  chain: string; address: string;
  status: { status: string } | null;
  discovery: { score: { score: number | null } };
  trust: { score: number | null; band: string };
  registry: { worth_usd?: number | null; discovery_count?: number | null;
              unique_tokens?: number | null; last_seen?: number | null } | null;
  tracked: { tier: string | null } | null;
  deployments: { token: string; symbol: string | null; deployed_at: number | null;
                 detected_at: number; disposition: string | null }[];
}

function WalletBody({ chain, address }: { chain: string; address: string }) {
  const live = useLive<WalletPeek>(`/intel/wallets/${chain}/${address}`,
                                   { interval: REFRESH.steady });
  const w = live.data;
  if (!w) return <Pending error={live.error} />;
  const status = (w.status?.status ?? "OBSERVED") as Status;
  return (
    <>
      <div className="addr small">
        <Chain chain={chain} /> <code>{short(address, 8, 6)}</code> <Copy value={address} />
      </div>
      <Field label="Status" value={String(status).toLowerCase()} />
      <Field label="Tracked by the bot" value={w.tracked ? `yes · ${w.tracked.tier ?? "?"}-tier` : "no"} />
      <Field label="Discovery value" value={w.discovery?.score?.score != null
        ? w.discovery.score.score.toFixed(0) : "not enough sightings"} />
      <Field label="Trust" value={w.trust?.score != null
        ? `${w.trust.score.toFixed(0)} · ${w.trust.band}` : "too little evidence"} />
      <Field label="Worth" value={w.registry?.worth_usd != null ? usd(w.registry.worth_usd) : "not measured"} />
      <Field label="Sightings" value={`${num(w.registry?.discovery_count ?? null)} across ${num(w.registry?.unique_tokens ?? null)} tokens`} />
      {w.registry?.last_seen ? <Field label="Last seen" value={`${ago(w.registry.last_seen)} ago`} /> : null}
      {(w.deployments ?? []).length > 0 && (
        <>
          <h4>Deployed</h4>
          <ul className="tiny-list">
            {w.deployments.slice(0, 6).map((x) => (
              <li key={x.token}>
                <Link to={`/admin/deployments/${chain}/${x.token}`}>${x.symbol ?? short(x.token, 4, 4)}</Link>
                {" · "}{ago(x.deployed_at ?? x.detected_at)} ago
                {x.disposition ? ` · ${x.disposition.replace(/_/g, " ").toLowerCase()}` : ""}
              </li>
            ))}
          </ul>
        </>
      )}
      <h4>Lifecycle</h4>
      <StatusControl chain={chain} address={address} current={status} compact
                     onDone={() => live.reload?.()} />
      <div className="peek-actions">
        <Link to={`/admin/wallets/${chain}/${address}`}><button>Open</button></Link>
        <Link to={`/admin/wallets/${chain}/${address}#tracking`}><button className="ghost">Track</button></Link>
        <Link to={`/admin/compare?w=${chain}:${address}`}><button className="ghost">Compare</button></Link>
        <Copy value={address} label="Copy" />
        <Explorer chain={chain} kind="addr" value={address} />
        <PinButton entity={{ kind: "wallet", href: `/admin/wallets/${chain}/${address}`,
                             label: short(address, 6, 4), chain }} />
      </div>
      <ExportMenu label="Export" run={(f) => exportWallet(chain, address, f)} />
    </>
  );
}

// --------------------------------------------------------------- alert ----

interface AlertPeek {
  ok: boolean; reason?: string;
  alert: {
    id: number; chain: string; token: string; symbol: string | null;
    alert_type: string; triggered_at: number;
    trigger_mcap: number | null; trigger_liquidity: number | null;
    wallets_involved: number; peak_roi_pct: number | null;
    wallets: { wallet: string; labels: string[]; buy_usd: number | null }[];
    intel: { signal_score: number | null; signal_band: string | null } | null;
  };
}

function AlertBody({ id }: { id: string }) {
  const live = useLive<AlertPeek>(`/alerts/${id}`, { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "No such alert."}</p>;
  const a = d.alert;
  const lead = a.wallets?.[0];
  return (
    <>
      <h3 className="peek-name">
        {a.symbol ? `$${a.symbol}` : "Unnamed token"}
        <span className="dim small"> {a.alert_type.replace(/_/g, " ")}</span>
      </h3>
      <div className="addr small">
        <Chain chain={a.chain} /> <code>{short(a.token, 8, 6)}</code> <Copy value={a.token} />
      </div>
      <Field label="When" value={`${ago(a.triggered_at)} ago`} />
      <Field label="Signal" value={a.intel?.signal_score != null
        ? `${a.intel.signal_score.toFixed(0)}${a.intel.signal_band ? ` · ${a.intel.signal_band.toLowerCase()}` : ""}`
        : "not scored"} />
      <Field label="MC at alert" value={a.trigger_mcap != null ? usd(a.trigger_mcap) : "not recorded"} />
      <Field label="Liquidity at alert" value={a.trigger_liquidity != null ? usd(a.trigger_liquidity) : "not recorded"} />
      <Field label="Peak sampled" value={a.peak_roi_pct != null ? `${a.peak_roi_pct.toFixed(0)}%` : "not measured yet"} />
      <Field label="Wallets" value={num(a.wallets_involved)} />
      {lead && <Field label="Lead wallet" value={<WalletLink chain={a.chain} address={lead.wallet} />} />}
      <div className="peek-actions">
        <Link to={`/admin/alerts/${a.id}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${a.chain}/${a.token}`}><button className="ghost">Token</button></Link>
        {lead && <Link to={`/admin/wallets/${a.chain}/${lead.wallet}`}><button className="ghost">Wallet</button></Link>}
        <Link to={`/admin/deployments/${a.chain}/${a.token}`}><button className="ghost">Deployment</button></Link>
        <Copy value={a.token} label="Copy CA" />
      </div>
    </>
  );
}

// ---------------------------------------------------------- deployment ----

export interface Stage { stage: string; state: string; detail: string; meaning: string }
interface DeploymentPeek {
  ok: boolean; reason?: string;
  chain: string; token: string; symbol: string | null; deployer: string | null;
  score: number | null;
  evidence: { detected_at: number; protocol: string | null;
              protocol_confidence: string | null; fdv_usd: number | null;
              liq_usd: number | null; deployer_worth: number | null;
              tradeability: string | null; risk_level: string | null;
              actionability: string | null; kind: string | null; source: string | null };
  first_stop: Stage | null;
  alerts: { delivered: boolean }[];
}

export const STAGE_TONE: Record<string, "ok" | "warn" | "bad" | "muted" | "info"> = {
  DONE: "ok", STOPPED: "bad", UNKNOWN: "warn", PENDING: "info", NOT_REACHED: "muted",
};

function DeploymentBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<DeploymentPeek>(`/deployments/detail/${chain}/${token}`,
                                       { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "No deployment record."}</p>;
  const e = d.evidence;
  const label = d.symbol ? `$${d.symbol}` : "Unnamed token";
  return (
    <>
      <h3 className="peek-name">{label}
        <span className="dim small"> {words(e.kind, "event")}</span>
      </h3>
      <div className="addr small">
        <Chain chain={d.chain} /> <code>{short(d.token, 8, 6)}</code> <Copy value={d.token} />
      </div>
      <Field label="Detected" value={`${ago(e.detected_at)} ago · ${e.source ?? "feed"}`} />
      <Field label="Launchpad" value={e.protocol
        ? `${e.protocol}${e.protocol_confidence ? ` · ${e.protocol_confidence.toLowerCase()}` : ""}`
        : "not attributed"} />
      <Field label="Deployer" value={d.deployer
        ? <WalletLink chain={d.chain} address={d.deployer} /> : "not resolved"} />
      <Field label="Deployer wealth" value={e.deployer_worth != null ? usd(e.deployer_worth) : "not measured"} />
      <Field label="FDV · liquidity" value={`${usd(e.fdv_usd)} · ${usd(e.liq_usd)}`} />
      <Field label="Signal" value={d.score != null ? d.score.toFixed(0) : "not scored"} />
      <Field label="Tradeability" value={words(e.tradeability, "not checked")} />
      <Field label="Risk" value={words(e.risk_level, "not checked")} />
      <Field label="Actionability" value={words(e.actionability, "not decided")} />
      <Field label="Cards sent" value={num(d.alerts.filter((a) => a.delivered).length)} />
      {d.first_stop && (
        <p className="small" style={{ marginTop: 8 }}>
          <Badge tone={STAGE_TONE[d.first_stop.state] ?? "muted"}>
            {d.first_stop.state.replace("_", " ")} at {d.first_stop.stage}
          </Badge>{" "}
          <span className="muted">{d.first_stop.detail || d.first_stop.meaning}</span>
        </p>
      )}
      <div className="peek-actions">
        <Link to={`/admin/deployments/${chain}/${token}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${chain}/${token}`}><button className="ghost">Token</button></Link>
        {d.deployer && <Link to={`/admin/wallets/${chain}/${d.deployer}`}><button className="ghost">Deployer</button></Link>}
        <Copy value={token} label="Copy CA" />
        <PinButton entity={{ kind: "deployment", href: `/admin/deployments/${chain}/${token}`,
                             label, chain }} />
      </div>
    </>
  );
}

// ----------------------------------------------------------- launchpad ----

export interface LaunchpadWindow {
  state: string; detected: number; alerts: number; confidence: string | null;
  last_seen_age: number | null; why: string;
  by_confidence?: Record<string, number>;
}
interface LaunchpadPeek {
  ok: boolean; reason?: string; key: string; name: string; chain: string;
  attribution: string | null; issues_through: string | null; samples: number;
  windows: Record<string, LaunchpadWindow | null>;
}

export const LAUNCHPAD_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  VERIFIED: "ok", PROVIDER_CONFIRMED: "ok", PARTIAL: "warn",
  NOT_DETECTED: "muted", UNVERIFIED: "muted", UNSUPPORTED: "muted", ERROR: "bad",
};

function LaunchpadBody({ id }: { id: string }) {
  const live = useLive<LaunchpadPeek>(`/deployments/launchpads/${id}`, { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "Not an active launchpad."}</p>;
  const day = d.windows?.["24h"];
  return (
    <>
      <h3 className="peek-name">{d.name}</h3>
      <div className="addr small"><Chain chain={d.chain} /></div>
      <Field label="Status (24h)" value={day
        ? <Badge tone={LAUNCHPAD_TONE[day.state] ?? "muted"} title={day.why}>{day.state.replace(/_/g, " ")}</Badge>
        : "not reported"} />
      <Field label="Launches (24h)" value={num(day?.detected ?? null)} />
      <Field label="Alerts (24h)" value={num(day?.alerts ?? null)} />
      <Field label="Best confidence" value={words(day?.confidence, "none this window")} />
      <Field label="Last seen" value={day?.last_seen_age != null
        ? `${ago(Math.floor(Date.now() / 1000) - day.last_seen_age)} ago` : "not in this window"} />
      <Field label="Attributed by" value={words(d.attribution, "—")} />
      {d.issues_through && <Field label="Issues through" value={d.issues_through} />}
      <p className="muted small">{day?.why}</p>
      <div className="peek-actions">
        <Link to={`/admin/deployments/launchpads/${d.key}`}><button>Open</button></Link>
        <Link to={`/admin/deployments?tab=feed&protocol=${d.key}`}><button className="ghost">Its launches</button></Link>
        <PinButton entity={{ kind: "launchpad", href: `/admin/deployments/launchpads/${d.key}`,
                             label: d.name, chain: d.chain }} />
      </div>
    </>
  );
}

const TITLES: Record<PeekKind, string> = {
  token: "Token quick view", wallet: "Wallet quick view", alert: "Alert quick view",
  deployment: "Deployment quick view", launchpad: "Launchpad quick view",
};

export default function QuickView() {
  const [open, , close] = usePeek();
  if (!open) return null;
  return (
    <Drawer onClose={close} title={TITLES[open.kind]}>
      {open.kind === "token" && <TokenBody chain={open.chain} token={open.id} />}
      {open.kind === "wallet" && <WalletBody chain={open.chain} address={open.id} />}
      {open.kind === "alert" && <AlertBody id={open.id} />}
      {open.kind === "deployment" && <DeploymentBody chain={open.chain} token={open.id} />}
      {open.kind === "launchpad" && <LaunchpadBody id={open.id} />}
    </Drawer>
  );
}
