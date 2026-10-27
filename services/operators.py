"""Operators: wallets that are PROBABLY one operator, from stored evidence.

THE REPORT. Rankings and crowd counts treated every address as an
independent opinion, so twenty wallets funded by one private address and
buying the same tokens within seconds read as "20 wallets agree" -- one
person with twenty keys presented as a consensus. This module groups such
wallets so a group can be counted ONCE (`services/top_wallets.py` applies
it), and says why, in words a reader can check.

WHAT IT READS -- facts already stored, no provider call, ever:

  * a shared NON-SERVICE funder (`funding_edges`, `is_exchange=0`, re-asked
    against `audit/known_services` -- the one list) whose fan-out is inside
    `intel.relations.FUNDER_FAN_OUT_MAX`. AN EXCHANGE IS NOT A RELATIONSHIP:
    a shared Binance hot wallet is refused outright, never scored low. Nor
    is an airdrop distributor, a program or an exchange-like hub: only a
    funder whose KIND is WALLET links (`intel/funder_kind.py`, the
    2026-10-14 report of a 25-wallet group drawn through fan-out-16
    funders). The kind is read once per pass, in batches.
  * a recurring funding path: the same non-service wallet funding another
    more than once (one hop is a payment; a repeated one is a supply line).
  * `wallet_relationships` (shared_funder / same_deployer / co_trading) and
    the funding clusters, each re-validated against the service list.
  * repeated coordinated buys: `intel.coordination_live.groups` over the
    stored trades of recently bought tokens, counted per DISTINCT token.

WHAT IT CLAIMS. `POSSIBLE` or `LIKELY`, never "verified", never "owned".
LIKELY needs two INDEPENDENT families of evidence (funding, deployer,
behaviour): one kind, however often it repeats, is a pattern and stays
POSSIBLE -- the rule `intel.md` records for relationships ("strong
requires two independent KINDS"). Behaviour alone links only when it is
strong on its own terms, because five snipers co-entering the same
launches is a pattern in the tokens, not in the wallets.

A GROUP IS AS STRONG AS ITS WEAKEST JOIN. Links are merged LIKELY-first
(Kruskal's order), and a group any POSSIBLE link had to join is POSSIBLE.
Groups stop at `MAX_GROUP` members: past it a component is a crowd, and a
merge that would cross it is refused and counted.

STORAGE. `wallet_operators`, one row per grouped wallet, written only when
an assignment changes, with `derivation_version` and timestamps. A pass is
skipped when none of its inputs moved (a fingerprint in `data/cursors`),
every read is bounded per pass, and the table itself is bounded in
`data/retention.py`. Removing a wallet's row when it is no longer linked is
a classification change; the wallet itself is never touched.
"""
from __future__ import annotations

import functools
import hashlib
import time

from data import engine
from data import retention as _retention
from data.models import norm_address
from data.repo import safe

#: Bumped when a rule that DRAWS a link changes. Two assignments written
#: under different versions are different claims. 2: a shared funder links
#: only when its KIND is WALLET (`intel/funder_kind.py`, 2026-10-14).
DERIVATION_VERSION = 2

STRENGTHS = ("POSSIBLE", "LIKELY")

#: Evidence kinds, and the independent FAMILY each belongs to. Shared
#: funder, recurring path and cluster are one family: all three are read
#: from `funding_edges`, so agreeing with each other is not corroboration.
KIND_FAMILY = {
    "shared_funder": "funding",
    "recurring_funding": "funding",
    "funding_cluster": "funding",
    "same_deployer": "deployer",
    "co_trading": "behaviour",
    "coordinated_buys": "behaviour",
}

#: Past this a connected component is a crowd, not an operator.
MAX_GROUP = 25

#: Per-pass bounds. Each is a ceiling on reads, not a target.
MAX_FUNDERS_PER_PASS = 2000
MAX_RELATIONSHIPS_PER_PASS = 20000
MAX_CLUSTERS_PER_PASS = 500
COORD_TOKENS_PER_PASS = 200
COORD_SINCE_DAYS = 30
COORD_TRADES_PER_TOKEN = 2000
#: Coordinated buys link a pair only on this many DISTINCT tokens: one
#: shared minute is a token having a good minute.
COORD_MIN_TOKENS = 3
#: A recurring path is at least this many transfers from one to the other.
RECURRING_MIN_TRANSFERS = 2

#: The table's own ceiling (`data/retention.py` enforces it too).
MAX_ROWS = _retention.OPERATOR_MAX_ROWS

CURSOR_JOB = "operators:derive"
# The least time between two passes on new evidence alone (`derive`).
MIN_EVERY = 900

#: `intel.funder_kind.WALLET`; intel is imported lazily here, like
#: `relations`, and a test holds the two spellings together.
_WALLET = "WALLET"

