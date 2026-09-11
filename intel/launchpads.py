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

## What was actually measured

Two passes, 2026-09-11. The first sampled 36 live launches from the
new-pools feed -- useful for validating pump.fun and useless for deciding
what exists, which is why there was a second.

The second enumerated every venue GeckoTerminal lists on Solana (33 of them),
pulled real launches PER VENUE, and read each token's own creation
transaction. A program counts as a launchpad's identifier only if it appears
in EVERY launch sampled for that launchpad AND in NO launch sampled for any
other -- the second half is the false-positive check, and without it the SPL
token program would look like a perfect identifier for all of them.

    launchpad            program                                        seen
    Pump.fun             6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P    5/5
    Raydium LaunchLab    LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj    3/3
    Boop.fun             boop8hVGQGqehUK2iVEMEnMrL5RbjywRzHKBmBE7ry4    6/6
    Bags.fm              FEE2tBhCKAt7shrod19QttSVREUYPiyMzoku1mL1gqVK   5/5
    Printr V2            T8HsGYv7sMk3kTnyaRqZrbRPuntYzdh12evXBkprint    4/4
    Meteora DBC          dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN    3/3
    Moonit               MoonCVVNZFSYkqNXP6bxHLPL6QQJiMagDL3qcqUQTrG    2/2
    Dexlab               EeHfbcv8g1qE4wdWF3gWNrzYia3jYJngR44Fuijd5CiJ   1/1

Every one of those is in this file because it was observed. Nothing is
looked up from memory -- an address written from memory attributes
confidently and wrongly, which is worse than UNKNOWN. `samples` records how
many launches each was confirmed against, so a reader can weigh Dexlab's one
against Boop's six rather than being told both are "verified".

## The negative results, which are findings too

**Moonshot has no program of its own.** Seven launches read from that venue,
zero exclusive programs -- they run on Meteora DBC's curve. So a Moonshot
launch is attributed to Meteora DBC by the chain, and only a provider label
can say the front end was Moonshot. Recorded rather than papered over.

**Jupiter Studio is the same story**, which is why §3 asks for the split. The
routing side creates nothing and can never be an origin. The Studio side
issues through Meteora DBC, so the chain evidence says `meteora_dbc` and the
name "Jupiter Studio" can only come from provider metadata.

**Pump.fun and LaunchLab tokens go quiet fast.** Their mints exceed a
1000-signature page within minutes, so walking back to the creation
transaction fails on anything but a fresh token -- the same clock the
production resolver races. Both were confirmed from new-pool tokens minutes
old.

**Stonk.fun and tren.ch are not listed by GeckoTerminal at all** among its 33
Solana venues, and nothing in the current provider set names them. They stay
in the registry with no program and report UNVERIFIED, which is the true
statement: not "they are inactive", but "this build cannot tell".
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
# Lower-case, and named CONF_* where it would otherwise collide with the
# upper-case STATUS of the same word below. A confidence and a status are
# different things -- one describes an attribution, the other describes a
# protocol's coverage -- and sharing a symbol made the collision silent.
CONF_PROVIDER = PROVIDER
CONF_VERIFIED = "verified"
CONFIDENCE_RANK = {NONE: 0, WEAK: 1, PROVIDER: 2, CONF_VERIFIED: 3}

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
# §4. Six states, and the distinction between the middle two is the one that
# matters: "we have never confirmed this protocol's program" and "we know its
# program, we looked, and nothing launched" are completely different
# statements about the SYSTEM, and reporting both as NOT_DETECTED told an
# operator that a gap in our coverage was a quiet hour on the platform.
VERIFIED = "VERIFIED"                    # its own program, seen in this window
PROVIDER_CONFIRMED = "PROVIDER_CONFIRMED"  # an index named it; no program of ours
PARTIAL = "PARTIAL"                      # attributed, but only weakly
NOT_DETECTED = "NOT_DETECTED"            # program KNOWN, checked, nothing seen
UNVERIFIED = "UNVERIFIED"                # no program confirmed; cannot say
UNSUPPORTED = "UNSUPPORTED"              # not attributable here at all, ever

# Kept as an alias so older callers and stored rows keep meaning what they
# meant. `UNPROVEN` was this file's word for both of the two states above.
UNPROVEN = UNVERIFIED
LIVE = VERIFIED


