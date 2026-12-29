#!/usr/bin/env bash
# Установка бота штаба на сервер Ubuntu одной командой.
# Запуск (в консоли сервера под root):
#   curl -fsSL <адрес этого файла> | bash
# или, если папка бота уже на сервере:
#   bash setup.sh
# Повторный запуск обновляет код и перезапускает бота, токен не спрашивает.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/schubert180202/shtab-bot.git}"
APP_DIR=/opt/telegram-shtab-bot
APP_USER=shtab

if [ "$(id -u)" -ne 0 ]; then
  echo "Запусти от root: sudo bash setup.sh"
  exit 1
fi

echo "== 1/5 Ставлю Python и git"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip git >/dev/null

echo "== 2/5 Кладу код бота в $APP_DIR"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/shtab_bot/bot.py" ] && [ "$SRC_DIR" != "$APP_DIR" ]; then
  mkdir -p "$APP_DIR"
  cp -r "$SRC_DIR"/. "$APP_DIR"/
elif [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi

echo "== 3/5 Ставлю библиотеки бота"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "== 4/5 Настройки"
if [ ! -f "$APP_DIR/.env" ]; then
  echo
  echo "Твой числовой id в Telegram (напиши /start боту @userinfobot, он пришлёт число):"
  read -r ADMIN_ID </dev/tty
  echo "Вставь токен бота из чата с @BotFather и нажми Enter."
  echo "(Символы на экране не появятся, так и должно быть.)"
  read -rs BOT_TOKEN </dev/tty
  echo
  case "$BOT_TOKEN" in
    *:*) ;;
    *) echo "Это не похоже на токен: в нём должно быть двоеточие. Запусти setup.sh ещё раз."; exit 1 ;;
  esac
  umask 077
  cat > "$APP_DIR/.env" <<EOF
BOT_TOKEN=$BOT_TOKEN
ADMIN_ID=$ADMIN_ID
MAP_URL=https://schubert180202.github.io/shtab-karta/
CHANNEL_URL=https://t.me/posledniy_lager
EOF
  unset BOT_TOKEN
fi
mkdir -p "$APP_DIR/data"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"

echo "== 5/5 Включаю автозапуск"
cat > /etc/systemd/system/shtab-bot.service <<EOF
[Unit]
Description=Telegram-бот штаба «Последний лагерь»
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python -m shtab_bot
Restart=always
RestartSec=5
User=$APP_USER

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable shtab-bot >/dev/null 2>&1
systemctl restart shtab-bot
sleep 4
if systemctl is-active --quiet shtab-bot; then
  echo
  echo "Готово: бот работает и сам запустится после перезагрузки сервера."
  echo "Открой t.me/shtab_lagerey_bot и нажми «Запустить»."
else
  echo
  echo "Бот не запустился. Последние строки журнала:"
  journalctl -u shtab-bot -n 20 --no-pager
fi
