"""Which launch platform a token came from, and how sure we are.

§1-§3. One registry, read by the detector, the alert evaluator, the settings
menu, the dashboard and `/deployerstatus` -- so a protocol somebody selects is
the same protocol the detector attributes and the same one the status command
reports on.

## The rule this file exists to enforce

**Never attribute a protocol from a name.** §3 is explicit and it is the whole
reason for the evidence model below: a token called "pumpcoin", a symbol
ending in `pump`, a website saying pump.fun -- none of those is evidence of
anything. Anyone can call a token anything. Attribution comes from the chain
or from a provider that looked at the chain, or it does not happen.

## What was actually measured, 2026-09-11

Against 36 live Solana launches sampled from GeckoTerminal's new-pools feed,
cross-read with Jupiter and with the creation transaction itself:

    jupiter named a launchpad for   33 of 36
    pump.fun                        28
    met-dbc (Meteora curve)          5
    named nothing                    3

And the creation transactions, which is the strong evidence:

    pump.fun   6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P   in 5 of 5
    met-dbc    dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN   in 3 of 3

Those two program IDs are in this file because they were observed, not because
they were looked up. Every other protocol below has NO program ID recorded,
and `attribution_capability` says so rather than implying one.

## The uncomfortable measurement, kept

Of the ten platforms the brief names, **one -- pump.fun -- appeared in that
sample at all.** The other nine did not. That is not proof they are dead; the
sample is thirty-six tokens from one minute of one feed. But it is the reason
`detection_capability` starts at UNPROVEN for them rather than at LIVE, and
why `/deployerstatus` reports what the detector has actually seen rather than
what this file lists. §29: a protocol is not live because its checkbox exists.

`met-dbc` is in the registry and is NOT on the brief's list. It is here
because it was measured: 14% of the sample. A registry that carried only the
names somebody asked for would be a registry that cannot describe what the
system is actually looking at.
"""
from __future__ import annotations

# ---------------------------------------------------------- protocol types
#
# §1: an aggregator is not a token creator, and labelling one as the launch
# platform would put Jupiter's name on a token Jupiter merely routes.
LAUNCHPAD = "LAUNCHPAD"        # creates tokens; a launch here is a launch
AMM = "AMM"                    # a pool venue; says where it trades
AGGREGATOR = "AGGREGATOR"      # routes across venues; creates nothing
FACTORY = "FACTORY"            # a deployment contract, not a consumer product
UNKNOWN_TYPE = "UNKNOWN"

# ------------------------------------------------- how sure, and from what
#
# Ordered worst to best so a caller can compare without a lookup table.
NONE = "none"
WEAK = "weak"            # the pool's venue hints at it; venue is not origin
PROVIDER = "provider"    # an index that looked at the chain says so
VERIFIED = "verified"    # the creation transaction ran the protocol's program
CONFIDENCE_RANK = {NONE: 0, WEAK: 1, PROVIDER: 2, VERIFIED: 3}

# How an attribution was reached. Stored beside the verdict, because "Jupiter
# told us" and "the creation transaction ran their program" are different
# claims and a card that cannot tell them apart is guessing out loud.
BY_PROGRAM = "creation_program"
BY_PROVIDER = "provider_metadata"
BY_VENUE = "pool_venue"

# --------------------------------------------- what the detector has shown
#
# NOT a configuration. These describe what has been OBSERVED, and
# `/deployerstatus` overrides them with live counts -- this is only the
# starting position for a protocol nothing has seen yet.
LIVE = "LIVE"                  # attributed from real evidence, recently
PARTIAL = "PARTIAL"            # named by a provider, no program ID of our own
UNPROVEN = "UNPROVEN"          # in the registry, never yet observed here
UNSUPPORTED = "UNSUPPORTED"    # cannot be attributed by this build at all


class Protocol(dict):
    """One launch platform. A dict so it stores and serialises unchanged."""

    @property
    def key(self) -> str:
        return self["key"]


