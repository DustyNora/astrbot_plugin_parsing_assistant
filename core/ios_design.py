"""Shared iOS-style design tokens for every rendered image.

Used by both the album stitcher (``image_stitch``) and the info card renderer
(``card_renderer``) so every picture the plugin sends follows one visual system:
iOS system colours, platform brand accents, continuous-corner (squircle)
masks, SF/PingFang-like type hierarchy and grouped-surface materials.
"""

from __future__ import annotations

from typing import Any, NamedTuple, Sequence

# iOS system colours (light appearance)
IOS_BLUE = (0, 122, 255)
IOS_GREEN = (52, 199, 89)
IOS_INDIGO = (88, 86, 214)
IOS_ORANGE = (255, 149, 0)
IOS_PINK = (255, 45, 85)
IOS_PURPLE = (175, 82, 222)
IOS_RED = (255, 59, 48)
IOS_TEAL = (48, 176, 199)
IOS_YELLOW = (255, 204, 0)
IOS_GRAY = (142, 142, 147)

# iOS grouped surfaces
IOS_GROUPED_BG_LIGHT = (242, 242, 247)
IOS_GROUPED_BG_DARK = (28, 28, 30)
IOS_PANEL_LIGHT = (255, 255, 255)
IOS_PANEL_DARK = (44, 44, 46)
IOS_LABEL_LIGHT = (0, 0, 0)
IOS_LABEL_DARK = (255, 255, 255)

# Corner radii (continuous / squircle feel)
RADIUS_CARD = 44
RADIUS_COVER = 30
RADIUS_PANEL = 24
RADIUS_PHOTO = 28


def rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def blend(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    """Mix colour ``a`` toward ``b`` by ``t`` (0..1), like alpha compositing."""
    t = max(0.0, min(1.0, float(t)))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))  # type: ignore[return-value]


