"""Astrbot Plugin Parsing Assistant.

Automatically detects share links in chat messages and delivers parsed media
(videos, image collections, live photos, audio) through the built-in parsers
and the optional REST parsing service.
"""

from __future__ import annotations

import asyncio
import re
import time

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Json, Plain

try:  # pragma: no cover - older AstrBot builds may not export Reply
    from astrbot.api.message_components import Reply
except Exception:  # pragma: no cover
    try:
        from astrbot.core.message.components import Reply  # type: ignore[assignment]
    except Exception:
        Reply = None  # type: ignore[assignment,misc]

from astrbot.api.star import Context, Star, register

from .core.api import ParserAPIClient, ParserAPIError
from .core.arbiter import ArbiterContext, EmojiLikeArbiter
from .core.backend import HybridBackend
from .core.card_renderer import CardRenderer
from .core.config import PluginSettings
from .core.links import (
    extract_card_hints,
    extract_urls,
    extract_urls_from_json,
    is_known_domain,
)
from .core.metrics import PluginStats, ResultCache
from .core.native import NativeEngine
from .core.native.bilibili import search_video_by_title as bili_search_by_title
from .core.public_api import ParsingAssistantPublicAPI
from .core.reactions import send_reaction_emoji
from .core.sender import MessageSender
from .core.service import ParserService
from .core.subscriptions import (
    SubscriptionManager,
    format_live_line,
    format_subscription_list,
    parse_uid_argument,
)
from .core.web_controller import WebController
from .service_protocol import ParsingAssistantService

PLUGIN_NAME = "astrbot_plugin_parsing_assistant"
PLUGIN_VERSION = "0.1.2"
TASK_PREFIX = f"{PLUGIN_NAME}:"
_COMMAND_TOKENS = {
    "解析",
    "解析状态",
    "解析帮助",
    "开启解析",
    "关闭解析",
    "订阅up",
    "订阅UP",
    "订阅b站up",
    "关注up",
    "取消订阅up",
    "取消订阅UP",
    "取消关注up",
    "取关up",
    "查询订阅up列表",
    "查询订阅UP列表",
    "查询订阅up列表详细",
    "订阅up列表",
    "订阅列表",
    "查询up直播状态",
    "查询UP直播状态",
    "直播状态",
}


