"""Shared HTTP client and helpers for the built-in native parsers."""

from __future__ import annotations

import asyncio
from html import unescape
from html.parser import HTMLParser
import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from astrbot.api import logger

from ..config import PluginSettings
from ..emoji_compat import emoji_from_img, normalize_emoji_text
from ..models import AuthorInfo, ImageItem, ParsedMedia

# Pre-compiled hot-path regexes (avoids recompiling on every parser call).
_RE_SCRIPT_STYLE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_RE_BR = re.compile(r"(?i)<br\s*/?>")
_RE_BLOCK_END = re.compile(r"(?i)</(p|div|li|h[1-6]|blockquote|section)>")
_RE_IMG_TAG = re.compile(r"(?is)<img\b[^>]*>")
_RE_DATA_EMOJI_TAG = re.compile(r"(?is)<(?:span|i|em)\b[^>]*\bdata-emoji\b[^>]*>")
_RE_TAG = re.compile(r"<[^>]+>")
_RE_META_ATTR = re.compile(r"([a-zA-Z_:-]+)\s*=\s*([\"'])(.*?)\2", re.S)
_RE_META_TAG = re.compile(r"<meta\b[^>]*>", re.I)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
)
COMMON_HEADER = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/55.0.2883.87 UBrowser/6.2.4098.3 Safari/537.36"
    )
}
IOS_HEADER = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
    )
}
ANDROID_HEADER = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 15; SM-G998B) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Mobile Safari/537.36"
    )
}


class NativeParseError(Exception):
    """Raised when a native parser recognizes a link but cannot parse it."""

    def __init__(self, message: str, code: str = "NATIVE_PARSE_FAILED") -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    @property
    def retdesc(self) -> str:
        return self.message


class NativeUnsupportedError(NativeParseError):
    """Raised when no built-in parser handles the link."""

    def __init__(self, message: str = "当前链接未匹配内置解析器") -> None:
        super().__init__(message, code="PLATFORM_NOT_SUPPORTED")


def host_matches(url: str, domains: tuple[str, ...] | list[str]) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def to_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def pick_url(value: Any, domains: tuple[str, ...] | None = None) -> str:
    """Pick the first valid http(s) URL from nested structures."""
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("//"):
            text = "https:" + text
        if text.startswith(("http://", "https://")):
            if domains is None or host_matches(text, domains):
                return text
        return ""
    if isinstance(value, dict):
        for key in ("url_list", "urlList", "urls", "backupUrls", "backup_url", "url"):
            if key in value:
                found = pick_url(value[key], domains)
                if found:
                    return found
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            found = pick_url(item, domains)
            if found:
                return found
    return ""


def collect_urls(value: Any, domains: tuple[str, ...] | None = None) -> list[str]:
    """Collect unique valid URLs preserving order."""
    result: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, str):
            url = pick_url(node, domains)
            if url and url not in result:
                result.append(url)
        elif isinstance(node, dict):
            for key in ("url_list", "urlList", "urls", "backupUrls", "backup_url", "url"):
                if key in node:
                    walk(node[key])
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(value)
    return result


def _attrs_from_tag(tag: str) -> dict[str, str]:
    return {
        m.group(1).lower(): unescape(m.group(3))
        for m in _RE_META_ATTR.finditer(tag or "")
    }


def clean_html_text(html: str, platform: str = "") -> str:
    """Convert an HTML fragment to plain text.

    Inline platform emoji ``<img>`` tags are replaced by their emoji token
    (``[哈哈]`` -> 😄) instead of being stripped, so Weibo / Tieba / WeChat
    bodies keep their small emoji. ``platform`` lets platform-specific emoji
    artwork tokens (e.g. Coolapk ``[cool:流汗滑稽]``) survive normalization.
    """
    if not html:
        return ""
    text = _RE_SCRIPT_STYLE.sub("", str(html))

    def _emoji_or_empty(match: re.Match[str]) -> str:
        tag = match.group(0)
        attrs = _attrs_from_tag(tag)
        url = (
            attrs.get("data-src")
            or attrs.get("data-original")
            or attrs.get("data-actualsrc")
            or attrs.get("data-url")
            or attrs.get("src")
            or ""
        )
        return emoji_from_img(attrs, url) or ""

    text = _RE_IMG_TAG.sub(_emoji_or_empty, text)
    text = _RE_DATA_EMOJI_TAG.sub(
        lambda m: emoji_from_img(_attrs_from_tag(m.group(0)), "") or "", text
    )
    text = _RE_BR.sub("\n", text)
    text = _RE_BLOCK_END.sub("\n", text)
    text = _RE_TAG.sub("", text)
    text = normalize_emoji_text(unescape(text), platform)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def strip_tags(text: str) -> str:
    return clean_html_text(text)


