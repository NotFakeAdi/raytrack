"""The autonomous investigation agent. Additive, off by default, shadow-only.

A THIN ORCHESTRATOR. It owns no intelligence of its own: every fact it
reasons over comes from a tool that wraps something this repo already
computes, and the deterministic verdict comes from `autonomous.decisions`,
which is the same assessor the engine has always used. An agent that
recomputed wallet quality would be a second answer to a question that
already has one, and the two would disagree within a month.

Nothing here can send an alert, execute anything, activate a model or a
pattern, or spawn another agent.
"""
