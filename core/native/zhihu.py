"""Built-in Zhihu parser (articles, answers, questions and pins).

Reads the public page state (``js-initialData``) first and falls back to
Zhihu's public JSON endpoints.
"""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    extract_balanced_json,
    extract_html_content,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "知乎"
DOMAINS = ("zhihu.com",)
_IMAGE_DOMAINS = ("zhimg.com", "zhihu.com")

_ARTICLE_RE = re.compile(r"zhuanlan\.zhihu\.com/p/(?P<id>\d+)", re.I)
_ANSWER_RE = re.compile(r"zhihu\.com/question/(?P<qid>\d+)/answer/(?P<aid>\d+)", re.I)
_QUESTION_RE = re.compile(r"zhihu\.com/question/(?P<qid>\d+)(?:[/?#]|$)", re.I)
_PIN_RE = re.compile(r"zhihu\.com/(?:pin|pins)/(?P<id>\d+)", re.I)

_PAGE_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.zhihu.com/",
}
_JSON_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://www.zhihu.com/",
}

_AVATAR_HINTS = ("avatar", "icon", "logo", "favicon")
_ANSWER_INCLUDE = (
    "content,excerpt,author,question,voteup_count,comment_count,"
    "thanks_count,liked_count,favlists_count,favorite_count,created,created_time"
)


def matches(url: str) -> bool:
    if not host_matches(url, DOMAINS):
        return False
    return any(
        pattern.search(url or "")
        for pattern in (_ARTICLE_RE, _ANSWER_RE, _QUESTION_RE, _PIN_RE)
    )


def _http_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("//"):
        text = "https:" + text
    return text if text.startswith(("http://", "https://")) else ""


def _author(raw: Any) -> AuthorInfo | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    avatar = _http_url(
        raw.get("avatarUrl")
        or raw.get("avatar_url")
        or raw.get("avatar")
        or raw.get("headUrl")
    )
    author_id = str(
        raw.get("url_token") or raw.get("id") or raw.get("uid") or ""
    ).strip()
    return AuthorInfo(nickname=name, author_id=author_id, avatar=avatar)


def _strip_noise(text: str) -> str:
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _parse_body(content_html: str, page_url: str) -> tuple[str, list[str], list[str]]:
    html = content_html or ""
    text, images = extract_html_content(html, page_url, _IMAGE_DOMAINS)
    clean_images: list[str] = []
    for image in images:
        url = _http_url(image)
        if not url or not host_matches(url, _IMAGE_DOMAINS):
            continue
        lowered = url.lower()
        if any(hint in lowered for hint in _AVATAR_HINTS):
            continue
        if url not in clean_images:
            clean_images.append(url)

    videos: list[str] = []
    for tag in re.finditer(r"<(?:video|source)\b[^>]*>", html, re.I):
        attrs = tag.group(0)
        for attr in ("data-src", "src", "data-url"):
            found = re.search(rf"{attr}\s*=\s*[\"']([^\"']+)[\"']", attrs, re.I)
            if not found:
                continue
            url = _http_url(found.group(1))
            if url and url not in videos and (
                ".mp4" in url.lower() or "/video/" in url.lower()
            ):
                videos.append(url)
            break
    return _strip_noise(text), clean_images, videos


def _entity(state: dict[str, Any], kind: str, item_id: str) -> dict[str, Any] | None:
    initial = state.get("initialState") if isinstance(state, dict) else None
    entities = initial.get("entities") if isinstance(initial, dict) else None
    items = entities.get(kind) if isinstance(entities, dict) else None
    item = items.get(str(item_id)) if isinstance(items, dict) else None
    return item if isinstance(item, dict) else None


