// [TRACK] -- a small in-page modal, not a settings page (owner section 39).
//
// Nickname, what is recorded, which alerts fire, their dollar bars and the
// room, then one button. Everything on it comes from the server:
//   /tracked/vocabulary   what is recorded and which alert categories can
//                         FIRE (a checkbox nothing evaluates must not exist)
//   /tracked/rooms        the Home and Godfather groups -- a select, never a
//                         typed chat id (the API answers 400 to anything else)
//   /wallets/{c}/{a}/track  what this wallet already has, to pre-fill
// All three are one-shot reads that only exist while the modal is open, so
// opening it adds no clock to the page under it.
//
// Mounted into document.body through a portal: `main` is a size container,
// which makes it the containing block for a `position: fixed` child, so an
// overlay rendered inside a page would cover the page and not the screen.
//
// Accessibility: role="dialog" + aria-modal, labelled by its heading; focus
// moves in on open, Tab is trapped inside, Escape closes, and focus goes back
// to whatever opened it. The entrance animates opacity and transform only,
// and only when the reader has not asked for reduced motion.

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ApiError } from "../lib/api";
import { loadNicknames } from "../lib/nicknames";
import { Icon } from "../lib/icons";
import { EXIT_MS, reducedMotion } from "../lib/motion";
import { useLive } from "../lib/refresh";
import {
  isEvm, postTrack, trackPath,
  type TrackBody, type TrackResult, type TrackRoom, type TrackState,
  type TrackVocab,
} from "../lib/tracked";
import { Skeleton, short, usd } from "../lib/ui";

const FOCUSABLE =
  'button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'a[href], [tabindex]:not([tabindex="-1"])';

