"""Where RayTrack found each wallet: the scans, Discovery runs, top-trader
walks, winners and alerts that surfaced it, newest first.

Reported with the Top Traders table: a ranked wallet said what it had made
and how good it was, and nothing about where it came from -- so "which play
was this?" meant opening the wallet. This answers it for a whole page in a
fixed number of reads per 200 wallets (the Top Traders build's query count
is pinned and must not grow with the wallet count).

Why found and whether it is good stay separate (section 5): this module
says only where a wallet was seen, never what that implies.

Sources, each read once per batch:
  * `discovery_wallets` x `discovery_runs` -- a /scan (TELEGRAM) or a
    Discovery run (DASHBOARD) that kept the wallet, with its rank there;
  * `wallet_plays` -- a top-traders walk (rank, return) or a winner's early
    buyers (rank);
  * `wallet_observations` -- everything else (alerts, tracking, manual),
    grouped per source and token.
"""
from __future__ import annotations

from data import engine

#: Entries kept per wallet; the rest are counted (`total`).
MAX_ENTRIES = 8

_CHUNK = 200

#: Plain words per kind, for the card, the table and the export.
LABELS = {
    "scan": "/scan",
    "discovery": "Discovery",
    "top_traders": "Top traders",
    "early_buyer": "Early in a winner",
    "alert": "Alert",
    "tracking": "Tracked",
    "manual": "Added by hand",
    "dca": "DCA alert",
    "cluster": "Cluster alert",
}

#: Where a play or a scan found it outranks an alert in the list: the owner
#: asked "if any specific play".
_ORDER = {"top_traders": 0, "early_buyer": 0, "scan": 1, "discovery": 1}

_OBS_KIND = {"WATCH_ALERT": "alert", "TRACKING": "tracking",
             "MANUAL": "manual", "DCA": "dca", "CLUSTER": "cluster",
             "SCAN": "scan"}


def _marks(n: int) -> str:
    return ",".join("?" for _ in range(n))


