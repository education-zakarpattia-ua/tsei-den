"""WhatsApp Channels have no official posting API (Meta's Cloud API does not support Channels).

Two modes:
  manual  — the bot sends the admin a ready text + picture in Telegram to forward (default);
  gateway — an HTTP gateway that can post to channels, e.g. Whapi.Cloud (paid, unofficial).
"""
from __future__ import annotations

import requests


class WhatsAppError(RuntimeError):
    pass


class WhatsAppGateway:
    def __init__(self, token: str, channel_id: str, text_url: str, image_url: str, session: requests.Session | None = None):
        self.token = token
        self.channel_id = channel_id
        self.text_url = text_url
        self.image_url = image_url
        self.http = session or requests.Session()

    def _post(self, url: str, payload: dict) -> dict:
        try:
            resp = self.http.post(url, json=payload, headers={"Authorization": f"Bearer {self.token}"}, timeout=30)
        except requests.RequestException as exc:
            raise WhatsAppError(str(exc)) from exc
        if resp.status_code >= 300:
            raise WhatsAppError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()
        except ValueError:
            return {}

    def send_text(self, text: str) -> str:
        data = self._post(self.text_url, {"to": self.channel_id, "body": text})
        return str((data.get("message") or {}).get("id", "") or data.get("id", ""))

    def send_image(self, image_url: str, caption: str) -> str:
        data = self._post(self.image_url, {"to": self.channel_id, "media": image_url, "caption": caption})
        return str((data.get("message") or {}).get("id", "") or data.get("id", ""))
