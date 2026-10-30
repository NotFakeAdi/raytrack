"""Coordinated buying on a WATCHED token, from rows the bot already has.

§16C asks for same-block / near-identical-timestamp buying and buys
within N seconds. That existed here already and could only be reached ONE
way: inside a
`/scan` somebody asked for. `audit/coordination.py` reads scan HOLDERS,
which means a holder scan, which means provider calls per token -- so a
watched token was never examined for it unless a person typed the
contract in.

This answers the same question from `trades`, which the webhook already
writes for every tracked wallet, so it costs one indexed read per
watched token and no provider call at all. That is the only reason it
can run on a pass rather than on request.

## It is a different EVIDENCE BASE, and says so

`audit/coordination.py` buckets by SLOT, which is as close to "the same
block" as Solana gets, and it sees every holder of the token. This sees
only TRACKED wallets and buckets by SECONDS, because a trade row carries
a timestamp and not a slot.

Those are genuinely weaker inputs and the verdict says which it used
rather than letting a reader assume the stronger one. Two wallets a
scan would have put in the same slot can be two seconds apart here; two
that are two seconds apart may be in different blocks. So the window is
wider than a slot and the claim is correspondingly smaller.

NOTHING HERE IS "VERIFIED". The rule `audit/coordination.py` states
holds for this module exactly: no bundle-proof source is read, a tight
window is a PATTERN, and nothing says who controls a wallet. `verified`
is 0 here too, for the same reason and with the same sentence.
"""
from __future__ import annotations

#: How far apart two buys can be and still be called together.
#:
#: Thirty seconds, and it is wider than a slot ON PURPOSE. Solana blocks
#: are about 400ms, so a slot-based check sees "the same block"; a
#: timestamp sees "about the same moment". Pretending a timestamp can
#: resolve a block would be claiming precision the input does not carry,
#: so the window is loose and the verdict is modest.
WINDOW_SECONDS = 30

#: Wallets needed before a group is a group.
#:
#: Three. Two wallets buying within half a minute of each other happens
#: constantly on anything with volume, and calling that coordination
#: would bury the real groups under noise.
MIN_GROUP = 3

#: ...and a group has to be worth the words.
MIN_GROUP_USD = 2_000.0

COORDINATED = "COORDINATED ACTIVITY"

#: The same sentence `audit/coordination.py` carries, because it is the
#: same limitation and two spellings of it would drift.
VERIFIED_WHY = ("no bundle-proof source (block-engine bundle ids) is read, "
                "so nothing is marked verified")
BASIS = ("tracked wallets only, bucketed by timestamp rather than slot -- "
         "a weaker reading than a holder scan's")


def _usd(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def groups(trades: list, *, window: int = WINDOW_SECONDS,
           min_group: int = MIN_GROUP) -> list[dict]:
    """Coordinated buy groups in one token's trades, biggest first.

    `trades` are rows with `wallet`, `ts` and `usd`.

    Pure. No store, no provider, no clock -- the caller supplies
    everything, which is what makes the thresholds testable against a
    fixed set of rows.
    """
    rows = [r for r in (trades or [])
            if r.get("wallet") and r.get("ts") is not None]
    if len(rows) < min_group:
        return []
    rows.sort(key=lambda r: int(r["ts"]))

    out = []
    i = 0
    while i < len(rows):
        # A SLIDING WINDOW, not fixed buckets. Fixed buckets split a
        # group that straddles a boundary -- five wallets inside eleven
        # seconds become three and two if the edge falls between them,
        # and neither half is a group any more.
        j = i
        seen = {}
        while j < len(rows) and int(rows[j]["ts"]) - int(rows[i]["ts"]) <= window:
            w = rows[j]["wallet"]
            # One wallet buying five times in a window is one wallet.
            # Counting the trades would make a single DCA look like a
            # bundle, which is the loudest possible false positive.
            seen.setdefault(w, []).append(rows[j])
            j += 1
        if len(seen) >= min_group:
            members = list(seen)
            total = sum(_usd(t.get("usd")) or 0.0
                        for ts in seen.values() for t in ts)
            if total >= MIN_GROUP_USD:
                out.append(_shape(members, seen, rows[i], rows[j - 1],
                                  total))
            i = j            # a wallet belongs to one group, the first
        else:
            i += 1
    out.sort(key=lambda g: (-g["wallets"], -(g["usd"] or 0)))
    return out


def _shape(members, seen, first, last, total) -> dict:
    span = int(last["ts"]) - int(first["ts"])
    # An unpriced buy adds $0 to `total`, so with any of them the total is a
    # FLOOR -- counted here so the card can say "at least", never a sum
    # passed off as the whole.
    unpriced = sum(1 for ts in seen.values() for t in ts
                   if _usd(t.get("usd")) is None)
    why = [f"{len(members)} wallets bought within {span}s"]
    why.append(f"{'at least ' if unpriced else ''}${total:,.0f} combined")
    return {
        "kind": COORDINATED,
        "wallets": len(members),
        "members": sorted(members),
        "usd": round(total, 2),
        "unpriced": unpriced,
        "span_seconds": span,
        "first_ts": int(first["ts"]),
        # Never "verified", and the reason travels with the verdict so a
        # card cannot imply one it does not have.
        "verified": 0,
        "verified_why": VERIFIED_WHY,
        "basis": BASIS,
        "why": " · ".join(why),
    }
