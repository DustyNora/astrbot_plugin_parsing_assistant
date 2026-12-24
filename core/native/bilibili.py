"""Built-in Bilibili parser (video / dynamic / opus / read / live)."""

from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from astrbot.api import logger

from ..emoji_compat import normalize_emoji_text, register_official_emoji
from ..models import AuthorInfo, ImageItem, ParsedMedia, truncate_clusters
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    collect_image_urls,
    extract_html_content,
    extract_html_image_urls,
    extract_json_after,
    host_matches,
    make_media,
    to_int,
)

PLATFORM = "哔哩哔哩"
VIEW_API = "https://api.bilibili.com/x/web-interface/view"
PLAYURL_API = "https://api.bilibili.com/x/player/playurl"
REPLY_API = "https://api.bilibili.com/x/v2/reply"
REPLY_REPLY_API = "https://api.bilibili.com/x/v2/reply/reply"
# 清晰度上限 -> (qn, dash 最大高度)；自动沿用 720P 优先 AVC 的旧策略。
_QUALITY_QN = {"自动": "64", "1080P": "80", "720P": "64", "480P": "32", "360P": "16"}
_QUALITY_HEIGHT = {"自动": 0, "1080P": 1080, "720P": 720, "480P": 480, "360P": 360}
DYNAMIC_DETAIL_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail"
OPUS_DETAIL_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/opus/detail"
ARTICLE_VIEW_API = "https://api.bilibili.com/x/article/view"
ARTICLE_INFO_API = "https://api.bilibili.com/x/article/viewinfo"
LIVE_INFO_API = "https://api.live.bilibili.com/room/v1/Room/get_info"
LIVE_PLAY_API = "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo"
LIVE_MASTER_API = "https://api.live.bilibili.com/live_user/v1/Master/info"

_BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_AV_RE = re.compile(r"(?:^|/|av)(\d{6,})", re.I)
_PAGE_RE = re.compile(r"[?&]p=(\d{1,3})")
_OPUS_RE = re.compile(r"bilibili\.com/opus/(\d+)", re.I)
_DYNAMIC_RE = re.compile(r"(?:t\.bilibili\.com|bilibili\.com/dynamic)/(\d+)", re.I)
_READ_RE = re.compile(r"bilibili\.com/read/(?:cv|article)?(\d+)", re.I)
_LIVE_RE = re.compile(r"live\.bilibili\.com/(?:h5/)?(\d+)", re.I)
_IMAGE_DOMAINS = ("hdslb.com", "biliimg.com", "bilibili.com")


def matches(url: str) -> bool:
    return host_matches(url, ("bilibili.com", "b23.tv", "bili2233.cn"))


def _norm_pic(url: Any) -> str | None:
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith(("http://", "https://")):
        return url
    return None


def _media_headers(referer: str = "https://www.bilibili.com/") -> dict[str, str]:
    return {
        "User-Agent": DEFAULT_UA,
        "Referer": referer,
        "Origin": referer.rstrip("/"),
        "Accept": "application/json, text/plain, */*",
    }


async def _warm_session(client: NativeHttpClient, force: bool = False) -> None:
    """Warm cookies once per HTTP client; repeated parses skip this request."""
    if client.state.get("bilibili_warm") and not force:
        return
    lock = client.lock("bilibili_warm")
    async with lock:
        if client.state.get("bilibili_warm") and not force:
            return
        try:
            await client.get(
                "https://www.bilibili.com/",
                headers={"User-Agent": DEFAULT_UA, "Accept": "text/html,*/*;q=0.8"},
            )
            client.state["bilibili_warm"] = True
        except Exception as exc:
            logger.debug("Bilibili 预热会话失败：%s", exc)


