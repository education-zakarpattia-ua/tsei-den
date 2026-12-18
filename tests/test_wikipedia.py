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
    def __init__(self, feed_status=200, article=True):
        self.feed_status = feed_status
        self.article = article
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if "onthisday" in url:
            payload = json.loads((FIXTURES / "feed_12_18.json").read_text(encoding="utf-8"))
            return FakeResponse(self.feed_status, payload if self.feed_status == 200 else {})
        if params and params.get("action") == "parse":
            if params["page"].startswith("Вікіпедія:Проєкт"):
                return FakeResponse(200, {"parse": {"wikitext": SELECTED_PAGE}})
            if not self.article:
                return FakeResponse(200, {"error": {"code": "missingtitle"}})
            return FakeResponse(200, {"parse": {"wikitext": (FIXTURES / "uk_18_grudnia.wikitext").read_text(encoding="utf-8")}})
        if params and params.get("action") == "query":
            titles = params["titles"].split("|")
            return FakeResponse(200, {"query": {"pages": [
                {"title": t, "fullurl": f"https://uk.wikipedia.org/wiki/{t}", "length": 50000, "description": "опис"}
                for t in titles
            ]}})
        return FakeResponse(404, {})


def test_source_prefers_wikitext_and_marks_editors_picks(tmp_path):
    session = FakeSession(feed_status=429)
    src = WikipediaSource(tmp_path, session=session)
    now = kyiv(2026, 12, 18, 10, 0)
    facts = src.fetch("12-18", now)
    assert not any("onthisday" in url for url, _ in session.calls)  # the heavy feed is not needed
    cached = json.loads((tmp_path / "12-18.json").read_text(encoding="utf-8"))
    assert cached["source"] == "wikitext"
    assert any(f.selected and f.year == 1890 for f in facts)  # Armstrong from the editors' picks
    assert src.is_fresh("12-18", now)
    klee = next(f for f in src.facts("12-18") if f.year == 1879)
    assert klee.main_page.desc == "опис" and klee.main_page.xlen > 0
    assert klee.main_page.url.startswith("https://uk.wikipedia.org/wiki/")  # rebuilt from the title
    assert "url" not in json.dumps(cached["facts"][0])  # links are not stored in the cache


def test_source_falls_back_to_feed(tmp_path):
    src = WikipediaSource(tmp_path, session=FakeSession(article=False))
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


REAL_SHAPE = """{{календар на грудень}}
'''18 грудня'''&nbsp;— 352-й день [[рік|року]].

== Свята і пам'ятні дні ==
=== Міжнародні ===
* {{UNO}}: [[Міжнародний день мігрантів]]
=== Національні ===
* {{NER}}: День проголошення Республіки;
* {{ПрапорТекст|Молдова}}: День поліції.
=== Релігійні ===
==== [[Західне християнство]] ====
* Свято {{Не перекладено|Очікування Пресвятої Богородиці||en|Expectation of the Blessed Virgin Mary}};
== Іменини ==
: {{Іменини/Православні}}: Зоя, Марк.
== Події ==
* [[1104]]&nbsp;— [[Никифор I]] був призначений керувати Київською Митрополією.
* [[1917]]&nbsp;— у Києві відкрито [[Національна академія образотворчого мистецтва і архітектури|Українську державну академію мистецтв]].<ref>{{Cite news|url=https://example.com}}</ref>
== Народились ==
''Дивись також [[:Категорія:Народились 18 грудня]]''
* [[1876]]&nbsp;— [[Холодний Петро Іванович|Петро Холодний]], український [[Живопис|маляр]]-[[Імпресіонізм|імпресіоніст]].
"""


