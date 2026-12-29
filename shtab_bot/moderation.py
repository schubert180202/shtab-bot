"""Бот-модератор чата обсуждения «Штаб лагерей · чат».

Оставляет комментарии под постами канала, посты канала и сообщения админов.
Всё, что пишут в общий чат мимо постов, удаляет и коротко подсказывает,
где писать (подсказка сама исчезает через несколько секунд).

Боту нужны права админа в группе с правом «Удаление сообщений».
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Callable, Optional

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.types import Message

log = logging.getLogger("shtab_bot.moderation")

WARN_TEXT = "{name}, в этом чате пишем только под постами канала: там твой ник увидит штаб и попадёт в серию."
WARN_TTL = 15          # секунд до исчезновения подсказки
WARN_COOLDOWN = 600    # одному человеку подсказка не чаще раза в 10 минут
ADMIN_CACHE_TTL = 600

# служебные сообщения (кто-то вошёл, закрепил и т. п.) не трогаем
_SERVICE_FIELDS = (
    "new_chat_members", "left_chat_member", "pinned_message", "new_chat_title",
    "new_chat_photo", "delete_chat_photo", "group_chat_created", "migrate_from_chat_id",
    "message_auto_delete_timer_changed", "video_chat_started", "video_chat_ended",
)


@dataclass
class MsgFacts:
    """Всё, что нужно для решения, без Telegram."""
    is_automatic_forward: bool = False   # пост канала, пришедший в чат
    in_comment_thread: bool = False      # сообщение в ветке комментариев под постом
    reply_to_channel_post: bool = False  # ответ прямо на пост канала
    sender_is_channel_or_group: bool = False  # написал сам канал или анонимный админ
    sender_is_admin: bool = False
    is_service: bool = False


def decide(f: MsgFacts) -> str:
    """'keep' или 'delete'."""
    if f.is_service or f.is_automatic_forward or f.sender_is_channel_or_group or f.sender_is_admin:
        return "keep"
    if f.in_comment_thread or f.reply_to_channel_post:
        return "keep"
    return "delete"


def facts_from_message(msg: Message, linked_channel_id: Optional[int], is_admin: bool) -> MsgFacts:
    reply = msg.reply_to_message
    sender_chat = msg.sender_chat
    own_chat = bool(sender_chat and (sender_chat.id == msg.chat.id or
                                     (linked_channel_id and sender_chat.id == linked_channel_id)))
    return MsgFacts(
        is_automatic_forward=bool(msg.is_automatic_forward),
        # в обычной (не форумной) группе номер ветки есть только у комментариев под постами
        in_comment_thread=bool(msg.message_thread_id) and not msg.chat.is_forum,
        reply_to_channel_post=bool(reply and reply.is_automatic_forward),
        sender_is_channel_or_group=own_chat,
        sender_is_admin=is_admin,
        is_service=any(getattr(msg, f, None) for f in _SERVICE_FIELDS),
    )


def build_moderation_router(admin_ids: set[int], chat_id: Optional[int],
                            clock: Callable[[], float] = time.monotonic) -> Router:
    router = Router()
    router.message.filter(F.chat.type == ChatType.SUPERGROUP)
    if chat_id:
        router.message.filter(F.chat.id == chat_id)

    admin_cache: dict[tuple[int, int], tuple[bool, float]] = {}
    linked_cache: dict[int, tuple[Optional[int], float]] = {}
    last_warn: dict[int, float] = {}

    async def is_admin(bot: Bot, chat: int, user: int) -> bool:
        if user in admin_ids:
            return True
        hit = admin_cache.get((chat, user))
        if hit and clock() - hit[1] < ADMIN_CACHE_TTL:
            return hit[0]
        try:
            member = await bot.get_chat_member(chat, user)
            ok = member.status in (ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR)
        except Exception:
            ok = False
        admin_cache[(chat, user)] = (ok, clock())
        return ok

    async def linked_channel(bot: Bot, chat: int) -> Optional[int]:
        hit = linked_cache.get(chat)
        if hit and clock() - hit[1] < ADMIN_CACHE_TTL:
            return hit[0]
        try:
            linked = (await bot.get_chat(chat)).linked_chat_id
        except Exception:
            linked = None
        linked_cache[chat] = (linked, clock())
        return linked

    async def drop_later(bot: Bot, chat: int, message_id: int) -> None:
        await asyncio.sleep(WARN_TTL)
        try:
            await bot.delete_message(chat, message_id)
        except Exception:
            pass

    @router.message()
    async def moderate(message: Message, bot: Bot):
        user = message.from_user
        admin = bool(user) and await is_admin(bot, message.chat.id, user.id)
        facts = facts_from_message(message, await linked_channel(bot, message.chat.id), admin)
        if decide(facts) == "keep":
            return
        try:
            await bot.delete_message(message.chat.id, message.message_id)
        except Exception as e:  # нет права на удаление
            log.warning("Не смог удалить сообщение в чате %s: %s", message.chat.id, e)
            return
        if not user:
            return
        now = clock()
        if now - last_warn.get(user.id, -WARN_COOLDOWN) < WARN_COOLDOWN:
            return
        last_warn[user.id] = now
        name = user.first_name or "Житель"
        try:
            warn = await bot.send_message(message.chat.id, WARN_TEXT.format(name=name))
            asyncio.create_task(drop_later(bot, message.chat.id, warn.message_id))
        except Exception:
            pass

    return router
