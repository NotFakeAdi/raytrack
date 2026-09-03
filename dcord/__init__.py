"""The Discord front end.

Everything below the chat layer -- the scanner, the watches, the wallet store,
the alert policy, every renderer -- is shared with the Telegram bot and is not
duplicated here. What lives in this package is only the three things that
actually differ:

  fmt.py    Telegram's HTML flavour turned into Discord markdown and embeds.
  api.py    A Telegram Bot API-shaped facade over discord.py, so the existing
            router and the audit code can keep calling sendMessage/editMessageText
            without knowing which platform answered.
  bot.py    The gateway client: slash commands, the "." prefix, buttons.

The facade is the whole trick. commands.py and audit/command.py speak one
dialect of chat -- send a message, edit that message, attach a keyboard, answer
a button -- and that dialect maps onto Discord cleanly. Porting the transport
rather than the features means a change to a card or a scan lands on both bots
at once, which is the only way two front ends stay the same bot.
"""
