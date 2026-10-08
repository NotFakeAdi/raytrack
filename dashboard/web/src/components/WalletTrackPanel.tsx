// Manual wallet tracking, configured here and checked by the worker (§22).
//
// The form is built from `/intel/tracking/vocabulary`, not from a copy of the
// event list in TypeScript. That is deliberate: a checkbox can only appear
// here if an event exists behind it in the service, so the form cannot offer
// something nothing evaluates — which is the specific way a tracking UI ends
// up lying about what it is doing.
//
// The coverage line is shown before the controls rather than under them. This
// tracker reads stored rows, so it sees the wallet on tokens RayTrack watches
// and nowhere else; somebody who configures it believing otherwise will read
// the silence as a broken bot.
//
// It is the SCHEDULED DIGEST (a watcher), not the live Track: live tracking
// with alerts is the Track modal (`TrackWalletModal`), which streams the
// wallet through the webhook. And its room is a select of the tracking rooms
// (`/tracked/rooms`: Home, Godfather) -- it took a typed chat id once, and
// the worker sent there raw, past every whitelist.

import { useEffect, useState } from "react";
import { ApiError } from "../lib/api";
import { setTracking, type Tracking } from "../lib/intel";
import { useLive } from "../lib/refresh";
import type { TrackRoom } from "../lib/tracked";
import { Badge, Panel, num } from "../lib/ui";

interface Vocab {
  intervals: { key: string; seconds: number }[];
  durations: { key: string; seconds: number }[];
  events: { key: string; label: string; needs: string; threshold?: string }[];
  thresholds: { key: string; label: string; default: number; min: number;
                max: number; unit: string }[];
  defaults: { duration: string; intervals: string[]; events: string[] };
  coverage: string;
  cost: string;
}

function left(seconds: number | null | undefined): string {
  if (!seconds) return "—";
  const h = Math.floor(seconds / 3600);
  if (h >= 24) return `${Math.floor(h / 24)}d ${h % 24}h`;
  return h >= 1 ? `${h}h` : `${Math.floor(seconds / 60)}m`;
}

