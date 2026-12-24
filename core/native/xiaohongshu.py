"""Built-in Xiaohongshu parser (explore / discovery page initial state).

Robust against the several page shapes Xiaohongshu serves:
* ``noteData.data.noteData``            (share / discovery page)
* ``noteData.normalNotePreloadData``    (lightweight preload payload)
* ``note.noteDetailMap[id].note``       (desktop explore page)
* any nested note object with media    (deep scan fallback)

and tries several request strategies (share UA ``pc_share`` / ``app_share``,
desktop explore, iOS discovery) before giving up.
"""

from __future__ import annotations

import asyncio
import html as _html
import json
import re
from typing import Any
from urllib.parse import parse_qsl, parse_qs, unquote, urlencode, urlsplit, urlunsplit

from astrbot.api import logger

from ..emoji_compat import normalize_emoji_text
from ..models import AuthorInfo, ImageItem
from .base import (
    IOS_HEADER,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    extract_json_after,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "小红书"
BASE_URL = "https://www.xiaohongshu.com"
MEDIA_DOMAINS = ("xiaohongshu.com", "rednote.com", "xhscdn.com")
IMAGE_DOMAINS = ("xhscdn.com", "xiaohongshu.com", "rednote.com")
NOTE_DOMAINS = ("xiaohongshu.com", "rednote.com")
SHORT_LINK_DOMAINS = ("xhslink.com", "xhslink.cn")
# 请求头：移动端用 Android Chrome/Edge UA，PC 端用桌面 Chrome/Edge UA +
# Sec-CH-UA 客户端提示；小红书页面状态对这两套前端指纹最稳定。
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/142.0.0.0 Mobile Safari/537.36 Edg/142.0.0.0"
)
PC_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/142.0.0.0 Safari/537.36 Edg/142.0.0.0"
)
_ACCEPT_BASE = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept-Encoding": "gzip, deflate",
}
ANDROID_HEADERS = {"User-Agent": ANDROID_UA, **_ACCEPT_BASE}
PC_HEADERS = {
    "User-Agent": PC_UA,
    **_ACCEPT_BASE,
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
}
SHARE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 16; 2201123C Build/1450000) AppleWebKit/537.36"
        " (KHTML, like Gecko) Version/4.0 Chrome/121.0.6167.71 Safari/537.36 Mobile"
        " Safari/537.36 V1_AND_SQ_9.3.70_16410_YYB_D QQ/9.3.70.41925 AppId/537395443"
    ),
    **_ACCEPT_BASE,
}
# 分享页/移动详情页在多个网络环境下用手机 QQ 内置浏览器 UA 最稳定（实测优于纯 Chrome UA）。
DESKTOP_HEADERS = dict(PC_HEADERS)
_STATE_MARKERS = (
    "window.__INITIAL_STATE__",
    "window.__INITIAL_SSR_STATE__",
    "__INITIAL_STATE__",
)
_STATE_RE = re.compile(
    r"(?:window\.)?__INITIAL_(?:SSR_)?STATE__\s*=\s*(.*?)</script>", re.DOTALL
)
_STATE_LAST_ERROR = "小红书页面未找到笔记数据（链接可能已失效或需要登录 Cookie）"


