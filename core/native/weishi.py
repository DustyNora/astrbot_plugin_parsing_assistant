"""Built-in Weishi share page parser (Tencent Weishi videos)."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from ..models import AuthorInfo
from .base import (
    MOBILE_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    normalize_url,
)

PLATFORM = "微视"
_SHARE_PATH = "/ws/app-pages/share/index.html"
_FEED_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SHORT_RE = re.compile(r"video\.weishi\.qq\.com/(?P<short>[A-Za-z0-9]{3,32})/?", re.I)
_SHARE_RE = re.compile(r"isee\.weishi\.qq\.com/ws/app-pages/share/index\.html", re.I)
_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
_DOMAINS = ("video.weishi.qq.com", "isee.weishi.qq.com")
_MEDIA_DOMAINS = ("weishi.qq.com", "qpic.cn", "qlogo.cn")


def matches(url: str) -> bool:
    if not host_matches(url, _DOMAINS):
        return False
    return bool(_SHORT_RE.search(url or "") or _SHARE_RE.search(url or ""))


def _find_feed(html: str, feed_id: str) -> dict[str, Any] | None:
    for match in re.finditer(r"window\.Vise\.initState\s*=\s*", html or ""):
        index = match.end()
        try:
            data, _ = json.JSONDecoder().raw_decode(html, index)
        except (ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        for item in data.get("feedsList") or []:
            if isinstance(item, dict) and str(item.get("id") or "") == feed_id:
                return item
    return None


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    target = url or ""
    expected_id = ""
    short_match = _SHORT_RE.search(target)
    if short_match:
        request_url = f"https://video.weishi.qq.com/{short_match.group('short')}"
    elif _SHARE_RE.search(target):
        try:
            query = parse_qs(urlsplit(target).query)
        except Exception:
            query = {}
        expected_id = (query.get("id") or [""])[0]
        if not _FEED_ID_RE.match(expected_id):
            raise NativeParseError("微视链接缺少有效的作品 ID")
        request_url = f"https://isee.weishi.qq.com{_SHARE_PATH}?id={expected_id}"
    else:
        raise NativeParseError("不是微视分享链接")

    headers = {**_HEADERS, "Referer": "https://isee.weishi.qq.com/"}
    try:
        response = await client.get(request_url, headers=headers)
    except Exception as exc:
        raise NativeParseError(f"请求微视分享页失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"获取微视分享页失败（HTTP {response.status_code}）")
    final_url = str(response.url)
    try:
        final = urlsplit(final_url)
    except Exception:
        final = None
    feed_id = ""
    if final is not None:
        feed_id = (parse_qs(final.query).get("id") or [""])[0]
        if final.hostname != "isee.weishi.qq.com" or final.path != _SHARE_PATH:
            feed_id = ""
    if not feed_id and expected_id:
        feed_id = expected_id
    if not _FEED_ID_RE.match(feed_id or "") or (expected_id and feed_id != expected_id):
        raise NativeParseError("微视链接未指向可解析的公开作品")
    feed = _find_feed(response.text, feed_id)
    if feed is None:
        raise NativeParseError("微视未返回对应的公开作品")

    poster = feed.get("poster") if isinstance(feed.get("poster"), dict) else {}
    video_url = normalize_url(feed.get("videoUrl"), force_https=True)
    if not video_url or not host_matches(video_url, _MEDIA_DOMAINS):
        raise NativeParseError("微视未提供公开播放地址")
    cover = normalize_url(feed.get("videoCover"), force_https=True)
    if cover and not host_matches(cover, _MEDIA_DOMAINS):
        cover = ""
    avatar = normalize_url(poster.get("avatar"), force_https=True)
    if avatar and not host_matches(avatar, _MEDIA_DOMAINS):
        avatar = ""
    title = str(feed.get("feedDesc") or feed.get("materialDesc") or "").strip() or "微视视频"
    canonical = f"https://isee.weishi.qq.com{_SHARE_PATH}?id={feed_id}"
    nickname = str(poster.get("nick") or "").strip()
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=title,
        video_id=feed_id,
        videos=[video_url],
        cover_url=cover or None,
        author=AuthorInfo(nickname=nickname, avatar=avatar) if nickname else None,
        raw={"url": canonical, "create_time": feed.get("createTime")},
    )