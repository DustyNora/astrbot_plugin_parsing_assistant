"""Built-in CNBlogs article parser."""

from __future__ import annotations

import re
from typing import Any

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

PLATFORM = "博客园"
_DOMAINS = ("cnblogs.com",)
_IMAGE_DOMAINS = ("cnblogs.com", "cnblogsimg.com", "cnblogs.net")
_ARTICLE_RE = re.compile(r"/(?P<blog>[\w-]+)/p/(?P<id>\d{1,19})(?:\.html)?", re.I)
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def matches(url: str) -> bool:
    if not host_matches(url, _DOMAINS):
        return False
    return bool(_ARTICLE_RE.search(url or ""))


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    match = _ARTICLE_RE.search(url or "")
    if not match:
        raise NativeParseError("不是博客园文章链接")
    blog, article_id = match.group("blog"), match.group("id")
    canonical = f"https://www.cnblogs.com/{blog}/p/{article_id}.html"
    headers = {**_HEADERS, "Referer": "https://www.cnblogs.com/"}
    try:
        response = await client.get(canonical, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"请求博客园文章失败：{type(exc).__name__}") from exc
    if response.status_code in (404, 410):
        raise NativeParseError("博客园文章不存在或已删除")
    if response.status_code >= 400:
        raise NativeParseError(f"获取博客园文章失败（HTTP {response.status_code}）")
    page = response.text
    title_html = extract_first_tag(page, "a", r"cb_post_title_url")
    if not title_html:
        title_html = extract_first_tag(page, "h1", r"postTitle|cb_post_title_url")
    title = strip_tags(title_html) if title_html else meta_content(page, "og:title")
    title = title or f"博客园文章 {article_id}"
    body_html = extract_first_tag(page, "div", r'id=["\']cnblogs_post_body["\']')
    if not body_html:
        raise NativeParseError("博客园文章正文不可访问")
    body_text, images = extract_html_content(body_html, canonical, _IMAGE_DOMAINS)
    if not body_text and not images:
        raise NativeParseError("博客园文章正文为空")
    author = ""
    author_match = re.search(
        r'id=["\']post_detail["\'].*?class=["\'][^"\']*postDesc[^"\']*["\'].*?<a[^>]*>(.*?)</a>',
        page,
        re.S | re.I,
    )
    if author_match:
        author = strip_tags(author_match.group(1))
    author = author or blog
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text,
        video_id=article_id,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=meta_content(page, "og:image") or (images[0] if images else None),
        author=AuthorInfo(nickname=author) if author else None,
        raw={"url": canonical},
    )