def normalize_url(value: Any, *, force_https: bool = False) -> str:
    """Normalize a URL-ish value to ``http(s)://...``, resolving ``//`` prefixes.

    When ``force_https`` is true, ``http://`` is upgraded to ``https://``.
    """
    if value is None:
        return ""
    text = unescape(str(value).strip())
    if text.startswith("//"):
        text = "https:" + text
    if force_https and text.startswith("http://"):
        text = "https://" + text[len("http://") :]
    return text if text.startswith(("http://", "https://")) else ""


_IMAGE_EMOJI_HINTS = (
    "emoji",
    "emoticon",
    "emotion",
    "sticker",
    "smiley",
    "表情",
)


def _is_emoji_image(attrs: dict[str, str], url: str) -> bool:
    # Class/alt/title wording ("feed-emoji", "表情") plus narrow URL tokens;
    # avoid substring "face" so real photos under paths like "surface/" survive.
    meta = " ".join(
        [
            attrs.get("class", ""),
            attrs.get("alt", ""),
            attrs.get("title", ""),
        ]
    ).lower()
    if any(hint in meta for hint in (*_IMAGE_EMOJI_HINTS, "face")):
        return True
    low_url = url.lower()
    if any(hint in low_url for hint in _IMAGE_EMOJI_HINTS):
        return True
    return any(token in low_url for token in ("/face/", "/face_", "/face-", "icon_", "/icon/"))


def extract_html_image_urls(html: str, *, skip_emoji: bool = True) -> list[str]:
    """Collect ``<img>`` URLs embedded in an HTML fragment (deduped, ordered)."""
    if not html or "<" not in str(html):
        return []
    urls: list[str] = []
    for match in _RE_IMG_TAG.finditer(str(html)):
        attrs = _attrs_from_tag(match.group(0))
        raw = (
            attrs.get("data-original")
            or attrs.get("data-src")
            or attrs.get("data-actualsrc")
            or attrs.get("src")
            or ""
        )
        url = normalize_url(raw)
        if not url or (skip_emoji and _is_emoji_image(attrs, url)):
            continue
        if url not in urls:
            urls.append(url)
    return urls


_IMAGE_DICT_KEYS = (
    "url",
    "uri",
    "src",
    "img_src",
    "imgSrc",
    "img_url",
    "imgUrl",
    "pic",
    "picUrl",
    "imageUrl",
    "origin_url",
    "originUrl",
    "large",
    "medium",
    "thumb_url",
    "thumbUrl",
    "display_url",
    "displayUrl",
    "download_url",
    "url_list",
    "urlList",
)


def collect_image_urls(*values: Any, limit: int = 4) -> list[str]:
    """Collect image URLs from loosely structured API values.

    Accepts strings, dicts (``url``/``uri``/``img_src``/``origin_url`` ...),
    and nested lists; keeps order, dedupes and stops at ``limit``.
    """
    found: list[str] = []

    def add(value: Any, depth: int) -> None:
        if len(found) >= limit or value is None or depth > 4:
            return
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return
            if raw.startswith(("{", "[")):
                try:
                    add(json.loads(raw), depth + 1)
                except (ValueError, TypeError):
                    pass
                return
            url = normalize_url(raw)
            if url and url not in found:
                found.append(url)
            return
        if isinstance(value, dict):
            for key in _IMAGE_DICT_KEYS:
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

    for value in values:
        add(value, 0)
        if len(found) >= limit:
            break
    return found


def format_duration(seconds: Any) -> str:
    """Format a duration in seconds as ``mm:ss``; empty for non-positive input."""
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    return f"{total // 60:02d}:{total % 60:02d}"


