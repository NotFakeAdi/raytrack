"""What is actually being served: the dashboard bundle's own build record
beside the backend's release, commit and process start.

The owner, 2026-10-24: "source code and release notes describe improvements,
but the live interface sometimes appears almost unchanged". `dist/` is
committed and served from disk with no build step on Railway, so a source
change nobody rebuilt is a change nobody deployed -- and nothing said so.

The Vite build (`vite.config.ts`, `raytrackBuildInfo`) writes
`dist/build.json` with a CONTENT hash of the dashboard's source. This module
hashes the deployed source the same way. Equal = the served bundle was built
from exactly this source ("verified"); different = the bundle is stale
against the source shipped beside it ("mismatch"); either side unread =
"unknown", never verified.

The hash: every file under `src/` plus `SOURCE_FILES`, sorted by POSIX
relative path, each as `path NUL content NUL` with CRLF folded to LF (Git
checks out CRLF on Windows and LF on Linux). `vite.config.ts` computes the
identical bytes; `test_the_committed_dashboard_build_is_built_from_the_
committed_source` holds the two together and fails the gate on a stale
`dist/`.

Railway names the commit and the deployment in env vars
(`RAILWAY_GIT_COMMIT_SHA`, `RAILWAY_DEPLOYMENT_ID`); it gives no deploy
TIME, so the time said is when THIS PROCESS started -- a deploy or a
restart -- and is labelled so. Nothing here is a secret.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
#: Files outside src/ whose change changes the bundle.
SOURCE_FILES = ("index.html", "package.json", "tsconfig.json", "vite.config.ts")

_STARTED = time.time()
_CACHE: dict = {}


def source_hash(web: str = WEB) -> str | None:
    """sha256 over the dashboard source as described above; None when the
    source is not there to read (never a hash of nothing)."""
    src = os.path.join(web, "src")
    if not os.path.isdir(src):
        return None
    paths = []
    for root, _dirs, files in os.walk(src):
        for f in files:
            full = os.path.join(root, f)
            paths.append(os.path.relpath(full, web).replace(os.sep, "/"))
    paths += [f for f in SOURCE_FILES if os.path.isfile(os.path.join(web, f))]
    h = hashlib.sha256()
    for rel in sorted(paths):
        with open(os.path.join(web, rel), "rb") as fh:
            body = fh.read().replace(b"\r\n", b"\n")
        h.update(rel.encode("utf-8") + b"\0" + body + b"\0")
    return h.hexdigest()


def bundle_record(web: str = WEB) -> dict | None:
    """`dist/build.json` as the build wrote it, or None (a build from before
    the record, or no dist)."""
    try:
        with open(os.path.join(web, "dist", "build.json"), encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def _short(v: str | None, n: int = 12) -> str | None:
    v = (v or "").strip()
    return v[:n] or None


def status(release: str | None = None) -> dict:
    """The served bundle, the backend and whether they match. The hashes are
    computed once per process (the deployed files do not change under it)."""
    if "source" not in _CACHE:
        try:
            _CACHE["source"] = source_hash()
        except OSError:
            _CACHE["source"] = None
        _CACHE["bundle"] = bundle_record()
    src, rec = _CACHE["source"], _CACHE["bundle"] or {}
    built = rec.get("src_hash")
    if src and built:
        state = "verified" if src == built else "mismatch"
        why = ("the served dashboard was built from exactly the source "
               "deployed beside it" if state == "verified" else
               "the served dashboard was built from different source than "
               "is deployed -- dashboard/web/dist was not rebuilt")
    else:
        state = "unknown"
        why = ("the bundle carries no build record (built before records "
               "existed)" if not built else "the deployed source could not "
               "be read")
    return {
        "frontend": {"entry": rec.get("entry"), "built_at": rec.get("built_at"),
                     "release_at_build": rec.get("release"),
                     "src_hash": _short(built)},
        "backend": {"release": release,
                    "commit": _short(os.environ.get("RAILWAY_GIT_COMMIT_SHA")),
                    "branch": (os.environ.get("RAILWAY_GIT_BRANCH") or None),
                    "deployment": _short(os.environ.get("RAILWAY_DEPLOYMENT_ID"), 8),
                    "process_started_at": int(_STARTED)},
        "source_hash": _short(src),
        "compatibility": state,
        "why": why,
    }
