"""Web console and JSON endpoints registered on the AstrBot dashboard.

The page itself lives in ``views/parsing-assistant/`` (AstrBot official plugin
view: static HTML/CSS/JS plus ``.astrbot-plugin/i18n`` metadata) and is shared
with the standalone local server (:mod:`local_server`) so both transports stay
in sync.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from astrbot.api import logger

from .config_sync import (
    apply_config_update,
    config_fingerprint,
    needs_client_reconfigure,
    sync_settings_from_raw,
)
from .links import PLATFORM_DOMAINS
from .web_payloads import (
    ASTRBOT_CONFIG_NOTICE,
    PLUGIN_AUTHOR,
    PLUGIN_NAME,
    PLUGIN_TITLE,
    PLUGIN_VERSION,
    config_payload,
    config_summary,
    parse_request,
    platforms_payload,
    stats_payload,
    status_payload,
)

try:  # pragma: no cover - depends on the AstrBot runtime version
    from astrbot.api.web import (
        error_response,
        json_response,
        request,
        stream_response,
    )
except Exception:  # pragma: no cover
    error_response = None  # type: ignore[assignment]
    json_response = None  # type: ignore[assignment]
    request = None  # type: ignore[assignment]
    stream_response = None  # type: ignore[assignment]

ROUTE_PREFIX = f"/{PLUGIN_NAME}"
# AstrBot official plugin views live under views/<view_name>/; the same files
# are served by the standalone local_server.py as well.
VIEW_NAME = "parsing-assistant"
WEBUI_DIR = Path(__file__).resolve().parent.parent / "views" / VIEW_NAME

_ASSET_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "assets/style.css": "text/css; charset=utf-8",
    "assets/app.js": "text/javascript; charset=utf-8",
}
_ASSET_ALIASES = {
    "style.css": "assets/style.css",
    "app.js": "assets/app.js",
}
_ASSET_CACHE: dict[str, tuple[float, str, str]] = {}


def load_asset(name: str) -> tuple[str, str] | None:
    """Return ``(text, content_type)`` for a whitelisted WebUI asset."""
    clean = str(name or "").lstrip("/")
    if clean.startswith(f"views/{VIEW_NAME}/"):
        clean = clean[len(f"views/{VIEW_NAME}/"):]
    clean = _ASSET_ALIASES.get(clean, clean)
    if clean not in _ASSET_TYPES:
        return None
    path = WEBUI_DIR / clean
    try:
        root = WEBUI_DIR.resolve()
        resolved = path.resolve()
        if resolved != root and root not in resolved.parents:
            return None
        mtime = path.stat().st_mtime
    except OSError:
        return None
    cached = _ASSET_CACHE.get(clean)
    if cached and cached[0] == mtime:
        return cached[1], cached[2]
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    content_type = _ASSET_TYPES[clean]
    _ASSET_CACHE[clean] = (mtime, text, content_type)
    return text, content_type


def _json(payload: Any, status_code: int = 200) -> Any:
    if json_response is not None:
        return json_response(payload, status_code=status_code)
    return payload


def _error(message: str, status_code: int = 400, data: Any = None) -> Any:
    if error_response is not None:
        return error_response(message, status_code=status_code, data=data)
    return {
        "status": "error",
        "message": message,
        "data": data,
        "_status_code": status_code,
    }


def _text_response(text: str, content_type: str) -> Any:
    if stream_response is not None:
        try:
            return stream_response([text], content_type=content_type)
        except Exception as exc:  # pragma: no cover - runtime specific
            logger.warning("返回 Web 资源失败：%s", exc)
    return text


def _response_body(response: Any) -> Any:
    """Extract a plain payload for tests / non-FastAPI environments."""
    if isinstance(response, dict):
        return response
    body = getattr(response, "body", None)
    if body:
        try:
            if isinstance(body, (bytes, bytearray)):
                return json.loads(body.decode("utf-8"))
            return json.loads(body)
        except Exception:
            return response
    return response


def _request_query() -> dict[str, str]:
    if request is None:
        return {}
    for attr in ("args", "query_params", "query"):
        value = getattr(request, attr, None)
        if value:
            try:
                return {str(k): str(v) for k, v in value.items()}
            except Exception:
                continue
    raw = getattr(request, "query_string", "")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "ignore")
    if raw:
        try:
            from urllib.parse import parse_qs

            parsed = parse_qs(str(raw))
            return {k: v[0] for k, v in parsed.items() if v}
        except Exception:
            pass
    return {}


class WebController:
    """Registers plugin routes through ``context.register_web_api``."""

    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.registered_routes = 0
        self._raw_fp: str | None = None

    def register(self) -> bool:
        register = getattr(self.plugin.context, "register_web_api", None)
        if not callable(register):
            logger.info("当前 AstrBot 版本未提供 register_web_api，Web 控制台未启用")
            return False
        routes = [
            ("/", self.dashboard, ["GET"], "解析助手 Web 控制台"),
            ("/assets/style.css", self.asset_style, ["GET"], "解析助手 WebUI 样式"),
            ("/assets/app.js", self.asset_script, ["GET"], "解析助手 WebUI 脚本"),
            ("/health", self.health, ["GET"], "插件健康检查"),
            ("/status", self.status, ["GET"], "插件与解析服务状态"),
            ("/stats", self.stats, ["GET"], "解析统计数据"),
            ("/platforms", self.platforms, ["GET"], "已收录平台与域名"),
            ("/parse", self.parse, ["POST"], "手动调用解析"),
            ("/env", self.env, ["GET"], "运行环境与依赖检查"),
            ("/env/install", self.env_install, ["POST"], "一键安装可选依赖（如 yt-dlp）"),
            ("/card-preview", self.card_preview, ["GET"], "渲染各信息卡风格预览图"),
            ("/fonts", self.fonts, ["GET"], "字体包与已安装字体状态"),
            ("/fonts/install", self.fonts_install, ["POST"], "安装开源字体完整包"),
            ("/config", self.config, ["GET", "POST"], "读取插件配置 / 修改配置（实时同步 AstrBot 插件配置）"),
        ]
        count = 0
        for route, handler, methods, description in routes:
            try:
                register(f"{ROUTE_PREFIX}{route}", handler, methods, description)
                count += 1
            except Exception as exc:
                logger.warning("注册 Web 路由 %s 失败：%s", route, exc)
        self.registered_routes = count
        if count:
            logger.info("✅ 解析助手 Web 控制台已注册 %d 个路由：%s/", count, ROUTE_PREFIX)
        return count > 0

    # region data helpers -----------------------------------------------
    async def _health(self) -> tuple[bool, str]:
        try:
            health = getattr(self.plugin, "check_health", None)
            if health is not None:
                try:
                    return await health(background_probe=True)
                except TypeError:
                    return await health()
            return await self.plugin.backend.health(background_probe=True)
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"

    def _raw_fingerprint(self) -> str:
        return config_fingerprint(getattr(self.plugin, "raw_config", None))

    async def _apply_runtime_settings(self) -> None:
        """Push the refreshed settings into live components."""
        settings = self.plugin.settings
        client = getattr(self.plugin, "client", None)
        if client is not None and hasattr(client, "reconfigure"):
            try:
                await client.reconfigure(
                    base_url=settings.base_url,
                    api_key=settings.api_key,
                    timeout=settings.api_timeout,
                    proxy=settings.proxy,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("应用解析服务配置失败：%s", exc)
        service = getattr(self.plugin, "service", None)
        try:
            if service is not None and hasattr(service, "configure_cache"):
                service.configure_cache(settings.result_cache_ttl)
            else:
                cache = getattr(self.plugin, "cache", None)
                if cache is not None:
                    cache.configure(settings.result_cache_ttl)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("应用缓存配置失败：%s", exc)
        if service is not None and hasattr(service, "clear_debounce"):
            try:
                service.clear_debounce()
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("重置防抖状态失败：%s", exc)

    async def _sync_from_raw(self) -> bool:
        """Detect external edits of the AstrBot/native config and apply them.

        AstrBot stores plugin configuration in ``AstrBotConfig`` (a dict-like
        object). When the plugin settings page changes values in place without
        reloading the plugin, comparing raw-config fingerprints lets the WebUI
        reflect the change on the next request / poll.
        """
        fingerprint = self._raw_fingerprint()
        if self._raw_fp is None:
            self._raw_fp = fingerprint
            return False
        if fingerprint == self._raw_fp:
            return False
        self._raw_fp = fingerprint
        raw_config = getattr(self.plugin, "raw_config", None)
        if raw_config is None:
            return False
        sync_settings_from_raw(self.plugin.settings, raw_config)
        await self._apply_runtime_settings()
        cache = getattr(self.plugin, "cache", None)
        if cache is not None:
            try:
                cache.clear()
            except Exception:
                pass
        return True

    def _config_payload_now(self) -> dict[str, Any]:
        payload = config_payload(
            self.plugin.settings,
            editable=True,
            notice=ASTRBOT_CONFIG_NOTICE,
            raw_config=getattr(self.plugin, "raw_config", None),
        )
        payload["config"].update(config_summary(self.plugin.settings))
        return payload

    # endregion

    # region handlers ---------------------------------------------------
    async def dashboard(self) -> Any:
        asset = load_asset("index.html")
        if asset is None:
            return _error(f"WebUI 资源缺失：views/{VIEW_NAME}/index.html", status_code=500)
        return _text_response(asset[0], asset[1])

    async def asset_style(self) -> Any:
        asset = load_asset("assets/style.css")
        if asset is None:
            return _error(f"WebUI 资源缺失：views/{VIEW_NAME}/assets/style.css", status_code=404)
        return _text_response(asset[0], asset[1])

    async def asset_script(self) -> Any:
        asset = load_asset("assets/app.js")
        if asset is None:
            return _error(f"WebUI 资源缺失：views/{VIEW_NAME}/assets/app.js", status_code=404)
        return _text_response(asset[0], asset[1])

    async def health(self) -> Any:
        ok, detail = await self._health()
        return _json(
            {
                "ok": bool(ok),
                "detail": detail,
                "version": PLUGIN_VERSION,
            }
        )

    async def status(self) -> Any:
        try:
            await self._sync_from_raw()
            ok, detail = await self._health()
            payload = status_payload(
                self.plugin,
                ok=ok,
                detail=detail,
                registered_routes=self.registered_routes,
                transport="astrbot",
            )
            return _json(payload)
        except Exception as exc:
            logger.exception("获取插件状态失败")
            return _error(f"获取状态失败：{exc}", status_code=500)

    async def stats(self) -> Any:
        try:
            return _json(stats_payload(self.plugin.stats, self.plugin.cache))
        except Exception as exc:
            logger.exception("获取统计数据失败")
            return _error(f"获取统计失败：{exc}", status_code=500)

    async def platforms(self) -> Any:
        try:
            await self._sync_from_raw()
            native = getattr(self.plugin, "native", None)
            return _json(
                platforms_payload(
                    self.plugin.settings,
                    native_platforms=getattr(native, "platform_names", None),
                    ytdlp_available=bool(getattr(native, "ytdlp_available", False)),
                )
            )
        except Exception as exc:
            logger.exception("获取平台列表失败")
            return _error(f"获取平台列表失败：{exc}", status_code=500)

    async def parse(self) -> Any:
        if request is None:
            return _error("当前环境不支持 Web 请求", status_code=503)
        payload: Any = {}
        try:
            payload = await request.json(default={})
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        url = str(payload.get("url") or payload.get("text") or "").strip()
        if not url:
            try:
                url = str(request.query.get("url", "", type=str) or "").strip()
            except Exception:
                url = ""
        download_media = bool(payload.get("download_media", False))
        body, status_code = await parse_request(
            self.plugin.public_api,
            self.plugin.service,
            url,
            download_media=download_media,
        )
        if status_code == 200:
            return _json(body, status_code=200)
        return _error(
            body.get("message", "解析失败"),
            status_code=status_code,
            data=body.get("data"),
        )

    async def env(self) -> Any:
        try:
            from .env_check import collect_environment

            env_payload = collect_environment(
                transport="astrbot",
                settings=self.plugin.settings,
                extra={"plugin_dir": str(WEBUI_DIR.parent.parent)},
            )
            return _json({"ok": True, "env": env_payload})
        except Exception as exc:
            logger.exception("环境检查失败")
            return _error(f"环境检查失败：{exc}", status_code=500)

    async def env_install(self) -> Any:
        if request is None:
            return _error("当前环境不支持 Web 请求", status_code=503)
        payload: Any = {}
        try:
            payload = await request.json(default={})
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        package = str(payload.get("package") or "").strip()
        try:
            from .env_check import INSTALLABLE_PACKAGES, install_package
        except Exception as exc:
            return _error(f"环境检查模块不可用：{exc}", status_code=500)
        if package not in INSTALLABLE_PACKAGES:
            return _error("不支持的安装目标", status_code=400)
        try:
            result = await install_package(package, timeout=240)
        except Exception as exc:
            logger.exception("一键安装失败")
            return _error(f"安装失败：{exc}", status_code=500)
        native = getattr(self.plugin, "native", None)
        if native is not None:
            try:
                native._ytdlp_available = None
            except Exception:
                pass
        if not result.get("ok"):
            return _error(
                result.get("message") or "安装失败",
                status_code=500,
                data=result,
            )
        return _json({"ok": True, "message": result.get("message"), "data": result})

    async def card_preview(self) -> Any:
        try:
            from .card_preview import render_style_previews

            query = _request_query()
            styles = None
            raw_styles = query.get("styles", "")
            if raw_styles:
                styles = [s.strip() for s in raw_styles.split(",") if s.strip()]
            result = await asyncio.to_thread(
                render_style_previews,
                self.plugin.settings,
                styles,
                query.get("theme") or None,
                query.get("font_zh") or None,
                query.get("font_en") or None,
            )
            return _json(result)
        except Exception as exc:
            logger.exception("生成卡片预览失败")
            return _error(f"生成卡片预览失败：{exc}", status_code=500)

    async def fonts(self) -> Any:
        try:
            from .font_manager import font_status

            return _json({"ok": True, **font_status()})
        except Exception as exc:
            logger.exception("读取字体状态失败")
            return _error(f"读取字体状态失败：{exc}", status_code=500)

    async def fonts_install(self) -> Any:
        if request is None:
            return _error("当前环境不支持 Web 请求", status_code=503)
        payload: Any = {}
        try:
            payload = await request.json(default={})
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        only = payload.get("only")
        if not isinstance(only, list) or not only:
            only = None
        try:
            from .font_manager import install_font_pack

            result = await install_font_pack(only=only)
            return _json(
                {
                    "ok": bool(result.get("ok")),
                    "message": result.get("message"),
                    "data": result,
                }
            )
        except Exception as exc:
            logger.exception("安装字体包失败")
            return _error(f"安装字体包失败：{exc}", status_code=500)

    async def config(self) -> Any:
        """Single route for GET/POST /config (avoids duplicate path routes)."""
        method = str(getattr(request, "method", "GET") or "GET").upper() if request is not None else "GET"
        if method == "POST":
            return await self.config_post()
        return await self.config_get()

    async def config_get(self) -> Any:
        try:
            await self._sync_from_raw()
            payload = self._config_payload_now()
            self._raw_fp = self._raw_fingerprint()
            return _json(payload)
        except Exception as exc:
            logger.exception("读取 Web 配置失败")
            return _error(f"读取配置失败：{exc}", status_code=500)

    async def config_post(self) -> Any:
        if request is None:
            return _error("当前环境不支持 Web 请求", status_code=503)
        payload: Any = {}
        try:
            payload = await request.json(default={})
        except Exception:
            payload = {}
        if not isinstance(payload, dict) or not payload:
            return _error("请提供要修改的配置项", status_code=400)
        try:
            result = apply_config_update(
                self.plugin.settings,
                self.plugin.raw_config,
                payload,
            )
        except Exception as exc:
            logger.exception("保存 Web 配置失败")
            return _error(f"保存配置失败：{exc}", status_code=500)
        if not result.get("ok"):
            return _error(
                str(result.get("message") or "保存配置失败"),
                status_code=400,
                data={"changed": result.get("changed") or []},
            )
        changed = list(result.get("changed") or [])
        if needs_client_reconfigure(changed):
            await self._apply_runtime_settings()
            cache = getattr(self.plugin, "cache", None)
            if cache is not None:
                try:
                    cache.clear()
                except Exception:
                    pass
        elif "rules.result_cache_ttl" in changed:
            await self._apply_runtime_settings()
        self._raw_fp = self._raw_fingerprint()
        out = self._config_payload_now()
        out["message"] = result.get("message")
        out["changed"] = changed
        out["saved"] = bool(result.get("saved"))
        return _json(out)

    # endregion


__all__ = [
    "WebController",
    "ROUTE_PREFIX",
    "PLUGIN_NAME",
    "PLUGIN_TITLE",
    "PLUGIN_VERSION",
    "PLUGIN_AUTHOR",
    "PLATFORM_DOMAINS",
    "load_asset",
]