def format_words(value: Any) -> str:
    """Format a word count as ``N 字`` / ``N.N 万字``; empty for non-positive input."""
    try:
        words = int(str(value))
    except (TypeError, ValueError):
        return ""
    if words <= 0:
        return ""
    if words >= 10000:
        return f"{words / 10000:.1f} 万字"
    return f"{words} 字"


def json_string_field(page: str, key: str) -> str:
    """Return the first ``"key": "<string>"`` value found in embedded page JSON.

    Useful for extracting fields from inline scripts without full JSON parsing.
    """
    import json as _json

    source = str(page or "")
    marker = f'"{key}"'
    decoder = _json.JSONDecoder()
    start = 0
    while True:
        index = source.find(marker, start)
        if index < 0:
            return ""
        cursor = index + len(marker)
        while cursor < len(source) and source[cursor] in " \t\r\n":
            cursor += 1
        if cursor < len(source) and source[cursor] == ":":
            cursor += 1
            while cursor < len(source) and source[cursor] in " \t\r\n":
                cursor += 1
            if cursor < len(source) and source[cursor] == '"':
                try:
                    value, _ = decoder.raw_decode(source[cursor:])
                except ValueError:
                    value = ""
                if isinstance(value, str) and value.strip():
                    return value
        start = index + len(marker)


class _ContentCollector(HTMLParser):
    """Collect text runs and images from an HTML subtree."""

    def __init__(self, base_url: str, image_domains: tuple[str, ...] | None = None):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.image_domains = image_domains
        self.items: list[tuple[str, str]] = []  # ("text", text) | ("image", url)
        self._buffer: list[str] = []
        self._skip_depth = 0

    def _flush_text(self) -> None:
        text = "".join(self._buffer)
        self._buffer.clear()
        lines = [" ".join(line.split()) for line in text.splitlines()]
        cleaned = "\n".join(line for line in lines if line).strip()
        if cleaned:
            self.items.append(("text", cleaned))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "img":
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            raw_url = ""
            for key in (
                "data-src",
                "data-original",
                "data-actualsrc",
                "data-url",
                "src",
            ):
                value = attr_map.get(key)
                if value and value.strip():
                    raw_url = value.strip()
                    break
            url = urljoin(self.base_url, raw_url) if raw_url else ""
            token = emoji_from_img(attr_map, url or raw_url)
            if token:
                # Keep inline emoji in the text run so sentence order survives.
                self._buffer.append(token)
                return
            if url.startswith("http") and (
                self.image_domains is None or host_matches(url, self.image_domains)
            ):
                self._flush_text()
                self.items.append(("image", url))
            return
        if tag in ("span", "i", "em"):
            attr_map = {str(k).lower(): str(v or "") for k, v in attrs}
            if attr_map.get("data-emoji"):
                token = emoji_from_img(attr_map, "")
                if token:
                    self._buffer.append(token)
                    return
        if tag in ("p", "div", "section", "li", "br", "blockquote", "h1", "h2", "h3", "h4"):
            self._buffer.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style", "noscript"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag in ("p", "div", "section", "li", "blockquote", "h1", "h2", "h3", "h4"):
            self._buffer.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth and data:
            self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._flush_text()


def extract_html_content(
    html: str,
    base_url: str,
    image_domains: tuple[str, ...] | None = None,
) -> tuple[str, list[str]]:
    """Return (plain_text, image_urls) extracted from an HTML fragment."""
    parser = _ContentCollector(base_url, image_domains)
    try:
        parser.feed(html or "")
        parser.close()
    except Exception as exc:  # malformed html should never crash a parse
        logger.debug("解析 HTML 片段失败：%s", exc)
        return clean_html_text(html), []
    texts: list[str] = []
    images: list[str] = []
    for kind, value in parser.items:
        if kind == "text":
            if value not in texts:
                texts.append(value)
        elif value not in images:
            images.append(value)
    return normalize_emoji_text("\n".join(texts).strip()), images


_RETIRED_TASKS: "set[asyncio.Task[Any]]" = set()


