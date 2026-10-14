"""What kind of address a shared FUNDER is -- and so whether sharing it links
anybody.

THE REPORT (owner, 2026-10-14, a wallet page's LINKED WALLETS): "one of 25
wallets probably run by one operator", the rows mostly "through another
member of the group", over shared funders of fan-out 15 and 16 -- "see if
it's actually a real wallet or a universal airdrop wallet, or a potential
exchange wallet." A shared funder was read as one operator whenever it was
off the exchange list and under 25 children. An airdrop distributor, a payer
of strangers or an unlisted hot wallet paying sixteen of the wallets we
happen to store is none of those things, and the group it drew was noise.

So every funder that could link wallets gets a kind, decided from the STORED
funding edges (amounts, times, fan-out), stored labels and the owner's own
`/flag` -- never a provider call:

  EXCHANGE     a named service (`audit/known_services`), an exchange label or
               flag, or a fan-out past EXCHANGE_FAN_OUT
  PROGRAM      a known program / router (`known_services.is_program`) or a
               program-like label or flag
  DISTRIBUTOR  an airdrop / mass-distribution funder: near-uniform small
               amounts in bursts to wallets MOSTLY funded first by somebody
               else, OR money into many wallets that many other person-like
               funders had funded first (many unrelated groups), OR an
               airdrop label or flag
  CROWD        more stored wallets than one operator's group holds, and no
               evidence of what it is -- not counted, and not called a
               distributor (that would be a claim the data does not make)
  UNREAD       big enough for the distributor tests, but its recipients'
               first fundings could not all be read -- "could not tell"
  WALLET       none of the above -- plausibly a person's wallet

ONLY a WALLET links anybody (`relations.funder_strength` asks). The others
are recorded with their kind and never counted.

A FLEET IS ONE OPERATOR (the review of this rule): a funder whose recipients
got their FIRST money from it created them -- a bundler or bot farm seeding
twenty fresh wallets with identical dust is one person with twenty keys, and
stays WALLET (still linking them). The dust shape decides DISTRIBUTOR only
when most recipients already had another first funder.

THE ALERT PATH READS, NEVER CLASSIFIES. Classifying is several round trips
per funder; `intel.connections.for_wallet` runs on the escalated alert path
with a budget of ten. The worker's passes classify (`Memo`) and store the
verdict in `funder_kinds`; the alert path reads that row beside the live
fan-out (`stored`, `from_stored`). A funder with no row under this
RULE_VERSION is "not classified yet" and links nobody.

What it cannot see, said rather than hidden: the store holds funding for
tracked and backfilled wallets only, so every fan-out here is a FLOOR of the
funder's real one ("at least N stored wallets"), and WALLET means "no
distributor evidence in what was stored" -- never "verified a person".
"""
from __future__ import annotations

import hashlib
import statistics
import time

from data import engine
from data.models import norm_address

from . import funding

EXCHANGE, PROGRAM, DISTRIBUTOR, CROWD, UNREAD, WALLET = (
    "EXCHANGE", "PROGRAM", "DISTRIBUTOR", "CROWD", "UNREAD", "WALLET")
KINDS = (WALLET, DISTRIBUTOR, EXCHANGE, PROGRAM, CROWD, UNREAD)

#: Bumped when a rule that decides a KIND changes: `services/funder_rebuild`
#: re-derives every stored link once per version, and a `funder_kinds` row
#: from an older version is "not classified yet", never trusted.
RULE_VERSION = 1

#: An unlisted funder past this many wallets behaves like an exchange
#: (`intel.connections.MAX_FANOUT` reads this one number).
EXCHANGE_FAN_OUT = 200