export function WalletTrackPanel({
  chain,
  address,
  state,
  onChanged,
}: {
  chain: string;
  address: string;
  state: Tracking | null;
  onChanged: () => void;
}) {
  const vocab = useLive<Vocab>("/intel/tracking/vocabulary", {});
  const rooms = useLive<{ rooms: TrackRoom[] }>("/tracked/rooms");
  const roomList = rooms.data?.rooms ?? [];
  const roomLabel = (id: number | null | undefined) =>
    roomList.find((r) => r.id === String(id))?.label ?? null;
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const [chat, setChat] = useState(state?.chat_id ? String(state.chat_id) : "");
  const [duration, setDuration] = useState(state?.expires_at ? "" : "7d");
  const [intervals, setIntervals] = useState<string[]>(state?.intervals ?? []);
  const [events, setEvents] = useState<string[]>(state?.events ?? []);
  const [thresholds, setThresholds] = useState<Record<string, number>>(
    state?.thresholds ?? {},
  );

  const v = vocab.data;
  const on = state?.tracking === true;

  // RE-SEED WHEN THE SUBSCRIPTION ARRIVES, while the form is closed.
  //
  // Every field above is `useState(state?...)`, which reads `state` ONCE,
  // at mount -- and `state` comes from a live poll, so on the first render
  // it is null. Open the Lifecycle tab before that first response lands
  // (or refresh while it is open) and the form showed empty intervals, no
  // events and no thresholds for a wallet that HAD a subscription. Press
  // Save and it overwrote the live one with defaults.
  //
  // Only while `open` is false: once somebody is typing, a poll must not
  // move the form under them. The signature is the subscription's own
  // fields, so an unchanged poll does nothing.
  const sig = JSON.stringify([state?.chat_id ?? null,
                              state?.expires_at ?? null,
                              state?.intervals ?? null,
                              state?.events ?? null,
                              state?.thresholds ?? null]);
  useEffect(() => {
    if (open) return;
    setChat(state?.chat_id ? String(state.chat_id) : "");
    setDuration(state?.expires_at ? "" : "7d");
    setIntervals(state?.intervals ?? []);
    setEvents(state?.events ?? []);
    setThresholds(state?.thresholds ?? {});
    // `sig` is the dependency; `state` is read through it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig, open]);

  // Seed from the service's own defaults the first time the form opens, so an
  // untouched form saves the same subscription the service would have made.
  const openForm = () => {
    if (v && !events.length) setEvents(v.defaults.events);
    if (v && !intervals.length) setIntervals(v.defaults.intervals);
    if (v && !duration) setDuration(v.defaults.duration);
    setOpen(true);
  };

  const act = async (action: string) => {
    setBusy(true);
    setErr(null);
    try {
      const body =
        action === "start" || action === "update"
          ? {
              action,
              chat_id: chat ? Number(chat) : null,
              duration: duration || undefined,
              intervals,
              events,
              thresholds,
            }
          : { action };
      const res = await setTracking(chain, address, body);
      if ((res as unknown as { ok?: boolean })?.ok === false)
        setErr((res as unknown as { reason?: string }).reason ?? "refused");
      else {
        setOpen(false);
        onChanged();
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const toggle = (list: string[], set: (v: string[]) => void, key: string) =>
    set(list.includes(key) ? list.filter((k) => k !== key) : [...list, key]);

  return (
    <Panel
      title="Scheduled digest (watcher)"
      note={v?.cost}
      actions={
        on ? (
          <Badge tone="ok">tracking · {left(state?.expires_in)} left</Badge>
        ) : (
          <Badge tone="muted">not tracked</Badge>
        )
      }
    >
      <p className="coverage">{state?.coverage ?? v?.coverage ?? ""}</p>

      {on && (
        <div className="stats tight">
          <span className="field">
            <span className="field-label">Events</span>
            <span className="field-value">{state!.events.join(", ") || "—"}</span>
          </span>
          <span className="field">
            <span className="field-label">Cadence</span>
            <span className="field-value">{state!.intervals.join(", ") || "—"}</span>
          </span>
          <span className="field">
            <span className="field-label">Checks</span>
            <span className="field-value">
              {num(state!.checks)} · {num(state!.events_fired)} fired ·{" "}
              {num(state!.no_change)} quiet
            </span>
          </span>
          <span className="field">
            <span className="field-label">Room</span>
            <span className="field-value">
              {state!.chat_id == null
                ? "none — checked but not sent anywhere"
                : roomLabel(state!.chat_id)
                  ?? "not a tracking room — checked, never sent"}
            </span>
          </span>
          <span className="field">
            <span className="field-label">Provider calls</span>
            <span className="field-value ok">0 — reads stored rows only</span>
          </span>
        </div>
      )}
      {state?.last_error && (
        <p className="error">Last check failed: {state.last_error}</p>
      )}

      <div className="detail-actions" style={{ marginTop: 8 }}>
        {!open && (
          <button onClick={openForm}>{on ? "Change" : "Start digest"}</button>
        )}
        {on && (
          <>
            <button disabled={busy} onClick={() => act(state?.status === "paused"
              ? "resume" : "pause")}>
              {state?.status === "paused" ? "Resume" : "Pause"}
            </button>
            <button className="danger" disabled={busy} onClick={() => act("stop")}>
              Stop
            </button>
          </>
        )}
      </div>

      {open && v && (
        <div className="track-form">
          <div className="track-col">
            <h4>Events</h4>
            {v.events.map((e) => (
              <label key={e.key} className="check">
                <input
                  type="checkbox"
                  checked={events.includes(e.key)}
                  onChange={() => toggle(events, setEvents, e.key)}
                />
                {e.label}
                {e.needs === "market" && <em className="warn small"> costs a call</em>}
              </label>
            ))}
            {!events.length && (
              <p className="warn small">
                Nothing selected. A subscription with no events can never fire,
                so this will be refused rather than saved quietly.
              </p>
            )}
          </div>

          <div className="track-col">
            <h4>How often</h4>
            {v.intervals.map((i) => (
              <label key={i.key} className="check">
                <input
                  type="checkbox"
                  checked={intervals.includes(i.key)}
                  onChange={() => toggle(intervals, setIntervals, i.key)}
                />
                {i.key}
              </label>
            ))}
            <h4>For how long</h4>
            <select value={duration} onChange={(e) => setDuration(e.target.value)}>
              {v.durations.map((d) => (
                <option key={d.key} value={d.key}>
                  {d.key}
                </option>
              ))}
            </select>
            <h4>Send to</h4>
            <select value={roomLabel(chat ? Number(chat) : null) ? chat : ""}
                    onChange={(e) => setChat(e.target.value)}>
              <option value="">nowhere — check only</option>
              {roomList.map((r) => (
                <option key={r.id} value={r.id}>{r.label}</option>
              ))}
            </select>
          </div>

          <div className="track-col">
            <h4>Thresholds</h4>
            {v.thresholds.map((t) => (
              <label key={t.key} className="field">
                <span className="field-label">
                  {t.label} ({t.unit})
                </span>
                <input
                  type="number"
                  value={thresholds[t.key] ?? t.default}
                  min={t.min}
                  max={t.max}
                  onChange={(e) =>
                    setThresholds({ ...thresholds, [t.key]: Number(e.target.value) })
                  }
                />
              </label>
            ))}
          </div>

          <div className="track-actions">
            <button
              disabled={busy || !events.length}
              onClick={() => act(on ? "update" : "start")}
            >
              {busy ? "saving…" : on ? "Save changes" : "Start digest"}
            </button>
            <button onClick={() => setOpen(false)}>Cancel</button>
            {err && <span className="action failed">{err}</span>}
          </div>
        </div>
      )}
    </Panel>
  );
}
