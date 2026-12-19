"""Scoring and selecting the most interesting facts of a day.

The score favours what a Ukrainian audience is most likely to enjoy:
anything about Ukraine, inventions and science, culture, round anniversaries
and well-known people; it pushes down tragedies and (configurable) topics to avoid.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .calendar import Observance
from .dates import anniversary_weight
from .models import Fact

UA = [
    r"україн", r"\bкиїв", r"\bкиєв", r"львів", r"харків", r"одес", r"\bдніпр", r"запоріж", r"запорозьк",
    r"чернігів", r"полтав", r"житомир", r"вінниц", r"черкас", r"херсон", r"\bмиколаїв(\b|ськ)", r"\bмиколаєв", r"луцьк", r"тернопіл",
    r"хмельниц", r"чернівц", r"ужгород", r"закарпат", r"франківськ", r"кропивницьк", r"\bкрим(у|ом|і|ськ\w*)?\b", r"донецьк",
    r"луганськ", r"\bгалич", r"волин", r"буковин", r"поділл", r"козак", r"козацьк", r"гетьман", r"\bсіч\b",
    r"січов", r"\bрусь\b", r"\bрусі\b", r"шевченк", r"грушевськ", r"мазеп", r"сковород", r"петлюр", r"\bунр\b",
    r"\bзунр\b", r"\bурср\b", r"\bоун\b", r"\bупа\b", r"\bзсу\b", r"чорнобил", r"голодомор", r"майдан", r"кобзар", r"\bусс\b",
    r"біл\w+ церкв", r"крив\w+ (ріг|рог|роз)", r"маріупол", r"кременчу", r"мелітопол", r"бердянськ", r"нікопол", r"краматорськ",
    r"слов.янськ", r"\bумань", r"\bумані", r"кам.янець-поділ", r"мукачев", r"\bхуст", r"берегов", r"дрогобич",
    r"коломи", r"ніжин", r"\bострог", r"батурин", r"чигирин", r"глухів", r"переяслав", r"\bканів", r"карпат", r"дністр",
]
SCIENCE = [
    r"винай", r"винахід", r"винахідни", r"відкри(в|ла|ли|ття)\b", r"патент", r"вперше", r"уперше",
    r"перш\w* (у|в) світі", r"перш\w* в історії", r"запуск", r"запущен", r"супутник", r"космі?ч", r"космонавт", r"астронавт",
    r"ракет", r"комп.ютер", r"інтернет", r"\bweb\b", r"телефон", r"радіо", r"телевіз", r"телебач", r"електри",
    r"автомоб", r"літак", r"авіац", r"нобелівськ", r"науков", r"вчен", r"учен", r"фізик", r"хімік", r"математик",
    r"астроном", r"інженер", r"конструктор", r"програм", r"рекорд", r"технолог", r"біолог", r"медицин", r"вакцин",
]
CULTURE = [
    r"прем.єр", r"фільм", r"роман\b", r"оповідан", r"\bопер[аиу]\b", r"балет", r"альбом", r"пісн", r"художни",
    r"\bпоет", r"поетес", r"письменни", r"композитор", r"актор", r"акторк", r"актрис", r"режисер", r"співа",
    r"музикант", r"скульптор", r"архітектор", r"театр", r"музе[йю]", r"книг", r"опублікова", r"вийш(ов|ла|ло)",
    r"мульт", r"кіно", r"футбол", r"олімпій", r"чемпіон", r"спортсмен",
]
GRIM = [
    r"вбит", r"убит", r"вбив", r"загину", r"загибел", r"загинул", r"катастроф", r"теракт", r"розстріл", r"страт",
    r"аварі", r"землетрус", r"бомбард", r"обстріл", r"геноцид", r"епідемі", r"пожеж", r"потону", r"вибух",
    r"самогуб", r"вбивств", r"різанин", r"репрес", r"повстання придушен", r"полон", r"окупува",
]


def _compile(words: list[str]) -> re.Pattern | None:
    words = [w for w in words if w]
    if not words:
        return None
    return re.compile("|".join(f"(?:{w})" for w in words), re.IGNORECASE)


class ContentFilter:
    """Removes unwanted facts completely (posts, AI candidates, website).

    A fact is blocked when its text, article title or description contains a word that
    starts with one of block_words. With keep_if_ukraine, facts about Ukraine stay
    (e.g. the Russian invasion, the Holodomor, repressions against Ukrainians).
    """

    def __init__(self, block_words: list[str] | None = None, keep_if_ukraine: bool = True):
        words = [w.strip().lower() for w in block_words or [] if str(w).strip()]
        self.block = re.compile("|".join(r"\b" + re.escape(w) for w in words), re.IGNORECASE) if words else None
        self.ua = _compile(UA)
        self.keep_if_ukraine = keep_if_ukraine

    def blocked(self, fact: Fact) -> bool:
        if not self.block:
            return False
        parts = [fact.text] + [p.title for p in fact.pages] + [p.desc for p in fact.pages]
        haystack = " ".join(parts).lower()
        if not self.block.search(haystack):
            return False
        # the exception looks at the fact itself, not at the article description
        return not (self.keep_if_ukraine and self.ua.search(fact.text.lower()))

    def apply(self, facts: list[Fact]) -> list[Fact]:
        return [f for f in facts if not self.blocked(f)]

    @classmethod
    def from_config(cls, cfg) -> "ContentFilter":
        return cls(cfg.get("content.block_words", []), bool(cfg.get("content.block_keep_ukraine", True)))


@dataclass
class Scored:
    fact: Fact
    score: float
    tags: set[str] = field(default_factory=set)
    years_ago: int | None = None


class Scorer:
    def __init__(self, prefer_words: list[str] | None = None, avoid_words: list[str] | None = None):
        self.ua = _compile(UA)
        self.science = _compile(SCIENCE)
        self.culture = _compile(CULTURE)
        self.grim = _compile(GRIM)
        self.prefer = _compile([re.escape(w.lower()) for w in prefer_words or []])
        self.avoid = _compile([re.escape(w.lower()) for w in avoid_words or []])

    def tags_for(self, text: str) -> set[str]:
        tags = set()
        if self.ua.search(text):
            tags.add("ukraine")
        if self.science.search(text):
            tags.add("science")
        if self.culture.search(text):
            tags.add("culture")
        if self.grim.search(text):
            tags.add("grim")
        if self.avoid and self.avoid.search(text):
            tags.add("avoid")
        if self.prefer and self.prefer.search(text):
            tags.add("prefer")
        return tags

    def score(self, fact: Fact, on: date) -> Scored:
        page = fact.main_page
        haystack = " ".join([fact.text, page.title if page else "", page.desc if page else ""]).lower()
        tags = self.tags_for(haystack)
        base = {"event": 1.0, "birth": 1.0, "death": 0.2, "holiday": 1.0}.get(fact.kind, 0.5)
        s = base
        if "ukraine" in tags:
            s += 3.0
        if "science" in tags:
            s += 1.6
        if "culture" in tags:
            s += 0.9
        if "prefer" in tags:
            s += 2.0
        if "grim" in tags:
            s -= 1.6
        if "avoid" in tags and "ukraine" not in tags:
            s -= 2.5
        elif "avoid" in tags:
            s -= 1.0
        if fact.selected:
            s += 1.5
        years_ago = None
        if fact.year is not None and fact.year <= on.year:
            years_ago = on.year - fact.year
            s += anniversary_weight(years_ago)
            if years_ago < 3:
                s -= 0.8  # too recent to be "history"
        if page:
            if page.thumb:
                s += 0.4
            if page.desc:
                s += 0.2
            s += min(page.xlen, 3000) / 1500  # popularity proxy, up to +2
        n = len(fact.text)
        if n < 25:
            s -= 0.6
        elif n > 260:
            s -= 0.5
        return Scored(fact=fact, score=round(s, 3), tags=tags, years_ago=years_ago)


@dataclass
class Selection:
    on: date
    holidays: list[Observance | Fact]
    events: list[Scored]
    births: list[Scored]
    deaths: list[Scored]
    featured: Scored | None  # «факт дня»
    candidates: list[Scored]  # wider pool for the AI writer


def _normalize_title(text: str) -> set[str]:
    words = re.findall(r"[a-zа-яіїєґ0-9']+", text.lower().replace("’", "'"))
    stop = {"день", "і", "й", "та", "в", "у", "на", "з", "із", "до", "за", "of", "the"}
    return {w[:6] for w in words if w not in stop}


def same_holiday(a: str, b: str) -> bool:
    ta, tb = _normalize_title(a), _normalize_title(b)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    return inter / min(len(ta), len(tb)) >= 0.75


def merge_holidays(observances: list[Observance], wiki_holidays: list[Fact]) -> list[Observance | Fact]:
    """Curated observances first, then Wikipedia holidays relevant to Ukraine/the world (no duplicates)."""
    merged: list[Observance | Fact] = list(observances)
    titles = [o.title for o in observances]
    for h in wiki_holidays:
        if h.group.startswith("country:") or h.group in ("religious", "national", "professional"):
            continue  # other countries' days, saints' commemorations: website only
        if any(same_holiday(h.text, t) for t in titles):
            continue
        merged.append(h)
        titles.append(h.text)
    return merged


def _diverse(items: list[Scored], k: int, min_gap_years: int = 15) -> list[Scored]:
    chosen: list[Scored] = []
    for it in items:
        if len(chosen) >= k:
            break
        if it.score < 0.5:
            continue
        if any(c.fact.year is not None and it.fact.year is not None and abs(c.fact.year - it.fact.year) < min_gap_years
               and (c.fact.main_page and it.fact.main_page and c.fact.main_page.title == it.fact.main_page.title)
               for c in chosen):
            continue
        if any(same_holiday(c.fact.text, it.fact.text) for c in chosen):
            continue
        chosen.append(it)
    return chosen


def fame(f: Fact) -> float:
    """How widely known a fact is, without any preference for Ukraine: the size of the
    Wikipedia article, the editors' picks and whether the article has an illustration."""
    page = f.main_page
    score = 2.5 if f.selected else 0.0
    if page:
        score += min(page.xlen, 3000) / 600 + (0.7 if page.thumb else 0) + (0.2 if page.desc else 0)
    return score


