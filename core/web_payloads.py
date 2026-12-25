"""Pure payload builders shared by the AstrBot web controller and local server."""

from __future__ import annotations

from typing import Any

from .api import ParserAPIError
from .config import PARSER_ENGINE_CHOICES
from .links import GENERIC_PAGE_PLATFORMS, PLATFORM_DOMAINS, YTDLP_FALLBACK_PLATFORMS

PLUGIN_NAME = "astrbot_plugin_parsing_assistant"
PLUGIN_TITLE = "Astrbot Plugin Parsing Assistant"
PLUGIN_VERSION = "0.1.1"
PLUGIN_AUTHOR = "DustyNora"

ASTRBOT_CONFIG_NOTICE = (
    "在此修改会实时写入 AstrBot 插件配置并立即生效；"
    "在 AstrBot 插件设置页的修改也会自动同步到这里。"
)
LOCAL_CONFIG_NOTICE = "在此修改会实时写入本地 config.json 并立即生效。"

# Short capability notes shown in the WebUI platform panel. Native parser
# names are the authoritative keys; ``YOUTUBE_NATIVE_NAME`` is appended when
# the optional yt-dlp dependency is available.
NATIVE_CAPABILITIES: dict[str, str] = {
    "抖音": "视频 · 图集 · 短链",
    "小红书": "图文 · 视频 · Live Photo",
    "快手": "视频 · 图文",
    "哔哩哔哩": "视频 · 动态 · 专栏 · 直播",
    "微博": "图文 · 视频 · 长文",
    "微信公众号": "文章图文",
    "今日头条": "视频 · 图文",
    "X（Twitter）": "推文 · 图片 · 视频",
    "TikTok": "视频 · 图集",
    "知乎": "文章 · 回答 · 问题 · 想法",
    "贴吧": "首帖图文",
    "豆瓣": "电影图书 · 小组帖子",
    "V2EX": "主题帖",
    "GitHub": "仓库信息",
    "CSDN": "博客文章",
    "博客园": "博客文章",
    "虎扑": "主帖图文 · 视频",
    "NGA": "主楼图文",
    "TapTap": "动态图文 · 视频",
    "米游社": "帖子图文 · 视频",
    "微视": "视频",
    "AcFun": "视频 · 文章动态",
    "稀土掘金": "技术文章 · 配图",
    "网易云音乐": "单曲 · 封面 · 音频",
    "喜马拉雅": "有声单集 · 音频",
    "Gitee": "仓库概况 · Issue",
    "GitLab": "项目概况 · Issue",
    "酷安": "动态图文 · 应用详情",
    "Steam": "商店页面 · 截图 · 简介",
    "QQ音乐": "单曲 · 封面 · 音频（支持 Cookie）",
    "酷狗音乐": "单曲 · 封面 · 音频（支持 Cookie）",
    "番茄小说": "书籍信息 · 章节信息",
    "雪球": "帖子正文 · 配图",
    "Telegram": "公开频道帖子 · 图文 · 视频",
    "蓝奏云": "网盘直链 · 文件/文件夹 · 密码",
    "网页通用": "分享页元数据 · 图文/视频（支持 Cookie）",
    "视频号": "本地网页解析（可配置 Cookie）",
    "豆包": "本地网页解析（可配置 Cookie）",
    "即梦AI": "本地网页解析（可配置 Cookie）",
    "小云雀AI": "本地网页解析（可配置 Cookie）",
    "可灵AI": "本地网页解析（可配置 Cookie）",
    "海螺AI": "本地网页解析（可配置 Cookie）",
    "夸克AI": "本地网页解析（可配置 Cookie）",
    "通义千问": "本地网页解析（可配置 Cookie）",
    "腾讯元宝": "本地网页解析（可配置 Cookie）",
    "闲鱼": "本地网页解析（可配置 Cookie）",
    "拼多多": "本地网页解析（可配置 Cookie）",
    "Soul": "本地网页解析（可配置 Cookie）",
    "汽水音乐": "本地网页解析（可配置 Cookie）",
    "配音秀": "本地网页解析（可配置 Cookie）",
    "腾讯频道": "本地网页解析（可配置 Cookie）",
    "剪映": "本地网页解析（可配置 Cookie）",
    "快影": "本地网页解析（可配置 Cookie）",
    "皮皮搞笑": "本地网页解析（可配置 Cookie）",
    "西瓜视频": "本地网页解析（可配置 Cookie）",
    "绿洲": "本地网页解析（可配置 Cookie）",
    "皮皮虾": "本地网页解析（可配置 Cookie）",
    "全民K歌": "本地网页解析（可配置 Cookie）",
    "新片场": "本地网页解析（可配置 Cookie）",
    "好看视频": "本地网页解析（可配置 Cookie）",
    "梨视频": "本地网页解析（可配置 Cookie）",
    "虎牙": "本地网页解析（可配置 Cookie）",
    "美拍": "本地网页解析（可配置 Cookie）",
    "最右": "本地网页解析（可配置 Cookie）",
    "得物": "本地网页解析（可配置 Cookie）",
    "网易LOFTER": "本地网页解析（可配置 Cookie）",
    "央视": "本地网页解析（可配置 Cookie）",
    "央视频": "本地网页解析（可配置 Cookie）",
    "YouTube": "本地 yt-dlp / 分享页解析（可配置 Cookie）",
    "Instagram": "本地 yt-dlp / 分享页解析（可配置 Cookie）",
    "Facebook": "本地 yt-dlp / 分享页解析（可配置 Cookie）",
}
YOUTUBE_NATIVE_NAME = "YouTube/通用站点"


