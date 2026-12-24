"""Alternative visual styles for the info card renderer.

Every style draws the same prepared content (cover / avatar / title /
description / chips / hot comments) with its own layout and palette, so users
can pick a look in the plugin settings:

* ``毛玻璃`` — default frosted-glass sheet: blurred brand-colour (or cover)
  backdrop, translucent frosted panel, fine grain and soft inner highlights.
* ``社交卡片`` — clean feed-post look: white (or night) surface, full-bleed
  cover, author row with platform mark, hashtag chips and a flat comment list.
* ``暗夜霓虹`` — deep dark surface with the platform brand colour as neon glow,
  dotted texture, glowing pill and accent-striped comment panel.
* ``渐变海报`` — the whole card is the platform's brand gradient, with a solid
  brand badge and opaque glass panels.
* ``终端窗口`` — macOS-style terminal window with traffic lights, a ``>`` prompt
  line and bracketed chips.
* ``极简杂志`` — editorial print layout with warm paper, hairline rules and
  pull-quote comments.
* ``便当盒`` — bento-grid dashboard tiles with an accent platform tile and a
  two-column comment grid.
* ``极光`` — deep night sky with blurred aurora ribbons and translucent cards.
* ``电影票根`` — perforated cinema ticket with side notches, dashed tear line,
  ticket stub and barcode detail.
* ``黑胶唱片`` — record sleeve with a peeking vinyl disc, label sticker, artist
  row and a tracklist-style comment section.
"""

from __future__ import annotations

import hashlib
import math
from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Callable

from ..ios_design import (
    blend,
    draw_round_outline,
    draw_squircle_outline,
    lighten,
    round_rect_mask,
    squircle_mask,
)
from ..platform_icons import platform_icon
from ..text_layout import draw_text, fit_clusters, text_atoms

CARD_WIDTH = 920
PADDING = 32
CONTENT_WIDTH = CARD_WIDTH - PADDING * 2
# 卡片正文按版面自然换行；28 行足以完整展示千字以内的长文笔记。
DESC_MAX_LINES = 28
BODY_MAX_LINES = 28
COMMENT_MAX_LINES = 4
_BACKDROP_CACHE: "OrderedDict[tuple[str, int, int], Any]" = OrderedDict()
_BACKDROP_CACHE_LIMIT = 8

STYLE_FROSTED = "毛玻璃"
STYLE_GLASS = STYLE_FROSTED  # backward-compatible constant name
STYLE_SOCIAL = "社交卡片"
STYLE_NEON = "暗夜霓虹"
STYLE_POSTER = "渐变海报"
STYLE_TERMINAL = "终端窗口"
STYLE_EDITORIAL = "极简杂志"
STYLE_BENTO = "便当盒"
STYLE_AURORA = "极光"
STYLE_TICKET = "电影票根"
STYLE_VINYL = "黑胶唱片"
CARD_STYLES: tuple[str, ...] = (
    STYLE_FROSTED,
    STYLE_SOCIAL,
    STYLE_NEON,
    STYLE_POSTER,
    STYLE_TERMINAL,
    STYLE_EDITORIAL,
    STYLE_BENTO,
    STYLE_AURORA,
    STYLE_TICKET,
    STYLE_VINYL,
)
DEFAULT_CARD_STYLE = STYLE_FROSTED
LEGACY_STYLE_ALIASES = {"液态玻璃": STYLE_FROSTED}


def normalize_style(value: Any) -> str:
    text = str(value or "").strip()
    text = LEGACY_STYLE_ALIASES.get(text, text)
    return text if text in CARD_STYLES else DEFAULT_CARD_STYLE


def _luma(rgb: tuple[int, int, int]) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(v: int) -> float:
        c = max(0, min(255, v)) / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])


def _contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _rel_luminance(a), _rel_luminance(b)
    lighter, darker = (la, lb) if la >= lb else (lb, la)
    return (lighter + 0.05) / (darker + 0.05)


