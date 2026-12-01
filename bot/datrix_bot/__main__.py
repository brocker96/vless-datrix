"""Запуск: python -m datrix_bot"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from . import scheduler
from .config import load_settings
from .db import Database
from .handlers import admin, payments, user
from .service import Service
from .xray import XrayManager

log = logging.getLogger("datrix_bot")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    if not settings.admin_ids:
        log.warning("ADMIN_IDS пуст — админка и бог-аккаунт не будут работать")

    db = Database(settings.db_path)
    await db.connect()
    xray = XrayManager(settings)
    service = Service(db, xray, settings)
    try:
        await xray.ensure_api()
    except Exception:
        log.exception("Не удалось включить Xray API — изменения будут применяться перезапуском")

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(service=service, settings=settings)
    dp.include_routers(admin.build_router(settings), payments.router, user.router)

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="vpn", description="Мой ключ"),
        BotCommand(command="help", description="Как подключить"),
        BotCommand(command="paysupport", description="Вопросы по оплате"),
        BotCommand(command="terms", description="Условия"),
    ])

    bg = asyncio.create_task(scheduler.run(bot, service, settings))
    try:
        log.info("Бот запущен")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        bg.cancel()
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
