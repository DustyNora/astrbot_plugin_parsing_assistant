"""Built-in QQ Music (QQ音乐) song parser with optional cookie-assisted audio."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    format_duration,
    host_matches,
    make_media,
)

PLATFORM = "QQ音乐"
_DETAIL_URL = "https://c.y.qq.com/v8/fcg-bin/fcg_play_single_song.fcg"
_MUSICU_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
_SONG_RE = re.compile(r"songDetail/([A-Za-z0-9]{8,24})", re.I)
_SMID_RE = re.compile(r"(?:songmid|mid)=([A-Za-z0-9]{8,24})", re.I)
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Referer": "https://y.qq.com/",
    "Accept": "application/json, text/plain, */*",
}
_SHORT_HOSTS = ("c6.y.qq.com", "i.y.qq.com", "y.qq.com")


def matches(url: str) -> bool:
    if not host_matches(url, ("y.qq.com",)):
        return False
    return bool(_SONG_RE.search(url or "") or _SMID_RE.search(url or "") or "fcgi-bin/u" in (url or ""))


def _extract_mid(text: str) -> str:
    for pattern in (_SONG_RE, _SMID_RE):
        match = pattern.search(text or "")
        if match:
            return match.group(1)
    return ""


async def _resolve_song_mid(client: NativeHttpClient, url: str) -> str:
    mid = _extract_mid(url)
    if mid:
        return mid
    try:
        response = await client.get(url, headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"解析 QQ 音乐短链失败：{type(exc).__name__}") from exc
    final_url = str(response.url)
    mid = _extract_mid(final_url) or _extract_mid(response.text)
    if mid:
        return mid
    raise NativeParseError("未能从 QQ 音乐链接中识别歌曲 ID")


async def _fetch_song(client: NativeHttpClient, mid: str) -> dict[str, Any]:
    try:
        payload = await client.get_json(
            _DETAIL_URL,
            headers=_HEADERS,
            params={"songmid": mid, "format": "json", "platform": "yqq"},
        )
    except Exception as exc:
        raise NativeParseError(f"请求 QQ 音乐接口失败：{type(exc).__name__}") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise NativeParseError("QQ 音乐未返回歌曲信息，可能已下架或链接无效")
    return data[0]


async def _fetch_audio(client: NativeHttpClient, mid: str) -> str:
    cookies = getattr(client.settings, "platform_cookies", None) or {}
    cookie = str(cookies.get(PLATFORM) or "")
    uin_match = re.search(r"(?:^|;\s*)uin=([^;]+)", cookie)
    uin = uin_match.group(1).strip().lstrip("o") if uin_match else "0"
    body = {
        "req_0": {
            "module": "vkey.GetVkeyServer",
            "method": "CgiGetVkey",
            "param": {
                "guid": "1234567890",
                "songmid": [mid],
                "songtype": [0],
                "filename": [f"M500{mid}.mp3"],
                "uin": uin or "0",
                "loginflag": 1,
                "platform": "20",
            },
        },
        "comm": {"uin": int(uin) if uin.isdigit() else 0, "format": "json", "ct": 24, "cv": 0},
    }
    try:
        payload = await client.post_json(_MUSICU_URL, headers=_HEADERS, json_body=body)
    except Exception:
        return ""
    data = payload.get("req_0", {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return ""
    infos = data.get("midurlinfo")
    if not isinstance(infos, list) or not infos or not isinstance(infos[0], dict):
        return ""
    purl = str(infos[0].get("purl") or "").strip()
    if not purl:
        return ""
    sip = data.get("sip")
    host = str(sip[0]).strip() if isinstance(sip, list) and sip else "https://ws.stream.qqmusic.qq.com/"
    if host.startswith("//"):
        host = "https:" + host
    if not host.startswith(("http://", "https://")):
        host = "https://" + host
    return host.rstrip("/") + "/" + purl.lstrip("/")


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    mid = await _resolve_song_mid(client, url)
    song = await _fetch_song(client, mid)
    title = str(song.get("title") or song.get("name") or song.get("songname") or "").strip()
    if not title:
        raise NativeParseError("QQ 音乐歌曲缺少标题")

    singers = song.get("singer") if isinstance(song.get("singer"), list) else []
    singer_names = [
        str(item.get("name") or item.get("title") or "").strip()
        for item in singers
        if isinstance(item, dict) and (item.get("name") or item.get("title"))
    ]
    album = song.get("album") if isinstance(song.get("album"), dict) else {}
    album_name = str(album.get("name") or album.get("title") or "").strip()
    album_mid = str(album.get("mid") or "").strip()

    cover = f"https://y.gtimg.cn/music/photo_new/T002R500x500M000{album_mid}.jpg" if album_mid else ""
    audio = await _fetch_audio(client, mid)
    duration = format_duration(song.get("interval"))

    lines: list[str] = []
    if singer_names:
        lines.append("歌手：" + " / ".join(singer_names))
    if album_name:
        lines.append("专辑：" + album_name)
    if duration:
        lines.append("时长：" + duration)
    if song.get("subtitle"):
        lines.append("副标题：" + str(song["subtitle"]).strip())
    if not audio:
        lines.append("提示：未获取到音频直链，可在插件设置中配置 QQ 音乐 Cookie 后重试")
    desc = "\n".join(lines)

    author = AuthorInfo(
        nickname=" / ".join(singer_names),
        author_id=",".join(str(item.get("mid") or item.get("id") or "") for item in singers if isinstance(item, dict)),
    )
    images = [ImageItem(url=cover)] if cover else []
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=mid,
        images=images,
        cover_url=cover or None,
        audio_url=audio or None,
        author=author if author.nickname else None,
        raw={
            "url": f"https://y.qq.com/n/ryqq/songDetail/{mid}",
            "source": "api",
            "songmid": mid,
            "album": album_name,
            "album_mid": album_mid,
            "singers": singer_names,
            "interval": song.get("interval"),
        },
    )