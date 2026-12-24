"""Built-in AcFun (acfun.cn) video / article parser."""

from __future__ import annotations

import html as _html
import json
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..emoji_compat import emoji_from_img, normalize_emoji_text
from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "AcFun"
BASE_URL = "https://www.acfun.cn"
VIDEO_PATH_RE = re.compile(r"^/v/ac([0-9]+)(?:_[1-9][0-9]*)?/?$", re.I)
ARTICLE_PATH_RE = re.compile(r"^/a/ac([0-9]+)/?$", re.I)
SHARE_PATH_RE = re.compile(r"^/v/?$", re.I)
ARTICLE_API = f"{BASE_URL}/rest/pc-direct/article/info"
PLAY_API = f"{BASE_URL}/rest/pc-direct/play/playInfo/ksPlayJson"
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8",
}


def _identity(url: str) -> tuple[str, str]:
    """Return (kind, id) where kind is ``video`` or ``article``."""
    if not isinstance(url, str) or not url.strip():
        return "", ""
    value = _html.unescape(url.strip())
    if value.startswith("//"):
        value = "https:" + value
    elif "://" not in value:
        value = "https://" + value
    try:
        parsed = urlparse(value)
    except Exception:
        return "", ""
    host = (parsed.hostname or "").lower()
    if host not in {"acfun.cn", "www.acfun.cn", "m.acfun.cn"}:
        return "", ""
    path = parsed.path or ""
    match = VIDEO_PATH_RE.fullmatch(path)
    if match:
        return "video", match.group(1)
    match = ARTICLE_PATH_RE.fullmatch(path)
    if match:
        return "article", match.group(1)
    if SHARE_PATH_RE.fullmatch(path):
        share_id = (parse_qs(parsed.query).get("ac") or [""])[0]
        if re.fullmatch(r"[0-9]+(?:_[1-9][0-9]*)?", share_id):
            return "video", share_id.split("_", 1)[0]
    return "", ""


def matches(url: str) -> bool:
    return host_matches(url, ("acfun.cn",)) and bool(_identity(url)[1])


def _media_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    if text.startswith(("http://", "https://")):
        return text
    return ""


def _extract_state(page: str) -> tuple[str, dict[str, Any]]:
    kinds = {"videoInfo": "video", "articleInfo": "article"}
    match = re.search(r"window\.(videoInfo|articleInfo)\s*=\s*", page or "")
    if not match:
        raise NativeParseError("AcFun 页面缺少可解析的数据")
    try:
        value, _ = json.JSONDecoder().raw_decode(page[match.end():].lstrip())
    except Exception as exc:
        raise NativeParseError("AcFun 页面内嵌数据格式错误") from exc
    if not isinstance(value, dict):
        raise NativeParseError("AcFun 页面内嵌数据不是对象")
    return kinds[match.group(1)], value


