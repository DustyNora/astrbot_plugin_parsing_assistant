"""Built-in Fanqie Novel (番茄小说) parser for book and chapter share pages."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    clean_html_text,
    format_words,
    host_matches,
    make_media,
)

PLATFORM = "番茄小说"
_BASE_URL = "https://fanqienovel.com"
_PAGE_RE = re.compile(r"^/(?:page|reader|inside/page)/(\d+)", re.I)
_READER_RE = re.compile(r"^/reader/(\d+)", re.I)
_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*")
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def matches(url: str) -> bool:
    if not host_matches(url, ("fanqienovel.com",)):
        return False
    try:
        path = urlsplit(url).path or ""
    except Exception:
        return False
    return bool(_PAGE_RE.match(path))


def _initial_state(page: str) -> dict[str, Any]:
    match = _STATE_RE.search(page or "")
    if not match:
        return {}
    try:
        data, _ = json.JSONDecoder().raw_decode(page[match.end() :])
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


async def _fetch_state(client: NativeHttpClient, url: str) -> tuple[str, dict[str, Any]]:
    try:
        response = await client.get(url, headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求番茄小说页面失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"获取番茄小说页面失败（HTTP {response.status_code}）")
    return response.text or "", _initial_state(response.text or "")


async def _parse_book(client: NativeHttpClient, book_id: str) -> Any:
    page, state = await _fetch_state(client, f"{_BASE_URL}/page/{book_id}")
    info = state.get("page") if isinstance(state.get("page"), dict) else {}
    title = str(info.get("bookName") or "").strip()
    if not title:
        match = re.search(r'"bookName"\s*:\s*"([^"]+)"', page)
        title = match.group(1).strip() if match else ""
    if not title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title = re.split(r"完整版在线免费阅读|在线免费阅读|_番茄小说", clean_html_text(match.group(1)) if match else "")[0].strip()
    if not title:
        raise NativeParseError("番茄小说页面未返回书籍信息，可能已下架或链接无效")

    author_name = str(info.get("author") or "").strip()
    abstract = clean_html_text(str(info.get("abstract") or ""))
    description = clean_html_text(str(info.get("description") or ""))
    cover = str(info.get("thumbUrl") or info.get("thumbUri") or "").strip()
    if cover.startswith("//"):
        cover = "https:" + cover
    if not cover.startswith(("http://", "https://")):
        match = re.search(r'"thumbUrl"\s*:\s*"([^"]+)"', page)
        if match:
            try:
                cover = json.loads(f'"{match.group(1)}"')
            except ValueError:
                cover = match.group(1)
            if cover.startswith("//"):
                cover = "https:" + cover
    if not cover.startswith(("http://", "https://")):
        cover = ""

    lines: list[str] = []
    if author_name:
        lines.append(f"作者：{author_name}")
    category = str(info.get("category") or "").strip()
    if category:
        lines.append(f"分类：{category}")
    words = format_words(info.get("wordNumber"))
    if words:
        lines.append(f"字数：{words}")
    status_val = str(info.get("creationStatus") or info.get("status") or "").strip()
    status_map = {"0": "连载中", "1": "已完结", "2": "已完结"}
    if status_val in status_map:
        lines.append(f"状态：{status_map[status_val]}")
    if abstract:
        lines.append("")
        lines.append(abstract)
    elif description:
        lines.append("")
        lines.append(description)
    desc = "\n".join(lines).strip()

    images = [ImageItem(url=cover)] if cover else []
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc[:2000],
        video_id=book_id,
        images=images,
        cover_url=cover or None,
        author=AuthorInfo(
            nickname=author_name,
            author_id=str(info.get("authorId") or "").strip(),
        )
        if author_name
        else None,
        raw={
            "url": f"{_BASE_URL}/page/{book_id}",
            "source": "webpage",
            "book_id": book_id,
            "word_number": info.get("wordNumber"),
            "creation_status": status_val,
            "last_chapter": info.get("lastChapterTitle"),
            "read_count": info.get("readCount"),
        },
    )


async def _parse_chapter(client: NativeHttpClient, chapter_id: str) -> Any:
    page, state = await _fetch_state(client, f"{_BASE_URL}/reader/{chapter_id}")
    reader = state.get("reader") if isinstance(state.get("reader"), dict) else {}
    chapter = reader.get("chapterData") if isinstance(reader.get("chapterData"), dict) else {}
    book_name = str(chapter.get("bookName") or "").strip()
    chapter_title = str(chapter.get("title") or "").strip()
    author_name = str(chapter.get("author") or "").strip()
    book_id = str(chapter.get("bookId") or "").strip()
    if not chapter_title:
        match = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        title_text = clean_html_text(match.group(1)) if match else ""
        chapter_title = re.split(r"在线免费阅读|_番茄小说", title_text)[0].strip()
    if not chapter_title and not book_name:
        raise NativeParseError("番茄小说章节页未返回章节信息，可能已下架或需要登录 Cookie")
    title = f"{book_name} · {chapter_title}" if book_name and chapter_title else (chapter_title or book_name)

    lines: list[str] = []
    if book_name:
        lines.append(f"书籍：{book_name}")
    if chapter_title:
        lines.append(f"章节：{chapter_title}")
    if author_name:
        lines.append(f"作者：{author_name}")
    if book_id:
        lines.append(f"书籍链接：{_BASE_URL}/page/{book_id}")
    desc = "\n".join(lines)

    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=chapter_id,
        author=AuthorInfo(nickname=author_name) if author_name else None,
        raw={
            "url": f"{_BASE_URL}/reader/{chapter_id}",
            "source": "webpage",
            "chapter_id": chapter_id,
            "book_id": book_id,
            "chapter_title": chapter_title,
        },
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    try:
        path = urlsplit(url).path or ""
    except Exception:
        path = ""
    reader_match = _READER_RE.match(path)
    if reader_match:
        return await _parse_chapter(client, reader_match.group(1))
    page_match = _PAGE_RE.match(path)
    if page_match:
        return await _parse_book(client, page_match.group(1))
    raise NativeParseError("链接不是番茄小说书籍或章节链接")