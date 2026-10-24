"""Solana data layer. Everything chain-specific lives here.

Token amounts are u64 and would lose precision as floats, so balances stay as
Python ints throughout — rounding a whale's balance quietly corrupts every
percentage derived from it.
"""
from dataclasses import dataclass, field

from .answers import MalformedResponse

SYSTEM_PROGRAM = "11111111111111111111111111111111"
INCINERATOR = "1nc1nerator11111111111111111111111111111111"

# Seed list only. The reliable check is the program-owner test in exclusion_kind;
# hardcoded address lists go stale the moment a new AMM ships.
SEED_EXCLUSIONS = {SYSTEM_PROGRAM: "burn", INCINERATOR: "burn"}

POSITIONS_KEPT = 12
HOLDINGS_KEPT = 200             # the whole priced list, for reconciliation

# Dollar-pegged symbols, used only to say how much of a wallet is sitting in
# stables rather than in something that can go to zero overnight.
STABLES = {"USDC", "USDT", "USDS", "USDE", "USDY", "PYUSD", "DAI", "FDUSD", "USDH", "UXD",
           "USD1"}      # USD1 (WLFI): audit.watch.STABLE_MINTS
# And by MINT, for a stable whose ticker is not reserved: Phantom's CASH (the
# $FTR report's buyer held and paid in it). "CASH" is a common memecoin
# name, and unlike a spoofed "USDC" (priced ~0) a real memecoin's bag
# carries a real price -- by symbol it would be counted as dollars. The same
# mints `audit.watch.STABLE_MINTS` prices at $1 (a test holds them equal;
# not imported -- audit.watch imports this module).
STABLE_MINTS = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",   # USDC
                "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",   # USDT
                "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB",   # USD1
                "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH"}   # CASH

MAX_SIG_PAGES = 3
SIG_PAGE = 1000
RECENT_TS_KEEP = 300


@dataclass
class Holder:
    owner: str
    amount: int
    token_account: str
    n_accounts: int
    native_balance: int


@dataclass
class HolderPage:
    holders: list[Holder] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    total_accounts: int = 0
    unique_owners: int = 0
    excluded_amount: int = 0
    # The paging stopped at its cap with a full last page, so there are more
    # accounts than were read and `unique_owners` is a FLOOR. A card printing
    # it bare stated a capped count as the exact one.
    capped: bool = False
    # A LATER PAGE THAT DID NOT ANSWER (the EVM reader keeps the pages that
    # did): what is missing, in words. Set, the scan is PARTIAL -- never
    # "complete" over a holder list cut short (Track D, 2026-10-14).
    partial_why: str | None = None



def funding_from(parsed: dict | None, owner: str
                 ) -> tuple[str | None, float | None, int | None]:
    """Who paid for this wallet's first transaction, how much SOL, and when.

    The amount and the time ride along for the cluster card's COMMON FUNDING
    SOURCE (.184): "one address funded these four" is a pattern, "it sent
    them 12 SOL an hour before launch" is what makes it worth a look. Read
    from the same parsed transaction, so it costs no call.
    """
    inbound = [t for t in ((parsed or {}).get("nativeTransfers") or [])
               if t.get("toUserAccount") == owner]
    if not inbound:
        return None, None, None
    t = max(inbound, key=lambda t: t.get("amount") or 0)
    lam = t.get("amount")
    return (t.get("fromUserAccount"), round(lam / 1e9, 4) if lam else None,
            (parsed or {}).get("timestamp"))


def funder_from(parsed: dict | None, owner: str) -> str | None:
    """Who paid for this wallet's first transaction.

    The largest inbound native transfer on it. Split out of enrich so the
    single-wallet path and the batched scan path decide it the same way -- two
    copies of this would drift, and one of them would be the one nobody looks
    at.
    """
    inbound = [t for t in ((parsed or {}).get("nativeTransfers") or [])
               if t.get("toUserAccount") == owner]
    if not inbound:
        return None
    return max(inbound, key=lambda t: t.get("amount") or 0).get("fromUserAccount")


