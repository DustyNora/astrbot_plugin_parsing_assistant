"""Built-in Miyoushe (米游社) post parser using the public post API."""

from __future__ import annotations

import json
import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    MOBILE_UA,
    NativeHttpClient,
    NativeParseError,
    extract_html_content,
    host_matches,
    make_media,
)

PLATFORM = "米游社"
API_URL = "https://bbs-api.miyoushe.com/post/wapi/getPostFull"
_MEDIA_DOMAINS = ("miyoushe.com", "mihoyo.com")
_POST_RE = re.compile(
    r"miyoushe\.com/(?P<game>[a-z0-9-]{1,24})/(?:#/)?(?:article|post)/(?P<id>\d{1,20})",
    re.I,
)
_HEADERS = {
    "User-Agent": MOBILE_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


def matches(url: str) -> bool:
    return host_matches(url, ("miyoushe.com",)) and bool(_POST_RE.search(url or ""))


def _http_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


def _keep(url: str) -> bool:
    return bool(url) and host_matches(url, _MEDIA_DOMAINS)


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    match = _POST_RE.search(url or "")
    if not match:
        raise NativeParseError("不是米游社帖子链接")
    game, post_id = match.group("game"), match.group("id")
    canonical = f"https://www.miyoushe.com/{game}/article/{post_id}"
    headers = {**_HEADERS, "Referer": canonical}
    try:
        response = await client.get(
            API_URL, headers=headers, params={"post_id": post_id}, allow_redirects=False
        )
    except Exception as exc:
        raise NativeParseError(f"请求米游社接口失败：{type(exc).__name__}") from exc
    if response.status_code != 200:
        raise NativeParseError("米游社帖子暂不可用")
    try:
        payload = response.json()
    except Exception as exc:
        raise NativeParseError("米游社帖子数据无效") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    detail = data.get("post") if isinstance(data, dict) else None
    post = detail.get("post") if isinstance(detail, dict) else None
    if not isinstance(payload, dict) or payload.get("retcode") != 0 or not isinstance(post, dict):
        raise NativeParseError("米游社帖子不存在或暂不可访问")
    if str(post.get("post_id") or "") != post_id:
        raise NativeParseError("米游社未返回对应的帖子")

    body = str(post.get("content") or "")
    if body.lstrip().startswith("{"):
        try:
            parsed_body = json.loads(body)
            if isinstance(parsed_body, dict):
                body = str(parsed_body.get("describe") or "")
        except (ValueError, RecursionError):
            pass
    if body.lstrip().startswith("<"):
        body_text, images = extract_html_content(body, canonical, _MEDIA_DOMAINS)
    else:
        body_text, images = body.strip(), []
    for raw_image in [*(post.get("images") or []), post.get("cover") or ""]:
        image = _http_url(raw_image)
        if image and _keep(image) and image not in images:
            images.append(image)

    videos: list[str] = []
    covers: list[str] = []
    for video in (detail.get("vod_list") or []) if isinstance(detail, dict) else []:
        if not isinstance(video, dict):
            continue
        for item in video.get("resolutions") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("format") or "").lower() != "mp4":
                continue
            source = _http_url(item.get("url"))
            if source and _keep(source):
                if source not in videos:
                    videos.append(source)
                break
        cover = _http_url(video.get("cover"))
        if cover and _keep(cover) and cover not in covers:
            covers.append(cover)

    title = str(post.get("subject") or "").strip() or "米游社帖子"
    user = detail.get("user") if isinstance(detail.get("user"), dict) else {}
    nickname = str(user.get("nickname") or "").strip()
    avatar = _http_url(user.get("avatar_url"))
    author = (
        AuthorInfo(nickname=nickname, avatar=avatar if _keep(avatar) else "")
        if nickname
        else None
    )
    stat = detail.get("stat") if isinstance(detail.get("stat"), dict) else {}
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=body_text or title,
        video_id=post_id,
        videos=videos,
        images=[ImageItem(url=u) for u in images[:30]],
        cover_url=covers[0] if covers else (images[0] if images else None),
        author=author,
        raw={
            "url": canonical,
            "created_at": post.get("created_at"),
            "replies": stat.get("reply_num"),
        },
    )