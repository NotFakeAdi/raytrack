"""Refuse an UNBOUNDED Read of a file too big to read whole.

This repo has files an agent should never read whole. `tests.py` is 27,000
lines, `changelog.py` 4,000, `PRODUCTION_REPORT.md` 2,000, and `dist/`
bundles are minified megabyte-long lines. One careless Read of any of them
costs more context than the task it was meant to help. The right move is
always the same: Grep for the symbol or heading, then Read that window with
offset/limit. So this hook only refuses a Read that asks for neither. A
deliberate `limit` always goes through, which makes it a nudge and never a
wall.

Run from .claude/settings.json through `python -c ... runpy`, which needs
no shell syntax. The same string then works whether hooks run in Git Bash,
cmd or PowerShell. The script path comes from CLAUDE_PROJECT_DIR, so it
does not depend on whatever directory the session has cd'd into.

It fails OPEN. Any error, an unreadable file or an unknown input all allow
the Read. A guard that breaks reading is worse than no guard.
"""
import json
import os
import sys

# Documentation is prose and burns context fastest per useful line.
DOC_LINES = 400
CODE_LINES = 1500
MAX_BYTES = 150_000
PASS_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
            ".pdf", ".ipynb", ".svg"}


def allow():
    sys.exit(0)


def deny(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason}}))
    sys.exit(0)


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        allow()
    if event.get("tool_name") != "Read":
        allow()
    args = event.get("tool_input") or {}
    if args.get("limit") or args.get("offset") or args.get("pages"):
        allow()
    path = args.get("file_path") or ""
    if not path or os.path.splitext(path)[1].lower() in PASS_EXT:
        allow()
    try:
        size = os.path.getsize(path)
        if size > 20_000_000:
            lines = None
        else:
            with open(path, "rb") as fh:
                data = fh.read()
            lines = data.count(b"\n") + (0 if data.endswith(b"\n") else 1)
    except OSError:
        allow()
    is_doc = path.lower().endswith((".md", ".txt", ".rst"))
    limit = DOC_LINES if is_doc else CODE_LINES
    if size <= MAX_BYTES and lines is not None and lines <= limit:
        allow()
    name = os.path.basename(path)
    what = "%d lines" % lines if lines is not None else "%d bytes" % size
    how = ("grep -n '^#' for its headings" if is_doc
           else "Grep for the function/symbol with -n")
    deny("%s is %s, too big to read whole (see CLAUDE.md, 'Working in this "
         "repo'). %s, then Read that window with offset/limit. If you really "
         "need all of it, pass an explicit limit." % (name, what, how))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
