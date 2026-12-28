"""Orchestration layer: debounce, parse, error reporting and delivery."""

from __future__ import annotations

import asyncio
import hashlib
import heapq
import math
import time
from collections import OrderedDict
from typing import Any

from astrbot.api import logger

from .api import ParserAPIClient, ParserAPIError
from .config import PluginSettings
from .links import match_platform_label
from .metrics import PluginStats, ResultCache
from .models import ParsedMedia
from .sender import MessageSender

# Errors that are expected for arbitrary chat links and stay silent in auto mode.
SILENT_ERROR_CODES = {
    "PLATFORM_NOT_SUPPORTED",
    "PLATFORM_DISABLED",
    "URL_NOT_FOUND",
    "INVALID_TEXT",
    "TEXT_TOO_LONG",
    "REDIRECT_FAILED",
    "NO_MEDIA_IN_CONTENT",
    "MEDIA_UNDER_REVIEW",
}

# 这些错误对于「已收录平台的链接」不再静默：发链接没反应比一条脱敏提示更让人困惑。
_VISIBLE_ON_KNOWN_PLATFORM = {
    "REDIRECT_FAILED",
    "NO_MEDIA_IN_CONTENT",
    "MEDIA_UNDER_REVIEW",
}

FRIENDLY_ERRORS = {
    "MEDIA_DELETED_OR_PRIVATE": "作品已删除或仅作者可见",
    "ITEM_NOT_FOUND": "商品不存在或已被下架",
    "WECHAT_MP_VERIFY_REQUIRED": "触发微信安全验证，请稍后重试",
    "MEDIA_UNDER_REVIEW": "作品正在审核中，请稍后重试",
    "NO_MEDIA_IN_CONTENT": "分享内容不包含图片或视频",
    "XIAOHONGSHU_COOKIE_REQUIRED": "小红书需要登录凭据，请在服务端配置 Cookie",
    "PINDUODUO_COOKIE_REQUIRED": "拼多多需要登录凭据，请在服务端配置 Cookie",
    "WECHAT_CHANNELS_COOKIE_REQUIRED": "视频号通道凭据失效，请在服务端更新配置",
    "MEDIA_NOT_FOUND": "未能提取到媒体内容",
    "REDIRECT_FAILED": "无法访问或识别该分享链接",
    "PLATFORM_NOT_SUPPORTED": "该链接尚未支持解析",
    "RATE_LIMITED": "解析服务请求过于频繁，请稍后重试",
    "PLATFORM_RATE_LIMITED": "该平台解析请求过于频繁，请稍后重试",
    "API_DISABLED": "解析服务已暂停",
    "PLATFORM_DISABLED": "该平台解析接口维护中",
    "API_KEY_REQUIRED": "解析服务需要 API Key，请在插件设置中填写",
    "INVALID_API_KEY": "API Key 无效，请检查插件设置",
    "API_KEY_DISABLED": "API Key 或账号已停用",
    "ACCOUNT_EXPIRED": "解析服务账号尚未开通或已到期",
    "INSUFFICIENT_CREDITS": "解析服务积分不足",
    "INVALID_RESPONSE": "解析服务返回了无法识别的内容",
    "CLIENT_TIMEOUT": "解析服务请求超时，请稍后重试",
    "CLIENT_CONNECT": "无法连接解析服务，请检查服务地址或服务是否已启动",
    "NATIVE_PARSE_FAILED": "内置解析器解析失败",
}


