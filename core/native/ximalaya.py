"""Built-in Ximalaya (喜马拉雅) audio track parser."""

from __future__ import annotations

import html as _html
import re
from typing import Any
from urllib.parse import urlparse

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
)

PLATFORM = "喜马拉雅"
BASE_URL = "https://www.ximalaya.com"
_TRACK_RE = re.compile(r"/(?:[1-9]\d{0,19}/)?sound/([1-9]\d{0,19})/?")
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": BASE_URL + "/",
}
_MEDIA_DOMAINS = ("xmcdn.com", "ximalaya.com")


def track_id(url: str) -> str:
    try:
        parsed = urlparse(url or "")
    except Exception:
        return ""
    host = (parsed.hostname or "").lower()
    if host not in {"ximalaya.com", "www.ximalaya.com", "m.ximalaya.com"}:
        return ""
    match = _TRACK_RE.search(parsed.path or "")
    return match.group(1) if match else ""


def matches(url: str) -> bool:
    return host_matches(url, ("ximalaya.com",)) and bool(track_id(url))


def _media_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith(("http://", "https://")) and host_matches(text, _MEDIA_DOMAINS):
        return text
    return ""


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return _html.unescape(text).strip()


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    ident = track_id(url)
    if not ident:
        raise NativeParseError("链接不是喜马拉雅单集链接")
    try:
        payload = await client.get_json(f"https://m.ximalaya.com/tracks/{ident}.json", headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求喜马拉雅接口失败：{type(exc).__name__}") from exc
    if not isinstance(payload, dict) or str(payload.get("id") or "") != ident:
        raise NativeParseError("喜马拉雅单集不存在、暂不可访问或返回身份不一致")
    title = _clean_text(payload.get("title"))
    if not title:
        raise NativeParseError("喜马拉雅单集缺少标题")

    urls: list[str] = []
    for key in ("play_path_64", "play_path_32", "play_path"):
        candidate = _media_url(payload.get(key))
        if candidate and candidate not in urls:
            urls.append(candidate)
    regular = [u for u in urls if "_preview_" not in u]
    audio = (regular or urls or [""])[0]
    is_preview = bool(audio and "_preview_" in audio)

    cover = ""
    for key in ("cover_url", "cover_url_142"):
        cover = _media_url(payload.get(key))
        if cover:
            break
    duration = payload.get("duration")
    duration_text = ""
    if isinstance(duration, (int, float)) and duration > 0:
        seconds = int(duration)
        if seconds > 86400:  # some payloads use milliseconds
            seconds = seconds // 1000
        duration_text = f"{seconds // 60:02d}:{seconds % 60:02d}"

    desc = _clean_text(payload.get("intro"))
    extras = []
    if duration_text:
        extras.append("时长：" + duration_text)
    if is_preview:
        extras.append("当前仅可获取试听片段")
    if extras:
        desc = (desc + "\n\n" if desc else "") + "\n".join(extras)

    uid = str(payload.get("uid") or "")
    author = AuthorInfo(nickname=_clean_text(payload.get("nickname")), author_id=uid)
    images = [ImageItem(url=cover)] if cover else []
    if not audio and not images:
        raise NativeParseError("喜马拉雅单集未返回可播放音频或封面")
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc or title,
        video_id=ident,
        audio_url=audio or None,
        images=images,
        cover_url=cover or None,
        author=author if (author.nickname or uid) else None,
        raw={
            "url": f"{BASE_URL}/sound/{ident}",
            "source": "api",
            "is_preview": is_preview,
            "duration": duration,
        },
    )