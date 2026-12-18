import json
from datetime import date
from types import SimpleNamespace

from dayfacts.ai import build_payload, compose_ai, validate
from dayfacts.compose import render_markdown
from dayfacts.pipeline import Pipeline
from conftest import kyiv


def _selection(cfg):
    p = Pipeline(cfg)
    return p, p.selection(date(2026, 12, 18), kyiv(2026, 12, 17, 12, 0), fetch=False)


class FakeClient:
    def __init__(self, text=None, stop_reason="end_turn", error=None):
        self.text = text
        self.stop_reason = stop_reason
        self.error = error
        self.kwargs = None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop_reason, content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=self.text or ""),
        ])


def _good_answer(payload):
    ev = [c for c in payload["candidates"] if c["kind"] == "event"]
    bi = [c for c in payload["candidates"] if c["kind"] == "birth"]
    return {
        "lead": {"id": ev[0]["id"], "text": "1958 — Перший супутник зв'язку SCORE передав із космосу привітання."},
        "holiday_ids": ["h1"],
        "events": [{"id": e["id"], "text": "Цікава подія номер " + str(i)} for i, e in enumerate(ev[1:3])],
        "births": [{"id": bi[0]["id"], "text": "Відома людина — хто це"}],
        "teaser": "Перший супутник зв'язку",
        "extra_hashtags": ["космос", "погано з пробілом і # знаками"],
    }


def test_payload_contains_candidates_and_holidays(cfg):
    _, sel = _selection(cfg)
    payload, facts, holidays = build_payload(sel, cfg)
    assert payload["holidays"][0]["title"] == "Міжнародний день мігрантів"
    assert {c["kind"] for c in payload["candidates"]} <= {"event", "birth"}
    assert all(c["id"] in facts for c in payload["candidates"])


def test_compose_ai_happy_path(cfg):
    _, sel = _selection(cfg)
    payload, _, _ = build_payload(sel, cfg)
    client = FakeClient(json.dumps(_good_answer(payload), ensure_ascii=False))
    draft = compose_ai(sel, cfg, ["цейдень"], client=client)
    assert draft is not None and draft.generator == "ai"
    assert draft.lead.startswith("Перший супутник")  # the leading year was removed (it is added separately)
    assert draft.lead_year == 1958 or draft.lead_year is not None
    assert "космос" in draft.hashtags and "18грудня" in draft.hashtags
    assert client.kwargs["model"] == "claude-opus-5-5"
    assert client.kwargs["fallbacks"] == "default"
    assert client.kwargs["output_config"]["format"]["type"] == "json_schema"
    md = render_markdown(draft, cfg.site_url)
    assert "🌍 Міжнародний день мігрантів" in md


def test_validate_rejects_unknown_ids(cfg):
    _, sel = _selection(cfg)
    payload, facts, holidays = build_payload(sel, cfg)
    bad = {"lead": {"id": "zzzzzz", "text": "Вигадка"}, "holiday_ids": [], "events": [{"id": "nope", "text": "Вигадана подія"}],
           "births": [], "teaser": "", "extra_hashtags": []}
    assert validate(bad, sel, cfg, facts, holidays, []) is None


def test_validate_drops_wrong_kind_and_duplicates(cfg):
    _, sel = _selection(cfg)
    payload, facts, holidays = build_payload(sel, cfg)
    answer = _good_answer(payload)
    birth_id = answer["births"][0]["id"]
    answer["events"].append({"id": birth_id, "text": "Людина в розділі подій"})
    answer["events"].append(dict(answer["events"][0]))
    draft = validate(answer, sel, cfg, facts, holidays, [])
    ids = [i.fact_id for i in draft.events]
    assert birth_id not in ids and len(ids) == len(set(ids))


def test_compose_ai_falls_back(cfg):
    _, sel = _selection(cfg)
    assert compose_ai(sel, cfg, [], client=FakeClient("{}", stop_reason="refusal")) is None
    assert compose_ai(sel, cfg, [], client=FakeClient("not json")) is None
    assert compose_ai(sel, cfg, [], client=FakeClient(error=RuntimeError("API down"))) is None


def test_no_key_means_no_ai(cfg):
    _, sel = _selection(cfg)
    assert compose_ai(sel, cfg, []) is None  # ANTHROPIC_API_KEY is not set in tests
