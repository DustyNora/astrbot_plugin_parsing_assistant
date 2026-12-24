"""Built-in Xueqiu (雪球) post parser using the public share page."""

from __future__ import annotations

import json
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
    json_string_field,
    make_media,
    meta_content,
)

PLATFORM = "雪球"
_STATUS_RE = re.compile(r"^/(\d{3,20})/(\d{3,20})/?$")
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_IMG_SRC_RE = re.compile(r"""<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)


def matches(url: str) -> bool:
    if not host_matches(url, ("xueqiu.com",)):
        return False
    try:
        path = urlsplit(url).path or ""
    except Exception:
        return False
    return bool(_STATUS_RE.match(path))


def _unescape_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "\\u002F" in text or "\\/" in text:
        try:
            text = json.loads(f'"{text}"')
        except ValueError:
            text = text.replace("\\u002F", "/").replace("\\/", "/")
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


def _extract_images(page: str, html_text: str) -> list[str]:
    images: list[str] = []
    for match in _IMG_SRC_RE.finditer(html_text or ""):
        url = _unescape_url(match.group(1))
        if url and "imedao.com" in url and url not in images:
            images.append(url)
    for match in re.finditer(r'"(?:pic|picUrl|imageUrl|cover)"\s*:\s*"([^"]+)"', page or ""):
        url = _unescape_url(match.group(1))
        if not url or url in images:
            continue
        if any(url.lower().split("?")[0].endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif")):
            images.append(url)
        if len(images) >= 9:
            break
    return images[:9]


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    try:
        path = urlsplit(url).path or ""
    except Exception:
        path = ""
    match = _STATUS_RE.match(path)
    if not match:
        raise NativeParseError("链接不是雪球帖子链接")
    user_id, status_id = match.group(1), match.group(2)
    canonical = f"https://xueqiu.com/{user_id}/{status_id}"
    try:
        response = await client.get(canonical, headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求雪球页面失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"获取雪球页面失败（HTTP {response.status_code}）")
    page = response.text or ""

    raw_text = json_string_field(page, "text")
    content = clean_html_text(raw_text) if raw_text else ""
    meta_desc = clean_html_text(meta_content(page, "description"))
    if len(meta_desc) > len(content):
        content = meta_desc
    title_match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    title = clean_html_text(title_match.group(1)) if title_match else ""
    title = re.sub(r"\s*[-_|]\s*雪球\s*$", "", title).strip()
    if not title and not content:
        raise NativeParseError("雪球页面未返回帖子内容，可能需要配置雪球 Cookie 后重试")

    images_urls = _extract_images(page, raw_text)
    author_name = json_string_field(page, "screen_name")
    author_id = json_string_field(page, "user_id") or user_id
    avatar = _unescape_url(json_string_field(page, "profile_image_url"))

    images = [ImageItem(url=item) for item in images_urls]
    desc_lines: list[str] = []
    if author_name:
        desc_lines.append(f"作者：{author_name}")
    if content:
        desc_lines.append(content[:2000])
    desc = "\n".join(desc_lines).strip() or title

    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc[:2000],
        video_id=status_id,
        images=images,
        cover_url=images_urls[0] if images_urls else None,
        author=AuthorInfo(
            nickname=author_name,
            author_id=author_id,
            avatar=avatar or None,
        )
        if (author_name or author_id)
        else None,
        raw={
            "url": canonical,
            "source": "webpage",
            "user_id": user_id,
            "status_id": status_id,
        },
    )