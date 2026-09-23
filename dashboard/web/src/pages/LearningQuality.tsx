// Whether an example can say what was knowable at its own moment — and
// whether the split that measures models actually holds.
//
// These two are one page because they are one question to a reader deciding
// whether to believe a number. A dataset can be perfectly split and still
// leak, if a feature saw the future; and it can be perfectly point-in-time
// and still flatter a model, if the same wallet is on both sides of the wall.
//
// The table of refused sources is the part worth reading twice. It is not
// documentation — it is the actual registry the query builder consults, so
// what appears there is what the code will refuse, rather than what a comment
// claims it refuses.
//
// ONE read: `/learning/validation`.

import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Freshly, Metric, Panel, Stat, Table, num,
} from "../lib/ui";
import { DataFlag, words, type Counts } from "./AutonomousCommon";

const API = "/learning";

interface Readable {
  table: string;
  chain_col: string | null;
  knowledge_col: string | null;
  mutable: boolean;
  nullable_knowledge: boolean;
  note: string | null;
}

interface Refused { table: string; why: string }

interface Doc {
  ok: boolean;
  note: string;
  shadow_note: string;
  worlds: Record<string, string> | null;
  clocks: Record<string, string> | null;
  by_world: Array<{
    as_of_world: string; n: number; no_observed: number;
    no_chain: number; learned_later: number;
  }>;
  by_event_type: Array<{ event_type: string | null; n: number }>;
  median_lag_s: number | null;
  lag_sample: number;
  knowledge_coverage: {
    trades: number | null; with_observation_time: number | null;
    invisible_in_knowledge_world: number | null; why: string;
  } | null;
  counts: Counts | null;
  entities_on_both_sides: number | null;
  entity_isolated: boolean | null;
  by_split: Array<{
    split: string; first: number; last: number; entities: number;
  }>;
  methods: Record<string, string> | null;
  purged: number;
  purged_why: string;
  leakage_guard: {
    readable: Readable[]; refused: Refused[]; how: string;
  } | null;
  refused_tables: string[];
  data_state: string;
}

function dur(s: number | null | undefined): string {
  if (s == null) return "—";
  const n = Math.abs(s);
  if (n < 90) return `${Math.round(n)}s`;
  if (n < 5400) return `${Math.round(n / 60)}m`;
  if (n < 172800) return `${Math.round(n / 3600)}h`;
  return `${Math.round(n / 86400)}d`;
}

function when(ts: number | null | undefined): string {
  if (!ts) return "—";
  try {
    return new Date(ts * 1000).toISOString().slice(0, 10);
  } catch {
    return "—";
  }
}

