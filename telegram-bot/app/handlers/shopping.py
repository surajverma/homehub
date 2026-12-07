
import logging
import re
import aiosqlite
from html import escape

from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError
)

from app.config import ALLOWED_USERS, DB_PATH

from app.states.shopping import ShoppingState
from app.keyboards.main import get_main_keyboard
from app.keyboards.shopping import (
    get_shopping_keyboard,
    format_shopping_list,
    get_share_users_keyboard
)

from app.database.shopping_queries import (
    save_user,
    create_shopping_list,
    get_shopping_items,
    is_list_member,
    mark_item_done,
    save_shopping_message,
    get_shopping_messages,
    set_message_pinned,
    find_user_by_username,
    add_list_member,
    remove_list_member,
    get_shopping_list_info,
    get_share_candidates,
    add_shopping_items,
    delete_shopping_message
)


router = Router()


def parse_items(text: str) -> list[str]:
    raw_items = re.split(r"[,;\n]+", text)

    items = []
    seen = set()

    for raw_item in raw_items:
        name = " ".join(raw_item.strip().split())

        if not name:
            continue

        if len(name) > 80:
            raise ValueError(
                f"Название товара слишком длинное: {name[:30]}..."
            )

        normalized = name.casefold()

        if normalized not in seen:
            items.append(name)
            seen.add(normalized)

    if len(items) > 30:
        raise ValueError(
            "Можно добавить не более 30 товаров за раз."
        )

    return items


async def refresh_list_messages(bot, list_id: int):
    items = await get_shopping_items(list_id)

    completed = bool(items) and all(item[2] for item in items)
    messages = await get_shopping_messages(list_id)

    # Все покупки собраны — снимаем закрепление и удаляем сообщения.
    if completed:
        for user_id, chat_id, message_id, is_pinned in messages:
            try:
                if is_pinned:
                    await bot.unpin_chat_message(
                        chat_id=chat_id,
                        message_id=message_id
                    )
            except (TelegramBadRequest, TelegramForbiddenError) as error:
                logging.warning(
                    "Не удалось открепить список %s: %s",
                    list_id, error
                )

            try:
                await bot.delete_message(
                    chat_id=chat_id,
                    message_id=message_id
                )
            except (TelegramBadRequest, TelegramForbiddenError) as error:
                logging.warning(
                    "Не удалось удалить список %s у пользователя %s: %s",
                    list_id, user_id, error
                )

            await delete_shopping_message(
                list_id=list_id,
                user_id=user_id,
                chat_id=chat_id
            )

        return

    # Список ещё активен — обновляем все копии.
    text = format_shopping_list(items, list_id)
    keyboard = get_shopping_keyboard(items, list_id)

    for user_id, chat_id, message_id, is_pinned in messages:
        try:
            await bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=keyboard
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in str(error).lower():
                logging.warning(
                    "Не удалось обновить список %s: %s",
                    list_id, error
                )
        except TelegramForbiddenError as error:
            logging.warning(
                "Нет доступа к сообщению списка %s: %s",
                list_id, error
            )



async def send_list_to_user(bot, list_id: int, user_id: int):
    items = await get_shopping_items(list_id)

    sent_message = await bot.send_message(
        chat_id=user_id,
        text=format_shopping_list(items, list_id),
        reply_markup=get_shopping_keyboard(items, list_id)
    )

    await save_shopping_message(
        list_id=list_id,
        user_id=user_id,
        chat_id=sent_message.chat.id,
        message_id=sent_message.message_id
    )

    try:
        await bot.pin_chat_message(
            chat_id=sent_message.chat.id,
            message_id=sent_message.message_id,
            disable_notification=True
        )

        await set_message_pinned(
            list_id=list_id,
            user_id=user_id,
            chat_id=sent_message.chat.id,
            is_pinned=True
        )

    except (TelegramBadRequest, TelegramForbiddenError) as error:
        logging.warning(
            "Не удалось закрепить список у пользователя %s: %s",
            user_id,
            error
        )

    return sent_message