#: Member tags (`member_tags`): what a linked member looks like, only where
#: the evidence permits. A recipient farm is a wallet with no recorded trade
#: under FULL coverage (`wallet_cleanup.non_traders`) that only ever receives.
TAG_RECIPIENT_FARM = "RECIPIENT_FARM"
TAG_WORDS = {
    TAG_RECIPIENT_FARM: "recipient farm",
    "DISTRIBUTOR": "likely distributor",
    "EXCHANGE": "exchange-like",
    "PROGRAM": "program",
}

NOTE = ("Probably one operator, from observable evidence. Not proof of "
        "common ownership, and never verified.")


def _now() -> int:
    return int(time.time())


@functools.lru_cache(maxsize=65536)
def _is_service(chain: str, addr: str) -> bool:
    # Cached: a pass asks about the same few thousand addresses once per
    # pair, and the EVM check folds the whole list on every call. The list
    # is code, so it cannot change under a running process.
    try:
        from audit.known_services import is_service
        return bool(is_service(chain, addr))
    except Exception:                                        # noqa: BLE001
        return False


def operator_id(chain: str, members) -> str:
    """Stable for a group whose smallest address does not change, and never
    shared across chains (chain is part of identity)."""
    anchor = min(members)
    return "op_" + hashlib.sha1(f"{chain}:{anchor}".encode()).hexdigest()[:12]


# ----------------------------------------------------------- evidence --

class _Links:
    """Pair evidence, keyed by (chain, a, b) with a < b."""

    def __init__(self):
        self.pairs: dict = {}

    def add(self, chain: str, a: str, b: str, kind: str, detail: dict) -> None:
        if not a or not b:
            return
        a, b = norm_address(chain, a), norm_address(chain, b)
        if a == b or _is_service(chain, a) or _is_service(chain, b):
            return
        key = (chain, a, b) if a < b else (chain, b, a)
        hit = self.pairs.setdefault(key, {})
        cur = hit.get(kind)
        # Keep the strongest instance of each kind (the most tokens, the
        # tightest funder), never a sum: the same fact read twice is one.
        if cur is None or _weight(kind, detail) > _weight(kind, cur):
            hit[kind] = detail


def _weight(kind: str, d: dict) -> float:
    if kind == "coordinated_buys":
        return float(d.get("tokens") or 0)
    if kind in ("shared_funder", "funding_cluster"):
        return -float(d.get("fan_out") or 999)
    if kind == "recurring_funding":
        return float(d.get("transfers") or 0)
    return 1.0


def _linked(kinds: dict) -> bool:
    """Whether a pair's evidence is enough to put it in one group."""
    fams = {KIND_FAMILY.get(k) for k in kinds}
    if fams & {"funding", "deployer"}:
        return True
    # Behaviour only: both behavioural readings, or a co-trading link the
    # relationship pass itself already called likely/strong.
    if "coordinated_buys" in kinds and "co_trading" in kinds:
        return True
    ct = kinds.get("co_trading") or {}
    return str(ct.get("confidence") or "").lower() in ("likely", "strong")


def _pair_strength(kinds: dict) -> str:
    fams = {KIND_FAMILY.get(k) for k in kinds} - {None}
    return "LIKELY" if len(fams) >= 2 else "POSSIBLE"


def _funder_evidence(links: _Links, budget: dict, memo) -> None:
    from intel import relations
    cands = engine.query(
        "SELECT chain, src, COUNT(DISTINCT dst) AS n FROM funding_edges "
        "WHERE src IS NOT NULL AND dst IS NOT NULL AND is_exchange=0 "
        "GROUP BY chain, src HAVING COUNT(DISTINCT dst) BETWEEN 2 AND ? "
        "ORDER BY MAX(id) DESC LIMIT ?",
        (relations.FUNDER_FAN_OUT_MAX, MAX_FUNDERS_PER_PASS)) or []
    by_chain: dict = {}
    fan_of: dict = {}
    for r in cands:
        if _is_service(r["chain"], r["src"]):
            continue                 # refused, not scored down
        by_chain.setdefault(r["chain"], []).append(r["src"])
        # The fan-out over EVERY child, cash-outs included: a funder's crowd
        # is the number that says what sharing it is worth.
        fan_of[(r["chain"], r["src"])] = int(r["n"] or 0)
    budget["funders"] = sum(len(v) for v in by_chain.values())
    for chain, srcs in by_chain.items():
        # Every candidate's KIND, in one batch per chain: only a WALLET
        # links (an airdrop distributor's recipients are strangers).
        memo.kinds(chain, srcs)
        for i in range(0, len(srcs), 200):
            part = srcs[i:i + 200]
            marks = ",".join("?" for _ in part)
            kids: dict = {}
            # A recipient that is itself a service is a cash-out, not a
            # child: `dst_is_service=1` rows never make a sibling.
            for e in engine.query(
                    f"SELECT DISTINCT src, dst FROM funding_edges "
                    f"WHERE chain=? AND src IN ({marks}) AND is_exchange=0 "
                    f"AND dst IS NOT NULL "
                    f"AND (dst_is_service IS NULL OR dst_is_service=0)",
                    (chain, *part)) or []:
                kids.setdefault(e["src"], []).append(e["dst"])
            for src, children in kids.items():
                # The one curve (`relations.funder_strength`): it refuses a
                # named service and any fan-out outside 2..MAX.
                fan = fan_of.get((chain, src)) or len(children)
                kind = memo.kind(chain, src)
                if not relations.funder_strength(chain, src, fan, kind=kind):
                    continue
                names = sorted(set(children))
                for x, a in enumerate(names):
                    for b in names[x + 1:]:
                        links.add(chain, a, b, "shared_funder",
                                  {"funder": src, "fan_out": fan,
                                   "kind": kind})


