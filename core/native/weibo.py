"""Built-in Weibo parser (mobile status API + video component API)."""

from __future__ import annotations

import re
from typing import Any

from astrbot.api import logger

from ..models import AuthorInfo, ImageItem
from .base import (
    IOS_HEADER,
    NativeHttpClient,
    NativeParseError,
    NativeUnsupportedError,
    clean_html_text,
    host_matches,
    make_media,
    pick_url,
    to_int,
)

PLATFORM = "微博"
ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_IMG_DOMAINS = ("sinaimg.cn", "weibocdn.com", "weibo.com", "weibo.cn")

_TV_RE = re.compile(r"weibo\.com/tv/show/\d+:\d+\?(?:[^#]*&)?mid=(?P<mid>\d+)")
_STATUS_PATTERNS = (
    re.compile(r"weibo\.cn/(?:status|detail)/(?P<wid>[0-9A-Za-z]+)"),
    re.compile(r"weibo\.cn/\d+/(?P<wid>[0-9A-Za-z]+)"),
    re.compile(r"weibo\.com/\d+/(?P<wid>[0-9A-Za-z]+)"),
    re.compile(r"weibo\.com/detail/(?P<wid>[0-9A-Za-z]+)"),
)


def matches(url: str) -> bool:
    return host_matches(url, ("weibo.com", "weibo.cn", "t.cn", "weibocdn.com"))


def mid_to_id(mid: str) -> str:
    """Convert a numeric Weibo mid into its base62 status id."""
    mid = str(mid).strip()
    if not mid.isdigit():
        return mid
    first = len(mid) % 7 or 7
    chunks = [mid[:first]] + [mid[i : i + 7] for i in range(first, len(mid), 7)]
    result = ""
    for index, chunk in enumerate(chunks):
        num = int(chunk)
        encoded = ""
        while num:
            encoded = ALPHABET[num % 62] + encoded
            num //= 62
        if not encoded:
            encoded = "0"
        if index > 0:
            encoded = encoded.rjust(4, "0")
        result += encoded
    return result


def _video_streams(media_info: Any) -> list[str]:
    if not isinstance(media_info, dict):
        return []
    urls: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str):
            if value.startswith("//"):
                value = "https:" + value
            if value.startswith("http") and value not in urls:
                urls.append(value)

    for key in (
        "mp4_720p_mp4",
        "mp4_hd_url",
        "stream_url_hd",
        "mp4_sd_url",
        "stream_url",
    ):
        add(media_info.get(key))
    return urls


def _collect_pics(data: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    pics = data.get("pics")
    if isinstance(pics, list):
        for pic in pics:
            if not isinstance(pic, dict):
                continue
            for key in ("large", "largest", "url"):
                value = pic.get(key)
                url = pick_url(value.get("url") if isinstance(value, dict) else value, _IMG_DOMAINS)
                if url and url not in urls:
                    urls.append(url)
                    break
    pic_ids = data.get("pic_ids")
    infos = data.get("pic_infos")
    if isinstance(pic_ids, list) and isinstance(infos, dict):
        for pid in pic_ids:
            info = infos.get(pid)
            if not isinstance(info, dict):
                continue
            for key in ("largest", "large", "original"):
                value = info.get(key)
                url = pick_url(value.get("url") if isinstance(value, dict) else value, _IMG_DOMAINS)
                if url and url not in urls:
                    urls.append(url)
                    break
    return urls


def _status_from_data(data: dict[str, Any], wid: str) -> Any:
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    author = (
        AuthorInfo(
            nickname=str(user.get("screen_name") or ""),
            author_id=str(user.get("id") or ""),
            avatar=str(user.get("profile_image_url") or ""),
        )
        if (user.get("screen_name") or user.get("id"))
        else None
    )
    long_text = data.get("longText")
    raw_text = data.get("text") or (long_text.get("longTextContent") if isinstance(long_text, dict) else "")
    desc = clean_html_text(str(raw_text or ""))
    desc = re.sub(r"\s*https?://t\.cn/\S+", "", desc).strip()

    videos: list[str] = []
    images_urls = _collect_pics(data)

    mix = data.get("mix_media_info")
    if isinstance(mix, dict) and isinstance(mix.get("items"), list):
        for item in mix["items"]:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "")
            item_data = item.get("data") if isinstance(item.get("data"), dict) else {}
            if item_type == "video":
                for url in _video_streams(item_data.get("media_info")):
                    if url not in videos:
                        videos.append(url)
                pic = item_data.get("pic")
                if isinstance(pic, dict):
                    cover = pick_url(pic, _IMG_DOMAINS)
                    if cover and cover not in images_urls:
                        pass
            elif item_type == "pic":
                pic = item_data.get("pic") if isinstance(item_data.get("pic"), dict) else {}
                url = pick_url(pic.get("large") or pic, _IMG_DOMAINS)
                if url and url not in images_urls:
                    images_urls.append(url)

    page_info = data.get("page_info")
    if isinstance(page_info, dict):
        page_type = str(page_info.get("type") or "")
        media_info = page_info.get("media_info")
        if page_type == "video" or isinstance(media_info, dict):
            for url in _video_streams(media_info):
                if url not in videos:
                    videos.append(url)
        for entry in page_info.get("urls") or []:
            if isinstance(entry, dict):
                for url in _video_streams(entry.get("media_info")):
                    if url not in videos:
                        videos.append(url)
    else:
        media_info = data.get("media_info")
        for url in _video_streams(media_info):
            if url not in videos:
                videos.append(url)

    cover = None
    if isinstance(page_info, dict):
        cover = pick_url(page_info.get("page_pic"), _IMG_DOMAINS) or None
    if not cover and images_urls:
        cover = images_urls[0]
    images = [ImageItem(url=url) for url in images_urls]
    if not videos and not images:
        raise NativeParseError("微博内容未包含可发送的媒体")

    title = ""
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=wid,
        videos=videos[:3],
        images=images,
        cover_url=cover,
        author=author,
        raw={"weibo_id": wid},
    )