def _video_candidates(current: dict[str, Any]) -> list[str]:
    def num(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except Exception:
            return 0

    result: list[str] = []
    seen: set[str] = set()
    for key in ("ksPlayJson", "ksPlayJsonHevc"):
        payload = current.get(key)
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                continue
        if not isinstance(payload, dict):
            continue
        adaptations = payload.get("adaptationSet")
        if not isinstance(adaptations, list):
            continue
        reps: list[dict[str, Any]] = []
        for adaptation in adaptations:
            if isinstance(adaptation, dict) and isinstance(adaptation.get("representation"), list):
                reps.extend(r for r in adaptation["representation"] if isinstance(r, dict))
        reps.sort(
            key=lambda item: (
                num(item.get("width")) * num(item.get("height")),
                num(item.get("maxBitrate")),
                num(item.get("avgBitrate")),
                1 if ".mp4" in str(item.get("url") or "").lower() else 0,
            ),
            reverse=True,
        )
        for rep in reps:
            values = [rep.get("url")]
            backups = rep.get("backupUrl")
            if isinstance(backups, list):
                values.extend(backups)
            elif isinstance(backups, str):
                values.append(backups)
            for value in values:
                url = _media_url(value)
                if url and url not in seen:
                    seen.add(url)
                    result.append(url)
    return result


def _cover_candidates(state: dict[str, Any]) -> list[str]:
    values: list[Any] = []
    urls = state.get("coverCdnUrls")
    if isinstance(urls, list):
        values.extend(item.get("url") if isinstance(item, dict) else item for item in urls)
    values.append(state.get("coverUrl"))
    info = state.get("coverImgInfo")
    if isinstance(info, dict):
        values.append(info.get("thumbnailImageCdnUrl"))
        for name in ("originImage", "expandedImage", "smallSharedImage", "thumbnailImage"):
            image = info.get(name)
            if isinstance(image, dict) and isinstance(image.get("cdnUrls"), list):
                values.extend(i.get("url") for i in image["cdnUrls"] if isinstance(i, dict))
    result: list[str] = []
    for value in values:
        url = _media_url(value)
        if url and url not in result:
            result.append(url)
    return result


class _Content(HTMLParser):
    _BLOCKS = {"p", "div", "section", "article", "li", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.images: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in {"script", "style", "noscript", "template"}:
            self._hidden += 1
            return
        if self._hidden:
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "img":
            url = ""
            for key in ("data-original", "data-src", "src"):
                url = _media_url(values.get(key))
                if url:
                    break
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            token = emoji_from_img(attr_map, url or str(values.get("src") or ""))
            if token:
                self.parts.append(token)
            elif url and url not in self.images:
                self.images.append(url)
        elif tag in {"span", "i", "em"}:
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            if attr_map.get("data-emoji"):
                token = emoji_from_img(attr_map, "")
                if token:
                    self.parts.append(token)
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "template"}:
            self._hidden = max(0, self._hidden - 1)
            return
        if not self._hidden and tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)

    def text(self) -> str:
        lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in "".join(self.parts).splitlines()]
        return normalize_emoji_text("\n".join(line for line in lines if line))


async def _fetch_page(client: NativeHttpClient, url: str) -> str:
    response = await client.get(url, headers={**_HEADERS, "Referer": BASE_URL + "/"})
    if response.status_code >= 400:
        raise NativeParseError(f"AcFun 页面请求失败（HTTP {response.status_code}）")
    final = str(response.url)
    kind, ident = _identity(final)
    if not ident:
        raise NativeParseError("AcFun 页面重定向到不支持的地址")
    return response.text


async def _parse_video(client: NativeHttpClient, ident: str, state: dict[str, Any], canonical: str) -> Any:
    current = state.get("currentVideoInfo") if isinstance(state.get("currentVideoInfo"), dict) else None
    if not current or not current.get("id"):
        raise NativeParseError("AcFun 页面缺少当前视频信息，分 P 可能不存在")
    videos = _video_candidates(current)
    if not videos:
        try:
            payload = await client.get_json(
                PLAY_API,
                headers={**_HEADERS, "Referer": canonical},
                params={
                    "videoId": str(current["id"]),
                    "resourceId": ident,
                    "resourceType": "2",
                    "mkey": str(state.get("mkey") or ""),
                },
            )
        except Exception as exc:
            raise NativeParseError(f"AcFun 播放信息请求失败：{type(exc).__name__}") from exc
        if isinstance(payload, dict) and payload.get("result") == 0:
            play_info = payload.get("playInfo") if isinstance(payload.get("playInfo"), dict) else {}
            for key in ("ksPlayJson", "ksPlayJsonHevc"):
                if play_info.get(key):
                    current[key] = play_info.get(key)
            videos = _video_candidates(current)
    if not videos:
        raise NativeParseError("AcFun 未找到可用视频地址，内容可能已删除或访问受限（HLS 流暂不支持）")

    title = str(state.get("title") or current.get("title") or "").strip()
    if not title:
        raise NativeParseError("AcFun 视频缺少标题")
    playlist = state.get("videoList")
    if isinstance(playlist, list) and len(playlist) > 1 and current.get("title") and current["title"] != title:
        title = f"{title} - {current['title']}"

    user = state.get("user") if isinstance(state.get("user"), dict) else {}
    covers = _cover_candidates(state)
    desc = str(state.get("description") or state.get("introduction") or "").strip()
    duration = current.get("durationMillis") or state.get("durationMillis")
    if isinstance(duration, (int, float)) and duration > 0:
        seconds = int(duration / 1000)
        desc = (desc + "\n\n" if desc else "") + f"时长：{seconds // 60:02d}:{seconds % 60:02d}"

    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc or title,
        video_id=f"ac{ident}",
        videos=videos,
        cover_url=covers[0] if covers else None,
        author=AuthorInfo(
            nickname=str(user.get("name") or "").strip(),
            author_id=str(user.get("id") or user.get("userId") or "").strip(),
            avatar=_media_url(user.get("headUrl")),
        )
        if (user.get("name") or user.get("id"))
        else None,
        raw={"url": canonical, "source": "page", "duration_ms": duration},
    )


