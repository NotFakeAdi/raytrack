"""Holder classification.

Every threshold is a parameter. The defaults are a starting point, not a
recommendation: calibrate them against tokens whose outcome you already know
before trusting the labels. Untuned heuristics produce confident, specific,
wrong numbers, which is worse than no tool at all.

Labels are not exclusive. A wallet can be fresh AND bundled AND insider-linked,
which is the loudest signal there is. primary_label picks the most damning one
for grouping; the full set is shown on the row.
"""
from .known_services import is_service
from .solana import dormancy_gap, waking_span

DAY = 86400

LABELS = [
    "team",
    "bundle",
    "sniper",
    "insider_linked",
    # Identity, from GMGN. Above the timing labels because who a wallet is
    # outranks when it arrived: a known KOL taking a position is a different
    # event from an anonymous one doing the same thing at the same minute.
    "kol",
    "smart_money",
    "bot",
    # Arbitrage is a strategy, not a statement about who presses the button, so
    # it gets its own label rather than being folded into "bot". It still
    # changes what a position means -- the balance is inventory rather than
    # conviction -- which is why it is worth saying at all.
    "arb",
    # Asserted by a person rather than inferred. The bot has no way to tell a
    # market maker from a busy trader -- it tried, and was wrong -- but somebody
    # who recognises one can say so.
    "mm",
    "scam",
    "fresh",
    "new_holder",
    # Two dormancy tiers, longest first so primary_label prefers the notable one.
    "dormant_10d",
    "dormant_7d",
    "exchange",
    # Size tiers are descriptive, not accusations. They rank below the suspicion
    # labels so a bundled wallet still reads as bundled first.
    "whale",
    "rich",
    "fish",
    "shrimp",
    "normal",
]

FLAGGED = {"team", "bundle", "sniper", "insider_linked"}
SIZE_TIERS = {"whale", "rich", "fish", "shrimp"}

LABEL_NAMES = {
    "rich": "Rich holders",
    "whale": "Whale holders",
    "new_holder": "Just arrived",
    "kol": "KOL",
    "smart_money": "Smart money",
    "bot": "Bot",
    "exchange": "Potential exchange",
    "arb": "Arbitrage",
    "mm": "Market maker",
    "scam": "Scam",
}


def label_name(l: str) -> str:
    return LABEL_NAMES.get(l, l.replace("_", " "))


# Labels that keep a wallet in the report however small it is. Timing is the one
# thing worth as much as money here.
#
# new_holder is deliberately NOT in this set. On a token minted an hour ago every
# holder arrived inside the window, so exempting them made all fifty "notable" —
# fifty wallets holding $1,700 each, which is the exact list the floor exists to
# suppress.
NOTABLE_REGARDLESS = {"fresh", "dormant_7d", "dormant_10d"}

DEFAULTS = {
    "freshAgeDays": 7,
    "freshMaxTx": 15,
    "dormantShortDays": 7,
    "dormantLongDays": 10,
    "bundleSlotWindow": 2,
    "bundleMinGroup": 3,
    "bundleRequireShared": True,
    "sniperMaxSlots": 60,
    "insiderMaxHops": 3,
    # Size is dollars held across the whole wallet, not share of this one token.
    # Bands are contiguous and must ascend.
    # Rich from $20K (.182, the owner's bands): whale $100K+, rich $20K to
    # $100K -- the same words the dashboard's Discovery uses.
    "fishUsd": 5000,
    "richUsd": 20000,
    "whaleUsd": 100000,
    # Exchange is a pure size test. Transaction count saturates at the
    # enrichment ceiling, so a rule built on it is broken in both directions:
    # unreachable above the cap, indiscriminate below it.
    # An exchange is diversified by nature: it holds customer money in a lot of
    # things at once. Size alone said the opposite -- one wallet with $7.7m in a
    # single memecoin and dust either side of it was called an exchange, which
    # is exactly what it is not.
    "exchangeMinPositionUsd": 100_000,
    "exchangeMinPositions": 5,
    "newHolderHours": 24,
    "gmgnStatsTop": 25,
    "minNotableUsd": 50000,
    "topN": 50,
}

BOUNDS = {
    "topN": (10, 100), "freshAgeDays": (1, 90), "freshMaxTx": (1, 500),
    "dormantShortDays": (1, 730), "dormantLongDays": (1, 730),
    "bundleSlotWindow": (1, 20), "bundleMinGroup": (2, 20),
    "sniperMaxSlots": (1, 1000), "insiderMaxHops": (1, 5),
    "fishUsd": (1000, 200000), "richUsd": (1000, 500000), "whaleUsd": (1000, 1_000_000),
    "exchangeMinPositionUsd": (25_000, 5_000_000),
    "exchangeMinPositions": (2, 50), "newHolderHours": (1, 168),
    "gmgnStatsTop": (0, 25), "minNotableUsd": (0, 500000),
}


