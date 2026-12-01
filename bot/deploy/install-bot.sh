#!/usr/bin/env bash
# Установка / обновление Telegram-бота DatrixVPN на сервере, где уже стоит datrix-vless.
#   bash install-bot.sh            — установить или обновить
#   BRANCH=main bash install-bot.sh
set -Eeuo pipefail

REPO="${REPO:-https://github.com/brocker96/vless-datrix.git}"
BRANCH="${BRANCH:-main}"
APP=/opt/datrix-bot
SRC="$APP/src"
VENV="$APP/venv"
ENV_FILE=/etc/datrix-bot.env
DATA=/var/lib/datrix-bot
UNIT=/etc/systemd/system/datrix-bot.service

info() { printf '\e[32m==>\e[0m %s\n' "$*"; }
die()  { printf '\e[31m[x]\e[0m %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Запусти от root"
[[ -r /etc/datrix-vless/server.env ]] || die "Сначала подними VPN: bash datrix-vless.sh install"

info "Ставлю python3-venv и git…"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y -qq python3-venv git >/dev/null

info "Забираю код ($BRANCH)…"
if [[ -d "$SRC/.git" ]]; then
  git -C "$SRC" fetch -q --depth 1 origin "$BRANCH"
  git -C "$SRC" reset -q --hard FETCH_HEAD
else
  rm -rf "$SRC"
  git clone -q --depth 1 -b "$BRANCH" "$REPO" "$SRC"
fi

info "Ставлю зависимости…"
[[ -x "$VENV/bin/python" ]] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$SRC/bot/requirements.txt"

if [[ ! -f "$ENV_FILE" ]]; then
  echo
  echo "Создай бота у @BotFather (/newbot) и скопируй токен."
  read -r -p "Токен бота: " token </dev/tty
  echo "Свой Telegram ID можно узнать у @userinfobot. Несколько админов — через запятую."
  read -r -p "ID админов: " admins </dev/tty
  read -r -p "Название сервиса [DatrixVPN]: " brand </dev/tty
  read -r -p "Ник поддержки без @ (можно пусто): " support </dev/tty
  umask 077
  cat >"$ENV_FILE" <<EOF
BOT_TOKEN=$token
ADMIN_IDS=$admins
BRAND=${brand:-DatrixVPN}
SUPPORT=$support
# Цены в звёздах (0 — скрыть тариф)
PRICE_MONTH=99
PRICE_QUARTER=269
PRICE_YEAR=899
TRIAL_DAYS=3
TZ_DISPLAY=Europe/Moscow
DB_PATH=$DATA/bot.db
EOF
  info "Настройки сохранены в $ENV_FILE (поменять: nano $ENV_FILE && systemctl restart datrix-bot)"
fi

install -d -m 700 "$DATA"

# Бот работает от root: ему нужно править конфиг Xray и перезапускать его.
# Остальную систему закрываем от записи.
cat >"$UNIT" <<EOF
[Unit]
Description=DatrixVPN Telegram bot
After=network-online.target xray.service
Wants=network-online.target

[Service]
EnvironmentFile=$ENV_FILE
WorkingDirectory=$SRC/bot
ExecStart=$VENV/bin/python -m datrix_bot
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA /usr/local/etc/xray
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable -q datrix-bot
systemctl restart datrix-bot
sleep 3
if systemctl is-active --quiet datrix-bot; then
  info "Бот запущен! Открой его в Telegram и нажми /start, админка — /admin"
  echo "Логи: journalctl -u datrix-bot -f"
else
  journalctl -u datrix-bot -n 30 --no-pager
  die "Бот не запустился — пришли логи выше"
fi