async def resolve_funders(helius, wallets: list[dict]) -> None:
    """Fill in `funder` for many wallets in as few calls as possible.

    Helius parses up to a hundred signatures per request, so fifty wallets cost
    one call rather than fifty. Mutates in place because the rows are already
    being built; a wallet whose signature is missing, or whose transaction does
    not come back, keeps funder None -- which is the same "not knowable" it had
    before, not a claim that nobody funded it.
    """
    want = {w["firstSig"]: w for w in wallets
            if w.get("firstSig") and not w.get("funder")}
    if not want:
        return
    try:
        parsed = await helius.parse_transactions(list(want))
    except Exception as e:
        print("[funders]", type(e).__name__, str(e)[:80])
        return
    for tx in parsed or []:
        w = want.get(tx.get("signature"))
        if w:
            f, sol, ts = funding_from(tx, w.get("address") or w.get("owner") or "")
            w["funder"] = f
            if f:
                w["fundedSol"], w["fundedTs"] = sol, ts


class SolanaAdapter:
    def __init__(self, client):
        self.h = client

    # ---------------- token ----------------

    async def get_token(self, mint: str) -> dict:
        info = await self.h.get_account_info(mint)
        if not info:
            raise ValueError("That mint does not exist on Solana mainnet.")
        supply = await self.h.get_supply(mint)

        parsed = ((info or {}).get("data") or {}).get("parsed", {}).get("info", {}) or {}

        meta: dict = {}
        try:
            asset = await self.h.get_asset(mint)
            content = ((asset or {}).get("content") or {}).get("metadata") or {}
            authorities = (asset or {}).get("authorities") or []
            creators = (asset or {}).get("creators") or []
            meta = {
                "name": content.get("name"),
                "symbol": content.get("symbol"),
                "updateAuthority": authorities[0].get("address") if authorities else None,
                "creator": next((c.get("address") for c in creators if c.get("verified")), None),
                "mutable": (asset or {}).get("mutable"),
            }
        except Exception:
            # DAS metadata is optional; a token without it is still auditable.
            pass

        return {
            "mint": mint,
            "decimals": parsed.get("decimals") or 0,
            "supply": int(supply.get("amount") or 0),
            "uiSupply": supply.get("uiAmount"),
            # The first two things to look at. A live mint authority means supply
            # can still be inflated under you; a live freeze authority means your
            # tokens can be frozen in place.
            "mintAuthority": parsed.get("mintAuthority"),
            "freezeAuthority": parsed.get("freezeAuthority"),
            **meta,
        }

    async def get_launch(self, mint: str) -> dict:
        """Oldest signature on the mint is the deploy — but only if we reached it.

        On a mint that trades, the signature history is far deeper than
        MAX_SIG_PAGES, and the oldest signature we reach is just some recent
        swap. Taking its feePayer as the deployer produced a 24-day-old token
        reported as 21 minutes old with a random trader labelled "team". When
        the walk is truncated, report nothing instead.
        """
        sigs, truncated = await self._walk_back(mint)
        if not sigs:
            return {}
        if truncated:
            return {"launchTruncated": True}
        oldest = sigs[-1]
        deployer = None
        try:
            parsed = await self.h.parse_transactions([oldest["signature"]])
            deployer = (parsed[0] or {}).get("feePayer") if parsed else None
        except Exception:
            pass  # non-fatal: deployer stays unknown and insider tracing is skipped
        return {
            "launchSig": oldest["signature"],
            "launchSlot": oldest.get("slot"),
            "launchTs": oldest.get("blockTime"),
            "deployer": deployer,
        }

    # ---------------- holders ----------------

    async def get_holders(self, mint: str, *, top_n: int = 50, max_pages: int = 30) -> HolderPage:
        by_owner: dict[str, dict] = {}
        total_accounts = 0
        capped = False

        for page in range(1, max_pages + 1):
            # A PAGE IS READ WHOLE OR NOT AT ALL. These pages are not sorted
            # by balance, so a top 50 ranked over the pages that answered is
            # the top of a SAMPLE: a page that is refused raises (the scan
            # fails with the refusal's own cause), and one that answers in
            # a shape we cannot read raises as that (Track D, 2026-10-14:
            # it was an AttributeError, "internal error", our bug).
            res = await self.h.get_token_accounts(mint, page=page)
            accounts = res.get("token_accounts") if isinstance(res, dict) else None
            if accounts is None and isinstance(res, dict) and not res:
                accounts = []
            if not isinstance(accounts, list):
                raise MalformedResponse(
                    f"Helius answered getTokenAccounts page {page} without a "
                    f"token_accounts list (could not read the answer)")
            if not accounts:
                break
            for acc in accounts:
                if not isinstance(acc, dict) or not acc.get("owner") \
                        or not acc.get("address"):
                    raise MalformedResponse(
                        f"Helius answered getTokenAccounts page {page} with a "
                        f"token account missing its owner or address (could "
                        f"not read the answer)")
                try:
                    amt = int(acc.get("amount") or 0)
                except (TypeError, ValueError):
                    raise MalformedResponse(
                        f"Helius answered getTokenAccounts page {page} with an "
                        f"amount that is not a number (could not read the "
                        f"answer)") from None
                if amt <= 0:
                    continue
                entry = by_owner.setdefault(acc["owner"], {"amount": 0, "accounts": []})
                entry["amount"] += amt
                entry["accounts"].append(acc["address"])
                total_accounts += 1
            if len(accounts) < 1000:
                break
        else:
            # Every page read and the last one still full: more exist.
            capped = max_pages > 0

        ranked = sorted(by_owner.items(), key=lambda kv: kv[1]["amount"], reverse=True)

        # One batched call resolves both the exclusion test and the SOL balance
        # used for the exchange heuristic.
        infos = await self.h.get_multiple_accounts([a for a, _ in ranked[: top_n * 3]])

        out = HolderPage(total_accounts=total_accounts, unique_owners=len(by_owner),
                         capped=capped)
        for addr, data in ranked:
            info = infos.get(addr)
            kind = exclusion_kind(addr, info)
            if kind:
                out.excluded_amount += data["amount"]
                if len(out.excluded) < 12:
                    out.excluded.append({"owner": addr, "kind": kind, "amount": data["amount"]})
                continue
            out.holders.append(Holder(
                owner=addr,
                amount=data["amount"],
                token_account=data["accounts"][0],
                n_accounts=len(data["accounts"]),
                native_balance=int((info or {}).get("lamports") or 0),
            ))
            if len(out.holders) >= top_n:
                break
        return out

    async def entry_tx(self, token_account: str) -> dict:
        """When did this holder first get the token?

        An associated token account exists for one mint only, so its oldest
        signature IS the entry. One call, rather than walking a whale's entire
        history hunting for the buy.
        """
        sigs, truncated = await self._walk_back(token_account)
        if not sigs:
            return {}
        if truncated:
            return {"entryTruncated": True}
        oldest = sigs[-1]
        return {
            "entrySig": oldest["signature"],
            "entrySlot": oldest.get("slot") or 0,
            "entryTs": oldest.get("blockTime") or 0,
            # Not truncated, so this is the account's whole history in one mint.
            # Handed back for activity parsing rather than fetched again.
            "sigs": sigs,
        }

    # ---------------- wallet enrichment ----------------

    async def enrich(self, owner: str, *, want_funder: bool = True) -> dict:
        """Age, activity, funding source and recent timestamps for one wallet.

        recent_ts is what makes dormancy work: with the timestamps in hand you
        can ask "when was this wallet last active before it bought" for any
        token. Storing first and last only cannot answer that.
        """
        pages: list[list[dict]] = []
        before = None
        count = 0
        exact = True

        for i in range(MAX_SIG_PAGES):
            page = await self.h.get_signatures(owner, limit=SIG_PAGE, before=before)
            if not page:
                break
            pages.append(page)
            count += len(page)
            before = page[-1]["signature"]
            if len(page) < SIG_PAGE:
                break
            if i == MAX_SIG_PAGES - 1:
                exact = False  # older history exists, we stopped

        if not pages:
            return {"address": owner, "txCount": 0, "txCountExact": True, "recentTs": []}

        flat = [s for p in pages for s in p]
        newest, oldest = flat[0], flat[-1]

        funder = None
        if exact and want_funder:
            # One holder, one call -- fine here, and NOT fine in a scan.
            #
            # A scan enriches fifty wallets, so this parsed fifty transactions
            # one at a time: measured at 50 of the 126 calls this endpoint took
            # on a single scan. Helius accepts a hundred signatures per call,
            # so the scan passes want_funder=False and batches them all into
            # one request afterwards -- see resolve_funders. Everything else
            # asks about a single wallet and keeps the simple path.
            try:
                parsed = await self.h.parse_transactions([oldest["signature"]])
                funder = funding_from(parsed[0] if parsed else None, owner)[0]
            except Exception:
                pass  # non-fatal: the wallet just has no traceable funder

        return {
            "address": owner,
            "firstTxTs": oldest.get("blockTime") or 0,
            "lastTxTs": newest.get("blockTime") or 0,
            "txCount": count,
            "txCountExact": exact,
            "funder": funder,
            # The signature the funder is read from, so a caller with many
            # wallets can batch the lookup instead of paying a call each.
            # Only set when the walk actually reached the wallet's first
            # transaction -- otherwise it is just where we stopped looking,
            # and the wallet has no knowable funder.
            "firstSig": oldest["signature"] if exact else None,
            "recentTs": [s["blockTime"] for s in flat if s.get("blockTime")][:RECENT_TS_KEEP],
            "enrichedAt": int(__import__("time").time()),
        }

    async def portfolio(self, owner: str) -> dict:
        """What is this wallet actually worth, across everything it holds?

        Share of one token says nothing about size: 3% of a $40k launch is
        $1,200. searchAssets prices every fungible position in a single call,
        and showNativeBalance adds SOL, which is not in the fungible list.
        """
        try:
            res = await self.h.search_fungible(owner)
        except Exception as e:
            # Which failure it was, kept rather than thrown away. "Could not be
            # priced" was printed for a wallet whose portfolio prices perfectly
            # well when asked again -- it had been rate-limited under load, and
            # the card could not tell that from a wallet holding nothing.
            print("[portfolio]", owner[:8], type(e).__name__, str(e)[:120])
            return {"usdKnown": False, "priceError": type(e).__name__}

        positions = []
        for it in (res or {}).get("items") or []:
            info = it.get("token_info") or {}
            usd = (info.get("price_info") or {}).get("total_price")
            if not isinstance(usd, (int, float)) or usd <= 0:
                continue
            # `mint` so a caller can tell WHAT the money is in. A portfolio
            # total is only as meaningful as the liquidity behind its
            # positions, and without the mint nothing downstream can check.
            # `qty` and `price` since v36: the wallet page reconciles these
            # balances against the positions its ledger rebuilt from trades,
            # and a dollar figure alone cannot say which quantity it is.
            try:
                qty = int(info.get("balance") or 0) / 10 ** int(
                    info.get("decimals") or 0)
            except (TypeError, ValueError):
                qty = None
            positions.append({"symbol": info.get("symbol") or it["id"][:4],
                              "usd": float(usd), "mint": it["id"], "qty": qty,
                              "price": (info.get("price_info") or {})
                              .get("price_per_token")})

        nb = (res or {}).get("nativeBalance") or {}
        sol_usd = nb.get("total_price")
        if isinstance(sol_usd, (int, float)) and sol_usd > 0:
            positions.append({"symbol": "SOL", "usd": float(sol_usd),
                              "native": True,
                              "qty": (int(nb.get("lamports") or 0) / 1e9)
                              if nb.get("lamports") else None,
                              "price": nb.get("price_per_sol")})

        positions.sort(key=lambda p: p["usd"], reverse=True)

        return {
            "usdKnown": True,
            # Distinct priced holdings. Custodial wallets carry hundreds; this is
            # corroboration, not a trigger, because an active trader can hold 500
            # dust positions too.
            "positionCount": len(positions),
            "usdTotal": sum(p["usd"] for p in positions),
            # Symbol match, not a mint allowlist. A scam token spoofing the USDC
            # symbol carries whatever price the oracle gives it, which is ~0.
            "stableUsd": sum(p["usd"] for p in positions
                             if p["symbol"].upper() in STABLES
                             or p.get("mint") in STABLE_MINTS),
            "positions": positions[:POSITIONS_KEPT],
            # The WHOLE priced list, for the wallet page and the ledger's
            # holdings reconciliation (v36). `positions` stays the card's top
            # twelve; a card that printed the other 180 would not fit, and a
            # reconciliation against twelve of them would call the rest sold.
            "holdings": positions[:HOLDINGS_KEPT],
            "holdingsComplete": len(positions) <= HOLDINGS_KEPT,
        }

    async def _walk_back(self, address: str) -> tuple[list[dict], bool]:
        """Walks toward the oldest signature, keeping only the last page.

        `truncated` is true when the cap was hit with more history behind us,
        which means the oldest signature returned is NOT the account's first.
        """
        sigs: list[dict] = []
        before = None
        truncated = False
        for i in range(MAX_SIG_PAGES):
            page = await self.h.get_signatures(address, limit=SIG_PAGE, before=before)
            if not page:
                break
            sigs = page
            before = page[-1]["signature"]
            if len(page) < SIG_PAGE:
                break
            if i == MAX_SIG_PAGES - 1:
                truncated = True
        return sigs, truncated


