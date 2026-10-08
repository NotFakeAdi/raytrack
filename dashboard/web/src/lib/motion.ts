// Motion, and the one switch that turns it off.
//
// Three small pieces, all transform/opacity, none on a table row:
//
//   useReveal       a panel, card or metric group fades up the first time it
//                   enters the viewport. ONE IntersectionObserver for the
//                   whole app, every element unobserved the moment it is
//                   shown, and nothing measured on the main thread.
//   useScrollFade   a tab strip that is wider than its box scrolls sideways
//                   and fades the edge that has more, instead of wrapping to
//                   three lines or cutting a tab off at the viewport.
//   scrollBehavior  "smooth" unless the viewer asked for no motion.
//
// `prefers-reduced-motion: reduce` disables every one of them, here AND in
// `styles.css` (the global guard at the end of the file). The audit found
// three places that ignored it -- the loading pulse, the linked stat's lift
// and the wallet page's smooth section jump -- because each one decided for
// itself; this file is where that decision lives now.

import { useCallback, useEffect, useRef, useState } from "react";

/** True when the viewer asked the OS for less motion. Read per call, so a
 *  change of setting applies to the next thing that moves. */
export function reducedMotion(): boolean {
  return typeof window !== "undefined"
    && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

/** For `scrollIntoView` / `scrollTo`: a jump, not a glide, under reduced
 *  motion. The wallet page's section links glided regardless. */
export function scrollBehavior(): ScrollBehavior {
  return reducedMotion() ? "auto" : "smooth";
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

// --------------------------------------------------------------- presence --

/** How long an overlay takes to leave. Matches the `*-out` keyframes in
 *  styles.css (0.12s); quicker than the entrance, so closing never feels
 *  like waiting. */
export const EXIT_MS = 120;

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
