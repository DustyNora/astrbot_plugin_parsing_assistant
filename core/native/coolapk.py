"""Built-in Coolapk (酷安) feed/app parser.

Uses the anonymous v6 API with the Token V3 client signature (see :mod:`core.native.coolapk_sig`).
Feed details fall back to the signed web share URL JSON when ``/v6/feed/detail`` is
rate-limited, and hot comments (plus shared-comment anchors) come from
``/v6/feed/replyList`` on a best-effort basis.  All failures degrade to the
normal feed content instead of blocking parsing.
"""

from __future__ import annotations

import asyncio
import base64
from html.parser import HTMLParser
import hashlib
import json
import re
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from astrbot.api import logger

from ..emoji_compat import normalize_emoji_text
from ..models import AuthorInfo, ImageItem, truncate_clusters
from .base import (
    NativeHttpClient,
    NativeParseError,
    clean_html_text,
    collect_image_urls,
    extract_html_image_urls,
    host_matches,
    make_media,
    normalize_url,
    to_int,
)
from .coolapk_sig import TokenError, build_headers, load_or_create_device

PLATFORM = "酷安"
BASE_URL = "https://www.coolapk.com"
API_URL = "https://api.coolapk.com/v6"
APP_UA = "Dalvik/2.1.0 (Linux; U; Android 10) +CoolMarket/11.0-2101202"
_APP_ID = "com.coolapk.market"
_APP_SALT = "c67ef5943784d09750dcfbb31020f0ab"
_CONTENT_HOSTS = ("coolapk.com", "coolapk1s.com")
_IMAGE_HOSTS = (
    "coolapk.com",
    "coolapk1s.com",
    "coolapkmarket.com",
    "myapp.com",
    "coolapkcdn.com",
    "gfsrv.net",
)
_IMAGE_HOSTS_HTTPS = ("coolapk.com", "coolapk1s.com", "coolapkmarket.com")
_PATH_RE = re.compile(r"^/(feed|picture|question|vote|article|apk|product|topic|u|user)/([^/?#]+)/?", re.I)
_FEED_KINDS = {"feed", "picture", "question", "vote", "article"}
_COMMENT_ANCHOR_KEYS = (
    "replyid",
    "replyId",
    "reply_id",
    "comment_id",
    "commentId",
    "commentid",
    "cid",
    "rid",
)
_COMMENT_ANCHOR_FRAGMENT_RE = re.compile(r"(?:reply|comment)[_/\-]?(\d{4,})", re.I)
_CAPTCHA_HINTS = ("验证码", "captcha", "风控", "访问频繁", "操作过于频繁")


def matches(url: str) -> bool:
    if not host_matches(url, _CONTENT_HOSTS):
        return False
    try:
        path = urlsplit(url).path or ""
    except Exception:
        return False
    return bool(_PATH_RE.match(path))


