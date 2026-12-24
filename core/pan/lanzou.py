"""蓝奏云网盘直链解析（匿名免登录，支持提取密码与文件夹列表）。

实测链路（2026-12）：
1. GET 分享页，若命中阿里云盾反爬（``acw_sc__v2``）则本地计算 Cookie 后重试；
2. 分享页提供文件名 / 大小 / 跳转地址 ``/tp/{code}?webtp={...}``；
3. GET ``/tp/{code}?webtp={...}`` 得到签名 ``var vidksek`` 与接口 ``ajaxfile.php?file={id}``；
4. POST ``ajaxfile.php``（``action=downprocess&sign=..&p=密码&kd=1``）；
5. 直链 = ``dom + "/file/" + url``，限时有效。

旧域名仍保留 ``ajaxm.php`` 流程兼容；文件夹分享走 ``filemoreajax.php`` 列出文件。
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

from astrbot.api import logger

from ..native.base import (
    MOBILE_UA,
    NativeParseError,
    NativeUnsupportedError,
    make_media,
)

PLATFORM = "蓝奏云"

# 蓝奏云域名极多且持续新增（lanzou.com / lanzoux / lanzoui / lanzouf / lanzoul / ...）。
_DOMAIN_RE = re.compile(r"(?:^|\.)lanzou[a-z]?\.com$", re.I)

# acw_sc__v2（阿里云盾）反爬固定算法参数。
_ACW_SBOX = [
    0xF, 0x23, 0x1D, 0x18, 0x21, 0x10, 0x1, 0x26, 0xA, 0x9,
    0x13, 0x1F, 0x28, 0x1B, 0x16, 0x17, 0x19, 0xD, 0x6, 0xB,
    0x27, 0x12, 0x14, 0x8, 0xE, 0x15, 0x20, 0x1A, 0x2, 0x1E,
    0x7, 0x4, 0x11, 0x5, 0x3, 0x1C, 0x22, 0x25, 0xC, 0x24,
]
_ACW_SEED = "3000176000856006061501533003690027800375"

_PWD_RE = re.compile(r"(?:密码|提取码|访问码|验证码)\s*[:：]?\s*([A-Za-z0-9]{4,6})")
_DEAD_MARKERS = ("取消分享", "来晚啦", "文件已删除", "链接已失效", "分享已取消")

_RE_TP_HREF = re.compile(r"[\"']([^\"']*?/tp/[^\"']*?webtp=[^\"']*)[\"']", re.I)
_RE_TP_HREF_ALT = re.compile(r"(?:link\.href\s*=\s*|href\s*=\s*)[\"']([^\"']*?/tp/[^\"'#]*)[\"']", re.I)
_RE_VAR = re.compile(r"var\s+(\w+)\s*=\s*['\"]([^'\"]*)['\"]")
_RE_AJAX_URL = re.compile(r"url\s*:\s*['\"]([^'\"]*(?:ajaxm|ajaxfile)[^'\"]*)['\"]", re.I)


def _acw_sc_v2(arg1: str) -> str:
    """本地计算阿里云盾 acw_sc__v2 Cookie 值（固定算法）。"""
    arg1 = (arg1 or "").strip()
    if not arg1:
        return ""
    q = [""] * len(_ACW_SBOX)
    for x, ch in enumerate(arg1):
        for z, pos in enumerate(_ACW_SBOX):
            if pos == x + 1:
                q[z] = ch
    tmp = "".join(q)
    out: list[str] = []
    for i in range(0, min(len(tmp), len(_ACW_SEED)), 2):
        try:
            p1 = int(tmp[i : i + 2], 16)
            p2 = int(_ACW_SEED[i : i + 2], 16)
        except ValueError:
            break
        h = hex(p1 ^ p2)[2:]
        if len(h) == 1:
            h = "0" + h
        out.append(h)
    return "".join(out)


def matches(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not _DOMAIN_RE.search(host):
        return False
    # 需要路径携带分享码，避免把官网首页误判为分享链接。
    path = (parsed.path or "").strip("/")
    return bool(path) and not path.startswith(("home", "login", "register"))


def _origin(share: str) -> str:
    parsed = urlparse(share)
    return f"{parsed.scheme}://{parsed.netloc}"


def _code(share: str) -> str:
    parsed = urlparse(share)
    return (parsed.path or "").rstrip("/").split("/")[-1]


def _headers(referer: str = "") -> dict[str, str]:
    headers = {
        "User-Agent": MOBILE_UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    return headers


async def _fetch_share_page(http: Any, share: str) -> str:
    """获取分享页 HTML，自动处理 acw_sc__v2 反爬。"""
    host = urlparse(share).netloc
    html, _ = await http.get_text(share, headers=_headers())
    arg = re.search(r"arg1='([0-9A-Fa-f]+)'", html)
    if arg:
        value = _acw_sc_v2(arg.group(1))
        if value:
            try:
                http.client.cookies.set("acw_sc__v2", value, domain=host)
            except Exception as exc:  # pragma: no cover - cookie 设置失败不影响流程
                logger.debug("蓝奏云设置 acw_sc__v2 Cookie 失败：%s", exc)
            html, _ = await http.get_text(share, headers=_headers())
    return html


def _extract_name(html: str, code: str) -> str:
    # 优先从 <title> 提取（形如 "0362.zip - 蓝奏云网盘"）。
    m = re.search(r"<title>(.*?)</title>", html, re.S)
    if m:
        name = re.sub(r"\s*-\s*蓝奏云.*$", "", m.group(1)).strip()
        if name:
            return name
    # 其次从文件信息区块提取。
    for pat in (r'class="md">(.*?)</div>', r'class="mh"[^>]*>.*?([^<>]{2,80})</a>'):
        m = re.search(pat, html, re.S)
        if m:
            name = " ".join(m.group(1).split())
            if name:
                return name
    return code or ""


def _extract_size(html: str) -> str:
    # meta 描述：文件大小：10.3 M
    m = re.search(r'name="description"\s+content="[^"]*?([0-9.]+\s*[KMGTP]?B?)\s*"', html, re.I)
    if m:
        return m.group(1).strip()
    # 页面内：( 10.3 M ) 或 下载( 10.3 M )
    m = re.search(r"\(\s*([0-9.]+\s*[KMGTP]?B?)\s*\)", html, re.I)
    if m:
        return m.group(1).strip()
    return ""


def _extract_password(text: str) -> str:
    m = _PWD_RE.search(text or "")
    return m.group(1) if m else ""


def _extract_vars(html: str) -> dict[str, str]:
    return {m.group(1).lower(): m.group(2) for m in _RE_VAR.finditer(html)}


def _folder_params(html: str) -> dict[str, str] | None:
    """判断并提取文件夹分享的 filemoreajax.php 参数。"""
    if "filemoreajax" not in html:
        return None
    vars_map = _extract_vars(html)
    params: dict[str, str] = {}
    for key in ("lx", "fid", "uid", "t", "k", "pg"):
        value = vars_map.get(key, "")
        if value:
            params[key] = value
    # 参数也可能直接写在 JS 对象里，如 'fid': 123
    for key in ("fid", "uid", "t", "k"):
        if key not in params:
            m = re.search(rf"['\"]?{key}['\"]?\s*[:=]\s*['\"]?([^'\",;}}]+)", html)
            if m:
                params[key] = m.group(1).strip()
    return params if params.get("fid") and params.get("uid") else None


async def _post_download(http: Any, ajax_url: str, sign: str, password: str, referer: str) -> dict[str, Any]:
    """POST 下载接口，兼容新版 ajaxfile.php 与旧版 ajaxm.php。"""
    data: dict[str, str] = {
        "action": "downprocess",
        "sign": sign,
        "kd": "1",
        "ves": "1",
    }
    if password:
        data["p"] = password
    response = await http.client.post(
        ajax_url,
        data=data,
        headers=_headers(referer),
    )
    response.raise_for_status()
    try:
        return response.json()
    except Exception:
        return {}


async def _resolve_file(http: Any, html: str, origin: str, code: str, password: str, name: str, size: str) -> Any:
    """新版 /tp/ 单文件直链流程（亦兼容旧版 ajaxm.php）。"""
    tp_href = ""
    m = _RE_TP_HREF.search(html) or _RE_TP_HREF_ALT.search(html)
    if m:
        tp_href = urljoin(origin, m.group(1))
    else:
        # 旧版：页面直接内嵌 ajaxm.php 接口与 sign。
        ajax = _RE_AJAX_URL.search(html)
        vars_map = _extract_vars(html)
        sign = next(
            (vars_map.get(k, "") for k in ("skdklds", "sign", "signs", "vidksek") if vars_map.get(k)),
            "",
        )
        if ajax and sign:
            ajax_url = urljoin(origin, ajax.group(1))
            result = await _post_download(http, ajax_url, sign, password, origin)
            return _build_file_result(result, origin, name, size)

    # 新版：先访问 /tp/ 页拿签名与接口。
    if tp_href:
        tp_html, tp_final = await http.get_text(tp_href, headers=_headers(origin))
        ajax = _RE_AJAX_URL.search(tp_html)
        vars_map = _extract_vars(tp_html)
        sign = next(
            (vars_map.get(k, "") for k in ("vidksek", "skdklds", "sign", "signs") if vars_map.get(k)),
            "",
        )
        # 名称/大小可能只在 /tp/ 页更完整。
        if not name:
            name = _extract_name(tp_html, code)
        if not size:
            size = _extract_size(tp_html)
        if ajax and sign:
            ajax_url = urljoin(tp_final, ajax.group(1))
            result = await _post_download(http, ajax_url, sign, password, tp_final)
            return _build_file_result(result, origin, name, size)

    raise NativeParseError(
        "蓝奏云页面结构已变化，未能提取下载接口，请稍后重试或反馈",
        code="NO_MEDIA_IN_CONTENT",
    )


def _build_file_result(result: dict[str, Any], origin: str, name: str, size: str) -> Any:
    """将 ajaxfile/ajaxm 接口返回结果转换为 ParsedMedia。"""
    zt = str(result.get("zt", "") or "")
    if zt != "1":
        info = str(result.get("inf") or "解析失败")
        if "密码" in info:
            raise NativeParseError("该蓝奏云分享需要提取密码，请在分享文案中包含「密码:xxxx」")
        raise NativeParseError(f"蓝奏云直链获取失败：{info}", code="NO_MEDIA_IN_CONTENT")
    dom = str(result.get("dom") or origin)
    rel = str(result.get("url") or "").lstrip("/")
    direct = f"{dom.rstrip('/')}/file/{rel}"
    file_name = str(result.get("inf") or name or "")
    file_size = str(result.get("size") or size or "")
    desc = f"文件大小：{file_size}" if file_size else ""
    desc += "\n直链已生成（限时有效，请尽快下载）：\n" + direct
    return make_media(
        platform=PLATFORM,
        title=file_name or "蓝奏云文件",
        desc=desc,
        raw={
            "kind": "file",
            "direct_url": direct,
            "file_name": file_name,
            "file_size": file_size,
        },
    )


async def _resolve_folder(http: Any, html: str, origin: str, password: str, name: str) -> Any:
    """文件夹分享：列出文件清单（不逐个取直链，避免触发风控）。"""
    params = _folder_params(html) or {}
    endpoint = urljoin(origin, "/filemoreajax.php")
    data = {
        "lx": params.get("lx", "2"),
        "fid": params.get("fid", ""),
        "uid": params.get("uid", ""),
        "pg": params.get("pg", "1"),
        "t": params.get("t", ""),
        "k": params.get("k", ""),
        "p": password,
    }
    try:
        response = await http.client.post(endpoint, data=data, headers=_headers(origin))
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        logger.debug("蓝奏云文件夹列表获取失败：%s", exc)
        raise NativeParseError("蓝奏云文件夹列表获取失败", code="NO_MEDIA_IN_CONTENT") from exc
    files = payload.get("text") or []
    if not files:
        info = str(payload.get("info") or payload.get("inf") or "")
        if "密码" in info:
            raise NativeParseError("该蓝奏云文件夹需要提取密码，请在分享文案中包含「密码:xxxx」")
        raise NativeParseError("蓝奏云文件夹为空或解析失败", code="NO_MEDIA_IN_CONTENT")
    lines: list[str] = []
    for item in files[:50]:
        if not isinstance(item, dict):
            continue
        fname = str(item.get("name_all") or item.get("name") or "").strip()
        fsize = str(item.get("size") or "").strip()
        if fname:
            lines.append(f"{fname}" + (f"（{fsize}）" if fsize else ""))
    desc = f"共 {len(files)} 个文件：\n" + "\n".join(lines)
    if len(files) > 50:
        desc += f"\n…（仅展示前 50 个，共 {len(files)} 个）"
    return make_media(
        platform=PLATFORM,
        title=name or "蓝奏云文件夹",
        desc=desc,
        raw={"kind": "folder", "files": files[:50], "total": len(files)},
    )


async def parse(http: Any, url: str, text: str = "") -> Any:
    share = str(url or "").strip()
    if not matches(share):
        raise NativeUnsupportedError()
    origin = _origin(share)
    code = _code(share)
    password = _extract_password(text or "")

    html = await _fetch_share_page(http, share)

    for marker in _DEAD_MARKERS:
        if marker in html:
            raise NativeParseError(
                "蓝奏云分享已取消或链接已失效",
                code="URL_NOT_FOUND",
            )

    name = _extract_name(html, code)
    size = _extract_size(html)

    if _folder_params(html):
        return await _resolve_folder(http, html, origin, password, name)

    return await _resolve_file(http, html, origin, code, password, name, size)
