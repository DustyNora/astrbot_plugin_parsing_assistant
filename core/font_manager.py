"""Open-source, commercial-friendly font catalog (bundled + optional full pack).

All catalog fonts use the SIL Open Font License 1.1 (OFL-1.1): they can be used,
modified and redistributed commercially, provided the OFL notice is kept and
the reserved font names are respected.

Cards never depend on system fonts by default: a trimmed but broad-coverage
subset of every catalog font (GB2312 plus Latin, punctuation, kana and common
symbols) ships inside the plugin under ``assets/fonts``.  The complete,
full-codepoint font files are 68-100 MB, so they remain an optional pack that
can be installed on demand into the plugin data directory; user-installed files
take precedence over the bundled subsets (useful for rare characters).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Callable, Iterable

FONT_NAMES_ZH = (
    "跟随风格",
    "系统字体",
    "思源黑体",
    "思源宋体",
    "霞鹜文楷",
    "站酷快乐体",
)
FONT_NAMES_EN = (
    "跟随风格",
    "系统字体",
    "Inter",
    "Poppins",
    "Montserrat",
    "JetBrains Mono",
)

# Style -> (Chinese font, English/Latin font).  Used when a config option is
# set to "跟随风格".
STYLE_FONT_PAIRS: dict[str, tuple[str, str]] = {
    "毛玻璃": ("思源黑体", "Inter"),
    "社交卡片": ("思源宋体", "Poppins"),
    "暗夜霓虹": ("站酷快乐体", "Montserrat"),
    "渐变海报": ("霞鹜文楷", "Poppins"),
    "终端窗口": ("思源黑体", "JetBrains Mono"),
    "极简杂志": ("思源宋体", "Montserrat"),
    "便当盒": ("思源黑体", "Inter"),
    "极光": ("思源黑体", "Poppins"),
    "电影票根": ("思源宋体", "JetBrains Mono"),
    "黑胶唱片": ("思源黑体", "Montserrat"),
}

_RAW_GF = "https://raw.githubusercontent.com/google/fonts/main/ofl"
_RAW_GF_MAIN = "https://raw.githubusercontent.com/google/fonts/main"

FONT_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "noto_sans_sc",
        "name": "思源黑体",
        "lang": "zh",
        "style": "现代无衬线 · 清晰均衡，适合正文与长文本",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/notosanssc/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/notosanssc",
        "filename": "NotoSansSC[wght].ttf",
        "url": f"{_RAW_GF}/notosanssc/NotoSansSC%5Bwght%5D.ttf",
        "size_mb": 17.0,
        "variable": True,
    },
    {
        "id": "noto_serif_sc",
        "name": "思源宋体",
        "lang": "zh",
        "style": "人文宋体 · 书卷气，适合资讯与图文卡片",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/notoserifsc/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/notoserifsc",
        "filename": "NotoSerifSC[wght].ttf",
        "url": f"{_RAW_GF}/notoserifsc/NotoSerifSC%5Bwght%5D.ttf",
        "size_mb": 24.0,
        "variable": True,
    },
    {
        "id": "lxgw_wenkai",
        "name": "霞鹜文楷",
        "lang": "zh",
        "style": "手写楷体 · 温润亲和，适合海报与生活内容",
        "license": "SIL OFL 1.1",
        "license_url": "https://raw.githubusercontent.com/lxgw/LxgwWenKai/main/LICENSE",
        "source": "https://github.com/lxgw/LxgwWenKai",
        "filename": "LXGWWenKai-Regular.ttf",
        "url": "https://github.com/lxgw/LxgwWenKai/releases/download/v1.520/LXGWWenKai-Regular.ttf",
        "size_mb": 23.6,
        "variable": False,
    },
    {
        "id": "zcool_kuaile",
        "name": "站酷快乐体",
        "lang": "zh",
        "style": "圆润展示体 · 活泼跳脱，适合标题与轻快主题",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/zcoolkuaile/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/zcoolkuaile",
        "filename": "ZCOOLKuaiLe-Regular.ttf",
        "url": f"{_RAW_GF}/zcoolkuaile/ZCOOLKuaiLe-Regular.ttf",
        "size_mb": 1.45,
        "variable": False,
    },
    {
        "id": "inter",
        "name": "Inter",
        "lang": "en",
        "style": "中性现代无衬线 · 小字号清晰，界面感强",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/inter/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/inter",
        "filename": "Inter[opsz,wght].ttf",
        "url": f"{_RAW_GF}/inter/Inter%5Bopsz%2Cwght%5D.ttf",
        "size_mb": 0.84,
        "variable": True,
    },
    {
        "id": "poppins",
        "name": "Poppins",
        "lang": "en",
        "style": "几何圆体 · 标题与数字醒目，适合社交/海报",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/poppins/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/poppins",
        "filename": "Poppins-Regular.ttf",
        "url": f"{_RAW_GF}/poppins/Poppins-Regular.ttf",
        "bold_filename": "Poppins-SemiBold.ttf",
        "bold_url": f"{_RAW_GF}/poppins/Poppins-SemiBold.ttf",
        "size_mb": 0.16,
        "variable": False,
    },
    {
        "id": "montserrat",
        "name": "Montserrat",
        "lang": "en",
        "style": "几何宽体 · 标题有张力，适合霓虹/潮流风",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/montserrat/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/montserrat",
        "filename": "Montserrat[wght].ttf",
        "url": f"{_RAW_GF}/montserrat/Montserrat%5Bwght%5D.ttf",
        "size_mb": 0.71,
        "variable": True,
    },
    {
        "id": "jetbrains_mono",
        "name": "JetBrains Mono",
        "lang": "en",
        "style": "等宽代码字体 · 适合终端窗口与数据读数",
        "license": "SIL OFL 1.1",
        "license_url": f"{_RAW_GF}/jetbrainsmono/OFL.txt",
        "source": "https://github.com/google/fonts/tree/main/ofl/jetbrainsmono",
        "filename": "JetBrainsMono[wght].ttf",
        "url": f"{_RAW_GF}/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
        "size_mb": 0.18,
        "variable": True,
    },
)

_BY_NAME = {entry["name"]: entry for entry in FONT_CATALOG}
_BY_ID = {entry["id"]: entry for entry in FONT_CATALOG}


def normalize_font_choice(value: Any, kind: str) -> str:
    choices = FONT_NAMES_ZH if kind == "zh" else FONT_NAMES_EN
    text = str(value or "").strip()
    return text if text in choices else "跟随风格"


def fonts_dir() -> Path:
    """Return the plugin data font directory (not created)."""
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        return (
            Path(get_astrbot_plugin_data_path())
            / "astrbot_plugin_parsing_assistant"
            / "fonts"
        )
    except Exception:
        return Path(__file__).resolve().parent.parent / "data" / "fonts"


def bundled_fonts_dir() -> Path:
    """Return the read-only font directory shipped with the plugin."""
    return Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _file_ready(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 4096
    except OSError:
        return False


def _bundled_filename(filename: str) -> str:
    """Bundled subsets ship as lossless WOFF2 (smaller than TTF in the zip)."""
    return str(Path(filename).with_suffix(".woff2"))


def _bundled_file_ready(base: Path, filename: str) -> bool:
    """Whether the read-only bundled font exists as WOFF2 or legacy TTF."""
    return _file_ready(base / _bundled_filename(filename)) or _file_ready(
        base / filename
    )


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return a == b


def find_font_file(name: str, bold: bool = False, dest: Path | None = None) -> Path | None:
    """Return an installed (or bundled) catalog font file, or ``None``.

    With an explicit ``dest`` only that directory is searched (installer /
    tests).  Otherwise the plugin data directory (full TTF pack installed by
    the user) is preferred and the bundled WOFF2 subset under ``assets/fonts``
    is the built-in fallback.
    """
    entry = _BY_NAME.get(str(name or "").strip())
    if entry is None:
        return None
    bundled = bundled_fonts_dir()
    bases = [dest] if dest is not None else [fonts_dir(), bundled]
    original_names: list[str] = []
    if bold and entry.get("bold_filename"):
        original_names.append(entry["bold_filename"])
    original_names.append(entry["filename"])
    for base in bases:
        is_bundled = _same_dir(base, bundled)
        for original in original_names:
            if is_bundled:
                candidates = (
                    base / _bundled_filename(original),
                    base / original,
                )
            else:
                candidates = (base / original,)
            for path in candidates:
                if _file_ready(path):
                    return path
    return None


def _style_pair(style: Any) -> tuple[str, str]:
    try:
        from .card_styles import normalize_style

        key = normalize_style(str(style or ""))
    except Exception:
        key = str(style or "")
    return STYLE_FONT_PAIRS.get(key, STYLE_FONT_PAIRS["毛玻璃"])


def resolve_font_names(
    font_zh: Any, font_en: Any, style: Any
) -> tuple[str, str]:
    """Resolve configured choices into concrete catalog names (or 系统字体)."""
    pair_zh, pair_en = _style_pair(style)
    zh = normalize_font_choice(font_zh, "zh")
    en = normalize_font_choice(font_en, "en")
    if zh == "跟随风格":
        zh = pair_zh
    if en == "跟随风格":
        en = pair_en
    return zh, en


def resolve_font_paths(
    font_zh: Any,
    font_en: Any,
    style: Any,
    dest: Path | None = None,
    bold: bool = False,
) -> tuple[Path | None, Path | None]:
    """Resolve font files for CJK and Latin slots; missing files return None."""
    zh, en = resolve_font_names(font_zh, font_en, style)
    zh_path = None if zh == "系统字体" else find_font_file(zh, bold=bold, dest=dest)
    en_path = None if en == "系统字体" else find_font_file(en, bold=bold, dest=dest)
    return zh_path, en_path


def font_status(dest: Path | None = None) -> dict[str, Any]:
    base = dest or fonts_dir()
    bundled = bundled_fonts_dir()
    entries = []
    installed_count = 0
    bundled_count = 0
    for entry in FONT_CATALOG:
        path = base / entry["filename"]
        installed = _file_ready(path)
        is_bundled = _bundled_file_ready(bundled, entry["filename"])
        if installed:
            installed_count += 1
        if is_bundled:
            bundled_count += 1
        item = {
            "id": entry["id"],
            "name": entry["name"],
            "lang": entry["lang"],
            "style": entry["style"],
            "license": entry["license"],
            "license_url": entry["license_url"],
            "source": entry["source"],
            "size_mb": entry["size_mb"],
            "installed": installed,
            "bundled": is_bundled,
            "available": installed or is_bundled,
            "filename": entry["filename"],
        }
        if entry.get("bold_filename"):
            item["bold_installed"] = _file_ready(base / entry["bold_filename"])
            item["bold_bundled"] = _bundled_file_ready(bundled, entry["bold_filename"])
        entries.append(item)
    langs: dict[str, dict[str, Any]] = {}
    for lang in ("zh", "en"):
        group = [entry for entry in entries if entry["lang"] == lang]
        installed_lang = sum(1 for entry in group if entry["installed"])
        langs[lang] = {
            "installed": installed_lang,
            "total": len(group),
            "all_installed": bool(group) and installed_lang == len(group),
            "total_size_mb": round(sum(float(entry["size_mb"]) for entry in group), 1),
        }
    return {
        "dir": str(base),
        "bundled_dir": str(bundled),
        "installed": installed_count,
        "bundled": bundled_count,
        "total": len(FONT_CATALOG),
        "all_installed": installed_count == len(FONT_CATALOG),
        "total_size_mb": round(sum(float(e["size_mb"]) for e in FONT_CATALOG), 1),
        "langs": langs,
        "fonts": entries,
        "style_pairs": {k: list(v) for k, v in STYLE_FONT_PAIRS.items()},
        "choices_zh": list(FONT_NAMES_ZH),
        "choices_en": list(FONT_NAMES_EN),
    }


async def _download_file(url: str, target: Path, timeout: float, client: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    try:
        if client is not None:
            async with client.stream("GET", url, timeout=timeout) as response:
                response.raise_for_status()
                with open(temp, "wb") as handle:
                    async for chunk in response.aiter_bytes(1024 * 256):
                        if chunk:
                            handle.write(chunk)
        else:
            import urllib.request

            def _fetch() -> None:
                req = urllib.request.Request(url, headers={"User-Agent": "astrbot-plugin-parsing-assistant"})
                with urllib.request.urlopen(req, timeout=timeout) as response, open(temp, "wb") as handle:
                    while True:
                        chunk = response.read(1024 * 256)
                        if not chunk:
                            break
                        handle.write(chunk)

            await asyncio.to_thread(_fetch)
        if not _file_ready(temp):
            raise RuntimeError("下载文件为空或过小")
        os.replace(temp, target)
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


async def install_font_pack(
    progress: Callable[[str], None] | None = None,
    only: Iterable[str] | None = None,
    dest: Path | None = None,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Download missing catalog fonts into the plugin data directory.

    Existing files are skipped, failed downloads leave no partial files, and
    re-running resumes only the missing ones.
    """
    base = dest or fonts_dir()
    selected = None if only is None else {str(x) for x in only}
    zh_ids = {e["id"] for e in FONT_CATALOG if e["lang"] == "zh"}
    en_ids = {e["id"] for e in FONT_CATALOG if e["lang"] == "en"}
    if selected is not None and selected <= en_ids:
        pack_label = "英文字体"
    elif selected is not None and selected <= zh_ids:
        pack_label = "中文字体"
    else:
        pack_label = "字体包"
    targets: list[tuple[str, str, Path]] = []
    for entry in FONT_CATALOG:
        if selected is not None and entry["id"] not in selected and entry["name"] not in selected:
            continue
        targets.append((entry["filename"], entry["url"], base / entry["filename"]))
        if entry.get("bold_filename") and entry.get("bold_url"):
            targets.append((entry["bold_filename"], entry["bold_url"], base / entry["bold_filename"]))
    client = None
    try:
        import httpx

        client = httpx.AsyncClient(follow_redirects=True, headers={"User-Agent": "astrbot-plugin-parsing-assistant"})
    except Exception:
        client = None
    installed: list[str] = []
    skipped: list[str] = []
    failed: list[dict[str, str]] = []
    try:
        for filename, url, path in targets:
            if _file_ready(path):
                skipped.append(filename)
                continue
            if progress:
                try:
                    progress(f"正在下载字体：{filename}")
                except Exception:
                    pass
            try:
                await _download_file(url, path, timeout, client)
                installed.append(filename)
            except Exception as exc:
                failed.append({"file": filename, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                pass
    if failed:
        message = f"{pack_label}部分完成：新增 {len(installed)} 个，跳过 {len(skipped)} 个，失败 {len(failed)} 个"
    elif installed:
        message = f"{pack_label}安装完成：新增 {len(installed)} 个文件，跳过 {len(skipped)} 个"
    else:
        message = f"{pack_label}已完整安装，无需重复下载"
    return {
        "ok": not failed,
        "message": message,
        "installed": installed,
        "skipped": skipped,
        "failed": failed,
        "status": font_status(base),
    }


__all__ = [
    "FONT_CATALOG",
    "FONT_NAMES_EN",
    "FONT_NAMES_ZH",
    "STYLE_FONT_PAIRS",
    "bundled_fonts_dir",
    "find_font_file",
    "font_status",
    "fonts_dir",
    "install_font_pack",
    "normalize_font_choice",
    "resolve_font_names",
    "resolve_font_paths",
]


if __name__ == "__main__":  # pragma: no cover - manual installer CLI
    result = asyncio.run(install_font_pack(progress=print))
    print(result["message"])
    for failure in result["failed"]:
        print(f"  ✗ {failure['file']}: {failure['error']}")
    raise SystemExit(0 if result["ok"] else 1)