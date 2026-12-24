"""Built-in Douyin parser (share page `_ROUTER_DATA` + work detail API)."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from astrbot.api import logger

from ..emoji_compat import normalize_emoji_text
from ..models import AuthorInfo, ImageItem, truncate_clusters
from .base import (
    ANDROID_HEADER,
    COMMON_HEADER,
    IOS_HEADER,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    collect_image_urls,
    collect_urls,
    host_matches,
    make_media,
    pick_url,
    to_int,
)

PLATFORM = "抖音"
SHARE_BASE = "https://www.iesdouyin.com"
WORK_DETAIL_URL = "https://www.douyin.com/aweme/v1/web/aweme/detail/"
TTWID_REGISTER_URL = "https://ttwid.bytedance.com/ttwid/union/register/"
SLIDES_API = f"{SHARE_BASE}/web/api/v2/aweme/slidesinfo/"
COMMENT_API = f"{SHARE_BASE}/web/api/v2/comment/list/"
_COMMENT_ANCHOR_KEYS = ("comment_id", "commentId", "cid", "share_comment_id", "comment_root_id")
VIDEO_DOMAINS = (
    "douyinvod.com",
    "douyin.com",
    "douyinstatic.com",
    "iesdouyin.com",
    "snssdk.com",
    "amemv.com",
    "bytecdn.cn",
)
IMAGE_DOMAINS = (
    "douyinpic.com",
    "byteimg.com",
    "douyincdn.com",
    "pstatp.com",
    "douyin.com",
    "iesdouyin.com",
)

_SHORT_RE = re.compile(r"https?://(?:v|jx)\.douyin\.com/[A-Za-z0-9_\-]+", re.I)
_ID_PATTERNS = (
    re.compile(r"douyin\.com/(?P<ty>video|note|slides)/(?P<id>\d+)"),
    re.compile(r"iesdouyin\.com/share/(?P<ty>slides|video|note)/(?P<id>\d+)"),
    re.compile(r"m\.douyin\.com/share/(?P<ty>slides|video|note)/(?P<id>\d+)"),
    re.compile(r"jingxuan\.douyin\.com/m/(?P<ty>slides|video|note)/(?P<id>\d+)"),
    re.compile(r"aweme_id[=:/\s]+(?P<id>\d{10,})"),
    re.compile(r"aweme/(?P<id>\d{10,})"),
    re.compile(r"iesdouyin\.com/share/(?P<id>\d{10,})"),
)
_LIVE_RE = re.compile(r"live\.douyin\.com/(\d{1,24})")


def matches(url: str) -> bool:
    return host_matches(
        url, ("douyin.com", "iesdouyin.com")
    ) or bool(_SHORT_RE.search(url))


async def _get_ttwid(client: NativeHttpClient) -> str:
    cached = client.state.get("douyin_ttwid", "")
    if cached:
        return cached
    async with client.lock("douyin_ttwid"):
        cached = client.state.get("douyin_ttwid", "")
        if cached:
            return cached
        payload = {
            "region": "cn",
            "aid": 1768,
            "needFid": False,
            "service": "www.iesdouyin.com",
            "union": True,
            "fid": "",
        }
        headers = {**IOS_HEADER, "Content-Type": "application/json", "Referer": f"{SHARE_BASE}/"}
        try:
            response = await client.client.post(
                TTWID_REGISTER_URL, json=payload, headers=headers
            )
            ttwid = response.cookies.get("ttwid") or ""
            if not ttwid:
                match = re.search(r"ttwid=([^;]+)", response.headers.get("set-cookie", ""))
                ttwid = match.group(1) if match else ""
            if ttwid:
                client.state["douyin_ttwid"] = ttwid
                try:
                    callback = (response.json() or {}).get("redirect_url")
                except Exception:
                    callback = None
                if callback:
                    await client.client.get(
                        callback, headers={**IOS_HEADER, "Referer": f"{SHARE_BASE}/"}
                    )
            return ttwid
        except Exception as exc:
            logger.debug("抖音 ttwid 注册失败：%s", exc)
            return ""


async def _resolve_short(client: NativeHttpClient, url: str) -> str:
    final = await client.resolve_redirect(url, headers=IOS_HEADER)
    if not final or final == url:
        # Some short links need the regular browser UA.
        final = await client.resolve_redirect(url, headers=COMMON_HEADER)
    return final


def _extract_id(url: str) -> tuple[str, str] | None:
    for pattern in _ID_PATTERNS:
        match = pattern.search(url)
        if match:
            groups = match.groupdict()
            return groups.get("ty") or "video", groups["id"]
    return None


async def _fetch_router(client: NativeHttpClient, share_url: str) -> dict[str, Any]:
    ttwid = await _get_ttwid(client)
    headers = {
        **IOS_HEADER,
        "Referer": "https://www.douyin.com/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if ttwid:
        headers["Cookie"] = f"ttwid={ttwid}"
    try:
        response = await client.get(share_url, headers=headers, allow_redirects=False)
        if response.status_code != 200:
            raise NativeParseError(f"抖音分享页返回状态码 {response.status_code}")
        html = response.text
    except NativeParseError:
        raise
    except Exception as exc:
        raise NativeParseError(f"获取抖音分享页失败：{exc}") from exc

    match = re.search(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", html, re.DOTALL)
    if not match or not match.group(1):
        raise NativeParseError("抖音页面未找到作品数据，可能需要更新 Cookie 或作品已下架")
    try:
        router = json.loads(match.group(1).strip())
    except Exception as exc:
        raise NativeParseError("抖音作品数据解析失败") from exc
    loader = router.get("loaderData") if isinstance(router, dict) else None
    if not isinstance(loader, dict):
        raise NativeParseError("抖音作品数据为空")
    for value in loader.values():
        if not isinstance(value, dict):
            continue
        info = value.get("videoInfoRes")
        if isinstance(info, dict):
            items = info.get("item_list") or []
            if isinstance(items, list) and items and isinstance(items[0], dict):
                return items[0]
    raise NativeParseError("抖音作品不存在、已删除或仅作者可见")


async def _fetch_detail(client: NativeHttpClient, work_id: str) -> dict[str, Any] | None:
    headers = {
        **COMMON_HEADER,
        "Origin": "https://open.douyin.com",
        "Referer": "https://open.douyin.com/",
    }
    try:
        response = await client.get(
            WORK_DETAIL_URL,
            headers=headers,
            params={"aweme_id": work_id, "aid": "6383"},
            allow_redirects=False,
            timeout=6.0,
        )
        if response.status_code != 200:
            return None
        detail = (response.json() or {}).get("aweme_detail")
        if isinstance(detail, dict) and str(detail.get("aweme_id") or work_id) == work_id:
            return detail
    except Exception as exc:
        logger.debug("获取抖音作品详情失败：%s", exc)
    return None


def _video_urls(data: dict[str, Any], detail: dict[str, Any] | None, remove_wm: bool = True) -> list[str]:
    candidates: list[Any] = []
    for source in (detail, data):
        video = source.get("video") if isinstance(source, dict) else None
        if not isinstance(video, dict):
            continue
        bit_rates = video.get("bit_rate")
        if isinstance(bit_rates, list):
            ranked = sorted(
                bit_rates,
                key=lambda item: to_int((item or {}).get("bit_rate")),
                reverse=True,
            )
            for entry in ranked:
                if isinstance(entry, dict) and isinstance(entry.get("play_addr"), dict):
                    candidates.append(entry["play_addr"])
        for key in ("play_addr", "play_addr_h264"):
            if isinstance(video.get(key), dict):
                candidates.append(video[key])
    urls: list[str] = []
    for address in candidates:
        for raw in collect_urls(address, VIDEO_DOMAINS):
            # playwm 为带水印地址，play 为无水印地址；去水印开关控制是否替换。
            url = raw.replace("playwm", "play") if remove_wm else raw
            if url not in urls:
                urls.append(url)
        if len(urls) >= 4:
            break
    return urls[:4]


def _cover_url(data: dict[str, Any], detail: dict[str, Any] | None) -> str | None:
    for source in (data, detail):
        if not isinstance(source, dict):
            continue
        video = source.get("video")
        if isinstance(video, dict):
            cover = pick_url(video.get("cover"), IMAGE_DOMAINS)
            if cover:
                return cover
    return None


def _author(data: dict[str, Any]) -> AuthorInfo | None:
    raw = data.get("author")
    if not isinstance(raw, dict):
        return None
    nickname = str(raw.get("nickname") or "").strip()
    author_id = str(
        raw.get("unique_id") or raw.get("short_id") or raw.get("uid") or ""
    ).strip()
    avatar = (
        pick_url(raw.get("avatar_thumb"), IMAGE_DOMAINS)
        or pick_url(raw.get("avatar_medium"), IMAGE_DOMAINS)
        or pick_url(raw.get("avatar_larger"), IMAGE_DOMAINS)
    )
    if not (nickname or author_id or avatar):
        return None
    return AuthorInfo(nickname=nickname, author_id=author_id, avatar=avatar or "")


def _build_media(data: dict[str, Any], detail: dict[str, Any] | None, remove_wm: bool = True) -> Any:
    work_id = str(data.get("aweme_id") or (detail or {}).get("aweme_id") or "")
    desc = str(data.get("desc") or "").strip()
    author = _author(data)
    images_raw = data.get("images")
    images: list[ImageItem] = []
    if isinstance(images_raw, list) and images_raw:
        for item in images_raw:
            if not isinstance(item, dict):
                continue
            still = (
                pick_url(item.get("url_list"), IMAGE_DOMAINS)
                or pick_url(item.get("download_url_list"), IMAGE_DOMAINS)
                or ""
            )
            clip = ""
            video = item.get("video")
            if isinstance(video, dict):
                for key in ("play_addr_h264", "play_addr"):
                    address = video.get(key)
                    if isinstance(address, dict):
                        clip = pick_url(address.get("url_list"), VIDEO_DOMAINS)
                        if clip:
                            break
            if still or clip:
                images.append(ImageItem(url=still, live_photo_url=clip or None))
    videos = [] if images else _video_urls(data, detail, remove_wm)
    cover = _cover_url(data, detail) or (images[0].url if images else None)
    if not videos and not images:
        raise NativeParseError("抖音作品未包含可下载的媒体内容")
    video = (data.get("video") or {}) if isinstance(data.get("video"), dict) else {}
    duration_ms = to_int(video.get("duration"))
    media = make_media(
        platform=PLATFORM,
        title=desc or f"抖音作品 {work_id}",
        desc=desc,
        video_id=work_id,
        videos=videos,
        images=images,
        cover_url=cover,
        author=author,
        raw={"aweme_id": work_id},
    )
    if duration_ms > 0:
        media.full_duration = round(duration_ms / 1000, 1)
    return media


async def _parse_slides(client: NativeHttpClient, work_id: str) -> Any:
    headers = {**ANDROID_HEADER, "Referer": f"{SHARE_BASE}/"}
    ttwid = await _get_ttwid(client)
    if ttwid:
        headers["Cookie"] = f"ttwid={ttwid}"
    try:
        response = await client.get(
            SLIDES_API,
            headers=headers,
            params={"aweme_ids": f"[{work_id}]", "request_source": "200"},
        )
        payload = response.json()
        details = payload.get("aweme_details") if isinstance(payload, dict) else None
        if isinstance(details, list) and details and isinstance(details[0], dict):
            return _build_media(
                details[0],
                await _fetch_detail(client, work_id),
                client.settings.remove_watermark,
            )
    except Exception as exc:
        logger.debug("抖音 slidesinfo 接口失败，回退分享页：%s", exc)
    raise NativeParseError("抖音图集数据获取失败")


def comment_anchor_from_url(url: str) -> str:
    """Extract the shared comment id (``comment_id``/``cid``) from a link."""
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return ""
    query = parse_qs(parsed.query or "")
    for key in _COMMENT_ANCHOR_KEYS:
        for value in query.get(key, []):
            text = str(value).strip()
            if text.isdigit() and text != "0":
                return text
    return ""


async def _fetch_comments(
    client: NativeHttpClient, aweme_id: str, anchor_cid: str = "", limit: int = 8
) -> tuple[list[dict[str, Any]], bool]:
    """Top comments from the public share-page comment API (best effort)."""
    work = str(aweme_id or "").strip()
    if not work.isdigit():
        return [], False
    headers = {
        **IOS_HEADER,
        "Accept": "application/json",
        "Referer": f"{SHARE_BASE}/share/video/{work}/",
    }
    try:
        response = await client.get(
            COMMENT_API,
            headers=headers,
            params={"aweme_id": work, "cursor": 0, "count": 20},
        )
        if response.status_code >= 400:
            return [], False
        payload = response.json()
    except Exception as exc:
        logger.debug("抖音评论获取失败：%s", exc)
        return [], False
    raw_comments = payload.get("comments") if isinstance(payload, dict) else None
    if not isinstance(raw_comments, list):
        return [], False
    comments: list[dict[str, Any]] = []
    anchor_id = str(anchor_cid or "").strip()
    found_anchor = False
    for item in raw_comments:
        if not isinstance(item, dict):
            continue
        text_raw = str(item.get("text") or "").strip()
        if not text_raw and isinstance(item.get("sticker"), dict):
            text_raw = "[表情]"
        pictures: list[str] = []
        for candidate in collect_image_urls(
            item.get("image_list"),
            item.get("images"),
            item.get("pictures"),
            item.get("image"),
            limit=8,
        ):
            url = candidate
            if url.startswith("//"):
                url = "https:" + url
            if not url.startswith(("http://", "https://")):
                continue
            if not host_matches(url, IMAGE_DOMAINS):
                continue
            if url.startswith("http://"):
                url = "https://" + url[len("http://") :]
            if url not in pictures:
                pictures.append(url)
            if len(pictures) >= 4:
                break
        if not text_raw and not pictures:
            continue
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        text = normalize_emoji_text(" ".join(text_raw.split()), PLATFORM)
        if len(text) > 200:
            text = truncate_clusters(text, 200)
        entry: dict[str, Any] = {
            "author": str(user.get("nickname") or "").strip(),
            "text": text,
            "likes": to_int(item.get("digg_count")),
        }
        if pictures:
            entry["images"] = pictures
        if anchor_id and str(item.get("cid") or "") == anchor_id:
            entry["is_anchor"] = True
            found_anchor = True
        comments.append(entry)
    if found_anchor:
        comments.sort(key=lambda c: 0 if c.get("is_anchor") else 1)
    return comments[:limit], found_anchor


async def _attach_comments(
    media: Any, task: "asyncio.Task[tuple[list[dict[str, Any]], bool]]", anchor_cid: str
) -> Any:
    try:
        comments, found = await task
    except Exception:
        comments, found = [], False
    if comments:
        media.comments = comments
    if anchor_cid:
        raw = media.raw if isinstance(getattr(media, "raw", None), dict) else {}
        raw["anchor_comment_id"] = anchor_cid
        if not found:
            raw["anchor_comment_missing"] = True
    return media


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    candidate = url
    short = _SHORT_RE.search(candidate)
    if short:
        candidate = await _resolve_short(client, short.group(0))

    if _LIVE_RE.search(candidate):
        raise NativeParseError("暂不支持抖音直播解析，请使用解析服务模式")

    parsed = _extract_id(candidate)
    if not parsed:
        raise NativeUnsupportedError("未识别的抖音链接")
    kind, work_id = parsed
    anchor_cid = comment_anchor_from_url(candidate) or comment_anchor_from_url(url)
    comment_task = asyncio.ensure_future(_fetch_comments(client, work_id, anchor_cid))

    try:
        if kind == "slides":
            try:
                media = await _parse_slides(client, work_id)
                return await _attach_comments(media, comment_task, anchor_cid)
            except NativeParseError:
                pass

        share_kind = "note" if kind == "note" else "video"
        share_url = f"{SHARE_BASE}/share/{share_kind}/{work_id}/"
        data = await _fetch_router(client, share_url)

        detail = None
        remove_wm = client.settings.remove_watermark
        images_raw = data.get("images")
        if not (isinstance(images_raw, list) and images_raw) and not _video_urls(data, None, remove_wm):
            detail = await _fetch_detail(client, work_id)
        elif isinstance(images_raw, list) and any(
            isinstance(img, dict) and isinstance(img.get("video"), dict) for img in images_raw
        ):
            detail = await _fetch_detail(client, work_id)
        media = _build_media(data, detail, remove_wm)
        return await _attach_comments(media, comment_task, anchor_cid)
    except BaseException:
        if not comment_task.done():
            comment_task.cancel()
        raise


def extract_work_id(url: str) -> str:
    try:
        parsed = urlparse(url)
        if parsed.path:
            match = re.search(r"/(?:video|note|slides)/(\d+)", parsed.path)
            if match:
                return match.group(1)
    except Exception:
        pass
    extracted = _extract_id(url)
    return extracted[1] if extracted else ""