from aiogram.fsm.state import StatesGroup, State


class ShoppingState(StatesGroup):
    waiting_items = State()
    waiting_recipient = State()
    waiting_new_item = State()