def normalise_params(raw: dict | None = None) -> dict:
    """Clamped here as well as in the UI, so nothing absurd reaches a scan."""
    p = dict(DEFAULTS)
    for key, (lo, hi) in BOUNDS.items():
        v = (raw or {}).get(key)
        if isinstance(v, (int, float)) and v == v:
            p[key] = min(hi, max(lo, v))
    p["bundleRequireShared"] = (raw or {}).get("bundleRequireShared", True) is not False

    # The long tier must sit above the short one, or the buckets overlap and
    # every dormant wallet lands in whichever is tested first.
    if p["dormantLongDays"] <= p["dormantShortDays"]:
        p["dormantLongDays"] = p["dormantShortDays"] + 1
    # Size bands must ascend, or a wallet matches a higher tier before a lower
    # one can be reached and whole categories go silently unused.
    if p["richUsd"] <= p["fishUsd"]:
        p["richUsd"] = p["fishUsd"] + 1
    if p["whaleUsd"] <= p["richUsd"]:
        p["whaleUsd"] = p["richUsd"] + 1
    return p


def is_notable(h: dict, params: dict) -> bool:
    """Does this holder belong in the report at all?

    Everything scanned is still classified and still counted in the totals —
    this only decides what is shown. A wallet whose portfolio could not be priced
    has an unknown net worth, so it cannot be shown to clear the floor.
    """
    if any(l in NOTABLE_REGARDLESS for l in h["labels"]):
        return True
    return h.get("usdKnown") is True and (h.get("usdTotal") or 0) >= params["minNotableUsd"]


def is_unremarkable(h: dict) -> bool:
    return not any(
        l in FLAGGED or l in ("fresh", "exchange", "kol", "smart_money", "bot", "new_holder")
        or l.startswith("dormant")
        for l in h["labels"]
    )


def _add(h: dict, label: str, reason: str):
    if label not in h["labels"]:
        h["labels"].append(label)
    h["reasons"].append({"label": label, "text": reason})


def _rank(l: str) -> int:
    try:
        return LABELS.index(l)
    except ValueError:
        return 99


