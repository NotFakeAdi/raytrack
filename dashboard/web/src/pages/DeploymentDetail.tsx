// One deployment, end to end: what was detected, what we established, how far
// through the pipeline it got, and what every listening chat would decide.
//
// Part 26 / 32 / 60. "Why didn't this alert?" was answerable only by reading
// a diagnostic table of a hundred rows; this is that answer for one launch,
// in the pipeline's own order, from the stored row. Nothing here fetches from
// a provider or re-runs enrichment -- a stage the row has no record of reads
// NOT REACHED or UNKNOWN, never assumed DONE.

import { Link, useParams } from "react-router-dom";
import { useCrumbName } from "../components/Breadcrumbs";
import { REFRESH, useLive } from "../lib/refresh";
import { Actionable, RiskCell, Tradeable } from "../lib/verdicts";
import { PinButton } from "../components/Workspace";
import { STAGE_TONE, usePeek, type Stage } from "../components/QuickView";
import { useVisit } from "../lib/workspace";
import {
  Badge, Body, Chain, Copy, DataState, Field, Freshly, Panel, Table, WalletLink, ago, explorer, num, short, stamp, usd,
} from "../lib/ui";

interface Detail {
  ok: boolean; reason?: string;
  id: number; chain: string; token: string; symbol: string | null;
  deployer: string | null; deployer_role: string | null;
  deployer_quality: string | null; status: string | null;
  priority: number | null; effective_priority: number | null;
  age_seconds: number | null; attempts: number | null;
  score: number | null; trigger: string | null; worth: number | null;
  funding_usd: number | null; dormancy_days: number | null;
  disposition: string | null; why: string; assessed: boolean;
  chats: { chat_id: number; verdict: string; why: string }[];
  evidence: Record<string, string | number | null> & { risk_flags: string[] };
  pipeline: Stage[];
  first_stop: Stage | null;
  alerts: { id: number; chat_id: number; trigger: string | null;
            sent_at: number | null; delivered: boolean }[];
  enabled_chats: number;
  note: string;
}

const w = (v: unknown, fallback = "not recorded") =>
  v === null || v === undefined || v === "" ? fallback
    : String(v).replace(/_/g, " ").toLowerCase();

const str = (v: unknown): string | null =>
  typeof v === "string" ? v : null;

