// One scan run, and everything the LEARNING layer made of it.
//
// Not `ScanDetail` -- that page already exists and answers a different
// question: what changed for one room between its last two reads of a
// token. This one is about a single `discovery_runs` row and the shadow
// assessment frozen beside it.
//
// The investigation workspace: the contract first, then what the scan could
// see, then what it could not, then what happened afterwards. The axes are
// the reason this page exists — a single verdict would hide that the wallets
// looked strong and the deployer was never resolved, which is the shape most
// scans actually have.
//
// Every axis prints its MISSING list as prominently as its evidence. An
// unknown axis is not a point against the token and it is not silence
// either; it is the reason the coverage figure is what it is.
//
// ONE read: `/learning/scan?run_id=`.

import { Link, useSearchParams } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Copy, Freshly, Metric, Panel, Stat, Table, ago, num, stamp,
  usd,
} from "../lib/ui";
import { words } from "./AutonomousCommon";

const API = "/learning";
//: Where this page is reached FROM, for the "no scan chosen" state.
const PAGES = "/admin/learning";

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const ASSESSMENT_TONE: Record<string, Tone> = {
  FAVORABLE_EVIDENCE: "info",
  CAUTION: "warn",
  AVOID_EVIDENCE: "bad",
  INSUFFICIENT_EVIDENCE: "muted",
  BLOCKED: "muted",
  UNAVAILABLE: "muted",
};

const AXIS_TONE: Record<string, Tone> = {
  FAVORABLE: "info",
  NEUTRAL: "muted",
  ADVERSE: "bad",
  UNKNOWN: "muted",
  NOT_APPLICABLE: "muted",
};

const MATURITY_TONE: Record<string, Tone> = {
  MATURE: "ok",
  NOT_MATURE: "info",
  PARTIAL: "warn",
  UNAVAILABLE: "muted",
  NOT_COMPUTED: "muted",
};

interface Axis {
  axis: string;
  asks: string;
  state: string;
  evidence: string[];
  missing: string[];
  sample: number | null;
  provenance: string;
  figure: number | null;
}

interface Assessment {
  assessment: string;
  headline: string | null;
  axes: Axis[];
  favourable: string[];
  adverse: string[];
  unknown: string[];
  coverage: number | null;
  sample: Record<string, number | null> | null;
  data_state: string;
  reference_ts: number;
  version: number;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  run: Record<string, unknown>;
  wallets: Array<Record<string, unknown>>;
  assessment: Assessment | null;
  assessment_meaning: Record<string, string> | null;
  example: Record<string, unknown> | null;
  features: Record<string, { payload: Record<string, unknown>;
                             data_state: string; sample: number }>;
  outcomes: Array<{ metric: string; horizon: string; value: number | null;
                    maturity: string; why: string | null }>;
  metric_definitions: Record<string, { formula?: string;
                                       denominator?: string }> | null;
  data_state: string;
}

const asPct = (v: number | null | undefined) =>
  v == null ? "—" : `${Math.round(v * 100)}%`;

