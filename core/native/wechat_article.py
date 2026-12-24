"""Built-in WeChat Official Account article parser."""

from __future__ import annotations

from html import unescape
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    extract_html_content,
    host_matches,
    make_media,
    strip_tags,
)

PLATFORM = "微信公众号"
IMAGE_DOMAINS = ("qpic.cn", "qlogo.cn", "mmbiz.qlogo.cn", "weixin.qq.com")
_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def matches(url: str) -> bool:
    return host_matches(url, ("mp.weixin.qq.com",))


def _meta_content(html: str, prop: str) -> str:
    tag_re = re.compile(r"<meta\b[^>]*>", re.I)
    attr_re = re.compile(r"([a-zA-Z_:-]+)\s*=\s*([\"'])(.*?)\2", re.S)
    for match in tag_re.finditer(html):
        attrs = {m.group(1).lower(): m.group(3) for m in attr_re.finditer(match.group(0))}
        if attrs.get("property", "").lower() == prop or attrs.get("name", "").lower() == prop:
            return unescape(attrs.get("content", "")).strip()
    return ""


def _element_text(html: str, element_id: str) -> str:
    match = re.search(
        rf'id=["\']{re.escape(element_id)}["\'][^>]*>(.*?)</(?:h1|h2|div|span|a|strong)>',
        html,
        re.S | re.I,
    )
    if not match:
        return ""
    return strip_tags(match.group(1))


def _extract_body(html: str) -> tuple[str, list[str]]:
    match = re.search(r'<div[^>]*id=["\']js_content["\'][^>]*>', html, re.I)
    if not match:
        return "", []
    start = match.end()
    tail = html[start:]
    end_match = re.search(r"<script\b", tail, re.I)
    fragment = tail[: end_match.start()] if end_match else tail
    return extract_html_content(fragment, "https://mp.weixin.qq.com/", IMAGE_DOMAINS)


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    url = "https://" + url.split("://", 1)[-1]
    parsed = urlsplit(url)
    if parsed.netloc != "mp.weixin.qq.com" or not parsed.path.startswith("/s"):
        raise NativeUnsupportedError("不是微信公众号文章链接")
    headers = {
        "User-Agent": _DESKTOP_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": url,
    }
    try:
        response = await client.get(url, headers=headers, allow_redirects=False)
    except Exception as exc:
        raise NativeParseError(f"请求公众号文章失败：{exc}") from exc
    if 300 <= response.status_code < 400:
        location = urljoin(url, response.headers.get("Location", ""))
        if "wappoc_appmsgcaptcha" in location:
            raise NativeParseError("触发微信安全验证，请稍后重试或使用解析服务")
        raise NativeParseError("公众号文章链接发生跳转，请使用最终文章链接")
    if response.status_code in (404, 410):
        raise NativeParseError("公众号文章不存在或已下架")
    if response.status_code >= 400:
        raise NativeParseError(f"获取公众号文章失败（HTTP {response.status_code}）")
    html = response.text

    title = _meta_content(html, "og:title") or _element_text(html, "activity-name")
    if not title and "环境异常" in html:
        raise NativeParseError("触发微信环境验证，请稍后重试或使用解析服务")
    body_text, body_images = _extract_body(html)
    if not title and not body_text and not body_images:
        raise NativeParseError("公众号文章正文不可访问或需要验证")

    author_name = _element_text(html, "js_name")
    js_name_match = re.search(r'var\s+nickname\s*=\s*["\'](.*?)["\']', html)
    if not author_name and js_name_match:
        author_name = unescape(js_name_match.group(1)).strip()

    cover = _meta_content(html, "og:image")
    if not cover:
        cover_match = re.search(r'var\s+msg_cdn_url\s*=\s*["\'](.*?)["\']', html)
        if cover_match:
            cover = unescape(cover_match.group(1)).replace(r"\/", "/")
    if cover.startswith("//"):
        cover = "https:" + cover

    images = [ImageItem(url=u) for u in body_images]
    if cover and host_matches(cover, IMAGE_DOMAINS) and all(u != cover for u in body_images):
        images.insert(0, ImageItem(url=cover))
    if not images and not body_text:
        raise NativeParseError("公众号文章未包含可发送的内容")

    desc = body_text[:800]
    title_clean = title or "微信公众号文章"
    media = make_media(
        platform=PLATFORM,
        title=title_clean,
        desc=desc or title_clean,
        video_id=parsed.path.rsplit("/", 1)[-1][:32],
        images=images,
        cover_url=cover if cover and cover.startswith("http") else None,
        author=AuthorInfo(nickname=author_name) if author_name else None,
        raw={"url": url},
    )
    return media