class NativeHttpClient:
    """Small async HTTP helper shared by all built-in parsers."""

    def __init__(self, settings: PluginSettings) -> None:
        self.settings = settings
        timeout = httpx.Timeout(
            connect=8.0,
            read=float(max(5, settings.api_timeout)),
            write=20.0,
            pool=8.0,
        )
        limits = httpx.Limits(
            max_connections=64,
            max_keepalive_connections=24,
            keepalive_expiry=30.0,
        )
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "limits": limits,
            "headers": {
                "User-Agent": DEFAULT_UA,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
                "Accept-Encoding": "gzip, deflate",
            },
        }
        self._client: httpx.AsyncClient | None = None
        self._direct_client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._direct_client_loop: asyncio.AbstractEventLoop | None = None
        self._client_proxy: str = settings.proxy or ""
        self._proxy = settings.proxy
        self._kwargs = kwargs
        # Per-loop per-host concurrency gates + named helpers (loop-keyed so a
        # client shared by the bot loop and WebUI loop never raises
        # "bound to a different event loop").
        self._host_semaphores: dict[tuple[Any, str], asyncio.Semaphore] = {}
        self._locks: dict[tuple[Any, str], asyncio.Lock] = {}
        self.state: dict[str, Any] = {}
        self._max_per_host = max(2, min(6, settings.download_concurrency or 4))

    @staticmethod
    def _running_loop() -> asyncio.AbstractEventLoop | None:
        try:
            return asyncio.get_running_loop()
        except RuntimeError:
            return None

    @staticmethod
    def _retire_client(client: httpx.AsyncClient, owner_loop: asyncio.AbstractEventLoop | None) -> None:
        """Best-effort async close of a client on the loop that owns it."""
        if client.is_closed:
            return

        async def _close() -> None:
            try:
                await client.aclose()
            except Exception:
                pass

        try:
            target = owner_loop if (owner_loop is not None and not owner_loop.is_closed()) else None
            current = NativeHttpClient._running_loop()
            if target is not None and target is not current:
                target.call_soon_threadsafe(lambda: target.create_task(_close()))
            elif current is not None:
                task = current.create_task(_close())
                _RETIRED_TASKS.add(task)
                task.add_done_callback(_RETIRED_TASKS.discard)
        except Exception:
            pass

    def lock(self, name: str) -> asyncio.Lock:
        loop = self._running_loop()
        key = (loop, name)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            if len(self._locks) > 512:
                self._locks.clear()
            self._locks[key] = lock
        return lock

    def _host_semaphore(self, url: str) -> asyncio.Semaphore:
        try:
            host = (urlparse(url).netloc or "default").lower()
        except Exception:
            host = "default"
        self._max_per_host = max(2, min(6, getattr(self.settings, "download_concurrency", 8) or 8))
        loop = self._running_loop()
        key = (loop, host)
        sem = self._host_semaphores.get(key)
        if sem is None:
            sem = asyncio.Semaphore(self._max_per_host)
            if len(self._host_semaphores) > 256:
                self._host_semaphores.clear()
            self._host_semaphores[key] = sem
        return sem

    @property
    def client(self) -> httpx.AsyncClient:
        loop = self._running_loop()
        proxy = str(getattr(self.settings, "proxy", "") or "")
        self._proxy = proxy
        if (
            self._client is not None
            and not self._client.is_closed
            and (self._client_loop is not loop or self._client_proxy != proxy)
        ):
            self._retire_client(self._client, self._client_loop)
            self._client = None
        if self._client is None or self._client.is_closed:
            if proxy:
                try:
                    self._client = httpx.AsyncClient(proxy=proxy, **self._kwargs)
                except TypeError:  # httpx < 0.26
                    self._client = httpx.AsyncClient(
                        proxies=proxy, **self._kwargs
                    )
            else:
                self._client = httpx.AsyncClient(**self._kwargs)
            self._client_loop = loop
            self._client_proxy = proxy
        return self._client

    def _direct(self) -> httpx.AsyncClient:
        loop = self._running_loop()
        if (
            self._direct_client is not None
            and not self._direct_client.is_closed
            and self._direct_client_loop is not loop
        ):
            self._retire_client(self._direct_client, self._direct_client_loop)
            self._direct_client = None
        if self._direct_client is None or self._direct_client.is_closed:
            self._direct_client = httpx.AsyncClient(**self._kwargs)
            self._direct_client_loop = loop
        return self._direct_client

    async def close(self) -> None:
        for client in (self._client, self._direct_client):
            if client is not None and not client.is_closed:
                try:
                    await client.aclose()
                except Exception:
                    pass
        self._client = None
        self._direct_client = None
        self._client_loop = None
        self._direct_client_loop = None
        self._host_semaphores.clear()
        self._locks.clear()

    def reset_cookies(self) -> None:
        try:
            self.client.cookies.clear()
        except Exception:
            pass

    def _merge_cookie(
        self, url: str, headers: dict[str, str] | None, use_cookie: bool = True
    ) -> dict[str, str] | None:
        """Attach a user-configured per-platform Cookie header when available."""
        if not use_cookie:
            return headers
        cookies = getattr(self.settings, "platform_cookies", None) or {}
        if not cookies:
            return headers
        try:
            from ..links import match_platform_label

            label = match_platform_label(url) or ""
        except Exception:
            label = ""
        cookie = (
            cookies.get(label)
            or cookies.get("默认")
            or cookies.get("default")
            or ""
        )
        if not cookie:
            return headers
        merged = dict(headers or {})
        existing = ""
        for key in list(merged):
            if key.lower() == "cookie":
                existing = str(merged.pop(key) or "")
                break
        merged["Cookie"] = f"{existing}; {cookie}".strip("; ") if existing else cookie
        return merged

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        allow_redirects: bool = True,
        timeout: float | None = None,
        use_cookie: bool = True,
    ) -> httpx.Response:
        kwargs: dict[str, Any] = {
            "headers": self._merge_cookie(url, headers, use_cookie),
            "params": params,
            "follow_redirects": allow_redirects,
        }
        if timeout is not None:
            kwargs["timeout"] = timeout
        async with self._host_semaphore(url):
            try:
                return await self.client.get(url, **kwargs)
            except httpx.HTTPError as exc:
                # 配置的代理不可用（未启动/已关闭/鉴权失败）时自动回退直连一次，
                # 避免因一个失效代理导致所有内置解析全部失败。
                if not self._proxy or not isinstance(
                    exc,
                    (
                        httpx.ProxyError,
                        httpx.ConnectError,
                        httpx.ConnectTimeout,
                    ),
                ):
                    raise
                logger.warning(
                    "通过代理访问失败（%s），自动改用直连重试：%s", exc, url[:120]
                )
            return await self._direct().get(url, **kwargs)

    async def get_text(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        allow_redirects: bool = True,
        use_cookie: bool = True,
    ) -> tuple[str, str]:
        response = await self.get(
            url, headers=headers, allow_redirects=allow_redirects, use_cookie=use_cookie
        )
        response.raise_for_status()
        return response.text, str(response.url)

    async def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        allow_redirects: bool = True,
    ) -> Any:
        response = await self.get(
            url, headers=headers, params=params, allow_redirects=allow_redirects
        )
        response.raise_for_status()
        return response.json()

    async def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        allow_redirects: bool = True,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "headers": self._merge_cookie(url, headers),
            "json": json_body,
            "follow_redirects": allow_redirects,
        }
        async with self._host_semaphore(url):
            response = await self.client.post(url, **kwargs)
        response.raise_for_status()
        return response.json()

    async def resolve_redirect(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        max_hops: int = 8,
        use_cookie: bool = True,
    ) -> str:
        """Follow redirects manually and return the final URL."""
        current = url
        for _ in range(max_hops):
            try:
                response = await self.get(
                    current,
                    headers=headers,
                    allow_redirects=False,
                    use_cookie=use_cookie,
                )
            except Exception:
                return current
            location = response.headers.get("Location") or response.headers.get("location")
            if response.status_code in (301, 302, 303, 307, 308) and location:
                current = urljoin(current, location)
                continue
            return current
        return current


