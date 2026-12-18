"""Facts for a calendar day from Ukrainian Wikipedia.

Primary source: the REST "on this day" feed. Fallback: our own parser of the
date article wikitext (e.g. «18 грудня»). Afterwards every main article is
enriched (description, thumbnail, article size) with one batched API call,
and the normalized result is cached in data/wiki/MM-DD.json.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import mwparserfromhell as mwp
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..config import env
from ..dates import human_key, key_parts
from ..models import Fact, Page

log = logging.getLogger(__name__)

MAX_PER_KIND = {"event": 120, "birth": 120, "death": 60, "holiday": 80}

_YEARISH = re.compile(
    r"^(\d{1,4}(\s*(рік|року|р\.))?(\s*до\s*н\.\s*е\.)?|[IVXLC]+\s+століття.*|\d{1,4}-ті( роки)?|\d{1,2}\s+\w+|\d{1,4} у .+|\d{1,4}-\d{1,4}.*)$",
    re.IGNORECASE,
)
_NAMESPACE = re.compile(r"^:?(файл|file|зображення|image|категорія|category|шаблон|template|вікіпедія|wikipedia|портал|portal)\s*:", re.I)
_TEXT_TEMPLATES_2ND = {"не перекладено", "нп", "iw", "ill", "interlanguage link", "translated", "не перекладено2"}
_TEXT_TEMPLATES_1ST = {"nowrap", "nobr", "без розриву", "comment", "abbr", "s", "sub", "sup", "small", "smaller", "nbsp", "w", "якщо"}
_FLAG_TEMPLATES = {"прапор", "прапорець", "flag", "flagicon", "flagcountry", "країна", "прапор країни"}

SECTION_STEMS = [  # (stem of a level-2 heading, kind)
    ("свят", "holiday"),
    ("поді", "event"),
    ("народ", "birth"),
    ("помер", "death"),
]
HOLIDAY_GROUPS = [  # (stem of a level-3 heading inside the holidays section, group)
    ("міжнарод", "international"), ("всесвіт", "international"),
    ("національ", "national"), ("державн", "national"),
    ("професій", "professional"),
    ("релігій", "religious"), ("церков", "religious"), ("християн", "religious"),
    ("народн", "folk"),
]


class WikiError(RuntimeError):
    pass


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=4, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=("GET",))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    repo = env("GITHUB_REPOSITORY")
    contact = f"https://github.com/{repo}" if repo else "https://github.com/"
    s.headers["User-Agent"] = f"dayfacts/1.0 (this-day-in-history site; +{contact})"
    s.headers["Accept"] = "application/json"
    return s


# ─── Text helpers ──────────────────────────────────────────────────────────

def clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"([(«])\s+", r"\1", text)
    text = text.replace(" ,", ",").strip(" ;,–—-")
    return text.strip()


def is_yearish_title(title: str) -> bool:
    return bool(_YEARISH.match(title.strip()))


def wiki_url(lang: str, title: str) -> str:
    return f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"


_YEAR_PREFIX = re.compile(
    r"^(?P<year>\d{1,4})(?:\s*(?:рік|року|р\.))?(?P<bc>\s*до\s*н\.\s*е\.)?\s*(?:[—–-]+|:)\s*(?P<rest>.*)$"
)


_YEAR_ONLY = re.compile(r"^(?P<year>\d{1,4})(?:\s*(?:рік|року|р\.))?(?P<bc>\s*до\s*н\.\s*е\.)?\s*[—–:-]*\s*$")


def split_year(text: str) -> tuple[int | None, str]:
    """'1865 — Подія' -> (1865, 'Подія'); '1918:' -> (1918, ''); 'Подія' -> (None, 'Подія')."""
    m = _YEAR_ONLY.match(text.strip())
    if m:
        year = int(m.group("year"))
        return (-year if m.group("bc") else year), ""
    m = _YEAR_PREFIX.match(text.strip())
    if not m:
        return None, text.strip()
    year = int(m.group("year"))
    if m.group("bc"):
        year = -year
    return year, m.group("rest").strip()


# ─── Wikitext parsing ──────────────────────────────────────────────────────

def _render_line(raw: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """Wikitext of one list line -> (plain text, links [(title, shown)], flag countries)."""
    raw = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    code = mwp.parse(raw)
    flags: list[str] = []
    for tpl in code.filter_templates(recursive=False):
        name = str(tpl.name).strip().lower()
        positional = [str(p.value).strip() for p in tpl.params if not p.showkey]
        replacement = ""
        if name in _FLAG_TEMPLATES:
            if positional:
                flags.append(mwp.parse(positional[0]).strip_code().strip())
        elif name in _TEXT_TEMPLATES_2ND:
            replacement = positional[1] if len(positional) > 1 and positional[1] else (positional[0] if positional else "")
        elif name in _TEXT_TEMPLATES_1ST or name.startswith("lang-"):
            replacement = positional[-1] if name.startswith("lang-") and positional else (positional[0] if positional else "")
        try:
            code.replace(tpl, replacement)
        except ValueError:
            pass
    links: list[tuple[str, str]] = []
    for wl in code.filter_wikilinks():
        title = str(wl.title).strip()
        if _NAMESPACE.match(title):
            try:
                code.remove(wl)
            except ValueError:
                pass
            continue
        title = title.split("#")[0].strip()
        shown = mwp.parse(str(wl.text)).strip_code().strip() if wl.text else title
        if title:
            links.append((title[0].upper() + title[1:], shown))
    plain = code.strip_code(normalize=True, collapse=True)
    plain = plain.replace("'''", "").replace("''", "")
    return clean_text(plain), links, flags


def parse_date_wikitext(wikitext: str, lang: str = "uk") -> list[Fact]:
    """Parse a date article («18 грудня») into facts.

    Handles nested lists: "* [[1918]]:" followed by "** event" items, and
    holiday lists grouped by country ("* {{Прапор|Україна}} Україна:" + "** День ...").
    """
    facts: list[Fact] = []
    kind: str | None = None
    group = ""
    parent_year: int | None = None
    parent_country = ""
    heading = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$")
    item = re.compile(r"^([*#]+)\s*(.*)$")
    for line in wikitext.splitlines():
        line = line.rstrip()
        h = heading.match(line)
        if h:
            level = len(h.group(1))
            title = mwp.parse(h.group(2)).strip_code().strip().lower()
            if level == 2:
                kind = next((k for stem, k in SECTION_STEMS if title.startswith(stem)), None)
                group = ""
            elif kind == "holiday":
                group = next((g for stem, g in HOLIDAY_GROUPS if stem in title), title)
            parent_year, parent_country = None, ""
            continue
        if not kind:
            continue
        m = item.match(line)
        if not m:
            continue
        depth = len(m.group(1))
        text, links, flags = _render_line(m.group(2))
        if not text and not flags:
            continue

        if kind == "holiday":
            country = flags[0] if flags else ""
            if country and text.startswith(country):
                text = text[len(country):].lstrip(" :—–-").strip()
            elif not country:
                mc = re.match(r"^(Україна|ООН)\s*(?:[:—–-]\s*(.*))?$", text)
                if mc:
                    country, text = mc.group(1), (mc.group(2) or "").strip()
            if depth == 1:
                parent_country = country
            elif not country:
                country = parent_country
            text = clean_text(text).rstrip(".")
            if len(text) < 4:
                continue
            if country == "Україна":
                fact_group = "ukraine"
            elif country == "ООН":
                fact_group = "international"
            elif country:
                fact_group = f"country:{country}"
                text = f"{country}: {text}"
            else:
                fact_group = group
            pages = [
                Page(title=t, url=wiki_url(lang, t))
                for t, _shown in links
                if not is_yearish_title(t) and t not in (country, "Україна")
            ]
            facts.append(Fact(kind="holiday", text=text, pages=pages[:3], group=fact_group))
            continue

        year, rest = split_year(text)
        if depth == 1:
            parent_year = year
            if year is not None and not rest:
                continue  # "* [[1918]]:" — the events follow as "**" items
        elif year is None:
            year = parent_year
        if year is None or len(rest) < 4:
            continue
        pages = [Page(title=t, url=wiki_url(lang, t)) for t, _shown in links if not is_yearish_title(t)]
        facts.append(Fact(kind=kind, text=clean_text(rest).rstrip("."), year=year, pages=pages[:3]))
    return facts


# ─── REST feed parsing ─────────────────────────────────────────────────────

def _page_from_summary(p: dict, lang: str) -> Page | None:
    title = (p.get("titles") or {}).get("normalized") or p.get("normalizedtitle") or p.get("title", "")
    title = title.replace("_", " ").strip()
    if not title or is_yearish_title(title):
        return None
    url = ((p.get("content_urls") or {}).get("desktop") or {}).get("page") or wiki_url(lang, title)
    return Page(
        title=title,
        url=url,
        desc=(p.get("description") or "").strip(),
        thumb=((p.get("thumbnail") or {}).get("source") or ""),
        xlen=len(p.get("extract") or ""),
    )


def parse_feed(data: dict, lang: str = "uk") -> list[Fact]:
    facts: list[Fact] = []
    selected_texts = {clean_text(e.get("text", "")) for e in data.get("selected", []) or []}
    mapping = {"events": "event", "births": "birth", "deaths": "death", "holidays": "holiday"}
    seen: set[str] = set()
    for key, kind in mapping.items():
        for entry in data.get(key, []) or []:
            text = clean_text(entry.get("text", ""))
            if not text:
                continue
            pages = [p for p in (_page_from_summary(x, lang) for x in entry.get("pages", []) or []) if p]
            fact = Fact(
                kind=kind,
                text=text.rstrip("."),
                year=entry.get("year") if kind != "holiday" else None,
                pages=pages[:3],
                selected=text in selected_texts,
            )
            if kind == "holiday":
                m_country = re.match(r"^(Україна)\s*[:—–-]\s*(.+)$", text)
                if m_country:
                    fact.group, fact.text = "ukraine", m_country.group(2).rstrip(".")
            seen.add(text)
            facts.append(fact)
    for entry in data.get("selected", []) or []:  # selected items missing from "events"
        text = clean_text(entry.get("text", ""))
        if text and text not in seen:
            pages = [p for p in (_page_from_summary(x, lang) for x in entry.get("pages", []) or []) if p]
            facts.append(Fact(kind="event", text=text.rstrip("."), year=entry.get("year"), pages=pages[:3], selected=True))
    return facts


# ─── Fetching ──────────────────────────────────────────────────────────────

class WikipediaSource:
    def __init__(self, cache_dir: Path, lang: str = "uk", refresh_days: int = 90, session: requests.Session | None = None):
        self.cache_dir = Path(cache_dir)
        self.lang = lang
        self.refresh_days = refresh_days
        self.http = session or _session()

    # cache -------------------------------------------------------------
    def cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def load_cached(self, key: str) -> dict | None:
        path = self.cache_path(key)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def is_fresh(self, key: str, now: datetime) -> bool:
        cached = self.load_cached(key)
        if not cached:
            return False
        try:
            fetched = datetime.fromisoformat(cached["fetched"])
        except (KeyError, ValueError):
            return False
        if fetched.tzinfo is None and now.tzinfo is not None:
            fetched = fetched.replace(tzinfo=now.tzinfo)
        return now - fetched < timedelta(days=self.refresh_days)

    def facts(self, key: str) -> list[Fact]:
        cached = self.load_cached(key)
        return [Fact.from_dict(f) for f in cached.get("facts", [])] if cached else []

    # network -----------------------------------------------------------
    def _get_json(self, url: str, params: dict | None = None) -> dict:
        resp = self.http.get(url, params=params, timeout=30)
        if resp.status_code != 200:
            raise WikiError(f"HTTP {resp.status_code} for {resp.url}")
        return resp.json()

    def fetch_feed(self, key: str) -> list[Fact]:
        month, day = key_parts(key)
        url = f"https://{self.lang}.wikipedia.org/api/rest_v1/feed/onthisday/all/{month:02d}/{day:02d}"
        return parse_feed(self._get_json(url), self.lang)

    def fetch_wikitext(self, key: str) -> list[Fact]:
        title = human_key(key)  # «18 грудня» — the date article on uk.wikipedia
        data = self._get_json(
            f"https://{self.lang}.wikipedia.org/w/api.php",
            {"action": "parse", "page": title, "prop": "wikitext", "format": "json", "formatversion": "2", "redirects": "1"},
        )
        if "error" in data:
            raise WikiError(str(data["error"]))
        return parse_date_wikitext(data["parse"]["wikitext"], self.lang)

    def enrich(self, facts: list[Fact]) -> None:
        """Add description, thumbnail and article size for each fact's main page."""
        titles = sorted({f.main_page.title for f in facts if f.main_page})
        info: dict[str, dict] = {}
        for i in range(0, len(titles), 50):
            chunk = titles[i : i + 50]
            try:
                data = self._get_json(
                    f"https://{self.lang}.wikipedia.org/w/api.php",
                    {
                        "action": "query", "format": "json", "formatversion": "2", "redirects": "1",
                        "prop": "info|description|pageimages", "inprop": "url",
                        "piprop": "thumbnail", "pithumbsize": "400", "titles": "|".join(chunk),
                    },
                )
            except (WikiError, requests.RequestException, ValueError) as exc:
                log.warning("enrich failed: %s", exc)
                return
            query = data.get("query", {})
            alias: dict[str, str] = {}
            for step in (query.get("normalized", []) or []) + (query.get("redirects", []) or []):
                alias[step["from"]] = step["to"]
            by_title = {p.get("title"): p for p in query.get("pages", []) if not p.get("missing")}
            for t in chunk:
                target = t
                for _ in range(3):
                    target = alias.get(target, target)
                if target in by_title:
                    info[t] = by_title[target]
            time.sleep(0.2)
        for f in facts:
            page = f.main_page
            if not page or page.title not in info:
                continue
            p = info[page.title]
            page.url = p.get("fullurl") or page.url
            page.desc = page.desc or (p.get("description") or "")
            page.thumb = page.thumb or ((p.get("thumbnail") or {}).get("source") or "")
            size = int(p.get("length") or 0)
            # article size in bytes -> comparable 0..~3000 scale (log), kept in xlen
            page.xlen = max(page.xlen, int(300 * math.log2(1 + size / 1000))) if size else page.xlen

    def fetch(self, key: str, now: datetime) -> list[Fact]:
        errors = []
        facts: list[Fact] = []
        source = ""
        for name, method in (("feed", self.fetch_feed), ("wikitext", self.fetch_wikitext)):
            try:
                facts = method(key)
            except (WikiError, requests.RequestException, ValueError, KeyError) as exc:
                errors.append(f"{name}: {exc}")
                continue
            if sum(1 for f in facts if f.kind in ("event", "birth")) >= 5:
                source = name
                break
        if not source:
            raise WikiError(f"{key}: no data ({'; '.join(errors) or 'empty'})")
        self.enrich(facts)
        trimmed: list[Fact] = []
        for kind, limit in MAX_PER_KIND.items():
            items = [f for f in facts if f.kind == kind]
            if len(items) > limit:
                keep = sorted(items, key=lambda f: (f.selected, f.main_page.xlen if f.main_page else 0), reverse=True)[:limit]
                keep_ids = {id(f) for f in keep}
                items = [f for f in items if id(f) in keep_ids]
            trimmed.extend(items)
        payload = {
            "key": key,
            "lang": self.lang,
            "source": source,
            "fetched": now.isoformat(timespec="seconds"),
            "facts": [f.to_dict() for f in trimmed],
        }
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.cache_path(key).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return trimmed

    def ensure(self, key: str, now: datetime) -> list[Fact]:
        """Cached facts, refreshed when stale; falls back to stale cache on network errors."""
        if self.is_fresh(key, now):
            return self.facts(key)
        try:
            return self.fetch(key, now)
        except (WikiError, requests.RequestException) as exc:
            log.warning("Wikipedia fetch failed for %s: %s", key, exc)
            return self.facts(key)