async def _api_json(
    client: NativeHttpClient,
    url: str,
    params: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    req_headers = headers or _media_headers()
    for attempt in range(2):
        response = await client.get(url, headers=req_headers, params=params)
        if response.status_code == 412 and attempt == 0:
            await _warm_session(client, force=True)
            continue
        if response.status_code >= 400:
            raise NativeParseError(f"B站接口请求失败（HTTP {response.status_code}）")
        try:
            payload = response.json()
        except Exception as exc:
            raise NativeParseError("B站接口返回了无法解析的内容") from exc
        if not isinstance(payload, dict):
            raise NativeParseError("B站接口返回数据异常")
        code = payload.get("code")
        if code != 0:
            message = str(payload.get("message") or "解析失败")
            raise NativeParseError(f"B站解析失败：{message}（code={code}）")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise NativeParseError("B站接口未返回数据")
        return data
    raise NativeParseError("B站接口触发风控，请稍后重试或配置解析服务")


def _select_durl(data: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    durl = data.get("durl")
    if isinstance(durl, list) and durl:
        first = durl[0] if isinstance(durl[0], dict) else {}
        for key in ("url", "backup_url", "backupUrl"):
            value = first.get(key)
            items = value if isinstance(value, list) else [value]
            for item in items:
                if isinstance(item, str) and item.startswith("http") and item not in urls:
                    urls.append(item)
    return urls


def _select_dash(data: dict[str, Any], max_height: int = 0) -> list[str]:
    dash = data.get("dash")
    if not isinstance(dash, dict):
        return []
    videos = dash.get("video")
    if not isinstance(videos, list):
        return []
    limit = max_height if max_height and max_height > 0 else 720
    candidates: list[dict[str, Any]] = []
    for stream in videos:
        if not isinstance(stream, dict):
            continue
        height = to_int(stream.get("height"))
        url = stream.get("baseUrl") or stream.get("base_url")
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        if 0 < height <= limit:
            candidates.append(stream)
    if not candidates:
        candidates = [
            s
            for s in videos
            if isinstance(s, dict) and (s.get("baseUrl") or s.get("base_url"))
        ]
    if not candidates:
        return []
    candidates.sort(
        key=lambda s: (
            to_int(s.get("height")),
            0 if to_int(s.get("codecid")) == 7 else 1,
            to_int(s.get("bandwidth")),
        ),
        reverse=True,
    )
    best = candidates[0]
    urls: list[str] = []
    for key in ("baseUrl", "base_url"):
        value = best.get(key)
        if isinstance(value, str) and value.startswith("http") and value not in urls:
            urls.append(value)
    for key in ("backupUrl", "backup_url"):
        value = best.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and item.startswith("http") and item not in urls:
                    urls.append(item)
    return urls


async def _fetch_play_urls(
    client: NativeHttpClient, bvid: str, cid: int, quality: str = "自动"
) -> list[str]:
    qn = _QUALITY_QN.get(quality, "64")
    max_height = _QUALITY_HEIGHT.get(quality, 0)
    base_params = {"bvid": bvid, "cid": cid, "qn": qn, "fnval": "0", "fnver": "0"}
    attempts = [
        {**base_params, "platform": "html5", "high_quality": "1", "fourk": "1"},
        base_params,
    ]
    last_error: Exception | None = None
    for params in attempts:
        try:
            data = await _api_json(client, PLAYURL_API, params)
        except NativeParseError as exc:
            last_error = exc
            continue
        urls = _select_durl(data) or _select_dash(data, max_height=max_height)
        if urls:
            return urls
    if last_error:
        raise last_error
    raise NativeParseError("B站未返回可用的视频播放地址")


async def _fetch_play_and_replies(
    client: NativeHttpClient,
    bvid: str,
    cid: int,
    aid: str,
    *,
    quality: str = "自动",
    comment_limit: int = 8,
    anchor: dict[str, str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Fetch play URLs and hot replies concurrently.

    Both only depend on the ``view`` result, so they share one network round
    trip instead of two.  Play URL errors keep their original semantics (the
    first exception is re-raised); comment failures stay best-effort.
    """
    play_task = asyncio.ensure_future(
        _fetch_play_urls(client, bvid, cid, quality=quality)
    )
    reply_task = asyncio.ensure_future(
        _fetch_hot_replies(client, aid, 1, comment_limit, anchor=anchor)
    )
    try:
        urls, comments = await asyncio.gather(play_task, reply_task, return_exceptions=True)
    except BaseException:
        for task in (play_task, reply_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(play_task, reply_task, return_exceptions=True)
        raise
    if isinstance(urls, BaseException):
        raise urls
    if isinstance(comments, BaseException):
        if isinstance(comments, asyncio.CancelledError):
            raise comments
        comments = []
    return urls, comments


# Shared-comment links look like
#   https://www.bilibili.com/video/BV1xx?comment_on=1&comment_root_id=111#reply111
#   https://www.bilibili.com/video/BV1xx?comment_root_id=111&comment_secondary_id=222#reply222
#   https://t.bilibili.com/123456?comment_on=1&comment_root_id=111
_COMMENT_QUERY_KEYS = (
    "comment_root_id",
    "comment_secondary_id",
    "comment_id",
    "share_comment_id",
    "reply_id",
    "root_id",
)


def comment_anchor_from_url(url: str) -> dict[str, str]:
    """Extract shared-comment identifiers from a Bilibili link."""
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return {}
    query = parse_qs(parsed.query or "")

    def pick(keys: tuple[str, ...]) -> str:
        for key in keys:
            for value in query.get(key, []):
                text = str(value).strip()
                if text.isdigit() and text != "0":
                    return text
        return ""

    root = pick(("comment_root_id", "root_id"))
    secondary = pick(("comment_secondary_id",))
    comment_id = pick(("comment_id", "share_comment_id", "reply_id"))
    fragment = ""
    match = re.search(r"reply(\d{6,})", parsed.fragment or "")
    if match:
        fragment = match.group(1)
    target = secondary or comment_id or fragment or root
    if not target and not root:
        return {}
    return {"root": root or target, "target": target or root}


def _bili_comment_text(content: dict[str, Any]) -> str:
    """Comment text with official emote artwork tokens registered."""
    raw = str(content.get("message") or "").replace("\r\n", "\n").strip()
    if not raw:
        return ""
    emote_map = content.get("emote")
    if isinstance(emote_map, dict):
        for name, meta in emote_map.items():
            if not isinstance(meta, dict):
                continue
            url = _norm_pic(meta.get("url"))
            if not url and isinstance(meta.get("icon"), dict):
                url = _norm_pic(meta["icon"].get("url"))
            token = register_official_emoji(PLATFORM, str(name), url or "")
            if token and name and str(name) in raw:
                raw = raw.replace(str(name), token)
    return normalize_emoji_text(raw, PLATFORM)


def _bili_comment_entry(
    item: dict[str, Any],
    *,
    is_anchor: bool = False,
    is_reply: bool = False,
    reply_to: str = "",
    limit: int = 200,
) -> dict[str, Any] | None:
    member = item.get("member") if isinstance(item.get("member"), dict) else {}
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    text = _bili_comment_text(content)
    # Comments can carry pictures (``content.pictures[].img_src``) with or
    # without text; keep them so cards/summaries can surface the images.
    pictures: list[str] = []
    raw_pictures = collect_image_urls(
        content.get("pictures"),
        content.get("picture"),
        content.get("images"),
        limit=8,
    )
    raw_pictures.extend(
        extract_html_image_urls(str(content.get("message") or ""))
    )
    for candidate in raw_pictures:
        url = _norm_pic(candidate)
        if not url or not host_matches(url, _IMAGE_DOMAINS):
            continue
        if url.startswith("http://"):
            url = "https://" + url[len("http://") :]
        if url not in pictures:
            pictures.append(url)
        if len(pictures) >= 4:
            break
    if not text and not pictures:
        return None
    if len(text) > limit:
        text = truncate_clusters(text, limit)
    entry: dict[str, Any] = {
        "author": str(member.get("uname") or "").strip(),
        "text": text,
        "likes": to_int(item.get("like")),
    }
    if pictures:
        entry["images"] = pictures
    if is_anchor:
        entry["is_anchor"] = True
    if is_reply:
        entry["is_reply"] = True
        if reply_to:
            entry["reply_to"] = reply_to
    return entry


def _reply_rpid(item: dict[str, Any]) -> str:
    return str(item.get("rpid_str") or item.get("rpid") or "").strip()


def _reply_uname(item: dict[str, Any]) -> str:
    member = item.get("member") if isinstance(item.get("member"), dict) else {}
    return str(member.get("uname") or "").strip()


async def _fetch_anchor_replies(
    client: NativeHttpClient,
    oid: str,
    oid_type: int,
    anchor: dict[str, str],
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch the shared comment (anchor) plus its thread via reply/reply API."""
    root_id = str(anchor.get("root") or "").strip()
    target = str(anchor.get("target") or root_id).strip()
    if not root_id.isdigit() or root_id == "0":
        return [], False
    try:
        data = await _api_json(
            client,
            REPLY_REPLY_API,
            {
                "type": oid_type,
                "oid": oid,
                "root": root_id,
                "ps": max(10, min(20, limit + 10)),
                "pn": 1,
            },
            headers=_media_headers(),
        )
    except Exception as exc:
        logger.debug("B站分享评论获取失败：%s", exc)
        return [], False
    root = data.get("root") if isinstance(data.get("root"), dict) else None
    sub_items = [it for it in (data.get("replies") or []) if isinstance(it, dict)]
    if root is None and not sub_items:
        return [], False
    root_rpid = _reply_rpid(root) if root is not None else root_id
    root_is_anchor = bool(root is not None and root_rpid == target)
    authors: dict[str, str] = {}
    if root is not None:
        authors[root_rpid] = _reply_uname(root)
    for sub in sub_items:
        authors[_reply_rpid(sub)] = _reply_uname(sub)
    root_author = authors.get(root_rpid, "")
    comments: list[dict[str, Any]] = []
    if root is not None:
        entry = _bili_comment_entry(root, is_anchor=root_is_anchor)
        if entry:
            comments.append(entry)
    anchor_entry: dict[str, Any] | None = None
    other_entries: list[dict[str, Any]] = []
    found_anchor = root_is_anchor
    for sub in sub_items:
        rpid = _reply_rpid(sub)
        parent_id = str(sub.get("parent_str") or sub.get("parent") or "")
        parent_author = authors.get(parent_id, "") or root_author
        if not root_is_anchor and rpid == target:
            anchor_entry = _bili_comment_entry(
                sub, is_anchor=True, is_reply=True, reply_to=parent_author
            )
            if anchor_entry is not None:
                found_anchor = True
            continue
        entry = _bili_comment_entry(
            sub,
            is_reply=True,
            reply_to=parent_author,
        )
        if entry:
            other_entries.append(entry)
    if anchor_entry is not None:
        comments.append(anchor_entry)
    comments.extend(other_entries)
    if not found_anchor:
        return [], False
    return comments[:limit], True


async def _fetch_hot_replies(
    client: NativeHttpClient,
    oid: str,
    oid_type: int = 1,
    limit: int = 8,
    *,
    anchor: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Best-effort comments from the public reply API; never raises.

    When ``anchor`` (shared-comment link) is given the target comment is
    placed first (``is_anchor``) together with its thread; if the anchor
    cannot be resolved the hot replies are returned instead.
    """
    oid_value = str(oid or "").strip()
    if not oid_value.isdigit():
        return []
    if anchor:
        anchor_comments, found = await _fetch_anchor_replies(
            client, oid_value, oid_type, anchor, limit
        )
        if found:
            return anchor_comments
    try:
        data = await _api_json(
            client,
            REPLY_API,
            {
                "type": oid_type,
                "oid": oid_value,
                "sort": 2,
                "ps": max(4, min(limit * 2, 20)),
                "pn": 1,
            },
            headers=_media_headers(),
        )
    except Exception as exc:
        logger.debug("B站热评获取失败：%s", exc)
        return []
    replies = data.get("replies")
    if not isinstance(replies, list):
        return []
    comments: list[dict[str, Any]] = []
    for item in replies:
        if not isinstance(item, dict):
            continue
        entry = _bili_comment_entry(item)
        if entry is None:
            continue
        entry.pop("is_anchor", None)
        entry.pop("is_reply", None)
        entry.pop("reply_to", None)
        comments.append(entry)
    comments.sort(key=lambda c: c["likes"], reverse=True)
    return comments[:limit]


async def _fetch_video(
    client: NativeHttpClient,
    *,
    bvid: str = "",
    aid: str = "",
    page_num: int = 1,
    anchor: dict[str, str] | None = None,
) -> ParsedMedia:
    params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
    view = await _api_json(client, VIEW_API, params)
    bvid = str(view.get("bvid") or bvid)
    aid_value = str(view.get("aid") or aid)
    title = str(view.get("title") or "").strip()
    desc = str(view.get("desc") or "").strip()
    pages = view.get("pages") if isinstance(view.get("pages"), list) else []
    if pages:
        page_num = max(1, min(page_num, len(pages)))
        page = pages[page_num - 1] if isinstance(pages[page_num - 1], dict) else {}
    else:
        page = {}
    cid = to_int(page.get("cid")) or to_int(view.get("cid"))
    if cid <= 0:
        raise NativeParseError("B站视频缺少 cid，无法获取播放地址")
    part = str(page.get("part") or "").strip()
    if len(pages) > 1 and part:
        title = f"{title} - {part}"

    quality = str(getattr(client.settings, "max_video_height", "自动") or "自动")
    # 播放地址与热评互不依赖（都只依赖 view 结果），并行请求可少等一个网络往返。
    urls, comments = await _fetch_play_and_replies(
        client,
        bvid,
        cid,
        aid_value,
        quality=quality,
        comment_limit=8,
        anchor=anchor,
    )
    raw: dict[str, Any] = {"bvid": bvid, "aid": aid_value, "cid": cid, "page": page_num}
    if anchor:
        raw["anchor_comment_id"] = str(anchor.get("target") or "")
        if not any(isinstance(c, dict) and c.get("is_anchor") for c in comments):
            raw["anchor_comment_missing"] = True
    owner = view.get("owner") if isinstance(view.get("owner"), dict) else {}
    author = (
        AuthorInfo(
            nickname=str(owner.get("name") or "").strip(),
            author_id=str(owner.get("mid") or ""),
            avatar=_norm_pic(owner.get("face")) or "",
        )
        if (owner.get("name") or owner.get("mid"))
        else None
    )
    cover = _norm_pic(page.get("first_frame")) or _norm_pic(view.get("pic"))
    duration = to_int(page.get("duration")) or to_int(view.get("duration"))
    media = make_media(
        platform=PLATFORM,
        title=title or f"B站视频 {bvid}",
        desc=desc or title,
        video_id=bvid,
        videos=urls[:3],
        cover_url=cover,
        author=author,
        comments=comments,
        raw=raw,
    )
    if duration > 0:
        media.full_duration = float(duration)
    return media


def _author_from(obj: Any, name_keys=("name",), id_keys=("mid",), avatar_keys=("face", "avatar")) -> AuthorInfo | None:
    if not isinstance(obj, dict):
        return None
    name = ""
    for key in name_keys:
        if obj.get(key):
            name = str(obj.get(key)).strip()
            break
    uid = ""
    for key in id_keys:
        if obj.get(key):
            uid = str(obj.get(key))
            break
    avatar = ""
    for key in avatar_keys:
        avatar = _norm_pic(obj.get(key)) or ""
        if avatar:
            break
    if not name and not uid:
        return None
    return AuthorInfo(nickname=name, author_id=uid, avatar=avatar)


def _pics_to_items(pics: Any) -> list[ImageItem]:
    items: list[ImageItem] = []
    if not isinstance(pics, list):
        return items
    for pic in pics:
        if not isinstance(pic, dict):
            continue
        url = _norm_pic(pic.get("url")) or _norm_pic(pic.get("src"))
        live = _norm_pic(pic.get("live_url"))
        if url or live:
            items.append(ImageItem(url=url or "", live_photo_url=live or None))
    return items


def _dynamic_parts(item: dict[str, Any]) -> dict[str, Any]:
    """Extract (title, desc, images, bvid, cover) from a dynamic item JSON."""
    modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
    author_mod = modules.get("module_author") if isinstance(modules.get("module_author"), dict) else {}
    dyn_mod = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
    desc_block = dyn_mod.get("desc") if isinstance(dyn_mod.get("desc"), dict) else {}
    desc = str(desc_block.get("text") or "").strip()
    if not desc:
        rich_nodes = desc_block.get("rich_text_nodes")
        if isinstance(rich_nodes, list):
            parts: list[str] = []
            for node in rich_nodes:
                if not isinstance(node, dict):
                    continue
                if node.get("emoji") or "EMOJI" in str(node.get("type") or ""):
                    parts.append(_emoji_node_text(node))
                else:
                    parts.append(
                        str(node.get("text") or node.get("orig_text") or "")
                    )
            desc = "".join(parts).strip()
    major = dyn_mod.get("major") if isinstance(dyn_mod.get("major"), dict) else {}
    title = ""
    images: list[ImageItem] = []
    bvid = ""
    cover: str | None = None

    opus = major.get("opus") if isinstance(major.get("opus"), dict) else None
    archive = major.get("archive") if isinstance(major.get("archive"), dict) else None
    draw = major.get("draw") if isinstance(major.get("draw"), dict) else None
    if opus:
        title = str(opus.get("title") or "").strip()
        summary = opus.get("summary") if isinstance(opus.get("summary"), dict) else {}
        if not desc:
            desc = str(summary.get("text") or "").strip()
        images = _pics_to_items(opus.get("pics"))
    if archive:
        title = title or str(archive.get("title") or "").strip()
        desc = desc or str(archive.get("desc") or "").strip()
        bvid = str(archive.get("bvid") or "").strip()
        cover = _norm_pic(archive.get("cover"))
    if draw and not images:
        raw_items = draw.get("items") if isinstance(draw.get("items"), list) else []
        images = [ImageItem(url=url) for d in raw_items if (url := _norm_pic(d.get("src") if isinstance(d, dict) else d))]
    if not cover and images:
        cover = images[0].url or None
    return {
        "title": title,
        "desc": desc,
        "images": images,
        "bvid": bvid,
        "cover": cover,
        "author": _author_from(author_mod, id_keys=("mid",), avatar_keys=("face",)),
    }


def _is_default_dynamic_title(title: str, author_name: str) -> bool:
    return not title or title == f"{author_name}的动态 - 哔哩哔哩"


async def _parse_dynamic(
    client: NativeHttpClient, dynamic_id: str, anchor: dict[str, str] | None = None
) -> ParsedMedia:
    data = await _api_json(
        client, DYNAMIC_DETAIL_API, {"id": str(dynamic_id), "features": "itemOpusStyle"}
    )
    item = data.get("item") if isinstance(data.get("item"), dict) else None
    if not item:
        raise NativeParseError("B站动态不存在或已删除")
    parts = _dynamic_parts(item)
    # Forwarded posts: keep the author's comment and pull media from the original.
    orig_raw = item.get("orig")
    orig = orig_raw if isinstance(orig_raw, dict) and orig_raw.get("visible", True) else None
    if not parts["images"] and not parts["bvid"] and orig is not None:
        orig_parts = _dynamic_parts(orig)
        prefix = parts["desc"]
        parts["desc"] = "\n\n".join(x for x in (prefix, orig_parts["desc"]) if x)
        parts["title"] = parts["title"] or orig_parts["title"]
        parts["images"] = orig_parts["images"]
        parts["bvid"] = orig_parts["bvid"]
        parts["cover"] = orig_parts["cover"]
        parts["author"] = parts["author"] or orig_parts["author"]

    videos: list[str] = []
    cover = parts["cover"]
    duration = 0.0
    basic = item.get("basic") if isinstance(item.get("basic"), dict) else {}
    comment_oid = str(basic.get("comment_id_str") or item.get("id_str") or dynamic_id)
    # 动态评论区热评只依赖动态本身，与内嵌视频解析互不依赖，并行请求。
    reply_task = asyncio.ensure_future(
        _fetch_hot_replies(client, comment_oid, 11, 8, anchor=anchor)
    )
    try:
        if parts["bvid"]:
            try:
                video_media = await _fetch_video(client, bvid=parts["bvid"])
                videos = [video_media.video_url] if video_media.video_url else []
                videos.extend(video_media.video_list)
                cover = cover or video_media.cover_url
                duration = video_media.full_duration or 0.0
                if not parts["desc"]:
                    parts["desc"] = video_media.desc
                if _is_default_dynamic_title(parts["title"], (parts["author"].nickname if parts["author"] else "")):
                    parts["title"] = video_media.title
            except NativeParseError as exc:
                logger.debug("B站动态内视频解析失败：%s", exc)
        comments = await reply_task
    except BaseException:
        if not reply_task.done():
            reply_task.cancel()
        await asyncio.gather(reply_task, return_exceptions=True)
        raise

    author = parts["author"]
    title = parts["title"]
    if author and _is_default_dynamic_title(title, author.nickname):
        title = ""
    media = make_media(
        platform=PLATFORM,
        title=title or f"B站动态 {dynamic_id}",
        desc=parts["desc"],
        video_id=str(item.get("id_str") or dynamic_id),
        videos=videos,
        images=parts["images"],
        cover_url=cover,
        author=author,
        comments=comments,
        raw={
            "dynamic_id": str(dynamic_id),
            "bvid": parts["bvid"],
            **(
                {
                    "anchor_comment_id": str(anchor.get("target") or ""),
                    **(
                        {}
                        if any(isinstance(c, dict) and c.get("is_anchor") for c in comments)
                        else {"anchor_comment_missing": True}
                    ),
                }
                if anchor
                else {}
            ),
        },
    )
    if duration > 0:
        media.full_duration = duration
    return media


def _emoji_node_text(node: dict[str, Any]) -> str:
    """Best-effort text for a Bilibili rich-text emoji node."""
    emoji = node.get("emoji")
    if not isinstance(emoji, dict):
        rich = node.get("rich") if isinstance(node.get("rich"), dict) else {}
        emoji = rich.get("emoji") if isinstance(rich.get("emoji"), dict) else {}
    if isinstance(emoji, dict):
        label = ""
        for key in ("text", "emoji", "name"):
            value = emoji.get(key)
            if isinstance(value, str) and value.strip():
                label = value.strip()
                break
        url = _norm_pic(emoji.get("url"))
        if not url:
            icon = emoji.get("icon")
            if isinstance(icon, dict):
                url = _norm_pic(icon.get("url"))
            elif isinstance(icon, str):
                url = _norm_pic(icon)
        if label:
            token = register_official_emoji(PLATFORM, label, url or "")
            return token or label
    for key in ("text", "orig_text"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "[表情]"


def _opus_module_text(paragraph: dict[str, Any]) -> str:
    text = paragraph.get("text") if isinstance(paragraph.get("text"), dict) else {}
    nodes = text.get("nodes") if isinstance(text.get("nodes"), list) else []
    chunks: list[str] = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        ntype = str(node.get("type") or "")
        if ntype == "TEXT_NODE_TYPE_WORD" and isinstance(node.get("word"), dict):
            chunks.append(str(node["word"].get("words") or ""))
        elif ntype == "TEXT_NODE_TYPE_RICH" and isinstance(node.get("rich"), dict):
            rich = node["rich"]
            value = str(rich.get("text") or rich.get("orig_text") or "")
            emoji = rich.get("emoji") if isinstance(rich.get("emoji"), dict) else None
            if emoji and (not value or value.startswith(("http://", "https://"))):
                value = _emoji_node_text(node)
            chunks.append(value)
        elif ntype == "TEXT_NODE_TYPE_EMOJI" or node.get("emoji"):
            # Opus emoji nodes carry an icon URL plus a shortcode / display text.
            chunks.append(_emoji_node_text(node))
    return "".join(chunks)


def _opus_parts(item: dict[str, Any]) -> dict[str, Any]:
    modules = item.get("modules") if isinstance(item.get("modules"), list) else []
    author: AuthorInfo | None = None
    texts: list[str] = []
    images: list[ImageItem] = []
    title = ""
    basic = item.get("basic") if isinstance(item.get("basic"), dict) else {}
    title = str(basic.get("title") or "").strip()
    for module in modules:
        if not isinstance(module, dict):
            continue
        if module.get("module_author") and author is None:
            author = _author_from(
                module["module_author"], id_keys=("mid",), avatar_keys=("face",)
            )
        if module.get("module_basic") and isinstance(module["module_basic"], dict):
            title = title or str(module["module_basic"].get("title") or "").strip()
        content = module.get("module_content")
        if isinstance(content, dict):
            for para in content.get("paragraphs") or []:
                if not isinstance(para, dict):
                    continue
                para_text = _opus_module_text(para).strip()
                if para_text:
                    texts.append(para_text)
                pic = para.get("pic") if isinstance(para.get("pic"), dict) else None
                if pic:
                    images.extend(_pics_to_items(pic.get("pics")))
        top = module.get("module_top")
        if isinstance(top, dict) and not images:
            display = top.get("display") if isinstance(top.get("display"), dict) else {}
            album = display.get("album") if isinstance(display.get("album"), dict) else {}
            if album:
                images.extend(_pics_to_items(album.get("pics")))
    if author and _is_default_dynamic_title(title, author.nickname):
        title = ""
    return {
        "title": title,
        "desc": "\n\n".join(texts).strip(),
        "images": images,
        "author": author,
    }


async def _parse_opus(
    client: NativeHttpClient, opus_id: str, anchor: dict[str, str] | None = None
) -> ParsedMedia:
    data = await _api_json(client, OPUS_DETAIL_API, {"id": str(opus_id)})
    item = data.get("item") if isinstance(data.get("item"), dict) else None
    if not item:
        raise NativeParseError("B站图文动态不存在或已删除")
    parts = _opus_parts(item)
    images = parts["images"]
    basic = item.get("basic") if isinstance(item.get("basic"), dict) else {}
    comment_oid = str(basic.get("comment_id_str") or item.get("comment_id_str") or item.get("id_str") or opus_id)
    comments = await _fetch_hot_replies(client, comment_oid, 11, 8, anchor=anchor)
    raw: dict[str, Any] = {"opus_id": str(opus_id)}
    if anchor:
        raw["anchor_comment_id"] = str(anchor.get("target") or "")
        if not any(isinstance(c, dict) and c.get("is_anchor") for c in comments):
            raw["anchor_comment_missing"] = True
    return make_media(
        platform=PLATFORM,
        title=parts["title"] or f"B站图文动态 {opus_id}",
        desc=parts["desc"],
        video_id=str(item.get("id_str") or opus_id),
        images=images[:18],
        cover_url=images[0].url if images else None,
        author=parts["author"],
        comments=comments,
        raw=raw,
    )


def _find_dict_with_keys(node: Any, keys: tuple[str, ...], depth: int = 0) -> dict[str, Any] | None:
    if depth > 6:
        return None
    if isinstance(node, dict):
        if all(node.get(k) for k in keys):
            return node
        for value in node.values():
            found = _find_dict_with_keys(value, keys, depth + 1)
            if found:
                return found
    elif isinstance(node, list):
        for value in node[:50]:
            found = _find_dict_with_keys(value, keys, depth + 1)
            if found:
                return found
    return None


async def _parse_read(
    client: NativeHttpClient, read_id: str, anchor: dict[str, str] | None = None
) -> ParsedMedia:
    title = ""
    desc = ""
    cover: str | None = None
    images: list[ImageItem] = []
    author: AuthorInfo | None = None
    html_content = ""

    try:
        view = await _api_json(client, ARTICLE_VIEW_API, {"id": str(read_id)})
        title = str(view.get("title") or "").strip()
        html_content = str(view.get("content") or "")
        desc = str(view.get("summary") or view.get("desc") or "").strip()
        cover = _norm_pic(view.get("banner_url")) or _norm_pic(view.get("image_url"))
        author = _author_from(
            view, name_keys=("author_name", "author", "name"), id_keys=("mid", "author_id"), avatar_keys=("author_face", "face")
        )
    except NativeParseError:
        html_content = ""

    if not html_content:
        try:
            info = await _api_json(
                client, ARTICLE_INFO_API, {"id": str(read_id), "mobi_app": "pc", "from": "web"}
            )
            title = title or str(info.get("title") or "").strip()
            desc = desc or str(info.get("summary") or "").strip()
            cover = cover or _norm_pic(info.get("banner_url"))
            author = author or _author_from(
                info, name_keys=("author_name", "name"), id_keys=("mid",), avatar_keys=("author_face", "face")
            )
        except NativeParseError:
            pass
        try:
            html, _ = await client.get_text(
                f"https://www.bilibili.com/read/cv{read_id}",
                headers={"User-Agent": DEFAULT_UA, "Accept": "text/html,*/*;q=0.8"},
            )
            state = extract_json_after(html, "window.__INITIAL_STATE__")
            read_info = state.get("readInfo") if isinstance(state.get("readInfo"), dict) else None
            if not read_info:
                read_info = _find_dict_with_keys(state, ("content", "title"))
            if read_info:
                title = title or str(read_info.get("title") or "").strip()
                desc = desc or str(read_info.get("summary") or "").strip()
                cover = cover or _norm_pic(read_info.get("banner_url")) or _norm_pic(read_info.get("image_url"))
                html_content = str(read_info.get("content") or "")
        except Exception as exc:
            logger.debug("B站专栏页面解析失败：%s", exc)

    if html_content:
        body_text, body_images = extract_html_content(
            html_content, "https://www.bilibili.com/", _IMAGE_DOMAINS
        )
        if not desc:
            desc = body_text
        elif body_text:
            desc = f"{desc}\n\n{body_text}"
        images = [ImageItem(url=u) for u in body_images]
    if not title and not desc and not images:
        raise NativeParseError("B站专栏不存在或无法读取")
    if not cover and images:
        cover = images[0].url
    comments = await _fetch_hot_replies(client, str(read_id), 12, 8, anchor=anchor)
    raw: dict[str, Any] = {"read_id": str(read_id)}
    if anchor:
        raw["anchor_comment_id"] = str(anchor.get("target") or "")
        if not any(isinstance(c, dict) and c.get("is_anchor") for c in comments):
            raw["anchor_comment_missing"] = True
    return make_media(
        platform=PLATFORM,
        title=title or f"B站专栏 cv{read_id}",
        desc=desc[:1500],
        video_id=f"cv{read_id}",
        images=images[:24],
        cover_url=cover,
        author=author,
        comments=comments,
        raw=raw,
    )


def _live_stream_urls(play: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    info = play.get("playurl_info") if isinstance(play.get("playurl_info"), dict) else {}
    playurl = info.get("playurl") if isinstance(info.get("playurl"), dict) else {}
    for stream in playurl.get("stream") or []:
        if not isinstance(stream, dict):
            continue
        for fmt in stream.get("format") or []:
            if not isinstance(fmt, dict):
                continue
            for codec in fmt.get("codec") or []:
                if not isinstance(codec, dict):
                    continue
                base = str(codec.get("base_url") or "")
                if not base:
                    continue
                for entry in codec.get("url_info") or []:
                    if not isinstance(entry, dict):
                        continue
                    host = str(entry.get("host") or "").rstrip("/")
                    extra = str(entry.get("extra") or "")
                    url = f"{host}{base}{extra}"
                    if url.startswith("http") and url not in urls:
                        urls.append(url)
                        if len(urls) >= 4:
                            return urls
    return urls


async def _parse_live(client: NativeHttpClient, room_id: str) -> ParsedMedia:
    info = await _api_json(client, LIVE_INFO_API, {"room_id": str(room_id)})
    title = str(info.get("title") or "").strip()
    cover = _norm_pic(info.get("cover")) or _norm_pic(info.get("keyframe"))
    uid = str(info.get("uid") or "")
    author: AuthorInfo | None = None
    if uid:
        try:
            master = await _api_json(client, LIVE_MASTER_API, {"uid": uid})
            uname = ""
            info_data = master.get("info") if isinstance(master.get("info"), dict) else {}
            if info_data:
                uname = str(info_data.get("uname") or "").strip()
            author = AuthorInfo(nickname=uname or uid, author_id=uid, avatar="")
        except Exception:
            author = AuthorInfo(nickname=uid, author_id=uid, avatar="")

    play = await _api_json(
        client,
        LIVE_PLAY_API,
        {
            "room_id": str(room_id),
            "protocol": "0,1",
            "format": "0,1,2",
            "codec": "0,1",
            "qn": "10000",
            "platform": "web",
            "ptype": "8",
            "dolby": "5",
            "panorama": "1",
        },
        headers=_media_headers("https://live.bilibili.com/"),
    )
    urls = _live_stream_urls(play)
    if not urls:
        raise NativeParseError("B站直播间未开播或未获取到直播流地址")
    desc = title or "B站直播间"
    return make_media(
        platform=PLATFORM,
        title=title or f"B站直播 {room_id}",
        desc=desc,
        video_id=str(room_id),
        videos=urls[:3],
        cover_url=cover,
        author=author,
        raw={"room_id": str(room_id), "live": True},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    candidate = url
    if host_matches(candidate, ("b23.tv", "bili2233.cn")):
        candidate = await client.resolve_redirect(candidate, headers={"User-Agent": DEFAULT_UA})
    # Normalize scheme-less text
    if not candidate.startswith(("http://", "https://")):
        candidate = "https://" + candidate.lstrip("/")
    parsed = urlparse(candidate)

    await _warm_session(client)
    anchor = comment_anchor_from_url(candidate) or None

    if parsed.netloc.lower().endswith("live.bilibili.com"):
        room_match = _LIVE_RE.search(candidate)
        if not room_match:
            ids = parse_qs(parsed.query).get("room_id")
            if ids:
                room_match = re.match(r"(\d+)", ids[0])
        if room_match:
            return await _parse_live(client, room_match.group(1))

    opus_match = _OPUS_RE.search(candidate)
    if opus_match and not _BV_RE.search(candidate):
        return await _parse_opus(client, opus_match.group(1), anchor=anchor)

    read_match = _READ_RE.search(candidate)
    if read_match and "read/mobile" in candidate:
        ids = parse_qs(parsed.query).get("id")
        if ids:
            return await _parse_read(client, ids[0], anchor=anchor)
    if read_match:
        return await _parse_read(client, read_match.group(1), anchor=anchor)

    dyn_match = _DYNAMIC_RE.search(candidate)
    if dyn_match and not _BV_RE.search(candidate):
        # Some dynamic links actually point to opus articles; try opus first when requested.
        return await _parse_dynamic(client, dyn_match.group(1), anchor=anchor)

    bvid = ""
    aid = ""
    bv_match = _BV_RE.search(candidate)
    if bv_match:
        bvid = bv_match.group(0)
    else:
        av_match = _AV_RE.search(parsed.path) or _AV_RE.search(candidate)
        if av_match:
            aid = av_match.group(1)
    if not bvid and not aid:
        raise NativeUnsupportedError("未识别到 B站视频 ID")
    page_match = _PAGE_RE.search(candidate)
    page_num = int(page_match.group(1)) if page_match else 1
    return await _fetch_video(client, bvid=bvid, aid=aid, page_num=page_num, anchor=anchor)


def extract_video_id(url: str) -> str:
    match = _BV_RE.search(url or "")
    return match.group(0) if match else ""


# region card title search ----------------------------------------------------
SEARCH_API = "https://api.bilibili.com/x/web-interface/search/type"
_TAG_RE = re.compile(r"<[^>]+>")
_TITLE_NOISE_RE = re.compile(r"[\s\u3000·・\-—_~!！?？,，.。:：;；'\"“”‘’()（）\[\]【】《》<>/\\|]+")


def normalize_title(text: Any) -> str:
    """Normalize a search/result title for fuzzy comparison."""
    value = _TAG_RE.sub("", str(text or ""))
    value = _TITLE_NOISE_RE.sub("", value)
    return value.lower()


def title_similarity(a: Any, b: Any) -> float:
    from difflib import SequenceMatcher

    left = normalize_title(a)
    right = normalize_title(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if min(len(left), len(right)) >= 6 and (left in right or right in left):
        return 1.0
    return SequenceMatcher(None, left, right).ratio()


def pick_best_search_result(
    results: list[Any], title: str, threshold: float = 0.85
) -> dict[str, Any] | None:
    """Choose the closest video entry by normalized title similarity."""
    best: dict[str, Any] | None = None
    best_score = threshold
    for item in results or []:
        if not isinstance(item, dict):
            continue
        candidate = _TAG_RE.sub("", str(item.get("title") or ""))
        score = title_similarity(candidate, title)
        if score >= best_score:
            best_score = score
            best = item
    return best


async def search_video_by_title(
    client: NativeHttpClient, title: str, threshold: float = 0.85
) -> tuple[str, str] | None:
    """Search Bilibili videos by card title and return (url, matched_title)."""
    keyword = _TAG_RE.sub("", str(title or "")).strip()
    if len(keyword) < 2:
        return None
    headers = _media_headers("https://search.bilibili.com/")
    try:
        response = await client.get(
            SEARCH_API,
            headers=headers,
            params={
                "search_type": "video",
                "keyword": keyword,
                "page": 1,
                "page_size": 10,
            },
        )
        if response.status_code >= 400:
            return None
        payload = response.json()
    except Exception as exc:
        logger.debug("B站卡片标题搜索失败：%s", exc)
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    results = data.get("result") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return None
    best = pick_best_search_result(results, keyword, threshold)
    if not best:
        return None
    bvid = str(best.get("bvid") or "").strip()
    matched = _TAG_RE.sub("", str(best.get("title") or ""))
    if bvid:
        return f"https://www.bilibili.com/video/{bvid}", matched
    arcurl = str(best.get("arcurl") or "").strip()
    if arcurl.startswith(("http://", "https://")):
        return arcurl, matched
    return None


# endregion