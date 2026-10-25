// Motion, and the one switch that turns it off.
//
// Small pieces, all transform/opacity, none on a table row:
//
//   useReveal       a panel, card or metric group fades up the first time it
//                   enters the viewport. ONE IntersectionObserver for the
//                   whole app, every element unobserved the moment it is
//                   shown, and nothing measured on the main thread.
//   useScrollFade   a tab strip that is wider than its box scrolls sideways
//                   and fades the edge that has more, instead of wrapping to
//                   three lines or cutting a tab off at the viewport.
//   useSwap         a tab or segmented strip whose value changed: the lit
//                   marker glides to the new segment and what the strip
//                   controls fades in once it has landed (the 2026-10-14
//                   UX brief's motion pass); one app-wide listener gives a
//                   strip a page wrote by hand the same.
//   usePresence     an overlay that owns its mount leaves the way it came;
//   useLeave        a modal its OPENER mounts does the same before onClose.
//   scrollBehavior  "smooth" unless the viewer asked for no motion.
//
// `prefers-reduced-motion: reduce` disables every one of them, here AND in
// `styles.css` (the global guard at the end of the file). The audit found
// three places that ignored it -- the loading pulse, the linked stat's lift
// and the wallet page's smooth section jump -- because each one decided for
// itself; this file is where that decision lives now.

import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

/** THE MOTION SETTING (owner, 2026-10-25: "it feels static ... literally 0
 *  animations"). `full` animates whatever the OS says -- the default, since
 *  a Windows "show animations" switch turned every transition in the app
 *  off; `system` follows `prefers-reduced-motion`; `reduced` stills it all.
 *  Lives on <html> as `data-motion` (index.html sets it before first
 *  paint; the stylesheet's guards read it). */
export type MotionPref = "system" | "full" | "reduced";
export const MOTION_KEY = "raytrack.motion";
const MOTION_PREFS: readonly MotionPref[] = ["system", "full", "reduced"];
const motionListeners = new Set<() => void>();

export function readMotionPref(): MotionPref {
  try {
    const raw = localStorage.getItem(MOTION_KEY) as MotionPref | null;
    return raw && MOTION_PREFS.includes(raw) ? raw : "full";
  } catch {
    return "full";
  }
}

export function setMotionPref(next: MotionPref) {
  try { localStorage.setItem(MOTION_KEY, next); } catch { /* private mode: this tab only */ }
  document.documentElement.setAttribute("data-motion", next);
  motionListeners.forEach((l) => l());
}

/** The Settings control's reader: one store, re-rendered on a change. */
export function useMotionPref(): [MotionPref, (next: MotionPref) => void] {
  const pref = useSyncExternalStore((cb) => {
    motionListeners.add(cb);
    return () => { motionListeners.delete(cb); };
  }, readMotionPref, () => "full" as MotionPref);
  return [pref, setMotionPref];
}

/** True when motion is off: the setting says `reduced`, or it says
 *  `system` and the viewer asked the OS for less. Read per call, so a
 *  change of setting applies to the next thing that moves. */
export function reducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  const pref = document.documentElement.getAttribute("data-motion");
  if (pref === "full") return false;
  if (pref === "reduced") return true;
  return !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

/** For `scrollIntoView` / `scrollTo`: a jump, not a glide, under reduced
 *  motion. The wallet page's section links glided regardless. */
export function scrollBehavior(): ScrollBehavior {
  return reducedMotion() ? "auto" : "smooth";
}

/** Scroll `el` into view BELOW the sticky top bar, whose bottom edge is
 *  MEASURED now into `--stuck-top` (the element's `scroll-margin-top` reads
 *  it): one row on a desktop, two on a phone -- a copied 72px left a jump's
 *  title under the phone's taller bar (the Track D re-review, N6). The same
 *  rule as Discovery's `jumpTo`; Tracked Alerts' "Show failed cards" uses
 *  this one. */
export function jumpBelowBar(el: HTMLElement | null, block: ScrollLogicalPosition = "start") {
  if (!el) return;
  const bar = Math.max(0, document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0);
  el.style.setProperty("--stuck-top", `${Math.round(bar)}px`);
  el.scrollIntoView({ behavior: scrollBehavior(), block });
}