def test_real_article_shape():
    facts = parse_date_wikitext(REAL_SHAPE)
    by_text = {f.text: f for f in facts}
    assert by_text["Міжнародний день мігрантів"].group == "international"
    assert by_text["NER: День проголошення Республіки"].group == "country:NER"
    assert by_text["Молдова: День поліції"].group == "country:Молдова"
    assert by_text["Свято Очікування Пресвятої Богородиці"].group == "religious"
    academy = next(f for f in facts if f.year == 1917)
    assert academy.text == "У Києві відкрито Українську державну академію мистецтв"  # capitalized, no ref
    kholodny = next(f for f in facts if f.kind == "birth")
    assert kholodny.year == 1876 and kholodny.main_page.title == "Холодний Петро Іванович"
    assert not any("Зоя" in f.text for f in facts)  # name days are ignored


def test_feed_holiday_prefixes_and_artifacts():
    data = {"holidays": [
        {"text": "ООН: Міжнародний день мігрантів", "pages": []},
        {"text": "Нігер: День проголошення Республіки;", "pages": []},
        {"text": "Свято Очікування Пресвятої Богородиці[en];", "pages": []},
        {"text": "Пам'ять святителя Модеста Єрусалимського", "pages": []},
    ]}
    facts = parse_feed(data)
    assert [(f.group, f.text) for f in facts] == [
        ("international", "Міжнародний день мігрантів"),
        ("country:Нігер", "Нігер: День проголошення Республіки"),
        ("religious", "Свято Очікування Пресвятої Богородиці"),
        ("religious", "Пам'ять святителя Модеста Єрусалимського"),
    ]


def test_selected_duplicates_are_merged():
    page = {"titles": {"normalized": "Національна академія образотворчого мистецтва і архітектури"}}
    data = {
        "selected": [{"text": "заснована Українська академія мистецтва", "year": 1917, "pages": [page]}],
        "events": [
            {"text": "у Києві відкрито Українську державну академію мистецтв", "year": 1917, "pages": [page]},
            {"text": "Декрет про визнання незалежності Фінляндії", "year": 1917, "pages": []},
        ],
    }
    facts = parse_feed(data)
    assert len(facts) == 2
    academy = next(f for f in facts if f.selected)
    assert academy.text == "Заснована Українська академія мистецтва"


SELECTED_PAGE = """* Основна стаття: '''[[18 грудня]]'''
{{wikifeeds-api-parser|start}}<!-- Не видаляйте цей рядок--><onlyinclude>
* [[1917]] — заснована Українська академія мистецтва (зараз [[Національна академія образотворчого мистецтва і архітектури]])
* [[1892]] — у [[Маріїнський театр|Маріїнському театрі]] відбулась прем'єра балету «[[Лускунчик (балет)|Лускунчик]]» <small>''(дата за н.ст.)''</small>
<noinclude>{{wikifeeds-api-parser|end}}</noinclude>
'''Народилися'''
[[Файл:Portrait.jpg|праворуч|85px|Підпис]]
* [[1875]] — [[Холодний Петро Іванович|Петро Холодний]], український художник-імпресіоніст
* [[1890]] — [[Едвін Армстронг]], американський інженер, винахідник FM-радіо
'''Померли'''
* [[1737]] — [[Антоніо Страдіварі]], італійський майстер струнних інструментів
"""


def test_editors_picks_are_parsed_and_merged():
    from dayfacts.sources.wikipedia import merge_selected, parse_selected_wikitext

    picks = parse_selected_wikitext(SELECTED_PAGE)
    assert [(f.kind, f.year) for f in picks] == [("event", 1917), ("event", 1892), ("birth", 1875), ("birth", 1890), ("death", 1737)]
    assert all(f.selected for f in picks)
    assert "дата за" not in picks[1].text
    facts = parse_date_wikitext(REAL_SHAPE)
    merged = merge_selected(facts, picks)
    academy = [f for f in merged if f.year == 1917]
    assert len(academy) == 1 and academy[0].selected and academy[0].text.startswith("Заснована")
    kholodny = [f for f in merged if f.main_page and f.main_page.title == "Холодний Петро Іванович"]
    assert len(kholodny) == 1 and kholodny[0].year == 1876 and kholodny[0].selected  # years differ by one: same person
    assert any(f.year == 1890 and "Армстронг" in f.text for f in merged)  # pick missing from the article is added