def exclusion_kind(address: str, account_info: dict | None) -> str | None:
    """Returns an exclusion reason, or None if this looks like a real wallet.

    The general rule beats any hardcoded list: if the holder account is owned by
    a program rather than the System Program, it is a pool, vault, PDA or escrow.
    That single check removes Raydium, Meteora, pump.fun curves, staking
    contracts and most bridges with nothing to maintain.
    """
    if address in SEED_EXCLUSIONS:
        return SEED_EXCLUSIONS[address]
    if not account_info:
        return None  # unfunded system account, still a person
    owner = account_info.get("owner")
    if owner and owner != SYSTEM_PROGRAM:
        return "pool"
    return None


# A wallet waking up does several things in a row: it is funded, it wraps SOL,
# it swaps. Those are one episode, minutes long, and measuring dormancy to the
# most recent of them says the wallet was active thirty seconds ago -- which is
# true and useless. A wallet silent for fifteen days that is funded from an
# exchange and buys twenty minutes later is the signal, and it was being
# dropped for looking busy.
#
# So the walk steps back through the episode the buy belongs to and reports the
# quiet before it. The limits stop that swallowing genuine activity: a wallet
# trading every half hour all week is not dormant, and collapsing its whole
# week would say it was.
EPISODE_STEP = 3600          # a gap this small is the same waking episode
EPISODE_SPAN = 3 * 3600      # but an episode cannot be longer than this
EPISODE_TXS = 12             # nor cover more transactions than this


