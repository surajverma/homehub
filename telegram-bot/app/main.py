import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.config import BOT_TOKEN, PROXY_URL

from app.database.db import init_db

from app.handlers import (
    start,
    expenses,
    reports,
    calendar,
    shopping,
    discount_cards
)

from app.utils.access import AccessMiddleware


async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN не указан в .env")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

    # SOCKS5 session
    session = AiohttpSession(
        proxy=PROXY_URL
    )
    if PROXY_URL:
        session._connector_init["ssl"] = False

    bot = Bot(
        token=BOT_TOKEN,
        session=session,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        )
    )

    dp = Dispatcher()

    # Проверка доступа
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())

    # Регистрация роутеров
    dp.include_router(start.router)
    dp.include_router(expenses.router)
    dp.include_router(reports.router)
    dp.include_router(calendar.router)
    dp.include_router(shopping.router)
    dp.include_router(discount_cards.router)

    # Инициализация БД
    await init_db()

    logging.info("Bot started")
    logging.info(
        "Proxy: %s",
        "enabled" if PROXY_URL else "disabled"
    )

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())