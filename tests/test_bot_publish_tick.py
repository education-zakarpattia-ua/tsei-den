from datetime import date


from dayfacts.bot import entities_to_markdown
from dayfacts.posts import Post, PostStore
from dayfacts.publish import Clients, deliver
from dayfacts.publishers.viber import ViberError
from dayfacts.tick import Runner
from conftest import FakeTelegram, kyiv

ADMIN = 555


def runner(cfg, monkeypatch, now, tg=None, admin=True, channel=True, viber=None):
    if admin:
        monkeypatch.setenv("TELEGRAM_ADMIN_ID", str(ADMIN))
    if channel:
        monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@test_channel")
    return Runner(cfg, now=now, clients=Clients(telegram=tg, viber=viber))


# ── posts ─────────────────────────────────────────────────────────────────

def test_post_roundtrip(tmp_path):
    store = PostStore(tmp_path)
    post = Post(date=date(2026, 12, 18), body="**Текст**\n", meta={"title": "Т", "facts": ["eabc12"], "delivery": {"telegram": {"ok": True}}})
    store.save(post)
    text = store.path_for(post.date).read_text(encoding="utf-8")
    assert "status: draft   #" in text
    loaded = store.get(post.date)
    assert loaded.status == "draft" and loaded.body == "**Текст**\n"
    assert loaded.fact_ids == ["eabc12"] and loaded.delivery["telegram"]["ok"]
    assert loaded.publishable("auto") and not loaded.publishable("manual")
    loaded.status = "approved"
    assert loaded.publishable("manual")


def test_hand_edited_post_is_readable(tmp_path):
    path = tmp_path / "2026-12-20.md"
    path.write_text("---\ndate: 2026-12-20\nstatus: approved\n---\nМій текст\n", encoding="utf-8")
    post = PostStore(tmp_path).get(date(2026, 12, 20))
    assert post.status == "approved" and post.body.strip() == "Мій текст"


# ── planning & publishing ─────────────────────────────────────────────────

def test_plan_respects_plan_time(cfg, monkeypatch, offline):
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 9, 0))
    created = r.plan()
    assert [p.date for p in created] == [date(2026, 12, 18), date(2026, 12, 19)]  # urgent days only before 12:00
    r2 = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 12, 30))
    assert len(r2.plan()) == 6  # the rest of the week after plan_time


def test_publish_waits_for_time_and_is_idempotent(cfg, monkeypatch, offline):
    tg = FakeTelegram()
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 7, 30), tg=tg)
    r.tick()
    assert not [c for c in tg.calls if c[1] == "@test_channel"]  # 07:30 < 08:00
    tg2 = FakeTelegram()
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 7), tg=tg2)
    result = r.tick()
    assert result.published == [date(2026, 12, 18)]
    channel_posts = [c for c in tg2.calls if c[1] == "@test_channel"]
    assert len(channel_posts) == 1
    post = r.store.get(date(2026, 12, 18))
    assert post.status == "published" and post.delivery["telegram"]["ok"]
    tg3 = FakeTelegram()
    runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 37), tg=tg3).tick()
    assert not [c for c in tg3.calls if c[1] == "@test_channel"]  # never twice


def test_manual_mode_needs_approval(cfg, monkeypatch, offline):
    cfg.data["approval"]["mode"] = "manual"
    tg = FakeTelegram()
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 7), tg=tg)
    r.tick()
    assert r.store.get(date(2026, 12, 18)).status == "draft"
    reminders = [c for c in tg.calls if c[0] == "send_message" and "ще не затверджено" in c[2]]
    assert len(reminders) == 1
    # approve via button → next run publishes
    post = r.store.get(date(2026, 12, 18))
    mid = post.meta["preview"][str(ADMIN)]
    tg2 = FakeTelegram(updates=[{"update_id": 1, "callback_query": {
        "id": "cb1", "from": {"id": ADMIN}, "message": {"chat": {"id": ADMIN}, "message_id": mid}, "data": "ap:2026-12-18"}}])
    r2 = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 37), tg=tg2)
    result = r2.tick()
    assert result.published == [date(2026, 12, 18)]


def test_skip_button_blocks_publication(cfg, monkeypatch, offline):
    tg = FakeTelegram()
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=tg)
    r.tick()  # drafts for 17..24
    tg2 = FakeTelegram(updates=[{"update_id": 7, "callback_query": {
        "id": "cb", "from": {"id": ADMIN}, "message": {"chat": {"id": ADMIN}, "message_id": 1}, "data": "sk:2026-12-18"}}])
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=tg2).tick()
    tg3 = FakeTelegram()
    r3 = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 7), tg=tg3)
    r3.tick()
    assert r3.store.get(date(2026, 12, 18)).status == "skipped"
    assert not [c for c in tg3.calls if c[1] == "@test_channel"]


