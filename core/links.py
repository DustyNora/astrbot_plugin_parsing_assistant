"""Link extraction and platform-domain helpers."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

URL_RE = re.compile(r"https?://[^\s<>\"'，。！？、；：）】》」』]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)]}）】》」』\"'"

# Platforms parsed locally through the generic share-page parser (OpenGraph /
# Twitter Card / JSON-LD / video-audio tags, optional per-platform Cookie).
GENERIC_PAGE_PLATFORMS: frozenset[str] = frozenset(
    {
        "视频号",
        "豆包",
        "即梦AI",
        "小云雀AI",
        "可灵AI",
        "海螺AI",
        "夸克AI",
        "通义千问",
        "腾讯元宝",
        "闲鱼",
        "拼多多",
        "Soul",
        "汽水音乐",
        "配音秀",
        "腾讯频道",
        "剪映",
        "快影",
        "皮皮搞笑",
        "西瓜视频",
        "绿洲",
        "皮皮虾",
        "全民K歌",
        "新片场",
        "好看视频",
        "梨视频",
        "虎牙",
        "美拍",
        "最右",
        "得物",
        "网易LOFTER",
        "央视",
        "央视频",
    }
)

# Sites with dedicated yt-dlp extractors (optional local dependency).  When
# yt-dlp is unavailable these still fall back to the local share-page parser.
YTDLP_FALLBACK_PLATFORMS: frozenset[str] = frozenset(
    {"YouTube", "Instagram", "Facebook"}
)

# Built-in domain hints for the platforms supported by the plugin.
# They are used only for pre-filtering chat messages; the local parsers do the
# authoritative platform detection. Extra domains can be configured.
PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "抖音": ("douyin.com", "iesdouyin.com"),
    "小红书": ("xiaohongshu.com", "xhslink.com", "xhslink.cn", "rednote.com"),
    "视频号": ("channels.weixin.qq.com", "finder.video.qq.com"),
    "微信公众号": ("mp.weixin.qq.com",),
    "快手": ("kuaishou.com", "chenzhongtech.com", "gifshow.com"),
    "哔哩哔哩": ("bilibili.com", "b23.tv", "bili2233.cn"),
    "豆包": ("doubao.com",),
    "即梦AI": ("jimeng.jianying.com", "jimengai.com", "dreamina.capcut.com"),
    "小云雀AI": ("xiaoyunque.com",),
    "可灵AI": ("klingai.com", "klingai.kuaishou.com", "kling.kuaishou.com"),
    "海螺AI": ("hailuoai.com", "hailuoai.video"),
    "夸克AI": ("quark.cn",),
    "通义千问": ("tongyi.com", "tongyi.aliyun.com", "chat.qwen.ai"),
    "腾讯元宝": ("yuanbao.tencent.com",),
    "闲鱼": ("goofish.com", "2.taobao.com", "m.tb.cn", "tb.cn"),
    "拼多多": ("yangkeduo.com", "pinduoduo.com"),
    "Soul": ("soulapp.cn", "soulapp.com"),
    "汽水音乐": ("qishui.douyin.com", "music.douyin.com"),
    "QQ音乐": ("y.qq.com", "c.y.qq.com", "i.y.qq.com"),
    "网易云音乐": ("music.163.com", "163cn.tv"),
    "酷狗音乐": ("kugou.com",),
    "配音秀": ("peiyinxiu.com",),
    "腾讯频道": ("qun.qq.com",),
    "剪映": ("capcut.com", "jianying.com", "lv.ulikecam.com"),
    "快影": ("kwaiying.com",),
    "皮皮搞笑": ("pipigaoxiao.com",),
    "微视": ("weishi.com", "weishi.qq.com"),
    "AcFun": ("acfun.cn",),
    "稀土掘金": ("juejin.cn", "juejin.im"),
    "喜马拉雅": ("ximalaya.com",),
    "Gitee": ("gitee.com",),
    "GitLab": ("gitlab.com",),
    "酷安": ("coolapk.com", "coolapk1s.com"),
    "Steam": ("store.steampowered.com", "steampowered.com"),
    "知乎": ("zhihu.com",),
    "贴吧": ("tieba.baidu.com", "tiebac.baidu.com"),
    "豆瓣": ("douban.com",),
    "V2EX": ("v2ex.com",),
    "GitHub": ("github.com",),
    "CSDN": ("blog.csdn.net", "csdn.net"),
    "博客园": ("cnblogs.com",),
    "虎扑": ("hupu.com",),
    "NGA": ("bbs.nga.cn", "ngabbs.com", "nga.178.com"),
    "TapTap": ("taptap.cn", "taptap.com"),
    "米游社": ("miyoushe.com",),
    "西瓜视频": ("ixigua.com",),
    "今日头条": ("toutiao.com",),
    "绿洲": ("weibo.com",),
    "皮皮虾": ("pipix.com",),
    "全民K歌": ("kg.qq.com",),
    "新片场": ("xinpianchang.com",),
    "好看视频": ("haokan.baidu.com", "haokan.com"),
    "梨视频": ("pearvideo.com",),
    "微博": ("weibo.com", "weibo.cn", "t.cn"),
    "虎牙": ("huya.com",),
    "美拍": ("meipai.com",),
    "最右": ("izuiyou.com", "zuiyou.com"),
    "番茄小说": ("fanqienovel.com",),
    "雪球": ("xueqiu.com",),
    "Telegram": ("t.me", "telegram.me"),
    "蓝奏云": (
        "lanzou.com",
        "lanzous.com",
        "lanzoux.com",
        "lanzoui.com",
        "lanzouf.com",
        "lanzouu.com",
        "lanzoub.com",
        "lanzoul.com",
        "lanzout.com",
    ),
    "得物": ("dewu.com", "dw4.co"),
    "网易LOFTER": ("lofter.com",),
    "央视": ("cctv.com", "cntv.cn"),
    "央视频": ("yangshipin.cn",),
    "TikTok": ("tiktok.com",),
    "YouTube": ("youtube.com", "youtu.be"),
    "Instagram": ("instagram.com",),
    "X": ("x.com", "twitter.com"),
    "Facebook": ("facebook.com", "fb.watch"),
}


def _build_domain_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for label, domains in PLATFORM_DOMAINS.items():
        for domain in domains:
            index.setdefault(domain.lower(), label)
    return index


DOMAIN_INDEX = _build_domain_index()


def extract_urls(text: str | None) -> list[str]:
    """Extract HTTP(S) URLs from free text, trimming trailing punctuation."""
    if not text:
        return []
    urls: list[str] = []
    for match in URL_RE.findall(str(text)):
        url = match.rstrip(_TRAILING_PUNCT)
        if url and url not in urls:
            urls.append(url)
    return urls


_BARE_HOST_RE = re.compile(
    r"^(?:www\.)?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+(?::\d{1,5})?(?:[/?#]\S*)?$",
    re.IGNORECASE,
)


def resolve_input_url(text: str | None) -> str:
    """Resolve the first usable link from pasted share text.

    Handles plain URLs, URLs embedded in Chinese share copy, ``//host/...``
    protocol-relative links, and bare domains such as ``b23.tv/abc``.
    Returns an empty string when no plausible URL is present.
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    urls = extract_urls(raw)
    if urls:
        return urls[0]
    if raw.startswith("//") and len(raw) > 2:
        candidate = "https:" + raw
        found = extract_urls(candidate)
        if found:
            return found[0]
        return candidate
    if not any(ch.isspace() for ch in raw) and _BARE_HOST_RE.match(raw):
        candidate = "https://" + raw
        found = extract_urls(candidate)
        return found[0] if found else candidate
    return ""