@register(
    PLUGIN_NAME,
    "DustyNora",
    "多平台媒体链接解析助手：内置原生解析抖音、小红书、快手、B站（视频/动态/专栏/直播）、微博、微信公众号、今日头条、X（Twitter）、TikTok 等平台；全部收录平台均支持本地解析（内置原生 / 本地网页 / 本地 yt-dlp）",
    PLUGIN_VERSION,
)
class ParsingAssistantPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | dict | None = None):
        super().__init__(context)
        self.context = context
        self.raw_config = config if config is not None else {}
        self.settings = PluginSettings.from_config(self.raw_config)
        self.client = ParserAPIClient(
            self.settings.base_url,
            api_key=self.settings.api_key,
            timeout=self.settings.api_timeout,
            proxy=self.settings.proxy,
        )
        self.native = NativeEngine(self.settings)
        self.backend = HybridBackend(self.settings, self.client, self.native)
        self.stats = PluginStats()
        self.cache = ResultCache(self.settings.result_cache_ttl)
        self.renderer = CardRenderer(self.settings)
        self.sender = MessageSender(self.settings, renderer=self.renderer)
        self.service = ParserService(
            self.settings, self.backend, self.sender, self.stats, self.cache
        )
        self.public_api = ParsingAssistantPublicAPI(self.settings, self.backend)
        self.arbiter = EmojiLikeArbiter()
        self.web = WebController(self)
        self.subscriptions = SubscriptionManager(
            self.settings,
            context=self.context,
            backend=self.backend,
            sender=self.sender,
            stats=self.stats,
        )
        self._bg_tasks: set[asyncio.Task] = set()

    async def initialize(self) -> None:
        """Register web routes & service contract, then check backend health."""
        try:
            self.web.register()
        except Exception:
            logger.exception("注册 Web 控制台失败")
        self._provide_service()
        try:
            self.subscriptions.start()
        except Exception:
            logger.exception("启动订阅轮询失败")
        if not self.settings.health_check:
            return
        ok, detail = await self.check_health()
        native_list = "、".join(self.native.platform_names) or "无"
        if ok:
            logger.info(
                "✅ 解析助手已就绪：引擎模式=%s | %s | 内置解析器=%s | 卡片渲染=%s",
                self.backend.mode,
                detail,
                native_list,
                "可用" if self.renderer.available else "不可用，回退文字摘要",
            )
        else:
            logger.warning(
                "⚠️ 解析助手当前不可用：引擎模式=%s | %s（请检查解析服务地址或内置解析依赖）",
                self.backend.mode,
                detail,
            )

    def _provide_service(self) -> None:
        registry = getattr(self.context, "service", None)
        provide = getattr(registry, "provide", None)
        if not callable(provide):
            return
        try:
            provide((ParsingAssistantService, self.public_api))
        except Exception as exc:
            logger.warning("注册跨插件服务 parsing-assistant 失败：%s", exc)

    async def check_health(self, *, background_probe: bool = False) -> tuple[bool, str]:
        try:
            return await self.backend.health(background_probe=background_probe)
        except TypeError:
            return await self.backend.health()

    async def terminate(self) -> None:
        """Cancel background tasks and release HTTP resources on unload."""
        try:
            await self.subscriptions.stop()
        except Exception:
            pass
        tasks: list[asyncio.Task] = [t for t in self._bg_tasks if not t.done()]
        try:
            for task in asyncio.all_tasks():
                if task is asyncio.current_task():
                    continue
                name = task.get_name() or ""
                if name.startswith(TASK_PREFIX) and not task.done():
                    tasks.append(task)
        except Exception:
            pass
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._bg_tasks.clear()
        self.cache.clear()
        try:
            await self.sender.aclose()
        except Exception:
            pass
        try:
            await self.native.close()
        except Exception:
            pass
        await self.client.close()

    # region 通用工具 ---------------------------------------------------
    @staticmethod
    def _get_chain(event: AstrMessageEvent) -> list:
        chain = []
        try:
            chain = event.get_messages() or []
        except Exception:
            chain = []
        if not chain:
            message_obj = getattr(event, "message_obj", None)
            chain = getattr(message_obj, "message", None) or []
        return list(chain)

    @staticmethod
    def _is_self_message(event: AstrMessageEvent) -> bool:
        try:
            sender_id = str(event.get_sender_id() or "")
            self_id = str(event.get_self_id() or "")
        except Exception:
            return False
        return bool(sender_id and self_id and sender_id == self_id)

    def _is_group_allowed(self, event: AstrMessageEvent) -> bool:
        group_id = str(event.get_group_id() or "")
        if not group_id:
            return True
        mode = self.settings.group_filter_mode
        if mode == "关闭":
            return True
        in_list = group_id in self.settings.group_list
        allowed = in_list if mode == "白名单" else not in_list
        if not allowed:
            logger.debug("🚫 群 %s 被%s过滤，跳过解析", group_id, mode)
        return allowed

    @staticmethod
    def _looks_like_command(text: str) -> bool:
        stripped = (text or "").strip().lstrip("/／")
        if not stripped:
            return False
        token = stripped.split()[0]
        return token in _COMMAND_TOKENS

    def _urls_from_reply(self, reply) -> list[str]:
        urls: list[str] = []
        for attr in ("message_str", "text"):
            value = getattr(reply, attr, None)
            if isinstance(value, str):
                urls.extend(extract_urls(value))
        for seg in getattr(reply, "chain", None) or []:
            if isinstance(seg, Plain):
                urls.extend(extract_urls(seg.text))
            elif isinstance(seg, Json):
                urls.extend(extract_urls_from_json(seg.data))
            elif isinstance(seg, dict):
                data = seg.get("data") if isinstance(seg.get("data"), dict) else seg
                urls.extend(extract_urls_from_json(data))
        return urls

    @staticmethod
    def _message_id(event: AstrMessageEvent) -> str:
        try:
            message_obj = getattr(event, "message_obj", None)
            message_id = getattr(message_obj, "message_id", None)
            if message_id is None:
                raw = getattr(event, "raw_message", None)
                if isinstance(raw, dict):
                    message_id = raw.get("message_id")
                elif raw is not None:
                    message_id = getattr(raw, "message_id", None)
            return str(message_id or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _to_int(value) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except (TypeError, ValueError):
            return None

    async def _is_bot_muted(self, event: AstrMessageEvent) -> bool:
        """Return True when the bot itself is muted in the current group."""
        if not self.settings.muted_skip:
            return False
        group_id = str(event.get_group_id() or "")
        if not group_id:
            return False
        bot = getattr(event, "bot", None)
        call_action = getattr(bot, "call_action", None) if bot is not None else None
        if not callable(call_action):
            return False
        self_id = str(event.get_self_id() or "")
        if not self_id:
            return False
        try:
            info = await call_action(
                "get_group_member_info",
                group_id=self._to_int(group_id) if group_id.isdigit() else group_id,
                user_id=self._to_int(self_id) if self_id.isdigit() else self_id,
                no_cache=True,
            )
            if not isinstance(info, dict):
                return False
            shut_up = info.get("shut_up_timestamp")
            if not shut_up:
                return False
            shut_up = int(shut_up)
            return shut_up > 0 and shut_up > int(time.time())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("检测群禁言状态失败：%s", exc)
            return False

    def _build_arbiter_context(self, event: AstrMessageEvent) -> ArbiterContext | None:
        if not self.settings.enable_arbiter:
            return None
        try:
            if not event.get_group_id():
                return None
            if event.get_platform_name() != "aiocqhttp":
                return None
            bot = getattr(event, "bot", None)
            if bot is None or not hasattr(bot, "set_msg_emoji_like"):
                return None
            raw = getattr(event, "raw_message", None)
            if raw is None:
                message_obj = getattr(event, "message_obj", None)
                raw = getattr(message_obj, "raw_message", None)
            if isinstance(raw, dict):
                message_id = raw.get("message_id")
                msg_time = raw.get("time") or raw.get("msg_time")
                self_id = raw.get("self_id") or event.get_self_id()
            elif raw is not None:
                message_id = getattr(raw, "message_id", None)
                msg_time = getattr(raw, "time", None) or getattr(raw, "msg_time", None)
                self_id = getattr(raw, "self_id", None) or event.get_self_id()
            else:
                message_obj = getattr(event, "message_obj", None)
                message_id = getattr(message_obj, "message_id", None)
                msg_time = None
                self_id = event.get_self_id()
            mid = self._to_int(message_id)
            if mid is None:
                return None
            st = self._to_int(self_id)
            if st is None:
                return None
            mt = self._to_int(msg_time) or int(time.time())
            return ArbiterContext(message_id=mid, msg_time=mt, self_id=st)
        except Exception as exc:
            logger.debug("构建多 Bot 仲裁上下文失败：%s", exc)
            return None

    # endregion

    # region 命令 -------------------------------------------------------
    @filter.command("解析")
    async def cmd_parse(self, event: AstrMessageEvent):
        """解析 <分享链接或分享文案>：手动触发一次解析"""
        text = event.message_str or ""
        content = re.sub(r"^\s*[/／]?\s*解析\s*", "", text, count=1)
        links = extract_urls(content)
        if not links:
            for seg in self._get_chain(event):
                if Reply is not None and isinstance(seg, Reply):
                    links.extend(self._urls_from_reply(seg))
        links = list(dict.fromkeys(links))
        if not links:
            yield event.plain_result(
                "用法：解析 <分享链接或分享文案>；也可以引用包含链接的消息后发送「解析」。"
            )
            return
        handled = False
        for link in links[: self.settings.max_links_per_message]:
            ok = await self.service.handle_link(event, link, manual=True)
            handled = handled or ok
        if handled:
            try:
                event.should_call_llm(True)
            except Exception:
                pass

    @filter.command("解析状态")
    async def cmd_status(self, event: AstrMessageEvent):
        """查看解析服务状态、统计与当前会话的自动解析开关"""
        ok, detail = await self.backend.health()
        s = self.settings
        umo = getattr(event, "unified_msg_origin", "") or ""
        in_whitelist = (not s.whitelist) or (umo in s.whitelist)
        auto_on = (
            in_whitelist
            and umo not in s.blacklist
            and self._is_group_allowed(event)
        )
        stats = self.stats.snapshot()
        sub_stat = self.subscriptions.status_snapshot()
        card_state = "可用" if self.renderer.available else "不可用（回退文字）"
        lines = [
            f"运行状态：{'✅ ' if ok else '❌ '}{detail}",
            f"解析引擎：{self.backend.mode}",
            f"内置解析器：{'、'.join(self.native.platform_names) or '无'}",
            f"解析服务地址：{s.base_url}（{'API Key' if s.api_key else '免鉴权模式'}）",
            f"当前会话自动解析：{'已开启' if auto_on else '已关闭'}",
            f"摘要模式：{s.summary_mode} · 信息卡片：{card_state}",
            f"表情回应：{'开启' if s.reaction_emoji_enabled and s.reaction_emoji_list else '关闭'}"
            f" · 多 Bot 仲裁：{'开启' if s.enable_arbiter else '关闭'}"
            f" · 禁言跳过：{'开启' if s.muted_skip else '关闭'}"
            f" · 结果缓存：{s.result_cache_ttl} 秒",
            f"已禁用平台：{'、'.join(s.disabled_platforms) if s.disabled_platforms else '无'}",
            (
                f"订阅推送：{'开启' if sub_stat['enabled'] else '关闭'}"
                f" · 已订阅 UP {sub_stat['ups']} 个"
                f" · 本会话 {len(self.subscriptions.list_for_session(umo))} 个"
                f" · 轮询间隔 {sub_stat['interval_minutes']} 分钟"
                f" · 累计推送 {sub_stat['pushed_total']} 次"
            ),
            f"运行统计：解析 {stats['parses_total']} 次（成功 {stats['parse_success']} / 失败 {stats['parse_failed']}）"
            f"，缓存命中 {stats['cache_hits']}，防抖跳过 {stats['debounced']}"
            f"，发送消息 {stats['messages_sent']} 条 / 媒体 {stats['media_sent']} 个"
            f"，平均耗时 {stats.get('avg_parse_ms', 0)} ms",
        ]
        engine_counts = stats.get("engine_counts") or {}
        if engine_counts:
            lines.append(
                "引擎分布："
                + "、".join(f"{name or '未知'}×{count}" for name, count in engine_counts.items())
            )
        if stats["platform_counts"]:
            top = "、".join(
                f"{name}×{count}" for name, count in stats["platform_counts"].items()
            )
            lines.append(f"平台分布：{top}")
        yield event.plain_result("\n".join(lines))

    @filter.command("解析帮助")
    async def cmd_help(self, event: AstrMessageEvent):
        """查看解析助手使用说明"""
        text = (
            "【解析助手使用说明】\n"
            "1. 自动解析：发送包含受支持平台分享链接的消息，或直接转发分享卡片，机器人会自动解析并回传媒体。\n"
            "2. 手动解析：解析 <分享链接或分享文案>，也可引用包含链接的消息后发送「解析」。\n"
            "3. 查看状态：解析状态（含运行统计与功能开关）\n"
            "4. 管理员命令：开启解析 / 关闭解析（控制当前会话的自动解析）\n"
            "4.1 订阅推送（管理员）：订阅up <UID 或空间链接> / 取消订阅up <UID>；查询订阅up列表 / 查询订阅up列表详细 / 查询up直播状态 [UID]。后台定时检查 B站 UP 主的新动态与开播/下播并主动推送到订阅时的会话（首次检查只建立基线，不补推历史）。\n"
            "5. 支持平台：全部收录平台均支持本地解析（内置解析优先）——内置原生解析器覆盖抖音、小红书、快手、哔哩哔哩（视频/动态/图文动态/专栏/直播）、微博、微信公众号、今日头条、X（Twitter）、TikTok、知乎、豆瓣、网易云音乐等 36 项（含网页通用与网盘直链）；"
            "视频号、闲鱼、拼多多、西瓜视频、YouTube、Instagram、Facebook 等 35 个平台通过本地网页解析或本地 yt-dlp / 分享页回退解析，无需配置解析服务；可选安装 yt-dlp 增强 YouTube 等站点。\n"
            "6. 增强能力：Pillow 信息卡片、字幕节选、群表情回应、多 Bot 仲裁、禁言跳过、结果短时缓存、Web 控制台与跨插件服务接口，"
            "均在 AstrBot 插件设置中按需开启。\n"
            "提示：解析引擎模式、解析服务地址、API Key、发送方式等请在 AstrBot 插件设置中配置。"
        )
        yield event.plain_result(text)

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("开启解析")
    async def cmd_enable_parser(self, event: AstrMessageEvent):
        """开启当前会话的自动解析（管理员）"""
        umo = event.unified_msg_origin
        self.settings.remove_blacklist(umo)
        whitelist = self.settings.whitelist
        if whitelist and umo not in whitelist:
            yield event.plain_result(
                "已开启当前会话，但该会话不在解析白名单内，仍不会触发自动解析。"
            )
            return
        yield event.plain_result("已开启，发送包含链接的消息即可触发解析。")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("关闭解析")
    async def cmd_disable_parser(self, event: AstrMessageEvent):
        """关闭当前会话的自动解析（管理员）"""
        self.settings.add_blacklist(event.unified_msg_origin)
        yield event.plain_result("已关闭，本会话不再触发链接自动解析。")

    # region 订阅 -------------------------------------------------------
    @staticmethod
    def _strip_command_prefix(text: str, tokens: tuple[str, ...]) -> str:
        raw = re.sub(r"^[/／]\s*", "", str(text or "").strip())
        for token in sorted(tokens, key=len, reverse=True):
            if raw.lower().startswith(token.lower()):
                return raw[len(token) :].lstrip(" \t:：")
        return raw

    @staticmethod
    def _session_label(event: AstrMessageEvent) -> str:
        try:
            group_id = str(event.get_group_id() or "")
        except Exception:
            group_id = ""
        if group_id:
            return f"群 {group_id}"
        try:
            sender = str(event.get_sender_name() or event.get_sender_id() or "")
        except Exception:
            sender = ""
        return f"私聊 {sender}".strip()

    @staticmethod
    def _event_is_admin(event: AstrMessageEvent) -> bool:
        checker = getattr(event, "is_admin", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        return False

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("订阅up", alias={"订阅UP", "订阅b站up", "关注up"})
    async def cmd_subscribe_up(self, event: AstrMessageEvent):
        """订阅up <UID 或空间链接>：订阅 B站 UP 主的新动态与直播提醒（管理员）"""
        arg = self._strip_command_prefix(
            getattr(event, "message_str", "") or "",
            ("订阅b站up", "订阅UP", "订阅up", "关注up"),
        )
        uid = parse_uid_argument(arg)
        if not uid:
            yield event.plain_result(
                "用法：订阅up <UID 或空间链接>\n例如：订阅up 2 或 订阅up https://space.bilibili.com/2"
            )
            return
        umo = getattr(event, "unified_msg_origin", "") or ""
        if not umo:
            yield event.plain_result("无法识别当前会话，订阅失败。")
            return
        manager = self.subscriptions
        fetcher = manager.fetcher()
        name = ""
        face = ""
        if fetcher is not None:
            try:
                card = await fetcher.fetch_user_card(uid)
                name = str(card.get("name") or "")
                face = str(card.get("face") or "")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("订阅：查询 UP %s 信息失败：%s", uid, exc)
        try:
            added, rec = manager.subscribe(
                uid,
                umo,
                name=name,
                face=face,
                label=self._session_label(event),
            )
        except ValueError as exc:
            yield event.plain_result(f"订阅失败：{exc}")
            return
        display = str(rec.get("name") or name or f"UID {uid}")
        if not added:
            yield event.plain_result(
                f"当前会话已经订阅过 UP 主：{display}（UID {uid}）。\n发送「查询订阅up列表」查看。"
            )
            return
        note = ""
        if not rec.get("initialized"):
            if fetcher is None:
                note = "\n提示：当前运行环境不支持轮询，仅记录了订阅。"
            else:
                ok, err = await manager.bootstrap(uid, rec)
                if not ok:
                    note = (
                        f"\n提示：暂时没能读取 TA 的最新动态（{err}），"
                        "下次轮询成功时会自动建立基线，不会补推历史动态。"
                    )
        yield event.plain_result(
            f"✅ 已订阅 B站 UP 主：{display}（UID {uid}）\n"
            f"有新动态或开播/下播时会自动推送到当前会话。{note}"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("取消订阅up", alias={"取消订阅UP", "取消关注up", "取关up"})
    async def cmd_unsubscribe_up(self, event: AstrMessageEvent):
        """取消订阅up <UID>：取消订阅 B站 UP 主（管理员）"""
        arg = self._strip_command_prefix(
            getattr(event, "message_str", "") or "",
            ("取消订阅UP", "取消订阅up", "取消关注up", "取关up"),
        )
        uid = parse_uid_argument(arg)
        if not uid:
            yield event.plain_result("用法：取消订阅up <UID>\n例如：取消订阅up 2")
            return
        umo = getattr(event, "unified_msg_origin", "") or ""
        rec = self.subscriptions.get(uid)
        display = str((rec or {}).get("name") or f"UID {uid}")
        status = self.subscriptions.unsubscribe(uid, umo)
        messages = {
            "not_found": f"当前没有订阅 UP 主 UID {uid}。",
            "not_subscribed": f"当前会话没有订阅 UP 主：{display}（UID {uid}）。",
            "removed": f"已取消订阅：{display}（UID {uid}）。",
            "removed_all": f"已取消订阅：{display}（UID {uid}）；该 UP 已无其他会话订阅，停止轮询。",
        }
        yield event.plain_result(messages.get(status, "操作完成。"))

    @filter.command("查询订阅up列表", alias={"查询订阅UP列表", "订阅up列表", "订阅列表"})
    async def cmd_list_subscriptions(self, event: AstrMessageEvent):
        """查询当前会话订阅的 B站 UP 主列表"""
        arg = self._strip_command_prefix(
            getattr(event, "message_str", "") or "",
            ("查询订阅UP列表", "查询订阅up列表", "订阅up列表", "订阅列表"),
        )
        yield event.plain_result(self._subscription_list_text(event, arg, detailed=False))

    @filter.command("查询订阅up列表详细")
    async def cmd_list_subscriptions_detailed(self, event: AstrMessageEvent):
        """查询当前会话订阅的 B站 UP 主列表（详细：基线/推送会话/错误信息）"""
        arg = self._strip_command_prefix(
            getattr(event, "message_str", "") or "",
            ("查询订阅up列表详细",),
        )
        yield event.plain_result(self._subscription_list_text(event, arg, detailed=True))

    def _subscription_list_text(self, event: AstrMessageEvent, arg: str, *, detailed: bool) -> str:
        umo = getattr(event, "unified_msg_origin", "") or ""
        want_all = arg.strip().lower() in ("全部", "所有", "all") and self._event_is_admin(event)
        manager = self.subscriptions
        records = manager.list_all() if want_all else manager.list_for_session(umo)
        text = format_subscription_list(records, detailed=detailed, umo="" if want_all else umo)
        if want_all:
            text += "\n（管理员视图：全部会话的订阅）"
        elif arg.strip() and arg.strip().lower() in ("全部", "所有", "all"):
            text += "\n（查看全部会话的订阅需要管理员权限）"
        if not bool(getattr(self.settings, "subscribe_enabled", True)):
            text += "\n⚠️ 订阅推送当前在插件设置中处于关闭状态，轮询已暂停。"
        return text

    @filter.command("查询up直播状态", alias={"查询UP直播状态", "直播状态"})
    async def cmd_live_status(self, event: AstrMessageEvent):
        """查询up直播状态 [UID]：查看订阅的 UP 主（或指定 UID）当前是否在直播"""
        arg = self._strip_command_prefix(
            getattr(event, "message_str", "") or "",
            ("查询UP直播状态", "查询up直播状态", "直播状态"),
        )
        uid = parse_uid_argument(arg)
        umo = getattr(event, "unified_msg_origin", "") or ""
        manager = self.subscriptions
        if uid:
            rec = manager.get(uid) or {"uid": uid, "name": f"UID {uid}"}
            targets = [rec]
        else:
            targets = manager.list_for_session(umo)
        if not targets:
            yield event.plain_result(
                "当前会话还没有订阅任何 UP 主：请先发送「订阅up <UID>」，"
                "或发送「查询up直播状态 <UID>」查询指定 UP。"
            )
            return
        fetcher = manager.fetcher()
        if fetcher is None:
            yield event.plain_result("当前运行环境不支持查询直播状态。")
            return
        try:
            states = await fetcher.fetch_live_states([str(r.get("uid")) for r in targets])
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield event.plain_result(f"查询直播状态失败：{exc}")
            return
        lines: list[str] = []
        for rec in targets:
            uid_text = str(rec.get("uid") or "")
            info = states.get(uid_text)
            if not isinstance(info, dict):
                lines.append(
                    f"⚪ 未找到直播间信息：{rec.get('name') or 'UID ' + uid_text}（UID {uid_text}）"
                )
                continue
            if not info.get("uname"):
                info["uname"] = str(rec.get("name") or "")
            lines.append(format_live_line(info, multi_line=True))
        yield event.plain_result("\n".join(lines))

    # endregion

    # endregion

    # region 自动解析 ---------------------------------------------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_message(self, event: AstrMessageEvent):
        """监听消息，自动识别分享链接并解析"""
        try:
            await self._handle_auto(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("解析助手处理消息时出现未捕获异常")

    async def _handle_link_auto(
        self,
        event: AstrMessageEvent,
        link: str,
        arbiter_ctx: ArbiterContext | None = None,
        bot=None,
        on_delivered=None,
    ) -> bool:
        if await self._is_bot_muted(event):
            logger.debug(
                "🤐 机器人已被禁言（群 %s），跳过自动解析", event.get_group_id()
            )
            return False
        if arbiter_ctx is not None and bot is not None:
            try:
                allowed = await self.arbiter.compete(bot, arbiter_ctx)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("多 Bot 仲裁异常，按放行处理：%s", exc)
                allowed = True
            if not allowed:
                logger.info("⚖️ 多 Bot 仲裁判定由其他 Bot 处理：%s", link[:120])
                return False
        s = self.settings
        timeout = max(
            120,
            min(
                600,
                int(getattr(s, "api_timeout", 30) or 30) * 2
                + int(getattr(s, "download_timeout", 60) or 60) * 2,
            ),
        )
        try:
            ok = await asyncio.wait_for(
                self.service.handle_link(
                    event, link, manual=False, on_delivered=on_delivered
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            logger.warning("⏱️ 链接解析超时（%s 秒），已取消：%s", timeout, link[:120])
            try:
                await self.service.notify(
                    event, "❌ 解析超时，已取消本次解析，请稍后重试或使用「解析 <链接>」手动解析。"
                )
            except Exception:
                pass
            return False
        if ok:
            if s.reaction_emoji_enabled and s.reaction_emoji_list:
                try:
                    await send_reaction_emoji(
                        event, s.reaction_emoji_list, s.reaction_emoji_strategy
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("发送表情回应失败：%s", exc)
            try:
                event.should_call_llm(True)
            except Exception:
                pass
        return ok

    async def _handle_auto(self, event: AstrMessageEvent) -> None:
        if self._is_self_message(event):
            return
        text = event.message_str or ""
        if self._looks_like_command(text):
            return

        s = self.settings
        umo = getattr(event, "unified_msg_origin", "") or ""
        if s.whitelist and umo not in s.whitelist:
            return
        if umo in s.blacklist:
            return
        if not self._is_group_allowed(event):
            return
        if (
            s.require_at_in_group
            and event.get_group_id()
            and not event.is_at_or_wake_command
        ):
            return

        links = extract_urls(text)
        quoted_sources: dict[str, set[str]] = {}
        chain = self._get_chain(event)
        card_payloads: list = []
        self_id = str(event.get_self_id() or "").strip()
        for seg in chain:
            if s.enable_reply_parse and Reply is not None and isinstance(seg, Reply):
                reply_id = str(getattr(seg, "id", "") or "").strip()
                reply_sender = str(getattr(seg, "sender_id", "") or "").strip()
                reply_links = self._urls_from_reply(seg)
                if self_id and reply_sender and reply_sender == self_id:
                    logger.info(
                        "⏭️ 跳过引用机器人消息的链接：%s",
                        reply_id or reply_sender,
                    )
                    self.stats.record_debounced()
                    continue
                if not reply_links:
                    continue
                skipped = 0
                for url in reply_links:
                    if reply_id and self.service.was_message_parsed(
                        umo, reply_id, url
                    ):
                        skipped += 1
                        continue
                    links.append(url)
                    if reply_id:
                        quoted_sources.setdefault(url, set()).add(reply_id)
                if skipped:
                    logger.info(
                        "⏭️ 跳过引用自己已解析消息的链接：%s（%d 条）",
                        reply_id or "未知消息",
                        skipped,
                    )
                    self.stats.record_debounced()
            if isinstance(seg, Json):
                card_payloads.append(seg.data)
                if s.enable_json_card:
                    links.extend(extract_urls_from_json(seg.data))
            elif isinstance(seg, dict) and "json" in str(
                seg.get("type", "")
            ).lower():
                data = seg.get("data") if isinstance(seg.get("data"), dict) else seg
                card_payloads.append(data)
                if s.enable_json_card:
                    links.extend(extract_urls_from_json(data))

        links = list(dict.fromkeys(links))
        if not links:
            # 卡片没有直链（如 QQ 官方机器人 ark 卡片只有标题）时，按卡片标题搜索 B站视频。
            if (
                card_payloads
                and s.enable_json_card
                and s.enable_card_title_search
            ):
                try:
                    found = await self._resolve_card_title_link(card_payloads)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("卡片标题搜索兜底失败：%s", exc)
                    found = []
                links.extend(found)
        if not links:
            return
        if s.domain_filter_mode == "仅已收录平台域名":
            links = [link for link in links if is_known_domain(link, s.extra_domains)]
        if not links:
            return

        arbiter_ctx = self._build_arbiter_context(event)
        bot = getattr(event, "bot", None) if arbiter_ctx is not None else None
        current_message_id = self._message_id(event)
        for link in links[: s.max_links_per_message]:
            def _mark_delivered(target: str = link) -> None:
                self._remember_parsed_link(
                    umo, target, current_message_id, quoted_sources
                )

            if arbiter_ctx is not None and bot is not None:
                async def _run_link(
                    target: str = link,
                    ctx: ArbiterContext = arbiter_ctx,
                    bot_obj=bot,
                    mark=_mark_delivered,
                ) -> None:
                    await self._handle_link_auto(
                        event, target, ctx, bot_obj, on_delivered=mark
                    )

                task = asyncio.create_task(
                    _run_link(),
                    name=f"{TASK_PREFIX}arbiter",
                )
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)
            else:
                await self._handle_link_auto(
                    event, link, on_delivered=_mark_delivered
                )

    def _remember_parsed_link(
        self,
        umo: str,
        link: str,
        message_id: str,
        quoted_sources: dict[str, set[str]],
    ) -> None:
        if message_id:
            self.service.mark_message_parsed(umo, message_id, link)
        for reply_id in quoted_sources.get(link, ()):
            self.service.mark_message_parsed(umo, reply_id, link)

    _BILI_CARD_HINTS = ("哔哩", "bilibili", "bili", "b23.tv", "b站")

    async def _resolve_card_title_link(self, payloads: list) -> list[str]:
        """Fallback for QQ/B站 cards that only carry a title and no direct URL."""
        for payload in payloads:
            hints = extract_card_hints(payload)
            title = str(hints.get("title") or "").strip()
            if len(title) < 2:
                continue
            combined = f"{hints.get('source', '')} {hints.get('titles', '')}".lower()
            if not any(token in combined for token in self._BILI_CARD_HINTS):
                continue
            found = await bili_search_by_title(self.native.http, title)
            if found:
                logger.info("B站卡片无直链，按标题搜索命中：%s", found[1][:60])
                return [found[0]]
        return []

    # endregion

    # region LLM 工具 ---------------------------------------------------
    @filter.llm_tool(name="parse_media_link")
    async def llm_parse_media_link(self, event: AstrMessageEvent, url: str) -> str:
        """Parse a shared media link and send the extracted video, images or audio to the user.

        Args:
            url(string): A share link or share text copied from a supported platform.

        Returns:
            A short status message describing whether parsing and sending succeeded.
        """
        links = extract_urls(url)
        if not links and str(url or "").strip():
            links = [str(url).strip()]
        if not links:
            return "No valid URL was provided."

        link = links[0]
        self.stats.record_parse_start()
        try:
            media = await self.backend.parse(link, manual=True)
        except ParserAPIError as exc:
            self.stats.record_parse_error(exc.retdesc or str(exc))
            return (
                "Failed to parse media: "
                + self.service.describe_error(exc, detailed=True)
            )
        except Exception as exc:
            self.stats.record_parse_error(f"{type(exc).__name__}: {exc}")
            logger.exception("LLM 工具解析链接失败")
            return f"Failed to parse media: {type(exc).__name__}: {exc}"
        self.stats.record_parse_success(media)
        self.cache.put(link, media)

        if media.platform and media.platform in self.settings.disabled_platforms:
            return f"The platform '{media.platform}' is disabled in plugin settings."

        try:
            sent = await self.sender.send_result(event, media)
        except Exception as exc:
            self.stats.record_send_failed()
            logger.exception("LLM 工具发送媒体失败")
            return f"Parsing succeeded but sending failed: {type(exc).__name__}: {exc}"
        if not sent:
            self.stats.record_send_failed()
            return "Parsing succeeded but sending failed."
        delivery = getattr(self.sender, "last_delivery_stats", {}) or {}
        self.stats.record_sent(int(delivery.get("sent", 0) or 0))
        try:
            event.should_call_llm(True)
        except Exception:
            pass
        return (
            f"Media parsed and sent successfully "
            f"(platform: {media.platform or 'unknown'}, title: {media.title[:40]})."
        )

    # endregion


ParsingAssistant = ParsingAssistantPlugin
Main = ParsingAssistantPlugin