export default function DeploymentDetail() {
  const { chain = "", token = "" } = useParams();
  const [, peek] = usePeek();
  const live = useLive<Detail>(`/deployments/detail/${chain}/${token}`,
                               { interval: REFRESH.steady });
  const d = live.data;
  useCrumbName(`/admin/deployments/${chain}/${token}`, d?.symbol ? `$${d.symbol}` : null);
  useVisit("deployment", `/admin/deployments/${chain}/${token}`,
           d?.symbol ? `$${d.symbol}` : short(token, 6, 4), "deployment", chain);

  return (
    <>
      <div className="page-head">
        <h1>{d?.symbol ? `$${d.symbol}` : "Deployment"}</h1>
        <span className="sub"><Chain chain={chain} /> <code>{short(token, 8, 6)}</code>{" "}
          <Copy value={token} label="Copy CA" /></span>
        <span className="spacer" />
        <PinButton entity={{ kind: "deployment", href: `/admin/deployments/${chain}/${token}`,
                             label: d?.symbol ? `$${d.symbol}` : short(token, 6, 4), chain }} />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(x) => !x.ok ? (
          <div className="gap-note">
            {x.reason ?? "No deployment record."} A token can be alerted on by
            wallet tracking without detection ever seeing its launch.{" "}
            <Link to={`/admin/tokens/${chain}/${token}`}>Open the token page</Link>
          </div>
        ) : (
          <>
            <div className="page-actions">
              <Link to={`/admin/tokens/${chain}/${token}`}><button>Token</button></Link>
              {x.deployer && (
                <button className="ghost" onClick={() => peek("wallet", chain, x.deployer!)}>
                  Deployer quick view
                </button>
              )}
              {explorer(chain, "token", token) && (
                <a className="button-link" href={explorer(chain, "token", token)!}
                   target="_blank" rel="noreferrer">Explorer ↗</a>
              )}
            </div>

            <Panel title="Where it got to"
                   note="Each stage from what the stored row says happened. UNKNOWN is a gap in what we could read, not a rejection; PENDING is still in the queue.">
              {x.first_stop ? (
                <p className="lead-line">
                  <Badge tone={STAGE_TONE[x.first_stop.state] ?? "muted"}>
                    {x.first_stop.state.replace("_", " ")}
                  </Badge>{" "}
                  at <b>{x.first_stop.stage}</b> — {x.first_stop.detail || x.first_stop.meaning}
                </p>
              ) : (
                <p className="lead-line"><Badge tone="ok">DELIVERED</Badge> every stage completed.</p>
              )}
              <ol className="pipeline">
                {x.pipeline.map((s) => (
                  <li key={s.stage} className={`pipe-${s.state.toLowerCase()}`}>
                    <Badge tone={STAGE_TONE[s.state] ?? "muted"}>{s.state.replace("_", " ")}</Badge>
                    <b>{s.stage}</b>
                    <span className="muted small">{s.detail || s.meaning}</span>
                  </li>
                ))}
              </ol>
            </Panel>

            {/* `evidence` is a loose record, so TypeScript widens every
                value to string | number | null. The verdict components take
                a verdict code; `str` narrows without pretending a number
                could be one. */}
            <div className="grid two">
              <Panel title="Detection">
                <Field label="Detected" value={x.evidence.detected_at
                  ? `${stamp(Number(x.evidence.detected_at))} · ${ago(Number(x.evidence.detected_at))} ago` : "not recorded"} />
                <Field label="Deployed" value={x.evidence.deployed_at
                  ? `${stamp(Number(x.evidence.deployed_at))}` : "not recorded"} />
                <Field label="Event" value={w(x.evidence.kind)} />
                <Field label="Source" value={w(x.evidence.source)} />
                <Field label="Creation" value={w(x.evidence.creation_state, "not proven either way")} />
                <Field label="Launchpad" value={x.evidence.protocol
                  ? <Link to={`/admin/deployments/launchpads/${x.evidence.protocol}`}>
                      {String(x.evidence.protocol)}</Link>
                  : "not attributed"} />
                <Field label="Attribution" value={x.evidence.protocol
                  ? `${w(x.evidence.protocol_confidence, "?")} · ${w(x.evidence.protocol_method, "?")}` : "—"} />
                <Field label="FDV at detection" value={usd(x.evidence.fdv_usd as number | null)} />
                <Field label="Liquidity at detection" value={usd(x.evidence.liq_usd as number | null)} />
              </Panel>
              <Panel title="Deployer">
                <Field label="Deployer" value={x.deployer
                  ? <WalletLink chain={chain} address={x.deployer} /> : w(x.evidence.resolution, "not resolved")} />
                <Field label="Resolved via" value={w(x.evidence.deployer_via, "—")} />
                <Field label="Resolution" value={w(x.evidence.resolution)} />
                {x.evidence.resolution_detail && (
                  <Field label="Detail" value={String(x.evidence.resolution_detail)} />
                )}
                <Field label="Role" value={w(x.deployer_role, "not classified")} />
                <Field label="Wealth" value={x.worth != null ? usd(x.worth)
                  : <DataState state="not_measured" />} />
                <Field label="Funding" value={x.funding_usd != null
                  ? usd(x.funding_usd) : <DataState state="not_measured" />} />
                <Field label="Dormant before" value={x.dormancy_days != null
                  ? `${num(x.dormancy_days)} days`
                  : <DataState state="not_measured" />} />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Verdicts" note="Four separate answers. A high signal is not a safe token, and a tradeable one is not a guaranteed fill.">
                <Field label="Signal" value={x.score != null
                  ? `${x.score.toFixed(0)}${x.evidence.score_band ? ` · ${w(x.evidence.score_band)}` : ""}`
                  : <DataState state="not_measured" />} />
                <Field label="Trigger" value={w(x.trigger, "none matched")} />
                {/* THE SHARED COMPONENTS, not prose. Every LIST in the
                    app renders these four as toned badges through
                    `lib/verdicts`; this page -- the one somebody opens to
                    SETTLE the question -- rendered them as grey sentences
                    in its own words, so BLOCKED looked the same as
                    "not checked" and neither looked like the red badge
                    the list had just shown. One renderer, or the detail
                    page contradicts the list it was opened from. */}
                <Field label="Tradeability"
                       value={<Tradeable state={str(x.evidence.tradeability)} />} />
                <Field label="Risk"
                       value={<RiskCell level={str(x.evidence.risk_level)}
                                        flags={x.evidence.risk_flags} />} />
                {x.evidence.risk_flags?.length > 0 && (
                  <Field label="Risk flags" value={x.evidence.risk_flags.join(", ")} />
                )}
                <Field label="Actionability"
                       value={<Actionable mode={str(x.evidence.actionability)} />} />
                {x.evidence.actionability_why && (
                  <Field label="Why" value={String(x.evidence.actionability_why)} />
                )}
                <Field label="Outcome" value={<span title={x.why}>{w(x.disposition, "—")}</span>} />
              </Panel>
              <Panel title="Queue">
                <Field label="Status" value={w(x.status, "raw")} />
                <Field label="Attempts" value={num(x.attempts)} />
                <Field label="Priority" value={x.priority != null
                  ? `${x.priority.toFixed(0)} (now ${x.effective_priority?.toFixed(0) ?? "?"})`
                  : <DataState state="not_measured" />} />
                <Field label="Age" value={x.age_seconds != null ? `${ago(Math.floor(Date.now() / 1000) - x.age_seconds)} old` : "—"} />
                {x.evidence.last_error && <Field label="Last error" value={String(x.evidence.last_error)} />}
                {x.evidence.excluded && (
                  <Field label="Excluded" value={`${w(x.evidence.excluded)}${x.evidence.exclude_detail ? ` — ${x.evidence.exclude_detail}` : ""}`} />
                )}
                {!x.assessed && (
                  <p className="muted small">Enriched before assessments were stored: the verdicts above are a reconstruction.</p>
                )}
              </Panel>
            </div>

            <Panel title={`Per chat · ${num(x.enabled_chats)} listening`}
                   note="What each chat's CURRENT settings decide for this launch. Replayed, not re-sent.">
              <Table
                head={["Chat", "Verdict", "Why"]}
                empty="No chat has deployment alerts switched on, so nothing could be delivered."
                rows={x.chats.map((c) => [
                  <code key="c">{c.chat_id}</code>,
                  <Badge key="v" tone={c.verdict === "WOULD_ALERT" || c.verdict === "ALERTED" ? "ok"
                    : c.verdict === "DUPLICATE" ? "muted" : "warn"}>{c.verdict.replace(/_/g, " ")}</Badge>,
                  <span key="w" className="small">{c.why}</span>,
                ])}
              />
            </Panel>

            <Panel title="Cards" note="Delivered means Telegram returned a message id. A refused send is recorded, never counted as delivered.">
              <Table
                head={["Sent", "Chat", "Trigger", "Delivered"]}
                empty="No card was sent for this launch."
                rows={x.alerts.map((a) => [
                  a.sent_at ? `${ago(a.sent_at)} ago` : "—",
                  <code key="c">{a.chat_id}</code>,
                  w(a.trigger, "—"),
                  a.delivered ? <Badge key="d" tone="ok">yes</Badge> : <Badge key="d" tone="bad">refused</Badge>,
                ])}
              />
            </Panel>
            <p className="col-note">{x.note}</p>
          </>
        )}
      </Body>
    </>
  );
}
