"""Built-in GitHub repository parser using the public REST API."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    host_matches,
    make_media,
    meta_content,
)

PLATFORM = "GitHub"
_REPO_RE = re.compile(
    r"github\.com/(?P<owner>[A-Za-z0-9][A-Za-z0-9-]{0,38})/(?P<repo>[A-Za-z0-9_.-]{1,100})(?:[/?#]|$)",
    re.I,
)
_RESERVED_OWNERS = {
    "orgs", "users", "settings", "topics", "collections", "features",
    "marketplace", "sponsors", "apps", "explore", "enterprise", "pricing",
    "about", "site", "contact", "security", "login", "join", "notifications",
    "pulls", "issues", "codespaces", "trending", "new", "search",
}
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}


def matches(url: str) -> bool:
    if not host_matches(url, ("github.com", "www.github.com")):
        return False
    match = _REPO_RE.search(url or "")
    if not match:
        return False
    owner = match.group("owner").lower()
    repo = match.group("repo")
    return owner not in _RESERVED_OWNERS and repo not in {".", ".."} and not repo.endswith(".git")


def extract_repo(url: str) -> tuple[str, str] | None:
    match = _REPO_RE.search(url or "")
    if not match:
        return None
    owner = match.group("owner")
    repo = match.group("repo").rstrip(".")
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return owner, repo


async def _parse_html_page(
    client: NativeHttpClient, canonical: str, owner: str, repo: str
) -> Any:
    """Fallback when the API is rate limited: read OpenGraph metadata."""
    try:
        response = await client.get(canonical)
    except Exception:
        return None
    if response.status_code >= 400:
        return None
    page = response.text
    full_name = f"{owner}/{repo}"
    description = meta_content(page, "og:description") or meta_content(page, "description")
    if not description and "Page not found" in page:
        return None
    return make_media(
        platform=PLATFORM,
        title=full_name,
        desc=description or full_name,
        video_id=full_name,
        cover_url=meta_content(page, "og:image")
        or f"https://opengraph.githubassets.com/1/{full_name}",
        author=AuthorInfo(nickname=owner, author_id=owner),
        raw={"url": canonical, "source": "html"},
    )


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    parsed = extract_repo(url)
    if not parsed:
        raise NativeParseError("链接不是 GitHub 仓库主页")
    owner, repo = parsed
    canonical = f"https://github.com/{owner}/{repo}"
    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    try:
        response = await client.get(api_url, headers=_HEADERS)
    except Exception as exc:
        raise NativeParseError(f"请求 GitHub 接口失败：{type(exc).__name__}") from exc
    if response.status_code == 404:
        raise NativeParseError("GitHub 仓库不存在或为私有仓库")
    if response.status_code >= 400:
        # Anonymous API quota or transient errors: fall back to the public page.
        fallback = await _parse_html_page(client, canonical, owner, repo)
        if fallback is not None:
            return fallback
        if response.status_code == 403:
            raise NativeParseError("GitHub 接口请求受限或过于频繁，请稍后再试")
        raise NativeParseError(f"GitHub 接口返回 HTTP {response.status_code}")
    try:
        data = response.json()
    except Exception as exc:
        raise NativeParseError("GitHub 接口返回了无法解析的内容") from exc
    if not isinstance(data, dict) or not data.get("full_name"):
        fallback = await _parse_html_page(client, canonical, owner, repo)
        if fallback is not None:
            return fallback
        raise NativeParseError("GitHub 仓库数据异常")

    full_name = str(data.get("full_name") or f"{owner}/{repo}")
    title = full_name
    description = str(data.get("description") or "").strip()
    stats: list[str] = []
    if data.get("stargazers_count") is not None:
        stats.append(f"Star {data.get('stargazers_count')}")
    if data.get("forks_count") is not None:
        stats.append(f"Fork {data.get('forks_count')}")
    language = str(data.get("language") or "").strip()
    if language:
        stats.append(language)
    if data.get("license") and isinstance(data.get("license"), dict):
        license_name = str(data["license"].get("spdx_id") or data["license"].get("name") or "")
        if license_name and license_name != "NOASSERTION":
            stats.append(license_name)
    desc = description or full_name
    if stats:
        desc = f"{desc}\n\n{' · '.join(stats)}"

    owner_data = data.get("owner") if isinstance(data.get("owner"), dict) else {}
    author = AuthorInfo(
        nickname=str(owner_data.get("login") or owner),
        author_id=str(owner_data.get("login") or owner),
        avatar=(
            str(owner_data.get("avatar_url") or "")
            if str(owner_data.get("avatar_url") or "").startswith("http")
            else ""
        ),
    )
    homepage = str(data.get("homepage") or "").strip()
    return make_media(
        platform=PLATFORM,
        title=title,
        desc=desc,
        video_id=str(data.get("id") or full_name),
        cover_url=f"https://opengraph.githubassets.com/1/{full_name}",
        author=author,
        raw={
            "url": canonical,
            "stars": data.get("stargazers_count"),
            "forks": data.get("forks_count"),
            "language": language,
            "topics": data.get("topics") or [],
            "homepage": homepage if homepage.startswith("http") else "",
        },
    )