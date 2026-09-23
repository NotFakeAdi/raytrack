// Which behavioural traits this store has granted, and to how many entities.
//
// A trait here is a DESCRIPTION of what an entity has already done, taken from
// the tails of this store's own distribution. It is not a forecast, not a
// grade and not a comparison with the market -- the cut that grants it moves
// as the store fills, so a trait can be granted or withdrawn without the
// entity doing anything new. The page says that in the doc's own words
// (`note`, `shadow_note`) rather than leaving a reader to assume the usual
// thing, which is that a label means "better than everyone else".
//
// Multi-label by construction. The store's primary key includes the archetype,
// so an entity carries EVERY trait it qualifies for and most carry none; a
// page that rendered one label per entity would be inventing a choice between
// "enters early" and "takes profit", which are not alternatives.
//
// The whole vocabulary is listed, not just the rows that came back. A trait
// with no entities is a trait NOBODY EARNED, and that is a different fact
// from a trait that does not exist -- the difference is invisible if the page
// only draws what the GROUP BY returned. Every figure carries the sample
// behind it for the same reason: six observations and six hundred must not
// render alike.
//
// No rate and no lift appear on this page, so there is no baseline to caption:
// a trait is a membership claim about one entity's own record, not a measured
// association between a pattern and an outcome. What IS said out loud is the
// population the cut came from.

import { Link } from "react-router-dom";
import ClearFilters from "../components/ClearFilters";
import { Segmented } from "../components/Segmented";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import {
  Badge, Body, Chain, Freshly, Metric, Panel, Sample, Stat, Table, TokenLink,
  WalletLink, ago, num, short, stamp,
} from "../lib/ui";
import { Rows, words, type Page } from "./AutonomousCommon";

/** This layer's API base, under the one `lib/api.ts` already prefixes. */
const API = "/patterns";
/** Its pages, for the doors out of an empty table. */
const PAGES = "/admin/patterns";

const FILTER_KEYS = ["entity_type"] as const;
const FILTER_LABELS = { entity_type: "entity" };

/** Mirror of `contract.ENTITIES`, used only until the server sends its own. */
const ENTITY_TYPES = ["wallet", "token", "deployer", "cluster"];

/** One entity that carries the trait. `score` is the measured value that
 *  earned it -- a ratio, a count, a size or a span of seconds depending on the
 *  trait -- and is NOT a score out of anything. */
interface Example {
  chain: string;
  entity_id: string;
  score: number | null;
  sample: number | null;
}

interface ArchetypeRow {
  entity_type: string;
  archetype: string;
  /** How many entities carry it. */
  size: number;
  avg_sample: number | null;
  last_seen: number | null;
  examples: Example[];
}

interface Doc extends Page<ArchetypeRow> {
  enabled: boolean;
  why_off: string | null;
  note: string;
  /** The disclaimer that travels on every document in this layer. */
  shadow_note: string;
  entity_types: string[];
  /** Which traits EXIST per entity type, whether or not any entity has one. */
  vocabulary: Record<string, string[]>;
  /** The floor an entity's own record must reach before any trait is granted. */
  min_sample: number;
}

const MEASURE_WHY =
  "The measured value that earned this trait, in that trait's own units — a "
  + "ratio, a count, a size or a span of seconds. It is not a score out of 100 "
  + "and two traits' measures cannot be compared with each other.";

/** A measure with no unit the page can name: enough digits to be read, never
 *  rounded to an integer that would turn 0.52 into 1. */
const figure = (v: number): string => num(v, Math.abs(v) < 10 ? 2 : 0);

