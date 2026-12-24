"""Hybrid parse backend: built-in native engine + optional parser REST service."""

from __future__ import annotations

import asyncio
import time

from astrbot.api import logger

from .api import ParserAPIClient, ParserAPIError
from .config import PluginSettings
from .models import ParsedMedia
from .native import NativeEngine
from .native.base import NativeParseError

ENGINE_BUILTIN_FIRST = "内置优先（失败回退解析服务）"
ENGINE_BUILTIN_ONLY = "仅内置解析"
ENGINE_API_FIRST = "解析服务优先（失败回退内置）"
ENGINE_API_ONLY = "仅解析服务 API"
ENGINE_CHOICES = (
    ENGINE_BUILTIN_FIRST,
    ENGINE_BUILTIN_ONLY,
    ENGINE_API_FIRST,
    ENGINE_API_ONLY,
)

# Error codes that mean "nothing really failed on the platform side".
_SOFT_CODES = {"PLATFORM_NOT_SUPPORTED", "CLIENT_CONNECT", "CLIENT_TIMEOUT"}


class HybridBackend:
    """Expose a single ``parse`` / ``health`` interface to the service layer."""

    def __init__(
        self,
        settings: PluginSettings,
        api_client: ParserAPIClient,
        native_engine: NativeEngine,
    ) -> None:
        self.settings = settings
        self.api = api_client
        self.native = native_engine
        self._health_cache: tuple[float, bool, str] | None = None
        self._health_probe_task: asyncio.Task | None = None
        self._health_cache_ttl = 20.0

    @property
    def mode(self) -> str:
        mode = self.settings.parser_engine
        return mode if mode in ENGINE_CHOICES else ENGINE_BUILTIN_FIRST

    def _order(self) -> tuple[str, ...]:
        mode = self.mode
        if mode == ENGINE_BUILTIN_ONLY:
            return ("native",)
        if mode == ENGINE_API_ONLY:
            return ("api",)
        if mode == ENGINE_API_FIRST:
            return ("api", "native")
        return ("native", "api")

    async def parse(self, link: str, manual: bool = False) -> ParsedMedia:
        # 解析前跳过：被禁用的平台不发起任何解析请求（而非解析后再丢弃）。
        disabled = getattr(self.settings, "disabled_platforms", None) or []
        if disabled:
            disabled_set = set(disabled)
            if "剪映 / CapCut" in disabled_set:
                disabled_set.add("剪映")
            label = self.native.platform_for(link)
            if label and (label in disabled_set or (label == "剪映 / CapCut" and "剪映" in disabled_set)):
                raise ParserAPIError(
                    message=f"平台「{label}」已在插件设置中禁用",
                    retcode=0,
                    error_code="PLATFORM_DISABLED",
                    retdesc=f"平台「{label}」已在插件设置中禁用",
                )

        errors: list[ParserAPIError] = []
        for step in self._order():
            if step == "native":
                try:
                    media = await self.native.parse(link)
                    media.raw.setdefault("parsed_by", "native")
                    return media
                except asyncio.CancelledError:
                    raise
                except NativeParseError as exc:
                    logger.debug("内置解析失败：%s | %s", link[:100], exc.message)
                    errors.append(
                        ParserAPIError(
                            message=exc.message,
                            retcode=0,
                            error_code=exc.code,
                            retdesc=exc.message,
                        )
                    )
                except Exception as exc:
                    logger.debug("内置解析异常：%s", exc)
                    errors.append(
                        ParserAPIError(
                            message=f"{type(exc).__name__}: {exc}",
                            retcode=0,
                            error_code="NATIVE_PARSE_FAILED",
                            retdesc=f"{type(exc).__name__}: {exc}",
                        )
                    )
            else:
                try:
                    media = await self.api.parse(link)
                    media.raw.setdefault("parsed_by", "api")
                    return media
                except asyncio.CancelledError:
                    raise
                except ParserAPIError as exc:
                    logger.debug("解析服务失败：%s | %s", link[:100], exc.retdesc)
                    errors.append(exc)
                except Exception as exc:
                    errors.append(
                        ParserAPIError(
                            message=f"{type(exc).__name__}: {exc}",
                            retcode=0,
                            error_code="INVALID_RESPONSE",
                            retdesc=f"{type(exc).__name__}: {exc}",
                        )
                    )
        raise self._choose_error(errors)

    def _choose_error(self, errors: list[ParserAPIError]) -> ParserAPIError:
        if not errors:
            return ParserAPIError(
                message="没有可用的解析引擎",
                error_code="PLATFORM_NOT_SUPPORTED",
                retdesc="没有可用的解析引擎",
            )
        # 1) Real platform-specific failure (native or API).
        for exc in errors:
            if (exc.error_code or "") not in _SOFT_CODES:
                return exc
        # 2) Any API error (e.g. auth / rate limit).
        for exc in errors:
            if exc is not None and exc.retcode not in (0, None):
                return exc
        # 3) Native unsupported + API unreachable -> explain both.
        has_unsupported = any(
            exc.error_code == "PLATFORM_NOT_SUPPORTED" for exc in errors
        )
        if has_unsupported and len(errors) > 1:
            api_error = errors[-1]
            api_detail = (api_error.retdesc or api_error.message or "").strip() or "未知原因"
            base_url = getattr(self.settings, "base_url", "") or "未配置"
            detail = (
                "当前链接未匹配到内置解析器（本地解析暂未覆盖该链接），且解析服务不可用"
                f"（服务地址：{base_url}；原因：{api_detail}）。"
                "所有已收录平台均支持本地解析，无需解析服务时可在设置中选择「仅内置解析」；"
                "如需额外回退，请确认解析服务已启动并在 WebUI / 插件设置中填写正确的服务地址。"
            )
            return ParserAPIError(
                message=detail,
                retcode=api_error.retcode,
                error_code=api_error.error_code or "CLIENT_CONNECT",
                retdesc=detail,
            )
        return errors[0]

    # region health -----------------------------------------------------
    async def api_health(self) -> tuple[bool, str]:
        return await self.api.health()

    async def _probe_api_health(self) -> tuple[bool, str]:
        """Probe the optional parser service and memoise the result briefly."""
        try:
            ok, detail = await self.api.health()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        self._health_cache = (time.monotonic(), bool(ok), str(detail))
        return bool(ok), str(detail)

    def _cached_api_health(self) -> tuple[bool, str] | None:
        cached = self._health_cache
        if cached is None:
            return None
        stamp, ok, detail = cached
        if time.monotonic() - stamp > self._health_cache_ttl:
            return None
        return ok, detail

    def _schedule_api_health_probe(self) -> None:
        task = self._health_probe_task
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._health_probe_task = loop.create_task(self._probe_api_health())

    def _optional_service_detail(self, native_desc: str, cached: tuple[bool, str] | None) -> str:
        if cached is None:
            return f"{native_desc} · 可选解析服务检测中"
        ok, detail = cached
        if self.mode == ENGINE_API_FIRST:
            if ok:
                return f"解析服务：{detail} · 已启用内置回退"
            return f"解析服务：{detail} · 已在后台重试，当前可回退{native_desc}"
        if ok:
            return f"{native_desc} · 解析服务在线"
        return f"{native_desc} · 可选解析服务未连接，全部已收录平台均可本地解析"

    async def health(self, *, background_probe: bool = False) -> tuple[bool, str]:
        mode = self.mode
        native_count = len(self.native.platform_names)
        ytdlp_note = "，yt-dlp 可用" if self.native.ytdlp_available else ""
        native_desc = f"内置解析引擎（{native_count} 个平台解析器{ytdlp_note}）"
        if mode == ENGINE_BUILTIN_ONLY:
            return True, native_desc
        if mode == ENGINE_API_ONLY:
            cached = self._cached_api_health()
            if cached is None:
                cached = await self._probe_api_health()
            return cached[0], f"解析服务：{cached[1]}"
        if background_probe:
            cached = self._cached_api_health()
            if cached is None:
                self._schedule_api_health_probe()
            return True, self._optional_service_detail(native_desc, cached)
        ok, detail = await self._probe_api_health()
        if mode == ENGINE_API_FIRST:
            if ok:
                return True, f"解析服务：{detail} · 已启用内置回退"
            return True, f"可选解析服务未连接（{detail}），当前使用{native_desc}"
        # builtin first
        if ok:
            return True, f"{native_desc} · 解析服务在线"
        return True, f"{native_desc} · 可选解析服务未连接，全部已收录平台均可本地解析"

    # endregion