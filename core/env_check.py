"""Runtime environment inspection and one-click dependency installation.

Used by the WebUI "环境检查" card on both the standalone local server and the
AstrBot plugin web console. Only a small allow-list of pip packages can be
installed from the WebUI, and the command is always executed with the same
Python interpreter that runs the plugin.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.metadata
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

# package key (public name) -> pip requirement spec
INSTALLABLE_PACKAGES: dict[str, str] = {
    "yt-dlp": "yt-dlp>=2024.10.22",
    "Pillow": "Pillow>=10.0.0",
    "httpx": "httpx>=0.24",
}

# module name -> import name used with find_spec
_PACKAGE_IMPORTS: dict[str, str] = {
    "yt-dlp": "yt_dlp",
    "Pillow": "PIL",
    "httpx": "httpx",
}

_PACKAGE_DIST_NAMES: dict[str, str] = {
    "yt-dlp": "yt-dlp",
    "Pillow": "pillow",
    "httpx": "httpx",
}


def _package_version(package: str) -> str:
    dist_name = _PACKAGE_DIST_NAMES.get(package, package)
    try:
        return str(importlib.metadata.version(dist_name))
    except Exception:
        pass
    try:
        module = importlib.import_module(_PACKAGE_IMPORTS.get(package, package))
        return str(getattr(module, "__version__", "") or "")
    except Exception:
        return ""


def package_installed(package: str) -> bool:
    import_name = _PACKAGE_IMPORTS.get(package, package.replace("-", "_"))
    try:
        return importlib.util.find_spec(import_name) is not None
    except Exception:
        return False


def _find_tool(names: tuple[str, ...]) -> str:
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return ""


def _cache_dir_writable() -> bool:
    try:
        base = Path(tempfile.gettempdir()) / "astrbot_parsing_assistant"
        base.mkdir(parents=True, exist_ok=True)
        probe = base / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def _pip_available() -> bool:
    try:
        return importlib.util.find_spec("pip") is not None
    except Exception:
        return False


def _disk_free_text() -> str:
    try:
        usage = shutil.disk_usage(Path.home())
        free_gb = usage.free / (1024 ** 3)
        return f"{free_gb:.1f} GB 可用"
    except Exception:
        return ""


def clear_env_caches() -> None:
    """Drop import/availability caches so newly installed packages are seen."""
    try:
        importlib.invalidate_caches()
    except Exception:
        pass
    try:
        from .native import ytdlp as ytdlp_module

        cache_clear = getattr(ytdlp_module._has_dedicated_extractor, "cache_clear", None)
        if callable(cache_clear):
            cache_clear()
    except Exception:
        pass


def collect_environment(
    *,
    transport: str = "astrbot",
    settings: Mapping[str, Any] | Any | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect Python, dependencies and tools; never raises."""
    py_version = platform.python_version()
    py_ok = sys.version_info >= (3, 10)
    python_info = {
        "version": py_version,
        "implementation": platform.python_implementation(),
        "executable": sys.executable,
        "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "ok": py_ok,
        "min_version": "3.10",
    }

    dependency_specs = [
        {
            "id": "httpx",
            "name": "httpx",
            "description": "请求库 · 基础依赖",
            "required": True,
            "installable": True,
        },
        {
            "id": "Pillow",
            "name": "Pillow",
            "description": "卡片渲染与图集拼接",
            "required": False,
            "installable": True,
        },
        {
            "id": "yt-dlp",
            "name": "yt-dlp",
            "description": "YouTube 等站点回退解析",
            "required": False,
            "installable": True,
        },
    ]
    dependencies: list[dict[str, Any]] = []
    optional_missing: list[str] = []
    required_missing: list[str] = []
    for spec in dependency_specs:
        installed = package_installed(spec["id"])
        version = _package_version(spec["id"]) if installed else ""
        dependencies.append({**spec, "installed": installed, "version": version})
        if not installed:
            if spec["required"]:
                required_missing.append(spec["id"])
            else:
                optional_missing.append(spec["id"])

    ffmpeg_path = _find_tool(("ffmpeg",))
    ffprobe_path = _find_tool(("ffprobe",))
    tools = [
        {
            "id": "ffmpeg",
            "name": "ffmpeg",
            "installed": bool(ffmpeg_path),
            "version": "",
            "path": ffmpeg_path,
            "required": False,
            "installable": False,
            "description": "音视频合并 / 转码辅助",
        },
        {
            "id": "ffprobe",
            "name": "ffprobe",
            "installed": bool(ffprobe_path),
            "version": "",
            "path": ffprobe_path,
            "required": False,
            "installable": False,
            "description": "媒体信息探测 · 随 ffmpeg 安装",
        },
    ]

    proxy = ""
    parser_engine = ""
    try:
        if settings is not None:
            if isinstance(settings, Mapping):
                proxy = str(settings.get("proxy") or "")
                parser_engine = str(settings.get("parser_engine") or "")
            else:
                proxy = str(getattr(settings, "proxy", "") or "")
                parser_engine = str(getattr(settings, "parser_engine", "") or "")
    except Exception:
        proxy = ""

    runtime_info: dict[str, Any] = {
        "transport": transport,
        "mode": "AstrBot 插件模式" if transport == "astrbot" else "本地独立模式",
        "python_executable": sys.executable,
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "pip_available": _pip_available(),
        "cache_writable": _cache_dir_writable(),
        "disk_free": _disk_free_text(),
        "proxy_configured": bool(proxy),
        "parser_engine": parser_engine,
    }
    if extra:
        runtime_info.update(extra)

    issues: list[dict[str, str]] = []
    if not py_ok:
        issues.append(
            {
                "level": "error",
                "message": f"Python {py_version} 过低，需要 3.10 及以上版本",
            }
        )
    for name in required_missing:
        issues.append({"level": "error", "message": f"缺少必需依赖 {name}"})
    for name in optional_missing:
        if name == "yt-dlp":
            issues.append(
                {
                    "level": "info",
                    "message": "yt-dlp 未安装（可选）：YouTube / Instagram 等站点需安装后才能解析，可点按上方卡片一键安装",
                }
            )
        else:
            issues.append(
                {"level": "info", "message": f"可选依赖 {name} 未安装，可在下方一键安装"}
            )
    if not runtime_info["pip_available"]:
        issues.append(
            {
                "level": "warn",
                "message": "当前 Python 缺少 pip，无法从 WebUI 安装依赖，请运行一键部署脚本",
            }
        )

    ok = not required_missing and py_ok
    return {
        "ok": ok,
        "python": python_info,
        "dependencies": dependencies,
        "tools": tools,
        "runtime": runtime_info,
        "issues": issues,
        "optional_missing": optional_missing,
        "required_missing": required_missing,
        "installable": sorted(INSTALLABLE_PACKAGES.keys()),
    }


