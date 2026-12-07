
from datetime import datetime, timedelta
from html import escape
import logging

from aiogram.types import Message

from app.database.queries import (
    get_expenses,
    get_user_expenses
)

from app.utils.amounts import format_amount


async def send_report(
    message: Message,
    user_id: int | None,
    start: datetime,
    end: datetime
):
    expenses = await get_expenses(
        user_id=user_id,
        start=start,
        end=end
    )

    if not expenses:
        await message.answer(
            "📭 За выбранный период расходов нет."
        )
        return

    total = sum(amount for _, amount in expenses)

    report_type = (
        "Личные расходы"
        if user_id is not None
        else "Общие расходы"
    )

    text = (
        f"📊 <b>{report_type}</b>\n\n"
        f"📅 {start.strftime('%d.%m.%Y')} — "
        f"{(end - timedelta(days=1)).strftime('%d.%m.%Y')}\n\n"
        f"💰 <b>Всего потрачено: "
        f"{format_amount(total)}</b>\n\n"
        "<b>Расходы по категориям:</b>\n"
    )

    for category, amount in expenses:
        percentage = amount / total * 100

        text += (
            f"\n• {escape(str(category))}: "
            f"<b>{format_amount(amount)}</b> "
            f"({percentage:.1f}%)"
        )

    # Разбивка по пользователям
    if user_id is None:

        users = await get_user_expenses(
            start=start,
            end=end
        )

        text += "\n\n👥 <b>Расходы по пользователям:</b>\n"

        for telegram_id, amount in users:

            username = None
            first_name = None

            try:
                user = await message.bot.get_chat(
                    telegram_id
                )

                username = user.username
                first_name = user.first_name

            except Exception:
                logging.warning(
                    "Не удалось получить информацию "
                    "о пользователе %s",
                    telegram_id
                )

            if username:
                display_name = f"@{username}"

            elif first_name:
                display_name = escape(first_name)

            else:
                display_name = f"ID {telegram_id}"

            text += (
                f"\n• {display_name}: "
                f"<b>{format_amount(amount)}</b>"
            )

        users_total = sum(amount for _, amount in users)

        text += (
            "\n\n"
            f"👥 <b>Всего пользователей: {len(users)}</b>\n"
            f"💰 <b>Общая сумма: "
            f"{format_amount(users_total)}</b>"
        )

    await message.answer(text)
