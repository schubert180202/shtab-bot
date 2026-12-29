"""Модерация чата обсуждения: комментарии остаются, сообщения мимо постов удаляются."""
import asyncio
from datetime import datetime

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import DeleteMessage, GetChat, GetChatMember, SendMessage
from aiogram.types import (ChatFullInfo, ChatMemberAdministrator, ChatMemberMember, Message,
                           Update, User)

from shtab_bot.moderation import MsgFacts, build_moderation_router, decide

GROUP, CHANNEL = -1001111, -1002222
NOW = datetime(2026, 12, 29, 12, 0)
ADMIN_USER, MOD_USER, VIEWER = 900, 901, 100


def test_decide_rules():
    assert decide(MsgFacts()) == "delete"                                  # просто в общий чат
    assert decide(MsgFacts(in_comment_thread=True)) == "keep"              # комментарий под постом
    assert decide(MsgFacts(reply_to_channel_post=True)) == "keep"
    assert decide(MsgFacts(is_automatic_forward=True)) == "keep"           # сам пост канала
    assert decide(MsgFacts(sender_is_channel_or_group=True)) == "keep"     # анонимный админ
    assert decide(MsgFacts(sender_is_admin=True)) == "keep"
    assert decide(MsgFacts(is_service=True)) == "keep"                     # «вошёл в группу»


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls = []

    async def close(self):
        pass

    async def stream_content(self, *a, **k):  # pragma: no cover
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetChatMember):
            u = User(id=method.user_id, is_bot=False, first_name="x")
            if method.user_id == MOD_USER:
                fields = {k: False for k, f in ChatMemberAdministrator.model_fields.items()
                          if f.is_required() and k not in ("user", "status")}
                return ChatMemberAdministrator(user=u, **fields)
            return ChatMemberMember(user=u)
        if isinstance(method, GetChat):
            return ChatFullInfo(id=GROUP, type="supergroup", title="Штаб лагерей · чат",
                                linked_chat_id=CHANNEL, accent_color_id=0, max_reaction_count=11,
                                accepted_gift_types={"unlimited_gifts": True, "limited_gifts": True,
                                                     "unique_gifts": True, "premium_subscription": True})
        if isinstance(method, SendMessage):
            return Message(message_id=999, date=NOW, chat={"id": GROUP, "type": "supergroup"},
                           text=method.text)
        return True


def harness():
    session = FakeSession()
    bot = Bot("123456:TEST", session=session)
    dp = Dispatcher()
    dp.include_router(build_moderation_router({ADMIN_USER}, None))
    return session, bot, dp


def group_msg(n, uid, text="привет", **extra):
    base = {"message_id": n, "date": NOW, "chat": {"id": GROUP, "type": "supergroup", "title": "чат"},
            "from": {"id": uid, "is_bot": False, "first_name": "Глеб"}, "text": text}
    base.update(extra)
    return Update.model_validate({"update_id": n, "message": base})


POST = {"message_id": 10, "date": NOW, "chat": {"id": GROUP, "type": "supergroup", "title": "чат"},
        "sender_chat": {"id": CHANNEL, "type": "channel", "title": "Штаб"},
        "is_automatic_forward": True, "text": "Пост"}


def run(session, bot, dp, upd):
    session.calls.clear()
    asyncio.run(dp.feed_update(bot, upd))
    return session.calls


def deleted(calls):
    return [c for c in calls if isinstance(c, DeleteMessage)]


def test_comment_kept_and_chat_message_deleted():
    s, b, dp = harness()
    # комментарий под постом
    calls = run(s, b, dp, group_msg(11, VIEWER, "Я Глеб, пишу в Мастерскую", message_thread_id=10,
                                    reply_to_message=POST))
    assert not deleted(calls)
    # ответ на другой комментарий в той же ветке
    calls = run(s, b, dp, group_msg(12, VIEWER, "согласен", message_thread_id=10))
    assert not deleted(calls)
    # просто в общий чат — удаляется, приходит подсказка
    calls = run(s, b, dp, group_msg(13, VIEWER, "всем привет"))
    assert deleted(calls) and deleted(calls)[0].message_id == 13
    warns = [c for c in calls if isinstance(c, SendMessage)]
    assert warns and "под постами" in warns[0].text
    # второе сообщение сразу — удаляется, но без повторной подсказки
    calls = run(s, b, dp, group_msg(14, VIEWER, "ау"))
    assert deleted(calls) and not [c for c in calls if isinstance(c, SendMessage)]


def test_admins_channel_and_service_kept():
    s, b, dp = harness()
    assert not deleted(run(s, b, dp, group_msg(20, ADMIN_USER, "объявление")))
    assert not deleted(run(s, b, dp, group_msg(21, MOD_USER, "я модератор")))
    assert not deleted(run(s, b, dp, Update.model_validate({"update_id": 22, "message": POST})))
    anon = group_msg(23, 1087968824, "анонимный админ",
                     sender_chat={"id": GROUP, "type": "supergroup", "title": "чат"})
    assert not deleted(run(s, b, dp, anon))
    join = Update.model_validate({"update_id": 24, "message": {
        "message_id": 24, "date": NOW, "chat": {"id": GROUP, "type": "supergroup", "title": "чат"},
        "from": {"id": VIEWER, "is_bot": False, "first_name": "Новичок"},
        "new_chat_members": [{"id": VIEWER, "is_bot": False, "first_name": "Новичок"}]}})
    assert not deleted(run(s, b, dp, join))


def test_private_chat_untouched():
    s, b, dp = harness()
    upd = Update.model_validate({"update_id": 30, "message": {
        "message_id": 30, "date": NOW, "chat": {"id": VIEWER, "type": "private"},
        "from": {"id": VIEWER, "is_bot": False, "first_name": "Т"}, "text": "привет"}})
    assert not deleted(run(s, b, dp, upd))