/** A motion token (`--dur-*`) in milliseconds, for motion written in script
 *  (Web Animations). Read from `:root` at the moment it is used, so editing
 *  the token in styles.css moves the script's motion too -- a second copy of
 *  "160" here would drift from the stylesheet's. The fallback is only for a
 *  value the browser cannot read. */
export function motionMs(token: string, fallback: number): number {
  if (typeof document === "undefined") return fallback;
  const raw = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
  const n = parseFloat(raw);
  if (!Number.isFinite(n)) return fallback;
  if (raw.endsWith("ms")) return n;
  return raw.endsWith("s") ? n * 1000 : fallback;
}

/** The stylesheet's entrance curve (`--ease-out`), for the same reason. */
export function motionEase(): string {
  if (typeof document === "undefined") return "ease-out";
  return getComputedStyle(document.documentElement).getPropertyValue("--ease-out").trim()
    || "ease-out";
}

// ----------------------------------------------------------------- reveal --

// The longest stagger. Six steps of 40ms: a row of five instruments arrives
// as a ripple, and a page of twenty panels does not make the last one wait
// most of a second to be readable.
const STAGGER_MS = 40;
const STAGGER_MAX = 6;

let io: IntersectionObserver | null = null;

function observer(): IntersectionObserver {
  if (io) return io;
  io = new IntersectionObserver((entries) => {
    // Stagger in READING order among the elements that arrived together,
    // not in the order the observer happened to list them.
    const shown = entries
      .filter((e) => e.isIntersecting)
      .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top
                   || a.boundingClientRect.left - b.boundingClientRect.left);
    shown.forEach((e, i) => {
      const el = e.target as HTMLElement;
      io?.unobserve(el);
      el.style.setProperty("--reveal-delay",
                           `${Math.min(i, STAGGER_MAX) * STAGGER_MS}ms`);
      el.dataset.reveal = "in";
      // The attribute goes once the animation has run, so a later
      // `display: none` -> block (a folded section reopened) does not
      // replay it. `target === el`: a child's animation bubbles here too.
      const done = (ev: AnimationEvent) => {
        if (ev.target !== el) return;
        el.removeEventListener("animationend", done);
        delete el.dataset.reveal;
        el.style.removeProperty("--reveal-delay");
      };
      el.addEventListener("animationend", done);
    });
  }, { rootMargin: "0px 0px -4% 0px", threshold: 0.01 });
  return io;
}

/**
 * Fade an element up the first time it scrolls into view.
 *
 * For cards, panels, sections and metric groups -- NEVER a table row or an
 * item of a long list: a hundred rows each animating is the jank this exists
 * to avoid, and a row that fades in reads as a row that just changed.
 *
 * The element is hidden by the `data-reveal="wait"` attribute, written in
 * the ref callback -- during commit, before the browser paints -- so an
 * element already on screen never flashes visible-hidden-visible. A data
 * attribute rather than a class because React rewrites `className` on any
 * re-render that changes it and would wipe a class added here.
 */
export function useReveal<T extends HTMLElement = HTMLElement>(): (el: T | null) => void {
  const held = useRef<T | null>(null);
  return useCallback((el: T | null) => {
    const prev = held.current;
    if (prev && prev !== el && io) io.unobserve(prev);
    held.current = el;
    if (!el || el.dataset.reveal) return;
    if (reducedMotion() || typeof IntersectionObserver === "undefined") return;
    el.dataset.reveal = "wait";
    observer().observe(el);
    scheduleSafety();
  }, []);
}

// THE SAFETY NET. `data-reveal="wait"` is `opacity: 0`, so an element the
// observer never reports would stay INVISIBLE -- its text in the DOM and
// nothing on screen. Measured in a hidden browser pane: all 18 sections of a
// wallet page stayed at opacity 0, because no callback is delivered to a
// hidden document. In a visible tab the observer does fire; this exists so
// that "missed one callback" can never mean "the page is blank".
//
// ONE shared timer, not one per element, and it only reveals what is ON
// SCREEN in a VISIBLE document -- so content below the fold still fades in
// when scrolled to, and a background tab is left for the observer to handle
// when it is shown again.
const SAFETY_MS = 900;
let safetyTimer: number | null = null;

