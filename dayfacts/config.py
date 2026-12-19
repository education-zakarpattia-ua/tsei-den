"""Loading config.yml (with defaults) and secrets from environment variables."""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict[str, Any] = {
    "site": {
        "name": "Цей день",
        "tagline": "Свята, події та люди — щодня",
        "description": "",
        "url": "https://example.github.io/dayfacts",
        "cname": "",
        "author": "",
    },
    "timezone": "Europe/Kyiv",
    "schedule": {"publish_time": "08:00", "plan_days_ahead": 7, "plan_time": "12:00"},
    "approval": {"mode": "auto", "notify_admin": True},
    "content": {
        "holidays_max": 4,
        "events_world": 2,
        "events_ukraine": 2,
        "births_world": 1,
        "births_ukraine": 1,
        "include_deaths": False,
        "prefer_words": [],
        "avoid_words": [],
        "block_words": [],
        "block_keep_ukraine": True,
        "hashtags": ["цейдень"],
    },
    "ai": {"enabled": True, "model": "claude-opus-5-5", "effort": "medium"},
    "channels": {
        "telegram": {"enabled": True, "send_image": True},
        "viber": {"enabled": False, "style": "picture"},
        "whatsapp": {
            "enabled": False,
            "mode": "manual",
            "gateway": {
                "text_url": "https://gate.whapi.cloud/messages/text",
                "image_url": "https://gate.whapi.cloud/messages/image",
            },
        },
    },
    "links": {"telegram": "", "viber": "", "whatsapp": ""},
    "wikipedia": {"language": "uk", "refresh_days": 90, "backfill_per_run": 3},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def env(name: str) -> str | None:
    """A secret/variable from the environment, stripped; None when empty."""
    value = os.environ.get(name, "")
    value = value.strip()
    return value or None


@dataclass
class Config:
    data: dict
    root: Path

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    # Paths -----------------------------------------------------------------
    @property
    def posts_dir(self) -> Path:
        return self.root / "content" / "posts"

    @property
    def wiki_dir(self) -> Path:
        return self.root / "data" / "wiki"

    @property
    def state_file(self) -> Path:
        return self.root / "data" / "state" / "state.json"

    @property
    def calendar_file(self) -> Path:
        return self.root / "data" / "calendar.yml"

    @property
    def templates_dir(self) -> Path:
        return self.root / "templates"

    @property
    def static_dir(self) -> Path:
        return self.root / "static"

    @property
    def fonts_dir(self) -> Path:
        return self.root / "assets" / "fonts"

    @property
    def prompts_dir(self) -> Path:
        return self.root / "prompts"

    # Frequently used values -------------------------------------------------
    @property
    def site_url(self) -> str:
        """site.url from the config; when left empty/placeholder, derived from cname or the GitHub repo."""
        url = str(self.get("site.url", "") or "").strip().rstrip("/")
        if url and "example.github.io" not in url:
            return url
        cname = str(self.get("site.cname", "") or "").strip().strip("/")
        if cname:
            return f"https://{cname}"
        repo = env("GITHUB_REPOSITORY")
        if repo and "/" in repo:
            owner, name = repo.split("/", 1)
            if name.lower() == f"{owner.lower()}.github.io":
                return f"https://{owner.lower()}.github.io"
            return f"https://{owner.lower()}.github.io/{name}"
        return url or "https://example.github.io/dayfacts"

    @property
    def timezone(self) -> str:
        return str(self.get("timezone", "Europe/Kyiv"))

    @property
    def approval_mode(self) -> str:
        mode = str(self.get("approval.mode", "auto")).strip().lower()
        return mode if mode in ("auto", "manual") else "auto"

    def admin_ids(self) -> list[int]:
        raw = env("TELEGRAM_ADMIN_ID") or ""
        ids = []
        for part in raw.replace(";", ",").split(","):
            part = part.strip()
            if part.lstrip("-").isdigit():
                ids.append(int(part))
        return ids

    def github_edit_url(self, relative_path: str) -> str | None:
        """Link to edit a file in the GitHub web UI (works inside GitHub Actions)."""
        repo = env("GITHUB_REPOSITORY")
        if not repo:
            return None
        branch = env("GITHUB_REF_NAME") or "main"
        server = env("GITHUB_SERVER_URL") or "https://github.com"
        return f"{server}/{repo}/edit/{branch}/{relative_path}"


def load_config(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else PROJECT_ROOT / "config.yml"
    data: dict = {}
    if cfg_path.exists():
        with cfg_path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    return Config(data=_deep_merge(DEFAULTS, data), root=cfg_path.resolve().parent)
