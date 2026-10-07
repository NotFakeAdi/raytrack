"""Section 65: the API usage matrix.

Every admin endpoint, classified by who actually calls it.

THE RULE, from the specification: do NOT conclude an API is dead because no
frontend call was found. A Telegram command, a worker or another route may
be its only caller, so backend call sites are searched too and anything
with no caller at all is reported UNKNOWN, never UNUSED.

Two corrections over the first attempt, both of which had made the UNKNOWN
count meaningless:

  * LONGEST PREFIX WINS. `/admin/api` is a prefix of `/admin/api/ops`, so
    matching in dict order gave `/admin/api/ops/incidents` the tail
    `/ops/incidents` and then failed to find it. Every ops, learning,
    nansen, agent, patterns and autonomous route was mis-keyed.

  * CALL SITES, NOT FILE CONTENTS. Substring-matching whole files counted
    `nav.ts` -- which lists PAGE paths like "ops/incidents" -- as an API
    caller. Routes are now matched against the actual strings passed to
    api.get / api.post / useLive / download / fetch.
"""
import io
import os
import re
from collections import defaultdict

# The routers that exist. The agent, autonomous, learning and patterns
# routers went with their subsystems; naming a deleted file here made the
# whole audit raise on open before it reported anything.
ROUTERS = {
    "dashboard/api.py": "/admin/api",
    "dashboard/nansen_api.py": "/admin/api/nansen",
    "dashboard/ops_api.py": "/admin/api/ops",
    "dashboard/product_api.py": "/admin/api/product",
}
# Longest first, so a specific router is never shadowed by the generic one.
PREFIXES = sorted(ROUTERS.values(), key=len, reverse=True)

routes = []
for path, prefix in ROUTERS.items():
    src = io.open(path, encoding="utf-8").read()
    for m in re.finditer(
            r'@router\.(get|post|put|delete|patch)\(\s*"([^"]+)"[^)]*\)\s*'
            r'(?:async\s+)?def\s+(\w+)', src):
        full = (prefix + m.group(2)).replace("//", "/").rstrip("/") or prefix
        routes.append((full, m.group(1).upper(), path, m.group(3)))

# ----------------------------------------------------- frontend callsites --
CALL = re.compile(
    r'(?:api\.(?:get|post)|useLive|useAction|download|request|fetch)\s*'
    r'(?:<[^>]*>)?\s*\(\s*([`"\'])([^`"\']+)\1')
callsites = []                      # (file, path_string)
for root, _dirs, files in os.walk("dashboard/web/src"):
    if "node_modules" in root:
        continue
    for f in files:
        if not f.endswith((".ts", ".tsx")):
            continue
        p = os.path.join(root, f).replace("\\", "/")
        text = io.open(p, encoding="utf-8", errors="ignore").read()
        for m in CALL.finditer(text):
            callsites.append((p, m.group(2).split("?")[0]))

ADVANCED = ("Learning", "Patterns", "Ops", "Nansen", "Agent", "Model",
            "Foundation", "Qa", "QA", "Database", "Autonomous", "Engine")


def norm(s: str) -> str:
    """A path with its parameters blanked, so two spellings compare equal."""
    s = re.sub(r"\$\{[^}]*\}", "*", s)      # `${chain}` -> *
    s = re.sub(r"\{[^}]*\}", "*", s)        # `{chain}`  -> *
    return s.rstrip("/")


def tail_of(route: str) -> str:
    for prefix in PREFIXES:                 # longest first
        if route.startswith(prefix):
            return route[len(prefix):] or "/"
    return route


norm_calls = [(f, norm(s)) for f, s in callsites]


def _hit(call: str, want: str, want_full: str) -> bool:
    """Does this frontend call reach this route?

    Exact match, or a SUFFIX match when the call is built from a base
    variable. Several pages do `api.get(`${BASE}/notifications/deliveries`)`,
    which normalises to `*/notifications/deliveries` and matches no route
    literally -- that one pattern accounted for 38 call sites and would have
    reported about forty live endpoints as having no caller at all.
    """
    if call in (want, want_full):
        return True
    if call.startswith("*"):
        suffix = call[1:]
        if len(suffix) > 3:
            return want_full.endswith(suffix) or want.endswith(suffix)
    return False

rows = []
for full, method, file, func in sorted(set(routes)):
    want = norm(tail_of(full))
    # The frontend stores the path without the router prefix, but some call
    # sites include it; accept either spelling.
    want_full = norm(full)
    fe = [f for f, s in norm_calls if _hit(s, want, want_full)]
    be = []
    for root, _dirs, files in ():
        pass
    rows.append([full, method, file, func, fe, be])

# -------------------------------------------------------- backend callers --
back = []
for root, _dirs, files in os.walk("."):
    if any(s in root for s in ("node_modules", "__pycache__", "dist",
                               ".git", "web/src")):
        continue
    for f in files:
        if f.endswith(".py") and f != "tests.py":
            p = os.path.join(root, f).replace("\\", "/")
            p = p[2:] if p.startswith("./") else p
            if p in ROUTERS:
                continue
            try:
                back.append((p, io.open(p, encoding="utf-8",
                                        errors="ignore").read()))
            except OSError:
                pass

for r in rows:
    full, _m, _f, func = r[0], r[1], r[2], r[3]
    r[5] = [p for p, t in back
            if full in t or re.search(rf"\b{re.escape(func)}\s*\(", t)]

