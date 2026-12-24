"""Active subscriptions: watch Bilibili UPs and push new dynamics / live notices.

Design:
* subscriptions are stored per chat session (``unified_msg_origin``) in a small
  JSON store under the plugin data directory, so commands work in groups and
  private chats alike and pushes go back to the exact chat that subscribed;
* the first successful poll of a UP records a baseline (latest dynamics +
  live status) without pushing history, then later polls only push items that
  are newer than the baseline;
* dynamics are rendered through the normal parse + card + send pipeline, so
  subscription pushes look identical to a manually parsed link;
* proactive sends go through ``context.send_message(umo, MessageChain(...))``
  and never depend on a live ``AstrMessageEvent``.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import urlencode

from astrbot.api import logger
from astrbot.api.message_components import Plain

from .models import AuthorInfo, ParsedMedia
from .native.base import DEFAULT_UA, make_media

PLUGIN_NAME = "astrbot_plugin_parsing_assistant"
PLATFORM = "哔哩哔哩"
SUB_KIND = "bilibili_up"

SPACE_FEED_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space"
FEED_ALL_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/all"
CARD_API = "https://api.bilibili.com/x/web-interface/card"
NAV_API = "https://api.bilibili.com/x/web-interface/nav"
LIVE_STATUS_API = "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids"

SEEN_LIMIT = 300
LIVE_BATCH = 20
MAX_TRACKED_UPS = 200

_UID_SPACE_RE = re.compile(r"space\.bilibili\.com/(\d{1,15})", re.I)
_UID_BARE_RE = re.compile(r"(?<!\d)(\d{1,15})(?!\d)")
_UID_LABEL_RE = re.compile(r"(?:uid|up)\s*[:：]?\s*(\d{1,15})", re.I)

# WBI signing (anonymous web endpoints such as feed/space are checked with it).
_WBI_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)
_WBI_FILTER = "!'()*"


class SubscriptionFetchError(Exception):
    """Raised when fetching subscription data from Bilibili fails."""


# region helpers -----------------------------------------------------------
def _now() -> int:
    return int(time.time())


def _norm_pic(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return ""
    if value.startswith("//"):
        return "https:" + value
    if value.startswith(("http://", "https://")):
        return value
    return ""


def _api_headers(referer: str = "https://www.bilibili.com/") -> dict[str, str]:
    return {
        "User-Agent": DEFAULT_UA,
        "Referer": referer,
        "Origin": "https://space.bilibili.com",
        "Accept": "application/json, text/plain, */*",
    }


def store_path() -> Path:
    """Return the subscription store path (``PA_SUBSCRIPTION_STORE`` overrides)."""
    override = (os.environ.get("PA_SUBSCRIPTION_STORE") or "").strip()
    if override:
        path = Path(override)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

        base = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
    except Exception:
        base = Path(__file__).resolve().parent.parent / "data" / "astrbot_plugin_parsing_assistant"
    base.mkdir(parents=True, exist_ok=True)
    return base / "subscriptions.json"


def _empty_store() -> dict[str, Any]:
    return {"version": 1, "ups": {}, "meta": {"updated_at": 0}}


def load_store(path: Path | None = None) -> dict[str, Any]:
    target = path or store_path()
    store = _empty_store()
    try:
        raw = json.loads(Path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return store
    if not isinstance(raw, dict):
        return store
    ups = raw.get("ups")
    if isinstance(ups, dict):
        for uid, rec in ups.items():
            if not isinstance(rec, dict):
                continue
            key = str(rec.get("uid") or uid).strip()
            if not key.isdigit():
                continue
            rec = dict(rec)
            rec["uid"] = key
            rec["targets"] = [str(t) for t in (rec.get("targets") or []) if str(t).strip()]
            rec["seen"] = [str(s) for s in (rec.get("seen") or []) if str(s).strip()][:SEEN_LIMIT]
            labels = rec.get("target_labels")
            rec["target_labels"] = dict(labels) if isinstance(labels, dict) else {}
            rec["initialized"] = bool(rec.get("initialized", False))
            rec["last_pub_ts"] = int(rec.get("last_pub_ts") or 0)
            live = rec.get("live")
            rec["live"] = dict(live) if isinstance(live, dict) else {}
            store["ups"][key] = rec
    meta = raw.get("meta")
    if isinstance(meta, dict):
        store["meta"].update(meta)
    return store


def save_store(store: Mapping[str, Any], path: Path | None = None) -> bool:
    target = Path(path or store_path())
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        data = dict(store)
        meta = dict(data.get("meta") or {})
        meta["updated_at"] = _now()
        data["meta"] = meta
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        return True
    except OSError as exc:
        logger.warning("订阅状态保存失败：%s", exc)
        return False


def parse_uid_argument(text: str) -> str:
    """Extract a Bilibili UID from bare digits, ``uid:123`` or a space URL."""
    value = str(text or "").strip()
    if not value:
        return ""
    for pattern in (_UID_SPACE_RE, _UID_LABEL_RE, _UID_BARE_RE):
        match = pattern.search(value)
        if match:
            digits = match.group(1).lstrip("0")
            return digits or "0"
    return ""


def _wbi_key_from_url(url: Any) -> str:
    if not isinstance(url, str) or not url:
        return ""
    name = url.rsplit("/", 1)[-1]
    return name.split(".", 1)[0]


def wbi_sign(params: Mapping[str, Any], img_key: str, sub_key: str, wts: int | None = None) -> dict[str, str]:
    """Return a WBI-signed copy of ``params`` (``w_rid`` + ``wts`` appended)."""
    raw = f"{img_key}{sub_key}"
    mixin = "".join(raw[i] for i in _WBI_TAB if i < len(raw))[:32]
    signed: dict[str, str] = {str(k): str(v) for k, v in params.items()}
    signed["wts"] = str(int(wts if wts is not None else time.time()))
    query = urlencode(
        [
            (key, "".join(ch for ch in value if ch not in _WBI_FILTER))
            for key, value in sorted(signed.items())
        ]
    )
    signed["w_rid"] = hashlib.md5((query + mixin).encode("utf-8")).hexdigest()
    return signed


# endregion


# region fetcher -----------------------------------------------------------
class SubscriptionFetcher:
    """Bilibili API access used by subscription polling.

    Uses the plugin's shared :class:`NativeHttpClient` (cookies / proxy / UA)
    and falls back to ``backend.parse`` for rendering each new dynamic.
    """

    def __init__(self, settings: Any, http: Any, backend: Any = None) -> None:
        self.settings = settings
        self.http = http
        self.backend = backend
        self._wbi_keys: tuple[str, str] | None = None
        self._wbi_at = 0.0
        self._warm = False
        self._warm_lock: asyncio.Lock | None = None

    async def warm(self) -> None:
        if self._warm or self.http is None:
            return
        if self._warm_lock is None:
            self._warm_lock = asyncio.Lock()
        async with self._warm_lock:
            if self._warm:
                return
            try:
                await self.http.get(
                    "https://www.bilibili.com/",
                    headers={"User-Agent": DEFAULT_UA, "Accept": "text/html,*/*;q=0.8"},
                )
                self._warm = True
            except Exception as exc:  # pragma: no cover - network dependent
                logger.debug("订阅：预热 B站会话失败：%s", exc)

    async def _get_json(
        self,
        url: str,
        params: Mapping[str, Any] | None,
        referer: str,
        *,
        allow_codes: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        if self.http is None:
            raise SubscriptionFetchError("内置 HTTP 客户端不可用")
        try:
            response = await self.http.get(url, headers=_api_headers(referer), params=dict(params or {}))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise SubscriptionFetchError(f"请求 B站接口失败：{type(exc).__name__}: {exc}") from exc
        status = int(getattr(response, "status_code", 0) or 0)
        if status == 412:
            raise SubscriptionFetchError(
                "B站接口触发风控（412），可在「平台 Cookie」中配置哔哩哔哩 Cookie 后重试"
            )
        if status >= 400:
            raise SubscriptionFetchError(f"B站接口请求失败（HTTP {status}）")
        try:
            payload = response.json()
        except Exception as exc:
            raise SubscriptionFetchError("B站接口返回了无法解析的内容") from exc
        if not isinstance(payload, dict):
            raise SubscriptionFetchError("B站接口返回数据异常")
        code = payload.get("code")
        if code != 0 and code not in allow_codes:
            message = str(payload.get("message") or payload.get("msg") or "请求失败")
            if code == -101:
                raise SubscriptionFetchError(
                    "B站接口需要登录（-101），请在「平台 Cookie」中配置哔哩哔哩 Cookie"
                )
            raise SubscriptionFetchError(f"B站接口失败：{message}（code={code}）")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    async def _ensure_wbi(self) -> tuple[str, str] | None:
        if self._wbi_keys and time.time() - self._wbi_at < 1800:
            return self._wbi_keys
        try:
            # Anonymous visitors get code -101 here but still receive wbi_img.
            data = await self._get_json(
                NAV_API, None, "https://www.bilibili.com/", allow_codes=(-101,)
            )
        except SubscriptionFetchError:
            return self._wbi_keys
        wbi = data.get("wbi_img") if isinstance(data.get("wbi_img"), dict) else {}
        img_key = _wbi_key_from_url(wbi.get("img_url"))
        sub_key = _wbi_key_from_url(wbi.get("sub_url"))
        if img_key and sub_key:
            self._wbi_keys = (img_key, sub_key)
            self._wbi_at = time.time()
        return self._wbi_keys

    async def fetch_user_card(self, uid: str) -> dict[str, str]:
        data = await self._get_json(
            CARD_API, {"mid": str(uid)}, referer=f"https://space.bilibili.com/{uid}"
        )
        card = data.get("card") if isinstance(data.get("card"), dict) else {}
        return {
            "name": str(card.get("name") or "").strip(),
            "face": _norm_pic(card.get("face")),
        }

    async def fetch_dynamics(self, uid: str, *, limit: int = 15) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "host_mid": str(uid),
            "offset": "",
            "timezone_offset": "-480",
            "features": "itemOpusStyle",
        }
        errors: list[str] = []
        items: Any = None
        keys = await self._ensure_wbi()
        attempts: list[tuple[str, dict[str, Any]]] = []
        if keys:
            attempts.append((SPACE_FEED_API, wbi_sign(params, keys[0], keys[1])))
        else:
            attempts.append((SPACE_FEED_API, params))
        # Logged-in sessions accept feed/all; use it as a fallback when the
        # anonymous feed/space endpoint is rate limited.
        if keys:
            attempts.append((FEED_ALL_API, wbi_sign(params, keys[0], keys[1])))
        for url, signed in attempts:
            try:
                data = await self._get_json(url, signed, f"https://space.bilibili.com/{uid}/dynamic")
            except SubscriptionFetchError as exc:
                errors.append(str(exc))
                continue
            raw_items = data.get("items")
            if isinstance(raw_items, list):
                items = raw_items
                break
        if items is None:
            raise SubscriptionFetchError(errors[-1] if errors else "B站未返回动态列表")
        result: list[dict[str, Any]] = []
        for raw in items:
            entry = normalize_dynamic_item(raw)
            if entry is not None:
                result.append(entry)
            if len(result) >= limit:
                break
        return result

    async def fetch_live_states(self, uids: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = [str(u).strip() for u in uids if str(u).strip().isdigit()]
        result: dict[str, dict[str, Any]] = {}
        for start in range(0, len(wanted), LIVE_BATCH):
            batch = wanted[start : start + LIVE_BATCH]
            data = await self._get_json(
                LIVE_STATUS_API,
                {"uids[]": batch},
                referer="https://space.bilibili.com/",
            )
            for uid, info in data.items():
                if not isinstance(info, dict):
                    continue
                result[str(uid)] = {
                    "uid": str(uid),
                    "uname": str(info.get("uname") or "").strip(),
                    "room_id": str(info.get("room_id") or ""),
                    "title": str(info.get("title") or "").strip(),
                    "live_status": int(info.get("live_status") or 0),
                    "live_time": int(info.get("live_time") or 0),
                    "area_name": str(info.get("area_name") or "").strip(),
                    "area_v2_name": str(info.get("area_v2_name") or info.get("game_name") or "").strip(),
                    "face": _norm_pic(info.get("face")),
                    "cover": _norm_pic(info.get("cover_from_user") or info.get("keyframe")),
                }
        return result

    async def parse_dynamic(self, dynamic_id: str) -> ParsedMedia:
        url = f"https://t.bilibili.com/{dynamic_id}"
        media: ParsedMedia | None = None
        if self.backend is not None:
            try:
                media = await self.backend.parse(url)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("订阅：通过解析后端解析动态 %s 失败：%s", dynamic_id, exc)
                media = None
        if media is None and self.http is not None:
            from .native import bilibili

            media = await bilibili._parse_dynamic(self.http, str(dynamic_id))
        if media is None:
            raise SubscriptionFetchError("未能解析新动态")
        media.raw = dict(media.raw or {})
        media.raw.setdefault("source_url", url)
        media.raw["subscription"] = SUB_KIND
        return media

    def build_live_media(self, rec: Mapping[str, Any], info: Mapping[str, Any], *, is_end: bool) -> ParsedMedia:
        uid = str(rec.get("uid") or info.get("uid") or "")
        name = str(info.get("uname") or rec.get("name") or uid)
        face = str(info.get("face") or rec.get("face") or "")
        room_id = str(info.get("room_id") or "")
        title = str(info.get("title") or "无标题")
        area = str(info.get("area_name") or "")
        game = str(info.get("area_v2_name") or "")
        category = " · ".join([part for part in (area, game) if part])
        room_url = f"https://live.bilibili.com/{room_id}" if room_id else f"https://space.bilibili.com/{uid}"
        if is_end:
            live_time = int(info.get("live_time") or 0)
            duration = max(0, _now() - live_time) if live_time else 0
            hours, minutes = duration // 3600, (duration % 3600) // 60
            length = f"{hours} 小时 {minutes} 分钟" if hours else f"{minutes} 分钟"
            media_title = f"直播已结束：{title}"
            desc_lines = [f"UP主：{name}"]
            if category:
                desc_lines.append(f"分区：{category}")
            desc_lines.append(f"本次直播时长：{length if duration else '未知'}")
        else:
            media_title = f"直播已开始：{title}"
            desc_lines = [f"UP主：{name}"]
            if category:
                desc_lines.append(f"分区：{category}")
        media = make_media(
            platform=PLATFORM,
            title=media_title,
            desc="\n".join(desc_lines),
            cover_url=_norm_pic(info.get("cover")) or None,
            author=AuthorInfo(nickname=name, author_id=uid, avatar=face),
            raw={
                "subscription": SUB_KIND,
                "live": True,
                "room_id": room_id,
                "source_url": room_url,
            },
        )
        return media


def normalize_dynamic_item(item: Any) -> dict[str, Any] | None:
    """Reduce a ``feed/space`` item to the fields subscriptions care about."""
    if not isinstance(item, dict):
        return None
    dyn_id = str(item.get("id_str") or item.get("id") or "").strip()
    if not dyn_id.isdigit():
        return None
    modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
    author = modules.get("module_author") if isinstance(modules.get("module_author"), dict) else {}
    dyn = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
    desc_block = dyn.get("desc") if isinstance(dyn.get("desc"), dict) else {}
    text = str(desc_block.get("text") or "").strip()
    if not text:
        rich = desc_block.get("rich_text_nodes")
        if isinstance(rich, list):
            parts: list[str] = []
            for node in rich:
                if not isinstance(node, dict):
                    continue
                if node.get("emoji") or "EMOJI" in str(node.get("type") or ""):
                    emoji = node.get("emoji") if isinstance(node.get("emoji"), dict) else {}
                    parts.append(
                        str(emoji.get("text") or node.get("text") or node.get("orig_text") or "[表情]")
                    )
                else:
                    parts.append(str(node.get("text") or node.get("orig_text") or ""))
            text = "".join(parts).strip()
    major = dyn.get("major") if isinstance(dyn.get("major"), dict) else {}
    title = ""
    bvid = ""
    if isinstance(major.get("opus"), dict):
        title = str(major["opus"].get("title") or "").strip()
        if not text:
            summary = major["opus"].get("summary") if isinstance(major["opus"].get("summary"), dict) else {}
            text = str(summary.get("text") or "").strip()
    if isinstance(major.get("archive"), dict):
        archive = major["archive"]
        title = title or str(archive.get("title") or "").strip()
        text = text or str(archive.get("desc") or "").strip()
        bvid = str(archive.get("bvid") or "").strip()
    if not title and not text and isinstance(major.get("article"), dict):
        title = str(major["article"].get("title") or "").strip()
    try:
        pub_ts = int(author.get("pub_ts") or 0)
    except (TypeError, ValueError):
        pub_ts = 0
    return {
        "id": dyn_id,
        "type": str(item.get("type") or "").strip(),
        "pub_ts": pub_ts,
        "title": title,
        "text": text,
        "bvid": bvid,
        "url": f"https://t.bilibili.com/{dyn_id}",
    }


# endregion


# region proactive sending ------------------------------------------------
_MESSAGE_CHAIN_CLS: Any = "unset"


def message_chain_class() -> Any:
    """Resolve AstrBot's ``MessageChain`` across AstrBot versions."""
    global _MESSAGE_CHAIN_CLS
    if _MESSAGE_CHAIN_CLS != "unset":
        return _MESSAGE_CHAIN_CLS
    cls: Any = None
    for module_name in (
        "astrbot.api.all",
        "astrbot.core.message.message_event_result",
        "astrbot.api.event",
    ):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        candidate = getattr(module, "MessageChain", None)
        if candidate is not None:
            cls = candidate
            break
    _MESSAGE_CHAIN_CLS = cls
    return cls


