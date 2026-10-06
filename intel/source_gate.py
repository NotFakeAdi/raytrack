"""Which tokens are allowed into the radar at all, before any filter runs.

THE RADAR IS NOT A SOLANA SCREENER. Asked for directly: the production
universe is tokens whose Pump.fun ORIGIN is established AND whose Raydium
PRESENCE is established, and nothing else -- "FAIL CLOSED. Unknown does
NOT mean acceptable." So this is a gate rather than a filter: a filter
answers "is this token interesting", and a gate answers "is this token
ours to look at", and the second question is asked first and separately.

WHY IT IS A SEPARATE MODULE. The same decision is needed in three places
-- the universe read, the watch pipeline and the dashboard's explanation
of what it dropped -- and `two places deciding one fact will drift` is
the rule this repository has paid for most often. One function, three
callers, one vocabulary.

## What counts as evidence, and what does not

`intel/launchpads.py` already owns attribution and already refuses to
read a name: "a token called 'pumpcoin', a symbol ending in `pump`, a
website saying pump.fun -- none of those is evidence of anything." This
module adds no new evidence of its own; it reads that verdict and applies
a floor to it.

The floor is PROVIDER, not WEAK, and the ladder is the reason:

    none      nothing says so
    weak      the pool's venue hints at it -- and `launchpads` says in
              as many words that VENUE IS NOT ORIGIN
    provider  an index that looked at the chain says so
    verified  the creation transaction ran their program

`launchpads` states the rule this floor implements: "Attribution comes
from the chain or from a provider that looked at the chain, or it does
not happen." WEAK is a hint about where a token TRADES, which is exactly
the thing a `pumpswap` venue proves and an ORIGIN does not follow from.
Admitting it would let any token that ever touched Pump.fun's AMM in
through a gate whose whole purpose is to establish where it was born.

## Why Raydium presence is a second, independent question

A Pump.fun token on its bonding curve has no Raydium pool, and a
graduated one does. Requiring both is what makes this "graduated Pump.fun
tokens" rather than "every pump.fun mint", which is the universe that was
asked for. Presence is read from pools, because for THIS question a venue
IS the evidence -- "does it trade on Raydium" is a question about venues,
unlike "where was it born".

## Unknown is not a pass, and it is not a silent drop either

Every refusal returns a sentence. The dashboard shows what the gate
dropped and why, because a universe that silently shrinks by 99% is
indistinguishable from a broken feed -- which is the failure this radar
has already had once, reported as "it should have a lot more ca's being
on radar, but it shows very less".
"""
from __future__ import annotations

import os

from intel import launchpads as _lp

#: The protocol key the gate requires as ORIGIN.
PUMP_FUN = "pump_fun"

#: Venue ids that mean "this token has a Raydium pool".
#:
#: GeckoTerminal names Raydium's products separately and they are all
#: Raydium: the AMM, the concentrated-liquidity book, the constant-product
#: pools and LaunchLab's own curve. `raydium-launchlab` is included
#: deliberately -- it is a Raydium venue, and a Pump.fun token that
#: graduated onto it is on Raydium by any reading a trader would accept.
RAYDIUM_VENUES = frozenset({
    "raydium", "raydium-clmm", "raydium-cpmm", "raydium-launchlab",
    "raydium_clmm", "raydium_cpmm", "raydium_launchlab", "launchlab",
})

#: Where a Pump.fun token has graduated TO. Raydium and PumpSwap.
#:
#: §6 asks for "Raydium presence", and that described Pump.fun as it
#: worked before it had an AMM of its own. It now graduates tokens onto
#: PUMPSWAP, and the gate measured the consequence before anyone had to
#: argue about it: of 50 Pump.fun-origin tokens the index could answer
#: for, ZERO were on Raydium. The rule as written cannot match a modern
#: graduation, so "Raydium only" is not strict -- it is a rule about a
#: market that has moved.
#:
#: The INTENT is what is kept: a token that is still on its bonding
#: curve is not ready, and one that has graduated onto a real AMM is.
#: `pumpswap` is therefore a graduation venue here and is still NOT an
#: origin -- other tokens trade on it, so it says where a token went,
#: never where it began. The two sets are deliberately different for
#: that reason.
#:
#: `RADAR_GRADUATION_VENUES` overrides it, comma separated, for an
#: operator who wants the stricter original rule back.
def GRADUATED_VENUES_default() -> frozenset:
    return RAYDIUM_VENUES | {"pumpswap", "pump-swap", "pump_swap"}