def test_non_admin_cannot_approve(cfg, monkeypatch, offline):
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=FakeTelegram())
    r.tick()
    tg = FakeTelegram(updates=[{"update_id": 9, "callback_query": {
        "id": "x", "from": {"id": 999}, "message": {"chat": {"id": 999}, "message_id": 1}, "data": "ap:2026-12-18"}}])
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=tg).tick()
    assert PostStore(cfg.posts_dir).get(date(2026, 12, 18)).status == "draft"


def test_reply_replaces_text(cfg, monkeypatch, offline):
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=FakeTelegram())
    r.tick()
    post = r.store.get(date(2026, 12, 18))
    mid = post.meta["preview"][str(ADMIN)]
    text = "Новий текст з жирним словом"
    msg = {"message_id": 999, "from": {"id": ADMIN}, "chat": {"id": ADMIN}, "text": text,
           "entities": [{"type": "bold", "offset": 14, "length": 6}], "reply_to_message": {"message_id": mid}}
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=FakeTelegram(updates=[{"update_id": 3, "message": msg}])).tick()
    edited = PostStore(cfg.posts_dir).get(date(2026, 12, 18))
    assert edited.body.strip() == "Новий текст з **жирним** словом"
    assert edited.status == "approved" and edited.generator == "manual"


def test_approve_all_command(cfg, monkeypatch, offline):
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=FakeTelegram())
    r.tick()
    msg = {"message_id": 5, "from": {"id": ADMIN}, "chat": {"id": ADMIN}, "text": "/approve all"}
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=FakeTelegram(updates=[{"update_id": 4, "message": msg}])).tick()
    statuses = {p.status for p in PostStore(cfg.posts_dir).all()}
    assert statuses <= {"approved", "published"}


def test_regen_avoids_previous_facts(cfg, monkeypatch, offline):
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=FakeTelegram())
    r.tick()
    before = r.store.get(date(2026, 12, 18))
    tg = FakeTelegram(updates=[{"update_id": 11, "callback_query": {
        "id": "r", "from": {"id": ADMIN}, "message": {"chat": {"id": ADMIN}, "message_id": 1}, "data": "rg:2026-12-18"}}])
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=tg).tick()
    after = PostStore(cfg.posts_dir).get(date(2026, 12, 18))
    assert after.meta.get("variant") == 2
    assert not set(after.fact_ids) & set(before.fact_ids)


def test_entities_to_markdown_with_emoji_and_links():
    text = "💡 Супутник SCORE тут"
    ents = [{"type": "bold", "offset": 3, "length": 9}, {"type": "text_link", "offset": 12, "length": 5, "url": "https://x.example"}]
    assert entities_to_markdown(text, ents) == "💡 **Супутник** [SCORE](https://x.example) тут"


# ── delivery details ──────────────────────────────────────────────────────

def _post(body="Короткий пост"):
    return Post(date=date(2026, 12, 18), body=body, meta={"teaser": "1958 — тест"})


