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
_FLAG_TEMPLATES = {"прапор", "прапорець", "прапортекст", "flag", "flagicon", "flagcountry", "країна", "прапор країни"}
_FLAG_CODES = {"UNO": "ООН", "UN": "ООН", "UKR": "Україна", "EU": "ЄС", "USA": "США", "POL": "Польща", "GBR": "Велика Британія"}
_ARTIFACTS = re.compile(r"\[(?:[a-z]{2,3}|ru|en|de|fr)\]")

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
    text = _ARTIFACTS.sub("", text or "")
    text = re.sub(r"\(\s*дата за (?:н|ст)\.\s*ст\.\s*\)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"([(«])\s+", r"\1", text)
    text = text.replace(" ,", ",").strip(" ;,–—-")
    return text.strip()


def cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def is_yearish_title(title: str) -> bool:
    return bool(_YEARISH.match(title.strip()))


def wiki_url(lang: str, title: str) -> str:
    return Page.article_url(title, lang)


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
        raw_name = str(tpl.name).strip()
        if name in _FLAG_TEMPLATES:
            if positional:
                flags.append(mwp.parse(positional[0]).strip_code().strip())
        elif re.fullmatch(r"[A-Z]{2,3}", raw_name) and not positional:
            flags.append(_FLAG_CODES.get(raw_name, raw_name))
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
            if country:
                text = text.lstrip(" :—–-").strip()
                if text.startswith(country):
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
            facts.append(Fact(kind="holiday", text=cap(text), pages=pages[:3], group=fact_group))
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
        facts.append(Fact(kind=kind, text=cap(clean_text(rest).rstrip(".")), year=year, pages=pages[:3]))
    return dedupe(facts)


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


def _holiday_from_text(text: str) -> tuple[str, str]:
    """'ООН: Міжнародний день мігрантів' -> ('international', 'Міжнародний день мігрантів');
    'Нігер: День Республіки' -> ('country:Нігер', 'Нігер: День Республіки')."""
    m = re.match(r"^([A-ZА-ЯІЇЄҐ][^:]{1,40}?)\s*:\s*(.+)$", text)
    if not m or len(m.group(1).split()) > 4:
        return "", text
    country, rest = m.group(1).strip(), m.group(2).strip()
    if country == "ООН":
        return "international", cap(rest)
    if country == "Україна":
        return "ukraine", cap(rest)
    return f"country:{country}", f"{country}: {cap(rest)}"


_RELIGIOUS = re.compile(
    r"^(пам.ять|свято|собор|різдво|успіння|покрова|введення|стрітення|преображення|воздвиження|день святого|день святої)"
    r"|святих|святого|святої|святителя|преподобн|мученик|мучениц|богородиц|апостол",
    re.IGNORECASE,
)


def _stems(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-zа-яіїєґ']{4,}", text.lower().replace("’", "'"))}


def _same_fact(a: Fact, b: Fact) -> bool:
    if a.kind != b.kind or a.year is None or b.year is None:
        return False
    if a.kind in ("birth", "death") and abs(a.year - b.year) <= 1 and a.main_page and b.main_page \
            and a.main_page.title == b.main_page.title:
        return True  # the same person; Wikipedia pages sometimes disagree on the year by one
    if a.year != b.year:
        return False
    titles_a = {p.title for p in a.pages}
    if titles_a & {p.title for p in b.pages}:
        return True
    sa, sb = _stems(a.text), _stems(b.text)
    return bool(sa and sb) and len(sa & sb) / min(len(sa), len(sb)) >= 0.3


def dedupe(facts: list[Fact]) -> list[Fact]:
    """Merge the same event told twice (the feed mixes the date article with «selected» items)."""
    result: list[Fact] = []
    for f in facts:
        twin = next((r for r in result if f.kind != "holiday" and _same_fact(r, f)), None)
        if twin is None:
            result.append(f)
            continue
        if f.selected and not twin.selected:  # curated wording and richer pages win
            twin.text, twin.pages = f.text, f.pages or twin.pages
        twin.selected = twin.selected or f.selected
    return result


_BOLD_BIRTHS = re.compile(r"^'''\s*Народил\w*\s*'''\s*$", re.M)
_BOLD_DEATHS = re.compile(r"^'''\s*Помер\w*\s*'''\s*$", re.M)


def parse_selected_wikitext(wikitext: str, lang: str = "uk") -> list[Fact]:
    """«Вікіпедія:Проєкт:Цей день в історії/18 грудня» — editors' picks for the day.

    Events come first, then bold «Народилися» / «Померли» markers start the other lists.
    """
    text = _BOLD_BIRTHS.sub("== Народились ==", wikitext)
    text = _BOLD_DEATHS.sub("== Померли ==", text)
    facts = parse_date_wikitext("== Події ==\n" + text, lang)
    for f in facts:
        f.selected = True
    return [f for f in facts if f.kind != "holiday"]


def merge_selected(facts: list[Fact], selected: list[Fact]) -> list[Fact]:
    """Mark the editors' picks in the full list (curated wording wins); add the missing ones."""
    for s in selected:
        twin = next((f for f in facts if _same_fact(f, s)), None)
        if twin is None:
            facts.append(s)
            continue
        twin.selected = True
        if twin.year == s.year:  # keep text and year consistent when the pages disagree
            twin.text = s.text
            twin.pages = s.pages or twin.pages
    return facts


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
                text=cap(text.rstrip(".;")),
                year=entry.get("year") if kind != "holiday" else None,
                pages=pages[:3],
                selected=text in selected_texts,
            )
            if kind == "holiday":
                fact.group, fact.text = _holiday_from_text(fact.text)
                if not fact.group and _RELIGIOUS.search(fact.text):
                    fact.group = "religious"
                fact.pages = [pg for pg in fact.pages if pg.title not in ("Організація Об'єднаних Націй", "Україна")]
            seen.add(text)
            facts.append(fact)
    for entry in data.get("selected", []) or []:  # selected items missing from "events"
        text = clean_text(entry.get("text", ""))
        if text and text not in seen:
            pages = [p for p in (_page_from_summary(x, lang) for x in entry.get("pages", []) or []) if p]
            facts.append(Fact(kind="event", text=cap(text.rstrip(".;")), year=entry.get("year"), pages=pages[:3], selected=True))
    return dedupe(facts)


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
    MIN_INTERVAL = 1.0  # seconds between requests: Wikimedia rate-limits busy clients

    def _get_json(self, url: str, params: dict | None = None) -> dict:
        wait = self.MIN_INTERVAL - (time.monotonic() - getattr(self, "_last_request", 0.0))
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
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

    def fetch_selected(self, key: str) -> list[Fact]:
        title = f"Вікіпедія:Проєкт:Цей день в історії/{human_key(key)}"
        data = self._get_json(
            f"https://{self.lang}.wikipedia.org/w/api.php",
            {"action": "parse", "page": title, "prop": "wikitext", "format": "json", "formatversion": "2", "redirects": "1"},
        )
        if "error" in data:
            raise WikiError(str(data["error"]))
        return parse_selected_wikitext(data["parse"]["wikitext"], self.lang)

    def enrich(self, facts: list[Fact]) -> None:
        """Add description, thumbnail and article size for each fact's main page (≤100 titles, births first)."""
        ordered = [f for f in facts if f.kind == "birth"] + [f for f in facts if f.kind == "event"]
        titles = list(dict.fromkeys(f.main_page.title for f in ordered if f.main_page))[:100]
        info: dict[str, dict] = {}
        for i in range(0, len(titles), 50):
            chunk = titles[i : i + 50]
            try:
                data = self._get_json(
                    f"https://{self.lang}.wikipedia.org/w/api.php",
                    {
                        "action": "query", "format": "json", "formatversion": "2", "redirects": "1",
                        "prop": "info|description|pageimages", "inprop": "url",
                        "piprop": "thumbnail|name", "pithumbsize": "800", "pilicense": "free", "titles": "|".join(chunk),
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
        for f in facts:
            page = f.main_page
            if not page or page.title not in info:
                continue
            p = info[page.title]
            page.url = p.get("fullurl") or page.url
            page.desc = page.desc or (p.get("description") or "")
            page.thumb = page.thumb or ((p.get("thumbnail") or {}).get("source") or "")
            page.image = page.image or (p.get("pageimage") or "")
            size = int(p.get("length") or 0)
            # article size in bytes -> comparable 0..~3000 scale (log), kept in xlen
            page.xlen = max(page.xlen, int(300 * math.log2(1 + size / 1000))) if size else page.xlen

    def fetch(self, key: str, now: datetime) -> list[Fact]:
        """Light MediaWiki API first (date article + editors' picks); the heavy REST feed is a fallback."""
        errors = []
        facts: list[Fact] = []
        source = ""
        for name, method in (("wikitext", self.fetch_wikitext), ("feed", self.fetch_feed)):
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
        if source == "wikitext":
            try:
                facts = merge_selected(facts, self.fetch_selected(key))
            except (WikiError, requests.RequestException, ValueError, KeyError) as exc:
                log.info("no editors' picks for %s: %s", key, exc)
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
