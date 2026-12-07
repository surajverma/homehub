
from aiogram.fsm.state import StatesGroup, State


class ExpenseState(StatesGroup):
    waiting_expense_date = State()
    waiting_amount = State()

    waiting_report_scope = State()

    waiting_period_start = State()
    waiting_period_end = State()
