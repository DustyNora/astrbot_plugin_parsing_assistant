"""Public programmatic API for other plugins (also used by the Web console)."""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from astrbot.api import logger

from .links import guess_suffix, resolve_input_url
from .models import ParsedMedia, media_to_dict
from .sender import MB, PLUGIN_NAME, DOWNLOAD_UA, MessageSender

MAX_PUBLIC_VIDEOS = 8
MAX_PUBLIC_IMAGES = 20


def _download_root() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        root = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME / "downloads"
    except Exception:
        import tempfile

        root = Path(tempfile.gettempdir()) / PLUGIN_NAME / "downloads"
    root.mkdir(parents=True, exist_ok=True)
    return root


class ParsingAssistantPublicAPI:
    """Implementation of the ``parsing-assistant`` service contract."""

    def __init__(self, settings: Any, backend: Any) -> None:
        self.settings = settings
        self.backend = backend

    async def health(self) -> dict[str, Any]:
        ok, detail = await self.backend.health()
        try:
            api_ok, api_detail = await self.backend.api_health()
        except Exception as exc:
            api_ok, api_detail = False, f"{type(exc).__name__}: {exc}"
        return {
            "ok": bool(ok),
            "detail": detail,
            "parser_engine": getattr(self.backend, "mode", ""),
            "native_platforms": list(
                getattr(getattr(self.backend, "native", None), "platform_names", [])
            ),
            "api_service": {"ok": bool(api_ok), "detail": api_detail},
            "base_url": self.settings.base_url,
        }

    async def parse(self, url: str, download_media: bool = False) -> dict[str, Any]:
        text = str(url or "").strip()
        if not text:
            raise ValueError("url 不能为空")
        link = resolve_input_url(text)
        if not link:
            raise ValueError("未在输入内容中找到有效链接，请粘贴分享链接或完整分享文案")
        media: ParsedMedia = await self.backend.parse(link, manual=True)
        result = media_to_dict(media)
        result["ok"] = True
        if download_media:
            result["downloaded"] = await self._download_all(media)
        return result

    # region optional download ------------------------------------------
    async def _download_one(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        folder: Path,
        kind: str,
        url: str,
        max_bytes: int,
        default_suffix: str,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {"kind": kind, "url": url, "path": None, "size": 0}
        async with semaphore:
            target = folder / f"{kind}_{uuid.uuid4().hex[:10]}{guess_suffix(url, default_suffix)}"
            try:
                headers = {"User-Agent": DOWNLOAD_UA, "Accept": "*/*"}
                written = 0
                async with client.stream("GET", url, headers=headers) as response:
                    response.raise_for_status()
                    content_length = response.headers.get("Content-Length")
                    if content_length and int(content_length) > max_bytes:
                        record["error"] = "exceeds_size_limit"
                        return record
                    with open(target, "wb") as file:
                        async for chunk in response.aiter_bytes(256 * 1024):
                            if not chunk:
                                continue
                            written += len(chunk)
                            if written > max_bytes:
                                record["error"] = "exceeds_size_limit"
                                break
                            file.write(chunk)
                if record.get("error"):
                    target.unlink(missing_ok=True)
                    return record
                if written == 0:
                    target.unlink(missing_ok=True)
                    record["error"] = "empty"
                    return record
                record["path"] = str(target)
                record["size"] = written
                return record
            except asyncio.CancelledError:
                target.unlink(missing_ok=True)
                raise
            except Exception as exc:
                target.unlink(missing_ok=True)
                record["error"] = f"{type(exc).__name__}: {exc}"
                return record

    async def _download_all(self, media: ParsedMedia) -> list[dict[str, Any]]:
        s = self.settings
        folder = _download_root() / time.strftime("%Y%m%d_%H%M%S")
        folder.mkdir(parents=True, exist_ok=True)
        tasks: list[tuple[str, str, int, str]] = []
        for url in media.videos[:MAX_PUBLIC_VIDEOS]:
            tasks.append(("video", url, s.video_max_size_mb * MB, ".mp4"))
        for item in media.images[:MAX_PUBLIC_IMAGES]:
            if item.url:
                tasks.append(("image", item.url, s.image_max_size_mb * MB, ".jpg"))
        if media.audio_url:
            tasks.append(("audio", media.audio_url, s.audio_max_size_mb * MB, ".mp3"))
        if not tasks:
            return []
        try:
            async with MessageSender(s)._new_download_client() as client:
                semaphore = asyncio.Semaphore(max(1, s.download_concurrency))
                return await asyncio.gather(
                    *(
                        self._download_one(
                            client, semaphore, folder, kind, url, max_bytes, suffix
                        )
                        for kind, url, max_bytes, suffix in tasks
                    )
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("公共 API 下载媒体失败：%s", exc)
            return [{"error": str(exc)}]