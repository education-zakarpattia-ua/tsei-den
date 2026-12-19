"""Admin bot in Telegram: previews of drafts with buttons, commands, editing by reply.

There is no server: updates are read with getUpdates on every scheduled run
(every 30 minutes), so answers come with that delay. Telegram keeps unread
updates for 24 hours.
"""
from __future__ import annotations

import html
import logging
from datetime import date, datetime, timedelta

from .config import Config
from .dates import WEEKDAYS_ACC, human_day, parse_date_arg, short_date, weekday_name
from .formatting import to_telegram_html, utf16_len, visible_text
from .pipeline import Pipeline
from .posts import STATUS_ICONS, STATUS_UA, Post, PostStore
from .publishers.telegram import MESSAGE_LIMIT, Telegram, TelegramError, keyboard

log = logging.getLogger(__name__)

HELP = """<b>Команди</b>
/plan — план публікацій на найближчі дні
/preview [дата] — показати пост (за замовчуванням — завтрашній)
/approve [дата | all] — затвердити (all — усі чернетки наперед)
/skip [дата] — не публікувати
/unskip [дата] — повернути в чернетки
/regen [дата] — інший варіант посту
/publish — опублікувати сьогоднішній пост зараз
/id — ваш Telegram ID

Дату можна писати так: <code>25.12</code>, <code>2026-12-25</code>, <code>завтра</code>, <code>+3</code>.
Щоб змінити текст, надішліть виправлений текст <b>у відповідь</b> (Reply) на прев'ю посту."""


def entities_to_markdown(text: str, entities: list[dict] | None) -> str:
    """Telegram message text + entities -> our Markdown subset (bold, italic, links)."""
    if not entities:
        return text
    data = text.encode("utf-16-le")
    n = len(data) // 2
    marks: dict[int, list[tuple[int, str]]] = {}
    for e in entities:
        kind = e.get("type")
        start, end = e["offset"], e["offset"] + e["length"]
        # keep whitespace outside the markers
        while start < end and data[2 * start:2 * start + 2].decode("utf-16-le", "ignore").isspace():
            start += 1
        while end > start and data[2 * end - 2:2 * end].decode("utf-16-le", "ignore").isspace():
            end -= 1
        if start >= end:
            continue
        if kind == "bold":
            opening, closing = "**", "**"
        elif kind == "italic":
            opening, closing = "_", "_"
        elif kind == "text_link":
            opening, closing = "[", f"]({e.get('url', '')})"
        else:
            continue
        marks.setdefault(start, []).append((1, opening))
        marks.setdefault(end, []).append((0, closing))  # closings first at the same position
    out: list[str] = []
    cut = 0
    for pos in sorted(marks):
        out.append(data[2 * cut:2 * pos].decode("utf-16-le"))
        out.extend(m for _, m in sorted(marks[pos], key=lambda x: x[0]))
        cut = pos
    out.append(data[2 * cut:2 * n].decode("utf-16-le"))
    return "".join(out)