matrix = []
for full, method, file, func, fe, be in rows:
    primary = [f for f in fe if not any(h in f for h in ADVANCED)]
    advanced = [f for f in fe if any(h in f for h in ADVANCED)]
    if primary:
        cls = "USED_PRIMARY"
    elif advanced:
        cls = "USED_ADVANCED"
    elif any("commands.py" in b or b.startswith("audit/") for b in be):
        cls = "USED_BY_TELEGRAM_ONLY"
    elif be:
        cls = "USED_INTERNAL"
    else:
        cls = "UNKNOWN"
    matrix.append((full, method, file, cls, len(fe), len(be)))

by = defaultdict(list)
for m in matrix:
    by[m[3]].append(m)

OUT=[]
print(f"TOTAL ENDPOINTS: {len(matrix)} across {len(ROUTERS)} routers")
print(f"FRONTEND CALL SITES FOUND: {len(callsites)}"
      f"  ({len(set(s for _f, s in norm_calls))} distinct paths)")
print()
for cls in ("USED_PRIMARY", "USED_ADVANCED", "USED_BY_TELEGRAM_ONLY",
            "USED_INTERNAL", "UNKNOWN"):
    print(f"  {cls:24} {len(by.get(cls, [])):>4}")
print()
print("--- per router ---")
per = defaultdict(lambda: defaultdict(int))
for full, _me, file, cls, _a, _b in matrix:
    per[file][cls] += 1
for f in sorted(per):
    tot = sum(per[f].values())
    print(f"  {f.split('/')[-1]:22} {tot:>4}   " +
          "  ".join(f"{k.replace('USED_','')}={v}"
                    for k, v in sorted(per[f].items())))
print()
print(f"--- UNKNOWN: no caller found anywhere ({len(by['UNKNOWN'])}) ---")
for full, method, file, _c, _a, _b in by["UNKNOWN"]:
    print(f"  {method:5} {full}")

# ------------------------------------------------------ matcher self-check --
# A frontend call matching NO route is evidence of a bug HERE, not of a dead
# endpoint. Printed so the numbers above can be trusted rather than believed.
known = set()
for full, _m, _f, _fn in routes:
    known.add(norm(tail_of(full)))
    known.add(norm(full))
unmatched = sorted({s for _f, s in norm_calls
                    if not any(_hit(s, norm(tail_of(r[0])), norm(r[0]))
                               for r in routes)})
print()
print(f"--- frontend calls matching NO route ({len(unmatched)}) ---")
for u in unmatched[:30]:
    print("   ", u)


# ------------------------------------------------------------- markdown --
rows_md = ["# API usage matrix (specification section 65)",
    "",
    "Generated from the source, not from memory. Re-run the audit script to",
    "refresh it.",
    "",
    "**The rule this obeys:** an endpoint with no frontend call is *not*",
    "dead. Telegram commands, workers and other routes are callers too, so",
    "backend call sites are searched as well and anything with no caller at",
    "all is `UNKNOWN` -- never `UNUSED`. Do not delete on this file alone.",
    "",
    f"- **{len(matrix)} endpoints** across {len(ROUTERS)} routers",
    f"- **{len(callsites)} frontend call sites**, "
    f"{len(set(s for _f, s in norm_calls))} distinct paths",
    "",
    "| Classification | Count | Meaning |",
    "|---|---|---|"]
MEAN = {
 "USED_PRIMARY": "called from a page in primary navigation",
 "USED_ADVANCED": "called only from an advanced/deep page",
 "USED_BY_TELEGRAM_ONLY": "no frontend caller; reached from commands/audit",
 "USED_INTERNAL": "no frontend caller; another backend module calls it",
 "UNKNOWN": "no caller found anywhere -- investigate before touching",
}
for cls in ("USED_PRIMARY","USED_ADVANCED","USED_BY_TELEGRAM_ONLY",
            "USED_INTERNAL","UNKNOWN"):
    rows_md.append(f"| `{cls}` | {len(by.get(cls,[]))} | {MEAN[cls]} |")
rows_md += ["", "## Per router", "",
            "| Router | Endpoints | Primary | Advanced | Telegram | Internal | Unknown |",
            "|---|---|---|---|---|---|---|"]
for f in sorted(per):
    d = per[f]
    rows_md.append(f"| `{f}` | {sum(d.values())} | {d.get('USED_PRIMARY',0)} | "
        f"{d.get('USED_ADVANCED',0)} | {d.get('USED_BY_TELEGRAM_ONLY',0)} | "
        f"{d.get('USED_INTERNAL',0)} | {d.get('UNKNOWN',0)} |")
for cls in ("UNKNOWN","USED_INTERNAL","USED_BY_TELEGRAM_ONLY","USED_ADVANCED",
            "USED_PRIMARY"):
    rs = by.get(cls, [])
    if not rs: continue
    rows_md += ["", f"## {cls} ({len(rs)})", "",
                "| Method | Endpoint | Defined in |", "|---|---|---|"]
    for full, method, file, _c, _a, _b in rs:
        rows_md.append(f"| `{method}` | `{full}` | `{file.split('/')[-1]}` |")
NL = chr(10)
io.open("docs/API_USAGE_MATRIX.md", "w", encoding="utf-8",
        newline=NL).write(NL.join(rows_md) + NL)
print("written: docs/API_USAGE_MATRIX.md", len(rows_md), "lines")