def _recurring_evidence(links: _Links, budget: dict, memo) -> None:
    """The same non-service wallet funding another more than once.

    Its own query, because a funder with ONE child never reaches the
    shared-funder candidates -- and "A keeps topping up B" is the clearest
    supply line there is. The fan-out guard still applies: an unlisted
    address paying four thousand wallets is an exchange whether or not it is
    on the list (`intel.md`), and its repeat customers are not its wallets.
    """
    from intel import relations
    rows = engine.query(
        "SELECT chain, src, dst, COUNT(*) AS n FROM funding_edges "
        "WHERE src IS NOT NULL AND dst IS NOT NULL AND is_exchange=0 "
        "AND (dst_is_service IS NULL OR dst_is_service=0) "
        "GROUP BY chain, src, dst HAVING COUNT(*) >= ? "
        "ORDER BY MAX(id) DESC LIMIT ?",
        (RECURRING_MIN_TRANSFERS, MAX_FUNDERS_PER_PASS)) or []
    budget["recurring_paths"] = len(rows)
    by_chain: dict = {}
    for r in rows:
        if not _is_service(r["chain"], r["src"]):
            by_chain.setdefault(r["chain"], []).append(r)
    for chain, rs in by_chain.items():
        srcs = sorted({r["src"] for r in rs})
        # A distributor's repeat customers are not its wallets either.
        kinds = memo.kinds(chain, srcs)
        fan: dict = {}
        for i in range(0, len(srcs), 200):
            part = srcs[i:i + 200]
            marks = ",".join("?" for _ in part)
            for f in engine.query(
                    f"SELECT src, COUNT(DISTINCT dst) AS n FROM funding_edges "
                    f"WHERE chain=? AND src IN ({marks}) GROUP BY src",
                    (chain, *part)) or []:
                fan[f["src"]] = int(f["n"] or 0)
        for r in rs:
            n = fan.get(r["src"]) or 0
            kind = (kinds.get(r["src"]) or {}).get("kind")
            if 1 <= n <= relations.FUNDER_FAN_OUT_MAX and kind == _WALLET:
                links.add(chain, r["src"], r["dst"], "recurring_funding",
                          {"funder": r["src"], "transfers": int(r["n"] or 0),
                           "fan_out": n, "kind": kind})


def _relationship_evidence(links: _Links, budget: dict, memo) -> None:
    from intel import relations
    rows = engine.query(
        "SELECT chain, wallet_a, wallet_b, kind, confidence, evidence "
        "FROM wallet_relationships ORDER BY updated_at DESC LIMIT ?",
        (MAX_RELATIONSHIPS_PER_PASS,)) or []
    budget["relationships"] = len(rows)
    funders: dict = {}
    for r in rows:
        if r.get("kind") == "shared_funder":
            f = (engine.decode(r.get("evidence")) or {}).get("funder")
            if f:
                funders.setdefault(r["chain"], set()).add(f)
    for chain, fs in funders.items():
        memo.kinds(chain, sorted(fs))
    for r in rows:
        kind = r.get("kind")
        if kind not in ("shared_funder", "same_deployer", "co_trading"):
            continue
        ev = engine.decode(r.get("evidence")) or {}
        if kind == "shared_funder":
            f = ev.get("funder")
            fan = ev.get("funder_fan_out")
            # Re-asked, not trusted: a row drawn before the service list
            # grew, before its funder's crowd did, or before the funder was
            # seen to be a distributor, is refused now.
            fk = memo.kind(r["chain"], f) if f else None
            if not f or _is_service(r["chain"], f) or \
                    not relations.funder_strength(r["chain"], f, fan or 0,
                                                  kind=fk):
                continue
            links.add(r["chain"], r["wallet_a"], r["wallet_b"], kind,
                      {"funder": f, "fan_out": fan, "kind": fk})
        elif kind == "same_deployer":
            d = ev.get("deployer")
            if d and _is_service(r["chain"], d):
                continue
            links.add(r["chain"], r["wallet_a"], r["wallet_b"], kind,
                      {"deployer": d})
        else:
            links.add(r["chain"], r["wallet_a"], r["wallet_b"], kind,
                      {"confidence": r.get("confidence"),
                       "tokens": ev.get("shared_tokens") or ev.get("tokens")})