function revealIfOnScreen(): void {
  safetyTimer = null;
  if (typeof document === "undefined" || document.visibilityState !== "visible") return;
  const h = window.innerHeight || document.documentElement.clientHeight;
  document.querySelectorAll<HTMLElement>('[data-reveal="wait"]').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.bottom > 0 && r.top < h) {
      io?.unobserve(el);
      el.dataset.reveal = "in";
    }
  });
}

function scheduleSafety(): void {
  if (safetyTimer !== null || typeof window === "undefined") return;
  safetyTimer = window.setTimeout(revealIfOnScreen, SAFETY_MS);
}

if (typeof document !== "undefined") {
  // A tab brought back to the front gets the same check, after the observer
  // has had its chance.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") scheduleSafety();
  });
}

// ------------------------------------------------------------ scroll fade --

function fadeOf(el: HTMLElement): string {
  const max = el.scrollWidth - el.clientWidth;
  if (max <= 1) return "";
  const at = el.scrollLeft;
  if (at <= 1) return "end";
  if (at >= max - 1) return "start";
  return "both";
}

/**
 * A horizontally scrolling strip says which side has more.
 *
 * Writes `data-fade` = end | start | both (or removes it) on scroll and on
 * resize; `styles.css` turns that into an edge mask. Nothing is measured
 * unless the strip scrolled or changed size, and a strip that fits carries
 * no attribute at all.
 */
export function useScrollFade<T extends HTMLElement = HTMLElement>(): (el: T | null) => void {
  const cleanup = useRef<(() => void) | null>(null);
  return useCallback((el: T | null) => {
    cleanup.current?.();
    cleanup.current = null;
    if (!el) return;
    const apply = () => {
      const f = fadeOf(el);
      if (f) el.dataset.fade = f;
      else delete el.dataset.fade;
    };
    // The LIT tab starts in view. At 375 a workspace strip opened on its
    // sixth tab showed the first four and none of them was the page the
    // operator was on. Scrolls the strip only, never the page.
    const lit = el.querySelector<HTMLElement>(".active");
    if (lit && el.scrollWidth > el.clientWidth) {
      const box = el.getBoundingClientRect();
      const at = lit.getBoundingClientRect();
      el.scrollLeft += (at.left - box.left) - (box.width - at.width) / 2;
    }
    apply();
    el.addEventListener("scroll", apply, { passive: true });
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(apply);
    ro?.observe(el);
    // AND WHAT IT HOLDS. A table wrap keeps its width while the table inside
    // grows a column or a page of wider rows; observing the wrap alone left
    // the fade saying "fits" over a table that had started to scroll.
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    cleanup.current = () => {
      el.removeEventListener("scroll", apply);
      ro?.disconnect();
    };
  }, []);
}

// ------------------------------------------------------------------- swap --

// Where the walk for "what this strip controls" stops: a page, a tab body
// that animates itself, a panel (a filter in one panel never fades the
// next), and every overlay.
const SWAP_STOP = ".route-view, .tab-view, .panel, .peek, .tw-modal, .palette, main, body";
// A page of twenty panels does not fade twenty panels.
const SWAP_MAX = 8;
// A follower still WAITING FOR ITS READ: the shared skeleton (`.skel` and
// its `.skel-row`s, a SummaryTile's figure) or a panel's "loading…" pill.
// The review (2026-10-15, L1): on Good wallets with 900ms of latency,
// 30D -> 60D faded the panel while it said "loading…", and when the 60D
// rows landed nothing moved -- the real change snapped in. The fade now
// waits for whatever replaces the placeholder.
const PENDING = ".skel, .skel-row, .fresh.loading";
// How long it waits. Nothing is hidden while it does -- the wait only
// decides whether the arrival is animated -- so a read slower than this
// simply lands without a fade.
const SWAP_WAIT_MS = 8000;
const noop = () => {};

/** A parent that lays its children out SIDE BY SIDE: a filter band, a
 *  toolbar, a chip row. A strip's siblings there are other controls, not
 *  what it controls, so the walk climbs past it. */
function isRow(el: HTMLElement): boolean {
  const cs = getComputedStyle(el);
  if (cs.display.startsWith("inline")) return true;
  if (cs.display.includes("flex")) return !cs.flexDirection.startsWith("column");
  if (cs.display.includes("grid")) {
    return cs.gridTemplateColumns.trim().split(/\s+/).length > 1;
  }
  return false;
}

