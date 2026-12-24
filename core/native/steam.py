"""Built-in Steam store parser using the public appdetails API."""

from __future__ import annotations

import re
from typing import Any

from ..models import AuthorInfo, ImageItem
from .base import (
    DEFAULT_UA,
    NativeHttpClient,
    NativeParseError,
    clean_html_text,
    host_matches,
    make_media,
    normalize_url,
)

PLATFORM = "Steam"
_API_URL = "https://store.steampowered.com/api/appdetails"
_APP_RE = re.compile(r"store\.steampowered\.com/app/(\d+)", re.I)
_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    "Referer": "https://store.steampowered.com/",
}


def matches(url: str) -> bool:
    return host_matches(url, ("steampowered.com",)) and bool(_APP_RE.search(url or ""))


def app_id(url: str) -> str:
    match = _APP_RE.search(url or "")
    return match.group(1) if match else ""


async def parse(client: NativeHttpClient, url: str, text: str = "") -> Any:
    ident = app_id(url)
    if not ident:
        raise NativeParseError("链接不是 Steam 商店游戏链接")
    canonical = f"https://store.steampowered.com/app/{ident}/"
    try:
        payload = await client.get_json(
            _API_URL,
            headers=_HEADERS,
            params={"appids": ident, "cc": "cn", "l": "schinese"},
        )
    except Exception as exc:
        raise NativeParseError(f"请求 Steam 接口失败：{type(exc).__name__}") from exc

    entry = payload.get(ident) if isinstance(payload, dict) else None
    if not isinstance(entry, dict) or not entry.get("success"):
        raise NativeParseError("Steam 未返回该应用的商店信息，可能已下架或区域受限")
    data = entry.get("data")
    if not isinstance(data, dict):
        raise NativeParseError("Steam 返回的数据格式异常")

    name = str(data.get("name") or "").strip()
    if not name:
        raise NativeParseError("Steam 应用缺少名称")

    about = clean_html_text(str(data.get("about_the_game") or data.get("detailed_description") or ""))
    short = clean_html_text(str(data.get("short_description") or ""))
    info_lines: list[str] = []
    if short:
        info_lines.append(short)
    genres = [str(g.get("description")).strip() for g in data.get("genres") or [] if isinstance(g, dict) and g.get("description")]
    if genres:
        info_lines.append("类型：" + " / ".join(genres[:6]))
    developers = [str(d).strip() for d in data.get("developers") or [] if str(d).strip()]
    publishers = [str(p).strip() for p in data.get("publishers") or [] if str(p).strip()]
    if developers:
        info_lines.append("开发商：" + " / ".join(developers[:4]))
    if publishers:
        info_lines.append("发行商：" + " / ".join(publishers[:4]))
    release = data.get("release_date") if isinstance(data.get("release_date"), dict) else {}
    release_text = str(release.get("date") or "").strip()
    if release_text:
        info_lines.append("发行日期：" + release_text)
    price = data.get("price_overview") if isinstance(data.get("price_overview"), dict) else {}
    price_text = str(price.get("final_formatted") or "").strip()
    if price_text:
        info_lines.append("价格：" + price_text)
    elif data.get("is_free"):
        info_lines.append("价格：免费游玩")
    recommendations = data.get("recommendations") if isinstance(data.get("recommendations"), dict) else {}
    total_reviews = recommendations.get("total")
    if isinstance(total_reviews, int) and total_reviews > 0:
        score = data.get("metacritic", {}).get("score") if isinstance(data.get("metacritic"), dict) else None
        line = f"评价数：{total_reviews}"
        if isinstance(score, int):
            line += f" · Metacritic {score}"
        info_lines.append(line)

    desc_parts = list(info_lines)
    if about:
        desc_parts.append("")
        desc_parts.append(about)
    desc = "\n".join(desc_parts).strip()

    header = normalize_url(data.get("header_image"), force_https=True)
    images: list[ImageItem] = []
    if header:
        images.append(ImageItem(url=header))
    for shot in data.get("screenshots") or []:
        if not isinstance(shot, dict):
            continue
        img = normalize_url(shot.get("path_full") or shot.get("path_thumbnail"), force_https=True)
        if img and all(existing.url != img for existing in images):
            images.append(ImageItem(url=img))
        if len(images) >= 7:
            break

    author_name = " / ".join(developers[:2]) if developers else ""
    author = AuthorInfo(
        nickname=author_name,
        author_id=",".join(developers[:4]),
        avatar=normalize_url(data.get("header_image"), force_https=True),
    )
    return make_media(
        platform=PLATFORM,
        title=name,
        desc=desc[:2200],
        video_id=ident,
        images=images,
        cover_url=header or (images[0].url if images else None),
        author=author if author.nickname else None,
        raw={
            "url": canonical,
            "source": "api",
            "type": data.get("type"),
            "developers": developers,
            "publishers": publishers,
            "release_date": release_text,
            "price": price_text,
            "is_free": bool(data.get("is_free")),
            "genres": genres,
            "recommendations": total_reviews,
            "metacritic": (data.get("metacritic") or {}).get("score") if isinstance(data.get("metacritic"), dict) else None,
        },
    )