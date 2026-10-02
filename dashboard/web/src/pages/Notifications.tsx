// Notifications: where each kind of signal is delivered.
//
// §6-§8 and §36. One screen instead of `/settings`, `/deployintel`, four
// hidden environment variables and a guess. The question it exists to
// answer is the one that had no answer at all before: *where do whale
// buys go, and why did that one not arrive?*
//
// Three ideas, kept apart on the screen because they are kept apart in the
// code:
//
//   DESTINATION  a room the bot is already in. Discovered, never typed —
//                there is no field here for a chat id, and the server
//                refuses one anyway. §7.
//   ROUTE        a family of signals, a destination, and a mode.
//   LEDGER       what actually happened, with the reason.
//
// The Advanced view (per-category overrides, priority floors, cooldowns)
// is behind a disclosure. §36: no raw internal vocabulary in the main
// view, and an operator who wants eleven dropdowns can open them.

import { useState } from "react";
import { REFRESH, useLive } from "../lib/refresh";
import { api, ApiError } from "../lib/api";
import {
  Action, Badge, Body, Panel, Stat, Table, ago,
} from "../lib/ui";
import { API, State, words } from "./OpsCommon";

interface Route {
  id: number; destination_id: number; family: string;
  category: string | null; mode: string; min_priority: string | null;
  cooldown_s: number | null; updated_at: number; updated_by: string | null;
}

interface Destination {
  id: number; kind: string; address: string; name: string | null;
  provenance: string; authorized: number; paused: number;
  health: string | null; state: string; last_delivery_at: number | null;
  last_error: string | null; consecutive_failures: number;
  routes: Route[];
}

interface Category {
  key: string; priority: string; producer: string | null;
  why: string | null; state: string;
}
interface Family {
  key: string; label: string; default_off: boolean; categories: Category[];
}
interface Preset {
  key: string; label: string; why: string;
  families: Record<string, string>;
}

interface Doc {
  configured: {
    configured: boolean; destinations: number; rules: number;
    live_rules: number; families_routed: string[];
    families_unrouted: string[]; why: string;
  };
  destinations: Destination[];
  discovered: { kind: string; address: string; name: string | null;
                provenance: string }[];
  health: { state: string; routed: number; facts: number; sent: number;
            failed: number; coalesced: number; deferred: number;
            suppressed: number; messages_per_fact: number | null;
            delivering: boolean; why: string | null };
  producers: Record<string, { state: string; producer: string | null;
                              why: string }>;
  producer_health: { live: number; declared: number; total: number;
                     emitted: number; errors: number;
                     by_category: Record<string, number> };
  vocabulary: {
    families: Family[];
    modes: { key: string; means: string }[];
    priorities: { key: string; means: string }[];
    presets: Preset[];
    destination_kinds: string[];
  };
}

interface Delivery {
  id: number; dedup_key: string; category: string; family: string;
  priority: string; chain: string | null; subject: string | null;
  destination_id: number | null; mode: string | null; state: string;
  why: string | null; created_at: number; sent_at: number | null;
  name: string | null; address: string | null;
}

const KIND_LABEL: Record<string, string> = {
  TELEGRAM_GROUP: "Telegram group",
  TELEGRAM_DM: "Telegram DM",
  DISCORD_CHANNEL: "Discord channel",
};