def _extract_json_dict(source: str, start: int, sanitize_undefined: bool) -> dict[str, Any]:
    """Scan a balanced ``{...}`` JSON object from ``start`` and decode it."""
    import json as _json

    brace = source.find("{", start)
    if brace < 0:
        return {}
    depth = 0
    in_str = False
    quote = ""
    escape = False
    end = -1
    for pos in range(brace, len(source)):
        ch = source[pos]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                in_str = False
            continue
        if ch in ('"', "'"):
            in_str = True
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = pos + 1
                break
    if end < 0:
        return {}
    raw = source[brace:end]
    if sanitize_undefined:
        raw = raw.replace("undefined", "null")
    try:
        data = _json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def extract_json_after(html: str, marker: str) -> dict[str, Any]:
    """Extract a JSON object following ``marker`` (e.g. window.__INITIAL_STATE__)."""
    text = html or ""
    index = text.find(marker)
    if index < 0:
        return {}
    eq = text.find("=", index + len(marker))
    start = eq + 1 if eq >= 0 else index + len(marker)
    return _extract_json_dict(text, start, sanitize_undefined=True)


def extract_balanced_json(text: str, marker: str) -> dict[str, Any]:
    """Extract the first balanced JSON object following ``marker``.

    Unlike :func:`extract_json_after`, the marker does not need an ``=`` sign
    before the object (e.g. ``<script id="js-initialData">{...}</script>``).
    """
    source = text or ""
    index = source.find(marker)
    if index < 0:
        return {}
    return _extract_json_dict(source, index + len(marker), sanitize_undefined=False)