#: The distributor tests read a funder's FIRST edge to each recipient and
#: start at this many recipients: below it, three uniform payments are a
#: person paying three wallets, not a distribution.
DISTRIBUTOR_MIN_RECIPIENTS = 8
#: Near-uniform: within this fraction of the median amount...
DISTRIBUTOR_UNIFORM_TOLERANCE = 0.15
#: ...for at least this share of the recipients.
DISTRIBUTOR_UNIFORM_SHARE = 0.75
#: Small: a median at or under this, in dollars where the edge is priced...
DISTRIBUTOR_SMALL_USD = 25.0
#: ...or in the chain's native coin where it is not (SOL edges carry no
#: USD, and neither does an EVM native edge). Keyed by the NATIVE symbol;
#: `_unit` folds wrapped forms and the EVM pairer's generic "native" onto it.
DISTRIBUTOR_SMALL_NATIVE = {"SOL": 0.1, "ETH": 0.01, "BNB": 0.05}
#: Wrapped coins read as their native one.
NATIVE_ALIASES = {"WSOL": "SOL", "WETH": "ETH", "WBNB": "BNB"}
#: The dust shape decides DISTRIBUTOR only when MORE than this share of the
#: recipients had an earlier first funder of their own: a funder that
#: created its recipients is one operator's fleet (the review: twenty fresh
#: wallets seeded with identical dust is a bundler, not an airdrop).
DISTRIBUTOR_DUST_FOREIGN_SHARE = 0.5
#: Bursts: first fundings at most this far apart join one burst...
DISTRIBUTOR_BURST_GAP_S = 900
#: ...a burst counts from this many recipients...
DISTRIBUTOR_BURST_MIN = 5
#: ...and this share of the recipients must have been funded in one.
DISTRIBUTOR_BURST_SHARE = 0.75
#: Many unrelated groups: this share of the recipients had an EARLIER funder
#: of their own (the funder did not create them)...
DISTRIBUTOR_FOREIGN_SHARE = 0.75
#: ...among at least this many distinct PERSON-LIKE first funders: not a
#: service, not labelled, at most one group's fan-out, not stored as any
#: kind but WALLET (an operator who withdrew his fleet from five hot wallets
#: is not paying strangers -- the review).
DISTRIBUTOR_FOREIGN_ROOTS = 5

#: Labels (`wallet_classifications`) and the owner's `/flag` labels
#: (`flags.KINDS[...]["label"]`) that settle a kind -- the same service
#: vocabulary as `wallet_discovery.INFRA_LABELS` (section 26).
EXCHANGE_LABELS = {"exchange", "cex", "bridge"}
DISTRIBUTOR_LABELS = {"distributor", "airdrop"}
PROGRAM_LABELS = {"program", "router", "pool", "contract", "lp", "vault"}

#: Each kind as a sentence fragment ("linked through {word}").
WORDS = {
    WALLET: "a wallet",
    DISTRIBUTOR: "a likely airdrop / mass distributor",
    EXCHANGE: "a likely exchange",
    PROGRAM: "a program or router",
    CROWD: "a funder of more wallets than one group holds",
    UNREAD: "a funder whose recipients could not all be read",
    None: "a funder not classified yet",
}


def not_counted(kind: str | None) -> str:
    """The one sentence every surface prints for a refused funder."""
    return f"linked through {WORDS.get(kind, 'a service')} -- not counted"


def _verdict(kind: str | None, why: str, rule: str, fan_out: int | None,
             **evidence) -> dict:
    return {"kind": kind, "why": why, "rule": rule, "fan_out": fan_out,
            "counted": kind == WALLET, "evidence": evidence or None}


def _crowd_max() -> int:
    # Lazy: relations imports this module inside funder_strength.
    from .relations import FUNDER_FAN_OUT_MAX
    return FUNDER_FAN_OUT_MAX


def _amount(v: float | None, unit: str) -> str:
    if v is None:
        return "?"
    if unit == "USD":
        return f"${v:,.2f}"
    return f"{v:.4g} {unit}"


def _chain_native(chain: str) -> str:
    try:
        from audit import chains
        c = chains.BY_KEY.get((chain or "").lower())
        return (c.native if c else "").upper()
    except Exception:                                        # noqa: BLE001
        return ""


def _unit(chain: str, asset) -> str:
    """The asset an unpriced edge is measured in, folded to the native coin
    where it is one: the EVM pairer writes the native coin as "native"
    (`providers/evm_pairing.py`), and WBNB / WETH are the same money."""
    a = str(asset or "").upper()
    if a in ("", "NATIVE"):
        a = _chain_native(chain)
    return NATIVE_ALIASES.get(a, a)


def _label_kind(labels) -> tuple[str, str] | None:
    """(kind, the label that settled it) for a label set, or None."""
    have = {str(x).lower() for x in labels or () if x}
    for kind, names in ((EXCHANGE, EXCHANGE_LABELS),
                        (DISTRIBUTOR, DISTRIBUTOR_LABELS),
                        (PROGRAM, PROGRAM_LABELS)):
        hit = sorted(have & names)
        if hit:
            return kind, hit[0]
    return None


