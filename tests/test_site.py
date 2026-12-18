import xml.dom.minidom
from datetime import date

from dayfacts.posts import PostStore
from dayfacts.publish import Clients
from dayfacts.tick import Runner
from conftest import kyiv


def test_site_build(cfg, offline, tmp_path):
    r = Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients())
    out = tmp_path / "_site"
    result = r.tick(site_out=out)
    assert result.site_built
    assert PostStore(cfg.posts_dir).get(date(2026, 12, 18)).status == "published"  # site-only mode
    home = (out / "index.html").read_text(encoding="utf-8")
    day = (out / "12-18" / "index.html").read_text(encoding="utf-8")
    assert "Пост дня" in home and "Міжнародний день мігрантів" in home
    assert '<link rel="canonical" href="https://test.example/df/12-18/">' in day
    assert "https://test.example/df/img/2026-12-18.png" in day  # og:image = the post card
    assert "Пауль Клеє" in day and "Інші країни та церковні пам" in day
    assert (out / "img" / "2026-12-18.png").stat().st_size > 5000
    assert (out / "img" / "2026-12-19.png").exists()  # upcoming drafts get public pictures too
    for name in ("feed.xml", "sitemap.xml"):
        xml.dom.minidom.parseString((out / name).read_bytes())  # well-formed
    assert "https://test.example/df/12-18/" in (out / "sitemap.xml").read_text(encoding="utf-8")
    assert (out / "calendar" / "index.html").exists() and (out / "404.html").exists()


def test_site_not_rebuilt_without_changes(cfg, offline, tmp_path):
    out = tmp_path / "_site"
    Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients()).tick(site_out=out)
    again = Runner(cfg, now=kyiv(2026, 12, 18, 9, 30), clients=Clients()).tick(site_out=out)
    assert not again.site_built
    next_day = Runner(cfg, now=kyiv(2026, 12, 19, 0, 7), clients=Clients()).tick(site_out=out)
    assert next_day.site_built  # a new day has started
