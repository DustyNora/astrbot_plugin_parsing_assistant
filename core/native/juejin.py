"""Built-in Juejin (稀土掘金) article parser using the public web API."""

from __future__ import annotations

import html as _html
import re
from html.parser import HTMLParser
from typing import Any

from ..emoji_compat import emoji_from_img, normalize_emoji_text
from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "稀土掘金"
BASE_URL = "https://juejin.cn"
API_URL = "https://api.juejin.cn"
_POST_RE = re.compile(r"juejin\.(?:cn|im)/post/(\d+)", re.I)
_IMAGE_HOSTS = (
    "byteimg.com",
    "xitu.io",
    "juejin.cn",
    "byteacctimg.com",
    "bytegoofy.com",
)
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": f"{BASE_URL}/",
    "Origin": BASE_URL,
}


def matches(url: str) -> bool:
    return host_matches(url, ("juejin.cn", "juejin.im")) and bool(_POST_RE.search(url or ""))


def article_id(url: str) -> str:
    match = _POST_RE.search(url or "")
    return match.group(1) if match else ""


class _HtmlText(HTMLParser):
    """Strip article HTML into readable text while collecting image URLs."""

    _BLOCKS = {"p", "div", "pre", "blockquote", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.images: list[str] = []
        self._hidden = 0
        self._pre = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in {"script", "style", "noscript", "template", "svg"}:
            self._hidden += 1
            return
        if self._hidden:
            return
        if tag == "pre":
            self._pre += 1
        if tag in self._BLOCKS or tag in {"br", "hr"}:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("• ")
        if tag == "img":
            src = str(values.get("data-src") or values.get("src") or "").strip()
            if src.startswith("//"):
                src = "https:" + src
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            token = emoji_from_img(attr_map, src)
            if token:
                self.parts.append(token)
            elif src.startswith(("http://", "https://")) and src not in self.images:
                self.images.append(src)
        elif tag in {"span", "i", "em"}:
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            if attr_map.get("data-emoji"):
                token = emoji_from_img(attr_map, "")
                if token:
                    self.parts.append(token)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in {"img", "br", "hr"}:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "template", "svg"}:
            self._hidden = max(0, self._hidden - 1)
            return
        if self._hidden:
            return
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
        if tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._hidden:
            return
        self.parts.append(data if self._pre else re.sub(r"\s+", " ", data))

    def text(self) -> str:
        lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in "".join(self.parts).splitlines()]
        return normalize_emoji_text("\n".join(line for line in lines if line))


def _filter_images(urls: list[str]) -> list[str]:
    result: list[str] = []
    for url in urls:
        if url.startswith("//"):
            url = "https:" + url
        if not url.startswith(("http://", "https://")):
            continue
        if host_matches(url, _IMAGE_HOSTS) and url not in result:
            result.append(url)
    return result


async def _parse_html_fallback(client: NativeHttpClient, canonical: str) -> Any:
    try:
        response = await client.get(canonical, headers={"User-Agent": DEFAULT_UA, "Referer": BASE_URL + "/"})
    except Exception:
        return None
    if response.status_code >= 400:
        return None
    page = response.text
    title = meta_content(page, "og:title") or meta_content(page, "title")
    desc = meta_content(page, "og:description") or meta_content(page, "description")
    cover = meta_content(page, "og:image") or meta_content(page, "twitter:image")
    if not title:
        return None
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc or title,
        video_id=article_id(canonical),
        cover_url=cover if cover.startswith("http") else None,
        raw={"url": canonical, "source": "html"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    ident = article_id(url)
    if not ident:
        raise NativeParseError("链接不是掘金文章链接")
    canonical = f"{BASE_URL}/post/{ident}"
    payload = {
        "article_id": ident,
        "client_type": 2608,
        "req_from": 0,
        "need_theme": True,
        "forbid_count": True,
        "is_pre_load": True,
        "prefer_html": True,
    }
    try:
        data = await client.post_json(
            f"{API_URL}/content_api/v1/article/detail", headers=_HEADERS, json_body=payload
        )
    except Exception as exc:
        fallback = await _parse_html_fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError(f"请求掘金接口失败：{type(exc).__name__}") from exc

    if not isinstance(data, dict) or data.get("err_no") != 0:
        fallback = await _parse_html_fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError("掘金文章不可见、访问受限或接口返回异常")

    body = data.get("data") if isinstance(data.get("data"), dict) else {}
    info = body.get("article_info") if isinstance(body.get("article_info"), dict) else {}
    user = body.get("author_user_info") if isinstance(body.get("author_user_info"), dict) else {}
    title = _html.unescape(str(info.get("title") or "")).strip()
    if not title:
        fallback = await _parse_html_fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError("掘金文章缺少标题")

    raw_html = str(info.get("web_html_content") or info.get("markdown_content") or "")
    parser = _HtmlText()
    if raw_html:
        try:
            parser.feed(raw_html)
            parser.close()
        except Exception:
            pass
    content = parser.text()
    if not content and not parser.images:
        excerpt = str(info.get("brief_content") or "").strip()
        content = excerpt
    images = [ImageItem(url=img) for img in _filter_images(parser.images)]
    cover = str(info.get("cover_image") or "").strip()
    if cover.startswith("//"):
        cover = "https:" + cover
    if not images and cover.startswith(("http://", "https://")):
        images.append(ImageItem(url=cover))

    desc = content[:1500] if content else title
    author = AuthorInfo(
        nickname=str(user.get("user_name") or "").strip(),
        author_id=str(user.get("user_id") or "").strip(),
        avatar=str(user.get("avatar_large") or user.get("avatar_url") or "").strip(),
    )
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=ident,
        images=images,
        cover_url=cover if cover.startswith("http") else (images[0].url if images else None),
        author=author if (author.nickname or author.author_id) else None,
        raw={
            "url": canonical,
            "source": "api",
            "digg_count": info.get("digg_count"),
            "view_count": info.get("view_count"),
            "ctime": info.get("ctime"),
        },
    )