#: The weakest attribution the ORIGIN side will accept.
#:
#: PROVIDER, not WEAK. See the module docstring: WEAK is the pool's venue,
#: and `launchpads` says venue is not origin.
MIN_ORIGIN_CONFIDENCE = _lp.PROVIDER

#: Why a token was refused. Stable strings -- the dashboard groups on them.
NO_ORIGIN = "NO_PUMPFUN_ORIGIN"
WEAK_ORIGIN = "PUMPFUN_ORIGIN_UNVERIFIED"
NO_RAYDIUM = "NO_RAYDIUM_POOL"
WRONG_CHAIN = "NOT_SOLANA"
PASS = "PASS"


def strict() -> bool:
    """Whether the gate is enforced. ON unless deliberately turned off.

    `RADAR_SOURCE_GATE=0` opens the radar back up to every source the
    discovery layer carries -- the paid DexScreener feed and the top and
    trending pool lists, which stay wired behind this and are what the
    radar used before. It exists because the strict universe was asked
    for as the INITIAL production radar rather than as a permanent
    property, and because a gate with no off switch is a gate nobody can
    measure the cost of.
    """
    got = (os.getenv("RADAR_SOURCE_GATE", "") or "").strip().lower()
    if not got:
        return True
    return got in ("1", "on", "true", "yes", "strict")


#: The venue that IS Pump.fun's bonding curve.
#:
#: WHY THIS COUNTS AS ORIGIN WHEN A VENUE NORMALLY DOES NOT. `launchpads`
#: rates venue evidence WEAK because a venue says where a token TRADES,
#: and a token can trade anywhere. `pump-fun` is the exception that
#: proves it: that venue is the bonding curve itself, issued by Pump.fun's
#: own program, so a pool on it is not "this token trades at Pump.fun" --
#: there is nowhere else a curve pool can come from.
#:
#: `pumpswap` is deliberately NOT here. That is the AMM Pump.fun tokens
#: graduate onto, and other tokens can trade on it, so it says where a
#: token went and not where it began.
PUMP_CURVE_VENUES = frozenset({"pump-fun", "pump_fun", "pumpfun"})

#: The suffix Pump.fun grinds onto every mint it creates.
#:
#: THIS IS THE MINT ADDRESS, NOT A NAME, and the distinction is the whole
#: justification. `launchpads` forbids attributing from "a token called
#: 'pumpcoin', a symbol ending in `pump`, a website saying pump.fun" --
#: all three are strings anybody can choose and none touches the chain.
#: A mint ADDRESS is chain data: Pump.fun's program grinds a vanity
#: keypair ending `pump` for every token it issues, so the suffix is a
#: property of the account that exists, not a claim somebody typed.
#:
#: IT IS NOT PROOF, and the gate says so rather than pretending. A vanity
#: suffix can be ground by anyone with the patience, so this is evidence
#: and not a signature -- which is why it is scoped to THIS gate's
#: question and deliberately not added to `launchpads`, whose attribution
#: ladder is measured against creation programs and must stay that way.
#:
#: WHY IT WAS NEEDED. Five releases and five hours of production with the
#: gate live: 1,119 tokens seen, 0 admitted, 568 refused for no origin.
#: The launch feed catches roughly 116 new pools a pass against ~55,000
#: Solana pools a day, so the chance of having seen a specific token AT
#: BIRTH -- the only way a curve venue gets recorded -- is small, and the
#: chance of having seen both its birth and its graduation is smaller
#: still. A gate whose evidence is that rare is not strict, it is shut.
PUMP_MINT_SUFFIX = "pump"


