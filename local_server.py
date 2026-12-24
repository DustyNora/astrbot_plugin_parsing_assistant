#!/usr/bin/env python3
"""Standalone local server for Astrbot Plugin Parsing Assistant.

Runs the built-in parsing engine and the Apple-style WebUI without needing a
full AstrBot installation. Configuration is persisted to ``data/config.json``
(or ``$PARSING_ASSISTANT_DATA_DIR``).

Usage::

    python local_server.py            # http://127.0.0.1:8760/
    python local_server.py --port 9000 --no-browser
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
import types
import webbrowser
from logging import INFO, basicConfig, root as _root_logger
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

PLUGIN_DIR = Path(__file__).resolve().parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8760
MAX_BODY_BYTES = 1024 * 1024
_LOG_LEVELS = {
    "CRITICAL": 50,
    "ERROR": 40,
    "WARNING": 30,
    "INFO": 20,
    "DEBUG": 10,
    "NOTSET": 0,
}


def _resolve_data_dir(explicit: str | None = None) -> Path:
    raw = explicit or os.environ.get("PARSING_ASSISTANT_DATA_DIR") or (PLUGIN_DIR / "data")
    path = Path(raw).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def bootstrap_astrbot(data_dir: Path) -> bool:
    """Provide minimal ``astrbot`` shims when running outside AstrBot.

    Returns True when stubs were installed, False when a real AstrBot package
    is importable.
    """
    try:  # pragma: no cover - depends on host environment
        import astrbot  # noqa: F401
        import astrbot.api  # noqa: F401

        return False
    except Exception:
        pass

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = _root_logger
    api.AstrBotConfig = dict
    astrbot.api = api

    event_mod = types.ModuleType("astrbot.api.event")
    event_mod.AstrMessageEvent = type("AstrMessageEvent", (), {})

    class _Filter:
        class PermissionType:
            ADMIN = "admin"

        class EventMessageType:
            ALL = "all"

        @staticmethod
        def _decorator(*_args, **_kwargs):
            def deco(fn):
                return fn

            return deco

        command = _decorator
        event_message_type = _decorator
        permission_type = _decorator
        llm_tool = _decorator

    event_mod.filter = _Filter
    api.event = event_mod

    star_mod = types.ModuleType("astrbot.api.star")

    class _Context:
        def __init__(self) -> None:
            self.service = types.SimpleNamespace(provide=lambda *_a, **_k: None)

        def register_web_api(self, *_args, **_kwargs) -> None:
            return None

        def get_config(self) -> dict:
            return {}

    class _Star:
        def __init__(self, context=None) -> None:
            self.context = context

    def _register(*_args, **_kwargs):
        def deco(cls):
            return cls

        return deco

    star_mod.Context = _Context
    star_mod.Star = _Star
    star_mod.register = _register
    api.star = star_mod

    comp_mod = types.ModuleType("astrbot.api.message_components")

    class _Component:
        def __init__(self, *args, **kwargs) -> None:
            self.args = args
            self.kwargs = kwargs

    for _name in (
        "File",
        "Image",
        "Json",
        "Node",
        "Nodes",
        "Plain",
        "Record",
        "Reply",
        "Video",
    ):
        setattr(comp_mod, _name, type(_name, (_Component,), {}))
    api.message_components = comp_mod

    core_mod = types.ModuleType("astrbot.core")
    core_mod.__path__ = []
    utils_mod = types.ModuleType("astrbot.core.utils")
    utils_mod.__path__ = []
    path_mod = types.ModuleType("astrbot.core.utils.astrbot_path")
    path_mod.get_astrbot_plugin_data_path = lambda: str(data_dir)
    utils_mod.astrbot_path = path_mod
    core_mod.utils = utils_mod
    astrbot.core = core_mod

    for name, module in {
        "astrbot": astrbot,
        "astrbot.api": api,
        "astrbot.api.event": event_mod,
        "astrbot.api.star": star_mod,
        "astrbot.api.message_components": comp_mod,
        "astrbot.core": core_mod,
        "astrbot.core.utils": utils_mod,
        "astrbot.core.utils.astrbot_path": path_mod,
    }.items():
        sys.modules[name] = module
    return True


def _default_raw_config() -> dict[str, Any]:
    return {
        "api": {
            "parser_engine": "内置优先（失败回退解析服务）",
            "base_url": "http://127.0.0.1:8051",
            "api_key": "",
            "timeout": 30,
            "proxy": "",
            "health_check": True,
            "platform_cookies": "",
            "pan_enabled": True,
        },
        "rules": {
            "result_cache_ttl": 0,
            "remove_watermark": True,
        },
        "send": {},
    }


_bootstrap_flag = False
_bootstrap_done = False


def _bootstrap(data_dir: Path) -> None:
    global _bootstrap_flag, _bootstrap_done
    if _bootstrap_done:
        return
    _bootstrap_flag = bootstrap_astrbot(data_dir)
    _bootstrap_done = True


def _logger():
    if not _bootstrap_done:
        _bootstrap(_resolve_data_dir())
    from astrbot.api import logger

    return logger


class LocalRuntime:
    """Holds the plugin's core services outside AstrBot."""

    def __init__(self, data_dir: Path) -> None:
        from core.api import ParserAPIClient
        from core.backend import HybridBackend
        from core.config import PluginSettings
        from core.metrics import PluginStats, ResultCache
        from core.native import NativeEngine
        from core.public_api import ParsingAssistantPublicAPI
        from core.service import ParserService

        self.data_dir = data_dir
        self.config_path = data_dir / "config.json"
        self.raw_config = self._load_raw_config()
        self.settings = PluginSettings.from_config(self.raw_config)
        self.client = ParserAPIClient(
            self.settings.base_url,
            api_key=self.settings.api_key,
            timeout=self.settings.api_timeout,
            proxy=self.settings.proxy,
        )
        self.native = NativeEngine(self.settings)
        self.backend = HybridBackend(self.settings, self.client, self.native)
        self.stats = PluginStats()
        self.cache = ResultCache(self.settings.result_cache_ttl)
        self.public_api = ParsingAssistantPublicAPI(self.settings, self.backend)
        self.service = ParserService(self.settings, self.backend, None, self.stats, self.cache)

    # region config persistence -----------------------------------------
    def _load_raw_config(self) -> dict[str, Any]:
        raw = _default_raw_config()
        if not self.config_path.exists():
            return raw
        try:
            loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            _logger().warning("读取本地配置失败，使用默认配置：%s", exc)
            return raw
        if isinstance(loaded, dict):
            for section in ("api", "rules", "send"):
                value = loaded.get(section)
                if isinstance(value, dict):
                    raw[section].update(value)
        return raw

    def _save_raw_config(self) -> None:
        tmp = self.config_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.raw_config, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.config_path)

    async def update_config(self, payload: dict[str, Any]) -> tuple[bool, str]:
        from core.config_sync import apply_config_update, needs_client_reconfigure

        result = apply_config_update(self.settings, self.raw_config, payload)
        if not result.get("ok"):
            return False, str(result.get("message") or "保存配置失败")
        changed = list(result.get("changed") or [])
        self.service.clear_debounce()
        if needs_client_reconfigure(changed):
            s = self.settings
            await self.client.reconfigure(
                base_url=s.base_url,
                api_key=s.api_key,
                timeout=s.api_timeout,
                proxy=s.proxy,
            )
            self.cache.clear()
        if "rules.result_cache_ttl" in changed:
            self.service.configure_cache(self.settings.result_cache_ttl)
        try:
            self._save_raw_config()
        except Exception as exc:
            return False, f"写入配置文件失败：{exc}"
        return True, str(result.get("message") or "配置已保存并生效")

    # endregion

    async def check_health(self) -> tuple[bool, str]:
        try:
            return await self.backend.health(background_probe=True)
        except TypeError:
            return await self.backend.health()

    async def close(self) -> None:
        try:
            self.cache.clear()
        except Exception:
            pass
        try:
            await self.native.close()
        except Exception:
            pass
        try:
            await self.client.close()
        except Exception:
            pass


