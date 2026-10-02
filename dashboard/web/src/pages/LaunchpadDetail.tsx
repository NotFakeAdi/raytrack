// One launchpad: how we identify it, what the detector saw, and its launches.
//
// Part 26 / 28 / 57. The Launchpads tab says "Pump.fun · VERIFIED · 3,876";
// this page says why that word, from which evidence, and which launches it
// counted. Attribution is the creation program or a provider label -- never
// a token's name, symbol or website -- and the page says which one applies.

import { Link, useParams } from "react-router-dom";
import { useCrumbName } from "../components/Breadcrumbs";
import { REFRESH, useLive } from "../lib/refresh";
import { PinButton } from "../components/Workspace";
import { usePeek, type LaunchpadWindow } from "../components/QuickView";
import { lpStatus } from "../lib/launchpads";
import { useVisit } from "../lib/workspace";
import {
  Badge, Body, Chain, Copy, Field, Freshly, Panel, Stat, Table, ago, num, usd,
} from "../lib/ui";

interface Detail {
  ok: boolean; reason?: string;
  key: string; name: string; chain: string; type: string;
  attribution: string | null; detection: string | null;
  issues_through: string | null; programs: string[]; samples: number;
  notes: string | null;
  windows: Record<"24h" | "7d", LaunchpadWindow | null>;
  recent: {
    chain: string; token: string; symbol: string | null; detected_at: number;
    protocol_confidence: string | null; deployer: string | null;
    fdv_usd: number | null; liq_usd: number | null; status: string | null;
    disposition: string | null; tradeability_state: string;
  }[];
  note: string;
}

const lower = (v: string | null | undefined, f = "—") =>
  v ? v.replace(/_/g, " ").toLowerCase() : f;

function WindowStats({ label, w }: { label: string; w: LaunchpadWindow | null }) {
  if (!w) return <p className="muted">Not reported for {label}.</p>;
  return (
    <div className="stats">
      {/* `lpStatus`, like the tab -- this printed the raw state through
          a second tone table, so a VERIFIED launchpad that detected
          nothing read green "VERIFIED" here and amber "NOT DETECTED" on
          the page it was opened from. */}
      <Stat label={`Status · ${label}`} value={
        <Badge tone={lpStatus(w).tone} title={w.why}>{lpStatus(w).word}</Badge>
      } hint={w.why} />
      <Stat label={`Launches · ${label}`} value={num(w.detected)} />
      <Stat label={`Alerts · ${label}`} value={num(w.alerts)} />
      <Stat label="Best confidence" value={lower(w.confidence, "none")} />
      <Stat label="Last seen" value={w.last_seen_age != null
        ? `${ago(Math.floor(Date.now() / 1000) - w.last_seen_age)} ago` : "not in window"} />
      {w.by_confidence && Object.keys(w.by_confidence).length > 0 && (
        <Stat label="By confidence" value={
          <span className="small">{Object.entries(w.by_confidence)
            .map(([k, n]) => `${lower(k)} ${num(n)}`).join(" · ")}</span>
        } hint="Proven by the creation program or a provider label, against venue-only." />
      )}
    </div>
  );
}

export default function LaunchpadDetail() {
  const { key = "" } = useParams();
  const [, peek] = usePeek();
  const live = useLive<Detail>(`/deployments/launchpads/${key}`, { interval: REFRESH.steady });
  useCrumbName(`/admin/deployments/launchpads/${key}`, live.data?.name ?? null);
  const d = live.data;
  useVisit("launchpad", `/admin/deployments/launchpads/${key}`, d?.name ?? null,
           "launchpad", d?.chain);

  return (
    <>
      <div className="page-head">
        <h1>{d?.name ?? key}</h1>
        <span className="sub">{d?.chain && <Chain chain={d.chain} />} launchpad</span>
        <span className="spacer" />
        <PinButton entity={{ kind: "launchpad", href: `/admin/deployments/launchpads/${key}`,
                             label: d?.name ?? key, chain: d?.chain }} />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      <Body live={live} rows={6}>
        {(x) => !x.ok ? (
          <div className="gap-note">
            {x.reason ?? "Not an active launchpad."} Retired platforms keep their
            name on old rows but are not surveyed.{" "}
            <Link to="/admin/deployments?tab=launchpads">All launchpads</Link>
          </div>
        ) : (
          <>
            <div className="page-actions">
              <Link to={`/admin/deployments?tab=feed&protocol=${x.key}`}>
                <button>All its launches</button>
              </Link>
            </div>
            <Panel title="Last 24 hours"><WindowStats label="24h" w={x.windows["24h"]} /></Panel>
            <Panel title="Last 7 days"><WindowStats label="7d" w={x.windows["7d"]} /></Panel>

            <div className="grid two">
              <Panel title="How it is identified" note={x.note}>
                <Field label="Attributed by" value={lower(x.attribution)} />
                {/* The registry's starting position, not what was seen: the
                    status above is the detector's own reading. */}
                <Field label="Registry default (before any detection)" value={lower(x.detection)} />
                <Field label="Programs confirmed" value={x.programs.length
                  ? <>{x.programs.map((p) => (
                      <span key={p} className="mono small">{p.slice(0, 6)}…{p.slice(-4)} <Copy value={p} /> </span>
                    ))}</>
                  : "none — identified by a provider label only"} />
                <Field label="Launches sampled" value={num(x.samples)} />
                {x.issues_through && (
                  <Field label="Issues through" value={
                    <Link to={`/admin/deployments/launchpads/${x.issues_through}`}>{x.issues_through}</Link>
                  } />
                )}
              </Panel>
              <Panel title="Notes">
                <p className="small">{x.notes ?? "No notes recorded."}</p>
              </Panel>
            </div>

            <Panel title="Recent launches (7 days)" note="Row opens the deployment quick view; the list stays where it is.">
              <Table
                head={["Detected", "Token", "Confidence", "Deployer", "FDV", "Liquidity", "Tradeability", "Outcome"]}
                empty="Nothing attributed to this launchpad in the last seven days."
                onRow={(i) => peek("deployment", x.recent[i].chain, x.recent[i].token)}
                rows={x.recent.map((r) => [
                  `${ago(r.detected_at)} ago`,
                  <span key="t">{r.symbol ? `$${r.symbol}` : <span className="muted">unnamed</span>}{" "}
                    <Copy value={r.token} /></span>,
                  lower(r.protocol_confidence),
                  r.deployer ? <span key="d" className="mono small">{r.deployer.slice(0, 6)}…</span>
                    : <span className="muted">not resolved</span>,
                  usd(r.fdv_usd),
                  usd(r.liq_usd),
                  lower(r.tradeability_state, "not checked"),
                  lower(r.disposition, lower(r.status, "waiting")),
                ])}
              />
            </Panel>
          </>
        )}
      </Body>
    </>
  );
}