def _world_first(items: list[Scored], k: int) -> list[Scored]:
    """The best-known non-Ukrainian facts (no tragedies or topics to avoid)."""
    pool = [s for s in items if "ukraine" not in s.tags and "grim" not in s.tags and "avoid" not in s.tags]
    pool.sort(key=lambda s: fame(s.fact) + 0.2 * s.score, reverse=True)
    return _diverse(pool, k)


def _ukraine_first(items: list[Scored], k: int, taken: list[Scored]) -> list[Scored]:
    pool = [s for s in items if "ukraine" in s.tags and s not in taken]
    pool.sort(key=lambda s: s.score + 0.3 * fame(s.fact), reverse=True)
    return _diverse(pool, k)


def select(
    on: date,
    facts: list[Fact],
    observances: list[Observance],
    scorer: Scorer,
    holidays_max: int = 4,
    events_world: int = 2,
    events_ukraine: int = 2,
    births_world: int = 1,
    births_ukraine: int = 1,
    include_deaths: bool = False,
    exclude_ids: set[str] | None = None,
) -> Selection:
    """Posts follow the same order as the website: the best-known in the world first,
    then what concerns Ukraine. If one group is short, the other fills the gap."""
    exclude_ids = exclude_ids or set()
    scored = [scorer.score(f, on) for f in facts if f.kind != "holiday" and f.id not in exclude_ids]
    scored.sort(key=lambda s: s.score, reverse=True)
    events = [s for s in scored if s.fact.kind == "event"]
    births = [s for s in scored if s.fact.kind == "birth"]
    deaths = [s for s in scored if s.fact.kind == "death"]

    def pick(items: list[Scored], n_world: int, n_ua: int) -> list[Scored]:
        world = _world_first(items, n_world)
        ukraine = _ukraine_first(items, n_ua, world)
        if len(ukraine) < n_ua:  # not enough about Ukraine today: more world facts
            world = _world_first(items, n_world + n_ua - len(ukraine))
        elif len(world) < n_world:
            ukraine = _ukraine_first(items, n_ua + n_world - len(world), world)
        return world + ukraine

    chosen_events = pick(events, events_world, events_ukraine)
    chosen_births = pick(births, births_world, births_ukraine)
    chosen_deaths = _diverse(deaths, 2) if include_deaths else []

    wiki_holidays = [f for f in facts if f.kind == "holiday"]
    holidays = merge_holidays(observances, wiki_holidays)[:holidays_max]

    pool = chosen_events + chosen_births
    world_pool = [s for s in pool if "ukraine" not in s.tags]
    def has_photo(s: Scored) -> float:
        from .photos import usable
        return 1.5 if usable(s.fact.main_page) else 0.0

    featured = max(world_pool or pool, key=lambda s: fame(s.fact) + 0.2 * s.score + has_photo(s), default=None)

    def shortlist(items: list[Scored], n: int) -> list[Scored]:
        by_fame = sorted((s for s in items if "ukraine" not in s.tags), key=lambda s: fame(s.fact), reverse=True)[:n]
        ua = [s for s in items if "ukraine" in s.tags][:n]
        return by_fame + ua

    candidates = shortlist(events, 15) + shortlist(births, 10) + (deaths[:6] if include_deaths else [])
    return Selection(
        on=on,
        holidays=holidays,
        events=chosen_events,
        births=chosen_births,
        deaths=chosen_deaths,
        featured=featured,
        candidates=candidates,
    )
