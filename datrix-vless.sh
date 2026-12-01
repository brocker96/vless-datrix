#!/usr/bin/env bash
# =============================================================================
#  datrix-vless — развёртывание VLESS + Reality (Xray) на Ubuntu 24.04
#
#  Быстрый старт (на свежем сервере, под root):
#     bash datrix-vless.sh install
#
#  Потом управление:
#     datrix-vless add <имя>      — новый пользователь (ссылка + QR)
#     datrix-vless remove <имя>   — удалить пользователя
#     datrix-vless list           — список пользователей
#     datrix-vless show <имя>     — снова показать ссылку и QR
#     datrix-vless status         — состояние сервиса
#     datrix-vless update         — обновить Xray
#     datrix-vless uninstall      — удалить всё
# =============================================================================
set -Eeuo pipefail

# ----------------------------- настройки ------------------------------------
# Любую можно переопределить переменной окружения или флагом install.
# Запоминаем, что задано явно — при переустановке это важнее сохранённого.
EXPL_PORT="${PORT:-}"; EXPL_SNI="${SNI:-}"; EXPL_ADDR="${SERVER_ADDR:-}"; EXPL_LOC="${LOCATION:-}"
PORT="${PORT:-443}"
# Сайт, под который маскируется трафик (Reality). Должен поддерживать TLS 1.3 + HTTP/2.
SNI="${SNI:-www.microsoft.com}"
# Адрес сервера в ссылке (IP или домен). Пусто — определим автоматически.
SERVER_ADDR="${SERVER_ADDR:-}"
# Подпись локации в клиенте (например "NL-1", "DE-Hetzner").
LOCATION="${LOCATION:-$(hostname -s 2>/dev/null || echo vless)}"
# Имя первого пользователя.
FIRST_CLIENT="${FIRST_CLIENT:-main}"
# Откуда скачать сам скрипт, если его запустили через curl | bash.
SELF_URL="${SELF_URL:-https://raw.githubusercontent.com/brocker96/vless-datrix/main/datrix-vless.sh}"

XRAY_BIN="${XRAY_BIN:-/usr/local/bin/xray}"
XRAY_CONFIG="${XRAY_CONFIG:-/usr/local/etc/xray/config.json}"
STATE_DIR="${STATE_DIR:-/etc/datrix-vless}"
STATE_FILE="$STATE_DIR/server.env"
CLIENTS_DIR="$STATE_DIR/clients"
SELF_PATH=/usr/local/bin/datrix-vless

# ----------------------------- утилиты --------------------------------------
if [[ -t 1 ]]; then
  C_G=$'\e[32m'; C_Y=$'\e[33m'; C_R=$'\e[31m'; C_B=$'\e[1m'; C_0=$'\e[0m'
else
  C_G=''; C_Y=''; C_R=''; C_B=''; C_0=''
