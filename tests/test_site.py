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
    assert "https://test.example/df/img/2026-12-18.jpg" in day  # og:image = the post card
    assert "Пауль Клеє" in day and "Інші країни та церковні пам" in day
    assert (out / "img" / "2026-12-18.jpg").stat().st_size > 5000
    assert (out / "img" / "2026-12-19.jpg").exists()  # upcoming drafts get public pictures too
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


def test_photo_of_the_day(cfg, offline, tmp_path, monkeypatch):
    import json
    from PIL import Image
    from dayfacts import photos

    # give two facts of the fixture day a free Wikimedia picture
    path = cfg.wiki_dir / "12-18.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for f in data["facts"]:
        if f.get("year") in (1958, 1879):
            f["pages"][0].update(thumb="https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/800px-X.jpg",
                                 image="X.jpg", xlen=2900)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    downloads = []

    def fake_download(url, cache_dir, session=None):
        downloads.append(url)
        p = tmp_path / "photo.jpg"
        Image.new("RGB", (800, 600), (200, 100, 50)).save(p)
        return p

    monkeypatch.setattr(photos, "cached_photo", fake_download)
    monkeypatch.setattr("dayfacts.tick.cached_photo", fake_download)
    monkeypatch.setattr("dayfacts.site.cached_photo", fake_download)
    out = tmp_path / "_site"
    r = Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients())
    r.tick(site_out=out)
    post = r.store.get(date(2026, 12, 18))
    assert post.meta["photo"]["credit"].endswith("%D0%A4%D0%B0%D0%B9%D0%BB:X.jpg")  # «Файл:X.jpg»
    assert "📷 [Фото: Вікісховище](" in post.body
    assert downloads  # the card was built with the photo
    day = (out / "12-18" / "index.html").read_text(encoding="utf-8")
    assert 'class="photos"' in day and "500px-X.jpg" in day and "960px-X.jpg 960w" in day and "Фото: Вікісховище" in day


def test_thumbnail_sizes_snap_to_wikimedia_steps():
    from dayfacts.photos import sized

    url = "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/X.jpg/960px-X.jpg?utm_source=uk.wikipedia.org"
    assert "/500px-X.jpg" in sized(url, 500)
    assert "/960px-X.jpg" in sized(url, 640)   # 640 is not allowed: rounded up
    assert "/960px-X.jpg" in sized(url, 1000) or "/1280px-X.jpg" in sized(url, 1000)
    original = "https://upload.wikimedia.org/wikipedia/commons/5/51/Small.jpg"
    assert sized(original, 500) == original     # no thumbnails for small originals


def test_flags_and_emblems_are_not_photos():
    from dayfacts.models import Page
    from dayfacts.photos import usable

    t = "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/{0}/500px-{0}"
    for name in ("Drapeau_des_armes_de_la_ville_de_Paris.svg.png", "Royal_Banner_of_the_Crown_of_Castille.jpg",
                 "Flag_of_Kovel.svg", "Coat_of_arms_of_Lviv.jpg", "Герб_Хуста.png", "%D0%93%D0%B5%D1%80%D0%B1_%D0%A5%D1%83%D1%81%D1%82%D0%B0.png", "Ukraine_location_map.png"):
        assert not usable(Page("X", thumb=t.format(name))), name
    for name in ("Taras_Shevchenko_selfportrait_oil_1840.jpg", "Hagia_Sophia_Mars_2013.jpg", "WWImontage.jpg"):
        assert usable(Page("X", thumb=t.format(name))), name


def test_logo_everywhere(cfg, offline, tmp_path):
    from PIL import Image
    from dayfacts.logo import YELLOW, mark_image, mark_svg

    out = tmp_path / "_site"
    Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients()).tick(site_out=out)
    for name in ("logo-white.svg", "favicon.svg", "favicon.ico", "apple-touch-icon.png", "icon-512.png", "site.webmanifest"):
        assert (out / name).exists(), name
    home = (out / "index.html").read_text(encoding="utf-8")
    assert 'src="https://test.example/df/logo-white.svg"' in home and 'rel="apple-touch-icon"' in home
    assert '"logo": {"@type": "ImageObject"' in (out / "12-18" / "index.html").read_text(encoding="utf-8")
    assert "<svg" in mark_svg() and YELLOW in mark_svg()
    m = mark_image(64)
    assert m.mode == "RGBA" and m.getpixel((0, 0))[3] == 0  # transparent corner
    card = Image.open(out / "img" / "2026-12-18.jpg").convert("RGB")
    # the yellow inside the first binder ring of the mark (pasted at (68, 44), 52 px)
    r, g, b = card.getpixel((68 + round(172 * 52 / 512), 44 + round(100 * 52 / 512)))
    assert r > 180 and g > 160 and r > b + 80  # yellow (JPEG softens it a little)


def test_channel_avatar(cfg, monkeypatch):
    from dayfacts.publish import set_channel_avatar
    from conftest import FakeTelegram

    calls = []

    class Tg(FakeTelegram):
        def set_chat_photo(self, chat_id, photo):
            calls.append((chat_id, photo.name, photo.exists()))

    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "https://t.me/tsei_den")
    cfg.root.joinpath("assets", "logo").mkdir(parents=True, exist_ok=True)
    import shutil
    from conftest import ROOT
    shutil.copy(ROOT / "assets" / "logo" / "avatar.png", cfg.root / "assets" / "logo" / "avatar.png")
    assert set_channel_avatar(cfg, Clients(telegram=Tg())) == "@tsei_den"
    assert calls == [("@tsei_den", "avatar.png", True)]
