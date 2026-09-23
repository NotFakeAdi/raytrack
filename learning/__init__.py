"""The learning layer: point-in-time training examples, outcomes, shadow models.

Additive and isolated. Nothing in `audit/` imports it, no alert path reads
it, and no model here has an ACTIVE state -- deleting this package would
change nothing the bot says.
"""
