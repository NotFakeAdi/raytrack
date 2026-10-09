"""The canonical route list, read from the dashboard's own registry.

§20, and it is the only interesting decision in this file: **do not
maintain a second hand-written list.** A QA system with its own idea of
what pages exist tests the pages it remembers and passes a release that
broke the one added last week -- which is the same drift `nav.ts` was
written to end when the sidebar, the breadcrumbs and the palette each had
their own idea of what the app contained.

So this parses `dashboard/web/src/lib/nav.ts` and
`dashboard/web/src/main.tsx` rather than restating them. Parsing TypeScript
with regular expressions is normally a bad idea; it is the right one here
because the two shapes being read are literal object entries written by
hand in a file a test also checks the shape of, and because the
alternative -- a build step that emits JSON -- makes the QA system depend
on `npm` having run, which is exactly the dependency §19 says must not
become mandatory.

Three lists come out, and the difference between them is the point:

  PAGES     what the navigation says exists
  ROUTED    what the router will actually render
  DETAILS   parameterised routes, which need a fixture to visit

A page in PAGES and not in ROUTED is a sidebar entry that leads nowhere.
A route in ROUTED and not in PAGES is a page the palette cannot find.
Both were real bugs in this repository and both are now findings.
"""
from __future__ import annotations

import functools
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAV = os.path.join(ROOT, "dashboard", "web", "src", "lib", "nav.ts")
MAIN = os.path.join(ROOT, "dashboard", "web", "src", "main.tsx")

# `{ path: "learning/lab", title: "Model Lab", icon: "flask",` -- the two
# fields every entry has, in the order they are always written. Anchored on
# `path:` so a `path` inside a comment or a DETAILS pattern cannot match.
_PAGE = re.compile(
    r'\{\s*path:\s*"([^"]*)",\s*title:\s*"([^"]+)"', re.S)
_GROUP = re.compile(r'group:\s*"([^"]+)"')
_TABS = re.compile(r'tabs:\s*\{(.*?)\}', re.S)
_TAB = re.compile(r'(\w+):\s*"([^"]+)"')
_TABOF = re.compile(r'tabOf:\s*\{\s*path:\s*"([^"]+)",\s*tab:\s*"([^"]+)"')
_WORKSPACE = re.compile(r'workspace:\s*"([^"]+)"')
_PRIMARY = re.compile(r'primary:\s*true')
# Section 35: a workspace page kept behind its strip's "More" menu.
_SECONDARY = re.compile(r'secondary:\s*true')
# The 2026-10-09 brief: a page off the strip AND the More menu, still routed
# and in the palette (the Wallets workspace's internals).
_HIDDEN = re.compile(r'hidden:\s*true')

# `{ path: "tokens/:chain/:token", element: <TokenDetail /> },`
_ROUTE = re.compile(r'\{\s*path:\s*"([^"]+)",\s*element:\s*<(\w+)')
_INDEX = re.compile(r'\{\s*index:\s*true,\s*element:\s*<(\w+)')


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _entries(src: str) -> list[str]:
    """Split PAGES into one chunk per entry, so fields cannot leak."""
    try:
        body = src.split("export const PAGES", 1)[1]
        body = body.split("\n];", 1)[0]
    except IndexError:
        return []
    out, depth, buf = [], 0, []
    for ch in body:
        if ch == "{":
            depth += 1
        if depth:
            buf.append(ch)
        if ch == "}":
            depth -= 1
            if depth == 0:
                out.append("".join(buf))
                buf = []
    return out


@functools.lru_cache(maxsize=1)
def pages() -> list[dict]:
    """Every entry in the dashboard's page registry."""
    src = _read(NAV)
    out = []
    for chunk in _entries(src):
        m = _PAGE.search(chunk)
        if not m:
            continue
        g = _GROUP.search(chunk)
        tabs = {}
        t = _TABS.search(chunk)
        if t:
            tabs = dict(_TAB.findall(t.group(1)))
        of = _TABOF.search(chunk)
        ws = _WORKSPACE.search(chunk)
        out.append({
            "path": m.group(1),
            "title": m.group(2),
            "group": g.group(1) if g else None,
            "tabs": tabs,
            "tab_of": ({"path": of.group(1), "tab": of.group(2)}
                       if of else None),
            "workspace": ws.group(1) if ws else None,
            "primary": bool(_PRIMARY.search(chunk)),
            "secondary": bool(_SECONDARY.search(chunk)),
            "hidden": bool(_HIDDEN.search(chunk)),
            "url": "/admin/" + m.group(1) if m.group(1) else "/admin/",
        })
    return out


