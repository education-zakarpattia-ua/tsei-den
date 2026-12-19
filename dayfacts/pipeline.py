"""From a date to a ready draft: facts → selection → text (Claude or template) → post file."""
from __future__ import annotations

import logging
from datetime import date, datetime

from .ai import compose_ai
from .calendar import Observance, load_calendar, observances_on
from .compose import Draft, compose_template, render_markdown
from .config import Config
from .dates import day_key
from .models import Fact
from .posts import Post
from .select import ContentFilter, Scorer, Selection, select
from .sources.wikipedia import WikipediaSource

log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, cfg: Config, wiki: WikipediaSource | None = None, calendar: list[Observance] | None = None, ai_client=None):
        self.cfg = cfg
        self.wiki = wiki or WikipediaSource(
            cfg.wiki_dir,
            lang=str(cfg.get("wikipedia.language", "uk")),
            refresh_days=int(cfg.get("wikipedia.refresh_days", 90)),
        )
        self.calendar = calendar if calendar is not None else load_calendar(cfg.calendar_file)
        self.scorer = Scorer(cfg.get("content.prefer_words", []), cfg.get("content.avoid_words", []))
        self.ai_client = ai_client
        self.filter = ContentFilter.from_config(cfg)

    def facts_for(self, d: date, now: datetime, fetch: bool = True) -> list[Fact]:
        key = day_key(d)
        facts = self.wiki.ensure(key, now) if fetch else self.wiki.facts(key)
        return self.filter.apply(facts)

    def selection(self, d: date, now: datetime, exclude_ids: set[str] | None = None, fetch: bool = True) -> Selection:
        c = self.cfg
        return select(
            d,
            self.facts_for(d, now, fetch=fetch),
            observances_on(self.calendar, d),
            self.scorer,
            holidays_max=int(c.get("content.holidays_max", 4)),
            events_world=int(c.get("content.events_world", 2)),
            events_ukraine=int(c.get("content.events_ukraine", 2)),
            births_world=int(c.get("content.births_world", 1)),
            births_ukraine=int(c.get("content.births_ukraine", 1)),
            include_deaths=bool(c.get("content.include_deaths", False)),
            exclude_ids=exclude_ids,
        )

    def draft(self, d: date, now: datetime, avoid_ids: set[str] | None = None) -> Draft:
        hashtags = [str(h).lstrip("#") for h in self.cfg.get("content.hashtags", []) or []]
        # For a new variant, drop the facts used before (template) / ask the AI to avoid them.
        sel = self.selection(d, now, exclude_ids=avoid_ids)
        draft = compose_ai(sel, self.cfg, hashtags, avoid_ids=avoid_ids, client=self.ai_client)
        if draft is None:
            draft = compose_template(sel, hashtags)
        return draft

    def make_post(self, d: date, now: datetime, avoid_ids: set[str] | None = None, previous: Post | None = None) -> Post:
        draft = self.draft(d, now, avoid_ids=avoid_ids)
        meta = dict(previous.meta) if previous else {}
        for stale in ("failed", "delivery", "published_at", "site_only"):
            meta.pop(stale, None)
        meta.update({
            "title": draft.title,
            "teaser": draft.teaser,
            "generator": draft.generator,
            "facts": draft.fact_ids,
            "photo": draft.photo,
            "created": meta.get("created") or now.isoformat(timespec="seconds"),
            "updated": now.isoformat(timespec="seconds"),
        })
        if previous:
            meta["variant"] = int(previous.meta.get("variant", 1)) + 1
        return Post(date=d, status="draft", body=render_markdown(draft, self.cfg.site_url), meta=meta)