class _App:
    """Wires the runtime, an asyncio loop thread and the HTTP handlers."""

    def __init__(self, runtime: LocalRuntime) -> None:
        self.runtime = runtime
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="parsing-assistant-loop", daemon=True
        )
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def call(self, coro: Any, timeout: float = 180.0) -> Any:
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result(timeout=timeout)

    def stop(self) -> None:
        try:
            self.call(self.runtime.close(), timeout=15)
        except Exception:
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)


def _make_handler(app: _App):
    from core.web_controller import load_asset
    from core.web_payloads import (
        LOCAL_CONFIG_NOTICE,
        PLUGIN_VERSION,
        config_payload,
        parse_request,
        platforms_payload,
        stats_payload,
        status_payload,
    )
    from core.models import ParsedMedia, normalize_media

    runtime = app.runtime

    class Handler(BaseHTTPRequestHandler):
        server_version = "ParsingAssistantLocal/" + PLUGIN_VERSION
        protocol_version = "HTTP/1.1"

        # region helpers ------------------------------------------------
        def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
            _logger().info("%s - %s", self.address_string(), fmt % args)

        def _send(
            self,
            status: int,
            body: bytes,
            content_type: str,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(
                status,
                body,
                "application/json; charset=utf-8",
                {"Cache-Control": "no-store"},
            )

        def _send_error_json(self, message: str, status: int, data: Any = None) -> None:
            self._send_json(
                {"status": "error", "message": message, "data": data}, status=status
            )

        def _read_json(self) -> tuple[dict[str, Any] | None, str]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None, "无效的 Content-Length"
            if length <= 0:
                return {}, ""
            if length > MAX_BODY_BYTES:
                return None, "请求体过大"
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                return None, "请求体不是有效的 JSON"
            if not isinstance(payload, dict):
                return None, "请求体必须是 JSON 对象"
            return payload, ""

        # endregion

        # region routing ------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path or "/"
            query = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                return self._serve_asset("index.html")
            if path in ("/assets/style.css", "/style.css"):
                return self._serve_asset("assets/style.css")
            if path in ("/assets/app.js", "/app.js"):
                return self._serve_asset("assets/app.js")
            if path == "/favicon.ico":
                return self._send(HTTPStatus.NO_CONTENT, b"", "image/x-icon")

            try:
                if path == "/health":
                    ok, detail = app.call(runtime.check_health())
                    return self._send_json(
                        {"ok": bool(ok), "detail": detail, "version": PLUGIN_VERSION}
                    )
                if path == "/status":
                    ok, detail = app.call(runtime.check_health())
                    payload = status_payload(
                        runtime,
                        ok=ok,
                        detail=detail,
                        registered_routes=11,
                        transport="local",
                    )
                    return self._send_json(payload)
                if path == "/stats":
                    return self._send_json(stats_payload(runtime.stats, runtime.cache))
                if path == "/env":
                    from core.env_check import collect_environment

                    env = collect_environment(
                        transport="local",
                        settings=runtime.settings,
                        extra={"data_dir": str(runtime.data_dir)},
                    )
                    return self._send_json({"ok": True, "env": env})
                if path == "/platforms":
                    return self._send_json(
                        platforms_payload(
                            runtime.settings,
                            native_platforms=runtime.native.platform_names,
                            ytdlp_available=bool(runtime.native.ytdlp_available),
                        )
                    )
                if path == "/card-preview":
                    from core.card_preview import render_style_previews

                    raw_styles = (query.get("styles") or [""])[0]
                    styles = [s.strip() for s in raw_styles.split(",") if s.strip()] or None
                    payload = render_style_previews(
                        runtime.settings,
                        styles,
                        (query.get("theme") or [None])[0],
                        (query.get("font_zh") or [None])[0],
                        (query.get("font_en") or [None])[0],
                    )
                    return self._send_json(payload)
                if path == "/fonts":
                    from core.font_manager import font_status

                    return self._send_json({"ok": True, **font_status()})
                if path == "/config":
                    payload = config_payload(
                        runtime.settings,
                        editable=True,
                        notice=LOCAL_CONFIG_NOTICE,
                        raw_config=runtime.raw_config,
                    )
                    return self._send_json(payload)
            except Exception as exc:
                _logger().exception("处理 GET %s 失败", path)
                return self._send_error_json(f"服务器内部错误：{exc}", 500)

            return self._send_error_json("接口不存在", 404)

        def do_HEAD(self) -> None:  # noqa: N802
            return self.do_GET()

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path or "/"
            payload, error = self._read_json()
            if payload is None:
                return self._send_error_json(error or "请求体无效", 400)

            try:
                if path == "/config":
                    ok, message = app.call(runtime.update_config(payload))
                    if not ok:
                        return self._send_error_json(message, 400)
                    result = config_payload(
                        runtime.settings,
                        editable=True,
                        notice=LOCAL_CONFIG_NOTICE,
                        raw_config=runtime.raw_config,
                    )
                    result["message"] = message
                    return self._send_json(result)
                if path == "/env/install":
                    from core.env_check import INSTALLABLE_PACKAGES, install_package

                    package = str(payload.get("package") or "").strip()
                    if package not in INSTALLABLE_PACKAGES:
                        return self._send_error_json("不支持的安装目标", 400)
                    result = app.call(install_package(package, timeout=240), timeout=280)
                    if isinstance(result, Exception):
                        return self._send_error_json(f"安装失败：{result}", 500)
                    try:
                        runtime.native._ytdlp_available = None
                    except Exception:
                        pass
                    if not result.get("ok"):
                        return self._send_json(
                            {
                                "ok": False,
                                "message": result.get("message") or "安装失败",
                                "data": result,
                            },
                            status=500,
                        )
                    return self._send_json({"ok": True, "message": result.get("message"), "data": result})
                if path == "/fonts/install":
                    from core.font_manager import install_font_pack

                    only = payload.get("only")
                    if not isinstance(only, list) or not only:
                        only = None
                    result = app.call(install_font_pack(only=only), timeout=900)
                    if isinstance(result, Exception):
                        return self._send_error_json(f"字体包安装失败：{result}", 500)
                    return self._send_json(
                        {
                            "ok": bool(result.get("ok")),
                            "message": result.get("message"),
                            "data": result,
                        }
                    )
                if path == "/parse":
                    url = str(payload.get("url") or payload.get("text") or "").strip()
                    download_media = bool(payload.get("download_media", False))
                    if not url:
                        return self._send_error_json("请提供要解析的 url", 400)
                    started = time.monotonic()
                    runtime.stats.record_parse_start()
                    body, status = app.call(
                        parse_request(
                            runtime.public_api,
                            runtime.service,
                            url,
                            download_media=download_media,
                        ),
                        timeout=300,
                    )
                    elapsed_ms = (time.monotonic() - started) * 1000.0
                    if status == 200:
                        data = body.get("data") or {}
                        media: ParsedMedia = normalize_media(data)
                        media.raw["parsed_by"] = data.get("parsed_by", "")
                        runtime.stats.record_parse_success(
                            media,
                            elapsed_ms=elapsed_ms,
                            engine=str(data.get("parsed_by") or ""),
                        )
                        runtime.cache.put(url, media)
                        body["elapsed_ms"] = round(elapsed_ms, 1)
                    else:
                        runtime.stats.record_parse_error(str(body.get("message") or ""))
                    return self._send_json(body, status=status)
            except Exception as exc:
                _logger().exception("处理 POST %s 失败", path)
                return self._send_error_json(f"服务器内部错误：{exc}", 500)

            return self._send_error_json("接口不存在", 404)

        # endregion

        def _serve_asset(self, name: str) -> None:
            try:
                asset = load_asset(name)
            except Exception:
                asset = None
            if asset is None:
                return self._send_error_json(f"WebUI 资源缺失：views/parsing-assistant/{name}", 404)
            text, content_type = asset
            self._send(
                HTTPStatus.OK,
                text.encode("utf-8"),
                content_type,
                {"Cache-Control": "no-cache"},
            )

    return Handler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    data_dir: Path | None = None,
) -> tuple[ThreadingHTTPServer, _App]:
    """Build the HTTP server (useful for tests). Caller must call ``app.stop``."""
    resolved = data_dir or _resolve_data_dir()
    _bootstrap(resolved)
    runtime = LocalRuntime(resolved)
    app = _App(runtime)
    handler = _make_handler(app)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server, app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="local_server.py",
        description="Astrbot Plugin Parsing Assistant 本地 WebUI 服务器",
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口（默认 8760）")
    parser.add_argument("--data-dir", default=None, help="配置与数据目录（默认 ./data）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--log-level", default="INFO", help="日志级别（默认 INFO）")
    args = parser.parse_args(argv)

    basicConfig(
        level=_LOG_LEVELS.get(str(args.log_level).upper(), INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    data_dir = _resolve_data_dir(args.data_dir)
    _bootstrap(data_dir)
    from astrbot.api import logger

    log = logger

    try:
        import httpx  # noqa: F401
    except Exception:
        log.error("缺少依赖 httpx，请先运行：python deploy_local.py 或 pip install -r requirements.txt")
        return 2

    try:
        server, app = create_server(args.host, args.port, data_dir)
    except OSError as exc:
        log.error("无法在 %s:%s 启动服务：%s", args.host, args.port, exc)
        return 1

    host, port = server.server_address[:2]
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{display_host}:{port}/"
    runtime = app.runtime
    native_names = "、".join(runtime.native.platform_names) or "无"
    log.info("Astrbot Plugin Parsing Assistant 本地服务已启动")
    log.info("  WebUI     : %s", url)
    log.info("  引擎模式  : %s", runtime.backend.mode)
    log.info("  内置解析器: %s", native_names)
    log.info("  数据目录  : %s", data_dir)
    log.info("  API Key   : %s", "已配置" if runtime.settings.api_key else "未配置（可选）")
    log.info("按 Ctrl+C 停止服务")

    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.6)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("正在停止服务…")
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
        app.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())