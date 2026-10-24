---
paths:
  - "app.py"
  - "flows.py"
  - "audit/watch.py"
  - "audit/solana.py"
  - "audit/helius.py"
  - "audit/activity.py"
  - "store.py"
---

# Solana buys, the webhook and buy sizing

How a buy is detected and sized; the traps that shipped twice.

**A "has been read" timestamp must not be stamped by a failed read, and sibling
backfills must both get the chain fix.** `backfill_gaps` and
`backfill_positions` sit twenty lines apart and both asked Solana about whatever
token they were given. The first was fixed — it reads the token's chain, and the
comment there explains why. The second was missed, kept calling a Solana-only
walk for `0x` wallets, and then recorded each failure in `posAt`, the field whose
whole meaning is "this position HAS been read". The card valued the row on the
strength of that, found the defaulted zeros, and told 58 dormant $ASTEROID
buyers they had each **sold out at exactly breakeven**. Two rules fell out of it:
a failure gets its own key (`posFailedAt`), never the success field; and when a
chain bug is fixed, grep for the sibling that does the same thing to the same
data. Half a fix is the dangerous kind, because the fixed half is what gets
re-read.

**A buy does not have to move SOL, and a fill does not have to cross a pool.**
Both halves of one report, 2026-09-12, and each would have killed the alert on
its own. `buys()` sized a purchase from the buyer's **native balance change**,
so a $14,000 buy routed through Jupiter and paid for with another token arrived
at the size floor as **$0.66** — the fee. USDC, USDT and wrapped SOL a wallet
already holds are the same hole: all token transfers, no lamports. A token
quoted against something other than SOL (the one in the report trades against
DKNG) had *every* buy on it sized at nothing. Payment is now read net rather
than gross — a route borrowed 13,513 USDC and handed the same 13,513 back — and
valued from the token side when the payment itself cannot be priced.

Two guards make that safe, and both are measured rather than assumed. Token
payment counts **only for the fee payer**: 36 of 37 real buyers on the live pool
list are the fee payer, and lifting the restriction turns 24 routers and pool
authorities into whales, because a pool receiving the token and paying out a
token has exactly the shape of a buyer. And the buyer's **net** holding of the
watched token must be positive: a route that passes *through* it ends holding
none, which native-only sizing rejected by accident and nothing rejects by
accident once USDC counts.

The second half is worse, because no sizing fix reaches it. That buy was filled
straight from a **market maker's own wallet** — System-owned, 1,274 SOL, no
program data — so it touched none of the token's eleven pools and the webhook
never delivered it. A pool list is a guess about where a token will trade and is
wrong three ways: pools made after the watch, pools the index did not return,
and fills that cross no pool at all. **The mint is registered alongside the
pools now.** SPL's checked transfer names it, measured 56/56 on real swaps and
always in the static keys rather than behind a lookup table, so it is a superset
of the pools at one slot per token instead of one per pool.

**And the fix for it double-counted a wrap, which is the trap inside the
trap.** Counting wSOL as payment is right; counting it *alongside* the native
balance change is not. Wrapping inside the swap moves lamports from the wallet
into a wSOL account it owns, so the chain reports the same payment twice and
the buyer was charged exactly **2.00x** — measured live, 4.100013 SOL read as
8.200013 and 4.95 as 9.956. The rule that survives it: **size a payment from
where the wallet ENDED UP, not from what moved past it.**
`accountData[].tokenBalanceChanges` carries the owner and the net delta, a
wrap-and-spend nets to zero there, and wSOL held beforehand nets to what left.
Transfers still answer everything else, because only wSOL has an internal move
that looks like a second payment.

Also worth knowing when a report says the size is wrong: **a routed order fills
on several pools, and a token's trade table usually shows one of them.** A
reported "wrong alert" was a $9,000 USDC order that filled 36,922 tokens on one
pool and 22,548 on another; GMGN showed only the second leg, so the card's
59,470 tokens looked like nearly three times the truth and was exactly right.
Add the legs before believing the screenshot.

**A dollar the lists do not name is a token.** USD1 (LetsBonk / Raydium's
quote) was in neither `audit.watch.STABLE_MINTS` nor `config.QUOTE_MINTS`,
so a USD1-paid buy was token-for-token: unpriced, plus a SELL of the USD1
in `trades`. A new stablecoin goes in BOTH sets and in
`flows.STABLE_SYMBOLS` (the card's name for it).

**"Looked at once, judged unremarkable" must not be permanent when nothing was
established.** A wallet earning no labels is memoised and every later buy from
it on that token returns None for free. But if its portfolio would not price,
"not a whale" was never established — a rate limit was. And worth is a statement
about a moment: the wallet holding $80k this morning is the one adding $50k
tonight. `_relook` re-opens a verdict reached without a priced portfolio at
once, and a stale one only for a buy over `BIG_BUY_USD`, so the re-asking is
rationed rather than free.


**A tracked wallet's buy does not have to move SOL either, and that one sets
the COST BASIS.** `audit/watch.py :: buys` was fixed for this in `.131`/`.133`;
`app.parse` -- the tracked-wallet parser twelve hundred lines away -- was not,
and it is the one whose number is stored. A purchase paid in USDC, or in
wrapped SOL the wallet already held, moves no lamports, so it arrived as the
transaction FEE: a $14,000 position recorded at about a cent, and every later
sell of it reading as a twenty-thousand-fold return with nothing anywhere
saying so. `flows.py` owns the reading now and both paths use the same rule --
**size from where the wallet ENDED UP, net, and store an unpriceable payment as
UNPRICED rather than as zero.** The lesson is the one `backfill_positions`
already carries: when a sizing bug is fixed, grep for the sibling that does the
same thing to the same data.

**A buy can be paid by one wallet and delivered to another** (owner, $FTR,
2026-10-20/21; the real transaction is `tests._ftr_real`, a Jupiter RouteV2
for Phantom: AuHRS... paid 3,901 CASH, the FTR passed through its own new
account to LWP6oA...'s). `flows.destination_buy` is the ONE decision
(`buys()` and `flows.read` both read it), and three review traps sit in it:
the payer's SOL counts only past the fee, rent into token accounts, lamports
to accounts no token moved through (tips, protocol fees) and anything handed
to the recipient (`_destination_payment`) -- fee + the recipient's ATA rent +
a tip passes 0.003 SOL; somebody must have SOLD the token (the accounts that
gave it up were paid or are program-owned, >= `DEST_SELLER_SHARE` of what
arrived) -- a relayed transfer's sender was paid nothing; and fee accounts or
route dust may keep up to `DEST_DUST_SHARE` of the token without making it
"two recipients". A route through the payer's own account nets to float
residue (~1e-10): both readers compare a net against what passed through,
never against zero. The trade row carries `recipient`; `intel.positions`
takes such a buy straight back out of the payer's bag at its own cost.
UNVERIFIED delivery: in that real buy the FTR mint and the pool were loaded
from address lookup tables (only payer and recipient were static keys), so
"the mint is always in the static keys" did not hold for it, and whether the
main webhook matched it is not established.