def meta_content(html: str, key: str) -> str:
    """Return the ``content`` of a meta tag matched by property or name."""
    target = str(key or "").lower()
    if not target:
        return ""
    for tag_match in _RE_META_TAG.finditer(html or ""):
        attrs = {
            m.group(1).lower(): unescape(m.group(3))
            for m in _RE_META_ATTR.finditer(tag_match.group(0))
        }
        if attrs.get("property", "").lower() == target or attrs.get("name", "").lower() == target:
            return attrs.get("content", "").strip()
    return ""


def extract_first_tag(html: str, tag: str, attr_pattern: str = "") -> str:
    """Return the inner HTML/text of the first matching element.

    ``attr_pattern`` is an optional regex tested against the tag attributes.
    Nested elements of the same tag are balanced by depth.
    """
    tag = tag.lower()
    open_re = re.compile(
        rf"<{tag}\b([^>]*)>", re.I
    )
    attr_re = re.compile(attr_pattern, re.I | re.S) if attr_pattern else None
    for match in open_re.finditer(html or ""):
        if attr_re is not None and not attr_re.search(match.group(1)):
            continue
        start = match.end()
        if match.group(0).rstrip().endswith("/>"):
            return ""
        depth = 1
        token_re = re.compile(rf"<(/?){tag}\b[^>]*>", re.I)
        for token in token_re.finditer(html, start):
            if token.group(1):
                depth -= 1
            elif not token.group(0).rstrip().endswith("/>"):
                depth += 1
            if depth == 0:
                return html[start:token.start()]
        return html[start : start + 20000]
    return ""


def make_media(
    *,
    platform: str,
    title: str = "",
    desc: str = "",
    video_id: str = "",
    videos: list[str] | None = None,
    images: list[ImageItem] | None = None,
    cover_url: str | None = None,
    audio_url: str | None = None,
    author: AuthorInfo | None = None,
    raw: dict[str, Any] | None = None,
    comments: list[dict[str, Any]] | None = None,
) -> ParsedMedia:
    video_list: list[str] = []
    for url in videos or []:
        if url and url not in video_list:
            video_list.append(url)
    image_items: list[ImageItem] = []
    seen_images: set[tuple[str, str | None]] = set()
    for item in images or []:
        key = (item.url, item.live_photo_url)
        if (item.url or item.live_photo_url) and key not in seen_images:
            seen_images.add(key)
            image_items.append(item)
    clean_title = normalize_emoji_text(" ".join(str(title or "").split()), platform)
    clean_desc = normalize_emoji_text(str(desc or "").strip(), platform)
    normalized_comments: list[dict[str, Any]] = []
    for entry in comments or []:
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        item["text"] = normalize_emoji_text(str(item.get("text") or ""), platform)
        normalized_comments.append(item)
    # Do not fabricate a truncated title from the body: body-only posts keep an
    # empty title so cards/summaries can show the full text as body content.
    return ParsedMedia(
        platform=platform,
        video_id=str(video_id or ""),
        title=clean_title,
        desc=clean_desc,
        video_url=video_list[0] if video_list else None,
        video_list=video_list[1:] if len(video_list) > 1 else [],
        audio_url=audio_url or None,
        cover_url=cover_url or None,
        author=author,
        image_list=image_items,
        comments=normalized_comments[:10],
        raw=raw or {},
    )