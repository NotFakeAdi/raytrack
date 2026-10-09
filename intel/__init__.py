"""Deterministic wallet intelligence. Every number here is computed by code.

That is the Phase 3 boundary and it is a hard one: **no model calculates a
blockchain fact.** Trades arrive already read -- `flows.py` for the webhook,
the history backfill (`providers/evm_pairing.py`) for the past -- and from
them come positions, features from positions, scores from features -- each
step readable, testable and arguable. A later phase may put a model in front
of these numbers to explain them; nothing may put one behind them to produce
them.

(`decoders` and `trades`, a pool-event reader nothing in production ever
called, were deleted on the 2026-10-09 brief.)

    prices      what something was worth, kept separate, never zero
    positions   quantity, cost, realised and unrealised P&L
    features    countable facts about a wallet, or None
    scores      ten independent judgements, each carrying its evidence
    funding     who paid for whom
    relations   links between wallets, and a refusal to over-read them
    profile     all of it, in one document, with its own data_quality
    incremental new activity updates what it touches, and nothing else

Two rules run through all of it, and both come from CLAUDE.md rather than from
this phase: a failed lookup is not a finding, and unknown is not zero. In this
package they show up as `None` returns and as sample-size gates -- a wallet
with four trades gets `smart_money: None`, which means "we cannot say" and
never "no".

Additive, like `data/`: `audit/` does not import this, and deleting the
directory leaves the bot working exactly as before.
"""
