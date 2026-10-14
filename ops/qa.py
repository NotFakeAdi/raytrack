"""Dashboard QA: the semantic audit, the page contracts, and the findings.

§19-§26. Two audits, and keeping them apart is the point:

  SEMANTIC   costs nothing, needs no browser, and answers questions about
             STRUCTURE -- does every navigation entry have a route, does
             every route have a page, does every page read an endpoint
             that still exists, is the sidebar within its budget, are two
             entries called the same thing.

  BROWSER    needs a real browser and answers questions about RENDERING --
             does anything overflow at 375, did the main panel appear, is
             the console clean, did a request 500.

**Unavailable is not PASS.** §54, and it is the one rule that makes the
rest worth having. If no browser ran, the browser audit's state is
`BROWSER_QA_UNAVAILABLE` and it is never rounded up. The semantic result
stands on its own and says so.

**The route list is not written down here.** §20: `ops/routes.py` reads
the dashboard's own registry, and the API list for each page is parsed out
of that page's source rather than restated. A QA system with its own idea
of what exists tests what it remembers.

**A valid empty state is not a failure.** §21's last line and §22's third.
A page that says "no alerts in the last 24 hours" is working; a page whose
data panel never rendered is not, and the difference is a sentence the
page declares in its own contract.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import time

from data import engine
from data.repo import safe

from . import contract as c
from . import routes as RT

ROOT = RT.ROOT
PAGES_DIR = os.path.join(ROOT, "dashboard", "web", "src", "pages")

# §4's sidebar budget, DEFINED ONCE because it is asserted twice -- here and
# in `tests.py`. The per-group cap moved 4 -> 5 when two pages took rows in
# Monitor, and only one of the two hardcoded 4s was changed: the suite went
# green while this audit warned about the very same sidebar. Two places
# deciding one fact, exactly as the notes say.
#: FOUR since `.383`: the Radar group went with the radar, leaving
#: Home / Monitor / Intelligence / System. The guard this number exists
#: for is the fifty-entry sidebar, and that is the per-group ratio below.
SIDEBAR_GROUPS = 4
SIDEBAR_PER_GROUP = 5

# An injected async callable `(method, path) -> (status, body)` that reaches
# the admin API in-process. Installed by app.py when it can; absent in a
# test process, and every check that needs it says UNAVAILABLE rather than
# assuming a 200.
API_PROBE = None


def _now() -> int:
    return int(time.time())


# ---------------------------------------------------------- page contract --
#
# §22's "small UI QA contract". A page declares what it is for, what its
# primary content is, and what a LEGITIMATE empty state looks like -- and
# the browser audit uses that rather than guessing from pixel counts.
#
# The defaults below apply to every page. Overrides name the pages where
# "the main panel rendered" needs a more specific test than "something is
# inside <main>", which is most of the detail-heavy ones. That the contract
# lives here rather than beside each component is a real compromise and is
# recorded as such: putting it in 50 .tsx files would have meant editing 50
# files to add a QA system, and a contract nobody keeps up to date is worse
# than one in a single place a test can check the coverage of.

DEFAULT_CONTRACT = {
    "expects": ["h1"],
    "primary": ["main .panel, main table, main .kpis, main .empty, "
                "main .ws-panels, main form"],
    "empty_ok": ["p.empty", ".data-state", ".empty"],
}

CONTRACTS: dict = {
    "": {"purpose": "the operator's home: health, what fired, what needs "
                    "a person",
         "primary": ["main .kpis", "main .panel"],
         "empty_ok": ["Nothing requires you right now"]},
    "alerts": {"purpose": "wallet alerts that fired, newest first",
               "primary": ["main table, main .empty"],
               "empty_ok": ["No alerts"]},
    # The tracked wallets' own cards (`tracked_alerts`), which no alert
    # page used to read. Empty is legitimate until the first card lands:
    # nothing before this release was stored.
    "tracked-alerts": {
        "purpose": "every card a tracked wallet raised, by category and "
                   "room, sent or not and why",
        # An event list since Track A (2026-10-14): one card per event on a
        # phone, columns at width; the wallet history panel keeps a table.
        "primary": ["main .ev-list, main table, main .empty-explained"],
        "empty_ok": ["No tracked-wallet card recorded yet",
                     "No card matches these filters"]},
    "tokens": {"purpose": "tokens the bot has seen, with market state",
               "primary": ["main table, main .empty"]},
    # The 2026-10-09 brief: All wallets opens on the wallets scans found,
    # each with its verdict; the inventory is its "All observed" toggle.
    "wallets": {"purpose": "every wallet a scan found, each good, not good "
                           "or not judged yet and why",
                "primary": ["main table, main .empty"]},
    # Empty is legitimate until the roster's first wallet passes. Roster
    # ONLY since the 2026-10-11 spec (worth watching is its own page), with
    # a 30/60/90D win rate, Run check now and "how wallets get checked".
    "good-wallets": {"purpose": "the good-wallet roster only, with a "
                                "30/60/90D win rate, Track on every wallet "
                                "nobody tracks yet, Run check now and how "
                                "wallets get checked",
                     "primary": ["main table, main .empty"],
                     "empty_ok": ["No wallet is on the good-wallet roster yet",
                                  "Every good wallet is already tracked"]},
    # The research list the 2026-10-11 spec took off Good wallets: measured,
    # profitable, not vetoed, not good yet. Empty until one qualifies.
    "worth-watching": {"purpose": "measured, profitable wallets that are not "
                                  "good yet -- a research list, never "
                                  "announced, never counted as good",
                       "primary": ["main table, main .empty"],
                       "empty_ok": ["No wallet is worth watching yet"]},
    # Back on the Wallets strip (owner, 2026-10-10: "I can't even see top
    # traders list? where is it"), and ONE table since the 2026-10-14
    # report ("only show top trader good wallets, not to scan top traders"):
    # no walk form, no repeat-trader or every-play panels. Empty is
    # legitimate until a walked trader passes the Good wallets rule.
    "top-traders": {"purpose": "the good wallets found among a scanned "
                               "token's top traders, best P&L on that token "
                               "first, with how many are good, not good or "
                               "still being checked",
                    "primary": ["main table, main .empty"],
                    "empty_ok": ["No good wallet has been found among"]},
    # The page, not the dead table behind the old name: Scan History
    # reads `discovery_runs`, which is the only ledger with a writer.
    "scans": {"purpose": "every scan that has been run, and by whom "
                         "(the discovery_runs ledger)",
              "primary": ["main table, main .empty"]},
    "health": {"purpose": "what is working and what is not",
               "primary": ["main .panel"]},
    "ops": {"purpose": "workers, repairs and what the supervisor did",
            "primary": ["main .panel"]},
    "ops/incidents": {"purpose": "what is wrong and what needs a person",
                      "primary": ["main .panel, main table, main .empty"],
                      "empty_ok": ["No open incidents"]},
    "ops/qa": {"purpose": "the dashboard's audit of itself",
               "primary": ["main .panel"],
               "empty_ok": ["No QA run yet"]},
    "providers": {"purpose": "every provider, its state and its budget",
                  "primary": ["main .panel, main table"]},
    "settings": {"purpose": "the switches, as booleans and never values",
                 "primary": ["main .panel"]},
    "settings/notifications": {
        "purpose": "where each category of signal is delivered",
        "primary": ["main .panel"],
        "empty_ok": ["Alert destinations are not configured"]},
    "database": {"purpose": "tables and row counts",
                 "primary": ["main table, main .panel"]},
    "users": {"purpose": "the chats and people the bot answers",
              "primary": ["main table, main .empty"]},
}


def contract_for(route: str) -> dict:
    got = dict(DEFAULT_CONTRACT)
    got.update(CONTRACTS.get(route) or {})
    page = RT.pages()
    title = next((p["title"] for p in page if p["path"] == route), None)
    got["route"] = route
    got["title"] = title
    got.setdefault("purpose", f"the {title or route} page")
    got["declared"] = route in CONTRACTS
    return got


# ------------------------------------------------- what each page reads ----

# Where a page says which endpoint it reads. A scanner rather than one
# regular expression, because the call carries a TypeScript generic --
#
#   useLive<{ alerts: Alert[]; total: number | null }>(`/alerts?${q}`, {…})
#
# -- and every expression short enough to read either stopped at the `<`
# or ran past the call entirely. The generic contains braces, semicolons,
# pipes and arrows; a pattern that tolerates all four tolerates anything.
# So: find the call by name, then take the first path-shaped literal after
# it. The first version of this matched nothing on any page and reported
# every one of them as reading no endpoints, which looked exactly like a
# clean result.
_CALL = re.compile(r'\b(?:useLive|api\.(?:get|post|del))\b')
_LITERAL = re.compile(r'[`"](/[^`"]*)[`"]')


def _first_argument(src: str, after: int) -> str | None:
    """The text of a call's FIRST argument, generic skipped.

    Scanning to a fixed number of characters instead read past the end of
    the call and picked up whatever literal came next -- a `to="/admin/
    tokens"` on the following line was reported as an endpoint the page
    reads, and a `const API = "/learning"` was reported twelve times. The
    argument list has brackets; counting them is the whole fix.
    """
    i, n = after, len(src)
    while i < n and src[i].isspace():
        i += 1
    if i < n and src[i] == "<":                 # useLive<{ … }>(…)
        depth = 0
        while i < n:
            ch = src[i]
            if ch == "<":
                depth += 1
            elif ch == ">" and src[i - 1] != "=":
                # `=>` inside a function type is not a closing bracket.
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        while i < n and src[i].isspace():
            i += 1
    if i >= n or src[i] != "(":
        return None
    i += 1
    depth, out = 1, []
    while i < n:
        ch = src[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                break
        elif ch == "," and depth == 1:
            break
        out.append(ch)
        i += 1
    return "".join(out)


@functools.lru_cache(maxsize=1)
def _component_of() -> dict:
    """route path -> page component name, from the router itself."""
    return {r["path"]: r["component"] for r in RT.routed()}


def _path_of(literal: str) -> str:
    """The endpoint a page's path literal names, with its parameters kept.

    A `${...}` that OPENS a path segment is a route parameter:
    `/intel/operators/group/${id}` is the `/intel/operators/group/{}`
    endpoint, which `_endpoint_exists` matches against the template's
    `{operator_id}`. This cut every literal at the first `$`, so that page
    was reported as reading `/intel/operators/group` -- a route nobody
    serves -- and the page had to hide its path in a variable to pass.
    A `${...}` anywhere else is a query string glued on (`/alerts?${q}`,
    or `/alerts${qs}` with the `?` inside `qs`), and the path ends there.
    """
    raw = literal.split("?")[0]
    raw = re.sub(r"/\$\{[^}]*\}", "/{}", raw)
    return raw.split("$")[0].rstrip("/")


@functools.lru_cache(maxsize=256)
def apis_for(route: str) -> dict:
    """Which admin endpoints this page reads, parsed from its source."""
    comp = _component_of().get(route)
    if not comp:
        return {"component": None, "apis": [], "dynamic": 0,
                "why": "no component is routed at this path"}
    path = os.path.join(PAGES_DIR, f"{comp}.tsx")
    try:
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
    except OSError:
        return {"component": comp, "apis": [], "dynamic": 0,
                "why": f"{comp}.tsx could not be read"}
    prefix = re.search(r'const API\s*=\s*"([^"]+)"', src)
    found, dynamic = set(), 0
    for call in _CALL.finditer(src):
        arg = _first_argument(src, call.end())
        m = _LITERAL.search(arg) if arg else None
        if not m:
            # A path assembled from a variable (`useLive(url)`), or a
            # module prefix concatenated in. Counted so "reads nothing"
            # and "reads something this parser could not follow" stay
            # different answers.
            dynamic += 1
            continue
        path = _path_of(m.group(1))
        if path:
            found.add(path)
    return {"component": comp, "apis": sorted(found),
            "prefix": prefix.group(1) if prefix else None,
            "dynamic": dynamic}


@functools.lru_cache(maxsize=1)
def mounted_paths() -> set:
    """Every admin API path template the process actually serves.

    Read from the FastAPI app so a page pointing at an endpoint that was
    renamed is a finding rather than a 404 somebody notices in a month.
    Empty when the app is not importable (a plain test process), and every
    caller treats empty as UNKNOWN rather than as "nothing exists".
    """
    # Imported by name, one try each. Every optional router must be able
    # to be absent without costing the others -- the same shape app.py
    # mounts them in -- and naming them explicitly keeps this package free
    # of dynamic import, which its own tests forbid.
    def _routers():
        out = []
        try:
            from dashboard.api import router as a
            out.append(a)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            # RayTrack 2.0's product read layer. A router the audit does
            # not know about makes every page that uses it look like it is
            # calling an endpoint that does not exist -- which is a finding
            # about the AUDIT, reported as a finding about the page.
            from dashboard.product_api import router as prod
            out.append(prod)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            from dashboard.nansen_api import router as f
            out.append(f)
        except Exception:                                    # noqa: BLE001
            pass
        try:
            from dashboard.ops_api import router as h
            out.append(h)
        except Exception:                                    # noqa: BLE001
            pass
        return out

    out: set = set()
    for r in _routers():
        for route in getattr(r, "routes", []):
            p = getattr(route, "path", None)
            if p:
                out.add(p)
    return out


def _endpoint_exists(path: str) -> bool:
    """Does an admin route serve this path, allowing for parameters?"""
    mounted = mounted_paths()
    if not mounted:
        return True                     # unknown, not absent
    want = "/admin/api" + path.split("?")[0].rstrip("/")
    if want in mounted or want + "/" in mounted:
        return True
    # A page reads `/intel/wallets/solana/7xKX…`; the route template is
    # `/intel/wallets/{chain}/{address}`. Compare segment counts and treat
    # a `{param}` as matching anything.
    parts = [p for p in want.split("/") if p]
    for m in mounted:
        mp = [p for p in m.split("/") if p]
        if len(mp) != len(parts):
            continue
        if all(a.startswith("{") or a == b for a, b in zip(mp, parts)):
            return True
    return False


# ------------------------------------------------------ the semantic pass --

def _finding(route, kind, severity, problem, *, viewport=None,
             evidence=None) -> dict:
    return {"route": route, "kind": kind, "severity": severity,
            "problem": problem, "viewport": viewport,
            "evidence": evidence or {}}


def semantic() -> dict:
    """The structural audit. No browser, no network, no provider call."""
    out = {"kind": c.SEMANTIC, "findings": [], "checked": 0,
           "routes": 0, "version": c.QA_VERSION}
    cons = RT.consistency()
    out["consistency"] = cons

    for p in cons["in_nav_not_routed"]:
        out["findings"].append(_finding(
            p, c.QA_ROUTING, c.SEV_HIGH,
            "this page is in the navigation and the router will not render "
            "it: the link leads to the not-found page"))
    for p in cons["routed_not_in_nav"]:
        out["findings"].append(_finding(
            p, c.QA_ROUTING, c.SEV_LOW,
            "this route renders a page the navigation and the command "
            "palette do not know about, so it can only be reached by "
            "typing the address"))
    for t in cons["duplicate_titles"]:
        out["findings"].append(_finding(
            "(navigation)", c.QA_UI, c.SEV_MEDIUM,
            f'two pages are both called "{t}", so the palette and the '
            f'breadcrumbs cannot tell them apart',
            evidence={"title": t}))

    # §4's budget. A sidebar that grows back to fifty entries is the
    # regression this whole phase was about, and a number in a test is the
    # only thing that stops it.
    pages = RT.pages()
    primary = [p for p in pages if p.get("primary")]
    groups: dict = {}
    for p in primary:
        groups.setdefault(p["group"], []).append(p["title"])
    if len(groups) > SIDEBAR_GROUPS:
        out["findings"].append(_finding(
            "(navigation)", c.QA_UI, c.SEV_MEDIUM,
            f"the sidebar has {len(groups)} groups; the budget is "
            f"{SIDEBAR_GROUPS}", evidence={"groups": sorted(groups)}))
    for g, titles in groups.items():
        if len(titles) > SIDEBAR_PER_GROUP:
            out["findings"].append(_finding(
                "(navigation)", c.QA_UI, c.SEV_MEDIUM,
                f"the {g} group has {len(titles)} primary entries; the "
                f"budget is {SIDEBAR_PER_GROUP}",
                evidence={"entries": titles}))

    # Every page reachable: primary, a workspace tab, a `?tab=` entry, or
    # a detail. A page in none of those is in the registry and in nothing
    # else, which is how a screen quietly stops being visited.
    in_ws = {q for w in _workspaces() for q in w}
    for p in pages:
        # `tab_of`, the key `routes.pages()` actually produces. The camel
        # spelling is nav.ts's and matched nothing here, which reported
        # every redirect entry -- whose whole purpose is to have a real
        # URL -- as a page nothing links to.
        if p.get("primary") or p.get("tab_of") or p["path"] in in_ws:
            continue
        out["findings"].append(_finding(
            p["path"], c.QA_ROUTING, c.SEV_MEDIUM,
            "this page is in no workspace and is not primary, so nothing "
            "in the interface links to it"))

    # What each page reads, against what the process serves.
    for p in pages:
        out["routes"] += 1
        got = apis_for(p["path"])
        out["checked"] += 1
        pre = got.get("prefix")
        for a in got.get("apis") or []:
            # A page with a module-level prefix (`const API = "/ops"`)
            # writes some paths whole and some relative to it. Either
            # resolution counts: guessing which one a literal meant would
            # turn a working page into a P1 finding.
            if _endpoint_exists(a) or (pre and _endpoint_exists(pre + a)):
                continue
            out["findings"].append(_finding(
                p["path"], c.QA_API, c.SEV_HIGH,
                f"reads {a}, which no mounted admin route serves",
                evidence={"endpoint": a, "prefix": pre,
                          "component": got.get("component")}))

    out["contracts"] = {
        "declared": sum(1 for p in pages if p["path"] in CONTRACTS),
        "total": len(pages),
        "why": "pages without their own contract are checked against the "
               "default: a heading, and a primary panel that rendered",
    }
    fails = [f for f in out["findings"]
             if f["severity"] in (c.SEV_CRITICAL, c.SEV_HIGH)]
    warns = [f for f in out["findings"] if f not in fails]
    out["failed"], out["warned"] = len(fails), len(warns)
    out["passed"] = max(0, out["routes"] - len({f["route"]
                                                for f in out["findings"]}))
    out["state"] = (c.QA_FAIL if fails else
                    c.QA_WARN if warns else c.QA_PASS)
    return out


def _workspaces() -> list:
    """The workspace page lists, read out of nav.ts."""
    src = RT._read(RT.NAV)
    try:
        body = src.split("export const WORKSPACES", 1)[1].split("\n];", 1)[0]
    except IndexError:
        return []
    return [re.findall(r'"([^"]+)"', m)
            for m in re.findall(r'pages:\s*\[(.*?)\]', body, re.S)]


# ------------------------------------------------------------ the browser --

def browser_targets(max_routes: int | None = None) -> list:
    """The job a browser runner is handed: routes, widths, contracts."""
    tgts = RT.qa_targets(max_routes or c.qa_max_routes())
    for t in tgts:
        t["contract"] = contract_for(t["route"])
    return tgts


def browser_state() -> dict:
    """Is a real browser available HERE? Never rounded up to PASS."""
    if not c.qa_browser_enabled():
        return {"available": False, "state": c.QA_UNAVAILABLE,
                "why": "OPS_QA_BROWSER_ENABLED is not 1"}
    try:
        import playwright                                    # noqa: F401
    except Exception:                                        # noqa: BLE001
        return {"available": False, "state": c.QA_UNAVAILABLE,
                "why": "playwright is not installed in this process. A "
                       "local runner (python -m ops.qa_agent) can claim "
                       "the job instead"}
    return {"available": True, "state": c.QA_PENDING,
            "why": "playwright is importable here"}


# ------------------------------------------------------------------ runs --

def _release() -> str | None:
    try:
        import changelog
        return (changelog.RELEASES[0]["version"]
                if changelog.RELEASES else None)
    except Exception:                                        # noqa: BLE001
        return None


def run_key(kind: str, now: int) -> str:
    raw = f"{kind}|{_release()}|{now}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@safe(None)
def start_run(kind: str, trigger: str, *, state: str = "RUNNING",
              now: int | None = None) -> int | None:
    now = int(now or _now())
    key = run_key(kind, now)
    rid = engine.returning_id(
        "INSERT INTO ops_qa_runs(run_key,kind,release,trigger,state,"
        "viewports,created_at,started_at) VALUES(?,?,?,?,?,?,?,?)",
        (key, kind, _release(), trigger, state,
         json.dumps(list(c.VIEWPORTS)), now, now))
    return int(rid) if rid else None


@safe(None)
def finish_run(run_id: int, result: dict, now: int | None = None) -> None:
    now = int(now or _now())
    engine.execute(
        "UPDATE ops_qa_runs SET state=?, routes_total=?, routes_checked=?, "
        "passed=?, warned=?, failed=?, detail=?, why=?, finished_at=? "
        "WHERE id=?",
        (result.get("state") or c.QA_PASS, result.get("routes"),
         result.get("checked"), result.get("passed"), result.get("warned"),
         result.get("failed"),
         json.dumps({k: v for k, v in result.items()
                     if k not in ("findings",)}, default=str)[:8000],
         (result.get("why") or "")[:300] or None, now, int(run_id)),
        write=True)


def finding_fingerprint(f: dict) -> str:
    raw = (f"{f.get('route')}|{f.get('viewport') or ''}|{f.get('kind')}|"
           f"{f.get('problem')}")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


@safe(0)
def record_findings(run_id: int | None, findings: list,
                    now: int | None = None) -> int:
    """Write findings, deduplicated. §26's 4th and 5th points.

    A finding seen again is the SAME finding with a later `last_seen_at`,
    and a finding that was resolved and has come back is reopened. The
    fingerprint is route + width + kind + problem, so the same overflow
    every six hours is one row rather than a table nobody reads.
    """
    now = int(now or _now())
    n = 0
    for f in findings or []:
        fp = finding_fingerprint(f)
        engine.execute(
            "INSERT INTO ops_qa_findings(fingerprint,run_id,route,viewport,"
            "kind,severity,problem,evidence,screenshot,state,occurrences,"
            "first_seen_at,last_seen_at,qa_version) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (fingerprint) DO UPDATE SET "
            "occurrences = ops_qa_findings.occurrences + 1, "
            "last_seen_at = excluded.last_seen_at, "
            "run_id = excluded.run_id, state = 'OPEN', resolved_at = NULL, "
            "evidence = COALESCE(excluded.evidence, "
            "                    ops_qa_findings.evidence), "
            "screenshot = COALESCE(excluded.screenshot, "
            "                      ops_qa_findings.screenshot)",
            (fp, run_id, f.get("route"), f.get("viewport"), f.get("kind"),
             f.get("severity") or c.SEV_MEDIUM, str(f.get("problem"))[:300],
             json.dumps(f.get("evidence") or {}, default=str)[:4000],
             f.get("screenshot"), "OPEN", 1, now, now, c.QA_VERSION),
            write=True)
        n += 1
    return n


@safe(0)
def resolve_missing(run_id: int, seen: list, kind: str,
                    now: int | None = None) -> int:
    """A finding this run did not reproduce is fixed. §26's 6th point.

    Scoped to the KIND of run that produced it: a semantic pass not
    reproducing a layout overflow says nothing about that overflow, and
    closing it would be a pass claiming a fix it never looked for.
    """
    now = int(now or _now())
    fps = {finding_fingerprint(f) for f in (seen or [])}
    open_rows = engine.query(
        "SELECT id, fingerprint, kind FROM ops_qa_findings WHERE state='OPEN'"
    ) or []
    scope = ({c.QA_ROUTING, c.QA_API, c.QA_UI} if kind == c.SEMANTIC
             else {c.QA_LAYOUT, c.QA_DATA, c.QA_PROVIDER, c.QA_AUTH,
                   c.QA_UI})
    n = 0
    for r in open_rows:
        if r["kind"] not in scope or r["fingerprint"] in fps:
            continue
        engine.execute(
            "UPDATE ops_qa_findings SET state='RESOLVED', resolved_at=? "
            "WHERE id=?", (now, int(r["id"])), write=True)
        n += 1
    return n


@safe([])
def open_findings(limit: int = 100, run_id: int | None = None) -> list:
    """OPEN findings, worst first. With `run_id`, only the ones that run
    saw: `record_findings` refreshes `run_id` on every re-sighting, so this
    is exactly the run's own findings."""
    where, args = "state='OPEN'", ()
    if run_id is not None:
        where, args = "state='OPEN' AND run_id=?", (int(run_id),)
    rows = engine.query(
        f"SELECT * FROM ops_qa_findings WHERE {where} "
        "ORDER BY CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 "
        "WHEN 'P2' THEN 2 ELSE 3 END, last_seen_at DESC LIMIT ?",
        args + (int(limit),)) or []
    for r in rows:
        try:
            r["evidence"] = json.loads(r.get("evidence") or "{}")
        except Exception:                                    # noqa: BLE001
            r["evidence"] = {}
    return rows