@router.message(F.text == "🛒 Список покупок")
async def shopping_start_handler(
    message: Message,
    state: FSMContext
):
    await state.clear()

    user = message.from_user

    await save_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    await state.set_state(ShoppingState.waiting_items)

    await message.answer(
        "🛒 <b>Создание списка покупок</b>\n\n"
        "Отправьте товары одним сообщением.\n\n"
        "Можно перечислить их через запятую "
        "или написать каждый товар с новой строки.\n\n"
        "<b>Например:</b>\n"
        "Молоко, хлеб, яйца\n"
        "Сыр\n"
        "Масло\n\n"
        "Можно добавить до 30 товаров."
    )


@router.message(ShoppingState.waiting_items)
async def create_shopping_handler(
    message: Message,
    state: FSMContext
):
    if not message.text:
        await message.answer(
            "Отправьте список обычным текстовым сообщением."
        )
        return

    try:
        items = parse_items(message.text)
    except ValueError as error:
        await message.answer(f"❌ {escape(str(error))}")
        return

    if not items:
        await message.answer("Не удалось найти товары.")
        return

    user = message.from_user

    await save_user(
        user_id=user.id,
        username=user.username,
        first_name=user.first_name
    )

    list_id = await create_shopping_list(
        owner_id=user.id,
        items=items
    )

    shopping_items = await get_shopping_items(list_id)

    sent_message = await message.answer(
        format_shopping_list(shopping_items, list_id),
        reply_markup=get_shopping_keyboard(
            shopping_items,
            list_id
        )
    )

    await save_shopping_message(
        list_id=list_id,
        user_id=user.id,
        chat_id=sent_message.chat.id,
        message_id=sent_message.message_id
    )

    try:
        await message.bot.pin_chat_message(
            chat_id=sent_message.chat.id,
            message_id=sent_message.message_id,
            disable_notification=True
        )

        await set_message_pinned(
            list_id=list_id,
            user_id=user.id,
            chat_id=sent_message.chat.id,
            is_pinned=True
        )

    except (TelegramBadRequest, TelegramForbiddenError) as error:
        logging.warning("Не удалось закрепить список: %s", error)

        await message.answer(
            "⚠️ Список создан, но закрепить его не удалось."
        )

    await state.clear()


@router.callback_query(F.data.startswith("shop:done:"))
async def shopping_item_done_handler(
    callback: CallbackQuery
):
    try:
        _, _, list_id_raw, item_id_raw = callback.data.split(":")
        list_id = int(list_id_raw)
        item_id = int(item_id_raw)

    except (ValueError, AttributeError):
        await callback.answer("Некорректная кнопка.", show_alert=True)
        return

    user = callback.from_user

    if not await is_list_member(list_id, user.id):
        await callback.answer(
            "У вас нет доступа к этому списку.",
            show_alert=True
        )
        return

    items = await get_shopping_items(list_id)

    if not any(item[0] == item_id and not item[2] for item in items):
        await callback.answer("Этот товар уже отмечен.")
        return

    await mark_item_done(list_id=list_id, item_id=item_id)

    await refresh_list_messages(callback.bot, list_id)

    await callback.answer("Товар отмечен как купленный ✅")


@router.callback_query(F.data.startswith("shop:share:"))
async def shopping_share_handler(callback: CallbackQuery):
    list_id = int(callback.data.split(":")[2])

    list_info = await get_shopping_list_info(list_id)

    if not list_info or list_info[1] != "active":
        await callback.answer("Список не найден или уже завершён.", show_alert=True)
        return

    owner_id = list_info[0]

    if callback.from_user.id != owner_id:
        await callback.answer("Только создатель списка может делиться им.", show_alert=True)
        return

    users = await get_share_candidates(callback.from_user.id)

    # Показываем только пользователей, которым разрешён доступ к боту.
    users = [
        user for user in users
        if user[0] in ALLOWED_USERS
    ]

    if not users:
        await callback.answer("Пока нет других пользователей, которым доступен бот.", show_alert=True)
        return

    await callback.message.answer(
        "👥 <b>Кому отправить этот список?</b>",
        reply_markup=get_share_users_keyboard(users, list_id)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("shop:invite:"))
