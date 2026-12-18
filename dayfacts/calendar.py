"""Curated calendar of Ukrainian and international days (data/calendar.yml).

The `date` field of an entry is written in plain Ukrainian so it is easy to edit:

    "18.12"                    — fixed date (day.month)
    "третя субота вересня"     — n-th weekday of a month (перша…п'ята, остання)
    "Великдень", "Великдень+49", "Великдень-7" — relative to Orthodox Easter
    "256-й день року"          — n-th day of the year
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

from .dates import MONTHS_GEN, orthodox_easter

TYPE_INFO: dict[str, tuple[str, str]] = {
    # type: (emoji, label)
    "state": ("🇺🇦", "Державне свято"),
    "memorial": ("🕯", "День пам'яті"),
    "military": ("🎖", "День війська"),
    "religious": ("⛪", "Церковне свято"),
    "international": ("🌍", "Міжнародний день"),
    "professional": ("🛠", "Професійне свято"),
    "culture": ("🎭", "Культура й суспільство"),
    "family": ("💐", "Родинне свято"),
    "folk": ("🌾", "Народне свято"),
    "fun": ("🎈", "Неофіційне свято"),
}
TYPE_ORDER = list(TYPE_INFO)

_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "‘": "'"})

_ORDINALS = [  # stem -> n ; matched against the first word
    ("перш", 1), ("друг", 2), ("трет", 3), ("четверт", 4), ("п'ят", 5), ("останн", -1),
]
_WEEKDAYS = [  # stem -> weekday index (Mon=0); matched against the second word
    ("понеділ", 0), ("вівтор", 1), ("серед", 2), ("четвер", 3),
    ("п'ятниц", 4), ("субот", 5), ("неділ", 6),
]


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    kind: str  # fixed | nth | easter | yearday
    month: int = 0
    day: int = 0
    nth: int = 0
    weekday: int = 0
    offset: int = 0

    def resolve(self, year: int) -> date | None:
        if self.kind == "fixed":
            try:
                return date(year, self.month, self.day)
            except ValueError:  # 29.02 in a non-leap year
                return None
        if self.kind == "nth":
            return nth_weekday(year, self.month, self.weekday, self.nth)
        if self.kind == "easter":
            return orthodox_easter(year) + timedelta(days=self.offset)
        if self.kind == "yearday":
            return date(year, 1, 1) + timedelta(days=self.offset - 1)
        return None


def nth_weekday(year: int, month: int, weekday: int, nth: int) -> date | None:
    if nth == -1:
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        while d.weekday() != weekday:
            d -= timedelta(days=1)
        return d
    d = date(year, month, 1)
    while d.weekday() != weekday:
        d += timedelta(days=1)
    d += timedelta(weeks=nth - 1)
    return d if d.month == month else None


def parse_rule(text: str) -> Rule:
    raw = str(text).strip()
    t = raw.lower().translate(_APOSTROPHES)
    t = re.sub(r"\s+", " ", t)

    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", t)
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            raise RuleError(f"Неправильна дата: {raw}")
        date(2024, month, day)  # validates (2024 is leap)
        return Rule("fixed", month=month, day=day)

    m = re.fullmatch(r"великдень\s*(?:([+-])\s*(\d{1,3}))?", t)
    if m:
        offset = int(m.group(2) or 0) * (-1 if m.group(1) == "-" else 1)
        return Rule("easter", offset=offset)

    m = re.fullmatch(r"(\d{1,3})(?:-?(?:й|ий|ій))? день року", t)
    if m:
        n = int(m.group(1))
        if not 1 <= n <= 366:
            raise RuleError(f"Неправильний номер дня: {raw}")
        return Rule("yearday", offset=n)

    words = t.split(" ")
    if len(words) == 3:
        nth = next((n for stem, n in _ORDINALS if words[0].startswith(stem)), None)
        weekday = next((w for stem, w in _WEEKDAYS if words[1].startswith(stem)), None)
        month = MONTHS_GEN.index(words[2]) + 1 if words[2] in MONTHS_GEN else None
        if nth is not None and weekday is not None and month is not None:
            return Rule("nth", month=month, weekday=weekday, nth=nth)

    raise RuleError(
        f"Не розумію дату «{raw}». Приклади: «18.12», «третя субота вересня», "
        "«остання неділя серпня», «Великдень+49», «256-й день року»."
    )


@dataclass
class Observance:
    title: str
    type: str
    rule_text: str
    rule: Rule
    note: str = ""
    since: int | None = None
    until: int | None = None
    url: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def emoji(self) -> str:
        return TYPE_INFO.get(self.type, ("📌", ""))[0]

    @property
    def type_label(self) -> str:
        return TYPE_INFO.get(self.type, ("", "Свято"))[1]

    def occurs_on(self, d: date) -> bool:
        if self.since and d.year < self.since:
            return False
        if self.until and d.year > self.until:
            return False
        return self.rule.resolve(d.year) == d


def load_calendar(path: Path) -> list[Observance]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        items = yaml.safe_load(fh) or []
    result: list[Observance] = []
    errors: list[str] = []
    for i, item in enumerate(items):
        try:
            title = str(item["title"]).strip()
            typ = str(item.get("type", "international")).strip()
            if typ not in TYPE_INFO:
                raise RuleError(f"невідомий тип «{typ}» (доступні: {', '.join(TYPE_INFO)})")
            result.append(
                Observance(
                    title=title,
                    type=typ,
                    rule_text=str(item["date"]),
                    rule=parse_rule(item["date"]),
                    note=str(item.get("note", "") or "").strip(),
                    since=item.get("since"),
                    until=item.get("until"),
                    url=str(item.get("url", "") or ""),
                    tags=list(item.get("tags", []) or []),
                )
            )
        except (KeyError, TypeError, RuleError, ValueError) as exc:
            errors.append(f"#{i + 1} {item!r}: {exc}")
    if errors:
        raise RuleError("Помилки в data/calendar.yml:\n" + "\n".join(errors))
    return result


def observances_on(calendar: list[Observance], d: date) -> list[Observance]:
    found = [o for o in calendar if o.occurs_on(d)]
    found.sort(key=lambda o: (TYPE_ORDER.index(o.type) if o.type in TYPE_ORDER else 99))
    return found
