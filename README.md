# vless-datrix

DatrixVPN: поднимает **VLESS + Reality** (Xray-core) на чистой **Ubuntu 24.04** одной командой.
Сервер маскирует трафик под обычный HTTPS к крупному сайту, поэтому его трудно заблокировать.

## Быстрый старт

На новом сервере под root:

```bash
curl -fsSL https://raw.githubusercontent.com/brocker96/vless-datrix/main/datrix-vless.sh -o datrix-vless.sh
bash datrix-vless.sh install
```

> Если репозиторий приватный, скопируй файл со своего компьютера:
> `scp datrix-vless.sh root@IP:/root/` и запусти `bash /root/datrix-vless.sh install`.

В конце скрипт покажет **QR-код и ссылку `vless://…`**. Отсканируй её в клиенте, и всё.

Что делает `install`:
1. Ставит пакеты и **официальный Xray** (установщик XTLS, systemd-сервис).
2. Генерирует ключи Reality (x25519), shortId и UUID первого пользователя.
3. Пишет конфиг, проверяет его (`xray run -test`) и запускает сервис.
4. Включает **TCP BBR** и открывает порт в UFW, если он включён.
5. Кладёт себя в `/usr/local/bin/datrix-vless` для дальнейшего управления.

Повторный `install` безопасен: ключи и пользователи сохраняются, старые ссылки продолжают работать.
Чтобы сгенерировать всё заново, используй `install --reset` (старые ссылки перестанут работать).

## Флаги установки

| Флаг | По умолчанию | Что это |
|------|--------------|---------|
| `--port N` | `443` | Порт сервера |
| `--sni host` | `www.microsoft.com` | Сайт для маскировки (нужны TLS 1.3 + HTTP/2) |
| `--addr host` | автоопределение IP | Что подставить в ссылку (IP или домен) |
| `--location имя` | hostname | Подпись в клиенте, например `NL-1` |
| `--client имя` | `main` | Имя первого пользователя |
| `--reset` | | Сгенерировать новые ключи |

Пример: `bash datrix-vless.sh install --location NL-1 --client me`

## Управление

```bash
datrix-vless add masha      # новый пользователь: своя ссылка и QR
datrix-vless list           # кто есть
datrix-vless show masha     # снова показать ссылку и QR
datrix-vless remove masha   # отключить пользователя
datrix-vless status         # работает ли сервис, логи
datrix-vless update         # обновить Xray
datrix-vless uninstall      # удалить всё
```

Ссылки и QR (PNG) лежат в `/etc/datrix-vless/clients/`.

## Клиенты

- **Android:** v2rayNG, Hiddify
- **iPhone:** Streisand, V2Box, Hiddify (в российском App Store часть из них может быть недоступна)
- **Windows / macOS / Linux:** Hiddify, v2rayN, Nekoray

Добавляется через «Импорт из буфера» или скан QR.

## Если не подключается

1. `datrix-vless status`: сервис должен быть `active (running)`.
2. Проверь **файрвол в панели провайдера**: TCP-порт (443) должен быть открыт.
3. Попробуй другой SNI: `bash datrix-vless.sh install --sni www.apple.com`
   (или `dl.google.com`, `www.samsung.com`). Пользователи сохранятся, но в клиенте
   ссылку нужно будет обновить: `datrix-vless show`.
4. Порт 443 занят (nginx и т.п.)? Ставь `--port 8443`.

## Новая локация

Арендуешь ещё один сервер, запускаешь там ту же команду с `--location DE-1`, и у тебя вторая локация.
Каждый сервер независимый, у каждого свои ссылки.

## Безопасность

- `/etc/datrix-vless/server.env` содержит приватный ключ Reality. Никому его не отправляй.
- BitTorrent через сервер заблокирован, чтобы провайдер не получал жалоб за пиратство.

## Telegram-бот (продажа подписок)

В папке [`bot/`](bot/README.md) лежит свой бот: пробный период, оплата звёздами с автопродлением, выдача ключей и админка.
Ставится на тот же сервер одной командой, подробности в [bot/README.md](bot/README.md).
