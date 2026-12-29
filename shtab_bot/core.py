"""Логика бота «Паспорт выжившего» без Telegram: таблица жителей, поиск,
запись новичков, адреса, ранги, «Мой день» и Битва лагерей.

Всё здесь можно проверить тестами без токена бота.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from .badwords import contains_bad_word

# ---------------------------------------------------------------- справочники

CAMPS = {
    "N": {"name": "Север", "pre": "С", "color": "#3b7ddd", "where": "YouTube"},
    "S": {"name": "Юг", "pre": "Ю", "color": "#e5792b", "where": "Instagram"},
    "P": {"name": "Плотина", "pre": "П", "color": "#23a560", "where": "ТикТок"},
}
CAMP_ORDER = ["N", "S", "P"]

# Коды районов одинаковые для всех лагерей, у Плотины свои названия.
DISTRICTS = ["СТ", "МС", "ЛЗ", "КС", "РЗ"]
DISTRICT_NAMES = {
    "СТ": "Стена",
    "МС": "Мастерская",
    "ЛЗ": "Лазарет",
    "КС": "Кухня и склад",
    "РЗ": "Разведка",
}
PLOTINA_NAMES = {"СТ": "Дамба", "МС": "Турбинный зал"}

# День недели района: 0 = понедельник.
DISTRICT_DAY = {"СТ": 0, "МС": 1, "ЛЗ": 2, "КС": 3, "РЗ": 4}
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
WEEKDAYS_ACC = ["в понедельник", "во вторник", "в среду", "в четверг", "в пятницу", "в субботу", "в воскресенье"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
              "августа", "сентября", "октября", "ноября", "декабря"]

# Базовая роль района, если житель сам не выбрал.
BASE_ROLE = {"СТ": "часовой", "МС": "механик", "ЛЗ": "санитар", "КС": "кладовщик", "РЗ": "разведчик"}

# Задания районов в штабе по умолчанию (админ меняет командой /zadanie).
DEFAULT_TASKS = {
    "СТ": "Карта и наряды недели. Вопрос Стене: как держим оборону?",
    "МС": "Заявки на постройки: что построить или починить. Автор заявки стоит рядом, пока её собирают.",
    "ЛЗ": "Как лечим раненых и где берём лекарства.",
    "КС": "Еда и патроны. Каждый лайк под серией = патрон на складе.",
    "РЗ": "Куда идём на вылазку и что передаём по рации.",
}

SQUAD_SIZE = 10
NICK_MIN, NICK_MAX = 2, 24


def district_name(camp: str, district: str) -> str:
    if camp == "P" and district in PLOTINA_NAMES:
        return PLOTINA_NAMES[district]
    return DISTRICT_NAMES[district]


def address_code(camp: str, district: str, squad: int, place: int) -> str:
    return f"{CAMPS[camp]['pre']}-{district}-{squad}-{place:02d}"


def human_date(d: date) -> str:
    return f"{d.day} {MONTHS_GEN[d.month - 1]}"


def plural(n: int, one: str, few: str, many: str) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return few
    return many


# ---------------------------------------------------------------- ники

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c",
    "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "iu",
    "я": "ia",
}


def nick_key(nick: str) -> str:
    """Ключ для точного совпадения: регистр, ё/е, пробелы и знаки не важны."""
    s = unicodedata.normalize("NFKC", nick).lower().replace("ё", "е")
    return re.sub(r"[\W_]+", "", s)


def nick_skeleton(nick: str) -> str:
    """Звучание ника латиницей без цифр: «Почи» и «Pocji_47» дают pochi / pochi."""
    s = nick_key(nick)
    s = "".join(_TRANSLIT.get(ch, ch) for ch in s)
    s = re.sub(r"\d+", "", s)
    # частые варианты написания одного звука
    for a, b in (("cj", "ch"), ("tsch", "ch"), ("tch", "ch"), ("ck", "k"), ("ph", "f"),
                 ("w", "v"), ("x", "ks"), ("q", "k"), ("kh", "h"), ("j", "i"), ("y", "i")):
        s = s.replace(a, b)
    s = re.sub(r"c(?!h)", "k", s)
    s = re.sub(r"(.)\1+", r"\1", s)  # двойные буквы в одну
    return s


_PHONE_RE = re.compile(r"(?:\d[\s\-()]*){7,}")
_LINK_RE = re.compile(r"(https?://|www\.|t\.me|\.ru\b|\.com\b|\.kg\b|@)", re.I)


def validate_nick(nick: str) -> Optional[str]:
    """Возвращает текст ошибки или None, если ник подходит."""
    nick = nick.strip()
    if len(nick) < NICK_MIN:
        return "Ник слишком короткий. Нужно хотя бы 2 знака."
    if len(nick) > NICK_MAX:
        return f"Ник слишком длинный. Не больше {NICK_MAX} знаков."
    if "\n" in nick:
        return "Ник пишется одной строкой."
    if not nick_key(nick):
        return "В нике должны быть буквы или цифры."
    if _PHONE_RE.search(nick):
        return "Похоже на номер телефона. В штабе только ник, без личных данных."
    if _LINK_RE.search(nick):
        return "Ссылки и @ в нике нельзя. Напиши просто ник из комментариев."
    if contains_bad_word(nick):
        return "Такой ник штаб не примет. Выбери другой, без мата и оскорблений."
    return None


# ---------------------------------------------------------------- ранги и даты

def next_saturday_after(d: date) -> date:
    """Ближайшая суббота строго после дня прихода: день Смотра новеньких."""
    days = (5 - d.weekday()) % 7
    return d + timedelta(days=days or 7)


def compute_rank(arrived_on: Optional[date], rank_override: Optional[str], today: date) -> str:
    if rank_override:
        return rank_override
    if arrived_on is None:  # жители, которые были до запуска бота
        return "житель"
    if today < next_saturday_after(arrived_on):
        return "новенький"
    days = (today - arrived_on).days
    if days >= 30:
        return "ветеран"
    if days >= 14:
        return "бывалый"
    return "житель"


def next_weekday(today: date, weekday: int) -> date:
    return today + timedelta(days=(weekday - today.weekday()) % 7)


# ---------------------------------------------------------------- база

SCHEMA = """
CREATE TABLE IF NOT EXISTS residents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nick TEXT NOT NULL,
    nick_key TEXT NOT NULL,
    camp TEXT NOT NULL,
    district TEXT NOT NULL,
    squad INTEGER NOT NULL,
    place INTEGER NOT NULL,
    role TEXT,
    rank_override TEXT,
    arrived_on TEXT,
    tg_id INTEGER,
    created_by_tg INTEGER,
    last_shown TEXT,
    requests TEXT,
    UNIQUE (camp, nick_key),
    UNIQUE (camp, district, squad, place)
);
CREATE UNIQUE INDEX IF NOT EXISTS residents_tg ON residents(tg_id) WHERE tg_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    camp TEXT NOT NULL,
    nick TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    resident_id INTEGER
);
CREATE TABLE IF NOT EXISTS deletions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    resident_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass
class Resident:
    id: int
    nick: str
    camp: str
    district: str
    squad: int
    place: int
    role: Optional[str]
    rank_override: Optional[str]
    arrived_on: Optional[date]
    tg_id: Optional[int]
    created_by_tg: Optional[int]
    last_shown: Optional[str]
    requests: Optional[str]

    @property
    def address(self) -> str:
        return address_code(self.camp, self.district, self.squad, self.place)

    @property
    def camp_name(self) -> str:
        return CAMPS[self.camp]["name"]

    @property
    def district_name(self) -> str:
        return district_name(self.camp, self.district)

    @property
    def role_or_base(self) -> str:
        return self.role or BASE_ROLE[self.district]


