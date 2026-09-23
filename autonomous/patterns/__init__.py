"""Pattern intelligence: what RayTrack has learned from its own observations.

A research layer, and deliberately nothing more. It reads the canonical facts
the rest of the bot already writes, looks for structure that repeats, measures
what happened afterwards against a baseline, and publishes the result with its
sample size attached. It does not alert, it does not trade, it does not
change a threshold, and it owns no fact that another module owns.

Three rules hold the whole package up:

* **No lookahead.** A pattern's features at time T may only use data that
  existed at T. Every observation carries an `as_of`, every feature is read
  from an append-only source, and the outcome is joined from strictly after
  it. A feature read from a column that is UPDATED IN PLACE -- a wallet's
  current worth, a token's current liquidity -- is a fact from the future
  wearing a historical timestamp, and it makes a pattern look excellent and
  mean nothing.
* **Shadow first.** A discovered pattern is a hypothesis. It reaches ACTIVE
  only by being validated on observations it was not discovered from, and
  even then it contributes EVIDENCE to a decision rather than causing an
  alert.
* **The sample travels with the claim.** A pattern seen three times and a
  pattern seen three thousand times must never render the same. Every figure
  here carries its own data state, and "we have not seen enough of this to
  say" is a first-class answer.
"""