def _resolve_content_url(url: str) -> str:
    """Return the resolved Coolapk content URL (keeps share query), or ``""``."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    if "://" not in raw:
        raw = "https://" + raw
    for _ in range(3):
        try:
            parts = urlsplit(raw)
        except Exception:
            return ""
        host = (parts.hostname or "").lower()
        if not any(host == h or host.endswith("." + h) for h in _CONTENT_HOSTS):
            return ""
        path = parts.path or "/"
        if path.rstrip("/") == "/link":
            values = parse_qs(parts.query).get("url", [])
            if len(values) == 1:
                raw = urljoin(BASE_URL + "/", values[0])
                continue
        if not _PATH_RE.match(path):
            return ""
        return raw
    return ""


def _target(url: str) -> tuple[str, str] | None:
    """Return (kind, identity) for a Coolapk share link, unwrapping /link?url=."""
    resolved = _resolve_content_url(url)
    if not resolved:
        return None
    parts = urlsplit(resolved)
    match = _PATH_RE.match(parts.path or "")
    if not match:
        return None
    kind = match.group(1).lower()
    identity = unquote(match.group(2))
    if kind == "user":
        kind = "u"
    if kind == "topic":
        kind = "t"
    if not identity or len(identity) > 200 or re.search(r"[\x00-\x1f/\\]", identity):
        return None
    return kind, identity


def _has_share_token(url: str) -> bool:
    try:
        query = parse_qs(urlsplit(str(url or "")).query)
    except Exception:
        return False
    return any(key in query for key in ("shareKey", "s", "shareUid", "shareFrom"))


def _legacy_headers() -> dict[str, str]:
    """Old md5 token headers kept only as a fallback when bcrypt is missing."""
    timestamp = int(time.time())
    device = str(uuid.uuid4())
    digest = hashlib.md5(str(timestamp).encode()).hexdigest()
    raw = f"token://{_APP_ID}/{_APP_SALT}?{digest}${device}&{_APP_ID}"
    token = hashlib.md5(base64.b64encode(raw.encode())).hexdigest() + device + hex(timestamp)
    return {
        "User-Agent": APP_UA,
        "X-Requested-With": "XMLHttpRequest",
        "X-App-Id": _APP_ID,
        "X-App-Token": token,
        "X-App-Version": "11.0",
        "X-App-Code": "2101202",
        "X-Api-Version": "11",
        "X-Sdk-Int": "29",
        "X-Sdk-Locale": "zh-CN",
    }


def _api_headers() -> dict[str, str]:
    """Token V3 signed headers; falls back to legacy md5 headers without bcrypt."""
    try:
        device = load_or_create_device()
        return build_headers(device)
    except TokenError as exc:
        logger.debug("酷安 Token V3 不可用，降级为旧签名：%s", exc)
    except Exception as exc:  # pragma: no cover - filesystem / bcrypt surprises
        logger.debug("酷安 Token V3 签名异常，降级为旧签名：%s", exc)
    return _legacy_headers()


def _image_url(value: Any) -> str:
    """Normalize a Coolapk image URL.

    Coolapk serves feed pictures from ``image.coolapk.com`` and several CDN
    hosts (``*.coolapk1s.com`` / ``*.gfsrv.net`` ...).  Accept all known
    hosts, upgrade Coolapk's own hosts to HTTPS and reject other domains.
    """
    if not isinstance(value, str):
        return ""
    url = normalize_url(value)
    if not url:
        return ""
    if not host_matches(url, _IMAGE_HOSTS):
        return ""
    if url.startswith("http://") and host_matches(url, _IMAGE_HOSTS_HTTPS):
        url = "https://" + url[len("http://") :]
    return url


def _is_captcha_message(text: str) -> bool:
    low = str(text or "").lower()
    return any(hint.lower() in low for hint in _CAPTCHA_HINTS)


def _payload_error(payload: Any) -> str:
    if not isinstance(payload, dict):
        return "酷安接口返回异常"
    message = str(payload.get("message") or payload.get("messageStatus") or "").strip()
    return message or "酷安内容不可访问，可能已删除、需要登录或受到访问限制"


async def _fetch_detail(client: NativeHttpClient, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        data = await client.get_json(f"{API_URL}/{endpoint}", headers=_api_headers(), params=params)
    except Exception as exc:
        raise NativeParseError(f"请求酷安接口失败：{type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise NativeParseError("酷安接口返回异常")
    payload = data.get("data")
    if not isinstance(payload, dict):
        raise NativeParseError(_payload_error(data))
    return payload


_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _share_image_url(src: str) -> str:
    url = _image_url(src)
    if url.endswith(".m.jpg"):
        url = url[: -len(".m.jpg")]
    return url


class _SharePageParser(HTMLParser):
    """Extract feed title/author/content/images from a server-rendered share page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page_title: list[str] = []
        self.title_parts: list[str] = []
        self.author_parts: list[str] = []
        self.content_parts: list[str] = []
        self.content_images: list[str] = []
        self.media_images: list[str] = []
        self.avatar = ""
        self._in_title_tag = False
        self._title_depth = 0
        self._author_depth = 0
        self._content_depth = 0
        self._avatar_depth = 0
        self._author_p = False
        self._author_p_done = False
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip += 1
            return
        if self._skip:
            return
        clean_attrs = {str(k).lower(): (v or "") for k, v in attrs}
        classes = clean_attrs.get("class", "").split()
        if tag == "title":
            self._in_title_tag = True
            return
        if tag == "div":
            if self._title_depth:
                self._title_depth += 1
            elif "message-title" in classes:
                self._title_depth = 1
            if self._author_depth:
                self._author_depth += 1
            elif "username-item" in classes:
                self._author_depth = 1
            if self._content_depth:
                self._content_depth += 1
            elif any(c in classes for c in ("feed-article-message", "feed-message")):
                self._content_depth = 1
            if self._avatar_depth:
                self._avatar_depth += 1
            elif "avatar-item" in classes:
                self._avatar_depth = 1
            return
        if tag == "p" and self._author_depth and not self._author_p_done:
            self._author_p = True
            self._author_p_done = True
            return
        if tag == "br":
            if self._content_depth:
                self.content_parts.append("\n")
            return
        if tag != "img":
            return
        src = clean_attrs.get("data-original") or clean_attrs.get("data-src") or clean_attrs.get("src") or ""
        if self._avatar_depth and src and not self.avatar:
            self.avatar = normalize_url(src)
            return
        if self._content_depth:
            if "feed-emoji" in classes or "emoji" in classes or "/emoticons/" in src:
                alt = clean_attrs.get("alt", "").strip()
                if alt:
                    self.content_parts.append(f"[{alt}]")
            elif src:
                url = _share_image_url(src)
                if url and url not in self.content_images:
                    self.content_images.append(url)
            return
        if any("message-image" in c for c in classes):
            url = _share_image_url(src)
            if url and url not in self.media_images:
                self.media_images.append(url)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            if self._skip:
                self._skip -= 1
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title_tag = False
            return
        if tag == "p":
            if self._author_p:
                self._author_p = False
            if self._content_depth:
                self.content_parts.append("\n")
            return
        if tag == "div":
            if self._title_depth:
                self._title_depth -= 1
            if self._author_depth:
                self._author_depth -= 1
            if self._content_depth:
                self._content_depth -= 1
            if self._avatar_depth:
                self._avatar_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title_tag:
            self.page_title.append(data)
        elif self._title_depth:
            self.title_parts.append(data)
        elif self._author_p:
            self.author_parts.append(data)
        elif self._content_depth:
            self.content_parts.append(data)


