"""Built-in V2EX topic parser using the public topics API."""

from __future__ import annotations

from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    extract_html_content,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "V2EX"
API_URL = "https://www.v2ex.com/api/topics/show.json"
_IMAGE_DOMAINS = ("v2ex.co", "v2ex.com", "imgur.com")
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json",
    "Referer": "https://www.v2ex.com/",
}


def matches(url: str) -> bool:
    if not host_matches(url, ("v2ex.com",)):
        return False
    return "/t/" in (url or "")


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    parts = (url or "").rstrip("/").split("/t/", 1)
    topic_id = parts[1].split("?")[0].split("#")[0].split("/")[0].strip() if len(parts) > 1 else ""
    if not topic_id.isdigit():
        raise NativeParseError("未能从 V2EX 链接中识别主题 ID")
    canonical = f"https://www.v2ex.com/t/{topic_id}"
    try:
        response = await client.get(
            API_URL, headers=_HEADERS, params={"id": topic_id}
        )
    except Exception as exc:
        raise NativeParseError(f"请求 V2EX 接口失败：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise NativeParseError("V2EX 主题不存在")
    if response.status_code >= 400:
        raise NativeParseError(f"V2EX 接口返回 HTTP {response.status_code}")
    try:
        payload = response.json()
    except Exception as exc:
        raise NativeParseError("V2EX 接口返回了无法解析的内容") from exc
    if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
        raise NativeParseError("V2EX 主题不存在或无法公开访问")
    topic = payload[0]
    if str(topic.get("id") or "") != topic_id:
        raise NativeParseError("V2EX 未返回对应主题")
    title = str(topic.get("title") or "").strip() or "V2EX 主题"
    body_html = str(
        topic.get("content_rendered")
        or topic.get("content")
        or meta_content("", "og:description")
    )
    desc, images = extract_html_content(body_html, canonical, _IMAGE_DOMAINS)
    if not desc:
        desc = str(topic.get("content") or "").strip()
    if not desc and not images:
        raise NativeParseError("V2EX 主题没有可展示的内容")
    member = topic.get("member") if isinstance(topic.get("member"), dict) else {}
    author_name = str(member.get("username") or "").strip()
    avatar = str(member.get("avatar_large") or member.get("avatar_normal") or "").strip()
    if avatar.startswith("//"):
        avatar = "https:" + avatar
    author = (
        AuthorInfo(nickname=author_name, avatar=avatar if avatar.startswith("http") else "")
        if author_name
        else None
    )
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc or title,
        video_id=topic_id,
        images=[ImageItem(url=u) for u in images],
        cover_url=images[0] if images else None,
        author=author,
        raw={"url": canonical, "node": str((topic.get("node") or {}).get("title") or "")},
    )