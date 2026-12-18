from datetime import date

import pytest

from dayfacts.calendar import RuleError, load_calendar, observances_on, parse_rule
from dayfacts.dates import orthodox_easter, parse_date_arg, plural, years_ago
from conftest import ROOT


@pytest.mark.parametrize("year,expected", [(2024, date(2024, 5, 5)), (2025, date(2025, 4, 20)),
                                           (2026, date(2026, 4, 12)), (2027, date(2027, 5, 2))])
def test_orthodox_easter(year, expected):
    assert orthodox_easter(year) == expected


def test_plural_forms():
    assert years_ago(1) == "1 рік тому"
    assert years_ago(3) == "3 роки тому"
    assert years_ago(11) == "11 років тому"
    assert years_ago(22) == "22 роки тому"
    assert years_ago(125) == "125 років тому"
    assert plural(112, "рік", "роки", "років") == "років"


def test_parse_date_arg():
    today = date(2026, 12, 18)
    assert parse_date_arg("завтра", today) == date(2026, 12, 19)
    assert parse_date_arg("+3", today) == date(2026, 12, 21)
    assert parse_date_arg("25.12", today) == date(2026, 12, 25)
    assert parse_date_arg("05.01", today) == date(2027, 1, 5)  # typed in December → next January
    assert parse_date_arg("2027-02-01", today) == date(2027, 2, 1)
    assert parse_date_arg("31.02", today) is None
    assert parse_date_arg("щось", today) is None


@pytest.mark.parametrize("text,year,expected", [
    ("18.12", 2026, date(2026, 12, 18)),
    ("третя субота вересня", 2026, date(2026, 9, 19)),
    ("остання неділя серпня", 2026, date(2026, 8, 30)),
    ("третій четвер травня", 2026, date(2026, 5, 21)),
    ("четверта субота листопада", 2026, date(2026, 11, 28)),
    ("остання п’ятниця липня", 2026, date(2026, 7, 31)),
    ("Великдень+49", 2026, date(2026, 5, 31)),
    ("Великдень-7", 2026, date(2026, 4, 5)),
    ("256-й день року", 2026, date(2026, 9, 13)),
    ("256-й день року", 2028, date(2028, 9, 12)),
])
def test_rules(text, year, expected):
    assert parse_rule(text).resolve(year) == expected


def test_feb_29_only_in_leap_years():
    rule = parse_rule("29.02")
    assert rule.resolve(2028) == date(2028, 2, 29)
    assert rule.resolve(2026) is None


@pytest.mark.parametrize("bad", ["32.01", "п'ята середа жовтня місяця", "колись навесні", "400-й день року"])
def test_bad_rules(bad):
    with pytest.raises(RuleError):
        parse_rule(bad)


def test_real_calendar_loads_and_resolves():
    cal = load_calendar(ROOT / "data" / "calendar.yml")
    assert len(cal) > 150
    for year in range(2026, 2031):
        for o in cal:
            if o.rule.kind != "fixed" or (o.rule.month, o.rule.day) != (2, 29):
                assert o.rule.resolve(year) is not None, o.title


def test_observances_on_known_days():
    cal = load_calendar(ROOT / "data" / "calendar.yml")
    titles = lambda d: [o.title for o in observances_on(cal, d)]
    assert "День Незалежності України" in titles(date(2026, 8, 24))
    assert "День винахідника і раціоналізатора" in titles(date(2026, 9, 19))
    assert "День програміста" in titles(date(2026, 9, 13))
    assert "Різдво Христове" in titles(date(2026, 12, 25))
    # 'since' is respected
    assert "День Української Державності" not in titles(date(2023, 7, 15))
    assert "День Української Державності" in titles(date(2026, 7, 15))
    # state holidays come first
    assert observances_on(cal, date(2026, 10, 1))[0].type == "state"
