"""Команды админа. Работают только для ADMIN_IDS."""
from __future__ import annotations

import asyncio
import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from .. import texts
from ..config import Settings
from ..db import DAY, now
from ..service import Service

log = logging.getLogger(__name__)

HELP = (
    "👑 <b>Админка</b>\n\n"
    "/stats — статистика\n"
    "/user &lt;id|@ник&gt; — карточка пользователя\n"
    "/grant &lt;id|@ник&gt; &lt;дни&gt; — добавить дни (минус — убрать)\n"
    "/god &lt;id|@ник&gt; [off] — безлимит навсегда\n"
    "/ban &lt;id|@ник&gt; · /unban &lt;id|@ник&gt;\n"
    "/resetkey &lt;id|@ник&gt; — выдать новый ключ (старый перестанет работать)\n"
    "/refund &lt;charge_id&gt; — вернуть звёзды\n"
    "/broadcast &lt;текст&gt; — рассылка всем\n"
    "/sync — синхронизировать Xray вручную\n\n"
    "Пользователь появляется в базе после /start в боте."
)


def build_router(settings: Settings) -> Router:
    router = Router(name="admin")
    router.message.filter(F.from_user.id.in_(settings.admin_ids))

    async def target(message: Message, command: CommandObject, service: Service):
        arg = (command.args or "").split()
        if not arg:
            await message.answer("Укажи ID или @ник. Список команд: /admin")
            return None, []
        user = await service.db.find_user(arg[0])
        if user is None:
            await message.answer("Не нашёл. Человек должен сначала нажать /start в боте.")
        return user, arg[1:]

    async def card(user, service: Service) -> str:
        pays = await service.db.user_payments(user.tg_id)
        lines = [
            f"<b>{escape(user.display)}</b> · <code>{user.tg_id}</code>",
            texts.status(user, settings),
            f"Пробный: {'был' if user.trial_used else 'нет'} · с нами с {texts.fmt_date(user.created_at, settings)}",
        ]
        if pays:
            lines.append("\nПоследние оплаты:")
            for p in pays:
                lines.append(
                    f"• {texts.fmt_date(p.created_at, settings)} {p.plan} {p.stars}⭐"
                    f"{' ↩️возврат' if p.refunded else ''}\n  <code>{p.charge_id}</code>"
                )
        return "\n".join(lines)

    @router.message(Command("admin"))
    async def admin_help(message: Message) -> None:
        await message.answer(HELP)

    @router.message(Command("stats"))
    async def stats(message: Message, service: Service) -> None:
        users = await service.db.all_users()
        active = [u for u in users if u.is_active()]
        payers = await service.db.payer_ids()
        paying = [u for u in active if u.tg_id in payers and not u.is_god]
        subs = sum(1 for u in users if u.sub_charge_id)
        new_24h = sum(1 for u in users if u.created_at > now() - DAY)
        cnt_all, stars_all = await service.db.payment_stats()
        cnt_30, stars_30 = await service.db.payment_stats(now() - 30 * DAY)
        await message.answer(
            "📊 <b>Статистика</b>\n\n"
            f"Пользователей: <b>{len(users)}</b> (+{new_24h} за сутки)\n"
            f"Активных: <b>{len(active)}</b>, из них платящих {len(paying)}\n"
            f"Автопродлений: {subs}\n\n"
            f"За 30 дней: {cnt_30} оплат, <b>{stars_30} ⭐</b>\n"
            f"Всего: {cnt_all} оплат, {stars_all} ⭐"
        )

    @router.message(Command("user"))
    async def user_info(message: Message, command: CommandObject, service: Service) -> None:
        user, _ = await target(message, command, service)
        if user:
            await message.answer(await card(user, service))

    @router.message(Command("grant"))
    async def grant(message: Message, command: CommandObject, service: Service, bot: Bot) -> None:
        user, rest = await target(message, command, service)
        if not user:
            return
        if not rest or not rest[0].lstrip("-").isdigit():
            await message.answer("Формат: /grant &lt;id|@ник&gt; &lt;дни&gt;")
            return
        days = int(rest[0])
        user = await service.grant_days(user.tg_id, days)
        await message.answer(f"Готово.\n\n{await card(user, service)}")
        if days > 0:
            try:
                await bot.send_message(user.tg_id, f"🎁 Тебе начислено {texts.days_word(days)}!\n\n{texts.status(user, settings)}")
            except TelegramAPIError:
                pass

    @router.message(Command("god"))
    async def god(message: Message, command: CommandObject, service: Service, bot: Bot) -> None:
        user, rest = await target(message, command, service)
        if not user:
            return
        on = not (rest and rest[0].lower() in {"off", "0", "нет"})
        user = await service.set_flag(user.tg_id, is_god=int(on))
        await message.answer(f"{'👑 Выдан' if on else 'Снят'} безлимит: {escape(user.display)}")
        if on:
            try:
                await bot.send_message(user.tg_id, "👑 Тебе выдан безлимитный доступ навсегда. Ключ — в «🔑 Мой VPN».")
            except TelegramAPIError:
                pass

    @router.message(Command("ban", "unban"))
    async def ban(message: Message, command: CommandObject, service: Service) -> None:
        user, _ = await target(message, command, service)
        if not user:
            return
        if user.tg_id in settings.admin_ids:
            await message.answer("Админа забанить нельзя 🙂")
            return
        banned = command.command == "ban"
        user = await service.set_flag(user.tg_id, banned=int(banned))
        await message.answer(f"{'🚫 Заблокирован' if banned else '✅ Разблокирован'}: {escape(user.display)}")

    @router.message(Command("resetkey"))
    async def resetkey(message: Message, command: CommandObject, service: Service) -> None:
        user, _ = await target(message, command, service)
        if user:
            user = await service.reset_key(user.tg_id)
            await message.answer(f"🔑 Новый ключ выдан {escape(user.display)}. Пусть заново откроет «Мой VPN».")

    @router.message(Command("refund"))
    async def refund(message: Message, command: CommandObject, service: Service, bot: Bot) -> None:
        charge_id = (command.args or "").strip()
        payment = await service.db.get_payment(charge_id) if charge_id else None
        if payment is None:
            await message.answer("Формат: /refund &lt;charge_id&gt; (смотри в /user)")
            return
        if payment.refunded:
            await message.answer("Этот платёж уже возвращён.")
            return
        try:
            await bot.refund_star_payment(user_id=payment.tg_id, telegram_payment_charge_id=charge_id)
        except TelegramAPIError as e:
            await message.answer(f"Telegram не дал вернуть: {escape(str(e))}")
            return
        user = await service.refund(payment)
        await message.answer(f"↩️ Вернул {payment.stars}⭐.\n\n{await card(user, service)}")

    @router.message(Command("broadcast"))
    async def broadcast(message: Message, command: CommandObject, service: Service, bot: Bot) -> None:
        text = (command.args or "").strip()
        if not text:
            await message.answer("Формат: /broadcast &lt;текст&gt; (можно HTML-разметку)")
            return
        users = [u for u in await service.db.all_users() if not u.banned]
        await message.answer(f"📣 Рассылаю {len(users)} пользователям…")
        ok = fail = 0
        for u in users:
            try:
                await bot.send_message(u.tg_id, text)
                ok += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                try:
                    await bot.send_message(u.tg_id, text)
                    ok += 1
                except TelegramAPIError:
                    fail += 1
            except TelegramAPIError:
                fail += 1
            await asyncio.sleep(0.05)  # лимит Telegram ~30 сообщений/сек
        await message.answer(f"Готово: доставлено {ok}, не доставлено {fail}.")

    @router.message(Command("sync"))
    async def sync(message: Message, service: Service) -> None:
        try:
            added, removed = await service.sync()
        except Exception as e:
            await message.answer(f"Ошибка: <code>{escape(str(e))[:3000]}</code>")
            return
        await message.answer(f"Xray синхронизирован: +{added} −{removed}")

    return router