def _parse_share_page_html(html: str, feed_id: str) -> dict[str, Any] | None:
    if not html or not isinstance(html, str):
        return None
    parser = _SharePageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        logger.debug("酷安分享页 HTML 解析失败：%s", exc)
        return None

    title = " ".join("".join(parser.title_parts).split())
    author = " ".join("".join(parser.author_parts).split())
    page_title = " ".join("".join(parser.page_title).split())
    if not author:
        match = re.search(r"来自\s+(.+?)\s*-\s*酷安\s*$", page_title)
        if match:
            author = match.group(1).strip()

    raw_text = "".join(parser.content_parts).replace("\r", "\n")
    lines = []
    for line in raw_text.splitlines():
        cleaned = re.sub(r"[ \t\u00a0]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    text = "\n".join(lines)

    images: list[str] = []
    for url in [*parser.content_images, *parser.media_images]:
        if url and url not in images:
            images.append(url)
    images = images[:18]
    if not title and not text and not images:
        return None
    return {
        "id": feed_id,
        "message": text,
        "message_title": title,
        "username": author,
        "userAvatar": parser.avatar,
        "picArr": images,
        "feedType": "feed",
        "_source": "web-html",
    }


def _share_page_headers() -> dict[str, str]:
    return {
        "User-Agent": _BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": BASE_URL + "/",
    }


async def _fetch_share_page(
    client: NativeHttpClient, feed_id: str, share_url: str = ""
) -> dict[str, Any] | None:
    """Fetch the web share page, parsing either JSON or server-rendered HTML."""
    url = share_url if _has_share_token(share_url) else f"{BASE_URL}/feed/{feed_id}"
    try:
        response = await client.get(url, headers=_share_page_headers())
    except Exception as exc:
        logger.debug("酷安分享页请求失败：%s", exc)
        return None
    if getattr(response, "status_code", 0) >= 400:
        return None
    payload: Any = None
    try:
        payload = response.json()
    except Exception:
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        data = dict(payload["data"])
        data["_source"] = "web-json"
        return data
    html = getattr(response, "text", "") or ""
    if "<html" in html.lower() or "feed-message" in html or "feed-article-message" in html:
        return _parse_share_page_html(html, feed_id)
    return None


async def _fetch_feed_detail(
    client: NativeHttpClient, feed_id: str, share_url: str = ""
) -> dict[str, Any]:
    """Fetch feed detail: share page HTML/JSON for share links, otherwise API first."""
    errors: list[str] = []

    async def _page_fallback() -> dict[str, Any] | None:
        page = await _fetch_share_page(client, feed_id, share_url)
        if not page:
            return None
        data = dict(page)
        data.setdefault("_source", "web-html")
        return data

    if _has_share_token(share_url):
        page = await _page_fallback()
        if page:
            return page

    try:
        payload = await client.get_json(
            f"{API_URL}/feed/detail", headers=_api_headers(), params={"id": feed_id}
        )
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
            data = dict(payload["data"])
            data["_source"] = "api"
            return data
        errors.append(_payload_error(payload))
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")

    page = await _page_fallback()
    if page:
        return page

    if any(_is_captcha_message(err) for err in errors):
        raise NativeParseError("酷安接口当前要求验证码（访问被风控），请稍后再试")
    detail = next((err for err in errors if err and "HTTP" not in err and "Error" not in err), "")
    raise NativeParseError(detail or "酷安内容不可访问，可能已删除、需要登录或受到访问限制")


def comment_anchor_from_url(url: str) -> str:
    """Extract the shared comment (reply) id from a Coolapk link, if any."""
    try:
        parsed = urlsplit(str(url or ""))
    except Exception:
        return ""
    query = parse_qs(parsed.query or "")
    for key in _COMMENT_ANCHOR_KEYS:
        for value in query.get(key, []):
            text = str(value).strip()
            if text.isdigit() and text != "0":
                return text
    fragment = parsed.fragment or ""
    match = _COMMENT_ANCHOR_FRAGMENT_RE.search(fragment)
    if match:
        return match.group(1)
    return ""


def _feed_content(feed: dict[str, Any], include_source: bool = True, depth: int = 0) -> tuple[str, list[str]]:
    """Return (plain text, image urls) from a feed detail payload."""
    images: list[str] = []
    parts: list[str] = []

    def add_image(value: Any) -> None:
        image = _image_url(value)
        if image and image not in images:
            images.append(image)

    raw = feed.get("message_raw_output")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    structured = isinstance(raw, list) and any(
        isinstance(item, dict)
        and item.get("type") in {"text", "image", "img", "picture", "shareUrl"}
        for item in raw
    )
    if structured:
        for item in raw:
            if not isinstance(item, dict):
                if isinstance(item, str) and item.strip():
                    parts.append(item + "\n")
                continue
            kind = item.get("type")
            if kind in {"image", "img", "picture"}:
                for image in collect_image_urls(item, limit=6):
                    add_image(image)
                caption = item.get("description") or item.get("caption")
                if isinstance(caption, str) and caption.strip():
                    parts.append("\n" + caption.strip() + "\n")
            elif kind == "text":
                message = item.get("message")
                if isinstance(message, str) and message.strip():
                    parts.append(clean_html_text(message, PLATFORM) + "\n")
                    for image in extract_html_image_urls(message):
                        add_image(image)
            elif kind == "shareUrl":
                title = item.get("title")
                if isinstance(title, str) and title.strip():
                    parts.append(title.strip() + "\n")
                link = str(item.get("url") or "").strip()
                if link.startswith(("http://", "https://")):
                    parts.append(link + "\n")
            else:
                # Unknown rich block: keep its caption/text and any image fields
                # instead of dropping the whole structured body.
                message = item.get("message") or item.get("text")
                if isinstance(message, str) and message.strip():
                    parts.append(clean_html_text(message, PLATFORM) + "\n")
                    for image in extract_html_image_urls(message):
                        add_image(image)
                for image in collect_image_urls(
                    item.get("images"),
                    item.get("picArr"),
                    item.get("pics"),
                    item.get("pic"),
                    limit=4,
                ):
                    add_image(image)
    else:
        message = feed.get("message")
        if isinstance(message, str) and message.strip():
            parts.append(clean_html_text(message, PLATFORM) + "\n")
            for image in extract_html_image_urls(message):
                add_image(image)

    attachments = feed.get("picArr")
    # ``picArr`` may be a list, a dict/list JSON string (web detail) or a
    # single URL; collect_image_urls normalizes all of these shapes.
    for candidate in collect_image_urls(attachments, limit=12):
        add_image(candidate)
    if not images:
        for candidate in collect_image_urls(
            feed.get("pics"), feed.get("pic"), limit=12
        ):
            add_image(candidate)

    vote = feed.get("vote")
    if isinstance(vote, dict):
        vote_title = vote.get("message_title")
        if isinstance(vote_title, str) and vote_title.strip():
            parts.append("\n投票：" + vote_title.strip() + "\n")
        options = vote.get("options")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, dict) and isinstance(option.get("title"), str):
                    count = option.get("total_select_num")
                    label = option["title"].strip()
                    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                        label += f"（{count} 票）"
                    parts.append("· " + label + "\n")

    if feed.get("feedType") == "rating" and isinstance(feed.get("star"), (int, float)):
        parts.append(f"\n评分：{feed['star']}\n")

    source = feed.get("sourceFeed")
    forward_id = str(feed.get("forwardid") or "").strip()
    if (
        include_source
        and depth < 1
        and isinstance(source, dict)
        and forward_id
        and str(source.get("id")) == forward_id
    ):
        source_desc, source_images = _feed_content(source, include_source=False, depth=depth + 1)
        source_author = str(source.get("username") or "未知作者").strip()
        parts.append(f"\n转发自 {source_author}：{BASE_URL}/feed/{forward_id}\n")
        source_title = source.get("message_title")
        if isinstance(source_title, str) and source_title.strip():
            parts.append(source_title.strip() + "\n")
        for image in source_images:
            add_image(image)
        if source_desc:
            parts.append(source_desc + "\n")

    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in "".join(parts).splitlines()]
    text = "\n".join(line for line in lines if line).strip()
    return text, images


