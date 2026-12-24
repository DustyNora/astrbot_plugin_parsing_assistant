"""Built-in Gitee repository / issue parser using the public v5 API."""

from __future__ import annotations

import base64
import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "Gitee"
BASE_URL = "https://gitee.com"
_REPO_RE = re.compile(r"^/([A-Za-z0-9_][A-Za-z0-9_.-]{0,99})/([A-Za-z0-9_][A-Za-z0-9_.-]{0,254})(?:/issues/([A-Za-z0-9]{1,32}))?/?$")
_RESERVED = {
    "api", "dashboard", "enterprises", "explore", "help", "login", "oauth",
    "organizations", "profile", "search", "signup", "snippets", "users", "assets",
}
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json",
}
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)")
_HTML_IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def _parts(url: str) -> tuple[str, str, str] | None:
    try:
        from urllib.parse import urlparse

        parsed = urlparse(url or "")
    except Exception:
        return None
    if (parsed.hostname or "").lower() not in {"gitee.com", "www.gitee.com"}:
        return None
    path = (parsed.path or "").removesuffix("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    match = _REPO_RE.fullmatch(path)
    if not match:
        return None
    owner, repo, issue = match.group(1), match.group(2), match.group(3) or ""
    if owner.lower() in _RESERVED or repo in {".", ".."}:
        return None
    return owner, repo, issue


def matches(url: str) -> bool:
    return host_matches(url, ("gitee.com",)) and _parts(url) is not None


def _abs_url(value: str, base: str) -> str:
    text = str(value or "").strip()
    if text.startswith("//"):
        return "https:" + text
    if text.startswith(("http://", "https://")):
        return text
    if text.startswith("/"):
        return base + text
    return ""


def _readme_images(markdown: str, raw_base: str) -> list[str]:
    urls: list[str] = []
    for match in _MD_IMG_RE.finditer(markdown or ""):
        url = _abs_url(match.group(1), raw_base)
        if url and url not in urls:
            urls.append(url)
    for match in _HTML_IMG_RE.finditer(markdown or ""):
        url = _abs_url(match.group(1), raw_base)
        if url and url not in urls:
            urls.append(url)
    return urls[:9]


def _md_excerpt(markdown: str, limit: int = 700) -> str:
    text = re.sub(r"```.*?```", "", markdown or "", flags=re.S)
    text = _MD_IMG_RE.sub("", text)
    text = _HTML_IMG_RE.sub("", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:limit]


async def _get_json(client: NativeHttpClient, path: str) -> Any:
    return await client.get_json(f"{BASE_URL}/api/v5/repos/{path}", headers=_HEADERS)


async def _readme(client: NativeHttpClient, full_name: str, default_branch: str = "") -> tuple[str, list[str]]:
    try:
        data = await _get_json(client, f"{full_name}/readme")
    except Exception:
        return "", []
    if not isinstance(data, dict):
        return "", []
    raw = str(data.get("content") or "")
    if not raw:
        return "", []
    try:
        markdown = base64.b64decode(raw).decode("utf-8", errors="replace") if data.get("encoding") == "base64" else raw
    except Exception:
        return "", []
    branch = str(default_branch or data.get("branch") or "master")
    raw_base = f"https://gitee.com/{full_name}/raw/{branch}/"
    return _md_excerpt(markdown), _readme_images(markdown, raw_base)


async def _fallback(client: NativeHttpClient, canonical: str) -> Any:
    try:
        response = await client.get(canonical, headers={"User-Agent": DEFAULT_UA})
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
        video_id=canonical.rsplit("gitee.com/", 1)[-1],
        cover_url=cover if cover.startswith("http") else None,
        raw={"url": canonical, "source": "html"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    parts = _parts(url)
    if not parts:
        raise NativeParseError("不支持的 Gitee 链接，仅支持公开仓库首页与 Issue")
    owner, repo, issue_id = parts
    full_name = f"{owner}/{repo}"
    canonical = f"{BASE_URL}/{full_name}" + (f"/issues/{issue_id}" if issue_id else "")
    try:
        repository = await _get_json(client, full_name)
    except Exception as exc:
        fallback = await _fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError(f"请求 Gitee 接口失败：{type(exc).__name__}") from exc
    if not isinstance(repository, dict) or repository.get("private") is True or not repository.get("full_name"):
        fallback = await _fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError("Gitee 仓库不存在、已删除或不是公开内容")

    owner_data = repository.get("owner") if isinstance(repository.get("owner"), dict) else {}
    namespace = repository.get("namespace") if isinstance(repository.get("namespace"), dict) else {}
    namespace = namespace.get("path") or owner
    if issue_id:
        try:
            issue = await _get_json(client, f"{full_name}/issues/{issue_id}")
        except Exception as exc:
            fallback = await _fallback(client, canonical)
            if fallback is not None:
                return fallback
            raise NativeParseError(f"请求 Gitee 议题失败：{type(exc).__name__}") from exc
        if not isinstance(issue, dict) or not issue.get("title"):
            raise NativeParseError("Gitee 议题不存在、已删除或不是公开内容")
        user = issue.get("user") if isinstance(issue.get("user"), dict) else {}
        state = {"open": "开放", "closed": "已关闭", "progressing": "进行中", "rejected": "已拒绝"}.get(
            str(issue.get("state") or ""), "未知"
        )
        body = str(issue.get("body") or "").strip()
        desc = f"状态：{state}\n\n{body or '暂无议题正文'}"
        return make_media(
            platform=PLATFORM,
            title=f"{full_name} #{issue_id} · {issue['title']}",
            desc=desc[:1500],
            video_id=f"{full_name}#{issue_id}",
            author=AuthorInfo(
                nickname=str(user.get("name") or user.get("login") or "").strip(),
                author_id=str(user.get("login") or "").strip(),
                avatar=str(user.get("avatar_url") or ""),
            ),
            raw={"url": canonical, "source": "api", "state": issue.get("state"), "created_at": issue.get("created_at")},
        )

    description = str(repository.get("description") or "").strip()
    stars = repository.get("stargazers_count")
    forks = repository.get("forks_count")
    language = str(repository.get("language") or "").strip()
    stats = []
    if isinstance(stars, int):
        stats.append(f"Star {stars}")
    if isinstance(forks, int):
        stats.append(f"Fork {forks}")
    if language:
        stats.append(language)
    license_name = ""
    lic = repository.get("license")
    if isinstance(lic, dict):
        license_name = str(lic.get("name") or lic.get("key") or "").strip()
    if license_name:
        stats.append(license_name)

    readme_text, readme_images = await _readme(client, full_name, str(repository.get("default_branch") or ""))
    desc_parts = [description or "暂无仓库简介"]
    if stats:
        desc_parts.append(" · ".join(stats))
    if readme_text:
        desc_parts.append("README 摘要：\n" + readme_text)
    images = [ImageItem(url=img) for img in readme_images]

    return make_media(
        platform=PLATFORM,
        title=str(repository.get("full_name") or full_name),
        desc="\n\n".join(desc_parts)[:1500],
        video_id=str(repository.get("id") or full_name),
        images=images,
        cover_url=images[0].url if images else None,
        author=AuthorInfo(
            nickname=str(owner_data.get("name") or owner_data.get("login") or namespace),
            author_id=str(owner_data.get("login") or namespace),
            avatar=str(owner_data.get("avatar_url") or ""),
        ),
        raw={
            "url": canonical,
            "source": "api",
            "stars": stars,
            "forks": forks,
            "language": language,
            "updated_at": repository.get("updated_at"),
        },
    )