class ParserService:
    """Coordinate the API client, debounce cache and message sender."""

    _PROCESSED_MESSAGE_TTL = 24 * 3600
    _MAX_PROCESSED_MESSAGES = 4096

    def __init__(
        self,
        settings: PluginSettings,
        client: ParserAPIClient,
        sender: MessageSender,
        stats: PluginStats | None = None,
        cache: ResultCache | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.sender = sender
        self.stats = stats or PluginStats()
        self.cache = cache or ResultCache(settings.result_cache_ttl)
        self._debounce: "OrderedDict[str, float]" = OrderedDict()
        self._debounce_heap: list[tuple[float, int, str]] = []
        self._debounce_sequence = 0
        # 每个防抖窗口只提示一次，避免重复发送同一条链接时刷屏。
        self._debounce_notified: "OrderedDict[str, float]" = OrderedDict()
        # 已自动解析过的源消息 ID，用于忽略“引用已解析消息”产生的重复解析。
        self._processed_messages: "OrderedDict[str, float]" = OrderedDict()
        self._parse_locks: "OrderedDict[str, asyncio.Lock]" = OrderedDict()
        self._lock = asyncio.Lock()

    def configure_cache(self, ttl_seconds: int) -> None:
        self.cache.configure(ttl_seconds)

    def _get_parse_lock(self, link: str) -> asyncio.Lock:
        """Per-link lock so concurrent messages for the same URL parse once."""
        key = ResultCache._key(link)
        lock = self._parse_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._parse_locks[key] = lock
        self._parse_locks.move_to_end(key)
        while len(self._parse_locks) > 512:
            old_key, old_lock = next(iter(self._parse_locks.items()))
            if old_lock.locked():
                break
            self._parse_locks.pop(old_key, None)
        return lock

    # region debounce ---------------------------------------------------
    @staticmethod
    def _debounce_key(session_id: str, url: str) -> str:
        normalized = ResultCache._key(url)
        digest = hashlib.md5(normalized.encode("utf-8", "ignore")).hexdigest()[:16]
        return f"{session_id}:{digest}"

    def _compact_debounce_heap_locked(self) -> None:
        if len(self._debounce_heap) > 2 * len(self._debounce) + 64:
            self._debounce_heap = [
                (expiry, 0, key) for key, expiry in self._debounce.items()
            ]
            heapq.heapify(self._debounce_heap)

    async def _prune_locked(self, now: float) -> None:
        # The heap finds every expired entry without scanning the full table.
        # Released/replaced entries stay as lazy heap tombstones until reached.
        while self._debounce_heap and self._debounce_heap[0][0] <= now:
            expiry, _, key = heapq.heappop(self._debounce_heap)
            if self._debounce.get(key) == expiry:
                popped = self._debounce.pop(key, None)
                if popped is not None:
                    self._debounce_notified.pop(key, None)
        while len(self._debounce) > 2048:
            key, _ = self._debounce.popitem(last=False)
            self._debounce_notified.pop(key, None)
        # Capacity eviction also leaves tombstones. Rebuild occasionally so the
        # auxiliary heap remains bounded by the same order as the active table.
        self._compact_debounce_heap_locked()

    async def reserve(self, session_id: str, url: str) -> bool:
        """Reserve a URL for parsing. Returns False while it is debounced."""
        interval = self.settings.debounce_interval
        if interval <= 0:
            return True
        now = time.monotonic()
        key = self._debounce_key(session_id, url)
        async with self._lock:
            await self._prune_locked(now)
            expiry = self._debounce.get(key)
            if expiry and expiry > now:
                # 同一链接的重复消息持续刷新窗口，避免延迟到达的重复消息在窗口
                # 结束后再次触发自动解析。
                extended = now + interval
                if extended > expiry:
                    self._debounce[key] = extended
                    self._debounce.move_to_end(key)
                    self._debounce_sequence += 1
                    heapq.heappush(
                        self._debounce_heap,
                        (extended, self._debounce_sequence, key),
                    )
                return False
            self._debounce[key] = now + interval
            self._debounce.move_to_end(key)
            self._debounce_notified.pop(key, None)
            self._debounce_sequence += 1
            heapq.heappush(
                self._debounce_heap,
                (now + interval, self._debounce_sequence, key),
            )
            return True

    async def renew(self, session_id: str, url: str) -> None:
        """Refresh the debounce window after an automatic send completes."""
        interval = self.settings.debounce_interval
        if interval <= 0:
            return
        now = time.monotonic()
        key = self._debounce_key(session_id, url)
        async with self._lock:
            await self._prune_locked(now)
            expiry = max(self._debounce.get(key, 0.0), now + interval)
            self._debounce[key] = expiry
            self._debounce.move_to_end(key)
            self._debounce_sequence += 1
            heapq.heappush(
                self._debounce_heap,
                (expiry, self._debounce_sequence, key),
            )

    async def release(self, session_id: str, url: str) -> None:
        """Release a reservation so the same URL can be retried immediately."""
        if self.settings.debounce_interval <= 0:
            return
        key = self._debounce_key(session_id, url)
        async with self._lock:
            self._debounce.pop(key, None)
            self._debounce_notified.pop(key, None)
            self._compact_debounce_heap_locked()

    async def debounce_remaining(self, session_id: str, url: str) -> float:
        """Seconds left on an active debounce window (0 when not debounced)."""
        if self.settings.debounce_interval <= 0:
            return 0.0
        now = time.monotonic()
        key = self._debounce_key(session_id, url)
        async with self._lock:
            await self._prune_locked(now)
            expiry = self._debounce.get(key)
            return max(0.0, expiry - now) if expiry else 0.0

    async def claim_debounce_notice(self, session_id: str, url: str) -> float:
        """Return remaining seconds once per window; 0 when already hinted."""
        if self.settings.debounce_interval <= 0:
            return 0.0
        now = time.monotonic()
        key = self._debounce_key(session_id, url)
        async with self._lock:
            await self._prune_locked(now)
            expiry = self._debounce.get(key)
            if not expiry or expiry <= now:
                return 0.0
            if key in self._debounce_notified:
                return 0.0
            self._debounce_notified[key] = expiry
            self._debounce_notified.move_to_end(key)
            while len(self._debounce_notified) > 2048:
                self._debounce_notified.popitem(last=False)
            return expiry - now

    def clear_debounce(self) -> None:
        """Forget all reservations so config changes apply to the next message."""
        self._debounce.clear()
        self._debounce_heap.clear()
        self._debounce_notified.clear()
        self._debounce_sequence = 0

    @staticmethod
    def _message_key(session_id: str, message_id: str, link: str) -> str:
        normalized = ResultCache._key(link)
        digest = hashlib.md5(normalized.encode("utf-8", "ignore")).hexdigest()[:16]
        return f"{session_id}:{message_id}:{digest}"

    def mark_message_parsed(self, session_id: str, message_id: Any, link: str) -> None:
        """Remember that one link in a source message was sent automatically."""
        mid = str(message_id or "").strip()
        if not session_id or not mid or not str(link or "").strip():
            return
        now = time.monotonic()
        while self._processed_messages:
            first_key, first_expiry = next(iter(self._processed_messages.items()))
            if first_expiry > now:
                break
            self._processed_messages.pop(first_key, None)
        key = self._message_key(session_id, mid, link)
        self._processed_messages[key] = now + self._PROCESSED_MESSAGE_TTL
        self._processed_messages.move_to_end(key)
        while len(self._processed_messages) > self._MAX_PROCESSED_MESSAGES:
            self._processed_messages.popitem(last=False)

    def was_message_parsed(self, session_id: str, message_id: Any, link: str) -> bool:
        """True when this link in the source message was already auto-parsed."""
        mid = str(message_id or "").strip()
        if not session_id or not mid or not str(link or "").strip():
            return False
        key = self._message_key(session_id, mid, link)
        expiry = self._processed_messages.get(key)
        if not expiry:
            return False
        if expiry <= time.monotonic():
            self._processed_messages.pop(key, None)
            return False
        return True

    def clear_processed_messages(self) -> None:
        self._processed_messages.clear()

    # endregion

    # region error formatting -------------------------------------------
    def describe_error(self, exc: ParserAPIError, *, detailed: bool) -> str:
        if detailed:
            text = exc.retdesc or str(exc) or "解析失败"
            meta: list[str] = []
            if exc.retcode:
                meta.append(f"retcode={exc.retcode}")
            if exc.error_code:
                meta.append(f"error_code={exc.error_code}")
            return f"{text}（{'，'.join(meta)}）" if meta else text
        if exc.error_code == "NATIVE_PARSE_FAILED":
            # 内置解析器抛出的是已整理过的中文原因（如「笔记数据为空或需要登录」），
            # 直接展示比统一的「链接解析失败」更便于定位与重试。
            detail = " ".join(str(exc.retdesc or exc.message or "").split())
            if detail:
                return detail if len(detail) <= 160 else detail[:157] + "…"
        if exc.error_code and exc.error_code in FRIENDLY_ERRORS:
            return FRIENDLY_ERRORS[exc.error_code]
        if exc.client_error == "timeout":
            return FRIENDLY_ERRORS["CLIENT_TIMEOUT"]
        if exc.client_error == "connect":
            return FRIENDLY_ERRORS["CLIENT_CONNECT"]
        if exc.retcode == 401:
            return FRIENDLY_ERRORS["API_KEY_REQUIRED"]
        if exc.retcode == 402:
            return FRIENDLY_ERRORS["INSUFFICIENT_CREDITS"]
        if exc.retcode == 403:
            return FRIENDLY_ERRORS["API_KEY_DISABLED"]
        if exc.retcode == 429:
            return FRIENDLY_ERRORS["RATE_LIMITED"]
        if exc.retcode == 503:
            return FRIENDLY_ERRORS["API_DISABLED"]
        # 未知错误码时优先展示服务端/内置解析器给出的具体原因，避免笼统的「链接解析失败」。
        detail = " ".join(str(exc.retdesc or exc.message or "").split())
        if detail:
            return detail if len(detail) <= 160 else detail[:157] + "…"
        return "链接解析失败"

    def _is_known_platform_link(self, link: str) -> bool:
        """True when the link points to a recorded / built-in supported platform."""
        s = self.settings
        try:
            if match_platform_label(link, getattr(s, "extra_domains", None)):
                return True
        except Exception:
            pass
        try:
            native = getattr(self.client, "native", None)
            platform_for = getattr(native, "platform_for", None)
            if callable(platform_for) and platform_for(link):
                return True
        except Exception:
            pass
        return False

    async def notify(self, event: Any, text: str) -> None:
        try:
            await event.send(event.plain_result(text))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("发送解析提示失败：%s", exc)

    # endregion

    # region main flow --------------------------------------------------
    async def handle_link(
        self,
        event: Any,
        link: str,
        *,
        manual: bool = False,
        notify: bool = True,
        on_delivered: Any | None = None,
    ) -> bool:
        """Parse one link and deliver the result.

        Args:
            event: Incoming message event used for sending.
            link: URL or share text containing a URL.
            manual: True for explicit user commands / LLM tools.
            notify: Whether failure hints should be sent to the chat.

        Returns:
            True when a result (or an explicit failure message) was delivered.
        """
        s = self.settings
        session_id = getattr(event, "unified_msg_origin", "") or ""
        if not manual:
            reserved = await self.reserve(session_id, link)
            if not reserved:
                self.stats.record_debounced()
                logger.info("⏭️ 防抖跳过重复链接：%s", link[:120])
                if notify:
                    remaining = await self.claim_debounce_notice(session_id, link)
                    if remaining > 0:
                        seconds = max(1, int(math.ceil(remaining)))
                        await self.notify(
                            event,
                            f"⏳ 这条链接刚刚已解析过，约 {seconds} 秒内不会自动重复发送；"
                            "需要立即重新解析请发送「解析 链接」。",
                        )
                return False

        media: ParsedMedia | None = None
        if not manual:
            media = self.cache.get(link)
            if media is not None:
                self.stats.record_cache_hit()
                logger.info("⚡ 命中解析缓存：%s", link[:120])

        if media is None:
            lock = None if manual else self._get_parse_lock(link)
            if lock is not None:
                try:
                    await lock.acquire()
                except asyncio.CancelledError:
                    try:
                        await self.release(session_id, link)
                    except Exception:
                        pass
                    raise
            try:
                if not manual:
                    # Another coroutine may have finished parsing while we waited.
                    media = self.cache.get(link)
                    if media is not None:
                        self.stats.record_cache_hit()
                        logger.info("⚡ 等待期间命中解析缓存：%s", link[:120])
                if media is None:
                    self.stats.record_parse_start()
                    started_at = time.monotonic()
                    try:
                        parse_fn = getattr(self.client, "parse")
                        try:
                            media = await parse_fn(link, manual=manual)
                        except TypeError:
                            media = await parse_fn(link)
                        elapsed_ms = (time.monotonic() - started_at) * 1000.0
                        self.stats.record_parse_success(media, elapsed_ms=elapsed_ms)
                        self.cache.put(link, media)
                    except ParserAPIError as exc:
                        self.stats.record_parse_error(exc.retdesc or str(exc))
                        if not manual:
                            await self.release(session_id, link)
                        silent = (not manual) and (
                            s.error_notify_mode == "静默"
                            or (
                                exc.error_code in SILENT_ERROR_CODES
                                and not (
                                    exc.error_code in _VISIBLE_ON_KNOWN_PLATFORM
                                    and self._is_known_platform_link(link)
                                )
                            )
                        )
                        logger.info(
                            "链接解析失败：%s | retcode=%s error_code=%s desc=%s",
                            link[:120],
                            exc.retcode,
                            exc.error_code,
                            exc.retdesc,
                        )
                        if silent or not notify:
                            return False
                        detailed = manual or s.error_notify_mode == "报错"
                        await self.notify(
                            event,
                            f"❌ 解析失败：{self.describe_error(exc, detailed=detailed)}",
                        )
                        return True
                    except asyncio.CancelledError:
                        if not manual:
                            try:
                                await self.release(session_id, link)
                            except Exception:
                                pass
                        raise
                    except Exception as exc:
                        self.stats.record_parse_error(f"{type(exc).__name__}: {exc}")
                        if not manual:
                            await self.release(session_id, link)
                        logger.exception("解析链接时出现未预期异常：%s", link[:120])
                        if notify and (manual or s.error_notify_mode == "报错"):
                            await self.notify(
                                event, f"❌ 解析异常：{type(exc).__name__}: {exc}"
                            )
                        return False
            finally:
                if lock is not None:
                    lock.release()

        if media.platform and media.platform in s.disabled_platforms:
            if not manual:
                await self.release(session_id, link)
            logger.info("平台「%s」已在插件设置中禁用，跳过发送", media.platform)
            if manual and notify:
                await self.notify(event, f"⚠️ 平台「{media.platform}」已在插件设置中禁用")
            return False

        try:
            sent = await self.sender.send_result(event, media)
        except asyncio.CancelledError:
            if not manual:
                await self.release(session_id, link)
            raise
        except Exception as exc:
            logger.exception("发送解析结果时出错：%s", link[:120])
            if not manual:
                await self.release(session_id, link)
            if notify and (manual or s.error_notify_mode == "报错"):
                await self.notify(event, f"❌ 发送失败：{type(exc).__name__}: {exc}")
            self.stats.record_send_failed()
            return False

        delivery = getattr(self.sender, "last_delivery_stats", {}) or {}
        delivered = int(delivery.get("sent", 0) or 0)
        failed_media = int(delivery.get("failed", 0) or 0)
        if failed_media > 0:
            self.stats.record_send_failed()

        if not sent:
            if not manual:
                await self.release(session_id, link)
            if manual and notify:
                await self.notify(event, "❌ 解析成功，但媒体发送失败")
            return False

        self.stats.record_sent(delivered)
        if not manual:
            if callable(on_delivered):
                try:
                    on_delivered()
                except Exception as exc:
                    logger.debug("记录已解析消息失败：%s", exc)
            # 从发送完成时刻重新计时，覆盖解析/发送耗时与延迟到达的重复消息。
            await self.renew(session_id, link)
        logger.info(
            "✅ 解析完成：平台=%s 标题=%s 视频=%d 图片=%d 音频=%s",
            media.platform or "未知",
            (media.title or "")[:40],
            len(media.videos),
            len(media.image_list),
            bool(media.audio_url),
        )
        return True

    # endregion