def _parse_article(client: NativeHttpClient, ident: str, state: dict[str, Any], canonical: str) -> Any:
    parts = state.get("parts") if isinstance(state.get("parts"), list) else []
    content = _Content()
    html_body = "\n".join(
        str(part.get("content") or "") for part in parts if isinstance(part, dict)
    )
    if html_body:
        try:
            content.feed(html_body)
            content.close()
        except Exception:
            pass
    text = content.text()
    images = [ImageItem(url=u) for u in content.images]
    if not images:
        for cover in _cover_candidates(state)[:1]:
            images.append(ImageItem(url=cover))
    title = str(state.get("title") or "").strip()
    desc = text[:1500] if text else str(state.get("description") or "").strip()
    if not title and not desc and not images:
        raise NativeParseError("AcFun 动态未解析到可用内容")
    user = state.get("user") if isinstance(state.get("user"), dict) else {}
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc or title,
        video_id=f"ac{ident}",
        images=images,
        cover_url=images[0].url if images else None,
        author=AuthorInfo(
            nickname=str(user.get("name") or "").strip(),
            author_id=str(user.get("id") or user.get("userId") or "").strip(),
            avatar=_media_url(user.get("headUrl")),
        )
        if (user.get("name") or user.get("id"))
        else None,
        raw={"url": canonical, "source": "page"},
    )


async def _parse_page_meta(client: NativeHttpClient, canonical: str) -> Any:
    try:
        response = await client.get(canonical, headers={**_HEADERS, "Referer": BASE_URL + "/"})
    except Exception:
        return None
    if response.status_code >= 400:
        return None
    page = response.text
    title = meta_content(page, "og:title") or meta_content(page, "title")
    if not title:
        return None
    desc = meta_content(page, "og:description") or meta_content(page, "description") or title
    cover = meta_content(page, "og:image")
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=canonical.rsplit("/", 1)[-1],
        cover_url=cover if cover.startswith("http") else None,
        raw={"url": canonical, "source": "html"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    kind, ident = _identity(url)
    if not ident:
        raise NativeParseError("不支持的 AcFun 链接")
    canonical = f"{BASE_URL}/{'v' if kind == 'video' else 'a'}/ac{ident}"
    try:
        page = await _fetch_page(client, canonical)
        page_kind, state = _extract_state(page)
    except NativeParseError:
        page_kind, state = "", {}
    if not state and kind == "video":
        # Share entries (/v/?ac=) may actually point to an article.
        try:
            payload = await client.get_json(
                ARTICLE_API, headers={**_HEADERS, "Referer": canonical}, params={"articleId": ident}
            )
            if isinstance(payload, dict) and payload.get("result") == 0:
                page_kind = "article"
                state = payload.get("article") if isinstance(payload.get("article"), dict) else payload
        except Exception:
            state = {}
    if not state:
        fallback = await _parse_page_meta(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError("AcFun 内容不存在、已删除或访问受限")
    if page_kind == "article":
        return _parse_article(client, ident, state, f"{BASE_URL}/a/ac{ident}")
    return await _parse_video(client, ident, state, canonical)