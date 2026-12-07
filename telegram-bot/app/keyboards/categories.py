from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


CATEGORIES = {
    "food": "🍔 Еда",
    "restaurants": "☕ Кафе и рестораны",
    "groceries": "🛒 Продукты",
    "transport": "🚗 Транспорт",
    "fuel": "⛽ Бензин",
    "housing": "🏠 Жильё и коммунальные услуги",
    "clothing": "🛍 Покупки и одежда",
    "health": "💊 Здоровье и аптека",
    "entertainment": "🎮 Развлечения",
    "gifts": "🎁 Подарки",
    "travel": "✈️ Путешествия",
    "communication": "📱 Связь и интернет",
    "education": "📚 Образование",
    "pets": "🐶 Домашние животные",
    "subscriptions": "💳 Подписки",
    "finance": "💰 Переводы и финансы",
    "other": "📦 Другое",
}


def get_categories_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(
                text=name,
                callback_data=f"category:{code}"
            )
        ]
        for code, name in CATEGORIES.items()
    ]

    return InlineKeyboardMarkup(inline_keyboard=buttons)