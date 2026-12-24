"""Brand icons for platform capsules on info cards and stitched headers.

The PNG alpha masks in ``assets/platform_icons`` are rasterised at build time
from open-source brand icon libraries (Simple Icons, IconPark, theSVG,
Arcticons, Remix Icon - see ``assets/platform_icons/SOURCES.md``) and bundled
with the plugin, so the runtime only needs Pillow: no SVG renderer and no
network access. Icons are tinted to the requested foreground colour and
cached. Platforms without a bundled brand icon fall back to a bold
one-character monogram (using the caller's CJK font) or a generic globe.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

_ICON_CACHE: dict[tuple[Any, ...], Any] = {}
_MASK_CACHE: dict[tuple[str, int], Any] = {}
_CACHE_LIMIT = 256
_ASSET_DIR = Path(__file__).resolve().parent.parent / "assets" / "platform_icons"


def _resample(Image: Any) -> Any:
    try:
        return Image.Resampling.LANCZOS
    except AttributeError:  # Pillow < 9.1
        return Image.LANCZOS


# (keywords, asset name). Checked in order against the lower-cased platform name.
_ICON_MATCHERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("抖音", "douyin", "tiktok"), "tiktok"),
    (("小红书", "xiaohongshu", "rednote", "xhslink"), "xiaohongshu"),
    (("哔哩", "bilibili", "b站", "b23"), "bilibili"),
    (("微博", "weibo"), "weibo"),
    (("知乎", "zhihu"), "zhihu"),
    (("快手", "kuaishou"), "kuaishou"),
    (("西瓜",), "xigua"),
    (("微信", "公众号", "wechat", "weixin"), "wechat"),
    (("视频号",), "channels"),
    (("twitter", "推特", "x（", "x("), "x"),
    (("telegram",), "telegram"),
    (("youtube", "油管"), "youtube"),
    (("instagram",), "instagram"),
    (("网易云", "netease"), "netease_music"),
    (("qq音乐", "qqmusic"), "qqmusic"),
    (("酷狗",), "music"),
    (("github",), "github"),
    (("gitlab",), "gitlab"),
    (("gitee",), "gitee"),
    (("掘金", "juejin"), "juejin"),
    (("头条", "toutiao"), "toutiao"),
    (("豆瓣", "douban"), "douban"),
    (("steam",), "steam"),
    (("v2ex",), "v2ex"),
    (("csdn",), "csdn"),
    (("米游社", "mihoyo", "miyoushe"), "mihoyo"),
    (("通义", "千问", "qwen"), "qwen"),
    (("元宝", "yuanbao"), "yuanbao"),
    (("豆包", "doubao"), "doubao"),
    (("即梦", "jimeng"), "jimeng"),
    (("虎牙", "huya"), "huya"),
    (("闲鱼", "xianyu", "goofish"), "xianyu"),
    (("拼多多", "pinduoduo"), "pinduoduo"),
    (("得物", "dewu", "poizon"), "dewu"),
    (("lofter", "乐乎"), "lofter"),
    (("酷安", "coolapk"), "coolapk"),
    (("taptap",), "taptap"),
    (("nga",), "nga"),
    (("贴吧", "tieba"), "tieba"),
    (("番茄",), "fanqie"),
    (("网页",), "web"),
)


def icon_key(platform: str) -> str | None:
    """Return the bundled asset name for a platform name, or None."""
    key = str(platform or "").strip().lower()
    if not key:
        return None
    if key in ("x", "x.com"):
        return "x"
    for keywords, asset in _ICON_MATCHERS:
        if any(word in key for word in keywords):
            return asset
    return None


def _cache_put(cache: dict[Any, Any], key: Any, value: Any) -> None:
    if len(cache) >= _CACHE_LIMIT:
        cache.clear()
    cache[key] = value


def _mask_for(pil: tuple, asset: str, size: int) -> Any | None:
    """Load the bundled alpha mask for ``asset`` at ``size`` (cached per size)."""
    cache_key = (asset, size)
    cached = _MASK_CACHE.get(cache_key)
    if cached is not None:
        return cached
    Image = pil[0]
    try:
        with Image.open(_ASSET_DIR / f"{asset}.png") as src:
            if src.mode == "L":
                mask = src.copy()
            else:
                mask = src.convert("RGBA").getchannel("A")
    except Exception:
        return None
    if mask.size != (size, size):
        mask = mask.resize((size, size), _resample(Image))
    _cache_put(_MASK_CACHE, cache_key, mask)
    return mask


def _asset_icon(
    pil: tuple, asset: str, size: int, rgb: tuple[int, ...]
) -> Any | None:
    cache_key = ("asset", asset, size, rgb)
    cached = _ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached
    mask = _mask_for(pil, asset, size)
    if mask is None:
        return None
    Image = pil[0]
    icon = Image.new("RGBA", (size, size), rgb + (0,))
    icon.putalpha(mask)
    _cache_put(_ICON_CACHE, cache_key, icon)
    return icon


def _build_monogram(pil: tuple, char: str, size: int, font: Any) -> Any:
    Image, ImageDraw, _ImageOps = pil
    font = getattr(font, "primary", font)
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    try:
        draw.text((size / 2, size / 2), char, font=font, fill=255, anchor="mm")
    except Exception:
        pass
    del draw
    return mask


def platform_icon(
    pil: tuple,
    platform: str,
    size: int,
    color: tuple[int, int, int],
    font: Any = None,
) -> Any | None:
    """Return a cached RGBA icon tinted with ``color`` (read-only, share it).

    ``font`` is only used for the one-character monogram fallback of platforms
    without a bundled brand icon.
    """
    if size <= 0:
        return None
    Image = pil[0]
    size = int(size)
    rgb = tuple(int(c) for c in color[:3])
    asset = icon_key(platform)
    if asset is not None:
        icon = _asset_icon(pil, asset, size, rgb)
        if icon is not None:
            return icon
    char = ""
    for candidate in str(platform or "").strip():
        if candidate.isalnum():
            char = candidate
            break
    if char and font is not None:
        cache_key = ("mono", char, size, rgb)
        cached = _ICON_CACHE.get(cache_key)
        if cached is not None:
            return cached
        try:
            mask = _build_monogram(pil, char, size, font)
        except Exception:
            mask = None
        if mask is not None:
            icon = Image.new("RGBA", (size, size), rgb + (0,))
            icon.putalpha(mask)
            _cache_put(_ICON_CACHE, cache_key, icon)
            return icon
    return _asset_icon(pil, "web", size, rgb)