export default function LearningQuality() {
  const live = useLive<Doc>(`${API}/validation`, { interval: REFRESH.steady });

  return (
    <>
      <div className="page-head">
        <h1>Point-in-Time Quality</h1>
        <span className="sub">
          Whether each example can say what was knowable at its own moment,
          and whether the wall between training and holdout holds.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      <Body live={live} rows={10}>
        {(d) => {
          const bleed = d.entities_on_both_sides;
          const know = d.knowledge_coverage;
          const total = Object.values(d.counts ?? {})
            .reduce((a, b) => a + b, 0);

          return (
            <>
              {d.data_state !== "AVAILABLE" && (
                <div className="gap-note">
                  <b>This document is not a fresh computation.</b> The layer
                  reported <DataFlag state={d.data_state} /> for it.
                </div>
              )}

              <Panel
                title="The two worlds, and why they are not the same"
                note="What existed on chain at a moment, and what this bot had actually stored by then, are different questions."
              >
                <div className="stats">
                  <Stat
                    label="Typical delay"
                    big
                    value={<span>{dur(d.median_lag_s)}</span>}
                    hint={`between the chain and the bot, over ${num(d.lag_sample)} examples`}
                  />
                  {(d.by_world ?? []).map((w) => (
                    <Stat
                      key={w.as_of_world}
                      label={words(w.as_of_world)}
                      value={<span>{num(w.n)}</span>}
                      hint={`${num(w.learned_later)} learned after the chain produced them`}
                    />
                  ))}
                </div>
                <Table
                  dense
                  head={["World", "What it bounds on"]}
                  rows={Object.entries(d.worlds ?? {}).map(([k, v]) => [
                    <Badge key="k" tone={k === "KNOWLEDGE" ? "ok" : "info"}>
                      {words(k)}
                    </Badge>,
                    <span key="v" className="col-note">{v}</span>,
                  ])}
                  empty="No world vocabulary was published."
                />
                <p className="col-note">
                  They are never pooled. A model meant to run live has to be
                  trained on the second one.
                </p>
              </Panel>

              {know && (
                <Panel
                  title="How much of the record a live model could have read"
                >
                  <div className="stats">
                    <Stat label="Trades on record"
                          value={<Metric value={know.trades}
                                         missing="unavailable" />} />
                    <Stat label="Carry an observation time"
                          value={<Metric value={know.with_observation_time}
                                         missing="unavailable" />} />
                    <Stat
                      label="Invisible to a point-in-time feature"
                      tone={(know.invisible_in_knowledge_world ?? 0) > 0
                        ? "warn" : undefined}
                      value={<Metric
                        value={know.invisible_in_knowledge_world}
                        missing="unavailable" />}
                      hint="excluded, never dated from chain time"
                    />
                  </div>
                  <p className="col-note">{know.why}</p>
                </Panel>
              )}

              <Panel
                title="The wall"
                note="A holdout that shares an entity with the training half is a restatement of the training half."
              >
                <div className="stats">
                  <Stat
                    label="Entities on both sides"
                    big
                    tone={bleed === 0 ? "ok" : "bad"}
                    value={<Metric value={bleed} missing="unavailable" />}
                    hint="anything above zero makes the holdout meaningless"
                  />
                  {["TRAIN", "VALIDATION", "HOLDOUT", "PURGED"].map((k) => (
                    <Stat
                      key={k}
                      label={words(k)}
                      value={<span>{num((d.counts ?? {})[k] ?? 0)}</span>}
                      hint={total ? `${(((d.counts ?? {})[k] ?? 0) / total * 100)
                        .toFixed(1)}% of assigned` : undefined}
                    />
                  ))}
                </div>

                {bleed === 0 && (
                  <p className="lead-line">
                    <b>No entity appears in both halves.</b> Every observation
                    of a wallet or a token is on one side of the wall, so a
                    number measured on the holdout is evidence about entities
                    the model was never fitted to — rather than more of the
                    same entity wearing a later date.
                  </p>
                )}

                {d.purged > 0 && (
                  <p className="lead-line">
                    <b>{num(d.purged)} examples were dropped from every
                    bucket.</b> {d.purged_why}
                  </p>
                )}

                <Table
                  dense
                  head={["Split", "From", "To", "Distinct entities"]}
                  rows={(d.by_split ?? []).map((s) => [
                    <Badge key="s"
                           tone={s.split === "HOLDOUT" ? "info"
                             : s.split === "PURGED" ? "muted" : "ok"}>
                      {words(s.split)}
                    </Badge>,
                    <span key="f">{when(s.first)}</span>,
                    <span key="l">{when(s.last)}</span>,
                    <span key="e">{num(s.entities)}</span>,
                  ])}
                  empty="Nothing has been split yet."
                />

                <Table
                  dense
                  head={["Method", "What it measures"]}
                  rows={Object.entries(d.methods ?? {}).map(([k, v]) => [
                    <b key="k">{words(k)}</b>,
                    <span key="v" className="col-note">{v}</span>,
                  ])}
                  empty="No split methods were published."
                />
              </Panel>

              <Panel
                title="What a feature is allowed to read"
                note="Not documentation — this is the registry the query builder actually consults."
              >
                <Table
                  dense
                  head={["Table", "Chain time", "Observation time", "Caveat"]}
                  rows={(d.leakage_guard?.readable ?? []).map((r) => [
                    <b key="t">{r.table}</b>,
                    <span key="c" className={r.chain_col ? "" : "muted"}>
                      {r.chain_col ?? "—"}
                    </span>,
                    <span key="k" className={r.knowledge_col ? "" : "muted"}>
                      {r.knowledge_col ?? "none stored"}
                    </span>,
                    <span key="n" className="col-note">
                      {r.mutable ? "rewritten in place, so never better than partial. " : ""}
                      {r.nullable_knowledge ? "rows with no stamp are excluded. " : ""}
                      {r.note ?? ""}
                    </span>,
                  ])}
                  empty="No sources are registered."
                />

                <Table
                  dense
                  head={["Refused", "Why"]}
                  rows={(d.leakage_guard?.refused ?? []).map((r) => [
                    <Badge key="t" tone="bad">{r.table}</Badge>,
                    <span key="w" className="col-note">{r.why}</span>,
                  ])}
                  empty="Nothing is refused, which would itself be suspicious."
                />
                <p className="col-note">{d.leakage_guard?.how}</p>
              </Panel>

              <Panel title="Examples by event type">
                <Table
                  dense
                  head={["Event", "Examples"]}
                  rows={(d.by_event_type ?? []).map((r) => [
                    <span key="k">{words(r.event_type ?? "unknown")}</span>,
                    <span key="n">{num(r.n)}</span>,
                  ])}
                  empty="Nothing has been observed."
                />
              </Panel>

              <p className="col-note">{d.note}</p>
              <p className="col-note">{d.shadow_note}</p>
            </>
          );
        }}
      </Body>
    </>
  );
}
