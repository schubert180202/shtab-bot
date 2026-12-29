"""Прогон кнопок бота без Telegram: запросы к API перехватываются."""
import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import (AnswerCallbackQuery, EditMessageReplyMarkup, EditMessageText, GetMe,
                             SendDocument, SendMessage, SendPhoto)
from aiogram.types import Chat, Message, Update, User

from shtab_bot import core
from shtab_bot.bot import (BTN_BATTLE, BTN_DAY, BTN_DELETE, BTN_FIND, BTN_JOIN, BTN_MAP,
                           make_dispatcher)
from shtab_bot.config import Config

ROOT = Path(__file__).resolve().parent.parent
ADMIN, USER, OTHER = 900, 100, 200
NOW = datetime(2026, 12, 29, 12, 0)  # вторник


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
        if isinstance(method, GetMe):
            return User(id=1, is_bot=True, first_name="Штаб", username="shtab_lagerey_bot")
        if isinstance(method, (SendMessage, SendPhoto, SendDocument, EditMessageText)):
            chat_id = getattr(method, "chat_id", None) or USER
            return Message(message_id=len(self.calls), date=NOW,
                           chat=Chat(id=chat_id, type="private"), text=getattr(method, "text", None))
        return True


def cfg(map_url=""):
    return Config(bot_token="1:x", admin_ids={ADMIN}, map_url=map_url, channel_url="",
                  db_path=Path(":memory:"), seed_path=ROOT / "data" / "residents.json", tz="Asia/Bishkek")


class Harness:
    def __init__(self, map_url=""):
        self.store = core.Store(":memory:")
        self.store.seed_from_map_json(ROOT / "data" / "residents.json")
        self.session = FakeSession()
        self.bot = Bot("123456:TEST", session=self.session)
        self.dp = make_dispatcher(self.store, cfg(map_url), lambda: NOW)
        self.n = 0

    def _user(self, uid):
        return {"id": uid, "is_bot": False, "first_name": "Т"}

    async def text(self, uid, text):
        self.n += 1
        self.session.calls.clear()
        upd = Update.model_validate({"update_id": self.n, "message": {
            "message_id": self.n, "date": NOW, "chat": {"id": uid, "type": "private"},
            "from": self._user(uid), "text": text,
            **({"entities": [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]}
               if text.startswith("/") else {})}})
        await self.dp.feed_update(self.bot, upd)
        return list(self.session.calls)

    async def press(self, uid, data, msg_text="карточка"):
        self.n += 1
        self.session.calls.clear()
        upd = Update.model_validate({"update_id": self.n, "callback_query": {
            "id": str(self.n), "from": self._user(uid), "chat_instance": "x", "data": data,
            "message": {"message_id": 1, "date": NOW, "chat": {"id": uid, "type": "private"},
                        "text": msg_text}}})
        await self.dp.feed_update(self.bot, upd)
        return list(self.session.calls)


def texts(calls):
    return [c.text if isinstance(c, (SendMessage, EditMessageText)) else c.caption
            for c in calls if isinstance(c, (SendMessage, EditMessageText, SendPhoto))]


def run(coro):
    return asyncio.run(coro)


def test_find_exact_sends_passport():
    async def go():
        h = Harness()
        calls = await h.text(USER, "/start")
        assert "Штаб сериала" in texts(calls)[0]
        await h.text(USER, BTN_FIND)
        calls = await h.text(USER, "ультрамарин")
        photos = [c for c in calls if isinstance(c, SendPhoto)]
        assert photos and "С-РЗ-1-01" in photos[0].caption
        kb = photos[0].reply_markup.inline_keyboard
        assert kb[0][0].callback_data.startswith("me:")
        assert kb[1][0].url.startswith("https://t.me/share/url?url=https%3A//t.me/shtab_lagerey_bot")
        # «Это я», потом «Мой день»
        rid = kb[0][0].callback_data.split(":")[1]
        calls = await h.press(USER, f"me:{rid}")
        assert any("Запомнил: ты Ультрамарин" in t for t in texts(calls))
        calls = await h.text(USER, BTN_DAY)
        assert "Разведка" in texts(calls)[0]
        # чужой аккаунт не может сказать «Это я» на тот же ник
        calls = await h.press(OTHER, f"me:{rid}")
        alerts = [c for c in calls if isinstance(c, AnswerCallbackQuery)]
        assert alerts and alerts[0].show_alert
    run(go())


