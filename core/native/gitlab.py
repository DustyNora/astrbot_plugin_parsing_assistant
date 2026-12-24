"""Built-in GitLab (gitlab.com) project / issue parser using the public v4 API."""

from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "GitLab"
BASE_URL = "https://gitlab.com"
_COMPONENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}")
_RESERVED = {
    "admin", "api", "dashboard", "explore", "groups", "help", "oauth",
    "profile", "search", "snippets", "users", "uploads", "assets", "-",
}
_PROJECT_ROUTES = {
    "blob", "blame", "builds", "commit", "commits", "edit", "environments",
    "graphs", "issues", "jobs", "merge_requests", "network", "new", "pipelines",
    "raw", "releases", "repository", "settings", "tags", "tree", "wiki", "wikis",
}
_HEADERS = {"User-Agent": DEFAULT_UA, "Accept": "application/json"}
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)[^)]*\)")
_HTML_IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def _parts(url: str) -> tuple[str, str] | None:
    """Return (project_path, issue_iid) for supported gitlab.com URLs."""
    try:
        parsed = urlsplit(url or "")
    except Exception:
        return None
    if (parsed.netloc or "").lower() != "gitlab.com":
        return None
    path = (parsed.path or "").removeprefix("/").removesuffix("/")
    issue_iid = ""
    if "/-/" in path:
        path, tail = path.split("/-/", 1)
        match = re.fullmatch(r"(?:issues|work_items)/([1-9][0-9]{0,19})", tail)
        if not match:
            return None
        issue_iid = match.group(1)
    elif path.lower().endswith(".git"):
        path = path[:-4]
    components = path.split("/")
    if (
        len(components) < 2
        or components[0].lower() in _RESERVED
        or any(not _COMPONENT_RE.fullmatch(part) or part in {".", ".."} for part in components)
        or any(part.lower() in _PROJECT_ROUTES for part in components[2:])
    ):
        return None
    return path, issue_iid


def matches(url: str) -> bool:
    return host_matches(url, ("gitlab.com",)) and _parts(url) is not None


def _project_api(path: str, suffix: str = "") -> str:
    return f"{BASE_URL}/api/v4/projects/{quote(path, safe='')}{suffix}"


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


async def _readme(client: NativeHttpClient, path: str, branch: str) -> tuple[str, list[str]]:
    for filename in ("README.md", "README.MD", "readme.md", "README.rst", "README"):
        try:
            data = await client.get_json(
                _project_api(path, f"/repository/files/{quote(filename, safe='')}"),
                headers=_HEADERS,
                params={"ref": branch or "main"},
            )
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        raw = str(data.get("content") or "")
        if not raw:
            continue
        try:
            markdown = base64.b64decode(raw).decode("utf-8", errors="replace")
        except Exception:
            continue
        raw_base = f"{BASE_URL}/{path}/-/raw/{branch or 'main'}/"
        return _md_excerpt(markdown), _readme_images(markdown, raw_base)
    return "", []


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
        video_id=canonical.rsplit("gitlab.com/", 1)[-1],
        cover_url=cover if cover.startswith("http") else None,
        raw={"url": canonical, "source": "html"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    parts = _parts(url)
    if not parts:
        raise NativeParseError("不支持的 GitLab 链接，仅支持 gitlab.com 公开项目与 Issue")
    path, issue_iid = parts
    canonical = f"{BASE_URL}/{path}" + (f"/-/issues/{issue_iid}" if issue_iid else "")
    try:
        project = await client.get_json(_project_api(path), headers=_HEADERS)
    except Exception as exc:
        fallback = await _fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError(f"请求 GitLab 接口失败：{type(exc).__name__}") from exc
    if not isinstance(project, dict) or not project.get("id") or project.get("visibility") not in {None, "public", "internal"}:
        fallback = await _fallback(client, canonical)
        if fallback is not None:
            return fallback
        raise NativeParseError("GitLab 项目不存在、为私有项目或接口不可用")

    full_path = str(project.get("path_with_namespace") or path)
    namespace = project.get("namespace") if isinstance(project.get("namespace"), dict) else {}
    owner = str(namespace.get("path") or full_path.split("/")[0])

    if issue_iid:
        try:
            issue = await client.get_json(_project_api(full_path, f"/issues/{issue_iid}"), headers=_HEADERS)
        except Exception as exc:
            fallback = await _fallback(client, canonical)
            if fallback is not None:
                return fallback
            raise NativeParseError(f"请求 GitLab Issue 失败：{type(exc).__name__}") from exc
        if not isinstance(issue, dict) or not issue.get("title"):
            raise NativeParseError("GitLab Issue 不存在或不可见")
        author = issue.get("author") if isinstance(issue.get("author"), dict) else {}
        state = {"opened": "开放", "closed": "已关闭"}.get(str(issue.get("state") or ""), str(issue.get("state") or "未知"))
        body = str(issue.get("description") or "").strip()
        return make_media(
            platform=PLATFORM,
            title=f"{full_path} #{issue_iid} · {issue['title']}",
            desc=f"状态：{state}\n\n{body or '暂无 Issue 正文'}"[:1500],
            video_id=f"{full_path}#{issue_iid}",
            author=AuthorInfo(
                nickname=str(author.get("name") or author.get("username") or "").strip(),
                author_id=str(author.get("username") or "").strip(),
                avatar=str(author.get("avatar_url") or ""),
            ),
            raw={"url": canonical, "source": "api", "state": issue.get("state"), "created_at": issue.get("created_at")},
        )

    description = str(project.get("description") or "").strip()
    stars = project.get("star_count")
    forks = project.get("forks_count")
    stats = []
    if isinstance(stars, int):
        stats.append(f"Star {stars}")
    if isinstance(forks, int):
        stats.append(f"Fork {forks}")
    if project.get("default_branch"):
        stats.append(f"默认分支 {project['default_branch']}")
    if project.get("topics"):
        stats.append("标签 " + " · ".join(str(t) for t in (project.get("topics") or [])[:5]))

    branch = str(project.get("default_branch") or "main")
    readme_text, readme_images = await _readme(client, full_path, branch)
    desc_parts = [description or "暂无项目简介"]
    if stats:
        desc_parts.append(" · ".join(stats))
    if readme_text:
        desc_parts.append("README 摘要：\n" + readme_text)
    images = [ImageItem(url=img) for img in readme_images]
    avatar = str(project.get("avatar_url") or "")

    return make_media(
        platform=PLATFORM,
        title=full_path,
        desc="\n\n".join(desc_parts)[:1500],
        video_id=str(project.get("id") or full_path),
        images=images,
        cover_url=images[0].url if images else None,
        author=AuthorInfo(
            nickname=str(namespace.get("name") or owner),
            author_id=owner,
            avatar=avatar if avatar.startswith("http") else "",
        ),
        raw={
            "url": canonical,
            "source": "api",
            "stars": stars,
            "forks": forks,
            "path": unquote(full_path),
            "default_branch": branch,
        },
    )