fi
info() { printf '%s==>%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%s[x]%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

trap 'die "Ошибка в строке $LINENO: $BASH_COMMAND"' ERR

need_root() { [[ $EUID -eq 0 ]] || die "Запусти от root (sudo -i или sudo bash ...)"; }

check_os() {
  [[ -r /etc/os-release ]] || die "Не могу определить ОС"
  # shellcheck disable=SC1091
  . /etc/os-release
  if [[ "${ID:-}" != "ubuntu" ]]; then
    warn "Скрипт рассчитан на Ubuntu, а тут ${PRETTY_NAME:-неизвестно}. Пробую всё равно."
  elif [[ "${VERSION_ID:-}" != "24.04" ]]; then
    warn "Проверено на Ubuntu 24.04, а тут $VERSION_ID. Скорее всего, сработает."
  fi
}

valid_name() {
  [[ "$1" =~ ^[A-Za-z0-9._-]{1,32}$ ]] || die "Имя '$1' некорректно: только латиница, цифры, . _ - (до 32 символов)"
}

urlencode() { jq -rn --arg s "$1" '$s|@uri'; }

load_state() {
  [[ -r "$STATE_FILE" ]] || die "Сервер ещё не установлен. Сначала: datrix-vless install"
  # shellcheck disable=SC1090
  . "$STATE_FILE"
}

save_state() {
  install -d -m 700 "$STATE_DIR" "$CLIENTS_DIR"
  umask 077
  cat >"$STATE_FILE" <<EOF
# datrix-vless state — НЕ публикуй этот файл
PORT='$PORT'
SNI='$SNI'
SERVER_ADDR='$SERVER_ADDR'
LOCATION='$LOCATION'
PRIVATE_KEY='$PRIVATE_KEY'
PUBLIC_KEY='$PUBLIC_KEY'
SHORT_ID='$SHORT_ID'
EOF
}

# ----------------------------- установка ------------------------------------
install_packages() {
  info "Ставлю пакеты (curl, jq, qrencode, unzip, openssl)…"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq curl jq qrencode unzip openssl ca-certificates iproute2 >/dev/null
}

install_xray() {
  info "Ставлю/обновляю Xray-core (официальный установщик XTLS)…"
  local tmp; tmp=$(mktemp)
  curl -fsSL https://github.com/XTLS/Xray-install/raw/main/install-release.sh -o "$tmp"
  bash "$tmp" install >/dev/null
  rm -f "$tmp"
  [[ -x "$XRAY_BIN" ]] || die "Xray не установился"
  info "Xray: $("$XRAY_BIN" version 2>/dev/null | sed -n 1p)"
}

gen_keys() {
  local out
  out=$("$XRAY_BIN" x25519)
  # Старые версии: "Private key: / Public key:", новые: "PrivateKey: / Password:"
  PRIVATE_KEY=$(awk -F': *' 'tolower($1) ~ /private/ {print $2; exit}' <<<"$out")
  PUBLIC_KEY=$(awk -F': *' 'tolower($1) ~ /public|password/ {print $2; exit}' <<<"$out")
  [[ -n "$PRIVATE_KEY" && -n "$PUBLIC_KEY" ]] || die "Не смог разобрать вывод 'xray x25519': $out"
  SHORT_ID=$(openssl rand -hex 8)
}

detect_ip() {
  local ip=''
  for u in https://api.ipify.org https://ifconfig.me https://icanhazip.com; do
    ip=$(curl -4 -fsS --max-time 5 "$u" 2>/dev/null | tr -d '[:space:]') || true
    [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] && { echo "$ip"; return; }
  done
  ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')
  [[ -n "$ip" ]] || die "Не смог определить IP. Укажи вручную: SERVER_ADDR=1.2.3.4"
  echo "$ip"
}

check_port_free() {
  if ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q .; then
    local who; who=$(ss -ltnpH "sport = :$PORT" | sed -n 's/.*users:(("\([^"]*\)".*/\1/p' | sed -n 1p)
    [[ "$who" == "xray" ]] && return 0
    warn "Порт $PORT уже кто-то слушает:"
    ss -ltnpH "sport = :$PORT" >&2 || true
    die "Порт $PORT занят (${who:-неизвестный процесс}). Останови его (например: systemctl disable --now ${who:-<сервис>}) или поставь другой порт: --port 8443"
  fi
}

# clients JSON (массив) -> полный конфиг Xray
build_config() {
  local clients_json="$1"
  jq -n \
    --argjson port "$PORT" \
    --arg sni "$SNI" \
    --arg priv "$PRIVATE_KEY" \
    --arg sid "$SHORT_ID" \
    --argjson clients "$clients_json" '
  {
    log: { loglevel: "warning" },
    # API на localhost: через него бот добавляет/удаляет людей без перезапуска
    api: { tag: "api", listen: "127.0.0.1:10085", services: ["HandlerService", "StatsService"] },
    stats: {},
    policy: { levels: { "0": { statsUserUplink: true, statsUserDownlink: true } } },
    inbounds: [{
      tag: "vless-reality",
      listen: "0.0.0.0",
      port: $port,
      protocol: "vless",
      settings: { clients: $clients, decryption: "none" },
      streamSettings: {
        network: "tcp",
        security: "reality",
        realitySettings: {
          show: false,
          dest: ($sni + ":443"),
          xver: 0,
          serverNames: [ $sni ],
          privateKey: $priv,
          shortIds: [ $sid ]
        }
      },
      sniffing: { enabled: true, destOverride: ["http", "tls", "quic"], routeOnly: true }
    }],
    outbounds: [
      { protocol: "freedom",   tag: "direct" },
      { protocol: "blackhole", tag: "block" }
    ],
    routing: {
      rules: [
        { type: "field", ip: ["geoip:private"],     outboundTag: "block" },
        { type: "field", protocol: ["bittorrent"],  outboundTag: "block" }
      ]
    }
  }'
}

current_clients() {
  if [[ -r "$XRAY_CONFIG" ]] && jq -e '.inbounds[0].settings.clients' "$XRAY_CONFIG" >/dev/null 2>&1; then
    jq -c '.inbounds[0].settings.clients' "$XRAY_CONFIG"
  else
    echo '[]'
  fi
}

apply_config() {
  local new="$1" tmp
  # Xray определяет формат по расширению — без .json он падает с "Failed to get format"
  tmp=$(mktemp --suffix=.json)
  printf '%s\n' "$new" >"$tmp"
  if ! "$XRAY_BIN" run -test -config "$tmp" >/dev/null 2>&1; then
    "$XRAY_BIN" run -test -config "$tmp" || true
    rm -f "$tmp"
    die "Xray забраковал конфиг, ничего не меняю"
  fi
  install -d "$(dirname "$XRAY_CONFIG")"
  [[ -f "$XRAY_CONFIG" ]] && cp -a "$XRAY_CONFIG" "$XRAY_CONFIG.bak"
  install -m 644 "$tmp" "$XRAY_CONFIG"   # xray работает от nobody, должен читать
  rm -f "$tmp"
  systemctl restart xray
  sleep 1
  systemctl is-active --quiet xray || { journalctl -u xray -n 30 --no-pager; die "Xray не запустился"; }
}

enable_bbr() {
  info "Включаю TCP BBR (быстрее на плохих каналах)…"
  cat >/etc/sysctl.d/99-datrix-vless.conf <<'EOF'
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
EOF
  sysctl --system >/dev/null 2>&1 || warn "sysctl не применился, не критично"
}

open_firewall() {
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    info "UFW активен — открываю $PORT/tcp"
    ufw allow "$PORT/tcp" >/dev/null
  fi
}

install_self() {
  if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
    [[ "$(readlink -f "${BASH_SOURCE[0]}")" == "$SELF_PATH" ]] || install -m 755 "${BASH_SOURCE[0]}" "$SELF_PATH"
  elif ! curl -fsSL "$SELF_URL" -o "$SELF_PATH" 2>/dev/null; then
    warn "Не смог сохранить скрипт в $SELF_PATH — команды add/list будут недоступны глобально"
    return
  fi
  chmod 755 "$SELF_PATH"
}

cmd_install() {
  local reset=0
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --port)     PORT="$2"; EXPL_PORT="$2"; shift 2 ;;
      --sni)      SNI="$2"; EXPL_SNI="$2"; shift 2 ;;
      --addr)     SERVER_ADDR="$2"; EXPL_ADDR="$2"; shift 2 ;;
      --location) LOCATION="$2"; EXPL_LOC="$2"; shift 2 ;;
      --client)   FIRST_CLIENT="$2"; shift 2 ;;
      --reset)    reset=1; shift ;;
      *) die "Неизвестный флаг: $1" ;;
    esac
  done
  if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then die "Плохой порт: $PORT"; fi

  need_root
  check_os
  install_packages
  install_xray

  local reused=0
  if [[ -r "$STATE_FILE" && $reset -eq 0 ]]; then
    # Повторная установка — сохраняем ключи и пользователей, ссылки не ломаются.
    # shellcheck disable=SC1090
    . "$STATE_FILE"
    # Явно заданные флаги/переменные важнее сохранённых
    [[ -n "$EXPL_PORT" ]] && PORT="$EXPL_PORT"
    [[ -n "$EXPL_SNI"  ]] && SNI="$EXPL_SNI"
    [[ -n "$EXPL_ADDR" ]] && SERVER_ADDR="$EXPL_ADDR"
    [[ -n "$EXPL_LOC"  ]] && LOCATION="$EXPL_LOC"
    reused=1
    info "Найдена прошлая установка — ключи и пользователи сохранены"
  else
    gen_keys
  fi

  check_port_free
  [[ -n "$SERVER_ADDR" ]] || SERVER_ADDR=$(detect_ip)
  save_state

  local clients
  clients=$( ((reused)) && current_clients || echo '[]')
  if [[ "$(jq 'length' <<<"$clients")" -eq 0 ]]; then
    valid_name "$FIRST_CLIENT"
    clients=$(jq -c --arg id "$("$XRAY_BIN" uuid)" --arg n "$FIRST_CLIENT" \
      '. + [{id: $id, email: $n, flow: "xtls-rprx-vision"}]' <<<"$clients")
  fi

  info "Пишу конфиг и запускаю Xray…"
  apply_config "$(build_config "$clients")"
  systemctl enable xray >/dev/null 2>&1 || true

  enable_bbr
  open_firewall
  install_self

  echo
  info "${C_B}Готово! Сервер: $SERVER_ADDR:$PORT, маскировка под $SNI${C_0}"
  warn "Если у провайдера есть внешний файрвол (панель управления) — открой там TCP $PORT."
  echo
  local n
  for n in $(jq -r '.[].email' <<<"$clients"); do show_client "$n"; done
  echo "Добавить ещё человека:  datrix-vless add <имя>"
}

