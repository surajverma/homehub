from datetime import date
import calendar

from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton
)


MONTHS = [
    "Январь", "Февраль", "Март",
    "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь",
    "Октябрь", "Ноябрь", "Декабрь"
]


def get_calendar(year: int, month: int):
    today = date.today()

    days_count = calendar.monthrange(year, month)[1]
    first_weekday = date(year, month, 1).weekday()

    keyboard = []

    # Переключение месяцев
    keyboard.append([
        InlineKeyboardButton(
            text="◀️",
            callback_data=f"cal:prev:{year}:{month}"
        ),
        InlineKeyboardButton(
            text=f"{MONTHS[month - 1]} {year}",
            callback_data="cal:ignore"
        ),
        InlineKeyboardButton(
            text="▶️",
            callback_data=f"cal:next:{year}:{month}"
        )
    ])

    # Дни недели
    keyboard.append([
        InlineKeyboardButton(
            text=day,
            callback_data="cal:ignore"
        )
        for day in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    ])

    week = []

    for _ in range(first_weekday):
        week.append(
            InlineKeyboardButton(
                text=" ",
                callback_data="cal:ignore"
            )
        )

    for day in range(1, days_count + 1):
        selected_date = date(year, month, day)

        if selected_date > today:
            button = InlineKeyboardButton(
                text="·",
                callback_data="cal:ignore"
            )
        else:
            button = InlineKeyboardButton(
                text=str(day),
                callback_data=f"cal:day:{year}:{month}:{day}"
            )

        week.append(button)

        if len(week) == 7:
            keyboard.append(week)
            week = []

    if week:
        while len(week) < 7:
            week.append(
                InlineKeyboardButton(
                    text=" ",
                    callback_data="cal:ignore"
                )
            )

        keyboard.append(week)

    return InlineKeyboardMarkup(inline_keyboard=keyboard)