async def shopping_invite_handler(callback: CallbackQuery):
    _, _, list_id_str, user_id_str = callback.data.split(":")
    list_id = int(list_id_str)
    target_id = int(user_id_str)

    list_info = await get_shopping_list_info(list_id)

    if not list_info or list_info[1] != "active":
        await callback.answer("Список не найден или уже завершён.", show_alert=True)
        return

    owner_id = list_info[0]

    if callback.from_user.id != owner_id:
        await callback.answer("Только создатель списка может делиться им.", show_alert=True)
        return

    if target_id == owner_id:
        await callback.answer("Нельзя поделиться списком с самим собой.", show_alert=True)
        return

    if target_id not in ALLOWED_USERS:
        await callback.answer("У этого пользователя нет доступа к боту.", show_alert=True)
        return

    if await is_list_member(list_id, target_id):
        await callback.answer("Этот пользователь уже участвует в списке.", show_alert=True)
        return

    await add_list_member(list_id, target_id)

    try:
        await send_list_to_user(
            bot=callback.bot,
            list_id=list_id,
            user_id=target_id
        )
    except (TelegramBadRequest, TelegramForbiddenError) as error:
        await remove_list_member(list_id, target_id)
        logging.warning(
            "Не удалось отправить список %s пользователю %s: %s",
            list_id, target_id, error
        )
        await callback.answer(
            "Не удалось отправить список. Возможно, пользователь ещё не запускал бота.",
            show_alert=True
        )
        return

    await refresh_list_messages(callback.bot, list_id)

    await callback.answer("Список отправлен!")


@router.callback_query(F.data.startswith("shop:cancel_share:"))
async def shopping_cancel_share_handler(callback: CallbackQuery):
    await callback.message.edit_text("Выбор пользователя отменён.")
    await callback.answer()


@router.callback_query(F.data.startswith("shop:add:"))
async def shopping_add_start_handler(
    callback: CallbackQuery,
    state: FSMContext
):
    list_id = int(callback.data.split(":")[2])

    if not await is_list_member(list_id, callback.from_user.id):
        await callback.answer("У тебя нет доступа к этому списку.", show_alert=True)
        return

    list_info = await get_shopping_list_info(list_id)

    if not list_info or list_info[1] != "active":
        await callback.answer("Этот список уже завершён.", show_alert=True)
        return

    await state.clear()
    await state.update_data(shopping_list_id=list_id)
    await state.set_state(ShoppingState.waiting_new_item)

    await callback.message.answer(
        "➕ Напиши, что добавить в список.\n\n"
        "Можно добавить несколько товаров через запятую или с новой строки."
    )

    await callback.answer()

@router.message(ShoppingState.waiting_new_item)
async def shopping_add_item_handler(
    message: Message,
    state: FSMContext
):
    data = await state.get_data()
    list_id = data.get("shopping_list_id")

    if not list_id:
        await state.clear()
        await message.answer("Не удалось определить список. Попробуй ещё раз.")
        return

    if not await is_list_member(list_id, message.from_user.id):
        await state.clear()
        await message.answer("У тебя нет доступа к этому списку.")
        return

    list_info = await get_shopping_list_info(list_id)

    if not list_info or list_info[1] != "active":
        await state.clear()
        await message.answer("Этот список уже завершён.")
        return

    names = parse_items(message.text or "")

    if not names:
        await message.answer(
            "Не удалось найти товары. Напиши названия через запятую или с новой строки."
        )
        return

    await add_shopping_items(list_id, names)

    await state.clear()

    await refresh_list_messages(message.bot, list_id)

    await message.bot.send_message(
        chat_id=message.chat.id,
        text=f"✅ Добавлено товаров: {len(names)}"
    )