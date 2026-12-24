"""Built-in NGA thread parser (main post, BBCode images and text)."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from ..emoji_compat import normalize_emoji_text
from ..models import AuthorInfo, ImageItem
from .base import (
    NativeHttpClient,
    NativeParseError,
    extract_first_tag,
    host_matches,
    make_media,
    meta_content,
    strip_tags,
)

PLATFORM = "NGA"
BASE_URL = "https://bbs.nga.cn"
ATTACHMENTS_URL = "https://img.nga.cn/attachments"
_DOMAINS = ("bbs.nga.cn", "ngabbs.com", "nga.178.com")
_COMMON_UA = (
    "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/55.0.2883.87 UBrowser/6.2.4098.3 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _COMMON_UA,
    "Referer": f"{BASE_URL}/",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def matches(url: str) -> bool:
    return host_matches(url, _DOMAINS) and "tid=" in (url or "")


def _topic_id(url: str) -> str:
    match = re.search(r"[?&]tid=(\d+)", url or "")
    return match.group(1) if match else ""


def _clean_text(text: str) -> str:
    text = re.sub(r"\[img\][^\[\]]*(?:\[/img\])?", "", text or "", flags=re.I)
    text = re.sub(r"\[url=[^\]]*\]([^\[]*?)\[/url\]", r"\1", text, flags=re.I | re.S)
    text = re.sub(r"\[url\]([^\[]*?)\[/url\]", r"\1", text, flags=re.I | re.S)
    text = re.sub(r"\[quote\].*?\[/quote\]", "", text, flags=re.I | re.S)
    text = re.sub(r"\[(b|i|u|del|h)\](.*?)\[/\1\]", r"\2", text, flags=re.I | re.S)
    text = re.sub(r"\[(color|size|font|align)=[^\]]*\](.*?)\[/\1\]", r"\2", text, flags=re.I | re.S)
    # Convert NGA emoticon codes ([s:ac:哭笑], ...) before stripping BBCode.
    text = normalize_emoji_text(text)
    text = re.sub(r"\[s:[^\]\n]+\]", "〔表情〕", text)
    text = re.sub(r"\[[^\]\n]+\]", "", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _extract_images(raw: str) -> list[str]:
    images: list[str] = []
    pattern = re.compile(r"\[img(?:=[^\]]*)?\](.*?)\[/img\]", re.I | re.S)
    for match in pattern.finditer(raw or ""):
        value = match.group(1).strip()
        if not value:
            continue
        if value.startswith("http://") or value.startswith("https://"):
            url = value
        elif value.startswith("./"):
            url = ATTACHMENTS_URL + "/" + value[2:].lstrip("/")
        elif value.startswith("/"):
            url = ATTACHMENTS_URL + value
        else:
            url = f"{ATTACHMENTS_URL}/{value.lstrip('/')}"
        if url.startswith("http://"):
            url = "https://" + url[len("http://") :]
        if url not in images:
            images.append(url)
    return images


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    tid = _topic_id(url)
    if not tid:
        raise NativeParseError("未能从 NGA 链接中识别帖子 ID")
    canonical = f"{BASE_URL}/read.php?tid={tid}"
    headers = dict(_HEADERS)
    try:
        response = await client.get(canonical, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"请求 NGA 页面失败：{type(exc).__name__}") from exc
    if response.status_code == 403 and "guestJs" in response.text:
        cookie_match = re.search(
            r"document\.cookie\s*=\s*['\"]guestJs=([^;'\"]+)", response.text
        )
        if cookie_match:
            headers["Cookie"] = f"guestJs={cookie_match.group(1)}; lastpath=0"
            try:
                response = await client.get(
                    f"{canonical}&rand={int(time.time() * 1000) % 1000}",
                    headers=headers,
                )
            except Exception as exc:
                raise NativeParseError(f"重试请求 NGA 页面失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise NativeParseError(f"获取 NGA 页面失败（HTTP {response.status_code}）")
    page = response.text
    lowered = page.lower()
    if "需要登录" in page and "登录" in lowered:
        raise NativeParseError("NGA 页面需要登录后访问")

    title_html = extract_first_tag(page, "h1", r'id=["\']postsubject0["\']')
    if not title_html:
        title_html = extract_first_tag(page, "div", r'id=["\']postsubject0["\']')
    if not title_html:
        title_html = extract_first_tag(page, "span", r'id=["\']postsubject0["\']')
    title = strip_tags(title_html) if title_html else meta_content(page, "og:title")
    title = title or f"NGA 帖子 {tid}"

    content_html = extract_first_tag(page, "div", r'id=["\']postcontent0["\']')
    if not content_html:
        content_html = extract_first_tag(page, "td", r'id=["\']postcontent0["\']')
    if not content_html:
        raise NativeParseError("NGA 页面未返回主楼正文，可能需要登录或帖子已删除")
    body_text = _clean_text(strip_tags(re.sub(r"<br\s*/?>", "\n", content_html, flags=re.I)))
    images = _extract_images(content_html)

    author_name = ""
    author_html = extract_first_tag(page, "a", r'id=["\']postauthor0["\']')
    if author_html:
        author_name = strip_tags(author_html)
    if not author_name:
        userinfo_html = re.search(
            r"commonui\.userInfo\.setAll\s*\(\s*(\{.*?\})\s*\)", page, re.S
        )
        if userinfo_html:
            try:
                users = json.loads(userinfo_html.group(1))
            except ValueError:
                users = {}
            author_id = re.search(r'id=["\']postauthor0["\'][^>]*href=["\'][^"\']*uid=(\d+)', page)
            if author_id and isinstance(users, dict):
                info = users.get(author_id.group(1))
                if isinstance(info, dict):
                    author_name = str(info.get("username") or "").strip()

    if not body_text and not images:
        raise NativeParseError("NGA 主楼没有可展示的内容")
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text or title,
        video_id=tid,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=images[0] if images else None,
        author=AuthorInfo(nickname=author_name) if author_name else None,
        raw={"url": canonical},
    )