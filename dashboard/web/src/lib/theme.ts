// The display theme: ONE store for the top-bar toggle, the admin menu and
// Settings, so the three can never disagree about which theme is on.
//
// The theme lives on <html> as `data-theme`, never on `.shell`: the token
// aliases in `styles.css :root` (--up, --chart-1, --chart-grid, ...) are
// resolved on the element that declares them, so an attribute on a
// descendant would leave every alias on its dark value.
//
// FIRST PAINT is not this module's job. `index.html` runs a classic inline
// script that reads the same key and sets the attribute before the
// stylesheet applies and before React mounts -- a theme decided here would
// paint dark for a frame and then flash. This store only takes over once
// the app is running: a user's choice, the OS switching while the choice is
// "system", and a second tab changing it.
//
// Persisted like every per-browser display preference here (raytrack.density,
// raytrack.nav.collapsed): localStorage, try/catch, an unknown value ignored.

import { useSyncExternalStore } from "react";

export type ThemePref = "system" | "light" | "dark";
export type Theme = "light" | "dark";
export const THEME_KEY = "raytrack.theme";
const PREFS: readonly ThemePref[] = ["system", "light", "dark"];
const LIGHT_QUERY = "(prefers-color-scheme: light)";

/** The stored choice, mirroring index.html's inline script. DARK until
 *  someone chooses (the coinquant pass, 2026-10-29: the reference is a dark
 *  site); "system" is still offered and followed live. */
export function readPref(): ThemePref {
  try {
    const raw = localStorage.getItem(THEME_KEY) as ThemePref | null;
    return raw && PREFS.includes(raw) ? raw : "dark";
  } catch {
    return "dark";
  }
}

function systemTheme(): Theme {
  try {
    return window.matchMedia?.(LIGHT_QUERY).matches ? "light" : "dark";
  } catch {
    return "dark";
  }
}

/** "system" follows the OS; dark when the OS says nothing. */
export function resolve(pref: ThemePref): Theme {
  return pref === "system" ? systemTheme() : pref;
}

let pref: ThemePref = readPref();
let theme: Theme = resolve(pref);
const listeners = new Set<() => void>();

function apply(next: Theme) {
  const d = document.documentElement;
  // A switch repaints at once. Without this every button, row and border
  // would play its own 120ms colour transition, staggered across the page.
  d.setAttribute("data-theme-switching", "");
  d.setAttribute("data-theme", next);
  d.style.colorScheme = next;
  // The browser chrome (a phone's address bar) follows the canvas, read
  // from the token itself so the colour is written once, in styles.css.
  const canvas = getComputedStyle(d).getPropertyValue("--bg").trim();
  if (canvas) document.querySelector('meta[name="theme-color"]')?.setAttribute("content", canvas);
  requestAnimationFrame(() => requestAnimationFrame(() =>
    d.removeAttribute("data-theme-switching")));
}

function update(nextPref: ThemePref) {
  const nextTheme = resolve(nextPref);
  const changed = nextTheme !== theme || nextPref !== pref;
  pref = nextPref;
  theme = nextTheme;
  if (document.documentElement.getAttribute("data-theme") !== nextTheme) apply(nextTheme);
  if (changed) listeners.forEach((l) => l());
}

/** The user's choice: remembered for this browser, applied at once. */
export function setThemePref(next: ThemePref) {
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    /* not remembered; still applied */
  }
  update(next);
}

let wired = false;
function wire() {
  if (wired || typeof window === "undefined") return;
  wired = true;
  // Normally a no-op: index.html already painted this theme. Only a page
  // served without that script (a stale cached shell) is corrected here.
  if (document.documentElement.getAttribute("data-theme") !== theme) apply(theme);
  // The OS switching light/dark is followed only while the choice is
  // "system"; an explicit choice is never overridden by it.
  try {
    window.matchMedia?.(LIGHT_QUERY).addEventListener("change", () => {
      if (pref === "system") update("system");
    });
  } catch {
    /* an old browser without the listener keeps the theme it loaded with */
  }
  // A second tab that changes the theme is followed here too.
  window.addEventListener("storage", (e) => {
    if (e.key === THEME_KEY || e.key === null) update(readPref());
  });
}
// Wired when the module loads, not on the first subscriber: the sign-in
// gate renders no theme control, and a second tab sitting on it (the token
// is per tab) kept its old theme when the first tab switched.
wire();

function subscribe(listener: () => void): () => void {
  wire();
  listeners.add(listener);
  return () => listeners.delete(listener);
}

const snapPref = () => pref;
const snapTheme = () => theme;

/** `pref` is the choice (system/light/dark); `theme` is what is painted. */
export function useTheme(): { pref: ThemePref; theme: Theme; setPref: (p: ThemePref) => void } {
  const p = useSyncExternalStore(subscribe, snapPref, snapPref);
  const t = useSyncExternalStore(subscribe, snapTheme, snapTheme);
  return { pref: p, theme: t, setPref: setThemePref };
}
