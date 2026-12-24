"""Built-in net-disk (网盘) direct-link parsing engine.

匿名免登录优先（如蓝奏云）；需要登录 Cookie 的网盘通过 ``platform_cookies``
按平台名注入，接口设计保持可扩展，后续可逐步追加夸克/阿里/123 等解析器。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from astrbot.api import logger

from ..config import PluginSettings
from ..native.base import NativeHttpClient, NativeParseError, NativeUnsupportedError
from . import lanzou

# Order matters: more specific parsers first.
PAN_PARSERS: tuple[tuple[str, Any], ...] = (
    ("蓝奏云", lanzou),
)


@dataclass(frozen=True, slots=True)
class PanParserSpec:
    name: str
    module: Any

    def matches(self, url: str) -> bool:
        try:
            return bool(self.module.matches(url))
        except Exception:
            return False


class PanEngine:
    """Dispatch net-disk share links to built-in direct-link parsers."""

    def __init__(self, settings: PluginSettings, http: NativeHttpClient) -> None:
        self.settings = settings
        self.http = http
        self._parsers: tuple[PanParserSpec, ...] = tuple(
            PanParserSpec(name, module) for name, module in PAN_PARSERS
        )
        self._match_cache: "OrderedDict[str, PanParserSpec | None]" = OrderedDict()
        self._match_cache_limit = 256

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "pan_enabled", True))

    @property
    def platform_names(self) -> list[str]:
        return [spec.name for spec in self._parsers]

    def _match_spec(self, url: str) -> PanParserSpec | None:
        key = (url or "").strip()
        if not key:
            return None
        if key in self._match_cache:
            self._match_cache.move_to_end(key)
            return self._match_cache[key]
        matched: PanParserSpec | None = None
        for spec in self._parsers:
            if spec.matches(key):
                matched = spec
                break
        self._match_cache[key] = matched
        if len(self._match_cache) > self._match_cache_limit:
            self._match_cache.popitem(last=False)
        return matched

    def platform_for(self, url: str) -> str:
        spec = self._match_spec(url)
        return spec.name if spec is not None else ""

    async def parse(self, url: str, text: str = "") -> Any:
        if not self.enabled:
            raise NativeUnsupportedError("网盘直链解析未启用")
        link = str(url or "").strip()
        if not link:
            raise NativeUnsupportedError("链接为空")
        if not link.startswith(("http://", "https://")):
            link = "https://" + link.lstrip("/")

        spec = self._match_spec(link)
        if spec is None:
            raise NativeUnsupportedError()

        disabled = getattr(self.settings, "disabled_platforms", None) or []
        if spec.name in disabled:
            raise NativeUnsupportedError(f"网盘「{spec.name}」已禁用")

        try:
            return await spec.module.parse(self.http, link, text)
        except NativeUnsupportedError:
            raise
        except NativeParseError:
            raise
        except Exception as exc:
            logger.debug("网盘解析异常：%s | %s", link[:100], exc)
            raise NativeParseError(f"网盘解析异常：{type(exc).__name__}: {exc}") from exc


__all__ = ["PAN_PARSERS", "PanEngine", "PanParserSpec"]
