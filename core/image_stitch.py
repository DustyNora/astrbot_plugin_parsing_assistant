"""Smart album image stitching with platform-themed backgrounds.

Used for adapters that cannot send multi-image albums as a merge-forward chat
record (for example the QQ official bot), so a 小红书图集 / 微博九宫格 / B站动态
can still be delivered as one readable long picture.

Layouts:
* ``纵向长图``: every picture stacked vertically (best for screenshots / 3:4 图集)
* ``宫格``: 2/3 column grid
* ``智能``: 1–3 张纵向拼接，4 张 2 列宫格，5 张及以上 3 列宫格

Visual design (v1.22.0)
-----------------------
Instead of a flat white canvas each platform gets its own brand-tinted
gradient background (小红书暖粉、抖音暗夜霓虹、B站粉蓝、微博橙、Instagram 渐变…),
decorative soft glows, plus a header with a platform badge, author and title.
Photos are placed as rounded cards with a soft drop shadow. When no platform
metadata is supplied the output size is unchanged (plain themed background).

Memory-bounded implementation
-----------------------------
Albums can hold 18 large photos (some 1440x2560+). Decoding them all at once
used to spike RSS by hundreds of MB and could get the AstrBot container OOM
killed / restarted. This module now:
* reads only image headers first to compute the final layout / scale;
* decodes, resizes and pastes **one image at a time**, releasing it right away;
* downloads URL sources to temporary files one by one (never all bytes in RAM);
* builds the gradient on a tiny 72x72 buffer and upscales it once;
* caps source pixels, output pixels and output height.
"""

from __future__ import annotations

import asyncio
import io
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Sequence

import httpx

from astrbot.api import logger

_FETCH_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)
_COOLAPK_FETCH_UA = "Dalvik/2.1.0 (Linux; U; Android 16) +CoolMarket/16.2.0-2604201-universal"

# Safety limits (pixels / bytes).
MAX_SOURCE_PIXELS = 60_000_000  # ~60 MP per source image
MAX_OUTPUT_PIXELS = 24_000_000  # ~24 MP final canvas (~72MB RGB)
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
_SAFE_SUFFIX_RE = re.compile(r"^\.[a-z0-9]{1,6}$")
_BG_GRID = 72  # tiny gradient buffer, upscaled once to the canvas


class _UnreadableSource(Exception):
    pass


from .ios_design import (
    DEFAULT_THEME as _DEFAULT_THEME,
    Theme as _Theme,
    squircle_mask,
    theme_for as _theme_for,
)
from .platform_icons import platform_icon
from .text_layout import TextFont, draw_text


# ---------------------------------------------------------------------------
# Fonts & text helpers
# ---------------------------------------------------------------------------
_REGULAR_FONTS = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
_BOLD_FONTS = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_FONT_CACHE: dict[tuple[int, bool], Any] = {}


def _font(size: int, bold: bool = False) -> Any:
    size = max(8, int(size))
    cached = _FONT_CACHE.get((size, bold))
    if cached is not None:
        return cached
    try:
        from PIL import ImageFont  # type: ignore
    except Exception:
        return None
    font: Any = None
    fallbacks: list[Any] = []
    try:
        from .card_renderer import find_fallback_fonts

        fallbacks = find_fallback_fonts()
    except Exception:
        fallbacks = []
    for path in (_BOLD_FONTS if bold else _REGULAR_FONTS):
        if os.path.isfile(path):
            try:
                font = TextFont(path, fallbacks, size, bold=bold)
                break
            except Exception:
                try:
                    font = ImageFont.truetype(path, size)
                    break
                except Exception:
                    continue
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except Exception:
            try:
                font = ImageFont.load_default()
            except Exception:
                font = None
    _FONT_CACHE[(size, bold)] = font
    return font


