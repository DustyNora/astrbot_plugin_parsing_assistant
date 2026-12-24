#!/usr/bin/env python3
"""One-click local deployment for Astrbot Plugin Parsing Assistant.

What it does:
  1. Checks whether the required Python packages are available.
  2. Creates a private ``.venv`` inside the plugin folder if needed and
     installs ``requirements.txt`` (httpx + Pillow + optional yt-dlp).
  3. Starts ``local_server.py`` and opens the WebUI in the default browser.

Examples::

    python deploy_local.py
    python deploy_local.py --port 9000 --no-browser
    python deploy_local.py --skip-install
    python deploy_local.py --install-only
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent
VENV_DIR = PLUGIN_DIR / ".venv"
REQUIRED_IMPORTS = "import httpx, PIL"
CORE_REQUIREMENTS = ("httpx>=0.25.0", "Pillow>=10.0.0")


def log(message: str) -> None:
    print(message, flush=True)


def venv_python(venv_dir: Path = VENV_DIR) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _run(cmd: list[str], *, cwd: Path | None = None, check: bool = False) -> int:
    log("$ " + " ".join(str(part) for part in cmd))
    try:
        completed = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    except FileNotFoundError as exc:
        log(f"[!] 无法执行命令：{exc}")
        return 127
    except KeyboardInterrupt:
        return 130
    if check and completed.returncode != 0:
        raise SystemExit(completed.returncode)
    return completed.returncode


def python_has_deps(python_exe: str | Path = sys.executable) -> bool:
    try:
        completed = subprocess.run(
            [str(python_exe), "-c", REQUIRED_IMPORTS],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return completed.returncode == 0
    except Exception:
        return False


def pick_python() -> Path:
    """Prefer the plugin's own .venv when it already has the dependencies."""
    candidate = venv_python()
    if candidate.exists() and python_has_deps(candidate):
        return candidate
    return Path(sys.executable)


def create_venv(venv_dir: Path = VENV_DIR) -> Path:
    """Create the private virtual environment if it does not exist yet."""
    target = venv_python(venv_dir)
    if target.exists():
        return target
    log(f"[*] 正在创建独立虚拟环境：{venv_dir}")
    try:
        venv.EnvBuilder(with_pip=True, clear=False, upgrade_deps=False).create(str(venv_dir))
    except Exception as exc:
        log(f"[!] venv 创建失败（{exc}），改用当前 Python 环境")
        return Path(sys.executable)
    return target if target.exists() else Path(sys.executable)


def install_dependencies(python_exe: Path, requirements: Path) -> bool:
    env = os.environ.copy()
    env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    pip_base = [str(python_exe), "-m", "pip", "install", "--disable-pip-version-check"]

    def _pip(args: list[str]) -> int:
        log("$ " + " ".join(pip_base + args))
        try:
            return subprocess.run(pip_base + args, env=env).returncode
        except KeyboardInterrupt:
            return 130

    log("[*] 正在安装依赖（首次安装可能需要几分钟）…")
    code = 0
    if requirements.exists():
        code = _pip(["-r", str(requirements)])
    else:
        code = _pip(list(CORE_REQUIREMENTS))

    if code != 0:
        log("[!] 完整依赖安装失败，尝试仅安装核心依赖（httpx、Pillow）…")
        code = _pip(list(CORE_REQUIREMENTS))
    if code != 0:
        log("[!] 依赖安装失败。请检查网络后重试，或手动执行：")
        log(f"    {python_exe} -m pip install -r {requirements}")
        return False

    if python_has_deps(python_exe):
        ytdlp_ok = subprocess.run(
            [str(python_exe), "-c", "import yt_dlp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
        log("[✓] 依赖安装完成" + ("（yt-dlp 可用）" if ytdlp_ok else "（yt-dlp 未安装，YouTube 等站点不可用）"))
        return True
    log("[!] 依赖安装后仍无法导入 httpx / Pillow")
    return False


def ensure_environment(*, skip_install: bool = False, force_install: bool = False) -> Path:
    """Return the Python executable that should run the local server."""
    existing = venv_python()
    if existing.exists() and python_has_deps(existing) and not force_install:
        log(f"[✓] 检测到已就绪的虚拟环境：{existing}")
        return existing

    if skip_install:
        if not python_has_deps(sys.executable):
            log("[!] 当前环境缺少 httpx 或 Pillow，且已指定 --skip-install")
            raise SystemExit(2)
        return Path(sys.executable)

    if python_has_deps(sys.executable) and not force_install:
        log(f"[✓] 当前 Python 环境依赖齐全：{sys.executable}")
        return Path(sys.executable)

    log("[*] 当前环境缺少依赖，准备创建 .venv 并安装")
    python_exe = create_venv()
    if Path(python_exe) == venv_python() and not python_has_deps(python_exe):
        if not install_dependencies(python_exe, PLUGIN_DIR / "requirements.txt"):
            # Fall back to the system interpreter if it already has the deps.
            if python_has_deps(sys.executable):
                log("[*] 回退到当前 Python 环境运行")
                return Path(sys.executable)
            raise SystemExit(2)
    elif force_install:
        if not install_dependencies(python_exe, PLUGIN_DIR / "requirements.txt"):
            raise SystemExit(2)
    return Path(python_exe)


def build_server_command(
    python_exe: Path,
    *,
    host: str,
    port: int,
    data_dir: str | None,
    no_browser: bool,
) -> list[str]:
    cmd = [str(python_exe), str(PLUGIN_DIR / "local_server.py"), "--host", host, "--port", str(port)]
    if data_dir:
        cmd += ["--data-dir", data_dir]
    if no_browser:
        cmd.append("--no-browser")
    return cmd


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="deploy_local.py",
        description="Astrbot Plugin Parsing Assistant 本地一键部署",
    )
    parser.add_argument("--host", default="127.0.0.1", help="WebUI 监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=8760, help="WebUI 监听端口（默认 8760）")
    parser.add_argument("--data-dir", default=None, help="配置与数据目录（默认 ./data）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--skip-install", action="store_true", help="跳过依赖安装（依赖必须已存在）")
    parser.add_argument("--force-install", action="store_true", help="强制重新安装依赖")
    parser.add_argument("--install-only", action="store_true", help="仅准备环境，不启动服务")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if sys.version_info < (3, 9):
        log("[!] 需要 Python 3.9 及以上版本")
        return 2

    log("==============================================")
    log("  Astrbot Plugin Parsing Assistant · 本地一键部署")
    log("==============================================")
    python_exe = ensure_environment(
        skip_install=args.skip_install,
        force_install=args.force_install,
    )
    log(f"[✓] 运行环境：{python_exe}")
    if args.install_only:
        log("[✓] 环境准备完成（--install-only）")
        return 0

    server_script = PLUGIN_DIR / "local_server.py"
    if not server_script.exists():
        log(f"[!] 未找到 {server_script}")
        return 2
    cmd = build_server_command(
        python_exe,
        host=args.host,
        port=args.port,
        data_dir=args.data_dir,
        no_browser=args.no_browser,
    )
    log(f"[*] 启动本地 WebUI：http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}/")
    return _run(cmd, cwd=PLUGIN_DIR)


if __name__ == "__main__":
    raise SystemExit(main())