def _cluster_evidence(links: _Links, budget: dict, memo) -> None:
    from intel import relations
    clusters = engine.query(
        "SELECT id, chain, evidence FROM wallet_clusters WHERE kind=? "
        "ORDER BY id DESC LIMIT ?",
        ("funded_group", MAX_CLUSTERS_PER_PASS)) or []
    latest: dict = {}
    for c in clusters:
        ev = engine.decode(c.get("evidence")) or {}
        f = ev.get("funder")
        # Snapshots: only the newest per funder speaks for it.
        if f and (c["chain"], f) not in latest:
            latest[(c["chain"], f)] = (c["id"], ev)
    budget["clusters"] = len(latest)
    per_chain: dict = {}
    for chain, f in latest:
        per_chain.setdefault(chain, []).append(f)
    for chain, fs in per_chain.items():
        memo.kinds(chain, fs)
    ids = {cid: (chain, f, ev) for (chain, f), (cid, ev) in latest.items()
           if not _is_service(chain, f)
           and relations.funder_strength(chain, f, ev.get("fan_out") or 0,
                                         kind=memo.kind(chain, f))}
    keys = list(ids)
    for i in range(0, len(keys), 200):
        part = keys[i:i + 200]
        marks = ",".join("?" for _ in part)
        members: dict = {}
        for m in engine.query(
                f"SELECT cluster_id, wallet FROM cluster_members "
                f"WHERE cluster_id IN ({marks})", tuple(part)) or []:
            members.setdefault(m["cluster_id"], []).append(m["wallet"])
        for cid, ws in members.items():
            chain, f, ev = ids[cid]
            ws = sorted(set(ws))[:MAX_GROUP + 1]
            for x, a in enumerate(ws):
                for b in ws[x + 1:]:
                    links.add(chain, a, b, "funding_cluster",
                              {"funder": f, "fan_out": ev.get("fan_out"),
                               "kind": _WALLET})


def _coordination_evidence(links: _Links, budget: dict, now: int) -> None:
    from intel import coordination_live as cl
    since = now - COORD_SINCE_DAYS * 86400
    toks = engine.query(
        "SELECT chain, token FROM trades WHERE side='buy' AND ts>=? "
        "GROUP BY chain, token HAVING COUNT(DISTINCT wallet) >= ? "
        "ORDER BY MAX(ts) DESC LIMIT ?",
        (since, cl.MIN_GROUP, COORD_TOKENS_PER_PASS)) or []
    budget["coordination_tokens"] = len(toks)
    seen: dict = {}
    for t in toks:
        trades = engine.query(
            "SELECT wallet, ts, usd FROM trades WHERE chain=? AND token=? "
            "AND side='buy' AND ts>=? ORDER BY ts LIMIT ?",
            (t["chain"], t["token"], since, COORD_TRADES_PER_TOKEN)) or []
        for g in cl.groups(trades):
            ms = g.get("members") or []
            if len(ms) > MAX_GROUP:
                continue             # a crowd, not a fleet
            for x, a in enumerate(ms):
                for b in ms[x + 1:]:
                    key = (t["chain"],) + tuple(sorted((a, b)))
                    seen.setdefault(key, set()).add(t["token"])
    for (chain, a, b), tokens in seen.items():
        if len(tokens) >= COORD_MIN_TOKENS:
            links.add(chain, a, b, "coordinated_buys",
                      {"tokens": len(tokens),
                       "window_seconds": cl.WINDOW_SECONDS,
                       "examples": sorted(tokens)[:3]})


# ----------------------------------------------------------- grouping --