def config_summary(settings: Any) -> dict[str, Any]:
    """Read raw summary of settings kept in the status payload."""
    try:
        from .card_styles import normalize_style

        card_style_value = normalize_style(
            getattr(settings, "card_style", "毛玻璃")
        )
    except Exception:
        card_style_value = getattr(settings, "card_style", "毛玻璃")
        if card_style_value == "液态玻璃":
            card_style_value = "毛玻璃"
    try:
        from .card_style_prefs import normalize_platform_style_map

        card_platform_styles = normalize_platform_style_map(
            getattr(settings, "card_platform_styles", {}) or {}
        )
    except Exception:
        card_platform_styles = {}
    return {
        "parser_engine": settings.parser_engine,
        "base_url": settings.base_url,
        "api_key_configured": bool(settings.api_key),
        "proxy_configured": bool(settings.proxy),
        "platform_cookies_configured": bool(getattr(settings, "platform_cookies", None)),
        "api_timeout": settings.api_timeout,
        "result_cache_ttl": settings.result_cache_ttl,
        "auto_parse": {
            "debounce_interval": settings.debounce_interval,
            "group_filter_mode": settings.group_filter_mode,
            "require_at_in_group": settings.require_at_in_group,
            "domain_filter_mode": settings.domain_filter_mode,
            "enable_reply_parse": settings.enable_reply_parse,
            "enable_json_card": settings.enable_json_card,
            "enable_card_title_search": bool(
                getattr(settings, "enable_card_title_search", True)
            ),
            "max_links_per_message": settings.max_links_per_message,
            "muted_skip": settings.muted_skip,
            "enable_arbiter": settings.enable_arbiter,
            "result_cache_ttl": settings.result_cache_ttl,
        },
        "send": {
            "summary_enabled": settings.summary_enabled,
            "summary_mode": settings.summary_mode,
            "card_theme": settings.card_theme,
            "card_style": card_style_value,
            "card_platform_styles": card_platform_styles,
            "card_font_zh": getattr(settings, "card_font_zh", "跟随风格"),
            "card_font_en": getattr(settings, "card_font_en", "跟随风格"),
            "send_video": settings.send_video,
            "send_image": settings.send_image,
            "send_audio": settings.send_audio,
            "merge_send": settings.merge_send,
            "album_forward_mode": getattr(settings, "album_forward_mode", ""),
            "quote_reply_mode": getattr(settings, "quote_reply_mode", ""),
            "nitter_instances_configured": bool(
                getattr(settings, "nitter_instances", None)
            ),
            "comment_count": getattr(settings, "comment_count", 0),
            "max_video_height": getattr(settings, "max_video_height", ""),
            "image_stitch_mode": getattr(settings, "image_stitch_mode", ""),
            "image_stitch_layout": getattr(settings, "image_stitch_layout", ""),
            "image_stitch_width": getattr(settings, "image_stitch_width", 1080),
            "download_media": settings.download_media,
        },
        "reaction_emoji_enabled": settings.reaction_emoji_enabled,
        "disabled_platforms": list(settings.disabled_platforms),
    }


