
import logging
import uuid

from pathlib import Path

from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.exceptions import TelegramBadRequest

from app.config import DB_PATH
from app.states.discount_cards import DiscountCardState
from app.database.discount_queries import (
    get_discount_cards,
    get_discount_card,
    save_discount_card,
)
from app.keyboards.discount_cards import get_discount_cards_keyboard


router = Router()

CARDS_DIR = Path(DB_PATH).parent / "discount_cards"


@router.message(Command("add_discount_card"))
async def add_discount_card_start(
    message: Message,
    state: FSMContext
):
    await state.clear()
    await state.set_state(DiscountCardState.waiting_shop_name)

    await message.answer(
        "🏪 Введи название магазина для скидочной карты:"
    )


@router.message(DiscountCardState.waiting_shop_name)
async def discount_card_shop_handler(
    message: Message,
    state: FSMContext
):
    shop_name = (message.text or "").strip()

    if not shop_name or shop_name.startswith("/"):
        await message.answer("Введи корректное название магазина.")
        return

    if len(shop_name) > 60:
        await message.answer("Название магазина должно быть не длиннее 60 символов.")
        return

    await state.update_data(shop_name=shop_name)
    await state.set_state(DiscountCardState.waiting_photo)

    await message.answer(
        f"🏪 Магазин: <b>{shop_name}</b>\n\n"
        "Теперь отправь фотографию скидочной карты."
    )


@router.message(DiscountCardState.waiting_photo, F.photo)
async def discount_card_photo_handler(
    message: Message,
    state: FSMContext
):
    data = await state.get_data()
    shop_name = data.get("shop_name")

    if not shop_name:
        await state.clear()
        await message.answer("Не удалось определить магазин. Начни заново командой /add_discount_card.")
        return

    CARDS_DIR.mkdir(parents=True, exist_ok=True)

    filename = f"{message.from_user.id}_{uuid.uuid4().hex}.jpg"
    file_path = CARDS_DIR / filename
    relative_path = f"discount_cards/{filename}"

    try:
        photo = message.photo[-1]
        telegram_file = await message.bot.get_file(photo.file_id)

        await message.bot.download_file(
            telegram_file.file_path,
            destination=file_path
        )

        old_path = await save_discount_card(
            user_id=message.from_user.id,
            shop_name=shop_name,
            photo_path=relative_path
        )

        # Если для этого магазина уже была карта,
        # удаляем старый файл после успешного сохранения новой записи.
        if old_path and old_path != relative_path:
            old_file = Path(DB_PATH).parent / old_path
            try:
                old_file.unlink(missing_ok=True)
            except OSError:
                logging.exception("Не удалось удалить старую фотографию карты")

        await state.clear()

        await message.answer(
            f"✅ Скидочная карта магазина <b>{shop_name}</b> сохранена."
        )

    except Exception:
        logging.exception("Ошибка сохранения скидочной карты")
        file_path.unlink(missing_ok=True)
        await message.answer(
            "Не удалось сохранить фотографию. Попробуй отправить её ещё раз."
        )


@router.message(DiscountCardState.waiting_photo)
async def discount_card_wrong_photo_handler(message: Message):
    await message.answer(
        "Пожалуйста, отправь именно фотографию скидочной карты."
    )


@router.message(F.text == "💳 Скидочные карты")
async def discount_cards_handler(
    message: Message,
    state: FSMContext
):
    await state.clear()

    cards = await get_discount_cards(message.from_user.id)

    if not cards:
        await message.answer(
            "У тебя пока нет сохранённых скидочных карт.\n\n"
            "Добавить карту можно командой /add_discount_card."
        )
        return

    await message.answer(
        "💳 <b>Выбери магазин:</b>",
        reply_markup=get_discount_cards_keyboard(cards)
    )


@router.callback_query(F.data.startswith("discount:view:"))
async def discount_card_view_handler(callback: CallbackQuery):
    card_id = int(callback.data.split(":")[2])

    card = await get_discount_card(
        card_id=card_id,
        user_id=callback.from_user.id
    )

    if not card:
        await callback.answer(
            "Карта не найдена.",
            show_alert=True
        )
        return

    shop_name, relative_path = card
    photo_path = Path(DB_PATH).parent / relative_path

    if not photo_path.is_file():
        await callback.answer(
            "Фотография карты не найдена.",
            show_alert=True
        )
        return

    await callback.message.answer_photo(
        photo=FSInputFile(photo_path),
        caption=f"💳 Скидочная карта: <b>{shop_name}</b>"
    )

    await callback.answer()
