"""Minimal Telegram Bot API client (no extra dependencies)."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096


class TelegramError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def keyboard(rows: list[list[tuple[str, str]]]) -> dict:
    """rows of (label, callback_data | https://url) -> inline keyboard markup."""
    return {
        "inline_keyboard": [
            [{"text": label, "url": value} if value.startswith("http") else {"text": label, "callback_data": value} for label, value in row]
            for row in rows
        ]
    }


class Telegram:
    def __init__(self, token: str, session: requests.Session | None = None, api_base: str = "https://api.telegram.org"):
        self.token = token
        self.http = session or requests.Session()
        self.base = f"{api_base}/bot{token}"

    def call(self, method: str, data: dict | None = None, files: dict | None = None, attempts: int = 3):
        payload = {}
        for key, value in (data or {}).items():
            if value is None:
                continue
            payload[key] = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
        last_error = "unknown error"
        for attempt in range(attempts):
            try:
                if files:
                    resp = self.http.post(f"{self.base}/{method}", data=payload, files=files, timeout=60)
                else:
                    resp = self.http.post(f"{self.base}/{method}", data=payload, timeout=60)
                body = resp.json()
            except (requests.RequestException, ValueError) as exc:
                last_error = f"{method}: {exc}"
                time.sleep(2 * (attempt + 1))
                continue
            if body.get("ok"):
                return body.get("result")
            code = body.get("error_code")
            last_error = f"{method}: {body.get('description', 'error')} ({code})"
            retry_after = (body.get("parameters") or {}).get("retry_after")
            if code == 429 and retry_after and attempt + 1 < attempts:
                time.sleep(min(int(retry_after), 60))
                continue
            if code and 500 <= code < 600 and attempt + 1 < attempts:
                time.sleep(3 * (attempt + 1))
                continue
            raise TelegramError(last_error, code)
        raise TelegramError(last_error)

    # convenience wrappers ------------------------------------------------
    def send_message(self, chat_id, text: str, html: bool = True, buttons: dict | None = None,
                     reply_to: int | None = None, preview_url: str | None = None, no_preview: bool = False,
                     silent: bool = False) -> dict:
        data = {"chat_id": chat_id, "text": text, "reply_markup": buttons, "disable_notification": silent or None}
        if html:
            data["parse_mode"] = "HTML"
        if reply_to:
            data["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        if preview_url:
            data["link_preview_options"] = {"url": preview_url, "prefer_large_media": True, "show_above_text": True}
        elif no_preview:
            data["link_preview_options"] = {"is_disabled": True}
        return self.call("sendMessage", data)

    def send_photo(self, chat_id, photo: Path | str, caption: str = "", html: bool = True,
                   buttons: dict | None = None, silent: bool = False) -> dict:
        data = {"chat_id": chat_id, "caption": caption or None, "reply_markup": buttons, "disable_notification": silent or None}
        if html and caption:
            data["parse_mode"] = "HTML"
        if isinstance(photo, Path):
            with photo.open("rb") as fh:
                return self.call("sendPhoto", data, files={"photo": (photo.name, fh, "image/jpeg" if photo.suffix.lower() in (".jpg", ".jpeg") else "image/png")})
        data["photo"] = photo
        return self.call("sendPhoto", data)

    def set_chat_photo(self, chat_id, photo: Path) -> None:
        """Channel avatar (the bot needs the «change channel info» admin right)."""
        with photo.open("rb") as fh:
            self.call("setChatPhoto", {"chat_id": chat_id}, files={"photo": (photo.name, fh, "image/png")}, attempts=1)

    def edit_text(self, chat_id, message_id: int, text: str, buttons: dict | None = None) -> None:
        try:
            self.call("editMessageText", {
                "chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML",
                "reply_markup": buttons, "link_preview_options": {"is_disabled": True},
            }, attempts=1)
        except TelegramError as exc:
            if "message is not modified" not in str(exc):
                log.info("editMessageText failed: %s", exc)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        try:
            self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text or None}, attempts=1)
        except TelegramError:
            pass  # too old: the hourly run answers late, that is expected

    def get_updates(self, offset: int | None = None, limit: int = 100) -> list[dict]:
        return self.call("getUpdates", {
            "offset": offset, "limit": limit, "timeout": 0,
            "allowed_updates": ["message", "callback_query"],
        }) or []
