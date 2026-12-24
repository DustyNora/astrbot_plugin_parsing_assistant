"""Built-in Douban parser: movie/book subjects and group topics."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    MOBILE_UA,
    NativeHttpClient,
    NativeParseError,
    extract_first_tag,
    extract_html_content,
    host_matches,
    make_media,
    meta_content,
    strip_tags,
)

PLATFORM = "豆瓣"
_IMAGE_DOMAINS = ("doubanio.com", "douban.com")
_SUBJECT_RE = re.compile(
    r"(?:(?P<kind>movie|book)\.douban\.com/subject/"
    r"|m\.douban\.com/(?P<mkind>movie|book)/subject/"
    r"|(?:www\.)?douban\.com/subject/)"
    r"(?P<id>\d{1,19})",
    re.I,
)
_TOPIC_RE = re.compile(r"douban\.com/group/topic/(?P<id>\d{1,19})", re.I)
_MOBILE_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def matches(url: str) -> bool:
    if not host_matches(url, ("douban.com",)):
        return False
    return bool(_SUBJECT_RE.search(url or "") or _TOPIC_RE.search(url or ""))


def _http_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


async def _parse_subject(client: NativeHttpClient, url: str) -> Any:
    kind = ""
    subject_id = ""
    match = _SUBJECT_RE.search(url or "")
    if match:
        kind = (match.group("kind") or match.group("mkind") or "movie").lower()
        subject_id = match.group("id")
    if not kind or not subject_id:
        raise NativeParseError("不是豆瓣条目链接")
    canonical = f"https://{kind}.douban.com/subject/{subject_id}/"
    mobile_url = f"https://m.douban.com/{kind}/subject/{subject_id}/"
    try:
        response = await client.get(mobile_url, headers=_MOBILE_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求豆瓣条目失败：{type(exc).__name__}") from exc
    if "sec.douban.com" in str(response.url) or "/accounts/login" in str(response.url):
        raise NativeParseError("豆瓣要求在官方页面完成访问验证，请稍后重试")
    if response.status_code in (404, 410):
        raise NativeParseError("豆瓣条目不存在或已下架")
    if response.status_code >= 400:
        raise NativeParseError(f"获取豆瓣条目失败（HTTP {response.status_code}）")
    page = response.text
    title = meta_content(page, "og:title") or strip_tags(
        extract_first_tag(page, "h1")
    )
    if not title:
        raise NativeParseError("豆瓣条目信息不可访问")
    title = re.sub(r"\s*\(豆瓣\)\s*$", "", title).strip()
    description = meta_content(page, "og:description")
    rating_match = re.search(
        r'(?:class=["\'][^"\']*rating_num[^"\']*["\'][^>]*>|itemprop=["\']ratingValue["\'][^>]*content=["\'])([0-9]+(?:\.[0-9]+)?)',
        page,
        re.I,
    )
    lines = [description.strip()] if description.strip() else []
    if rating_match and rating_match.group(1) not in {"0", "0.0"}:
        lines.append(f"豆瓣评分 {rating_match.group(1)}")
    desc = "\n\n".join(line for line in lines if line).strip() or title
    cover = _http_url(
        meta_content(page, "og:image")
        or ""
    )
    if not cover:
        poster = re.search(r'<img[^>]*src=["\']([^"\']+)["\'][^>]*>', page, re.I)
        if poster:
            cover = _http_url(poster.group(1))
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=subject_id,
        images=[ImageItem(url=cover)] if cover and host_matches(cover, _IMAGE_DOMAINS) else [],
        cover_url=cover if cover and host_matches(cover, _IMAGE_DOMAINS) else None,
        raw={"url": canonical, "kind": kind, "rating": rating_match.group(1) if rating_match else ""},
    )


async def _parse_topic(client: NativeHttpClient, url: str) -> Any:
    match = _TOPIC_RE.search(url or "")
    if not match:
        raise NativeParseError("不是豆瓣小组帖子链接")
    topic_id = match.group("id")
    canonical = f"https://www.douban.com/group/topic/{topic_id}/"
    api_url = f"https://m.douban.com/rexxar/api/v2/group/topic/{topic_id}"
    headers = {
        **_MOBILE_HEADERS,
        "Accept": "application/json, text/plain, */*",
        "Referer": canonical,
    }
    try:
        response = await client.get(api_url, headers=headers, allow_redirects=False)
    except Exception as exc:
        raise NativeParseError(f"请求豆瓣小组帖子失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise NativeParseError("豆瓣小组帖子暂不可访问或需要登录")
    try:
        topic = response.json()
    except Exception as exc:
        raise NativeParseError("豆瓣小组帖子数据无效") from exc
    if not isinstance(topic, dict) or str(topic.get("id") or "") != topic_id:
        raise NativeParseError("豆瓣未返回对应的小组帖子")
    title = str(topic.get("title") or "").strip()
    if not title:
        raise NativeParseError("豆瓣小组帖子标题为空")
    content = str(topic.get("content") or "")
    text, images = extract_html_content(content, canonical, _IMAGE_DOMAINS)
    photos = topic.get("photos")
    if isinstance(photos, list):
        for photo in photos:
            image = photo.get("image") if isinstance(photo, dict) else None
            large = image.get("large") if isinstance(image, dict) else None
            url_found = _http_url(large.get("url") if isinstance(large, dict) else "")
            if url_found and url_found not in images and host_matches(url_found, _IMAGE_DOMAINS):
                images.append(url_found)
    if not text and not images:
        raise NativeParseError("豆瓣小组帖子没有可展示的内容")
    author = topic.get("author") if isinstance(topic.get("author"), dict) else {}
    author_name = str(author.get("name") or "").strip()
    avatar = _http_url(author.get("avatar"))
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=text or title,
        video_id=topic_id,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=images[0] if images else None,
        author=(
            AuthorInfo(nickname=author_name, avatar=avatar if host_matches(avatar, _IMAGE_DOMAINS) else "")
            if author_name
            else None
        ),
        raw={"url": canonical, "comments": topic.get("comments_count")},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    target = url or ""
    if _TOPIC_RE.search(target):
        return await _parse_topic(client, target)
    return await _parse_subject(client, target)