def _text_width(font: Any, text: str) -> float:
    if font is None or not text:
        return 0.0
    try:
        return float(font.getlength(text))
    except Exception:
        try:
            return float(font.getsize(text)[0])
        except Exception:
            return len(text) * 12.0


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _ellipsize(text: str, font: Any, max_width: float) -> str:
    text = _clean_text(text)
    if not text or font is None or max_width <= 0:
        return ""
    if _text_width(font, text) <= max_width:
        return text
    ell = "…"
    if _text_width(font, ell) > max_width:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_width(font, text[:mid] + ell) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + ell) if lo > 0 else ell


def _wrap_lines(text: str, font: Any, max_width: float, max_lines: int = 2) -> list[str]:
    text = _clean_text(text)
    if not text or font is None or max_width <= 0:
        return []
    lines: list[str] = []
    start = 0
    n = len(text)
    while start < n and len(lines) < max_lines:
        if len(lines) == max_lines - 1:
            lines.append(_ellipsize(text[start:], font, max_width))
            break
        lo, hi = start + 1, n
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if _text_width(font, text[start:mid]) <= max_width:
                lo = mid
            else:
                hi = mid - 1
        end = lo
        if end >= n:
            lines.append(text[start:])
            break
        cut = end
        if cut - start > 2 and text[cut - 1].isalnum() and text[cut].isalnum():
            space = text.rfind(" ", start, cut)
            if space > start + (cut - start) // 2:
                cut = space
        piece = text[start:cut].rstrip()
        if piece:
            lines.append(piece)
        start = cut
        while start < n and text[start] == " ":
            start += 1
    return [line for line in lines if line]


def _vcenter_y(font: Any, text: str, center_y: float) -> float:
    try:
        _x0, y0, _x1, y1 = font.getbbox(text)
        return center_y - (y0 + y1) / 2.0
    except Exception:
        return center_y - 10.0


def _header_plan(
    pil: tuple,
    theme: _Theme,
    canvas_w: int,
    platform: str,
    title: str,
    author: str,
) -> dict[str, Any] | None:
    """Measure the header before the canvas exists (returns None when empty)."""
    platform_text = _clean_text(platform) or ("图集" if (_clean_text(title) or _clean_text(author)) else "")
    title_text = _clean_text(title)
    author_text = _clean_text(author)
    if not platform_text:
        return None

    pad = max(16, int(round(canvas_w * 0.045)))
    top = max(14, int(round(canvas_w * 0.040)))
    pill_h = max(36, int(round(canvas_w * 0.058)))
    pill_font = _font(max(16, int(round(canvas_w * 0.031))), True)
    author_font = _font(max(14, int(round(canvas_w * 0.027))), False)
    title_font = _font(max(18, int(round(canvas_w * 0.043))), True)

    pill_pad_x = max(10, int(round(pill_h * 0.42)))
    icon_size = max(14, int(round(pill_h * 0.60)))
    icon_gap = max(6, int(round(pill_h * 0.22)))
    pill_icon = platform_icon(
        pil,
        platform_text,
        icon_size,
        theme.badge_fg,
        font=_font(max(12, int(round(icon_size * 0.86))), True),
    )
    icon_lead = (icon_size + icon_gap) if pill_icon is not None else 0
    pill_label = _ellipsize(platform_text, pill_font, canvas_w * 0.42 - icon_lead)
    pill_w = icon_lead + int(round(_text_width(pill_font, pill_label))) + pill_pad_x * 2
    pill_w = int(max(pill_h, min(pill_w, canvas_w - pad * 2)))

    line_gap = max(6, int(round(canvas_w * 0.018)))
    author_label = ""
    if author_text:
        raw = author_text if author_text.startswith("@") else f"@{author_text}"
        avail = canvas_w - pad * 2 - pill_w - line_gap
        if avail > canvas_w * 0.12:
            author_label = _ellipsize(raw, author_font, avail)

    title_gap = max(8, int(round(canvas_w * 0.024))) if title_text else 0
    title_lines = _wrap_lines(title_text, title_font, canvas_w - pad * 2, 2)
    line_h = int(round(max(18, int(round(canvas_w * 0.043))) * 1.28))
    bottom = max(10, int(round(canvas_w * 0.038)))
    height = top + pill_h + (title_gap + line_h * len(title_lines) if title_lines else 0) + bottom

    return {
        "height": height,
        "pad": pad,
        "top": top,
        "pill_h": pill_h,
        "pill_w": pill_w,
        "pill_x": pad,
        "pill_y": top,
        "pill_pad_x": pill_pad_x,
        "pill_label": pill_label,
        "pill_font": pill_font,
        "pill_icon": pill_icon,
        "icon_lead": icon_lead,
        "icon_size": icon_size,
        "author_label": author_label,
        "author_x": pad + pill_w + line_gap,
        "author_font": author_font,
        "title_lines": title_lines,
        "title_font": title_font,
        "title_gap": title_gap,
        "line_h": line_h,
    }


