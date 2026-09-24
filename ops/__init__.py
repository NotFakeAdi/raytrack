"""Operations: routing, supervision, self-repair and dashboard QA.

Additive, like every package beside it. `audit/` imports none of this, the
alert path does not read it, and with `OPS_ENABLED` unset every loop in here
returns immediately without touching the store.

What this package is FOR is the gap between "the bot decided something is
interesting" and "a person found out": who hears it, in what shape, how
often, and whether the machinery that produces it is still running. None of
that was owned anywhere before -- delivery was three different code paths,
worker health was eight `asyncio.Task` handles nobody looked at, and the
dashboard's own breakage was discovered by opening it.
"""