def dormancy_gap(recent_ts: list[int], entry_ts: int) -> int | None:
    """How long the wallet was quiet before it woke up and made this buy.

    Returns None when the answer is not knowable from what we cached, which is
    better than reporting a confident wrong number.
    """
    if not entry_ts or not recent_ts:
        return None
    prior = sorted((t for t in recent_ts if t < entry_ts), reverse=True)
    if not prior:
        return None  # the wallet's first-ever action was this buy

    cursor, collapsed = entry_ts, 0
    for t in prior:
        contiguous = (cursor - t <= EPISODE_STEP
                      and entry_ts - t <= EPISODE_SPAN
                      and collapsed < EPISODE_TXS)
        if contiguous:
            cursor, collapsed = t, collapsed + 1
            continue
        return entry_ts - t
    # Everything visible belongs to this episode: the wallet has been busy for
    # as long as we can see, which is not a dormancy claim.
    return None


def waking_span(recent_ts: list[int], entry_ts: int) -> int:
    """How long the wallet had been awake before the buy, within its episode.

    Zero when the buy was the first thing it did. This is what makes the card
    able to say "funded 21 minutes before buying" rather than leaving the
    reader to wonder why a fifteen-day-idle wallet had a transaction in it.
    """
    if not entry_ts or not recent_ts:
        return 0
    prior = sorted((t for t in recent_ts if t < entry_ts), reverse=True)
    cursor, collapsed, oldest = entry_ts, 0, entry_ts
    for t in prior:
        if (cursor - t <= EPISODE_STEP and entry_ts - t <= EPISODE_SPAN
                and collapsed < EPISODE_TXS):
            cursor, collapsed, oldest = t, collapsed + 1, t
            continue
        break
    return max(0, entry_ts - oldest)
