"""Pillow-based info card renderer (no browser / no external network needed)."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import os
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .config import PluginSettings
from .emoji_compat import normalize_emoji_text
from .ios_design import (
    IOS_BLUE,
    IOS_GROUPED_BG_DARK,
    IOS_GROUPED_BG_LIGHT,
    IOS_LABEL_DARK,
    IOS_LABEL_LIGHT,
    IOS_PANEL_DARK,
    IOS_PANEL_LIGHT,
    RADIUS_CARD,
    RADIUS_COVER,
    RADIUS_PANEL,
    blend,
    draw_squircle_outline,
    lighten,
    squircle_mask,
    theme_for as ios_theme_for,
)
from .card_style_prefs import resolve_platform_style
from .card_styles import (
    DEFAULT_CARD_STYLE,
    STYLE_SOCIAL,
    CardContext,
    _alpha_round_rect,
    normalize_style,
    render_styled_card,
)
from .font_manager import bundled_fonts_dir, resolve_font_names, resolve_font_paths
from .models import ParsedMedia, describe_media_badges
from .platform_icons import platform_icon
from .text_layout import (
    TextFont,
    draw_text,
    fit_clusters,
    font_covers_cjk,
    text_atoms,
    truncate_clusters,
)

try:  # pragma: no cover - depends on Pillow availability
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    _PIL_OK = True
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]
    _PIL_OK = False

CARD_WIDTH = 920
PADDING = 32
CONTENT_WIDTH = CARD_WIDTH - PADDING * 2
CORNER_RADIUS = RADIUS_CARD
COVER_RADIUS = RADIUS_COVER
PANEL_RADIUS = RADIUS_PANEL
# 卡片正文不再复用摘要的 200 字限制：按行数自然截断，长文可完整展示。
CARD_DESC_MAX_CHARS = 1200
CARD_DESC_MAX_LINES = 28
CARD_BODY_MAX_LINES = 28

PLATFORM_ACCENTS: dict[str, tuple[int, int, int]] = {
    "抖音": (254, 44, 85),
    "小红书": (255, 46, 85),
    "哔哩哔哩": (251, 114, 153),
    "快手": (255, 92, 20),
    "微博": (230, 22, 45),
    "视频号": (7, 193, 96),
    "微信公众号": (7, 193, 96),
    "知乎": (0, 102, 255),
    "今日头条": (240, 58, 58),
    "X（Twitter）": (29, 155, 240),
    "西瓜视频": (250, 100, 30),
    "闲鱼": (255, 200, 0),
    "拼多多": (230, 22, 45),
    "QQ音乐": (18, 205, 134),
    "网易云音乐": (200, 16, 16),
    "酷狗音乐": (0, 150, 255),
    "得物": (0, 200, 180),
    "网易LOFTER": (0, 160, 156),
    "AcFun": (253, 77, 46),
    "稀土掘金": (30, 128, 255),
    "喜马拉雅": (248, 100, 66),
    "Gitee": (199, 29, 35),
    "GitLab": (252, 109, 38),
    "酷安": (32, 167, 76),
    "Steam": (27, 40, 56),
    "番茄小说": (255, 102, 0),
    "雪球": (0, 122, 204),
    "Telegram": (0, 136, 204),
    "蓝奏云": (29, 155, 240),
    "虎牙": (255, 150, 0),
    "哔哩哔哩漫画": (251, 114, 153),
    "豆包": (52, 120, 255),
    "即梦AI": (124, 92, 255),
    "通义千问": (98, 80, 255),
    "腾讯元宝": (46, 124, 255),
    "TikTok": (37, 244, 238),
    "YouTube": (255, 0, 0),
    "Instagram": (225, 48, 108),
    "X": (24, 24, 24),
}
DEFAULT_ACCENT = IOS_BLUE
# Variable-font weight used for body copy / comments (≈ Medium; 400 is thin).
BODY_FONT_WEIGHT = 540

_FONT_CANDIDATES_REGULAR = (
    "fonts/NotoSansCJKsc-Regular.otf",
    "fonts/NotoSansSC-Regular.ttf",
    "fonts/SourceHanSansSC-Regular.otf",
)
_FONT_CANDIDATES_BOLD = (
    "fonts/NotoSansCJKsc-Bold.otf",
    "fonts/NotoSansSC-Bold.ttf",
    "fonts/SourceHanSansSC-Bold.otf",
)

_SYSTEM_FONTS_WINDOWS_REGULAR = (
    "msyh.ttc",
    "msyh.ttf",
    "simhei.ttf",
    "Deng.ttf",
    "simsun.ttc",
    "SourceHanSansSC-Regular.otf",
)
_SYSTEM_FONTS_WINDOWS_BOLD = (
    "msyhbd.ttc",
    "msyhbd.ttf",
    "simhei.ttf",
    "Dengb.ttf",
    "msyh.ttc",
)
_SYSTEM_FONTS_UNIX_REGULAR = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/opentype/source-han-sans/SourceHanSansCN-Regular.otf",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/Library/Fonts/Songti.ttc",
)

_FALLBACK_FONTS_WINDOWS = (
    "seguisym.ttf",
    "seguiemj.ttf",
    "segoeui.ttf",
    "arial.ttf",
    "gadugi.ttf",
    "msyh.ttc",
    "SansSerifCollection.ttf",
    "arialuni.ttf",
    "NotoSansSymbols2-Regular.ttf",
    "NotoSansSymbols-Regular.ttf",
)
_FALLBACK_FONTS_PLUGIN = (
    "fonts/NotoSansSymbols2-Regular.ttf",
    "fonts/NotoSansSymbols-Regular.ttf",
    "fonts/NotoEmoji-Regular.ttf",
    "fonts/Symbola.ttf",
    "fonts/SansSerifCollection.ttf",
    "fonts/seguisym.ttf",
    "fonts/seguiemj.ttf",
)
_FALLBACK_FONTS_UNIX = (
    "/usr/share/fonts/truetype/noto/NotoSansSymbols2-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansSymbols2-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansSymbols-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansLinearA-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoEmoji-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoEmoji-Regular.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCanadianAboriginal-Regular.ttf",
    "/usr/share/fonts/truetype/ancient-scripts/Symbola_hint.ttf",
    "/System/Library/Fonts/Apple Symbols.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
)


@dataclass(frozen=True)
class Theme:
    surface: tuple[int, int, int]
    panel: tuple[int, int, int]
    chip: tuple[int, int, int]
    text: tuple[int, int, int]
    subtext: tuple[int, int, int]
    meta: tuple[int, int, int]
    divider: tuple[int, int, int]
    accent: tuple[int, int, int]
    is_dark: bool


def _is_dark_time() -> bool:
    hour = datetime.now().hour
    return hour >= 19 or hour < 8


def _contrast_text(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return (24, 24, 28) if luminance > 175 else (255, 255, 255)


def _truetype_loadable(path: Path, size: int = 24) -> bool:
    if not _PIL_OK:
        return False
    try:
        if not path.is_file():
            return False
        ImageFont.truetype(str(path), size)
        return True
    except Exception:
        return False


def _plugin_data_fonts_dir() -> Path | None:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        return Path(get_astrbot_plugin_data_path()) / "astrbot_plugin_parsing_assistant" / "fonts"
    except Exception:
        return None


def _resolve_custom_font_path(custom_path: str) -> Path | None:
    """Resolve a user-supplied font path (absolute, cwd-relative or plugin-relative)."""
    custom = str(custom_path or "").strip()
    if not custom or not _PIL_OK:
        return None
    candidates = [Path(custom).expanduser()]
    try:
        candidates.append(Path(__file__).resolve().parents[1] / custom)
    except Exception:
        pass
    for candidate in candidates:
        if candidate.exists() and _truetype_loadable(candidate):
            return candidate
    return None


_FALLBACK_FONTS_CACHE: dict[str, list[Path]] = {}

def find_font(custom_path: str = "", bold: bool = False) -> Path | None:
    """Locate a loadable CJK font, preferring the custom path."""
    if not _PIL_OK:
        return None
    candidates: list[Path] = []
    custom = _resolve_custom_font_path(custom_path)
    if custom is not None:
        # Only treat a custom font as the CJK primary when it actually carries
        # Chinese glyphs; Latin display faces are routed to the Latin slot by
        # ``_resolve_font_specs`` instead of producing tofu boxes.
        if font_covers_cjk(custom) is not False:
            candidates.append(custom)

    data_dir = _plugin_data_fonts_dir()
    if data_dir is not None:
        for rel in _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR:
            candidates.append(data_dir.parent / rel)

    # Fonts bundled with the plugin (open-source subsets) so cards never rely
    # on system fonts such as Microsoft YaHei.
    bundled = bundled_fonts_dir()
    candidates.append(bundled / "NotoSansSC[wght].woff2")
    candidates.append(bundled / "NotoSansSC[wght].ttf")
    candidates.append(bundled / "NotoSansCJKsc-Regular.otf")
    candidates.append(bundled / "NotoSansSC-Regular.ttf")

    windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    names = (
        _SYSTEM_FONTS_WINDOWS_BOLD if bold else _SYSTEM_FONTS_WINDOWS_REGULAR
    )
    for name in names:
        candidates.append(windir / name)

    candidates.extend(Path(font) for font in _SYSTEM_FONTS_UNIX_REGULAR)

    if not candidates:
        return None
    for candidate in candidates:
        if candidate.exists() and _truetype_loadable(candidate):
            return candidate

    # Last resort on Unix: ask fontconfig.
    if os.name != "nt":
        try:
            result = subprocess.run(
                ["fc-match", "-f", "%{file}", ":lang=zh"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0 and result.stdout.strip():
                candidate = Path(result.stdout.strip())
                if _truetype_loadable(candidate):
                    return candidate
        except Exception:
            pass
    return None


def find_fallback_fonts(primary_path: Path | None = None) -> list[Path]:
    """Locate symbol / emoji fonts used when the CJK font lacks a glyph."""
    if not _PIL_OK:
        return []
    candidates: list[Path] = []
    data_dir = _plugin_data_fonts_dir()
    if data_dir is not None:
        for rel in _FALLBACK_FONTS_PLUGIN:
            candidates.append(data_dir.parent / rel)
    windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in _FALLBACK_FONTS_WINDOWS:
        candidates.append(windir / name)
    candidates.extend(Path(font) for font in _FALLBACK_FONTS_UNIX)
    result: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            if not candidate.is_file():
                continue
            key = str(candidate.resolve())
        except Exception:
            key = str(candidate)
        if key in seen:
            continue
        if not _truetype_loadable(candidate):
            continue
        seen.add(key)
        result.append(candidate)
    return result


def _normalize_multiline(text: Any) -> str:
    """Normalize line endings while keeping the author's original layout."""
    value = str(text or "")
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    return value.strip("\n")


