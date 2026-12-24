"""Built-in NetEase Cloud Music (网易云音乐) single-song parser."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
)

PLATFORM = "网易云音乐"
BASE_URL = "https://music.163.com"
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Referer": f"{BASE_URL}/",
}
_MEDIA_DOMAINS = ("music.126.net", "music.163.com", "126.net")


def matches(url: str) -> bool:
    return host_matches(url, ("music.163.com",)) and bool(song_id(url))


def song_id(url: str) -> str:
    try:
        parsed = urlparse(url or "")
    except Exception:
        return ""
    if (parsed.hostname or "").lower() not in {"music.163.com", "y.music.163.com"}:
        return ""
    path = parsed.path or ""
    if path not in {"/song", "/m/song", "/song/"}:
        return ""
    ids = parse_qs(parsed.query).get("id") or []
    if len(ids) == 1 and re.fullmatch(r"[1-9]\d{0,19}", ids[0]):
        return ids[0]
    return ""


def _media_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if host_matches(text, _MEDIA_DOMAINS) else ""


async def _playable_url(client: NativeHttpClient, ident: str) -> str:
    """Query the anonymous player API, then probe the public outer link."""
    try:
        payload = await client.get_json(
            f"{BASE_URL}/api/song/enhance/player/url/v1",
            headers=_HEADERS,
            params={"ids": f"[{ident}]", "level": "standard", "encodeType": "mp3"},
        )
        rows = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and str(row.get("id")) == ident:
                    url = _media_url(row.get("url"))
                    if url:
                        return url
    except Exception:
        pass
    # Fallback: the public outer redirect (works for free tracks).
    try:
        response = await client.get(
            f"{BASE_URL}/song/media/outer/url",
            headers={"User-Agent": DEFAULT_UA, "Referer": BASE_URL + "/"},
            params={"id": f"{ident}.mp3"},
            allow_redirects=False,
        )
        location = response.headers.get("location") or response.headers.get("Location") or ""
        if location.startswith("//"):
            location = "https:" + location
        if host_matches(location, _MEDIA_DOMAINS):
            return location
    except Exception:
        pass
    return ""


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    ident = song_id(url)
    if not ident:
        raise NativeParseError("链接不是网易云音乐单曲链接")
    try:
        payload = await client.get_json(
            f"{BASE_URL}/api/song/detail/", headers=_HEADERS, params={"ids": f"[{ident}]"}
        )
    except Exception as exc:
        raise NativeParseError(f"请求网易云音乐接口失败：{type(exc).__name__}") from exc
    songs = payload.get("songs") if isinstance(payload, dict) else None
    if not isinstance(songs, list) or not songs or not isinstance(songs[0], dict):
        raise NativeParseError("网易云音乐单曲不存在或详情不可见")
    song = songs[0]
    title = str(song.get("name") or "").strip()
    if not title:
        raise NativeParseError("网易云音乐单曲缺少标题")

    artists = song.get("artists") if isinstance(song.get("artists"), list) else []
    names = [str(a.get("name") or "").strip() for a in artists if isinstance(a, dict)]
    names = [n for n in names if n]
    artist_id = ""
    avatar = ""
    if artists and isinstance(artists[0], dict):
        artist_id = str(artists[0].get("id") or "")
        avatar = str(artists[0].get("img1v1Url") or artists[0].get("picUrl") or "")
        if avatar.startswith("//"):
            avatar = "https:" + avatar
    album = song.get("album") if isinstance(song.get("album"), dict) else {}
    album_name = str(album.get("name") or "").strip()
    cover = _media_url(album.get("picUrl"))
    duration_ms = song.get("duration") or song.get("dt")
    duration_text = ""
    if isinstance(duration_ms, (int, float)) and duration_ms > 0:
        seconds = int(duration_ms / 1000)
        duration_text = f"{seconds // 60:02d}:{seconds % 60:02d}"

    audio = await _playable_url(client, ident)
    lines = []
    if names:
        lines.append("歌手：" + " / ".join(names))
    if album_name:
        lines.append("专辑：" + album_name)
    if duration_text:
        lines.append("时长：" + duration_text)
    if not audio:
        lines.append("当前暂无可播放音频（可能需要会员或受版权限制）")
    desc = "\n".join(lines) or title

    images = [ImageItem(url=cover)] if cover else []
    if not audio and not images:
        raise NativeParseError("网易云音乐未返回可播放音频或封面")
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=ident,
        audio_url=audio or None,
        images=images,
        cover_url=cover or None,
        author=AuthorInfo(nickname=" / ".join(names), author_id=artist_id, avatar=avatar)
        if (names or artist_id)
        else None,
        raw={
            "url": f"{BASE_URL}/song?id={ident}",
            "source": "api",
            "album": album_name,
            "audio_available": bool(audio),
        },
    )