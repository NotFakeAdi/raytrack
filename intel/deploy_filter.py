"""Stage 2: the cheap "is this obviously irrelevant" pass.

§3 puts this before any enrichment for a reason. Roughly fifty-five thousand
pools a day arrive on Solana alone, and the only way that is affordable is if
almost all of them are dismissed for free -- from the row itself and from
what is already on record, with no provider call whatsoever.

Two rules run through it, both from §18:

**Excluded is not deleted.** Every exclusion is stored with its code, its
reason and its confidence. A wallet dismissed as a bot today is a wallet
somebody can look up tomorrow, and the deployment history that makes a future
verdict possible only exists if the boring rows were kept.

**Activity is not automation.** A busy deployer and a bot both produce a lot
of deployments. What separates them is rhythm and repetition, not volume --
`intel/scores.py` already refuses that collapse for wallets and the same
refusal applies here. Nothing in this module calls a wallet a bot for being
prolific; that verdict comes from the stored behavioural scores or not at all.
"""
from __future__ import annotations

from intel import funding
from intel import deploy_resolution as _rs

# The codes §18 asks to store rather than delete.
CEX = "CEX"
INFRASTRUCTURE = "INFRASTRUCTURE"
BOT = "BOT"
MM = "MM"
ARBITRAGE = "ARBITRAGE"
NO_DEPLOYER = "NO_DEPLOYER"
NOT_TRADEABLE = "NOT_TRADEABLE"
STALE = "STALE"
# Detected before it has a pool. NOT a dismissal: it is the expected state
# of a token the creation scan found early, and it is the whole reason that
# scan exists. It blocks the ALERT (nobody can buy it yet) and not the
# enrichment (who deployed it is exactly what we want to know).
AWAITING_POOL = "AWAITING_POOL"
# An established token minting again. Not a launch, and cheap to establish:
# a token we have seen mint in an earlier window cannot be being created now.
# §A3, and the whole reason USDC was in the deployment record.
ESTABLISHED_TOKEN = "ESTABLISHED_TOKEN"

# Which settings toggle governs which code, so §22's checkboxes map to
# behaviour in one place rather than at each call site.
GOVERNED_BY = {CEX: "exclude_cex", BOT: "exclude_bot", MM: "exclude_mm",
               ARBITRAGE: "exclude_arb", INFRASTRUCTURE: "exclude_infra"}

# Score at or above which a stored behavioural verdict is acted on. Matches
# the discovery pipeline's vetoes so one wallet cannot be a bot on one page
# and a candidate on another.
# How many separate transactions a token's supply may appear in and still
# read as a launch. A creation mints in ONE transaction; the allowance covers
# a launch that mints a team allocation or an LP position separately.
#
# Measured 2026-09-12 against the explorer's own creation record, one scan
# window per chain, 143 emitted candidates: every confirmed creation minted
# in exactly one transaction in one block, while 21 provably established
# tokens -- and 17 the explorer could not resolve -- minted in three or more.
# Refuting on it costs a stored integer and saves the explorer call that was
# previously the only way to learn the same thing.
MAX_CREATION_MINT_TXS = 2

BOT_VETO = 70.0
MM_VETO = 70.0
ARB_VETO = 70.0

# Launchpad factories seen deploying on each chain, measured 2026-09-10 from
# the `to` address of real deployment transactions. These are INFRASTRUCTURE
# as deployers -- if a factory itself ever resolves as the deployer, the human
# was not found and the row must not claim one.
#
# They are deliberately NOT used to exclude the humans who call them. Most
# launches on Base and Robinhood go through exactly one of these, so treating
# a factory user as infrastructure would exclude the entire chain.
KNOWN_FACTORIES = {
    "base": {
        "0x814643195a74e6662dcccd681d70cfb36af4ee21",   # seen on Clanker-style launches
        "0x9f54942b5ac21255b54469528857cbff4cf7f027",
    },
    "bnb": {
        "0x07cb61618b69234d954022ff738a015548715533",
        "0x5c952063c7fc8610ffdb798152d69f0b9550762b",
    },
    "robinhood": {
        "0xe33e9e479df8802cb0866d5d05258bec4cf62948",
        "0x7ed598bcef8bd9edd8c97a195c6d13f40801ec7e",
    },
    "ethereum": set(),
    "solana": set(),
}

# Addresses that are never a person on any chain.
NULL_ADDRESSES = {
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dead",
    "11111111111111111111111111111111",              # Solana System Program
}


def is_factory(chain: str, address: str | None) -> bool:
    return bool(address) and address.lower() in {
        a.lower() for a in KNOWN_FACTORIES.get(chain, set())}


