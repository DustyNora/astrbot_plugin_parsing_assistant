"""In-memory statistics and short-lived parse result cache."""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from .models import ParsedMedia


@dataclass
class PluginStats:
    """Counters exposed by the status command and the web dashboard."""

    started_at: float = field(default_factory=time.time)
    parses_total: int = 0
    parse_success: int = 0
    parse_failed: int = 0
    cache_hits: int = 0
    debounced: int = 0
    media_sent: int = 0
    messages_sent: int = 0
    send_failed: int = 0
    platform_counts: dict[str, int] = field(default_factory=dict)
    last_platform: str = ""
    last_title: str = ""
    last_parse_time: float = 0.0
    last_error: str = ""
    last_error_time: float = 0.0
    parse_time_total_ms: float = 0.0
    last_parse_ms: float = 0.0
    engine_counts: dict[str, int] = field(default_factory=dict)

    def record_parse_start(self) -> None:
        self.parses_total += 1

    def record_parse_success(
        self,
        media: ParsedMedia,
        *,
        elapsed_ms: float | None = None,
        engine: str = "",
    ) -> None:
        self.parse_success += 1
        platform = media.platform or "未知"
        self.platform_counts[platform] = self.platform_counts.get(platform, 0) + 1
        self.last_platform = platform
        self.last_title = (media.title or "")[:80]
        self.last_parse_time = time.time()
        if elapsed_ms is not None and elapsed_ms >= 0:
            self.parse_time_total_ms += float(elapsed_ms)
            self.last_parse_ms = float(elapsed_ms)
        resolved_engine = engine or str((media.raw or {}).get("parsed_by") or "") or "unknown"
        self.engine_counts[resolved_engine] = self.engine_counts.get(resolved_engine, 0) + 1

    def record_parse_error(self, message: str) -> None:
        self.parse_failed += 1
        self.last_error = (message or "")[:200]
        self.last_error_time = time.time()

    def record_cache_hit(self) -> None:
        self.cache_hits += 1

    def record_debounced(self) -> None:
        self.debounced += 1

    def record_sent(self, media_count: int) -> None:
        self.media_sent += max(0, int(media_count))
        self.messages_sent += 1

    def record_send_failed(self) -> None:
        self.send_failed += 1

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        top_platforms = sorted(
            self.platform_counts.items(), key=lambda item: item[1], reverse=True
        )[:10]
        return {
            "uptime_seconds": int(max(0.0, now - self.started_at)),
            "parses_total": self.parses_total,
            "parse_success": self.parse_success,
            "parse_failed": self.parse_failed,
            "avg_parse_ms": round(
                self.parse_time_total_ms / max(1, self.parse_success), 1
            ),
            "last_parse_ms": round(self.last_parse_ms, 1),
            "engine_counts": dict(self.engine_counts),
            "cache_hits": self.cache_hits,
            "debounced": self.debounced,
            "media_sent": self.media_sent,
            "messages_sent": self.messages_sent,
            "send_failed": self.send_failed,
            "platform_counts": dict(top_platforms),
            "last_platform": self.last_platform,
            "last_title": self.last_title,
            "last_parse_time": self.last_parse_time,
            "last_error": self.last_error,
            "last_error_time": self.last_error_time,
        }


class ResultCache:
    """Small TTL + LRU cache of parsed media, keyed by link."""

    def __init__(self, ttl_seconds: int, max_entries: int = 256) -> None:
        self.ttl = max(0, int(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._items: "OrderedDict[str, tuple[float, ParsedMedia]]" = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.ttl > 0

    def configure(self, ttl_seconds: int) -> None:
        new_ttl = max(0, int(ttl_seconds))
        if new_ttl != self.ttl:
            self.ttl = new_ttl
            if self.ttl <= 0:
                self._items.clear()

    @staticmethod
    def _key(url: str) -> str:
        return (url or "").strip().rstrip("/")

    def get(self, url: str) -> ParsedMedia | None:
        if not self.enabled:
            return None
        key = self._key(url)
        item = self._items.get(key)
        if item is None:
            return None
        expiry, media = item
        if expiry <= time.monotonic():
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return media

    def put(self, url: str, media: ParsedMedia) -> None:
        if not self.enabled:
            return
        key = self._key(url)
        self._items[key] = (time.monotonic() + self.ttl, media)
        self._items.move_to_end(key)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)

    def clear(self) -> None:
        self._items.clear()