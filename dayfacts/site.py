"""Static website: home (today), a page for every calendar day, calendar, RSS, sitemap."""
from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .calendar import Observance, load_calendar, observances_on
from .config import Config
from .dates import MONTHS_GEN, MONTHS_NOM, all_day_keys, day_key, human_day, human_key, is_round, key_parts, weekday_name, years_ago, years_word
from .formatting import to_html, to_plain
from .images import card_name, render_card, render_default_og
from .photos import cached_photo, file_page, sized, usable
from .models import Fact
from .posts import Post, PostStore
from .select import ContentFilter, Scorer, fame, merge_holidays
from .sources.wikipedia import WikipediaSource


@dataclass
class DayView:
    key: str
    d: date  # the date of this calendar day in the current year (or next leap year for 02-29)
    title: str
    observances: list[Observance]
    wiki_holidays_ua: list[Fact]
    wiki_holidays_world: list[Fact]
    wiki_holidays_other: list[Fact]
    events: dict  # {"top": [...], "ukraine": [...], "other": [...]}
    births: dict
    deaths: list[dict]
    photos: list[dict]
    post: Post | None
    post_html: str
    description: str
    og_image: str
    prev_key: str
    next_key: str


def _strip_footer(md: str) -> str:
    """For the website: drop the date line (the page has its own heading), the link back and hashtags."""
    lines = [
        l for l in md.strip().splitlines()
        if not l.startswith(("👉", "📅")) and not re.fullmatch(r"(#\S+\s*)+", l.strip())
    ]
    md = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", md)


TOP_N = 10


def group_rows(facts: list[Fact], scorer: Scorer, year: int, on: date) -> dict:
    """Most famous in the world → about Ukraine → everything else (chronological)."""
    by_fame = sorted(facts, key=fame, reverse=True)
    top = [f for f in by_fame if fame(f) > 0][:TOP_N]
    used = {id(f) for f in top}
    ukraine = [s.fact for s in sorted((scorer.score(f, on) for f in facts if id(f) not in used), key=lambda s: s.score, reverse=True)
               if "ukraine" in s.tags][:TOP_N]
    used |= {id(f) for f in ukraine}
    other = sorted((f for f in facts if id(f) not in used), key=lambda f: (f.year if f.year is not None else 9999))
    return {
        "top": [_fact_row(f, year) for f in top],
        "ukraine": [_fact_row(f, year) for f in ukraine],
        "other": [_fact_row(f, year) for f in other],
    }


def _fact_row(f: Fact, year: int) -> dict:
    ago = year - f.year if f.year is not None and f.year <= year else None
    page = f.main_page
    return {
        "year": f.year,
        "year_label": (f"{-f.year} до н. е." if f.year is not None and f.year < 0 else str(f.year) if f.year is not None else ""),
        "text": f.text,
        "url": page.url if page else "",
        "thumb": sized(page.thumb, 500) if usable(page) else "",
        "thumb2x": sized(page.thumb, 960) if usable(page) else "",
        "credit": (file_page(page.image) if page.image else page.url) if usable(page) else "",
        "kind": f.kind,
        "round": bool(ago and is_round(ago)),
        "ago": ago,
        "ago_label": (f"{ago} {years_word(ago)} від дня народження" if f.kind == "birth" else years_ago(ago)) if ago else "",
    }


