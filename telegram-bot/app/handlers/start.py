
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.keyboards.main import get_main_keyboard
from app.database.shopping_queries import save_user


router = Router()


@router.message(CommandStart())
async def start_handler(message: Message):
    user = message.from_user

    await save_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    await message.answer(
        "Привет! 👋\n\n"
        "Я бот для учёта личных расходов "
        "и составления списков покупок.\n\n"
        "Выбери необходимое действие:",
        reply_markup=get_main_keyboard()
    )