/** What a tab or segmented strip controls: the content that FOLLOWS it in
 *  the first flow container above it (a page body, a panel body). Read from
 *  the DOM, so no page had to be edited to get the fade, and nothing past a
 *  panel's edge or a page's is ever touched. */
function followers(strip: HTMLElement): HTMLElement[] {
  let el: HTMLElement = strip;
  for (let depth = 0; depth < 10; depth++) {
    if (el.matches(SWAP_STOP)) return [];
    const parent = el.parentElement;
    if (!parent) return [];
    if (!isRow(parent)) {
      const out: HTMLElement[] = [];
      for (let s = el.nextElementSibling; s && out.length < SWAP_MAX;
           s = s.nextElementSibling) {
        // A keyed `.tab-view` fades itself; a `data-reveal` element is
        // still waiting for (or playing) its own entrance, and an opacity
        // animation would show it early and then hide it again.
        if (s instanceof HTMLElement && !s.matches(".tab-view, [data-reveal]")) out.push(s);
      }
      if (out.length) return out;
    }
    el = parent;
  }
  return [];
}

function isPending(els: HTMLElement[]): boolean {
  return els.some((f) => f.matches(PENDING) || f.querySelector(PENDING) !== null);
}

/** The followers that are on screen fade in -- by opacity only: a
 *  transform would make one the containing block of a fixed popover inside
 *  it, the reason `.tab-view` is opacity-only. A fade nobody sees is work
 *  for nothing. */
function fadeIn(els: HTMLElement[]): void {
  const h = window.innerHeight || document.documentElement.clientHeight;
  const ms = motionMs("--dur-base", 160);
  const ease = motionEase();
  for (const f of els) {
    const r = f.getBoundingClientRect();
    if (!r.height || r.bottom < 0 || r.top > h) continue;
    f.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms, easing: ease });
  }
}

/** What `strip` controls fades in: at once when it is already drawn (a
 *  cached read, a local filter), else when its read ANSWERS -- the first
 *  DOM change after which no follower is pending. Watched by one
 *  MutationObserver on the followers' parent, delivered after React's
 *  commit and before paint, so the rows never flash in at full strength.
 *  Returns the cancel: a newer change, or the strip unmounting, drops a
 *  wait that has not landed yet. */
function fadeFollowers(strip: HTMLElement): () => void {
  const now = followers(strip);
  if (!now.length) return noop;
  if (!isPending(now)) {
    fadeIn(now);
    return noop;
  }
  const scope = now[0].parentElement;
  if (!scope) return noop;
  let timer = 0;
  let watch: MutationObserver | null = null;
  const stop = () => {
    watch?.disconnect();
    watch = null;
    window.clearTimeout(timer);
  };
  watch = new MutationObserver(() => {
    const next = strip.isConnected ? followers(strip) : [];
    if (next.length && isPending(next)) return;
    stop();
    fadeIn(next);
  });
  watch.observe(scope, { childList: true, subtree: true });
  timer = window.setTimeout(stop, SWAP_WAIT_MS);
  return stop;
}

/** The glide in flight on each strip (its stop), so a second change ends
 *  the first. */
const gliding = new WeakMap<HTMLElement, () => void>();

/** The strip's own marker comes back with transitions held off, so it lands
 *  at once under the ghost: removing the hold and the transition-off rule in
 *  one style change would START a 120ms fade-in of the marker after the
 *  ghost had gone (a blink). Reading a computed value flushes the change. */
function settle(strip: HTMLElement, to: HTMLElement): void {
  strip.dataset.gliding = "settle";
  void getComputedStyle(to).getPropertyValue("background-color");
  delete strip.dataset.gliding;
}

/** The lit marker glides from the segment that WAS lit to the one that is.
 *  A ghost of the marker (`.glide`, painted from the same tokens as the lit
 *  segment) is placed over the old one and moved onto the new one with
 *  transforms; while it travels the strip carries `data-gliding="on"`,
 *  which holds the segments' own markers back so the two never paint at
 *  once. Nothing depends on the ghost: without it the segments are lit
 *  exactly as before.
 *
 *  THREE SLICES, never one scaled box (the review, 2026-10-15, L6). One box
 *  reached the new width with `scale(sx, 1)`, and at sx ~2 ("All" ->
 *  "Watching") its 1px side edges and its radius stretched to ~2px while it
 *  moved. Now the two caps carry the radius and the side edges and only
 *  ever TRANSLATE; the middle carries only the top and bottom edges, which
 *  a horizontal scale leaves 1px tall. Each joint interpolates linearly
 *  between the same two end points on both sides, so the slices stay
 *  joined the whole way. */
