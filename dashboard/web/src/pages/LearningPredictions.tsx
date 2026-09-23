// What a model said, written before anything was known about whether it was
// right — and what eventually happened.
//
// The point of a log nothing reads is that it cannot be edited into being
// correct. The prediction and the outcome are separate rows with separate
// timestamps; written in one statement they could not be told apart from a
// prediction made after the fact, which is the shape of every accidentally
// perfect backtest.
//
// PENDING is the common state and is not a wrong answer. It means the horizon
// has not closed. UNMEASURABLE means it closed and nothing would quote the
// token, so the prediction can never be graded either way — a fact about
// coverage, and one that correlates with the outcome, which is why those rows
// stay visible instead of being filtered out of the page.
//
// ONE read: `/learning/predictions`.

import { REFRESH, useLive } from "../lib/refresh";
import { useUrlNumber } from "../lib/urlstate";
import Pager from "../components/Pager";
import {
  Badge, Body, Freshly, Panel, Stat, Table, ago, num,
} from "../lib/ui";
import { words, type Counts } from "./AutonomousCommon";

const API = "/learning";
const PAGE = 50;

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

const EVAL_TONE: Record<string, Tone> = {
  MEASURED: "ok",
  PENDING: "info",
  UNMEASURABLE: "muted",
};

const BAND_TONE: Record<string, Tone> = {
  HIGH: "ok",
  ABOVE_EVEN: "info",
  BELOW_EVEN: "muted",
  LOW: "muted",
};

interface Row {
  id: number;
  model_key: string;
  target: string;
  horizon: string | null;
  reference_ts: number;
  prediction: number | null;
  probability: number | null;
  band: string | null;
  split: string | null;
  predicted_at: number;
  outcome_value: number | null;
  outcome_maturity: string | null;
  evaluated_at: number | null;
  evaluation: string;
  chain: string;
  entity_type: string;
  entity_id: string;
  token: string | null;
  wallet: string | null;
}

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  rows: Row[];
  total: number | null;
  limit: number;
  offset: number;
  by_evaluation: Counts | null;
  evaluation_meaning: Record<string, string> | null;
  reads_nothing: string;
  data_state: string;
}

const short = (s: string | null | undefined) =>
  !s ? "—" : s.length > 14 ? `${s.slice(0, 6)}…${s.slice(-4)}` : s;

export default function LearningPredictions() {
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const live = useLive<Doc>(
    `${API}/predictions?limit=${PAGE}&offset=${offset}`,
    { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Shadow Predictions</h1>
        <span className="sub">
          What each model said, logged before the answer existed — and read by
          nothing inside the bot.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => (
          <>
            <div className="gap-note">
              <b>This log has no reader.</b> {d.reads_nothing}
            </div>

            <div className="stats">
              {Object.entries(d.by_evaluation ?? {}).map(([k, n]) => (
                <Stat
                  key={k}
                  label={<Badge tone={EVAL_TONE[k] ?? "muted"}>
                    {words(k)}
                  </Badge>}
                  value={<span>{num(n)}</span>}
                  hint={(d.evaluation_meaning ?? {})[k]}
                />
              ))}
            </div>

            <Panel
              title="The log"
              note="A prediction and the outcome it is judged against are separate rows, stamped separately."
            >
              <Table
                dense
                head={["Model", "Subject", "Horizon", "Said", "Band",
                       "Split", "Happened", "State", "Predicted"]}
                rows={(d.rows ?? []).map((r) => [
                  <span key="m" title={r.model_key}>{r.target}</span>,
                  <span key="s" title={r.entity_id}>
                    {words(r.entity_type)} {short(r.entity_id)}
                  </span>,
                  <span key="h">{r.horizon ?? "—"}</span>,
                  <span key="p">
                    {r.probability != null
                      ? r.probability.toFixed(3)
                      : r.prediction != null
                        ? r.prediction.toFixed(2) : "—"}
                  </span>,
                  r.band
                    ? <Badge key="b" tone={BAND_TONE[r.band] ?? "muted"}>
                        {words(r.band)}
                      </Badge>
                    : <span key="b" className="muted">—</span>,
                  <span key="sp" className="muted">
                    {r.split ? words(r.split) : "—"}
                  </span>,
                  <span key="o" className={r.outcome_value == null
                    ? "muted" : ""}>
                    {r.outcome_value != null
                      ? r.outcome_value.toFixed(2)
                      : r.outcome_maturity
                        ? words(r.outcome_maturity) : "—"}
                  </span>,
                  <Badge key="e" tone={EVAL_TONE[r.evaluation] ?? "muted"}
                         title={(d.evaluation_meaning ?? {})[r.evaluation]}>
                    {words(r.evaluation)}
                  </Badge>,
                  <span key="t" className="muted">{ago(r.predicted_at)}</span>,
                ])}
                empty="No model has made a shadow prediction yet."
              />
              <Pager offset={d.offset} limit={d.limit} total={d.total}
                     onOffset={setOffset} />
            </Panel>

            <p className="col-note">
              A blank result is not a wrong prediction. PENDING means the
              horizon has not closed; UNMEASURABLE means it closed and nothing
              would quote the token, so no grade is possible either way.
            </p>
            <p className="col-note">{d.shadow_note}</p>
          </>
        )}
      </Body>
    </>
  );
}