def build_groups(pairs: dict) -> dict:
    """Pure: pair evidence -> groups. Returns {"groups": [...], "refused": n}.

    Kruskal's order -- LIKELY links merge first -- so a group's strength is
    the strength of the weakest link that had to join it.
    """
    edges = []
    for (chain, a, b), kinds in pairs.items():
        if _linked(kinds):
            edges.append((0 if _pair_strength(kinds) == "LIKELY" else 1,
                          chain, a, b, kinds))
    edges.sort(key=lambda e: (e[0], e[1], e[2], e[3]))
    parent: dict = {}
    size: dict = {}
    weak: dict = {}
    refused = 0

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    used = []
    for rank, chain, a, b, kinds in edges:
        for n in ((chain, a), (chain, b)):
            if n not in parent:
                parent[n], size[n], weak[n] = n, 1, False
        ra, rb = find((chain, a)), find((chain, b))
        if ra == rb:
            used.append((chain, a, b, kinds))
            continue
        if size[ra] + size[rb] > MAX_GROUP:
            refused += 1
            continue
        if size[ra] < size[rb]:
            ra, rb = rb, ra
        parent[rb] = ra
        size[ra] += size[rb]
        weak[ra] = weak[ra] or weak[rb] or rank == 1
        used.append((chain, a, b, kinds))

    comps: dict = {}
    for n in parent:
        comps.setdefault(find(n), []).append(n[1])
    links_of: dict = {}
    for chain, a, b, kinds in used:
        root = find((chain, a))
        links_of.setdefault(root, []).append((a, b, kinds))
    groups = []
    for root, members in comps.items():
        if len(members) < 2:
            continue
        chain = root[0]
        members = sorted(members)
        groups.append({
            "chain": chain, "operator_id": operator_id(chain, members),
            "members": members,
            "strength": "POSSIBLE" if weak[root] else "LIKELY",
            "links": links_of.get(root, [])})
    groups.sort(key=lambda g: (-len(g["members"]), g["operator_id"]))
    return {"groups": groups, "refused": refused}


def _summary(group: dict) -> dict:
    kinds: dict = {}
    funders: dict = {}
    fkind: dict = {}
    coord = 0
    for _a, _b, ks in group["links"]:
        for k, d in ks.items():
            kinds[k] = kinds.get(k, 0) + 1
            f = d.get("funder")
            if f:
                funders[f] = d.get("fan_out")
                fkind[f] = d.get("kind") or _WALLET
            if k == "coordinated_buys":
                coord = max(coord, int(d.get("tokens") or 0))
    fams = sorted({KIND_FAMILY[k] for k in kinds if k in KIND_FAMILY})
    parts = []
    if funders:
        f, fan = next(iter(sorted(funders.items(),
                                  key=lambda kv: kv[1] or 999)))
        parts.append(f"funded by {len(funders)} shared non-exchange "
                     f"address{'es' if len(funders) > 1 else ''} "
                     f"(tightest fan-out {fan})")
    if kinds.get("recurring_funding"):
        parts.append(f"{kinds['recurring_funding']} recurring funding "
                     f"path{'s' if kinds['recurring_funding'] > 1 else ''}")
    if kinds.get("same_deployer"):
        parts.append("deployed by the same address")
    if coord:
        parts.append(f"bought together within seconds on up to {coord} "
                     f"tokens")
    if kinds.get("co_trading"):
        parts.append("co-trading recorded")
    n = len(group["members"])
    return {"members": group["members"], "size": n,
            "strength": group["strength"], "families": fams,
            "kinds": kinds,
            # Each funder's KIND rides with it (always WALLET here: no other
            # kind links), so a page can say what the funder is.
            "funders": [{"funder": f, "fan_out": fan, "kind": fkind.get(f)}
                        for f, fan in sorted(funders.items())][:5],
            "coordinated_tokens": coord or None,
            "summary": f"{n} wallets: " + ("; ".join(parts) or "linked"),
            "note": NOTE, "derivation_version": DERIVATION_VERSION}


def _wallet_links(group: dict, wallet: str) -> list:
    out = []
    for a, b, ks in group["links"]:
        if wallet in (a, b):
            out.append({"wallet": b if a == wallet else a,
                        "kinds": sorted(ks),
                        "strength": _pair_strength(ks)})
    return out[:10]


# --------------------------------------------------------------- pass --

def _fingerprint() -> dict:
    return {
        "funding": int(engine.scalar("SELECT MAX(id) AS n FROM funding_edges",
                                     default=0) or 0),
        "relationships": int(engine.scalar(
            "SELECT MAX(updated_at) AS n FROM wallet_relationships",
            default=0) or 0),
        "clusters": int(engine.scalar("SELECT MAX(id) AS n FROM wallet_clusters",
                                      default=0) or 0),
        "trades": int(engine.scalar("SELECT MAX(id) AS n FROM trades",
                                    default=0) or 0),
        "version": DERIVATION_VERSION,
        "funder_rule": _funder_rule(),
    }


def _funder_rule() -> str | None:
    """The funder rule's version and the owner's funder-settling flags: a
    `/flag airdrop` on a funder changes no edge, so without it in the
    fingerprint the pass would skip and the flagged funder's group stand
    (the funder-rule review)."""
    try:
        from intel import funder_kind
        return f"{funder_kind.RULE_VERSION}:{funder_kind.flags_mark()}"
    except Exception:                                        # noqa: BLE001
        return None


