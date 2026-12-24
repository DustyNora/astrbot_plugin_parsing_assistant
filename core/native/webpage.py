"""Generic share-page parser for platforms without a dedicated parser.

Fetches the public page (optionally with a per-platform Cookie configured in
plugin settings) and extracts OpenGraph / Twitter card / JSON-LD metadata,
``<video>`` / ``<audio>`` tags and embedded player URLs.
"""

from __future__ import annotations

import json
import re
from html import unescape
from typing import Any
from urllib.parse import urljoin

from ..links import (
    GENERIC_PAGE_PLATFORMS,
    YTDLP_FALLBACK_PLATFORMS,
    match_platform_label,
)
from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    make_media,
    meta_content,
    normalize_url,
)

PLATFORM = "网页通用"

# Platforms that previously relied on the external parsing service and are now
# handled natively through their public share pages (cookies optional).
GENERIC_PLATFORMS: frozenset[str] = GENERIC_PAGE_PLATFORMS
FALLBACK_PLATFORMS: frozenset[str] = YTDLP_FALLBACK_PLATFORMS
_LOCAL_PAGE_PLATFORMS = GENERIC_PLATFORMS | FALLBACK_PLATFORMS

_GENERIC_TITLES = {
    "抖音", "小红书", "快手", "哔哩哔哩", "微博", "视频号", "微信", "微信公众平台",
    "豆包", "即梦", "即梦AI", "剪映", "快影", "西瓜视频", "好看视频", "梨视频",
    "美拍", "最右", "皮皮虾", "皮皮搞笑", "配音秀", "得物", "网易LOFTER", "LOFTER",
    "闲鱼", "拼多多", "Soul", "汽水音乐", "QQ音乐", "酷狗音乐", "虎牙", "新片场",
    "全民K歌", "腾讯频道", "番茄小说", "央视频", "央视网", "CCTV",
    "YouTube", "Instagram", "Facebook",
}
_DESC_GENERIC = {
    "记录美好生活", "标记我的生活", "拥抱每一种生活", "看见每一种生活", "发现更好看的世界",
}

