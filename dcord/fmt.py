"""Telegram HTML -> Discord, and the embeds it goes into.

Every card in this codebase is written once, in Telegram's small HTML subset:
<b>, <i>, <code>, <a>, <blockquote>. Rewriting forty of them in Discord markdown
would fork the renderers, and forked renderers drift -- so the cards stay as
they are and this file translates at the door.

Two jobs beyond the tags:

  Escaping. Telegram treats * _ ~ ` as ordinary characters and Discord does
  not. A token called *FREE* or a name with an underscore would silently turn
  into italics halfway through a sentence, so plain text is escaped and code
  spans are left alone -- an address that has been markdown-escaped is an
  address that no longer pastes into a wallet.

  Shape. Discord gives an embed a title, a coloured spine and small grey
  subtext, and a card that uses them reads far better than one long paragraph.
  The first line of a card is already its heading and the caveats are already
  whole italic lines, so both are lifted into the places Discord draws properly.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

import discord

# Discord's own limits. Exceeding any of them is a 400 from the API rather than
# a truncation, so everything here is built to stay inside them.
EMBED_DESC = 4096
EMBED_TITLE = 256
EMBED_TOTAL = 5800        # real cap is 6000; the margin covers title + footer
MAX_EMBEDS = 10
BUTTON_LABEL = 80
CUSTOM_ID = 100

BRAND = "Phooka Wallets"

# The spine colour, chosen by what the card is. A buy and a sell are the two
# things read fastest and at the smallest glance, so they get the two colours
# nobody has to think about.
GREEN = 0x2ECC71
RED = 0xE74C3C
ORANGE = 0xE67E22
BLUE = 0x5865F2
GREY = 0x95A5A6
YELLOW = 0xF1C40F
PURPLE = 0x9B59B6

_ESCAPE = re.compile(r"([*_~`|\\])")

_OPEN = {"b": "**", "strong": "**", "i": "*", "em": "*", "u": "__",
         "s": "~~", "strike": "~~", "del": "~~", "code": "`", "pre": "```\n"}
_CLOSE = {"b": "**", "strong": "**", "i": "*", "em": "*", "u": "__",
          "s": "~~", "strike": "~~", "del": "~~", "code": "`", "pre": "\n```",
          "blockquote": "\x00ENDQUOTE\x00"}


def _esc(text: str) -> str:
    """Escape the characters Discord reads as formatting."""
    return _ESCAPE.sub(r"\\\1", text)


class _Converter(HTMLParser):
    """Telegram's tag subset, one pass, no dependencies.

    A parser rather than a chain of regex replacements because the two things
    that must not be confused -- ordinary text and code spans -- are only
    distinguishable from inside the tag stack.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self._href: str | None = None
        self._link_text: list[str] = []

    def _emit(self, s: str) -> None:
        (self._link_text if self._href is not None else self.out).append(s)

    @property
    def _in_code(self) -> bool:
        return "code" in self.stack or "pre" in self.stack

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "br":
            self._emit("\n")
            return
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._link_text = []
            return
        self.stack.append(tag)
        self._emit(_OPEN.get(tag, ""))
        if tag == "blockquote":
            self._emit("\x00QUOTE\x00")     # marked now, drawn per line later

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "a":
            label = "".join(self._link_text).strip()
            href, self._href = self._href, None
            self._link_text = []
            # A link with no text is a link nobody can click; falling back to
            # the bare URL keeps the destination reachable.
            if href and label:
                self.out.append(f"[{label}]({href})")
            else:
                self.out.append(href or label)
            return
        if tag == "br":
            return
        if tag in self.stack:
            # Close back to it, so one unbalanced tag cannot swallow the rest.
            while self.stack:
                top = self.stack.pop()
                self._emit(_CLOSE.get(top, ""))
                if top == tag:
                    break

    def handle_data(self, data):
        self._emit(data if self._in_code else _esc(data))


def _draw_quotes(text: str) -> str:
    """Turn the blockquote markers into Discord's per-line quote prefix."""
    out, quoting = [], False
    for line in text.split("\n"):
        if "\x00QUOTE\x00" in line:
            quoting = True
            line = line.replace("\x00QUOTE\x00", "")
        ended = "\x00ENDQUOTE\x00" in line
        if ended:
            line = line.replace("\x00ENDQUOTE\x00", "")
        out.append(("> " + line) if quoting and line.strip() else line)
        if ended:
            quoting = False
    return "\n".join(out)


_WHOLE_ITALIC = re.compile(r"^\*([^*].*?)\*$")
_WHOLE_BOLD = re.compile(r"^\*\*(.+?)\*\*$")


def _line_shapes(text: str) -> str:
    """Lift whole-line italics into Discord's subtext.

    Every caveat in this codebase is written as one italic line of its own --
    "bought before tracking", "watched only", the testing notice. Discord has a
    thing for exactly that: -# renders small and grey, which is where a caveat
    belongs. Inline italics inside a sentence are left as italics.
    """
    out = []
    for line in text.split("\n"):
        s = line.strip()
        m = _WHOLE_ITALIC.match(s)
        out.append("-# " + m.group(1) if m and "*" not in m.group(1) else line)
    return "\n".join(out)


