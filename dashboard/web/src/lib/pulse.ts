// The Pulse's client half: the event shapes, the live stream, and the two
// opt-in interruptions (a chime, a desktop notification).
//
// THE STREAM IS A FETCH, NEVER AN EventSource. The admin token is a Bearer
// HEADER (sessionStorage, `lib/api.ts`), and an EventSource cannot send a
// header -- the only way to authenticate one is a token in the query string,
// which is a token in every proxy and access log. So: `fetch` with the
// header, the response body read as a ReadableStream of newline-delimited
// JSON (`services/pulse.py :: stream`). A dropped stream reconnects with
// `after=` the last id it saw, so nothing is missed; a stream that has said
// nothing for three beats is treated as dead and reopened.
//
// The ring itself (and each event's outcome since, folded from the newest
// STORED price) is the GET `/pulse`, read through `useLive` like every
// other page -- the stream only adds what happened in between.

import { useEffect, useRef, useState } from "react";
import { getToken } from "./api";
import type { LiveState } from "../components/Live";
import { pulseKey } from "./pulsefeed";

export interface PulseOutcome {
  /** Newest stored price over the event's own price. Null = not measured. */
  x: number | null;
  price?: number;
  /** When the stored price was read (epoch s). */
  at?: number;
  basis?: string;
  /** Why there is no figure ("no stored price yet", "price read failed"). */
  why?: string;
}

export interface PulseEvent {
  /** The PROCESS's counter: it restarts at 1 with every server boot, so an
   *  id names an event only together with `boot` (`pulseKey`). */
  id: number;
  /** The server boot this copy came from (stamped by the page, from the
   *  stream's `hello` or the read's `ring.boot`). */
  boot?: number | null;
  /** How many times the server folded a later card into this event; the
   *  higher copy is the newer one, kept whole. */
  rev?: number;
  ts: number;
  kind: "watch" | "trade" | "crowd" | "multiple";
  /** "record": replayed from the store at startup; "live": seen since. */
  source: "live" | "record";
  chain?: string;
  wallet?: string;
  token?: string;
  symbol?: string;
  usd?: number;
  usd_floor?: boolean;
  value_usd?: number;
  ref_price?: number;
  ref_basis?: "alert" | "entry";
  mcap?: number;
  labels?: string[];
  /** The card's own WHO badges (`render.hit_tiers`), never the raw labels. */
  badges?: string[];
  /** A top-up note: the same wallet adding, never a second wake. */
  topup?: boolean;
  reasons?: string[];
  side?: string;
  change?: string;
  multiple?: number;
  rung?: number;
  peak?: number;
  /** The first few members; `members_n` is how many in all. */
  members?: string[];
  members_n?: number;
  /** The member count is a floor ("at least"). */
  members_floor?: boolean;
  independent?: number;
  /** The wallets the card behind `independent` was over. */
  card_n?: number;
  venue?: string;
  cat: "dormant" | "good" | "confluence" | "win" | "other";
  tier: "top" | "high" | "normal";
  good: boolean | null;
  good_n: number | null;
  dormant: boolean;
  title: string;
  subtitle?: string | null;
  outcome?: PulseOutcome;
}

/** `n` null = not known (the roster could not be read): no count drawn. */
export interface PulseCat { key: string; label: string; n: number | null }

export interface PulsePage {
  ok: boolean;
  events: PulseEvent[];
  seq: number;
  cat: string;
  cats: PulseCat[];
  today: { from: number; complete: boolean; events: number; wins: number; top: number };
  ring: { size: number; max: number; boot: number };
  warm: { ok: boolean | null; why: string | null; events: number; truncated: boolean;
          covered_from: number | null; retry_at?: number | null };
  good_known: boolean;
  good_error: string | null;
  outcome_error: string | null;
  generated_at: number;
}

// An event's identity is (boot, id), and the page's merge of the read with
// the stream is pure: both live in `pulsefeed.ts` (a test runs it).
export { feed, forgetOtherBoots, inCat, pulseKey, remember } from "./pulsefeed";

const QUIET_FOR_MS = 3 * 15_000 + 5_000;   // three missed beats

/**
 * Open the live stream and hand each event to `onEvent`, stamped with the
 * server boot it came from. `fresh` is true for an event published after
 * this page opened -- the backlog a connect replays is not news, so it
 * never chimes. `onBoot` is called when the server answering is a NEW
 * process (a deploy restarted it): its ids start again at 1, so the page
 * forgets every id it holds from the old one, and `after` is dropped (the
 * request also names its boot, so the server ignores an `after` from
 * another process).
 */