_MEDIA_ASSET_SUFFIXES = (
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
    ".heic",
    ".avif",
    ".svg",
    ".ico",
    ".mp4",
    ".mov",
    ".m3u8",
    ".mp3",
    ".m4a",
    ".aac",
    ".flv",
)
_MEDIA_ASSET_HOSTS = (
    "xhscdn.com",
    "xhscdn.net",
    "byteimg.com",
    "douyinpic.com",
    "douyinvod.com",
    "hdslb.com",
    "biliimg.com",
    "qpic.cn",
    "qlogo.cn",
    "weibocdn.com",
    "sinaimg.cn",
    "twimg.com",
    "cdninstagram.com",
    "fbcdn.net",
    "ytimg.com",
    "googlevideo.com",
    "kuaishou.com",
    "kwimgs.com",
    "pstatp.com",
    "snssdk.com",
    "zhipin.com",
)


def looks_like_media_asset(url: str | None) -> bool:
    """Return True for direct image/video CDN URLs that are not share pages."""
    if not url:
        return False
    try:
        parsed = urlparse(str(url).strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if any(host == suffix or host.endswith("." + suffix) for suffix in _MEDIA_ASSET_HOSTS):
        return True
    path = parsed.path.lower()
    return any(path.endswith(suffix) for suffix in _MEDIA_ASSET_SUFFIXES)


def _unescape_card_string(text: str) -> str:
    """Decode common JSON/HTML escapes seen in QQ / WeChat share-card payloads."""
    value = str(text or "")
    if "\\/" in value or "\\u" in value:
        value = value.replace("\\/", "/")
        value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value)
    if "&amp;" in value:
        value = value.replace("&amp;", "&")
    return value


