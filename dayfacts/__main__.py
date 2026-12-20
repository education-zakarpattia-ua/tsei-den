"""Command line: python -m dayfacts <command> [...]

  tick                 one scheduled run (what GitHub Actions calls every 30 minutes)
  plan [--days N]      prepare missing drafts now (ignores plan_time)
  preview [DATE]       print the post text (default: tomorrow)
  regen DATE           make another variant of a draft
  publish [--force]    publish today's post now
  build                build the website into --site-out
  fetch [KEY ...|--all] download Wikipedia data (keys like 12-18)
  card DATE            render the picture card
  check                show what is configured (no secrets are printed)
  avatar               set the logo as the Telegram channel photo
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from .calendar import load_calendar
from .config import env, load_config
from .dates import all_day_keys, get_tz, parse_date_arg
from .formatting import to_telegram_html, utf16_len, visible_text
from .tick import Runner, write_github_output


def _now(args, cfg) -> datetime:
    tz = get_tz(cfg.timezone)
    if getattr(args, "now", None):
        dt = datetime.fromisoformat(args.now)
        return dt if dt.tzinfo else dt.replace(tzinfo=tz)
    return datetime.now(tz)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dayfacts", description="«Цей день»: автоматичні пости про цей день в історії")
    parser.add_argument("command", nargs="?", default="tick",
                        choices=["tick", "plan", "preview", "regen", "publish", "build", "fetch", "card", "check", "avatar"])
    parser.add_argument("args", nargs="*")
    parser.add_argument("--config", default=None)
    parser.add_argument("--site-out", default="_site")
    parser.add_argument("--now", help="pretend the current time is this (ISO), for testing")
    parser.add_argument("--days", type=int, default=None)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--out", default=None)
    parser.add_argument("--max-minutes", type=float, default=25.0, help="time budget for fetch --all")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")

    cfg = load_config(args.config)
    now = _now(args, cfg)
    site_out = Path(args.site_out)

    if args.command == "check":
        return check(cfg)

    if args.command == "avatar":
        from .publish import Clients, set_channel_avatar
        from .publishers.telegram import TelegramError

        try:
            channel = set_channel_avatar(cfg, Clients.from_env(cfg))
            print(f"Аватарку каналу {channel} оновлено.")
            return 0
        except TelegramError as exc:
            print(f"Не вдалося: {exc}. Бот має бути адміністратором каналу з правом "
                  "«Змінювати інформацію про канал».", file=sys.stderr)
            return 1

    runner = Runner(cfg, now=now)
    today = now.date()

    if args.command == "tick":
        result = runner.tick(site_out=site_out, force_site=args.force)
        print(f"created={[str(d) for d in result.created]} published={[str(d) for d in result.published]} "
              f"changed={sorted(str(d) for d in result.changed)} fetched={result.fetched} site={result.site_built}")
        write_github_output(deploy="true" if result.site_built else "false")
        return 0

    if args.command == "plan":
        created = runner.plan(days=args.days, force=True)
        if created and runner.bot:
            runner.bot.notify_new_drafts(created)
        runner.save_state()
        print("created:", [str(p.date) for p in created])
        return 0

    if args.command in ("preview", "regen", "card"):
        d = parse_date_arg(args.args[0], today) if args.args else parse_date_arg("завтра", today)
        if d is None:
            print("Не розумію дату", file=sys.stderr)
            return 2
        post = runner.store.get(d)
        if args.command == "regen" or post is None:
            avoid = set(post.fact_ids) if (post and args.command == "regen") else None
            post = runner.pipeline.make_post(d, now, avoid_ids=avoid, previous=post)
            runner.store.save(post)
        if args.command == "card":
            out = Path(args.out or f"{d.isoformat()}.jpg")
            path = runner.card_for(post, out.parent if out.suffix else out)
            if out.suffix and path != out:
                path = path.replace(out)
            print(path)
            return 0
        html = to_telegram_html(post.body)
        print(post.to_text())
        print(f"--- Telegram: {utf16_len(visible_text(html))} символів (підпис до фото — до 1024, повідомлення — до 4096)")
        return 0

    if args.command == "publish":
        post = runner.publish_due(force=args.force)
        runner.save_state()
        print("published" if post and post.status == "published" else "nothing published", post.delivery if post else "")
        return 0

    if args.command == "build":
        runner.build_site(site_out)
        runner.save_state()
        print("site built in", site_out)
        write_github_output(deploy="true")
        return 0

    if args.command == "fetch":
        import time

        keys = all_day_keys() if args.all else (args.args or [f"{today.month:02d}-{today.day:02d}"])
        started = time.monotonic()
        done = 0
        for key in keys:
            if args.all and runner.pipeline.wiki.cache_path(key).exists() and not args.force:
                continue
            if time.monotonic() - started > args.max_minutes * 60:
                print(f"Час вийшов: завантажено {done}. Решту докачають наступні запуски.")
                break
            try:
                facts = runner.pipeline.wiki.fetch(key, now)
                done += 1
                print(key, len(facts), "facts")
            except Exception as exc:
                print(key, "ERROR", exc)
        return 0
    return 1


def check(cfg) -> int:
    ok = True
    print(f"Сайт: {cfg.site_url}")
    try:
        cal = load_calendar(cfg.calendar_file)
        print(f"Календар: {len(cal)} записів — OK")
    except Exception as exc:
        ok = False
        print(f"Календар: ПОМИЛКА\n{exc}")
    secrets = {
        "TELEGRAM_BOT_TOKEN": "бот Telegram",
        "TELEGRAM_CHANNEL_ID": "канал Telegram",
        "TELEGRAM_ADMIN_ID": "ваш ID для керування ботом",
        "VIBER_AUTH_TOKEN": "токен Viber-каналу",
        "WHATSAPP_TOKEN": "токен шлюзу WhatsApp (лише режим gateway)",
        "WHATSAPP_CHANNEL_ID": "ID WhatsApp-каналу (лише режим gateway)",
        "ANTHROPIC_API_KEY": "Claude — тексти пише ШІ (необов'язково)",
    }
    for name, label in secrets.items():
        print(f"{'✅' if env(name) else '—'} {name}: {label}")
    for ch in ("telegram", "viber", "whatsapp"):
        print(f"Канал {ch}: {'увімкнено' if cfg.get(f'channels.{ch}.enabled') else 'вимкнено'}")
    print(f"Режим затвердження: {cfg.approval_mode}; публікація о {cfg.get('schedule.publish_time')} ({cfg.timezone})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
