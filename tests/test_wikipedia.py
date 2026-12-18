import json
from datetime import datetime

import pytest

from dayfacts.sources.wikipedia import (
    WikiError, WikipediaSource, is_yearish_title, parse_date_wikitext, parse_feed, split_year,
)
from conftest import FIXTURES, kyiv


def test_split_year():
    assert split_year("1865 — Подія") == (1865, "Подія")
    assert split_year("218 до н. е. — Битва") == (-218, "Битва")
    assert split_year("1918:") == (1918, "")
    assert split_year("Подія без року") == (None, "Подія без року")


@pytest.mark.parametrize("title,expected", [("1865", True), ("XIX століття", True), ("1865 у науці", True),
                                            ("18 грудня", True), ("Пауль Клеє", False), ("HTML", False)])
def test_yearish(title, expected):
    assert is_yearish_title(title) is expected


def test_parse_wikitext_fixture():
    facts = parse_date_wikitext((FIXTURES / "uk_18_grudnia.wikitext").read_text(encoding="utf-8"))
    kinds = [f.kind for f in facts]
    assert kinds.count("event") == 5 and kinds.count("birth") == 5 and kinds.count("death") == 2
    score = next(f for f in facts if "SCORE" in f.text)
    assert score.year == 1958  # year inherited from "* [[1958]]:"
    amendment = next(f for f in facts if f.year == 1865)
    assert "<ref" not in amendment.text and "cite" not in amendment.text
    assert amendment.pages[0].title == "США"
    html = next(f for f in facts if f.year == 1997)
    assert "коментар" not in html.text
    klee = next(f for f in facts if f.year == 1879)
    assert klee.text.startswith("Пауль Клеє") and klee.main_page.title == "Пауль Клеє"
    niger = next(f for f in facts if "Нігер" in f.text)
    assert niger.group == "country:Нігер" and niger.text == "Нігер: День Республіки"
    migrants = next(f for f in facts if "мігрантів" in f.text)
    assert migrants.group == "international"


def test_parse_wikitext_ukraine_nested_holidays():
    text = """== Свята ==
* {{Прапор|Україна}} [[Україна]]:
** [[День енергетика]]
** День працівників дипломатичної служби
* Україна: [[День тестувальника]]
"""
    facts = parse_date_wikitext(text)
    assert [f.text for f in facts] == ["День енергетика", "День працівників дипломатичної служби", "День тестувальника"]
    assert {f.group for f in facts} == {"ukraine"}


def test_parse_feed_fixture():
    data = json.loads((FIXTURES / "feed_12_18.json").read_text(encoding="utf-8"))
    facts = parse_feed(data)
    score = next(f for f in facts if "SCORE" in f.text)
    assert score.selected and score.year == 1958
    assert [p.title for p in score.pages] == ["SCORE (супутник)"]  # year pages dropped
    ua = next(f for f in facts if f.kind == "holiday" and f.group == "ukraine")
    assert ua.text == "День працівників тестової галузі"
    assert sum(1 for f in facts if "SCORE" in f.text) == 1  # selected duplicate not added twice


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.url = "https://uk.wikipedia.org/fake"

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, feed_status=200):
        self.feed_status = feed_status
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if "onthisday" in url:
            payload = json.loads((FIXTURES / "feed_12_18.json").read_text(encoding="utf-8"))
            return FakeResponse(self.feed_status, payload if self.feed_status == 200 else {})
        if params and params.get("action") == "parse":
            return FakeResponse(200, {"parse": {"wikitext": (FIXTURES / "uk_18_grudnia.wikitext").read_text(encoding="utf-8")}})
        if params and params.get("action") == "query":
            titles = params["titles"].split("|")
            return FakeResponse(200, {"query": {"pages": [
                {"title": t, "fullurl": f"https://uk.wikipedia.org/wiki/{t}", "length": 50000, "description": "опис"}
                for t in titles
            ]}})
        return FakeResponse(404, {})


def test_source_falls_back_to_wikitext_and_caches(tmp_path):
    session = FakeSession(feed_status=501)
    src = WikipediaSource(tmp_path, session=session)
    now = kyiv(2026, 12, 18, 10, 0)
    facts = src.fetch("12-18", now)
    assert any(f.kind == "birth" for f in facts)
    cached = json.loads((tmp_path / "12-18.json").read_text(encoding="utf-8"))
    assert cached["source"] == "wikitext"
    assert src.is_fresh("12-18", now)
    klee = next(f for f in src.facts("12-18") if f.year == 1879)
    assert klee.main_page.desc == "опис" and klee.main_page.xlen > 0


def test_source_uses_feed_when_available(tmp_path):
    src = WikipediaSource(tmp_path, session=FakeSession())
    facts = src.fetch("12-18", kyiv(2026, 12, 18, 10, 0))
    assert any(f.selected for f in facts)
    assert json.loads((tmp_path / "12-18.json").read_text(encoding="utf-8"))["source"] == "feed"


def test_ensure_returns_stale_cache_on_error(tmp_path):
    src = WikipediaSource(tmp_path, session=FakeSession(), refresh_days=1)
    src.fetch("12-18", kyiv(2026, 1, 1, 10, 0))

    class Broken:
        def get(self, *a, **k):
            raise WikiError("down")

    src.http = Broken()
    facts = src.ensure("12-18", kyiv(2026, 12, 18, 10, 0))
    assert facts  # old data instead of nothing
