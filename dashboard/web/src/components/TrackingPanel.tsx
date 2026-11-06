// Turn tracking on for one token, in one room, and say what it will cost.
//
// The form is built from /tracking/vocabulary rather than from a list in this
// file. A checkbox that exists in the browser and not in the worker is one the
// user selects, saves, and is never told anything about -- so the intervals,
// the events and the thresholds all come from the same module the scheduler
// reads, and adding one there puts it here with no edit.
//
// Nothing here holds policy. Save posts to the same tracking_service call the
// Telegram keyboard ends in, which is the whole reason services/ exists.

import { useEffect, useState } from "react";
import { ApiError, api } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Field, NO_END_S, Panel } from "../lib/ui";

interface EventSpec {
  key: string;
  label: string;
  costs_lookups: boolean;
  threshold: string | null;
}

interface Vocabulary {
  intervals: { name: string; seconds: number }[];
  durations: { name: string; seconds: number; label?: string }[];
  events: { wallet: EventSpec[]; token: EventSpec[]; position: EventSpec[] };
  thresholds: Record<string, {
    label: string; default: number; min: number; max: number; unit: string;
  }>;
  defaults: { duration: string; intervals: string[]; events: string[] };
  limits: { max_active_per_chat: number; min_interval_seconds: number };
}

export interface TrackingState {
  tracking: boolean;
  id?: number;
  status: string | null;
  expires_in: number | null;
  intervals: string[];
  events: string[];
  thresholds: Record<string, number>;
  checks?: number;
  no_change?: number;
  events_fired?: number;
  provider_calls?: number;
  costs_provider_calls?: boolean;
  chat_id?: number;
}

// "Until I stop" (owner 2026-11-06) is a clock a century out, the same one a
// /watch with no end uses (`NO_END_S`): it reads as words, never "36500d".
const endless = (s: number | null | undefined) =>
  s != null && Number(s) >= NO_END_S / 2;

function left(seconds: number | null | undefined): string {
  const s = Number(seconds ?? 0);
  if (s <= 0) return "expired";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
}

