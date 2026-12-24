"""Built-in CSDN blog article parser (public article body)."""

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

PLATFORM = "CSDN"
_DOMAINS = ("blog.csdn.net",)
_IMAGE_DOMAINS = ("csdnimg.cn", "csdn.net")
_ARTICLE_RE = re.compile(
    r"/(?P<account>[\w-]+)/article/details/(?P<id>\d{1,19})", re.I
)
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
        raise NativeParseError("不是 CSDN 文章链接")
    account, article_id = match.group("account"), match.group("id")
    canonical = f"https://blog.csdn.net/{account}/article/details/{article_id}"
    headers = {**_HEADERS, "Referer": "https://blog.csdn.net/"}
    try:
        response = await client.get(canonical, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"请求 CSDN 文章失败：{type(exc).__name__}") from exc
    if response.status_code in (404, 410):
        raise NativeParseError("CSDN 文章不存在或已删除")
    if response.status_code >= 400:
        raise NativeParseError(f"获取 CSDN 文章失败（HTTP {response.status_code}）")
    page = response.text
    title_html = extract_first_tag(page, "h1", r"articleContentId")
    title = strip_tags(title_html) if title_html else meta_content(page, "og:title")
    title = title or f"CSDN 文章 {article_id}"
    body_html = extract_first_tag(page, "div", r'id=["\']content_views["\']')
    if not body_html:
        raise NativeParseError("CSDN 文章正文不可访问（可能需要登录或已被删除）")
    body_html = re.sub(
        r'<(?:div|span)[^>]*class=["\'][^"\']*(?:hljs-button|hide-article-box|recommend-box)[^"\']*["\'][^>]*>.*?</(?:div|span)>',
        "",
        body_html,
        flags=re.S | re.I,
    )
    body_text, images = extract_html_content(body_html, canonical, _IMAGE_DOMAINS)
    if not body_text and not images:
        raise NativeParseError("CSDN 文章正文为空")
    author = ""
    author_match = re.search(
        r'class=["\'][^"\']*follow-nickName[^"\']*["\'][^>]*>(.*?)</a>', page, re.S | re.I
    )
    if author_match:
        author = strip_tags(author_match.group(1))
    author = author or meta_content(page, "author") or account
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