# ------------------------------------------------------------- pure core --

def _free(chain: str, src: str, n: int, labels=()) -> dict | None:
    """The kinds that need no edge read: the lists, a label or flag, an
    exchange-sized fan-out. Shared by the classifier and the stored read,
    so the alert path and the worker apply them in one order."""
    if funding.is_exchange(chain, src):
        return _verdict(EXCHANGE, "a named exchange or service",
                        "known_service", n)
    from audit.known_services import is_program
    if is_program(chain, src):
        return _verdict(PROGRAM, "a known program or router", "known_program",
                        n)
    got = _label_kind(labels)
    if got:
        return _verdict(got[0], f"labelled {got[1]}", "label", n)
    if n > EXCHANGE_FAN_OUT:
        return _verdict(EXCHANGE, f"funded at least {n:,} stored wallets -- "
                        f"behaves like an exchange", "fan_out", n)
    return None


def judge(chain: str, src: str, *, fan_out: int, labels=(),
          recipients: list | None = None, roots: dict | None = None,
          people: set | None = None) -> dict:
    """The kind of one funder, from what was read. Pure: no store, no clock.

    `recipients` is the funder's FIRST edge to each wallet it paid
    ({dst, ts, amount, usd, asset}); `roots` maps a recipient to ITS first
    funder overall ({src, ts, is_service}); `people` is the set of those
    first funders that look like persons (None: every non-service one).
    Recipients are read only for a funder with at least
    DISTRIBUTOR_MIN_RECIPIENTS; None means "not read", never "none" -- and a
    funder that size whose recipients were not ALL read is UNREAD, never
    WALLET (the review: one heavy funder used up a shared read limit and a
    dust distributor batched after it came out WALLET).
    """
    n = int(fan_out or 0)
    got = _free(chain, src, n, labels)
    if got:
        return got
    if n >= DISTRIBUTOR_MIN_RECIPIENTS:
        read = len({r.get("dst") for r in recipients or ()})
        if recipients is None or read < n:
            return _verdict(
                UNREAD, f"funded at least {n} stored wallets, but the first "
                f"funding of only {read} could be read -- what it is is not "
                f"established", "unread", n, recipients_read=read)
        got = _uniform_dust_bursts(chain, src, recipients, roots or {}, n)
        if got:
            return got
        got = _many_unrelated_groups(src, recipients, roots or {}, n, people)
        if got:
            return got
    if n > _crowd_max():
        return _verdict(CROWD, f"funded at least {n} stored wallets -- more "
                        f"than one operator's group holds ({_crowd_max()}); "
                        f"what it is is not established", "crowd", n)
    return _verdict(WALLET, "no exchange, program or distributor evidence in "
                    "the stored funding", "wallet", n)


def _funded_first_elsewhere(src: str, rows: list, roots: dict) -> list:
    """The recipients whose FIRST stored funder is somebody else, earlier
    than this funder's first payment: wallets it did not create."""
    out = []
    for r in rows:
        root = roots.get(r["dst"]) or {}
        rs, rt = root.get("src"), root.get("ts")
        if not rs or rs == src or rt is None or int(rt) >= int(r["ts"]):
            continue
        out.append((r, root))
    return out


