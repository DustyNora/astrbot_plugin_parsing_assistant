"""酷安匿名接口的 Token V3 离线签名器（免登录调用）。

酷安服务端只接受 v3 签名，早期常见的 ``md5(hex)`` / ``md5(str)`` 旧签名一律返回 403 或风控验证码。

依赖：仅标准库 + 可选 ``bcrypt``（cost=4）。缺少 bcrypt 时抛 :class:`TokenError`，
调用方应降级到旧请求头并给出安装提示，而不是让整个解析崩溃。
"""

from __future__ import annotations

import base64
import hashlib
import os
import threading
import time
import uuid
from pathlib import Path

PLUGIN_NAME = "astrbot_plugin_parsing_assistant"
APP_ID = "com.coolapk.market"
APP_CODE = 2604201

# 标准 base64 字母表：盐末位位移时使用
_STD_B64 = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
# bcrypt 字母表（./ 在前）：用于判断生成的盐是否可用
_BCRYPT_B64 = b"./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"

USER_AGENT = (
    "Dalvik/2.1.0 (Linux; U; Android 16; 23113RKC6C Build/AQ3A.250226.002) "
    "(#Build; Redmi; 23113RKC6C; AQ3A.250226.002; 16) "
    "+CoolMarket/16.2.0-2604201-universal"
)

# 酷安 Token V3 密码表（base64，原文 1242 字符，来自上游开源项目的 auth_blob.b64）
AUTH_BLOB_B64 = (
    "VFRCVU9GUXNRMEVsTFVNa1dERWpRU0VzVXlFbUxETkFVeTFEUEZZdUl5MGlNVU01SXpCVUpGY3RN"
    "eWtoTVVRMUpTMURPU1V4TXpoUUxWTXdWMDBzSXloU01UUXNXVEZEUkZFd1EwUlZNU1FrVVMwaktT"
    "TXRKRGhZTFZRa1VqRXpLU1FzTTBCVkxUUXdVaTAwTlNNc00yQlhMVk1sSkMxRE5GbE5MQ1EwV1RF"
    "ekxTUXhRMEVoTEVNbElqRXpLRmN3TXowbExpTkVWekVqUFNZdU5Ea2tMRk13Vml4VEtGa3RRemhY"
    "TEZNc1dDNGpMU1l0VTJCVFRUQTBMRkV1TXpoVExqTWhJakZETUZNc0kwQlZMQ1FrVUN3ekpTSXNJ"
    "ekJTTUVNOFVDeEVMU0l0STJCUUxVUW9VeTBqTEZNc0l5VWtNRlF3VmswdFJDeFlNVE1sSkM0ME5T"
    "RXdVMFJRTEZNaElpMGtOU013VTJCUUxqTmdVeXdqT0ZFc05DeFRMRU13V0N4VUxTRXRJeVJUTERO"
    "Qkl5MDBKRlpOTVVNc1VEQkVKRmd0TkMwa0xEUWtXQzFETUZNeFJDa2pMVk0wVml4VE1GZ3hJeTBt"
    "TFZNeEpTMHpKRlF4TTJCUUxTUTRXVEJETUZNdUkwVWhUU3d6UEZndFJEQlJNRE5FVVMwak9GWXVK"
    "RGtsTVNRMFV6QXpOU013UkRra01UTWtWU3hVTUZRdFJDeFlNVE5GSXl4RUxGWXNJelVoTGlRMFYw"
    "MHhOQ3hWTENNMFZ5NHpKRlV4TkN4VExGUTRWeTRqWUZZeEpEVWpMVU13VXpGRFBGSXNNMEVsTERN"
    "c1ZEQTBPU011TkNrbUxFUWtWaXhFTVNKTkxUTW9VaXd6TEZjdFUwUlFMaVF3VlRGREpTVXdVeWtq"
    "TVVNaEl5MHpJU1VzSTBFak1UTXdVUzFVTkZjeFJERWxMVVF0SlM0a05GSXNJemhaVFRCVFlGRXdR"
    "eVJZTFNNbElTNDBMRmdzVkRSWkxVUW9XVEJEUUZZdFJDeFdMak5FVkRCRE1Ga3RORFVsTEZRNFZT"
    "MVVKRmd3TXpSV0xEUTRVVTB3UXkwbUxVUTRXUzFUTVNNc1V5VWlNVU5BVVN4VUxGWXVJMFJVTGlN"
    "c1dERkVMRk14STJCUUxWTTBXUzRrT0Zjd00wUlhMVk1vV0MwaktGRXhMQ00wVml4VE5GQXRSRFJX"
    "TFVRbEpDMVRKRkF3TkN4Z1lB"
)

_BLOB = base64.b64decode(AUTH_BLOB_B64)
# 探测窗口：某些时间戳生成的盐不被 bcrypt 接受，按上游实现向后最多找 15 秒
_MAX_OFFSET = 16
_DEVICE_LOCK = threading.Lock()


class TokenError(RuntimeError):
    """签名不可用（通常缺 bcrypt）。"""