@functools.lru_cache(maxsize=1)
def routed() -> list[dict]:
    """Every path the router will render, with its component name."""
    src = _read(MAIN)
    out = []
    if _INDEX.search(src):
        out.append({"path": "", "component": _INDEX.search(src).group(1),
                    "dynamic": False})
    for path, comp in _ROUTE.findall(src):
        if path == "*":
            continue
        out.append({"path": path, "component": comp,
                    "dynamic": ":" in path})
    return out


def static_routes() -> list[dict]:
    """Pages a QA pass can visit without inventing an id."""
    dyn = {r["path"] for r in routed() if r["dynamic"]}
    return [p for p in pages()
            if p["path"] not in dyn and ":" not in p["path"]]


def detail_routes() -> list[dict]:
    """Parameterised routes. Visiting one needs a fixture (§20)."""
    return [r for r in routed() if r["dynamic"]]


def qa_targets(max_routes: int | None = None) -> list[dict]:
    """What a QA pass should visit: every static page, plus its tabs.

    A page with tabs is several screens behind one path, and a tab that
    renders nothing is invisible to a check that only loads the default.
    `?tab=` is part of the target, not a detail of it.
    """
    out = []
    for p in static_routes():
        out.append({"route": p["path"], "url": p["url"], "tab": None,
                    "title": p["title"], "group": p["group"]})
        for key, label in (p.get("tabs") or {}).items():
            out.append({"route": p["path"], "tab": key,
                        "url": f"{p['url']}?tab={key}",
                        "title": f"{p['title']} · {label}",
                        "group": p["group"]})
    if max_routes:
        out = out[:int(max_routes)]
    return out


# `{ pattern: /^agent\/investigation$/, parent: "agent/investigations",`
# Non-greedy up to the `/,` that precedes `parent:`. An earlier version
# tried to model the escaping and matched exactly one of the twelve
# entries: every pattern with a `[^/]` character class in it has an
# unescaped slash inside, which is legal in a JS regex literal and broke
# any expression clever enough to care.
_DETAIL = re.compile(r'pattern:\s*/(.+?)/,\s*parent:')


@functools.lru_cache(maxsize=1)
def detail_patterns() -> tuple:
    """The DETAILS table from nav.ts, as compiled patterns.

    Read rather than restated, for the same reason PAGES is. Several
    detail views take their subject from the query string
    (`/admin/agent/investigation?id=`), so they have no parameter in the
    route and would otherwise read as pages missing from the navigation --
    and an exception list would need editing every time one was added.
    """
    out = []
    src = _read(NAV)
    try:
        body = src.split("const DETAILS", 1)[1].split("\n];", 1)[0]
    except IndexError:
        return ()
    for raw in _DETAIL.findall(body):
        # JS escapes the slash inside a regex literal because the slash is
        # the delimiter; Python does not need to. Everything else in these
        # patterns is the common subset of the two flavours.
        try:
            out.append(re.compile(raw.replace(chr(92) + "/", "/")))
        except re.error:
            continue
    return tuple(out)


def _is_detail_of(path: str, nav: set) -> bool:
    """Is this route a detail VIEW rather than a page missing from the nav?

    Two ways to be one: nav.ts's own DETAILS table matches it, or its
    parent segment is a page (`scans/detail` under `scans`). The first is
    authoritative; the second catches a detail route added to the router
    before its crumb was written, which is a smaller finding than "this
    page is unreachable" and should not be reported as that one.
    """
    if any(p.match(path) for p in detail_patterns()):
        return True
    if "/" not in path:
        return False
    return path.rsplit("/", 1)[0] in nav


def consistency() -> dict:
    """Where the navigation and the router disagree. Both are findings."""
    nav = {p["path"] for p in pages()}
    rts = {r["path"] for r in routed()}
    # A `tabOf` entry has no route of its own on purpose: it redirects.
    redirects = {p["path"] for p in pages() if p.get("tab_of")}
    unrouted = sorted(nav - rts - redirects)
    unlisted, details = [], []
    for r in routed():
        p = r["path"]
        # The router's own parent element, not a page.
        if p in nav or r["dynamic"] or p in ("/admin", "*"):
            continue
        (details if _is_detail_of(p, nav) else unlisted).append(p)
    dupes = sorted({p["title"] for p in pages()
                    if sum(1 for q in pages()
                           if q["title"] == p["title"]) > 1})
    return {
        "pages": len(nav), "routes": len(rts),
        "in_nav_not_routed": unrouted,
        "routed_not_in_nav": sorted(unlisted),
        "detail_views": sorted(details),
        "duplicate_titles": dupes,
        "ok": not unrouted and not unlisted and not dupes,
    }


def reset_for_tests() -> None:
    pages.cache_clear()
    routed.cache_clear()
    detail_patterns.cache_clear()