@safe({})
def derive(*, force: bool = False, now: int | None = None,
           memo=None) -> dict:
    """One bounded pass. Skips when no input moved since the last one.

    Returns what it did: groups, wallets, rows written and removed, merges
    refused by the size cap, and the per-pass read counts. `memo` is a
    caller's `funder_kind.Memo` (the rebuild's), so a funder it already
    classified is not read twice.
    """
    from data import cursors
    now = int(now or _now())
    fp = _fingerprint()
    prev = engine.decode((cursors.cursor(CURSOR_JOB) or {}).get("state")) or {}
    if not force and prev.get("fingerprint") == fp:
        return {"skipped": True, "why": "no new evidence since the last pass",
                **{k: prev.get(k) for k in ("groups", "wallets")}}
    # NEW EVIDENCE WAITS FOR THE CLOCK. With the history backfill writing
    # trades every minute, `trades` moved on every worker tick and the pass
    # ran each time: three ~1.3 s GROUP BYs over 1.2M funding edges holding
    # the store lock (/health store_lock, 2026-10-27, while pages crawled).
    # A changed rule or version still runs at once: an owner's `/flag` must
    # settle a group now, not in a quarter of an hour.
    pfp = prev.get("fingerprint") or {}
    age = now - int(prev.get("computed_at") or 0)
    if (not force and 0 <= age < MIN_EVERY
            and pfp.get("version") == fp["version"]
            and pfp.get("funder_rule") == fp["funder_rule"]):
        return {"skipped": True, "why": f"ran {age}s ago; next after "
                f"{MIN_EVERY}s", **{k: prev.get(k) for k in ("groups",
                                                             "wallets")}}

    from intel import funder_kind
    links, budget = _Links(), {}
    # A view on the caller's memo: shared verdicts, this pass's own counts.
    memo = funder_kind.Memo(share=memo)
    _funder_evidence(links, budget, memo)
    _recurring_evidence(links, budget, memo)
    _relationship_evidence(links, budget, memo)
    _cluster_evidence(links, budget, memo)
    _coordination_evidence(links, budget, now)
    built = build_groups(links.pairs)
    # Every funder this pass classified, by kind -- counts only, for
    # /health. The refused ones were recorded here and counted nowhere.
    by_kind = memo.counts()

    want: dict = {}
    for g in built["groups"]:
        if len(want) + len(g["members"]) > MAX_ROWS:
            budget["row_cap_reached"] = True
            break
        summ = _summary(g)
        for w in g["members"]:
            want[(g["chain"], w)] = (g, summ)

    have = {(r["chain"], r["wallet"]): r for r in engine.query(
        "SELECT chain, wallet, operator_id, strength, size, "
        "derivation_version, first_assigned_at FROM wallet_operators "
        "LIMIT ?", (MAX_ROWS * 2,)) or []}
    writes = []
    for (chain, w), (g, summ) in want.items():
        cur = have.get((chain, w))
        if cur and cur["operator_id"] == g["operator_id"] \
                and cur["strength"] == g["strength"] \
                and int(cur["size"] or 0) == len(g["members"]) \
                and int(cur["derivation_version"] or 0) == DERIVATION_VERSION:
            continue                  # unchanged: not rewritten
        first = (cur or {}).get("first_assigned_at") if (
            cur and cur["operator_id"] == g["operator_id"]) else None
        writes.append((chain, w, g["operator_id"], g["strength"],
                       len(g["members"]), engine.encode(summ),
                       engine.encode(_wallet_links(g, w)),
                       DERIVATION_VERSION, now, first or now))
    for i in range(0, len(writes), 200):
        engine.executemany(
            "INSERT INTO wallet_operators(chain,wallet,operator_id,strength,"
            "size,evidence,links,derivation_version,computed_at,"
            "first_assigned_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,wallet) DO UPDATE SET "
            "operator_id=excluded.operator_id, strength=excluded.strength, "
            "size=excluded.size, evidence=excluded.evidence, "
            "links=excluded.links, "
            "derivation_version=excluded.derivation_version, "
            "computed_at=excluded.computed_at, "
            "first_assigned_at=excluded.first_assigned_at",
            writes[i:i + 200])
    gone = [k for k in have if k not in want]
    for i in range(0, len(gone), 200):
        engine.executemany(
            "DELETE FROM wallet_operators WHERE chain=? AND wallet=?",
            gone[i:i + 200])
    out = {"skipped": False,
           "groups": len({g["operator_id"] for g, _ in want.values()}),
           "wallets": len(want), "written": len(writes),
           "unlinked": len(gone), "refused_by_size": built["refused"],
           "reads": budget, "derivation_version": DERIVATION_VERSION,
           "funders_by_kind": by_kind,
           "funders_not_counted": sum(n for k, n in by_kind.items()
                                      if k != _WALLET),
           "computed_at": now}
    cursors.advance(CURSOR_JOB, ts=now, row_id=fp["funding"],
                    state={"fingerprint": fp, **{k: out[k] for k in (
                        "groups", "wallets", "written", "unlinked",
                        "refused_by_size", "funders_by_kind",
                        "funders_not_counted", "computed_at")}})
    return out


# -------------------------------------------------------------- reads --

