"""Data structures shared by the pipeline."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from urllib.parse import quote

KINDS = ("holiday", "event", "birth", "death")


@dataclass
class Page:
    title: str
    url: str = ""
    desc: str = ""
    thumb: str = ""
    xlen: int = 0
    image: str = ""  # free image file name on Wikimedia (for the credit link)  # length of the article summary — a rough popularity signal

    @staticmethod
    def article_url(title: str, lang: str = "uk") -> str:
        return f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"

    @classmethod
    def from_dict(cls, d: dict) -> "Page":
        title = d.get("title", "")
        return cls(
            title=title,
            url=d.get("url") or (cls.article_url(title) if title else ""),
            desc=d.get("desc", ""),
            thumb=d.get("thumb", ""),
            xlen=int(d.get("xlen", 0) or 0),
            image=d.get("image", ""),
        )


@dataclass
class Fact:
    kind: str  # holiday | event | birth | death
    text: str
    year: int | None = None
    pages: list[Page] = field(default_factory=list)
    group: str = ""  # for holidays: section of the Wikipedia page (international, national...)
    selected: bool = False  # picked by Wikipedia editors ("selected anniversaries")
    source: str = "wikipedia"
    note: str = ""
    htype: str = ""  # for curated holidays: calendar type (state, memorial, ...)

    @property
    def id(self) -> str:
        """Short stable id, e.g. 'e3f1a2'. Used to reference facts from posts and AI output."""
        base = f"{self.kind}|{self.year}|{self.text}"
        return self.kind[0] + hashlib.sha1(base.encode("utf-8")).hexdigest()[:5]

    @property
    def main_page(self) -> Page | None:
        return self.pages[0] if self.pages else None

    def to_dict(self) -> dict:
        d = asdict(self)
        # Keep the cache compact: article links are rebuilt from titles (percent-encoded
        # Cyrillic URLs are long), thumbnails are kept for the main article only.
        pages = []
        for i, p in enumerate(d["pages"][:2]):
            p.pop("url", None)
            if i:
                p.pop("thumb", None)
                p.pop("image", None)
            pages.append({k: v for k, v in p.items() if v})
        d["pages"] = pages
        return {k: v for k, v in d.items() if v not in (None, "", [], False)}

    @classmethod
    def from_dict(cls, d: dict) -> "Fact":
        return cls(
            kind=d["kind"],
            text=d["text"],
            year=d.get("year"),
            pages=[Page.from_dict(p) for p in d.get("pages", [])],
            group=d.get("group", ""),
            selected=bool(d.get("selected", False)),
            source=d.get("source", "wikipedia"),
            note=d.get("note", ""),
            htype=d.get("htype", ""),
        )