def _p(key, display_name, *, chain="solana", protocol_type=LAUNCHPAD,
       programs=(), aliases=(), venues=(), detection=UNPROVEN,
       attribution=NONE, source=None, notes=None) -> Protocol:
    return Protocol(
        key=key, display_name=display_name, chain=chain,
        protocol_type=protocol_type,
        # The strong evidence. Empty means we have never confirmed one, and
        # `attribute` will not invent it.
        programs=tuple(programs),
        # What a provider calls it. Matched against provider METADATA only --
        # never against a token's own name or symbol (§3).
        aliases=tuple(a.lower() for a in aliases),
        # Pool venues associated with it. The weakest signal: a venue says
        # where a token trades, which is not where it was born.
        venues=tuple(v.lower() for v in venues),
        detection_capability=detection,
        attribution_capability=attribution,
        source=source, notes=notes)


# The registry. Order is the order the settings menu renders.
PROTOCOLS: dict[str, Protocol] = {p["key"]: p for p in (

    # ---- measured, with our own program evidence ------------------------
    _p("pump_fun", "Pump.fun",
       programs=("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",),
       aliases=("pump.fun", "pumpfun", "pump-fun", "pump"),
       venues=("pump-fun", "pumpswap"),
       detection=LIVE, attribution=VERIFIED,
       source="creation program + jupiter metadata",
       notes="Program seen in 5 of 5 creation transactions read "
             "2026-09-11, agreeing with Jupiter on all of them."),

    _p("meteora_dbc", "Meteora DBC",
       programs=("dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN",),
       aliases=("met-dbc", "meteora-dbc", "meteora dbc"),
       venues=("meteora-dbc", "meteora-damm-v2"),
       detection=LIVE, attribution=VERIFIED,
       source="creation program + jupiter metadata",
       notes="Not on the requested list. Present because it was measured: "
             "5 of 36 sampled launches, program in 3 of 3 read."),

    # ---- named by the brief, not observed in the sample -----------------
    #
    # Aliases only. No program ID is guessed: an address written from memory
    # would attribute confidently and wrongly, which is worse than UNKNOWN.
    # Each moves to LIVE the moment the detector records a real attribution,
    # and `/deployerstatus` reports the count rather than this field.
    _p("bonk_fun", "Bonk.fun",
       aliases=("bonk.fun", "bonkfun", "letsbonk", "lets-bonk", "raydium-launchlab"),
       venues=("launchlab", "raydium-launchlab"),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only",
       notes="No creation program confirmed here. Attributed only if a "
             "provider names it."),

    _p("bags", "Bags",
       aliases=("bags", "bags.fm"), venues=("bags",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("launchlab", "LaunchLab",
       aliases=("launchlab", "raydium launchlab"), venues=("launchlab",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("moonshot", "Moonshot",
       aliases=("moonshot", "moonit"), venues=("moonshot",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("boop_fun", "Boop.fun",
       aliases=("boop.fun", "boopfun", "boop"), venues=("boop",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("stonk_fun", "Stonk.fun",
       aliases=("stonk.fun", "stonkfun", "stonk"), venues=("stonk",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("tren_ch", "tren.ch",
       aliases=("tren.ch", "trench", "trenches"), venues=("trench",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    _p("printr", "Printr",
       aliases=("printr", "printr.fun"), venues=("printr",),
       detection=UNPROVEN, attribution=PROVIDER,
       source="jupiter metadata only"),

    # ---- on the list, and deliberately NOT a launchpad -------------------
    _p("jupiter", "Jupiter",
       protocol_type=AGGREGATOR,
       aliases=("jupiter", "jup", "jup.ag"), venues=("jupiter",),
       detection=UNSUPPORTED, attribution=NONE,
       source="routing metadata",
       notes="An aggregator. §1: it routes across venues and creates "
             "nothing, so it can never be a token's origin. Kept in the "
             "registry so the answer to 'why is Jupiter never attributed' "
             "is written down rather than absent. Jupiter's data is used "
             "heavily -- as EVIDENCE about other protocols, which is a "
             "different role from being one."),
)}

ALL = list(PROTOCOLS.values())
UNKNOWN = "unknown"


def get(key: str | None) -> Protocol | None:
    return PROTOCOLS.get(str(key or "").lower())


def keys() -> list[str]:
    return [p["key"] for p in ALL]


def display(key: str | None) -> str:
    """What a card calls it. An unattributed launch says so."""
    p = get(key)
    if p:
        return p["display_name"]
    return "Unknown launchpad" if key in (None, "", UNKNOWN) else str(key)


def selectable() -> list[dict]:
    """What the settings menu offers, with the honesty attached.

    An aggregator is listed and cannot be selected as an origin filter,
    because filtering on "launched by Jupiter" would match nothing forever
    and look like a broken setting rather than an impossible one.
    """
    return [{"key": p["key"], "name": p["display_name"],
             "type": p["protocol_type"],
             "selectable": p["protocol_type"] != AGGREGATOR,
             "detection": p["detection_capability"],
             "attribution": p["attribution_capability"],
             "note": p.get("notes")}
            for p in ALL]


def _by_program() -> dict:
    out = {}
    for p in ALL:
        for prog in p["programs"]:
            out[prog] = p["key"]
    return out


_PROGRAM_INDEX = _by_program()


def attribute(*, programs=None, provider_name=None, venue=None) -> dict:
    """Which launch platform, from evidence only. Never from a name.

    Every argument is evidence ABOUT THE CHAIN:

        programs       program IDs in the creation transaction
        provider_name  what an index that read the chain calls the launchpad
        venue          the pool's DEX, which is where it trades

    A token's own name, symbol, description and website are deliberately not
    parameters. There is no argument to pass them as, which is the strongest
    way to stop somebody passing them -- §3 is a rule that has to survive the
    next person, not just this commit.

    Returns the verdict, how it was reached, how sure, and the evidence, so
    a card can show its working and a reader can disagree with it.
    """
    out = {"protocol": UNKNOWN, "confidence": NONE, "method": None,
           "evidence": None, "corroborated": False}

    # 1. The creation transaction ran their program. Unambiguous.
    for prog in (programs or []):
        key = _PROGRAM_INDEX.get(str(prog))
        if key:
            out.update({"protocol": key, "confidence": VERIFIED,
                        "method": BY_PROGRAM, "evidence": str(prog)})
            break

    # 2. An index that read the chain names it. Matched against the
    #    provider's LAUNCHPAD field only -- never a token name.
    named = None
    if provider_name:
        low = str(provider_name).strip().lower()
        for p in ALL:
            if low in p["aliases"]:
                named = p["key"]
                break
    if named:
        if out["protocol"] == UNKNOWN:
            out.update({"protocol": named, "confidence": PROVIDER,
                        "method": BY_PROVIDER,
                        "evidence": str(provider_name)})
        elif named == out["protocol"]:
            # Two independent sources agreeing is worth recording; it is what
            # made the program map trustworthy in the first place.
            out["corroborated"] = True
        else:
            # They disagree. The chain wins and the disagreement is KEPT --
            # reducing it to the winner is how the one interesting case
            # becomes invisible.
            out["corroborated"] = False
            out["evidence"] = (f"{out['evidence']}; provider said "
                               f"{provider_name}")

    # 3. The venue, which is the weakest and never upgrades a real answer.
    #    A token can be born on one protocol and trade on another -- measured:
    #    a met-dbc launch was seen trading on pumpswap.
    if out["protocol"] == UNKNOWN and venue:
        low = str(venue).strip().lower()
        for p in ALL:
            if low in p["venues"]:
                out.update({"protocol": p["key"], "confidence": WEAK,
                            "method": BY_VENUE, "evidence": str(venue)})
                break

    # An aggregator is never an origin, however it was reached.
    p = get(out["protocol"])
    if p and p["protocol_type"] == AGGREGATOR:
        return {"protocol": UNKNOWN, "confidence": NONE, "method": None,
                "evidence": f"{p['display_name']} routes rather than creates",
                "corroborated": False}
    return out


def is_launchpad(key: str | None) -> bool:
    p = get(key)
    return bool(p and p["protocol_type"] == LAUNCHPAD)