def _reply_rows(item: dict[str, Any]) -> list[dict[str, Any]]:
    raw = item.get("replyRows")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def _reply_target(item: dict[str, Any]) -> str:
    for key in (
        "replied_username",
        "reply_to",
        "replyTo",
        "replyUserName",
        "toUsername",
        "tousername",
    ):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _comment_entry(
    item: dict[str, Any], *, anchor_id: str = "", is_reply: bool = False, reply_to: str = ""
) -> dict[str, Any] | None:
    raw_message = item.get("message")
    text_raw = raw_message if isinstance(raw_message, str) else ""
    # Comment pictures can live in dedicated fields and/or inside ``message``.
    images: list[str] = []
    candidates = collect_image_urls(
        item.get("pic"),
        item.get("picArr"),
        item.get("pics"),
        item.get("images"),
        item.get("image"),
        item.get("media_pic"),
        item.get("comment_pic"),
        limit=8,
    )
    candidates.extend(extract_html_image_urls(text_raw))
    for candidate in candidates:
        image = _image_url(candidate)
        if image and image not in images:
            images.append(image)
        if len(images) >= 4:
            break
    text = normalize_emoji_text(
        " ".join(clean_html_text(text_raw, PLATFORM).split()), PLATFORM
    ) if text_raw.strip() else ""
    if len(text) > 200:
        text = truncate_clusters(text, 200)
    if not text and not images:
        return None
    entry: dict[str, Any] = {
        "author": str(item.get("username") or "").strip(),
        "text": text,
        "likes": to_int(item.get("likenum")),
    }
    if images:
        entry["images"] = images
    reply_id = str(item.get("id") or item.get("rid") or "").strip()
    if anchor_id and reply_id == anchor_id:
        entry["is_anchor"] = True
    if is_reply:
        entry["is_reply"] = True
        target = reply_to or _reply_target(item)
        if target:
            entry["reply_to"] = target
    return entry