export function TrackingPanel({
  chain,
  token,
  symbol,
  rooms,
  onChanged,
}: {
  chain: string;
  token: string;
  symbol?: string | null;
  // Every room that has ever tracked this token, so the page can offer them
  // rather than making somebody type a chat id. A subscription belongs to a
  // room and must never be guessed at -- the wrong guess sends somebody
  // else's follow-ups to the home group.
  rooms: { id: number; state: TrackingState }[];
  onChanged?: () => void;
}) {
  // A CONSTANT, FETCHED AGAIN EVERY TIME THE ROOM CHANGED. This was a bare
  // `api.get` in an effect keyed on `[chatId]` -- so picking a different
  // room from the select re-downloaded the intervals, events and
  // thresholds, none of which depend on the room. It was also outside the
  // shared store, so every token page paid for its own copy and
  // `WatchButton` beside it could not reuse it. Through `useLive` it is
  // one request the whole session: `REFRESH.fixed` fetches once and only
  // revalidates for a reader arriving at cold-cache age.
  //
  // Seeding the form from the selected room's RUNNING subscription is the
  // part that really does depend on `chatId`, and it is its own effect
  // below.
  const vocabLive = useLive<Vocabulary>("/tracking/vocabulary",
                                        { interval: REFRESH.fixed });
  const vocab = vocabLive.data;
  // THE ROOMS THIS TOKEN HAS SEEN, PLUS EVERY ROOM THERE IS. `rooms`
  // is the union of the token's subscriptions and its watch seats, so
  // for an UNWATCHED, UNTRACKED token it is empty -- and the select
  // only rendered above one entry, so there was no way to pick a room
  // and `save()` refused with "Pick a room first". Enable tracking
  // could never succeed on exactly the tokens somebody opens it for.
  //
  // `/rooms` is where `WatchButton` already gets this, so the two
  // controls on the same page now offer the same list.
  const allRooms = useLive<{ rooms: { id: string; title: string | null }[] }>(
    "/rooms", { interval: REFRESH.fixed });
  // A room's NAME from `/rooms` even when this token has already seen it
  // (owner, 2026-10-15: "doesnt show all groups properly" -- the token's
  // own rooms read "chat -100...").
  const titleOf = new Map((allRooms.data?.rooms ?? []).map((r) => [String(r.id), r.title]));
  const choices: { id: string; label: string; tracking: boolean }[] = (() => {
    const out = rooms.map((r) => ({
      id: String(r.id),
      label: titleOf.get(String(r.id)) || `Group ${r.id}`,
      tracking: !!r.state.tracking,
    }));
    const have = new Set(out.map((r) => r.id));
    for (const r of allRooms.data?.rooms ?? []) {
      if (!have.has(String(r.id))) {
        out.push({ id: String(r.id), label: r.title || `Group ${r.id}`,
                   tracking: false });
      }
    }
    return out;
  })();
  const [chatId, setChatId] = useState<string>(
    rooms.length ? String(rooms[0].id) : "",
  );
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [duration, setDuration] = useState("24h");
  const [intervals, setIntervals] = useState<string[]>([]);
  const [events, setEvents] = useState<string[]>([]);
  const [thresholds, setThresholds] = useState<Record<string, number>>({});

  const current = rooms.find((r) => String(r.id) === chatId)?.state ?? null;

  // Seeded from what is RUNNING when there is a subscription, and from the
  // offered defaults otherwise. A form that silently reset somebody's
  // choices is worse than no form. This is what `chatId` actually changes.
  useEffect(() => {
    const v = vocabLive.data;
    if (!v) return;
    setDuration(v.defaults.duration);
    setIntervals(current?.intervals ?? v.defaults.intervals);
    setEvents(current?.events ?? v.defaults.events);
    setThresholds(
      current?.thresholds ??
        Object.fromEntries(
          Object.entries(v.thresholds).map(([k, s]) => [k, s.default]),
        ),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, vocabLive.data]);

  const all = vocab
    ? [...vocab.events.wallet, ...vocab.events.token, ...vocab.events.position]
    : [];
  const costs = all.some((e) => events.includes(e.key) && e.costs_lookups);
  const span = endless(vocab?.durations.find((d) => d.name === duration)?.seconds)
    ? "until you stop it"
    : `for ${duration}`;

  const toggle = (list: string[], v: string) =>
    list.includes(v) ? list.filter((x) => x !== v) : [...list, v];

  async function save() {
    if (!chatId) {
      setError("Pick a room first — a subscription belongs to one.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.post(`/tokens/${chain}/${token}/tracking`, {
        chat_id: Number(chatId),
        symbol,
        duration,
        intervals,
        events,
        thresholds,
      });
      setOpen(false);
      onChanged?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function act(path: string, body?: unknown) {
    setBusy(true);
    setError(null);
    try {
      await api.post(path, body ?? {});
      onChanged?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel
      title="Track this token"
      note="An alert is a signal. Tracking is the recurring work, and it only happens if you ask for it."
      actions={
        <>
          {/* Shown whenever there is anything to pick OR nothing is
              picked yet. Hiding it below two entries is what made Save
              unreachable on an untracked token. */}
          {(choices.length > 1 || !chatId) && (
            <select value={chatId}
                    onChange={(e) => setChatId(e.target.value)}>
              {!chatId && <option value="">pick a room…</option>}
              {choices.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.label}
                  {r.tracking ? " · tracking" : ""}
                </option>
              ))}
            </select>
          )}
          {/* The form is BUILT from the vocabulary, so without it there is
              nothing to open -- and a button that does nothing when
              pressed must say why rather than look broken. The read used
              to set the page's error line; through the shared store the
              reason is on the control itself. */}
          <button onClick={() => setOpen(!open)} disabled={!vocab}
                  title={vocab ? undefined
                    : vocabLive.error
                      ? `Could not read the tracking options: ${vocabLive.error}`
                      : "Reading the tracking options…"}>
            {open ? "Close" : current?.tracking ? "Edit alerts" : "Enable tracking"}
          </button>
        </>
      }
    >
      {error && <div className="gap-note">{error}</div>}

      <div className="detail-actions" style={{ marginBottom: 10 }}>
        {current?.tracking ? (
          <>
            <Badge tone="ok">tracking active</Badge>
            <span className="muted">
              {endless(current.expires_in)
                ? "until you stop it"
                : `expires in ${left(current.expires_in)}`}
            </span>
            <button
              disabled={busy}
              onClick={() => act(`/tracking/${current.id}/pause`)}
            >
              Pause
            </button>
            <button
              className="danger"
              disabled={busy}
              onClick={() => act(`/tracking/${current.id}/stop`)}
            >
              Stop tracking
            </button>
          </>
        ) : current?.status === "paused" ? (
          <>
            <Badge tone="warn">paused</Badge>
            <button
              disabled={busy}
              onClick={() => act(`/tracking/${current.id}/resume`)}
            >
              Resume
            </button>
          </>
        ) : (
          <Badge tone="muted">
            tracking {current?.status ?? "off"} — nothing recurring is being
            spent on this token
          </Badge>
        )}
      </div>

      {current && (current.checks ?? 0) > 0 && (
        <div className="stats" style={{ marginBottom: 10 }}>
          <Field label="Checks" value={current.checks} />
          <Field label="Told you" value={current.events_fired ?? 0} />
          {/* The pair that answers "is this worth its calls". A hundred quiet
              checks per event is a threshold set too tight, and there is no way
              to see that from outside without both numbers side by side. */}
          <Field label="Quiet" value={current.no_change ?? 0} />
          <Field label="Lookups" value={current.provider_calls ?? 0} />
        </div>
      )}

      {open && vocab && (
        <div className="tracking-form">
          <div className="field-label">How long</div>
          <div className="chips">
            {vocab.durations.map((d) => (
              <button
                key={d.name}
                className={duration === d.name ? "active" : ""}
                onClick={() => setDuration(d.name)}
              >
                {d.label ?? d.name}
              </button>
            ))}
          </div>

          <div className="field-label">Check every</div>
          <div className="chips">
            {vocab.intervals.map((i) => (
              <button
                key={i.name}
                className={intervals.includes(i.name) ? "active" : ""}
                onClick={() => setIntervals(toggle(intervals, i.name))}
              >
                {i.name}
              </button>
            ))}
          </div>

          {(
            [
              ["Wallet events", vocab.events.wallet],
              ["Token events", vocab.events.token],
              ["Position events", vocab.events.position],
            ] as [string, EventSpec[]][]
          ).map(([title, group]) => (
            <div key={title}>
              <div className="field-label">{title}</div>
              <div className="chips">
                {group.map((e) => (
                  <button
                    key={e.key}
                    className={events.includes(e.key) ? "active" : ""}
                    onClick={() => setEvents(toggle(events, e.key))}
                    title={
                      e.costs_lookups
                        ? "Needs a market lookup on every check"
                        : "Read from rows the bot already wrote — free"
                    }
                  >
                    {e.label}
                    {e.costs_lookups ? " ·$" : ""}
                  </button>
                ))}
              </div>
            </div>
          ))}

          {/* Only the thresholds whose event is switched on. A band for an
              event nobody selected is a control with no effect, which trains
              people to ignore the ones that do something. */}
          {all.some((e) => e.threshold && events.includes(e.key)) && (
            <>
              <div className="field-label">Thresholds</div>
              <div className="chips">
                {all
                  .filter((e) => e.threshold && events.includes(e.key))
                  .map((e) => {
                    const spec = vocab.thresholds[e.threshold!];
                    return (
                      <label key={e.threshold} className="threshold">
                        {spec.label}
                        <input
                          type="number"
                          min={spec.min}
                          max={spec.max}
                          value={thresholds[e.threshold!] ?? spec.default}
                          onChange={(ev) =>
                            setThresholds({
                              ...thresholds,
                              [e.threshold!]: Number(ev.target.value),
                            })
                          }
                        />
                        {spec.unit}
                      </label>
                    );
                  })}
              </div>
            </>
          )}

          <div className="gap-note">
            {intervals.length === 0 && events.length === 0
              ? "Pick at least one interval or one event."
              : costs
                ? `Checks ${intervals.join(" · ") || "on events only"} ${span}. Token events need one market lookup per check.`
                : `Checks ${intervals.join(" · ") || "on events only"} ${span}. Nothing selected needs a lookup — this costs no API calls at all.`}
          </div>

          <div className="detail-actions">
            <button
              onClick={save}
              disabled={busy || (!intervals.length && !events.length)}
            >
              {busy ? "saving…" : "Save tracking"}
            </button>
            <button className="ghost" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </Panel>
  );
}
