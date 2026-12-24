"""Optional yt-dlp powered parser for YouTube, X/Twitter and other dedicated sites.

Only yt-dlp extractors dedicated to a site are accepted (the catch-all "generic"
extractor is rejected) and local / private network hosts are never fetched.
"""

from __future__ import annotations

import asyncio
import importlib.util
import ipaddress
from functools import lru_cache
import re
import socket
from typing import Any
from urllib.parse import unquote, urlparse

from astrbot.api import logger

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    make_media,
)

_EXTRACTOR_PLATFORM = {
    "Youtube": "YouTube",
    "Twitter": "X",
    "Instagram": "Instagram",
    "TikTok": "TikTok",
    "Bilibili": "哔哩哔哩",
    "Facebook": "Facebook",
    "Vimeo": "Vimeo",
    "Dailymotion": "Dailymotion",
    "SoundCloud": "SoundCloud",
}
_IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "avif"}
_LOCAL_HOSTS = {"localhost", "localhost.localdomain"}
_INNER_HOST_RE = re.compile(r"https?://([^/?&#\s'\"<>:@]+)", re.IGNORECASE)


def has_ytdlp() -> bool:
    return importlib.util.find_spec("yt_dlp") is not None


def _host_is_local(host: str) -> bool:
    host = (host or "").lower().rstrip(".").strip("[]").split("%", 1)[0]
    if not host or host in _LOCAL_HOSTS or host.endswith(".local"):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        socket.inet_aton(host)
        return True
    except OSError:
        pass
    return "." not in host


def _host_allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower().rstrip(".")
    except Exception:
        return False
    if not host or _host_is_local(host):
        return False
    decoded = unquote(url or "")
    for inner in _INNER_HOST_RE.findall(decoded):
        if _host_is_local(inner):
            return False
    return True


@lru_cache(maxsize=1024)
def _has_dedicated_extractor(url: str) -> bool:
    try:
        from yt_dlp.extractor import gen_extractor_classes

        for ie in gen_extractor_classes():
            try:
                if ie.IE_NAME == "generic" or ie.ie_key() == "Generic":
                    continue
                if ie.suitable(url):
                    return True
            except Exception:
                continue
    except Exception:
        return False
    return False


def _extract_sync(url: str, proxy: str | None, timeout: int) -> dict[str, Any] | Any:
    import yt_dlp

    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": timeout,
        "retries": 1,
        "nocheckcertificate": True,
        "http_headers": {"User-Agent": DEFAULT_UA},
    }
    if proxy:
        options["proxy"] = proxy
    with yt_dlp.YoutubeDL(options) as ydl:
        return ydl.extract_info(url, download=False)


def _platform_of(info: dict[str, Any]) -> str:
    key = str(info.get("extractor_key") or info.get("extractor") or "").strip()
    if key in _EXTRACTOR_PLATFORM:
        return _EXTRACTOR_PLATFORM[key]
    name = str(info.get("webpage_url_domain") or "").replace("www.", "")
    return key or name or "通用站点"


def _format_url(fmt: dict[str, Any]) -> str:
    url = fmt.get("url")
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return url
    return ""


