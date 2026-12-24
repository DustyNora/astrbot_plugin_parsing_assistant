"""Group reaction-emoji helpers (aiocqhttp / OneBot emoji likes)."""

from __future__ import annotations

import asyncio
import random
from typing import Any

from astrbot.api import logger


def extract_message_id(event: Any) -> int | None:
    """Best-effort extraction of the platform message id."""
    raw = getattr(getattr(event, "message_obj", None), "raw_message", None)
    candidates: list[Any] = []
    if isinstance(raw, dict):
        candidates.append(raw.get("message_id"))
    elif raw is not None:
        candidates.append(getattr(raw, "message_id", None))
    message_obj = getattr(event, "message_obj", None)
    candidates.append(getattr(message_obj, "message_id", None))
    for value in candidates:
        if value is None:
            continue
        try:
            mid = int(value)
        except (TypeError, ValueError):
            continue
        if mid > 0:
            return mid
    return None


async def send_reaction_emoji(
    event: Any,
    emoji_list: list[str],
    strategy: str = "随机一个",
) -> int:
    """Add emoji reactions to the source message. Returns how many succeeded."""
    if not emoji_list:
        return 0
    bot = getattr(event, "bot", None)
    setter = getattr(bot, "set_msg_emoji_like", None) if bot is not None else None
    if not callable(setter):
        return 0
    message_id = extract_message_id(event)
    if message_id is None:
        return 0

    if strategy == "依次全部":
        emojis = list(dict.fromkeys(str(item) for item in emoji_list))
    else:
        emojis = [random.choice(emoji_list)]

    sent = 0
    for raw in emojis:
        try:
            emoji_id: Any = int(str(raw).strip())
        except (TypeError, ValueError):
            emoji_id = raw
        try:
            await setter(
                message_id=message_id,
                emoji_id=emoji_id,
                emoji_type="1",
                set=True,
            )
            sent += 1
        except Exception as exc:
            logger.debug("表情回应失败（emoji=%s）：%s", emoji_id, exc)
        if len(emojis) > 1:
            await asyncio.sleep(0.5)
    return sent