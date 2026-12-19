import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from dayfacts.config import load_config
from dayfacts.dates import get_tz
from dayfacts.sources.wikipedia import parse_date_wikitext

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
KYIV = get_tz("Europe/Kyiv")


def kyiv(*args) -> datetime:
    return datetime(*args, tzinfo=KYIV)


class FakeTelegram:
    """Records calls instead of talking to Telegram."""

    def __init__(self, updates=None, fail=False):
        self.calls = []
        self.updates = list(updates or [])
        self.fail = fail
        self._mid = 100

    def _msg(self):
        self._mid += 1
        return {"message_id": self._mid}

    def send_message(self, chat_id, text, **kw):
        if self.fail:
            from dayfacts.publishers.telegram import TelegramError
            raise TelegramError("boom")
        self.calls.append(("send_message", chat_id, text, kw))
        return self._msg()

    def send_photo(self, chat_id, photo, caption="", **kw):
        if self.fail:
            from dayfacts.publishers.telegram import TelegramError
            raise TelegramError("boom")
        self.calls.append(("send_photo", chat_id, caption, {"photo": photo, **kw}))
        return self._msg()

    def edit_text(self, chat_id, message_id, text, buttons=None):
        self.calls.append(("edit_text", chat_id, text, {"message_id": message_id, "buttons": buttons}))

    def answer_callback(self, callback_id, text=""):
        self.calls.append(("answer_callback", callback_id, text, {}))

    def get_updates(self, offset=None, limit=100):
        if offset is not None:
            self.updates = []
            return []
        return list(self.updates)

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture(autouse=True)
def no_wiki_pacing(monkeypatch):
    from dayfacts.sources.wikipedia import WikipediaSource
    monkeypatch.setattr(WikipediaSource, "MIN_INTERVAL", 0.0)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A throw-away project folder: real config/calendar/templates, fixture Wikipedia cache."""
    for name in ("templates", "static", "assets", "prompts"):
        shutil.copytree(ROOT / name, tmp_path / name)
    (tmp_path / "data" / "wiki").mkdir(parents=True)
    shutil.copy(ROOT / "data" / "calendar.yml", tmp_path / "data" / "calendar.yml")
    cfg_text = re.sub(r'(?m)^  url: ".*"', '  url: "https://test.example/df"', (ROOT / "config.yml").read_text(encoding="utf-8"), count=1)
    (tmp_path / "config.yml").write_text(cfg_text, encoding="utf-8")
    facts = parse_date_wikitext((FIXTURES / "uk_18_grudnia.wikitext").read_text(encoding="utf-8"))
    payload = {"key": "12-18", "lang": "uk", "source": "wikitext", "fetched": kyiv(2026, 12, 1, 12, 0).isoformat(),
               "facts": [f.to_dict() for f in facts]}
    (tmp_path / "data" / "wiki" / "12-18.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for var in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL_ID", "TELEGRAM_ADMIN_ID", "VIBER_AUTH_TOKEN",
                "WHATSAPP_TOKEN", "WHATSAPP_CHANNEL_ID", "ANTHROPIC_API_KEY", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


@pytest.fixture
def cfg(project):
    return load_config(project / "config.yml")


@pytest.fixture
def offline(monkeypatch):
    """Forbid real network access from the Wikipedia source."""
    from dayfacts.sources import wikipedia

    def no_net(self, key, now):
        raise wikipedia.WikiError("offline")

    monkeypatch.setattr(wikipedia.WikipediaSource, "fetch", no_net)
