
from datetime import date, datetime

from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove
)
from aiogram.fsm.context import FSMContext

from app.keyboards.categories import get_categories_keyboard, CATEGORIES
from app.keyboards.main import get_main_keyboard
from app.keyboards.calendar import get_calendar

from app.states.expense import ExpenseState

from app.database.queries import add_expense
from app.utils.amounts import parse_amount, format_amount


router = Router()


@router.message(F.text == "➕ Добавить трату")
async def add_expense_handler(
    message: Message,
    state: FSMContext
):
    await state.clear()

    await message.answer(
        "Выберите категорию расхода:",
        reply_markup=get_categories_keyboard()
    )


# Обработчик выбора любой категории
@router.callback_query(F.data.startswith("category:"))
async def category_handler(
    callback: CallbackQuery,
    state: FSMContext
):
    category_code = callback.data.split(":", 1)[1]

    # Проверяем, существует ли такая категория
    if category_code not in CATEGORIES:
        await callback.answer(
            "Неизвестная категория",
            show_alert=True
        )
        return

    category_name = CATEGORIES[category_code]

    await state.update_data(category=category_name)

    await state.set_state(
        ExpenseState.waiting_expense_date
    )

    today = date.today()

    today_keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Сегодня")]
        ],
        resize_keyboard=True
    )

    await callback.message.edit_text(
        f"Выбрана категория: <b>{category_name}</b>\n\n"
        "📅 Выберите дату расхода в календаре.\n"
        "Или нажмите кнопку «Сегодня».",
        reply_markup=get_calendar(
            today.year,
            today.month
        )
    )

    await callback.message.answer(
        "👇 Вы можете выбрать сегодняшнюю дату:",
        reply_markup=today_keyboard
    )

    await callback.answer()


@router.message(
    ExpenseState.waiting_expense_date,
    F.text == "Сегодня"
)
async def today_expense_handler(
    message: Message,
    state: FSMContext
):
    selected_date = date.today()

    await state.update_data(
        expense_date=selected_date.isoformat()
    )

    await state.set_state(
        ExpenseState.waiting_amount
    )

    await message.answer(
        f"📅 Дата расхода: "
        f"<b>{selected_date.strftime('%d.%m.%Y')}</b>\n\n"
        "💰 Теперь введите сумму расхода:\n\n"
        "Например: 8900, 8 900 или 8.900",
        reply_markup=ReplyKeyboardRemove()
    )


@router.message(ExpenseState.waiting_amount)
async def amount_handler(
    message: Message,
    state: FSMContext
):
    amount = parse_amount(message.text or "")

    if amount is None:
        await message.answer(
            "❌ Неверный формат суммы.\n\n"
            "Попробуйте ещё раз:\n"
            "8900 / 8 900 / 8.900"
        )
        return

    data = await state.get_data()

    expense_date = date.fromisoformat(
        data["expense_date"]
    )

    created_at = datetime.combine(
        expense_date,
        datetime.min.time()
    )

    await add_expense(
        user_id=message.from_user.id,
        category=data["category"],
        amount=amount,
        created_at=created_at
    )

    await state.clear()

    await message.answer(
        "✅ <b>Расход успешно сохранён!</b>\n\n"
        f"Категория: {data['category']}\n"
        f"Сумма: <b>{format_amount(amount)}</b>\n"
        f"Дата: <b>{expense_date.strftime('%d.%m.%Y')}</b>",
        reply_markup=get_main_keyboard()
    )