export default function PatternArchetypes() {
  const [entity, setEntity] = useUrlState<string>("entity_type", "");

  // ONE reader on this page. A second panel with its own `useLive` is a second
  // clock (`.claude/rules/dashboard.md`), and the whole vocabulary already
  // arrives on this document.
  const live = useLive<Doc>(
    `${API}/archetypes${entity ? `?entity_type=${encodeURIComponent(entity)}` : ""}`,
    { interval: REFRESH.slow },
  );

  /** The entity types this view covers: the filtered one, else every one the
   *  server names. A type with no vocabulary still appears, saying so. */
  const scope = (doc: Doc): string[] =>
    entity ? [entity]
      : (doc.entity_types?.length ? doc.entity_types : ENTITY_TYPES);

  /** Every trait that EXISTS for a type, carried or not, plus any the store
   *  granted that the vocabulary does not list -- a word the contract has
   *  moved on from must still render, never vanish. */
  const traits = (doc: Doc, kind: string) => {
    const vocab = doc.vocabulary?.[kind] ?? [];
    const carried = doc.rows.filter((r) => r.entity_type === kind);
    const extra = carried
      .map((r) => r.archetype)
      .filter((a) => !vocab.includes(a));
    return {
      vocab,
      carried,
      list: [...vocab, ...extra].map((trait) => ({
        trait,
        row: carried.find((r) => r.archetype === trait) ?? null,
        known: vocab.includes(trait),
      })),
    };
  };

  /** An example entity, linked to the page that already owns it. A cluster id
   *  has no page anywhere, so it is shown as what it is rather than linked
   *  somewhere wrong. */
  const link = (kind: string, ex: Example) => {
    if (kind === "token")
      return <TokenLink chain={ex.chain} token={ex.entity_id} />;
    if (kind === "wallet" || kind === "deployer")
      return (
        <WalletLink chain={ex.chain} address={ex.entity_id} from="patterns" />
      );
    return (
      <span className="mono small" title={`${words(kind)} ${ex.entity_id}`}>
        {short(ex.entity_id, 6, 4)}
      </span>
    );
  };

  const panels = (doc: Doc) =>
    scope(doc).map((kind) => {
      const { vocab, carried, list } = traits(doc, kind);
      return (
        <Panel
          key={kind}
          title={`${words(kind)} traits`}
          note={`Every trait defined for a ${words(kind)}, carried or not.`}
        >
          {!list.length ? (
            <p className="empty">
              No trait is defined for {words(kind)} entities, so nothing of
              this type can carry one. That is a gap in the vocabulary, not an
              empty result — {vocab.length === 0
                ? "this entity type has no archetypes in the contract at all."
                : "nothing has been granted yet."}
            </p>
          ) : (
            <Table
              dense
              head={[
                "Trait", "Entities", "Average sample", "Last granted",
                "Up to three that carry it",
              ]}
              rows={list.map(({ trait, row, known }) => [
                <span key="t">
                  <b>{words(trait)}</b>
                  {known ? null : (
                    <>
                      {" "}
                      <Badge
                        tone="muted"
                        title="The store granted this trait but the contract's vocabulary does not list it. Shown as sent rather than hidden."
                      >
                        not in the vocabulary
                      </Badge>
                    </>
                  )}
                </span>,
                row ? (
                  <Metric key="n" value={row.size} />
                ) : (
                  // A justified zero, and only because the store answered:
                  // `Rows` above has already turned an unread list into words.
                  <span
                    key="n"
                    className="muted"
                    title="The store answered and no entity qualifies for this trait. It exists; nobody has earned it."
                  >
                    0 · nobody has earned it
                  </span>
                ),
                row ? (
                  row.avg_sample == null ? (
                    <Metric key="s" value={null} missing="not_measured" />
                  ) : (
                    <Sample
                      key="s"
                      n={row.avg_sample}
                      meaningful={row.avg_sample >= doc.min_sample}
                    />
                  )
                ) : (
                  <span key="s" className="muted" title="No entity carries it, so there is no record behind it to average.">
                    —
                  </span>
                ),
                row?.last_seen ? (
                  <span key="l" title={stamp(row.last_seen)}>
                    {ago(row.last_seen)} ago
                  </span>
                ) : (
                  <span key="l" className="muted">never granted</span>
                ),
                <span key="e" className="small">
                  {row?.examples?.length ? (
                    row.examples.map((ex) => (
                      // One example per line: three entities, each with its
                      // own measure and its own sample, do not read as one run
                      // of text.
                      <span key={`${ex.chain}:${ex.entity_id}`}
                            style={{ display: "block" }}>
                        {link(kind, ex)} <Chain chain={ex.chain} />{" "}
                        <em className="muted" title={MEASURE_WHY}>
                          measure{" "}
                          <Metric
                            value={ex.score}
                            format={figure}
                            missing="not_measured"
                          />
                        </em>{" "}
                        <em className="muted">
                          on{" "}
                          {ex.sample == null ? (
                            <Metric value={null} missing="not_measured" />
                          ) : (
                            <Sample
                              n={ex.sample}
                              meaningful={ex.sample >= doc.min_sample}
                            />
                          )}{" "}
                          observations
                        </em>
                      </span>
                    ))
                  ) : (
                    <span className="muted">—</span>
                  )}
                </span>,
              ])}
            />
          )}
          {carried.length > 0 && carried.length < vocab.length ? (
            <p className="col-note">
              {carried.length} of {vocab.length} defined {words(kind)} traits
              have been earned by anything. The rest are listed above with a
              zero that the store answered for.
            </p>
          ) : null}
        </Panel>
      );
    });

  return (
    <>
      <div className="page-head">
        <h1>Behavioural Archetypes</h1>
        <span className="sub">
          Traits an entity earned from its own record — every trait it
          qualifies for, never one label per entity.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Body live={live} rows={8}>
        {(doc) => {
          const vocabRead = !!doc.vocabulary
            && Object.keys(doc.vocabulary).length > 0;
          const defined = vocabRead
            ? scope(doc).reduce(
              (n, k) => n + (doc.vocabulary[k]?.length ?? 0), 0)
            : null;
          // Only traits the vocabulary lists can be "unearned"; one it does
          // not list is a different problem and is flagged on its own row.
          const earned = doc.rows.filter((r) =>
            (doc.vocabulary?.[r.entity_type] ?? []).includes(r.archetype)).length;
          const unearned = defined == null || doc.total === null
            ? null
            : Math.max(0, defined - earned);

          return (
            <>
              {doc.enabled === false && (
                <div className="gap-note">
                  <b>The pattern layer is switched off.</b>{" "}
                  {doc.why_off
                    ?? "Nothing new is being mined or granted right now."}{" "}
                  Everything below is what was granted before it stopped —
                  real, and not moving.
                </div>
              )}

              {doc.data_state === "UNAVAILABLE" && (
                <div className="gap-note">
                  <b>This could not be read.</b>{" "}
                  {doc.why ?? "The durable store did not answer."} Nothing here
                  is a statement about which traits anything carries.
                </div>
              )}

              <div className="filters">
                <Segmented
                  label="Entity"
                  value={entity}
                  onChange={setEntity}
                  options={[
                    ["", "ALL"],
                    ...(doc.entity_types?.length
                      ? doc.entity_types : ENTITY_TYPES)
                      .map((t) => [t, t.toUpperCase()] as [string, string]),
                  ]}
                />
                <span className="spacer" />
                <ClearFilters keys={FILTER_KEYS} labels={FILTER_LABELS} />
              </div>

              <div className="stats">
                <Stat
                  label="Traits carried"
                  big
                  value={<Metric value={doc.total} />}
                  hint="trait and entity type pairs at least one entity has earned"
                />
                <Stat
                  label="Nobody earned"
                  big
                  value={<Metric value={unearned} />}
                  hint="defined in the vocabulary, granted to no entity"
                />
                <Stat
                  label="Traits defined"
                  value={<Metric value={defined} />}
                  hint="what exists to be earned, for the entity types shown"
                />
                <Stat
                  label="Evidence floor"
                  value={<Metric value={doc.min_sample} />}
                  hint="observations of an entity's own record before any trait is granted"
                />
              </div>

              <Panel
                title="How a trait is granted"
                note="Read this before reading anything below as a judgement."
              >
                <p>{doc.note}</p>
                <ul>
                  <li>
                    <b>The population is this store, not the market.</b> The cut
                    is the tail of the distribution of what this bot has
                    recorded, so it moves as the store fills. A trait can be
                    granted or withdrawn without the entity doing anything new,
                    and an entity here is not being compared with anything
                    outside this database.
                  </li>
                  <li>
                    <b>Multi-label.</b> An entity carries every trait it
                    qualifies for — "enters early" and "takes profit" are not
                    alternatives — and most entities carry none at all.
                  </li>
                  <li>
                    <b>Nothing is granted on a thin record.</b> An entity needs
                    at least <Metric value={doc.min_sample} /> observations of
                    its own history first, which is why the sample behind every
                    figure is printed beside it rather than kept a page away.
                  </li>
                  <li>
                    <b>A measure is not a score.</b> Each example shows the
                    value that earned the trait in that trait's own units. Two
                    traits' measures cannot be compared with each other.
                  </li>
                </ul>
                <p className="col-note">{doc.shadow_note}</p>
              </Panel>

              <Rows
                doc={doc}
                empty={
                  <>
                    <div className="empty-explained">
                      <span className="empty-title">
                        No entity carries any trait yet.
                      </span>
                      <p>
                        <b>This is not evidence that nothing is unusual.</b>{" "}
                        Traits are granted from the tails of a distribution
                        this store has to have enough of before there are
                        tails to take.
                      </p>
                      <p className="muted">
                        {doc.why
                          ?? "Nothing has been recorded here yet."}{" "}
                        Every trait that exists is still listed below, each with
                        the zero the store answered for.
                      </p>
                      <div className="page-actions">
                        <Link className="button-link primary" to={PAGES}>
                          Patterns overview
                        </Link>
                      </div>
                    </div>
                    {panels(doc)}
                  </>
                }
              >
                {() => <>{panels(doc)}</>}
              </Rows>

              <p className="col-note">
                A trait describes what an entity has already done. It is not a
                prediction, not a recommendation and not a ranking — and a
                trait nobody carries is a trait nobody earned, never a trait
                that does not exist. See the{" "}
                <Link to={PAGES}>patterns overview</Link> for what this layer
                is allowed to contribute to a decision.
              </p>
            </>
          );
        }}
      </Body>
    </>
  );
}
