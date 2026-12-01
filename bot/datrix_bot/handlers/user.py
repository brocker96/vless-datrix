from __future__ import annotations

import io
import logging

import segno
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.types import User as TgUser

from .. import keyboards as kb
from .. import texts
from ..config import Settings
from ..db import User
from ..service import Service, TrialAlreadyUsed

log = logging.getLogger(__name__)
router = Router(name="user")


async def _user(tg: TgUser, service: Service) -> User:
    user, _ = await service.register(tg.id, tg.username, tg.first_name)
    return user


async def _edit(cb: CallbackQuery, text: str, markup) -> None:
    """Редактируем сообщение с меню, а если нельзя (например, это счёт) — шлём новое."""
    try:
        await cb.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            await cb.message.answer(text, reply_markup=markup, disable_web_page_preview=True)


@router.message(CommandStart())
@router.message(Command("menu"))
async def start(message: Message, service: Service, settings: Settings) -> None:
    user = await _user(message.from_user, service)
    if user.banned:
        await message.answer(texts.BANNED)
        return
    await message.answer(texts.welcome(user, settings), reply_markup=kb.main_menu(user, settings))


@router.callback_query(F.data == "menu")
async def menu(cb: CallbackQuery, service: Service, settings: Settings) -> None:
    user = await _user(cb.from_user, service)
    await _edit(cb, texts.welcome(user, settings), kb.main_menu(user, settings))
    await cb.answer()


@router.callback_query(F.data == "trial")
async def trial(cb: CallbackQuery, service: Service, settings: Settings) -> None:
    user = await _user(cb.from_user, service)
    if user.banned:
        await cb.answer(texts.BANNED, show_alert=True)
        return
    try:
        user = await service.start_trial(user.tg_id)
    except TrialAlreadyUsed:
        await cb.answer("Пробный период уже был 🙂", show_alert=True)
        return
    await cb.answer("🎁 Готово!")
    await _edit(cb, texts.trial_started(user, settings), kb.main_menu(user, settings))
    await _send_vpn(cb.message, user, service, settings)


async def _send_vpn(message: Message, user: User, service: Service, settings: Settings) -> None:
    await message.answer(
        texts.my_vpn(user, service.links(user), settings),
        reply_markup=kb.vpn_menu(user),
    )


@router.callback_query(F.data == "vpn")
@router.message(Command("vpn"))
async def vpn(event: CallbackQuery | Message, service: Service, settings: Settings) -> None:
    user = await _user(event.from_user, service)
    message = event.message if isinstance(event, CallbackQuery) else event
    if isinstance(event, CallbackQuery):
        await event.answer()
    if user.banned:
        await message.answer(texts.BANNED)
    elif not user.is_active():
        await message.answer(texts.NO_ACCESS, reply_markup=kb.buy_button())
    elif isinstance(event, CallbackQuery):
        await _edit(event, texts.my_vpn(user, service.links(user), settings), kb.vpn_menu(user))
    else:
        await _send_vpn(message, user, service, settings)


@router.callback_query(F.data == "qr")
async def qr(cb: CallbackQuery, service: Service, settings: Settings) -> None:
    user = await _user(cb.from_user, service)
    if not user.is_active():
        await cb.answer(texts.NO_ACCESS, show_alert=True)
        return
    await cb.answer()
    for title, link in service.links(user):
        buf = io.BytesIO()
        segno.make(link, error="m").save(buf, kind="png", scale=8, border=2)
        await cb.message.answer_photo(
            BufferedInputFile(buf.getvalue(), "vpn-qr.png"),
            caption=f"<b>{title}</b>\nОтсканируй в приложении: «+» → «Сканировать QR» 📷",
        )


@router.callback_query(F.data == "howto")
@router.message(Command("help"))
async def howto(event: CallbackQuery | Message) -> None:
    if isinstance(event, CallbackQuery):
        await _edit(event, texts.HOWTO, kb.back())
        await event.answer()
    else:
        await event.answer(texts.HOWTO, disable_web_page_preview=True)


@router.message(Command("terms"))
async def terms(message: Message) -> None:
    await message.answer(texts.TERMS)


@router.message(Command("paysupport"))
async def paysupport(message: Message, settings: Settings) -> None:
    await message.answer(texts.paysupport(settings))