def _uniform_dust_bursts(chain: str, src: str, recipients: list, roots: dict,
                         n: int) -> dict | None:
    """Near-identical small amounts in bursts, to wallets MOSTLY funded
    first by somebody else: the shape of an airdrop. All must hold; a size
    we cannot judge (an unpriced asset that is not a native coin) fails the
    test, never passes it -- and a fleet the funder created (its payment was
    their first money) is one operator, whatever the amounts."""
    rows = [r for r in recipients if r.get("ts") is not None]
    if len(rows) < DISTRIBUTOR_MIN_RECIPIENTS:
        return None
    foreign = len(_funded_first_elsewhere(src, rows, roots))
    if foreign / len(rows) <= DISTRIBUTOR_DUST_FOREIGN_SHARE:
        return None
    if all(r.get("usd") is not None for r in rows):
        vals, unit, small = [float(r["usd"]) for r in rows], "USD", \
            DISTRIBUTOR_SMALL_USD
    else:
        by: dict = {}
        for r in rows:
            if r.get("amount") is not None:
                by.setdefault(_unit(chain, r.get("asset")), []).append(
                    float(r["amount"]))
        if not by:
            return None
        unit, vals = max(by.items(), key=lambda kv: len(kv[1]))
        small = DISTRIBUTOR_SMALL_NATIVE.get(unit)
        if small is None:
            return None
    vals = [v for v in vals if v > 0]
    if not vals:
        return None
    med = statistics.median(vals)
    close = sum(1 for v in vals
                if abs(v - med) <= DISTRIBUTOR_UNIFORM_TOLERANCE * med)
    # Over EVERY recipient, so a mixed-asset funder is not uniform by
    # having one asset's handful agree.
    uniform = close / len(rows)
    if uniform < DISTRIBUTOR_UNIFORM_SHARE or med > small:
        return None
    times = sorted(int(r["ts"]) for r in rows)
    bursts, cur = [], [times[0]]
    for t in times[1:]:
        if t - cur[-1] <= DISTRIBUTOR_BURST_GAP_S:
            cur.append(t)
        else:
            bursts.append(cur)
            cur = [t]
    bursts.append(cur)
    in_burst = sum(len(b) for b in bursts if len(b) >= DISTRIBUTOR_BURST_MIN)
    share = in_burst / len(rows)
    if share < DISTRIBUTOR_BURST_SHARE:
        return None
    # The kind's own word says "airdrop / mass distributor"; the why says
    # only what was seen (the review: the kind was printed twice).
    return _verdict(
        DISTRIBUTOR,
        f"sent near-identical small amounts (median {_amount(med, unit)}) in "
        f"bursts to at least {len(rows)} stored wallets, {foreign} of them "
        f"funded first by somebody else", "uniform_dust_bursts", n,
        recipients=len(rows), median=round(med, 6), unit=unit,
        uniform_share=round(uniform, 2), burst_share=round(share, 2),
        funded_first_elsewhere=foreign)


def _many_unrelated_groups(src: str, recipients: list, roots: dict,
                           n: int, people: set | None) -> dict | None:
    """Money into wallets somebody ELSE had already funded, across many
    different person-like first funders: a payer of strangers (airdrops,
    payouts), not the creator of a fleet. An operator topping up his own
    wallets shares their one first funder -- or a handful of hot wallets,
    which are not persons -- so he never reaches the distinct-roots bar."""
    rows = [r for r in recipients if r.get("ts") is not None]
    if len(rows) < DISTRIBUTOR_MIN_RECIPIENTS:
        return None
    elsewhere = _funded_first_elsewhere(src, rows, roots)
    distinct = {root["src"] for _r, root in elsewhere
                if not root.get("is_service")
                and (people is None or root["src"] in people)}
    share = len(elsewhere) / len(rows)
    if share < DISTRIBUTOR_FOREIGN_SHARE or \
            len(distinct) < DISTRIBUTOR_FOREIGN_ROOTS:
        return None
    return _verdict(
        DISTRIBUTOR,
        f"paid at least {len(rows)} stored wallets, {len(elsewhere)} of them "
        f"funded first by {len(distinct)} other person-like funders -- money "
        f"into many unrelated groups, not a fleet it created",
        "many_unrelated_groups", n,
        recipients=len(rows), funded_first_elsewhere=len(elsewhere),
        other_first_funders=len(distinct), share=round(share, 2))


def from_stored(chain: str, addr: str, n: int, row: dict | None = None,
                labels=()) -> dict:
    """A verdict from a stored `funder_kinds` row and the LIVE fan-out --
    the alert path's whole decision, with no edge read. Pure.

    The free kinds (lists, flags, an exchange-sized fan-out) are applied
    live on top, so an owner's `/flag` counts at once. A row from another
    RULE_VERSION, or classified while too small for the distributor tests
    and big enough for them now, is kind None: "not classified yet", which
    links nobody. A stored WALLET whose live fan-out outgrew one group is a
    CROWD, as the classifier would now say.
    """
    n = int(n or 0)
    got = _free(chain, addr, n, labels)
    if got:
        return got
    row = row or {}
    k = row.get("kind")
    sized = int(row.get("fan_out") or 0)
    current = k and int(row.get("rule_version") or 0) == RULE_VERSION
    if current and not (sized < DISTRIBUTOR_MIN_RECIPIENTS <= n
                        and k == WALLET):
        if k == WALLET and n > _crowd_max():
            return _verdict(CROWD, f"funded at least {n} stored wallets -- "
                            f"more than one operator's group holds "
                            f"({_crowd_max()}); what it is is not "
                            f"established", "crowd", n)
        return _verdict(k, row.get("why") or "", row.get("rule") or "stored",
                        n, stored_at=row.get("computed_at"))
    if n < 2:
        return _verdict(WALLET, "funded fewer than two stored wallets -- "
                        "links nobody", "wallet", n)
    return _verdict(None, "not classified under the current funder rule yet",
                    "unclassified", n)


