"""Built-in Hupu thread parser (main post text, images and direct videos)."""

from __future__ import annotations

import html as html_lib
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    MOBILE_UA,
    NativeHttpClient,
    NativeParseError,
    extract_balanced_json,
    extract_html_content,
    host_matches,
    make_media,
)

PLATFORM = "虎扑"
_MEDIA_DOMAINS = ("hupu.com", "hoopchina.com.cn")
_THREAD_RE = re.compile(r"(?:bbs\.hupu\.com/|m\.hupu\.com/bbs(?:-share)?/)(?P<id>\d{1,20})", re.I)
_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def matches(url: str) -> bool:
    return host_matches(url, ("hupu.com",)) and bool(_THREAD_RE.search(url or ""))


def _http_url(value: Any, base: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    if base and not text.startswith(("http://", "https://")):
        text = urljoin(base, text)
    if text.startswith("http://"):
        text = "https://" + text[len("http://") :]
    return text


async def _load_state(client: NativeHttpClient, thread_id: str, url: str) -> dict[str, Any]:
    headers = {**_HEADERS, "Referer": url}
    try:
        response = await client.get(url, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"请求虎扑帖子失败：{type(exc).__name__}") from exc
    if response.status_code in (404, 410):
        raise NativeParseError("虎扑主帖不存在或已删除")
    if response.status_code >= 400:
        raise NativeParseError(f"获取虎扑主帖失败（HTTP {response.status_code}）")
    html = response.text
    state = extract_balanced_json(html, "__NEXT_DATA__")
    if not state:
        # Some mobile responses embed the state in a regular script assignment.
        state = extract_balanced_json(html, "window.__INITIAL_STATE__")
    page_props = ((state.get("props") or {}).get("pageProps") or {}) if state else {}
    return page_props if isinstance(page_props, dict) else {}


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    match = _THREAD_RE.search(url or "")
    if not match:
        raise NativeParseError("不是虎扑主帖链接")
    thread_id = match.group("id")
    canonical = f"https://bbs.hupu.com/{thread_id}.html"
    mobile_url = f"https://m.hupu.com/bbs/{thread_id}.html"
    page_props = await _load_state(client, thread_id, mobile_url)
    thread: dict[str, Any] = {}
    mobile_video: dict[str, Any] = {}
    detail = page_props.get("detail") if isinstance(page_props.get("detail"), dict) else {}
    if isinstance(detail.get("thread"), dict):
        thread = detail["thread"]
    else:
        mobile = (
            (page_props.get("threadData") or {}).get("data") or {}
            if isinstance(page_props.get("threadData"), dict)
            else {}
        )
        info = page_props.get("threadInfo") if isinstance(page_props.get("threadInfo"), dict) else {}
        basic = mobile.get("basicInfo") if isinstance(mobile, dict) else {}
        t_detail = info.get("t_detail") if isinstance(info.get("t_detail"), dict) else {}
        thread = dict(t_detail)
        if not basic or str(thread.get("tid")) != str(basic.get("tid")):
            raise NativeParseError("虎扑主帖数据不可用或标识不一致")
        thread["status"] = basic.get("status")
        thread["visibleRange"] = mobile.get("visibleRange") if isinstance(mobile, dict) else None
        t_author = info.get("t_author") if isinstance(info.get("t_author"), dict) else {}
        thread["author"] = {"puname": t_author.get("username")}
        mobile_video = mobile.get("video_info") if isinstance(mobile, dict) and isinstance(mobile.get("video_info"), dict) else {}

    if (
        str(thread.get("tid") or "") != thread_id
        or str(thread.get("status", 0)) != "0"
        or thread.get("visibleRange") not in (None, "", "ALL_SEE")
        or any(
            thread.get(key) in (True, 1, "1", "true")
            for key in ("isAudit", "isHidden", "isDelete", "isSelfDelete", "hidePost")
        )
    ):
        raise NativeParseError("虎扑主帖不存在或无法公开访问")

    content_html = str(thread.get("content") or "")
    body_text, images = extract_html_content(content_html, canonical, _MEDIA_DOMAINS)
    videos: list[str] = []
    covers: list[str] = []

    def add_video(source: Any, poster: Any = None) -> None:
        video_url = _http_url(source, canonical)
        if not video_url or not host_matches(video_url, _MEDIA_DOMAINS):
            return
        path = urlsplit(video_url).path.lower()
        if not path.endswith((".mp4", ".mov")):
            return
        if video_url not in videos:
            videos.append(video_url)
        cover = _http_url(poster, canonical)
        if cover and host_matches(cover, _MEDIA_DOMAINS) and cover not in covers:
            covers.append(cover)

    add_video(thread.get("video"), thread.get("videoCover"))
    add_video(mobile_video.get("url"), mobile_video.get("cover"))
    for tag in re.finditer(r"<video\b[^>]*>", content_html, re.I):
        attrs = tag.group(0)
        src = re.search(r'(?:data-src|src)=["\']([^"\']+)', attrs, re.I)
        poster = re.search(r'poster=["\']([^"\']+)', attrs, re.I)
        add_video(src.group(1) if src else "", poster.group(1) if poster else "")
    if not videos and not images:
        for found in re.finditer(
            r"https?://[^\s\"'<>]+\.(?:mp4|mov)(?:\?[^\s\"'<>]*)?", content_html, re.I
        ):
            add_video(html_lib.unescape(found.group(0)).replace("\\/", "/"))

    title = html_lib.unescape(str(thread.get("title") or "")).strip()
    author_data = thread.get("author") if isinstance(thread.get("author"), dict) else {}
    author_name = str(author_data.get("puname") or author_data.get("username") or "").strip()
    if not (title or body_text or images or videos):
        raise NativeParseError("虎扑主帖未返回正文或可用媒体")
    return make_media(
        platform=PLATFORM,
        title=title or f"虎扑帖子 {thread_id}",
        desc=body_text or title,
        video_id=thread_id,
        videos=videos,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=covers[0] if covers else (images[0] if images else None),
        author=AuthorInfo(nickname=author_name) if author_name else None,
        raw={"url": canonical, "videos": {"covers": covers}},
    )