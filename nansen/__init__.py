"""Optional Nansen enrichment. Additive: delete this package and the bot runs.

Nothing here is imported at module level by anything that decides an alert,
and the whole layer is off unless `NANSEN_ENABLED=1`. The split mirrors the
rest of the repo: `providers/nansen.py` knows URLs, this package knows what
the answers mean.
"""
