"""Turn parsed media into chat messages, with download, card and forward support."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from astrbot.api import logger
from astrbot.api.message_components import (
    File,
    Image,
    Node,
    Nodes,
    Plain,
    Record,
    Video,
)

try:  # pragma: no cover - older AstrBot builds may lack Reply
    from astrbot.api.message_components import Reply
except Exception:  # pragma: no cover
    Reply = None  # type: ignore[assignment,misc]

from .config import PluginSettings
from .emoji_compat import collect_official_emoji_tokens, is_xhs_platform, plain_emoji_text
from .emoji_compat import collect_apple_emoji_tokens
from .image_stitch import stitch_images
from .links import guess_suffix
from .models import ParsedMedia, describe_media_badges
from .text_layout import truncate_clusters

PLUGIN_NAME = "astrbot_plugin_parsing_assistant"
DOWNLOAD_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
COOLAPK_DOWNLOAD_UA = "Dalvik/2.1.0 (Linux; U; Android 16) +CoolMarket/16.2.0-2604201-universal"
MB = 1024 * 1024

try:  # pragma: no cover - depends on the AstrBot runtime
    from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
        AiocqhttpMessageEvent,
    )
except Exception:  # pragma: no cover
    AiocqhttpMessageEvent = None  # type: ignore[assignment]


class _SizeLimitExceeded(Exception):
    pass


class _EmptyFile(Exception):
    pass


@dataclass
class MediaJob:
    """One media item that should be delivered to the chat."""

    kind: str  # video | image | record | file
    url: str
    max_bytes: int
    default_suffix: str
    cover: str | None = None
    name: str = ""  # readable filename stem shown in chat (no UUID/hash)


def _comment_picture_urls(comment: Any) -> list[str]:
    """Normalize a comment's ``images`` field into a list of URL strings.

    Native parsers normally provide a list, but service payloads may carry a
    single URL string or a non-list value; iterating a raw string would turn
    every character into a separate image job.
    """
    if not isinstance(comment, dict):
        return []
    raw = comment.get("images")
    if isinstance(raw, str):
        items: list[Any] = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    urls: list[str] = []
    for value in items:
        if isinstance(value, str) and value.strip():
            urls.append(value.strip())
    return urls


def _truncate(text: str, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    if limit <= 0 or len(flat) <= limit:
        return flat
    return truncate_clusters(flat, limit)


def _plugin_cache_dir() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        base = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME / "cache"
    except Exception:
        base = Path(tempfile.gettempdir()) / PLUGIN_NAME / "cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


# 发送完成后的临时文件清理放到后台执行：Windows 上删除刚下载的 .mp4 可能被
# 系统扫描阻塞 100ms 以上，不应计入用户等待的发送耗时。
_CLEANUP_TASKS: "set[asyncio.Task[Any]]" = set()


def _unlink_paths(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        # Downloads live in a per-file temp directory (so the visible filename
        # can stay readable without a UUID suffix); remove the empty dir too.
        try:
            parent = path.parent
            if parent.name != "cache":
                parent.rmdir()
        except OSError:
            pass


def _safe_file_stem(media: ParsedMedia) -> str:
    """Human-readable, filesystem-safe filename stem derived from the post."""
    platform = str(getattr(media, "platform", "") or "").strip()
    title = str(getattr(media, "title", "") or "").strip()
    if not title:
        desc = str(getattr(media, "desc", "") or "").strip()
        title = desc.splitlines()[0] if desc else ""
    if not title:
        author = getattr(media, "author", None)
        title = str(getattr(author, "nickname", "") or "").strip()
    # Convert platform shortcodes / strip XHS topic markers for clean names.
    text = plain_emoji_text(title, platform)
    text = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ._")
    if len(text) > 40:
        text = text[:40].rstrip(" ._")
    prefix = ""
    if platform:
        clean_platform = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]+", "", platform).strip()
        if clean_platform and clean_platform not in text:
            prefix = f"{clean_platform}_"
    stem = (prefix + (text or "解析媒体")).strip(" ._")
    return stem or "解析媒体"


def _schedule_cleanup(paths: list[Path]) -> None:
    if not paths:
        return
    task = asyncio.create_task(asyncio.to_thread(_unlink_paths, list(paths)))
    _CLEANUP_TASKS.add(task)
    task.add_done_callback(_CLEANUP_TASKS.discard)


async def drain_cleanup(timeout: float = 5.0) -> None:
    """Wait until background temp-file cleanup has finished (for tests/shutdown)."""
    pending = [task for task in _CLEANUP_TASKS if not task.done()]
    if pending:
        await asyncio.wait(pending, timeout=timeout)


class MessageSender:
    """Download and send parsed media using AstrBot message components."""

    def __init__(self, settings: PluginSettings, renderer: Any | None = None) -> None:
        self.settings = settings
        self.renderer = renderer
        self.last_delivery_stats: dict[str, int] = {"sent": 0, "failed": 0}
        # Small bounded LRU of cover/avatar bytes to make cached parses cheap.
        self._asset_cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._asset_cache_bytes = 0
        self._asset_cache_limit = 24 * MB
        self._asset_cache_max_items = 64
        self._asset_inflight: dict[str, asyncio.Task[bytes | None]] = {}
        # Long-lived keep-alive client: (client, loop, proxy). See _get_shared_client.
        self._shared_client: tuple[httpx.AsyncClient, asyncio.AbstractEventLoop, str] | None = None

    # region summary ----------------------------------------------------
    def _subtitle_preview(self, media: ParsedMedia) -> list[str]:
        limit = self.settings.subtitle_preview_lines
        if limit <= 0 or not media.subtitles:
            return []
        lines: list[str] = []
        for item in media.subtitles:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            lines.append(_truncate(text, 40))
            if len(lines) >= limit:
                break
        return lines

    def _comment_preview(self, media: ParsedMedia) -> list[str]:
        limit = getattr(self.settings, "comment_count", 0)
        if limit <= 0 or not media.comments:
            return []
        shared_thread = any(
            isinstance(item, dict) and item.get("is_anchor") for item in media.comments
        )
        if shared_thread:
            # Shared-comment links: always show the target comment + its replies.
            limit = max(limit, 4)
        lines: list[str] = []
        for item in media.comments:
            if not isinstance(item, dict):
                continue
            text = plain_emoji_text(str(item.get("text") or "").strip(), media.platform or "")
            comment_images = _comment_picture_urls(item)
            if comment_images:
                text = (text + " [图片]").strip() if text else "[图片]"
            if not text:
                continue
            author = str(item.get("author") or "").strip()
            try:
                likes = int(item.get("likes") or 0)
            except (TypeError, ValueError):
                likes = 0
            if item.get("is_anchor"):
                prefix = f"· 【被分享的评论】{author}：" if author else "· 【被分享的评论】"
            elif item.get("is_reply"):
                reply_to = str(item.get("reply_to") or "").strip()
                who = f"{author} 回复 @{reply_to}" if (author and reply_to) else (author or "回复")
                prefix = f"· ↳ {who}："
            else:
                prefix = f"· {author}：" if author else "· "
            suffix = f"（👍{likes}）" if likes > 0 else ""
            lines.append(f"{prefix}{_truncate(text, 90)}{suffix}")
            if len(lines) >= limit:
                break
        return lines

    def format_summary(self, media: ParsedMedia) -> str:
        s = self.settings
        platform = media.platform or "未知平台"
        title = _truncate(plain_emoji_text(media.title, platform), s.summary_max_length)
        header = f"【{platform}】{title}" if title else f"【{platform}】"
        lines = [header]

        if media.author and media.author.display:
            lines.append(f"作者：{media.author.display}")

        desc = _truncate(
            plain_emoji_text(media.desc, platform), s.summary_max_length
        )
        if desc and desc != title:
            lines.append(f"文案：{desc}")

        badges = describe_media_badges(media)
        if badges:
            lines.append("内容：" + " · ".join(badges))

        subtitles = self._subtitle_preview(media)
        if subtitles:
            lines.append("字幕：" + " / ".join(subtitles))

        comments = self._comment_preview(media)
        if comments:
            is_shared_comment = bool(media.raw.get("anchor_comment_id"))
            label = "评论" if is_shared_comment else "热评"
            lines.append(f"{label}：\n" + "\n".join(comments))
        elif media.raw.get("anchor_comment_missing"):
            hint = (
                "（可配置小红书 Cookie 后重试）"
                if is_xhs_platform(platform)
                else "（可能已被删除，或当前接口仅返回热门评论）"
            )
            lines.append(f"评论：页面未返回被分享的评论{hint}")
        source_url = str(media.raw.get("source_url") or "").strip()
        if source_url:
            lines.append(f"链接：{source_url}")
        return "\n".join(lines)

    # endregion

    # region media planning ---------------------------------------------
    def build_jobs(self, media: ParsedMedia) -> list[MediaJob]:
        s = self.settings
        jobs: list[MediaJob] = []
        seen: set[tuple[str, str]] = set()

        def add(job: MediaJob) -> None:
            key = (job.kind, job.url)
            if job.url and key not in seen:
                seen.add(key)
                jobs.append(job)

        if s.send_video:
            for url in media.videos[: s.max_videos]:
                add(MediaJob("video", url, s.video_max_size_mb * MB, ".mp4"))

        if s.send_image:
            for item in media.images[: s.max_images]:
                if item.live_photo_url:
                    if s.live_photo_mode in ("发送视频", "都发送"):
                        add(
                            MediaJob(
                                "video",
                                item.live_photo_url,
                                s.video_max_size_mb * MB,
                                ".mp4",
                                cover=item.url or media.cover_url,
                            )
                        )
                    if s.live_photo_mode in ("发送图片", "都发送") and item.url:
                        add(MediaJob("image", item.url, s.image_max_size_mb * MB, ".jpg"))
                elif item.url:
                    add(MediaJob("image", item.url, s.image_max_size_mb * MB, ".jpg"))

        if s.send_image and media.comments:
            # Comment pictures (Coolapk/Bilibili/Douyin ...) are delivered as
            # regular image messages right after the post's own media.
            comment_image_urls: list[str] = []
            for comment in media.comments[:10]:
                comment_image_urls.extend(_comment_picture_urls(comment))
            for url in comment_image_urls[: min(6, s.max_images)]:
                add(MediaJob("image", url, s.image_max_size_mb * MB, ".jpg"))

        if s.send_audio and media.audio_url:
            add(
                MediaJob(
                    "file" if s.audio_as_file else "record",
                    media.audio_url,
                    s.audio_max_size_mb * MB,
                    ".mp3",
                )
            )

        cover_wanted = s.cover_mode == "始终" or (s.cover_mode == "自动" and not jobs)
        if (
            s.send_image
            and cover_wanted
            and media.cover_url
            and ("image", media.cover_url) not in seen
        ):
            jobs.insert(
                0,
                MediaJob("image", media.cover_url, s.image_max_size_mb * MB, ".jpg"),
            )
        # Give every downloaded file a readable chat filename instead of a
        # UUID/hash; multi-media posts get a two-digit sequence suffix.
        stem = _safe_file_stem(media)
        for position, job in enumerate(jobs, 1):
            if not job.name:
                job.name = f"{stem}_{position:02d}" if len(jobs) > 1 else stem
        return jobs

    # endregion

    # region HTTP clients -----------------------------------------------
    def _make_client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        concurrency = max(1, int(getattr(self.settings, "download_concurrency", 4) or 4))
        limits = httpx.Limits(
            max_connections=max(32, concurrency * 4),
            max_keepalive_connections=max(8, concurrency * 2),
            keepalive_expiry=30.0,
        )
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "follow_redirects": True,
            "limits": limits,
        }
        proxy = self.settings.proxy
        if proxy:
            try:
                return httpx.AsyncClient(proxy=proxy, **kwargs)
            except TypeError:  # older httpx versions
                return httpx.AsyncClient(proxies=proxy, **kwargs)
        return httpx.AsyncClient(**kwargs)

    def _new_download_client(self) -> httpx.AsyncClient:
        s = self.settings
        timeout = httpx.Timeout(
            connect=10.0,
            read=float(max(5, s.download_timeout)),
            write=30.0,
            pool=10.0,
        )
        return self._make_client(timeout)

    def _new_asset_client(self) -> httpx.AsyncClient:
        return self._make_client(httpx.Timeout(15.0, connect=8.0))

    def _get_shared_client(self) -> httpx.AsyncClient:
        """Return the keep-alive media client reused across sends.

        The pool is keyed by the configured proxy and the running event loop, so
        a proxy change or a different loop (plugin vs. standalone server) never
        reuses a client bound elsewhere.  Reuse saves a TCP/TLS handshake per host
        on every subsequent send (covers/avatars usually live on the same CDN as
        the media just downloaded).
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self._new_download_client()
        proxy = str(getattr(self.settings, "proxy", "") or "")
        entry = self._shared_client
        if entry is not None:
            client, entry_loop, entry_proxy = entry
            if not client.is_closed and entry_loop is loop and entry_proxy == proxy:
                return client
            self._shared_client = None
            if not client.is_closed and entry_loop is loop:
                self._close_client_later(client)
        client = self._new_download_client()
        self._shared_client = (client, loop, proxy)
        return client

    def _close_client_later(self, client: httpx.AsyncClient) -> None:
        async def _close() -> None:
            try:
                await client.aclose()
            except Exception:
                pass

        try:
            task = asyncio.get_running_loop().create_task(_close())
        except RuntimeError:
            return
        _CLEANUP_TASKS.add(task)
        task.add_done_callback(_CLEANUP_TASKS.discard)

    async def aclose(self) -> None:
        """Release the keep-alive media client (plugin unload / tests)."""
        entry = self._shared_client
        self._shared_client = None
        if entry is None:
            return
        client, loop, _proxy = entry
        if client.is_closed:
            return
        try:
            if loop is asyncio.get_running_loop():
                await client.aclose()
            elif not loop.is_closed():
                loop.call_soon_threadsafe(lambda: loop.create_task(client.aclose()))
        except Exception:
            pass

    # endregion

    # region info card --------------------------------------------------
    def _cache_asset(self, url: str, data: bytes) -> None:
        if not url or not data or len(data) > 4 * MB:
            return
        cached = self._asset_cache.get(url)
        if cached is not None:
            self._asset_cache.move_to_end(url)
            return
        self._asset_cache[url] = data
        self._asset_cache_bytes += len(data)
        while (
            len(self._asset_cache) > self._asset_cache_max_items
            or self._asset_cache_bytes > self._asset_cache_limit
        ):
            _, dropped = self._asset_cache.popitem(last=False)
            self._asset_cache_bytes = max(0, self._asset_cache_bytes - len(dropped))

    def _media_headers(self, url: str, accept: str = "*/*") -> dict[str, str]:
        headers = {"User-Agent": DOWNLOAD_UA, "Accept": accept}
        lowered = (url or "").lower()
        if any(host in lowered for host in ("xiaohongshu.com", "xhscdn.com", "xhslink.com", "rednote.com")):
            headers["Referer"] = "https://www.xiaohongshu.com/"
        elif "coolapk" in lowered or "gfsrv.net" in lowered:
            headers["User-Agent"] = COOLAPK_DOWNLOAD_UA
            headers["Referer"] = "https://www.coolapk.com/"
        return headers

    async def _fetch_asset(
        self, client: httpx.AsyncClient, url: str | None, max_bytes: int
    ) -> bytes | None:
        """Fetch a cover/avatar with LRU caching and singleflight deduplication."""
        if not url:
            return None
        cached = self._asset_cache.get(url)
        if cached is not None:
            self._asset_cache.move_to_end(url)
            return cached
        inflight = self._asset_inflight.get(url)
        if inflight is not None:
            return await asyncio.shield(inflight)
        task = asyncio.create_task(self._fetch_asset_inner(client, url, max_bytes))
        self._asset_inflight[url] = task

        def _forget(done: asyncio.Task[Any], _url: str = url) -> None:
            if self._asset_inflight.get(_url) is done:
                self._asset_inflight.pop(_url, None)

        task.add_done_callback(_forget)
        return await asyncio.shield(task)

    async def _fetch_asset_inner(
        self, client: httpx.AsyncClient, url: str, max_bytes: int
    ) -> bytes | None:
        if not url:
            return None
        cached = self._asset_cache.get(url)
        if cached is not None:
            self._asset_cache.move_to_end(url)
            return cached
        headers = self._media_headers(url, "image/*,*/*;q=0.8")
        # CDN hiccups are transient; retry once before dropping a cover/avatar.
        for attempt in range(2):
            retryable = True
            try:
                async with client.stream("GET", url, headers=headers) as response:
                    if response.status_code >= 400:
                        retryable = response.status_code in (403, 408, 425, 429) or response.status_code >= 500
                        if retryable and attempt == 0:
                            await asyncio.sleep(0.25)
                            continue
                        return None
                    content_length = response.headers.get("Content-Length")
                    if content_length and int(content_length) > max_bytes:
                        return None
                    buffer = bytearray()
                    async for chunk in response.aiter_bytes(64 * 1024):
                        buffer.extend(chunk)
                        if len(buffer) > max_bytes:
                            return None
                    if buffer:
                        data = bytes(buffer)
                        self._cache_asset(url, data)
                        return data
                    if attempt == 0:
                        await asyncio.sleep(0.15)
                        continue
                    return None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("获取卡片素材失败：%s (%s)", exc, (url or "")[:120])
                if attempt == 0:
                    await asyncio.sleep(0.25)
                    continue
                return None
        return None

    async def _build_card(self, media: ParsedMedia) -> bytes | None:
        renderer = self.renderer
        if renderer is None or not getattr(renderer, "available", False):
            return None
        s = self.settings
        cover_bytes: bytes | None = None
        avatar_bytes: bytes | None = None
        tasks: list[tuple[str, str, int]] = []
        if s.card_show_cover and media.cover_url:
            tasks.append(("cover", media.cover_url, 12 * MB))
        if s.card_show_avatar and media.author and media.author.avatar:
            tasks.append(("avatar", media.author.avatar, 4 * MB))
        emoji_texts: list[str] = [media.title, media.desc]
        if media.author and media.author.display:
            emoji_texts.append(media.author.display)
        emoji_texts.extend(
            str(item.get("text") or "")
            for item in (media.comments or [])
            if isinstance(item, dict)
        )
        # Platform shortcodes (official XHS artwork) and plain Unicode emoji
        # (Apple-style artwork) are both prefetched so the card never has to
        # fall back to the OS emoji font in normal operation.
        has_emoji_images = bool(
            collect_official_emoji_tokens(emoji_texts, media.platform)
            or collect_apple_emoji_tokens(emoji_texts)
        )
        if tasks or has_emoji_images:
            try:
                client = self._get_shared_client()
                jobs: list[Any] = [
                    self._fetch_asset(client, url, max_bytes)
                    for _, url, max_bytes in tasks
                ]
                if has_emoji_images:
                    from .emoji_assets import prefetch_emoji_images

                    jobs.append(
                        prefetch_emoji_images(
                            lambda url: self._fetch_asset(client, url, 512 * 1024),
                            media.platform,
                            emoji_texts,
                        )
                    )
                results = await asyncio.gather(*jobs, return_exceptions=True)
                for (kind, _, _), data in zip(tasks, results):
                    if isinstance(data, BaseException):
                        logger.debug("获取卡片素材失败：%s", data)
                        continue
                    if data is None:
                        continue
                    if kind == "cover":
                        cover_bytes = data
                    else:
                        avatar_bytes = data
                if has_emoji_images:
                    tail = results[len(tasks)]
                    if isinstance(tail, BaseException):
                        logger.debug("预取平台表情失败：%s", tail)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("准备卡片素材异常：%s", exc)
        try:
            return await renderer.render_async(media, cover_bytes, avatar_bytes)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("渲染信息卡异常", exc_info=True)
            return None

    # endregion

    # region download ---------------------------------------------------
    async def _download_job(
        self,
        client: httpx.AsyncClient,
        semaphore: asyncio.Semaphore,
        job: MediaJob,
        index: int,
        cache_dir: Path,
        tracking: list[Path],
    ) -> tuple[int, Path | None, str | None]:
        """Download one media item. Returns (index, path, error_kind)."""
        async with semaphore:
            suffix = guess_suffix(job.url, job.default_suffix)
            stem = job.name or f"解析媒体_{index + 1:02d}"
            # Unique directory keeps concurrent sends collision-free while the
            # visible basename stays the readable post title.
            target_dir = cache_dir / uuid.uuid4().hex
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"{stem}{suffix}"

            def _drop_dir() -> None:
                try:
                    target_dir.rmdir()
                except OSError:
                    pass

            temp = target.with_name(target.name + ".part")
            attempts = self.settings.download_retries + 1
            last_error = "unknown"
            for attempt in range(attempts):
                try:
                    headers = self._media_headers(job.url, "*/*")
                    async with client.stream("GET", job.url, headers=headers) as response:
                        response.raise_for_status()
                        content_length = response.headers.get("Content-Length")
                        if (
                            content_length
                            and job.max_bytes
                            and int(content_length) > job.max_bytes
                        ):
                            raise _SizeLimitExceeded()
                        written = 0
                        with open(temp, "wb") as file:
                            async for chunk in response.aiter_bytes(256 * 1024):
                                if not chunk:
                                    continue
                                written += len(chunk)
                                if job.max_bytes and written > job.max_bytes:
                                    raise _SizeLimitExceeded()
                                file.write(chunk)
                        if written == 0:
                            raise _EmptyFile()
                    await asyncio.to_thread(os.replace, temp, target)
                    tracking.append(target)
                    return index, target, None
                except asyncio.CancelledError:
                    temp.unlink(missing_ok=True)
                    _drop_dir()
                    raise
                except _SizeLimitExceeded:
                    temp.unlink(missing_ok=True)
                    _drop_dir()
                    logger.info(
                        "媒体超过大小限制（%sMB），已跳过：%s",
                        round(job.max_bytes / MB),
                        job.url[:120],
                    )
                    return index, None, "limit"
                except _EmptyFile:
                    temp.unlink(missing_ok=True)
                    _drop_dir()
                    return index, None, "empty"
                except httpx.HTTPStatusError as exc:
                    temp.unlink(missing_ok=True)
                    status = exc.response.status_code
                    last_error = f"HTTP {status}"
                    if 400 <= status < 500 and status not in (408, 429):
                        break
                except Exception as exc:  # network errors etc.
                    temp.unlink(missing_ok=True)
                    last_error = f"{type(exc).__name__}: {exc}"
                if attempt < attempts - 1:
                    await asyncio.sleep(min(4.0, 1.5 ** attempt))
            logger.warning("下载媒体失败（%s）：%s", last_error, job.url[:160])
            _drop_dir()
            return index, None, "failed"

    # endregion

    # region component building -----------------------------------------
    def _component_from_path(self, job: MediaJob, path: Path) -> Any:
        display_name = f"{job.name or '解析媒体'}{path.suffix or job.default_suffix}"
        if job.kind == "video":
            return Video.fromFileSystem(str(path), cover=job.cover or "")
        if job.kind == "image":
            threshold = self.settings.image_as_file_threshold_mb
            if threshold > 0:
                try:
                    if path.stat().st_size > threshold * MB:
                        return File(name=display_name, file=path.as_uri())
                except OSError:
                    pass
            return Image.fromFileSystem(str(path))
        if job.kind == "record":
            return Record.fromFileSystem(str(path))
        return File(name=display_name, file=path.as_uri())

    def _component_from_url(self, job: MediaJob) -> Any | None:
        try:
            if job.kind == "video":
                return Video.fromURL(job.url, cover=job.cover or "")
            if job.kind == "image":
                return Image.fromURL(job.url)
            suffix = guess_suffix(job.url, ".mp3" if job.kind == "record" else ".bin")
            display_name = f"{job.name or '解析媒体'}{suffix}"
            if job.kind == "record":
                if hasattr(Record, "fromURL"):
                    return Record.fromURL(job.url)
                return File(name=display_name, url=job.url)
            return File(name=display_name, url=job.url)
        except Exception as exc:
            logger.warning("构建直链消息组件失败：%s", exc)
            return None

    async def _prepare_for_merge_send(self, component: Any) -> Any:
        """Avoid the known AstrBot merge-forward issue with local videos."""
        if not isinstance(component, Video):
            return component
        file_ref = str(getattr(component, "file", "") or "").strip()
        if not file_ref or file_ref.startswith(("http://", "https://", "base64://")):
            return component
        try:
            callback_url = await component.register_to_file_service()
        except Exception as exc:
            logger.debug("合并转发视频保留本地路径：%s", exc)
            return component
        try:
            return Video.fromURL(
                callback_url,
                cover=getattr(component, "cover", "") or "",
            )
        except Exception:
            return component

    def _is_aiocqhttp(self, event: Any) -> bool:
        if AiocqhttpMessageEvent is not None:
            try:
                return isinstance(event, AiocqhttpMessageEvent)
            except Exception:
                pass
        try:
            return event.get_platform_name() == "aiocqhttp"
        except Exception:
            return False

    # endregion

    # region album forward (聊天记录样式) --------------------------------
    def _should_forward_album(
        self,
        event: Any,
        media: ParsedMedia,
        pairs: list[tuple[MediaJob, Any, Path | None]],
    ) -> bool:
        """Whether this post should be delivered as a chat-record style forward.

        Applies to image albums (小红书图集、B站动态、微博九宫格等) with no
        standalone video. Only aiocqhttp / OneBot v11 supports ``Nodes``.
        """
        s = self.settings
        mode = s.album_forward_mode
        if mode == "关闭" or not pairs:
            return False
        if not self._is_aiocqhttp(event):
            return False
        if media.videos:
            return False
        image_count = sum(1 for job, _comp, _path in pairs if job.kind == "image")
        minimum = 1 if mode == "所有图集（含单图）" else 2
        return image_count >= minimum

    async def _maybe_stitch_album(
        self,
        event: Any,
        media: ParsedMedia,
        pairs: list[tuple[MediaJob, Any, Path | None]],
    ) -> Any | None:
        """Stitch a multi-image album into one picture for adapters without merge-forward.

        * ``智能（不支持的适配器）``: only stitches when the adapter is not aiocqhttp
          (e.g. QQ official bot / Telegram / Discord), leaving OneBot albums on the
          chat-record forward / per-image path.
        * ``始终拼接``: always stitches image-only albums, even on aiocqhttp.
        """
        s = self.settings
        mode = str(getattr(s, "image_stitch_mode", "关闭") or "关闭")
        if mode == "关闭" or len(pairs) < 2:
            return None
        if media.videos:
            return None
        if any(job.kind != "image" for job, _comp, _path in pairs):
            return None
        if mode.startswith("智能") and self._is_aiocqhttp(event):
            return None
        sources: list[Any] = []
        for job, comp, path in pairs:
            if path is not None and path.is_file():
                sources.append(path)
            else:
                url = getattr(comp, "url", None) or job.url
                sources.append(("url", str(url)))
        author = getattr(getattr(media, "author", None), "nickname", "") or ""
        data = await stitch_images(
            sources,
            width=int(getattr(s, "image_stitch_width", 1080) or 1080),
            layout=str(getattr(s, "image_stitch_layout", "智能") or "智能"),
            platform=str(getattr(media, "platform", "") or ""),
            title=str(getattr(media, "title", "") or ""),
            author=str(author),
        )
        if not data:
            return None
        try:
            return Image.fromBytes(data)
        except Exception as exc:
            logger.warning("构建拼接图片消息组件失败：%s", exc)
            return None

    async def _send_album_forward(
        self,
        event: Any,
        media: ParsedMedia,
        summary: str,
        card_component: Any | None,
        components: list[Any],
        quote: Any | None = None,
    ) -> bool:
        """Send album items as one merged-forward chat record (one node per item)."""
        uin, base_name = self._merge_uin_and_name(event, media)
        name = base_name
        if not self.settings.merge_as_sender:
            nickname = str(
                getattr(getattr(media, "author", None), "nickname", "") or ""
            ).strip()
            if nickname:
                name = nickname
        nodes = Nodes([])
        if summary:
            nodes.nodes.append(Node(uin=uin, name=name, content=[Plain(summary)]))
        if card_component is not None:
            nodes.nodes.append(Node(uin=uin, name=name, content=[card_component]))
        for comp in components:
            prepared = await self._prepare_for_merge_send(comp)
            nodes.nodes.append(Node(uin=uin, name=name, content=[prepared]))
        if not nodes.nodes:
            return False
        chain: list[Any] = [nodes]
        quoted = False
        if quote is not None:
            chain = [quote, nodes]
            quoted = True
        ok = await self._send(event, chain)
        if not ok and quoted:
            # 适配器不支持引用回复时退回不带引用的普通发送。
            ok = await self._send(event, [nodes])
        return ok

    # endregion

    # region sending ----------------------------------------------------
    async def _send(self, event: Any, chain: list[Any]) -> bool:
        try:
            await event.send(event.chain_result(chain))
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("发送解析结果失败：%s", exc)
            return False

    def _platform_name(self, event: Any) -> str:
        name = ""
        try:
            name = str(event.get_platform_name() or "")
        except Exception:
            name = ""
        if not name:
            try:
                name = str(getattr(event, "platform_name", "") or "")
            except Exception:
                name = ""
        return name.strip().lower()

    def _is_telegram(self, event: Any) -> bool:
        return "telegram" in self._platform_name(event)

    def _message_id(self, event: Any) -> str:
        message_obj = getattr(event, "message_obj", None)
        mid = getattr(message_obj, "message_id", None) if message_obj is not None else None
        if mid is None:
            try:
                mid = event.get_message_id()
            except Exception:
                mid = None
        return str(mid).strip() if mid is not None else ""

    def _make_quote_component(self, event: Any) -> Any | None:
        """Build a Reply component that quotes the user's original link message."""
        try:
            mode = str(getattr(self.settings, "quote_reply_mode", "关闭") or "关闭")
        except Exception:
            mode = "关闭"
        if mode == "关闭" or Reply is None:
            return None
        mid = self._message_id(event)
        if not mid:
            return None
        for kwargs in ({"id": mid}, {"message_id": mid}):
            try:
                return Reply(**kwargs)
            except Exception:
                continue
        return None

    def _merge_uin_and_name(self, event: Any, media: ParsedMedia) -> tuple[str, str]:
        if self.settings.merge_as_sender:
            try:
                sender_id = event.get_sender_id()
                if sender_id:
                    uin = str(sender_id)
                    name = ""
                    try:
                        name = str(event.get_sender_name() or "")
                    except Exception:
                        name = ""
                    return uin, name or media.platform or "解析结果"
            except Exception:
                pass
        try:
            uin = str(event.get_self_id())
        except Exception:
            uin = "0"
        return uin, media.platform or "解析结果"

    async def _prepare_summary_payload(
        self, media: ParsedMedia
    ) -> tuple[str, Any | None]:
        """Return (text_summary, card_component) honoring the summary mode."""
        s = self.settings
        if not s.summary_enabled:
            return "", None
        mode = s.summary_mode
        card_component = None
        if mode in ("渲染卡片", "文字+卡片"):
            card_bytes = await self._build_card(media)
            if card_bytes:
                try:
                    card_component = Image.fromBytes(card_bytes)
                except Exception as exc:
                    logger.warning("构建信息卡组件失败：%s", exc)
            elif mode == "渲染卡片":
                # Renderer unavailable or failed: gracefully fall back to text.
                return self.format_summary(media), None
        if mode in ("文字摘要", "文字+卡片"):
            return self.format_summary(media), card_component
        return "", card_component

    async def send_result(self, event: Any, media: ParsedMedia) -> bool:
        """Download and deliver a parsed result. Returns whether anything was sent."""
        s = self.settings
        self.last_delivery_stats = {"sent": 0, "failed": 0}
        jobs = self.build_jobs(media)

        downloaded: dict[int, Path] = {}
        errors: dict[int, str] = {}
        cache_dir = _plugin_cache_dir() if (jobs and s.download_media) else None
        processed_paths: list[Path] = []

        async def _download_all() -> None:
            if not (jobs and s.download_media and cache_dir is not None):
                return
            semaphore = asyncio.Semaphore(max(1, s.download_concurrency))
            client = self._get_shared_client()
            results = await asyncio.gather(
                *(
                    self._download_job(
                        client, semaphore, job, idx, cache_dir, processed_paths
                    )
                    for idx, job in enumerate(jobs)
                ),
                return_exceptions=True,
            )
            for item in results:
                if isinstance(item, asyncio.CancelledError):
                    raise item
                if isinstance(item, Exception):
                    logger.warning("下载任务异常：%s", item)
                    continue
                idx, path, error = item
                if path is not None:
                    downloaded[idx] = path
                elif error:
                    errors[idx] = error

        # 卡片流水线（封面/头像下载 + 渲染）与媒体下载互不依赖，并行执行：
        # 视频等大文件不必等卡片完成才开始下载（发送顺序不受影响）。
        summary_task = asyncio.create_task(self._prepare_summary_payload(media))
        download_task = asyncio.create_task(_download_all())
        try:
            summary, card_component = await summary_task
            await download_task
        except BaseException:
            for task in (summary_task, download_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(summary_task, download_task, return_exceptions=True)
            raise

        try:
            components: list[Any] = []
            component_pairs: list[tuple[MediaJob, Any, Path | None]] = []
            tips: list[str] = []
            for idx, job in enumerate(jobs):
                path = downloaded.get(idx)
                component = None
                if path is not None and path.is_file():
                    try:
                        component = self._component_from_path(job, path)
                    except Exception as exc:
                        logger.warning("构建本地媒体组件失败：%s", exc)
                if component is None:
                    error = errors.get(idx) or "failed"
                    allow_url = (not s.download_media) or s.download_fallback_url
                    if allow_url:
                        component = self._component_from_url(job)
                    if component is None and error:
                        if error == "limit":
                            tips.append("部分媒体超过大小限制已跳过")
                        elif error == "empty":
                            tips.append("部分媒体内容为空已跳过")
                        elif not allow_url:
                            tips.append("部分媒体下载失败")
                if component is not None:
                    components.append(component)
                    component_pairs.append(
                        (job, component, path if path is not None and path.is_file() else None)
                    )

            failed_count = max(0, len(jobs) - len(components))
            self.last_delivery_stats = {
                "sent": len(components),
                "failed": failed_count,
            }

            sent_any = False
            quote = self._make_quote_component(event)
            quote_mode = str(getattr(s, "quote_reply_mode", "关闭") or "关闭")
            first_done = False

            async def emit(chain: list[Any]) -> bool:
                nonlocal first_done
                outgoing = list(chain)
                quoted = False
                if quote is not None and (
                    quote_mode == "全部消息" or not first_done
                ):
                    outgoing = [quote] + outgoing
                    quoted = True
                ok = await self._send(event, outgoing)
                if not ok and quoted:
                    # 适配器不支持引用回复时退回不带引用的普通发送。
                    ok = await self._send(event, list(chain))
                if ok:
                    first_done = True
                return ok

            async def emit_text(value: str) -> bool:
                if self._is_telegram(event) and len(value) > 3500:
                    ok = False
                    for idx in range(0, len(value), 3500):
                        ok = await emit([Plain(value[idx : idx + 3500])]) or ok
                    return ok
                return await emit([Plain(value)])

            rest_components = [
                comp
                for job, comp, _path in component_pairs
                if job.kind not in ("image", "video")
            ]
            stitch_mode = str(getattr(s, "image_stitch_mode", "关闭") or "关闭")
            # On non-OneBot adapters with smart stitching, merge-forward and
            # chat-record forwarding never apply.  Emit summary + card right away
            # while stitching runs concurrently (identical send order, much lower
            # time-to-first-message).
            if not self._is_aiocqhttp(event) and stitch_mode.startswith("智能"):
                stitch_task = asyncio.create_task(
                    self._maybe_stitch_album(event, media, component_pairs)
                )
                try:
                    if summary:
                        sent_any = await emit_text(summary) or sent_any
                    if card_component is not None:
                        sent_any = await emit([card_component]) or sent_any
                    stitched_component = await stitch_task
                except BaseException:
                    if not stitch_task.done():
                        stitch_task.cancel()
                    await asyncio.gather(stitch_task, return_exceptions=True)
                    raise
                if stitched_component is not None:
                    sent_any = await emit([stitched_component]) or sent_any
                    for comp in rest_components:
                        sent_any = await emit([comp]) or sent_any
                else:
                    for comp in components:
                        sent_any = await emit([comp]) or sent_any
                if not summary and card_component is None and not components and not tips:
                    tip = "解析成功，但未发现可发送的媒体内容"
                    await emit([Plain(tip)])
                    return True
                if s.show_download_fail_tip and tips:
                    unique_tips = list(dict.fromkeys(tips))
                    sent_any = (
                        await emit([Plain("；".join(unique_tips))]) or sent_any
                    )
                return sent_any

            stitched_component = await self._maybe_stitch_album(
                event, media, component_pairs
            )
            use_merge = (
                stitched_component is None
                and s.merge_send
                and self._is_aiocqhttp(event)
                and (components or card_component is not None or bool(summary))
            )
            if stitched_component is not None:
                # 官方机器人等不支持合并转发的适配器：摘要/卡片 + 一张拼接长图。
                if summary:
                    sent_any = await emit_text(summary) or sent_any
                if card_component is not None:
                    sent_any = await emit([card_component]) or sent_any
                sent_any = await emit([stitched_component]) or sent_any
                for comp in rest_components:
                    sent_any = await emit([comp]) or sent_any
            elif use_merge:
                uin, name = self._merge_uin_and_name(event, media)
                nodes = Nodes([])
                if summary:
                    nodes.nodes.append(
                        Node(uin=uin, name=name, content=[Plain(summary)])
                    )
                if card_component is not None:
                    nodes.nodes.append(
                        Node(uin=uin, name=name, content=[card_component])
                    )
                for comp in components:
                    prepared = await self._prepare_for_merge_send(comp)
                    nodes.nodes.append(Node(uin=uin, name=name, content=[prepared]))
                if nodes.nodes:
                    sent_any = await emit([nodes])
            else:
                album_forwarded = False
                if self._should_forward_album(event, media, component_pairs):
                    album_components = [
                        comp
                        for job, comp, _path in component_pairs
                        if job.kind in ("image", "video")
                    ]
                    album_quote = (
                        quote
                        if quote is not None
                        and (quote_mode == "全部消息" or not first_done)
                        else None
                    )
                    album_forwarded = await self._send_album_forward(
                        event,
                        media,
                        summary,
                        card_component,
                        album_components,
                        quote=album_quote,
                    )
                    if album_forwarded:
                        sent_any = True
                        first_done = True
                        for comp in rest_components:
                            sent_any = await emit([comp]) or sent_any
                if not album_forwarded:
                    if summary:
                        sent_any = await emit_text(summary) or sent_any
                    if card_component is not None:
                        sent_any = await emit([card_component]) or sent_any
                    for comp in components:
                        sent_any = await emit([comp]) or sent_any

            if not summary and card_component is None and not components and not tips:
                tip = "解析成功，但未发现可发送的媒体内容"
                await emit([Plain(tip)])
                return True

            if s.show_download_fail_tip and tips:
                unique_tips = list(dict.fromkeys(tips))
                sent_any = (
                    await emit([Plain("；".join(unique_tips))]) or sent_any
                )
            return sent_any
        finally:
            _schedule_cleanup(processed_paths)

    # endregion