def _truncate_log(text: str, limit: int = 4000) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return "…" + value[-limit:]


def _install_package_sync(package: str, timeout: int) -> dict[str, Any]:
    spec = INSTALLABLE_PACKAGES.get(package)
    if not spec:
        return {"ok": False, "package": package, "message": f"不允许安装的依赖：{package}", "log": ""}
    if not _pip_available():
        return {
            "ok": False,
            "package": package,
            "message": "当前 Python 缺少 pip，请先运行一键部署脚本或手动安装 pip",
            "log": "",
        }
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--disable-pip-version-check",
        "--no-input",
        spec,
    ]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        log = _truncate_log("\n".join(part for part in (proc.stdout, proc.stderr) if part))
        ok = proc.returncode == 0
        if ok:
            clear_env_caches()
            installed = package_installed(package)
            version = _package_version(package) if installed else ""
            return {
                "ok": installed,
                "package": package,
                "version": version,
                "message": (
                    f"{package} 安装成功" + (f"（v{version}）" if version else "")
                    if installed
                    else f"{package} 安装命令已结束，但仍未检测到模块"
                ),
                "log": log,
                "restart_hint": "依赖已装到当前 Python 环境，通常立即生效；若未生效请重启 AstrBot。",
            }
        return {
            "ok": False,
            "package": package,
            "message": f"{package} 安装失败（退出码 {proc.returncode}）",
            "log": log,
        }
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return {
            "ok": False,
            "package": package,
            "message": f"{package} 安装超时（>{timeout} 秒），请检查网络后重试",
            "log": _truncate_log("\n".join(str(p) for p in (out, err) if p)),
        }
    except Exception as exc:
        return {
            "ok": False,
            "package": package,
            "message": f"{package} 安装异常：{type(exc).__name__}: {exc}",
            "log": "",
        }


async def install_package(package: str, *, timeout: int = 240) -> dict[str, Any]:
    """Install an allow-listed pip package with the current interpreter."""
    return await asyncio.to_thread(_install_package_sync, str(package or "").strip(), timeout)