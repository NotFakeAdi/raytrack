"""Outside data providers, behind one set of rules (`providers/core.py`).

Additive like `data/` and `intel/`: `audit/` imports nothing from here, the
alert path never waits on it, and a deployment with none of these keys set
runs exactly as it did -- every call answers UNAVAILABLE and says which env
var would change that. `registry.py` decides which provider answers which
question on which chain.
"""
