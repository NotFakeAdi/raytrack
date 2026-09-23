"""RayTrack's autonomous intelligence subsystem.

A SEPARATE system that lives beside the bot, not inside it.

The bot RayTrack already is -- Telegram commands, watches, deployment
intelligence, the wallet pages -- answers questions a person asked. This
subsystem asks its own: it observes what is happening on five chains, decides
what is worth looking at, investigates the few that earn it, and either lets
them go or hands one to the alert gate the bot already owns.

Three boundaries make that safe, and all three are testable:

* **Nothing here is a dependency of anything there.** No existing command
  imports this package. `autonomous.engine` can be paused
  (`AUTONOMOUS_ENGINE=0`) and every command keeps working, which is what
  `test_the_bot_works_with_the_autonomous_engine_switched_off` asserts.
* **One fact, one owner.** This subsystem owns only its own working state:
  what it has seen, what it is looking at, what it decided and why. Wallet
  money is still `services/wallet_ledger.py`; deployments are still
  `deployments`; funding is still `funding_edges`; relationships are still
  `wallet_relationships`; alerting is still the existing gate. Four
  `autonomous_*` tables carry the rest, so removing this subsystem is
  dropping four tables.
* **System watchers are not personal tracking.** `personal.py` holds what a
  person asked to follow. Nothing in here may write to it. The engine never
  subscribes anybody to anything.

Layout, kept deliberately small so this does not become a second
`commands.py`:

    contract.py        the vocabulary and the deterministic keys
    events.py          normalise, de-duplicate, persist, read back
    watchers.py        the system watcher registry and its lifecycle
    pool_watcher.py    the first real watcher: pools, over the existing feed
    investigations.py  the queue, its checkpoints and its self-follow-up
    decisions.py       evidence -> IGNORE / MONITOR / WATCH / ALERT
    engine.py          the worker that drives all of the above

Nothing in this package calls an LLM, trains a model, or claims to. It is
deterministic intelligence over data the bot already collects.
"""
