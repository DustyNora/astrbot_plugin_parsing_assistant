"""Built-in Baidu Tieba thread parser (first post text and media)."""

from __future__ import annotations

import html as html_lib
import re
from typing import Any
from urllib.parse import urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    extract_first_tag,
    extract_html_content,
    host_matches,
    make_media,
    meta_content,
    strip_tags,
)

PLATFORM = "贴吧"
DOMAINS = ("tieba.baidu.com",)
_MEDIA_DOMAINS = ("baidu.com", "bdimg.com", "bdstatic.com", "bcebos.com")
_THREAD_RE = re.compile(r"/p/(?P<id>\d{1,24})")

_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_VERIFY_MARKERS = (
    "百度安全验证",
    "请输入验证码",
    "seccaptcha.baidu.com",
    "bioc_options",
)
_GONE_MARKERS = (
    "该贴已被删除",
    "该帖已被删除",
    "帖子已被删除",
    "您访问的帖子不存在",
    "本吧暂不开放",
)


def matches(url: str) -> bool:
    if not host_matches(url, DOMAINS):
        return False
    try:
        return bool(_THREAD_RE.search(urlsplit(url or "").path))
    except Exception:
        return False


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    thread_id = ""
    match = _THREAD_RE.search(url or "")
    if match:
        thread_id = match.group("id")
    if not thread_id:
        raise NativeParseError("未能从贴吧链接中识别帖子 ID")
    canonical = f"https://tieba.baidu.com/p/{thread_id}"
    headers = {**_HEADERS, "Referer": "https://tieba.baidu.com/"}
    try:
        response = await client.get(
            canonical,
            headers=headers,
            params={"see_lz": "1", "pn": "1"},
        )
    except Exception as exc:
        raise NativeParseError(f"请求贴吧页面失败：{type(exc).__name__}") from exc
    if response.status_code in (404, 410):
        raise NativeParseError("贴吧帖子不存在或已删除")
    if response.status_code >= 400:
        raise NativeParseError(f"获取贴吧帖子失败（HTTP {response.status_code}）")
    page_html = response.text
    if any(marker in page_html for marker in _VERIFY_MARKERS):
        raise NativeParseError("贴吧要求完成安全验证，请稍后重试或使用解析服务")
    if any(marker in page_html for marker in _GONE_MARKERS):
        raise NativeParseError("贴吧帖子不存在或无法访问")

    title_html = extract_first_tag(page_html, "h1", r"core_title_txt")
    if not title_html:
        title_html = extract_first_tag(page_html, "h3", r"core_title_txt")
    title = strip_tags(title_html) if title_html else meta_content(page_html, "og:title")
    if not title:
        name = meta_content(page_html, "title")
        title = re.split(r"_百度贴吧|[-_—|]", name)[0].strip() if name else ""
    title = title or f"贴吧帖子 {thread_id}"

    content_fragment = extract_first_tag(page_html, "div", r"d_post_content")
    if not content_fragment:
        raise NativeParseError("贴吧页面未返回首帖正文，可能需要登录或内容已删除")

    author = ""
    author_match = re.search(
        r'class=["\'][^"\']*p_author_name[^"\']*["\'][^>]*>(.*?)</a>',
        page_html,
        re.S | re.I,
    )
    if author_match:
        author = strip_tags(author_match.group(1))

    body_text, images = extract_html_content(
        content_fragment, canonical, _MEDIA_DOMAINS
    )
    # Remove Tieba built-in emoticon/icon images.
    cleaned_images = [
        image
        for image in images
        if not any(
            hint in image.lower()
            for hint in ("bdstatic.com/tb/editor/images", "/face/", "bde_smiley")
        )
    ]
    # Direct video attachments (mp4/m3u8 are skipped: sender cannot pull HLS).
    videos: list[str] = []
    for found in re.finditer(
        r"https?://[^\s\"'<>]+\.(?:mp4|mov)(?:\?[^\s\"'<>]*)?", content_fragment, re.I
    ):
        candidate = html_lib.unescape(found.group(0)).replace("\\/", "/")
        if host_matches(candidate, _MEDIA_DOMAINS) and candidate not in videos:
            videos.append(candidate)

    media = make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text,
        video_id=thread_id,
        videos=videos,
        images=[ImageItem(url=image) for image in cleaned_images],
        cover_url=cleaned_images[0] if cleaned_images else None,
        author=AuthorInfo(nickname=author) if author else None,
        raw={"url": canonical},
    )
    if not (body_text or cleaned_images or videos):
        raise NativeParseError("贴吧首帖未包含可发送的内容")
    return media