def build_message_chain(chain: list[Any]) -> Any:
    """Wrap components into a MessageChain when the runtime provides one."""
    items = list(chain)
    cls = message_chain_class()
    if cls is None:
        return items
    for args, kwargs in (((items,), {}), ((), {"chain": items})):
        try:
            return cls(*args, **kwargs)
        except Exception:
            continue
    return items


class ProactiveEvent:
    """AstrMessageEvent look-alike that delivers through ``context.send_message``."""

    def __init__(self, manager: "SubscriptionManager", umo: str) -> None:
        self._manager = manager
        self.unified_msg_origin = umo
        self.message_obj = None
        self._platform = str(umo or "").split(":", 1)[0]

    def get_messages(self) -> list[Any]:
        return []

    def get_platform_name(self) -> str:
        return self._platform

    def get_group_id(self) -> str:
        parts = str(self.unified_msg_origin or "").split(":")
        if len(parts) >= 3 and "group" in parts[1].lower():
            return parts[2]
        return ""

    def get_self_id(self) -> str:
        return ""

    def get_sender_id(self) -> str:
        return ""

    def get_sender_name(self) -> str:
        return ""

    def get_message_id(self) -> str:
        return ""

    def is_private_chat(self) -> bool:
        return not self.get_group_id()

    def is_at_or_wake_command(self) -> bool:
        return False

    def should_call_llm(self, flag: bool) -> None:  # pragma: no cover - compatibility
        return None

    def chain_result(self, chain: list[Any]) -> list[Any]:
        return list(chain)

    def plain_result(self, text: str) -> list[Any]:
        return [Plain(text)]

    async def send(self, result: Any) -> bool:
        return await self._manager.send_chain(self.unified_msg_origin, list(result))