def extract_urls_from_json(payload: Any, _depth: int = 0) -> list[str]:
    """Recursively collect share-page URLs from a JSON share-card payload.

    Direct image/video CDN URLs (for example the card's preview picture) are
    ignored so that a card never resolves to "cover only".
    """
    if _depth > 6 or payload is None:
        return []
    if isinstance(payload, str):
        text = _unescape_card_string(payload).strip()
        if not text:
            return []
        if text.startswith(("{", "[")):
            try:
                import json

                return extract_urls_from_json(json.loads(text), _depth + 1)
            except (ValueError, TypeError):
                return [
                    url for url in extract_urls(text) if not looks_like_media_asset(url)
                ]
        return [url for url in extract_urls(text) if not looks_like_media_asset(url)]
    if isinstance(payload, dict):
        urls: list[str] = []
        # QQ / WeChat share cards often keep the real link in a nested field.
        for key in ("qqdocurl", "url", "jump_url", "jumpUrl", "target_url", "link"):
            value = payload.get(key)
            if isinstance(value, str):
                urls.extend(extract_urls(_unescape_card_string(value)))
        for value in payload.values():
            if isinstance(value, (dict, list, str)):
                urls.extend(extract_urls_from_json(value, _depth + 1))
        return [url for url in _dedupe(urls) if not looks_like_media_asset(url)]
    if isinstance(payload, list):
        urls = []
        for item in payload:
            urls.extend(extract_urls_from_json(item, _depth + 1))
        return [url for url in _dedupe(urls) if not looks_like_media_asset(url)]
    return []


def extract_card_hints(payload: Any, _depth: int = 0) -> dict[str, str]:
    """Collect title/source/description hints from a JSON share-card payload."""
    hints: dict[str, list[str]] = {"title": [], "source": []}
    title_keys = {"title", "desc", "description", "summary"}
    source_keys = {"tag", "source", "prompt", "app", "app_name", "biz", "name"}

    def add(bucket: str, value: Any) -> None:
        if not isinstance(value, str):
            return
        text = _unescape_card_string(value).strip()
        if text and len(text) <= 300 and text not in hints[bucket]:
            hints[bucket].append(text)

    def walk(node: Any, depth: int) -> None:
        if depth > 6 or node is None:
            return
        if isinstance(node, str):
            stripped = _unescape_card_string(node).strip()
            if stripped.startswith(("{", "[")):
                try:
                    import json

                    walk(json.loads(stripped), depth + 1)
                except (ValueError, TypeError):
                    return
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        # QQ ark / structured field arrays: {"key": "title", "value": "..."}
        field_key = node.get("key") or node.get("name")
        field_value = node.get("value") or node.get("content")
        if isinstance(field_key, str) and isinstance(field_value, str):
            lowered = field_key.strip().lower()
            if lowered in title_keys or lowered in ("title", "desc"):
                add("title", field_value)
            if lowered in source_keys or lowered in ("source", "tag"):
                add("source", field_value)
        for key, value in node.items():
            lowered = str(key).lower()
            if isinstance(value, str):
                if lowered in title_keys:
                    add("title", value)
                elif lowered in source_keys:
                    add("source", value)
            elif isinstance(value, (dict, list)):
                walk(value, depth + 1)

    walk(payload, _depth)
    return {
        "title": hints["title"][0] if hints["title"] else "",
        "source": " ".join(hints["source"]),
        "titles": "\n".join(hints["title"]),
    }


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in items if item))


def _host_of(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().strip(".")


def match_platform_label(url: str | None, extra_domains: list[str] | None = None) -> str | None:
    """Return the platform label for a URL, or ``None`` when unknown."""
    if not url:
        return None
    host = _host_of(url)
    if not host:
        return None
    for domain, label in DOMAIN_INDEX.items():
        if host == domain or host.endswith("." + domain):
            return label
    # 蓝奏云域名持续新增（lanzou + 单个字母 + .com），正则兜底匹配。
    if re.search(r"(?:^|\.)lanzou[a-z]?\.com$", host):
        return "蓝奏云"
    for raw in extra_domains or []:
        domain = str(raw or "").strip().lower().lstrip(".")
        if not domain:
            continue
        if "://" in domain:
            domain = _host_of(domain)
        if domain and (host == domain or host.endswith("." + domain)):
            return domain
    return None


def is_known_domain(url: str, extra_domains: list[str] | None = None) -> bool:
    return match_platform_label(url, extra_domains) is not None


def guess_suffix(url: str, default: str) -> str:
    """Guess a file suffix from a URL path, falling back to ``default``."""
    try:
        path = urlparse(url).path
    except ValueError:
        return default
    suffix = ""
    if "." in path.rsplit("/", 1)[-1]:
        suffix = "." + path.rsplit(".", 1)[-1].lower()
    if suffix and len(suffix) <= 6 and suffix[1:].isalnum():
        return suffix
    return default