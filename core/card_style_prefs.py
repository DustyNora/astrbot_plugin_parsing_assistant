"""Per-platform card style preferences.

The default card style lives in ``send.card_style``.  Users can optionally
override it for individual platforms with ``send.card_platform_styles`` stored
as ``平台=风格`` lines (or a JSON object).  Both the configuration layer and the
card renderer share the helpers here so aliases such as ``B站`` / ``bilibili``
resolve to the same canonical platform name.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

FOLLOW_DEFAULT = "跟随默认"
_FOLLOW_DEFAULT_WORDS = {
    "",
    "跟随默认",
    "默认",
    "默认风格",
    "跟随全局",
    "跟随全局风格",
    "全局",
    "默认卡片",
}

_ALIAS_MAP = {
    "bilibili": "哔哩哔哩",
    "bili": "哔哩哔哩",
    "b站": "哔哩哔哩",
    "哔哩": "哔哩哔哩",
    "xhs": "小红书",
    "xiaohongshu": "小红书",
    "rednote": "小红书",
    "douyin": "抖音",
    "kuaishou": "快手",
    "weibo": "微博",
    "wechat": "微信公众号",
    "weixin": "微信公众号",
    "公众号": "微信公众号",
    "mp": "微信公众号",
    "视频号": "视频号",
    "微信视频号": "视频号",
    "zhihu": "知乎",
    "tieba": "贴吧",
    "百度贴吧": "贴吧",
    "douban": "豆瓣",
    "v2ex": "V2EX",
    "github": "GitHub",
    "gh": "GitHub",
    "csdn": "CSDN",
    "cnblogs": "博客园",
    "hupu": "虎扑",
    "nga": "NGA",
    "taptap": "TapTap",
    "miyoushe": "米游社",
    "米哈游": "米游社",
    "weishi": "微视",
    "acfun": "AcFun",
    "ac": "AcFun",
    "a站": "AcFun",
    "juejin": "稀土掘金",
    "掘金": "稀土掘金",
    "netease": "网易云音乐",
    "网易云": "网易云音乐",
    "网易云音乐": "网易云音乐",
    "ximalaya": "喜马拉雅",
    "gitee": "Gitee",
    "gitlab": "GitLab",
    "coolapk": "酷安",
    "steam": "Steam",
    "qqmusic": "QQ音乐",
    "kugou": "酷狗音乐",
    "酷狗": "酷狗音乐",
    "fanqie": "番茄小说",
    "番茄": "番茄小说",
    "xueqiu": "雪球",
    "telegram": "Telegram",
    "tg": "Telegram",
    "lanzou": "蓝奏云",
    "蓝奏": "蓝奏云",
    "youtube": "YouTube",
    "yt": "YouTube",
    "instagram": "Instagram",
    "ins": "Instagram",
    "facebook": "Facebook",
    "fb": "Facebook",
    "tiktok": "TikTok",
    "twitter": "X（Twitter）",
    "x": "X（Twitter）",
    "x(twitter)": "X（Twitter）",
    "x（twitter）": "X（Twitter）",
    "网页": "网页通用",
    "web": "网页通用",
    "通用": "网页通用",
    "lofter": "网易LOFTER",
    "网易lofter": "网易LOFTER",
    "xigua": "西瓜视频",
    "西瓜": "西瓜视频",
    "toutiao": "今日头条",
    "头条": "今日头条",
    "剪映": "剪映",
    "capcut": "剪映",
    "豆包": "豆包",
}

_FALLBACK_STYLES = (
    "毛玻璃",
    "社交卡片",
    "暗夜霓虹",
    "渐变海报",
    "终端窗口",
    "极简杂志",
    "便当盒",
    "极光",
    "电影票根",
    "黑胶唱片",
)


def normalize_platform_name(value: Any) -> str:
    """Return the canonical platform label used by parsers/media payloads."""
    name = str(value or "").strip()
    if not name:
        return ""
    if name in _ALIAS_MAP.values():
        return name
    key = name.casefold().replace(" ", "")
    if key in _ALIAS_MAP:
        return _ALIAS_MAP[key]
    # Keep unknown/custom platform labels while stripping surrounding spaces.
    return name


def _canonical_card_style(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        from .card_styles import CARD_STYLES, LEGACY_STYLE_ALIASES

        text = LEGACY_STYLE_ALIASES.get(text, text)
        return text if text in CARD_STYLES else ""
    except Exception:
        if text == "液态玻璃":
            text = "毛玻璃"
        return text if text in _FALLBACK_STYLES else ""


def normalize_platform_style_map(value: Any) -> dict[str, str]:
    """Parse ``平台=风格`` lines / JSON mapping into a canonical style map."""
    items: list[tuple[Any, Any]] = []
    if isinstance(value, Mapping):
        items.extend(value.items())
    else:
        text = str(value or "").strip()
        if not text:
            return {}
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, Mapping):
                return normalize_platform_style_map(parsed)
        for raw_line in text.replace("；", ";").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            sep_index = -1
            sep_len = 1
            for sep in ("=", "：", ":"):
                index = line.find(sep)
                if index > 0 and (sep_index < 0 or index < sep_index):
                    sep_index = index
                    sep_len = len(sep)
            if sep_index <= 0:
                continue
            items.append((line[:sep_index], line[sep_index + sep_len :]))

    result: dict[str, str] = {}
    for raw_name, raw_style in items:
        platform = normalize_platform_name(raw_name)
        style_raw = str(raw_style or "").strip()
        if not platform or style_raw in _FOLLOW_DEFAULT_WORDS:
            continue
        style = _canonical_card_style(style_raw)
        if not style:
            continue
        result[platform] = style
    return result


def platform_style_map_to_text(value: Any) -> str:
    mapping = normalize_platform_style_map(value)
    return "\n".join(f"{platform}={style}" for platform, style in mapping.items())


def find_platform_style(platform_styles: Any, platform: Any) -> str:
    """Return the configured style for ``platform``, or ``""`` when unset."""
    if not isinstance(platform_styles, Mapping):
        return ""
    name = str(platform or "").strip()
    if not name:
        return ""
    canonical = normalize_platform_name(name)
    candidates = (name, canonical, name.casefold(), canonical.casefold())
    for key in candidates:
        value = platform_styles.get(key)
        if isinstance(value, str) and value.strip():
            return _canonical_card_style(value)
    target_keys = {name.casefold(), canonical.casefold()}
    for raw_key, raw_value in platform_styles.items():
        if not isinstance(raw_value, str) or not raw_value.strip():
            continue
        if normalize_platform_name(raw_key).casefold() in target_keys:
            style = _canonical_card_style(raw_value)
            if style:
                return style
    # Combined local label such as ``YouTube/通用站点`` falls back to the
    # platform part (``YouTube``) when no exact override exists.
    if "/" in name:
        prefix = name.split("/", 1)[0].strip()
        if prefix and prefix != name:
            return find_platform_style(platform_styles, prefix)
    return ""


def resolve_platform_style(card_style: Any, platform_styles: Any, platform: Any) -> str:
    """Resolve the effective normalized style for one media platform."""
    chosen = find_platform_style(platform_styles, platform)
    try:
        from .card_styles import normalize_style

        return normalize_style(chosen or card_style)
    except Exception:
        fallback = _canonical_card_style(chosen or card_style)
        return fallback or "毛玻璃"


__all__ = [
    "FOLLOW_DEFAULT",
    "find_platform_style",
    "normalize_platform_name",
    "normalize_platform_style_map",
    "platform_style_map_to_text",
    "resolve_platform_style",
]