def to_markdown(html_text: str) -> str:
    p = _Converter()
    p.feed(html_text or "")
    p.close()
    text = _line_shapes(_draw_quotes("".join(p.out)))
    # Collapse the runs of blank lines the lifting can leave behind, but keep
    # single blank lines: they are the only paragraph separator these cards have.
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def strip_md(text: str) -> str:
    """Plain text, for the places Discord renders no markdown at all."""
    text = re.sub(r"^-# ", "", text)
    text = re.sub(r"\*\*|__|~~|`", "", text)
    text = re.sub(r"\[(.+?)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\\([*_~`|\\])", r"\1", text)
    return text.replace("*", "").strip()


def colour_for(text: str) -> int:
    """Read the card's own leading emoji rather than being told separately.

    Every renderer already opens with one and it is the same vocabulary in all
    of them, so the colour and the icon cannot disagree.
    """
    head = text.lstrip()[:8]
    for prefixes, colour in (
        (("\U0001f7e2", "✅", "\U0001f7e9"), GREEN),     # green, tick
        (("\U0001f534", "❌", "\U0001f7e5"), RED),       # red, cross
        (("\U0001f525",), ORANGE),                           # fire: conviction
        (("⚠", "\U0001f512", "⏳"), YELLOW),        # warn, lock, wait
        (("\U0001f440", "⏱", "\U0001f4cb"), PURPLE),    # eyes, stopwatch
        (("\U0001f4e1", "\U0001f50d"), BLUE),                # dish, glass
    ):
        if head.startswith(prefixes):
            return colour
    return BLUE


def _split(text: str, limit: int) -> list[str]:
    """Break on the largest boundary that fits: paragraph, then line, then word.

    Cards are written for Telegram's 4096 and Discord's description limit is the
    same number, so this almost never fires -- but "almost never" is exactly the
    unusually crowded token that would otherwise come back a 400.
    """
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cur = ""

    def flush():
        nonlocal cur
        if cur:
            chunks.append(cur)
            cur = ""

    for para in text.split("\n\n"):
        if len(((cur + "\n\n") if cur else "") + para) <= limit:
            cur = (cur + "\n\n" + para) if cur else para
            continue
        flush()
        if len(para) <= limit:
            cur = para
            continue
        for line in para.split("\n"):
            if len(((cur + "\n") if cur else "") + line) <= limit:
                cur = (cur + "\n" + line) if cur else line
                continue
            flush()
            while len(line) > limit:
                cut = line.rfind(" ", 0, limit)
                cut = cut if cut > limit // 2 else limit
                chunks.append(line[:cut])
                line = line[cut:].lstrip()
            cur = line
    flush()
    return chunks


def _is_heading(head: str, rest: str) -> bool:
    if not rest or len(strip_md(head)) > 120:
        return False
    return (head.startswith(("**", "#"))
            or _WHOLE_BOLD.match(head.strip()) is not None
            or bool(re.match(r"^[^\w\s\\]", head)))     # opens with an emoji


def to_embeds(html_text: str, *, colour: int | None = None,
              footer: str | None = BRAND) -> list[discord.Embed]:
    """One card in, the embeds that draw it out.

    The first line becomes the title when it looks like a heading, because that
    is what it is: every card here opens with one. Cards that open with a
    sentence keep it in the body rather than stretching it across the title bar.
    """
    md = to_markdown(html_text) or "​"
    if colour is None:
        colour = colour_for(strip_md(md))

    title, body = None, md
    head, _, rest = md.partition("\n")
    if _is_heading(head, rest):
        title = strip_md(head)[:EMBED_TITLE]
        body = rest.lstrip("\n")

    embeds: list[discord.Embed] = []
    budget = EMBED_TOTAL - len(title or "") - len(footer or "")
    used = 0
    for i, part in enumerate(_split(body, EMBED_DESC)[:MAX_EMBEDS]):
        if used + len(part) > budget:
            part = part[:max(0, budget - used)].rstrip()
            if not part:
                break
        used += len(part)
        e = discord.Embed(description=part or "​", colour=colour)
        if i == 0 and title:
            e.title = title
        embeds.append(e)
        if used >= budget:
            break
    if not embeds:      # a title and nothing else still has to send
        e = discord.Embed(description="​", colour=colour)
        e.title = title
        embeds.append(e)
    if footer:
        embeds[-1].set_footer(text=footer)
    return embeds


# --- keyboards ---------------------------------------------------------------

_STYLES = {
    "primary": discord.ButtonStyle.primary,
    "secondary": discord.ButtonStyle.secondary,
    "success": discord.ButtonStyle.success,
    "danger": discord.ButtonStyle.danger,
}


def to_view(markup: dict | None) -> discord.ui.View | None:
    """A Telegram inline keyboard as Discord components.

    No callbacks are attached to the buttons. Every component interaction is
    handled in one place by the gateway client instead, so a button still works
    after a redeploy -- a view that exists only in the memory of the process
    that sent it dies with that process, and these messages are meant to outlive
    several.
    """
    if not markup:
        return None
    view = discord.ui.View(timeout=None)
    placed = 0
    for r, row in enumerate((markup.get("inline_keyboard") or [])[:5]):
        for btn in row[:5]:
            if placed >= 25:
                break
            label = (btn.get("text") or "…")[:BUTTON_LABEL]
            if url := btn.get("url"):
                view.add_item(discord.ui.Button(label=label, url=url, row=r))
            else:
                cid = (btn.get("callback_data") or "noop")[:CUSTOM_ID]
                view.add_item(discord.ui.Button(
                    label=label, custom_id=cid, row=r,
                    style=_STYLES.get(btn.get("style", ""),
                                      discord.ButtonStyle.secondary)))
            placed += 1
    return view if placed else None