def free_exclusion(event: dict, resolution: dict | None = None,
                   settings: dict | None = None) -> tuple[str, str] | None:
    """Dismiss this deployment using only the row and the resolution.

    Returns (code, reason) or None. Costs nothing -- no query, no provider
    call -- which is what makes fifty-five thousand a day affordable.
    """
    s = settings or {}

    # A token the CREATION scan found has no pool yet by definition, and
    # dismissing it here for that reason threw away the only rows that feed
    # could contribute -- they were stored and then never examined, so the
    # scan detected launches nobody ever looked at. It is allowed through to
    # deployer resolution; `awaiting_pool` below stops it alerting.
    # §A3/§B2. The free rejection, and the largest one: a contract that has
    # minted in a PREVIOUS scan window is not being created now. Launching
    # happens once; minting is routine. Measured 2026-09-11, essentially
    # every event the chain-wide mint scan produces is an established token
    # (ethereum 14/14, base 7/14 with the rest unresolvable, zero confirmed
    # creations), so this rejects most of the feed for the cost of reading a
    # column -- before anything expensive is spent on it.
    if int(event.get("mint_windows") or 0) > 1:
        return (ESTABLISHED_TOKEN,
                f"minted in {int(event['mint_windows'])} separate scan "
                f"windows; an established token, not a launch")

    # The same evidence one step sharper, and the reason it matters: the rule
    # above only fires on a token's SECOND sighting, so the first sighting of
    # every established token still spent the explorer call that established
    # nothing. Supply that appeared across several transactions in several
    # blocks was not created in this window. Both counts are required: a
    # launch that mints twice inside one block keeps its candidacy.
    txs = int(event.get("mint_txs") or 0)
    blocks = int(event.get("mint_blocks") or 0)
    if txs > MAX_CREATION_MINT_TXS and blocks > 1:
        return (ESTABLISHED_TOKEN,
                f"supply minted in {txs} separate transactions across "
                f"{blocks} blocks; routine minting, not a launch")

    awaiting = (event.get("kind") in _rs.CREATION_CANDIDATES
                and not event.get("liq_usd"))
    if not event.get("tradeable") and not awaiting:
        return (NOT_TRADEABLE,
                "no meaningful liquidity yet — nothing could be bought")
    if not event.get("fresh") and not awaiting:
        return (STALE, "the feed showed this one late; not a live event")

    dep = (resolution or {}).get("deployer")
    if not dep:
        # §37 and A6: this is "we could not tell", not "there is no
        # deployer". The detail now leads with the semantic STATE, so a rate
        # limit, a closed history window and a genuinely unknown deployer
        # stop rendering as the same dismissal -- they were all
        # `NO_DEPLOYER` plus an unparseable sentence, and the dashboard drew
        # a provider having a bad minute as a judgement about the token.
        r = resolution or {}
        state = r.get("resolution") or _rs.classify(r.get("reason"))
        return (NO_DEPLOYER,
                f"{state}: {r.get('reason') or _rs.label(state)}")

    low = dep.lower()
    if low in {a.lower() for a in NULL_ADDRESSES}:
        return (INFRASTRUCTURE, "deployed by a system address, not a wallet")

    chain = event.get("chain") or ""
    if s.get("exclude_infra", True) and is_factory(chain, dep):
        # The factory resolved as the deployer itself, which means the human
        # behind it was not found. Reporting the factory as a rich deployer
        # would be a card naming the wrong party with full confidence.
        return (INFRASTRUCTURE, "a launch factory, not the wallet behind it")

    if s.get("exclude_cex", True) and funding.is_exchange(chain, dep):
        return (CEX, "a known exchange address")
    return None


def scored_exclusion(scores: dict | None,
                     settings: dict | None = None) -> tuple[str, str] | None:
    """Dismiss on behavioural verdicts we have ALREADY computed and stored.

    Reads only; it never triggers scoring. A wallet nobody has profiled comes
    back with nothing here and is not excluded -- absence of a bot score is
    not evidence of a human, and refusing on it would silently drop every
    deployer the intelligence engine has not reached yet.
    """
    if not scores:
        return None
    s = settings or {}
    for code, key, floor in ((BOT, "bot", BOT_VETO),
                             (MM, "mm", MM_VETO),
                             (ARBITRAGE, "arbitrage", ARB_VETO)):
        if not s.get(GOVERNED_BY[code], True):
            continue
        row = scores.get(key) or {}
        value = row.get("value") if isinstance(row, dict) else row
        if value is None:
            continue                       # unmeasured is not innocent or guilty
        if float(value) >= floor:
            conf = (row.get("confidence") if isinstance(row, dict) else None)
            return (code, f"stored {key} score {float(value):.0f}"
                          + (f" ({conf} confidence)" if conf else ""))
    return None


def awaiting_pool(event: dict) -> bool:
    """True when this is a creation we found before anyone could buy it.

    Its own function rather than a flag on the exclusion, because the two
    answers genuinely differ: it is worth ENRICHING (we want the deployer)
    and not worth ALERTING (there is nothing to act on yet). One boolean
    serving both is how it ended up filtered out of both.
    """
    return bool(event.get("kind") in _rs.CREATION_CANDIDATES
                and not event.get("liq_usd"))
