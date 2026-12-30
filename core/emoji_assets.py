"""Inline emoji artwork used when drawing info cards.

Two kinds of emoji become bitmaps inside cards:

* **Platform emoji** — Xiaohongshu stores inline emoji as proprietary
  shortcodes (``[笑哭R]`` …) that map to the platform's own CDN bitmaps
  (:data:`core.emoji_compat.XHS_EMOJI_IMAGES`).  Drawing the official artwork
  keeps the card faithful to the original post.
* **Apple-style Unicode emoji** — plain Unicode emoji (😂 ❤️ 👍 …) are drawn
  with Apple-style PNGs instead of the operating system emoji font, so cards
  look the same on every OS and match what phone users see
  (:func:`core.emoji_compat.apple_emoji_url`).

The module keeps two caches:

* an on-disk cache (``emoji_cache/`` under the plugin data dir) so repeated
  cards do not re-download the same small PNGs;
* a decoded RGBA copy in memory (plus scaled variants) for Pillow pasting.

Everything degrades gracefully: when Pillow is missing or a download fails the
caller falls back to the Unicode / text mapping in :mod:`core.emoji_compat`.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from astrbot.api import logger

from .emoji_compat import (
    APPLE_EMOJI_TOKEN_PREFIX,
    XHS_EMOJI_IMAGES,
    apple_emoji_index,
    apple_emoji_url,
    bilibili_bundled_file,
    collect_apple_emoji_tokens,
    collect_official_emoji_tokens,
    is_apple_emoji_token,
    official_emoji_url,
    tieba_bundled_file,
    xhs_bundled_file,
)

try:  # Pillow is optional at import time (same policy as card_renderer)
    from PIL import Image as _PILImage
except Exception:  # pragma: no cover - exercised only without Pillow
    _PILImage = None

_LOCK = threading.Lock()
_IMAGES: dict[str, Any] = {}
_SCALED: dict[tuple[str, int], Any] = {}
_MISSING: set[str] = set()
_DOWNLOAD_FAILED: set[str] = set()
_GENERATION = 0
_MAX_TOKENS = 40
_BUNDLED_COOLAPK_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "coolapk_emoji"
)
_BUNDLED_BILIBILI_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "bilibili_emoji"
)
_BUNDLED_XHS_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "xhs_emoji"
)
_BUNDLED_TIEBA_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "tieba_emoji"
)
_BUNDLED_APPLE_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "apple_emoji"
)


def bundled_emoji_path(token: str) -> Path | None:
    """Local PNG/WebP shipped with the plugin for an emoji token.

    ``[cool:流汗滑稽]`` resolves to ``assets/coolapk_emoji/流汗滑稽.png``,
    ``[bili:笑哭]`` to ``assets/bilibili_emoji/bl_01.png`` and bundled
    ``apple:`` tokens to ``assets/apple_emoji/<stem>.png`` so cards draw
    emoji offline without depending on an external image CDN.
    """
    value = str(token or "")
    if value.startswith(APPLE_EMOJI_TOKEN_PREFIX):
        key = value[len(APPLE_EMOJI_TOKEN_PREFIX):]
        stem = apple_emoji_index().get(key)
        if stem and "/" not in stem and "\\" not in stem and ".." not in stem:
            path = _BUNDLED_APPLE_DIR / f"{stem}.png"
            return path if path.is_file() else None
        return None
    if value.startswith("[cool:") and value.endswith("]"):
        name = value[len("[cool:"):-1]
        if not name or any(ch in name for ch in "/\\") or ".." in name:
            return None
        path = _BUNDLED_COOLAPK_DIR / f"{name}.png"
        return path if path.is_file() else None
    if value.startswith("[bili:") and value.endswith("]"):
        name = value[len("[bili:"):-1]
        if not name or any(ch in name for ch in "/\\") or ".." in name:
            return None
        filename = bilibili_bundled_file(name)
        if not filename:
            return None
        path = _BUNDLED_BILIBILI_DIR / filename
        return path if path.is_file() else None
    if value.startswith("[tieba:") and value.endswith("]"):
        name = value[len("[tieba:"):-1]
        if not name or any(ch in name for ch in "/\\") or ".." in name:
            return None
        filename = tieba_bundled_file(name)
        if not filename:
            return None
        path = _BUNDLED_TIEBA_DIR / filename
        return path if path.is_file() else None
    if value.startswith("[") and value.endswith("]"):
        filename = xhs_bundled_file(value)
        if not filename:
            return None
        path = _BUNDLED_XHS_DIR / filename
        return path if path.is_file() else None
    return None


def generation() -> int:
    """Monotonic counter bumped whenever a new emoji image becomes available.

    ``TextFont`` includes it in its measure cache key so widths already cached
    before a prefetch are recomputed afterwards.
    """
    return _GENERATION


def _cache_dir() -> Path:
    override = str(os.environ.get("PA_EMOJI_CACHE_DIR") or "").strip()
    base: Path | None = Path(override) if override else None
    if base is None:
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

            base = (
                Path(get_astrbot_plugin_data_path())
                / "astrbot_plugin_parsing_assistant"
                / "emoji_cache"
            )
        except Exception:
            base = Path(tempfile.gettempdir()) / "pa_emoji_cache"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return base


def _cache_file(token: str) -> Path:
    bundled = bundled_emoji_path(token)
    if bundled is not None:
        return bundled
    if token.startswith(APPLE_EMOJI_TOKEN_PREFIX):
        safe = token[len(APPLE_EMOJI_TOKEN_PREFIX):].replace("-", "_")
        return _cache_dir() / f"apple_{safe}.png"
    key = hashlib.sha1(token.encode("utf-8")).hexdigest()[:16]
    return _cache_dir() / f"xhs_{key}.png"


def _decode(data: bytes) -> Any:
    if _PILImage is None or not data:
        return None
    try:
        image = _PILImage.open(io.BytesIO(data))
        image.load()
        return image.convert("RGBA")
    except Exception:
        return None


def _store(token: str, data: bytes) -> bool:
    global _GENERATION
    image = _decode(data)
    if image is None:
        return False
    with _LOCK:
        _IMAGES[token] = image
        _SCALED.clear()
        _MISSING.discard(token)
        _DOWNLOAD_FAILED.discard(token)
        _GENERATION += 1
    return True


def register_emoji_bytes(token: str, data: bytes) -> bool:
    """Register emoji image bytes directly (used by prefetch and tests)."""
    return _store(token, data)


def get_emoji_image(token: str, size: int | None = None) -> Any:
    """Return an RGBA emoji image for ``token``, optionally scaled to ``size``."""
    if _PILImage is None or not token:
        return None
    if size:
        with _LOCK:
            scaled = _SCALED.get((token, size))
        if scaled is not None:
            return scaled
    with _LOCK:
        image = _IMAGES.get(token)
        missing = token in _MISSING
    if image is None:
        if missing:
            return None
        try:
            path = _cache_file(token)
            if path.is_file():
                image = _decode(path.read_bytes())
        except Exception:
            image = None
        if image is None:
            with _LOCK:
                _MISSING.add(token)
            return None
        with _LOCK:
            _IMAGES[token] = image
    if not size:
        return image
    try:
        resampling = getattr(_PILImage, "Resampling", _PILImage).LANCZOS
        scaled = image.resize((int(size), int(size)), resampling)
    except Exception:
        scaled = image.resize((int(size), int(size)))
    with _LOCK:
        if len(_SCALED) > 512:
            _SCALED.clear()
        _SCALED[(token, size)] = scaled
    return scaled


def collect_emoji_image_tokens(texts: Iterable[str], platform: str) -> list[str]:
    """All inline emoji bitmap tokens worth prefetching for ``texts``."""
    official = collect_official_emoji_tokens(texts, platform)
    apple = collect_apple_emoji_tokens(texts)
    tokens: list[str] = []
    seen: set[str] = set()
    for token in [*official, *apple]:
        if token and token not in seen:
            seen.add(token)
            tokens.append(token)
    return tokens


def _emoji_url(platform: str, token: str) -> str | None:
    if is_apple_emoji_token(token):
        return apple_emoji_url(token)
    return official_emoji_url(platform, token)


def _prepare_pending(
    tokens: list[str], platform: str
) -> tuple[int, list[tuple[str, str]]]:
    """Load disk-cached tokens into memory and list the ones to download."""
    loaded = 0
    pending: list[tuple[str, str]] = []
    for token in tokens[:_MAX_TOKENS]:
        with _LOCK:
            if token in _IMAGES or token in _DOWNLOAD_FAILED:
                continue
        path = _cache_file(token)
        try:
            if path.is_file():
                data = path.read_bytes()
                if data and _store(token, data):
                    loaded += 1
                    continue
        except Exception:
            pass
        if bundled_emoji_path(token) is not None or token.startswith("[cool:"):
            # Bundled artwork (or missing Coolapk bundled file): the local
            # loader above handles it and there is no remote fallback.
            continue
        url = _emoji_url(platform, token)
        if url and not url.startswith("asset://"):
            pending.append((token, url))
    return loaded, pending


def _finish_download(token: str, data: Any) -> bool:
    if isinstance(data, BaseException) or not data:
        with _LOCK:
            _DOWNLOAD_FAILED.add(token)
        return False
    payload = bytes(data)
    if not _store(token, payload):
        logger.debug("无法解码平台表情图：%s", token)
        return False
    if bundled_emoji_path(token) is None:
        try:
            _cache_file(token).write_bytes(payload)
        except Exception:
            pass
    return True


async def prefetch_emoji_images(
    fetch_bytes: Callable[[str], Awaitable[bytes | None]],
    platform: str,
    texts: Iterable[str],
) -> int:
    """Download missing inline emoji images for ``texts`` (bounded, best-effort).

    Covers both platform shortcodes and Apple-style Unicode emoji.
    ``fetch_bytes`` downloads one URL and returns bytes (or ``None``).  Returns
    how many images became available.
    """
    tokens = collect_emoji_image_tokens(texts, platform)
    if not tokens:
        return 0
    loaded, pending = _prepare_pending(tokens, platform)
    if not pending:
        return loaded
    results = await asyncio.gather(
        *(fetch_bytes(url) for _, url in pending), return_exceptions=True
    )
    for (token, _url), data in zip(pending, results):
        if _finish_download(token, data):
            loaded += 1
    return loaded


def prefetch_emoji_images_sync(
    fetch_bytes: Callable[[str], bytes | None],
    platform: str,
    texts: Iterable[str],
    max_workers: int = 8,
) -> int:
    """Blocking counterpart of :func:`prefetch_emoji_images` for sync callers."""
    tokens = collect_emoji_image_tokens(texts, platform)
    if not tokens:
        return 0
    loaded, pending = _prepare_pending(tokens, platform)
    if not pending:
        return loaded
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(pending)))) as pool:
        results = list(pool.map(lambda item: _safe_fetch(fetch_bytes, item[1]), pending))
    for (token, _url), data in zip(pending, results):
        if _finish_download(token, data):
            loaded += 1
    return loaded


def _safe_fetch(fetch_bytes: Callable[[str], bytes | None], url: str) -> Any:
    try:
        return fetch_bytes(url)
    except Exception as exc:  # pragma: no cover - network dependent
        return exc


def reset_cache(clear_disk: bool = False) -> None:
    """Clear in-memory caches (tests); optionally remove cached files."""
    global _GENERATION
    with _LOCK:
        tokens = set(_IMAGES)
        _IMAGES.clear()
        _SCALED.clear()
        _MISSING.clear()
        _DOWNLOAD_FAILED.clear()
        _GENERATION += 1
    if clear_disk:
        for token in tokens:
            try:
                # Never delete bundled artwork shipped with the plugin; only
                # hashed cache files under the writable cache directory.
                if bundled_emoji_path(token) is not None:
                    continue
                path = _cache_file(token)
                if _cache_dir() in path.resolve().parents:
                    path.unlink(missing_ok=True)
            except Exception:
                pass


__all__ = [
    "XHS_EMOJI_IMAGES",
    "bundled_emoji_path",
    "collect_emoji_image_tokens",
    "generation",
    "get_emoji_image",
    "prefetch_emoji_images",
    "prefetch_emoji_images_sync",
    "register_emoji_bytes",
    "reset_cache",
]