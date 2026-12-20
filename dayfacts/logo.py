"""The «Цей день» logo: a calendar sheet with two rings and a sun rising over the horizon.

The geometry lives here once (on a 512×512 grid) and is used both for SVG files
(site header, favicon) and for raster images drawn with Pillow (icons, avatars,
the mark on post cards), so every version looks the same.
"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageDraw

NAVY = "#0E2654"
BLUE = "#0057B7"
YELLOW = "#FFD500"

# ── geometry on a 512×512 grid ────────────────────────────────────────────
BODY = (56, 96, 456, 472)        # the calendar sheet
BODY_R = 72                      # corner radius
BAND_BOTTOM = 184                # blue header band: from the top of the sheet to here
RINGS = [(148, 48, 196, 152), (316, 48, 364, 152)]  # binder rings (pills)
RING_STROKE = 14
SUN_C, SUN_R = (256, 400), 112   # the sun: upper half of this circle
HORIZON = (112, 414, 400, 434)   # horizon line under the sun
RAY_W = 20
RAYS = [((256, 268), (256, 236)), ((349, 307), (372, 284)), ((163, 307), (140, 284))]


def mark_svg(size: int | None = None, title: str = "") -> str:
    """The mark as a standalone SVG document."""
    attrs = f' width="{size}" height="{size}"' if size else ""
    label = f' role="img" aria-label="{title}"' if title else ' aria-hidden="true"'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"{attrs}{label}>'
        + mark_elements()
        + "</svg>"
    )


def mark_elements(on_dark: bool = False) -> str:
    """SVG elements of the mark (to embed into a bigger SVG). on_dark adds a white
    outline so the dark sheet stays visible on a dark background."""
    x0, y0, x1, y1 = BODY
    r = BODY_R
    cx, cy = SUN_C
    lower = (f"M{x0},{BAND_BOTTOM}H{x1}V{y1 - r}a{r},{r} 0 0 1 -{r},{r}"
             f"H{x0 + r}a{r},{r} 0 0 1 -{r},-{r}Z")
    parts = [
        f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" rx="{r}" fill="{BLUE}"/>',
        f'<path d="{lower}" fill="{NAVY}"/>',
        (f'<rect x="{x0 + 7}" y="{y0 + 7}" width="{x1 - x0 - 14}" height="{y1 - y0 - 14}" rx="{r - 7}" '
         f'fill="none" stroke="#FFFFFF" stroke-width="14"/>') if on_dark else "",
        f'<path d="M{cx - SUN_R},{cy}A{SUN_R},{SUN_R} 0 0 1 {cx + SUN_R},{cy}Z" fill="{YELLOW}"/>',
        f'<rect x="{HORIZON[0]}" y="{HORIZON[1]}" width="{HORIZON[2] - HORIZON[0]}" '
        f'height="{HORIZON[3] - HORIZON[1]}" rx="{(HORIZON[3] - HORIZON[1]) // 2}" fill="{YELLOW}"/>',
    ]
    for (ax, ay), (bx, by) in RAYS:
        parts.append(f'<line x1="{ax}" y1="{ay}" x2="{bx}" y2="{by}" stroke="{YELLOW}" '
                     f'stroke-width="{RAY_W}" stroke-linecap="round"/>')
    half = RING_STROKE // 2
    for rx0, ry0, rx1, ry1 in RINGS:  # SVG strokes are centred on the edge: inset by half
        parts.append(
            f'<rect x="{rx0 + half}" y="{ry0 + half}" width="{rx1 - rx0 - RING_STROKE}" '
            f'height="{ry1 - ry0 - RING_STROKE}" rx="{(rx1 - rx0 - RING_STROKE) // 2}" '
            f'fill="{YELLOW}" stroke="{NAVY}" stroke-width="{RING_STROKE}"/>'
        )
    return "".join(parts)


def _draw_mark(draw: ImageDraw.ImageDraw, s: float, on_dark: bool = False) -> None:
    def sc(*v):
        return [round(x * s) for x in v]

    x0, y0, x1, y1 = BODY
    draw.rounded_rectangle(sc(x0, y0, x1, y1), radius=round(BODY_R * s), fill=BLUE)
    draw.rounded_rectangle(sc(x0, BAND_BOTTOM, x1, y1), radius=round(BODY_R * s), fill=NAVY)
    draw.rectangle(sc(x0, BAND_BOTTOM, x1, BAND_BOTTOM + BODY_R), fill=NAVY)  # square top corners
    if on_dark:  # white outline: the dark sheet stays visible on a dark background
        draw.rounded_rectangle(sc(x0, y0, x1, y1), radius=round(BODY_R * s), outline="#FFFFFF", width=round(14 * s))
    cx, cy = SUN_C
    draw.pieslice(sc(cx - SUN_R, cy - SUN_R, cx + SUN_R, cy + SUN_R), 180, 360, fill=YELLOW)
    hx0, hy0, hx1, hy1 = HORIZON
    draw.rounded_rectangle(sc(hx0, hy0, hx1, hy1), radius=round((hy1 - hy0) / 2 * s), fill=YELLOW)
    w = round(RAY_W * s)
    for (ax, ay), (bx, by) in RAYS:
        draw.line(sc(ax, ay, bx, by), fill=YELLOW, width=w)
        for px, py in ((ax, ay), (bx, by)):  # round caps
            draw.ellipse(sc(px - RAY_W / 2, py - RAY_W / 2, px + RAY_W / 2, py + RAY_W / 2), fill=YELLOW)
    for rx0, ry0, rx1, ry1 in RINGS:
        draw.rounded_rectangle(sc(rx0, ry0, rx1, ry1), radius=round((rx1 - rx0) / 2 * s),
                               fill=YELLOW, outline=NAVY, width=round(RING_STROKE * s))


@lru_cache(maxsize=16)
def mark_image(size: int, on_dark: bool = False) -> Image.Image:
    """The mark as a transparent RGBA image (drawn 4× larger, then reduced: smooth edges)."""
    big = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    _draw_mark(ImageDraw.Draw(big), size * 4 / 512, on_dark)
    return big.resize((size, size), Image.LANCZOS)


def icon_image(size: int, background: str = YELLOW, scale: float = 0.72) -> Image.Image:
    """Square icon: the mark on a solid background (app icons, channel avatars)."""
    img = Image.new("RGBA", (size, size), background)
    m = round(size * scale)
    mark = mark_image(m)
    img.alpha_composite(mark, ((size - m) // 2, (size - m) // 2 + round(size * 0.01)))
    return img


def paste_mark(img: Image.Image, xy: tuple[int, int], size: int, on_dark: bool = True) -> None:
    """Draw the mark onto an RGB/RGBA picture (post cards are dark: outlined by default)."""
    mark = mark_image(size, on_dark)
    if img.mode == "RGBA":
        img.alpha_composite(mark, xy)
    else:
        img.paste(mark, xy, mark)
