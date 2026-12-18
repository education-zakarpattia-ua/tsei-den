"""Ukrainian date helpers: month names, plural forms, Orthodox Easter, date arguments."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MONTHS_GEN = [
    "січня", "лютого", "березня", "квітня", "травня", "червня",
    "липня", "серпня", "вересня", "жовтня", "листопада", "грудня",
]
MONTHS_NOM = [
    "січень", "лютий", "березень", "квітень", "травень", "червень",
    "липень", "серпень", "вересень", "жовтень", "листопад", "грудень",
]
WEEKDAYS = ["понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя"]
# "у понеділок", "у середу"... — accusative for phrases like "на середу"
WEEKDAYS_ACC = ["понеділок", "вівторок", "середу", "четвер", "п'ятницю", "суботу", "неділю"]


def get_tz(name: str) -> ZoneInfo:
    for candidate in (name, "Europe/Kyiv", "Europe/Kiev"):
        try:
            return ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    raise ZoneInfoNotFoundError(name)


def now_in(tz_name: str) -> datetime:
    return datetime.now(get_tz(tz_name))


def day_key(d: date) -> str:
    """Calendar key without the year: '12-18'."""
    return f"{d.month:02d}-{d.day:02d}"


def key_parts(key: str) -> tuple[int, int]:
    month, day = key.split("-")
    return int(month), int(day)


def key_to_date(key: str, year: int = 2024) -> date:
    """2024 is a leap year, so every key (including 02-29) maps to a date."""
    month, day = key_parts(key)
    return date(year, month, day)


def all_day_keys() -> list[str]:
    start = date(2024, 1, 1)
    return [day_key(start + timedelta(days=i)) for i in range(366)]


def human_day(d: date) -> str:
    """'18 грудня'."""
    return f"{d.day} {MONTHS_GEN[d.month - 1]}"


def human_key(key: str) -> str:
    month, day = key_parts(key)
    return f"{day} {MONTHS_GEN[month - 1]}"


def weekday_name(d: date) -> str:
    return WEEKDAYS[d.weekday()]


def human_full(d: date) -> str:
    """'18 грудня 2026, п'ятниця'."""
    return f"{human_day(d)} {d.year}, {weekday_name(d)}"


def short_date(d: date) -> str:
    """'18.12'."""
    return f"{d.day:02d}.{d.month:02d}"


def plural(n: int, one: str, few: str, many: str) -> str:
    n_abs = abs(n)
    if n_abs % 10 == 1 and n_abs % 100 != 11:
        return one
    if 2 <= n_abs % 10 <= 4 and not 12 <= n_abs % 100 <= 14:
        return few
    return many


def years_word(n: int) -> str:
    return plural(n, "рік", "роки", "років")


def years_ago(n: int) -> str:
    """'147 років тому'."""
    return f"{n} {years_word(n)} тому"


def is_round(n: int) -> bool:
    return n > 0 and (n % 50 == 0 or n % 25 == 0 or (n % 10 == 0 and n >= 10))


def anniversary_weight(n: int) -> float:
    """Bonus for round anniversaries: 100/200/... > 50 > 25 > 10."""
    if n <= 0:
        return 0.0
    if n % 100 == 0:
        return 3.0
    if n % 50 == 0:
        return 2.2
    if n % 25 == 0:
        return 1.5
    if n % 10 == 0:
        return 0.8
    return 0.0


def orthodox_easter(year: int) -> date:
    """Easter by the Julian Paschalion (used by Ukrainian churches), as a Gregorian date."""
    a = year % 4
    b = year % 7
    c = year % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month = (d + e + 114) // 31
    day = (d + e + 114) % 31 + 1
    julian = date(year, month, day)
    # Difference between the Julian and Gregorian calendars.
    diff = year // 100 - year // 400 - 2
    return julian + timedelta(days=diff)


_REL_DAYS = {"сьогодні": 0, "today": 0, "завтра": 1, "tomorrow": 1, "післязавтра": 2}


def parse_date_arg(text: str, today: date) -> date | None:
    """Accepts '2026-12-25', '25.12', '25.12.2026', 'завтра', 'сьогодні', 'післязавтра', '+3'."""
    if not text:
        return None
    text = text.strip().lower()
    if text in _REL_DAYS:
        return today + timedelta(days=_REL_DAYS[text])
    m = re.fullmatch(r"\+(\d{1,2})", text)
    if m:
        return today + timedelta(days=int(m.group(1)))
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    try:
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?", text)
        if m:
            day, month = int(m.group(1)), int(m.group(2))
            if m.group(3):
                year = int(m.group(3))
                year = year + 2000 if year < 100 else year
            else:
                year = today.year
                if date(year, month, day) < today - timedelta(days=60):
                    year += 1  # "05.01" typed in December means next January
            return date(year, month, day)
    except ValueError:
        return None
    return None
