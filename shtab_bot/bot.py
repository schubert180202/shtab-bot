"""Telegram-бот «Паспорт выжившего» (aiogram 3).

Запуск: python -m shtab_bot   (токен и id админа — в файле .env, см. README.md)
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Callable, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BufferedInputFile, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup, WebAppInfo)

from . import core
from .config import Config, load_config
from .moderation import build_moderation_router
from .passport import render_passport

log = logging.getLogger("shtab_bot")

BTN_FIND = "🔎 Найти себя"
BTN_JOIN = "🏕 Стать жителем"
BTN_DAY = "📅 Мой день"
BTN_BATTLE = "⚔️ Битва лагерей"
BTN_MAP = "🗺 Открыть карту"
BTN_DELETE = "🗑 Удалить меня"
MENU_BUTTONS = {BTN_FIND, BTN_JOIN, BTN_DAY, BTN_BATTLE, BTN_DELETE}

WELCOME = (
    "Штаб сериала «Последний лагерь».\n\n"
    "Здесь можно найти себя на карте лагерей, получить паспорт выжившего и узнать, "
    "в какой день твой район в серии.\n\n"
    "Север — YouTube, Юг — Instagram, Плотина — ТикТок.\n"
    "Нажми кнопку внизу."
)
PRIVACY = "Пиши только ник из комментариев: без имени, фамилии, телефона, города и школы."

ADMIN_HELP = (
    "Команды штаба:\n"
    "/zayavki — заявки, которые ждут\n"
    "/stats — сколько жителей по лагерям и районам\n"
    "/schet 61 173 0 — подписчики Севера, Юга, Плотины для Битвы лагерей\n"
    "/rayon Мастерская Севера — Район недели\n"
    "/naryad С-МС 1,3 — какие звенья района в сцене на этой неделе (/naryad сброс — очистить)\n"
    "/zadanie МС текст — задание района в штабе\n"
    "/rol ник = снайпер — роль жителя\n"
    "/rang ник = командир звена — ранг вручную (/rang ник = авто — снова по дням)\n"
    "/kadr ник = серия 19 — последний раз в кадре\n"
    "/zayavka ник = вторая вышка — заявки жителя\n"
    "/perevod ник = РЗ — перевести в другой район\n"
    "/udalit ник — убрать из таблицы\n"
    "/export — вся таблица файлом CSV\n\n"
    "Если ник есть в двух лагерях, пиши с буквой лагеря: С:ник, Ю:ник, П:ник."
)


class Find(StatesGroup):
    nick = State()


class Join(StatesGroup):
    nick = State()


def build_router(store: core.Store, cfg: Config, now: Callable[[], datetime]) -> Router:
    router = Router()
    router.message.filter(F.chat.type == "private")
    bot_link = {"url": "https://t.me/"}

    def today():
        return now().date()

    def is_admin(user_id: int) -> bool:
        return user_id in cfg.admin_ids

    def main_kb() -> ReplyKeyboardMarkup:
        rows = [
            [KeyboardButton(text=BTN_FIND), KeyboardButton(text=BTN_JOIN)],
            [KeyboardButton(text=BTN_DAY), KeyboardButton(text=BTN_BATTLE)],
        ]
        last = [KeyboardButton(text=BTN_DELETE)]
        if cfg.map_url:
            last.insert(0, KeyboardButton(text=BTN_MAP, web_app=WebAppInfo(url=cfg.map_url)))
        rows.append(last)
        return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)

    async def bot_url(bot: Bot) -> str:
        if bot_link["url"] == "https://t.me/":
            me = await bot.get_me()
            bot_link["url"] = f"https://t.me/{me.username}"
        return bot_link["url"]

    async def send_passport(chat_id: int, res: core.Resident, viewer_id: int, bot: Bot,
                            intro: Optional[str] = None) -> None:
        f = core.passport_fields(store, res, today())
        png = render_passport(f)
        url = await bot_url(bot)
        share_text = (f"Мой адрес в «Последнем лагере»: {f['address']}, {res.district_name}, "
                      f"лагерь {res.camp_name}. Найди себя в штабе:")
        buttons = []
        if res.tg_id != viewer_id:
            buttons.append([InlineKeyboardButton(text="✋ Это я", callback_data=f"me:{res.id}")])
        buttons.append([InlineKeyboardButton(
            text="📤 Поделиться",
            url=f"https://t.me/share/url?url={quote(url)}&text={quote(share_text)}")])
        buttons.append([InlineKeyboardButton(text="📅 Мой день", callback_data=f"day:{res.id}")])
        caption = core.passport_caption(f)
        if intro:
            caption = f"{intro}\n\n{caption}"
        await bot.send_photo(
            chat_id, BufferedInputFile(png, filename=f"pasport-{f['address']}.png"),
            caption=caption, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

    def find_one(arg: str) -> tuple[Optional[core.Resident], str]:
        """Ник из команды штаба, можно с буквой лагеря: Ю:ник."""
        camp = None
        arg = arg.strip()
        pre_to_camp = {v["pre"]: k for k, v in core.CAMPS.items()}
        if len(arg) > 2 and arg[1] == ":" and arg[0].upper() in pre_to_camp:
            camp, arg = pre_to_camp[arg[0].upper()], arg[2:]
        found = store.by_nick_exact(arg, camp)
        if not found:
            similar = ", ".join(r.nick for r, _ in store.search(arg, 3))
            return None, f"Ника «{arg}» нет." + (f" Похожие: {similar}" if similar else "")
        if len(found) > 1:
            return None, "Этот ник есть в нескольких лагерях. Напиши с буквой лагеря: С:ник, Ю:ник или П:ник."
        return found[0], ""

    # ------------------------------------------------------------ старт и меню

    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        await state.clear()
        await message.answer(WELCOME, reply_markup=main_kb())

    @router.message(Command("help"))
    async def help_cmd(message: Message):
        text = WELCOME
        if is_admin(message.from_user.id):
            text += "\n\n" + ADMIN_HELP
        await message.answer(text, reply_markup=main_kb())

    @router.message(Command("map"))
    async def map_cmd(message: Message):
        if not cfg.map_url:
            await message.answer("Карта скоро будет здесь. Пока она в закрепе канала штаба.")
            return
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=BTN_MAP, web_app=WebAppInfo(url=cfg.map_url))]])
        await message.answer("Карта лагерей с никами:", reply_markup=kb)

    # ------------------------------------------------------------ найти себя

    @router.message(StateFilter("*"), F.text == BTN_FIND)
    async def find_start(message: Message, state: FSMContext):
        await state.set_state(Find.nick)
        await message.answer("Напиши свой ник, как в комментариях. Можно примерно, я найду похожие.")

    @router.message(Find.nick, F.text, ~F.text.in_(MENU_BUTTONS), ~F.text.startswith("/"))
    async def find_nick(message: Message, state: FSMContext, bot: Bot):
        query = message.text.strip()[:40]
        results = store.search(query)
        if not results:
            await message.answer(
                f"Не нашёл «{query}». Проверь, как ник написан в комментариях, и напиши ещё раз.\n"
                f"Если тебя ещё нет в лагере, нажми «{BTN_JOIN}».")
            return
        await state.clear()
        top, score = results[0]
        strong = score >= 0.95 and (len(results) == 1 or results[1][1] < 0.95)
        if strong:
            await send_passport(message.chat.id, top, message.from_user.id, bot)
            return
        rows = [[InlineKeyboardButton(
            text=f"{r.nick} · {r.camp_name} · {r.address}", callback_data=f"pick:{r.id}")]
            for r, _ in results]
        rows.append([InlineKeyboardButton(text="Меня тут нет", callback_data="notme")])
        await message.answer("Нашёл похожие ники. Какой твой?",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    @router.callback_query(F.data.startswith("pick:"))
    async def pick(cb: CallbackQuery, bot: Bot):
        res = store.get(int(cb.data.split(":")[1]))
        await cb.answer()
        if not res:
            await cb.message.answer("Этого жителя уже нет в таблице.")
            return
        await send_passport(cb.message.chat.id, res, cb.from_user.id, bot)

    @router.callback_query(F.data == "notme")
    async def notme(cb: CallbackQuery):
        await cb.answer()
        await cb.message.answer(f"Тогда нажми «{BTN_JOIN}», и штаб запишет тебя в лагерь.")

    @router.callback_query(F.data.startswith("me:"))
    async def its_me(cb: CallbackQuery):
        try:
            res = store.link_tg(int(cb.data.split(":")[1]), cb.from_user.id)
        except ValueError as e:
            await cb.answer(str(e), show_alert=True)
            return
        await cb.answer("Готово")
        await cb.message.answer(
            f"Запомнил: ты {res.nick}, {res.address}. Теперь «{BTN_DAY}» покажет твой день.\n"
            f"Telegram привязан только к нику и больше ни для чего не используется. "
            f"Отвязать можно кнопкой «{BTN_DELETE}».")

    # ------------------------------------------------------------ мой день и битва

    @router.message(StateFilter("*"), F.text == BTN_DAY)
    async def my_day(message: Message, state: FSMContext):
        await state.clear()
        res = store.by_tg(message.from_user.id)
        if not res:
            await message.answer(
                f"Я пока не знаю, кто ты. Нажми «{BTN_FIND}», найди свой ник и нажми «Это я».")
            return
        await message.answer(core.my_day_text(store, res, today()))

    @router.callback_query(F.data.startswith("day:"))
    async def day_cb(cb: CallbackQuery):
        res = store.get(int(cb.data.split(":")[1]))
        await cb.answer()
        if res:
            await cb.message.answer(core.my_day_text(store, res, today()))

    @router.message(StateFilter("*"), F.text == BTN_BATTLE)
    async def battle(message: Message, state: FSMContext):
        await state.clear()
        await message.answer(core.battle_text(store))

    # ------------------------------------------------------------ стать жителем

    @router.message(StateFilter("*"), F.text == BTN_JOIN)
    async def join_start(message: Message, state: FSMContext):
        await state.clear()
        mine = store.by_tg(message.from_user.id)
        if mine:
            await message.answer(f"Ты уже житель: {mine.nick}, {mine.address}. Паспорт — «{BTN_FIND}».")
            return
        if store.pending_application(message.from_user.id):
            await message.answer("Твоя заявка уже ждёт подтверждения штаба. Как только примут, я напишу.")
            return
        rows = [[InlineKeyboardButton(text=f"{v['name']} — {v['where']}", callback_data=f"camp:{k}")]
                for k, v in core.CAMPS.items()]
        await message.answer("В каком лагере ты подписан?",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    @router.callback_query(F.data.startswith("camp:"))
    async def join_camp(cb: CallbackQuery, state: FSMContext):
        camp = cb.data.split(":")[1]
        if camp not in core.CAMPS:
            await cb.answer()
            return
        await state.set_state(Join.nick)
        await state.update_data(camp=camp)
        await cb.answer()
        where = core.CAMPS[camp]["where"]
        await cb.message.answer(f"Напиши ник, под которым ты пишешь комментарии в {where}.\n{PRIVACY}")

    @router.message(Join.nick, F.text, ~F.text.in_(MENU_BUTTONS), ~F.text.startswith("/"))
    async def join_nick(message: Message, state: FSMContext, bot: Bot):
        data = await state.get_data()
        camp = data.get("camp")
        try:
            app_id = store.create_application(message.from_user.id, camp, message.text, now())
        except ValueError as e:
            await message.answer(f"{e}\nНапиши другой ник или нажми кнопку в меню.")
            return
        await state.clear()
        nick = message.text.strip()
        district = store.district_for_day(camp, today())
        await message.answer(
            f"Заявка ушла в штаб: {nick}, лагерь {core.CAMPS[camp]['name']}.\n"
            f"Как только её подтвердят, я пришлю паспорт с адресом.")
        similar = [f"{r.nick} ({r.camp_name}, {r.address})" for r, _ in store.search(nick, 3)]
        text = (f"Заявка №{app_id}\nНик: {nick}\nЛагерь: {core.CAMPS[camp]['name']}\n"
                f"Если принять сегодня: {core.district_name(camp, district)}")
        if similar:
            text += "\nПохожие ники уже в таблице: " + "; ".join(similar)
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Принять", callback_data=f"app_ok:{app_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"app_no:{app_id}"),
        ]])
        for admin in cfg.admin_ids:
            try:
                await bot.send_message(admin, text, reply_markup=kb)
            except Exception:  # админ ещё не нажал /start у бота
                log.warning("Не удалось написать админу %s", admin)

    @router.callback_query(F.data.startswith("app_ok:"))
    async def app_ok(cb: CallbackQuery, bot: Bot):
        if not is_admin(cb.from_user.id):
            await cb.answer("Это кнопка штаба.", show_alert=True)
            return
        app_id = int(cb.data.split(":")[1])
        app = store.get_application(app_id)
        try:
            res = store.approve_application(app_id, today())
        except ValueError as e:
            await cb.answer(str(e), show_alert=True)
            return
        await cb.answer("Принято")
        await cb.message.edit_text(f"{cb.message.text}\n\n✅ Принят: {res.address}")
        intro = (f"Штаб принял тебя в лагерь {res.camp_name}! Ты в районе {res.district_name}. "
                 f"В ближайшей серии ты придёшь к воротам. Нашивку района получишь на субботнем Смотре.")
        try:
            await send_passport(app["tg_id"], res, app["tg_id"], bot, intro=intro)
        except Exception:
            log.warning("Не удалось отправить паспорт %s", app["tg_id"])

    @router.callback_query(F.data.startswith("app_no:"))
    async def app_no(cb: CallbackQuery, bot: Bot):
        if not is_admin(cb.from_user.id):
            await cb.answer("Это кнопка штаба.", show_alert=True)
            return
        try:
            app = store.reject_application(int(cb.data.split(":")[1]))
        except ValueError as e:
            await cb.answer(str(e), show_alert=True)
            return
        await cb.answer("Отклонено")
        await cb.message.edit_text(f"{cb.message.text}\n\n❌ Отклонено")
        try:
            await bot.send_message(
                app["tg_id"],
                f"Штаб не принял ник «{app['nick']}». Так бывает, если ник с ошибкой, похож на чужой "
                f"или нарушает правила штаба. Нажми «{BTN_JOIN}» и попробуй ник из своих комментариев.")
        except Exception:
            log.warning("Не удалось написать %s", app["tg_id"])

    # ------------------------------------------------------------ удалить меня

    @router.message(StateFilter("*"), F.text == BTN_DELETE)
    async def delete_start(message: Message, state: FSMContext):
        await state.clear()
        res = store.by_tg(message.from_user.id)
        if not res:
            await message.answer(
                f"Твой Telegram ни к какому нику не привязан, в штабе о тебе ничего не хранится.\n"
                f"Если хочешь убрать свой ник с карты: «{BTN_FIND}» → «Это я» → «{BTN_DELETE}».")
            return
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Удалить меня из таблицы", callback_data="del_yes")],
            [InlineKeyboardButton(text="Только отвязать Telegram", callback_data="del_unlink")],
            [InlineKeyboardButton(text="Отмена", callback_data="del_no")],
        ])
        await message.answer(f"Ты {res.nick}, {res.address}. Что сделать?", reply_markup=kb)

    @router.callback_query(F.data == "del_no")
    async def del_no(cb: CallbackQuery):
        await cb.answer("Оставил как есть")
        await cb.message.edit_reply_markup(reply_markup=None)

    @router.callback_query(F.data == "del_unlink")
    async def del_unlink(cb: CallbackQuery):
        store.unlink_tg(cb.from_user.id)
        await cb.answer("Отвязал")
        await cb.message.edit_text("Telegram отвязан. Ник остался в лагере.")

    @router.callback_query(F.data == "del_yes")
    async def del_yes(cb: CallbackQuery, bot: Bot):
        res = store.by_tg(cb.from_user.id)
        status, del_id = store.request_delete(cb.from_user.id, now())
        await cb.answer()
        if status == "deleted":
            await cb.message.edit_text("Готово: тебя больше нет в таблице штаба.")
        elif status == "requested":
            await cb.message.edit_text(
                "Запрос ушёл в штаб. Ник был записан до бота, поэтому его убирает штаб: обычно в тот же день.")
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delok:{del_id}"),
                InlineKeyboardButton(text="Оставить", callback_data=f"delkeep:{del_id}"),
            ]])
            for admin in cfg.admin_ids:
                try:
                    await bot.send_message(
                        admin, f"Просят удалить: {res.nick} ({res.camp_name}, {res.address})", reply_markup=kb)
                except Exception:
                    log.warning("Не удалось написать админу %s", admin)
        else:
            await cb.message.edit_text("Тебя уже нет в таблице.")

    @router.callback_query(F.data.startswith("delok:") | F.data.startswith("delkeep:"))
    async def del_resolve(cb: CallbackQuery, bot: Bot):
        if not is_admin(cb.from_user.id):
            await cb.answer("Это кнопка штаба.", show_alert=True)
            return
        action, del_id = cb.data.split(":")
        try:
            d = store.resolve_deletion(int(del_id), approve=(action == "delok"))
        except ValueError as e:
            await cb.answer(str(e), show_alert=True)
            return
        await cb.answer("Готово")
        await cb.message.edit_text(cb.message.text + ("\n\n🗑 Удалено" if action == "delok" else "\n\nОставлено"))
        if action == "delok":
            try:
                await bot.send_message(d["tg_id"], "Штаб убрал тебя из таблицы. Если передумаешь, просто запишись снова.")
            except Exception:
                pass

    # ------------------------------------------------------------ команды штаба

    admin = Router()
    admin.message.filter(F.from_user.id.in_(cfg.admin_ids))

    @admin.message(Command("admin"))
    async def admin_help(message: Message):
        await message.answer(ADMIN_HELP)

    @admin.message(Command("zayavki"))
    async def zayavki(message: Message):
        apps = store.pending_applications()
        if not apps:
            await message.answer("Заявок нет.")
            return
        for app in apps[:20]:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Принять", callback_data=f"app_ok:{app['id']}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"app_no:{app['id']}"),
            ]])
            await message.answer(
                f"Заявка №{app['id']}\nНик: {app['nick']}\nЛагерь: {core.CAMPS[app['camp']]['name']}",
                reply_markup=kb)

    @admin.message(Command("stats"))
    async def stats(message: Message):
        lines = []
        for c, n in store.count_by_camp().items():
            per = store.count_by_district(c)
            parts = ", ".join(f"{core.district_name(c, d)} {per[d]}" for d in core.DISTRICTS)
            lines.append(f"{core.CAMPS[c]['name']}: {n} в таблице ({parts})")
        lines.append(f"Заявок ждут: {len(store.pending_applications())}")
        await message.answer("\n".join(lines))

    @admin.message(Command("schet"))
    async def schet(message: Message, command: CommandObject):
        nums = (command.args or "").split()
        if len(nums) != 3 or not all(n.isdigit() for n in nums):
            await message.answer("Так: /schet 61 173 0 (Север, Юг, Плотина)")
            return
        store.set_setting("subscribers", dict(zip(core.CAMP_ORDER, map(int, nums))))
        await message.answer(core.battle_text(store))

    @admin.message(Command("rayon"))
    async def rayon(message: Message, command: CommandObject):
        store.set_setting("district_of_week", (command.args or "").strip() or None)
        await message.answer(core.battle_text(store))

    @admin.message(Command("naryad"))
    async def naryad(message: Message, command: CommandObject):
        args = (command.args or "").strip()
        if args.lower() == "сброс":
            store.set_setting("duty", {})
            await message.answer("Наряды очищены.")
            return
        parts = args.split()
        pre_to_camp = {v["pre"]: k for k, v in core.CAMPS.items()}
        try:
            pre, district = parts[0].upper().split("-")
            camp = pre_to_camp[pre]
            assert district in core.DISTRICTS
            squads = sorted({int(x) for x in parts[1].split(",")})
        except Exception:
            await message.answer("Так: /naryad С-МС 1,3 (лагерь-район и номера звеньев)")
            return
        duty = store.get_setting("duty", {})
        duty[f"{camp}-{district}"] = squads
        store.set_setting("duty", duty)
        await message.answer(f"Наряд: {core.CAMPS[camp]['name']}, {core.district_name(camp, district)}, "
                             f"звено {', '.join(map(str, squads))}.")

    @admin.message(Command("zadanie"))
    async def zadanie(message: Message, command: CommandObject):
        parts = (command.args or "").split(maxsplit=1)
        if len(parts) != 2 or parts[0].upper() not in core.DISTRICTS:
            await message.answer("Так: /zadanie МС текст задания")
            return
        tasks = store.get_setting("tasks", {})
        tasks[parts[0].upper()] = parts[1]
        store.set_setting("tasks", tasks)
        await message.answer("Задание района записано.")

    async def set_field(message: Message, command: CommandObject, field: str, example: str):
        if not command.args or "=" not in command.args:
            await message.answer(f"Так: /{command.command} {example}")
            return
        nick, value = (s.strip() for s in command.args.split("=", 1))
        res, err = find_one(nick)
        if not res:
            await message.answer(err)
            return
        if field == "rank_override" and value.lower() == "авто":
            value = None
        res = store.update_field(res.id, field, value or None)
        await message.answer(f"Готово: {res.nick}, {res.address}.")

    @admin.message(Command("rol"))
    async def rol(message: Message, command: CommandObject):
        await set_field(message, command, "role", "ник = снайпер")

    @admin.message(Command("rang"))
    async def rang(message: Message, command: CommandObject):
        await set_field(message, command, "rank_override", "ник = командир звена")

    @admin.message(Command("kadr"))
    async def kadr(message: Message, command: CommandObject):
        await set_field(message, command, "last_shown", "ник = серия 19")

    @admin.message(Command("zayavka"))
    async def zayavka(message: Message, command: CommandObject):
        await set_field(message, command, "requests", "ник = вторая вышка")

    @admin.message(Command("perevod"))
    async def perevod(message: Message, command: CommandObject):
        if not command.args or "=" not in command.args:
            await message.answer("Так: /perevod ник = РЗ")
            return
        nick, district = (s.strip() for s in command.args.split("=", 1))
        res, err = find_one(nick)
        if not res:
            await message.answer(err)
            return
        try:
            res = store.move_resident(res.id, district.upper())
        except ValueError as e:
            await message.answer(str(e))
            return
        await message.answer(f"Переведён: {res.nick} → {res.address} ({res.district_name}).")

    @admin.message(Command("udalit"))
    async def udalit(message: Message, command: CommandObject):
        res, err = find_one(command.args or "")
        if not res:
            await message.answer(err)
            return
        store.delete_resident(res.id)
        await message.answer(f"Удалён: {res.nick} ({res.address}).")

    @admin.message(Command("export"))
    async def export(message: Message):
        data = store.export_csv(today()).encode("utf-8-sig")
        await message.answer_document(BufferedInputFile(data, filename=f"zhiteli-{today()}.csv"))

    # ------------------------------------------------------------ всё остальное

    rest = Router()

    @rest.message()
    async def fallback(message: Message):
        await message.answer("Нажми кнопку внизу.", reply_markup=main_kb())

    router.include_router(admin)
    router.include_router(rest)  # последним: сначала кнопки и команды штаба
    return router


def make_dispatcher(store: core.Store, cfg: Config, now: Callable[[], datetime]) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(build_router(store, cfg, now))
    if cfg.moderation:
        dp.include_router(build_moderation_router(cfg.admin_ids, cfg.moderate_chat_id))
    return dp


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    store = core.Store(cfg.db_path)
    if store.is_empty() and cfg.seed_path.exists():
        n = store.seed_from_map_json(cfg.seed_path)
        log.info("Залил %s жителей из %s", n, cfg.seed_path.name)
    tz = ZoneInfo(cfg.tz)
    bot = Bot(cfg.bot_token, default=DefaultBotProperties())
    dp = make_dispatcher(store, cfg, lambda: datetime.now(tz))
    me = await bot.get_me()
    log.info("Бот @%s запущен", me.username)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


def run() -> None:
    asyncio.run(main())