def test_short_post_goes_as_photo_caption(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@c")
    img = tmp_path / "card.png"
    img.write_bytes(b"png")
    tg = FakeTelegram()
    post = _post()
    deliver(post, cfg, Clients(telegram=tg), kyiv(2026, 12, 18, 8, 0), img, None)
    assert tg.calls[0][0] == "send_photo" and post.status == "published"


def test_long_post_without_public_image_gets_short_caption(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@c")
    img = tmp_path / "card.png"
    img.write_bytes(b"png")
    tg = FakeTelegram()
    body = "\n\n".join(f"• Пункт {i} " + "текст " * 25 for i in range(12))
    deliver(_post(body), cfg, Clients(telegram=tg), kyiv(2026, 12, 18, 8, 0), img, None)
    kind, _, caption, _ = tg.calls[0]
    assert kind == "send_photo" and "Читати далі" in caption


def test_failed_channel_is_retried_only_itself(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@c")
    cfg.data["channels"]["viber"]["enabled"] = True

    class BrokenViber:
        def send_text(self, text):
            raise ViberError("token invalid")

        def send_picture(self, url, text):
            raise ViberError("token invalid")

    tg = FakeTelegram()
    post = _post()
    clients = Clients(telegram=tg, viber=BrokenViber())
    deliver(post, cfg, clients, kyiv(2026, 12, 18, 8, 0), None, None)
    assert post.delivery["telegram"]["ok"] and not post.delivery["viber"]["ok"]
    assert post.status != "published"
    deliver(post, cfg, clients, kyiv(2026, 12, 18, 8, 30), None, None)
    assert len([c for c in tg.calls if c[1] == "@c"]) == 1  # Telegram not repeated
    assert post.delivery["viber"]["attempts"] == 2
    for _ in range(3):
        deliver(post, cfg, clients, kyiv(2026, 12, 18, 9, 0), None, None)
    assert post.status == "published"  # gave up on Viber after MAX_ATTEMPTS, Telegram succeeded


def test_site_only_when_no_channels_configured(cfg, monkeypatch):
    post = _post()
    assert deliver(post, cfg, Clients(), kyiv(2026, 12, 18, 8, 0), None, None)
    assert post.status == "published" and post.meta["site_only"]


def test_whatsapp_manual_sends_text_to_admin(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_ADMIN_ID", str(ADMIN))
    cfg.data["channels"]["telegram"]["enabled"] = False
    cfg.data["channels"]["whatsapp"]["enabled"] = True
    tg = FakeTelegram()
    post = _post("**Жирний** текст")
    deliver(post, cfg, Clients(telegram=tg), kyiv(2026, 12, 18, 8, 0), None, None)
    texts = [c[2] for c in tg.calls if c[0] == "send_message"]
    assert "*Жирний* текст" in texts and post.delivery["whatsapp"]["ref"] == "manual"


def test_site_url_is_derived_from_repository(cfg, monkeypatch):
    cfg.data["site"]["url"] = "https://example.github.io/dayfacts"
    cfg.data["site"]["cname"] = ""
    monkeypatch.setenv("GITHUB_REPOSITORY", "SomeOwner/tsei-den")
    assert cfg.site_url == "https://someowner.github.io/tsei-den"
    cfg.data["site"]["cname"] = "den.example.com"
    assert cfg.site_url == "https://den.example.com"
    cfg.data["site"]["url"] = "https://my.site/"
    assert cfg.site_url == "https://my.site"


def test_channel_link_is_normalized(monkeypatch):
    from dayfacts.publish import telegram_channel

    for raw, expected in [("https://t.me/tsei_den", "@tsei_den"), ("tsei_den", "@tsei_den"),
                          ("@tsei_den", "@tsei_den"), ("-1001234567890", "-1001234567890")]:
        monkeypatch.setenv("TELEGRAM_CHANNEL_ID", raw)
        assert telegram_channel() == expected


def test_publish_command_retries_after_failure(cfg, monkeypatch, offline):
    tg = FakeTelegram(fail=True)
    r = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 8, 7), tg=tg)
    r.plan()
    for minute in (7, 37):
        r.now = kyiv(2026, 12, 18, 8, minute)
        r.publish_due()
    post = r.store.get(date(2026, 12, 18))
    post.delivery["telegram"]["attempts"] = 4
    post.meta["failed"] = True
    r.store.save(post)
    tg.fail = False
    r.state["force_publish"] = "2026-12-18"  # what /publish does
    published = r.publish_due()
    assert published and published.status == "published"


def test_drafts_made_before_bot_setup_get_previews(cfg, monkeypatch, offline):
    # first runs: no bot configured yet
    Runner(cfg, now=kyiv(2026, 12, 17, 13, 0), clients=Clients()).tick()
    drafts = PostStore(cfg.posts_dir).all()
    assert drafts and not any(p.meta.get("preview") for p in drafts)
    # the admin adds the secrets: the next run sends what they have not seen, once
    tg = FakeTelegram()
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=tg).tick()
    previews = [c for c in tg.calls if c[0] == "send_message" and "Чернетка на" in c[2]]
    assert len(previews) == len([p for p in drafts if p.status == "draft"])
    tg2 = FakeTelegram()
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 14, 0), tg=tg2).tick()
    assert not [c for c in tg2.calls if c[0] == "send_message" and "Чернетка на" in c[2]]


def test_preview_retry_when_admin_has_not_started_bot(cfg, monkeypatch, offline):
    tg = FakeTelegram(fail=True)  # Telegram refuses: the admin never pressed /start
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 0), tg=tg).tick()
    assert not any(p.meta.get("preview") for p in PostStore(cfg.posts_dir).all())
    tg2 = FakeTelegram()
    runner(cfg, monkeypatch, kyiv(2026, 12, 17, 13, 30), tg=tg2).tick()
    assert all(p.meta.get("preview") for p in PostStore(cfg.posts_dir).all() if p.status == "draft")


def test_site_only_post_goes_to_channels_once_they_are_set_up(cfg, monkeypatch, offline):
    r = Runner(cfg, now=kyiv(2026, 12, 18, 9, 0), clients=Clients())  # no tokens yet
    r.tick()
    post = PostStore(cfg.posts_dir).get(date(2026, 12, 18))
    assert post.status == "published" and post.meta["site_only"]
    tg = FakeTelegram()
    result = runner(cfg, monkeypatch, kyiv(2026, 12, 18, 9, 30), tg=tg).tick()  # tokens added
    assert result.published == [date(2026, 12, 18)]
    assert len([c for c in tg.calls if c[1] == "@test_channel"]) == 1
    post = PostStore(cfg.posts_dir).get(date(2026, 12, 18))
    assert post.delivery["telegram"]["ok"] and "site_only" not in post.meta
    tg2 = FakeTelegram()
    runner(cfg, monkeypatch, kyiv(2026, 12, 18, 10, 0), tg=tg2).tick()
    assert not [c for c in tg2.calls if c[1] == "@test_channel"]  # and only once
