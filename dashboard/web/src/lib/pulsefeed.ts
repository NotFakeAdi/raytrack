// The Pulse's merge of what the page READ (`GET /pulse`) with what the
// stream DELIVERED since -- pure, and with no import at run time, so a test
// runs it under node (tests.py `test_review_pulse_a_restart_*`).
//
// THE TRAP IT EXISTS FOR (the adversarial review, 2026-10-21): event ids are
// the server PROCESS's counter, starting at 1 on every boot, and Railway
// restarts the process on every push. Keyed by the bare id, a Pulse tab open
// across a restart (a) counted the old process's events again as "new"
// (inflating Events today, Wins, Top events and every segment), (b) showed
// them twice -- the old live row and the new process's replayed record row --
// and (c) spread-merged a new event over the old one with the same id, so an
// unpriced buy on $ABC inherited "$31.5K bought" from a different token.
// So: every event is keyed by (boot, id); a copy from an older process than
// the read is dropped (the read replays it); and an event is REPLACED by the
// server's copy, never spread-merged (the server always sends it whole).

import type { PulseEvent, PulsePage } from "./pulse";

/** An event's identity on the page: the server boot AND its id. */
export function pulseKey(e: Pick<PulseEvent, "id" | "boot">): string {
  return `${e.boot ?? 0}:${e.id}`;
}

/** Does an event belong in a segment? The server's own rule (`_in_cat`). */
export function inCat(e: PulseEvent, cat: string): boolean {
  if (!cat || cat === "all") return true;
  if (cat === "good") return !!e.good || !!e.good_n;
  return e.cat === cat;
}

/** What the stream held, plus one event: the server's copy REPLACES whatever
 *  was held under its key, whole. Bounded (the oldest copy goes first). */
export function remember(held: Map<string, PulseEvent>, e: PulseEvent,
                         max = 300): Map<string, PulseEvent> {
  const next = new Map(held);
  const k = pulseKey(e);
  next.delete(k);                       // re-inserted: the newest is last
  next.set(k, e);
  while (next.size > max) next.delete(next.keys().next().value as string);
  return next;
}

/** A new server process answered: every copy from another boot names an
 *  event the page will read again under the new process's ids. */
export function forgetOtherBoots(held: Map<string, PulseEvent>,
                                 boot: number): Map<string, PulseEvent> {
  const next = new Map<string, PulseEvent>();
  for (const [k, e] of held) if (e.boot === boot) next.set(k, e);
  return next;
}

/**
 * The feed shown and the live events the read's counts do not include yet.
 *
 * `extra`: streamed events from the SAME process as the read with an id past
 * the read's `seq` (an id is comparable only within one boot). `rows`: the
 * read's events plus every streamed one not from an OLDER process than the
 * read (the read replays those as records, under other ids); where both hold
 * one event, the copy with the higher `rev` (a later room's card folded in on
 * the server) is kept whole, the read's copy on a tie -- only the read
 * carries the outcome, which a newer streamed copy keeps from it when its
 * price is the same one.
 */
export function feed(page: PulsePage | null, held: Map<string, PulseEvent>,
                     cat: string, max: number):
    { rows: PulseEvent[]; extra: PulseEvent[] } {
  const boot = page ? page.ring.boot : null;
  const current = (e: PulseEvent) => boot === null || (e.boot ?? 0) >= boot;
  const extra = page
    ? [...held.values()].filter((e) => e.boot === boot && e.id > 0 && e.id > page.seq)
    : [];
  const byKey = new Map<string, PulseEvent>();
  for (const e of held.values()) if (current(e) && inCat(e, cat)) byKey.set(pulseKey(e), e);
  for (const raw of page?.events ?? []) {
    const p: PulseEvent = { ...raw, boot };
    const k = pulseKey(p);
    const s = byKey.get(k);
    if (s && (s.rev ?? 0) > (p.rev ?? 0)) {
      byKey.set(k, s.ref_price === p.ref_price ? { ...s, outcome: p.outcome } : s);
    } else {
      byKey.set(k, p);
    }
  }
  const rows = [...byKey.values()]
    .sort((a, b) => b.ts - a.ts || b.id - a.id)
    .slice(0, max);
  return { rows, extra };
}
