"""Turning a day's selection into a post: the structure, the template writer, Markdown rendering."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .calendar import Observance
from .dates import MONTHS_GEN, human_day, is_round, weekday_name, years_ago, years_word
from .models import Fact
from .photos import photo_of
from .select import Scored, Selection


@dataclass
class Item:
    text: str
    year: int | None = None
    fact_id: str = ""
    url: str = ""
    years_ago: int | None = None
    ukraine: bool = False  # connected with Ukraine: goes to the «В Україні» block / gets a 🇺🇦 mark


@dataclass
class Draft:
    on: date
    title: str
    lead: str  # «факт дня»: one or two sentences shown first
    lead_year: int | None
    holidays: list[str]  # already with emoji
    events: list[Item]
    births: list[Item]
    deaths: list[Item] = field(default_factory=list)
    teaser: str = ""  # ≤ 150 chars, for the image card and link previews
    hashtags: list[str] = field(default_factory=list)
    generator: str = "template"
    fact_ids: list[str] = field(default_factory=list)
    photo: dict | None = None  # photo of the «fact of the day»: thumb, credit, article, url


def holiday_line(h: Observance | Fact) -> str:
    if isinstance(h, Observance):
        return f"{h.emoji} {h.title}"
    emoji = "🇺🇦" if h.group == "ukraine" else "🌍" if h.group == "international" else "🗓"
    return f"{emoji} {h.text}"


def date_hashtag(d: date) -> str:
    return f"{d.day}{MONTHS_GEN[d.month - 1]}"


def first_sentence(text: str, limit: int = 230) -> str:
    text = text.strip()
    m = re.match(r"(.{40,}?[.!?])\s+[А-ЯІЇЄҐA-Z0-9«]", text)
    if m and len(m.group(1)) <= limit:
        text = m.group(1)
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:—– ")
        text = cut + "…"
    return text


def capitalize(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _item(s: Scored) -> Item:
    page = s.fact.main_page
    return Item(
        text=capitalize(first_sentence(s.fact.text)),
        year=s.fact.year,
        fact_id=s.fact.id,
        url=page.url if page else "",
        years_ago=s.years_ago,
        ukraine="ukraine" in s.tags,
    )


def compose_template(sel: Selection, hashtags: list[str]) -> Draft:
    featured = sel.featured
    events = [_item(s) for s in sel.events if s is not featured]
    births = [_item(s) for s in sel.births if s is not featured]
    deaths = [_item(s) for s in sel.deaths]
    lead = ""
    lead_year = None
    if featured:
        lead = capitalize(first_sentence(featured.fact.text, 260))
        lead_year = featured.fact.year
        if featured.fact.kind == "birth" and not lead.lower().startswith(("народ", "день народж")):
            lead = f"День народження: {lead}"
    holidays = [holiday_line(h) for h in sel.holidays]
    title = f"{human_day(sel.on)} — цей день в історії"
    teaser = ""
    if featured:
        teaser = f"{featured.fact.year} — {first_sentence(featured.fact.text, 120)}" if featured.fact.year else first_sentence(featured.fact.text, 140)
    elif holidays:
        teaser = holidays[0]
    ids = [s.fact.id for s in (sel.events + sel.births + sel.deaths)]
    return Draft(
        on=sel.on,
        title=title,
        lead=lead,
        lead_year=lead_year,
        holidays=holidays,
        events=events,
        births=births,
        deaths=deaths,
        teaser=teaser,
        hashtags=list(dict.fromkeys(hashtags + [date_hashtag(sel.on)])),
        generator="template",
        fact_ids=ids,
        photo=photo_of(featured.fact) if featured else None,
    )


def _item_line(it: Item, kind: str = "event", flag: bool = False) -> str:
    year = f"**{it.year}** — " if it.year is not None else ""
    if flag and it.ukraine:
        year = "🇺🇦 " + year
    note = ""
    if it.years_ago and is_round(it.years_ago):
        n = it.years_ago
        note = f" _({n} {years_word(n)} від дня народження)_" if kind == "birth" else f" _({years_ago(n)})_"
    text = it.text.rstrip().rstrip(".")
    return f"• {year}{text}{note}"


def render_markdown(d: Draft, site_url: str) -> str:
    """The post body as stored in content/posts/<date>.md (editable by hand)."""
    parts = [f"📅 **{human_day(d.on)}** · {weekday_name(d.on)}"]
    if d.lead:
        year = f"**{d.lead_year}** — " if d.lead_year is not None else ""
        lead = d.lead.rstrip()
        if not lead.endswith((".", "!", "?", "…")):
            lead += "."
        parts.append(f"💡 {year}{lead}")
    if d.holidays:
        parts.append("🎉 **Свята дня**\n" + "\n".join(d.holidays))
    world = [i for i in d.events if not i.ukraine]
    ukraine = [i for i in d.events if i.ukraine]
    if world:
        parts.append("🌍 **У світі**\n" + "\n".join(_item_line(i) for i in world))
    if ukraine:
        parts.append("🇺🇦 **В Україні**\n" + "\n".join(_item_line(i) for i in ukraine))
    if d.births:
        births = [i for i in d.births if not i.ukraine] + [i for i in d.births if i.ukraine]
        parts.append("🎂 **Народилися**\n" + "\n".join(_item_line(i, "birth", flag=True) for i in births))
    if d.deaths:
        parts.append("🕯 **Пам'ятаємо**\n" + "\n".join(_item_line(i, "death") for i in d.deaths))
    link = f"{site_url}/{d.on.month:02d}-{d.on.day:02d}/"
    footer = f"👉 [Більше про {human_day(d.on)}]({link})"
    if d.photo:
        footer = f"📷 [Фото: Вікісховище]({d.photo['credit']})\n" + footer
    if d.hashtags:
        footer += "\n" + " ".join(f"#{h}" for h in d.hashtags)
    parts.append(footer)
    return "\n\n".join(parts) + "\n"