class SiteBuilder:
    def __init__(self, cfg: Config, store: PostStore, wiki: WikipediaSource | None = None, calendar: list[Observance] | None = None):
        self.cfg = cfg
        self.store = store
        self.wiki = wiki or WikipediaSource(cfg.wiki_dir, lang=str(cfg.get("wikipedia.language", "uk")))
        self.calendar = calendar if calendar is not None else load_calendar(cfg.calendar_file)
        self.scorer = Scorer(cfg.get("content.prefer_words", []), cfg.get("content.avoid_words", []))
        self.filter = ContentFilter.from_config(cfg)
        self.env = Environment(
            loader=FileSystemLoader(str(cfg.templates_dir)),
            autoescape=select_autoescape(["html", "xml"]),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self.env.filters["human_day"] = human_day
        self.env.filters["weekday"] = weekday_name
        self.env.globals.update(
            site=cfg.get("site"),
            site_url=cfg.site_url,
            links=cfg.get("links"),
            months_nom=MONTHS_NOM,
            months_gen=MONTHS_GEN,
            css=(cfg.static_dir / "style.css").read_text(encoding="utf-8") if (cfg.static_dir / "style.css").exists() else "",
            years_word=years_word,
        )

    # ── data ──────────────────────────────────────────────────────────────
    def _date_for_key(self, key: str, today: date) -> date:
        month, day = key_parts(key)
        year = today.year
        while True:
            try:
                return date(year, month, day)
            except ValueError:  # 29.02 → the next leap year
                year += 1

    def day_view(self, key: str, today: date, published: dict[str, Post], card_dates: set[date]) -> DayView:
        d = self._date_for_key(key, today)
        facts = self.filter.apply(self.wiki.facts(key))
        obs = observances_on(self.calendar, d)
        wiki_h = [f for f in facts if f.kind == "holiday"]
        merged = merge_holidays(obs, wiki_h)
        extra = [h for h in merged if isinstance(h, Fact)]
        ua = [h for h in extra if h.group == "ukraine"]
        world = [h for h in extra if h.group != "ukraine"]
        other = [h for h in wiki_h if h.group.startswith("country:") or h.group in ("religious", "national", "professional")]
        rows = {k: [] for k in ("event", "birth", "death")}
        for f in sorted((f for f in facts if f.kind in rows), key=lambda f: (f.year if f.year is not None else 9999)):
            rows[f.kind].append(_fact_row(f, d.year))
        post = published.get(key)
        post_html = to_html(_strip_footer(post.body)) if post else ""
        # description for search engines
        bits = []
        if obs:
            bits.append(", ".join(o.title for o in obs[:2]))
        best = sorted((self.scorer.score(f, d) for f in facts if f.kind in ("event", "birth")), key=lambda s: s.score, reverse=True)[:2]
        bits += [f"{s.fact.year} — {s.fact.text}" for s in best if s.fact.year is not None]
        description = (human_key(key) + ": " + ". ".join(bits)) if bits else f"{human_key(key)}: свята, події та видатні люди цього дня."
        if len(description) > 200:
            description = description[:197].rsplit(" ", 1)[0] + "…"
        og = f"{self.cfg.site_url}/og.png"
        if post and post.date in card_dates:
            og = f"{self.cfg.site_url}/img/{card_name(post.date)}"
        events = group_rows([f for f in facts if f.kind == "event"], self.scorer, d.year, d)
        births = group_rows([f for f in facts if f.kind == "birth"], self.scorer, d.year, d)
        photos = []
        photo_world = next((r for r in events["top"] + births["top"] if r["thumb"]), None)
        photo_ua = next((r for r in events["ukraine"] + births["ukraine"] if r["thumb"]), None)
        if photo_world:
            photos.append({**photo_world, "label": "🌍 Найвідоміше у світі"})
        if photo_ua:
            photos.append({**photo_ua, "label": "🇺🇦 Найвизначніше для України"})
        keys = all_day_keys()
        i = keys.index(key)
        return DayView(
            key=key, d=d, title=human_key(key), observances=obs,
            wiki_holidays_ua=ua, wiki_holidays_world=world, wiki_holidays_other=other,
            events=events, births=births, photos=photos,
            deaths=rows["death"],
            post=post, post_html=post_html, description=description, og_image=og,
            prev_key=keys[i - 1], next_key=keys[(i + 1) % len(keys)],
        )

    # ── build ─────────────────────────────────────────────────────────────
    def build(self, out: Path, now: datetime) -> Path:
        today = now.date()
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        posts = self.store.all()
        published_posts = sorted((p for p in posts if p.status == "published" and p.date <= today), key=lambda p: p.date)
        published: dict[str, Post] = {}
        for p in published_posts:  # latest year wins
            published[day_key(p.date)] = p

        # cards: recent published posts + upcoming drafts (Viber/WhatsApp need a public URL)
        horizon_start = today - timedelta(days=40)
        horizon_end = today + timedelta(days=int(self.cfg.get("schedule.plan_days_ahead", 7)) + 2)
        card_dates: set[date] = set()
        domain = urlparse(self.cfg.site_url).netloc + urlparse(self.cfg.site_url).path
        for p in posts:
            if horizon_start <= p.date <= horizon_end and p.status != "skipped":
                thumb = (p.meta.get("photo") or {}).get("thumb")
                render_card(p.date, p.teaser, self.cfg.fonts_dir, out / "img" / card_name(p.date),
                            brand=str(self.cfg.get("site.name")), domain=domain.rstrip("/"),
                            photo=cached_photo(thumb, self.cfg.root / "data" / "photos") if thumb else None)
                card_dates.add(p.date)
        render_default_og(self.cfg.fonts_dir, out / "og.png", str(self.cfg.get("site.name")), str(self.cfg.get("site.tagline")), domain.rstrip("/"))

        keys_with_data = [k for k in all_day_keys() if self.wiki.cache_path(k).exists() or k in published]
        today_key = day_key(today)
        if today_key not in keys_with_data:
            keys_with_data.append(today_key)
        page = self.env.get_template("day.html")
        for key in keys_with_data:
            view = self.day_view(key, today, published, card_dates)
            html = page.render(day=view, canonical=f"{self.cfg.site_url}/{key}/", is_home=False, now=now)
            (out / key).mkdir(exist_ok=True)
            (out / key / "index.html").write_text(html, encoding="utf-8")

        # home = today
        view = self.day_view(today_key, today, published, card_dates)
        recent = list(reversed(published_posts))[:8]
        home = page.render(
            day=view, canonical=f"{self.cfg.site_url}/", is_home=True, now=now,
            recent=[{"post": p, "key": day_key(p.date), "teaser": p.teaser or to_plain(p.body)[:140]} for p in recent if p.date != today],
        )
        (out / "index.html").write_text(home, encoding="utf-8")

        # calendar
        months = []
        available = set(keys_with_data)
        for m in range(1, 13):
            days = [k for k in all_day_keys() if key_parts(k)[0] == m]
            months.append({"name": MONTHS_NOM[m - 1], "days": [{"key": k, "day": key_parts(k)[1], "has": k in available, "today": k == today_key} for k in days]})
        (out / "calendar").mkdir()
        (out / "calendar" / "index.html").write_text(
            self.env.get_template("calendar.html").render(months=months, canonical=f"{self.cfg.site_url}/calendar/", now=now),
            encoding="utf-8",
        )
        (out / "404.html").write_text(self.env.get_template("404.html").render(canonical=self.cfg.site_url + "/", now=now), encoding="utf-8")

        # RSS
        feed_items = [
            {
                "title": f"{human_day(p.date)}: {p.teaser}" if p.teaser else human_day(p.date),
                "link": f"{self.cfg.site_url}/{day_key(p.date)}/",
                "guid": f"{self.cfg.site_url}/{day_key(p.date)}/#{p.date.isoformat()}",
                "date": format_datetime(datetime.fromisoformat(str(p.meta.get("published_at"))) if p.meta.get("published_at") else datetime.combine(p.date, datetime.min.time(), now.tzinfo)),
                "html": to_html(_strip_footer(p.body)),
            }
            for p in list(reversed(published_posts))[:30]
        ]
        (out / "feed.xml").write_text(self.env.get_template("feed.xml").render(items=feed_items, now=format_datetime(now)), encoding="utf-8")

        # sitemap + robots
        urls = [f"{self.cfg.site_url}/", f"{self.cfg.site_url}/calendar/"] + [f"{self.cfg.site_url}/{k}/" for k in keys_with_data]
        (out / "sitemap.xml").write_text(self.env.get_template("sitemap.xml").render(urls=urls, lastmod=today.isoformat()), encoding="utf-8")
        (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {self.cfg.site_url}/sitemap.xml\n", encoding="utf-8")

        for name in ("favicon.svg", "favicon.ico", "apple-touch-icon.png", "icon-192.png", "icon-512.png",
                     "logo.svg", "logo-white.svg"):
            src = self.cfg.static_dir / name
            if src.exists():
                shutil.copy(src, out / name)
        manifest = {
            "name": str(self.cfg.get("site.name")),
            "short_name": str(self.cfg.get("site.name")),
            "description": str(self.cfg.get("site.description") or ""),
            "lang": "uk",
            "start_url": f"{self.cfg.site_url}/",
            "display": "standalone",
            "background_color": "#F6F5F1",
            "theme_color": "#0E2654",
            "icons": [
                {"src": f"{self.cfg.site_url}/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                {"src": f"{self.cfg.site_url}/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            ],
        }
        (out / "site.webmanifest").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.cfg.get("site.cname"):
            (out / "CNAME").write_text(str(self.cfg.get("site.cname")).strip() + "\n", encoding="utf-8")
        (out / ".nojekyll").write_text("", encoding="utf-8")
        (out / "build.json").write_text(json.dumps({"built": now.isoformat(timespec="seconds"), "today": today.isoformat()}), encoding="utf-8")
        return out
