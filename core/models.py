"""Data models and normalization for parsed media responses."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from .emoji_compat import normalize_emoji_text, plain_emoji_text
from .text_layout import truncate_clusters


@dataclass
class ImageItem:
    """One image entry of an image collection (optionally a Live Photo)."""

    url: str
    live_photo_url: str | None = None


@dataclass
class AuthorInfo:
    """Author metadata returned by the parsing service."""

    nickname: str = ""
    author_id: str = ""
    avatar: str = ""

    @property
    def display(self) -> str:
        # Show the nickname only; platform account IDs are implementation
        # details and used to leak as a long suffix on cards / summaries.
        # Fall back to the ID only when no nickname was provided at all.
        return self.nickname or self.author_id


@dataclass
class ParsedMedia:
    """Normalized parse result shared by the sender and the service layer."""

    platform: str = ""
    video_id: str = ""
    title: str = ""
    desc: str = ""
    video_url: str | None = None
    video_list: list[str] = field(default_factory=list)
    audio_url: str | None = None
    cover_url: str | None = None
    author: AuthorInfo | None = None
    image_list: list[ImageItem] = field(default_factory=list)
    subtitles: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)
    is_preview: bool = False
    full_duration: float | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def videos(self) -> list[str]:
        """All unique video URLs, with the main video first."""
        result: list[str] = []
        seen: set[str] = set()
        for url in [self.video_url, *self.video_list]:
            if url and url not in seen:
                seen.add(url)
                result.append(url)
        return result

    @property
    def images(self) -> list[ImageItem]:
        return [item for item in self.image_list if item.url or item.live_photo_url]

    @property
    def has_media(self) -> bool:
        return bool(self.videos or self.images or self.audio_url)

    @property
    def live_photo_count(self) -> int:
        return sum(1 for item in self.image_list if item.live_photo_url)


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def _clean_url(value: Any) -> str | None:
    text = _clean_str(value)
    if text.startswith(("http://", "https://")):
        return text
    return None


def _clean_int(value: Any) -> int | None:
    try:
        if isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _clean_float(value: Any) -> float | None:
    try:
        if isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_author(raw: Any) -> AuthorInfo | None:
    if isinstance(raw, str):
        nickname = raw.strip()
        return AuthorInfo(nickname=nickname) if nickname else None
    if not isinstance(raw, dict):
        return None
    nickname = _clean_str(
        raw.get("nickname")
        or raw.get("name")
        or raw.get("author")
        or raw.get("nick")
        or raw.get("user_name")
    )
    author_id = _clean_str(
        raw.get("author_id")
        or raw.get("uid")
        or raw.get("id")
        or raw.get("unique_id")
        or raw.get("user_id")
    )
    avatar = _clean_url(
        raw.get("avatar")
        or raw.get("avatar_url")
        or raw.get("head_url")
        or raw.get("face")
    ) or ""
    if not (nickname or author_id or avatar):
        return None
    return AuthorInfo(nickname=nickname, author_id=author_id, avatar=avatar)


def _normalize_images(raw: Any) -> list[ImageItem]:
    if not isinstance(raw, list):
        return []
    items: list[ImageItem] = []
    for entry in raw:
        if isinstance(entry, str):
            url = _clean_url(entry)
            if url:
                items.append(ImageItem(url=url))
            continue
        if not isinstance(entry, dict):
            continue
        url = _clean_url(
            entry.get("url")
            or entry.get("image_url")
            or entry.get("img_url")
            or entry.get("cover")
            or entry.get("cover_url")
        )
        live = _clean_url(
            entry.get("live_photo_url")
            or entry.get("live_url")
            or entry.get("live_video_url")
            or entry.get("video_url")
        )
        if not url and live:
            # Live photo without a still image: use a placeholder-free item.
            items.append(ImageItem(url="", live_photo_url=live))
        elif url or live:
            items.append(ImageItem(url=url or "", live_photo_url=live))
    return items


def _normalize_video_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    for entry in raw:
        if isinstance(entry, str):
            url = _clean_url(entry)
        elif isinstance(entry, dict):
            url = _clean_url(
                entry.get("url") or entry.get("video_url") or entry.get("play_url")
            )
        else:
            url = None
        if url and url not in result:
            result.append(url)
    return result


_COMMENT_IMAGE_KEYS = (
    "images",
    "image_list",
    "imageList",
    "pictures",
    "picture",
    "pics",
    "picArr",
    "pic_arr",
    "pic",
    "image",
    "images_list",
    "comment_images",
)
_COMMENT_IMAGE_DICT_KEYS = (
    "url",
    "uri",
    "src",
    "img_src",
    "imgSrc",
    "img_url",
    "imgUrl",
    "origin_url",
    "originUrl",
    "large",
    "medium",
    "thumb_url",
    "thumbUrl",
    "display_url",
    "url_list",
    "urlList",
)


def _comment_image_urls(entry: dict[str, Any], limit: int = 4) -> list[str]:
    found: list[str] = []

    def add(value: Any, depth: int = 0) -> None:
        if len(found) >= limit or value is None or depth > 3:
            return
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return
            if raw.startswith(("{", "[")):
                try:
                    add(json.loads(raw), depth + 1)
                except (ValueError, TypeError):
                    return
                return
            if raw.startswith("//"):
                raw = "https:" + raw
            if raw.startswith(("http://", "https://")) and raw not in found:
                found.append(raw)
            return
        if isinstance(value, dict):
            for key in _COMMENT_IMAGE_DICT_KEYS:
                if key in value:
                    add(value.get(key), depth + 1)
                    if len(found) >= limit:
                        return
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                add(item, depth + 1)
                if len(found) >= limit:
                    return

    for key in _COMMENT_IMAGE_KEYS:
        if key in entry:
            add(entry.get(key))
            if len(found) >= limit:
                break
    return found


def _normalize_comments(raw: Any, platform: str = "") -> list[dict[str, Any]]:
    """Normalize comments to ``[{"author", "text", "likes"}]`` (max 10)."""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entry in raw:
        if len(result) >= 10:
            break
        flags: dict[str, Any] = {}
        images: list[str] = []
        if isinstance(entry, str):
            text = " ".join(entry.split())
            author = ""
            likes = 0
        elif isinstance(entry, dict):
            images = _comment_image_urls(entry)
            if entry.get("is_anchor"):
                flags["is_anchor"] = True
            if entry.get("is_reply"):
                flags["is_reply"] = True
                reply_to = _clean_str(entry.get("reply_to"))
                if reply_to:
                    flags["reply_to"] = reply_to
            user = entry.get("user") or entry.get("author") or entry.get("member")
            if isinstance(user, dict):
                author = _clean_str(
                    user.get("nickname")
                    or user.get("name")
                    or user.get("uname")
                    or user.get("screen_name")
                    or user.get("user_name")
                )
            else:
                author = _clean_str(user)
            if not author:
                author = _clean_str(
                    entry.get("author")
                    or entry.get("nickname")
                    or entry.get("username")
                    or entry.get("user_name")
                )
            text = _clean_str(
                entry.get("text")
                or entry.get("content")
                or entry.get("comment")
                or entry.get("message")
            )
            likes = (
                _clean_int(
                    entry.get("likes")
                    or entry.get("like_count")
                    or entry.get("likeCount")
                    or entry.get("liked_count")
                    or entry.get("digg_count")
                    or entry.get("up")
                )
                or 0
            )
        else:
            continue
        text = normalize_emoji_text(" ".join(text.split()), platform)
        if not text and not images:
            continue
        if len(text) > 200:
            text = truncate_clusters(text, 200)
        key = (author, text or (images[0] if images else ""))
        if key in seen:
            continue
        seen.add(key)
        item: dict[str, Any] = {"author": author, "text": text, "likes": int(likes)}
        if images:
            item["images"] = images
        item.update(flags)
        result.append(item)
    return result


def describe_media_badges(media: ParsedMedia) -> list[str]:
    """Short labels describing the media kinds contained in a result."""
    badges: list[str] = []
    video_count = len(media.videos)
    if video_count > 1:
        badges.append(f"视频×{video_count}")
    elif video_count == 1:
        badges.append("视频")
    image_count = sum(
        1 for item in media.image_list if item.url and not item.live_photo_url
    )
    if image_count:
        badges.append(f"图片×{image_count}")
    live_count = media.live_photo_count
    if live_count:
        badges.append(f"实况×{live_count}")
    if media.audio_url:
        badges.append("音频")
    if media.is_preview:
        badges.append("试听片段")
    if media.subtitles:
        badges.append(f"字幕×{len(media.subtitles)}")
    return badges


def media_to_dict(media: ParsedMedia) -> dict[str, Any]:
    """Serialize a ``ParsedMedia`` into a JSON-friendly dictionary."""
    images: list[Any] = []
    for item in media.image_list:
        if item.live_photo_url:
            images.append(
                {
                    "url": item.url,
                    "live_photo_url": item.live_photo_url,
                }
            )
        elif item.url:
            images.append(item.url)
    author = None
    if media.author is not None:
        author = {
            "nickname": media.author.nickname,
            "author_id": media.author.author_id,
            "avatar": media.author.avatar,
        }
    platform = media.platform or ""
    comments_out: list[dict[str, Any]] = []
    for entry in media.comments[:10]:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        if "text" in item:
            item["text"] = plain_emoji_text(str(item.get("text") or ""), platform)
        comments_out.append(item)
    return {
        "platform": media.platform,
        "video_id": media.video_id,
        "title": plain_emoji_text(media.title, platform),
        "desc": plain_emoji_text(media.desc, platform),
        "author": author,
        "video_url": media.video_url,
        "video_list": media.videos,
        "audio_url": media.audio_url,
        "cover_url": media.cover_url,
        "image_list": images,
        "image_count": len(media.image_list),
        "live_photo_count": media.live_photo_count,
        "subtitle_count": len(media.subtitles),
        "subtitles": media.subtitles[:30],
        "comments": comments_out,
        "comment_count": len(media.comments),
        "is_preview": media.is_preview,
        "full_duration": media.full_duration,
        "parsed_by": (media.raw or {}).get("parsed_by", ""),
    }


def normalize_media(data: dict[str, Any]) -> ParsedMedia:
    """Convert a raw ``data`` object from the API into a ``ParsedMedia``."""
    if not isinstance(data, dict):
        data = {}

    platform_name = _clean_str(data.get("platform"))
    title = normalize_emoji_text(_clean_str(data.get("title")), platform_name)
    desc = normalize_emoji_text(
        _clean_str(data.get("desc") or data.get("description") or data.get("content")),
        platform_name,
    )
    if not title and desc:
        title = desc

    video_list = _normalize_video_list(data.get("video_list"))
    video_url = _clean_url(data.get("video_url") or data.get("video"))
    if not video_url and video_list:
        video_url = video_list[0]
    if video_url and video_url not in video_list:
        video_list = [video_url, *video_list]

    return ParsedMedia(
        platform=_clean_str(data.get("platform")),
        video_id=_clean_str(data.get("video_id") or data.get("id")),
        title=title,
        desc=desc,
        video_url=video_url,
        video_list=video_list,
        audio_url=_clean_url(data.get("audio_url") or data.get("music_url")),
        cover_url=_clean_url(data.get("cover_url") or data.get("cover")),
        author=_normalize_author(data.get("author")),
        image_list=_normalize_images(data.get("image_list") or data.get("images")),
        subtitles=[
            item for item in (data.get("subtitles") or []) if isinstance(item, dict)
        ]
        if isinstance(data.get("subtitles"), list)
        else [],
        comments=_normalize_comments(
            data.get("comments")
            or data.get("hot_comments")
            or data.get("hotComments")
            or data.get("comment_list"),
            platform_name,
        ),
        is_preview=bool(data.get("is_preview", False)),
        full_duration=_clean_float(data.get("full_duration")),
        raw=data,
    )