"""Фоновая задача: отключает просроченных и шлёт напоминания."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from . import keyboards as kb
from . import texts
from .config import Settings
from .service import Service

log = logging.getLogger(__name__)


async def tick(bot: Bot, service: Service, settings: Settings) -> None:
    try:
        await service.sync()
    except Exception:
        log.exception("Синхронизация с Xray не удалась")
    for user, stage in await service.due_reminders():
        try:
            await bot.send_message(
                user.tg_id, texts.reminder(stage, user, settings), reply_markup=kb.buy_button()
            )
        except TelegramAPIError as e:
            log.info("Напоминание %s не доставлено: %s", user.tg_id, e)


async def run(bot: Bot, service: Service, settings: Settings, interval: int = 300) -> None:
    while True:
        try:
            await tick(bot, service, settings)
        except Exception:
            log.exception("Ошибка в планировщике")
        await asyncio.sleep(interval)