function glide(strip: HTMLElement, from: HTMLElement, to: HTMLElement): void {
  if (from === to || !from.isConnected || from.parentElement !== strip
      || to.parentElement !== strip || !from.offsetWidth || !to.offsetWidth) return;
  gliding.get(strip)?.();
  strip.querySelectorAll(":scope > .glide").forEach((g) => g.remove());
  const w0 = from.offsetWidth;
  const w1 = to.offsetWidth;
  // A cap is as wide as the marker's corner, and never so wide that the
  // middle has nothing left to scale.
  const radius = parseFloat(getComputedStyle(to).borderTopLeftRadius) || 0;
  const cap = Math.max(0, Math.min(radius, Math.floor((Math.min(w0, w1) - 2) / 2)));
  const ghost = document.createElement("span");
  ghost.className = "glide";
  ghost.setAttribute("aria-hidden", "true");
  // offset* are in the strip's own coordinates (it is the positioned
  // parent), which is also where an absolute child of a scrolling strip
  // lives -- so a strip scrolled sideways glides correctly.
  ghost.style.left = `${from.offsetLeft}px`;
  ghost.style.top = `${from.offsetTop}px`;
  ghost.style.width = `${w0}px`;
  ghost.style.height = `${from.offsetHeight}px`;
  const slice = (left: number, width: number): HTMLElement => {
    const s = document.createElement("i");
    s.style.left = `${left}px`;
    s.style.width = `${width}px`;
    ghost.appendChild(s);
    return s;
  };
  const head = slice(0, cap);
  const body = slice(cap, w0 - 2 * cap);
  const tail = slice(w0 - cap, cap);
  const dx = to.offsetLeft - from.offsetLeft;
  const dy = to.offsetTop - from.offsetTop;
  const sx = (w1 - 2 * cap) / (w0 - 2 * cap);
  strip.appendChild(ghost);
  strip.dataset.gliding = "on";
  const opts: KeyframeAnimationOptions = {
    duration: motionMs("--dur-base", 160), easing: motionEase(), fill: "forwards" };
  const move = (el: HTMLElement, end: string) =>
    el.animate([{ transform: "none" }, { transform: end }], opts);
  const runs = [
    move(head, `translate(${dx}px, ${dy}px)`),
    move(body, `translate(${dx}px, ${dy}px) scale(${sx}, 1)`),
    move(tail, `translate(${dx + w1 - w0}px, ${dy}px)`),
  ];
  const stop = () => runs.forEach((r) => r.cancel());
  gliding.set(strip, stop);
  const done = () => {
    if (gliding.get(strip) === stop) {
      gliding.delete(strip);
      settle(strip, to);
    }
    ghost.remove();
  };
  runs[1].onfinish = done;
  runs[1].oncancel = done;
}

/**
 * Motion for a strip whose VALUE changes: Tabs, Segmented, the workspace
 * strip. Returns a ref for the strip element (whose lit child is `.active`).
 *
 * After a change -- never on the first render, never on a poll that kept
 * the value -- the lit marker glides to the new segment and, with `fade`,
 * the content the strip controls fades in (`fadeFollowers`: opacity only,
 * and when the new content is THERE -- a read still loading is waited
 * for). Runs in a layout effect, after the new content is in the DOM and
 * before it is painted, so nothing waits for the motion and nothing
 * flashes in at full strength first. Nothing at all under reduced motion.
 * The strip is marked `data-swap`, so the app-wide listener for strips a
 * page wrote by hand leaves it to this hook.
 */
