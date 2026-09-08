"""The durable data foundation: Postgres in production, SQLite everywhere else.

Additive by construction. Nothing in this package is imported by the alert
path's decision-making, nothing here can raise into a card, and deleting the
whole directory leaves the bot working exactly as it did before -- which is the
property that made it safe to add underneath a bot that is already live.

    from data import store          # the one import anything else needs
    store.setup()                   # idempotent; safe on every boot
    store.repo.record_alert(...)    # best-effort, never raises

`store` is the facade in data/store.py. Reach past it into engine/repo/cache
only inside this package and in tests.
"""
