from datetime import date

from dayfacts.compose import compose_template, render_markdown
from dayfacts.formatting import shorten_markdown, to_html, to_plain, to_telegram_html, to_whatsapp, utf16_len
from dayfacts.models import Fact, Page
from dayfacts.select import Scorer, merge_holidays, same_holiday, select

MD = "💡 **1958** — запуск <SCORE> & _перший_ супутник\n\n👉 [Більше про 18 грудня](https://x.example/12-18/)\n#цей_день #18грудня"


def test_telegram_html():
    html = to_telegram_html(MD)
    assert "<b>1958</b>" in html and "<i>перший</i>" in html
    assert "&lt;SCORE&gt; &amp;" in html
    assert '<a href="https://x.example/12-18/">Більше про 18 грудня</a>' in html
    assert "#цей_день" in html  # underscores inside words are not italics


def test_whatsapp_and_plain():
    assert "*1958*" in to_whatsapp(MD) and "_перший_" in to_whatsapp(MD)
    plain = to_plain(MD)
    assert "**" not in plain and "Більше про 18 грудня: https://x.example/12-18/" in plain


def test_site_html_paragraphs():
    html = to_html("a **b**\nc\n\nd")
    assert html == "<p>a <strong>b</strong><br>\nc</p>\n<p>d</p>"


def test_utf16_len_counts_emoji_twice():
    assert utf16_len("💡a") == 3


def test_shorten_keeps_whole_paragraphs():
    md = "\n\n".join(f"Абзац {i} " + "слово " * 20 for i in range(10))
    short = shorten_markdown(md, 400, "👉 [Далі](https://x.example/)")
    assert utf16_len(to_plain(short)) <= 400
    assert short.endswith("👉 [Далі](https://x.example/)")
    assert "Абзац 0" in short and "Абзац 9" not in short


def _facts():
    return [
        Fact(kind="event", text="У Києві запущено перший трамвай у Російській імперії", year=1892, pages=[Page("Київський трамвай", xlen=900)]),
        Fact(kind="event", text="Відбулася звичайна подія", year=1777),
        Fact(kind="event", text="Сталася жахлива катастрофа, загинули люди", year=1950),
        Fact(kind="birth", text="Іван Пулюй, український фізик і винахідник", year=1845, pages=[Page("Іван Пулюй", xlen=1200)]),
        Fact(kind="birth", text="Хтось Невідомий, чиновник", year=1801),
        Fact(kind="holiday", text="Міжнародний день мігрантів", group="international"),
        Fact(kind="holiday", text="Нігер: День Республіки", group="country:Нігер"),
    ]


def test_scorer_prefers_ukraine_science_and_penalizes_grim():
    sc = Scorer(avoid_words=["росі"])
    on = date(2026, 12, 18)
    s = {f.text[:12]: sc.score(f, on).score for f in _facts() if f.kind != "holiday"}
    assert s["Іван Пулюй, "] > s["Хтось Невідо"]
    assert s["У Києві запу"] > s["Відбулася зв"]
    assert s["Сталася жахл"] < s["Відбулася зв"]


def test_round_anniversary_bonus():
    sc = Scorer()
    a = sc.score(Fact(kind="event", text="Подія без особливостей у місті", year=1926), date(2026, 1, 1)).score
    b = sc.score(Fact(kind="event", text="Подія без особливостей у місті", year=1927), date(2026, 1, 1)).score
    assert a > b


def test_merge_holidays_dedupes_and_skips_foreign():
    from dayfacts.calendar import Observance, parse_rule
    obs = [Observance("Міжнародний день мігрантів", "international", "18.12", parse_rule("18.12"))]
    merged = merge_holidays(obs, [f for f in _facts() if f.kind == "holiday"])
    assert len(merged) == 1  # duplicate and foreign national day removed
    assert same_holiday("День Незалежності України", "день незалежності україни")