# ---------------------------------------------------------- store reads --

def _batches(xs: list, size: int = 200):
    for i in range(0, len(xs), size):
        yield xs[i:i + size]


def _fan_outs(chain: str, addrs: list) -> dict:
    out: dict = {}
    for part in _batches(addrs):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT src, COUNT(DISTINCT dst) AS n FROM funding_edges "
                f"WHERE chain=? AND src IN ({marks}) AND dst IS NOT NULL "
                f"GROUP BY src", (chain, *part)) or []:
            out[r["src"]] = int(r["n"] or 0)
    return out


def flag_labels(chain: str, addrs) -> dict:
    """{address: {label}} from the owner's `/flag` (flags.json) -- an
    in-memory read, no round trip. A flag reaches `wallet_classifications`
    only when the flagged wallet itself alerts, which a funder almost never
    does (the review: a funder flagged `airdrop` still linked wallets)."""
    try:
        import flags as _flags
    except Exception:                                        # noqa: BLE001
        return {}
    out: dict = {}
    for a in addrs or ():
        try:
            lab = _flags.label_for(norm_address(chain, a))
        except Exception:                                    # noqa: BLE001
            lab = None
        if lab:
            out.setdefault(a, set()).add(str(lab))
    return out


def flags_mark() -> str:
    """A short digest of the flags that settle a funder kind, so a pass
    keyed on a fingerprint (`operators.derive`) re-derives when the owner
    flags a funder."""
    try:
        import flags as _flags
        rows = sorted(
            (str(f.get("wallet")), str(f.get("kind")))
            for f in _flags.all_flags()
            if _label_kind([_flags.KINDS.get(f.get("kind"), {}).get("label")]))
    except Exception:                                        # noqa: BLE001
        return ""
    return hashlib.sha1(repr(rows).encode()).hexdigest()[:12] if rows else ""


def _labels(chain: str, addrs: list) -> dict:
    out: dict = {}
    for part in _batches(addrs):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, label FROM wallet_classifications "
                f"WHERE chain=? AND wallet IN ({marks})", (chain, *part)) or []:
            out.setdefault(r["wallet"], set()).add(str(r["label"] or ""))
    for a, labs in flag_labels(chain, addrs).items():
        out.setdefault(a, set()).update(labs)
    return out


def _first_edges(chain: str, srcs: list) -> dict:
    """{src: [first edge to each recipient]} -- EVERY recipient of every
    funder asked, with no shared LIMIT across the batch.

    The review measured the old `ORDER BY src, ts LIMIT 20*400`: one funder
    of 150 wallets with 60 top-ups each spent the whole limit, every funder
    sorted after it read nothing, and a dust distributor in that batch came
    out WALLET. The first edge per (src, dst) is found server-side, so each
    funder returns at most one row per recipient (ties: the lowest id); a
    recipient whose every edge lacks a time is still returned, timeless."""
    out: dict = {}
    for part in _batches(srcs, 20):
        marks = ",".join("?" for _ in part)
        best: dict = {}
        for r in engine.query(
                f"SELECT e.src AS src, e.dst AS dst, e.asset AS asset, "
                f"e.amount AS amount, e.usd AS usd, e.ts AS ts, e.id AS id "
                f"FROM funding_edges e JOIN (SELECT src, dst, MIN(ts) AS t "
                f"FROM funding_edges WHERE chain=? AND src IN ({marks}) "
                f"GROUP BY src, dst) m ON e.src = m.src AND e.dst = m.dst "
                f"AND (e.ts = m.t OR (m.t IS NULL AND e.ts IS NULL)) "
                f"WHERE e.chain=? AND e.src IN ({marks})",
                (chain, *part, chain, *part)) or []:
            key = (r["src"], r["dst"])
            cur = best.get(key)
            if cur is None or int(r["id"] or 0) < int(cur["id"] or 0):
                best[key] = r
        for (s, _d), r in best.items():
            out.setdefault(s, []).append(
                {"dst": r["dst"], "ts": r["ts"], "amount": r["amount"],
                 "usd": r["usd"], "asset": r["asset"]})
    return out


