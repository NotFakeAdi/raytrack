"""The public note about what changed, written for people who do not read a changelog.

The changelog is for whoever runs this: it names functions, says what was wrong
and why, and posts one entry per release to the home group. That is the wrong
register for a room of traders who only want to know what the bot does now that
it did not do last week.

So this is a separate thing, written once per batch of work, in the second
person, listing only what somebody can actually go and use. It is proposed
through the same approval gate as everything else the bot says unasked -- the
owner sees it in a DM and presses the button, or does not.
"""
import html


def post() -> str:
    """What is new, for everyone. Kept short enough to be read in a group.

    Rewritten for the multi-chain release. Written in the second person and
    around what somebody can go and do, not around what changed in the code --
    "Ethereum and Base now work" is the news; the chain registry underneath it
    is not, however much of the work it was.

    The limits are in here on purpose. A room that finds out on its own that
    /scan checks fewer things on Ethereum has learned two things: that, and
    that the bot did not mention it.
    """
    return "\n".join([
        "📣 <b>What's new in Phooka</b>", "",

        "<b>⛓ Ethereum and Base, not just Solana</b>",
        "Paste any contract from the three and everything works the same way: "
        "<code>/scan</code>, <code>/price</code>, <code>/holders</code>, "
        "<code>/walletcheck</code> and <code>/watch</code>. You do not say "
        "which chain — the bot works it out from the token itself.", "",

        "<b>🚨 Alerts on all three</b>",
        "The same three buyers worth waking up for — a whale, a wallet that "
        "went quiet for weeks and came back, a brand-new one — now on "
        "Ethereum and Base too. Buys there are checked once a minute rather "
        "than the instant they land, so an alert arrives within about a "
        "minute.", "",

        "<b>🔍 What a scan tells you there</b>",
        "Who holds it, how much, how long each wallet had been asleep before "
        "it bought, what it is worth, and <b>what the token cost when they "
        "walked in</b> — <i>“Entry $23M mc, −62% since”</i> tells you whether "
        "the wallet you are looking at is up or deeply under water.", "",

        "<b>🛑 A scan you can stop</b>",
        "If one is already running you now get a button to cancel it and "
        "start yours, instead of being told to wait. A scan stuck on a slow "
        "explorer no longer holds the room up.", "",

        "<b>🎯 Things it will no longer say</b>",
        "An Ethereum token used to be told its <i>mint and freeze authority "
        "were revoked</i> — a Solana idea that does not exist there, so it was "
        "a reassurance nobody had earned. It now reports what can actually be "
        "checked on that chain: whether the contract's code is published, and "
        "whether it can be swapped out underneath you.",
        "A card also used to say a wallet <i>added to</i> a position when it "
        "had never checked whether the wallet held any, and <i>holds at least "
        "$0</i>, and <i>holds nothing but this token</i> about wallets holding "
        "plenty. All gone.", "",

        "<b>📋 Straight about the gaps</b>",
        "A scan on Ethereum or Base runs <b>fewer checks</b> than on Solana: "
        "no sniper, no bundle, no insider trace. All three are measured in "
        "Solana's own clock and there is no equivalent — so the card says they "
        "did not run rather than showing a green tick.",
        "<b>BNB is not supported</b> and is not a setting away: nothing free "
        "will say what a BNB wallet has done, so two of the three signals "
        "would be missing. It was tried and left out.",
        "The wallets the bot follows on its own are still <b>Solana only</b>.",
        "",
        "<i>Everything is in</i> <code>/help</code><i>. The tracked wallets "
        "are still being tested — do your own research before buying "
        "anything.</i>",
    ])


def preview_note(n: int) -> str:
    who = "one chat" if n == 1 else f"{n} chats"
    return f"public note about what's new, to {who}"
