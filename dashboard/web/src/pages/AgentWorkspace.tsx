// One investigation, in the order a person reads it: what it decided, what
// held it up, then the evidence in four columns.
//
// The four columns are the design. Supporting, adverse, UNKNOWN and
// conflicting are separate lists, because merging the last two into the
// second is exactly the mistake the whole layer is built to avoid: an axis
// nobody could read is not a point against the subject, and two sources
// disagreeing is not one of them being wrong.
//
// Every claim expands to its provenance — source, record, the two clocks
// and the sample — so nothing on this page has to be taken on trust.
//
// ONE read: `/agent/investigation?id=`.

import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num, short, stamp,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/agent";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const DECISION_TONE: Record<string, Tone> = {
  IGNORE: "muted", WATCH: "info", INVESTIGATE: "warn",
  ALERT_CANDIDATE: "info", INSUFFICIENT_EVIDENCE: "muted", BLOCKED: "bad",
};

const ROLE_TONE: Record<string, Tone> = {
  supporting: "info", adverse: "bad", unknown: "warn", context: "muted",
};

interface Fact {
  role: string; fact: string; value_num: number | null;
  value_text: string | null; source: string; record: string | null;
  data_state: string; reference_ts: number | null;
  observed_at: number | null; knowledge_ts: number | null;
  sample: number | null; why: string | null;
  detail: Record<string, unknown> | null;
}

interface Doc {
  ok: boolean;
  enabled: boolean;
  investigation: {
    id: number; chain: string; subject_type: string; subject_id: string;
    reference_ts: number; is_historical: number; trigger: string;
    mode: string; status: string; decision: string | null; why: string | null;
    coverage: number | null; facts_total: number; facts_unknown: number;
    conflicts: number; self_check_ok: number;
    self_check: { ok?: boolean; failed?: string[]; fatal?: string[];
                  passed?: string[];
                  checks?: Record<string, { passed: boolean | null;
                                            why: string; fatal: boolean;
                                            asks: string }> } | null;
    budget: Record<string, unknown> | null;
    triage: Record<string, unknown> | null;
    gaps: Array<{ gap: string; why: string }> | null;
    summary: { lines?: string[];
               conflicts?: Array<Record<string, any>>;
               disclaimers?: string[];
               candidate_withheld?: string } | null;
    engine_verdict: { decision?: string; why?: string;
                      kinds_read?: string[]; missing?: string[] } | null;
    completed_at: number | null;
  } | null;
  evidence: Record<string, Fact[]> | null;
  outcomes: Array<{ metric: string; horizon: string; value: number | null;
                    reference: number | null; observed: number | null;
                    sample: number | null; denominator: string;
                    source: string; maturity: string; data_state: string;
                    due_ts: number | null;
                    outcome_ts: number | null }> | null;
  outcome_note: string;
  tool_calls: Array<{ seq: number; tool: string; state: string;
                      facts: number | null; ms: number | null;
                      why: string | null;
                      args: Record<string, unknown> | null }> | null;
  counts: Record<string, number> | null;
  checks: Record<string, { asks: string; fatal: boolean }> | null;
  conflict_meaning: Record<string, string> | null;
  disclaimers: string[];
}

const pct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

function val(f: Fact): string {
  if (f.value_num != null) return String(f.value_num);
  if (f.value_text) return f.value_text;
  return "—";
}

function FactTable({ rows }: { rows: Fact[] }) {
  return (
    <Table
      dense
      head={["Fact", "Value", "Source", "State", "Seen", "Sample", "Why"]}
      rows={rows.map((f, i) => [
        <b key={`f${i}`}>{words(f.fact)}</b>,
        <span key={`v${i}`}>{val(f)}</span>,
        // The source is never implicit. An outside claim that did not name
        // where it came from fails a fatal self-check.
        <Badge key={`s${i}`}
               tone={f.source === "RAYTRACK" ? "muted" : "info"}
               title={f.record ?? ""}>
          {f.source}
        </Badge>,
        <Badge key={`d${i}`}
               tone={f.data_state === "AVAILABLE" ? "ok"
                 : f.data_state === "UNAVAILABLE" ? "bad" : "warn"}>
          {words(f.data_state)}
        </Badge>,
        <span key={`o${i}`} className="muted">
          {f.observed_at ? ago(f.observed_at) : "—"}
        </span>,
        <span key={`n${i}`} className="muted">
          {f.sample == null ? "—" : num(f.sample)}
        </span>,
        <span key={`w${i}`} className="col-note">{f.why ?? ""}</span>,
      ])}
      empty="Nothing in this column."
    />
  );
}