/** One family row for one destination: the whole primary control. */
function FamilyRow({ dest, family, route, modes, onDone }: {
  dest: Destination; family: Family; route: Route | undefined;
  modes: { key: string; means: string }[]; onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const mode = route?.mode ?? "";

  const set = async (next: string) => {
    setBusy(true);
    setErr(null);
    try {
      await api.post(`${API}/notifications/routes`, {
        destination_id: dest.id, family: family.key, mode: next,
      });
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const live = family.categories.filter((c) => c.state === "LIVE").length;
  const dead = live === 0;
  return (
    <div className="ops-row">
      <b>
        {family.label}
        {family.default_off && (
          <Badge tone="muted" title="a preset never switches this on">
            off unless asked
          </Badge>
        )}
        {dead && (
          <Badge tone="warn"
                 title="nothing in the system can emit any category in this family yet, so a rule here cannot fire">
            no producer yet
          </Badge>
        )}
      </b>
      <span className="muted">
        {live} of {family.categories.length} categories have a producer today
      </span>
      <span className="spacer" />
      {err && <span className="bad" title={err}>{err.slice(0, 40)}</span>}
      <select value={mode} disabled={busy}
              onChange={(e) => set(e.target.value)}
              aria-label={`${family.label} delivery to ${dest.name ?? dest.address}`}>
        <option value="">not configured</option>
        {modes.map((m) => (
          <option key={m.key} value={m.key} title={m.means}>
            {words(m.key)}
          </option>
        ))}
      </select>
    </div>
  );
}

function DestinationCard({ d, vocab, onDone }: {
  d: Destination; vocab: Doc["vocabulary"]; onDone: () => void;
}) {
  const [advanced, setAdvanced] = useState(false);
  const byFamily = new Map(d.routes.filter((r) => !r.category)
                                   .map((r) => [r.family, r]));
  return (
    <section className="panel">
      <header>
        <h2>{d.name || d.address}</h2>
        <State value={d.state} title={d.last_error ?? undefined} />
        <span className="note">
          {KIND_LABEL[d.kind] ?? d.kind} · discovered from{" "}
          {words(d.provenance)}
          {d.last_delivery_at
            ? ` · last delivery ${ago(d.last_delivery_at)}`
            : " · nothing delivered yet"}
        </span>
        <span className="panel-actions">
          <Action label={d.paused ? "Resume" : "Pause"}
                  path={`${API}/notifications/destinations/pause`}
                  body={{ destination_id: d.id, paused: !d.paused }}
                  onDone={onDone} />
        </span>
      </header>

      {!d.authorized && (
        <p className="empty">
          The bot is no longer authorised for this room, so nothing can be
          sent to it. Its history is kept so past deliveries still make
          sense.
        </p>
      )}

      {d.consecutive_failures > 0 && (
        <p className="note bad">
          {d.consecutive_failures} message(s) refused in a row
          {d.last_error ? `: ${d.last_error}` : ""}
        </p>
      )}

      <div className="ops-row">
        <b>Start from a preset</b>
        <span className="spacer" />
        {vocab.presets.map((p) => (
          <Action key={p.key} label={p.label}
                  path={`${API}/notifications/preset`}
                  body={{ destination_id: d.id, preset: p.key }}
                  onDone={onDone} />
        ))}
      </div>

      {vocab.families.map((f) => (
        <FamilyRow key={f.key} dest={d} family={f}
                   route={byFamily.get(f.key)} modes={vocab.modes}
                   onDone={onDone} />
      ))}

      <details className="packet" open={advanced}
               onToggle={(e) => setAdvanced((e.target as HTMLDetailsElement).open)}>
        <summary>Advanced — per-category overrides, floors and cooldowns</summary>
        <Table
          head={["Category", "Producer", "Priority"]}
          rows={vocab.families.flatMap((f) => f.categories).map((cat) => [
            <>
              {words(cat.key)}{" "}
              <Badge tone={cat.state === "LIVE" ? "ok" : "muted"}>
                {cat.state === "LIVE" ? "live" : "no producer yet"}
              </Badge>
            </>,
            cat.state === "LIVE"
              ? <code>{cat.producer}</code>
              : <span className="muted" title={cat.why ?? undefined}>
                  {(cat.why ?? "").slice(0, 110)}
                  {(cat.why ?? "").length > 110 ? "…" : ""}
                </span>,
            <Badge tone="muted">{cat.priority}</Badge>,
          ])}
        />
        {d.routes.length === 0 ? (
          <p className="empty">No rules here yet.</p>
        ) : (
          <Table
            head={["Family", "Category", "Mode", "Floor", "Cooldown",
                   "Changed", "By"]}
            rows={d.routes.map((r) => [
              r.family,
              r.category
                ? <code>{r.category}</code>
                : <span className="muted">whole family</span>,
              <State value={r.mode} />,
              r.min_priority ?? <span className="muted">any</span>,
              r.cooldown_s ? `${r.cooldown_s}s` : <span className="muted">none</span>,
              ago(r.updated_at),
              <span className="muted">{r.updated_by ?? "—"}</span>,
            ])}
          />
        )}
      </details>
    </section>
  );
}

export default function Notifications() {
  const live = useLive<Doc>(`${API}/notifications`,
                            { interval: REFRESH.steady });
  const ledger = useLive<{ deliveries: Delivery[] }>(
    `${API}/notifications/deliveries?limit=80`, { interval: REFRESH.steady });
  // No default category NAME here. The page keeps no list of its own --
  // the first category in the vocabulary is whatever the backend says is
  // first, so a category renamed in the contract cannot leave this
  // select pointing at a name the server no longer knows.
  const [probe, setProbe] = useState("");
  const first = live.data?.vocabulary.families
    .flatMap((f) => f.categories)[0]?.key ?? "";
  const chosen = probe || first;
  const preview = useLive<{ targets: {
    destination_id: number; name: string | null; address: string;
    state: string; why: string; mode: string; deliver: boolean;
  }[] }>(`${API}/notifications/preview?category=${chosen}`,
         { interval: REFRESH.fixed, skip: !chosen });

  return (
    <div className="page">
      <header className="page-head">
        <h1>Notifications</h1>
        <p className="sub">
          Where each kind of signal goes. Destinations are the rooms the bot
          is already in — there is nowhere here to type a chat id, and the
          server refuses one.
        </p>
      </header>

      <Panel title="Delivery" live={live}>
        <Body live={live}>
          {(d) => (
            <>
              <div className="kpis">
                <Stat label="Routing" big
                      value={<State value={d.configured.configured
                        ? "HEALTHY" : "NOT_CONFIGURED"} />}
                      hint={d.configured.why} />
                <Stat label="Destinations" value={d.configured.destinations} />
                <Stat label="Live rules" value={d.configured.live_rules}
                      hint={`${d.configured.rules} in total`} />
                <Stat label="Facts routed" value={d.health.facts}
                      hint="the last 24 hours" />
                <Stat label="Messages sent" value={d.health.sent}
                      hint={d.health.messages_per_fact !== null
                        ? `${d.health.messages_per_fact} per fact`
                        : undefined} />
                <Stat label="Folded together" value={d.health.coalesced}
                      hint="several facts carried by one card" />
                <Stat label="Categories with a producer"
                      value={`${d.producer_health.live} / ${d.producer_health.total}`}
                      hint={`${d.producer_health.declared} declared, with ` +
                            `nothing able to emit them yet`} />
              </div>
              {!d.configured.configured && (
                <p className="empty">
                  <b>Alert destinations are not configured.</b> Nothing is
                  being broadcast in the meantime — an unconfigured route is
                  not a default route. Pick a destination below and start
                  from a preset.
                </p>
              )}
              {!d.health.delivering && d.configured.configured && (
                <p className="empty">
                  <b>Observe mode.</b> {d.health.why} Signals are routed and
                  recorded, and the ledger below shows what <i>would</i> have
                  been sent where.
                </p>
              )}
              {d.configured.families_unrouted.length > 0 && (
                <p className="note">
                  Nothing routes:{" "}
                  {d.configured.families_unrouted.map(words).join(", ")}.
                </p>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Destinations"
             note="Discovered from the rooms the bot is authorised for"
             actions={<Action label="Re-read rooms"
                              path={`${API}/notifications/sync`} body={{}}
                              onDone={live.reload} />}>
        <Body live={live} empty="The bot is not in any room it can send to.">
          {(d) => (
            <>
              {d.destinations.map((dest) => (
                <DestinationCard key={dest.id} d={dest} vocab={d.vocabulary}
                                 onDone={live.reload} />
              ))}
              {d.destinations.length === 0 && (
                <p className="empty">
                  No destination is known. The bot learns them from
                  <code> TELEGRAM_CHAT_IDS</code>,{" "}
                  <code>TELEGRAM_ADMIN_IDS</code> and rooms that redeemed an
                  access code. Press <i>Re-read rooms</i> after one joins.
                </p>
              )}
              {/* THE ONE BLOCK BUILT TO WORK WITH THE DATABASE DOWN, and
                  nothing rendered it. `destinations.discovered()` reads
                  the configuration and the access file -- no store, no
                  network -- and its docstring says why: "alert
                  destinations are not configured" and "the database is
                  unreachable" are different problems, and this screen
                  has to be able to tell them apart. With the store
                  unreadable the list above is empty and the message
                  above blames the configuration, which may be perfectly
                  fine. This says what the process can see without it. */}
              {(d.discovered?.length ?? 0) > 0 && (
                <details className="pipeline-detail">
                  <summary>
                    Rooms this process can see without the database
                    ({d.discovered.length})
                    {d.destinations.length === 0
                      ? " — the list above is empty, so the store is the "
                        + "thing that is not answering, not your setup"
                      : ""}
                  </summary>
                  <Table
                    head={["Kind", "Address", "Name", "Known from"]}
                    empty="Nothing is configured."
                    rows={d.discovered.map((r) => [
                      <Badge tone="muted">{words(r.kind)}</Badge>,
                      <code>{r.address}</code>,
                      r.name ?? <span className="muted">—</span>,
                      <span className="muted small">{r.provenance}</span>,
                    ])}
                  />
                  <p className="col-note">
                    Read from the environment and the access file, never
                    from the store — so this answers "where could we send"
                    even on a deploy whose database is down. A room here
                    that is not a destination above has not been
                    authorised yet; press <i>Re-read rooms</i>.
                  </p>
                </details>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Where would this go?"
             note="Asking does not send anything">
        <Body live={live}>
          {(d) => (
            <>
              <div className="filters">
                <label htmlFor="cat">Category</label>
                <select id="cat" value={chosen}
                        onChange={(e) => setProbe(e.target.value)}>
                  {d.vocabulary.families.map((f) => (
                    <optgroup key={f.key} label={f.label}>
                      {f.categories.map((c) => (
                        <option key={c.key} value={c.key}>
                          {words(c.key)}
                          {c.state === "LIVE" ? "" : " — no producer yet"}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </div>
              <Body live={preview} empty="Nowhere.">
                {(p) => (
                  <Table
                    head={["Destination", "Would deliver", "Mode", "Why"]}
                    rows={p.targets.map((t) => [
                      t.name || t.address,
                      t.deliver
                        ? <Badge tone="ok">yes</Badge>
                        : <Badge tone="muted">no</Badge>,
                      <State value={t.mode} />,
                      t.why,
                    ])}
                  />
                )}
              </Body>
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Ledger"
             note="Every routed signal, delivered or not, with the reason"
             live={ledger}>
        <Body live={ledger} empty="Nothing has been routed yet.">
          {(d) => (
            <Table
              head={["When", "Category", "Subject", "To", "State", "Why"]}
              empty="Nothing has been routed yet."
              rows={d.deliveries.map((r) => [
                ago(r.created_at),
                <>
                  <Badge tone="muted">{words(r.family)}</Badge>{" "}
                  {words(r.category)}
                </>,
                r.subject
                  ? <code>{r.subject.slice(0, 18)}</code>
                  : <span className="muted">—</span>,
                r.name || r.address || <span className="muted">—</span>,
                <State value={r.state} />,
                <span className="muted">{r.why ?? "—"}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}
