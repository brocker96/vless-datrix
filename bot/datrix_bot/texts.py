"""Все тексты бота в одном месте — меняй под свой стиль."""
from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .config import Plan, Settings
from .db import User
from .service import EXPIRED, REMIND_1D, REMIND_3D


def days_word(n: int) -> str:
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} дня"
    return f"{n} дней"


def fmt_date(ts: int, s: Settings) -> str:
    try:
        tz = ZoneInfo(s.timezone)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.fromtimestamp(ts, tz).strftime("%d.%m.%Y %H:%M")


def status(user: User, s: Settings) -> str:
    if user.banned:
        return "🚫 Доступ заблокирован"
    if user.is_god:
        return "👑 <b>Безлимит навсегда</b>"
    if user.is_active():
        line = f"✅ Активна до <b>{fmt_date(user.expires_at, s)}</b>"
        if user.sub_charge_id:
            line += "\n🔁 Автопродление включено"
        return line
    if user.expires_at:
        return "⛔ Подписка закончилась"
    return "Подписки пока нет"


def welcome(user: User, s: Settings) -> str:
    name = escape(user.first_name or "друг")
    text = (
        f"Привет, {name}! 👋\n\n"
        f"<b>{escape(s.brand)}</b> — быстрый VPN, который работает там, где другие блокируют.\n"
        "Без логов, без рекламы, на любых устройствах.\n\n"
        f"{status(user, s)}"
    )
    if not user.trial_used and not user.expires_at and not user.is_god:
        text += f"\n\n🎁 Попробуй бесплатно {days_word(s.trial_days)} — без оплаты."
    return text


def my_vpn(user: User, links: list[tuple[str, str]], s: Settings) -> str:
    parts = [status(user, s), ""]
    for i, (title, link) in enumerate(links):
        icon = "🔑" if i == 0 else "🛟"
        parts.append(f"{icon} <b>{escape(title)}</b> (нажми, чтобы скопировать):\n<code>{escape(link)}</code>\n")
    if len(links) > 1:
        parts.append("Добавь в приложение <b>оба</b> ключа. Если основной грузит и зависает — переключись на запасной.")
    parts.append("Как подключить — кнопка ниже 👇")
    return "\n".join(parts)


NO_ACCESS = "У тебя пока нет активной подписки 🙁\nОформи её — и ключ сразу появится здесь."


def plans(s: Settings) -> str:
    lines = ["💳 <b>Выбери тариф</b>\n"]
    for p in s.plans:
        lines.append(f"• {escape(p.title)} — <b>{p.stars} ⭐</b>")
    lines.append(
        "\nОплата звёздами Telegram. Звёзды можно купить прямо в Telegram."
        "\nСрок добавляется к текущей подписке — ничего не сгорит."
    )
    return "\n".join(lines)


def invoice_description(plan: Plan, s: Settings) -> str:
    if plan.recurring:
        return f"Доступ к {s.brand} на 30 дней. Продлевается автоматически, отменить можно в любой момент."
    return f"Доступ к {s.brand} на {days_word(plan.days)}."


def paid(user: User, plan: Plan, s: Settings, renewal: bool) -> str:
    head = "🔁 Подписка продлена!" if renewal else "🎉 Оплата прошла, спасибо!"
    return f"{head}\n\n{status(user, s)}\n\nКлюч — в разделе «🔑 Мой VPN»."


def trial_started(user: User, s: Settings) -> str:
    return f"🎁 Пробный период активирован!\n\n{status(user, s)}"


def reminder(stage: int, user: User, s: Settings) -> str:
    if stage == REMIND_3D:
        return f"⏳ Подписка закончится через 3 дня ({fmt_date(user.expires_at, s)}). Продли, чтобы не остаться без VPN."
    if stage == REMIND_1D:
        return f"⚠️ Подписка закончится завтра ({fmt_date(user.expires_at, s)}). Продли её заранее 🙏"
    if stage == EXPIRED:
        return "⛔ Подписка закончилась, VPN отключён. Продли — и всё снова заработает с тем же ключом."
    return ""


HOWTO = (
    "📲 <b>Как подключиться</b>\n\n"
    "<b>1. Поставь приложение:</b>\n"
    "• Android — <a href=\"https://play.google.com/store/apps/details?id=app.hiddify.com\">Hiddify</a>"
    " или <a href=\"https://github.com/2dust/v2rayNG/releases\">v2rayNG</a>\n"
    "• iPhone — Streisand, V2Box или Hiddify (в App Store)\n"
    "• Windows / macOS — <a href=\"https://github.com/hiddify/hiddify-app/releases\">Hiddify</a>\n\n"
    "<b>2.</b> В боте открой «🔑 Мой VPN» и скопируй ключ (или покажи QR).\n"
    "<b>3.</b> В приложении нажми «+» → «Импорт из буфера обмена» (или сканируй QR).\n"
    "<b>4.</b> Нажми кнопку подключения. Готово 🚀\n\n"
    "Не работает? Напиши в поддержку — поможем."
)

TERMS = (
    "📄 <b>Условия</b>\n\n"
    "• Подписка даёт доступ к VPN на оплаченный срок.\n"
    "• Запрещено использовать сервис для спама, атак, торрентов и всего незаконного — за это блокируем без возврата.\n"
    "• Автопродление можно отменить в любой момент в «🔑 Мой VPN» или в настройках Telegram.\n"
    "• Если VPN не работал по нашей вине — вернём звёзды через /paysupport."
)


def paysupport(s: Settings) -> str:
    contact = f"@{escape(s.support)}" if s.support else "администратору этого бота"
    return f"💬 По вопросам оплаты и возвратов пиши {contact}. Укажи дату оплаты — разберёмся."


BANNED = "🚫 Доступ к сервису заблокирован."