def for_wallets(chain: str, wallets: list) -> dict:
    """{wallet: {"entries": [...], "total": n, "text": "..."}}.

    Each entry: {kind, label, token, symbol, rank, return_pct, at, times,
    run_id, walk_complete} -- `run_id` the newest scan / Discovery run /
    walk that found it there (None for a sighting with no run: an alert, a
    manual add); `walk_complete` False when a top-traders rank came from a
    walk that read PART of the token's history (the Cali review, D2: the
    home group's roster card said "#3 trader on $CALI" for a rank inside
    1,000 of at least 10,000 transactions), None when not known.
    A wallet with nothing recorded gets no key -- unknown, not "nowhere".
    A failed read leaves what the other reads found; it never raises.
    """
    addrs = [w for w in dict.fromkeys(wallets or []) if w]
    found: dict = {}

    def add(w, kind, token=None, symbol=None, rank=None, ret=None, at=None,
            times=1, run_id=None, walk_complete=None):
        key = (kind, token)
        got = found.setdefault(w, {})
        cur = got.get(key)
        if cur is None:
            got[key] = {"kind": kind, "label": LABELS.get(kind, kind),
                        "token": token, "symbol": symbol, "rank": rank,
                        "return_pct": ret, "at": at, "times": times or 1,
                        "run_id": run_id, "walk_complete": walk_complete}
            return
        cur["times"] += times or 1
        if run_id is not None and (cur.get("run_id") is None
                                   or run_id > cur["run_id"]):
            cur["run_id"] = run_id
        if rank is not None and (cur["rank"] is None or rank < cur["rank"]):
            cur["rank"] = rank
            # The rank's own walk says what it is ranked over.
            cur["walk_complete"] = walk_complete
        if at and (cur["at"] is None or at > cur["at"]):
            cur["at"] = at
        cur["symbol"] = cur["symbol"] or symbol
        if cur["return_pct"] is None:
            cur["return_pct"] = ret

    for i in range(0, len(addrs), _CHUNK):
        part = addrs[i:i + _CHUNK]
        m = _marks(len(part))
        try:
            for r in engine.query(
                    "SELECT dw.wallet AS wallet, dr.source AS source, "
                    "dr.token AS token, MAX(dr.symbol) AS symbol, "
                    "MIN(dw.rank) AS rank, MAX(dw.observed_at) AS at, "
                    "MAX(dr.id) AS run_id, "
                    "COUNT(*) AS n FROM discovery_wallets dw "
                    "JOIN discovery_runs dr ON dr.id = dw.run_id "
                    f"WHERE dw.chain=? AND dw.wallet IN ({m}) "
                    "AND dw.excluded = 0 "
                    "GROUP BY dw.wallet, dr.source, dr.token",
                    (chain, *part)) or []:
                kind = ("scan" if (r.get("source") or "").upper() == "TELEGRAM"
                        else "discovery")
                add(r["wallet"], kind, r.get("token"), r.get("symbol"),
                    r.get("rank"), None, r.get("at"), r.get("n"),
                    run_id=r.get("run_id"))
        except Exception as e:                               # noqa: BLE001
            print("[found_from discovery]", type(e).__name__, str(e)[:100])
        played: set = set()
        try:
            for r in engine.query(
                    "SELECT wallet, token, symbol, source, role, rank, "
                    "return_pct, found_at, run_id, evidence FROM wallet_plays "
                    f"WHERE chain=? AND wallet IN ({m})",
                    (chain, *part)) or []:
                kind = ("early_buyer" if r.get("role") == "early_buyer"
                        else "top_traders")
                played.add((r["wallet"], r.get("token"),
                            (r.get("source") or "").upper()))
                add(r["wallet"], kind, r.get("token"), r.get("symbol"),
                    r.get("rank"), r.get("return_pct"), r.get("found_at"),
                    run_id=r.get("run_id"),
                    walk_complete=_walk_complete(kind, r.get("evidence")))
        except Exception as e:                               # noqa: BLE001
            print("[found_from plays]", type(e).__name__, str(e)[:100])
        try:
            for r in engine.query(
                    "SELECT wallet, source, token, MAX(observed_at) AS at, "
                    "COUNT(*) AS n FROM wallet_observations "
                    f"WHERE chain=? AND wallet IN ({m}) "
                    "AND source <> 'WALLET_DISCOVERY' "
                    "GROUP BY wallet, source, token",
                    (chain, *part)) or []:
                src = (r.get("source") or "").upper()
                if src in ("TOP_TRADERS", "WINNER_EXCAVATION"):
                    # The play row above says more (rank, return); a
                    # sighting with no play row still counts.
                    if (r["wallet"], r.get("token"), src) in played:
                        continue
                    kind = ("top_traders" if src == "TOP_TRADERS"
                            else "early_buyer")
                else:
                    kind = _OBS_KIND.get(src)
                    if kind is None:
                        continue
                add(r["wallet"], kind, r.get("token"), None, None, None,
                    r.get("at"), r.get("n"))
        except Exception as e:                               # noqa: BLE001
            print("[found_from observations]", type(e).__name__, str(e)[:100])

    # Symbols the rows did not carry, in one read per 200 tokens.
    need = sorted({e["token"] for got in found.values() for e in got.values()
                   if e["token"] and not e["symbol"]})
    syms: dict = {}
    for i in range(0, len(need), _CHUNK):
        part = need[i:i + _CHUNK]
        try:
            for r in engine.query(
                    "SELECT address, symbol FROM tokens WHERE chain=? AND "
                    f"address IN ({_marks(len(part))})", (chain, *part)) or []:
                if r.get("symbol"):
                    syms[r["address"]] = r["symbol"]
        except Exception as e:                               # noqa: BLE001
            print("[found_from symbols]", type(e).__name__, str(e)[:100])
            break

    out: dict = {}
    for w, got in found.items():
        entries = list(got.values())
        for e in entries:
            e["symbol"] = e["symbol"] or syms.get(e["token"])
        entries.sort(key=lambda e: (_ORDER.get(e["kind"], 2), -(e["at"] or 0)))
        out[w] = {"entries": entries[:MAX_ENTRIES], "total": len(entries),
                  "text": "; ".join(words(e) for e in entries[:MAX_ENTRIES])}
    return out


def _walk_complete(kind: str, evidence) -> bool | None:
    """Whether a TRADER play's walk read the token's whole history (the
    play's evidence, `top_traders._play_of`); None when the play does not
    say (recorded before the field) or is not a trader's."""
    if kind != "top_traders":
        return None
    try:
        ev = evidence if isinstance(evidence, dict) else engine.decode(evidence)
    except Exception:                                        # noqa: BLE001
        return None
    wc = ev.get("walk_complete") if isinstance(ev, dict) else None
    return None if wc is None else bool(wc)


def words(e: dict) -> str:
    """One entry as a short phrase: '/scan · BONK #4', 'Top traders · WIF
    #3 +240%' -- 'Top traders · CALI #3 (partial read)' when the walk read
    part of the history. The token is named by symbol when known, else
    shortened."""
    tok = e.get("symbol") or ((e.get("token") or "")[:4] + "…"
                              if e.get("token") else "")
    bits = [e.get("label") or e.get("kind") or "?"]
    if tok:
        bits.append(str(tok))
    out = " · ".join(bits)
    if e.get("rank") is not None:
        out += f" #{e['rank']}"
        if e.get("walk_complete") is False:
            out += " (partial read)"
    if e.get("return_pct") is not None:
        out += f" {e['return_pct']:+.0f}%"
    return out