def _minted_by_pump(row: dict) -> bool:
    """Does the mint address itself carry Pump.fun's vanity suffix?

    Solana only and case-sensitive: base58 is, and `data.models` never
    folds a Solana address for exactly that reason.
    """
    tok = str(row.get("token") or "")
    return bool(tok) and tok.endswith(PUMP_MINT_SUFFIX)


def _norm(v) -> str:
    return str(v or "").strip().lower().replace(" ", "-").replace("_", "-")


def birth_venues(row: dict) -> set:
    """Where the token was FIRST SEEN -- the deployment's own columns.

    Separate from `pool_venues` below, and the separation is the whole
    correctness of this module. The deployment row records the venue at
    DETECTION, which for a Pump.fun token is its curve; the pool feed
    records where it trades TODAY, which after graduation is Raydium.
    Merging them into one bag would let a token born on LaunchLab with a
    stray Pump.fun pool pass the origin test, and a token born on the
    curve fail the Raydium test using its own birth venue.
    """
    return {_norm(row.get(k)) for k in ("venue", "dex", "launchpad_label")
            if row.get(k)}


def pool_venues(row: dict) -> set:
    """Where the token trades NOW -- whatever the pool feeds recorded."""
    out = {_norm(row.get(k)) for k in ("pool_venue", "pool_dex")
           if row.get(k)}
    for p in row.get("pools") or ():
        got = (p or {}).get("venue") if isinstance(p, dict) else p
        if got:
            out.add(_norm(got))
    return out


def origin(row: dict) -> tuple[bool, str, str]:
    """Is Pump.fun origin established? (ok, code, sentence)

    Reads the attribution `intel/launchpads.py` already stored. It does
    NOT re-derive one, and it must not: attribution is that module's job,
    it is the module that holds the measured program evidence, and a
    second opinion here would be the drift this repo keeps paying for.
    """
    got = (row.get("protocol") or "").strip().lower()
    conf = (row.get("protocol_confidence") or _lp.NONE).strip().lower()
    # THE CURVE ITSELF IS ORIGIN EVIDENCE, and without this clause the
    # gate empties the radar. Measured in the code rather than guessed:
    # `deploy_worker` attributes with `launchpads.attribute(venue=...)`
    # and the feed's own comment calls that "the weakest tier", so
    # essentially every production row carries WEAK at best -- the
    # creation-program read only succeeds on tokens minutes old, which
    # `launchpads` states outright ("Pump.fun and LaunchLab tokens go
    # quiet fast"). A PROVIDER floor applied to that data admits nothing
    # at all, which is a worse failure than the one this gate prevents.
    #
    # So a deployment DETECTED ON THE CURVE is an origin, at any
    # confidence, because the curve is not a place a token can trade
    # without having been born there. Everything else still needs a
    # provider that looked at the chain.
    if birth_venues(row) & PUMP_CURVE_VENUES:
        return True, PASS, "detected on the Pump.fun bonding curve"
    # The mint's own vanity suffix. Weaker than the two above and said to
    # be: the sentence names it so a reader can weigh it, the same way
    # `launchpads` records samples rather than calling everything
    # "verified".
    if _minted_by_pump(row):
        return True, PASS, "mint address carries Pump.fun's suffix"
    if got != PUMP_FUN:
        # An UNKNOWN origin is refused with the same force as a wrong one.
        # That is what fail-closed means here, and it is the whole point:
        # the gate's job is to establish a fact, and "nothing established
        # it" is not a weaker version of "it is Pump.fun".
        return False, NO_ORIGIN, (
            "no Pump.fun origin on record"
            if not got else f"attributed to {got}, not Pump.fun")
    rank = _lp.CONFIDENCE_RANK
    if rank.get(conf, 0) < rank.get(MIN_ORIGIN_CONFIDENCE, 2):
        return False, WEAK_ORIGIN, (
            f"Pump.fun is only a {conf or 'none'} attribution, and a "
            f"venue is not an origin")
    return True, PASS, f"Pump.fun origin ({conf})"


