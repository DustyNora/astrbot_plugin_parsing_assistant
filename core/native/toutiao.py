"""Built-in Toutiao parser (public article / video pages)."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from ..models import AuthorInfo, ImageItem
from .base import (
    ANDROID_HEADER,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    extract_html_content,
    host_matches,
    make_media,
    pick_url,
    to_int,
)

PLATFORM = "今日头条"
IMAGE_DOMAINS = ("toutiaoimg.com", "toutiaostatic.com", "byteimg.com", "pstatp.com")
VIDEO_DOMAINS = ("toutiaovod.com", "bytecdn.cn", "pstatp.com", "bytedanceapi.com")
_MOBILE_HEADERS = {
    **ANDROID_HEADER,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_CONTENT_PATH = re.compile(r"^/(?P<kind>article|video|w)/(?P<id>[1-9]\d{0,19})/?$")
_SCRIPT_RE = re.compile(r"<script[^>]*>(.*?)</script>", re.S | re.I)
_SHORT_RE = re.compile(r"toutiao\.com/is/(?P<short>[\w\-]{1,64})")
_LINK_RE = re.compile(
    r"(?:https?://)?(?:(?:www\.|m\.)?toutiao\.com/(?P<kind>article|video|w)/(?P<id>\d+)|m\.toutiao\.com/is/(?P<short>[\w\-]+))"
)


def matches(url: str) -> bool:
    return host_matches(url, ("toutiao.com",))


def _extract_article_state(html: str) -> dict[str, Any]:
    for match in _SCRIPT_RE.finditer(html or ""):
        content = (match.group(1) or "").strip()
        if not content.lower().startswith(("%7b", "{")):
            continue
        decoded = unquote(content) if content.startswith("%7b") or content.startswith("%7B") else content
        if '"articleInfo"' not in decoded:
            continue
        try:
            state = json.loads(decoded)
        except Exception:
            continue
        if isinstance(state, dict):
            return state
    return {}


async def _resolve_video(
    client: NativeHttpClient, token: str
) -> tuple[list[str], str]:
    try:
        decoded = json.loads(
            base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        )
        query = str(decoded["GetPlayInfoToken"]).replace(r"\u0026", "&")
        if parse_qs(query).get("Action") != ["GetPlayInfo"]:
            raise ValueError("unexpected action")
    except Exception as exc:
        raise NativeParseError("头条视频播放信息无效") from exc
    try:
        response = await client.get(f"https://vod.bytedanceapi.com/?{query}")
        payload = response.json()
    except Exception as exc:
        raise NativeParseError(f"获取头条视频地址失败：{exc}") from exc
    variants = (
        ((payload.get("Result") or {}).get("Data") or {}).get("PlayInfoList") or []
    )
    ranked = sorted(
        [v for v in variants if isinstance(v, dict)],
        key=lambda item: to_int(item.get("Bitrate")),
        reverse=True,
    )
    urls: list[str] = []
    for item in ranked:
        if str(item.get("Format", "mp4")).lower() != "mp4":
            continue
        url = item.get("MainPlayUrl")
        if isinstance(url, str) and url.startswith("https://") and url not in urls:
            urls.append(url)
    if not urls:
        raise NativeParseError("头条视频未返回可用的 MP4 地址")
    return urls, ""


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    match = _LINK_RE.search(url)
    if not match:
        raise NativeUnsupportedError("未识别的今日头条链接")
    kind = match.group("kind") or ""
    content_id = match.group("id") or ""
    short = match.group("short") or ""

    page_url = f"https://m.toutiao.com/{kind}/{content_id}/" if content_id else f"https://m.toutiao.com/is/{short}/"
    try:
        response = await client.get(page_url, headers=_MOBILE_HEADERS)
        response.raise_for_status()
        html = response.text
        final_url = str(response.url)
    except Exception as exc:
        raise NativeParseError(f"获取头条页面失败：{exc}") from exc

    route = _CONTENT_PATH.match(urlparse(final_url).path or "")
    if not route and short:
        canonical = re.search(
            r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
            html,
            re.I,
        ) or re.search(
            r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']',
            html,
            re.I,
        )
        href = canonical.group(1) if canonical else ""
        if href and host_matches(href, ("toutiao.com",)):
            route = _CONTENT_PATH.match(urlparse(href).path or "")
            if route:
                kind = route.group("kind")
                content_id = route.group("id")
                page_url = f"https://m.toutiao.com/{kind}/{content_id}/"
                response = await client.get(page_url, headers=_MOBILE_HEADERS)
                html = response.text
                final_url = str(response.url)
                route = _CONTENT_PATH.match(urlparse(final_url).path or "")
    if route is None:
        raise NativeParseError("头条链接未指向可解析的公开内容")
    if not kind:
        kind = route.group("kind")
        content_id = route.group("id")
    if route.group("id") != content_id:
        raise NativeParseError("头条链接内容标识不一致")

    state = _extract_article_state(html)
    article = state.get("articleInfo")
    if not isinstance(article, dict) or not article:
        raise NativeParseError("头条页面未提供公开正文（可能需要验证或内容已下架）")
    base = ((article.get("thread") or {}).get("threadBase")) if isinstance(article.get("thread"), dict) else {}
    base = base if isinstance(base, dict) else {}
    ids = {
        str(container.get(key))
        for container in (article, base)
        for key in ("gid", "articleId", "groupId", "itemId")
        if container.get(key)
    }
    if ids and content_id not in ids:
        raise NativeParseError("头条页面内容与链接不匹配")

    body = (
        article.get("content")
        or base.get("richContent")
        or base.get("content")
        or ""
    )
    body_text, image_urls = extract_html_content(str(body), page_url, IMAGE_DOMAINS)
    if not image_urls:
        for key in ("largeImageList", "originImageList", "ugcCutImageList", "thumbImageList"):
            images = base.get(key)
            if isinstance(images, list) and images:
                for image in images:
                    if not isinstance(image, dict):
                        continue
                    candidate = (
                        pick_url(image.get("url"), IMAGE_DOMAINS)
                        or pick_url(image.get("webUrl"), IMAGE_DOMAINS)
                        or pick_url(image.get("urlList") or image.get("url_list"), IMAGE_DOMAINS)
                    )
                    if candidate and candidate not in image_urls:
                        image_urls.append(candidate)
                break

    videos: list[str] = []
    token = article.get("playAuthTokenV2")
    if kind == "video" or (kind == "w" and token):
        if not token:
            raise NativeParseError("头条视频未提供公开播放信息")
        videos, _ = await _resolve_video(client, str(token))

    images = [ImageItem(url=u) for u in image_urls]
    if not images and not videos:
        raise NativeParseError("头条内容未返回可用的正文或媒体")

    title = str(
        article.get("title")
        or base.get("title")
        or (state.get("seoTDK") or {}).get("title")
        or ""
    ).strip()
    author_name = (
        ((article.get("mediaUser") or {}).get("screenName") if isinstance(article.get("mediaUser"), dict) else "")
        or article.get("detailSource")
        or ((((base.get("user") or {}).get("info") or {}).get("name")) if isinstance(base.get("user"), dict) else "")
    )
    cover = pick_url(article.get("posterUrl"), IMAGE_DOMAINS) or (images[0].url if images else None)
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text[:1000] or title,
        video_id=content_id,
        videos=videos[:3],
        images=images,
        cover_url=cover,
        author=AuthorInfo(nickname=str(author_name or "").strip()) if author_name else None,
        raw={"kind": kind, "id": content_id},
    )