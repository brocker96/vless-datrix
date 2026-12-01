"""Настройки бота. Всё берётся из переменных окружения (файл /etc/datrix-bot.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Telegram поддерживает подписки за звёзды только с периодом ровно 30 дней.
SUBSCRIPTION_PERIOD = 30 * 24 * 3600


@dataclass(frozen=True)
class Plan:
    code: str
    title: str
    days: int
    stars: int
    recurring: bool = False


def read_env_file(path: Path) -> dict[str, str]:
    """Читает простой KEY='value' файл (как /etc/datrix-vless/server.env)."""
    data: dict[str, str] = {}
    try:
        text = path.read_text()
    except FileNotFoundError:
        return data
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip().strip("'\"")
    return data


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_ids: frozenset[int]
    brand: str
    support: str
    timezone: str
    db_path: Path
    trial_days: int
    plans: tuple[Plan, ...]
    xray_bin: str
    xray_config: Path
    xray_api: str
    inbound_tag: str
    server_env: Path

    def plan(self, code: str) -> Plan | None:
        return next((p for p in self.plans if p.code == code), None)


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def load_settings() -> Settings:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN не задан — пропиши его в /etc/datrix-bot.env")
    admins = frozenset(
        int(x) for x in os.environ.get("ADMIN_IDS", "").replace(",", " ").split() if x
    )
    plans = (
        Plan("month", "1 месяц · автопродление", 30, _int("PRICE_MONTH", 99), recurring=True),
        Plan("quarter", "3 месяца", 90, _int("PRICE_QUARTER", 269)),
        Plan("year", "12 месяцев", 365, _int("PRICE_YEAR", 899)),
    )
    return Settings(
        bot_token=token,
        admin_ids=admins,
        brand=os.environ.get("BRAND", "DatrixVPN"),
        support=os.environ.get("SUPPORT", "").lstrip("@"),
        timezone=os.environ.get("TZ_DISPLAY", "Europe/Moscow"),
        db_path=Path(os.environ.get("DB_PATH", "/var/lib/datrix-bot/bot.db")),
        trial_days=_int("TRIAL_DAYS", 3),
        plans=tuple(p for p in plans if p.stars > 0),
        xray_bin=os.environ.get("XRAY_BIN", "/usr/local/bin/xray"),
        xray_config=Path(os.environ.get("XRAY_CONFIG", "/usr/local/etc/xray/config.json")),
        xray_api=os.environ.get("XRAY_API", "127.0.0.1:10085"),
        inbound_tag=os.environ.get("XRAY_INBOUND_TAG", "vless-reality"),
        server_env=Path(os.environ.get("SERVER_ENV", "/etc/datrix-vless/server.env")),
    )