def _wrap_text(text: str, font: Any, max_width: float) -> list[str]:
    """Grapheme-wise wrapping suitable for CJK, Latin, kaomoji and emoji.

    Preserves newlines, blank lines, leading indentation and repeated spaces so
    kaomoji / ASCII art / list formatting survives unchanged.  Each line's
    break point is found by binary search over prefix widths (O(log n)
    ``getlength`` calls) instead of measuring every growing prefix, which keeps
    the exact same greedy break decisions.
    """
    if not text:
        return []
    lines: list[str] = []
    measure = font.getlength
    for raw_line in _normalize_multiline(text).split("\n"):
        raw_line = raw_line.rstrip()
        if not raw_line:
            lines.append("")
            continue
        tokens = text_atoms(raw_line)
        n = len(tokens)
        start = 0
        while start < n:
            if measure("".join(tokens[start:])) <= max_width:
                lines.append("".join(tokens[start:]))
                break
            # A single character always stays on the line, even if too wide.
            lo, hi = start + 1, n - 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if measure("".join(tokens[start:mid])) <= max_width:
                    lo = mid
                else:
                    hi = mid - 1
            segment = "".join(tokens[start:lo]).rstrip()
            if segment:
                lines.append(segment)
            start = lo + 1 if lo < n and tokens[lo] == " " else lo
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _ellipsize(text: str, font: Any, max_width: float) -> str:
    return fit_clusters(text, font.getlength, max_width)


