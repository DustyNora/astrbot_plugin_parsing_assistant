"""Built-in Kugou Music (酷狗音乐) song parser."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    MOBILE_UA,
    NativeHttpClient,
    NativeParseError,
    format_duration,
    host_matches,
    make_media,
)

PLATFORM = "酷狗音乐"
_API_URL = "https://m.kugou.com/app/i/getSongInfo.php"
_HASH_RE = re.compile(r"(?:hash=|/mixsong/)([0-9a-fA-F]{32})")
_GENERIC_HASH_RE = re.compile(r"\b([0-9a-fA-F]{32})\b")
_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Referer": "https://m.kugou.com/",
    "Accept": "application/json, text/plain, */*",
}


def matches(url: str) -> bool:
    return host_matches(url, ("kugou.com",))


def _extract_hash(text: str) -> str:
    match = _HASH_RE.search(text or "")
    if match:
        return match.group(1)
    return ""


async def _resolve_hash(client: NativeHttpClient, url: str) -> str:
    found = _extract_hash(url)
    if found:
        return found
    try:
        response = await client.get(url, headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"解析酷狗音乐链接失败：{type(exc).__name__}") from exc
    final_url = str(response.url)
    found = _extract_hash(final_url) or _extract_hash(response.text)
    if found:
        return found
    # Page HTML commonly embeds "hash":"<md5>" in its player state.
    match = re.search(r'"hash"\s*:\s*"([0-9a-fA-F]{32})"', response.text or "")
    if match:
        return match.group(1)
    raise NativeParseError("未能从酷狗音乐链接中识别歌曲 hash")


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    song_hash = await _resolve_hash(client, url)
    try:
        payload = await client.get_json(
            _API_URL,
            headers=_HEADERS,
            params={"cmd": "playInfo", "hash": song_hash},
        )
    except Exception as exc:
        raise NativeParseError(f"请求酷狗音乐接口失败：{type(exc).__name__}") from exc
    if not isinstance(payload, dict) or not payload.get("songName"):
        err = str(payload.get("error") or payload.get("errmsg") or "").strip() if isinstance(payload, dict) else ""
        raise NativeParseError(err or "酷狗音乐未返回歌曲信息，可能已下架或链接无效")
    title = str(payload.get("songName") or "").strip()
    if not title:
        raise NativeParseError("酷狗音乐歌曲缺少标题")

    singer = str(payload.get("author_name") or payload.get("singerName") or "").strip()
    cover = str(payload.get("imgUrl") or "").strip()
    if cover:
        cover = cover.replace("/{size}/", "/400/").replace("{size}", "400")
        if cover.startswith("//"):
            cover = "https:" + cover
        if not cover.startswith(("http://", "https://")):
            cover = ""
    album_cover = str(payload.get("album_img") or "").strip()
    if not cover and album_cover:
        cover = album_cover.replace("/{size}/", "/400/").replace("{size}", "400")
        if cover.startswith("//"):
            cover = "https:" + cover
        if not cover.startswith(("http://", "https://")):
            cover = ""

    audio = str(payload.get("url") or payload.get("play_url") or payload.get("backup_url") or "").strip()
    if audio.startswith("//"):
        audio = "https:" + audio
    if not audio.startswith(("http://", "https://")):
        audio = ""

    duration = format_duration(payload.get("timeLength"))
    lines: list[str] = []
    if singer:
        lines.append("歌手：" + singer)
    if duration:
        lines.append("时长：" + duration)
    intro = str(payload.get("intro") or "").strip()
    if intro:
        lines.append(intro[:300])
    if not audio:
        lines.append("提示：未获取到音频直链，可能需要在插件设置中配置酷狗音乐 Cookie")
    desc = "\n".join(lines)

    images = [ImageItem(url=cover)] if cover else []
    author = AuthorInfo(
        nickname=singer,
        author_id=str(payload.get("singerId") or "").strip(),
        avatar=str(payload.get("singerHead") or "").strip() or None,
    )
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=song_hash,
        images=images,
        cover_url=cover or None,
        audio_url=audio or None,
        author=author if author.nickname else None,
        raw={
            "url": f"https://www.kugou.com/mixsong/{song_hash.lower()}.html",
            "source": "api",
            "hash": song_hash,
            "album_id": payload.get("albumid") or payload.get("req_albumid"),
            "ext": payload.get("extName"),
            "file_size": payload.get("fileSize"),
        },
    )