export default function LearningScanDetail() {
  const [params] = useSearchParams();
  const runId = params.get("run_id") ?? "";
  // Polled `?run_id=` with no value every 60s before this. A read with
  // no subject is not a read of anything.
  const live = useLive<Doc>(`${API}/scan?run_id=${runId}`,
                            { interval: REFRESH.steady, skip: !runId });

  // A SKIPPED READ IS NOT A LOADING ONE. `useLive` with `skip` leaves
  // both data and error null, which `Body` renders as the loading
  // skeleton -- so reaching this page without a run_id showed a
  // spinner that could never resolve, with nothing saying why or where
  // to go. "Unavailable is not PASS" wearing a different hat.
  if (!runId)
    return (
      <>
        <div className="page-head"><h1>Scan</h1></div>
        <p className="empty">
          No scan chosen. This page shows one run, and the URL carries
          which: open a row from{" "}
          <Link to={`${PAGES}/scans`}>Scan Intelligence</Link>.
        </p>
      </>
    );

  return (
    <>
      <div className="page-head">
        <h1>Scan</h1>
        <span className="sub">
          What this scan could see, what it could not, and what happened
          afterwards.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(d) => {
          const run = d.run ?? {};
          const a = d.assessment;
          const token = String(run.token ?? "");
          return (
            <>
              <Panel title="The contract">
                <div className="stats">
                  <Stat
                    label="Token"
                    big
                    value={<span>{String(run.symbol ?? "") || "—"}</span>}
                    hint={String(run.chain ?? "")}
                  />
                  <Stat label="Scanned"
                        value={<span>{ago(Number(run.finished_at) || null)}</span>}
                        hint={stamp(Number(run.finished_at) || null)} />
                  <Stat label="Source"
                        value={<span>{words(String(run.source ?? "unknown"))}</span>} />
                  <Stat label="Took"
                        value={<span>{run.duration_ms
                          ? `${num(Number(run.duration_ms))}ms` : "—"}</span>}
                        hint={`${num(Number(run.provider_calls) || 0)} provider calls`} />
                </div>
                <p className="col-note">
                  <Copy value={token} label={token} />
                </p>
              </Panel>

              {a ? (
                <Panel
                  title="The reading, frozen when the scan finished"
                  note="Made from what was knowable then, and never rewritten since."
                  actions={<Badge tone={ASSESSMENT_TONE[a.assessment]
                                        ?? "muted"}>
                    {words(a.assessment)}
                  </Badge>}
                >
                  <p className="lead-line">{a.headline}</p>
                  <div className="stats">
                    <Stat label="Coverage" big
                          value={<span>{asPct(a.coverage)}</span>}
                          hint="how much of the picture was answerable" />
                    {Object.entries(a.sample ?? {}).map(([k, v]) => (
                      <Stat key={k} label={words(k)}
                            value={<Metric value={v as number}
                                           missing="unavailable" />} />
                    ))}
                  </div>

                  <Table
                    head={["Axis", "Reading", "Evidence", "What it could not see",
                           "Sample"]}
                    rows={(a.axes ?? []).map((ax) => [
                      <span key="a" title={ax.asks}>{words(ax.axis)}</span>,
                      <Badge key="s" tone={AXIS_TONE[ax.state] ?? "muted"}>
                        {words(ax.state)}
                      </Badge>,
                      <span key="e" className="col-note">
                        {ax.evidence.length
                          ? ax.evidence.join("; ")
                          : <span className="muted">—</span>}
                      </span>,
                      <span key="m" className="col-note">
                        {ax.missing.filter(Boolean).length
                          ? ax.missing.filter(Boolean).join("; ")
                          : <span className="muted">—</span>}
                      </span>,
                      <span key="n" className="muted">
                        {ax.sample != null ? num(ax.sample) : "—"}
                      </span>,
                    ])}
                    empty="No axis was recorded."
                  />
                  <p className="col-note">
                    An UNKNOWN axis is not evidence against the token. It is
                    the reason the coverage figure above is what it is.
                  </p>
                  <p className="col-note">
                    {(d.assessment_meaning ?? {})[a.assessment]}
                  </p>
                </Panel>
              ) : (
                <Panel title="The reading">
                  <p className="empty">
                    This scan has not been read yet. The assessment runs on a
                    bounded pass a few minutes behind the scan itself — a
                    scan is never made to wait for it.
                  </p>
                </Panel>
              )}

              <Panel
                title="What happened afterwards"
                note="Measured against readings this bot already stored. A horizon that has not elapsed has no result."
              >
                <Table
                  dense
                  head={["Metric", "Horizon", "Result", "State", "Why"]}
                  rows={(d.outcomes ?? []).map((o) => [
                    <span key="m" title={(d.metric_definitions
                                          ?? {})[o.metric]?.formula}>
                      {o.metric}
                    </span>,
                    <span key="h">{o.horizon}</span>,
                    <span key="v" className={o.value == null ? "muted" : ""}>
                      {o.value != null ? o.value.toFixed(2) : "—"}
                    </span>,
                    <Badge key="s" tone={MATURITY_TONE[o.maturity] ?? "muted"}>
                      {words(o.maturity)}
                    </Badge>,
                    <span key="w" className="col-note">{o.why ?? ""}</span>,
                  ])}
                  empty="No outcome has been scheduled for this scan yet."
                />
              </Panel>

              <Panel
                title="What was known about the token at that moment"
                note="Rebuilt at the scan's own finish time, from rows that existed by then."
              >
                <Table
                  dense
                  head={["Family", "State", "Sample", "Fields with a value"]}
                  rows={Object.entries(d.features ?? {}).map(([fam, f]) => [
                    <b key="f">{words(fam)}</b>,
                    <Badge key="s" tone={f.data_state === "AVAILABLE"
                      ? "ok" : "muted"}>{words(f.data_state)}</Badge>,
                    <span key="n">{num(f.sample ?? 0)}</span>,
                    <span key="k" className="muted">
                      {Object.values(f.payload ?? {})
                        .filter((v) => v != null).length}
                    </span>,
                  ])}
                  empty="This scan has no stored feature snapshot."
                />
              </Panel>

              <Panel
                title="Wallets the scan judged"
                note="The scan's own verdicts, stamped when it reached each one. Nothing here was recomputed."
              >
                <Table
                  dense
                  head={["Wallet", "Rank", "Quality", "Entry", "Bot",
                         "Sample", "Excluded"]}
                  rows={(d.wallets ?? []).slice(0, 60).map((w) => [
                    <span key="w" title={String(w.wallet)}>
                      {String(w.wallet).slice(0, 6)}…
                      {String(w.wallet).slice(-4)}
                    </span>,
                    <span key="r">{String(w.rank ?? "—")}</span>,
                    <span key="q">{w.wallet_quality != null
                      ? Number(w.wallet_quality).toFixed(0) : "—"}</span>,
                    /* THE CONTEMPORANEOUS ENTRY, which is what this
                       scan actually read. `early_entry` is a
                       WALLET-level score needing three priced entries
                       across tokens, and `learning/scan.py` says in a
                       comment on the very query feeding this page that
                       it "is NULL for almost every holder" -- so this
                       column was a wall of dashes while the entry
                       timestamp and market cap sat in the same row. The
                       assessment itself was changed in .212 to prefer
                       the per-holder evidence; the page never followed.
                       The score is still shown when there is one, and
                       labelled as the wallet-level figure it is. */
                    (() => {
                      const e = (w.entry ?? {}) as {
                        entry_ts?: number | null; entry_mcap?: number | null };
                      if (e.entry_ts)
                        return (
                          <span key="e" title={e.entry_mcap != null
                            ? `entered at ${usd(e.entry_mcap)} market cap`
                            : "entry market cap not read"}>
                            {ago(e.entry_ts)}
                          </span>
                        );
                      if (w.early_entry != null)
                        return (
                          <span key="e" className="muted"
                                title="the wallet-level early-entry score, not this token's entry">
                            {Number(w.early_entry).toFixed(0)}
                          </span>
                        );
                      return <span key="e" className="muted">—</span>;
                    })(),
                    <span key="b">{w.bot_score != null
                      ? Number(w.bot_score).toFixed(0) : "—"}</span>,
                    <span key="s" className="muted">
                      {String(w.sample_size ?? "—")}
                    </span>,
                    <span key="x" className="muted">
                      {w.excluded ? String(w.exclusion_code ?? "yes") : "—"}
                    </span>,
                  ])}
                  empty="This scan judged no wallet."
                />
              </Panel>

              <p className="col-note">{d.shadow_note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}