class AdminBot:
    def __init__(self, cfg: Config, store: PostStore, pipeline: Pipeline, tg: Telegram, now: datetime, state: dict):
        self.cfg = cfg
        self.store = store
        self.pipeline = pipeline
        self.tg = tg
        self.now = now
        self.today = now.date()
        self.state = state
        self.admins = set(cfg.admin_ids())
        self.changed: set[date] = set()

    # ── previews ─────────────────────────────────────────────────────────
    def _header(self, post: Post) -> str:
        when = f"{WEEKDAYS_ACC[post.date.weekday()]}, {human_day(post.date)}"
        time = self.cfg.get("schedule.publish_time", "08:00")
        if post.status == "draft":
            tail = f"вийде о {time}, якщо не відхилите" if self.cfg.approval_mode == "auto" else "потрібне затвердження"
            return f"📝 <b>Чернетка на {when}</b>\n<i>{tail}</i>"
        if post.status == "approved":
            return f"✅ <b>Затверджено: {when}</b>\n<i>вийде о {time}</i>"
        if post.status == "skipped":
            return f"⏭ <b>Не публікуватиметься: {when}</b>"
        return f"📣 <b>Опубліковано: {when}</b>"

    def _buttons(self, post: Post) -> dict | None:
        d = post.date.isoformat()
        edit_url = self.cfg.github_edit_url(f"content/posts/{d}.md")
        rows: list[list[tuple[str, str]]] = []
        if post.status == "draft":
            rows.append([("✅ Затвердити", f"ap:{d}"), ("⏭ Не публікувати", f"sk:{d}")])
        elif post.status == "approved":
            rows.append([("⏭ Не публікувати", f"sk:{d}")])
        elif post.status == "skipped":
            rows.append([("↩️ Повернути", f"un:{d}")])
        if post.status in ("draft", "approved", "skipped"):
            second = [("🔄 Інший варіант", f"rg:{d}")]
            if edit_url:
                second.append(("✏️ Редагувати", edit_url))
            rows.append(second)
        return keyboard(rows) if rows else None

    def preview_text(self, post: Post) -> str:
        body = to_telegram_html(post.body)
        header = self._header(post)
        if utf16_len(visible_text(header + body)) > MESSAGE_LIMIT - 20:
            body = html.escape(visible_text(body)[: MESSAGE_LIMIT - 400]) + "…"
        return f"{header}\n\n{body}"

    def send_preview(self, post: Post, chat_id: int) -> bool:
        try:
            msg = self.tg.send_message(chat_id, self.preview_text(post), buttons=self._buttons(post), no_preview=True, silent=True)
        except TelegramError as exc:
            log.warning("preview failed: %s", exc)
            return False
        post.meta.setdefault("preview", {})[str(chat_id)] = msg["message_id"]
        self.store.save(post)
        return True

    def refresh_preview(self, post: Post) -> None:
        for chat_id, message_id in (post.meta.get("preview") or {}).items():
            self.tg.edit_text(int(chat_id), int(message_id), self.preview_text(post), self._buttons(post))

    def notify_new_drafts(self, posts: list[Post]) -> None:
        """Send previews to every admin who has not seen these posts yet."""
        if not self.cfg.get("approval.notify_admin", True) or not posts:
            return
        for admin in self.admins:
            sent: list[Post] = []
            for post in posts:
                if str(admin) in (post.meta.get("preview") or {}):
                    continue
                if not self.send_preview(post, admin):
                    break  # e.g. the admin has not pressed /start in the bot yet: retry next run
                sent.append(post)
            if len(sent) > 1:
                drafts = [p for p in sent if p.status == "draft"]
                span = f"{short_date(sent[0].date)}–{short_date(sent[-1].date)}"
                buttons = keyboard([[("✅ Затвердити всі", "apall"), ("📋 План", "plan")]]) if drafts else None
                self.say(admin, f"Готово {len(sent)} чернеток на {span}. Перегляньте вище й затвердьте одним натиском:", buttons)

    def say(self, chat_id: int, text: str, buttons: dict | None = None, silent: bool = True) -> None:
        try:
            self.tg.send_message(chat_id, text, buttons=buttons, no_preview=True, silent=silent)
        except TelegramError as exc:
            log.warning("send failed: %s", exc)

    # ── actions ──────────────────────────────────────────────────────────
    def _get(self, d: date | None, chat_id: int) -> Post | None:
        if d is None:
            self.say(chat_id, "Не розумію дату. Приклади: 25.12, 2026-12-25, завтра, +3")
            return None
        post = self.store.get(d)
        if not post:
            self.say(chat_id, f"Посту на {human_day(d)} ще немає. Він з'явиться автоматично, коли дата ввійде в план.")
        return post

    def set_status(self, d: date | None, status: str, chat_id: int) -> str:
        post = self._get(d, chat_id)
        if not post:
            return ""
        if post.status == "published":
            return f"Пост на {human_day(post.date)} вже опубліковано."
        post.status = status
        post.touch(self.now)
        self.store.save(post)
        self.changed.add(post.date)
        self.refresh_preview(post)
        return f"{STATUS_ICONS[status]} {human_day(post.date)}: {STATUS_UA[status]}"

    def approve_all(self) -> str:
        horizon = self.today + timedelta(days=int(self.cfg.get("schedule.plan_days_ahead", 7)) + 1)
        done = []
        for post in self.store.between(self.today, horizon):
            if post.status == "draft":
                post.status = "approved"
                post.touch(self.now)
                self.store.save(post)
                self.changed.add(post.date)
                self.refresh_preview(post)
                done.append(short_date(post.date))
        return f"✅ Затверджено: {', '.join(done)}" if done else "Немає чернеток для затвердження."

    def regenerate(self, d: date | None, chat_id: int) -> str:
        post = self._get(d, chat_id)
        if not post:
            return ""
        if post.status == "published":
            return "Цей пост уже опубліковано."
        avoid = set(post.fact_ids) | set(post.meta.get("avoid", []) or [])
        old_previews = dict(post.meta.get("preview") or {})
        for cid, mid in old_previews.items():
            self.tg.edit_text(int(cid), int(mid), f"🔄 <i>Замінено новим варіантом ({human_day(post.date)})</i>", None)
        new = self.pipeline.make_post(post.date, self.now, avoid_ids=avoid, previous=post)
        new.meta["avoid"] = sorted(avoid)
        new.meta["preview"] = {}
        self.store.save(new)
        self.changed.add(new.date)
        self.send_preview(new, chat_id)
        return ""

    def replace_body(self, post: Post, text: str, chat_id: int) -> None:
        if post.status == "published":
            self.say(chat_id, "Цей пост уже опубліковано — зміни не застосовано.")
            return
        post.body = text.strip() + "\n"
        post.status = "approved"
        post.meta["generator"] = "manual"
        post.touch(self.now)
        self.store.save(post)
        self.changed.add(post.date)
        self.say(chat_id, f"✏️ Текст на {human_day(post.date)} замінено й затверджено. Ось як він виглядатиме:")
        self.send_preview(post, chat_id)

    def plan_text(self) -> str:
        days = int(self.cfg.get("schedule.plan_days_ahead", 7))
        lines = ["<b>План публікацій</b>"]
        for i in range(days + 1):
            d = self.today + timedelta(days=i)
            post = self.store.get(d)
            if post:
                icon, status = STATUS_ICONS[post.status], STATUS_UA[post.status]
            else:
                icon, status = "⏳", "ще не підготовлено"
            lines.append(f"{icon} {short_date(d)} ({weekday_name(d)}) — {status}")
        mode = "автоматично (якщо не відхилено)" if self.cfg.approval_mode == "auto" else "лише затверджені"
        lines.append(f"\nПублікація о {self.cfg.get('schedule.publish_time')} · режим: {mode}")
        return "\n".join(lines)

    # ── update processing ────────────────────────────────────────────────
    def handle_callback(self, cq: dict) -> None:
        user = (cq.get("from") or {}).get("id")
        chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id", user)
        if user not in self.admins:
            self.tg.answer_callback(cq["id"], "Немає доступу")
            return
        data = cq.get("data", "")
        action, _, arg = data.partition(":")
        d = date.fromisoformat(arg) if arg else None
        reply = ""
        if action == "ap":
            reply = self.set_status(d, "approved", chat_id)
        elif action == "sk":
            reply = self.set_status(d, "skipped", chat_id)
        elif action == "un":
            reply = self.set_status(d, "draft", chat_id)
        elif action == "rg":
            reply = self.regenerate(d, chat_id)
        elif action == "apall":
            reply = self.approve_all()
        elif action == "plan":
            self.say(chat_id, self.plan_text())
        self.tg.answer_callback(cq["id"], visible_text(reply)[:180] if reply else "")
        if reply and action in ("apall",):
            self.say(chat_id, reply)

    def handle_message(self, msg: dict) -> None:
        user = (msg.get("from") or {}).get("id")
        chat_id = (msg.get("chat") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if not text:
            return
        command, _, arg = text.partition(" ")
        command = command.split("@")[0].lower()
        if command in ("/start", "/id"):
            note = "" if user in self.admins else (
                "\n\nЩоб керувати ботом, додайте це число в секрет <b>TELEGRAM_ADMIN_ID</b> на GitHub."
            )
            self.say(chat_id, f"Ваш Telegram ID: <code>{user}</code>{note}" + (f"\n\n{HELP}" if user in self.admins else ""), silent=False)
            return
        if user not in self.admins:
            return
        reply_to = msg.get("reply_to_message")
        if reply_to and not text.startswith("/"):
            target = next(
                (p for p in self.store.between(self.today - timedelta(days=1), self.today + timedelta(days=60))
                 if int((p.meta.get("preview") or {}).get(str(chat_id), 0)) == reply_to.get("message_id")),
                None,
            )
            if target:
                self.replace_body(target, entities_to_markdown(msg.get("text", ""), msg.get("entities")), chat_id)
            else:
                self.say(chat_id, "Не знайшов, до якого посту ця відповідь. Відповідайте саме на прев'ю посту.")
            return
        d_arg = parse_date_arg(arg, self.today) if arg else None
        if command in ("/help", "/start"):
            self.say(chat_id, HELP)
        elif command in ("/plan", "/status"):
            self.say(chat_id, self.plan_text())
        elif command == "/preview":
            post = self._get(d_arg or self.today + timedelta(days=1), chat_id)
            if post:
                self.send_preview(post, chat_id)
        elif command == "/approve":
            if arg.strip().lower() in ("all", "всі", "усі", "тиждень", "week"):
                self.say(chat_id, self.approve_all())
            else:
                r = self.set_status(d_arg or self.today + timedelta(days=1), "approved", chat_id)
                if r:
                    self.say(chat_id, r)
        elif command == "/skip":
            r = self.set_status(d_arg or self.today + timedelta(days=1), "skipped", chat_id)
            if r:
                self.say(chat_id, r)
        elif command == "/unskip":
            r = self.set_status(d_arg or self.today + timedelta(days=1), "draft", chat_id)
            if r:
                self.say(chat_id, r)
        elif command == "/regen":
            self.regenerate(d_arg or self.today + timedelta(days=1), chat_id)
        elif command == "/publish":
            self.state["force_publish"] = self.today.isoformat()
            self.say(chat_id, "📣 Публікую сьогоднішній пост у цьому ж запуску…")
        else:
            self.say(chat_id, HELP)

    def process_updates(self) -> None:
        try:
            updates = self.tg.get_updates()
        except TelegramError as exc:
            if exc.code == 409:
                log.warning("Telegram: у бота ввімкнено webhook, тому команди не читаються. "
                            "Вимкніть його: https://api.telegram.org/bot<TOKEN>/deleteWebhook")
            else:
                log.warning("getUpdates failed: %s", exc)
            return
        if not updates:
            return
        for upd in updates:
            try:
                if "callback_query" in upd:
                    self.handle_callback(upd["callback_query"])
                elif "message" in upd:
                    self.handle_message(upd["message"])
            except Exception as exc:  # one bad update must not block the rest
                log.exception("update %s failed: %s", upd.get("update_id"), exc)
        try:  # confirm everything we have processed
            self.tg.get_updates(offset=max(u["update_id"] for u in updates) + 1, limit=1)
        except TelegramError:
            pass