export function usePulseStream(
  onEvent: (e: PulseEvent, fresh: boolean) => void,
  onBoot?: (boot: number) => void,
): { state: LiveState; heardAt: number | null; boot: number | null } {
  const [state, setState] = useState<LiveState>("connecting");
  const [heardAt, setHeardAt] = useState<number | null>(null);
  const [bootSeen, setBootSeen] = useState<number | null>(null);
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const booted = useRef(onBoot);
  booted.current = onBoot;

  useEffect(() => {
    let stopped = false;
    let ctrl: AbortController | null = null;
    let timer = 0;
    let tries = 0;
    let after: number | null = null;
    let boot: number | null = null;
    let heard = Date.now();
    const opened = Date.now();

    const later = (ms: number) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(run, ms);
    };

    async function run() {
      if (stopped) return;
      ctrl = new AbortController();
      setState(tries ? "retrying" : "connecting");
      try {
        const q = new URLSearchParams();
        if (after !== null) q.set("after", String(after));
        if (after !== null && boot !== null) q.set("boot", String(boot));
        const qs = q.toString();
        const res = await fetch(
          `/admin/api/pulse/stream${qs ? `?${qs}` : ""}`,
          { headers: { Authorization: `Bearer ${getToken()}` },
            signal: ctrl.signal, cache: "no-store" });
        if (res.status === 429) {          // every stream slot is taken
          setState("busy");
          later(60_000);
          return;
        }
        if (res.status === 401 || res.status === 503 || res.status === 404) {
          // The page's own read reports a 401 to the gate; an older server
          // has no stream. Either way the slow refresh carries the page.
          setState("closed");
          return;
        }
        if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
        const reader = res.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          let nl = buf.indexOf("\n");
          while (nl >= 0) {
            const line = buf.slice(0, nl).trim();
            buf = buf.slice(nl + 1);
            nl = buf.indexOf("\n");
            if (!line) continue;
            let msg: { type?: string; seq?: number; boot?: number; event?: PulseEvent };
            try {
              msg = JSON.parse(line);
            } catch {
              continue;
            }
            heard = Date.now();
            setHeardAt(heard);
            if (msg.type === "hello") {
              tries = 0;
              setState("live");
              const b = typeof msg.boot === "number" ? msg.boot : null;
              if (b !== null && boot !== null && b !== boot) {
                // A new process: every id this page holds names a different
                // event there, and the old `after` would hide its first ones.
                after = null;
                booted.current?.(b);
              }
              if (b !== null) {
                boot = b;
                setBootSeen(b);
              }
              if (after === null && typeof msg.seq === "number") after = msg.seq;
            } else if (msg.type === "event" && msg.event) {
              const e: PulseEvent = { ...msg.event, boot };
              if (e.id > 0) after = Math.max(after ?? 0, e.id);
              handler.current(e, e.ts * 1000 >= opened - 10_000);
            }
          }
        }
        // `bye` (the stream recycles itself) or the server closed it.
        if (!stopped) later(400);
      } catch {
        if (stopped) return;
        tries += 1;
        setState("retrying");
        later(Math.min(30_000, 1000 * 2 ** Math.min(tries, 5)));
      }
    }

    // A connection that went silent (a proxy holding it open, a laptop
    // that slept) is reopened rather than trusted.
    const watchdog = window.setInterval(() => {
      if (!stopped && ctrl && Date.now() - heard > QUIET_FOR_MS) {
        heard = Date.now();
        ctrl.abort();
      }
    }, 5_000);

    void run();
    return () => {
      stopped = true;
      ctrl?.abort();
      window.clearTimeout(timer);
      window.clearInterval(watchdog);
    };
  }, []);

  return { state, heardAt, boot: bootSeen };
}

// ------------------------------------------------- the opt-in alerts ------

export const SOUND_KEY = "raytrack.pulse.sound";
export const NOTIFY_KEY = "raytrack.pulse.notify";

/** A remembered on/off, OFF by default. Storage that throws (private
 *  mode) forgets the choice and keeps the page working. */
export function usePref(key: string): [boolean, (v: boolean) => void] {
  const [on, setOn] = useState<boolean>(() => {
    try {
      return localStorage.getItem(key) === "1";
    } catch {
      return false;
    }
  });
  const set = (v: boolean) => {
    setOn(v);
    try {
      localStorage.setItem(key, v ? "1" : "0");
    } catch {
      /* not remembered; still applied */
    }
  };
  return [on, set];
}

let audio: AudioContext | null = null;

/** Two short soft tones. WebAudio, no asset; silent where it cannot play. */
export function chime(): void {
  try {
    const Ctx = window.AudioContext
      ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctx) return;
    audio = audio ?? new Ctx();
    void audio.resume?.();
    const t = audio.currentTime;
    [880, 1320].forEach((hz, i) => {
      const o = audio!.createOscillator();
      const g = audio!.createGain();
      o.type = "sine";
      o.frequency.value = hz;
      const at = t + i * 0.11;
      g.gain.setValueAtTime(0.0001, at);
      g.gain.exponentialRampToValueAtTime(0.07, at + 0.015);
      g.gain.exponentialRampToValueAtTime(0.0001, at + 0.16);
      o.connect(g).connect(audio!.destination);
      o.start(at);
      o.stop(at + 0.18);
    });
  } catch {
    /* no audio here */
  }
}

/** Ask once, from the press that switched it on. */
export async function askNotify(): Promise<boolean> {
  try {
    if (!("Notification" in window)) return false;
    if (Notification.permission === "granted") return true;
    if (Notification.permission === "denied") return false;
    return (await Notification.requestPermission()) === "granted";
  } catch {
    return false;
  }
}

export function notifyAllowed(): boolean {
  try {
    return "Notification" in window && Notification.permission === "granted";
  } catch {
    return false;
  }
}

/** One desktop notification for a top event, tagged so it is never shown
 *  twice. The body says only what the card says. */
export function desktop(e: PulseEvent, body: string): void {
  try {
    if (!notifyAllowed()) return;
    const n = new Notification(e.title, {
      body, tag: `raytrack-pulse-${pulseKey(e)}`, silent: true });
    n.onclick = () => {
      window.focus();
      n.close();
    };
  } catch {
    /* not allowed here */
  }
}
