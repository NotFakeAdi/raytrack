"""One implementation of each operation, called by every surface.

Telegram calls these. The dashboard calls these. A future Discord front end
would call these. `/watch CA` and a [Watch] button in a browser run the same
function with the same arguments, so they cannot drift -- which is the failure
this layer exists to prevent, and the one CLAUDE.md already records twice under
"two places deciding one fact will drift".

**These are wrappers, not reimplementations.** `watch_service.start` calls
`audit.watch.add`; it does not contain a second copy of the watch logic. The
existing modules stay authoritative and this layer only gives them one door and
one shape of answer. Anything here that started making its own decisions would
be the drift, arriving in the module built to prevent it.

Every function returns a plain dict and never raises for an expected outcome --
a refusal is `{"ok": False, "reason": ...}`, because two callers with different
error conventions is the same drift in a different coat.
"""