def _decode_js_state(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip().rstrip(";").strip()
    if not text.startswith("{"):
        return None
    # JS expressions such as new Set([]) / new Map() are not valid JSON.
    text = re.sub(r"new\s+Set\s*\([^()]*\)", "[]", text)
    text = re.sub(r"new\s+Map\s*\([^()]*\)", "{}", text)
    # JS literals that are not valid JSON. Use word boundaries so text inside
    # note descriptions is not mangled.
    text = re.sub(r"(?<![\w\"'])undefined(?![\w\"'])", "null", text)
    text = re.sub(r"(?<![\w\"'])NaN(?![\w\"'])", "null", text)
    try:
        data = json.loads(text)
    except Exception:
        return None
    return data if isinstance(data, dict) and data else None


def _extract_state(html: str) -> dict[str, Any]:
    source = html or ""
    # 1) ``window.__INITIAL_STATE__ = {...}</script>``（含 SSR 形态）
    for match in _STATE_RE.finditer(source):
        data = _decode_js_state(match.group(1))
        if data is not None:
            return data
    # 2) Balanced-brace extraction tolerates trailing statements / no </script>.
    for marker in _STATE_MARKERS:
        data = extract_json_after(source, marker)
        if data:
            return data
    if "__INITIAL_STATE__" in source or "noteDetailMap" in source:
        raise NativeParseError("小红书笔记数据解析失败")
    raise NativeParseError(_STATE_LAST_ERROR)


_NOTE_HOST = r"(?:www\.)?(?:xiaohongshu\.com|rednote\.com)"
_NOTE_PATH_RE = re.compile(
    rf"{_NOTE_HOST}/(?:explore|search_result|discovery/item|note)/(?P<query>[0-9a-zA-Z]+(?:\?[A-Za-z0-9._%&+=/#@\-~]*)?)"
)
_NOTE_URL_RE = re.compile(
    rf"https?:(?:\\/\\/|//){_NOTE_HOST}(?:\\/|/)(?:explore|discovery/item|search_result|note)(?:\\/|/)[0-9a-zA-Z]+(?:\?[^\"'<>\s\\]*)?"
)
_PROFILE_PATH_RE = re.compile(
    rf"{_NOTE_HOST}/(?:user/profile|profile)/(?P<uid>[0-9a-zA-Z]+)"
)
# xhslink 短链（含新版 /o/<code>、/a/<code>、/m/<code> 形态）；截断中英文粘连的尾巴。
_SHORT_LINK_RE = re.compile(
    r"https?://(?:www\.)?xhslink\.(?:com|cn)/[A-Za-z0-9/_\-]+"
)
# 跳转页/HTML 中只要能找到 24 位笔记 ID（hex 或 alnum）即可拼回笔记地址。
_NOTE_ID_ANY_RE = re.compile(
    rf"{_NOTE_HOST}/(?:explore|discovery/item|search_result|note)/([0-9a-zA-Z]{{16,32}})"
)
_XSEC_TOKEN_RE = re.compile(r"xsec_token(?:=|%3D|\\u003d|:)\s*([A-Za-z0-9_\-%]{10,160})")
_CODECS = ("h264", "h265", "av1", "h266")


def is_profile_url(url: str) -> bool:
    """Return True for Xiaohongshu user-profile links (not parseable notes)."""
    text = _html_unescape(str(url or "")).replace("\\/", "/")
    return bool(host_matches(text, NOTE_DOMAINS) and _PROFILE_PATH_RE.search(text))


def matches(url: str) -> bool:
    return host_matches(
        url, ("xiaohongshu.com", "xhslink.com", "xhslink.cn", "rednote.com")
    )


_IMAGE_STRING_KEYS = (
    "urlDefault",
    "url",
    "urlSizeLarge",
    "urlPre",
    "urlPrefer",
    "urlPreferNormal",
    "urlSizeNormal",
)
_IMAGE_NESTED_KEYS = (
    "image",
    "cover",
    "firstFrame",
    "lastFrame",
    "thumbnail",
    "urlList",
    "infoList",
    "images",
)


def _image_url(img: Any, remove_wm: bool = True, _depth: int = 0) -> str:
    if img is None or _depth > 3:
        return ""
    if isinstance(img, str):
        value = img.strip()
        return value if value.startswith(("http://", "https://", "//")) else ""
    if isinstance(img, (list, tuple)):
        for item in img:
            found = _image_url(item, remove_wm, _depth + 1)
            if found:
                return found
        return ""
    if not isinstance(img, dict):
        return ""
    file_id = str(img.get("fileId") or img.get("file_id") or "")
    # fileId 拼接的是无水印原图；关闭去水印时改用平台默认（可能带水印）地址。
    if remove_wm and file_id and re.fullmatch(r"[A-Za-z0-9_/\-]+", file_id):
        return f"https://ci.xiaohongshu.com/{file_id}?imageView2/2/w/2160/format/jpg"
    for key in _IMAGE_STRING_KEYS:
        value = img.get(key)
        if isinstance(value, str) and value.startswith(("http://", "https://", "//")):
            return "https:" + value if value.startswith("//") else value
    for key in _IMAGE_NESTED_KEYS:
        value = img.get(key)
        if value is not None:
            found = _image_url(value, remove_wm, _depth + 1)
            if found:
                return found
    if file_id and re.fullmatch(r"[A-Za-z0-9_/\-]+", file_id):
        return f"https://ci.xiaohongshu.com/{file_id}?imageView2/2/w/2160/format/jpg"
    return ""


def _normalize_video_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if not url:
        return ""
    url = re.sub(r"^(?:http:)?//", "https://", url)
    if not url.startswith("http"):
        return ""
    if url.startswith("http://"):
        url = "https://" + url[7:]
    return url if host_matches(url, MEDIA_DOMAINS) else ""


def _add_stream_candidate(urls: list[str], value: Any) -> None:
    items = value if isinstance(value, list) else [value]
    for item in items:
        if isinstance(item, dict):
            # ``infoList`` / ``urlList`` entries from older payloads.
            for nested_key in ("url", "masterUrl", "backupUrl"):
                _add_stream_candidate(urls, item.get(nested_key))
            continue
        url = _normalize_video_url(item)
        if url and url not in urls:
            urls.append(url)


def _stream_candidates(stream: Any) -> list[str]:
    """Collect playable URLs in preference order (best h264 first)."""
    urls: list[str] = []
    if not isinstance(stream, dict):
        return urls
    for codec in _CODECS:
        variants = stream.get(codec)
        if not isinstance(variants, list):
            continue
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            for key in ("masterUrl", "backupUrls", "backupUrl", "url", "playUrl"):
                value = variant.get(key)
                if value is not None:
                    _add_stream_candidate(urls, value)
    # Some payloads carry a single masterUrl/url directly on the stream object.
    for key in ("masterUrl", "backupUrls", "backupUrl", "url", "playUrl"):
        value = stream.get(key)
        if value is not None:
            _add_stream_candidate(urls, value)
    return urls


def _stream_urls(stream: Any) -> list[str]:
    """Pick exactly one best playable URL, avoiding codec/CDN duplicates."""
    candidates = _stream_candidates(stream)
    return candidates[:1]


def _video_urls(note: dict[str, Any]) -> list[str]:
    """Return at most one playable video URL for a note.

    Xiaohongshu payloads usually repeat the same video under several codecs
    (h264/h265/av1), quality variants, mirror CDNs and ``originVideoKey``.
    Returning all of them made the sender post the same clip multiple times
    and occasionally hit a dead mirror; choose one deterministic best URL.
    """
    video = note.get("video")
    if not isinstance(video, dict):
        return []
    media = video.get("media")
    streams: list[Any] = []
    if isinstance(media, dict):
        streams.extend([media.get("stream"), media.get("video")])
    streams.extend([video.get("stream"), video.get("video")])
    seen_streams: list[int] = []
    for stream in streams:
        if not isinstance(stream, dict) or id(stream) in seen_streams:
            continue
        seen_streams.append(id(stream))
        candidates = _stream_candidates(stream)
        if candidates:
            return candidates[:1]
    consumer = video.get("consumer")
    key = consumer.get("originVideoKey") if isinstance(consumer, dict) else None
    if isinstance(key, str) and re.fullmatch(
        r"[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_.\-]+)*", key
    ):
        return [f"https://sns-video-hw.xhscdn.com/{key}"]
    return []


def _user_avatar(user: dict[str, Any]) -> str:
    avatar = user.get("avatar") or user.get("image") or user.get("avatarUrl")
    if isinstance(avatar, str):
        return avatar if avatar.startswith("http") else ""
    return ""


def _build_media(note: dict[str, Any], note_id: str, remove_wm: bool = True) -> Any:
    note_type = str(note.get("type") or "")
    title = str(note.get("title") or "").strip()
    desc = str(note.get("desc") or note.get("description") or "").strip()
    user = note.get("user") if isinstance(note.get("user"), dict) else {}
    nickname = str(
        user.get("nickname") or user.get("nickName") or user.get("nick_name") or ""
    ).strip()
    author_id = str(user.get("userId") or user.get("user_id") or user.get("id") or "").strip()
    avatar = _user_avatar(user)
    author = (
        AuthorInfo(nickname=nickname, author_id=author_id, avatar=avatar)
        if (nickname or author_id)
        else None
    )

    raw_images = (
        note.get("imageList")
        or note.get("imagesList")
        or note.get("image_list")
        or []
    )
    images: list[ImageItem] = []
    if isinstance(raw_images, list):
        for item in raw_images:
            if isinstance(item, str):
                still = _image_url(item, remove_wm)
                if still:
                    images.append(ImageItem(url=still))
                continue
            if not isinstance(item, dict):
                continue
            still = _image_url(item, remove_wm)
            live_url = ""
            if (item.get("livePhoto") or item.get("live_photo")) and isinstance(
                item.get("stream"), dict
            ):
                urls = _stream_urls(item.get("stream"))
                live_url = urls[0] if urls else ""
            if still or live_url:
                images.append(ImageItem(url=still, live_photo_url=live_url or None))

    video = note.get("video") if isinstance(note.get("video"), dict) else {}
    video_urls = _video_urls(note)
    videos: list[str] = []
    if note_type == "video" or video_urls:
        videos = video_urls
        cover = images[0].url if images and images[0].url else ""
        if not cover:
            cover = _image_url(note.get("cover"), remove_wm)
        if not cover and video:
            for key in ("image", "cover", "firstFrame", "thumbnail", "originCover"):
                cover = _image_url(video.get(key), remove_wm)
                if cover:
                    break
        if videos:
            # 封面只用于卡片/视频封面，不再作为单独图片重复发送。
            images = []
        cover = cover or None
    else:
        cover = images[0].url if images and images[0].url else ""
        if not cover:
            cover = _image_url(note.get("cover"), remove_wm)
        cover = cover or None

    if not videos and not images:
        raise NativeParseError("小红书笔记未包含可发送的媒体内容")
    media = make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=note_id,
        videos=videos,
        images=images,
        cover_url=cover,
        author=author,
        raw={"note_id": note_id, "type": note_type or ("video" if videos else "normal")},
    )
    timestamp = note.get("time") or note.get("createTime") or note.get("create_time")
    if isinstance(timestamp, (int, float, str)):
        try:
            ts = int(float(timestamp))
        except Exception:
            ts = 0
        if ts > 0:
            media.raw["timestamp"] = int(ts / 1000 if ts > 10**11 else ts)
    return media