export default function AgentWorkspace() {
  const [id] = useUrlState<string>("id", "");
  // As UserDetail: no id, no request. `ScanDetail.tsx` is the pattern.
  const live = useLive<Doc>(`${API}/investigation?id=${id}`,
                            { interval: REFRESH.slow, skip: !id });

  return (
    <>
      <div className="page-head">
        <h1>Investigation</h1>
        <span className="sub">
          What was read, what could not be, and what follows from it.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => {
          const inv = d.investigation;
          if (!inv) return <p className="col-note">No such investigation.</p>;
          const ev = d.evidence ?? {};
          const sc = inv.self_check ?? {};
          return (
            <>
              <Panel
                title={`${words(inv.subject_type)} ${short(inv.subject_id)}`}
                note={`${inv.chain} · reference ${stamp(inv.reference_ts)}`
                      + (inv.is_historical ? " · historical" : "")}
              >
                <div className="stats">
                  <Stat label="Decision" big
                        value={
                          <Badge tone={DECISION_TONE[inv.decision ?? ""]
                            ?? "muted"}>
                            {words(inv.decision ?? inv.status)}
                          </Badge>}
                        hint={inv.trigger ? words(inv.trigger) : ""} />
                  <Stat label="Coverage" big
                        value={<span>{pct(inv.coverage)}</span>}
                        hint={`${num(inv.facts_unknown)} of `
                              + `${num(inv.facts_total)} unanswered`} />
                  <Stat label="Self-check"
                        tone={inv.self_check_ok ? undefined : "warn"}
                        value={<span>{inv.self_check_ok
                          ? "held" : "degraded"}</span>}
                        hint={(sc.failed ?? []).length
                          ? `${(sc.failed ?? []).length} failed`
                          : "all passed"} />
                  <Stat label="Conflicts"
                        value={<span>{num(inv.conflicts)}</span>}
                        hint="recorded, never resolved silently" />
                  <Stat label="Mode" value={<span>{words(inv.mode)}</span>} />
                </div>
                {(inv.summary?.lines ?? []).map((l, i) => (
                  <p key={i} className="col-note">{l}</p>
                ))}
                {inv.why && <p className="lead-line">{inv.why}</p>}
                {inv.summary?.candidate_withheld && (
                  <div className="gap-note">
                    <b>A candidate was withheld.</b>{" "}
                    {inv.summary.candidate_withheld}
                  </div>
                )}
              </Panel>

              <Panel
                title="Evidence"
                note="Four columns. Unknown is its own — an axis nobody could read is not a point against the subject."
              >
                {(["supporting", "adverse", "unknown", "context"] as const)
                  .map((role) => (
                    <div key={role} style={{ marginBottom: 12 }}>
                      <p className="col-note">
                        <Badge tone={ROLE_TONE[role]}>{words(role)}</Badge>{" "}
                        {num((ev[role] ?? []).length)}
                      </p>
                      <FactTable rows={ev[role] ?? []} />
                    </div>
                  ))}
              </Panel>

              {!!(inv.summary?.conflicts ?? []).length && (
                <Panel
                  title="Where sources disagree"
                  note="Carried on the record. Nothing here picks a winner."
                >
                  <Table
                    dense
                    head={["About", "One source", "The other", "Resolution",
                           "Why"]}
                    rows={(inv.summary?.conflicts ?? []).map((k, i) => [
                      <b key={`a${i}`}>{words(String(k.about ?? ""))}</b>,
                      <span key={`b${i}`}>
                        {String(k.a?.source ?? "")}: {String(k.a?.says ?? "")}
                      </span>,
                      <span key={`c${i}`}>
                        {String(k.b?.source ?? "")}: {String(k.b?.says ?? "")}
                      </span>,
                      <Badge key={`d${i}`}
                             tone={k.resolution === "UNRESOLVED"
                               ? "warn" : "muted"}
                             title={(d.conflict_meaning ?? {})[
                               String(k.resolution)] ?? ""}>
                        {words(String(k.resolution ?? ""))}
                      </Badge>,
                      <span key={`e${i}`} className="col-note">
                        {String(k.why ?? "")}
                      </span>,
                    ])}
                  />
                </Panel>
              )}

              {/* What FOLLOWED. Kept in its own panel, below the
                  evidence, because an outcome is measured after the
                  decision and is never evidence for it. There is no
                  tick and no cross: that would need a decision rule
                  nobody has stated. */}
              <Panel
                title="What followed"
                note="Measured after the decision. Not a score — there is no right or wrong here."
              >
                <Table
                  dense
                  head={["Horizon", "Metric", "Value", "At T0", "After",
                         "Sample", "Maturity", "Source", "Denominator"]}
                  rows={(d.outcomes ?? []).map((o, i) => [
                    <b key={`h${i}`}>{o.horizon}</b>,
                    <span key={`m${i}`}>{words(o.metric)}</span>,
                    <span key={`v${i}`}>
                      {o.value == null ? "—" : o.value.toFixed(2)}
                    </span>,
                    <span key={`r${i}`} className="muted">
                      {o.reference == null ? "—" : o.reference.toFixed(2)}
                    </span>,
                    <span key={`o${i}`} className="muted">
                      {o.observed == null ? "—" : o.observed.toFixed(2)}
                    </span>,
                    <span key={`s${i}`} className="muted">
                      {o.sample == null ? "—" : num(o.sample)}
                    </span>,
                    // NOT_MATURE is not a bad outcome and UNAVAILABLE is
                    // not a failure. Neither is toned as one.
                    <Badge key={`y${i}`}
                           tone={o.maturity === "MATURE" ? "ok" : "muted"}>
                      {words(o.maturity)}
                    </Badge>,
                    <span key={`c${i}`} className="muted">{o.source || "—"}</span>,
                    <span key={`d${i}`} className="col-note">
                      {o.denominator}
                    </span>,
                  ])}
                  empty="Nothing has been measured yet. An outcome that has not matured is not a bad outcome."
                />
                <p className="col-note">{d.outcome_note}</p>
              </Panel>

              <Panel
                title="What it checked itself against"
                note="A fatal failure degrades the decision. A checklist nobody acts on reads as assurance."
              >
                <Table
                  dense
                  head={["Check", "Asks", "Result", "Why"]}
                  rows={Object.entries(sc.checks ?? {}).map(([k, v]) => [
                    <b key="k">{words(k)}</b>,
                    <span key="a" className="col-note">{v.asks}</span>,
                    <Badge key="r"
                           tone={v.passed ? "ok" : v.fatal ? "bad" : "warn"}>
                      {v.passed ? "passed"
                        : v.fatal ? "failed (fatal)" : "failed"}
                    </Badge>,
                    <span key="w" className="col-note">{v.why}</span>,
                  ])}
                  empty="No check was recorded."
                />
              </Panel>

              <Panel
                title="What it could not see, and what it would have cost"
                note="The gaps it identified, and every tool call it made."
              >
                <Table
                  dense
                  head={["Gap", "Why it matters"]}
                  rows={(inv.gaps ?? []).map((g, i) => [
                    <b key={`g${i}`}>{words(g.gap)}</b>,
                    <span key={`y${i}`} className="col-note">{g.why}</span>,
                  ])}
                  empty="The cheap pass answered everything it needed."
                />
                <Table
                  dense
                  head={["#", "Tool", "State", "Facts", "ms", "Note"]}
                  rows={(d.tool_calls ?? []).map((t) => [
                    <span key="s" className="muted">{t.seq}</span>,
                    <b key="t">{words(t.tool)}</b>,
                    <Badge key="x"
                           tone={t.state === "OK" ? "ok"
                             : t.state === "COALESCED" ? "muted" : "warn"}>
                      {words(t.state)}
                    </Badge>,
                    <span key="f">{t.facts == null ? "—" : num(t.facts)}</span>,
                    <span key="m" className="muted">
                      {t.ms == null ? "—" : t.ms}
                    </span>,
                    <span key="w" className="col-note">{t.why ?? ""}</span>,
                  ])}
                  empty="No tool was called."
                />
              </Panel>

              {(d.disclaimers ?? []).map((line, i) => (
                <p key={i} className="col-note">{line}</p>
              ))}
            </>
          );
        }}
      </Body>
    </>
  );
}