export function TrackWalletModal({
  chain,
  address,
  onClose,
  onTracked,
  submit,
  title = "Track wallet",
  submitLabel,
}: {
  chain: string;
  address: string;
  onClose: () => void;
  /** After the server said yes, with what it said. */
  onTracked?: (res: TrackResult) => void;
  /** Where the Track goes. Default: POST /wallets/{chain}/{address}/track.
   *  The Candidates inbox passes its own route, which tracks through the
   *  same service and then promotes the candidate. */
  submit?: (body: TrackBody) => Promise<TrackResult>;
  title?: string;
  submitLabel?: string;
}) {
  const vocab = useLive<TrackVocab>("/tracked/vocabulary");
  const rooms = useLive<{ rooms: TrackRoom[]; owner_configured: boolean }>("/tracked/rooms");
  const state = useLive<TrackState>(trackPath(chain, address));
  const v = vocab.data;
  const roomList = rooms.data?.rooms ?? [];
  const evm = isEvm(chain);

  const [room, setRoom] = useState("");
  const [nickname, setNickname] = useState("");
  const [alertsOn, setAlertsOn] = useState<string[] | null>(null);
  const [bars, setBars] = useState<Record<string, string>>({});
  const [seeded, setSeeded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<TrackResult | null>(null);
  const [armStop, setArmStop] = useState(false);

  const existing = useMemo(
    () => (state.data?.entries ?? []).find((e) => e.room === room) ?? null,
    [state.data, room],
  );

  // Seed once, when everything it seeds from has arrived: the room that
  // already tracks it (else the first), the CANONICAL nickname, and that
  // entry's categories and bars (else the service's defaults). Never
  // re-seeded under somebody's typing. The list's own name is only a
  // placeholder: pre-filling it would make whatever a list once held -- an
  // old default label included -- the canonical nickname on the next press.
  useEffect(() => {
    if (seeded || !v || !rooms.data || !state.data) return;
    const tracked = state.data.entries.find((e) => e.tracking) ?? state.data.entries[0];
    const r = tracked?.room ?? roomList[0]?.id ?? "";
    const mine = state.data.entries.find((e) => e.room === r) ?? null;
    setRoom(r);
    setNickname(state.data.nickname ?? "");
    // What the entry ACTUALLY fires on (its ticks plus the follow-ups it was
    // never shown), not the raw stored list: pre-filled from the raw list, an
    // old list showed the follow-ups unticked though they were on, and saving
    // it for a rename stored them as declined (release review).
    setAlertsOn(mine?.alerts_effective ?? mine?.alerts_on ?? v.defaults.alerts_on);
    setBars(Object.fromEntries(Object.entries(mine?.thresholds ?? {})
      .map(([k, n]) => [k, String(n)])));
    setSeeded(true);
  }, [seeded, v, rooms.data, state.data, roomList]);

  // Focus in, Tab trapped, Escape out, focus back to the opener. Set up ONCE:
  // `onClose` is usually an inline arrow, and re-running this on every
  // render would hand focus back to the opener mid-typing.
  const box = useRef<HTMLDivElement>(null);
  // IT LEAVES THE WAY IT ARRIVED. The quick view and the palette had an exit
  // (`usePresence`); this modal vanished mid-frame. Its opener owns the
  // mount, so the exit plays here: `data-closing` for EXIT_MS, then the
  // opener's `onClose`. At once under reduced motion (`lib/motion.ts`).
  const [leaving, setLeaving] = useState(false);
  const leaveTimer = useRef<number | null>(null);
  const finish = useRef(onClose);
  finish.current = onClose;
  const leave = () => {
    if (leaveTimer.current !== null) return;
    if (reducedMotion()) { finish.current(); return; }
    setLeaving(true);
    leaveTimer.current = window.setTimeout(() => finish.current(), EXIT_MS);
  };
  useEffect(() => () => {
    if (leaveTimer.current !== null) window.clearTimeout(leaveTimer.current);
  }, []);
  const closeRef = useRef(leave);
  closeRef.current = leave;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const t = window.setTimeout(() => {
      const first = box.current?.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? box.current)?.focus();
    }, 0);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Capture phase, stopped: Escape closes this and not also a quick
        // view or the palette underneath.
        e.stopPropagation();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const items = Array.from(box.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener("keydown", onKey, true);
      opener?.focus?.();
    };
  }, []);

  const roomBars = roomList.find((r) => r.id === room)?.thresholds ?? {};
  const ticked = alertsOn ?? [];
  const toggle = (k: string) =>
    setAlertsOn(ticked.includes(k) ? ticked.filter((x) => x !== k) : [...ticked, k]);

  const go = async (stop = false) => {
    setBusy(true);
    setErr(null);
    const thresholds: Record<string, number> = {};
    for (const [k, raw] of Object.entries(bars)) {
      if (raw.trim() === "") continue;
      const n = Number(raw);
      if (Number.isFinite(n) && n >= 0) thresholds[k] = n;
    }
    const named = !stop && !!nickname.trim();
    const body: TrackBody = stop
      ? { room, tracking: false }
      : { room, nickname: nickname.trim() || undefined,
          alerts_on: evm ? [] : ticked, thresholds };
    try {
      const res = await (stop || !submit ? postTrack(chain, address, body) : submit(body));
      setDone(res);
      state.reload();
      // A name sent here is the CANONICAL nickname (the service writes it).
      // Every WalletLink on the page underneath reads the one session map,
      // which is fetched once and re-read only after an edit -- so re-read it
      // now, or every row keeps the old name (or none) until the next session.
      if (named) void loadNicknames(true);
      onTracked?.(res);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
      setArmStop(false);
    }
  };

  const loading = !v || !rooms.data || !state.data;
  const failed = vocab.error || rooms.error || state.error;
  const noRoom = rooms.data && !roomList.length;
  const noOwner = rooms.data && !rooms.data.owner_configured;

  const body = (
    // React events bubble through a portal to the component that opened it
    // -- a table row whose click opens the wallet -- so they stop here.
    <div className="tw-scrim" onClick={(e) => e.stopPropagation()}
         data-closing={leaving || undefined}
         onMouseDown={(e) => { if (e.target === e.currentTarget) leave(); }}>
      <div className="tw-modal" role="dialog" aria-modal="true"
           aria-labelledby="tw-title" ref={box} tabIndex={-1}
           data-closing={leaving || undefined}
           onClick={(e) => e.stopPropagation()}>
        <header className="tw-head">
          <h2 id="tw-title">{title}</h2>
          <code className="muted small" title={address}>{short(address, 6, 6)}</code>
          <button className="ghost icon-btn" aria-label="Close" title="Close (Esc)"
                  onClick={leave}>
            <Icon name="close" size={16} />
          </button>
        </header>

        {failed && !loading && (
          // The panel error block, with a retry: a red sentence with no way
          // forward was the only error here that said nothing to do.
          <div className="load-error">
            <p>Could not load the tracking form.</p>
            <button type="button" className="ghost tiny"
                    onClick={() => { vocab.reload(); rooms.reload(); state.reload(); }}>
              Retry
            </button>
            <details>
              <summary>Technical details</summary>
              <code>{String(failed)}</code>
            </details>
          </div>
        )}
        {loading && !failed && <Skeleton rows={5} />}

        {!loading && done && (
          <div className="tw-done" role="status">
            <p>
              <b>{done.outcome === "stopped" ? "Tracking stopped" : "Tracked"}</b>
              {done.room_label ? ` in ${done.room_label}` : ""}
              {done.entry
                ? done.entry.chain === "solana"
                  ? ` · streaming ${done.entry.tracking ? "on" : "off"} · alerts ${done.entry.alerts
                      ? `on (${(done.entry.alerts_on ?? []).length} categor${(done.entry.alerts_on ?? []).length === 1 ? "y" : "ies"})`
                      : "off"}`
                  : " · saved (EVM wallets are not streamed)"
                : ""}
              {done.nickname ? ` · named ${done.nickname}` : ""}
            </p>
            {done.webhook && <p className="muted small">Webhook: {done.webhook}</p>}
            <div className="tw-actions">
              <button className="primary" onClick={leave}>Close</button>
              <button className="ghost" onClick={() => setDone(null)}>Change</button>
            </div>
          </div>
        )}

        {!loading && v && !done && (
          <form className="tw-form" onSubmit={(e) => { e.preventDefault(); void go(); }}>
            <label className="tw-field">
              <span>Nickname</span>
              <input value={nickname} maxLength={32}
                     placeholder={existing?.name ? `in your list as ${existing.name}` : "e.g. UncleWhale"}
                     onChange={(e) => setNickname(e.target.value)} />
            </label>

            <label className="tw-field">
              <span>Alerts go to</span>
              {noRoom ? (
                <em className="warn small">
                  No tracking room is configured (TELEGRAM_CHAT_IDS, GODFATHER_CHAT_ID).
                </em>
              ) : (
                <select value={room} onChange={(e) => {
                  const r = e.target.value;
                  setRoom(r);
                  const mine = state.data?.entries.find((x) => x.room === r);
                  if (mine) {
                    setAlertsOn(mine.alerts_effective ?? mine.alerts_on ?? v.defaults.alerts_on);
                    setBars(Object.fromEntries(Object.entries(mine.thresholds ?? {})
                      .map(([k, n]) => [k, String(n)])));
                  }
                }}>
                  {roomList.map((r) => (
                    <option key={r.id} value={r.id}>{r.label}</option>
                  ))}
                </select>
              )}
            </label>
            {existing && (
              <p className="muted small tw-now">
                Already in {existing.room_label}: streaming {existing.tracking ? "on" : "off"},
                alerts {existing.alerts ? "on" : "off"}.
              </p>
            )}

            <fieldset className="tw-group">
              <legend>Track</legend>
              {evm ? (
                <p className="muted small">{v.evm}</p>
              ) : (
                <ul className="tw-record">
                  {v.record.map((r) => (
                    <li key={r.key} title={r.how}>
                      <span className="tw-tick" aria-hidden="true">✓</span>
                      {r.label}
                      {/* Never a bare "not alerted": the server says why (the
                          tracked-wallets webhook's state, or that a transfer
                          IN's origin is not established). */}
                      {!r.alert && <em className="muted small"> · recorded, not alerted{r.why ? ` — ${r.why}` : ""}</em>}
                      {r.alert && r.why && <em className="muted small"> · {r.why}</em>}
                    </li>
                  ))}
                </ul>
              )}
            </fieldset>

            {!evm && (
              <fieldset className="tw-group">
                <legend>Alerts</legend>
                {v.alerts.map((a) => {
                  const key = a.usd_key;
                  const bar = key ? v.thresholds.find((t) => t.key === key) : undefined;
                  const on = ticked.includes(a.key);
                  return (
                    <div key={a.key} className="tw-alert">
                      <label className="check" title={a.what}>
                        <input type="checkbox" checked={on} onChange={() => toggle(a.key)} />
                        {a.label}
                      </label>
                      {/* A BAR-FREE FOLLOW-UP HAS NO DOLLAR BOX. Price multiples
                          and tokens moved out fire on what happened, not on a
                          size; a box there would save a `null` bar the alert
                          path never reads -- a control that changes nothing. */}
                      {key ? (
                        <label className="tw-bar" title={`${a.label}: alert at or over this many dollars`}>
                          <span className="muted small">over $</span>
                          <input type="number" min={0} step="any" inputMode="decimal"
                                 disabled={!on}
                                 aria-label={`${a.label} bar in USD`}
                                 placeholder={String(roomBars[key] ?? bar?.default ?? "")}
                                 value={bars[key] ?? ""}
                                 onChange={(e) => setBars({ ...bars, [key]: e.target.value })} />
                        </label>
                      ) : (
                        <span className="muted small" title={a.what}>no dollar bar</span>
                      )}
                    </div>
                  );
                })}
                <p className="muted small tw-why">
                  Blank bars use the room's ({Object.keys(roomBars).length
                    ? `buys over ${usd(roomBars.min_buy_usd ?? null)}`
                    : "defaults"}). {v.rules.unpriced}.
                  {v.alerts.some((a) => a.key === "airdrop" || a.key === "mint") && v.rules.inbound_price
                    ? ` ${v.rules.inbound_price[0].toUpperCase()}${v.rules.inbound_price.slice(1)}.` : ""}
                  {" "}{v.not_alerted_why}
                </p>
                {!ticked.length && (
                  <p className="warn small">
                    No alert ticked: it will be streamed and recorded, and nothing is sent.
                  </p>
                )}
              </fieldset>
            )}

            <div className="tw-actions">
              <button type="submit" className="primary"
                      disabled={busy || !!noRoom || !!noOwner || !room}>
                {busy ? "saving…" : submitLabel ?? (evm ? "Save wallet" : "Track Wallet")}
              </button>
              <button type="button" className="ghost" onClick={leave}>Cancel</button>
              {existing?.tracking && !evm && (
                armStop ? (
                  <button type="button" className="danger" disabled={busy}
                          onClick={() => void go(true)}>
                    Stop streaming it in {existing.room_label}
                  </button>
                ) : (
                  <button type="button" className="ghost" onClick={() => setArmStop(true)}>
                    Stop tracking…
                  </button>
                )
              )}
              {noOwner && <em className="warn small">No owner is configured (TELEGRAM_ADMIN_IDS).</em>}
              {err && <span className="action failed" role="alert">{err}</span>}
            </div>
          </form>
        )}
      </div>
    </div>
  );
  return createPortal(body, document.body);
}

/** A button that opens the Track modal for one wallet. */
export function TrackButton({
  chain, address, className = "tiny", label = "track", onTracked,
}: {
  chain: string; address: string; className?: string; label?: string;
  onTracked?: (res: TrackResult) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className={className} title="Track this wallet: nickname, alerts, room"
              aria-haspopup="dialog" onClick={(e) => { e.stopPropagation(); setOpen(true); }}>
        {label}
      </button>
      {open && (
        <TrackWalletModal chain={chain} address={address}
                          onClose={() => setOpen(false)} onTracked={onTracked} />
      )}
    </>
  );
}
