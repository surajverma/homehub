from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_discount_cards_keyboard(cards):
    buttons = []

    for card_id, shop_name in cards:
        buttons.append([
            InlineKeyboardButton(
                text=f"🏪 {shop_name}",
                callback_data=f"discount:view:{card_id}"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)