def _roots(chain: str, dsts: list) -> dict:
    """{dst: {src, ts, is_service}} -- each wallet's earliest stored funder.
    Portable SQL: the earliest time per recipient, joined back for its src;
    a tie goes to the lowest id."""
    out: dict = {}
    for part in _batches(dsts):
        marks = ",".join("?" for _ in part)
        best: dict = {}
        for r in engine.query(
                f"SELECT e.dst AS dst, e.src AS src, e.ts AS ts, e.id AS id, "
                f"e.is_exchange AS cex FROM funding_edges e JOIN "
                f"(SELECT dst, MIN(ts) AS t FROM funding_edges WHERE chain=? "
                f"AND dst IN ({marks}) GROUP BY dst) m "
                f"ON e.dst = m.dst AND e.ts = m.t WHERE e.chain=?",
                (chain, *part, chain)) or []:
            cur = best.get(r["dst"])
            if cur is None or int(r["id"] or 0) < cur[0]:
                best[r["dst"]] = (int(r["id"] or 0), r)
        for dst, (_id, r) in best.items():
            out[dst] = {"src": r["src"], "ts": r["ts"],
                        "is_service": bool(r.get("cex"))
                        or funding.is_exchange(chain, r["src"])}
    return out


def _stored_rows(chain: str, addrs: list) -> dict:
    out: dict = {}
    for part in _batches(addrs):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT address, kind, rule, why, fan_out, rule_version, "
                f"computed_at FROM funder_kinds WHERE chain=? AND address IN "
                f"({marks})", (chain, *part)) or []:
            out[r["address"]] = r
    return out


def _person_roots(chain: str, roots: dict) -> set:
    """The recipients' first funders that look like PERSONS: not a service
    or program, no settling label or flag, at most one group's fan-out, and
    not stored under this rule as any kind but WALLET. Only these count as
    "other funders" for the many-unrelated-groups test -- five unlisted hot
    wallets that funded one operator's fleet are not five strangers' groups
    (the review). A hot wallet that funded only a few STORED wallets still
    looks like a person here: a stated limit of reading our own store."""
    from audit.known_services import is_program
    cands = sorted({v["src"] for v in roots.values()
                    if v.get("src") and not v.get("is_service")})
    if not cands:
        return set()
    fans = _fan_outs(chain, cands)
    labs = _labels(chain, cands)
    kept = _stored_rows(chain, cands)
    out = set()
    for a in cands:
        if is_program(chain, a) or _label_kind(labs.get(a)):
            continue
        if fans.get(a, 0) > _crowd_max():
            continue
        k = kept.get(a) or {}
        if k.get("kind") and int(k.get("rule_version") or 0) == RULE_VERSION \
                and k["kind"] != WALLET:
            continue
        out.add(a)
    return out


def classify_many(chain: str, srcs) -> dict:
    """{funder: verdict} for many funders: batched reads, one verdict each.

    Raises on a failed read rather than answering WALLET: a pass that cannot
    read must write nothing, because "could not tell" drawing a link is the
    failure this module exists to stop. Writes nothing itself -- `Memo`
    (the worker's passes) stores what it classified.
    """
    addrs = list(dict.fromkeys(norm_address(chain, s) for s in srcs or ()
                               if s))
    if not addrs:
        return {}
    fans = _fan_outs(chain, addrs)
    labels = _labels(chain, addrs)
    deep = [a for a in addrs
            if DISTRIBUTOR_MIN_RECIPIENTS <= fans.get(a, 0) <= EXCHANGE_FAN_OUT
            and not funding.is_exchange(chain, a)
            and not _label_kind(labels.get(a))]
    firsts = _first_edges(chain, deep) if deep else {}
    dsts = sorted({r["dst"] for rows in firsts.values() for r in rows})
    roots = _roots(chain, dsts) if dsts else {}
    people = _person_roots(chain, roots) if roots else set()
    return {a: judge(chain, a, fan_out=fans.get(a, 0),
                     labels=labels.get(a, ()), recipients=firsts.get(a),
                     roots=roots, people=people)
            for a in addrs}