def test_template_draft_and_markdown():
    sel = select(date(2026, 12, 18), _facts(), [], Scorer(), events_world=1, events_ukraine=1, births_world=1, births_ukraine=1)
    draft = compose_template(sel, ["цейдень"])
    md = render_markdown(draft, "https://x.example")
    assert md.startswith("📅 **18 грудня** · п'ятниця")
    assert "💡" in md and "🎉 **Свята дня**" in md
    assert "[Більше про 18 грудня](https://x.example/12-18/)" in md
    assert "#цейдень #18грудня" in md
    assert draft.fact_ids and all(len(i) == 6 for i in draft.fact_ids)


def test_content_filter_blocks_russia_but_keeps_ukrainian_history():
    from dayfacts.select import ContentFilter

    f = ContentFilter(["росі", "російськ", "радянськ", "москв", "петербур", "сталін"], keep_if_ukraine=True)
    blocked = [
        Fact(kind="birth", text="Йосип Сталін, радянський військовий та політичний діяч", year=1878),
        Fact(kind="event", text="У Петербурзі відбулася прем'єра опери «Пікова дама»", year=1890),
        Fact(kind="event", text="Російські війська на чолі з Суворовим захопили Ізмаїл", year=1790),
        Fact(kind="birth", text="Наталія Фатєєва, актриса, дочка Миколаївна", year=1934,
             pages=[Page("Наталія Фатєєва", desc="радянська та російська акторка")]),
        Fact(kind="event", text="У радянському кримінальному праві скасовано поняття", year=1958),
        Fact(kind="birth", text="Любов Добржанська, акторка театру й кіно", year=1908,
             pages=[Page("Добржанська", desc="українсько-російська акторка")]),
    ]
    kept = [
        Fact(kind="event", text="Російські хакери здійснили кібератаку на енергетичні компанії України", year=2015),
        Fact(kind="event", text="Радянські війська вступили до Харкова: почалася Радянсько-українська війна", year=1917),
        Fact(kind="event", text="Пауль Клеє намалював картину", year=1920),
    ]
    assert all(f.blocked(x) for x in blocked)
    assert not any(f.blocked(x) for x in kept)
    strict = ContentFilter(["росі", "російськ"], keep_if_ukraine=False)
    assert strict.blocked(kept[0])
    assert not ContentFilter([]).blocked(blocked[0])


def test_filter_applies_to_posts_and_site(cfg, offline, tmp_path):
    from dayfacts.publish import Clients
    from dayfacts.tick import Runner
    from conftest import kyiv

    cfg.data["content"]["block_words"] = ["американськ", "сша"]  # the fixture day has no Russian facts
    out = tmp_path / "_site"
    r = Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients())
    r.tick(site_out=out)
    body = r.store.get(date(2026, 12, 18)).body
    day = (out / "12-18" / "index.html").read_text(encoding="utf-8")
    for text in ("Спілберг", "SCORE", "13-та поправка"):
        assert text not in body and text not in day
    assert "Пауль Клеє" in day


def test_post_lists_world_first_then_ukraine():
    facts = [
        Fact(kind="event", text="Відкрито перше в світі метро", year=1863, selected=True, pages=[Page("Лондонський метрополітен", xlen=2500, thumb="t")]),
        Fact(kind="event", text="Опубліковано звичайний указ", year=1777),
        Fact(kind="event", text="У Києві відкрито Національну академію мистецтв", year=1917, pages=[Page("Академія", xlen=900)]),
        Fact(kind="event", text="У Львові вийшла перша українська газета", year=1848),
        Fact(kind="birth", text="Джакомо Пуччіні, італійський композитор", year=1858, pages=[Page("Пуччіні", xlen=2400, thumb="t")]),
        Fact(kind="birth", text="Марко Вовчок, українська письменниця", year=1833, pages=[Page("Марко Вовчок", xlen=1200)]),
    ]
    sel = select(date(2026, 12, 22), facts, [], Scorer(), events_world=2, events_ukraine=2, births_world=1, births_ukraine=1)
    md = render_markdown(compose_template(sel, []), "https://x.example")
    assert md.index("🌍 **У світі**") < md.index("🇺🇦 **В Україні**")
    assert md.index("Пуччіні") < md.index("🇺🇦 **1833** — Марко Вовчок")
    assert "перше в світі метро" in md.split("🎉")[0] or "метро" in md.split("🌍")[0]  # the famous one leads