@safe([])
def recent_runs(limit: int = 20) -> list:
    rows = engine.query("SELECT * FROM ops_qa_runs ORDER BY id DESC LIMIT ?",
                        (int(limit),)) or []
    for r in rows:
        for k in ("detail", "viewports"):
            try:
                r[k] = json.loads(r.get(k) or "null")
            except Exception:                                # noqa: BLE001
                r[k] = None
    return rows


@safe(None)
def run_by_id(run_id) -> dict | None:
    if not run_id:
        return None
    r = engine.one("SELECT * FROM ops_qa_runs WHERE id=?", (int(run_id),))
    if r:
        for k in ("detail", "viewports"):
            try:
                r[k] = json.loads(r.get(k) or "null")
            except Exception:                                # noqa: BLE001
                r[k] = None
    return r


def run_of(got: dict, trigger: str | None = None) -> dict:
    """The run `run_semantic` just made, for its card: the stored row by
    its OWN id, or -- if the store did not take it -- the result itself in
    the row's shape.

    Never `recent_runs(1)[0]`. With browser QA on, `browserqa.queue` runs
    between the audit and the notify and inserts a PENDING browser run, so
    the newest row was that one (failed NULL) and the QA_FAILED message was
    headed "QA PASSED · Browser audit"."""
    row = run_by_id((got or {}).get("run_id"))
    if row:
        return row
    got = got or {}
    return {"kind": got.get("kind"), "state": got.get("state"),
            "failed": got.get("failed"), "warned": got.get("warned"),
            "passed": got.get("passed"), "routes_checked": got.get("checked"),
            "release": _release(), "trigger": trigger}


