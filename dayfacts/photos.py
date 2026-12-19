"""Photos of the day from Wikimedia (free licences only — the API is asked for free images).

Downloaded once, resized and kept in data/photos/, so the image cards can be rebuilt
without downloading again.
"""
from __future__ import annotations

import hashlib
import logging
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, unquote

from PIL import Image

from .models import Fact

log = logging.getLogger(__name__)

_SIZE = re.compile(r"/(\d+)px-")


# Wikimedia serves thumbnails only in standard widths; any other width gets HTTP 400.
THUMB_STEPS = (120, 250, 330, 500, 960, 1280, 1920)


def sized(url: str, px: int) -> str:
    """Wikimedia thumbnail URL of another width, rounded up to an allowed step
    (…/960px-File.jpg with px=640 → …/960px-File.jpg; px=500 → …/500px-File.jpg)."""
    if "/thumb/" not in url:
        return url  # a small original without thumbnails
    step = next((s for s in THUMB_STEPS if s >= px), THUMB_STEPS[-1])
    return _SIZE.sub(f"/{step}px-", url, count=1)


def file_page(image: str, lang: str = "uk") -> str:
    return f"https://{lang}.wikipedia.org/wiki/{quote('Файл:' + image.replace(' ', '_'), safe=':')}"


_NOT_A_PHOTO = re.compile(
    r"\.svg|flag|drapeau|bandera|bandiera|flagge|banner|прапор|стяг|coat[_ ]of[_ ]arms|wappen|blason|escudo|stemma|"
    r"герб|herb[_ .]|emblem|емблем|logo|логотип|\bmap\b|_map|map_|карта|karte|locator|location|seal[_ ]of|icon|symbol",
    re.IGNORECASE,
)


def usable(page) -> bool:
    """A real picture: not a flag, coat of arms, emblem, logo, map or vector icon."""
    if not page or not page.thumb:
        return False
    name = unquote(page.image or page.thumb.split("?")[0].rsplit("/", 1)[-1])
    return not _NOT_A_PHOTO.search(name)


def photo_of(fact: Fact | None) -> dict | None:
    """Photo info stored in a post: thumbnail, credit link, the article and what it shows."""
    page = fact.main_page if fact else None
    if not usable(page):
        return None
    return {
        "thumb": page.thumb,
        "credit": file_page(page.image) if page.image else page.url,
        "article": page.title,
        "url": page.url,
    }


def cached_photo(url: str, cache_dir: Path, session=None) -> Path | None:
    """Local copy of a photo (JPEG, ≤1200 px); None if it cannot be downloaded."""
    if not url:
        return None
    path = Path(cache_dir) / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".jpg")
    if path.exists():
        return path
    try:
        if session is None:
            from .sources.wikipedia import _session
            session = _session()
        resp = session.get(sized(url, 960), timeout=30)
        if resp.status_code != 200 and "/thumb/" in url:
            resp = session.get(url, timeout=30)  # some files have no 1000px version
        resp.raise_for_status()
        img = Image.open(BytesIO(resp.content)).convert("RGB")
        img.thumbnail((1200, 1200))
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, "JPEG", quality=85, optimize=True)
        return path
    except Exception as exc:  # no photo is not a reason to stop publishing
        log.warning("photo download failed (%s): %s", url, exc)
        return None
