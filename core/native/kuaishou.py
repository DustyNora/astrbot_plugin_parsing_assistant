"""Built-in Kuaishou parser (photo page `window.INIT_STATE`)."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin

from astrbot.api import logger

from ..models import AuthorInfo, ImageItem
from .base import (
    IOS_HEADER,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    host_matches,
    make_media,
    to_int,
)

PLATFORM = "快手"
PHOTO_URL = "https://m.gifshow.com/fw/photo/"
PAGE_DOMAINS = ("kuaishou.com", "chenzhongtech.com", "gifshow.com")
_STATE_RE = re.compile(r"window\.INIT_STATE\s*=\s*(.*?)</script>", re.DOTALL)
_PHOTO_PATH_RE = re.compile(r"(?:fw/photo|short-video)/([A-Za-z0-9_-]+)")


def matches(url: str) -> bool:
    return host_matches(url, PAGE_DOMAINS)


def _find_photo(state: dict[str, Any]) -> dict[str, Any] | None:
    for value in state.values():
        if not isinstance(value, dict):
            continue
        photo = value.get("photo")
        if isinstance(photo, dict) and (
            photo.get("mainMvUrls") or photo.get("extParams") or photo.get("caption")
        ):
            return photo
    return None


def _pick_cdn_url(entries: Any) -> str:
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict):
                url = entry.get("url")
                if isinstance(url, str) and url.startswith(("http://", "https://")):
                    return url
    return ""


def _atlas_images(photo: dict[str, Any]) -> list[str]:
    ext = photo.get("extParams")
    atlas = ext.get("atlas") if isinstance(ext, dict) else None
    if not isinstance(atlas, dict):
        return []
    routes = atlas.get("list") or atlas.get("imgRouteList")
    if not isinstance(routes, list):
        return []
    cdn = ""
    cdn_list = atlas.get("cdnList")
    if isinstance(cdn_list, list):
        for entry in cdn_list:
            if isinstance(entry, dict) and entry.get("cdn"):
                cdn = str(entry["cdn"]).strip().strip("/")
                break
    images: list[str] = []
    for route in routes:
        if not isinstance(route, str) or not route:
            continue
        if route.startswith(("http://", "https://")):
            url = route
        elif cdn:
            url = f"https://{cdn}/{route.lstrip('/')}"
        else:
            continue
        if url not in images:
            images.append(url)
    return images


def _build_media(photo: dict[str, Any], page_url: str) -> Any:
    caption = str(photo.get("caption") or "").strip()
    photo_id = str(photo.get("photoId") or photo.get("photo_id") or "").strip()
    video_url = _pick_cdn_url(photo.get("mainMvUrls"))
    atlas_urls = _atlas_images(photo)
    cover = _pick_cdn_url(photo.get("coverUrls"))
    if not cover and atlas_urls:
        cover = atlas_urls[0]
    if not video_url and not atlas_urls:
        raise NativeParseError("快手作品未包含可下载的视频或图片")

    nickname = str(photo.get("userName") or "").replace("\u3164", "").strip()
    # Some payloads store user info under nested "user" objects.
    if not nickname and isinstance(photo.get("user"), dict):
        nickname = str(photo["user"].get("userName") or photo["user"].get("name") or "")
    avatar = str(photo.get("headUrl") or "").strip()
    if not avatar and isinstance(photo.get("user"), dict):
        avatar = str(photo["user"].get("headUrl") or photo["user"].get("avatar") or "")
    author = (
        AuthorInfo(nickname=nickname, author_id=str(photo.get("userId") or ""), avatar=avatar)
        if (nickname or avatar)
        else None
    )
    images = [ImageItem(url=url) for url in atlas_urls] if atlas_urls else []
    videos = [] if images else [video_url]
    if not photo_id:
        match = _PHOTO_PATH_RE.search(page_url or "")
        photo_id = match.group(1) if match else ""
    media = make_media(
        platform=PLATFORM,
        title=caption or f"快手作品 {photo_id}",
        desc=caption,
        video_id=photo_id,
        videos=videos,
        images=images,
        cover_url=cover,
        author=author,
        raw={"photo_id": photo_id},
    )
    duration = to_int(photo.get("duration"))
    if duration > 0:
        media.full_duration = round(duration / 1000, 1)
    return media


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    headers = {**IOS_HEADER, "Referer": "https://v.kuaishou.com/"}
    candidate = url
    if "v.kuaishou.com" in candidate or "chenzhongtech.com" in candidate or "gifshow.com" in candidate:
        resolved = await client.resolve_redirect(candidate, headers=headers)
        if host_matches(resolved, PAGE_DOMAINS):
            candidate = urljoin(candidate, resolved)
    if not host_matches(candidate, PAGE_DOMAINS):
        raise NativeUnsupportedError("快手链接跳转到不支持的域名")
    candidate = candidate.replace("/fw/long-video/", "/fw/photo/")
    # Canonical photo endpoint also supports short-video paths reliably.
    match = _PHOTO_PATH_RE.search(candidate)
    if match and "/fw/photo/" not in candidate:
        candidate = f"{PHOTO_URL}{match.group(1)}"

    try:
        html, final_url = await client.get_text(candidate, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"获取快手页面失败：{exc}") from exc

    state_match = _STATE_RE.search(html or "")
    if not state_match:
        raise NativeParseError("快手页面未找到作品数据（可能已删除或需要 Cookie）")
    raw = state_match.group(1).strip().rstrip(";").strip()
    try:
        state = json.loads(raw)
    except Exception as exc:
        logger.debug("快手 INIT_STATE 解析失败：%s", exc)
        raise NativeParseError("快手作品数据解析失败") from exc
    if not isinstance(state, dict):
        raise NativeParseError("快手作品数据格式异常")
    photo = _find_photo(state)
    if photo is None:
        raise NativeParseError("快手作品不存在或已下架")
    return _build_media(photo, final_url or candidate)