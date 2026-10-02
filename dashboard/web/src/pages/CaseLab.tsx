// Cases an operator wants investigated, and what this bot actually holds.
//
// The page is mostly about saying no, honestly, three different ways. A
// contract handed over today usually cannot become a training example, and
// the reason matters:
//
//   TRAINABLE           — a real observation predates the label, and an
//                         outcome has since matured
//   EVALUATION ONLY     — something is on record, but not from a moment that
//                         supports a point-in-time example
//   NOT RECONSTRUCTABLE — this bot has never seen it
//
// The label itself is a CLAIM, with an author and a timestamp. It is never a
// feature, and the count of FAILED_CASE rows on this page is a count of
// opinions rather than of failures. That sentence is printed rather than
// implied, because an operator looking at their own list will read it as
// ground truth unless something says otherwise.
//
// ONE read: `/learning/cases`. The import and the batch run are POSTs that
// refetch it.

import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { REFRESH, useLive, useRefresh } from "../lib/refresh";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words, type Counts } from "./AutonomousCommon";

const API = "/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

// TRAINABLE is the only one that changes what the dataset can do, so it is
// the only one that reads as good news. The other two are ordinary.
const STATE_TONE: Record<string, Tone> = {
  TRAINABLE: "ok",
  EVALUATION_ONLY: "info",
  NOT_RECONSTRUCTABLE: "muted",
  UNEXAMINED: "muted",
};

// Deliberately flat. A FAILED_CASE badge in red would be the page asserting
// the operator's claim, and the whole point is that it does not.
const TYPE_TONE: Record<string, Tone> = {
  SUCCESS_CASE: "info",
  FAILED_CASE: "muted",
  COORDINATION_SUSPECTED: "muted",
  LIQUIDITY_FAILURE: "muted",
  DEPLOYER_REPEAT_CASE: "muted",
  UNKNOWN_CASE: "muted",
};

interface CaseRow {
  id: number;
  chain: string;
  token: string;
  case_type: string;
  annotation: string | null;
  annotated_by: string | null;
  annotated_at: number | null;
  status: string;
  reconstructable: string | null;
  why: string | null;
  scans: number | null;
  observations: number | null;
  first_observed: number | null;
  last_observed: number | null;
  examples: number | null;
  trainable: number | null;
  outcome_coverage: number | null;
  assessment: string | null;
  evidence: Record<string, unknown> | null;
  updated_at: number;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  rows: CaseRow[];
  total: number | null;
  by_state: Counts | null;
  by_type: Counts | null;
  case_types: Record<string, string> | null;
  states: Record<string, string> | null;
  annotation_is_not_truth: string;
  import_format: string;
  data_state: string;
}

const short = (s: string | null | undefined) =>
  !s ? "—" : s.length > 14 ? `${s.slice(0, 6)}…${s.slice(-4)}` : s;

