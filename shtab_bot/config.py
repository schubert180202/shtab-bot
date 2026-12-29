"""Настройки берутся из переменных окружения или файла .env рядом с ботом.

BOT_TOKEN   — токен от @BotFather (обязательно, хранится только на сервере)
ADMIN_ID    — твой числовой id в Telegram, кто подтверждает заявки (обязательно)
MAP_URL     — адрес живой карты (https://...), появится кнопка «Открыть карту»
CHANNEL_URL — ссылка на канал штаба, по умолчанию https://t.me/posledniy_lager
DB_PATH     — файл базы, по умолчанию data/shtab.db
BOT_TZ      — часовой пояс дней недели, по умолчанию Asia/Bishkek
CHAT_ID     — id чата обсуждения для модерации (необязательно: без него бот
              модерирует любую группу, где он админ)
MODERATION  — off, чтобы выключить модерацию чата (по умолчанию включена)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class Config:
    bot_token: str
    admin_ids: set[int]
    map_url: str
    channel_url: str
    db_path: Path
    seed_path: Path
    tz: str
    moderate_chat_id: Optional[int] = None
    moderation: bool = True


def load_config() -> Config:
    _load_dotenv(ROOT / ".env")
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token or token.startswith("вставь"):
        raise SystemExit("Нет BOT_TOKEN. Впиши токен от @BotFather в файл .env (см. README.md).")
    admins = {int(x) for x in os.environ.get("ADMIN_ID", "").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}
    if not admins:
        raise SystemExit("Нет ADMIN_ID. Узнай свой id у @userinfobot и впиши в .env.")
    map_url = os.environ.get("MAP_URL", "").strip()
    if map_url and not map_url.startswith("https://"):
        raise SystemExit("MAP_URL должен начинаться с https:// — Telegram открывает карту только по https.")
    return Config(
        bot_token=token,
        admin_ids=admins,
        map_url=map_url,
        channel_url=os.environ.get("CHANNEL_URL", "https://t.me/posledniy_lager").strip(),
        db_path=Path(os.environ.get("DB_PATH", ROOT / "data" / "shtab.db")),
        seed_path=ROOT / "data" / "residents.json",
        tz=os.environ.get("BOT_TZ", "Asia/Bishkek"),
        moderate_chat_id=int(chat) if (chat := os.environ.get("CHAT_ID", "").strip()).lstrip("-").isdigit() else None,
        moderation=os.environ.get("MODERATION", "on").strip().lower() not in {"off", "0", "нет", "no"},
    )