def test_find_fuzzy_offers_choices():
    async def go():
        h = Harness()
        await h.text(USER, BTN_FIND)
        calls = await h.text(USER, "Почи")  # то же звучание: сразу паспорт
        assert "Pocji_47" in [c for c in calls if isinstance(c, SendPhoto)][0].caption
        await h.text(USER, BTN_FIND)
        calls = await h.text(USER, "Тони")
        msg = [c for c in calls if isinstance(c, SendMessage)][0]
        assert "похожие" in msg.text
        first = msg.reply_markup.inline_keyboard[0][0]
        assert first.text.startswith("Тони Старк")
        calls = await h.press(USER, first.callback_data)
        assert any(isinstance(c, SendPhoto) for c in calls)
    run(go())


def test_join_approve_flow():
    async def go():
        h = Harness()
        await h.text(USER, BTN_JOIN)
        await h.press(USER, "camp:N")
        calls = await h.text(USER, "сука")  # мат не пройдёт
        assert "не примет" in texts(calls)[0]
        calls = await h.text(USER, "Волк_13")
        sent = [c for c in calls if isinstance(c, SendMessage)]
        assert "Заявка ушла в штаб" in sent[0].text
        to_admin = [c for c in sent if c.chat_id == ADMIN][0]
        assert "Мастерская" in to_admin.text
        ok = to_admin.reply_markup.inline_keyboard[0][0].callback_data
        # не админ нажать не может
        calls = await h.press(USER, ok)
        assert [c for c in calls if isinstance(c, AnswerCallbackQuery)][0].show_alert
        calls = await h.press(ADMIN, ok, msg_text=to_admin.text)
        photo = [c for c in calls if isinstance(c, SendPhoto)][0]
        assert photo.chat_id == USER and "С-МС-1-05" in photo.caption and "новенький" in photo.caption
        assert h.store.by_tg(USER).nick == "Волк_13"
        # повторная заявка не нужна
        calls = await h.text(USER, BTN_JOIN)
        assert "уже житель" in texts(calls)[0]
        # удаление своей записи сразу
        await h.text(USER, BTN_DELETE)
        calls = await h.press(USER, "del_yes")
        assert "больше нет" in texts(calls)[0]
        assert h.store.by_tg(USER) is None
    run(go())


def test_battle_admin_and_map():
    async def go():
        h = Harness(map_url="https://example.github.io/karta/")
        calls = await h.text(USER, "/start")
        kb = calls[0].reply_markup.keyboard
        assert kb[2][0].text == BTN_MAP and kb[2][0].web_app.url.startswith("https://")
        calls = await h.text(USER, BTN_BATTLE)
        assert "Битва лагерей" in texts(calls)[0]
        # команды штаба: чужому не отвечают как штабу
        calls = await h.text(USER, "/schet 70 200 5")
        assert "Нажми кнопку" in texts(calls)[0]
        calls = await h.text(ADMIN, "/schet 70 200 5")
        assert "Север (YouTube): 70" in texts(calls)[0]
        calls = await h.text(ADMIN, "/rol Смерть = следопыт")
        assert "Готово" in texts(calls)[0]
        assert h.store.by_nick_exact("Смерть")[0].role == "следопыт"
        calls = await h.text(ADMIN, "/naryad С-РЗ 1")
        assert "звено 1" in texts(calls)[0]
        calls = await h.text(ADMIN, "/export")
        assert any(isinstance(c, SendDocument) for c in calls)
        calls = await h.text(ADMIN, "/stats")
        assert "Север: 20" in texts(calls)[0]
    run(go())