def _clip_lines(
    lines: list[str], max_lines: int, font: Any, max_width: float
) -> list[str]:
    if max_lines <= 0:
        return []
    if len(lines) <= max_lines:
        return lines
    clipped = list(lines[:max_lines])
    clipped[-1] = _ellipsize(clipped[-1] + "…", font, max_width)
    return clipped


def _truncate_desc(desc: str, title: str, limit: int) -> str:
    text = _normalize_multiline(desc)
    title_flat = " ".join(str(title or "").split())
    text_flat = " ".join(text.split())
    if not text_flat or text_flat == title_flat:
        return ""
    if limit > 0 and len(text) > limit:
        return truncate_clusters(text, limit)
    return text


def _comment_images(entry: Any) -> list[str]:
    """Safely read a comment's image list (list/tuple/single string)."""
    if not isinstance(entry, dict):
        return []
    raw = entry.get("images")
    if isinstance(raw, str):
        items: list[Any] = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []
    return [u.strip() for u in items if isinstance(u, str) and u.strip()]


class CardRenderer:
    """Render a ``ParsedMedia`` result into a rounded PNG info card."""

    def __init__(self, settings: PluginSettings) -> None:
        self.settings = settings
        self._fonts: dict[tuple[Any, ...], Any] = {}
        self._font_specs: dict[tuple[Any, ...], tuple[Any, Any]] = {}
        self._primary: Path | None = None
        self._bold: Path | None = None
        self._fallback_fonts: list[Path] = []
        self._warned = False
        self._cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._cache_limit = 32
        # Guard every shared OrderedDict below: ``render_async`` runs on a
        # thread pool, so concurrent renders previously raced between
        # ``get``/``move_to_end``/``popitem`` and could raise KeyError.
        self._cache_lock = threading.RLock()
        # Pillow/TextFont objects keep mutable caches, so each worker thread
        # owns its own font instances instead of sharing them across renders.
        self._local = threading.local()
        self._cover_decode_cache: "OrderedDict[str, Any]" = OrderedDict()
        self._cover_prepared_cache: "OrderedDict[tuple[str, int], Any]" = OrderedDict()
        self._avatar_prepared_cache: "OrderedDict[tuple[str, int], Any]" = OrderedDict()
        self._key_parts_cache: dict[tuple[str, str, str, str], list[str]] = {}
        if _PIL_OK:
            try:
                self._primary = find_font(settings.custom_font_path, bold=False)
                self._bold = find_font(settings.custom_font_path, bold=True) or self._primary
            except Exception:
                self._primary = None
                self._bold = None
            if self._primary is None:
                logger.warning(
                    "⚠️ 未找到可用中文字体，信息卡片将以文字摘要回退；可在插件设置中填写自定义字体路径"
                )
            else:
                cache_key = str(self._primary)
                cached_fallbacks = _FALLBACK_FONTS_CACHE.get(cache_key)
                if cached_fallbacks is not None:
                    self._fallback_fonts = list(cached_fallbacks)
                else:
                    try:
                        self._fallback_fonts = find_fallback_fonts(self._primary)
                    except Exception:
                        self._fallback_fonts = []
                    _FALLBACK_FONTS_CACHE[cache_key] = list(self._fallback_fonts)

    @property
    def available(self) -> bool:
        return _PIL_OK and self._primary is not None

    def _resolve_font_specs(
        self, style: str, bold: bool, body: bool = False
    ) -> tuple[Any, Any]:
        """Choose CJK / Latin font files for the active style and settings.

        Body copy (description + comments) follows a readable sans-serif when
        the user keeps ``跟随风格``; expressive display fonts stay on titles
        and badges instead of hurting long-text legibility.
        """
        custom = str(getattr(self.settings, "custom_font_path", "") or "").strip()
        card_zh = getattr(self.settings, "card_font_zh", "跟随风格")
        card_en = getattr(self.settings, "card_font_en", "跟随风格")
        key = (style, custom, str(card_zh), str(card_en), bool(bold), bool(body))
        with self._cache_lock:
            cached = self._font_specs.get(key)
        if cached is not None:
            return cached
        zh_path: Path | None = None
        en_path: Path | None = None
        custom_file = _resolve_custom_font_path(custom) if custom else None
        custom_is_cjk = (
            font_covers_cjk(custom_file) is not False if custom_file is not None else False
        )
        if custom_file is not None:
            if custom_is_cjk:
                zh_path = custom_file
            else:
                # Latin-only custom font (e.g. Poppins): use it for Latin text
                # and keep a real CJK face for Chinese.
                en_path = custom_file
        if zh_path is None:
            try:
                if body and str(card_zh).strip() == "跟随风格":
                    body_en = "Inter" if str(card_en).strip() == "跟随风格" else card_en
                    chosen_zh, chosen_en = resolve_font_paths(
                        "思源黑体", body_en, style, bold=bold
                    )
                else:
                    chosen_zh, chosen_en = resolve_font_paths(
                        card_zh, card_en, style, bold=bold
                    )
                if chosen_zh is not None:
                    zh_path = chosen_zh
                if en_path is None and chosen_en is not None:
                    en_path = chosen_en
            except Exception:
                pass
        if zh_path is None:
            zh_path = self._bold if (bold and self._bold) else self._primary
        spec = (zh_path, en_path)
        with self._cache_lock:
            self._font_specs[key] = spec
        return spec

    def _style_for(self, platform: str | None = None) -> str:
        """Effective card style for a platform (per-platform override or default)."""
        return resolve_platform_style(
            getattr(self.settings, "card_style", DEFAULT_CARD_STYLE),
            getattr(self.settings, "card_platform_styles", None),
            platform,
        )

    def _font(
        self,
        size: int,
        bold: bool = False,
        style: str | None = None,
        body: bool = False,
    ) -> Any | None:
        if not self.available:
            return None
        if style is None:
            style = getattr(self._local, "active_style", None) or self._style_for(None)
        zh_path, en_path = self._resolve_font_specs(style, bold, body=body)
        if zh_path is None:
            return None
        # Body copy (description + comments) uses a Medium-level weight so it
        # stays crisp instead of looking thin at phone-viewing scale.
        weight = BODY_FONT_WEIGHT if (body and not bold) else None
        key = (size, bool(bold), str(zh_path), str(en_path or ""), bool(body), weight)
        fonts = getattr(self._local, "fonts", None)
        if fonts is None:
            fonts = {}
            self._local.fonts = fonts
        if key not in fonts:
            try:
                fonts[key] = TextFont(
                    zh_path,
                    self._fallback_fonts,
                    size,
                    latin_path=en_path,
                    bold=bold,
                    weight=weight,
                )
            except Exception:
                fonts[key] = None
        return fonts[key]

    def _font_key_parts(self, style: str | None = None) -> list[str]:
        """Stable strings used in the rendered-card cache key."""
        style = normalize_style(style or self._style_for(None))
        custom = str(getattr(self.settings, "custom_font_path", "") or "").strip()
        card_zh = str(getattr(self.settings, "card_font_zh", "跟随风格"))
        card_en = str(getattr(self.settings, "card_font_en", "跟随风格"))
        memo_key = (style, custom, card_zh, card_en)
        with self._cache_lock:
            cached_parts = self._key_parts_cache.get(memo_key)
        if cached_parts is not None:
            return list(cached_parts)
        zh, en = resolve_font_names(card_zh, card_en, style)
        parts = [style, custom, zh, en]
        for body in (False, True):
            for bold in (False, True):
                zh_path, en_path = self._resolve_font_specs(style, bold, body=body)
                parts.append(f"{'b' if body else 't'}{'1' if bold else '0'}:{zh_path or ''}|{en_path or ''}")
        with self._cache_lock:
            self._key_parts_cache[memo_key] = parts
        return list(parts)

    def _theme(self, platform: str) -> Theme:
        """iOS system colours + the platform's brand accent."""
        mode = self.settings.card_theme
        is_dark = mode == "深色" or (mode == "自动" and _is_dark_time())
        accent = PLATFORM_ACCENTS.get(platform)
        if accent is None:
            brand = ios_theme_for(platform)
            accent = brand.accent if brand is not None else DEFAULT_ACCENT
        if is_dark:
            # iOS dark mode lifts brand colours slightly for legibility.
            accent = lighten(accent, 0.18)
            return Theme(
                surface=IOS_GROUPED_BG_DARK,
                panel=IOS_PANEL_DARK,
                chip=blend(IOS_GROUPED_BG_DARK, (118, 118, 128), 0.28),
                text=IOS_LABEL_DARK,
                subtext=(188, 188, 193),
                meta=(142, 142, 147),
                divider=(58, 58, 60),
                accent=accent,
                is_dark=True,
            )
        return Theme(
            surface=IOS_GROUPED_BG_LIGHT,
            panel=IOS_PANEL_LIGHT,
            chip=blend(IOS_GROUPED_BG_LIGHT, (118, 118, 128), 0.14),
            text=IOS_LABEL_LIGHT,
            subtext=(62, 62, 68),
            meta=(142, 142, 147),
            divider=(209, 209, 214),
            accent=accent,
            is_dark=False,
        )

    # region image preparation
    @staticmethod
    def _resample() -> Any:
        try:
            return Image.Resampling.LANCZOS
        except AttributeError:  # Pillow < 9.1
            return Image.LANCZOS

    @staticmethod
    def _image_digest(data: bytes) -> str:
        return hashlib.blake2b(data, digest_size=12).hexdigest()

    @staticmethod
    def _open_rgb(data: bytes) -> Any | None:
        """Decode bytes into an upright RGB image (skipping needless EXIF copy)."""
        try:
            with Image.open(BytesIO(data)) as raw:
                orientation = 1
                try:
                    orientation = int(raw.getexif().get(0x0112, 1) or 1)
                except Exception:
                    orientation = 1
                if orientation not in (1,):
                    rotated = ImageOps.exif_transpose(raw)
                    try:
                        return rotated.convert("RGB")
                    finally:
                        rotated.close()
                return raw.convert("RGB")
        except Exception as exc:
            logger.debug("解码卡片图片失败：%s", exc)
            return None

    def _decode_cover(self, data: bytes | None) -> Any | None:
        if not data:
            return None
        key = self._image_digest(data)
        with self._cache_lock:
            cached = self._cover_decode_cache.get(key)
            if cached is not None:
                self._cover_decode_cache.move_to_end(key)
                return cached
        img = self._open_rgb(data)
        if img is not None:
            with self._cache_lock:
                self._cover_decode_cache[key] = img
                self._cover_decode_cache.move_to_end(key)
                while len(self._cover_decode_cache) > 3:
                    self._cover_decode_cache.popitem(last=False)
        return img

    def _prepare_cover(self, data: bytes | None, width: int) -> Any | None:
        if not data:
            return None
        digest = self._image_digest(data)
        key = (digest, int(width))
        with self._cache_lock:
            cached = self._cover_prepared_cache.get(key)
            if cached is not None:
                self._cover_prepared_cache.move_to_end(key)
                return cached
        try:
            img = self._decode_cover(data)
            if img is None:
                return None
            src_w, src_h = img.size
            if src_w <= 0 or src_h <= 0:
                return None
            max_height = 430
            scaled_h = src_h * width / src_w
            source = img
            if scaled_h > max_height:
                crop_h = max(1, int(src_w * max_height / width))
                top = max(0, (src_h - crop_h) // 2)
                source = img.crop((0, top, src_w, top + crop_h))
                scaled_h = max_height
            try:
                target_h = max(1, int(scaled_h))
                if target_h < 40:
                    return None
                prepared = source.resize((width, target_h), self._resample())
            finally:
                if source is not img:
                    try:
                        source.close()
                    except Exception:
                        pass
            with self._cache_lock:
                self._cover_prepared_cache[key] = prepared
                self._cover_prepared_cache.move_to_end(key)
                while len(self._cover_prepared_cache) > 12:
                    self._cover_prepared_cache.popitem(last=False)
            return prepared
        except Exception as exc:
            logger.debug("准备卡片封面失败：%s", exc)
            return None

    def _prepare_avatar(self, data: bytes | None, size: int = 44) -> Any | None:
        if not data:
            return None
        digest = self._image_digest(data)
        key = (digest, int(size))
        with self._cache_lock:
            cached = self._avatar_prepared_cache.get(key)
            if cached is not None:
                self._avatar_prepared_cache.move_to_end(key)
                return cached
        try:
            img = self._open_rgb(data)
            if img is None:
                return None
            try:
                w, h = img.size
                side = min(w, h)
                if side <= 0:
                    return None
                left = (w - side) // 2
                top = (h - side) // 2
                source = img
                if w != h:
                    source = img.crop((left, top, left + side, top + side))
                try:
                    prepared = source.resize((size, size), self._resample())
                finally:
                    if source is not img:
                        try:
                            source.close()
                        except Exception:
                            pass
            finally:
                img.close()
            with self._cache_lock:
                self._avatar_prepared_cache[key] = prepared
                self._avatar_prepared_cache.move_to_end(key)
                while len(self._avatar_prepared_cache) > 12:
                    self._avatar_prepared_cache.popitem(last=False)
            return prepared
        except Exception as exc:
            logger.debug("准备卡片头像失败：%s", exc)
            return None

    @staticmethod
    def _paste_rounded(canvas: Any, img: Any, x: int, y: int, radius: int) -> None:
        """Paste with an iOS continuous-corner (squircle) mask."""
        mask = squircle_mask((Image, ImageDraw, ImageOps), img.size, radius)
        try:
            canvas.paste(img, (x, y), mask)
        finally:
            try:
                mask.close()
            except Exception:
                pass

    @staticmethod
    def _paste_circle(canvas: Any, img: Any, x: int, y: int) -> None:
        size = img.size[0]
        if size <= 0:
            return
        big = max(4, size * 4)
        mask = Image.new("L", (big, big), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
        try:
            resample = CardRenderer._resample()
        except Exception:
            resample = 1
        mask = mask.resize((size, size), resample)
        try:
            canvas.paste(img, (x, y), mask)
        finally:
            try:
                mask.close()
            except Exception:
                pass

    # endregion

    # region cache
    def _cache_key(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None,
        avatar_bytes: bytes | None,
    ) -> str:
        mode = self.settings.card_theme
        is_dark = mode == "深色" or (mode == "自动" and _is_dark_time())
        author = media.author.display if media.author else ""
        style = self._style_for(media.platform)
        digest = hashlib.blake2b(digest_size=10)
        digest.update(
            "\x1f".join(
                [
                    style,
                    media.platform or "",
                    media.video_id or "",
                    media.title or "",
                    media.desc or "",
                    author,
                    media.cover_url or "",
                    str(len(media.image_list)),
                    str(len(media.subtitles)),
                    "dark" if is_dark else "light",
                    str(self.settings.card_show_cover),
                    str(self.settings.card_show_avatar),
                    str(self.settings.summary_max_length),
                    "ios-v12",
                    str(len(media.comments)),
                    str(getattr(self.settings, "comment_count", 0)),
                    "|".join(
                        f"{c.get('text', '')}#{len(_comment_images(c))}#"
                        f"{','.join(_comment_images(c)[:1])}"
                        for c in media.comments[:3]
                        if isinstance(c, dict)
                    ),
                    *self._font_key_parts(style),
                ]
            ).encode("utf-8", "ignore")
        )
        for data in (cover_bytes, avatar_bytes):
            if data:
                digest.update(hashlib.blake2b(data, digest_size=8).digest())
            else:
                digest.update(b"\x00")
        return digest.hexdigest()

    def _cache_get(self, key: str) -> bytes | None:
        with self._cache_lock:
            value = self._cache.get(key)
            if value is not None:
                self._cache.move_to_end(key)
            return value

    def _cache_put(self, key: str, png: bytes) -> None:
        with self._cache_lock:
            self._cache[key] = png
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_limit:
                self._cache.popitem(last=False)

    # endregion

    async def render_async(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None = None,
        avatar_bytes: bytes | None = None,
    ) -> bytes | None:
        if not self.available:
            return None
        try:
            key = self._cache_key(media, cover_bytes, avatar_bytes)
            cached = self._cache_get(key)
            if cached is not None:
                return cached
            # Key/hash already computed above: render the miss directly instead
            # of going through ``render()`` and hashing cover/avatar twice.
            png = await asyncio.to_thread(
                self._render_uncached, media, cover_bytes, avatar_bytes
            )
            if png:
                self._cache_put(key, png)
            return png
        except Exception:
            logger.debug("异步渲染信息卡失败", exc_info=True)
            return None

    def render(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None = None,
        avatar_bytes: bytes | None = None,
    ) -> bytes | None:
        if not self.available:
            return None
        try:
            key = self._cache_key(media, cover_bytes, avatar_bytes)
            cached = self._cache_get(key)
            if cached is not None:
                return cached
            png = self._render_uncached(media, cover_bytes, avatar_bytes)
            if png:
                self._cache_put(key, png)
            return png
        except Exception:
            return None

    def _render_uncached(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None,
        avatar_bytes: bytes | None,
    ) -> bytes | None:
        try:
            return self._render_sync(media, cover_bytes, avatar_bytes)
        except Exception:
            if not self._warned:
                self._warned = True
                logger.warning("渲染信息卡失败，将回退为文字摘要", exc_info=True)
            return None

    def _render_sync(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None,
        avatar_bytes: bytes | None,
    ) -> bytes | None:
        self._local.active_style = self._style_for(media.platform)
        try:
            return self._render_sync_impl(media, cover_bytes, avatar_bytes)
        finally:
            self._local.active_style = None

    def _render_sync_impl(
        self,
        media: ParsedMedia,
        cover_bytes: bytes | None,
        avatar_bytes: bytes | None,
    ) -> bytes | None:
        platform = media.platform or "媒体解析"
        theme = self._theme(media.platform)
        style = self._style_for(media.platform)

        raw_title = normalize_emoji_text(
            _normalize_multiline(media.title), media.platform or ""
        )
        raw_desc_full = normalize_emoji_text(
            _normalize_multiline(media.desc), media.platform or ""
        )
        raw_title_flat = " ".join(raw_title.split())
        raw_desc_flat = " ".join(raw_desc_full.split())
        # Some upstream services still return a truncated prefix of the body as
        # the title (e.g. 40/60/80 chars).  Treat those as body-only so the card
        # never shows a chopped sentence as its headline.
        if (
            raw_title_flat
            and raw_desc_flat
            and len(raw_title_flat) in (40, 60, 80)
            and raw_desc_flat.startswith(raw_title_flat)
            and len(raw_desc_flat) > len(raw_title_flat)
        ):
            raw_title = ""
            raw_title_flat = ""
        body_only = not raw_title_flat and bool(raw_desc_flat)

        badge_font = self._font(22, bold=True, style=style)
        author_font = self._font(28, bold=True, style=style)
        title_font = self._font(31 if body_only else 40, bold=not body_only, style=style)
        desc_font = self._font(30, style=style, body=True)
        meta_font = self._font(22, style=style)
        section_font = self._font(22, bold=True, style=style)
        comment_font = self._font(27, style=style, body=True)
        comment_author_font = self._font(25, bold=True, style=style)
        if not all(
            [
                badge_font,
                author_font,
                title_font,
                desc_font,
                meta_font,
                section_font,
                comment_font,
                comment_author_font,
            ]
        ):
            return None

        # --- prepare assets ---
        cover_source = (
            self._decode_cover(cover_bytes)
            if (cover_bytes and self.settings.card_show_cover)
            else None
        )
        if style == STYLE_SOCIAL:
            # 社交卡片自己按满宽准备封面，避免重复缩放
            cover = None
        else:
            cover = (
                self._prepare_cover(cover_bytes, CONTENT_WIDTH)
                if (cover_bytes and self.settings.card_show_cover)
                else None
            )
        avatar = (
            self._prepare_avatar(avatar_bytes, 46)
            if (avatar_bytes and self.settings.card_show_avatar)
            else None
        )

        # --- prepare text blocks ---
        if body_only:
            # Body-only posts (Weibo / Telegram / ACG dynamics ...): keep the
            # body as readable lead copy instead of chopping it into a title.
            title_text = _truncate_desc(raw_desc_full, "", CARD_DESC_MAX_CHARS)
            desc_text = ""
            title_max_lines = CARD_BODY_MAX_LINES
        else:
            title_text = raw_title
            desc_text = _truncate_desc(
                raw_desc_full, raw_title, CARD_DESC_MAX_CHARS
            )
            title_max_lines = 8 if "\n" in title_text else 6
        title_lines = _clip_lines(
            _wrap_text(title_text, title_font, CONTENT_WIDTH),
            title_max_lines,
            title_font,
            CONTENT_WIDTH,
        )
        desc_lines = _clip_lines(
            _wrap_text(desc_text, desc_font, CONTENT_WIDTH),
            CARD_DESC_MAX_LINES,
            desc_font,
            CONTENT_WIDTH,
        )
        author_text = media.author.display if media.author else ""
        author_text = normalize_emoji_text(author_text, media.platform or "")
        chips = describe_media_badges(media)

        # --- hot comments: structured iOS inset panel ---
        comment_blocks: list[dict[str, Any]] = []
        comment_limit = int(getattr(self.settings, "comment_count", 0) or 0)
        shared_thread = any(
            isinstance(entry, dict) and entry.get("is_anchor") for entry in (media.comments or [])
        )
        if shared_thread and comment_limit > 0:
            # Shared-comment links must show the target comment plus its replies.
            comment_limit = max(comment_limit, 4)
        if comment_limit > 0 and media.comments:
            for entry in media.comments:
                text = normalize_emoji_text(
                    _normalize_multiline(entry.get("text")), media.platform or ""
                )
                comment_images = _comment_images(entry)
                if comment_images:
                    text = (text.rstrip() + " [图片]").strip() if text.strip() else "[图片]"
                if not text.strip():
                    continue
                author_name = str(entry.get("author") or "").strip()
                if entry.get("is_anchor"):
                    author_name = f"被分享的评论 · {author_name}" if author_name else "被分享的评论"
                elif entry.get("is_reply"):
                    reply_to = str(entry.get("reply_to") or "").strip()
                    if reply_to:
                        author_name = f"{author_name or '回复'} 回复 @{reply_to}"
                try:
                    likes = int(entry.get("likes") or 0)
                except (TypeError, ValueError):
                    likes = 0
                lines = _clip_lines(
                    _wrap_text(
                        _truncate_desc(text, "", 200),
                        comment_font,
                        CONTENT_WIDTH - 40,
                    ),
                    4,
                    comment_font,
                    CONTENT_WIDTH - 40,
                )
                if not lines:
                    continue
                comment_blocks.append(
                    {
                        "author": author_name,
                        "likes": likes,
                        "lines": lines,
                        "text": text,
                        "images": comment_images,
                    }
                )
                if len(comment_blocks) >= min(comment_limit, 4):
                    break

        # --- visual style renderer (all styles; legacy glass stays as fallback) ---
        styled = render_styled_card(
            style,
            CardContext(
                pil=(Image, ImageDraw, ImageOps),
                platform=platform,
                accent=theme.accent,
                is_dark=theme.is_dark,
                cover=cover,
                cover_bytes=cover_bytes,
                avatar=avatar,
                title_lines=title_lines,
                desc_lines=desc_lines,
                author_text=author_text,
                chips=chips,
                comment_blocks=comment_blocks,
                font=self._font,
                prepare_cover=self._prepare_cover,
                show_cover=bool(self.settings.card_show_cover),
                body_only=body_only,
                title_raw=title_text,
                desc_raw=desc_text,
                cover_source=cover_source,
            ),
        )
        if styled is not None:
            return styled

        # --- metrics ---
        header_h = 46
        title_line_h = 46 if body_only else 54
        desc_line_h = 47
        chip_h = 42
        chip_gap = 10
        chip_pad_x = 18
        pill_h = 42
        pill_pad_x = 18

        chip_rows: list[list[tuple[str, int]]] = []
        row: list[tuple[str, int]] = []
        row_width = 0
        for label in chips:
            width = int(meta_font.getlength(label)) + chip_pad_x * 2
            if row and row_width + chip_gap + width > CONTENT_WIDTH:
                chip_rows.append(row)
                row = []
                row_width = 0
            row_width += width + (chip_gap if row else 0)
            row.append((label, width))
        if row:
            chip_rows.append(row)

        comment_pad = 20
        comment_author_h = 40
        comment_line_h = 42
        comment_sep_gap = 16
        comment_panel_h = 0
        if comment_blocks:
            block_heights = [
                comment_author_h + len(block["lines"]) * comment_line_h
                for block in comment_blocks
            ]
            comment_panel_h = (
                comment_pad * 2
                + sum(block_heights)
                + (len(comment_blocks) - 1) * (comment_sep_gap * 2 + 1)
            )

        # --- total height ---
        height = PADDING
        if cover is not None:
            height += cover.size[1] + 24
        height += header_h
        if title_lines:
            height += 20 + len(title_lines) * title_line_h
        if desc_lines:
            height += 12 + len(desc_lines) * desc_line_h
        if chip_rows or comment_blocks:
            height += 27  # hairline divider + breathing room
        if chip_rows:
            height += len(chip_rows) * chip_h + (len(chip_rows) - 1) * chip_gap
        if chip_rows and comment_blocks:
            height += 22
        if comment_blocks:
            height += 34 + comment_panel_h
        height += PADDING
        height = max(height, 180)

        # --- canvas: grouped background with continuous-corner outline ---
        pil = (Image, ImageDraw, ImageOps)
        canvas = Image.new("RGBA", (CARD_WIDTH, height), theme.surface + (255,))
        # Stroke follows the same continuous-corner geometry as the mask so no
        # sliver of background peeks out at the rounded corners.
        draw_squircle_outline(canvas, pil, CORNER_RADIUS, theme.divider, 1)
        card_mask = squircle_mask(pil, (CARD_WIDTH, height), CORNER_RADIUS)
        try:
            canvas.putalpha(card_mask)
        finally:
            try:
                card_mask.close()
            except Exception:
                pass
        draw = ImageDraw.Draw(canvas)

        cursor = PADDING

        # Cover image
        if cover is not None:
            self._paste_rounded(canvas, cover, PADDING, cursor, COVER_RADIUS)
            cursor += cover.size[1] + 24

        # Header row: avatar + author on the left, tinted platform capsule on the right
        row_y = cursor
        pill_bg = blend(theme.surface, theme.accent, 0.24 if theme.is_dark else 0.12)
        pill_fg = lighten(theme.accent, 0.12) if theme.is_dark else theme.accent
        badge_icon = platform_icon(
            pil,
            platform,
            26,
            pill_fg,
            font=getattr(badge_font, "primary", badge_font),
        )
        icon_lead = 34 if badge_icon is not None else 0  # 26px icon + 8px gap
        pill_label = _ellipsize(
            platform, badge_font, CONTENT_WIDTH * 0.46 - icon_lead
        )
        pill_w = icon_lead + int(badge_font.getlength(pill_label)) + pill_pad_x * 2
        pill_h = max(pill_h, min(pill_h, header_h))

        author_x = PADDING
        has_left = False
        if avatar is not None:
            self._paste_circle(
                canvas, avatar, PADDING, row_y + (header_h - avatar.size[1]) // 2
            )
            author_x += avatar.size[1] + 14
            has_left = True
        if author_text:
            pill_x = PADDING + CONTENT_WIDTH - pill_w
            avail = pill_x - 16 - author_x
            if avail > 40:
                label = _ellipsize(author_text, author_font, avail)
                draw_text(
                    draw,
                    (author_x, row_y + header_h / 2),
                    label,
                    font=author_font,
                    fill=theme.text,
                    anchor="lm",
                )
            has_left = True
        else:
            pill_x = author_x if has_left else PADDING
        pill_y = row_y + (header_h - pill_h) // 2
        _alpha_round_rect(
            canvas,
            pil,
            (pill_x, pill_y, pill_x + pill_w, pill_y + pill_h),
            pill_h // 2,
            fill=pill_bg,
        )
        if badge_icon is not None:
            canvas.paste(
                badge_icon,
                (pill_x + pill_pad_x, pill_y + (pill_h - badge_icon.size[1]) // 2),
                badge_icon,
            )
        draw_text(
            draw,
            (pill_x + pill_pad_x + icon_lead, pill_y + pill_h / 2),
            pill_label,
            font=badge_font,
            fill=pill_fg,
            anchor="lm",
        )
        cursor += header_h

        # Title (iOS Large Title hierarchy, no decorative bar)
        if title_lines:
            cursor += 20
            for line in title_lines:
                draw_text(draw, (PADDING, cursor), line, font=title_font, fill=theme.text)
                cursor += title_line_h

        # Description
        if desc_lines:
            cursor += 12
            for line in desc_lines:
                draw_text(draw, (PADDING, cursor), line, font=desc_font, fill=theme.subtext)
                cursor += desc_line_h

        # Divider before chips / comments
        if chip_rows or comment_blocks:
            cursor += 12
            draw.line(
                (PADDING, cursor, PADDING + CONTENT_WIDTH - 1, cursor),
                fill=theme.divider,
                width=1,
            )
            cursor += 15

        # Chips: tertiarySystemFill capsules
        if chip_rows:
            for row_index, chip_row in enumerate(chip_rows):
                chip_x = PADDING
                for label, chip_width in chip_row:
                    _alpha_round_rect(
                        canvas,
                        pil,
                        (chip_x, cursor, chip_x + chip_width, cursor + chip_h),
                        chip_h // 2,
                        fill=theme.chip,
                    )
                    draw_text(
                        draw,
                        (chip_x + chip_pad_x, cursor + chip_h / 2),
                        label,
                        font=meta_font,
                        fill=theme.subtext,
                        anchor="lm",
                    )
                    chip_x += chip_width + chip_gap
                cursor += chip_h
                if row_index < len(chip_rows) - 1:
                    cursor += chip_gap

        # Hot comments: section header + inset grouped panel
        if comment_blocks:
            if chip_rows:
                cursor += 22
            dot_y = cursor + 11
            draw.ellipse(
                (PADDING, dot_y - 5, PADDING + 10, dot_y + 5), fill=theme.accent
            )
            draw_text(draw, (PADDING + 20, cursor), "热评", font=section_font, fill=theme.meta)
            cursor += 34
            panel_top = cursor
            panel_bottom = panel_top + comment_panel_h
            _alpha_round_rect(
                canvas,
                pil,
                (PADDING, panel_top, PADDING + CONTENT_WIDTH - 1, panel_bottom),
                PANEL_RADIUS,
                fill=theme.panel,
            )
            y = panel_top + comment_pad
            inner_left = PADDING + comment_pad
            inner_right = PADDING + CONTENT_WIDTH - comment_pad - 1
            for index, block in enumerate(comment_blocks):
                if block["author"]:
                    draw_text(
                        draw,
                        (inner_left, y),
                        block["author"],
                        font=comment_author_font,
                        fill=theme.text,
                    )
                if block["likes"] > 0:
                    likes_text = f"赞 {block['likes']}"
                    likes_w = meta_font.getlength(likes_text)
                    draw_text(
                        draw,
                        (inner_right - likes_w, y + 2),
                        likes_text,
                        font=meta_font,
                        fill=theme.meta,
                    )
                y += comment_author_h
                for line in block["lines"]:
                    draw_text(
                        draw, (inner_left, y), line, font=comment_font, fill=theme.subtext
                    )
                    y += comment_line_h
                if index < len(comment_blocks) - 1:
                    y += comment_sep_gap
                    draw.line((inner_left, y, inner_right, y), fill=theme.divider, width=1)
                    y += 1 + comment_sep_gap

        output = BytesIO()
        # 默认 PNG 压缩（zlib level 6）比 optimize=True 快约 5 倍；再降到 level 2
        # 编码快约 20%，体积只大 ~4%，解码像素完全一致（无损）。
        canvas.save(output, format="PNG", compress_level=2)
        try:
            canvas.close()
        except Exception:
            pass
        return output.getvalue()
