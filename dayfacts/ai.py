"""Optional AI writer: Claude picks and rewrites the facts; every fact is checked against the input.

Works only when ANTHROPIC_API_KEY is set. Any problem (no key, API error, refusal,
invalid output) returns None and the caller falls back to the template writer.
"""
from __future__ import annotations

import json
import logging
import re

from .calendar import Observance
from .compose import Draft, Item, capitalize, date_hashtag, holiday_line
from .config import Config, env
from .dates import human_day, human_full
from .models import Fact
from .photos import photo_of
from .select import Selection, fame

log = logging.getLogger(__name__)

_ITEM = {
    "type": "object",
    "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
    "required": ["id", "text"],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {
        "lead": _ITEM,
        "holiday_ids": {"type": "array", "items": {"type": "string"}},
        "events": {"type": "array", "items": _ITEM},
        "births": {"type": "array", "items": _ITEM},
        "teaser": {"type": "string"},
        "extra_hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["lead", "holiday_ids", "events", "births", "teaser", "extra_hashtags"],
    "additionalProperties": False,
}


def build_payload(sel: Selection, cfg: Config, avoid_ids: set[str] | None = None) -> tuple[dict, dict[str, Fact], dict[str, Observance | Fact]]:
    facts_by_id: dict[str, Fact] = {}
    candidates = []
    for s in sel.candidates:
        f = s.fact
        if avoid_ids and f.id in avoid_ids:
            continue
        facts_by_id[f.id] = f
        page = f.main_page
        candidates.append({
            "id": f.id,
            "kind": f.kind,
            "year": f.year,
            "years_ago": s.years_ago,
            "text": f.text,
            "article": page.title if page else "",
            "about": page.desc if page else "",
            "ukraine": "ukraine" in s.tags,
            "fame": round(fame(f), 1),
            "score": round(s.score, 1),
        })
    holidays_by_id: dict[str, Observance | Fact] = {}
    holidays = []
    for i, h in enumerate(sel.holidays, start=1):
        hid = f"h{i}"
        holidays_by_id[hid] = h
        if isinstance(h, Observance):
            holidays.append({"id": hid, "title": h.title, "type": h.type_label, "note": h.note})
        else:
            holidays.append({"id": hid, "title": h.text, "type": "з Вікіпедії", "note": ""})
    payload = {
        "date": human_full(sel.on),
        "limits": {
            "holidays": cfg.get("content.holidays_max", 4),
            "events_world": cfg.get("content.events_world", 2),
            "events_ukraine": cfg.get("content.events_ukraine", 2),
            "births_world": cfg.get("content.births_world", 1),
            "births_ukraine": cfg.get("content.births_ukraine", 1),
        },
        "holidays": holidays,
        "candidates": candidates,
    }
    if avoid_ids:
        payload["avoid_ids"] = sorted(avoid_ids)
    return payload, facts_by_id, holidays_by_id


def system_prompt(cfg: Config) -> str:
    path = cfg.prompts_dir / "system.md"
    template = path.read_text(encoding="utf-8") if path.exists() else "Пиши українською. Використовуй лише надані факти."
    values = {
        "site_name": cfg.get("site.name", "Цей день"),
        "holidays_max": cfg.get("content.holidays_max", 4),
        "events_world": cfg.get("content.events_world", 2),
        "events_ukraine": cfg.get("content.events_ukraine", 2),
        "births_world": cfg.get("content.births_world", 1),
        "births_ukraine": cfg.get("content.births_ukraine", 1),
    }
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


_LEADING_YEAR = re.compile(r"^\s*(\d{1,4})\s*(?:р\.|року|рік)?\s*[—–:-]\s*")


def _clean(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    text = _LEADING_YEAR.sub("", text)
    text = text.strip("•-–— ")
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:—– ") + "…"
    return capitalize(text)


def validate(data: dict, sel: Selection, cfg: Config, facts_by_id: dict[str, Fact],
             holidays_by_id: dict[str, Observance | Fact], hashtags: list[str]) -> Draft | None:
    if not isinstance(data, dict):
        return None
    years_ago = {s.fact.id: s.years_ago for s in sel.candidates}
    is_ua = {s.fact.id: "ukraine" in s.tags for s in sel.candidates}
    used: set[str] = set()

    def pick(entries, kind: str, limit: int, text_limit: int) -> list[Item]:
        items = []
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            fid = str(entry.get("id", ""))
            fact = facts_by_id.get(fid)
            if not fact or fact.kind != kind or fid in used:
                continue
            text = _clean(str(entry.get("text", "")), text_limit)
            if len(text) < 8:
                continue
            used.add(fid)
            page = fact.main_page
            items.append(Item(text=text, year=fact.year, fact_id=fid, url=page.url if page else "",
                              years_ago=years_ago.get(fid), ukraine=is_ua.get(fid, False)))
            if len(items) >= limit:
                break
        return items

    lead_entry = data.get("lead") or {}
    lead_fact = facts_by_id.get(str(lead_entry.get("id", ""))) if isinstance(lead_entry, dict) else None
    lead_text = _clean(str(lead_entry.get("text", "")), 300) if lead_fact else ""
    if lead_fact and len(lead_text) >= 15:
        used.add(lead_fact.id)
    else:
        lead_fact, lead_text = None, ""

    n_events = int(cfg.get("content.events_world", 2)) + int(cfg.get("content.events_ukraine", 2))
    n_births = int(cfg.get("content.births_world", 1)) + int(cfg.get("content.births_ukraine", 1))
    events = pick(data.get("events"), "event", n_events, 220)
    births = pick(data.get("births"), "birth", n_births, 220)
    events = [i for i in events if not i.ukraine] + [i for i in events if i.ukraine]  # world first
    births = [i for i in births if not i.ukraine] + [i for i in births if i.ukraine]
    if len(events) + len(births) + (1 if lead_fact else 0) < 2:
        return None

    holidays: list[str] = []
    for hid in data.get("holiday_ids") or []:
        h = holidays_by_id.get(str(hid))
        line = holiday_line(h) if h is not None else None
        if line and line not in holidays:
            holidays.append(line)
    if not holidays:  # the model skipped them: keep our own order
        holidays = [holiday_line(h) for h in sel.holidays]
    holidays = holidays[: int(cfg.get("content.holidays_max", 4))]

    extra = []
    for tag in data.get("extra_hashtags") or []:
        tag = re.sub(r"[^\wа-яіїєґ']", "", str(tag).lower())
        if 2 < len(tag) < 30:
            extra.append(tag)
    teaser = _clean(str(data.get("teaser", "")), 150) or (lead_text[:150] if lead_text else "")
    ids = ([lead_fact.id] if lead_fact else []) + [i.fact_id for i in events + births]
    if lead_fact and lead_fact.kind == "birth" and not lead_text.lower().startswith(("народ", "день народж")):
        lead_text = f"День народження: {lead_text}"
    return Draft(
        on=sel.on,
        title=f"{human_day(sel.on)} — цей день в історії",
        lead=lead_text,
        lead_year=lead_fact.year if lead_fact else None,
        holidays=holidays,
        events=events,
        births=births,
        teaser=teaser,
        hashtags=list(dict.fromkeys(hashtags + extra[:2] + [date_hashtag(sel.on)])),
        generator="ai",
        fact_ids=ids,
        photo=photo_of(lead_fact) or next((photo_of(facts_by_id[i]) for i in ids if photo_of(facts_by_id.get(i))), None),
    )


def compose_ai(sel: Selection, cfg: Config, hashtags: list[str], avoid_ids: set[str] | None = None, client=None) -> Draft | None:
    if not cfg.get("ai.enabled", True):
        return None
    if client is None:
        if not env("ANTHROPIC_API_KEY"):
            return None
        try:
            import anthropic
        except ImportError:
            log.warning("anthropic package is not installed; using the template")
            return None
        client = anthropic.Anthropic()
    payload, facts_by_id, holidays_by_id = build_payload(sel, cfg, avoid_ids)
    if not payload["candidates"]:
        return None
    try:
        response = client.beta.messages.create(
            model=str(cfg.get("ai.model", "claude-opus-5-5")),
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": str(cfg.get("ai.effort", "medium")), "format": {"type": "json_schema", "schema": SCHEMA}},
            system=system_prompt(cfg),
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)}],
        )
    except Exception as exc:  # anthropic.APIError and network errors: never break the pipeline
        log.warning("Claude API error, using the template: %s", exc)
        return None
    if response.stop_reason in ("refusal", "max_tokens"):
        log.warning("Claude stopped with %s, using the template", response.stop_reason)
        return None
    text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text")
    try:
        data = json.loads(text)
    except ValueError:
        log.warning("Claude returned invalid JSON, using the template")
        return None
    draft = validate(data, sel, cfg, facts_by_id, holidays_by_id, hashtags)
    if draft is None:
        log.warning("Claude output failed validation, using the template")
    return draft
