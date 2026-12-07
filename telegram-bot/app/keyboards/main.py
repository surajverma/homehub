
from aiogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton
)


def get_main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="💰 Посмотреть траты за месяц"
                )
            ],
            [
                KeyboardButton(
                    text="➕ Добавить трату"
                )
            ],
            [
                KeyboardButton(
                    text="📅 Посмотреть траты за период"
                )
            ],
            [
                KeyboardButton(
                    text="🛒 Список покупок"
                )
            ],
            [
                KeyboardButton(
                    text="💳 Скидочные карты"
                )
            ]
        ],
        resize_keyboard=True
    )