def _looks_like_note(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return bool(
        isinstance(value.get("imageList"), list)
        or isinstance(value.get("imagesList"), list)
        or isinstance(value.get("video"), dict)
    )


def _normalize_user(note: dict[str, Any]) -> None:
    user = note.get("user")
    if isinstance(user, dict) and "nickName" in user and "nickname" not in user:
        user["nickname"] = user.get("nickName")


def _find_note_deep(payload: Any, note_id: str = "", _depth: int = 0) -> dict[str, Any] | None:
    """Breadth-first search for the first note-like dict with media."""
    if _depth > 6 or payload is None:
        return None
    if isinstance(payload, dict):
        if _looks_like_note(payload):
            nid = str(payload.get("noteId") or payload.get("id") or "")
            if not note_id or not nid or nid == note_id:
                return payload
        for value in payload.values():
            found = _find_note_deep(value, note_id, _depth + 1)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _find_note_deep(value, note_id, _depth + 1)
            if found is not None:
                return found
    return None


def _comment_id(item: dict[str, Any]) -> str:
    return str(
        item.get("id")
        or item.get("commentId")
        or item.get("comment_id")
        or item.get("cid")
        or ""
    ).strip()


def _normalize_comment_node(
    item: Any,
    text_limit: int = 400,
    is_reply: bool = False,
    reply_to: str = "",
) -> dict[str, Any] | None:
    """Normalize one raw comment node, keeping its id and nested replies."""
    if not isinstance(item, dict):
        return None
    raw_text = item.get("content") or item.get("text") or ""
    text = str(raw_text).replace("\r\n", "\n").replace("\r", "\n").strip("\n").rstrip()
    text = normalize_emoji_text(text, "小红书")
    if not text.strip():
        return None
    user = item.get("userInfo") or item.get("user_info") or item.get("user") or {}
    author = ""
    if isinstance(user, dict):
        author = str(
            user.get("nickname")
            or user.get("nickName")
            or user.get("name")
            or ""
        ).strip()
    likes = item.get("likeCount")
    if likes is None:
        likes = item.get("like_count")
    if likes is None:
        likes = item.get("likedCount")
    if likes is None:
        likes = item.get("likes")
    try:
        like_value = int(likes or 0)
    except (TypeError, ValueError):
        like_value = 0
    result: dict[str, Any] = {
        "author": author,
        "text": text[:text_limit],
        "likes": like_value,
    }
    cid = _comment_id(item)
    if cid:
        result["id"] = cid
    if is_reply:
        result["is_reply"] = True
        target = item.get("targetComment") or item.get("target_comment") or {}
        target_author = ""
        if isinstance(target, dict):
            target_user = target.get("userInfo") or target.get("user_info") or {}
            if isinstance(target_user, dict):
                target_author = str(target_user.get("nickname") or "").strip()
        resolved_reply_to = str(reply_to or target_author or "").strip()
        if resolved_reply_to:
            result["reply_to"] = resolved_reply_to
    replies: list[dict[str, Any]] = []
    for child in _raw_replies(item):
        norm_child = _normalize_comment_node(
            child, text_limit, is_reply=True, reply_to=author
        )
        if norm_child is not None:
            replies.append(norm_child)
    if replies:
        result["replies"] = replies
    return result


def _normalize_comment(
    item: Any, text_limit: int = 400
) -> dict[str, Any] | None:
    norm = _normalize_comment_node(item, text_limit)
    if norm is None:
        return None
    for key in ("replies", "is_reply", "reply_to"):
        norm.pop(key, None)
    return norm


def _raw_replies(item: Any) -> list[Any]:
    if not isinstance(item, dict):
        return []
    for key in ("subComments", "sub_comments", "replies"):
        nested = item.get(key)
        if isinstance(nested, list) and nested:
            return nested
    return []


def _find_comment_path(
    raw: Any, anchor_id: str, _depth: int = 0
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    """Return ``(anchor_item, parent_item_or_None)`` for ``anchor_id``."""
    if not anchor_id or not isinstance(raw, list) or _depth > 3:
        return None
    for item in raw:
        if not isinstance(item, dict):
            continue
        if _comment_id(item) == anchor_id:
            return item, None
        for key in ("subComments", "sub_comments", "replies"):
            nested = item.get(key)
            if not isinstance(nested, list) or not nested:
                continue
            found = _find_comment_path(nested, anchor_id, _depth + 1)
            if found is not None:
                anchor, inner_parent = found
                return anchor, inner_parent if inner_parent is not None else item
    return None


def _find_comment_by_id(
    raw: Any, anchor_id: str, _depth: int = 0
) -> dict[str, Any] | None:
    found = _find_comment_path(raw, anchor_id, _depth)
    return found[0] if found else None


def _normalize_comments(
    raw: Any, limit: int = 8, anchor_id: str = "", text_limit: int = 400
) -> list[dict[str, Any]]:
    """Flatten raw comments into card/summary rows.

    When ``anchor_id`` (shared-comment link) is given, the target comment is
    placed first and marked ``is_anchor``; its replies are expanded right after
    it (``is_reply`` + ``reply_to``) so the shared thread stays complete.
    """
    if not isinstance(raw, list):
        return []
    comments: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()

    def _append(norm: dict[str, Any] | None) -> None:
        if norm is None or len(comments) >= limit:
            return
        item = dict(norm)
        cid = str(item.pop("id", "") or "")
        if cid:
            if cid in seen_ids:
                return
            seen_ids.add(cid)
        key = (str(item.get("author") or ""), str(item.get("text") or ""))
        if key in seen_keys:
            return
        seen_keys.add(key)
        item.pop("replies", None)
        comments.append(item)

    anchor_item: dict[str, Any] | None = None
    parent_item: dict[str, Any] | None = None
    anchor_parent_author = ""
    if anchor_id:
        found = _find_comment_path(raw, anchor_id)
        if found is not None:
            anchor_item, parent_item = found
            if parent_item is not None:
                # Anchor is a nested reply: show its parent comment first so the
                # reply reads in context.
                parent_norm = _normalize_comment_node(parent_item, text_limit)
                _append(parent_norm)
                anchor_parent_author = str((parent_norm or {}).get("author") or "").strip()
            anchor_norm = _normalize_comment_node(
                anchor_item,
                text_limit,
                is_reply=parent_item is not None,
                reply_to=anchor_parent_author,
            )
            if anchor_norm is not None:
                anchor_norm["is_anchor"] = True
                anchor_replies = [
                    dict(reply) for reply in (anchor_norm.get("replies") or [])
                ]
                _append(anchor_norm)
                for reply in anchor_replies:
                    _append(reply)
            if parent_item is not None:
                for sibling in _raw_replies(parent_item):
                    if _comment_id(sibling) == anchor_id:
                        continue
                    _append(
                        _normalize_comment_node(
                            sibling,
                            text_limit,
                            is_reply=True,
                            reply_to=anchor_parent_author,
                        )
                    )
    for item in raw:
        if not isinstance(item, dict):
            continue
        if anchor_item is not None and item is anchor_item:
            continue
        _append(_normalize_comment_node(item, text_limit))
        if len(comments) >= limit:
            break
    return comments


_ANCHOR_QUERY_KEYS = (
    "comment_id",
    "commentId",
    "anchorCommentId",
    "anchor_comment_id",
    "top_comment_id",
    "topCommentId",
)


def _anchor_from_query(route: Any) -> str:
    if not isinstance(route, dict):
        return ""
    for key in _ANCHOR_QUERY_KEYS:
        value = str(route.get(key) or "").strip()
        if value:
            return value
    for key in ("originalUrl", "url", "href", "shareUrl"):
        raw = str(route.get(key) or "").strip()
        if not raw or "?" not in raw:
            continue
        try:
            query = parse_qs(urlsplit(raw).query)
        except Exception:
            continue
        for name in _ANCHOR_QUERY_KEYS:
            value = (query.get(name) or [""])[0].strip()
            if value:
                return value
    return ""


def _anchor_comment_id_from_state(state: dict[str, Any]) -> str:
    if not isinstance(state, dict):
        return ""
    candidates: list[Any] = []
    note_section = state.get("noteData")
    if isinstance(note_section, dict):
        candidates.append(note_section.get("routeQuery"))
        data = note_section.get("data")
        if isinstance(data, dict):
            candidates.append(data.get("routeQuery"))
    note_root = state.get("note")
    if isinstance(note_root, dict):
        candidates.append(note_root.get("routeQuery"))
        route = note_root.get("route")
        if isinstance(route, dict):
            candidates.append(route.get("query"))
            candidates.append(route.get("queryData"))
            candidates.append(route.get("params"))
    for candidate in candidates:
        value = _anchor_from_query(candidate)
        if value:
            return value
    return ""


def _comment_lists_from_state(state: dict[str, Any], note_id: str = "") -> list[list[Any]]:
    """Collect every SSR comment list a Xiaohongshu page may carry."""
    lists: list[list[Any]] = []

    def add(raw: Any) -> None:
        if isinstance(raw, dict):
            raw = raw.get("list") or raw.get("comments")
        if isinstance(raw, list) and raw and raw not in lists:
            lists.append(raw)

    note_section = state.get("noteData")
    if isinstance(note_section, dict):
        data = note_section.get("data") if isinstance(note_section.get("data"), dict) else {}
        comment_data = data.get("commentData") if isinstance(data, dict) else None
        if isinstance(comment_data, dict):
            add(comment_data.get("comments"))
            add(comment_data.get("list"))
        if isinstance(data, dict):
            note_data = data.get("noteData") if isinstance(data.get("noteData"), dict) else {}
            add(note_data.get("comments"))
            add(data.get("comments"))
    note_root = state.get("note")
    if isinstance(note_root, dict):
        add(note_root.get("comments"))
        note_map = note_root.get("noteDetailMap")
        if isinstance(note_map, dict):
            ordered: list[Any] = []
            if note_id and isinstance(note_map.get(note_id), dict):
                ordered.append(note_map[note_id])
            for key, value in note_map.items():
                if isinstance(value, dict) and (not note_id or key != note_id):
                    ordered.append(value)
            for entry in ordered:
                # Explore SSR keeps comments beside the note (entry["comments"]),
                # not inside entry["note"].
                add(entry.get("comments"))
                note = entry.get("note")
                if isinstance(note, dict):
                    add(note.get("comments"))
    return lists


def _comments_from_state(
    state: dict[str, Any], limit: int = 8, anchor_id: str = "", note_id: str = ""
) -> list[dict[str, Any]]:
    """Extract SSR comments, preferring the list that contains the shared anchor."""
    anchor_id = str(anchor_id or _anchor_comment_id_from_state(state) or "").strip()
    best: list[dict[str, Any]] = []
    best_score = (-1, -1)
    for raw in _comment_lists_from_state(state, note_id):
        found = _normalize_comments(raw, limit, anchor_id=anchor_id)
        if not found:
            continue
        has_anchor = any(item.get("is_anchor") for item in found)
        score = (1 if has_anchor else 0, len(found))
        if score > best_score:
            best, best_score = found, score
        if has_anchor:
            break
    return best


def _note_from_state(state: dict[str, Any], note_id: str) -> dict[str, Any] | None:
    # 1) discovery/share page: noteData.data.noteData
    note_section = state.get("noteData")
    if isinstance(note_section, dict):
        data = note_section.get("data") if isinstance(note_section.get("data"), dict) else {}
        raw_note = data.get("noteData") if isinstance(data.get("noteData"), dict) else None
        if _looks_like_note(raw_note):
            _normalize_user(raw_note)
            return raw_note
        if _looks_like_note(data):
            _normalize_user(data)
            return data
        preload = note_section.get("normalNotePreloadData")
        if isinstance(preload, dict):
            images = preload.get("imagesList") or preload.get("imageList") or []
            if images:
                fake_note = {
                    "noteId": note_id,
                    "type": "normal",
                    "title": preload.get("title") or "",
                    "desc": preload.get("desc") or "",
                    "imageList": images,
                    "user": preload.get("user") if isinstance(preload.get("user"), dict) else {},
                }
                return fake_note
    # 2) explore page: note.noteDetailMap[note_id].note
    note_map = (state.get("note") or {}).get("noteDetailMap") if isinstance(state.get("note"), dict) else None
    if isinstance(note_map, dict):
        entry = note_map.get(note_id) if note_id else None
        if not isinstance(entry, dict):
            for value in note_map.values():
                if isinstance(value, dict):
                    entry = value
                    break
        if isinstance(entry, dict):
            candidate = entry.get("note") if isinstance(entry.get("note"), dict) else entry
            if _looks_like_note(candidate):
                if not candidate.get("type"):
                    candidate["type"] = "video" if candidate.get("video") else "normal"
                _normalize_user(candidate)
                return candidate
    # 3) deep scan of the whole state
    candidate = _find_note_deep(state, note_id)
    if candidate is not None:
        _normalize_user(candidate)
        return candidate
    return None


async def _fetch_html(
    client: NativeHttpClient,
    url: str,
    headers: dict[str, str],
    use_cookie: bool = True,
) -> str:
    """Fetch a note page with one retry for transient network errors."""
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            html, _final = await client.get_text(
                url, headers=headers, use_cookie=use_cookie
            )
            return html
        except Exception as exc:
            last_exc = exc
            if attempt == 0:
                await asyncio.sleep(0.4)
    assert last_exc is not None
    raise last_exc


def _media_from_meta(html: str, note_id: str) -> Any | None:
    """Last-resort extraction from OpenGraph/Twitter meta tags on share pages."""
    source = html or ""
    title = (
        meta_content(source, "og:title") or meta_content(source, "twitter:title") or ""
    ).strip()
    desc = (
        meta_content(source, "og:description") or meta_content(source, "description") or ""
    ).strip()
    image = (
        meta_content(source, "og:image") or meta_content(source, "twitter:image") or ""
    ).strip()
    if not image.startswith(("http://", "https://")):
        alt = re.search(
            r'<meta[^>]+(?:itemprop|property)=["\'](?:image|og:image:secure_url)["\'][^>]+content=["\'](https?://[^"\']+)',
            source,
            re.I,
        )
        image = alt.group(1) if alt else ""
    if not image.startswith(("http://", "https://")):
        return None
    # 排除通用落地页 / 验证页：标题与图片都必须像笔记内容。
    normalized = title.strip(" -|·_")
    generic_tac = ("小红书", "你的生活指南", "你的生活兴趣社区", "登录", "安全验证")
    if normalized in generic_tac or "验证" in normalized:
        title = ""
    if not title and not desc:
        return None
    lowered = image.lower()
    if any(tag in lowered for tag in ("logo", "fe-static", "favicon", "avatar")):
        return None
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=note_id,
        images=[ImageItem(url=image)],
        cover_url=image,
        raw={"note_id": note_id, "source": "meta"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    candidate = _html_unescape(str(url or "").strip())
    if host_matches(candidate, SHORT_LINK_DOMAINS):
        # 去掉分享文案里可能粘连在短链后的中文/标点。
        short_match = _SHORT_LINK_RE.match(candidate)
        if short_match:
            candidate = short_match.group(0)
        resolved = await _resolve_short_link(client, candidate)
        if _NOTE_PATH_RE.search(resolved or ""):
            candidate = resolved
        elif host_matches(resolved or "", NOTE_DOMAINS):
            candidate = resolved
        else:
            # 短链未能跳转（网络/代理异常或被风控）时给出可重试的明确原因，
            # 避免误报为「未识别的小红书链接」。
            raise NativeParseError("小红书短链接解析失败（请检查网络/代理或稍后重试）")

    candidate = _html_unescape(candidate)
    match = _NOTE_PATH_RE.search(candidate)
    if not match:
        if host_matches(candidate, NOTE_DOMAINS):
            if is_profile_url(candidate) or "/user/profile" in candidate:
                raise NativeUnsupportedError(
                    "这是小红书用户主页链接，请分享具体笔记或评论的链接"
                )
            raise NativeParseError("无法从链接中识别小红书笔记 ID")
        raise NativeUnsupportedError("未识别的小红书链接")
    query = match.group("query")
    note_id = query.split("?", 1)[0]
    params = parse_qs(query.split("?", 1)[1]) if "?" in query else {}
    token = (params.get("xsec_token") or [""])[0]
    xsec_source = (params.get("xsec_source") or [""])[0]
    anchor_comment_id = ""
    for key in _ANCHOR_QUERY_KEYS:
        value = (params.get(key) or [""])[0].strip()
        if value:
            anchor_comment_id = value
            break

    # 1) 原移动 discovery 分享页（保留全部查询参数，手机 QQ UA，无 Cookie）——最稳定
    # 2) 带 xsec_token 的分享页（app_share / 原始来源 / pc_share / pc_feed，QQ UA）
    # 3) iOS 分享页
    # 4) 桌面 explore 页（PC UA，由 discovery/item 改写并保留查询参数）
    # 5) Android Chrome UA 分享页 & 无 token 页面
    # 6) 若配置了 Cookie，再带上 Cookie 重试主要路径（部分笔记需要登录态）
    original_page_url = _clean_share_url(candidate)
    preferred_page_url = _preferred_note_url(original_page_url)
    has_cookie = bool(getattr(client.settings, "platform_cookies", None))
    # (name, page_url, headers, use_cookie)
    attempts: list[tuple[str, str, dict[str, str], bool]] = []

    def add_attempt(
        name: str, page_url: str, headers: dict[str, str], use_cookie: bool
    ) -> None:
        if any(
            existing[1] == page_url and existing[3] == use_cookie
            for existing in attempts
        ):
            return
        attempts.append((name, page_url, headers, use_cookie))

    add_attempt("discovery-original", original_page_url, dict(SHARE_HEADERS), False)

    def build_query(source: str) -> str:
        # Keep the shared-comment anchor in every URL variant: without it the
        # server renders only the note and no comment thread.
        fields: dict[str, str] = {"xsec_token": token, "xsec_source": source}
        if anchor_comment_id:
            fields["comment_id"] = anchor_comment_id
        return urlencode(fields)

    if token:
        for source in dict.fromkeys([xsec_source, "app_share", "pc_share", "pc_feed"]):
            if not source:
                continue
            add_attempt(
                f"discovery-qq-{source}",
                f"{BASE_URL}/discovery/item/{note_id}?{build_query(source)}",
                dict(SHARE_HEADERS),
                False,
            )
        add_attempt(
            "discovery-ios",
            f"{BASE_URL}/discovery/item/{note_id}?{build_query('app_share')}",
            {**IOS_HEADER, "Referer": f"{BASE_URL}/"},
            False,
        )
        add_attempt(
            "explore-pc-token",
            f"{BASE_URL}/explore/{note_id}?{build_query(xsec_source or 'pc_share')}",
            dict(PC_HEADERS),
            False,
        )
    add_attempt("explore-pc", preferred_page_url, dict(PC_HEADERS), False)
    if token:
        add_attempt(
            "discovery-android",
            f"{BASE_URL}/discovery/item/{note_id}?{build_query('app_share')}",
            dict(ANDROID_HEADERS),
            False,
        )
    if has_cookie:
        add_attempt("discovery-original-cookie", original_page_url, dict(SHARE_HEADERS), True)
        add_attempt("explore-pc-cookie", preferred_page_url, dict(PC_HEADERS), True)
        if token:
            add_attempt(
                "discovery-qq-app_share-cookie",
                f"{BASE_URL}/discovery/item/{note_id}?{build_query('app_share')}",
                dict(SHARE_HEADERS),
                True,
            )
    if original_page_url != preferred_page_url:
        add_attempt(
            "discovery-mobile-android",
            original_page_url,
            dict(ANDROID_HEADERS),
            False,
        )
    add_attempt(
        "discovery-plain",
        f"{BASE_URL}/discovery/item/{note_id}",
        dict(SHARE_HEADERS),
        False,
    )
    add_attempt(
        "explore-plain", f"{BASE_URL}/explore/{note_id}", dict(PC_HEADERS), False
    )
    if has_cookie:
        add_attempt(
            "explore-plain-cookie",
            f"{BASE_URL}/explore/{note_id}",
            dict(PC_HEADERS),
            True,
        )

    last_error: NativeParseError | None = None
    meta_fallback: Any | None = None
    tried: set[tuple[str, bool]] = set()
    for name, page_url, headers, use_cookie in attempts:
        key = (page_url, use_cookie)
        if key in tried:
            continue
        tried.add(key)
        try:
            html = await _fetch_html(client, page_url, headers, use_cookie)
        except Exception as exc:  # network failure
            last_error = NativeParseError(f"请求小红书笔记页面失败：{exc}")
            logger.debug("小红书 %s 页面请求失败：%s", name, exc)
            continue
        state: dict[str, Any] | None = None
        try:
            state = _extract_state(html)
        except NativeParseError as exc:
            last_error = exc
            logger.debug("小红书 %s 页面状态提取失败：%s", name, exc.message)
        if state is not None:
            note = _note_from_state(state, note_id)
            if note is not None:
                try:
                    media = _build_media(note, note_id, client.settings.remove_watermark)
                    active_anchor = anchor_comment_id or _anchor_comment_id_from_state(state)
                    if not media.comments:
                        media.comments = _comments_from_state(
                            state, limit=10, anchor_id=active_anchor, note_id=note_id
                        )
                    if active_anchor:
                        media.raw["anchor_comment_id"] = active_anchor
                        anchor_row = next(
                            (
                                item
                                for item in media.comments
                                if isinstance(item, dict) and item.get("is_anchor")
                            ),
                            None,
                        )
                        if anchor_row is not None:
                            media.raw["anchor_comment"] = anchor_row
                        else:
                            media.raw["anchor_comment_missing"] = True
                    return media
                except NativeParseError as exc:
                    last_error = exc
                    logger.debug("小红书 %s 页面媒体构建失败：%s", name, exc.message)
            else:
                last_error = NativeParseError("小红书笔记数据为空或需要登录 Cookie")
                logger.debug("小红书 %s 页面未包含笔记数据", name)
        # 页面没有可用状态数据时，记录 OpenGraph / meta 结果作为最后兜底，但先继续尝试
        # 其他路径寻找完整笔记数据，避免卡片链接只输出一张封面。
        meta_media = _media_from_meta(html, note_id)
        if meta_media is not None:
            if meta_fallback is None or (
                not meta_fallback.desc and bool(meta_media.desc)
            ):
                meta_fallback = meta_media
            # 从 HTML 中尝试回收带 token 的笔记链接，补充后续尝试。
            recovered = _extract_note_url_from_text(html)
            if recovered and note_id in recovered:
                recovered_clean = _clean_share_url(recovered)
                for headers_variant in (dict(SHARE_HEADERS), dict(PC_HEADERS)):
                    if not any(
                        item[1] == recovered_clean and item[3] is use_cookie
                        for item in attempts
                    ):
                        attempts.append(
                            (
                                f"{name}-recovered",
                                recovered_clean,
                                headers_variant,
                                use_cookie,
                            )
                        )
                        break
    if meta_fallback is not None:
        if anchor_comment_id:
            meta_fallback.raw["anchor_comment_id"] = anchor_comment_id
            meta_fallback.raw["anchor_comment_missing"] = True
        logger.debug("小红书笔记通过 meta 兜底提取成功（%s）", meta_fallback.raw.get("source"))
        return meta_fallback
    raise last_error or NativeParseError("小红书笔记解析失败")


def _html_unescape(value: str) -> str:
    text = str(value or "")
    if "&amp;" in text or "&#" in text:
        text = _html.unescape(text)
    return text.replace("\\/", "/")


def _extract_note_url_from_text(raw: str) -> str:
    text = str(raw or "")
    if not text:
        return ""
    for candidate in (text, _html_unescape(text), text.replace("\\/", "/")):
        m = _NOTE_URL_RE.search(candidate)
        if m:
            return _html_unescape(m.group(0).replace("\\/", "/"))
        m2 = _NOTE_PATH_RE.search(candidate)
        if m2:
            path = re.sub(r"^.*?(?:xiaohongshu|rednote)\.com/", "", m2.group(0), count=1)
            return f"{BASE_URL}/{path}"
        m3 = _NOTE_ID_ANY_RE.search(candidate)
        if m3:
            url = f"{BASE_URL}/explore/{m3.group(1)}"
            token = _XSEC_TOKEN_RE.search(candidate)
            if token:
                url += f"?xsec_token={token.group(1)}&xsec_source=pc_share"
            return url
    return ""


async def _resolve_short_link(client: NativeHttpClient, url: str) -> str:
    """Resolve an xhslink short URL, covering header redirects *and* JS/HTML jumps.

    Tries several user agents because xhslink occasionally only answers 3xx to
    specific clients; returns the original URL when every strategy fails.
    """
    # 1) 首选：直接 GET 不跟随跳转，读取 3xx 的 Location。
    try:
        response = await client.get(
            url, headers=ANDROID_HEADERS, allow_redirects=False, use_cookie=False
        )
        location = str(response.headers.get("location") or "").strip()
        if location:
            location = _html_unescape(unquote(location))
            if location.startswith("//"):
                location = "https:" + location
            if _NOTE_PATH_RE.search(location) or host_matches(
                location, ("xiaohongshu.com", "rednote.com")
            ):
                return location
    except Exception:
        pass
    variants: list[tuple[dict[str, str], bool]] = []
    for use_cookie in (False, True):
        for headers in (ANDROID_HEADERS, PC_HEADERS, IOS_HEADER, {}):
            item = (headers, use_cookie)
            if item not in variants:
                variants.append(item)
    last_landed = ""
    for headers, use_cookie in variants:
        try:
            final = await client.resolve_redirect(
                url, headers=headers, use_cookie=use_cookie
            )
        except Exception:
            final = url
        if _NOTE_PATH_RE.search(final or ""):
            return final
        # Some short links answer 200 with a JS/meta redirect page instead of 3xx.
        try:
            html, landed = await client.get_text(
                url, headers=headers, use_cookie=use_cookie
            )
        except Exception:
            html, landed = "", final
        last_landed = landed or final or last_landed
        for source in (landed, html):
            if not source:
                continue
            if _NOTE_PATH_RE.search(source) or _NOTE_ID_ANY_RE.search(
                _html_unescape(source).replace("\\/", "/")
            ):
                found = _extract_note_url_from_text(source)
                if found:
                    return found
        if final and host_matches(final, NOTE_DOMAINS):
            return final
    return last_landed or url


def _clean_share_url(url: str) -> str:
    """清理移动分享链接中的来源参数（仅移除 source / xhsshare，保留 xsec_token 等）。"""
    url = _html_unescape(str(url or "").strip())
    if "/discovery/item" not in url:
        return url
    try:
        parts = urlsplit(url)
    except Exception:
        return url
    pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in {"source", "xhsshare"}
    ]
    return urlunsplit(
        (
            parts.scheme or "https",
            parts.netloc,
            parts.path,
            urlencode(pairs, doseq=True),
            parts.fragment,
        )
    )


def _preferred_note_url(url: str) -> str:
    """把移动端 /discovery/item/{id} 改写为桌面端 /explore/{id}，完整保留查询参数。"""
    try:
        parts = urlsplit(url)
    except Exception:
        return url
    match = re.fullmatch(r"/discovery/item/([^/]+?)/?", parts.path or "")
    if not match:
        return url
    return urlunsplit(
        (
            parts.scheme or "https",
            parts.netloc,
            f"/explore/{match.group(1)}",
            parts.query,
            parts.fragment,
        )
    )


def extract_note_id(url: str) -> str:
    match = _NOTE_PATH_RE.search(url or "")
    if not match:
        return ""
    return match.group("query").split("?", 1)[0]