# ----------------------------- пользователи ---------------------------------
client_link() {
  local name="$1" uuid
  uuid=$(jq -r --arg n "$name" '.inbounds[0].settings.clients[] | select(.email==$n) | .id' "$XRAY_CONFIG")
  [[ -n "$uuid" ]] || die "Нет пользователя '$name'"
  local host="$SERVER_ADDR"
  [[ "$host" == *:* ]] && host="[$host]"   # IPv6
  printf 'vless://%s@%s:%s?encryption=none&flow=xtls-rprx-vision&security=reality&sni=%s&fp=chrome&pbk=%s&sid=%s&type=tcp&headerType=none#%s\n' \
    "$uuid" "$host" "$PORT" "$SNI" "$PUBLIC_KEY" "$SHORT_ID" "$(urlencode "$LOCATION-$name")"
}

show_client() {
  local name="$1" link
  link=$(client_link "$name")
  install -d -m 700 "$CLIENTS_DIR"
  printf '%s\n' "$link" >"$CLIENTS_DIR/$name.txt"
  qrencode -o "$CLIENTS_DIR/$name.png" -s 8 "$link" 2>/dev/null || true
  echo "${C_B}── Пользователь: $name ──${C_0}"
  qrencode -t ansiutf8 "$link" 2>/dev/null || true
  echo "$link"
  echo "(сохранено в $CLIENTS_DIR/$name.txt и .png)"
  echo
}