def classify_all(holders: list[dict], token: dict, params: dict, insider_hops: dict | None = None):
    p = params
    hops_map = insider_hops or {}
    launch_ts = token.get("launchTs") or 0
    launch_slot = token.get("launchSlot") or 0
    deployer = token.get("deployer")
    import time as _t
    now = int(_t.time())

    _flag_bundles(holders, p, token.get("chain") or "solana")

    for h in holders:
        if deployer and h["owner"] == deployer:
            _add(h, "team", "this wallet deployed the token")

        # Exchange: breadth, not size. An exchange holds customer money in many
        # things at once, so what marks one is several large positions rather
        # than one large wallet. Size alone flagged a wallet with $7.7m in a
        # single memecoin and dust either side of it -- the opposite of custodial.
        #
        # Still a prompt to go and look rather than a finding: a fund or a
        # treasury looks the same from here, which is why the size tier below is
        # assigned as well rather than suppressed.
        if h.get("usdKnown"):
            big = [x for x in (h.get("positions") or [])
                   if (x.get("usd") or 0) >= p["exchangeMinPositionUsd"]]
            if len(big) >= p["exchangeMinPositions"]:
                _add(h, "exchange",
                     f"{len(big)} separate positions worth "
                     f"{_money(p['exchangeMinPositionUsd'])} or more "
                     f"({_money(h.get('usdTotal', 0))} in total) — spread like a "
                     "custodial wallet, confirm on an explorer")

        # Just arrived: first received this token inside the window. Nothing to
        # do with wallet age — a two-year-old whale that bought an hour ago is
        # exactly who this is for. Measured against scan time, so re-running a
        # token surfaces what changed.
        if h.get("entryTs") and now - h["entryTs"] <= p["newHolderHours"] * 3600:
            _add(h, "new_holder", f"first bought {_ago(now - h['entryTs'])} ago")

        # Fresh: created just before the launch and barely used since.
        if h.get("firstTxTs") and (h.get("entryTs") or launch_ts):
            age_at_entry = (h.get("entryTs") or launch_ts) - h["firstTxTs"]
            if 0 <= age_at_entry <= p["freshAgeDays"] * DAY and (h.get("txCount") or 0) < p["freshMaxTx"]:
                _add(h, "fresh", f"wallet was {_days(age_at_entry)} old when it bought,"
                                 f" {h.get('txCount', 0)} txs total")

        # Dormant: silence, then it woke up for this specific token.
        gap = dormancy_gap(h.get("recentTs") or [], h.get("entryTs") or 0)
        h["wokeSec"] = waking_span(h.get("recentTs") or [], h.get("entryTs") or 0)
        h["dormantGapSec"] = gap
        h["dormantGapDays"] = gap // DAY if gap else None
        h["lastActiveBeforeTs"] = (h["entryTs"] - gap) if gap else None
        if gap and gap >= p["dormantLongDays"] * DAY:
            _add(h, "dormant_10d", f"inactive for {_days(gap)} before buying,"
                                   f" over the {p['dormantLongDays']}d tier")
        elif gap and gap >= p["dormantShortDays"] * DAY:
            _add(h, "dormant_7d", f"inactive for {_days(gap)} before buying,"
                                  f" over the {p['dormantShortDays']}d tier")

        # Sniper: in early, with no traceable link to the deployer.
        if launch_slot and h.get("entrySlot"):
            delta = h["entrySlot"] - launch_slot
            if 0 <= delta <= p["sniperMaxSlots"] and "bundle" not in h["labels"]:
                _add(h, "sniper", f"entered {delta} slot{'' if delta == 1 else 's'} after deploy")

        # Insider: the funding graph reaches the deployer in a few hops.
        hops = hops_map.get(h["owner"])
        if hops is not None and 0 < hops <= p["insiderMaxHops"]:
            _add(h, "team" if hops == 1 else "insider_linked",
                 "funded directly by the deployer" if hops == 1
                 else f"{hops} funding hops from the deployer")

        # Size tier, by what the wallet is worth rather than share of one token.
        # An exchange's float is customer money, so `exchange` outranks every
        # size tier in LABELS and stays the primary label — every aggregate
        # reads it as an exchange. The tier is still assigned so the row says
        # how big the wallet is, which matters now the exchange test is size
        # alone and will sometimes be wrong about a real whale.
        if h.get("usdKnown"):
            worth = _money(h["usdTotal"])
            in_stables = (f", {_money(h['stableUsd'])} of it in stables"
                          if (h.get("stableUsd") or 0) >= p["whaleUsd"] else "")
            if h["usdTotal"] >= p["whaleUsd"]:
                _add(h, "whale", f"{worth} across all holdings{in_stables}")
            elif h["usdTotal"] >= p["richUsd"]:
                _add(h, "rich", f"{worth} across all holdings")
            elif h["usdTotal"] >= p["fishUsd"]:
                _add(h, "fish", f"{worth} across all holdings")
            else:
                _add(h, "shrimp", f"{worth} across all holdings")

        if not h["labels"]:
            _add(h, "normal", "nothing unusual")

    for h in holders:
        h["primaryLabel"] = min(h["labels"], key=_rank)
    return holders