export function useSwap<T extends HTMLElement = HTMLElement>(
  value: unknown, { fade = true }: { fade?: boolean } = {},
): (el: T | null) => void {
  const strip = useRef<T | null>(null);
  const lit = useRef<HTMLElement | null>(null);
  const seen = useRef<{ v: unknown } | null>(null);
  useLayoutEffect(() => {
    const el = strip.current;
    const now = el?.querySelector<HTMLElement>(":scope > .active") ?? null;
    const was = lit.current;
    const changed = seen.current !== null && !Object.is(seen.current.v, value);
    seen.current = { v: value };
    lit.current = now;
    if (!changed || !el || reducedMotion()) return;
    if (was && now) glide(el, was, now);
    if (!fade) return;
    // The cleanup drops a fade still waiting for its read when the value
    // changes again, or the strip goes.
    return fadeFollowers(el);
  }, [value, fade]);
  return useCallback((el: T | null) => {
    strip.current = el;
    if (el) el.dataset.swap = "";
  }, []);
}

// ------------------------------------------------- hand-written strips --

// A `.tabs` strip a page writes by hand (Candidates, Dormant, Watchers, the
// Wallets views, the wallet page's sections) never calls `useSwap`, so its
// lit segment snapped while a Segmented beside it glided (the review,
// 2026-10-15, L4). ONE listener for the whole app: a click on a button of
// such a strip watches that strip for the class change the click causes
// (React commits it in the same task, so `WATCH_MS` is only a bound) and
// gives it the same glide and fade -- no page edited. A strip that calls
// useSwap carries `data-swap` and is left to the hook.
const WATCH_MS = 1000;
const watching = new WeakMap<HTMLElement, () => void>();

function watchStrip(strip: HTMLElement): void {
  watching.get(strip)?.();
  const was = strip.querySelector<HTMLElement>(":scope > .active");
  let timer = 0;
  let unfade = noop;
  const seen = new MutationObserver(() => {
    const now = strip.querySelector<HTMLElement>(":scope > .active");
    if (!now || now === was) return;
    off();
    if (was) glide(strip, was, now);
    unfade = fadeFollowers(strip);
  });
  const off = () => {
    seen.disconnect();
    window.clearTimeout(timer);
  };
  watching.set(strip, () => {
    off();
    unfade();
  });
  seen.observe(strip, { childList: true, subtree: true, attributes: true,
                        attributeFilter: ["class"] });
  timer = window.setTimeout(off, WATCH_MS);
}

if (typeof document !== "undefined") {
  document.addEventListener("click", (e) => {
    if (!(e.target instanceof Element) || reducedMotion()) return;
    const strip = e.target.closest("button")?.parentElement;
    if (!strip || !strip.classList.contains("tabs") || "swap" in strip.dataset) return;
    watchStrip(strip);
  }, true);
}

// --------------------------------------------------------------- presence --

/** How long an overlay takes to leave: `--dur-fast`, which the `*-out`
 *  keyframes in styles.css play over; quicker than the entrance, so closing
 *  never feels like waiting. A constant (not `motionMs`) because it is a
 *  default parameter read at render; a test holds it to the token. */
export const EXIT_MS = 160;

/**
 * Keep an overlay mounted long enough to leave.
 *
 * The quick view and the palette unmounted the instant they closed while
 * arriving with a slide: an entrance with no exit reads as a glitch. When
 * `open` turns false this keeps `mounted` for `EXIT_MS` with `closing` set
 * (the component writes `data-closing`, the CSS plays the exit), then lets
 * go. Under reduced motion it lets go at once. One timer per closing, none
 * while open or shut.
 */
export function usePresence(open: boolean, ms: number = EXIT_MS): {
  mounted: boolean; closing: boolean;
} {
  const [mounted, setMounted] = useState(open);
  // Opening is immediate, in the same render (React's derived-state form).
  if (open && !mounted) setMounted(true);
  useEffect(() => {
    if (open || !mounted) return;
    if (reducedMotion()) {
      setMounted(false);
      return;
    }
    const t = window.setTimeout(() => setMounted(false), ms);
    return () => window.clearTimeout(t);
  }, [open, mounted, ms]);
  return { mounted: open || mounted, closing: !open && mounted };
}

/**
 * The same exit for a modal its OPENER mounts (`{open && <Modal onClose>}`),
 * which `usePresence` cannot reach: the opener unmounts it the moment
 * `onClose` runs. `leave()` sets `leaving` (the modal writes
 * `data-closing`, the CSS plays the exit) and calls `onClose` after
 * `EXIT_MS`; at once under reduced motion. A second press while leaving is
 * ignored. The Track modal had this inline and the roster dialog, the same
 * shell, vanished mid-frame -- one hook now, so the two cannot drift.
 */