def _values_from_settings(settings: Any, groups: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    values: dict[str, dict[str, Any]] = {}
    for group in groups:
        sec_values: dict[str, Any] = {}
        for field in group["fields"]:
            key = field["key"]
            if key == "timeout":
                sec_values[key] = getattr(settings, "api_timeout", field["default"])
                continue
            if key == "platform_cookies":
                cookies = getattr(settings, "platform_cookies", {}) or {}
                if isinstance(cookies, dict):
                    sec_values[key] = "\n".join(
                        f"{k}={v}" for k, v in cookies.items() if str(k).strip() and str(v).strip()
                    )
                else:
                    sec_values[key] = str(cookies or "")
                continue
            if key == "card_platform_styles":
                from .card_style_prefs import platform_style_map_to_text

                sec_values[key] = platform_style_map_to_text(
                    getattr(settings, "card_platform_styles", {}) or {}
                )
                continue
            value = getattr(settings, key, field["default"])
            if isinstance(value, list):
                value = list(value)
            sec_values[key] = value
        values[group["key"]] = sec_values
    return values


def config_payload(
    settings: Any,
    *,
    editable: bool,
    notice: str = "",
    extra_values: dict[str, Any] | None = None,
    raw_config: Any = None,
) -> dict[str, Any]:
    """Payload for ``GET /config`` consumed by the WebUI settings form.

    ``schema`` lists every option from ``_conf_schema.json`` grouped by section
    and ``values`` carries the current effective value of each option, so the
    WebUI can render the complete settings form dynamically and stay in sync
    with the original configuration store.
    """
    from .config_sync import effective_values, schema_groups

    values: dict[str, Any] = {
        "parser_engine": settings.parser_engine,
        "base_url": settings.base_url,
        "api_key_configured": bool(settings.api_key),
        "proxy_configured": bool(settings.proxy),
        "platform_cookies_configured": bool(getattr(settings, "platform_cookies", None)),
        "api_timeout": settings.api_timeout,
        "result_cache_ttl": settings.result_cache_ttl,
    }
    if extra_values:
        values.update(extra_values)
    groups = schema_groups()
    if raw_config is not None:
        form_values = effective_values(raw_config)
    else:
        form_values = _values_from_settings(settings, groups)
    return {
        "ok": True,
        "editable": bool(editable),
        "notice": notice,
        "engine_choices": list(PARSER_ENGINE_CHOICES),
        "config": values,
        "schema": groups,
        "values": form_values,
        "field_count": sum(len(group.get("fields", [])) for group in groups),
    }


def status_payload(
    runtime: Any,
    *,
    ok: bool,
    detail: str,
    registered_routes: int = 0,
    transport: str = "astrbot",
) -> dict[str, Any]:
    engine = getattr(runtime, "backend", None)
    native = getattr(runtime, "native", None)
    subs = getattr(runtime, "subscriptions", None)
    subscription_status = (
        subs.status_snapshot()
        if hasattr(subs, "status_snapshot")
        else {
            "enabled": False,
            "running": False,
            "interval_minutes": 0,
            "ups": 0,
            "pushed_total": 0,
            "last_poll_at": 0,
            "last_error": "",
        }
    )
    return {
        "ok": True,
        "plugin": {
            "name": PLUGIN_NAME,
            "display_name": PLUGIN_TITLE,
            "version": PLUGIN_VERSION,
            "author": PLUGIN_AUTHOR,
        },
        "engine": {
            "mode": getattr(engine, "mode", ""),
            "native_platforms": list(getattr(native, "platform_names", [])),
            "ytdlp_available": bool(getattr(native, "ytdlp_available", False)),
        },
        "service": {
            "ok": bool(ok),
            "detail": detail,
            "base_url": runtime.settings.base_url,
            "api_key_configured": bool(runtime.settings.api_key),
        },
        "web_console": {
            "registered_routes": registered_routes,
            "transport": transport,
            "webui": "apple-glass",
        },
        "config": config_summary(runtime.settings),
        "stats": runtime.stats.snapshot(),
        "subscriptions": subscription_status,
    }


def stats_payload(stats: Any, cache: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "stats": stats.snapshot(),
        "cache": {
            "enabled": bool(cache.enabled),
            "ttl_seconds": cache.ttl,
            "entries": len(getattr(cache, "_items", {}) or {}),
        },
    }


def platforms_payload(
    settings: Any,
    *,
    native_platforms: list[str] | tuple[str, ...] | None = None,
    ytdlp_available: bool = False,
) -> dict[str, Any]:
    """Return the platform directory with local / optional service metadata.

    Every catalog entry now has a local implementation: dedicated native
    parsers, the generic share-page parser, or yt-dlp + share-page fallback for
    YouTube / Instagram / Facebook.  The external parsing service stays an
    optional setting only and no platform is service-only.
    """
    native_names = [str(name) for name in (native_platforms or []) if str(name).strip()]
    dedicated_set = set(native_names)
    if ytdlp_available and YOUTUBE_NATIVE_NAME in dedicated_set:
        dedicated_set.discard(YOUTUBE_NATIVE_NAME)
    disabled = set(settings.disabled_platforms)

    items: list[dict[str, Any]] = []
    for name, domains in PLATFORM_DOMAINS.items():
        display_name = name
        if name == "X" and "X（Twitter）" in dedicated_set:
            display_name = "X（Twitter）"
        is_dedicated = display_name in dedicated_set or name in dedicated_set
        if is_dedicated:
            tier = "native"
            capabilities = NATIVE_CAPABILITIES.get(display_name, "内置原生解析")
        elif display_name in GENERIC_PAGE_PLATFORMS:
            tier = "local"
            capabilities = "本地网页解析（可配置 Cookie）"
        elif display_name in YTDLP_FALLBACK_PLATFORMS:
            tier = "local"
            capabilities = (
                "本地 yt-dlp 解析（已就绪 · 可配置 Cookie）"
                if ytdlp_available
                else "本地分享页解析（可配置 Cookie；安装 yt-dlp 可增强）"
            )
        else:
            tier = "service"
            capabilities = "可选解析服务（本地暂未覆盖）"
        items.append(
            {
                "name": display_name,
                "domains": list(domains),
                "disabled": display_name in disabled
                or name in disabled
                or (name == "剪映" and "剪映 / CapCut" in disabled),
                "native": tier in ("native", "local"),
                "tier": tier,
                "capabilities": capabilities,
            }
        )
    # Any local parser platform missing from the domain table still gets a card.
    existing_names = {item["name"] for item in items}
    for name in native_names:
        if name in existing_names:
            continue
        if name == YOUTUBE_NATIVE_NAME:
            items.append(
                {
                    "name": name,
                    "domains": [
                        "youtube.com",
                        "youtu.be",
                        "instagram.com",
                        "facebook.com",
                    ],
                    "disabled": name in disabled,
                    "native": True,
                    "tier": "local",
                    "capabilities": "yt-dlp 扩展站点（Vimeo / SoundCloud 等）",
                }
            )
        else:
            items.append(
                {
                    "name": name,
                    "domains": [],
                    "disabled": name in disabled,
                    "native": True,
                    "tier": "native",
                    "capabilities": NATIVE_CAPABILITIES.get(name, "内置原生解析"),
                }
            )
        existing_names.add(name)
    # Dedicated native parsers first, then local extensions, then any service
    # fallback (currently none), preserving domain-table order inside a tier.
    tier_rank = {"native": 0, "local": 1, "service": 2}
    items.sort(key=lambda item: tier_rank.get(item.get("tier", "service"), 3))
    native_count = sum(1 for item in items if item["tier"] == "native")
    local_count = sum(1 for item in items if item["tier"] == "local")
    service_count = sum(1 for item in items if item["tier"] == "service")
    return {
        "ok": True,
        "count": len(items),
        "native_count": native_count,
        "local_count": local_count,
        "service_count": service_count,
        "local_supported_count": native_count + local_count,
        "platforms": items,
        "native_platforms": native_names,
        "ytdlp_available": bool(ytdlp_available),
        "disabled_platforms": list(settings.disabled_platforms),
        "extra_domains": list(settings.extra_domains),
        "domain_filter_mode": settings.domain_filter_mode,
    }


async def parse_request(
    public_api: Any,
    service: Any,
    text: str,
    download_media: bool = False,
) -> tuple[dict[str, Any], int]:
    """Run a manual parse and return ``(body, http_status)``."""
    url = str(text or "").strip()
    if not url:
        return {"status": "error", "message": "请提供要解析的 url", "data": None}, 400
    try:
        result = await public_api.parse(url, download_media=bool(download_media))
        return {"ok": True, "data": result}, 200
    except ParserAPIError as exc:
        message = service.describe_error(exc, detailed=True)
        return (
            {
                "status": "error",
                "message": message,
                "data": {"retcode": exc.retcode, "error_code": exc.error_code},
            },
            502,
        )
    except ValueError as exc:
        return {"status": "error", "message": str(exc), "data": None}, 400
    except Exception as exc:  # pragma: no cover - defensive
        return {
            "status": "error",
            "message": f"解析异常：{type(exc).__name__}: {exc}",
            "data": None,
        }, 500