def _build_from_entry(entry: dict[str, Any]) -> Any:
    platform = _platform_of(entry)
    title = str(entry.get("title") or "").strip()
    desc = str(entry.get("description") or "").strip()
    author = AuthorInfo(
        nickname=str(entry.get("uploader") or entry.get("channel") or entry.get("creator") or "").strip(),
        author_id=str(entry.get("uploader_id") or entry.get("channel_id") or "").strip(),
    )
    if not (author.nickname or author.author_id):
        author = None
    cover = entry.get("thumbnail")
    if not isinstance(cover, str) or not cover.startswith("http"):
        thumbnails = entry.get("thumbnails")
        cover = ""
        if isinstance(thumbnails, list):
            for thumb in reversed(thumbnails):
                if isinstance(thumb, dict) and isinstance(thumb.get("url"), str):
                    cover = thumb["url"]
                    break
    cover = cover or None

    formats = [f for f in (entry.get("formats") or []) if isinstance(f, dict)]
    progressive = []
    for fmt in formats:
        url = _format_url(fmt)
        if not url:
            continue
        vcodec = str(fmt.get("vcodec") or "")
        acodec = str(fmt.get("acodec") or "")
        protocol = str(fmt.get("protocol") or "https")
        if protocol not in ("http", "https"):
            continue
        if vcodec != "none" and acodec != "none":
            progressive.append(fmt)

    videos: list[str] = []
    audio_url: str | None = None
    images: list[ImageItem] = []

    single_url = _format_url(entry)
    ext = str(entry.get("ext") or "").lower()
    vcodec_single = entry.get("vcodec")
    if single_url and ext in _IMAGE_EXTS:
        images.append(ImageItem(url=single_url))
    elif single_url and (vcodec_single is None or vcodec_single != "none"):
        videos.append(single_url)
    elif single_url and vcodec_single == "none":
        audio_url = single_url

    if not videos and progressive:
        capped = [f for f in progressive if (f.get("height") or 0) <= 720 and (f.get("height") or 0) > 0]
        pool = capped or progressive
        pool.sort(key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0)))
        best = pool[-1]
        best_url = _format_url(best)
        if best_url and best_url not in videos:
            videos.append(best_url)
        for fmt in reversed(progressive):
            url = _format_url(fmt)
            if url and url not in videos and len(videos) < 3:
                videos.append(url)

    # Video-only fallback when there is no progressive format.
    if not videos and not images:
        video_only = [
            f
            for f in formats
            if _format_url(f) and str(f.get("vcodec") or "none") != "none"
        ]
        if video_only:
            capped = [f for f in video_only if (f.get("height") or 0) <= 720 and (f.get("height") or 0) > 0]
            pool = capped or video_only
            pool.sort(key=lambda f: ((f.get("height") or 0), (f.get("tbr") or 0)))
            url = _format_url(pool[-1])
            if url:
                videos.append(url)

    if not videos and not images and audio_url is None:
        raise NativeParseError("yt-dlp 未返回可用的媒体格式")

    media = make_media(
        platform=platform,
        title=title,
        desc=desc or title,
        video_id=str(entry.get("id") or ""),
        videos=videos,
        images=images,
        cover_url=cover,
        audio_url=audio_url,
        author=author,
        raw={"extractor": str(entry.get("extractor_key") or ""), "webpage_url": str(entry.get("webpage_url") or "")},
    )
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        media.full_duration = float(duration)
    return media


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    if not _host_allowed(url):
        raise NativeUnsupportedError("出于安全考虑，不解析本机或内网地址")
    if not has_ytdlp():
        raise NativeUnsupportedError("该站点需要可选扩展 yt-dlp，请在 WebUI「总览 → 环境检查」卡片一键安装")
    if not _has_dedicated_extractor(url):
        raise NativeUnsupportedError("暂无该站点的内置解析器")

    timeout = int(max(10, min(60, client.settings.api_timeout)))
    try:
        info = await asyncio.to_thread(_extract_sync, url, client.settings.proxy, timeout)
    except Exception as exc:
        logger.debug("yt-dlp 解析失败：%s", exc)
        message = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
        raise NativeParseError(f"站点解析失败：{message}") from exc
    if not isinstance(info, dict):
        raise NativeParseError("yt-dlp 返回数据异常")

    entries = info.get("entries")
    if info.get("_type") in ("playlist", "multi_video") and entries:
        media_items: list[ImageItem] = []
        videos: list[str] = []
        title = str(info.get("title") or "").strip()
        for entry in list(entries)[:20]:
            if not isinstance(entry, dict):
                continue
            try:
                item = _build_from_entry(entry)
            except NativeParseError:
                continue
            videos.extend(item.videos)
            media_items.extend(item.image_list)
            if not title and item.title:
                title = item.title
        if not videos and not media_items:
            raise NativeParseError("站点未返回可用的媒体内容")
        author_info = AuthorInfo(
            nickname=str(info.get("uploader") or info.get("channel") or "").strip()
        )
        return make_media(
            platform=_platform_of(info),
            title=title or "解析结果",
            videos=videos[:8],
            images=media_items[:20],
            cover_url=info.get("thumbnail") if isinstance(info.get("thumbnail"), str) else None,
            author=author_info if author_info.nickname else None,
        )

    if info.get("_type") == "url_transparent" or info.get("_type") == "url":
        direct = info.get("url")
        if isinstance(direct, str) and direct.startswith("http") and direct not in (url,):
            return await parse(client, direct)

    return _build_from_entry(info)