class Protocol(dict):
    """One launch platform. A dict so it stores and serialises unchanged."""

    @property
    def key(self) -> str:
        return self["key"]


def _p(key, display_name, *, chain="solana", protocol_type=LAUNCHPAD,
       programs=(), aliases=(), venues=(), detection=UNVERIFIED,
       attribution=NONE, source=None, notes=None, samples=0) -> Protocol:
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
        # How many independent launches the program was confirmed against.
        # §6: one coincidence is not verification, and a reader deserves to
        # weigh a 1 against a 6 rather than being told both are "verified".
        samples=samples,
        source=source, notes=notes)


# The registry. §5 and §10: adding a launchpad is adding a ROW -- a name,
# whatever program IDs were confirmed, the labels providers use for it and the
# venues it trades on. No detector branch, no code change.
#
# `detection` is the starting position only. `/deployerstatus` reports what
# the detector has actually recorded, and §4's distinction lives there: a
# protocol with a KNOWN program that saw nothing this window is NOT_DETECTED,
# while one whose program was never confirmed is UNVERIFIED. Those are
# statements about two different things and must not share a word.
PROTOCOLS: dict[str, Protocol] = {p["key"]: p for p in (

    # ---- chain-verified: our own program evidence -----------------------
    _p("pump_fun", "Pump.fun",
       programs=("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",),
       aliases=("pump.fun", "pumpfun", "pump-fun", "pump"),
       venues=("pump-fun", "pumpswap"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=5,
       source="creation program, corroborated by Jupiter",
       notes="Program in 5 of 5 creation transactions read, agreeing with "
             "Jupiter on every one."),

    _p("bonk_fun", "Bonk.fun / LaunchLab",
       programs=("LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj",),
       aliases=("bonk.fun", "bonkfun", "letsbonk", "lets-bonk", "launchlab",
                "raydium-launchlab", "raydium launchlab"),
       venues=("raydium-launchlab", "launchlab"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=3,
       source="creation program",
       notes="Bonk.fun issues through Raydium LaunchLab, so they share one "
             "program and one entry -- splitting them would be two names for "
             "one piece of evidence."),

    _p("boop_fun", "Boop.fun",
       programs=("boop8hVGQGqehUK2iVEMEnMrL5RbjywRzHKBmBE7ry4",),
       aliases=("boop.fun", "boopfun", "boop"), venues=("boop-fun", "boop"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=6,
       source="creation program",
       notes="Program in 6 of 6 launches read."),

    _p("bags", "Bags.fm",
       programs=("FEE2tBhCKAt7shrod19QttSVREUYPiyMzoku1mL1gqVK",),
       aliases=("bags", "bags.fm", "bags-fm"), venues=("bags-fm", "bags"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=5,
       source="creation program",
       notes="Program in 5 of 5 launches read and in no other venue's. It is "
             "a FEE program rather than the issuance program itself, which "
             "is why the note says so: it identifies a Bags launch reliably "
             "in this sample without being the instruction that mints."),

    _p("printr", "Printr",
       programs=("T8HsGYv7sMk3kTnyaRqZrbRPuntYzdh12evXBkprint",
                 "L2TExMFKdjpN9kozasaurPirfHy9P8sbXoAN1qA3S95"),
       aliases=("printr", "printr.fun", "printr-v2"),
       venues=("printr-v2", "printr"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=4,
       source="creation program",
       notes="Program in 4 of 4 launches read."),

    _p("meteora_dbc", "Meteora DBC",
       programs=("dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN",),
       aliases=("met-dbc", "meteora-dbc", "meteora dbc", "meteora"),
       venues=("meteora-dbc", "meteora-damm-v2"),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=3,
       source="creation program, corroborated by Jupiter",
       notes="Shared infrastructure: Moonshot and Jupiter Studio launches "
             "resolve here on the chain evidence, because that is what they "
             "actually issue through."),

    _p("moonit", "Moonit",
       programs=("MoonCVVNZFSYkqNXP6bxHLPL6QQJiMagDL3qcqUQTrG",),
       aliases=("moonit",), venues=("moonit",),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=2,
       source="creation program",
       notes="Two launches only. Thinner than the rest and said so."),

    _p("dexlab", "Dexlab",
       programs=("EeHfbcv8g1qE4wdWF3gWNrzYia3jYJngR44Fuijd5CiJ",),
       aliases=("dexlab",), venues=("dexlab",),
       detection=NOT_DETECTED, attribution=VERIFIED, samples=1,
       source="creation program",
       notes="ONE launch. §6 warns against declaring a protocol verified "
             "from a single coincidence, so treat this as provisional -- it "
             "is exclusive in the sample and the sample is one."),

    # ---- named by a provider; no program of our own ---------------------
    #
    # These are attributable, just not from the chain. A provider that read
    # the chain naming the launchpad is real evidence -- it is simply weaker
    # than running their program, and the confidence says which.
    _p("moonshot", "Moonshot",
       aliases=("moonshot",), venues=("moonshot",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=7,
       source="provider metadata only",
       notes="Seven launches read from this venue and NOT ONE exclusive "
             "program: Moonshot issues through Meteora DBC. So the chain "
             "says meteora_dbc and only a provider label can say the front "
             "end was Moonshot. A negative result, kept."),

    _p("jupiter_studio", "Jupiter Studio",
       aliases=("jupiter studio", "jup studio", "studio"),
       venues=(),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only",
       notes="§3's split. Jupiter Studio ISSUES, unlike Jupiter's router -- "
             "but it issues through Meteora DBC, so the creation transaction "
             "names DBC and the Studio name can only come from metadata."),

    _p("stonk_fun", "Stonk.fun",
       aliases=("stonk.fun", "stonkfun", "stonk"), venues=("stonk",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only",
       notes="Not among the 33 Solana venues GeckoTerminal lists, and no "
             "provider in this build names it. UNVERIFIED means this build "
             "cannot tell -- not that the platform is inactive."),

    _p("tren_ch", "tren.ch",
       aliases=("tren.ch", "trench", "trenches"), venues=("trench",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only",
       notes="As Stonk.fun: not listed by any provider here."),

    _p("heaven", "Heaven",
       aliases=("heaven",), venues=("heaven",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only",
       notes="Listed by GeckoTerminal; no pool returned during discovery, so "
             "no creation transaction could be read."),

    _p("believe", "Believe",
       aliases=("believe", "believe.app"), venues=("believe",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only"),

    _p("daos_fun", "Daos.fun",
       aliases=("daos.fun", "daosfun"), venues=("daos-fun",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only",
       notes="Listed by GeckoTerminal; its tokens were too busy to walk back "
             "to a creation transaction during discovery."),

    _p("virtuals", "Virtuals",
       aliases=("virtuals", "virtuals-solana"), venues=("virtuals-solana",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only"),

    _p("token_mill", "Token Mill",
       aliases=("token mill", "token-mill", "tokenmill"),
       venues=("token-mill",),
       detection=UNVERIFIED, attribution=PROVIDER, samples=0,
       source="provider metadata only"),

    # ---- on the list, and deliberately NOT an origin ---------------------
    _p("jupiter", "Jupiter (routing)",
       protocol_type=AGGREGATOR,
       aliases=("jupiter", "jup", "jup.ag"), venues=("jupiter",),
       detection=UNSUPPORTED, attribution=NONE,
       source="routing metadata",
       notes="§3's other half. Routing is not issuance: a Jupiter route says "
             "a token can be traded, never that Jupiter made it. Its data is "
             "used heavily as EVIDENCE about other protocols, which is a "
             "different role from being one. Jupiter Studio is a separate "
             "entry because it genuinely issues."),
)}

ALL = list(PROTOCOLS.values())
UNKNOWN = "unknown"


# Names that resolve to another entry, because the two share one piece of
# evidence and splitting them would be two names for one program.
#
# `launchlab` is Bonk.fun's issuance backend: the same
# `LanMV9sAd7...` program serves both, so the chain cannot tell them apart
# and pretending otherwise would be a filter that silently matched the wrong
# thing. The entry is displayed as "Bonk.fun / LaunchLab" for that reason.
KEY_ALIASES = {
    "launchlab": "bonk_fun",
    "letsbonk": "bonk_fun",
    "raydium_launchlab": "bonk_fun",
    "bags_fm": "bags",
    "printr_v2": "printr",
}


def get(key: str | None) -> Protocol | None:
    k = str(key or "").lower()
    return PROTOCOLS.get(k) or PROTOCOLS.get(KEY_ALIASES.get(k, ""))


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
            out.update({"protocol": key, "confidence": CONF_VERIFIED,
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