def classify(chain: str, src: str) -> dict:
    """One funder's verdict (`classify_many` of one)."""
    addr = norm_address(chain, src or "")
    return (classify_many(chain, [addr]) or {}).get(addr) or _verdict(
        WALLET, "no stored funding", "wallet", 0)


def stored(chain: str, addrs) -> dict:
    """{address: verdict} from `funder_kinds` and the LIVE fan-out -- ONE
    round trip per 200 addresses, no classification. The alert path's read
    (`intel.connections`); kind None means "not classified yet"."""
    want = list(dict.fromkeys(norm_address(chain, a) for a in addrs or ()
                              if a))
    rows: dict = {}
    for part in _batches(want):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT a.src AS address, a.n AS n, k.kind AS kind, "
                f"k.rule AS rule, k.why AS why, k.fan_out AS fan_out, "
                f"k.rule_version AS rule_version, k.computed_at AS "
                f"computed_at FROM (SELECT src, COUNT(DISTINCT dst) AS n FROM "
                f"funding_edges WHERE chain=? AND src IN ({marks}) GROUP BY "
                f"src) a LEFT JOIN funder_kinds k ON k.chain=? AND "
                f"k.address=a.src", (chain, *part, chain)) or []:
            rows[r["address"]] = r
    flagged = flag_labels(chain, want)
    return {a: from_stored(chain, a, (rows.get(a) or {}).get("n") or 0,
                           rows.get(a), flagged.get(a, ()))
            for a in want}


def verdicts(chain: str, addrs) -> dict:
    """{address: verdict} for a page: the stored kind first (the one the
    alert path and the last pass read), classified live only where none is
    stored under this rule. Never writes -- a GET is not a pass."""
    got = stored(chain, addrs)
    missing = [a for a, v in got.items() if v.get("kind") is None]
    if missing:
        got.update(classify_many(chain, missing))
    return got


def save(chain: str, verdicts_: dict, now: int | None = None) -> int:
    """Store a pass's verdicts for the alert path (`data/repo.py` writes)."""
    from data import repo
    return repo.save_funder_kinds(chain, verdicts_, RULE_VERSION,
                                  int(now or time.time())) or 0


class Memo:
    """One pass's verdicts, so a funder met by four evidence readers is read
    once -- and STORED, so the alert path can read them. Keyed by (chain,
    address). `share=` is a view on another memo's verdicts (the rebuild
    hands its own to the operator pass) with its own `counts()`."""

    def __init__(self, store: bool = True, share: "Memo | None" = None):
        self.got: dict = share.got if share is not None else {}
        self.store = share.store if share is not None else store
        self.touched: set = set()

    def kinds(self, chain: str, srcs) -> dict:
        want = [norm_address(chain, s) for s in srcs or () if s]
        self.touched.update((chain, s) for s in want)
        need = [s for s in dict.fromkeys(want) if (chain, s) not in self.got]
        if need:
            fresh = classify_many(chain, need)
            for a, v in fresh.items():
                self.got[(chain, a)] = v
            # A WALLET that funded fewer than two stored wallets says nothing
            # `from_stored` cannot say alone (it links nobody), so it is not
            # stored: the table holds funders, not every address that paid.
            keep = {a: v for a, v in fresh.items()
                    if v.get("kind") != WALLET
                    or int(v.get("fan_out") or 0) >= 2}
            if self.store and keep:
                save(chain, keep)
        return {s: self.got.get((chain, s)) for s in want}

    def kind(self, chain: str, src: str) -> str | None:
        v = self.kinds(chain, [src]).get(norm_address(chain, src or ""))
        return (v or {}).get("kind")

    def counts(self) -> dict:
        """Every funder THIS memo asked about, by kind."""
        out = {k: 0 for k in KINDS}
        for key in self.touched:
            v = self.got.get(key)
            if v:
                out[v["kind"]] = out.get(v["kind"], 0) + 1
        return out
