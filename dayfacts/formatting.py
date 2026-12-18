"""A tiny Markdown subset used in post files, converted per channel.

Supported: **bold**, _italic_, [text](https://link), line breaks, blank-line paragraphs.
"""
from __future__ import annotations

import html
import re

_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S)
_ITALIC = re.compile(r"(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])", re.S)
_TAG = re.compile(r"<[^>]+>")


def _inline(text: str, bold: str, italic: str, link, escape) -> str:
    links: list[tuple[str, str]] = []

    def keep_link(m: re.Match) -> str:
        links.append((m.group(1), m.group(2)))
        return f"\x00{len(links) - 1}\x00"

    text = _LINK.sub(keep_link, text)
    text = escape(text)
    text = _BOLD.sub(lambda m: bold.format(m.group(1)), text)
    text = _ITALIC.sub(lambda m: italic.format(m.group(1)), text)

    def restore(m: re.Match) -> str:
        label, url = links[int(m.group(1))]
        inner = escape(label)
        inner = _BOLD.sub(lambda b: bold.format(b.group(1)), inner)
        inner = _ITALIC.sub(lambda i: italic.format(i.group(1)), inner)
        return link(inner, url)

    return re.sub(r"\x00(\d+)\x00", restore, text)


def to_telegram_html(md: str) -> str:
    return _inline(
        md.strip(),
        bold="<b>{}</b>",
        italic="<i>{}</i>",
        link=lambda label, url: f'<a href="{html.escape(url, quote=True)}">{label}</a>',
        escape=lambda s: html.escape(s, quote=False),
    )


def _plain_link(label: str, url: str) -> str:
    plain_label = re.sub(r"[*_]", "", label)
    return url if plain_label.strip() == url else f"{plain_label}: {url}"


def to_plain(md: str) -> str:
    """For Viber: no markup at all."""
    return _inline(md.strip(), bold="{}", italic="{}", link=_plain_link, escape=lambda s: s)


def to_whatsapp(md: str) -> str:
    """WhatsApp formatting: *bold*, _italic_."""
    return _inline(md.strip(), bold="*{}*", italic="_{}_", link=_plain_link, escape=lambda s: s)


def to_html(md: str) -> str:
    """For the website: paragraphs and <br>."""
    out = []
    for para in re.split(r"\n\s*\n", md.strip()):
        lines = [
            _inline(
                line,
                bold="<strong>{}</strong>",
                italic="<em>{}</em>",
                link=lambda label, url: f'<a href="{html.escape(url, quote=True)}">{label}</a>',
                escape=lambda s: html.escape(s, quote=False),
            )
            for line in para.splitlines()
        ]
        out.append("<p>" + "<br>\n".join(lines) + "</p>")
    return "\n".join(out)


def visible_text(telegram_html: str) -> str:
    return html.unescape(_TAG.sub("", telegram_html))


def utf16_len(text: str) -> int:
    """Telegram counts message length in UTF-16 code units (an emoji = 2)."""
    return len(text.encode("utf-16-le")) // 2


def shorten_markdown(md: str, limit: int, tail: str = "") -> str:
    """Keep whole paragraphs (then whole lines) while the plain text fits `limit`, then add `tail`."""
    budget = limit - utf16_len(to_plain(tail)) - 2
    paragraphs = re.split(r"\n\s*\n", md.strip())
    kept: list[str] = []
    for para in paragraphs:
        candidate = "\n\n".join(kept + [para])
        if utf16_len(to_plain(candidate)) <= budget:
            kept.append(para)
            continue
        lines: list[str] = []
        for line in para.splitlines():
            trial = "\n\n".join(kept + ["\n".join(lines + [line])])
            if utf16_len(to_plain(trial)) <= budget:
                lines.append(line)
            else:
                break
        if lines:
            kept.append("\n".join(lines))
        break
    result = "\n\n".join(kept)
    if not result:  # a single huge first line: hard cut
        plain = to_plain(md)
        result = plain[: max(budget - 1, 0)].rstrip() + "…"
    return result + (("\n\n" + tail) if tail else "")
