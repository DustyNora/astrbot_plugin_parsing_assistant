"""Built-in X/Twitter parser using the public fxtwitter status API."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
)

PLATFORM = "X（Twitter）"
STATUS_API = "https://api.fxtwitter.com/status/{tid}"
_STATUS_RE = re.compile(
    r"(?:twitter\.com|x\.com)/(?:(?P<user>[A-Za-z0-9_]{1,32}|i/web)/status(?:es)?|statuses)/(?P<tid>\d+)",
    re.I,
)
_USER_RE = re.compile(
    r"(?:twitter\.com|x\.com)/(?P<user>[A-Za-z0-9_]{1,32})/status(?:es)?/\d+", re.I
)
_GIF_TYPES = {"gif", "animated_gif"}


def _extract_username(url: str) -> str:
    match = _USER_RE.search(url or "")
    if match:
        user = match.group("user")
        if user.lower() not in ("i", "web"):
            return user
    return "i"


def matches(url: str) -> bool:
    return host_matches(url, ("twitter.com", "x.com")) and bool(_STATUS_RE.search(url or ""))


def extract_tweet_id(url: str) -> str:
    match = _STATUS_RE.search(url or "")
    return match.group("tid") if match else ""


def _http_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


def _format_author(author: Any) -> AuthorInfo | None:
    if not isinstance(author, dict):
        return None
    name = str(author.get("name") or "").strip()
    screen = str(author.get("screen_name") or "").strip()
    if not name and not screen:
        return None
    nickname = name or screen
    avatar = _http_url(author.get("avatar_url")) or _http_url(author.get("profile_image_url"))
    return AuthorInfo(nickname=nickname, author_id=screen, avatar=avatar)


def _build_media(tweet: dict[str, Any], tid: str) -> Any:
    text = str(tweet.get("text") or "").strip()
    media = tweet.get("media") if isinstance(tweet.get("media"), dict) else {}
    images: list[ImageItem] = []
    seen_images: set[str] = set()
    videos: list[str] = []
    seen_videos: set[str] = set()
    cover = ""

    def add_image(raw: Any) -> None:
        url = _http_url(raw)
        if url and url not in seen_images:
            seen_images.add(url)
            images.append(ImageItem(url=url))

    def add_video(raw: Any) -> None:
        url = _http_url(raw)
        if url and url not in seen_videos:
            seen_videos.add(url)
            videos.append(url)

    for photo in media.get("photos") or []:
        if isinstance(photo, dict):
            add_image(photo.get("url"))

    for video in media.get("videos") or []:
        if not isinstance(video, dict):
            continue
        if not cover:
            cover = _http_url(video.get("thumbnail_url"))
        # GIFs are served as MP4 loops, so all videos are playable media.
        add_video(video.get("url"))

    for item in media.get("all") or []:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "").lower()
        if item_type == "photo":
            add_image(item.get("url"))
        elif item_type in _GIF_TYPES or item_type == "video":
            add_video(item.get("url"))

    external = media.get("external")
    if isinstance(external, dict):
        ext_type = str(external.get("type") or "").lower()
        if ext_type in _GIF_TYPES or ext_type == "video":
            add_video(external.get("url"))

    article = tweet.get("article")
    if isinstance(article, dict):
        cover_media = [article.get("cover_media")] + list(article.get("media_entities") or [])
        for item in cover_media:
            if not isinstance(item, dict):
                continue
            info = item.get("media_info")
            if isinstance(info, dict):
                add_image(info.get("original_img_url"))

    if not cover and images:
        cover = images[0].url

    author = _format_author(tweet.get("author"))
    tweet_id = str(tweet.get("id") or tid)
    return make_media(
        platform=PLATFORM,
        title="",
        desc=text or "（无正文）",
        video_id=tweet_id,
        videos=videos[:4],
        images=images[:12],
        cover_url=cover or None,
        author=author,
        raw={"tweet_id": tweet_id, "source": "fxtwitter"},
    )


_NITTER_CONTENT_RE = re.compile(
    r'<div[^>]+class="[^"]*tweet-content[^"]*"[^>]*>(.*?)</div>', re.I | re.S
)
_NITTER_IMG_RE = re.compile(
    r'<a[^>]+href="[^"]*/status/\d+/photo/\d+"[^>]*>\s*<img[^>]+src="([^"]+)"',
    re.I,
)
_NITTER_IMAGE_RE = re.compile(
    r'<img[^>]+class="[^"]*attachment[^"]*"[^>]+src="([^"]+)"', re.I
)
_NITTER_VIDEO_RE = re.compile(r'<source[^>]+src="([^"]+\.mp4[^"]*)"', re.I)
_NITTER_FULLNAME_RE = re.compile(
    r'<a[^>]+class="[^"]*fullname[^"]*"[^>]*>([^<]+)</a>', re.I
)
_NITTER_USERNAME_RE = re.compile(
    r'<a[^>]+class="[^"]*username[^"]*"[^>]*>([^<]+)</a>', re.I
)
_NITTER_AVATAR_RE = re.compile(
    r'<a[^>]+class="[^"]*avatar[^"]*"[^>]*>\s*<img[^>]+src="([^"]+)"', re.I
)


def _nitter_absolute(base: str, raw: str) -> str:
    from html import unescape

    value = unescape(str(raw or "").strip())
    if value.startswith("//"):
        return "https:" + value
    if value.startswith("/"):
        return base.rstrip("/") + value
    return value if value.startswith(("http://", "https://")) else ""


def _strip_html(value: str) -> str:
    from html import unescape

    text = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return unescape(text).strip()


def parse_nitter_html(html: str, tid: str, base_url: str) -> Any | None:
    """Parse a Nitter status page into ParsedMedia (best-effort fallback)."""
    source = str(html or "")
    content_match = _NITTER_CONTENT_RE.search(source)
    text = _strip_html(content_match.group(1)) if content_match else ""
    images: list[ImageItem] = []
    seen: set[str] = set()
    for pattern in (_NITTER_IMG_RE, _NITTER_IMAGE_RE):
        for raw in pattern.findall(source):
            url = _nitter_absolute(base_url, raw)
            if not url or url in seen or "/pic/" not in url and not _http_url(url):
                continue
            if any(tag in url.lower() for tag in ("avatar", "profile_images", "emoji")):
                continue
            if url not in seen:
                seen.add(url)
                images.append(ImageItem(url=url))
    videos: list[str] = []
    for raw in _NITTER_VIDEO_RE.findall(source):
        url = _nitter_absolute(base_url, raw)
        if url and url not in videos:
            videos.append(url)
    if not text and not images and not videos:
        return None
    author = None
    full_match = _NITTER_FULLNAME_RE.search(source)
    user_match = _NITTER_USERNAME_RE.search(source)
    avatar_match = _NITTER_AVATAR_RE.search(source)
    if full_match or user_match:
        author = AuthorInfo(
            nickname=_strip_html(full_match.group(1)) if full_match else "",
            author_id=_strip_html(user_match.group(1)).lstrip("@") if user_match else "",
            avatar=_nitter_absolute(base_url, avatar_match.group(1))
            if avatar_match
            else "",
        )
    cover = images[0].url if images else ""
    return make_media(
        platform=PLATFORM,
        title="",
        desc=text or "（无正文）",
        video_id=tid,
        videos=videos[:4],
        images=images[:12],
        cover_url=cover or None,
        author=author,
        raw={"tweet_id": tid, "source": "nitter"},
    )


async def _parse_via_nitter(
    client: NativeHttpClient, tid: str, username: str
) -> Any | None:
    instances = list(getattr(client.settings, "nitter_instances", []) or [])
    if not instances:
        return None
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml",
    }
    for instance in instances[:4]:
        base = str(instance).rstrip("/")
        if not base.startswith(("http://", "https://")):
            continue
        user = username if username and username.lower() not in ("i", "web") else "i"
        url = f"{base}/{user}/status/{tid}"
        try:
            response = await client.get(url, headers=headers, use_cookie=False)
            if response.status_code >= 400:
                continue
            media = parse_nitter_html(response.text, tid, base)
            if media is not None:
                return media
        except Exception:
            continue
    return None


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    tid = extract_tweet_id(url)
    if not tid:
        raise NativeParseError("未能从 X/Twitter 链接中识别推文 ID")
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "application/json",
        "Referer": "https://x.com/",
    }
    primary_error: NativeParseError | None = None
    try:
        response = await client.get(STATUS_API.format(tid=tid), headers=headers)
        if response.status_code >= 500:
            primary_error = NativeParseError(
                f"X 详情接口临时失败（HTTP {response.status_code}）"
            )
        elif response.status_code >= 400:
            primary_error = NativeParseError(
                f"X 推文不存在或不可访问（HTTP {response.status_code}）"
            )
        else:
            payload = response.json()
            if not isinstance(payload, dict):
                primary_error = NativeParseError("X 详情接口数据异常")
            else:
                tweet = payload.get("tweet") or payload.get("status")
                if not isinstance(tweet, dict):
                    primary_error = NativeParseError("X 详情接口未返回推文数据")
                else:
                    return _build_media(tweet, tid)
    except Exception as exc:
        primary_error = NativeParseError(
            f"X 详情接口请求失败：{type(exc).__name__}"
        )
    nitter_media = await _parse_via_nitter(client, tid, _extract_username(url))
    if nitter_media is not None:
        return nitter_media
    raise primary_error or NativeParseError("X 推文解析失败")