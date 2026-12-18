"""Posts are Markdown files with a YAML header: content/posts/YYYY-MM-DD.md.

    status: draft     — prepared automatically (published in "auto" mode unless skipped)
            approved  — approved by the admin
            skipped   — will not be published
            published — done (set by the bot)

The body below the header is the post text in a tiny Markdown subset
(**bold**, _italic_, [link](https://...)). It can be edited by hand at any time
before publication — on GitHub, or by replying to the bot's preview in Telegram.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

STATUSES = ("draft", "approved", "skipped", "published")
STATUS_ICONS = {"draft": "📝", "approved": "✅", "skipped": "⏭", "published": "📣"}
STATUS_UA = {"draft": "чернетка", "approved": "затверджено", "skipped": "не публікувати", "published": "опубліковано"}

_HEADER_ORDER = ["date", "status", "title", "teaser", "generator", "facts", "created", "updated"]


@dataclass
class Post:
    date: date
    status: str = "draft"
    body: str = ""
    meta: dict = field(default_factory=dict)
    path: Path | None = None

    @property
    def title(self) -> str:
        return str(self.meta.get("title", ""))

    @property
    def teaser(self) -> str:
        return str(self.meta.get("teaser", ""))

    @property
    def generator(self) -> str:
        return str(self.meta.get("generator", ""))

    @property
    def fact_ids(self) -> list[str]:
        return [str(x) for x in self.meta.get("facts", []) or []]

    @property
    def delivery(self) -> dict:
        return self.meta.setdefault("delivery", {})

    def publishable(self, mode: str) -> bool:
        if self.status == "approved":
            return True
        return self.status == "draft" and mode == "auto"

    def touch(self, now: datetime) -> None:
        self.meta["updated"] = now.isoformat(timespec="seconds")

    # serialization -------------------------------------------------------
    def to_text(self) -> str:
        meta = dict(self.meta)
        meta["date"] = self.date.isoformat()
        meta["status"] = self.status
        lines = ["---"]
        for key in _HEADER_ORDER:
            if key not in meta or meta[key] in (None, "", []):
                continue
            value = meta.pop(key)
            dumped = yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=True, width=10_000).strip()
            if dumped.startswith("{") and dumped.endswith("}"):
                dumped = dumped[1:-1]
            if key == "status":
                dumped += "   # draft | approved | skipped (published ставить бот)"
            lines.append(dumped)
        for key in list(meta):
            if meta[key] in (None, "", [], {}):
                meta.pop(key)
        if meta:
            lines.append(yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=10_000).rstrip())
        lines.append("---")
        return "\n".join(lines) + "\n" + self.body.strip() + "\n"

    @classmethod
    def from_text(cls, text: str, path: Path | None = None) -> "Post":
        m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
        if not m:
            raise ValueError(f"{path}: немає заголовка між рядками ---")
        meta = yaml.safe_load(m.group(1)) or {}
        raw_date = meta.pop("date", None)
        if isinstance(raw_date, datetime):
            raw_date = raw_date.date()
        if isinstance(raw_date, str):
            raw_date = date.fromisoformat(raw_date.strip())
        if not isinstance(raw_date, date) and path is not None:
            raw_date = date.fromisoformat(path.stem)
        status = str(meta.pop("status", "draft")).strip().lower()
        if status not in STATUSES:
            status = "draft"
        return cls(date=raw_date, status=status, body=m.group(2).strip() + "\n", meta=meta, path=path)


class PostStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def path_for(self, d: date) -> Path:
        return self.dir / f"{d.isoformat()}.md"

    def get(self, d: date) -> Post | None:
        path = self.path_for(d)
        if not path.exists():
            return None
        return Post.from_text(path.read_text(encoding="utf-8"), path)

    def exists(self, d: date) -> bool:
        return self.path_for(d).exists()

    def save(self, post: Post) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(post.date)
        path.write_text(post.to_text(), encoding="utf-8")
        post.path = path
        return path

    def all(self) -> list[Post]:
        posts = []
        for path in sorted(self.dir.glob("????-??-??.md")):
            try:
                posts.append(Post.from_text(path.read_text(encoding="utf-8"), path))
            except (ValueError, yaml.YAMLError):
                continue
        return posts

    def between(self, start: date, end: date) -> list[Post]:
        return [p for p in self.all() if start <= p.date <= end]

    def latest_for_key(self, month: int, day: int, until: date) -> Post | None:
        """The most recent published post for this calendar day (any year), for the website."""
        found = [
            p for p in self.all()
            if p.date.month == month and p.date.day == day and p.date <= until and p.status == "published"
        ]
        return found[-1] if found else None
