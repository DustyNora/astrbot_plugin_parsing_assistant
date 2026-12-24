"""Built-in TapTap community post parser (public web API)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from ..emoji_compat import emoji_from_img, normalize_emoji_text
from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
)

PLATFORM = "TapTap"
_WEB_ORIGIN = "https://www.taptap.cn"
_WEB_CLIENT = "V=1&PN=WebApp&LANG=zh_CN&VN_CODE=93&VN=0.1.0&LOC=CN&PLT=PC"
_WEB_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": f"{_WEB_ORIGIN}/",
}
_MEDIA_DOMAINS = ("taptap.cn", "taptap.com", "tapimg.com")
_POST_RE = re.compile(
    r"taptap\.(?:cn|com)/(?:moment|explore)/(?P<id>\d{1,20})", re.I
)


def matches(url: str) -> bool:
    return host_matches(url, ("taptap.cn", "taptap.com")) and bool(
        _POST_RE.search(url or "")
    )


def _http_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


async def _fetch(client: NativeHttpClient, path: str, **params: str) -> dict[str, Any]:
    query = urlencode({**params, "X-UA": _WEB_CLIENT})
    url = f"{_WEB_ORIGIN}/webapiv2/{path}?{query}"
    try:
        response = await client.get(url, headers=_WEB_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求 TapTap 接口失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"TapTap 接口返回 HTTP {response.status_code}")
    try:
        payload = response.json()
    except Exception as exc:
        raise NativeParseError("TapTap 返回了无效的动态数据") from exc
    if not isinstance(payload, dict) or payload.get("success") is False:
        raise NativeParseError("TapTap 动态或视频资源不可访问")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise NativeParseError("TapTap 动态或视频资源不可访问")
    return data


def _rich_parts(nodes: Any) -> tuple[str, list[str]]:
    texts: list[str] = []
    images: list[str] = []

    def walk(items: Any) -> None:
        if not isinstance(items, list):
            return
        for node in items:
            if not isinstance(node, dict):
                continue
            info = node.get("info") if isinstance(node.get("info"), dict) else {}
            image = info.get("img") if isinstance(info.get("img"), dict) else {}
            source = _http_url(image.get("original_url"))
            if node.get("type") == "tap_emoji":
                # TapTap inline emoji: keep it inside the sentence as an emoji
                # token instead of sending the tiny icon as a separate image.
                token = ""
                for candidate in (
                    node.get("text"),
                    info.get("text"),
                    info.get("name"),
                    info.get("emoji_name"),
                    info.get("alt"),
                ):
                    value = str(candidate or "").strip()
                    if value and not value.startswith(("http://", "https://")):
                        token = value
                        break
                if token:
                    texts.append(normalize_emoji_text(token, "TapTap"))
                elif source:
                    derived = emoji_from_img({"class": "tap_emoji"}, source)
                    texts.append(derived or "[表情]")
                else:
                    texts.append("[表情]")
                walk(node.get("children"))
                continue
            if source and host_matches(source, _MEDIA_DOMAINS) and source not in images:
                images.append(source)
            text = node.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
            walk(node.get("children"))
            if node.get("type") == "paragraph":
                texts.append("\n")

    walk(nodes)
    return "".join(texts).strip(), images


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    match = _POST_RE.search(url or "")
    if not match:
        raise NativeParseError("不是 TapTap 动态链接")
    moment_id = match.group("id")
    data = await _fetch(client, "moment/v3/detail", id=moment_id)
    moment = data.get("moment") if isinstance(data.get("moment"), dict) else {}
    first_post = data.get("first_post") if isinstance(data.get("first_post"), dict) else {}
    if str(moment.get("id_str") or "") != moment_id:
        raise NativeParseError("TapTap 动态不存在或无法公开访问")

    contents = first_post.get("contents") if isinstance(first_post.get("contents"), dict) else {}
    body_text, images = _rich_parts(contents.get("json") or [])
    for image in first_post.get("footer_images") or []:
        if not isinstance(image, dict):
            continue
        source = _http_url(image.get("original_url"))
        if source and host_matches(source, _MEDIA_DOMAINS) and source not in images:
            images.append(source)

    videos: list[str] = []
    covers: list[str] = []
    topic = moment.get("topic") if isinstance(moment.get("topic"), dict) else {}
    pin_video = topic.get("pin_video") if isinstance(topic.get("pin_video"), dict) else {}
    video_id = str(pin_video.get("video_id") or "").strip()
    if video_id:
        try:
            video_data = await _fetch(
                client, "video-resource/v1/multi-get", video_ids=video_id
            )
        except NativeParseError:
            video_data = {}
        for video in video_data.get("list") or []:
            if not isinstance(video, dict) or str(video.get("video_id") or "") != video_id:
                continue
            source = _http_url((video.get("play_url") or {}).get("url"))
            if not source or not host_matches(source, _MEDIA_DOMAINS):
                continue
            if source.lower().split("?", 1)[0].endswith(".m3u8"):
                # Sender cannot download HLS playlists directly.
                continue
            videos.append(source)
            cover = _http_url((video.get("raw_cover") or {}).get("url"))
            if cover and host_matches(cover, _MEDIA_DOMAINS):
                covers.append(cover)
            break

    title = str(topic.get("title") or "").strip()
    if not (title or body_text or images or videos):
        raise NativeParseError("TapTap 动态未返回正文或可用媒体")
    author_raw = moment.get("author") if isinstance(moment.get("author"), dict) else {}
    user = author_raw.get("user") if isinstance(author_raw.get("user"), dict) else {}
    nickname = str(user.get("name") or "").strip()
    avatar = _http_url(user.get("avatar"))
    author = (
        AuthorInfo(
            nickname=nickname,
            avatar=avatar if avatar and host_matches(avatar, _MEDIA_DOMAINS) else "",
        )
        if nickname
        else None
    )
    canonical = f"{_WEB_ORIGIN}/moment/{moment_id}"
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text or title,
        video_id=moment_id,
        videos=videos,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=covers[0] if covers else (images[0] if images else None),
        author=author,
        raw={"url": canonical, "created_time": moment.get("created_time"), "comments": moment.get("comments")},
    )