def lighten(color: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return blend(color, (255, 255, 255), amount)


def darken(color: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return blend(color, (0, 0, 0), amount)


# ---------------------------------------------------------------------------
# Platform themes
# ---------------------------------------------------------------------------
class Theme(NamedTuple):
    stops: tuple[tuple[int, int, int], ...]  # top -> bottom gradient stops
    glow: tuple[int, int, int]  # soft highlight color
    glow_alpha: float  # 0..1 strength of the decorative glows
    accent: tuple[int, int, int]
    text: tuple[int, int, int]
    muted: tuple[int, int, int]
    card_bg: tuple[int, int, int]
    shadow: tuple[int, int, int]
    badge_bg: tuple[int, int, int]
    badge_fg: tuple[int, int, int]


def make_theme(
    stops: Sequence[str],
    accent: str,
    *,
    text: str = "#1F2328",
    muted: str = "#6B7280",
    card_bg: str = "#FFFFFF",
    shadow: str = "#9AA6B8",
    badge_bg: str | None = None,
    badge_fg: str = "#FFFFFF",
    glow: str = "#FFFFFF",
    glow_alpha: float = 0.55,
) -> Theme:
    accentrgb = rgb(accent)
    return Theme(
        stops=tuple(rgb(s) for s in stops),
        glow=rgb(glow),
        glow_alpha=float(glow_alpha),
        accent=accentrgb,
        text=rgb(text),
        muted=rgb(muted),
        card_bg=rgb(card_bg),
        shadow=rgb(shadow),
        badge_bg=rgb(badge_bg) if badge_bg else accentrgb,
        badge_fg=rgb(badge_fg),
    )


DEFAULT_THEME = make_theme(
    ["#F7F9FC", "#EBF0F8", "#DDE6F4"],
    "#0A84FF",
    text="#1C1C1E",
    muted="#6B7280",
    card_bg="#FFFFFF",
    shadow="#B4C0D4",
    glow_alpha=0.50,
)

THEME_MATCHERS: tuple[tuple[tuple[str, ...], Theme], ...] = (
    # 小红书：暖粉玫瑰
    (
        ("小红书", "xiaohongshu", "rednote", "xhs", "xhslink"),
        make_theme(
            ["#FFE7EC", "#FFC6D2", "#FF9DB4"],
            "#FF2442",
            text="#33161D",
            muted="#8A4E5C",
            card_bg="#FFFFFF",
            shadow="#E58FA1",
            badge_bg="#FF2442",
            glow="#FFF6F8",
            glow_alpha=0.65,
        ),
    ),
    # 抖音：暗夜霓虹
    (
        ("抖音", "douyin", "tiktok"),
        make_theme(
            ["#15161E", "#221B31", "#12131A"],
            "#FE2C55",
            text="#FFFFFF",
            muted="#B7B2C8",
            card_bg="#22222C",
            shadow="#06070B",
            badge_bg="#FE2C55",
            badge_fg="#FFFFFF",
            glow="#25F4EE",
            glow_alpha=0.22,
        ),
    ),
    # 快手：活力橙
    (
        ("快手", "kuaishou", "gifshow"),
        make_theme(
            ["#FFF1E6", "#FFD8BE", "#FFBE96"],
            "#FF5000",
            text="#3A1C09",
            muted="#8F5B3D",
            shadow="#E0A37E",
            badge_bg="#FF5000",
            glow="#FFF8F2",
            glow_alpha=0.60,
        ),
    ),
    # 哔哩哔哩 / B站：粉蓝
    (
        ("哔哩", "bilibili", "b站", "b23"),
        make_theme(
            ["#FFE6EF", "#FBD0E2", "#C7EBFF"],
            "#FB7299",
            text="#2A2530",
            muted="#756A80",
            shadow="#D9A3BC",
            badge_bg="#FB7299",
            badge_fg="#FFFFFF",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 微博：橙黄
    (
        ("微博", "weibo"),
        make_theme(
            ["#FFF2DC", "#FFE0B5", "#FFCB94"],
            "#FF8200",
            text="#3B2410",
            muted="#8F6A49",
            shadow="#E0B185",
            badge_bg="#FF8200",
            glow="#FFFAF2",
            glow_alpha=0.60,
        ),
    ),
    # 知乎：知蓝
    (
        ("知乎", "zhihu"),
        make_theme(
            ["#EAF3FF", "#D2E5FF", "#B7D5FF"],
            "#0066FF",
            text="#10233F",
            muted="#5B7290",
            shadow="#9DB8E0",
            badge_bg="#0066FF",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 百度贴吧
    (
        ("贴吧", "tieba"),
        make_theme(
            ["#EDF4FF", "#D6E6FF", "#BCD5FF"],
            "#3385FF",
            text="#12243D",
            muted="#5E7390",
            shadow="#A3BBE0",
            badge_bg="#3385FF",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 微信公众号 / 视频号
    (
        ("公众号", "微信", "wechat", "weixin", "视频号"),
        make_theme(
            ["#E9FAF0", "#CFF3DF", "#B5EBCE"],
            "#07C160",
            text="#12301F",
            muted="#5B8069",
            shadow="#9FCFB2",
            badge_bg="#07C160",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # X / Twitter：暗色
    (
        ("twitter", "推特", "x/twitter", "x.com"),
        make_theme(
            ["#0F1419", "#1A2533", "#0B0E12"],
            "#1D9BF0",
            text="#FFFFFF",
            muted="#A6B4C2",
            card_bg="#1E2329",
            shadow="#030507",
            badge_bg="#1D9BF0",
            badge_fg="#FFFFFF",
            glow="#1D9BF0",
            glow_alpha=0.20,
        ),
    ),
    # Instagram：粉紫暖橙
    (
        ("instagram", "ins", "ig"),
        make_theme(
            ["#FDE7F3", "#FBD2E1", "#FAD9C9"],
            "#E1306C",
            text="#321A27",
            muted="#8A5B70",
            shadow="#DDA6BD",
            badge_bg="#E1306C",
            glow="#FFF3D9",
            glow_alpha=0.55,
        ),
    ),
    # Telegram
    (
        ("telegram", "tg"),
        make_theme(
            ["#E8F5FC", "#CFEAFA", "#B3DFF6"],
            "#2AABEE",
            text="#132C3C",
            muted="#567487",
            shadow="#9BC3DC",
            badge_bg="#2AABEE",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 豆瓣：青绿
    (
        ("豆瓣", "douban"),
        make_theme(
            ["#EEFBEF", "#D7F5DD", "#BEEBC8"],
            "#2E963D",
            text="#17301E",
            muted="#5A8364",
            shadow="#A2D1AC",
            badge_bg="#2E963D",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 酷安：暗绿
    (
        ("酷安", "coolapk"),
        make_theme(
            ["#0F1B16", "#133326", "#0B1511"],
            "#00C853",
            text="#FFFFFF",
            muted="#A6C2B4",
            card_bg="#1C2A23",
            shadow="#040806",
            badge_bg="#00C853",
            badge_fg="#06210F",
            glow="#00C853",
            glow_alpha=0.20,
        ),
    ),
    # YouTube
    (
        ("youtube", "油管"),
        make_theme(
            ["#FFEBEB", "#FFD4D4", "#FFBDBD"],
            "#FF0000",
            text="#3A1616",
            muted="#8C5A5A",
            shadow="#E0A5A5",
            badge_bg="#FF0000",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # Facebook
    (
        ("facebook", "脸书"),
        make_theme(
            ["#EAF2FF", "#D3E3FF", "#B9D2FF"],
            "#1877F2",
            text="#10233F",
            muted="#5B7290",
            shadow="#9DB8E0",
            badge_bg="#1877F2",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 今日头条
    (
        ("头条", "toutiao"),
        make_theme(
            ["#FFEDEC", "#FFD6D3", "#FFBDBA"],
            "#F04142",
            text="#3A1717",
            muted="#8C5A5A",
            shadow="#E0A5A5",
            badge_bg="#F04142",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 虎扑
    (
        ("虎扑", "hupu"),
        make_theme(
            ["#FFF0E8", "#FFDACB", "#FFC3AE"],
            "#D7282F",
            text="#3A1A12",
            muted="#8C5F4F",
            shadow="#E0AA98",
            badge_bg="#D7282F",
            glow="#FFFFFF",
            glow_alpha=0.55,
        ),
    ),
    # 豆瓣/小红书之外的音乐、播客类站点走通用清爽渐变
)


def theme_for(platform: str) -> Theme:
    key = str(platform or "").strip().lower()
    if key:
        if key == "x":
            key = "twitter"
        for keywords, theme in THEME_MATCHERS:
            if any(word in key for word in keywords):
                return theme
    return DEFAULT_THEME

# ---------------------------------------------------------------------------
# Continuous-corner (squircle) masks
# ---------------------------------------------------------------------------
_SQUIRCLE_PATCH_CACHE: dict[tuple[int, int], Any] = {}
_STROKE_PATCH_CACHE: dict[tuple[int, int], Any] = {}
_TINTED_STROKE_CACHE: dict[tuple[int, int, tuple[int, ...]], Any] = {}
_ROUND_STROKE_PATCH_CACHE: dict[tuple[int, int, int], Any] = {}
_ROUND_TINTED_CACHE: dict[tuple[int, int, tuple[int, ...], int], Any] = {}


def _corner_patch(pil: tuple, radius: int, power: int = 4) -> Any:
    """Return an anti-aliased ``L`` mask of one corner (radius x radius).

    ``power=4`` is the iOS continuous-corner superellipse; ``power=2`` yields a
    true circular arc used for anti-aliased pills and rounded panels.
    """
    Image = pil[0]
    radius = max(1, int(radius))
    key = (radius, int(power))
    cached = _SQUIRCLE_PATCH_CACHE.get(key)
    if cached is not None:
        return cached
    n = float(power)
    ss = 4
    inv = 1.0 / radius
    buf = bytearray(radius * radius)
    for y in range(radius):
        row = y * radius
        for x in range(radius):
            hits = 0
            for sy in range(ss):
                fy = (radius - (y + (sy + 0.5) / ss)) * inv
                fy_n = max(0.0, fy) ** n
                for sx in range(ss):
                    fx = (radius - (x + (sx + 0.5) / ss)) * inv
                    if max(0.0, fx) ** n + fy_n <= 1.0:
                        hits += 1
            buf[row + x] = int(round(255 * hits / (ss * ss)))
    patch = Image.frombytes("L", (radius, radius), bytes(buf))
    if len(_SQUIRCLE_PATCH_CACHE) >= 96:
        _SQUIRCLE_PATCH_CACHE.clear()
    _SQUIRCLE_PATCH_CACHE[key] = patch
    return patch


def _squircle_patch(pil: tuple, radius: int) -> Any:
    """Return an ``L`` mask of one corner (radius x radius), superellipse n=4."""
    return _corner_patch(pil, radius, 4)


def _round_rect_mask_from_patch(
    pil: tuple, size: tuple[int, int], radius: int, power: int
) -> Any:
    Image, ImageDraw, _ImageOps = pil
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    r = max(0, min(int(radius), w // 2, h // 2))
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    if r <= 0:
        draw.rectangle((0, 0, w - 1, h - 1), fill=255)
        return mask
    # Fill the interior first (centre cross + corners patched in below), then
    # replace the four corner quadrants with the anti-aliased corner curves.
    if h - 1 - r >= r:
        draw.rectangle((0, r, w - 1, h - 1 - r), fill=255)
    if w - 1 - r >= r:
        draw.rectangle((r, 0, w - 1 - r, h - 1), fill=255)
    patch = _corner_patch(pil, r, power)
    try:
        transpose = Image.Transpose
        flip_lr = transpose.FLIP_LEFT_RIGHT
        flip_tb = transpose.FLIP_TOP_BOTTOM
        rot180 = transpose.ROTATE_180
    except Exception:  # pragma: no cover - Pillow < 9.1
        flip_lr = Image.FLIP_LEFT_RIGHT
        flip_tb = Image.FLIP_TOP_BOTTOM
        rot180 = Image.ROTATE_180
    corners = (
        ((0, 0), patch),
        ((w - r, 0), patch.transpose(flip_lr)),
        ((0, h - r), patch.transpose(flip_tb)),
        ((w - r, h - r), patch.transpose(rot180)),
    )
    for (x, y), corner in corners:
        mask.paste(0, (x, y, x + r, y + r))
        mask.paste(corner, (x, y))
    return mask


def squircle_mask(pil: tuple, size: tuple[int, int], radius: int) -> Any:
    """Build an anti-aliased continuous-corner mask (iOS style squircle)."""
    return _round_rect_mask_from_patch(pil, size, radius, 4)


def round_rect_mask(pil: tuple, size: tuple[int, int], radius: int) -> Any:
    """Anti-aliased circular-corner rounded rectangle mask."""
    return _round_rect_mask_from_patch(pil, size, radius, 2)


def _squircle_stroke_patch(pil: tuple, radius: int, width: int) -> Any:
    """Stroke mask that follows the exact squircle silhouette (no corner gap)."""
    from PIL import ImageChops

    Image = pil[0]
    r = max(2, int(radius))
    w = max(1, min(int(width), r - 1))
    key = (r, w)
    cached = _STROKE_PATCH_CACHE.get(key)
    if cached is not None:
        return cached
    outer = _corner_patch(pil, r, 4)
    inner = _corner_patch(pil, max(1, r - w), 4)
    inner_layer = Image.new("L", (r, r), 0)
    inner_layer.paste(inner, (w, w))
    stroke = ImageChops.subtract(outer, inner_layer)
    inner_layer.close()
    if len(_STROKE_PATCH_CACHE) >= 64:
        _STROKE_PATCH_CACHE.clear()
    _STROKE_PATCH_CACHE[key] = stroke
    return stroke


def _tinted_stroke(pil: tuple, radius: int, width: int, color: tuple[int, ...]) -> Any:
    from PIL import ImageChops

    Image = pil[0]
    rgba = tuple(color) if len(color) == 4 else tuple(color) + (255,)
    key = (int(radius), int(width), rgba)
    cached = _TINTED_STROKE_CACHE.get(key)
    if cached is not None:
        return cached
    stroke = _squircle_stroke_patch(pil, radius, width)
    layer = Image.new("RGBA", stroke.size, rgba[:3] + (0,))
    alpha = ImageChops.multiply(stroke, Image.new("L", stroke.size, rgba[3]))
    layer.putalpha(alpha)
    alpha.close()
    if len(_TINTED_STROKE_CACHE) >= 48:
        _TINTED_STROKE_CACHE.clear()
    _TINTED_STROKE_CACHE[key] = layer
    return layer


def _round_stroke_patch(pil: tuple, radius: int, width: int, power: int = 2) -> Any:
    """Anti-aliased stroke mask for one rounded corner (circular or squircle)."""
    from PIL import ImageChops

    Image = pil[0]
    r = max(2, int(radius))
    w = max(1, min(int(width), r - 1))
    key = (r, w, int(power))
    cached = _ROUND_STROKE_PATCH_CACHE.get(key)
    if cached is not None:
        return cached
    outer = _corner_patch(pil, r, power)
    inner = _corner_patch(pil, max(1, r - w), power)
    inner_layer = Image.new("L", (r, r), 0)
    inner_layer.paste(inner, (w, w))
    stroke = ImageChops.subtract(outer, inner_layer)
    inner_layer.close()
    if len(_ROUND_STROKE_PATCH_CACHE) >= 96:
        _ROUND_STROKE_PATCH_CACHE.clear()
    _ROUND_STROKE_PATCH_CACHE[key] = stroke
    return stroke


def _round_tinted_stroke(
    pil: tuple, radius: int, width: int, color: tuple[int, ...], power: int = 2
) -> Any:
    from PIL import ImageChops

    Image = pil[0]
    rgba = tuple(color) if len(color) == 4 else tuple(color) + (255,)
    key = (int(radius), int(width), rgba, int(power))
    cached = _ROUND_TINTED_CACHE.get(key)
    if cached is not None:
        return cached
    stroke = _round_stroke_patch(pil, radius, width, power)
    layer = Image.new("RGBA", stroke.size, rgba[:3] + (0,))
    alpha = ImageChops.multiply(stroke, Image.new("L", stroke.size, rgba[3]))
    layer.putalpha(alpha)
    alpha.close()
    if len(_ROUND_TINTED_CACHE) >= 64:
        _ROUND_TINTED_CACHE.clear()
    _ROUND_TINTED_CACHE[key] = layer
    return layer


def _overlay_rgba(canvas: Any, patch: Any, pos: tuple[int, int]) -> None:
    """Composite ``patch`` at ``pos``, clipping to the canvas bounds."""
    x, y = pos
    cw, ch = canvas.size
    pw, ph = patch.size
    sx0, sy0 = max(0, -x), max(0, -y)
    sx1, sy1 = min(pw, cw - x), min(ph, ch - y)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    if sx0 or sy0 or sx1 < pw or sy1 < ph:
        cropped = patch.crop((sx0, sy0, sx1, sy1))
        try:
            canvas.alpha_composite(cropped, (max(0, x), max(0, y)))
        finally:
            cropped.close()
    else:
        canvas.alpha_composite(patch, pos)


def draw_round_outline(
    canvas: Any,
    pil: tuple,
    box: tuple[float, float, float, float],
    radius: int,
    color: tuple[int, ...],
    width: int = 1,
    power: int = 2,
) -> None:
    """Draw a rounded-rectangle border from cached corner strokes + edge strips.

    Unlike building full-canvas outer/inner masks, this allocates only tiny
    corner patches and thin strips, so large frames (ticket, bento, cover
    outlines) stay cheap while remaining anti-aliased.
    """
    Image = pil[0]
    ix0, iy0 = int(round(box[0])), int(round(box[1]))
    ix1, iy1 = int(round(box[2])), int(round(box[3]))
    w, h = ix1 - ix0 + 1, iy1 - iy0 + 1
    if w <= 0 or h <= 0:
        return
    r = max(0, min(int(round(radius)), w // 2, h // 2))
    sw = max(1, int(width))
    rgba = tuple(color) if len(color) == 4 else tuple(color) + (255,)
    if rgba[3] <= 0:
        return
    if r < 3 or sw >= r:
        # Tiny radii: fall back to the mask path at the call site.
        _draw_round_outline_via_mask(canvas, pil, (ix0, iy0, ix1, iy1), r, rgba, sw, power)
        return
    layer = _round_tinted_stroke(pil, r, sw, rgba, power)
    offsets = (
        (ix0, iy0, None),
        (ix1 - r + 1, iy0, "lr"),
        (ix0, iy1 - r + 1, "tb"),
        (ix1 - r + 1, iy1 - r + 1, "180"),
    )
    for x, y, mode in offsets:
        patch = layer if mode is None else _transpose(layer, mode)
        _overlay_rgba(canvas, patch, (x, y))
    # Straight edges: thin RGBA strips keep translucent borders blending right.
    strips: list[tuple[int, int, int, int]] = []
    if w > 2 * r:
        strips.append((ix0 + r, iy0, ix1 - r, iy0 + sw - 1))
        strips.append((ix0 + r, iy1 - sw + 1, ix1 - r, iy1))
    if h > 2 * r:
        strips.append((ix0, iy0 + r, ix0 + sw - 1, iy1 - r))
        strips.append((ix1 - sw + 1, iy0 + r, ix1, iy1 - r))
    for x0, y0, x1, y1 in strips:
        strip = Image.new("RGBA", (max(1, x1 - x0 + 1), max(1, y1 - y0 + 1)), rgba)
        try:
            _overlay_rgba(canvas, strip, (x0, y0))
        finally:
            strip.close()


def _draw_round_outline_via_mask(
    canvas: Any,
    pil: tuple,
    box: tuple[int, int, int, int],
    radius: int,
    rgba: tuple[int, ...],
    stroke_w: int,
    power: int,
) -> None:
    from PIL import ImageChops

    Image = pil[0]
    x0, y0, x1, y1 = box
    w, h = x1 - x0 + 1, y1 - y0 + 1
    mask_fn = squircle_mask if power == 4 else round_rect_mask
    outer = mask_fn(pil, (w, h), radius)
    try:
        iw, ih = w - stroke_w * 2, h - stroke_w * 2
        if iw > 0 and ih > 0:
            inner = mask_fn(pil, (iw, ih), max(0, radius - stroke_w))
            inner_canvas = Image.new("L", (w, h), 0)
            inner_canvas.paste(inner, (stroke_w, stroke_w))
            inner.close()
            stroke = ImageChops.subtract(outer, inner_canvas)
            inner_canvas.close()
        else:
            stroke = outer.copy()
        try:
            tinted = Image.new("RGBA", (w, h), rgba[:3] + (0,))
            if rgba[3] == 255:
                tinted.putalpha(stroke)
            else:
                alpha = ImageChops.multiply(
                    stroke, Image.new("L", (w, h), rgba[3])
                )
                tinted.putalpha(alpha)
                alpha.close()
            try:
                _overlay_rgba(canvas, tinted, (x0, y0))
            finally:
                tinted.close()
        finally:
            stroke.close()
    finally:
        outer.close()


def draw_squircle_outline(
    canvas: Any,
    pil: tuple,
    radius: int,
    color: tuple[int, ...],
    width: int = 1,
) -> None:
    """Draw a continuous-corner border matching :func:`squircle_mask`.

    Drawing Pillow's circular ``rounded_rectangle`` outline on top of a
    squircle-masked canvas leaves crescents of background outside the border.
    This helper uses the identical superellipse corner geometry instead.
    """
    w, h = canvas.size
    draw_round_outline(canvas, pil, (0, 0, w - 1, h - 1), radius, color, width, 4)


def _transpose(image: Any, mode: str) -> Any:
    """Pillow-compatible transpose with a pre-9.1 fallback."""
    from PIL import Image as _PILImage

    try:
        transpose = _PILImage.Transpose
        if mode == "lr":
            op = transpose.FLIP_LEFT_RIGHT
        elif mode == "tb":
            op = transpose.FLIP_TOP_BOTTOM
        else:
            op = transpose.ROTATE_180
    except Exception:  # pragma: no cover - Pillow < 9.1
        if mode == "lr":
            op = _PILImage.FLIP_LEFT_RIGHT
        elif mode == "tb":
            op = _PILImage.FLIP_TOP_BOTTOM
        else:
            op = _PILImage.ROTATE_180
    return image.transpose(op)