async def _fetch_comments(
    client: NativeHttpClient, feed_id: str, anchor_id: str = "", limit: int = 8
) -> tuple[list[dict[str, Any]], bool]:
    """Hot comments from ``/v6/feed/replyList`` (best effort, never raises)."""
    work = str(feed_id or "").strip()
    if not work.isdigit():
        return [], False
    try:
        response = await client.get(
            f"{API_URL}/feed/replyList",
            headers={**_api_headers(), "Accept": "application/json, text/plain, */*"},
            params={"id": work, "page": "1"},
        )
        if response.status_code >= 400:
            return [], False
        payload = response.json()
    except Exception as exc:
        logger.debug("酷安评论获取失败：%s", exc)
        return [], False
    if not isinstance(payload, dict):
        return [], False
    message = str(payload.get("message") or "")
    if _is_captcha_message(message):
        logger.debug("酷安评论接口触发风控：%s", message)
        return [], False
    rows = payload.get("data")
    if not isinstance(rows, list):
        return [], False

    anchor = str(anchor_id or "").strip()
    found_anchor = False
    # Anchor found inside a root comment's reply rows: keep the parent first.
    parent: dict[str, Any] | None = None
    thread: list[dict[str, Any]] = []
    top: list[tuple[int, dict[str, Any]]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        root_entry = _comment_entry(item, anchor_id=anchor)
        nested_raw = _reply_rows(item)
        nested_entries: list[dict[str, Any]] = []
        for row in nested_raw:
            entry = _comment_entry(
                row,
                anchor_id=anchor,
                is_reply=True,
                reply_to=str(item.get("username") or "").strip(),
            )
            if entry:
                nested_entries.append(entry)
        if root_entry is not None and root_entry.get("is_anchor"):
            found_anchor = True
            top.append((10**9, root_entry))
            for entry in nested_entries:
                top.append((0, entry))
            continue
        nested_anchor = next((e for e in nested_entries if e.get("is_anchor")), None)
        if nested_anchor is not None and parent is None:
            found_anchor = True
            parent = root_entry
            anchor_pos = nested_entries.index(nested_anchor)
            rest_after = [e for e in nested_entries[anchor_pos + 1:] if not e.get("is_anchor")]
            thread = [*([parent] if parent else []), nested_anchor, *rest_after]
            continue
        if root_entry is not None:
            top.append((to_int(item.get("likenum")), root_entry))
        # Only expand nested replies for the anchor thread; otherwise keep root
        # comments concise (matching other platforms' hot-comment behaviour).
    top.sort(key=lambda pair: pair[0], reverse=True)
    if thread:
        ordered = [*thread, *(entry for _, entry in top)]
    else:
        ordered = [entry for _, entry in top]
    # De-duplicate identical author+text pairs (pinned rows can repeat).
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for entry in ordered:
        key = (
            str(entry.get("author") or ""),
            str(entry.get("text") or "")
            or ",".join(str(u) for u in (entry.get("images") or [])[:1]),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)
    return deduped[:limit], found_anchor


async def _attach_comments(
    media: Any,
    task: "asyncio.Task[tuple[list[dict[str, Any]], bool]]",
    anchor_id: str,
) -> Any:
    try:
        comments, found = await task
    except Exception:
        comments, found = [], False
    if comments:
        media.comments = comments[:10]
    if anchor_id:
        raw = getattr(media, "raw", None)
        if isinstance(raw, dict):
            raw["anchor_comment_id"] = anchor_id
            raw["anchor_comment_missing"] = not found
    return media


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    target = _target(url)
    if not target:
        raise NativeParseError("链接不是酷安内容链接")
    kind, identity = target
    resolved_url = _resolve_content_url(url) or url
    if kind in _FEED_KINDS:
        anchor_id = comment_anchor_from_url(url) or comment_anchor_from_url(text)
        comment_task: asyncio.Task[tuple[list[dict[str, Any]], bool]] | None = None
        if identity.isdigit():
            comment_task = asyncio.ensure_future(_fetch_comments(client, identity, anchor_id))
        try:
            feed = await _fetch_feed_detail(client, identity, resolved_url)
        except Exception:
            if comment_task is not None:
                comment_task.cancel()
            raise
        desc, image_urls = _feed_content(feed)
        title = clean_html_text(str(feed.get("message_title") or ""), PLATFORM)
        if not title and not desc and not image_urls:
            if comment_task is not None:
                comment_task.cancel()
            raise NativeParseError("酷安动态未返回可用正文或图片")
        canonical = f"{BASE_URL}/feed/{identity}"
        author = AuthorInfo(
            nickname=str(feed.get("username") or "").strip(),
            author_id=str(feed.get("uid") or "").strip(),
            avatar=_image_url(feed.get("userAvatar")),
        )
        images = [ImageItem(url=item) for item in image_urls]
        raw: dict[str, Any] = {
            "url": canonical,
            "source": feed.get("_source") or "api",
            "feed_type": feed.get("feedType"),
            "likes": feed.get("likenum"),
            "replies": feed.get("replynum"),
            "dateline": feed.get("dateline"),
        }
        media = make_media(
            platform=PLATFORM,
            title=title,
            desc=desc[:2000],
            video_id=identity,
            images=images,
            cover_url=image_urls[0] if image_urls else None,
            author=author if (author.nickname or author.author_id) else None,
            raw=raw,
        )
        if comment_task is not None:
            media = await _attach_comments(media, comment_task, anchor_id)
        return media

    if kind == "apk":
        app = await _fetch_detail(client, "apk/detail", {"id": identity})
        title = str(app.get("title") or app.get("apkname") or identity).strip()
        summary = clean_html_text(str(app.get("summary") or ""), PLATFORM) or title
        logo = _image_url(app.get("logo"))
        images = [ImageItem(url=logo)] if logo else []
        extra_lines = []
        if app.get("version"):
            extra_lines.append(f"版本：{app['version']}")
        if app.get("apk_pub_date") or app.get("publish_date"):
            extra_lines.append(f"更新：{app.get('apk_pub_date') or app.get('publish_date')}")
        if app.get("development_company") or app.get("developer"):
            extra_lines.append(f"开发者：{app.get('development_company') or app.get('developer')}")
        desc = "\n".join([summary, *extra_lines])
        developer = str(app.get("development_company") or app.get("developer") or "").strip()
        author = AuthorInfo(nickname=developer) if developer else None
        return make_media(
            platform=PLATFORM,
            title=title,
            desc=desc,
            video_id=identity,
            images=images,
            cover_url=logo or None,
            author=author,
            raw={
                "url": f"{BASE_URL}/apk/{identity}",
                "source": "api",
                "apkname": app.get("apkname"),
                "version": app.get("version"),
                "download": app.get("download") or app.get("downcount"),
            },
        )

    if kind in {"product", "t"}:
        name = identity
        if kind == "product":
            product = await _fetch_detail(client, "product/detail", {"name": identity})
            name = str(product.get("title") or product.get("product_name") or identity).strip()
            desc = clean_html_text(str(product.get("description") or product.get("summary") or ""), PLATFORM) or name
            images = []
            for key in ("logo", "pic", "cover", "image"):
                image = _image_url(product.get(key))
                if image:
                    images.append(ImageItem(url=image))
                    break
            return make_media(
                platform=PLATFORM,
                title=name,
                desc=desc,
                video_id=identity,
                images=images,
                cover_url=images[0].url if images else None,
                raw={"url": f"{BASE_URL}/product/detail?name={identity}", "source": "api"},
            )
        topic = await _fetch_detail(client, "topic/tagDetail", {"tag": identity})
        name = str(topic.get("title") or topic.get("tag") or identity).strip()
        desc = clean_html_text(str(topic.get("description") or ""), PLATFORM) or f"酷安话题 #{name}#"
        cover = _image_url(topic.get("pic") or topic.get("image") or topic.get("logo"))
        images = [ImageItem(url=cover)] if cover else []
        return make_media(
            platform=PLATFORM,
            title=f"#{name}#",
            desc=desc,
            video_id=identity,
            images=images,
            cover_url=cover or None,
            raw={
                "url": f"{BASE_URL}/t/{identity}",
                "source": "api",
                "follow_num": topic.get("follow_num"),
                "feed_num": topic.get("feed_num"),
            },
        )

    raise NativeParseError("暂不支持解析该类型的酷安链接")