@safe({})
def assignments(chain: str, wallets: list) -> dict:
    """{wallet: {operator_id, strength, size}} for many wallets, batched."""
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets or []
                               if w))
    out: dict = {}
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, operator_id, strength, size FROM "
                f"wallet_operators WHERE chain=? AND wallet IN ({marks})",
                (chain, *part)) or []:
            out[r["wallet"]] = {"operator_id": r["operator_id"],
                                "strength": r["strength"],
                                "size": int(r["size"] or 0)}
    return out


def independent_count(chain: str, wallets: list) -> dict:
    """How many INDEPENDENT entities a list of wallets is: a linked group
    counts once. For any crowd count ("N wallets bought this")."""
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets or []
                               if w))
    got = assignments(chain, addrs) or {}
    ops: dict = {}
    for a in addrs:
        op = (got.get(a) or {}).get("operator_id")
        if op:
            ops.setdefault(op, []).append(a)
    solo = [a for a in addrs if not (got.get(a) or {}).get("operator_id")]
    return {"wallets": len(addrs), "independent": len(solo) + len(ops),
            "linked_groups": [{"operator_id": k, "wallets": v,
                               "strength": got[v[0]]["strength"]}
                              for k, v in ops.items() if len(v) > 1],
            "note": "a linked group counts once"}


def _group_rows(rows: list) -> list:
    by: dict = {}
    for r in rows:
        g = by.setdefault(r["operator_id"], {
            "operator_id": r["operator_id"], "chain": r["chain"],
            "strength": r["strength"], "size": int(r["size"] or 0),
            "computed_at": r["computed_at"], "wallets": [],
            "evidence": engine.decode(r.get("evidence")) or {}})
        g["wallets"].append(r["wallet"])
        g["computed_at"] = max(g["computed_at"] or 0, r["computed_at"] or 0)
    for g in by.values():
        g["summary"] = g["evidence"].get("summary")
        g["note"] = NOTE
    return list(by.values())


@safe({})
def groups(*, chain: str | None = None, strength: str | None = None,
           limit: int = 50, offset: int = 0) -> dict:
    """The operator groups, biggest first. Store reads only."""
    where, args = ["1=1"], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    if strength and strength.upper() in STRENGTHS:
        where.append("strength=?")
        args.append(strength.upper())
    w = " AND ".join(where)
    total = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM (SELECT operator_id FROM wallet_operators "
        f"WHERE {w} GROUP BY operator_id) q", tuple(args), default=0) or 0)
    ids = [r["operator_id"] for r in engine.query(
        f"SELECT operator_id, MAX(size) AS s FROM wallet_operators WHERE {w} "
        f"GROUP BY operator_id ORDER BY MAX(size) DESC, operator_id "
        f"LIMIT ? OFFSET ?", tuple(args + [int(limit), int(offset)])) or []]
    rows = []
    if ids:
        marks = ",".join("?" for _ in ids)
        rows = engine.query(
            f"SELECT * FROM wallet_operators WHERE operator_id IN ({marks})",
            tuple(ids)) or []
    order = {k: i for i, k in enumerate(ids)}
    out = sorted(_group_rows(rows), key=lambda g: order[g["operator_id"]])
    return {"rows": out, "total": total, "strengths": list(STRENGTHS),
            "last_pass": last_pass(), "note": NOTE}


@safe(None)
def group(op_id: str) -> dict | None:
    rows = engine.query("SELECT * FROM wallet_operators WHERE operator_id=?",
                        (op_id,)) or []
    if not rows:
        return None
    g = _group_rows(rows)[0]
    g["links"] = {r["wallet"]: engine.decode(r.get("links")) or []
                  for r in rows}
    # What each member looks like, where the evidence permits (a recipient
    # farm, a distributor...). A failed read is None with its why -- never
    # {}, which would read as "every member an ordinary wallet".
    try:
        g["member_tags"] = member_tags(g["chain"], g["wallets"])
    except Exception as e:                                   # noqa: BLE001
        g["member_tags"] = None
        g["member_tags_error"] = type(e).__name__
    return g


