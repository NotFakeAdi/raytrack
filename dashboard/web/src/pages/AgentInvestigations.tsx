// What the agent has looked at, what it decided, and what each one cost.
//
// The columns are chosen so the cheap question — "is this thing working and
// is it expensive?" — is answerable without opening anything: coverage,
// tool calls, whether Nansen was touched, whether the self-check held.
//
// Two things the list is careful about:
//
//   · COVERAGE is shown beside every decision. A decision on 12% coverage
//     and the same decision on 95% are not the same statement, and a list
//     that showed only the word would make them look identical.
//   · A failed self-check is marked on the row. The check degrades the
//     decision already, but an operator scanning the list should be able to
//     see that it happened without reading the record.
//
// The page also QUEUES one, which it did not until now. It shipped
// read-only, so the only way to give the agent a subject was a POST from a
// terminal -- and the operator it was built for ended up handing over an
// admin token to get around that, which is a UI failure with a security
// bill attached. A page that shows a queue and cannot add to it is half a
// page.
//
// ONE read: `/agent/investigations`. The queue form posts and then reloads
// that same read rather than keeping its own copy of the list.

import { useState } from "react";
import { Link } from "react-router-dom";
import { useChains } from "../components/ChainTabs";
import { Segmented } from "../components/Segmented";
import { ApiError, api } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num, short,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/agent";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// Nothing is styled as good news. ALERT_CANDIDATE is the loudest state this
// layer has and it is still only "a person should look", so it is info and
// not a green tick.
const DECISION_TONE: Record<string, Tone> = {
  IGNORE: "muted",
  WATCH: "info",
  INVESTIGATE: "warn",
  ALERT_CANDIDATE: "info",
  INSUFFICIENT_EVIDENCE: "muted",
  BLOCKED: "bad",
};

interface Row {
  id: number;
  chain: string;
  subject_type: string;
  subject_id: string;
  reference_ts: number;
  is_historical: number;
  trigger: string;
  mode: string;
  status: string;
  decision: string | null;
  coverage: number | null;
  facts_total: number | null;
  facts_unknown: number | null;
  conflicts: number | null;
  self_check_ok: number | null;
  outcome_status: string | null;
  created_at: number;
  completed_at: number | null;
  tool_calls?: number | null;
  nansen_calls?: number | null;
  provider_calls?: number | null;
  duration_ms?: number | null;
}

interface Doc {
  ok: boolean;
  enabled: boolean;
  mode: string;
  why_off: string | null;
  rows: Row[] | null;
  by_decision: Record<string, number> | null;
  by_status: Record<string, number> | null;
  decisions: Record<string, string> | null;
  disclaimers: string[];
}

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

// What the planner has a plan for, and nothing else. The route refuses the
// rest -- it used to accept `deployer` and `pool`, which fell through to
// the token path and investigated the wrong subject -- so the picker must
// not offer what the server will turn down.
const SUBJECTS: Array<[string, string]> = [
  ["token", "Token"],
  ["wallet", "Wallet"],
];

interface Queued {
  id?: number | null;
  status?: string | null;
  existing?: boolean;
  requeued?: boolean;
  refused?: string | null;
  reusable?: boolean;
  why?: string | null;
  queued_only?: string | null;
}

/**
 * Give the agent a subject.
 *
 * Three things this is careful about, each one a way the button could lie:
 *
 * · **A refusal is shown, not swallowed.** The route answers a bad chain, a
 *   malformed address or a future reference time with a sentence; that
 *   sentence is what appears, because "failed" tells an operator nothing
 *   they can act on.
 * · **It says when nothing will run.** Queueing while the agent is off
 *   succeeds and then sits there for ever. The server says so in
 *   `queued_only` and this repeats it, rather than showing a tick that
 *   means "recorded" while the operator reads it as "done".
 * · **An existing investigation is not a new one.** The route is idempotent
 *   by (subject, moment); when it hands back the one that already covers
 *   that moment, the form says so instead of implying it just ran.
 */
