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

    Rewritten for the launch-alerts release. Written in the second person and
    around what somebody can go and do, not around what changed in the code --
    "Ethereum and Base now work" is the news; the chain registry underneath it
    is not, however much of the work it was.

    The limits are in here on purpose. A room that finds out on its own that
    /scan checks fewer things on Ethereum has learned two things: that, and
    that the bot did not mention it.
    """
    return "\n".join([
        "📣 <b>What's new in Phooka</b>", "",

        "<b>🚀 Launch alerts — /deployintel</b>",
        "Phooka now watches new token launches on Solana, Ethereum, Base, BNB "
        "and Robinhood, and flags the ones where the wallet behind the launch "
        "is worth a look: a rich deployer, a first-ever launch, a deployer "
        "back after a long quiet spell, or a fresh wallet funded by a rich "
        "one. It is off until you turn it on in your chat, and you pick the "
        "chains, the triggers and the floors.", "",

        "<b>🎯 Which launchpad</b>",
        "Solana launches are tagged with where they came from: Pump.fun, "
        "Bonk.fun, Stonk.fun, Bags.fm, Boop.fun, Meteora DBC or Jupiter "
        "Studio. Pick the ones you want in /deployintel, or mute one from "
        "/deployerstatus. Muting one never silences the rest.", "",

        "<b>📡 /deployerstatus</b>",
        "Is the launch feed live right now? What each chain has seen in the "
        "last hour, which launchpads are active and when the last alert went "
        "out, in one message you can refresh.", "",

        "<b>✅ Checked before it is sent</b>",
        "Before a launch alert goes out, the bot checks whether the token can "
        "actually be bought and sold, and flags the risks it can see. A strong "
        "signal is never called safe, and anything it could not check says "
        "<i>not checked</i> rather than guessing.", "",

        "<b>❓ Easier to find your way</b>",
        "/help is short again, and every command now shows up when you type "
        "<b>/</b>, including /deployintel and /deployerstatus.", "",

        "<b>📋 Straight about the gaps</b>",
        "By default a launch is only sent when a real buy-and-sell route can "
        "be verified, and today that is possible on Solana only. Launches on "
        "the other chains are still recorded and counted, but not sent as "
        "trade ideas.",
        "Launchpads can only be identified on Solana. Stonk.fun and Jupiter "
        "Studio are named from Jupiter's label, so when it has none they show "
        "as the platform they run on. A route that exists now is not a "
        "promise that an order will fill.", "",

        "<i>Everything is in</i> <code>/help</code><i>. /scan, /price, "
        "/walletcheck and /watch work as before. The tracked wallets are still "
        "being tested — do your own research before buying anything.</i>",
    ])

def preview_note(n: int) -> str:
    who = "one chat" if n == 1 else f"{n} chats"
    return f"public note about what's new, to {who}"