export default function CaseLab() {
  const live = useLive<Doc>(`${API}/cases?limit=100`,
                            { interval: REFRESH.steady });
  // The shared clock, not a private one: a page that refetched on its own
  // after a POST would be a second reader of the same path.
  const { refreshNow } = useRefresh();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const [result, setResult] = useState<string | null>(null);

  async function send(path: string, body: unknown, label: string) {
    setBusy(label);
    setResult(null);
    try {
      const got = await api.post<Record<string, unknown>>(path, body);
      // Whatever the backend says, verbatim. A frontend that summarised
      // this would be inventing a second answer.
      setResult(
        label === "import"
          ? `${got.imported ?? 0} imported, ${got.updated ?? 0} updated, `
            + `${((got.rejected as unknown[]) ?? []).length} could not be read`
          : `${got.examined ?? 0} examined, ${got.remaining ?? 0} left`);
      if (label === "import") setText("");
      refreshNow();
    } catch (e) {
      setResult(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }

  return (
    <>
      <div className="page-head">
        <h1>Case Lab</h1>
        <span className="sub">
          Contracts you want investigated, and what this bot already holds on
          each one.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>A case type is a claim, not a finding.</b>{" "}
              {d.annotation_is_not_truth}
            </div>

            <Panel
              title="Add cases"
              note="chain,CA[,CASE_TYPE[,NOTE]] — one per line. Importing the same list twice updates the claims rather than duplicating the cases."
            >
              <textarea
                className="case-input"
                rows={6}
                spellCheck={false}
                placeholder={"solana,So11111…,FAILED_CASE,pool drained overnight\n"
                  + "solana,9WzDXw…,SUCCESS_CASE,ran a long way\n"
                  + "ethereum,0xabc…,COORDINATION_SUSPECTED,holders look linked"}
                value={text}
                onChange={(e) => setText(e.target.value)}
                style={{ width: "100%", fontFamily: "var(--mono, monospace)",
                         fontSize: 13 }}
              />
              <div className="row-actions" style={{ marginTop: 8 }}>
                <button
                  className="btn"
                  disabled={!text.trim() || !!busy}
                  onClick={() => send(`${API}/cases/import`,
                                      { text, author: "operator" }, "import")}
                >
                  {busy === "import" ? "Importing…" : "Import"}
                </button>
                <button
                  className="btn"
                  disabled={!!busy}
                  onClick={() => send(`${API}/cases/run`, {}, "run")}
                >
                  {busy === "run" ? "Examining…" : "Run the lab"}
                </button>
                {result && <span className="muted"
                                 style={{ marginLeft: 10 }}>{result}</span>}
              </div>
              <p className="col-note">
                Running the lab reads only rows this bot already wrote. It
                calls no provider, so examining fifty cases costs nothing —
                and it is bounded, so a long list is worked through over
                several runs rather than in one.
              </p>
              <Table
                dense
                head={["Case type", "What it means"]}
                rows={Object.entries(d.case_types ?? {}).map(([k, v]) => [
                  <Badge key="k" tone={TYPE_TONE[k] ?? "muted"}>
                    {words(k)}
                  </Badge>,
                  <span key="v" className="col-note">{v}</span>,
                ])}
                empty="No case vocabulary was published."
              />
            </Panel>

            <Panel
              title="What the store can do with them"
              note="Most cases cannot become training data, and the reason is the useful part."
            >
              <div className="stats">
                <Stat label="Cases" big
                      value={<span>{num(d.total ?? 0)}</span>} />
                {["TRAINABLE", "EVALUATION_ONLY", "NOT_RECONSTRUCTABLE",
                  "UNEXAMINED"].map((k) => (
                  <Stat key={k}
                        label={<Badge tone={STATE_TONE[k] ?? "muted"}>
                          {words(k)}
                        </Badge>}
                        value={<span>{num((d.by_state ?? {})[k] ?? 0)}</span>}
                        hint={(d.states ?? {})[k]} />
                ))}
              </div>
              <div className="stats">
                {Object.entries(d.by_type ?? {}).map(([k, n]) => (
                  <Stat key={k} label={words(k)}
                        value={<span>{num(n)}</span>}
                        hint="claims of this kind, not events of this kind" />
                ))}
              </div>
            </Panel>

            <Panel title="The library">
              <Table
                dense
                head={["Token", "Claim", "By", "Can it train?", "Scans",
                       "Observations", "Examples", "First seen", ""]}
                rows={(d.rows ?? []).map((r) => [
                  <span key="t" title={r.token}>
                    {r.chain} · {short(r.token)}
                  </span>,
                  <Badge key="c" tone={TYPE_TONE[r.case_type] ?? "muted"}
                         title={r.annotation ?? undefined}>
                    {words(r.case_type)}
                  </Badge>,
                  <span key="b" className="muted">
                    {r.annotated_by ?? "—"}
                  </span>,
                  <Badge key="s"
                         tone={STATE_TONE[r.reconstructable ?? ""] ?? "muted"}
                         title={r.why ?? undefined}>
                    {words(r.reconstructable ?? "UNEXAMINED")}
                  </Badge>,
                  <span key="n">{r.scans != null ? num(r.scans) : "—"}</span>,
                  <span key="o">{r.observations != null
                    ? num(r.observations) : "—"}</span>,
                  <span key="e">
                    {r.examples != null ? num(r.examples) : "—"}
                    {r.trainable ? ` (${num(r.trainable)} usable)` : ""}
                  </span>,
                  <span key="f" className="muted">
                    {r.first_observed ? ago(r.first_observed) : "never"}
                  </span>,
                  /* A LINK TO THE TOKEN, which is what a case is ABOUT.
                     This pointed back at the cases list with a
                     case id in the query -- this same page, and a
                     parameter nothing in the app reads -- so
                     "Open" reloaded the list you were already looking
                     at. There is no per-case view to send anybody to;
                     the token's page is where the evidence behind a case
                     actually is. §33: an important table is not a dead
                     end. */
                  <Link key="op"
                        to={`/admin/tokens/${r.chain}/${r.token}`}
                        title="The token this case is about">
                    Open
                  </Link>,
                ])}
                empty="No case has been imported yet. Paste a list above."
              />
            </Panel>

            {(d.rows ?? []).some((r) => r.why) && (
              <Panel title="Why each case sits where it does">
                <Table
                  dense
                  head={["Token", "Verdict", "Reason"]}
                  rows={(d.rows ?? []).filter((r) => r.why).slice(0, 30)
                    .map((r) => [
                      <span key="t" title={r.token}>{short(r.token)}</span>,
                      <Badge key="v"
                             tone={STATE_TONE[r.reconstructable ?? ""]
                                   ?? "muted"}>
                        {words(r.reconstructable ?? "")}
                      </Badge>,
                      <span key="w" className="col-note">{r.why}</span>,
                    ])}
                />
              </Panel>
            )}

            <p className="col-note">{d.shadow_note}</p>
          </>
        )}
      </Body>
    </>
  );
}