def _draw_header(canvas: Any, pil: tuple, theme: _Theme, plan: dict[str, Any]) -> None:
    Image, ImageDraw, _ImageOps = pil
    draw = ImageDraw.Draw(canvas)
    px, py, pw, ph = plan["pill_x"], plan["pill_y"], plan["pill_w"], plan["pill_h"]
    draw.rounded_rectangle((px, py, px + pw - 1, py + ph - 1), radius=ph // 2, fill=theme.badge_bg)
    center_y = py + ph / 2.0
    pill_font = plan["pill_font"]
    pill_icon = plan.get("pill_icon")
    if pill_icon is not None:
        canvas.paste(
            pill_icon,
            (
                px + plan["pill_pad_x"],
                py + (ph - plan.get("icon_size", pill_icon.size[1])) // 2,
            ),
            pill_icon,
        )
    text_x = px + plan["pill_pad_x"] + plan.get("icon_lead", 0)
    if pill_font is not None and plan["pill_label"]:
        draw_text(
            draw,
            (text_x, _vcenter_y(pill_font, plan["pill_label"], center_y)),
            plan["pill_label"],
            pill_font,
            theme.badge_fg,
        )
    author_font = plan["author_font"]
    if author_font is not None and plan["author_label"]:
        draw_text(
            draw,
            (plan["author_x"], _vcenter_y(author_font, plan["author_label"], center_y)),
            plan["author_label"],
            author_font,
            theme.muted,
        )
    title_font = plan["title_font"]
    if title_font is not None and plan["title_lines"]:
        y = py + ph + plan["title_gap"]
        for line in plan["title_lines"]:
            draw_text(draw, (plan["pad"], y), line, title_font, theme.text)
            y += plan["line_h"]


# ---------------------------------------------------------------------------
# Background & card drawing
# ---------------------------------------------------------------------------
def _make_background(pil: tuple, theme: _Theme, size: tuple[int, int]) -> Any:
    """Build a tiny themed gradient with soft glows, then scale to ``size``."""
    Image = pil[0]
    width, height = max(1, int(size[0])), max(1, int(size[1]))
    stops = theme.stops or (_DEFAULT_THEME.stops)
    seg_count = max(1, len(stops) - 1)
    gw = gh = _BG_GRID
    buf = bytearray(gw * gh * 3)
    glow = theme.glow
    accent = theme.accent
    glow_a = max(0.0, min(1.0, theme.glow_alpha))
    accent_a = glow_a * 0.38
    # (cx, cy, radius, color, alpha)
    blobs = (
        (0.14, 0.10, 0.62, glow, glow_a),
        (0.90, 0.86, 0.58, accent, accent_a),
        (0.78, 0.16, 0.34, glow, glow_a * 0.45),
    )
    pos = 0
    for gy in range(gh):
        yn = gy / float(gh - 1) if gh > 1 else 0.0
        for gx in range(gw):
            xn = gx / float(gw - 1) if gw > 1 else 0.0
            t = max(0.0, min(1.0, xn * 0.30 + yn * 0.70))
            scaled = t * seg_count
            idx = min(seg_count - 1, int(scaled))
            frac = scaled - idx
            c0 = stops[idx]
            c1 = stops[idx + 1]
            r = c0[0] + (c1[0] - c0[0]) * frac
            g = c0[1] + (c1[1] - c0[1]) * frac
            b = c0[2] + (c1[2] - c0[2]) * frac
            for cx, cy, radius, color, alpha in blobs:
                if alpha <= 0.001:
                    continue
                dx = (xn - cx) / radius
                dy = (yn - cy) / radius
                d2 = dx * dx + dy * dy
                if d2 >= 1.0:
                    continue
                strength = (1.0 - math.sqrt(d2)) ** 2 * alpha
                r += (color[0] - r) * strength
                g += (color[1] - g) * strength
                b += (color[2] - b) * strength
            buf[pos] = max(0, min(255, int(round(r))))
            buf[pos + 1] = max(0, min(255, int(round(g))))
            buf[pos + 2] = max(0, min(255, int(round(b))))
            pos += 3
    small = Image.frombytes("RGB", (gw, gh), bytes(buf))
    resample = getattr(getattr(Image, "Resampling", Image), "BICUBIC", 2)
    try:
        return small.resize((width, height), resample)
    finally:
        try:
            small.close()
        except Exception:
            pass


def _card_radius(width: int) -> int:
    return max(8, min(32, int(round(width / 30.0))))


def _paste_card(
    canvas: Any,
    pil: tuple,
    img: Any,
    xy: tuple[int, int],
    radius: int,
    theme: _Theme,
) -> None:
    """Paste ``img`` with rounded corners + a soft offset shadow."""
    Image, ImageDraw, _ImageOps = pil
    w, h = img.size
    if w <= 0 or h <= 0:
        return
    cw = canvas.size[0]
    offset = max(2, int(round(min(cw, 1400) / 270.0)))
    spread = max(1, offset // 2)
    x, y = xy
    try:
        ImageDraw.Draw(canvas).rounded_rectangle(
            (x - spread, y - spread + offset, x + w + spread - 1, y + h + spread - 1 + offset),
            radius=radius + spread,
            fill=theme.shadow,
        )
    except Exception:
        pass
    mask = _rounded_mask((w, h), radius, pil)
    try:
        canvas.paste(img, (x, y), mask)
    finally:
        try:
            mask.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Image probing / decoding helpers
# ---------------------------------------------------------------------------
def _pil():
    try:
        from PIL import Image, ImageDraw, ImageOps  # type: ignore

        return Image, ImageDraw, ImageOps
    except Exception:
        return None


def _resample(pil: tuple) -> Any:
    Image = pil[0]
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)


def _columns_for(count: int, layout: str) -> int:
    if layout == "纵向长图":
        return 1
    if layout == "宫格":
        if count <= 1:
            return 1
        if count == 2:
            return 2
        if count == 3:
            return 3
        if count == 4:
            return 2
        return 3
    # 智能
    if count <= 3:
        return 1
    if count == 4:
        return 2
    return 3


def _open_source(source: Any, pil: tuple) -> Any:
    Image = pil[0]
    if isinstance(source, (bytes, bytearray, memoryview)):
        return Image.open(io.BytesIO(bytes(source)))
    if isinstance(source, (str, Path)):
        path = str(source)
        if not Path(path).is_file():
            raise _UnreadableSource(path)
        return Image.open(path)
    raise _UnreadableSource(type(source).__name__)


def _oriented_size(img: Any) -> tuple[int, int]:
    """Return (width, height) after applying EXIF orientation (header only)."""
    w, h = img.size
    try:
        orientation = img.getexif().get(274)
        if orientation in (5, 6, 7, 8):
            return h, w
    except Exception:
        pass
    return w, h


def _probe_size(source: Any, pil: tuple) -> tuple[int, int] | None:
    """Read only the header to get the (oriented) size; cheap and low-memory."""
    try:
        with _open_source(source, pil) as img:
            w, h = _oriented_size(img)
        if w <= 0 or h <= 0 or w * h > MAX_SOURCE_PIXELS:
            return None
        return w, h
    except Exception as exc:
        logger.debug("拼接读取图片尺寸失败：%s", exc)
        return None


def _decode_rgb(source: Any, pil: tuple) -> Any:
    """Decode one source into an oriented RGB image.

    Ownership: on success the returned image belongs to the caller (this avoids
    a full-pixel ``copy()`` of every album photo). On failure nothing leaks.
    """
    Image = pil[0]
    _, _, ImageOps = pil
    img = _open_source(source, pil)
    try:
        w, h = img.size
        if w <= 0 or h <= 0 or w * h > MAX_SOURCE_PIXELS:
            raise _UnreadableSource("image too large")
        img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode == "RGB":
            return img
        try:
            if img.mode in ("RGBA", "LA", "P", "PA"):
                rgba = img.convert("RGBA")
                try:
                    canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                    canvas.paste(rgba, mask=rgba.split()[-1])
                    return canvas
                finally:
                    try:
                        rgba.close()
                    except Exception:
                        pass
            return img.convert("RGB")
        finally:
            try:
                img.close()
            except Exception:
                pass
    except Exception:
        try:
            img.close()
        except Exception:
            pass
        raise


def _resize_exact(img: Any, size: tuple[int, int], pil: tuple) -> Any:
    if img.size == size:
        return img
    return img.resize(size, _resample(pil))


def _cover_crop(img: Any, box_w: int, box_h: int, pil: tuple) -> Any:
    """Scale to cover ``box_w x box_h`` then center-crop (no letterbox bars)."""
    w, h = img.size
    if w <= 0 or h <= 0:
        return img
    scale = max(box_w / float(w), box_h / float(h))
    nw = max(box_w, int(round(w * scale)))
    nh = max(box_h, int(round(h * scale)))
    resized = _resize_exact(img, (nw, nh), pil)
    if nw == box_w and nh == box_h:
        return resized
    left = max(0, (nw - box_w) // 2)
    top = max(0, (nh - box_h) // 2)
    try:
        cropped = resized.crop((left, top, left + box_w, top + box_h))
    finally:
        try:
            resized.close()
        except Exception:
            pass
    return cropped


def _fit_size(size: tuple[int, int], box_w: int, box_h: int) -> tuple[int, int]:
    w, h = size
    if w <= 0 or h <= 0:
        return (max(1, box_w), max(1, box_h))
    scale = min(box_w / float(w), box_h / float(h), 1.0)
    if scale >= 1.0:
        return (w, h)
    return (max(1, int(round(w * scale))), max(1, int(round(h * scale))))


def _rounded_mask(size: tuple[int, int], radius: int, pil: tuple) -> Any:
    Image, ImageDraw, _ImageOps = pil
    return squircle_mask(pil, size, radius)


# ---------------------------------------------------------------------------
# Layouts
# ---------------------------------------------------------------------------
def _stitch_vertical(
    sources: Sequence[Any],
    pil: tuple,
    width: int,
    gap: int,
    max_height: int,
    theme: _Theme,
    platform: str,
    title: str,
    author: str,
) -> Any | None:
    sizes = [_probe_size(source, pil) for source in sources]
    if any(size is None for size in sizes):
        return None
    dims = [size for size in sizes if size is not None]
    cell_w = min(width, max(w for w, _ in dims))

    # Base (pre-clamp) sizes: shrink wide images to cell_w, never upscale.
    base: list[tuple[float, float]] = []
    for w, h in dims:
        scale = min(1.0, cell_w / float(w))
        base.append((w * scale, h * scale))
    total_h = sum(h for _, h in base) + gap * (len(base) - 1)

    pre_plan = _header_plan(pil, theme, cell_w, platform, title, author)
    pre_header = pre_plan["height"] if pre_plan else 0
    pre_bottom = max(0, int(round(cell_w * 0.045)) - gap) if pre_plan else 0

    # Clamp to both max_height and the output pixel budget.
    pixel_cap_h = max(120, MAX_OUTPUT_PIXELS // max(1, cell_w))
    limit_h = max(120, min(max_height - pre_header - pre_bottom, pixel_cap_h - pre_header - pre_bottom))
    shrink = 1.0
    if total_h > limit_h:
        shrink = limit_h / float(total_h)

    canvas_w = max(120, int(round(cell_w * shrink)))
    targets = [
        (max(1, int(round(bw * shrink))), max(1, int(round(bh * shrink))))
        for bw, bh in base
    ]
    content_h = sum(h for _, h in targets) + gap * (len(targets) - 1)

    plan = _header_plan(pil, theme, canvas_w, platform, title, author)
    header_h = plan["height"] if plan else 0
    bottom = max(0, int(round(canvas_w * 0.045)) - gap) if plan else 0
    canvas = _make_background(pil, theme, (canvas_w, header_h + content_h + bottom))
    if plan:
        _draw_header(canvas, pil, theme, plan)

    radius = _card_radius(canvas_w)
    y = header_h
    for source, target in zip(sources, targets):
        tw, th = target
        try:
            img = _decode_rgb(source, pil)
            resized = _resize_exact(img, (tw, th), pil)
            if resized is not img:
                img.close()
            _paste_card(canvas, pil, resized, ((canvas_w - tw) // 2, y), radius, theme)
            try:
                resized.close()
            except Exception:
                pass
        except Exception as exc:
            logger.debug("拼接写入图片失败：%s", exc)
            canvas.close()
            return None
        y += th + gap
    return canvas


def _stitch_grid(
    sources: Sequence[Any],
    pil: tuple,
    width: int,
    gap: int,
    theme: _Theme,
    platform: str,
    title: str,
    author: str,
) -> Any | None:
    count = len(sources)
    columns = max(1, min(_columns_for(count, "宫格"), count))
    cell_w = max(120, (width - gap * (columns - 1)) // columns)
    cell_h = int(round(cell_w * 1.42))
    radius = max(8, min(32, cell_w // 20))
    rows = int(math.ceil(count / columns))
    canvas_w = columns * cell_w + gap * (columns - 1)
    content_h = rows * cell_h + gap * (rows - 1)

    plan = _header_plan(pil, theme, canvas_w, platform, title, author)
    header_h = plan["height"] if plan else 0
    bottom = max(0, int(round(canvas_w * 0.045)) - gap) if plan else 0
    canvas = _make_background(pil, theme, (canvas_w, header_h + content_h + bottom))
    if plan:
        _draw_header(canvas, pil, theme, plan)

    for index, source in enumerate(sources):
        row, col = divmod(index, columns)
        x = col * (cell_w + gap)
        y = header_h + row * (cell_h + gap)
        try:
            img = _decode_rgb(source, pil)
            tile = _cover_crop(img, cell_w, cell_h, pil)
            if tile is not img:
                img.close()
            _paste_card(canvas, pil, tile, (x, y), radius, theme)
            try:
                tile.close()
            except Exception:
                pass
        except Exception as exc:
            logger.debug("拼接写入图片失败：%s", exc)
            canvas.close()
            return None
    return canvas


def stitch_images_sync(
    sources: Sequence[Any],
    *,
    width: int = 1080,
    layout: str = "智能",
    gap: int = 16,
    jpeg_quality: int = 88,
    max_height: int = 20000,
    platform: str = "",
    title: str = "",
    author: str = "",
) -> bytes | None:
    """Stitch images into one long picture / grid; returns JPEG bytes or None."""
    if len(sources) < 2:
        return None
    loaded = _pil()
    if loaded is None:
        return None
    width = max(360, min(int(width or 1080), 2400))
    gap = max(0, int(gap))
    theme = _theme_for(platform)

    columns = max(1, min(_columns_for(len(sources), layout), len(sources)))
    canvas: Any | None = None
    try:
        if columns == 1:
            canvas = _stitch_vertical(
                sources, loaded, width, gap, max_height, theme, platform, title, author
            )
        else:
            canvas = _stitch_grid(
                sources, loaded, width, gap, theme, platform, title, author
            )
        if canvas is None:
            return None

        out = io.BytesIO()
        # optimize=True is CPU/memory hungry on very tall canvases; plain encode is enough.
        canvas.save(out, format="JPEG", quality=int(jpeg_quality), optimize=False)
        data = out.getvalue()
        if len(data) > 20 * 1024 * 1024:
            # Too large for most IM adapters: re-encode at lower quality.
            out = io.BytesIO()
            canvas.save(out, format="JPEG", quality=72, optimize=False)
            data = out.getvalue()
        return data
    except Exception as exc:
        logger.warning("图集拼接失败：%s", exc)
        return None
    finally:
        if canvas is not None:
            try:
                canvas.close()
            except Exception:
                pass


async def _fetch_url_bytes(url: str, timeout: float = 20.0) -> bytes | None:
    """Download one image into memory with a hard byte cap."""
    try:
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers=_url_download_headers(url)
        ) as client:
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    return None
                length = response.headers.get("Content-Length")
                if length:
                    try:
                        if int(length) > MAX_DOWNLOAD_BYTES:
                            return None
                    except ValueError:
                        pass
                buffer = bytearray()
                async for chunk in response.aiter_bytes(64 * 1024):
                    buffer.extend(chunk)
                    if len(buffer) > MAX_DOWNLOAD_BYTES:
                        return None
                return bytes(buffer) or None
    except Exception as exc:
        logger.debug("拼接前下载图片失败：%s %s", url[:120], exc)
        return None


class _DownloadFailed(Exception):
    pass


def _unlink_many(paths: Sequence[Path]) -> None:
    for item in paths:
        try:
            item.unlink(missing_ok=True)
        except OSError:
            pass


async def _download_all_parallel(
    sources: Sequence[Any],
    *,
    concurrency: int = 8,
    timeout: float = 20.0,
    owned_out: list[Path] | None = None,
) -> list[Any] | None:
    """Resolve ``sources`` (Path/bytes/("url", url)) in order, URLs in parallel.

    Streams each URL straight to a temp file (bounded RAM regardless of album
    size); wall time is the slowest download instead of their sum. Returns
    ``None`` when any source cannot be fetched. Only temp files downloaded by
    this function are recorded in ``owned_out`` (caller-supplied ``Path``
    objects are never owned or deleted here); partial downloads are cleaned
    up on failure so they do not leak in the temp directory.
    """
    resolved: list[Any] = [None] * len(sources)
    owned: list[Path] = []
    url_jobs = [
        (i, str(source[1]))
        for i, source in enumerate(sources)
        if isinstance(source, tuple) and len(source) == 2 and source[0] == "url"
    ]
    for i, source in enumerate(sources):
        if resolved[i] is None and not (
            isinstance(source, tuple) and len(source) == 2 and source[0] == "url"
        ):
            resolved[i] = source

    if url_jobs:
        sem = asyncio.Semaphore(max(1, min(int(concurrency), len(url_jobs))))
        headers = {"User-Agent": _FETCH_UA}

        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers=headers
        ) as client:

            async def _job(index: int, url: str) -> None:
                async with sem:
                    path = await _download_to_temp(client, url)
                    if path is not None:
                        owned.append(path)
                if path is None:
                    raise _DownloadFailed(url[:120])
                resolved[index] = path

            results = await asyncio.gather(
                *(_job(i, u) for i, u in url_jobs), return_exceptions=True
            )
        failed = [r for r in results if isinstance(r, BaseException)]
        if failed:
            if owned:
                try:
                    await asyncio.to_thread(_unlink_many, list(owned))
                except Exception:
                    pass
            for item in failed:
                if isinstance(item, asyncio.CancelledError):
                    raise item
            logger.debug(
                "图集下载 %d/%d 张失败，回退逐张发送：%s",
                len(failed),
                len(url_jobs),
                str(failed[0])[:160],
            )
            return None
    if owned_out is not None:
        owned_out.extend(owned)
    return resolved


def _guess_suffix(name: str, data: bytes) -> str:
    match = re.search(r"\.([a-zA-Z0-9]{1,5})(?:$|[?#])", name or "")
    if match:
        suffix = "." + match.group(1).lower()
        if _SAFE_SUFFIX_RE.match(suffix):
            return suffix
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"GIF8":
        return ".gif"
    return ".img"


class _AbortTempDownload(Exception):
    pass


def _url_download_headers(url: str) -> dict[str, str]:
    headers = {"User-Agent": _FETCH_UA}
    lowered = (url or "").lower()
    if any(host in lowered for host in ("xiaohongshu.com", "xhscdn.com", "xhslink.com", "rednote.com")):
        headers["Referer"] = "https://www.xiaohongshu.com/"
    elif "coolapk" in lowered or "gfsrv.net" in lowered:
        headers["User-Agent"] = _COOLAPK_FETCH_UA
        headers["Referer"] = "https://www.coolapk.com/"
    return headers


async def _download_to_temp(
    client: "httpx.AsyncClient", url: str, *, max_bytes: int = MAX_DOWNLOAD_BYTES
) -> Path | None:
    """Stream one image straight to a temp file (never buffers it fully in RAM).

    Caller owns the returned path and must clean it up. Partial files on
    abort/limit/empty are removed after closing the file handle (Windows).
    """
    name: str | None = None
    completed = False
    try:
        async with client.stream("GET", url, headers=_url_download_headers(url)) as response:
            if response.status_code != 200:
                return None
            length = response.headers.get("Content-Length")
            if length:
                try:
                    if int(length) > max_bytes:
                        return None
                except ValueError:
                    pass
            fd, name = tempfile.mkstemp(prefix="pa_stitch_")
            written = 0
            with io.FileIO(fd, "wb", closefd=True) as handle:
                async for chunk in response.aiter_bytes(64 * 1024):
                    handle.write(chunk)
                    written += len(chunk)
                    if written > max_bytes:
                        raise _AbortTempDownload("size limit")
                if written == 0:
                    raise _AbortTempDownload("empty body")
            completed = True
            return Path(name)
    except Exception as exc:
        if not isinstance(exc, _AbortTempDownload):
            logger.debug("拼接前下载图片失败：%s %s", url[:120], exc)
        return None
    finally:
        if name is not None and not completed:
            try:
                Path(name).unlink(missing_ok=True)
            except OSError:
                pass


def _write_temp(data: bytes, suffix: str) -> Path:
    fd, name = tempfile.mkstemp(prefix="pa_stitch_", suffix=suffix)
    with io.FileIO(fd, "wb") as handle:
        handle.write(data)
    return Path(name)


async def stitch_images(
    sources: Sequence[Any],
    *,
    width: int = 1080,
    layout: str = "智能",
    platform: str = "",
    title: str = "",
    author: str = "",
) -> bytes | None:
    """Async wrapper; ``sources`` entries: Path/bytes or ``("url", url)``.

    URL sources download in parallel (bounded concurrency) and stream straight
    to temp files; only temporary files downloaded here are cleaned up before
    returning, whereas caller-supplied ``Path`` objects are left untouched.
    """
    if len(sources) < 2:
        return None
    temp_paths: list[Path] = []
    try:
        resolved = await _download_all_parallel(sources, owned_out=temp_paths)
        if resolved is None:
            return None
        return await asyncio.to_thread(
            stitch_images_sync,
            resolved,
            width=width,
            layout=layout,
            platform=platform,
            title=title,
            author=author,
        )
    except Exception as exc:
        logger.warning("图集智能拼接失败，回退逐张发送：%s", exc)
        return None
    finally:
        if temp_paths:
            try:
                # Batch unlink in a single thread hop: on Windows each file
                # unlink can block 30-100ms on background scanner locks.
                await asyncio.to_thread(_unlink_many, list(temp_paths))
            except Exception:
                pass
