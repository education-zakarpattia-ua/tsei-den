"""One scheduled run ("tick"). Safe to run as often as you like — every step is idempotent:

1. read the admin's commands and button presses in Telegram;
2. prepare missing drafts for the next N days (today/tomorrow immediately, the rest after plan_time);
3. publish today's post when publish_time has come (and the post may be published);
4. download Wikipedia data for a few more calendar days (the site fills up by itself);
5. rebuild the website when something changed or a new day has started.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .bot import AdminBot
from .config import Config
from .dates import all_day_keys, day_key, human_day, now_in
from .images import card_name, render_card
from .photos import cached_photo
from .pipeline import Pipeline
from .posts import Post, PostStore
from .publish import Clients, configured, deliver, delivery_report, enabled_channels
from .site import SiteBuilder

log = logging.getLogger(__name__)


def parse_hhmm(value: str, default: str = "08:00") -> tuple[int, int]:
    try:
        hh, mm = str(value or default).strip().split(":")
        return int(hh), int(mm)
    except ValueError:
        hh, mm = default.split(":")
        return int(hh), int(mm)


@dataclass
class TickResult:
    created: list[date] = field(default_factory=list)
    published: list[date] = field(default_factory=list)
    changed: set[date] = field(default_factory=set)
    fetched: list[str] = field(default_factory=list)
    site_built: bool = False
    notes: list[str] = field(default_factory=list)


class Runner:
    def __init__(self, cfg: Config, now: datetime | None = None, clients: Clients | None = None,
                 pipeline: Pipeline | None = None, store: PostStore | None = None):
        self.cfg = cfg
        self.now = now or now_in(cfg.timezone)
        self.today = self.now.date()
        self.clients = clients if clients is not None else Clients.from_env(cfg)
        self.pipeline = pipeline or Pipeline(cfg)
        self.store = store or PostStore(cfg.posts_dir)
        self.state = self._load_state()
        self.bot: AdminBot | None = None
        if self.clients.telegram and cfg.admin_ids():
            self.bot = AdminBot(cfg, self.store, self.pipeline, self.clients.telegram, self.now, self.state)

    # ── state ───────────────────────────────────────────────────────────
    def _load_state(self) -> dict:
        try:
            return json.loads(self.cfg.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self) -> None:
        self.cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state["last_run"] = self.now.isoformat(timespec="seconds")
        self.cfg.state_file.write_text(json.dumps(self.state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    def _time_reached(self, hhmm: str) -> bool:
        hh, mm = parse_hhmm(hhmm)
        return (self.now.hour, self.now.minute) >= (hh, mm)

    def _tell_admins(self, text: str, silent: bool = True) -> None:
        if self.bot:
            for admin in self.bot.admins:
                self.bot.say(admin, text, silent=silent)

    # ── steps ───────────────────────────────────────────────────────────
    def plan(self, days: int | None = None, force: bool = False) -> list[Post]:
        days = int(self.cfg.get("schedule.plan_days_ahead", 7)) if days is None else days
        after_plan_time = self._time_reached(str(self.cfg.get("schedule.plan_time", "12:00")))
        created: list[Post] = []
        for i in range(days + 1):
            d = self.today + timedelta(days=i)
            if self.store.exists(d):
                continue
            if i > 1 and not after_plan_time and not force:
                continue  # far days: prepare at plan_time so previews don't arrive at night
            post = self.pipeline.make_post(d, self.now)
            self.store.save(post)
            created.append(post)
            log.info("draft %s (%s)", d, post.generator)
        return created

    def card_for(self, post: Post, directory: Path) -> Path:
        from urllib.parse import urlparse

        u = urlparse(self.cfg.site_url)
        photo = (post.meta.get("photo") or {}).get("thumb")
        return render_card(post.date, post.teaser, self.cfg.fonts_dir, directory / card_name(post.date),
                           brand=str(self.cfg.get("site.name")), domain=(u.netloc + u.path).rstrip("/"),
                           photo=cached_photo(photo, self.cfg.root / "data" / "photos") if photo else None)

    def publish_due(self, force: bool = False) -> Post | None:
        post = self.store.get(self.today)
        forced = force or self.state.get("force_publish") == self.today.isoformat()
        # Today's post went to the website only (no channels yet) and the channels have just been
        # set up: send it to them now instead of waiting for tomorrow.
        reopen = bool(post and post.status == "published" and post.meta.get("site_only")
                      and any(configured(c, self.cfg, self.clients) for c in enabled_channels(self.cfg)))
        if post and forced and post.status != "published":
            post.meta.pop("failed", None)  # /publish: give the failed channels a fresh start
            for state in post.delivery.values():
                if not state.get("ok"):
                    state["attempts"] = 0
        if not post or (post.status in ("published", "skipped") and not reopen) or post.meta.get("failed"):
            self.state.pop("force_publish", None)
            return None
        if not forced and not reopen:
            if not self._time_reached(str(self.cfg.get("schedule.publish_time", "08:00"))):
                return None
            if not post.publishable(self.cfg.approval_mode):
                if self.state.get("reminded_unapproved") != self.today.isoformat():
                    self.state["reminded_unapproved"] = self.today.isoformat()
                    self._tell_admins(
                        f"⏳ Пост на сьогодні ({human_day(self.today)}) ще не затверджено, тому не публікую. "
                        "Натисніть ✅ під прев'ю або надішліть /approve сьогодні — і він вийде протягом пів години.",
                        silent=False,
                    )
                return None
        with tempfile.TemporaryDirectory() as tmp:
            image = self.card_for(post, Path(tmp))
            image_url = f"{self.cfg.site_url}/img/{card_name(post.date)}"
            changed = deliver(post, self.cfg, self.clients, self.now, image, image_url)
        self.state.pop("force_publish", None)
        if changed:
            self.store.save(post)
            report, failed = delivery_report(post, self.cfg)
            if (post.status == "published" and not post.meta.get("site_only")) or failed:
                head = "📣 <b>Опубліковано</b>" if post.status == "published" else "⚠️ <b>Проблема з публікацією</b>"
                self._tell_admins(f"{head} — {human_day(post.date)}\n{report}", silent=not failed)
                if self.bot:
                    self.bot.refresh_preview(post)
        return post

    def backfill(self, budget: int | None = None, max_seconds: float = 180) -> list[str]:
        """Download a few more calendar days (upcoming first). Wikipedia rate-limits busy
        clients, so the run takes only a handful of days and stops after max_seconds."""
        budget = int(self.cfg.get("wikipedia.backfill_per_run", 3)) if budget is None else budget
        if budget <= 0:
            return []
        keys = all_day_keys()
        start = keys.index(day_key(self.today))
        ordered = keys[start:] + keys[:start]  # upcoming days first
        fetched: list[str] = []
        started = time.monotonic()
        for key in ordered:
            if len(fetched) >= budget or time.monotonic() - started > max_seconds:
                break
            if self.pipeline.wiki.cache_path(key).exists():
                continue
            try:
                self.pipeline.wiki.fetch(key, self.now)
                fetched.append(key)
            except Exception as exc:  # network trouble: try again next run
                log.warning("backfill %s failed: %s", key, exc)
                break
        return fetched

    def build_site(self, out: Path) -> None:
        SiteBuilder(self.cfg, self.store, wiki=self.pipeline.wiki, calendar=self.pipeline.calendar).build(out, self.now)
        self.state["site_day"] = self.today.isoformat()
        self.state["site_built"] = self.now.isoformat(timespec="seconds")

    def site_stale(self) -> bool:
        if self.state.get("site_day") != self.today.isoformat():
            return True
        try:
            built = datetime.fromisoformat(self.state.get("site_built", ""))
            return self.now - built > timedelta(hours=12)
        except ValueError:
            return True

    def awaiting_preview(self) -> list[Post]:
        """Upcoming posts some admin has not seen yet: new drafts, or ones prepared before the bot was set up."""
        if not self.bot or not self.bot.admins:
            return []
        horizon = self.today + timedelta(days=int(self.cfg.get("schedule.plan_days_ahead", 7)) + 1)
        admins = {str(a) for a in self.bot.admins}
        return [
            p for p in self.store.between(self.today, horizon)
            if p.status in ("draft", "approved") and not admins <= set((p.meta.get("preview") or {}).keys())
        ]

    # ── the whole run ───────────────────────────────────────────────────
    def tick(self, site_out: Path | None = None, force_site: bool = False) -> TickResult:
        result = TickResult()
        if self.bot:
            self.bot.process_updates()
            result.changed |= self.bot.changed
        created = self.plan()
        result.created = [p.date for p in created]
        if self.bot:
            self.bot.notify_new_drafts(self.awaiting_preview())
        post = self.publish_due()
        if post and post.status == "published":
            result.published.append(post.date)
        result.fetched = self.backfill()
        something = bool(result.changed or result.created or result.published or result.fetched)
        if site_out and (force_site or something or self.site_stale()):
            self.build_site(site_out)
            result.site_built = True
        self.save_state()
        return result


def write_github_output(**values: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for key, value in values.items():
            fh.write(f"{key}={value}\n")
