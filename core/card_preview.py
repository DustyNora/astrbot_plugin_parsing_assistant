"""Render real card-style previews for the WebUI settings page."""

from __future__ import annotations

import base64
import copy
import io
from typing import Any

from .card_styles import CARD_STYLES
from .config import PluginSettings
from .emoji_assets import prefetch_emoji_images_sync
from .font_manager import font_status, resolve_font_names
from .models import AuthorInfo, ParsedMedia

_PREVIEW_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_PREVIEW_CACHE_LIMIT = 4
_PREVIEW_WIDTH = 380

_SAMPLE = ParsedMedia(
    platform="小红书",
    title="周末海边落日 🌅 (ﾉ◕ヮ◕)ﾉ*:･ﾟ✧",
    desc="风很轻，浪很慢。把今天的小确幸装进口袋，顺便分享给看到这里的你 ♡",
    author=AuthorInfo(nickname="拾光日记", author_id="preview"),
    comments=[
        {"author": "小满", "text": "这也太治愈了吧！😂👍", "likes": 128},
        {"author": "阿澈", "text": "已收藏，下周就去打卡～", "likes": 36},
    ],
)


def _resize_preview(png: bytes, width: int = _PREVIEW_WIDTH) -> bytes:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(png)) as img:
            img = img.convert("RGB")
            if img.width > width:
                height = max(1, round(img.height * width / img.width))
                img = img.resize((width, height), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="PNG", optimize=True)
            return out.getvalue()
    except Exception:
        return png


def _fetch_emoji_bytes(url: str) -> bytes | None:
    """Best-effort download of one emoji PNG for preview rendering."""
    try:
        import urllib.request

        req = urllib.request.Request(url, headers={"User-Agent": "astrbot-plugin-parsing-assistant"})
        with urllib.request.urlopen(req, timeout=8) as response:
            data = response.read(512 * 1024)
        return data or None
    except Exception:
        return None


def _prefetch_sample_emoji() -> None:
    try:
        texts = [_SAMPLE.title, _SAMPLE.desc]
        if _SAMPLE.author is not None:
            texts.append(_SAMPLE.author.display)
        texts.extend(str(item.get("text") or "") for item in (_SAMPLE.comments or []))
        prefetch_emoji_images_sync(_fetch_emoji_bytes, _SAMPLE.platform, texts)
    except Exception:
        pass


def render_style_previews(
    settings: PluginSettings,
    styles: list[str] | tuple[str, ...] | None = None,
    theme: str | None = None,
    font_zh: str | None = None,
    font_en: str | None = None,
) -> dict[str, Any]:
    """Return data-URL thumbnails for each card style using current settings."""
    wanted = [s for s in (styles or list(CARD_STYLES)) if s in CARD_STYLES]
    theme_value = theme if theme in ("自动", "浅色", "深色") else getattr(settings, "card_theme", "自动")
    zh_value = font_zh if font_zh else getattr(settings, "card_font_zh", "跟随风格")
    en_value = font_en if font_en else getattr(settings, "card_font_en", "跟随风格")
    status = font_status()
    installed_sig = tuple(bool(item.get("installed")) for item in status.get("fonts", []))
    cache_key = (tuple(wanted), theme_value, str(zh_value), str(en_value), installed_sig)
    cached = _PREVIEW_CACHE.get(cache_key)
    if cached is not None:
        return cached

    # Make sure the sample's emoji (Apple-style Unicode + platform artwork) are
    # cached before the 10 synchronous renders run.
    _prefetch_sample_emoji()

    previews: dict[str, dict[str, Any]] = {}
    renderer: Any = None
    for style in wanted:
        item_settings = copy.copy(settings)
        item_settings.card_style = style
        item_settings.card_platform_styles = {}
        item_settings.card_theme = theme_value
        item_settings.card_font_zh = zh_value
        item_settings.card_font_en = en_value
        item_settings.summary_max_length = 120
        item_settings.card_show_cover = False
        item_settings.card_show_avatar = False
        item_settings.comment_count = 2
        try:
            from .card_renderer import CardRenderer

            # Reuse one renderer across styles: resolved font paths are cached by
            # path, so styles that fall back to the same font skip reloading it.
            if renderer is None:
                renderer = CardRenderer(item_settings)
            else:
                renderer.settings = item_settings
            png = renderer._render_sync(_SAMPLE, None, None)
            if not png:
                raise RuntimeError("卡片渲染不可用")
            thumb = _resize_preview(png)
            previews[style] = {
                "data_url": "data:image/png;base64," + base64.b64encode(thumb).decode("ascii"),
                "width": _PREVIEW_WIDTH,
                "height": None,
            }
        except Exception as exc:
            previews[style] = {"error": str(exc)}

    zh_name, en_name = resolve_font_names(zh_value, en_value, wanted[0] if wanted else "")
    result = {
        "ok": any("data_url" in item for item in previews.values()),
        "previews": previews,
        "theme": theme_value,
        "font_zh": str(zh_value),
        "font_en": str(en_value),
        "sample_resolved_zh": zh_name,
        "sample_resolved_en": en_name,
    }
    if len(_PREVIEW_CACHE) >= _PREVIEW_CACHE_LIMIT:
        _PREVIEW_CACHE.clear()
    _PREVIEW_CACHE[cache_key] = result
    return result


__all__ = ["render_style_previews"]