# endregion


# region manager ----------------------------------------------------------
class SubscriptionManager:
    """Owns the subscription store, the polling task and proactive pushes."""

    def __init__(
        self,
        settings: Any,
        *,
        context: Any = None,
        backend: Any = None,
        sender: Any = None,
        stats: Any = None,
        store_file: Path | None = None,
        fetcher: Any = None,
    ) -> None:
        self.settings = settings
        self.context = context
        self.backend = backend
        self.sender = sender
        self.stats = stats
        self._store_file = Path(store_file) if store_file else None
        self._fetcher_instance = fetcher
        self._store: dict[str, Any] = load_store(self._store_file)
        self._lock: asyncio.Lock | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.initial_delay = 8.0
        self._last_poll_at = 0.0
        self._last_error = ""
        self._pushed_total = 0

    # -- persistence -------------------------------------------------------
    def _path(self) -> Path:
        return self._store_file or store_path()

    def _save(self) -> None:
        save_store(self._store, self._path())

    def reload(self) -> None:
        self._store = load_store(self._path())

    def reset(self) -> None:
        """Drop all subscriptions (used by tests / manual reset)."""
        self._store = _empty_store()
        self._save()

    @property
    def ups(self) -> dict[str, dict[str, Any]]:
        ups = self._store.get("ups")
        if not isinstance(ups, dict):
            ups = {}
            self._store["ups"] = ups
        return ups

    def get(self, uid: str) -> dict[str, Any] | None:
        rec = self.ups.get(str(uid))
        return rec if isinstance(rec, dict) else None

    def total_ups(self) -> int:
        return len(self.ups)

    def list_for_session(self, umo: str) -> list[dict[str, Any]]:
        return [rec for rec in self.ups.values() if umo in (rec.get("targets") or [])]

    def list_all(self) -> list[dict[str, Any]]:
        return list(self.ups.values())

    # -- mutating subscriptions -------------------------------------------
    def subscribe(
        self,
        uid: str,
        umo: str,
        *,
        name: str = "",
        face: str = "",
        label: str = "",
    ) -> tuple[bool, dict[str, Any]]:
        """Add ``umo`` as a target of ``uid``. Returns (newly_added, record)."""
        key = str(uid).strip()
        if not key.isdigit():
            raise ValueError("UID 必须是数字")
        rec = self.get(key)
        if rec is None:
            if len(self.ups) >= MAX_TRACKED_UPS:
                raise ValueError(f"订阅数量已达上限（{MAX_TRACKED_UPS} 个 UP）")
            rec = {
                "uid": key,
                "name": name or f"UID {key}",
                "face": face or "",
                "targets": [],
                "target_labels": {},
                "added_at": _now(),
                "seen": [],
                "initialized": False,
                "last_pub_ts": 0,
                "last_check": 0,
                "last_push_at": 0,
                "fail_count": 0,
                "last_error": "",
                "live": {},
            }
            self.ups[key] = rec
        elif name:
            rec["name"] = name
        if face:
            rec["face"] = face
        targets = rec.setdefault("targets", [])
        labels = rec.setdefault("target_labels", {})
        if umo and umo not in targets:
            targets.append(umo)
            if label:
                labels[umo] = label
            self._save()
            return True, rec
        self._save()
        return False, rec

    def unsubscribe(self, uid: str, umo: str) -> str:
        """Remove ``umo`` from ``uid``. Returns a status keyword."""
        rec = self.get(uid)
        if rec is None:
            return "not_found"
        targets = rec.get("targets") or []
        if umo not in targets:
            return "not_subscribed"
        targets.remove(umo)
        (rec.get("target_labels") or {}).pop(umo, None)
        if not targets:
            self.ups.pop(str(uid), None)
            self._save()
            return "removed_all"
        self._save()
        return "removed"

    # -- fetcher / sender --------------------------------------------------
    def fetcher(self) -> Any:
        if self._fetcher_instance is not None:
            return self._fetcher_instance
        if self.backend is None:
            return None
        http = getattr(getattr(self.backend, "native", None), "http", None)
        if http is None:
            return None
        self._fetcher_instance = SubscriptionFetcher(self.settings, http, self.backend)
        return self._fetcher_instance

    async def send_chain(self, umo: str, chain: list[Any]) -> bool:
        """Deliver ``chain`` to ``umo`` via ``context.send_message``."""
        send = getattr(self.context, "send_message", None)
        if not callable(send):
            logger.warning("订阅推送失败：当前运行环境不支持主动发送（%s）", umo)
            return False
        if not chain:
            return True
        payload = build_message_chain(chain)
        try:
            result = await send(umo, payload)
        except asyncio.CancelledError:
            raise
        except TypeError:
            try:
                result = await send(session=umo, message_chain=payload)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("订阅推送发送失败（%s）：%s", umo, exc)
                return False
        except Exception as exc:
            logger.error("订阅推送发送失败（%s）：%s", umo, exc)
            return False
        if result is False:
            logger.warning("订阅推送：未找到会话 %s 对应的平台实例", umo)
            return False
        return True

    async def push_media(self, media: ParsedMedia, targets: Iterable[str]) -> bool:
        """Send ``media`` to every target chat; True when at least one succeeded."""
        if self.sender is None:
            logger.warning("订阅推送失败：消息发送器不可用")
            return False
        sent_any = False
        for umo in list(targets):
            if not str(umo).strip():
                continue
            event = ProactiveEvent(self, str(umo))
            try:
                ok = await self.sender.send_result(event, media)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("订阅推送到 %s 失败：%s", umo, exc)
                ok = False
            if ok:
                sent_any = True
                if self.stats is not None:
                    try:
                        delivery = getattr(self.sender, "last_delivery_stats", {}) or {}
                        self.stats.record_sent(int(delivery.get("sent", 0) or 0) or 1)
                    except Exception:
                        pass
            elif self.stats is not None:
                try:
                    self.stats.record_send_failed()
                except Exception:
                    pass
        if sent_any:
            self._pushed_total += 1
        return sent_any

    # -- baseline / new dynamics -------------------------------------------
    @staticmethod
    def _apply_baseline(rec: dict[str, Any], items: list[dict[str, Any]]) -> None:
        ids = [str(it["id"]) for it in items if it.get("id")]
        rec["seen"] = list(dict.fromkeys(ids))[:SEEN_LIMIT]
        rec["last_pub_ts"] = max([int(it.get("pub_ts") or 0) for it in items] or [0])
        rec["initialized"] = True

    @staticmethod
    def _remember(rec: dict[str, Any], items: list[dict[str, Any]]) -> None:
        merged: list[str] = []
        for it in items:
            dyn_id = str(it.get("id") or "")
            if dyn_id and dyn_id not in merged:
                merged.append(dyn_id)
        for old in rec.get("seen") or []:
            if old and old not in merged:
                merged.append(old)
        rec["seen"] = merged[:SEEN_LIMIT]
        newest = max([int(it.get("pub_ts") or 0) for it in items] or [0])
        if newest > int(rec.get("last_pub_ts") or 0):
            rec["last_pub_ts"] = newest

    def _is_lottery(self, item: Mapping[str, Any]) -> bool:
        if not bool(getattr(self.settings, "subscribe_ignore_lottery", True)):
            return False
        keywords = [
            str(k).strip()
            for k in (getattr(self.settings, "subscribe_lottery_keywords", None) or [])
            if str(k).strip()
        ]
        if not keywords:
            return False
        text = f"{item.get('title') or ''} {item.get('text') or ''}"
        return any(keyword in text for keyword in keywords)

    async def bootstrap(self, uid: str, rec: dict[str, Any] | None = None) -> tuple[bool, str]:
        """Fetch current dynamics once and store them as the push baseline."""
        rec = rec or self.get(uid)
        fetcher = self.fetcher()
        if rec is None:
            return False, "未订阅该 UP"
        if fetcher is None:
            return False, "当前运行环境不支持订阅轮询"
        try:
            items = await fetcher.fetch_dynamics(uid)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            rec["fail_count"] = int(rec.get("fail_count") or 0) + 1
            rec["last_error"] = str(exc)[:200]
            self._save()
            return False, str(exc)
        self._apply_baseline(rec, items)
        rec["fail_count"] = 0
        rec["last_error"] = ""
        rec["last_check"] = _now()
        self._save()
        return True, ""

    def _select_new_items(self, rec: Mapping[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen = set(rec.get("seen") or [])
        last_ts = int(rec.get("last_pub_ts") or 0)
        candidates = [
            it
            for it in items
            if it.get("id")
            and str(it["id"]) not in seen
            and int(it.get("pub_ts") or 0) >= last_ts
        ]
        # Newest first when trimming, oldest first when pushing (chronological).
        candidates.sort(key=lambda it: (int(it.get("pub_ts") or 0), str(it.get("id"))), reverse=True)
        max_push = max(1, int(getattr(self.settings, "subscribe_max_push", 3) or 3))
        selected = candidates[:max_push]
        selected.sort(key=lambda it: (int(it.get("pub_ts") or 0), str(it.get("id"))))
        return selected

    async def _push_new_dynamics(
        self, fetcher: Any, rec: dict[str, Any], items: list[dict[str, Any]]
    ) -> tuple[int, int]:
        pushed = 0
        errors = 0
        selected = self._select_new_items(rec, items)
        if not selected:
            return 0, 0
        targets = list(rec.get("targets") or [])
        for item in selected:
            dyn_id = str(item["id"])
            if not targets:
                break
            if self._is_lottery(item):
                logger.info("订阅：忽略疑似抽奖动态 %s（UP %s）", dyn_id, rec.get("uid"))
                continue
            try:
                media = await fetcher.parse_dynamic(dyn_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                errors += 1
                rec["last_error"] = f"解析动态 {dyn_id} 失败：{exc}"[:200]
                logger.warning("订阅：解析 UP %s 的动态 %s 失败：%s", rec.get("uid"), dyn_id, exc)
                continue
            ok = await self.push_media(media, targets)
            if ok:
                pushed += 1
                rec["last_push_at"] = _now()
            else:
                errors += 1
        return pushed, errors

    async def _poll_live(self, fetcher: Any, records: list[dict[str, Any]]) -> int:
        if not bool(getattr(self.settings, "subscribe_push_live", True)):
            return 0
        uids = [str(rec.get("uid")) for rec in records if str(rec.get("uid") or "").isdigit()]
        if not uids:
            return 0
        try:
            states = await fetcher.fetch_live_states(uids)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = str(exc)[:200]
            logger.warning("订阅：查询直播状态失败：%s", exc)
            return 1
        errors = 0
        for rec in records:
            uid = str(rec.get("uid") or "")
            info = states.get(uid)
            if not isinstance(info, dict):
                continue
            previous = rec.get("live") if isinstance(rec.get("live"), dict) else {}
            was_checked = bool(previous.get("checked"))
            prev_status = int(previous.get("status") or 0)
            cur_status = int(info.get("live_status") or 0)
            rec["live"] = {
                "status": cur_status,
                "live_time": int(info.get("live_time") or 0) if cur_status == 1 else 0,
                "checked": True,
                "title": str(info.get("title") or ""),
                "room_id": str(info.get("room_id") or ""),
                "checked_at": _now(),
            }
            if not info.get("uname"):
                info["uname"] = rec.get("name") or ""
            targets = list(rec.get("targets") or [])
            if not was_checked or not targets:
                # First observation only records the state (no history pushes).
                continue
            if prev_status != 1 and cur_status == 1:
                try:
                    media = fetcher.build_live_media(rec, info, is_end=False)
                    ok = await self.push_media(media, targets)
                    if not ok:
                        errors += 1
                    else:
                        rec["last_push_at"] = _now()
                except Exception as exc:
                    errors += 1
                    logger.warning("订阅：构建直播开播推送失败（UP %s）：%s", uid, exc)
            elif prev_status == 1 and cur_status != 1:
                info = dict(info)
                info["live_time"] = int(previous.get("live_time") or info.get("live_time") or 0)
                try:
                    media = fetcher.build_live_media(rec, info, is_end=True)
                    ok = await self.push_media(media, targets)
                    if not ok:
                        errors += 1
                    else:
                        rec["last_push_at"] = _now()
                except Exception as exc:
                    errors += 1
                    logger.warning("订阅：构建直播下播推送失败（UP %s）：%s", uid, exc)
        return errors

    async def poll_once(self, *, force: bool = False) -> dict[str, Any]:
        """Run one polling cycle over every subscribed UP."""
        summary = {"ups": 0, "pushed": 0, "errors": 0, "at": _now()}
        if not force and not bool(getattr(self.settings, "subscribe_enabled", True)):
            return summary
        records = list(self.ups.values())
        summary["ups"] = len(records)
        if not records:
            self._last_poll_at = time.time()
            return summary
        fetcher = self.fetcher()
        if fetcher is None:
            self._last_error = "当前运行环境不支持订阅轮询"
            return summary
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            try:
                await fetcher.warm()
            except Exception:
                pass
            delay = max(0, int(getattr(self.settings, "subscribe_request_delay", 1) or 0))
            pushed = 0
            errors = 0
            for idx, rec in enumerate(records):
                uid = str(rec.get("uid") or "")
                if not uid.isdigit():
                    continue
                try:
                    items = await fetcher.fetch_dynamics(uid)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    rec["fail_count"] = int(rec.get("fail_count") or 0) + 1
                    rec["last_error"] = str(exc)[:200]
                    errors += 1
                    logger.warning("订阅：获取 UP %s 动态失败：%s", uid, exc)
                else:
                    rec["fail_count"] = 0
                    rec["last_error"] = ""
                    rec["last_check"] = _now()
                    if not rec.get("initialized"):
                        self._apply_baseline(rec, items)
                    else:
                        added, failed = await self._push_new_dynamics(fetcher, rec, items)
                        pushed += added
                        errors += failed
                    self._remember(rec, items)
                if idx < len(records) - 1 and delay > 0:
                    await asyncio.sleep(delay)
            errors += await self._poll_live(fetcher, records)
            self._last_poll_at = time.time()
            self._last_error = "" if not errors else self._last_error
            self._save()
            summary["pushed"] = pushed
            summary["errors"] = errors
            return summary

    # -- background loop ---------------------------------------------------
    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._task = None
            return
        self._stop = asyncio.Event()
        self._task = loop.create_task(self._run(), name=f"{PLUGIN_NAME}:subscriptions")

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _run(self) -> None:
        try:
            if self.initial_delay > 0:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.initial_delay)
                    return
                except asyncio.TimeoutError:
                    pass
            while not self._stop.is_set():
                try:
                    if bool(getattr(self.settings, "subscribe_enabled", True)):
                        await self.poll_once()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("订阅轮询出现未捕获异常")
                interval = max(1, int(getattr(self.settings, "subscribe_interval", 5) or 5)) * 60
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    continue
        except asyncio.CancelledError:
            return

    # -- status helpers ----------------------------------------------------
    def status_snapshot(self) -> dict[str, Any]:
        return {
            "enabled": bool(getattr(self.settings, "subscribe_enabled", True)),
            "running": self.running(),
            "interval_minutes": int(getattr(self.settings, "subscribe_interval", 5) or 5),
            "ups": self.total_ups(),
            "pushed_total": self._pushed_total,
            "last_poll_at": int(self._last_poll_at or 0),
            "last_error": self._last_error,
        }


# endregion


# region formatting --------------------------------------------------------
def format_time(ts: Any) -> str:
    try:
        value = int(ts or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        return "—"
    return datetime.fromtimestamp(value).strftime("%m-%d %H:%M")


def format_live_line(info: Mapping[str, Any], *, multi_line: bool = False) -> str:
    name = str(info.get("uname") or "未知 UP")
    uid = str(info.get("uid") or "")
    status = int(info.get("live_status") or 0)
    room_id = str(info.get("room_id") or "")
    title = str(info.get("title") or "")
    if status == 1:
        head = f"🔴 直播中：{name}（UID {uid}）"
        if not multi_line:
            extra = f"「{title}」" if title else ""
            link = f" https://live.bilibili.com/{room_id}" if room_id else ""
            return f"{head} {extra}{link}".strip()
        lines = [head]
        lines.append(f"   标题：{title or '无标题'}")
        category = " · ".join(p for p in (info.get("area_name"), info.get("area_v2_name")) if p)
        if category:
            lines.append(f"   分区：{category}")
        if int(info.get("live_time") or 0) > 0:
            lines.append(f"   开播时间：{format_time(info.get('live_time'))}")
        if room_id:
            lines.append(f"   链接：https://live.bilibili.com/{room_id}")
        return "\n".join(lines)
    return f"⚪ 未开播：{name}（UID {uid}）"


def format_subscription_list(
    records: list[dict[str, Any]],
    *,
    detailed: bool = False,
    umo: str = "",
) -> str:
    if not records:
        return "当前还没有订阅任何 B站 UP 主。发送「订阅up <UID 或空间链接>」即可添加。"
    lines = [f"【B站 UP 订阅】共 {len(records)} 个"]
    for index, rec in enumerate(records, start=1):
        uid = str(rec.get("uid") or "")
        name = str(rec.get("name") or f"UID {uid}")
        live = rec.get("live") if isinstance(rec.get("live"), dict) else {}
        live_tag = ""
        if live:
            live_tag = " · 直播中" if int(live.get("status") or 0) == 1 else " · 未开播"
        head = f"{index}. {name}（UID {uid}）{live_tag}"
        if not detailed:
            lines.append(head)
            continue
        lines.append(head)
        lines.append(f"   空间：https://space.bilibili.com/{uid}")
        state = "已建立" if rec.get("initialized") else "尚未建立（下次轮询自动建立）"
        lines.append(
            f"   动态基线：{state} · 已记 {len(rec.get('seen') or [])} 条 · 上次检查 {format_time(rec.get('last_check'))}"
        )
        if rec.get("last_push_at"):
            lines.append(f"   上次推送：{format_time(rec.get('last_push_at'))}")
        if rec.get("last_error"):
            lines.append(f"   最近错误：{rec.get('last_error')}")
        labels = rec.get("target_labels") if isinstance(rec.get("target_labels"), dict) else {}
        targets = list(rec.get("targets") or [])
        if umo:
            targets = [umo] if umo in targets else []
        shown = "、".join(str(labels.get(t) or t) for t in targets)
        lines.append(f"   推送会话：{shown or '无'}")
    return "\n".join(lines)


# endregion


__all__ = [
    "PLATFORM",
    "ProactiveEvent",
    "SUB_KIND",
    "SubscriptionFetchError",
    "SubscriptionFetcher",
    "SubscriptionManager",
    "build_message_chain",
    "format_live_line",
    "format_subscription_list",
    "format_time",
    "load_store",
    "message_chain_class",
    "normalize_dynamic_item",
    "parse_uid_argument",
    "save_store",
    "store_path",
    "wbi_sign",
]