def _ensure_contrast(
    color: tuple[int, int, int],
    bg: tuple[int, int, int],
    min_ratio: float = 4.8,
) -> tuple[int, int, int]:
    """Adjust brightness (preserving hue) until WCAG contrast vs ``bg`` >= min_ratio."""
    if _contrast_ratio(color, bg) >= min_ratio:
        return tuple(int(x) for x in color)
    bg_lum = _rel_luminance(bg)
    toward_dark = bg_lum > 0.35
    target = (0, 0, 0) if toward_dark else (255, 255, 255)
    lo, hi = 0.0, 1.0
    best = tuple(int(x) for x in target)
    for _ in range(14):
        mid = (lo + hi) / 2
        cand = blend(color, target, mid)
        if _contrast_ratio(cand, bg) >= min_ratio:
            best = cand
            hi = mid
        else:
            lo = mid
    return tuple(int(x) for x in best)


def _accent_on(accent: tuple[int, int, int], is_dark: bool) -> tuple[int, int, int]:
    """Make a brand accent legible (>=4.8:1) on the given surface."""
    if is_dark:
        lifted = lighten(accent, 0.16)
        if _contrast_ratio(lifted, (22, 26, 38)) >= 4.8:
            return lifted
        return _ensure_contrast(lifted, (22, 26, 38), 4.8)
    return _ensure_contrast(accent, (255, 255, 255), 4.8)


@dataclass
class CardContext:
    pil: tuple
    platform: str
    accent: tuple[int, int, int]
    is_dark: bool
    cover: Any | None
    cover_bytes: bytes | None
    avatar: Any | None
    title_lines: list[str]
    desc_lines: list[str]
    author_text: str
    chips: list[str]
    comment_blocks: list[dict[str, Any]]
    font: Callable[..., Any]
    prepare_cover: Callable[..., Any]
    show_cover: bool
    body_only: bool = False
    title_raw: str = ""
    desc_raw: str = ""
    cover_source: Any | None = None

    def icon(self, size: int, color: tuple[int, int, int]) -> Any | None:
        return platform_icon(
            self.pil, self.platform, size, color, font=self.font(24, bold=True)
        )


# ---------------------------------------------------------------------------
# Painter primitives
# ---------------------------------------------------------------------------
def _vgradient(pil: tuple, size: tuple[int, int], stops: list[tuple[int, int, int]]) -> Any:
    Image = pil[0]
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    strip_h = max(2, min(256, h))
    strip = Image.new("RGB", (1, strip_h))
    n = len(stops)
    pixels = []
    for y in range(strip_h):
        t = y / max(1, strip_h - 1) * (n - 1)
        i = min(int(t), n - 2)
        f = t - i
        a, b = stops[i], stops[i + 1]
        pixels.append(tuple(int(round(a[k] + (b[k] - a[k]) * f)) for k in range(3)))
    strip.putdata(pixels)
    try:
        resample = Image.Resampling.BILINEAR
    except AttributeError:  # pragma: no cover
        resample = Image.BILINEAR
    return strip.resize((w, h), resample).convert("RGBA")