_VIDEO_TAG_RE = re.compile(r"<video\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_SOURCE_TAG_RE = re.compile(r"<(?:video|source)\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_AUDIO_TAG_RE = re.compile(r"<audio\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
_LD_JSON_RE = re.compile(
    r"<script\b[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.I | re.S,
)
_CANONICAL_RE = re.compile(r"<link\b[^>]*rel\s*=\s*[\"']canonical[\"'][^>]*>", re.I)
_HREF_RE = re.compile(r"\bhref\s*=\s*[\"']([^\"']+)[\"']", re.I)
_TITLE_SUFFIX_RE = re.compile(r"\s*[-_|–—]\s*(?:抖音|小红书|快手|微博|哔哩哔哩|bilibili|视频号|YouTube|Instagram|Facebook|好看视频|西瓜视频|美拍|最右|皮皮虾|梨视频|虎牙|得物|LOFTER|网易LOFTER|央视频|央视网)\s*$", re.I)


def matches(url: str) -> bool:
    try:
        label = match_platform_label(url) or ""
    except Exception:
        return False
    return label in GENERIC_PLATFORMS


def matches_fallback(url: str) -> bool:
    """True for yt-dlp sites that can fall back to their local share page."""
    try:
        label = match_platform_label(url) or ""
    except Exception:
        return False
    return label in FALLBACK_PLATFORMS


def _walk_jsonld(node: Any, found: list[dict[str, Any]]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, found)
    elif isinstance(node, dict):
        found.append(node)
        graph = node.get("@graph")
        if graph is not None:
            _walk_jsonld(graph, found)
        for key in ("video", "primaryImageOfPage", "mainEntity", "associatedMedia"):
            if key in node:
                _walk_jsonld(node[key], found)


def _jsonld_objects(html: str) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    for raw in _LD_JSON_RE.findall(html or ""):
        text = raw.strip()
        if not text:
            continue
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            continue
        _walk_jsonld(data, objects)
    return objects


def _first_url(value: Any) -> str:
    if isinstance(value, str):
        return normalize_url(value)
    if isinstance(value, dict):
        for key in ("url", "contentUrl", "@id"):
            url = _first_url(value.get(key))
            if url:
                return url
    if isinstance(value, list):
        for item in value:
            url = _first_url(item)
            if url:
                return url
    return ""


def _canonical_url(html: str, base_url: str) -> str:
    match = _CANONICAL_RE.search(html or "")
    if not match:
        return base_url
    href = _HREF_RE.search(match.group(0))
    if not href:
        return base_url
    return urljoin(base_url, unescape(href.group(1).strip()))


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    label = match_platform_label(url) or "网页"
    try:
        response = await client.get(
            url,
            headers={
                "User-Agent": DEFAULT_UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            },
        )
    except Exception as exc:
        raise NativeParseError(f"请求{label}分享页失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"获取{label}分享页失败（HTTP {response.status_code}）")
    page = response.text or ""
    final_url = str(response.url)

    ld_objects = _jsonld_objects(page)
    ld_nodes: list[dict[str, Any]] = []
    for obj in ld_objects:
        raw_type = obj.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(t) in {"VideoObject", "Article", "NewsArticle", "SocialMediaPosting", "ImageObject"} for t in types):
            ld_nodes.append(obj)

    title = (
        meta_content(page, "og:title")
        or meta_content(page, "twitter:title")
        or next((str(node.get("headline") or node.get("name") or "").strip() for node in ld_nodes if node.get("headline") or node.get("name")), "")
    )
    if not title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = unescape(match.group(1)).strip() if match else ""
    title = _TITLE_SUFFIX_RE.sub("", " ".join(title.split())).strip()

    desc = meta_content(page, "og:description") or meta_content(page, "description") or meta_content(page, "twitter:description")
    if not desc:
        desc = next((str(node.get("description") or "").strip() for node in ld_nodes if node.get("description")), "")
    desc = unescape(str(desc or "")).strip()
    if desc in _DESC_GENERIC or desc == title:
        desc = ""

    videos: list[str] = []
    for key in ("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"):
        candidate = normalize_url(meta_content(page, key))
        if candidate and candidate not in videos:
            videos.append(candidate)
    for match in _SOURCE_TAG_RE.finditer(page):
        candidate = normalize_url(urljoin(final_url, unescape(match.group(1)).strip()))
        if candidate and candidate not in videos:
            videos.append(candidate)
    for node in ld_nodes:
        content_url = _first_url(node.get("contentUrl"))
        if content_url and content_url not in videos:
            videos.append(content_url)

    images: list[str] = []
    cover_candidates = [
        normalize_url(meta_content(page, "og:image")),
        normalize_url(meta_content(page, "og:image:secure_url")),
        normalize_url(meta_content(page, "twitter:image")),
        normalize_url(meta_content(page, "twitter:image:src")),
    ]
    for node in ld_nodes:
        cover_candidates.append(_first_url(node.get("thumbnailUrl")))
        cover_candidates.append(_first_url(node.get("image")))
    for candidate in cover_candidates:
        if candidate and candidate not in images:
            images.append(candidate)

    audio_url = ""
    match = _AUDIO_TAG_RE.search(page)
    if match:
        audio_url = normalize_url(urljoin(final_url, unescape(match.group(1)).strip()))

    generic_title = title in _GENERIC_TITLES or not title
    if generic_title and not images and not videos and not desc:
        raise NativeParseError(
            f"{label}分享页未返回可解析的公开内容（可能需要配置 Cookie、页面依赖脚本渲染或链接失效）"
        )
    if not title:
        if images or videos or desc:
            title = ""
        else:
            raise NativeParseError(f"{label}分享页缺少可解析内容")

    author_name = ""
    for node in ld_nodes:
        author = node.get("author")
        if isinstance(author, dict):
            author_name = str(author.get("name") or "").strip()
        elif isinstance(author, str):
            author_name = author.strip()
        if author_name:
            break
    if not author_name:
        author_name = meta_content(page, "og:article:author") or meta_content(page, "author")

    canonical = _canonical_url(page, final_url)
    platform = label if label in _LOCAL_PAGE_PLATFORMS else PLATFORM
    media_images = [ImageItem(url=item) for item in images[:9]]
    return make_media(
        platform=platform,
        title=title,
        desc=desc[:1500],
        video_id="",
        videos=videos[:3],
        images=media_images,
        cover_url=images[0] if images else None,
        audio_url=audio_url or None,
        author=AuthorInfo(nickname=author_name) if author_name else None,
        raw={
            "url": canonical,
            "source": "webpage",
            "has_video": bool(videos),
            "has_audio": bool(audio_url),
        },
    )