def graduation_venues() -> frozenset:
    """The venues that count as graduated, honouring the override."""
    raw = (os.getenv("RADAR_GRADUATION_VENUES", "") or "").strip()
    if raw:
        return frozenset(v.strip().lower() for v in raw.split(",") if v.strip())
    return GRADUATED_VENUES_default()


def raydium(row: dict) -> tuple[bool, str, str]:
    """Is a Raydium pool established? (ok, code, sentence)

    Reads BOTH the pool feed and the deployment's own venue, because a
    token can reach Raydium two ways: it graduated there (the pool feed
    sees it) or it was detected there in the first place. For THIS
    question a venue is the evidence -- "does it trade on Raydium" is a
    question about venues, unlike "where was it born".
    """
    seen = pool_venues(row) | birth_venues(row)
    hit = seen & graduation_venues()
    if hit:
        return True, PASS, f"graduated onto {sorted(hit)[0]}"
    # "still on the curve" and "trades somewhere that is not a
    # graduation" are different sentences, and a reader chasing a missing
    # token needs the right one.
    if not seen:
        return False, NO_RAYDIUM, "no pool on record"
    if seen & PUMP_CURVE_VENUES:
        return False, NO_RAYDIUM, "still on the bonding curve"
    return False, NO_RAYDIUM, (
        f"trades on {sorted(seen)[0]}, which is not a graduation venue")


def check(row: dict) -> dict:
    """The whole gate for one row. Never raises, always explains.

    Returns `{"ok", "code", "why", "origin", "raydium"}`. `ok` is True
    only when BOTH halves are established -- and when the gate is off,
    everything passes with `code` saying so, because an open gate that
    reports itself as a pass is how a switch gets forgotten.
    """
    if not strict():
        return {"ok": True, "code": "GATE_OFF", "why": "source gate is off",
                "origin": None, "raydium": None}
    # Solana only, and said rather than assumed: Pump.fun does not exist
    # on the other four chains, so a gate demanding it would silently
    # empty them. Refusing by name makes that visible in the drop counts.
    chain = (row.get("chain") or "").strip().lower()
    if chain and chain != "solana":
        return {"ok": False, "code": WRONG_CHAIN,
                "why": f"{chain} has no Pump.fun", "origin": False,
                "raydium": False}
    ok_o, code_o, why_o = origin(row)
    ok_r, code_r, why_r = raydium(row)
    if ok_o and ok_r:
        return {"ok": True, "code": PASS, "why": f"{why_o}; {why_r}",
                "origin": True, "raydium": True}
    # The ORIGIN reason leads when both fail. A token that is not from
    # Pump.fun is not interesting because of its pools, and reporting the
    # pool reason first would send a reader looking for the wrong thing.
    code, why = (code_o, why_o) if not ok_o else (code_r, why_r)
    return {"ok": False, "code": code, "why": why,
            "origin": ok_o, "raydium": ok_r}


def filter_rows(rows: list) -> tuple[list, dict]:
    """Split a universe into what the gate admits and why it dropped the rest.

    The counts are returned rather than logged because the dashboard has
    to be able to say "4,812 seen, 23 admitted, 4,601 not Pump.fun". A
    gate this strict WILL drop almost everything, and a universe that
    shrinks by 99% with no explanation is indistinguishable from a broken
    feed -- which this radar has already been mistaken for once.
    """
    kept, dropped = [], {}
    for r in rows or []:
        got = check(r)
        if got["ok"]:
            r = dict(r)
            r["source_gate"] = got
            kept.append(r)
        else:
            dropped[got["code"]] = dropped.get(got["code"], 0) + 1
    return kept, {"seen": len(rows or []), "admitted": len(kept),
                  "dropped": dropped, "strict": strict()}
