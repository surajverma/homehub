from aiogram.fsm.state import StatesGroup, State


class DiscountCardState(StatesGroup):
    waiting_shop_name = State()
    waiting_photo = State()