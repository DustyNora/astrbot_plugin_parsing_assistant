"""Built-in native parsing engine (no external parsing service required)."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from ..config import PluginSettings
from ..links import match_platform_label
from . import (
    acfun,
    bilibili,
    cnblogs,
    coolapk,
    csdn,
    douban,
    douyin,
    fanqie,
    gitee,
    github,
    gitlab,
    hupu,
    juejin,
    kuaishou,
    kugou,
    miyoushe,
    netease,
    nga,
    qqmusic,
    steam,
    taptap,
    telegram,
    tieba,
    tiktok,
    toutiao,
    twitter,
    v2ex,
    webpage,
    wechat_article,
    weibo,
    weishi,
    xiaohongshu,
    ximalaya,
    xueqiu,
    ytdlp,
    zhihu,
)
from .base import NativeHttpClient, NativeParseError, NativeUnsupportedError

# Order matters: more specific parsers first.
NATIVE_PARSERS: tuple[tuple[str, Any], ...] = (
    ("抖音", douyin),
    ("小红书", xiaohongshu),
    ("快手", kuaishou),
    ("哔哩哔哩", bilibili),
    ("微博", weibo),
    ("微信公众号", wechat_article),
    ("今日头条", toutiao),
    ("X（Twitter）", twitter),
    ("TikTok", tiktok),
    ("知乎", zhihu),
    ("贴吧", tieba),
    ("豆瓣", douban),
    ("V2EX", v2ex),
    ("GitHub", github),
    ("CSDN", csdn),
    ("博客园", cnblogs),
    ("虎扑", hupu),
    ("NGA", nga),
    ("TapTap", taptap),
    ("米游社", miyoushe),
    ("微视", weishi),
    ("AcFun", acfun),
    ("稀土掘金", juejin),
    ("网易云音乐", netease),
    ("喜马拉雅", ximalaya),
    ("Gitee", gitee),
    ("GitLab", gitlab),
    ("酷安", coolapk),
    ("Steam", steam),
    ("QQ音乐", qqmusic),
    ("酷狗音乐", kugou),
    ("番茄小说", fanqie),
    ("雪球", xueqiu),
    ("Telegram", telegram),
    ("网页通用", webpage),
)


@dataclass(frozen=True, slots=True)
class NativeParserSpec:
    """Metadata + implementation module for a built-in platform parser."""

    name: str
    module: Any

    def matches(self, url: str) -> bool:
        try:
            return bool(self.module.matches(url))
        except Exception:
            return False


class NativeEngine:
    """Dispatch links to built-in parsers, with optional yt-dlp fallback."""

    def __init__(self, settings: PluginSettings) -> None:
        self.settings = settings
        self.http = NativeHttpClient(settings)
        # 延迟导入避免与 pan 包形成循环依赖。
        from ..pan import PanEngine

        self.pan = PanEngine(settings, self.http)
        self._parsers: tuple[NativeParserSpec, ...] = tuple(
            NativeParserSpec(name, module) for name, module in NATIVE_PARSERS
        )
        self._match_cache: "OrderedDict[str, NativeParserSpec | None]" = OrderedDict()
        self._match_cache_limit = 512
        self._ytdlp_available: bool | None = None

    @property
    def platform_names(self) -> list[str]:
        names = [spec.name for spec in self._parsers]
        if self.pan.enabled:
            names.extend(self.pan.platform_names)
        if self.ytdlp_available:
            names.append("YouTube/通用站点")
        return names

    @property
    def ytdlp_available(self) -> bool:
        if self._ytdlp_available is None:
            self._ytdlp_available = ytdlp.has_ytdlp()
        return self._ytdlp_available

    def match_parser(self, url: str) -> Any | None:
        spec = self._match_spec(url)
        return spec.module if spec is not None else None

    def _spec_label(self, spec: NativeParserSpec, url: str) -> str:
        if spec.name == webpage.PLATFORM:
            return match_platform_label(url) or spec.name
        return spec.name

    def _disabled(self, *labels: str) -> bool:
        disabled = set(getattr(self.settings, "disabled_platforms", None) or [])
        expanded: set[str] = set()
        for label in labels:
            if not label:
                continue
            expanded.add(label)
            if label == "剪映":
                expanded.add("剪映 / CapCut")
        return any(label in disabled for label in expanded)

    def platform_for(self, url: str) -> str:
        spec = self._match_spec(url)
        if spec is not None:
            return self._spec_label(spec, url)
        if webpage.matches_fallback(url):
            return match_platform_label(url) or webpage.PLATFORM
        return self.pan.platform_for(url) if self.pan.enabled else ""

    def _match_spec(self, url: str) -> NativeParserSpec | None:
        key = (url or "").strip()
        if not key:
            return None
        if key in self._match_cache:
            self._match_cache.move_to_end(key)
            return self._match_cache[key]
        matched: NativeParserSpec | None = None
        for spec in self._parsers:
            if spec.matches(key):
                matched = spec
                break
        self._match_cache[key] = matched
        if len(self._match_cache) > self._match_cache_limit:
            self._match_cache.popitem(last=False)
        return matched

    async def parse(self, url: str, text: str = "") -> Any:
        link = str(url or "").strip()
        if not link:
            raise NativeUnsupportedError("链接为空")
        if not link.startswith(("http://", "https://")):
            link = "https://" + link.lstrip("/")

        spec = self._match_spec(link)
        if spec is not None:
            label = self._spec_label(spec, link)
            if self._disabled(spec.name, label):
                raise NativeUnsupportedError(f"平台「{label}」已禁用")
            try:
                return await spec.module.parse(self.http, link, text)
            except NativeUnsupportedError:
                raise
            except NativeParseError:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                raise NativeParseError(
                    f"内置解析异常：{type(exc).__name__}: {exc}"
                ) from exc

        if self.pan.enabled:
            try:
                return await self.pan.parse(link, text)
            except NativeUnsupportedError:
                pass
            except NativeParseError:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                raise NativeParseError(
                    f"网盘解析异常：{type(exc).__name__}: {exc}"
                ) from exc

        domain_label = match_platform_label(link) or ""
        if self._disabled(domain_label):
            raise NativeUnsupportedError(f"平台「{domain_label}」已禁用")

        ytdlp_error: Exception | None = None
        if self.ytdlp_available and ytdlp._host_allowed(link):
            try:
                if await asyncio.to_thread(ytdlp._has_dedicated_extractor, link):
                    try:
                        return await ytdlp.parse(self.http, link, text)
                    except asyncio.CancelledError:
                        raise
                    except (NativeUnsupportedError, NativeParseError) as exc:
                        ytdlp_error = exc
                    except Exception as exc:
                        ytdlp_error = NativeParseError(
                            f"站点解析异常：{type(exc).__name__}: {exc}"
                        )
            except asyncio.CancelledError:
                raise
            except NativeParseError as exc:
                ytdlp_error = exc
            except Exception:
                pass

        # YouTube / Instagram / Facebook: when yt-dlp is unavailable or fails,
        # still attempt the local public share-page parser.
        if webpage.matches_fallback(link):
            fallback_label = domain_label or webpage.PLATFORM
            if self._disabled(fallback_label, webpage.PLATFORM):
                raise NativeUnsupportedError(f"平台「{fallback_label}」已禁用")
            try:
                return await webpage.parse(self.http, link, text)
            except asyncio.CancelledError:
                raise
            except NativeParseError:
                if ytdlp_error is not None:
                    raise ytdlp_error
                raise
            except Exception as exc:
                if ytdlp_error is not None:
                    raise ytdlp_error
                raise NativeParseError(
                    f"内置解析异常：{type(exc).__name__}: {exc}"
                ) from exc

        if ytdlp_error is not None:
            raise ytdlp_error
        raise NativeUnsupportedError()

    async def close(self) -> None:
        await self.http.close()


__all__ = [
    "NATIVE_PARSERS",
    "NativeEngine",
    "NativeParserSpec",
    "NativeHttpClient",
    "NativeParseError",
    "NativeUnsupportedError",
]