export function useLeave(onClose: () => void, ms: number = EXIT_MS): {
  leaving: boolean; leave: () => void;
} {
  const [leaving, setLeaving] = useState(false);
  const timer = useRef<number | null>(null);
  const finish = useRef(onClose);
  finish.current = onClose;
  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);
  const leave = useCallback(() => {
    if (timer.current !== null) return;
    if (reducedMotion()) {
      finish.current();
      return;
    }
    setLeaving(true);
    timer.current = window.setTimeout(() => finish.current(), ms);
  }, [ms]);
  return { leaving, leave };
}

// --------------------------------------------------------------- live kit --
//
// The pieces a LIVE page is made of (the next-level brief, 2026-10-21: "it
// should feel like a trading terminal"), shared by every page that moves:
//
//   useTicker     a figure COUNTS to its new value instead of jumping
//                 (`--dur-tick`, ease-out); a hidden tab jumps, since rAF
//                 never fires there
//   useFlash      true for one `--dur-flash` after a value CHANGES -- never
//                 on mount, so a reload does not flash every figure
//   useArrivals   which keyed items arrived AFTER the first answer, so only
//                 those slide in: a refresh or a remount never replays the
//                 whole list
//
// Their components -- `Ticker`, `Flash`, `LiveDot` -- are in
// components/Live.tsx. Every one obeys the reduced-motion switch: the figure
// jumps, nothing flashes, nothing slides (and the stylesheet's global guard
// stops the keyframes as well).

/** The number to DRAW for `target`: a tween from the last drawn value. */
export function useTicker(target: number | null | undefined, ms?: number): number | null {
  const [shown, setShown] = useState<number | null>(target ?? null);
  const from = useRef<number | null>(target ?? null);
  useEffect(() => {
    if (target === null || target === undefined || !Number.isFinite(target)) {
      from.current = null;
      setShown(null);
      return;
    }
    const start = from.current;
    if (start === null || start === target || reducedMotion()
        || (typeof document !== "undefined" && document.hidden)) {
      from.current = target;
      setShown(target);
      return;
    }
    const dur = ms ?? motionMs("--dur-tick", 600);
    const t0 = performance.now();
    let raf = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / dur);
      const v = start + (target - start) * (1 - Math.pow(1 - k, 3));
      from.current = k < 1 ? v : target;
      setShown(k < 1 ? v : target);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, ms]);
  return shown;
}

/** True for one flash after `value` changes (not on the first render). */
export function useFlash(value: unknown, ms?: number): boolean {
  const [on, setOn] = useState(false);
  const prev = useRef<{ v: unknown } | null>(null);
  useEffect(() => {
    if (prev.current === null) {
      prev.current = { v: value };
      return;
    }
    if (Object.is(prev.current.v, value)) return;
    prev.current = { v: value };
    if (reducedMotion()) return;
    setOn(true);
    const t = window.setTimeout(() => setOn(false), ms ?? motionMs("--dur-flash", 900));
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return on;
}

/**
 * `isNew(id)`: did this item arrive after the list's first answer? Pass
 * `ready` once the first answer is in, so an empty first answer still
 * counts as the baseline and the first live item slides in. A changed
 * `scope` (a filter) takes a new baseline: rows a filter reveals did not
 * ARRIVE. Items keep their flag for the life of the page; the CSS entrance
 * plays once, on the element's mount.
 */
export function useArrivals(ids: readonly (string | number)[], ready: boolean,
                            scope: string = ""): (id: string | number) => boolean {
  const seen = useRef<Set<string | number> | null>(null);
  const fresh = useRef<Set<string | number>>(new Set());
  const was = useRef(scope);
  if (was.current !== scope) {
    was.current = scope;
    seen.current = null;
    fresh.current = new Set();
  }
  if (ready && seen.current === null) {
    seen.current = new Set(ids);
  } else if (seen.current !== null) {
    for (const id of ids) {
      if (!seen.current.has(id)) {
        seen.current.add(id);
        fresh.current.add(id);
      }
    }
    if (fresh.current.size > 2000) fresh.current.clear();
  }
  return useCallback((id: string | number) => fresh.current.has(id), []);
}