def member_tags(chain: str, wallets: list) -> dict:
    """{wallet: {tag, word, why}} for the members the evidence describes;
    a member with no tag is simply not described (never "ordinary").

    * a member that is itself a non-WALLET funder (`funder_kind`) is tagged
      with that kind -- a distributor sitting inside a group;
    * a RECIPIENT FARM: no recorded trade under FULL coverage (the
      non-trader rule, `wallet_cleanup.non_traders` -- with alerted-buys-only
      coverage "no trade" is only "no trade SEEN") and nothing ever sent out,
      neither tokens nor money. A failed non-trader read tags nobody --
      the tag is a claim, and no claim is made from a failure.
    """
    from intel import funder_kind
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets or []
                               if w))
    out: dict = {}
    if not addrs:
        return out
    # The STORED kind first (what the passes and the alert path read), live
    # only where none is stored. Only a kind that describes the member is a
    # tag: a CROWD (big, nothing known) or UNREAD funder is not "a
    # distributor" -- a big operator's main wallet would have been tagged
    # one (the review).
    for a, v in (funder_kind.verdicts(chain, addrs) or {}).items():
        k = v.get("kind")
        if k in TAG_WORDS and k != TAG_RECIPIENT_FARM:
            out[a] = {"tag": k, "word": TAG_WORDS[k], "why": v.get("why")}
    rest = [a for a in addrs if a not in out]
    if not rest:
        return out
    from services import wallet_cleanup
    farms = [a for a in (wallet_cleanup.non_traders(chain, rest) or {})]
    if not farms:
        return out
    sent: dict = {}
    marks = ",".join("?" for _ in farms)
    for r in engine.query(
            f"SELECT from_address AS w, COUNT(*) AS n FROM token_transfers "
            f"WHERE chain=? AND from_address IN ({marks}) GROUP BY from_address "
            f"UNION ALL SELECT src, COUNT(*) FROM funding_edges WHERE chain=? "
            f"AND src IN ({marks}) GROUP BY src",
            (chain, *farms, chain, *farms)) or []:
        sent[r["w"]] = sent.get(r["w"], 0) + int(r.get("n") or 0)
    for a in farms:
        if not sent.get(a):
            out[a] = {"tag": TAG_RECIPIENT_FARM,
                      "word": TAG_WORDS[TAG_RECIPIENT_FARM],
                      "why": ("no trade recorded under full coverage, and it "
                              "only ever receives -- a likely recipient farm")}
    return out


@safe({})
def funders_of_wallet(chain: str, wallet: str, limit: int = 25) -> dict:
    """Every SHARED funder of one wallet (it funded 2+ wallets we store),
    each with its kind, fan-out and whether it links anybody -- the wallet
    page's LINKED WALLETS reads it beside the group, so a link the funder
    rule refused is said ("linked through a likely airdrop distributor --
    not counted") rather than silently missing. Stored reads only.

    A failed read is {} (no `rows` key, the @safe default); an empty `rows`
    is "no shared funder recorded".
    """
    from intel import funder_kind, relations
    addr = norm_address(chain, wallet)
    srcs = [r["src"] for r in engine.query(
        "SELECT src, MIN(ts) AS first_ts FROM funding_edges WHERE chain=? "
        "AND dst=? AND src IS NOT NULL GROUP BY src ORDER BY MIN(ts) LIMIT ?",
        (chain, addr, int(limit))) or []]
    # The stored kind first -- the one the operator pass and the alert path
    # read -- and live only where none is stored, so this panel and the
    # group beside it cannot disagree about a funder.
    kinds = funder_kind.verdicts(chain, srcs) if srcs else {}
    rows = []
    for s in srcs:
        v = kinds.get(s) or {}
        fan = v.get("fan_out")
        if not fan or fan < 2:
            continue                  # funded only this wallet: links nobody
        k = v.get("kind")
        counted = bool(relations.funder_strength(chain, s, fan, kind=k))
        # Stored funding is a FLOOR of a funder's real fan-out.
        if counted:
            why = (f"a wallet that funded at least {fan} stored wallets -- "
                   f"counted as a shared funder")
        else:
            why = f"{funder_kind.not_counted(k)}: {v.get('why')}"
        rows.append({"funder": s, "kind": k,
                     "word": funder_kind.WORDS.get(k), "fan_out": fan,
                     "counted": counted, "rule": v.get("rule"), "why": why})
    return {"rows": rows,
            "counted": sum(1 for r in rows if r["counted"]),
            "not_counted": sum(1 for r in rows if not r["counted"]),
            "kinds": list(funder_kind.KINDS),
            "rule_version": funder_kind.RULE_VERSION,
            "note": ("Only a funder that is plausibly a person's wallet links "
                     "wallets. Exchanges, programs and airdrop / mass "
                     "distributors are shown with their kind and never "
                     "counted; nor is a funder of more wallets than one "
                     "group holds, or one whose kind is not established yet. "
                     "Read from stored funding only, so a fan-out is at "
                     "least what is shown.")}


@safe(None)
def of_wallet(chain: str, wallet: str) -> dict | None:
    r = engine.one("SELECT operator_id FROM wallet_operators WHERE chain=? "
                   "AND wallet=?", (chain, norm_address(chain, wallet)))
    return group(r["operator_id"]) if r else None


@safe({})
def last_pass() -> dict:
    from data import cursors
    c = cursors.cursor(CURSOR_JOB) or {}
    st = engine.decode(c.get("state")) or {}
    st.pop("fingerprint", None)
    return {"ran_at": c.get("updated_at"), "runs": c.get("runs"), **st}
