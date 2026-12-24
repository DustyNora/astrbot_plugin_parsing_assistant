"""Built-in TikTok parser using the public tikwm API."""

from __future__ import annotations

from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    host_matches,
    make_media,
)

PLATFORM = "TikTok"
API_URL = "https://www.tikwm.com/api/"


def matches(url: str) -> bool:
    return host_matches(url, ("tiktok.com",))


def _absolute(url: Any) -> str:
    if not isinstance(url, str) or not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.tikwm.com" + url
    if url.startswith("http"):
        return url
    return ""


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    if not host_matches(url, ("tiktok.com",)):
        raise NativeUnsupportedError("不是 TikTok 链接")
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.tikwm.com/",
    }
    try:
        payload = await client.get_json(API_URL, params={"url": url, "hd": 1}, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"TikTok 解析请求失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise NativeParseError("TikTok 解析接口返回异常")
    if payload.get("code") != 0:
        message = str(payload.get("msg") or "解析失败")
        raise NativeParseError(f"TikTok 解析失败：{message}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise NativeParseError("TikTok 返回数据为空")

    title = str(data.get("title") or "").strip()
    # Prefer one no-watermark URL: hdplay (HD) -> play (SD) -> wmplay only as
    # the last-resort fallback.  tikwm returns hdplay/play/wmplay for the same
    # clip, so collecting all of them would send duplicate videos.
    videos: list[str] = []
    for key in ("hdplay", "play", "wmplay"):
        candidate = _absolute(data.get(key))
        if candidate:
            videos.append(candidate)
            break

    images: list[str] = []
    raw_images = data.get("images")
    if isinstance(raw_images, list):
        for item in raw_images:
            candidate = _absolute(item)
            if candidate and candidate not in images:
                images.append(candidate)

    if not videos and not images:
        raise NativeParseError("TikTok 作品未包含可下载的媒体")
    image_items = [ImageItem(url=u) for u in images] if images else []
    if image_items:
        videos = []

    raw_author = data.get("author") if isinstance(data.get("author"), dict) else {}
    nickname = str(raw_author.get("nickname") or "").strip()
    author_id = str(raw_author.get("unique_id") or raw_author.get("id") or "").strip()
    avatar = _absolute(raw_author.get("avatar"))
    author = (
        AuthorInfo(nickname=nickname, author_id=author_id, avatar=avatar)
        if (nickname or author_id)
        else None
    )
    cover = _absolute(data.get("cover")) or _absolute(data.get("origin_cover")) or None
    media = make_media(
        platform=PLATFORM,
        title=title or f"TikTok {author_id}".strip(),
        desc=title,
        video_id=str(data.get("id") or ""),
        videos=videos[:3],
        images=image_items,
        cover_url=cover,
        author=author,
        raw={"id": str(data.get("id") or "")},
    )
    duration = data.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        media.full_duration = float(duration)
    return media