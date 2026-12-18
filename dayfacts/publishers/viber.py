"""Viber Channels Post API: https://developers.viber.com/docs/tools/channels-post-api/

The token is created in the Viber app: channel → Settings → Developer Tools (token for the Post API).
Posts are sent on behalf of the channel's super admin, found via get_account_info.
"""
from __future__ import annotations

import requests

API = "https://chatapi.viber.com/pa"
TEXT_LIMIT = 7000
CAPTION_LIMIT = 768


class ViberError(RuntimeError):
    pass


class Viber:
    def __init__(self, token: str, sender_id: str | None = None, session: requests.Session | None = None):
        self.token = token
        self._sender = sender_id
        self.http = session or requests.Session()

    def _post(self, endpoint: str, payload: dict) -> dict:
        body = {"auth_token": self.token, **payload}
        try:
            resp = self.http.post(f"{API}/{endpoint}", json=body, headers={"X-Viber-Auth-Token": self.token}, timeout=30)
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise ViberError(f"{endpoint}: {exc}") from exc
        if data.get("status") != 0:
            raise ViberError(f"{endpoint}: {data.get('status_message', 'error')} (status {data.get('status')})")
        return data

    def sender_id(self) -> str:
        if not self._sender:
            info = self._post("get_account_info", {})
            members = info.get("members") or []
            admin = next((m for m in members if m.get("role") == "superadmin"), members[0] if members else None)
            if not admin:
                raise ViberError("get_account_info: no channel admins found")
            self._sender = admin["id"]
        return self._sender

    def send_text(self, text: str) -> str:
        data = self._post("post", {"from": self.sender_id(), "type": "text", "text": text[:TEXT_LIMIT]})
        return str(data.get("message_token", ""))

    def send_picture(self, image_url: str, text: str = "") -> str:
        data = self._post("post", {
            "from": self.sender_id(), "type": "picture", "text": text[:CAPTION_LIMIT], "media": image_url,
        })
        return str(data.get("message_token", ""))
