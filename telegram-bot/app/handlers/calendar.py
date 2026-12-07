from datetime import date, datetime, timedelta

from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardRemove
)
from aiogram.fsm.context import FSMContext

from app.keyboards.calendar import get_calendar
from app.states.expense import ExpenseState
from app.utils.reports import send_report


router = Router()


@router.callback_query(F.data.startswith("cal:"))
async def calendar_handler(
    callback: CallbackQuery,
    state: FSMContext
):
    parts = callback.data.split(":")

    if parts[1] == "ignore":
        await callback.answer()
        return

    if parts[1] in ("prev", "next"):
        year = int(parts[2])
        month = int(parts[3])

        if parts[1] == "prev":
            month -= 1

            if month == 0:
                month = 12
                year -= 1

        else:
            month += 1

            if month == 13:
                month = 1
                year += 1

        await callback.message.edit_reply_markup(
            reply_markup=get_calendar(year, month)
        )

        await callback.answer()
        return

    if parts[1] != "day":
        await callback.answer()
        return

    year = int(parts[2])
    month = int(parts[3])
    day = int(parts[4])

    selected_date = date(year, month, day)

    if selected_date > date.today():
        await callback.answer(
            "Нельзя выбрать будущую дату.",
            show_alert=True
        )
        return

    current_state = await state.get_state()
    # Выбор даты добавления расхода
    if current_state == ExpenseState.waiting_expense_date.state:

        await state.update_data(
            expense_date=selected_date.isoformat()
        )

        await state.set_state(
            ExpenseState.waiting_amount
        )

        await callback.message.edit_text(
            "📅 Дата расхода: "
            f"<b>{selected_date.strftime('%d.%m.%Y')}</b>"
        )

        await callback.message.answer(
            "💰 Теперь введите сумму расхода:\n\n"
            "Например: 8900, 8 900 или 8.900",
            reply_markup=ReplyKeyboardRemove()
        )

        await callback.answer()
        return

    # Выбор начала периода
    if current_state == ExpenseState.waiting_period_start.state:

        await state.update_data(
            period_start=selected_date.isoformat()
        )

        await state.set_state(
            ExpenseState.waiting_period_end
        )

        today = date.today()

        await callback.message.edit_text(
            f"✅ Начало периода: "
            f"<b>{selected_date.strftime('%d.%m.%Y')}</b>\n\n"
            "Теперь выберите <b>конец периода:</b>",
            reply_markup=get_calendar(
                today.year,
                today.month
            )
        )

        await callback.answer()
        return

    # Выбор конца периода
    if current_state == ExpenseState.waiting_period_end.state:

        data = await state.get_data()

        start_date = date.fromisoformat(
            data["period_start"]
        )

        if selected_date < start_date:
            await callback.answer(
                "Конец периода не может быть раньше начала.",
                show_alert=True
            )
            return

        start = datetime.combine(
            start_date,
            datetime.min.time()
        )

        end = datetime.combine(
            selected_date + timedelta(days=1),
            datetime.min.time()
        )

        await state.clear()

        await callback.message.edit_text(
            "📊 Формирую отчёт...\n\n"
            f"Период: {start_date.strftime('%d.%m.%Y')} — "
            f"{selected_date.strftime('%d.%m.%Y')}"
        )

        data = await state.get_data()

        user_id = (
            callback.from_user.id
            if data.get("report_scope") == "personal"
            else None
        )

        await state.clear()

        await callback.message.edit_text(
            "📊 Формирую отчёт...\n\n"
            f"Период: {start_date.strftime('%d.%m.%Y')} — "
            f"{selected_date.strftime('%d.%m.%Y')}"
        )

        await send_report(
            message=callback.message,
            user_id=user_id,
            start=start,
            end=end
        )

        await callback.answer()
        return

    await callback.answer(
        "Сначала выберите период заново.",
        show_alert=True
    )