def _add_glow(
    canvas: Any,
    pil: tuple,
    color: tuple[int, int, int],
    cx: float,
    cy: float,
    radius: float,
    strength: float,
) -> None:
    """Soft radial glow painted in place (coords/radius are canvas pixels)."""
    Image = pil[0]
    w, h = canvas.size
    scale = 4
    sw, sh = max(1, w // scale), max(1, h // scale)
    buf = bytearray(sw * sh)
    rcx, rcy, rr = cx / scale, cy / scale, max(1.0, radius / scale)
    rr2 = rr * rr
    k = 255.0 * strength
    for y in range(sh):
        dy = y - rcy
        dy2 = dy * dy
        row = y * sw
        for x in range(sw):
            dx = x - rcx
            q = (dx * dx + dy2) / rr2
            if q < 1.0:
                f = 1.0 - q
                buf[row + x] = int(k * f * f)
    try:
        resample = Image.Resampling.BILINEAR
    except AttributeError:  # pragma: no cover
        resample = Image.BILINEAR
    mask = Image.frombytes("L", (sw, sh), bytes(buf)).resize((w, h), resample)
    layer = Image.new("RGB", (w, h), color)
    try:
        canvas.paste(layer, (0, 0), mask)
    finally:
        mask.close()
        layer.close()


def _compose_background(
    pil: tuple,
    width: int,
    height: int,
    stops: list[tuple[int, int, int]],
    glows: list[tuple[tuple[int, int, int], float, float, float, float]],
) -> Any:
    """Gradient + radial glows composed at 1/4 size, then upscaled once.

    ``glows`` entries are ``(color, fx, fy, radius_px, strength)`` where
    ``fx`` / ``fy`` are 0..1 positions across the card.
    """
    Image = pil[0]
    factor = 4
    sw, sh = max(1, width // factor), max(1, height // factor)
    small = _vgradient(pil, (sw, sh), stops)
    for color, fx, fy, radius, strength in glows:
        _add_glow(small, pil, color, fx * sw, fy * sh, radius / factor, strength)
    try:
        resample = Image.Resampling.BILINEAR
    except AttributeError:  # pragma: no cover
        resample = Image.BILINEAR
    canvas = small.resize((width, height), resample)
    small.close()
    return canvas


def _add_dots(canvas: Any, pil: tuple, color: tuple[int, int, int], alpha: float) -> None:
    _Image, ImageDraw, _ = pil
    w, h = canvas.size
    dot = blend((10, 11, 18), color, alpha)
    draw = ImageDraw.Draw(canvas)
    step = 30
    points: list[tuple[int, int]] = []
    for y in range(18, h, step):
        for x in range(18, w, step):
            points.append((x, y))
            points.append((x + 1, y))
    if points:
        draw.point(points, fill=dot)


def _mask_canvas(canvas: Any, pil: tuple, radius: int) -> None:
    mask = squircle_mask(pil, canvas.size, radius)
    try:
        canvas.putalpha(mask)
    finally:
        mask.close()


def _finish(canvas: Any) -> bytes:
    output = BytesIO()
    # PNG is lossless; level 1 keeps pixels identical while encoding much faster
    # than the default filter pass (cards are immediately compressed by chat apps).
    canvas.save(output, format="PNG", compress_level=1)
    try:
        canvas.close()
    except Exception:
        pass
    return output.getvalue()


def _layout_chips(
    chips: list[str], font: Any, pad_x: int, gap: int, max_width: float
) -> list[list[tuple[str, int]]]:
    rows: list[list[tuple[str, int]]] = []
    row: list[tuple[str, int]] = []
    row_width = 0
    for label in chips:
        width = int(font.getlength(label)) + pad_x * 2
        if row and row_width + gap + width > max_width:
            rows.append(row)
            row = []
            row_width = 0
        row_width += width + (gap if row else 0)
        row.append((label, width))
    if row:
        rows.append(row)
    return rows


def _comment_panel_height(blocks: list[dict[str, Any]]) -> int:
    return (
        40
        + sum(40 + len(block["lines"]) * 42 for block in blocks)
        + (len(blocks) - 1) * 33
    )


def _heading_metrics(ctx: CardContext, size: int, normal_lh: int) -> tuple[Any, int]:
    if ctx.body_only:
        # Body-only posts: Medium weight + relaxed leading for legibility.
        return ctx.font(30, bold=False, body=True), 46
    return ctx.font(size, bold=True), normal_lh


def _stack_height(
    ctx: CardContext,
    chip_rows: list[list[tuple[str, int]]],
    comment_blocks: list[dict[str, Any]],
    cover_h: int = 0,
) -> int:
    """Heights matching the default glass layout rhythm."""
    height = PADDING
    if cover_h:
        height += cover_h + 24
    height += 46
    if ctx.title_lines:
        height += 20 + len(ctx.title_lines) * (46 if ctx.body_only else 54)
    if ctx.desc_lines:
        height += 12 + len(ctx.desc_lines) * 47
    if chip_rows or comment_blocks:
        height += 27
    if chip_rows:
        height += len(chip_rows) * 42 + (len(chip_rows) - 1) * 10
    if chip_rows and comment_blocks:
        height += 22
    if comment_blocks:
        height += 34 + _comment_panel_height(comment_blocks)
    height += PADDING
    return max(height, 180)


def _pill_layout(
    ctx: CardContext, badge_font: Any, icon_size: int = 26
) -> tuple[str, Any, int]:
    icon = ctx.icon(icon_size, (255, 255, 255))
    icon_lead = icon_size + 8 if icon is not None else 0
    limit = CONTENT_WIDTH * 0.46 - icon_lead
    label = fit_clusters(ctx.platform, badge_font.getlength, limit)
    width = icon_lead + int(badge_font.getlength(label)) + 18 * 2
    return label, icon, width


def _ellipsize(text: str, font: Any, max_width: float) -> str:
    return fit_clusters(text, font.getlength, max_width)


def _draw_avatar(ctx: CardContext, canvas: Any, draw: Any, x: int, row_y: int, row_h: int) -> int:
    """Paste the round avatar centred in the header row; return consumed width."""
    if ctx.avatar is None:
        return 0
    y = row_y + (row_h - ctx.avatar.size[1]) // 2
    _paste_circle(canvas, ctx.pil, ctx.avatar, x, y)
    return ctx.avatar.size[1] + 14


def _paste_circle(canvas: Any, pil: tuple, img: Any, x: int, y: int) -> None:
    Image, ImageDraw, _ = pil
    size = img.size[0]
    if size <= 0:
        return
    big = max(4, size * 4)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    try:
        resample = Image.Resampling.LANCZOS
    except AttributeError:  # pragma: no cover
        resample = Image.LANCZOS
    mask = mask.resize((size, size), resample)
    try:
        canvas.paste(img, (x, y), mask)
    finally:
        mask.close()


def _paste_rounded(canvas: Any, pil: tuple, img: Any, x: int, y: int, radius: int) -> None:
    mask = squircle_mask(pil, img.size, radius)
    try:
        canvas.paste(img, (x, y), mask)
    finally:
        mask.close()


def _clip_region(
    canvas: Any,
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
    pad: int,
) -> tuple[int, int, int, int] | None:
    width, height = canvas.size
    left = max(0, int(math.floor(min_x)) - pad)
    top = max(0, int(math.floor(min_y)) - pad)
    right = min(width, int(math.ceil(max_x)) + pad + 1)
    bottom = min(height, int(math.ceil(max_y)) + pad + 1)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def _blend_mask(
    canvas: Any,
    pil: tuple,
    mask: Any,
    color: tuple[int, ...],
    dest: tuple[int, int],
) -> None:
    """Alpha-composite a solid colour through an ``L`` coverage mask."""
    Image = pil[0]
    rgba = tuple(color) if len(color) == 4 else tuple(color) + (255,)
    if rgba[3] <= 0:
        return
    if canvas.mode == "RGBA":
        # All style canvases are opaque RGBA surfaces; pasting RGB through an
        # L coverage mask is pixel-identical to RGBA alpha_composite there and
        # avoids allocating a full-size RGBA layer for every chip/panel.
        if rgba[3] == 255:
            canvas.paste(rgba[:3], dest, mask)
            return
        alpha = int(rgba[3])
        lut = [int(round(v * alpha / 255.0)) for v in range(256)]
        effective = mask.point(lut)
        try:
            canvas.paste(rgba[:3], dest, effective)
        finally:
            effective.close()
        return
    layer = Image.new("RGBA", mask.size, rgba[:3] + (0,))
    if rgba[3] == 255:
        layer.putalpha(mask)
    else:
        from PIL import ImageChops

        layer.putalpha(
            ImageChops.multiply(mask, Image.new("L", mask.size, rgba[3]))
        )
    try:
        canvas.alpha_composite(layer, dest)
    except ValueError:
        # Destination may sit partially outside an irregularly clipped canvas.
        x, y = dest
        cw, ch = canvas.size
        mw, mh = mask.size
        sx0, sy0 = max(0, -x), max(0, -y)
        sx1, sy1 = min(mw, cw - x), min(mh, ch - y)
        if sx1 > sx0 and sy1 > sy0:
            crop = layer.crop((sx0, sy0, sx1, sy1))
            canvas.alpha_composite(crop, (max(0, x), max(0, y)))
            crop.close()
    finally:
        layer.close()


def _alpha_round_rect(
    canvas: Any,
    pil: tuple,
    box: tuple[float, float, float, float],
    radius: int,
    fill: tuple[int, ...] | None = None,
    outline: tuple[int, ...] | None = None,
    width: int = 1,
    *,
    _mask_fn: Any = None,
) -> None:
    """Composite an anti-aliased rounded rectangle without overwriting alpha.

    Corners are drawn from a supersampled circular-arc patch (instead of
    Pillow's aliased ``rounded_rectangle``), so chips and pills stay smooth on
    high-DPI chat clients while only the shape's bounding box is allocated.
    """
    Image = pil[0]
    cw, ch = canvas.size
    ix0, iy0 = int(round(box[0])), int(round(box[1]))
    ix1, iy1 = int(round(box[2])), int(round(box[3]))
    ix1 = max(ix0, ix1)
    iy1 = max(iy0, iy1)
    sw, sh = ix1 - ix0 + 1, iy1 - iy0 + 1
    if sw <= 0 or sh <= 0:
        return
    dx0, dy0 = max(0, ix0), max(0, iy0)
    dx1, dy1 = min(cw, ix1 + 1), min(ch, iy1 + 1)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    crop_box = (dx0 - ix0, dy0 - iy0, dx1 - ix0, dy1 - iy0)
    dest = (dx0, dy0)
    r = max(0, int(round(radius)))
    mask_fn = _mask_fn or round_rect_mask

    def composite(mask: Any, color: tuple[int, ...]) -> None:
        if (crop_box[0], crop_box[1], crop_box[2], crop_box[3]) != (0, 0, sw, sh):
            cropped = mask.crop(crop_box)
            _blend_mask(canvas, pil, cropped, color, dest)
            cropped.close()
        else:
            _blend_mask(canvas, pil, mask, color, dest)

    if fill is not None:
        mask = mask_fn(pil, (sw, sh), r)
        try:
            composite(mask, fill)
        finally:
            mask.close()

    stroke_w = max(1, int(width))
    if outline is not None and stroke_w > 0:
        power = 4 if mask_fn is squircle_mask else 2 if mask_fn is round_rect_mask else None
        if power is not None and r >= 3 and stroke_w < r:
            # Fast anti-aliased stroke: small cached corner patches + thin
            # edge strips instead of allocating two full-size masks.
            draw_round_outline(
                canvas, pil, (ix0, iy0, ix1, iy1), r, outline, stroke_w, power
            )
        else:
            outer = mask_fn(pil, (sw, sh), r)
            try:
                inner_w = sw - stroke_w * 2
                inner_h = sh - stroke_w * 2
                if inner_w > 0 and inner_h > 0:
                    from PIL import ImageChops

                    inner = mask_fn(pil, (inner_w, inner_h), max(0, r - stroke_w))
                    inner_canvas = Image.new("L", (sw, sh), 0)
                    inner_canvas.paste(inner, (stroke_w, stroke_w))
                    inner.close()
                    stroke = ImageChops.subtract(outer, inner_canvas)
                    inner_canvas.close()
                else:
                    stroke = outer.copy()
                try:
                    composite(stroke, outline)
                finally:
                    stroke.close()
            finally:
                outer.close()


def _alpha_squircle_rect(
    canvas: Any,
    pil: tuple,
    box: tuple[float, float, float, float],
    radius: int,
    fill: tuple[int, ...] | None = None,
    outline: tuple[int, ...] | None = None,
    width: int = 1,
) -> None:
    """Squircle-corner counterpart used for card sheets and cover frames."""
    _alpha_round_rect(
        canvas,
        pil,
        box,
        radius,
        fill=fill,
        outline=outline,
        width=width,
        _mask_fn=squircle_mask,
    )


def _alpha_line(
    canvas: Any,
    pil: tuple,
    xy: tuple[float, float, float, float],
    fill: tuple[int, ...],
    width: int = 1,
) -> None:
    Image, ImageDraw, _ = pil
    x0, y0, x1, y1 = xy
    region = _clip_region(
        canvas,
        min(x0, x1),
        min(y0, y1),
        max(x0, x1),
        max(y0, y1),
        max(2, int(width) + 2),
    )
    if region is None:
        return
    left, top, right, bottom = region
    layer = Image.new("RGBA", (right - left, bottom - top), (0, 0, 0, 0))
    ImageDraw.Draw(layer).line(
        (x0 - left, y0 - top, x1 - left, y1 - top), fill=fill, width=width
    )
    canvas.alpha_composite(layer, (left, top))
    layer.close()


def _wrap_train(
    text: str, font: Any, max_width: float, max_lines: int = 3
) -> list[str]:
    """Grapheme-safe wrapper for style-local content.

    Keeps explicit newlines, blank lines and leading indentation so kaomoji /
    ASCII art aren't flattened into a paragraph.
    """
    if not text:
        return []
    normalized = (
        str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    ).strip("\n")
    lines: list[str] = []
    for paragraph in normalized.split("\n"):
        paragraph = paragraph.rstrip()
        if not paragraph:
            lines.append("")
            continue
        current = ""
        # text_atoms keeps ``[笑哭R]`` shortcodes and emoji sequences whole so a
        # line break can never split one in half.
        for cluster in text_atoms(paragraph):
            if current and font.getlength(current + cluster) > max_width:
                lines.append(current.rstrip())
                current = "" if cluster == " " else cluster
            else:
                current += cluster
        lines.append(current.rstrip())
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit_clusters(lines[-1] + "…", font.getlength, max_width)
    return lines


def _cover_backdrop(
    ctx: CardContext, width: int, height: int
) -> Any | None:
    """Blurred cover image used as the ambient backdrop of glass styles."""
    if not (ctx.show_cover and (ctx.cover_bytes or ctx.cover_source is not None)):
        return None
    try:
        Image, _ImageDraw, ImageOps = ctx.pil
        from PIL import ImageFilter

        sw = max(8, width // 6)
        sh = max(8, height // 6)
        digest = ""
        if ctx.cover_bytes:
            digest = hashlib.blake2b(ctx.cover_bytes, digest_size=12).hexdigest()
        cache_key = (digest, sw, sh)
        blurred = _BACKDROP_CACHE.get(cache_key) if digest else None
        if blurred is None:
            img = ctx.cover_source
            if img is None:
                with Image.open(BytesIO(ctx.cover_bytes or b"")) as raw:
                    orientation = 1
                    try:
                        orientation = int(raw.getexif().get(0x0112, 1) or 1)
                    except Exception:
                        orientation = 1
                    if orientation != 1:
                        oriented = ImageOps.exif_transpose(raw)
                        try:
                            img = oriented.convert("RGB")
                        finally:
                            oriented.close()
                    else:
                        img = raw.convert("RGB")
            fitted = ImageOps.fit(img, (sw, sh))
            blurred = fitted.filter(
                ImageFilter.GaussianBlur(radius=max(4, min(sw, sh) // 14))
            )
            fitted.close()
            if digest:
                _BACKDROP_CACHE[cache_key] = blurred
                _BACKDROP_CACHE.move_to_end(cache_key)
                while len(_BACKDROP_CACHE) > _BACKDROP_CACHE_LIMIT:
                    _BACKDROP_CACHE.popitem(last=False)
        try:
            resample = Image.Resampling.BILINEAR
        except AttributeError:  # pragma: no cover
            resample = Image.BILINEAR
        return blurred.resize((width, height), resample).convert("RGBA")
    except Exception:
        return None


def _aurora_canvas(ctx: CardContext, width: int, height: int) -> Any:
    """Deep night sky with blurred, flowing aurora ribbons and faint stars."""
    Image, ImageDraw, _ = ctx.pil
    from PIL import ImageFilter

    factor = 4
    sw, sh = max(1, width // factor), max(1, height // factor)
    base = _vgradient(
        ctx.pil, (sw, sh), [(9, 15, 32), (6, 10, 22), (10, 14, 30)]
    )
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    c_teal = (76, 255, 205)
    c_violet = (154, 112, 255)
    c_blue = (56, 176, 255)
    c_rose = (255, 122, 196)
    ribbons = (
        ((-sw * 0.20, -sh * 0.06, sw * 0.62, sh * 0.34), c_teal, 205),
        ((sw * 0.26, -sh * 0.02, sw * 1.24, sh * 0.42), c_violet, 200),
        ((-sw * 0.14, sh * 0.18, sw * 0.56, sh * 0.62), c_blue, 150),
        ((sw * 0.34, sh * 0.34, sw * 1.18, sh * 0.86), c_rose, 138),
        ((sw * 0.02, sh * 0.58, sw * 0.82, sh * 1.10), c_teal, 96),
    )
    for box, color, alpha in ribbons:
        draw.ellipse(box, fill=color + (alpha,))
    layer = layer.filter(ImageFilter.GaussianBlur(radius=max(4, sw // 18)))
    base.alpha_composite(layer)
    layer.close()
    try:
        resample = Image.Resampling.BILINEAR
    except AttributeError:  # pragma: no cover
        resample = Image.BILINEAR
    canvas = base.resize((width, height), resample)
    base.close()

    stars = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    star_draw = ImageDraw.Draw(stars)
    seed = 987654321 + width * 17 + height * 13
    for _ in range(72):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        x = seed % width
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        y = seed % max(1, int(height * 0.82))
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        bright = 120 + seed % 90
        star_draw.point(
            (x, y),
            fill=(bright, min(255, bright + 8), 255, 110 + seed % 90),
        )
    canvas.alpha_composite(stars)
    stars.close()
    return canvas


def _mask_ticket(canvas: Any, pil: tuple, radius: int, notch_y: int, notch_r: int) -> None:
    mask = squircle_mask(pil, canvas.size, radius)
    ImageDraw = pil[1]
    try:
        draw = ImageDraw.Draw(mask)
        width, _height = canvas.size
        draw.ellipse((-notch_r, notch_y - notch_r, notch_r, notch_y + notch_r), fill=0)
        draw.ellipse(
            (width - 1 - notch_r, notch_y - notch_r, width - 1 + notch_r, notch_y + notch_r),
            fill=0,
        )
        canvas.putalpha(mask)
    finally:
        mask.close()


# ---------------------------------------------------------------------------
# Style: 毛玻璃 (frosted glass, default)
# ---------------------------------------------------------------------------
def _flow_rows(items: list[str], font: Any, sep: str, max_width: float) -> list[str]:
    rows: list[str] = []
    current = ""
    for item in items:
        candidate = item if not current else current + sep + item
        if current and font.getlength(candidate) > max_width:
            rows.append(current)
            current = item
        else:
            current = candidate
    if current:
        rows.append(current)
    return rows
def _chamfer_mask(canvas: Any, pil: tuple, cut: int) -> None:
    _Image, ImageDraw, _ = pil
    width, height = canvas.size
    mask = _Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    draw.polygon(
        [
            (cut, 0),
            (width - 1, 0),
            (width - 1, height - 1 - cut),
            (width - 1 - cut, height - 1),
            (0, height - 1),
            (0, cut),
        ],
        fill=255,
    )
    try:
        canvas.putalpha(mask)
    finally:
        mask.close()
def _draw_rotated_text(
    canvas: Any,
    ctx: CardContext,
    text: str,
    font: Any,
    fill: tuple[int, ...],
    center: tuple[float, float],
    angle: float,
) -> None:
    Image, ImageDraw, _ = ctx.pil
    width = int(max(40, font.getlength(text) + 26))
    height = int(max(36, getattr(font, "size", 30) * 1.8 + 10))
    tile = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw_text(ImageDraw.Draw(tile), (width / 2, height / 2), text, font=font, fill=fill, anchor="mm")
    try:
        resample = Image.Resampling.BICUBIC
    except AttributeError:  # pragma: no cover
        resample = Image.BICUBIC
    rotated = tile.rotate(angle, expand=True, resample=resample)
    tile.close()
    x = int(center[0] - rotated.width / 2)
    y = int(center[1] - rotated.height / 2)
    if x < 0:
        rotated = rotated.crop((-x, 0, rotated.width, rotated.height))
        x = 0
    if y < 0:
        rotated = rotated.crop((0, -y, rotated.width, rotated.height))
        y = 0
    if x < canvas.width and y < canvas.height:
        canvas.alpha_composite(rotated, (x, y))
    rotated.close()
def _merge_wrapped(lines: list[str]) -> str:
    out = ""
    for line in lines:
        line = str(line)
        if (
            out
            and out[-1].isascii()
            and out[-1].isalnum()
            and line
            and line[0].isascii()
            and line[0].isalnum()
        ):
            out += " "
        out += line
    return out
def _refit_lines(
    lines: list[str],
    font: Any,
    max_width: float,
    max_lines: int = 3,
    raw: str | None = None,
) -> list[str]:
    """Re-wrap renderer-provided lines for a style-specific font/indent.

    ``raw`` is the original (newline-preserving) copy when available; falling
    back to joining already-wrapped lines keeps direct CardContext callers and
    legacy cached payloads working.
    """
    source = raw if raw else _merge_wrapped(lines)
    if not source:
        return []
    return _wrap_train(source, font, max_width, max_lines)
def _heart_icon(draw: Any, cx: float, cy: float, size: float, color: tuple[int, int, int]) -> None:
    r = size * 0.30
    left = (cx - r, cy - r * 0.28)
    right = (cx + r, cy - r * 0.28)
    for ox, oy in (left, right):
        draw.ellipse((ox - r, oy - r, ox + r, oy + r), fill=color)
    draw.polygon(
        [(cx - r * 1.86, cy - r * 0.02), (cx + r * 1.86, cy - r * 0.02), (cx, cy + size * 0.58)],
        fill=color,
    )
def _reply_icon(draw: Any, cx: float, cy: float, size: float, color: tuple[int, int, int]) -> None:
    half = size * 0.44
    draw.rounded_rectangle(
        (cx - half, cy - half * 0.86, cx + half, cy + half * 0.52),
        radius=max(4, int(size * 0.20)),
        outline=color,
        width=2,
    )
    draw.polygon(
        [(cx - half * 0.45, cy + half * 0.50), (cx - half * 0.15, cy + half * 0.50), (cx - half * 0.58, cy + half * 0.96)],
        fill=color,
    )
def _share_icon(draw: Any, cx: float, cy: float, size: float, color: tuple[int, int, int]) -> None:
    half = size * 0.42
    draw.line((cx - half, cy + half * 0.75, cx + half * 0.25, cy - half * 0.72), fill=color, width=2)
    draw.line((cx + half * 0.25, cy - half * 0.72, cx - half * 0.10, cy - half * 0.72), fill=color, width=2)
    draw.line((cx + half * 0.25, cy - half * 0.72, cx + half * 0.25, cy - half * 0.36), fill=color, width=2)