def _flag_bundles(holders: list[dict], p: dict, chain: str = "solana"):
    """Wallets whose entries land in the same slot window as several others were
    almost certainly submitted together. With bundleRequireShared on, a shared
    funder is also required, which kills the false positives on a busy launch
    where unrelated buyers collide in one slot.

    A SERVICE is not a shared funder (.197). This is the second same-slot,
    shared-funder grouper in the codebase and it was the one without the
    exclusion `audit/coordination.py` has had since `.155`: an exchange hot
    wallet funds millions of addresses, so "these six were funded by the same
    address" is true of half a busy launch and means nothing. The rule the
    other grouper states is the rule here -- one service list
    (`audit/known_services.py`), never a second, and never an address added
    from volume.
    """
    buckets: dict[int, list[dict]] = {}
    for h in holders:
        if not h.get("entrySlot"):
            continue
        buckets.setdefault(h["entrySlot"] // max(p["bundleSlotWindow"], 1), []).append(h)

    for group in buckets.values():
        if len(group) < p["bundleMinGroup"]:
            continue
        funders = [h["funder"] for h in group
                   if h.get("funder") and not is_service(chain, h["funder"])]
        shared = len(funders) > len(set(funders))
        if p["bundleRequireShared"] and not shared:
            continue
        for h in group:
            reason = (f"{len(group)} wallets entered within {p['bundleSlotWindow']}"
                      f" slot{'' if p['bundleSlotWindow'] == 1 else 's'}")
            if shared:
                reason += " sharing a funder"
            _add(h, "bundle", reason)


# --- identity, applied after the GMGN records land ---

# Which frontend a wallet trades through. GMGN returns these alongside the
# behavioural tags and they look identical in a list, but they describe the tool,
# not the trader — "Tagged: padre, axiom" beside a holding invites a reader to
# take it for a finding.
NOISE_TAGS = {"padre", "axiom", "photon", "bullx", "gmgn", "fomo", "bloom",
              "trojan", "top_renamed", "fresh_wallet"}

IDENTITY = [
    ("kol", "kol", "GMGN lists this wallet as a KOL"),
    # Being among the most followed or copied is the same fact as being a KOL for
    # every purpose here: the entry is public and other people trade behind it.
    ("top_followed", "kol", "GMGN lists it among the most followed wallets"),
    ("top_copytraded", "kol", "GMGN lists it among the most copy-traded wallets"),
    ("smart_money", "smart_money", "GMGN tags it as smart money"),
    ("smart_degen", "smart_money", "GMGN tags it as a smart degen"),
    ("pump_smart", "smart_money", "GMGN tags it as smart on pump.fun"),
    ("renowned", "smart_money", "GMGN tags it as a renowned trader"),
    ("app_smart_money", "smart_money", "GMGN tags it as app smart money"),
    ("launchpad_smart", "smart_money", "GMGN tags it as smart on launchpads"),
    # A bot's balance is inventory, not conviction. Its own label because it
    # changes what a position means rather than how much to like it.
    ("sandwich_bot", "bot", "GMGN tags it as a sandwich bot"),
    ("mev_bot", "bot", "GMGN tags it as an MEV bot"),
    # Not "bot". GMGN applies this tag broadly and it was responsible for every
    # bot call in a forty-wallet sample. It says what the wallet is doing, not
    # whether a person is doing it.
    ("arbitrager", "arb", "GMGN tags it as an arbitrageur, so the balance is inventory"),
]

KOL_FOLLOWERS = 10000


def apply_trader_tags(holders: list[dict]):
    """Identity labels from GMGN, applied after the records land.

    These cannot come from classify_all: that runs before the GMGN pass, because
    the pass only looks up the holders classification decided were worth showing.
    """
    for h in holders:
        g = h.get("gmgn") or {}
        tags = [str(t).lower() for t in (g.get("tags") or [])]
        followers = g.get("followers") or 0
        handle = g.get("twitter")

        # Named tags first, so the specific reason wins; the follower rule below
        # is a fallback for wallets GMGN has not labelled.
        for tag, label, reason in IDENTITY:
            if tag not in tags:
                continue
            who = (f"{reason} (@{handle}, {_fmt(followers)} followers)"
                   if handle and followers else reason)
            _add(h, label, who)

        # The copy-trading tag has been renamed before, so this matches the
        # concept rather than a name that will quietly stop firing.
        copied = next((t for t in tags if "copy" in t), None)
        if copied and "kol" not in h["labels"]:
            _add(h, "kol", f'GMGN tags it "{copied.replace("_", " ")}", so others trade behind it')

        if handle and followers >= KOL_FOLLOWERS and "kol" not in h["labels"]:
            _add(h, "kol", f"@{handle} has {_fmt(followers)} followers, so the entry is public")

        if h["labels"]:
            h["primaryLabel"] = min(h["labels"], key=_rank)
    return holders


# --- short formatters, used inside reason strings ---

def _fmt(n) -> str:
    try:
        return f"{float(n):,.0f}"
    except (TypeError, ValueError):
        return str(n)


def _money(usd) -> str:
    n = float(usd or 0)
    if n >= 1e6:
        return f"${n / 1e6:.0f}M" if n >= 1e7 else f"${n / 1e6:.1f}M"
    if n >= 1e3:
        return f"${n / 1e3:.0f}k" if n >= 1e5 else f"${n / 1e3:.1f}k"
    return f"${round(n)}"


def _days(seconds: int) -> str:
    d = seconds // DAY
    if d >= 1:
        return f"{d} day{'' if d == 1 else 's'}"
    h = seconds // 3600
    if h >= 1:
        return f"{h} hour{'' if h == 1 else 's'}"
    return f"{max(1, seconds // 60)} min"


def _ago(seconds: int) -> str:
    h = seconds // 3600
    if h >= 24:
        return _days(seconds)
    if h >= 1:
        return f"{h} hour{'' if h == 1 else 's'}"
    return f"{max(1, seconds // 60)} min"