async def _get_state(
    client: NativeHttpClient, url: str
) -> tuple[dict[str, Any], str]:
    try:
        response = await client.get(url, headers=_PAGE_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求知乎页面失败：{type(exc).__name__}") from exc
    if response.status_code in (401, 403):
        raise NativeParseError(
            f"知乎请求受限或需要登录（HTTP {response.status_code}），请稍后重试或配置解析服务"
        )
    if response.status_code >= 400:
        raise NativeParseError(f"获取知乎页面失败（HTTP {response.status_code}）")
    html = response.text
    state = extract_balanced_json(html, "js-initialData")
    if not state:
        state = extract_balanced_json(html, '"initialState"')
    return state, html


async def _get_json(
    client: NativeHttpClient, url: str
) -> dict[str, Any]:
    try:
        response = await client.get(url, headers=_JSON_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求知乎接口失败：{type(exc).__name__}") from exc
    if response.status_code >= 400:
        raise NativeParseError(f"知乎接口返回 HTTP {response.status_code}")
    try:
        payload = response.json()
    except Exception as exc:
        raise NativeParseError("知乎接口返回了无法解析的内容") from exc
    return payload if isinstance(payload, dict) else {}


def _make_result(
    *,
    url: str,
    item_id: str,
    title: str,
    content_html: str,
    excerpt: str,
    author_raw: Any,
    cover_fallback: str = "",
) -> Any:
    text, images, videos = _parse_body(content_html, url)
    desc = text or _strip_noise(excerpt)
    cover = images[0] if images else (_http_url(cover_fallback) or None)
    media = make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=item_id,
        videos=videos,
        images=[ImageItem(url=image) for image in images],
        cover_url=cover,
        author=_author(author_raw),
        raw={"url": url},
    )
    return media


async def _parse_article(client: NativeHttpClient, article_id: str) -> Any:
    url = f"https://zhuanlan.zhihu.com/p/{article_id}"
    entity: dict[str, Any] | None = None
    html = ""
    try:
        state, html = await _get_state(client, url)
        entity = _entity(state, "articles", article_id)
    except NativeParseError:
        state, html = {}, ""
    if not entity:
        try:
            entity = await _get_json(
                client, f"https://zhuanlan.zhihu.com/api/articles/{article_id}"
            )
            if entity.get("error"):
                entity = None
        except NativeParseError:
            entity = None
    if not entity:
        raise NativeParseError("知乎文章不存在或需要登录后访问")
    title = str(entity.get("title") or "").strip() or meta_content(html, "og:title") or "知乎文章"
    content = (
        entity.get("content")
        or entity.get("content_html")
        or entity.get("contentHtml")
        or ""
    )
    return _make_result(
        url=url,
        item_id=article_id,
        title=title,
        content_html=str(content),
        excerpt=str(entity.get("excerpt") or ""),
        author_raw=entity.get("author"),
        cover_fallback=meta_content(html, "og:image"),
    )


async def _parse_answer(
    client: NativeHttpClient, question_id: str, answer_id: str
) -> Any:
    url = f"https://www.zhihu.com/question/{question_id}/answer/{answer_id}"
    answer: dict[str, Any] | None = None
    question: dict[str, Any] | None = None
    html = ""
    try:
        state, html = await _get_state(client, url)
        answer = _entity(state, "answers", answer_id)
        question = _entity(state, "questions", question_id)
    except NativeParseError:
        state, html = {}, ""
    if not answer or not answer.get("content"):
        try:
            answer = await _get_json(
                client,
                f"https://www.zhihu.com/api/v4/answers/{answer_id}?include={_ANSWER_INCLUDE}",
            )
            if answer.get("error"):
                answer = None
        except NativeParseError:
            answer = None
    if not answer:
        raise NativeParseError("知乎回答不存在或需要登录后访问")
    if question is None and isinstance(answer.get("question"), dict):
        question = answer["question"]
    title = str((question or {}).get("title") or "").strip() or "知乎回答"
    return _make_result(
        url=url,
        item_id=answer_id,
        title=title,
        content_html=str(answer.get("content") or answer.get("content_html") or ""),
        excerpt=str(answer.get("excerpt") or ""),
        author_raw=answer.get("author"),
        cover_fallback=meta_content(html, "og:image"),
    )


async def _parse_question(client: NativeHttpClient, question_id: str) -> Any:
    url = f"https://www.zhihu.com/question/{question_id}"
    state, html = await _get_state(client, url)
    question = _entity(state, "questions", question_id)
    if not question:
        raise NativeParseError("知乎问题不存在或无法访问")
    title = str(question.get("title") or "").strip() or meta_content(html, "og:title") or "知乎问题"
    answer_id = ""
    initial = state.get("initialState")
    question_state = initial.get("question") if isinstance(initial, dict) else None
    answers = question_state.get("answers") if isinstance(question_state, dict) else None
    listing = answers.get(question_id) if isinstance(answers, dict) else None
    ids = listing.get("ids") if isinstance(listing, dict) else None
    if isinstance(ids, list) and ids and isinstance(ids[0], dict):
        answer_id = str(ids[0].get("target") or "")
    answer = _entity(state, "answers", answer_id) if answer_id else None
    if answer and not answer.get("content"):
        answer = None
    if answer is None and answer_id:
        try:
            answer = await _get_json(
                client,
                f"https://www.zhihu.com/api/v4/answers/{answer_id}?include={_ANSWER_INCLUDE}",
            )
            if answer.get("error"):
                answer = None
        except NativeParseError:
            answer = None
    content = str((answer or {}).get("content") or "")
    excerpt = str(
        (answer or {}).get("excerpt") or question.get("detail") or ""
    )
    return _make_result(
        url=url,
        item_id=question_id,
        title=title,
        content_html=content,
        excerpt=excerpt,
        author_raw=(answer or {}).get("author"),
        cover_fallback=meta_content(html, "og:image"),
    )


async def _parse_pin(client: NativeHttpClient, pin_id: str) -> Any:
    url = f"https://www.zhihu.com/pin/{pin_id}"
    data: dict[str, Any] = {}
    try:
        data = await _get_json(
            client,
            f"https://www.zhihu.com/api/v4/pins/{pin_id}"
            "?include=content,content_html,created_time,author,origin_pin",
        )
        if data.get("error"):
            data = {}
    except NativeParseError:
        data = {}
    if not data:
        try:
            state, html = await _get_state(client, url)
            data = _entity(state, "pins", pin_id) or {}
            fallback_title = meta_content(html, "og:title")
        except NativeParseError:
            fallback_title = ""
    else:
        fallback_title = ""
    if not data:
        raise NativeParseError("知乎想法不存在或需要登录后访问")
    content = str(data.get("content_html") or data.get("contentHtml") or "")
    excerpt = str(data.get("content") or "")
    title = str(data.get("title") or "").strip()
    if not title:
        title = fallback_title or ""
    return _make_result(
        url=url,
        item_id=pin_id,
        title=title,
        content_html=content,
        excerpt=excerpt,
        author_raw=data.get("author"),
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    target = url or ""
    match = _ARTICLE_RE.search(target)
    if match:
        return await _parse_article(client, match.group("id"))
    match = _ANSWER_RE.search(target)
    if match:
        return await _parse_answer(client, match.group("qid"), match.group("aid"))
    match = _PIN_RE.search(target)
    if match:
        return await _parse_pin(client, match.group("id"))
    match = _QUESTION_RE.search(target)
    if match:
        return await _parse_question(client, match.group("qid"))
    raise NativeParseError("未能识别知乎链接类型")