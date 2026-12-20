"""Delivering a post to the channels. Each channel is tracked separately, so a failed
channel is retried on the next run without re-posting to the ones that succeeded."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

from .config import Config, env
from .dates import human_day
from .formatting import shorten_markdown, to_plain, to_telegram_html, to_whatsapp, utf16_len, visible_text
from .posts import Post
from .publishers.telegram import CAPTION_LIMIT, MESSAGE_LIMIT, Telegram, TelegramError
from .publishers.viber import CAPTION_LIMIT as VIBER_CAPTION, Viber, ViberError
from .publishers.whatsapp import WhatsAppError, WhatsAppGateway

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 4


@dataclass
class Clients:
    telegram: Telegram | None = None
    viber: Viber | None = None
    whatsapp: WhatsAppGateway | None = None

    @classmethod
    def from_env(cls, cfg: Config) -> "Clients":
        tg = Telegram(env("TELEGRAM_BOT_TOKEN")) if env("TELEGRAM_BOT_TOKEN") else None
        vb = Viber(env("VIBER_AUTH_TOKEN"), sender_id=env("VIBER_SENDER_ID")) if env("VIBER_AUTH_TOKEN") else None
        wa = None
        if env("WHATSAPP_TOKEN") and env("WHATSAPP_CHANNEL_ID"):
            wa = WhatsAppGateway(
                env("WHATSAPP_TOKEN"), env("WHATSAPP_CHANNEL_ID"),
                text_url=str(cfg.get("channels.whatsapp.gateway.text_url")),
                image_url=str(cfg.get("channels.whatsapp.gateway.image_url")),
            )
        return cls(telegram=tg, viber=vb, whatsapp=wa)


def telegram_channel() -> str | None:
    """TELEGRAM_CHANNEL_ID: '@name', '-100…' or a pasted link 'https://t.me/name'."""
    value = env("TELEGRAM_CHANNEL_ID")
    if not value:
        return None
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if value.startswith(prefix):
            return "@" + value[len(prefix):].strip("/")
    if not value.startswith(("@", "-")) and not value.isdigit():
        return "@" + value
    return value


def enabled_channels(cfg: Config) -> list[str]:
    return [name for name in ("telegram", "viber", "whatsapp") if cfg.get(f"channels.{name}.enabled", False)]


def url_ok(url: str) -> bool:
    try:
        r = requests.head(url, timeout=15, allow_redirects=True)
        return r.status_code == 200
    except requests.RequestException:
        return False


def day_link(cfg: Config, post: Post) -> str:
    return f"{cfg.site_url}/{post.date.month:02d}-{post.date.day:02d}/"


def _send_telegram(post: Post, cfg: Config, clients: Clients, image: Path | None, image_url: str | None) -> str:
    tg = clients.telegram
    channel = telegram_channel()
    if not tg or not channel:
        raise TelegramError("немає TELEGRAM_BOT_TOKEN або TELEGRAM_CHANNEL_ID")
    text = to_telegram_html(post.body)
    length = utf16_len(visible_text(text))
    if length > MESSAGE_LIMIT:
        text = to_telegram_html(shorten_markdown(post.body, MESSAGE_LIMIT - 50, f"👉 [Читати далі]({day_link(cfg, post)})"))
        length = utf16_len(visible_text(text))
    with_image = cfg.get("channels.telegram.send_image", True)
    if with_image and image and image.exists() and length <= CAPTION_LIMIT:
        msg = tg.send_photo(channel, image, caption=text)
    elif with_image and image_url and url_ok(image_url):
        msg = tg.send_message(channel, text, preview_url=image_url)
    elif with_image and image and image.exists():
        # too long for a caption and no public picture URL yet: picture + short caption
        short = shorten_markdown(post.body, CAPTION_LIMIT - 20, f"👉 [Читати далі]({day_link(cfg, post)})")
        msg = tg.send_photo(channel, image, caption=to_telegram_html(short))
    else:
        msg = tg.send_message(channel, text)
    return str(msg.get("message_id", ""))


def _send_viber(post: Post, cfg: Config, clients: Clients, image_url: str | None) -> str:
    if not clients.viber:
        raise ViberError("немає VIBER_AUTH_TOKEN")
    style = cfg.get("channels.viber.style", "picture")
    if style == "picture" and image_url and url_ok(image_url):
        caption = to_plain(shorten_markdown(post.body, VIBER_CAPTION - 10, f"👉 Більше: {day_link(cfg, post)}"))
        return clients.viber.send_picture(image_url, caption)
    return clients.viber.send_text(to_plain(post.body))


def _send_whatsapp(post: Post, cfg: Config, clients: Clients, image: Path | None, image_url: str | None) -> str:
    mode = cfg.get("channels.whatsapp.mode", "manual")
    text = to_whatsapp(post.body)
    if mode == "gateway":
        if not clients.whatsapp:
            raise WhatsAppError("немає WHATSAPP_TOKEN або WHATSAPP_CHANNEL_ID")
        if image_url and url_ok(image_url):
            caption = to_whatsapp(shorten_markdown(post.body, 1000, f"👉 Більше: {day_link(cfg, post)}"))
            return clients.whatsapp.send_image(image_url, caption)
        return clients.whatsapp.send_text(text)
    # manual: hand the ready text to the admin(s) in Telegram
    if not clients.telegram or not cfg.admin_ids():
        raise WhatsAppError("ручний режим потребує TELEGRAM_BOT_TOKEN і TELEGRAM_ADMIN_ID")
    for admin in cfg.admin_ids():
        header = f"📲 <b>Для WhatsApp-каналу</b> — {human_day(post.date)}. Перешліть картинку, а текст нижче скопіюйте (довге натискання → Копіювати)."
        if image and image.exists():
            clients.telegram.send_photo(admin, image, caption=header, silent=True)
        else:
            clients.telegram.send_message(admin, header, silent=True)
        clients.telegram.send_message(admin, text, html=False, no_preview=True, silent=True)
    return "manual"


def configured(channel: str, cfg: Config, clients: Clients) -> bool:
    """Credentials present? A channel without them is skipped (not counted as a failure)."""
    if channel == "telegram":
        return bool(clients.telegram and telegram_channel())
    if channel == "viber":
        return clients.viber is not None
    if cfg.get("channels.whatsapp.mode", "manual") == "gateway":
        return clients.whatsapp is not None
    return bool(clients.telegram and cfg.admin_ids())


def deliver(post: Post, cfg: Config, clients: Clients, now: datetime, image: Path | None, image_url: str | None) -> bool:
    """Send to every enabled channel that has not received the post yet. Returns True if anything changed.

    With no channel configured at all the post is simply marked published, so it appears on the website.
    """
    changed = False
    channels = [c for c in enabled_channels(cfg) if configured(c, cfg, clients)]
    if not channels:
        if post.status != "published":
            post.status = "published"
            post.meta["published_at"] = now.isoformat(timespec="seconds")
            post.meta["site_only"] = True
            log.info("no channels configured: %s is published on the website only", post.date)
            return True
        return False
    for channel in channels:
        state = post.delivery.get(channel) or {}
        if state.get("ok") or int(state.get("attempts", 0)) >= MAX_ATTEMPTS:
            continue
        try:
            if channel == "telegram":
                ref = _send_telegram(post, cfg, clients, image, image_url)
            elif channel == "viber":
                ref = _send_viber(post, cfg, clients, image_url)
            else:
                ref = _send_whatsapp(post, cfg, clients, image, image_url)
            post.delivery[channel] = {"ok": True, "at": now.isoformat(timespec="seconds"), "ref": ref}
            log.info("published %s to %s", post.date, channel)
        except (TelegramError, ViberError, WhatsAppError, requests.RequestException, OSError) as exc:
            attempts = int(state.get("attempts", 0)) + 1
            post.delivery[channel] = {"ok": False, "attempts": attempts, "error": str(exc)[:300]}
            log.warning("publishing %s to %s failed (attempt %d): %s", post.date, channel, attempts, exc)
        changed = True
    done = all(
        (post.delivery.get(c) or {}).get("ok") or int((post.delivery.get(c) or {}).get("attempts", 0)) >= MAX_ATTEMPTS
        for c in channels
    )
    any_ok = any((post.delivery.get(c) or {}).get("ok") for c in channels)
    if channels and done:
        if any_ok:
            if post.status != "published":
                post.status = "published"
                post.meta["published_at"] = now.isoformat(timespec="seconds")
                changed = True
            if post.meta.pop("site_only", None):  # it was on the website only; now it is in the channels too
                changed = True
        elif post.status != "published" and not post.meta.get("failed"):
            post.meta["failed"] = True  # every channel failed MAX_ATTEMPTS times: stop retrying
            changed = True
    return changed


def delivery_report(post: Post, cfg: Config) -> tuple[str, bool]:
    """Human-readable delivery summary for the admin and whether anything failed."""
    names = {"telegram": "Telegram", "viber": "Viber", "whatsapp": "WhatsApp"}
    parts, failed = [], False
    for channel in enabled_channels(cfg):
        if channel not in post.delivery:
            continue
        st = post.delivery.get(channel) or {}
        if st.get("ok"):
            mark = "📲 текст у вас" if st.get("ref") == "manual" else "✅"
        else:
            failed = True
            mark = f"⚠️ {st.get('error', 'помилка')}"
        parts.append(f"{names[channel]}: {mark}")
    return "\n".join(parts), failed


def set_channel_avatar(cfg: Config, clients: Clients) -> str:
    """Put the logo (assets/logo/avatar.png) as the Telegram channel's photo."""
    channel = telegram_channel()
    if not clients.telegram or not channel:
        raise TelegramError("немає TELEGRAM_BOT_TOKEN або TELEGRAM_CHANNEL_ID")
    clients.telegram.set_chat_photo(channel, cfg.root / "assets" / "logo" / "avatar.png")
    return channel
