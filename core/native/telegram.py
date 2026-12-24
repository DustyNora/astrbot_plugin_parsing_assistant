"""Built-in Telegram public channel post parser (t.me/<channel>/<id>)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    clean_html_text,
    host_matches,
    make_media,
    meta_content,
    normalize_url,
)

PLATFORM = "Telegram"
_POST_RE = re.compile(r"^/([A-Za-z0-9_]{4,})/(\d+)/?$")
_VIDEO_RE = re.compile(r"""<video\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_PHOTO_RE = re.compile(
    r"""tgme_widget_message_photo_wrap[^>]*style\s*=\s*["'][^"']*background-image\s*:\s*url\(\s*['"]?([^'")]+)['"]?\s*\)""",
    re.I,
)
_TEXT_RE = re.compile(
    r"""<div\b[^>]*class\s*=\s*["'][^"']*tgme_widget_message_text[^"']*["'][^>]*>(.*?)</div>""",
    re.I | re.S,
)
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
}


def matches(url: str) -> bool:
    if not host_matches(url, ("t.me", "telegram.me")):
        return False
    try:
        path = urlsplit(url).path or ""
    except Exception:
        return False
    return bool(_POST_RE.match(path))


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    try:
        path = urlsplit(url).path or ""
    except Exception:
        path = ""
    match = _POST_RE.match(path)
    if not match:
        raise NativeParseError("链接不是 Telegram 公开频道帖子链接")
    channel, post_id = match.group(1), match.group(2)
    canonical = f"https://t.me/{channel}/{post_id}"
    embed_url = f"{canonical}?embed=1"
    pages: list[str] = []
    for target in (canonical, embed_url):
        try:
            response = await client.get(target, headers=_HEADERS)
        except Exception:
            continue
        if response.status_code < 400 and response.text:
            pages.append(response.text)
    if not pages:
        raise NativeParseError("无法访问 Telegram 帖子，可能需要配置代理")

    title = ""
    desc = ""
    image_candidates: list[str] = []
    videos: list[str] = []
    for page in pages:
        if not title:
            title = meta_content(page, "og:title") or meta_content(page, "twitter:title")
        if not desc:
            desc = clean_html_text(meta_content(page, "og:description") or meta_content(page, "description"))
        if not image_candidates:
            for key in ("og:image", "twitter:image"):
                candidate = normalize_url(meta_content(page, key))
                if candidate:
                    image_candidates.append(candidate)
        for key in ("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"):
            candidate = normalize_url(meta_content(page, key))
            if candidate and candidate not in videos:
                videos.append(candidate)
        for video_match in _VIDEO_RE.finditer(page):
            candidate = normalize_url(video_match.group(1))
            if candidate and candidate not in videos:
                videos.append(candidate)
        for photo_match in _PHOTO_RE.finditer(page):
            candidate = normalize_url(photo_match.group(1))
            if candidate and candidate not in image_candidates:
                image_candidates.append(candidate)
        if not desc:
            text_match = _TEXT_RE.search(page)
            if text_match:
                desc = clean_html_text(text_match.group(1))

    desc = clean_html_text(desc or "").strip()
    channel_name = clean_html_text(title or "").strip() or channel
    if not desc and not image_candidates and not videos:
        raise NativeParseError("Telegram 帖子未返回可解析的公开内容（可能是私有频道或需要登录 Cookie）")
    if not desc:
        desc = "Telegram 频道内容"
    post_title = ""

    images = [ImageItem(url=item) for item in image_candidates[:9]]
    return make_media(
        platform=PLATFORM,
        title=post_title,
        desc=desc[:2000],
        video_id=post_id,
        videos=videos[:3],
        images=images,
        cover_url=image_candidates[0] if image_candidates else None,
        author=AuthorInfo(nickname=channel_name, author_id=channel),
        raw={
            "url": canonical,
            "source": "webpage",
            "channel": channel,
            "post_id": post_id,
        },
    )