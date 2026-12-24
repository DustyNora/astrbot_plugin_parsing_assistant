"""Plugin configuration loading and persistence helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_BASE_URL = "http://127.0.0.1:8051"
DEFAULT_PARSER_ENGINE = "内置优先（失败回退解析服务）"
PARSER_ENGINE_CHOICES = (
    "内置优先（失败回退解析服务）",
    "仅内置解析",
    "解析服务优先（失败回退内置）",
    "仅解析服务 API",
)


def _section(config: Any, key: str) -> Mapping[str, Any]:
    value: Any = None
    if isinstance(config, Mapping):
        value = config.get(key)
    else:
        getter = getattr(config, "get", None)
        if callable(getter):
            try:
                value = getter(key)
            except Exception:
                value = None
    return value if isinstance(value, Mapping) else {}


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_int(value: Any, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        result = int(value)
    except (TypeError, ValueError):
        result = default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text or default


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [
            item
            for line in value.replace("，", ",").replace("\r", "\n").splitlines()
            for item in line.split(",")
        ]
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def _parse_cookies(value: Any) -> dict[str, str]:
    """Parse per-platform cookies from a JSON object or ``平台=cookie`` lines."""
    result: dict[str, str] = {}
    if isinstance(value, Mapping):
        for key, raw in value.items():
            name = str(key or "").strip()
            cookie = str(raw or "").strip()
            if name and cookie:
                result[name] = cookie
        return result
    text = str(value or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            import json

            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, Mapping):
            return _parse_cookies(parsed)
    for line in text.replace("；", ";").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        sep = ""
        for candidate in ("=", "：", ":"):
            index = line.find(candidate)
            if index > 0 and (not sep or index < line.find(sep)):
                sep = candidate
        if not sep:
            continue
        name = line[: line.find(sep)].strip()
        cookie = line[line.find(sep) + len(sep) :].strip()
        if name and cookie:
            result[name] = cookie
    return result


def normalize_base_url(raw: str) -> str:
    """Normalize the service address to ``scheme://host[:port]``."""
    text = (raw or "").strip() or DEFAULT_BASE_URL
    if "://" not in text:
        text = "http://" + text
    text = text.rstrip("/")
    for suffix in ("/api/v1/parse", "/api/parse", "/api/health"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].rstrip("/")
    return text


