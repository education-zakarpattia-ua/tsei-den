"""1200×630 picture card for a post: big date, weekday and the «fact of the day».

Used as the Telegram/Viber picture and as the og:image of the website page.
Flat colours + palette PNG keep the file small (~40 KB).
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .dates import MONTHS_GEN, weekday_name
from .logo import paste_mark

W, H = 1200, 630
BG = (14, 38, 84)
BG_SHAPE = (20, 52, 110)
BG_SHAPE2 = (17, 45, 97)
WHITE = (255, 255, 255)
YELLOW = (255, 213, 0)
MUTED = (166, 184, 216)


def _font(fonts_dir: Path, name: str, size: int) -> ImageFont.FreeTypeFont:
    path = fonts_dir / name
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        for fallback in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(fallback, size)
            except OSError:
                continue
        return ImageFont.load_default()


def wrap(text: str, font: ImageFont.FreeTypeFont, width: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= width:
            current = trial
            continue
        if current:
            lines.append(current)
        current = word
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and font.getlength(last + "…") > width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = last.rstrip(",;:—– ") + "…"
    return lines


def split_teaser(teaser: str) -> tuple[str, str]:
    m = re.match(r"^\s*(\d{1,4})\s*[—–-]\s*(.+)$", teaser or "")
    return (m.group(1), m.group(2).strip()) if m else ("", (teaser or "").strip())


def card_name(d: date) -> str:
    return f"{d.isoformat()}.jpg"


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    """Scale and crop to fill w×h (keeps the upper part, where faces usually are)."""
    scale = max(w / img.width, h / img.height)
    img = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.LANCZOS)
    left = (img.width - w) // 2
    top = max(0, (img.height - h) // 4)
    return img.crop((left, top, left + w, top + h))


def render_card(d: date, teaser: str, fonts_dir: Path, out_path: Path, brand: str = "Цей день", domain: str = "",
                photo: Path | None = None) -> Path:
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    brand_font = _font(fonts_dir, "Onest-SemiBold.ttf", 30)
    day_font = _font(fonts_dir, "Unbounded-Bold.ttf", 210)
    month_font = _font(fonts_dir, "Unbounded-Bold.ttf", 62)
    small_font = _font(fonts_dir, "Onest-Regular.ttf", 32)
    label_font = _font(fonts_dir, "Onest-SemiBold.ttf", 26)
    year_font = _font(fonts_dir, "Unbounded-Bold.ttf", 46)
    year, text = split_teaser(teaser)

    picture = None
    if photo:
        try:
            picture = Image.open(photo).convert("RGB")
        except OSError:
            picture = None

    if picture is None:
        draw.ellipse((780, -260, 1500, 460), fill=BG_SHAPE2)
        draw.ellipse((930, 380, 1290, 740), fill=BG_SHAPE)
    draw.ellipse((-220, 380, 420, 1020), fill=BG_SHAPE2)

    x0 = 72
    paste_mark(img, (x0 - 4, 44), 52)
    draw = ImageDraw.Draw(img)
    draw.text((x0 + 58, 58), brand.upper(), font=brand_font, fill=YELLOW)
    draw.text((x0 - 8, 92), str(d.day), font=day_font, fill=WHITE)
    draw.text((x0, 340), MONTHS_GEN[d.month - 1].upper(), font=month_font, fill=YELLOW)
    draw.text((x0, 428), f"{weekday_name(d)} · {d.year}", font=small_font, fill=MUTED)
    if domain:
        draw.text((x0, H - 74), domain, font=label_font, fill=MUTED)

    if picture is not None:
        # photo on the right, the fact of the day over a dark gradient at its bottom
        px, pw = 560, W - 560
        img.paste(_cover(picture, pw, H), (px, 0))
        shade = Image.new("L", (1, H))
        for y in range(H):
            t = max(0.0, (y - H * 0.18) / (H * 0.55))
            shade.putpixel((0, y), int(248 * min(1.0, t) ** 0.85))
        dark = Image.new("RGB", (pw, H), BG)
        img.paste(dark, (px, 0), shade.resize((pw, H)))
        draw = ImageDraw.Draw(img)
        text_font = _font(fonts_dir, "Onest-SemiBold.ttf", 34)
        lines = wrap(text, text_font, pw - 70, 4) if text else []
        line_h = int(text_font.size * 1.25)
        y = H - 44 - line_h * len(lines) - (56 if year else 0) - (36 if text else 0)
        if text:
            draw.text((px + 36, y), "ФАКТ ДНЯ", font=label_font, fill=YELLOW)
            y += 36
        if year:
            draw.text((px + 36, y), year, font=year_font, fill=WHITE)
            y += 56
        for line in lines:
            draw.text((px + 36, y), line, font=text_font, fill=WHITE)
            y += line_h
    else:
        col_x, col_w = 560, 570
        lines = []
        text_font = _font(fonts_dir, "Onest-SemiBold.ttf", 40)
        for size in (40, 36, 33, 30):
            text_font = _font(fonts_dir, "Onest-SemiBold.ttf", size)
            lines = wrap(text, text_font, col_w, 6)
            if not lines or not lines[-1].endswith("…") or size == 30:
                break
        line_h = int(text_font.size * 1.28)
        block_h = (38 if text else 0) + (62 if year else 0) + line_h * len(lines)
        y = max(110, (H - block_h) // 2 - 10)
        if text:
            draw.text((col_x, y), "ФАКТ ДНЯ", font=label_font, fill=YELLOW)
            y += 38
            draw.rectangle((col_x, y - 4, col_x + 64, y - 1), fill=YELLOW)
            y += 10
        if year:
            draw.text((col_x, y), year, font=year_font, fill=WHITE)
            y += 62
        for line in lines:
            draw.text((col_x, y), line, font=text_font, fill=WHITE)
            y += line_h

    draw.rectangle((0, H - 12, W // 2, H), fill=(0, 87, 183))
    draw.rectangle((W // 2, H - 12, W, H), fill=YELLOW)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "JPEG", quality=88, optimize=True)
    return out_path


def render_default_og(fonts_dir: Path, out_path: Path, brand: str, tagline: str, domain: str = "") -> Path:
    """The site-wide share picture: the logo, the name and the tagline."""
    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    draw.ellipse((780, -260, 1500, 460), fill=BG_SHAPE2)
    draw.ellipse((-220, 380, 420, 1020), fill=BG_SHAPE2)
    paste_mark(img, (78, 150), 250)
    draw = ImageDraw.Draw(img)
    title_font = _font(fonts_dir, "Unbounded-Bold.ttf", 92)
    text_font = _font(fonts_dir, "Onest-SemiBold.ttf", 40)
    small = _font(fonts_dir, "Onest-Regular.ttf", 30)
    draw.text((372, 178), brand, font=title_font, fill=WHITE)
    y = 312
    for line in wrap(tagline, text_font, 760, 2):
        draw.text((376, y), line, font=text_font, fill=YELLOW)
        y += 54
    if domain:
        draw.text((84, H - 90), domain, font=small, fill=MUTED)
    draw.rectangle((0, H - 12, W // 2, H), fill=(0, 87, 183))
    draw.rectangle((W // 2, H - 12, W, H), fill=YELLOW)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, optimize=True)
    return out_path