function QueueOne({ enabled, onDone }: {
  enabled: boolean;
  onDone: () => void;
}) {
  const chains = useChains();
  const [kind, setKind] = useState("token");
  const [chain, setChain] = useState("solana");
  const [subject, setSubject] = useState("");
  const [at, setAt] = useState("");
  const [busy, setBusy] = useState(false);
  const [got, setGot] = useState<Queued | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Pasted contract addresses arrive with whitespace and newlines more
  // often than not, and a trailing space is a 400 that reads as a bug.
  const clean = subject.trim();

  const run = async () => {
    setBusy(true);
    setErr(null);
    setGot(null);
    const q = new URLSearchParams({
      subject_type: kind, subject_id: clean, chain,
    });
    if (at) {
      const secs = Math.floor(new Date(at).getTime() / 1000);
      if (Number.isFinite(secs)) q.set("reference_ts", String(secs));
    }
    try {
      setGot(await api.post<Queued>(`${API}/investigate?${q}`, {}));
      // Cleared on success, and this is not tidiness. `enqueue` is
      // idempotent by (subject, MOMENT), and a second click a few seconds
      // later is a different moment -- so a button left armed quietly
      // makes a second investigation of the same token rather than
      // returning the first. Clearing it disables the button, which is the
      // cheapest way to stop a double-click becoming duplicate work.
      setSubject("");
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      title="Investigate something"
      note="The agent reads only what this bot has already stored. A contract it has never observed comes back honestly empty, which is correct and tells you nothing — scan it first."
    >
      <div className="filters" style={{ gap: 10, flexWrap: "wrap" }}>
        <Segmented label="Subject" value={kind} onChange={setKind}
                   options={SUBJECTS} />
        <label>
          Chain{" "}
          <select value={chain} onChange={(e) => setChain(e.target.value)}>
            {chains.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </label>
        <label style={{ flex: "1 1 320px" }}>
          Address{" "}
          <input
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="contract or wallet address"
            spellCheck={false}
            style={{ width: "100%", fontFamily: "monospace" }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && clean && !busy) void run();
            }}
          />
        </label>
        <label>
          As of{" "}
          <input type="datetime-local" value={at}
                 onChange={(e) => setAt(e.target.value)} />
        </label>
        <button disabled={!clean || busy} onClick={() => void run()}>
          {busy ? "queueing…" : "Investigate"}
        </button>
      </div>

      <p className="col-note">
        Leave <b>As of</b> empty to ask about now. Set it to investigate a
        past moment: every tool is then bounded to what the bot knew then,
        and a time in the future is refused rather than answered.
      </p>

      {err && (
        <p className="gap-note"><b>Refused.</b> {err}</p>
      )}

      {got && (
        <p className="gap-note">
          {got.refused ? (
            <><b>Refused — {words(got.refused)}.</b> {got.why}</>
          ) : (
            <>
              <b>
                {got.requeued ? "Queued again" :
                 got.existing ? "Already investigated" : "Queued"}
                {got.id ? ` — #${got.id}` : ""}.
              </b>{" "}
              {got.existing && !got.requeued
                ? "This is the investigation that already covers that "
                  + "subject at that moment, not a new one. "
                : ""}
              {!got.existing && !at
                ? "Asking again without an As of makes a SECOND "
                  + "investigation, because a later click is a later "
                  + "moment. "
                : ""}
              {got.why ?? ""}{" "}
              {got.id && (
                <Link to={`/admin/agent/investigation?id=${got.id}`}>
                  Open it
                </Link>
              )}
              {!enabled && (
                <>
                  {" "}<b>The agent is off</b>, so this will sit in the
                  queue until it is switched on.
                </>
              )}
            </>
          )}
        </p>
      )}
    </Panel>
  );
}