def _row_to_resident(r: sqlite3.Row) -> Resident:
    return Resident(
        id=r["id"], nick=r["nick"], camp=r["camp"], district=r["district"],
        squad=r["squad"], place=r["place"], role=r["role"], rank_override=r["rank_override"],
        arrived_on=date.fromisoformat(r["arrived_on"]) if r["arrived_on"] else None,
        tg_id=r["tg_id"], created_by_tg=r["created_by_tg"], last_shown=r["last_shown"],
        requests=r["requests"],
    )


class Store:
    """Таблица жителей в SQLite. Один файл, бэкап = копия файла."""

    def __init__(self, path: str | Path = ":memory:"):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------- настройки

    def get_setting(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self.conn.commit()

    # ---------- начальные данные

    def is_empty(self) -> bool:
        return self.conn.execute("SELECT COUNT(*) FROM residents").fetchone()[0] == 0

    def seed_from_map_json(self, path: str | Path) -> int:
        """Заливает ники из residents.json карты недели (место = порядок в списке)."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        added = 0
        for camp, districts in data.get("people", {}).items():
            for district, nicks in districts.items():
                for i, nick in enumerate(nicks):
                    squad, place = divmod(i, SQUAD_SIZE)
                    self._insert(nick, camp, district, squad + 1, place + 1, arrived_on=None)
                    added += 1
        counts = {c: (v.get("count") or 0) for c, v in data.get("camps", {}).items()}
        if counts and self.get_setting("subscribers") is None:
            self.set_setting("subscribers", counts)
        self.conn.commit()
        return added

    def _insert(self, nick, camp, district, squad, place, arrived_on, tg_id=None,
                created_by_tg=None, role=None) -> int:
        cur = self.conn.execute(
            "INSERT INTO residents(nick, nick_key, camp, district, squad, place, role, arrived_on, "
            "tg_id, created_by_tg) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (nick.strip(), nick_key(nick), camp, district, squad, place, role,
             arrived_on.isoformat() if arrived_on else None, tg_id, created_by_tg),
        )
        return cur.lastrowid

    # ---------- чтение

    def get(self, resident_id: int) -> Optional[Resident]:
        r = self.conn.execute("SELECT * FROM residents WHERE id = ?", (resident_id,)).fetchone()
        return _row_to_resident(r) if r else None

    def by_tg(self, tg_id: int) -> Optional[Resident]:
        r = self.conn.execute("SELECT * FROM residents WHERE tg_id = ?", (tg_id,)).fetchone()
        return _row_to_resident(r) if r else None

    def by_nick_exact(self, nick: str, camp: Optional[str] = None) -> list[Resident]:
        q, args = "SELECT * FROM residents WHERE nick_key = ?", [nick_key(nick)]
        if camp:
            q += " AND camp = ?"
            args.append(camp)
        return [_row_to_resident(r) for r in self.conn.execute(q, args)]

    def all(self) -> list[Resident]:
        return [_row_to_resident(r) for r in self.conn.execute(
            "SELECT * FROM residents ORDER BY camp, district, squad, place")]

    def number_of(self, res: Resident) -> int:
        """Номер жителя в лагере = порядок записи."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM residents WHERE camp = ? AND id <= ?", (res.camp, res.id)
        ).fetchone()[0]

    def count_by_camp(self) -> dict[str, int]:
        out = {c: 0 for c in CAMP_ORDER}
        for r in self.conn.execute("SELECT camp, COUNT(*) n FROM residents GROUP BY camp"):
            out[r["camp"]] = r["n"]
        return out

    def count_by_district(self, camp: str) -> dict[str, int]:
        out = {d: 0 for d in DISTRICTS}
        for r in self.conn.execute(
                "SELECT district, COUNT(*) n FROM residents WHERE camp = ? GROUP BY district", (camp,)):
            out[r["district"]] = r["n"]
        return out

    # ---------- поиск

    def search(self, query: str, limit: int = 5, threshold: float = 0.62) -> list[tuple[Resident, float]]:
        key, skel = nick_key(query), nick_skeleton(query)
        if not key:
            return []
        scored = []
        for res in self.all():
            rk, rs = nick_key(res.nick), nick_skeleton(res.nick)
            if rk == key:
                score = 1.0
            else:
                score = max(
                    difflib.SequenceMatcher(None, key, rk).ratio(),
                    difflib.SequenceMatcher(None, skel, rs).ratio() if skel and rs else 0.0,
                )
                if skel and rs and skel == rs:
                    score = max(score, 0.95)
                elif len(skel) >= 3 and rs.startswith(skel):
                    score = max(score, 0.85)
            if score >= threshold:
                scored.append((res, round(score, 3)))
        scored.sort(key=lambda t: (-t[1], t[0].nick.lower()))
        return scored[:limit]

    # ---------- запись новичка

    def district_for_day(self, camp: str, today: date) -> str:
        """Район дня; в субботу и воскресенье самый маленький район лагеря."""
        wd = today.weekday()
        for d, day in DISTRICT_DAY.items():
            if day == wd:
                return d
        counts = self.count_by_district(camp)
        return min(DISTRICTS, key=lambda d: (counts[d], DISTRICTS.index(d)))

    def next_slot(self, camp: str, district: str) -> tuple[int, int]:
        """Первое свободное место в звене по порядку (звено по 10)."""
        taken: dict[int, set[int]] = {}
        for r in self.conn.execute(
                "SELECT squad, place FROM residents WHERE camp = ? AND district = ?", (camp, district)):
            taken.setdefault(r["squad"], set()).add(r["place"])
        squad = 1
        while True:
            free = [p for p in range(1, SQUAD_SIZE + 1) if p not in taken.get(squad, set())]
            if free:
                return squad, free[0]
            squad += 1

    def nick_taken(self, nick: str, camp: str) -> bool:
        return bool(self.by_nick_exact(nick, camp))

    def pending_application(self, tg_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM applications WHERE tg_id = ? AND status = 'pending'", (tg_id,)
        ).fetchone()

    def create_application(self, tg_id: int, camp: str, nick: str, now: datetime) -> int:
        nick = nick.strip()
        err = validate_nick(nick)
        if err:
            raise ValueError(err)
        if camp not in CAMPS:
            raise ValueError("Такого лагеря нет.")
        if self.nick_taken(nick, camp):
            raise ValueError("Такой ник в этом лагере уже есть. Нажми «Найти себя» или выбери другой.")
        if self.pending_application(tg_id):
            raise ValueError("Твоя заявка уже ждёт подтверждения штаба.")
        cur = self.conn.execute(
            "INSERT INTO applications(tg_id, camp, nick, created_at) VALUES(?,?,?,?)",
            (tg_id, camp, nick, now.isoformat(timespec="seconds")),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_application(self, app_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()

    def pending_applications(self) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT * FROM applications WHERE status = 'pending' ORDER BY id"))

    def approve_application(self, app_id: int, today: date) -> Resident:
        app = self.get_application(app_id)
        if not app or app["status"] != "pending":
            raise ValueError("Заявка уже разобрана.")
        if self.nick_taken(app["nick"], app["camp"]):
            self.conn.execute("UPDATE applications SET status = 'duplicate' WHERE id = ?", (app_id,))
            self.conn.commit()
            raise ValueError("Пока заявка ждала, такой ник уже появился в лагере.")
        district = self.district_for_day(app["camp"], today)
        squad, place = self.next_slot(app["camp"], district)
        # Telegram привязываем, только если у человека ещё нет паспорта
        link = None if self.by_tg(app["tg_id"]) else app["tg_id"]
        rid = self._insert(app["nick"], app["camp"], district, squad, place, arrived_on=today,
                           tg_id=link, created_by_tg=app["tg_id"])
        self.conn.execute(
            "UPDATE applications SET status = 'approved', resident_id = ? WHERE id = ?", (rid, app_id))
        self.conn.commit()
        return self.get(rid)

    def reject_application(self, app_id: int) -> sqlite3.Row:
        app = self.get_application(app_id)
        if not app or app["status"] != "pending":
            raise ValueError("Заявка уже разобрана.")
        self.conn.execute("UPDATE applications SET status = 'rejected' WHERE id = ?", (app_id,))
        self.conn.commit()
        return app

    # ---------- привязка и удаление

    def link_tg(self, resident_id: int, tg_id: int) -> Resident:
        """Кнопка «Это я». Ник, привязанный к другому аккаунту, не перехватывается."""
        res = self.get(resident_id)
        if not res:
            raise ValueError("Такого жителя уже нет.")
        if res.tg_id == tg_id:
            return res
        if res.tg_id is not None:
            raise ValueError("Этот ник уже привязан к другому аккаунту. Если это ошибка, напиши в обсуждении штаба.")
        self.conn.execute("UPDATE residents SET tg_id = NULL WHERE tg_id = ?", (tg_id,))
        self.conn.execute("UPDATE residents SET tg_id = ? WHERE id = ?", (tg_id, resident_id))
        self.conn.commit()
        return self.get(resident_id)

    def unlink_tg(self, tg_id: int) -> None:
        self.conn.execute("UPDATE residents SET tg_id = NULL WHERE tg_id = ?", (tg_id,))
        self.conn.commit()

    def request_delete(self, tg_id: int, now: datetime) -> tuple[str, Optional[int]]:
        """«Удалить меня». Свою запись из бота удаляем сразу, остальные через штаб.

        Возвращает ('deleted', None), ('requested', id заявки) или ('none', None).
        """
        res = self.by_tg(tg_id)
        if not res:
            return "none", None
        if res.created_by_tg == tg_id:
            self.delete_resident(res.id)
            return "deleted", None
        existing = self.conn.execute(
            "SELECT id FROM deletions WHERE resident_id = ? AND status = 'pending'", (res.id,)).fetchone()
        if existing:
            return "requested", existing["id"]
        cur = self.conn.execute(
            "INSERT INTO deletions(tg_id, resident_id, created_at) VALUES(?,?,?)",
            (tg_id, res.id, now.isoformat(timespec="seconds")))
        self.conn.commit()
        return "requested", cur.lastrowid

    def get_deletion(self, del_id: int) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM deletions WHERE id = ?", (del_id,)).fetchone()

    def resolve_deletion(self, del_id: int, approve: bool) -> sqlite3.Row:
        d = self.get_deletion(del_id)
        if not d or d["status"] != "pending":
            raise ValueError("Запрос уже разобран.")
        if approve:
            self.delete_resident(d["resident_id"])
        self.conn.execute("UPDATE deletions SET status = ? WHERE id = ?",
                          ("done" if approve else "kept", del_id))
        self.conn.commit()
        return d

    def delete_resident(self, resident_id: int) -> None:
        self.conn.execute("DELETE FROM residents WHERE id = ?", (resident_id,))
        self.conn.commit()

    # ---------- правки штаба

    def update_field(self, resident_id: int, field: str, value: Optional[str]) -> Resident:
        if field not in {"role", "rank_override", "last_shown", "requests"}:
            raise ValueError("Это поле так не меняется.")
        self.conn.execute(f"UPDATE residents SET {field} = ? WHERE id = ?", (value, resident_id))
        self.conn.commit()
        return self.get(resident_id)

    def move_resident(self, resident_id: int, district: str) -> Resident:
        """Перевод в другой район: следующее свободное место там."""
        res = self.get(resident_id)
        if not res or district not in DISTRICTS:
            raise ValueError("Нет такого жителя или района.")
        squad, place = self.next_slot(res.camp, district)
        self.conn.execute("UPDATE residents SET district = ?, squad = ?, place = ? WHERE id = ?",
                          (district, squad, place, resident_id))
        self.conn.commit()
        return self.get(resident_id)

    def export_csv(self, today: date) -> str:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["номер", "ник", "лагерь", "адрес", "район", "звено", "место", "роль", "ранг",
                    "в лагере с", "последний раз в кадре", "заявки", "привязан Telegram"])
        for r in self.all():
            w.writerow([self.number_of(r), r.nick, r.camp_name, r.address, r.district_name, r.squad,
                        r.place, r.role_or_base, compute_rank(r.arrived_on, r.rank_override, today),
                        r.arrived_on.isoformat() if r.arrived_on else "", r.last_shown or "",
                        r.requests or "", "да" if r.tg_id else ""])
        return buf.getvalue()


# ---------------------------------------------------------------- карточки

def passport_fields(store: Store, res: Resident, today: date) -> dict:
    """Поля паспорта, как в системе жителей."""
    rank = compute_rank(res.arrived_on, res.rank_override, today)
    if res.arrived_on:
        day_n = (today - res.arrived_on).days + 1
        since = f"{human_date(res.arrived_on)}, день {day_n}"
    else:
        since = "с первых серий"
    return {
        "nick": res.nick,
        "number": store.number_of(res),
        "camp": res.camp,
        "camp_name": res.camp_name,
        "color": CAMPS[res.camp]["color"],
        "address": res.address,
        "address_long": f"{res.district_name}, звено {res.squad}, место {res.place}",
        "role_rank": f"{res.role_or_base}, {rank}",
        "rank": rank,
        "since": since,
        "my_day": WEEKDAYS[DISTRICT_DAY[res.district]],
        "last_shown": res.last_shown or "скоро",
        "requests": res.requests or "—",
    }


def passport_caption(f: dict) -> str:
    return (
        f"Паспорт выжившего · лагерь {f['camp_name']}\n"
        f"Ник: {f['nick']} · № {f['number']}\n"
        f"Адрес: {f['address']} ({f['address_long']})\n"
        f"Роль и ранг: {f['role_rank']}\n"
        f"В лагере: {f['since']}\n"
        f"Мой день в серии: {f['my_day']}"
    )


def my_day_text(store: Store, res: Resident, today: date) -> str:
    wd = DISTRICT_DAY[res.district]
    nxt = next_weekday(today, wd)
    when = "сегодня" if nxt == today else f"{WEEKDAYS_ACC[wd]}, {human_date(nxt)}"
    duty = store.get_setting("duty", {}).get(f"{res.camp}-{res.district}")
    tasks = store.get_setting("tasks", {})
    task = tasks.get(res.district) or DEFAULT_TASKS[res.district]
    lines = [
        f"{res.nick}, твой район — {res.district_name} ({res.address}).",
        f"Твой день в серии: {when}. В этот день район дежурит: ты в сцене или в титрах.",
    ]
    if duty:
        mine = "твоё звено дежурит" if res.squad in duty else "твоё звено в титрах"
        lines.append(f"На этой неделе в сцене звено {', '.join(map(str, duty))}: {mine}.")
    else:
        lines.append("Какие звенья в сцене, штаб пишет в понедельник в нарядах недели.")
    lines.append(f"Задание района в штабе: {task}")
    if compute_rank(res.arrived_on, res.rank_override, today) == "новенький":
        smotr = next_saturday_after(res.arrived_on)
        lines.append(f"Ты новенький: нашивку района получишь на Смотре в субботу, {human_date(smotr)}.")
    return "\n".join(lines)


def battle_text(store: Store) -> str:
    subs = store.get_setting("subscribers", {}) or {}
    in_bot = store.count_by_camp()
    rows = []
    for c in CAMP_ORDER:
        n = subs.get(c) or 0
        line = f"{CAMPS[c]['name']} ({CAMPS[c]['where']}): {n} {plural(n, 'житель', 'жителя', 'жителей')}"
        if not n and c == "P":
            line = f"{CAMPS[c]['name']} ({CAMPS[c]['where']}): ждёт первых жителей"
        rows.append((n, line, in_bot[c]))
    leader = max(rows, key=lambda t: t[0])
    out = ["Битва лагерей", ""]
    out += [f"{line} · в штабе {nb}" for _, line, nb in rows]
    if leader[0]:
        out += ["", f"Впереди {leader[1].split(' (')[0]}."]
    rn = store.get_setting("district_of_week")
    out += ["", f"Район недели: {rn}" if rn else "Район недели объявим в воскресной Сводке мира."]
    return "\n".join(out)
