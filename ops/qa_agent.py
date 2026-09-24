"""The local browser-QA runner.  `python -m ops.qa_agent`

§24's Mode B. Runs on the operator's PC, polls the server for a job,
drives a real browser over every route in the dashboard's own registry at
375, 768 and 1280, and posts back what it found. No inbound port, no
tunnel, no port forward: it only ever makes outbound requests, so it works
from behind any router and there is nothing on that machine to attack.

    pip install playwright && playwright install chromium
    set OPS_QA_URL=https://your-app.example
    set ADMIN_API_TOKEN=...          (read from the environment, never
                                      passed on the command line, where it
                                      would land in shell history)
    python -m ops.qa_agent --once

**It reports what it saw and never what it assumes.** Three rules the
checks below follow, and each of them exists because the opposite is the
easy thing to write:

  * A DECLARED empty state is a pass. "No alerts in the last 24 hours" is
    a page working correctly, and a check that counted characters would
    call it blank. §21's last line.
  * A finding names the ELEMENT. "Horizontal overflow" sends somebody
    scrolling; "`.row-actions` is 42px wider than the viewport at 375"
    is a fix.
  * Screenshots stay on this machine. The server gets a filename; §23
    bounds the storage by storing no bytes at all.

Nothing in this file is imported by the bot. It is a script that talks to
the admin API over HTTP like any other client.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

POLL_S = 60
NAV_TIMEOUT_MS = 20000
SETTLE_MS = 900

VIEWPORTS = ((375, 812), (768, 1024), (1280, 900))

# The measurements, as one script evaluated in the page. One round trip
# per route per width rather than a dozen: a QA pass over fifty routes at
# three widths is 150 loads, and doing twelve evaluations in each turned
# a four-minute pass into half an hour.
PROBE = r"""
() => {
  const vw = window.innerWidth;
  const out = { vw, overflow: null, wide: [], offscreen: [], blank: false,
                text: 0, h1: [], dupHeading: null, brokenImages: [],
                loading: false, errorBoundary: false, emptyState: null,
                tablesNoHead: 0, primary: false };
  const de = document.documentElement;
  if (de.scrollWidth > vw + 1) out.overflow = de.scrollWidth - vw;

  const main = document.querySelector("main");
  const t = (main?.innerText || "").trim();
  out.text = t.length;

  // What is actually sticking out. Only elements whose own right edge is
  // past the viewport AND which are not inside a deliberately scrollable
  // box -- a horizontally scrolling tab strip or table is a design, not a
  // fault, and reporting it every time would bury the real ones.
  const scrollable = (el) => {
    for (let p = el.parentElement; p; p = p.parentElement) {
      const ov = getComputedStyle(p).overflowX;
      if (ov === "auto" || ov === "scroll") return true;
    }
    return false;
  };
  for (const el of Array.from(document.querySelectorAll("main *")).slice(0, 2500)) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    if (r.right > vw + 2 && !scrollable(el)) {
      out.wide.push({ sel: sig(el), over: Math.round(r.right - vw) });
    }
    if (el.matches("button, a.btn, .chip") && (r.right > vw + 2 || r.left < -2)
        && !scrollable(el)) {
      out.offscreen.push(sig(el));
    }
  }
  out.wide = dedupe(out.wide.map(w => w.sel + " +" + w.over + "px")).slice(0, 6);
  out.offscreen = dedupe(out.offscreen).slice(0, 6);

  const heads = Array.from(document.querySelectorAll("main h1"))
                     .map(h => (h.innerText || "").trim()).filter(Boolean);
  out.h1 = heads;
  for (const h of heads) {
    if (heads.filter(x => x === h).length > 1) { out.dupHeading = h; break; }
  }

  out.brokenImages = Array.from(document.images)
    .filter(i => i.complete && i.naturalWidth === 0)
    .map(i => i.getAttribute("src") || "(no src)").slice(0, 5);

  const body = (document.body.innerText || "");
  out.errorBoundary = /Something went wrong|Unexpected Application Error/i.test(body);
  // A page still showing only a spinner after the settle window. The
  // check is "loading AND nothing else", because a table that refreshes
  // in the background legitimately shows both.
  out.loading = /^\s*(Loading|Loading…|Loading\.\.\.)\s*$/i.test(t);

  const empty = main?.querySelector("p.empty, .empty, .data-state");
  out.emptyState = empty ? (empty.innerText || "").trim().slice(0, 160) : null;

  out.tablesNoHead = Array.from(document.querySelectorAll("main table"))
    .filter(tb => !tb.querySelector("thead th, th")).length;

  out.primary = Boolean(main?.querySelector(
    "table, .panel, .kpis, .ws-panels, form, .empty, .data-state"));
  out.blank = out.text < 40 && !out.emptyState;
  return out;

  function sig(el) {
    const cls = (el.className && typeof el.className === "string")
      ? "." + el.className.trim().split(/\s+/).slice(0, 2).join(".") : "";
    return (el.tagName || "?").toLowerCase() + cls;
  }
  function dedupe(a) { return Array.from(new Set(a)); }
}
"""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name, default) or "").strip()


def _headers() -> dict:
    token = _env("ADMIN_API_TOKEN")
    if not token:
        raise SystemExit(
            "ADMIN_API_TOKEN is not set in this shell.\n"
            "Set it as an environment variable -- never as a command-line "
            "argument, where it would be written to your shell history and "
            "visible in the process list.")
    return {"Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Operator": _env("OPS_QA_RUNNER", "local-runner")}


def _base() -> str:
    url = _env("OPS_QA_URL")
    if not url:
        raise SystemExit("OPS_QA_URL is not set (e.g. https://app.example)")
    return url.rstrip("/")


# --------------------------------------------------------------- the run --

def _finding(route, viewport, kind, severity, problem, **evidence) -> dict:
    return {"route": route, "viewport": viewport, "kind": kind,
            "severity": severity, "problem": problem, "evidence": evidence}


def _check(page, target: dict, width: int, console: list,
           network: list) -> list:
    """Every finding for one route at one width."""
    got = page.evaluate(PROBE)
    route = target["route"] + (f"?tab={target['tab']}" if target.get("tab")
                               else "")
    out = []
    contract = target.get("contract") or {}
    empty_ok = contract.get("empty_ok") or []

    if got["errorBoundary"]:
        out.append(_finding(route, width, "UI", "P1",
                            "the page rendered an error boundary instead of "
                            "its content"))
        return out              # nothing else measured here is meaningful

    if got["overflow"]:
        out.append(_finding(
            route, width, "LAYOUT", "P2",
            f"the page scrolls horizontally by {got['overflow']}px",
            elements=got["wide"]))
    if got["offscreen"]:
        out.append(_finding(
            route, width, "LAYOUT", "P2",
            "a control sits outside the viewport and cannot be reached",
            elements=got["offscreen"]))
    if got["loading"]:
        out.append(_finding(route, width, "DATA", "P1",
                            "the page was still showing only a loading state "
                            f"after {SETTLE_MS}ms"))
    if got["blank"]:
        out.append(_finding(
            route, width, "UI", "P1",
            "the main area rendered almost nothing and the page declares no "
            "empty state, so this is not a valid empty screen",
            characters=got["text"]))
    elif not got["primary"]:
        out.append(_finding(
            route, width, "UI", "P2",
            "the page has a heading but no primary content panel: its "
            f"contract expects {contract.get('primary')}"))
    if got["emptyState"] and empty_ok:
        # A declared empty state that says something ELSE than what the
        # contract expects is worth a look -- usually a failed read
        # wearing an empty state's clothes, which is the one confusion
        # this whole codebase is built to avoid.
        if not any(e.lower() in got["emptyState"].lower() for e in empty_ok
                   if not e.startswith((".", "p."))):
            out.append(_finding(
                route, width, "DATA", "P3",
                f"the empty state reads {got['emptyState'][:80]!r}, which is "
                f"not one this page declared",
                declared=empty_ok))
    if not got["h1"]:
        out.append(_finding(route, width, "UI", "P3",
                            "the page has no heading"))
    if got["dupHeading"]:
        out.append(_finding(route, width, "UI", "P3",
                            f"the heading {got['dupHeading']!r} is rendered "
                            f"twice"))
    for src in got["brokenImages"]:
        out.append(_finding(route, width, "UI", "P3",
                            f"an image failed to load: {src[:80]}"))
    if got["tablesNoHead"]:
        out.append(_finding(route, width, "UI", "P3",
                            f"{got['tablesNoHead']} table(s) render without "
                            f"a header row"))
    for msg in console[:3]:
        out.append(_finding(route, width, "UI", "P2",
                            f"console error: {msg[:160]}"))
    for req in network[:3]:
        out.append(_finding(route, width, "API", "P1",
                            f"request failed: {req[:160]}"))
    return out


def run_job(targets: list, base: str, token: str, shots_dir: str,
            max_routes: int, max_seconds: int) -> dict:
    """Drive the browser. Returns the payload the server accepts."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:                                   # noqa: BLE001
        return {"unavailable": True,
                "why": f"playwright is not importable here "
                       f"({type(e).__name__}). Install it with: pip install "
                       f"playwright && playwright install chromium"}

    findings, checked = [], 0
    console_total, network_total = 0, 0
    started = time.monotonic()
    os.makedirs(shots_dir, exist_ok=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for width, height in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": width,
                                                    "height": height})
                # The token lives in sessionStorage, which is per TAB --
                # so it is seeded into the context before any navigation
                # rather than typed into the login form on every route.
                ctx.add_init_script(
                    "try { sessionStorage.setItem('raytrack.admin.token', "
                    + json.dumps(token) + "); } catch (e) {}")
                page = ctx.new_page()
                for t in targets[:max_routes]:
                    if time.monotonic() - started > max_seconds:
                        findings.append(_finding(
                            "(run)", width, "ROUTING", "P3",
                            f"the pass stopped after {max_seconds}s with "
                            f"{len(targets) - checked} target(s) unchecked"))
                        break
                    console, network = [], []
                    page.on("console", lambda m, c=console:
                            c.append(m.text) if m.type == "error" else None)
                    page.on("response", lambda r, n=network:
                            n.append(f"{r.status} {r.url}")
                            if r.status >= 400 else None)
                    url = base + t["url"]
                    try:
                        page.goto(url, timeout=NAV_TIMEOUT_MS,
                                  wait_until="domcontentloaded")
                        page.wait_for_timeout(SETTLE_MS)
                        got = _check(page, t, width, console, network)
                    except Exception as e:                   # noqa: BLE001
                        got = [_finding(t["route"], width, "ROUTING", "P1",
                                        f"the page did not load: "
                                        f"{type(e).__name__}")]
                    if got:
                        name = (f"{t['route'].replace('/', '_') or 'home'}"
                                f"-{width}.png")
                        try:
                            page.screenshot(
                                path=os.path.join(shots_dir, name),
                                full_page=False)
                            for f in got:
                                f["screenshot"] = name
                        except Exception:                    # noqa: BLE001
                            pass
                    findings.extend(got)
                    console_total += len(console)
                    network_total += len(network)
                    checked += 1
                ctx.close()
        finally:
            browser.close()

    return {"findings": findings, "routes_checked": checked,
            "routes_total": len(targets) * len(VIEWPORTS),
            "console_errors": console_total,
            "network_errors": network_total,
            "viewports": [v[0] for v in VIEWPORTS],
            "duration_ms": int((time.monotonic() - started) * 1000),
            "runner": _env("OPS_QA_RUNNER", "local-runner")}