export default function AgentInvestigations() {
  const [decision, setDecision] = useUrlState<string>("decision", "");
  const live = useLive<Doc>(
    `${API}/investigations?limit=100${decision ? `&decision=${decision}` : ""}`,
    { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Investigations</h1>
        <span className="sub">
          What the agent read, what it could not, and what it concluded. It
          cannot send an alert.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => (
          <>
            {!d.enabled && (
              <div className="gap-note"><b>The agent is off.</b>{" "}
                {d.why_off}</div>
            )}

            <QueueOne enabled={d.enabled} onDone={live.reload} />

            <Panel
              title="What has been decided"
              note="A decision is a reading of what could be found. It is not a forecast."
            >
              <div className="stats">
                <Stat label="Mode" big value={<span>{words(d.mode)}</span>}
                      hint={d.enabled ? "running" : "not running"} />
                {Object.entries(d.by_decision ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>}
                        hint={(d.decisions ?? {})[k] ?? ""} />
                ))}
              </div>
              <div className="filters" style={{ margin: "10px 0" }}>
                <Segmented
                  label="Decision"
                  value={decision}
                  onChange={setDecision}
                  options={[["", "all"] as [string, string]].concat(
                    Object.keys(d.by_decision ?? {}).map(
                      (k) => [k, words(k)] as [string, string]))}
                />
              </div>
            </Panel>

            <Panel
              title="Investigations"
              note="Coverage travels with every decision: the same word on 12% and on 95% are not the same statement."
            >
              <Table
                head={["When", "Subject", "Trigger", "Decision", "Coverage",
                       "Unknown", "Tools", "Nansen", "Checks", "Outcome"]}
                rows={(d.rows ?? []).map((r) => [
                  <Link key="t" to={`/admin/agent/investigation?id=${r.id}`}>
                    {ago(r.completed_at ?? r.created_at)}
                  </Link>,
                  <span key="s">
                    <b>{short(r.subject_id)}</b>{" "}
                    <span className="muted">
                      {r.subject_type} · {r.chain}
                      {r.is_historical ? " · historical" : ""}
                    </span>
                  </span>,
                  <span key="g" className="muted">{words(r.trigger)}</span>,
                  <Badge key="d"
                         tone={DECISION_TONE[r.decision ?? ""] ?? "muted"}
                         title={(d.decisions ?? {})[r.decision ?? ""] ?? ""}>
                    {words(r.decision ?? r.status)}
                  </Badge>,
                  <span key="c">{pct(r.coverage)}</span>,
                  // Not styled as a fault. An unreadable fact is a coverage
                  // fact, and the agent is required to report it.
                  <span key="u" className="muted">
                    {num(r.facts_unknown ?? 0)} of {num(r.facts_total ?? 0)}
                  </span>,
                  <span key="x">{num(r.tool_calls ?? 0)}</span>,
                  <span key="n" className="muted">
                    {r.nansen_calls ? num(r.nansen_calls) : "—"}
                  </span>,
                  <Badge key="k"
                         tone={r.self_check_ok ? "ok" : "warn"}
                         title={r.self_check_ok
                           ? "every fatal check passed"
                           : "a self-check failed and the decision was degraded"}>
                    {r.self_check_ok ? "held" : "degraded"}
                  </Badge>,
                  // Free: the column is already on the row. MATURE is
                  // not "good" and NOT_MATURE is not "bad" — neither is
                  // toned, because the outcome is a measurement and not
                  // a verdict on the decision.
                  <Badge key="o"
                         tone={r.outcome_status === "MATURE" ? "ok" : "muted"}
                         title="what followed, measured after the decision">
                    {r.outcome_status ? words(r.outcome_status) : "not yet"}
                  </Badge>,
                ])}
                empty="Nothing has been investigated yet."
              />
            </Panel>

            {(d.disclaimers ?? []).map((line, i) => (
              <p key={i} className="col-note">{line}</p>
            ))}
          </>
        )}
      </Body>
    </>
  );
}
