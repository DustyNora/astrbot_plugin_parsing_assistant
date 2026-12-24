"""EmojiLikeArbiter: weak-consistency arbitration between multiple bots.

Every API failure fails open (returns True) so an adapter that does not support
emoji likes never blocks link parsing.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ArbiterContext:
    """Minimal immutable context required for arbitration."""

    message_id: int
    msg_time: int
    self_id: int


class EmojiLikeArbiter:
    """Decide which bot in a group should parse a link using emoji likes."""

    _EMOJI_ID = 289
    _EMOJI_TYPE = "1"
    _WAIT_SEC = 1.0

    _FEEDBACK_EMOJI_ID = 124
    _FEEDBACK_EMOJI_TYPE = "1"
    _FEEDBACK_WAIT_SEC = 0.7

    _TIME_SLICE = 60

    async def compete(self, bot: Any, ctx: ArbiterContext) -> bool:
        """Return True when the current bot should handle the message."""
        if bot is None or not hasattr(bot, "set_msg_emoji_like"):
            return True

        mid = ctx.message_id

        # Phase 1: another bot already claimed the message.
        users = await self._fetch_users(bot, mid, self._EMOJI_ID, self._EMOJI_TYPE)
        if users is None:
            return True  # API unsupported -> fail open
        if users:
            return False

        # Phase 2: claim the slot.
        try:
            await bot.set_msg_emoji_like(
                message_id=mid,
                emoji_id=self._EMOJI_ID,
                emoji_type=self._EMOJI_TYPE,
                set=True,
            )
        except Exception:
            return True  # fail open

        # Phase 3: arbitration window.
        await asyncio.sleep(self._WAIT_SEC)

        # Phase 4: collect participants.
        users = await self._fetch_users(bot, mid, self._EMOJI_ID, self._EMOJI_TYPE)
        if users is None or not users:
            return True

        # Phase 5: deterministic order computed once.
        order = self._decide_order(users, ctx.msg_time)
        if not order:
            return False

        if len(order) == 1:
            return order[0] == ctx.self_id

        # Phase 6: deterministic fallback confirmation.
        for candidate in order:
            if candidate == ctx.self_id:
                try:
                    await bot.set_msg_emoji_like(
                        message_id=mid,
                        emoji_id=self._FEEDBACK_EMOJI_ID,
                        emoji_type=self._FEEDBACK_EMOJI_TYPE,
                        set=True,
                    )
                except Exception:
                    pass

            await asyncio.sleep(self._FEEDBACK_WAIT_SEC)

            liked = await self._has_feedback(bot, mid)
            if liked is None:
                return True
            if liked:
                return candidate == ctx.self_id

        return False

    async def _fetch_users(
        self,
        bot: Any,
        message_id: int,
        emoji_id: int,
        emoji_type: str,
    ) -> list[int] | None:
        """Fetch users who liked the emoji. Returns None when unsupported."""
        fetcher = getattr(bot, "fetch_emoji_like", None)
        if not callable(fetcher):
            return None
        try:
            resp = await fetcher(
                message_id=message_id,
                emoji_id=str(emoji_id),
                emojiId=str(emoji_id),
                emojiType=emoji_type,
                count=20,
            )
        except Exception:
            return None

        likes = (resp or {}).get("emojiLikesList") or []
        users: list[int] = []
        for item in likes:
            try:
                users.append(int(item["tinyId"]))
            except Exception:
                continue
        return users

    async def _has_feedback(self, bot: Any, message_id: int) -> bool | None:
        users = await self._fetch_users(
            bot,
            message_id,
            self._FEEDBACK_EMOJI_ID,
            self._FEEDBACK_EMOJI_TYPE,
        )
        if users is None:
            return None
        return bool(users)

    def _decide_order(self, users: list[int], msg_time: int) -> list[int]:
        """Build a deterministic order shared by all participating bots."""
        participants = sorted(set(users))
        if not participants:
            return []
        base = (msg_time // self._TIME_SLICE) % len(participants)
        return [
            participants[(base + i) % len(participants)]
            for i in range(len(participants))
        ]