async def _fetch_hot_comments(
    client: NativeHttpClient, wid: str, limit: int = 8
) -> list[dict[str, Any]]:
    """Best-effort hot comments from the mobile hotflow API; never raises."""
    headers = {
        **IOS_HEADER,
        "Referer": f"https://m.weibo.cn/detail/{wid}",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/plain, */*",
        "MWeibo-Pwa": "1",
    }
    try:
        response = await client.get(
            "https://m.weibo.cn/comments/hotflow",
            headers=headers,
            params={"id": wid, "mid": wid, "max_id_type": "0"},
        )
        payload = response.json()
    except Exception as exc:
        logger.debug("微博热评获取失败：%s", exc)
        return []
    data = payload.get("data") if isinstance(payload, dict) else None
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    comments: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = " ".join(clean_html_text(str(item.get("text") or "")).split())
        if not text and any(
            item.get(key) for key in ("pic", "pic_url", "picture", "sticker")
        ):
            # Sticker-only comments keep a visible marker instead of vanishing.
            text = "[表情包]"
        if not text:
            continue
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        comments.append(
            {
                "author": str(user.get("screen_name") or "").strip(),
                "text": text[:200],
                "likes": to_int(item.get("like_count")),
            }
        )
        if len(comments) >= limit:
            break
    return comments


async def _parse_status(client: NativeHttpClient, wid: str) -> Any:
    url = f"https://m.weibo.cn/statuses/show?id={wid}"
    headers = {
        **IOS_HEADER,
        "Referer": f"https://m.weibo.cn/detail/{wid}",
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/plain, */*",
        "MWeibo-Pwa": "1",
    }
    try:
        response = await client.get(url, headers=headers)
        payload = response.json()
    except Exception as exc:
        raise NativeParseError(f"请求微博接口失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise NativeParseError("微博接口返回数据异常")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise NativeParseError("微博不存在、已删除或仅粉丝可见")
    media = _status_from_data(data, wid)
    comments = await _fetch_hot_comments(client, wid)
    if comments:
        media.comments = comments
    return media


async def _parse_fid(client: NativeHttpClient, fid: str) -> Any:
    req_url = f"https://h5.video.weibo.com/api/component?page=/show/{fid}"
    headers = {
        **IOS_HEADER,
        "Referer": f"https://h5.video.weibo.com/show/{fid}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json, text/plain, */*",
    }
    body = 'data={"Component_Play_Playinfo":{"oid":"' + fid + '"}}'
    try:
        response = await client.client.post(req_url, content=body, headers=headers)
        payload = response.json()
    except Exception as exc:
        raise NativeParseError(f"请求微博视频接口失败：{exc}") from exc
    data = ((payload or {}).get("data") or {}).get("Component_Play_Playinfo") or {}
    if not isinstance(data, dict) or not data:
        raise NativeParseError("微博视频数据为空或已失效")
    videos: list[str] = []
    urls = data.get("urls")
    if isinstance(urls, dict):
        for value in urls.values():
            if isinstance(value, str):
                candidate = value
                if candidate.startswith("//"):
                    candidate = "https:" + candidate
                elif candidate.startswith("/"):
                    candidate = "https://" + candidate.lstrip("/")
                if candidate.startswith("http") and candidate not in videos:
                    videos.append(candidate)
    stream = data.get("stream_url")
    if isinstance(stream, str) and stream.startswith("http") and stream not in videos:
        videos.append(stream)
    if not videos:
        raise NativeParseError("微博视频未返回可用播放地址")

    cover = str(data.get("cover_image") or "")
    if cover.startswith("//"):
        cover = "https:" + cover
    if not cover.startswith("http"):
        cover = ""
    title_raw = str(data.get("title") or "").strip()
    text = clean_html_text(str(data.get("text") or ""))
    reward = data.get("reward") if isinstance(data.get("reward"), dict) else {}
    user = reward.get("user") if isinstance(reward.get("user"), dict) else {}
    author = (
        AuthorInfo(
            nickname=str(user.get("name") or ""),
            avatar=str(user.get("profile_image_url") or ""),
        )
        if user.get("name")
        else None
    )
    return make_media(
        platform=PLATFORM,
        title=title_raw,
        desc=text or title_raw,
        video_id=fid,
        videos=videos[:3],
        cover_url=cover or None,
        author=author,
        raw={"fid": fid},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    candidate = url
    if host_matches(candidate, ("t.cn",)):
        candidate = await client.resolve_redirect(candidate, headers=IOS_HEADER)
        if not host_matches(candidate, ("weibo.com", "weibo.cn")):
            raise NativeUnsupportedError("短链接跳转到了非微博页面")

    fid_match = re.search(r"video\.weibo\.com/show\?fid=(?P<fid>\d+:\d+)", candidate)
    if fid_match:
        return await _parse_fid(client, fid_match.group("fid"))

    tv_match = _TV_RE.search(candidate)
    if tv_match:
        wid = mid_to_id(tv_match.group("mid"))
        return await _parse_status(client, wid)

    for pattern in _STATUS_PATTERNS:
        match = pattern.search(candidate)
        if match:
            return await _parse_status(client, match.group("wid"))
    raise NativeUnsupportedError("未识别的微博链接")


def extract_status_id(url: str) -> str:
    for pattern in _STATUS_PATTERNS:
        match = pattern.search(url or "")
        if match:
            return match.group("wid")
    return ""