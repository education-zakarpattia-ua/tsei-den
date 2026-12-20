"""Generates every logo file from dayfacts/logo.py (run again after changing the logo
or site.name in config.yml):

    pip install fonttools
    python tools/make_logo.py

static/logo.svg, logo-white.svg     — logo with the name (light / dark backgrounds)
static/favicon.svg, favicon.ico     — browser tab icon
static/apple-touch-icon.png         — iPhone home screen
static/icon-192.png, icon-512.png   — Android home screen (web app manifest)
assets/logo/avatar.png              — avatar for the Telegram / Viber / WhatsApp channel and the bot
assets/logo/logo.png, logo-white.png — logo as a picture (documents, social networks)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fontTools.pens.svgPathPen import SVGPathPen  # noqa: E402
from fontTools.pens.transformPen import TransformPen  # noqa: E402
from fontTools.ttLib import TTFont  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from dayfacts.config import load_config  # noqa: E402
from dayfacts.logo import NAVY, icon_image, mark_elements, mark_image, mark_svg  # noqa: E402

FONT = ROOT / "assets" / "fonts" / "Unbounded-Bold.ttf"
STATIC = ROOT / "static"
ASSETS = ROOT / "assets" / "logo"

MARK = 512          # the mark is 512 units tall
GAP = 60            # space between the mark and the name
TEXT_H = 190        # height of the capital letters in logo units


def text_path(text: str) -> tuple[str, float]:
    """The name as one SVG path (letters as outlines: no font needed to display it)."""
    font = TTFont(str(FONT))
    glyphs = font.getGlyphSet()
    cmap = font.getBestCmap()
    hmtx = font["hmtx"]
    cap = font["OS/2"].sCapHeight or 700
    scale = TEXT_H / cap
    baseline = MARK / 2 + TEXT_H / 2 + 8  # capitals centred on the mark (sun sits a bit low)
    pen = SVGPathPen(glyphs)
    x = MARK + GAP
    for ch in text:
        name = cmap.get(ord(ch))
        if name is None:
            continue
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, x, baseline)))
        x += hmtx[name][0] * scale
    return pen.getCommands(), x


def logo_svg(text: str, color: str, on_dark: bool) -> str:
    d, right = text_path(text)
    width = round(right + 20)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {MARK}" role="img" aria-label="{text}">'
        f"<title>{text}</title>{mark_elements(on_dark)}"
        f'<path fill="{color}" d="{d}"/></svg>\n'
    )


def logo_png(text: str, color: str, height: int, on_dark: bool) -> Image.Image:
    font = ImageFont.truetype(str(FONT), round(height * 0.5))
    tw = round(font.getlength(text))
    img = Image.new("RGBA", (height + round(height * 0.12) + tw + 20, height), (0, 0, 0, 0))
    img.alpha_composite(mark_image(height, on_dark), (0, 0))
    draw = ImageDraw.Draw(img)
    cap = -draw.textbbox((0, 0), "Ц", font=font, anchor="ls")[1]
    draw.text((height + round(height * 0.12), round(height / 2 + cap / 2 + height * 0.015)), text,
              font=font, fill=color, anchor="ls")
    return img


def main() -> None:
    name = str(load_config().get("site.name", "Цей день"))
    STATIC.mkdir(exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    (STATIC / "logo.svg").write_text(logo_svg(name, NAVY, on_dark=False), encoding="utf-8")
    (STATIC / "logo-white.svg").write_text(logo_svg(name, "#FFFFFF", on_dark=True), encoding="utf-8")
    (STATIC / "favicon.svg").write_text(mark_svg(title=name) + "\n", encoding="utf-8")
    mark_image(256).save(STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    icon_image(180, scale=0.76).convert("RGB").save(STATIC / "apple-touch-icon.png", optimize=True)
    for size in (192, 512):
        icon_image(size, scale=0.70).convert("RGB").save(STATIC / f"icon-{size}.png", optimize=True)
    icon_image(1024, scale=0.62).convert("RGB").save(ASSETS / "avatar.png", optimize=True)
    logo_png(name, NAVY, 400, on_dark=False).save(ASSETS / "logo.png", optimize=True)
    logo_png(name, "#FFFFFF", 400, on_dark=True).save(ASSETS / "logo-white.png", optimize=True)
    for f in sorted(list(STATIC.glob("logo*.svg")) + list(STATIC.glob("*.png")) + list(STATIC.glob("*.ico"))
                    + list(STATIC.glob("favicon.svg")) + list(ASSETS.glob("*.png"))):
        print(f"{f.relative_to(ROOT)}: {f.stat().st_size // 1024 or 1} KB")


if __name__ == "__main__":
    main()