def poll_once(base: str, headers: dict, shots: str, max_routes: int,
              max_seconds: int) -> str:
    import httpx

    runner = headers.get("X-Operator", "local-runner")
    with httpx.Client(timeout=30.0) as client:
        r = client.get(f"{base}/admin/api/ops/qa/jobs",
                       params={"claim": "true", "runner": runner},
                       headers=headers)
        if r.status_code != 200:
            return f"server said {r.status_code}: {r.text[:160]}"
        doc = r.json()
        job = doc.get("job")
        if not job:
            return "nothing queued"
        targets = doc.get("targets") or []
        print(f"claimed run {job['id']} ({len(targets)} targets x "
              f"{len(VIEWPORTS)} widths)")
        payload = run_job(targets, base, _env("ADMIN_API_TOKEN"), shots,
                          max_routes, max_seconds)
        payload["run_id"] = job["id"]
        p = client.post(f"{base}/admin/api/ops/qa/jobs/result",
                        headers=headers, json=payload)
        if p.status_code != 200:
            return f"result refused: {p.status_code} {p.text[:160]}"
        got = p.json()
        return (f"run {job['id']}: {got.get('state')} · "
                f"{got.get('findings', 0)} finding(s), "
                f"{got.get('failed', 0)} failing, "
                f"{got.get('resolved', 0)} resolved")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ops.qa_agent",
        description="Drive a real browser over the RayTrack dashboard and "
                    "report what broke. Outbound only.")
    ap.add_argument("--once", action="store_true",
                    help="claim one job and exit")
    ap.add_argument("--poll", type=int, default=POLL_S,
                    help=f"seconds between polls (default {POLL_S})")
    ap.add_argument("--shots", default=os.path.join(".", "qa-screenshots"),
                    help="where failure screenshots are written. They stay "
                         "on this machine; the server is told the filename")
    ap.add_argument("--max-routes", type=int, default=120)
    ap.add_argument("--max-seconds", type=int, default=600)
    a = ap.parse_args(argv)

    base, headers = _base(), _headers()
    print(f"RayTrack QA runner -> {base}")
    while True:
        try:
            print(poll_once(base, headers, a.shots, a.max_routes,
                            a.max_seconds), flush=True)
        except KeyboardInterrupt:
            return 0
        except Exception as e:                               # noqa: BLE001
            print(f"error: {type(e).__name__}: {str(e)[:200]}", flush=True)
        if a.once:
            return 0
        time.sleep(max(10, a.poll))


if __name__ == "__main__":
    sys.exit(main())