@dataclass
class PluginSettings:
    # API
    base_url: str = DEFAULT_BASE_URL
    api_key: str = ""
    api_timeout: int = 30
    proxy: str = ""
    health_check: bool = True
    parser_engine: str = DEFAULT_PARSER_ENGINE
    platform_cookies: dict[str, str] = field(default_factory=dict)
    pan_enabled: bool = True
    nitter_instances: list[str] = field(default_factory=list)

    # Rules
    whitelist: list[str] = field(default_factory=list)
    blacklist: list[str] = field(default_factory=list)
    group_filter_mode: str = "关闭"
    group_list: list[str] = field(default_factory=list)
    require_at_in_group: bool = False
    enable_reply_parse: bool = True
    enable_json_card: bool = True
    enable_card_title_search: bool = True
    debounce_interval: int = 10
    max_links_per_message: int = 3
    domain_filter_mode: str = "仅已收录平台域名"
    extra_domains: list[str] = field(default_factory=list)
    disabled_platforms: list[str] = field(default_factory=list)
    remove_watermark: bool = True
    muted_skip: bool = True
    enable_arbiter: bool = False
    reaction_emoji_enabled: bool = False
    reaction_emoji_list: list[str] = field(default_factory=list)
    reaction_emoji_strategy: str = "随机一个"
    result_cache_ttl: int = 0

    # Send
    summary_enabled: bool = True
    summary_mode: str = "文字+卡片"
    summary_max_length: int = 200
    card_theme: str = "自动"
    card_style: str = "毛玻璃"
    card_platform_styles: dict[str, str] = field(default_factory=dict)
    card_font_zh: str = "跟随风格"
    card_font_en: str = "跟随风格"
    card_show_cover: bool = True
    card_show_avatar: bool = True
    custom_font_path: str = ""
    subtitle_preview_lines: int = 3
    comment_count: int = 3
    max_video_height: str = "自动"
    cover_mode: str = "自动"
    send_video: bool = True
    send_image: bool = True
    send_audio: bool = True
    audio_as_file: bool = False
    live_photo_mode: str = "发送视频"
    max_videos: int = 5
    max_images: int = 18
    album_forward_mode: str = "多图图集（≥2 张）"
    quote_reply_mode: str = "仅首条"
    image_stitch_mode: str = "智能（不支持的适配器）"
    image_stitch_layout: str = "智能"
    image_stitch_width: int = 1080
    download_media: bool = True
    download_fallback_url: bool = True
    download_concurrency: int = 8
    image_as_file_threshold_mb: int = 0
    video_max_size_mb: int = 100
    image_max_size_mb: int = 20
    audio_max_size_mb: int = 50
    download_timeout: int = 60
    download_retries: int = 2
    merge_send: bool = False
    merge_as_sender: bool = False
    show_download_fail_tip: bool = True
    error_notify_mode: str = "脱敏"

    # Subscribe
    subscribe_enabled: bool = True
    subscribe_interval: int = 5
    subscribe_request_delay: int = 1
    subscribe_max_push: int = 3
    subscribe_push_live: bool = True
    subscribe_ignore_lottery: bool = True
    subscribe_lottery_keywords: list[str] = field(default_factory=lambda: ["抽奖"])

    _raw_config: Any = field(default=None, repr=False, compare=False)

    @classmethod
    def from_config(cls, config: Any) -> "PluginSettings":
        config = config if config is not None else {}
        api = _section(config, "api")
        rules = _section(config, "rules")
        send = _section(config, "send")
        subscribe = _section(config, "subscribe")

        domain_mode = _as_str(rules.get("domain_filter_mode"), "仅已收录平台域名")
        if domain_mode not in ("仅已收录平台域名", "任意链接"):
            domain_mode = "仅已收录平台域名"
        group_mode = _as_str(rules.get("group_filter_mode"), "关闭")
        if group_mode not in ("关闭", "黑名单", "白名单"):
            group_mode = "关闭"
        cover_mode = _as_str(send.get("cover_mode"), "自动")
        if cover_mode not in ("自动", "始终", "不发送"):
            cover_mode = "自动"
        live_mode = _as_str(send.get("live_photo_mode"), "发送视频")
        if live_mode not in ("发送视频", "发送图片", "都发送"):
            live_mode = "发送视频"
        notify_mode = _as_str(send.get("error_notify_mode"), "脱敏")
        if notify_mode not in ("静默", "脱敏", "报错"):
            notify_mode = "脱敏"
        summary_mode = _as_str(send.get("summary_mode"), "文字+卡片")
        if summary_mode not in ("文字摘要", "渲染卡片", "文字+卡片"):
            summary_mode = "文字+卡片"
        card_theme = _as_str(send.get("card_theme"), "自动")
        if card_theme not in ("自动", "浅色", "深色"):
            card_theme = "自动"
        card_style_raw = _as_str(send.get("card_style"), "毛玻璃")
        try:
            from .card_styles import normalize_style

            card_style = normalize_style(card_style_raw)
        except Exception:
            if card_style_raw == "液态玻璃":
                card_style_raw = "毛玻璃"
            card_style = (
                card_style_raw
                if card_style_raw
                in (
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
                else "毛玻璃"
            )
        try:
            from .card_style_prefs import normalize_platform_style_map

            card_platform_styles = normalize_platform_style_map(
                send.get("card_platform_styles")
            )
        except Exception:
            card_platform_styles = {}
        try:
            from .font_manager import normalize_font_choice

            card_font_zh = normalize_font_choice(send.get("card_font_zh"), "zh")
            card_font_en = normalize_font_choice(send.get("card_font_en"), "en")
        except Exception:
            card_font_zh = _as_str(send.get("card_font_zh"), "跟随风格")
            card_font_en = _as_str(send.get("card_font_en"), "跟随风格")
        reaction_strategy = _as_str(rules.get("reaction_emoji_strategy"), "随机一个")
        if reaction_strategy not in ("随机一个", "依次全部"):
            reaction_strategy = "随机一个"
        parser_engine = _as_str(api.get("parser_engine"), DEFAULT_PARSER_ENGINE)
        if parser_engine not in PARSER_ENGINE_CHOICES:
            parser_engine = DEFAULT_PARSER_ENGINE
        album_forward_mode = _as_str(send.get("album_forward_mode"), "多图图集（≥2 张）")
        if album_forward_mode not in ("多图图集（≥2 张）", "所有图集（含单图）", "关闭"):
            album_forward_mode = "多图图集（≥2 张）"
        max_video_height = _as_str(send.get("max_video_height"), "自动")
        if max_video_height not in ("自动", "1080P", "720P", "480P", "360P"):
            max_video_height = "自动"
        image_stitch_mode = _as_str(send.get("image_stitch_mode"), "智能（不支持的适配器）")
        if image_stitch_mode not in ("关闭", "智能（不支持的适配器）", "始终拼接"):
            image_stitch_mode = "智能（不支持的适配器）"
        image_stitch_layout = _as_str(send.get("image_stitch_layout"), "智能")
        if image_stitch_layout not in ("智能", "纵向长图", "宫格"):
            image_stitch_layout = "智能"
        quote_reply_mode = _as_str(send.get("quote_reply_mode"), "仅首条")
        if quote_reply_mode not in ("关闭", "仅首条", "全部消息"):
            quote_reply_mode = "仅首条"

        return cls(
            base_url=normalize_base_url(_as_str(api.get("base_url"), DEFAULT_BASE_URL)),
            api_key=_as_str(api.get("api_key"), ""),
            api_timeout=_as_int(api.get("timeout"), 30, 3, 600),
            proxy=_as_str(api.get("proxy"), ""),
            health_check=_as_bool(api.get("health_check"), True),
            parser_engine=parser_engine,
            platform_cookies=_parse_cookies(api.get("platform_cookies")),
            pan_enabled=_as_bool(api.get("pan_enabled"), True),
            nitter_instances=[
                item.rstrip("/")
                for item in _as_list(api.get("nitter_instances"))
                if item.startswith(("http://", "https://"))
            ],
            whitelist=_as_list(rules.get("whitelist")),
            blacklist=_as_list(rules.get("blacklist")),
            group_filter_mode=group_mode,
            group_list=_as_list(rules.get("group_list")),
            require_at_in_group=_as_bool(rules.get("require_at_in_group"), False),
            enable_reply_parse=_as_bool(rules.get("enable_reply_parse"), True),
            enable_json_card=_as_bool(rules.get("enable_json_card"), True),
            enable_card_title_search=_as_bool(
                rules.get("enable_card_title_search"), True
            ),
            debounce_interval=_as_int(rules.get("debounce_interval"), 10, 0, 3600),
            max_links_per_message=_as_int(rules.get("max_links_per_message"), 3, 1, 20),
            domain_filter_mode=domain_mode,
            extra_domains=_as_list(rules.get("extra_domains")),
            disabled_platforms=_as_list(rules.get("disabled_platforms")),
            remove_watermark=_as_bool(rules.get("remove_watermark"), True),
            muted_skip=_as_bool(rules.get("muted_skip"), True),
            enable_arbiter=_as_bool(rules.get("enable_arbiter"), False),
            reaction_emoji_enabled=_as_bool(rules.get("reaction_emoji_enabled"), False),
            reaction_emoji_list=_as_list(rules.get("reaction_emoji_list")),
            reaction_emoji_strategy=reaction_strategy,
            result_cache_ttl=_as_int(rules.get("result_cache_ttl"), 0, 0, 86400),
            summary_enabled=_as_bool(send.get("summary_enabled"), True),
            summary_mode=summary_mode,
            summary_max_length=_as_int(send.get("summary_max_length"), 200, 20, 2000),
            card_theme=card_theme,
            card_style=card_style,
            card_platform_styles=card_platform_styles,
            card_font_zh=card_font_zh,
            card_font_en=card_font_en,
            card_show_cover=_as_bool(send.get("card_show_cover"), True),
            card_show_avatar=_as_bool(send.get("card_show_avatar"), True),
            custom_font_path=_as_str(send.get("custom_font_path"), ""),
            subtitle_preview_lines=_as_int(send.get("subtitle_preview_lines"), 3, 0, 20),
            comment_count=_as_int(send.get("comment_count"), 3, 0, 20),
            max_video_height=max_video_height,
            cover_mode=cover_mode,
            send_video=_as_bool(send.get("send_video"), True),
            send_image=_as_bool(send.get("send_image"), True),
            send_audio=_as_bool(send.get("send_audio"), True),
            audio_as_file=_as_bool(send.get("audio_as_file"), False),
            live_photo_mode=live_mode,
            max_videos=_as_int(send.get("max_videos"), 5, 1, 50),
            max_images=_as_int(send.get("max_images"), 18, 1, 200),
            album_forward_mode=album_forward_mode,
            quote_reply_mode=quote_reply_mode,
            image_stitch_mode=image_stitch_mode,
            image_stitch_layout=image_stitch_layout,
            image_stitch_width=_as_int(send.get("image_stitch_width"), 1080, 480, 2400),
            download_media=_as_bool(send.get("download_media"), True),
            download_fallback_url=_as_bool(send.get("download_fallback_url"), True),
            download_concurrency=_as_int(send.get("download_concurrency"), 8, 1, 16),
            image_as_file_threshold_mb=_as_int(
                send.get("image_as_file_threshold_mb"), 0, 0, 100
            ),
            video_max_size_mb=_as_int(send.get("video_max_size_mb"), 100, 1, 4096),
            image_max_size_mb=_as_int(send.get("image_max_size_mb"), 20, 1, 512),
            audio_max_size_mb=_as_int(send.get("audio_max_size_mb"), 50, 1, 2048),
            download_timeout=_as_int(send.get("download_timeout"), 60, 5, 1800),
            download_retries=_as_int(send.get("download_retries"), 2, 0, 5),
            merge_send=_as_bool(send.get("merge_send"), False),
            merge_as_sender=_as_bool(send.get("merge_as_sender"), False),
            show_download_fail_tip=_as_bool(send.get("show_download_fail_tip"), True),
            error_notify_mode=notify_mode,
            subscribe_enabled=_as_bool(subscribe.get("enabled"), True),
            subscribe_interval=_as_int(subscribe.get("interval"), 5, 1, 120),
            subscribe_request_delay=_as_int(subscribe.get("request_delay"), 1, 0, 10),
            subscribe_max_push=_as_int(subscribe.get("max_push_per_up"), 3, 1, 20),
            subscribe_push_live=_as_bool(subscribe.get("push_live"), True),
            subscribe_ignore_lottery=_as_bool(subscribe.get("ignore_lottery"), True),
            subscribe_lottery_keywords=(_as_list(subscribe.get("lottery_keywords")) or ["抽奖"]),
            _raw_config=config,
        )

    # region persistence ------------------------------------------------
    def _save(self) -> None:
        save = getattr(self._raw_config, "save_config", None)
        if callable(save):
            try:
                save()
            except Exception:
                pass

    def add_blacklist(self, umo: str) -> None:
        if umo not in self.blacklist:
            self.blacklist.append(umo)
            self._sync_rules()
            self._save()

    def remove_blacklist(self, umo: str) -> None:
        if umo in self.blacklist:
            self.blacklist.remove(umo)
            self._sync_rules()
            self._save()

    def _sync_rules(self) -> None:
        try:
            rules = self._raw_config.get("rules")
            if isinstance(rules, dict):
                rules["blacklist"] = list(self.blacklist)
        except Exception:
            pass

    # endregion