def findings_of(got: dict) -> list:
    """That run's own findings, worst first -- never the top open findings
    of every run, kind and severity, which is what the card was handed
    under a head counting only this run's failures."""
    rid = (got or {}).get("run_id")
    if rid:
        return open_findings(run_id=int(rid))
    return list((got or {}).get("findings") or [])


# --------------------------------------------------------------- the pass --

async def run_semantic(trigger: str = "SCHEDULE",
                       now: int | None = None) -> dict:
    """Run the semantic audit and record it. Never raises."""
    now = int(now or _now())
    if not c.qa_enabled():
        return {"state": c.OFF, "why": "OPS_QA_ENABLED is not 1"}
    rid = start_run(c.SEMANTIC, trigger, now=now)
    got = semantic()
    record_findings(rid, got["findings"], now=now)
    got["resolved"] = resolve_missing(rid or 0, got["findings"], c.SEMANTIC,
                                      now=now)
    finish_run(rid or 0, got, now=now)
    got["run_id"] = rid
    return got


@safe({})
def health() -> dict:
    """§40. The QA block, from grouped counts."""
    runs = recent_runs(1)
    last = runs[0] if runs else None
    openn = int(engine.scalar(
        "SELECT COUNT(*) FROM ops_qa_findings WHERE state='OPEN'",
        default=0) or 0)
    pend = int(engine.scalar(
        "SELECT COUNT(*) FROM ops_qa_runs WHERE state IN (?, 'LEASED')",
        (c.QA_PENDING,), default=0) or 0)
    br = browser_state()
    return {
        "enabled": c.qa_enabled(),
        "last_run": last,
        "open_findings": openn,
        "pending_browser_jobs": pend,
        "browser": br,
        "routes_known": len(RT.pages()),
        "targets": len(RT.qa_targets()),
        "viewports": list(c.VIEWPORTS),
        # UNKNOWN when nothing has run. Never PASS, and never
        # BROWSER_QA_UNAVAILABLE either -- that is the browser half's
        # state and saying it here would hide a semantic failure behind a
        # missing browser.
        "state": (c.OFF if not c.qa_enabled() else
                  c.UNKNOWN if not last else
                  c.DEGRADED if openn else c.HEALTHY),
    }


def reset_for_tests() -> None:
    apis_for.cache_clear()
    mounted_paths.cache_clear()
    _component_of.cache_clear()
    RT.reset_for_tests()