def md5_hex(raw: bytes) -> str:
    return hashlib.md5(raw).hexdigest()


def signing_available() -> bool:
    """True when ``bcrypt`` is importable and v3 tokens can be generated."""
    try:
        import bcrypt  # noqa: F401, PLC0415
    except Exception:
        return False
    return True


def _bcrypt_hash(password: bytes, salt22: str) -> bytes:
    """cost=4 的 bcrypt，输出 ``$2y$04$...`` 形式的 60 字节字符串。"""
    try:
        import bcrypt  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise TokenError("缺少 bcrypt 依赖，无法生成酷安签名（pip install bcrypt）") from exc
    return bcrypt.hashpw(password, f"$2y$04${salt22}".encode())


def _shift_last(value: bytes, shift: int = -5) -> bytes:
    """把盐的最后一位在标准 base64 字母表上位移（上游算法要求）。"""
    prefix, last = value[:-1], value[-1:]
    index = _STD_B64.index(last)
    return prefix + bytes([_STD_B64[(index + shift) % 64]])


def _salt_is_usable(salt22: bytes) -> bool:
    """bcrypt 只接受末位落在特定子集的 22 字符盐，提前过滤省一次 hash。"""
    if any(byte not in _BCRYPT_B64 for byte in salt22):
        return False
    index = _BCRYPT_B64.index(salt22[-1:])
    return index % 4 == 0


def generate_token_at(device_code: str, timestamp: int) -> str:
    """按给定时间戳生成 v3 token；盐不可用时抛 ``ValueError`` 由调用方换时间戳重试。"""
    index = ((timestamp + APP_CODE) % 100) * 4 + 0x80
    chunk = _BLOB[index:index + 0x80]
    segment = base64.b64decode(chunk)

    device_md5 = md5_hex(device_code.encode())
    plain = f"{APP_ID}&{segment.decode('utf-8', 'replace')}&{device_md5}&{timestamp}&{APP_CODE}"

    password = md5_hex(base64.b64encode(plain.encode())).encode()
    salt_source = base64.b64encode(
        f"{timestamp:x}/{md5_hex(plain.encode())}".encode()
    ).rstrip(b"=")
    salt22 = _shift_last(salt_source[:22])

    if not _salt_is_usable(salt22):
        raise ValueError("salt rejected by bcrypt alphabet")

    hashed = _bcrypt_hash(password, salt22.decode())
    return "v3" + base64.b64encode(hashed).decode().rstrip("=")


def get_app_token(device_code: str) -> str:
    """生成当前可用的 ``X-App-Token``。"""
    now = int(time.time())
    last_error: Exception | None = None
    for offset in range(_MAX_OFFSET):
        try:
            return generate_token_at(device_code, now + offset)
        except ValueError as exc:
            last_error = exc
    raise TokenError(f"连续 {_MAX_OFFSET} 个时间戳都生成不出可用签名: {last_error}")


def build_headers(device_code: str, cookie: str = "") -> dict[str, str]:
    """酷安 API 的固定请求头（与官方 16.2.0 客户端保持一致）。"""
    headers = {
        "User-Agent": USER_AGENT,
        "X-App-Token": get_app_token(device_code),
        "X-Requested-With": "XMLHttpRequest",
        "X-Sdk-Int": "36",
        "X-Sdk-Locale": "zh-CN",
        "X-App-Mode": "universal",
        "X-App-Channel": "coolapk",
        "X-App-Id": APP_ID,
        "X-App-Version": "16.2.0",
        "X-App-Code": str(APP_CODE),
        "X-Api-Version": "16",
        "X-App-Supported": str(APP_CODE),
        "X-Dark-Mode": "0",
        "X-App-Device": device_code,
    }
    if cookie:
        headers["Cookie"] = cookie
    return headers


def device_store_path() -> Path:
    """游客设备码文件路径（``PA_COOLAPK_DEVICE_FILE`` 可覆盖）。"""
    override = (os.environ.get("PA_COOLAPK_DEVICE_FILE") or "").strip()
    if override:
        path = Path(override)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return path
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        base = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
    except Exception:
        base = Path(__file__).resolve().parent.parent.parent / "data" / PLUGIN_NAME
    return base / "coolapk_device.txt"


def load_or_create_device(path: str | Path | None = None) -> str:
    """游客设备码：首次随机生成后持久化，避免每次换指纹触发风控。"""
    marker = Path(path) if path is not None else device_store_path()
    with _DEVICE_LOCK:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            if marker.exists():
                saved = marker.read_text(encoding="utf-8").strip()
                if saved:
                    return saved
            code = str(uuid.uuid4())
            marker.write_text(code, encoding="utf-8")
            return code
        except OSError:
            # 落盘失败不阻断：退化成一次性设备码
            return str(uuid.uuid4())


__all__ = [
    "APP_CODE",
    "APP_ID",
    "TokenError",
    "USER_AGENT",
    "build_headers",
    "device_store_path",
    "generate_token_at",
    "get_app_token",
    "load_or_create_device",
    "md5_hex",
    "signing_available",
]