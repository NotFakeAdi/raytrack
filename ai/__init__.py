"""The optional reasoning layer.

Claude explains what the deterministic engine computed. It never computes,
never fetches, never polls, and is never required: no key, no network, an
outage or a malformed response all end with the alert going out exactly as it
did before this package existed.

    tools    thirteen narrow read-only functions -- the only way a model sees
             chain data
    context  the structured brief, plus the cache key that decides when to
             build a new one
    tiers    how significant an alert is, and therefore what may be spent on it
    claude   the model call: cached, routed, bounded, and swallowing every
             failure
    enrich   what runs AFTER an alert is decided, and only then
"""
