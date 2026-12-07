
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery

from app.config import ALLOWED_USERS


class AccessMiddleware(BaseMiddleware):

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")

        # Игнорируем служебные события и сообщения от ботов
        if not user or user.is_bot:
            return await handler(event, data)

        # Проверяем доступ обычных пользователей
        if user.id not in ALLOWED_USERS:

            if isinstance(event, Message):
                await event.answer(
                    "⛔ У вас нет доступа к боту."
                )

            elif isinstance(event, CallbackQuery):
                await event.answer(
                    "⛔ У вас нет доступа.",
                    show_alert=True
                )

            return

        return await handler(event, data)
