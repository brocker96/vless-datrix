"""Оплата звёздами Telegram (XTR). Месячный тариф — подписка с автопродлением."""
from __future__ import annotations

import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from .. import keyboards as kb
from .. import texts
from ..config import SUBSCRIPTION_PERIOD, Settings
from ..service import Service

log = logging.getLogger(__name__)
router = Router(name="payments")


@router.callback_query(F.data == "buy")
async def buy(cb: CallbackQuery, service: Service, settings: Settings) -> None:
    user, _ = await service.register(cb.from_user.id, cb.from_user.username, cb.from_user.first_name)
    if user.banned:
        await cb.answer(texts.BANNED, show_alert=True)
        return
    await cb.answer()
    await cb.message.answer(texts.plans(settings), reply_markup=kb.plans(settings))


@router.callback_query(F.data.startswith("buy:"))
async def buy_plan(cb: CallbackQuery, bot: Bot, service: Service, settings: Settings) -> None:
    plan = settings.plan(cb.data.split(":", 1)[1])
    if plan is None:
        await cb.answer("Этого тарифа больше нет", show_alert=True)
        return
    user, _ = await service.register(cb.from_user.id, cb.from_user.username, cb.from_user.first_name)
    if user.banned:
        await cb.answer(texts.BANNED, show_alert=True)
        return
    if plan.recurring and user.sub_charge_id and user.is_active():
        await cb.answer("Автопродление уже включено 🙂", show_alert=True)
        return

    title = f"{settings.brand}: {plan.title}"
    payload = f"{plan.code}:{user.tg_id}"
    prices = [LabeledPrice(label=plan.title, amount=plan.stars)]
    description = texts.invoice_description(plan, settings)
    await cb.answer()
    if plan.recurring:
        # Подписку можно оформить только по ссылке на счёт
        url = await bot.create_invoice_link(
            title=title, description=description, payload=payload,
            currency="XTR", prices=prices, subscription_period=SUBSCRIPTION_PERIOD,
        )
        await cb.message.answer(
            f"🔁 <b>{escape(plan.title)}</b>\n{escape(description)}",
            reply_markup=kb.pay_link(url, plan.stars),
        )
    else:
        await cb.message.answer_invoice(
            title=title, description=description, payload=payload,
            currency="XTR", prices=prices,
        )


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, service: Service, settings: Settings) -> None:
    code, _, uid = query.invoice_payload.partition(":")
    plan = settings.plan(code)
    user = await service.db.get_user(query.from_user.id)
    error = None
    if plan is None or query.currency != "XTR" or query.total_amount != plan.stars:
        error = "Тариф изменился — открой меню и выбери его заново."
    elif uid != str(query.from_user.id):
        error = "Этот счёт выставлен другому человеку. Открой бота и оплати свой."
    elif user and user.banned:
        error = "Доступ к сервису заблокирован."
    await query.answer(ok=error is None, error_message=error)


@router.message(F.successful_payment)
async def successful_payment(message: Message, bot: Bot, service: Service, settings: Settings) -> None:
    sp = message.successful_payment
    plan = settings.plan(sp.invoice_payload.split(":", 1)[0])
    tg = message.from_user
    if plan is None:
        log.error("Оплата с неизвестным тарифом: %s", sp.invoice_payload)
        await _notify_admins(
            bot, settings,
            f"⚠️ Оплата {sp.total_amount}⭐ от {tg.id} с неизвестным тарифом "
            f"<code>{escape(sp.invoice_payload)}</code>, charge <code>{sp.telegram_payment_charge_id}</code>. "
            "Начисли дни вручную: /grant",
        )
        await message.answer("Оплата получена! Администратор скоро активирует подписку 🙏")
        return

    user = await service.apply_payment(
        tg.id, sp.telegram_payment_charge_id, plan, sp.total_amount, bool(sp.is_recurring)
    )
    if user is None:
        return  # дубль, уже зачислено
    renewal = bool(sp.is_recurring) and not sp.is_first_recurring
    await message.answer(texts.paid(user, plan, settings, renewal), reply_markup=kb.main_menu(user, settings))
    who = f"@{tg.username}" if tg.username else escape(tg.full_name)
    await _notify_admins(
        bot, settings,
        f"💰 {who} (<code>{tg.id}</code>) — {escape(plan.title)}, {sp.total_amount}⭐"
        f"{' (автопродление)' if renewal else ''}\ncharge: <code>{sp.telegram_payment_charge_id}</code>",
    )


@router.callback_query(F.data == "cancel_sub")
async def cancel_sub(cb: CallbackQuery, bot: Bot, service: Service, settings: Settings) -> None:
    user = await service.db.get_user(cb.from_user.id)
    if not user or not user.sub_charge_id:
        await cb.answer("Автопродление не включено", show_alert=True)
        return
    try:
        await bot.edit_user_star_subscription(
            user_id=user.tg_id, telegram_payment_charge_id=user.sub_charge_id, is_canceled=True
        )
    except TelegramAPIError as e:
        log.warning("Не удалось отменить подписку %s: %s", user.tg_id, e)
        await cb.answer("Не получилось 😔 Отмени в Telegram: Настройки → Звёзды → Подписки", show_alert=True)
        return
    user = await service.subscription_cancelled(user.tg_id)
    await cb.answer("Автопродление отключено. Доступ сохранится до конца оплаченного срока.", show_alert=True)
    await cb.message.edit_reply_markup(reply_markup=kb.vpn_menu(user))


async def _notify_admins(bot: Bot, settings: Settings, text: str) -> None:
    for admin in settings.admin_ids:
        try:
            await bot.send_message(admin, text)
        except TelegramAPIError:
            pass