cmd_add() {
  need_root; load_state
  local name="${1:-}"; [[ -n "$name" ]] || die "Укажи имя: datrix-vless add <имя>"
  valid_name "$name"
  local clients; clients=$(current_clients)
  jq -e --arg n "$name" 'any(.[]; .email==$n)' <<<"$clients" >/dev/null && die "'$name' уже есть. Показать: datrix-vless show $name"
  clients=$(jq -c --arg id "$("$XRAY_BIN" uuid)" --arg n "$name" \
    '. + [{id: $id, email: $n, flow: "xtls-rprx-vision"}]' <<<"$clients")
  apply_config "$(build_config "$clients")"
  info "Добавлен $name"
  show_client "$name"
}

cmd_remove() {
  need_root; load_state
  local name="${1:-}"; [[ -n "$name" ]] || die "Укажи имя: datrix-vless remove <имя>"
  local clients; clients=$(current_clients)
  jq -e --arg n "$name" 'any(.[]; .email==$n)' <<<"$clients" >/dev/null || die "Нет пользователя '$name'"
  clients=$(jq -c --arg n "$name" 'map(select(.email != $n))' <<<"$clients")
  apply_config "$(build_config "$clients")"
  rm -f "$CLIENTS_DIR/$name.txt" "$CLIENTS_DIR/$name.png"
  info "Удалён $name (его ссылка больше не работает)"
}

cmd_list() {
  load_state
  echo "Сервер $LOCATION — $SERVER_ADDR:$PORT (SNI $SNI)"
  jq -r '.inbounds[0].settings.clients[] | "  • \(.email)"' "$XRAY_CONFIG"
}

cmd_show() {
  load_state
  if [[ -n "${1:-}" ]]; then show_client "$1"; return; fi
  local n; for n in $(jq -r '.inbounds[0].settings.clients[].email' "$XRAY_CONFIG"); do show_client "$n"; done
}

cmd_status() {
  load_state
  systemctl --no-pager status xray 2>&1 | sed -n 1,5p || true
  echo
  echo "Слушает: $(ss -ltnH "sport = :$PORT" | awk 'NR==1 {print $4}')"
  echo "BBR: $(sysctl -n net.ipv4.tcp_congestion_control 2>/dev/null)"
  echo "Последние логи:"; journalctl -u xray -n 10 --no-pager 2>/dev/null || true
}

cmd_update() { need_root; install_xray; systemctl restart xray; info "Xray обновлён"; }

cmd_uninstall() {
  need_root
  read -r -p "Точно удалить Xray, конфиги и всех пользователей? [y/N] " a </dev/tty
  [[ "$a" =~ ^[Yy]$ ]] || { echo "Отмена"; return; }
  local tmp; tmp=$(mktemp)
  curl -fsSL https://github.com/XTLS/Xray-install/raw/main/install-release.sh -o "$tmp"
  bash "$tmp" remove --purge || true
  rm -f "$tmp" /etc/sysctl.d/99-datrix-vless.conf
  rm -rf "$STATE_DIR"
  rm -f "$SELF_PATH"
  info "Всё удалено"
}

usage() { sed -n '2,17p' "${BASH_SOURCE[0]:-$SELF_PATH}" 2>/dev/null | sed 's/^# \{0,1\}//' || echo "datrix-vless install|add|remove|list|show|status|update|uninstall"; }

main() {
  local cmd="${1:-help}"; shift || true
  case "$cmd" in
    install)   cmd_install "$@" ;;
    add)       cmd_add "$@" ;;
    remove|rm|del) cmd_remove "$@" ;;
    list|ls)   cmd_list ;;
    show)      cmd_show "$@" ;;
    status)    cmd_status ;;
    update)    cmd_update ;;
    uninstall) cmd_uninstall ;;
    help|-h|--help) usage ;;
    *) usage; exit 1 ;;
  esac
}

[[ -n "${DATRIX_NO_MAIN:-}" ]] || main "$@"
