
import aiosqlite

from datetime import datetime, timezone

from app.config import DB_PATH


def now_iso():
    return datetime.now(timezone.utc).isoformat()


async def save_user(
    user_id: int,
    username: str | None,
    first_name: str | None
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (
                user_id,
                username,
                first_name,
                updated_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                updated_at = excluded.updated_at
        """, (
            user_id,
            username.lower() if username else None,
            first_name,
            now_iso()
        ))

        await db.commit()


async def find_user_by_username(username: str):
    username = username.strip().lstrip("@").lower()

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, username, first_name
            FROM users
            WHERE username = ?
        """, (username,))

        return await cursor.fetchone()


async def create_shopping_list(
    owner_id: int,
    items: list[str]
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")

        cursor = await db.execute("""
            INSERT INTO shopping_lists (
                owner_id,
                created_at
            )
            VALUES (?, ?)
        """, (owner_id, now_iso()))

        list_id = cursor.lastrowid

        await db.execute("""
            INSERT INTO shopping_list_members (
                list_id,
                user_id,
                role,
                joined_at
            )
            VALUES (?, ?, 'owner', ?)
        """, (list_id, owner_id, now_iso()))

        for position, name in enumerate(items):
            await db.execute("""
                INSERT INTO shopping_items (
                    list_id,
                    name,
                    position,
                    created_at
                )
                VALUES (?, ?, ?, ?)
            """, (
                list_id,
                name,
                position,
                now_iso()
            ))

        await db.commit()

        return list_id


async def get_shopping_items(list_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, name, is_done, position
            FROM shopping_items
            WHERE list_id = ?
            ORDER BY position, id
        """, (list_id,))

        return await cursor.fetchall()


async def is_list_member(
    list_id: int,
    user_id: int
) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT 1
            FROM shopping_list_members
            WHERE list_id = ? AND user_id = ?
        """, (list_id, user_id))

        return await cursor.fetchone() is not None


async def mark_item_done(
    list_id: int,
    item_id: int
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE shopping_items
            SET is_done = 1
            WHERE id = ? AND list_id = ?
        """, (item_id, list_id))

        cursor = await db.execute("""
            SELECT COUNT(*)
            FROM shopping_items
            WHERE list_id = ? AND is_done = 0
        """, (list_id,))

        remaining = (await cursor.fetchone())[0]

        if remaining == 0:
            await db.execute("""
                UPDATE shopping_lists
                SET status = 'completed',
                    completed_at = ?
                WHERE id = ?
            """, (now_iso(), list_id))

        await db.commit()

        return remaining == 0


async def add_list_member(
    list_id: int,
    user_id: int
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")

        await db.execute("""
            INSERT OR IGNORE INTO shopping_list_members (
                list_id,
                user_id,
                role,
                joined_at
            )
            VALUES (?, ?, 'member', ?)
        """, (list_id, user_id, now_iso()))

        await db.commit()


async def save_shopping_message(
    list_id: int,
    user_id: int,
    chat_id: int,
    message_id: int
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO shopping_messages (
                list_id,
                user_id,
                chat_id,
                message_id,
                is_pinned
            )
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(list_id, user_id, chat_id)
            DO UPDATE SET
                message_id = excluded.message_id,
                is_pinned = 0
        """, (
            list_id,
            user_id,
            chat_id,
            message_id
        ))

        await db.commit()


async def get_shopping_messages(list_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, chat_id, message_id, is_pinned
            FROM shopping_messages
            WHERE list_id = ?
        """, (list_id,))

        return await cursor.fetchall()


async def set_message_pinned(
    list_id: int,
    user_id: int,
    chat_id: int,
    is_pinned: bool
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE shopping_messages
            SET is_pinned = ?
            WHERE list_id = ?
                AND user_id = ?
                AND chat_id = ?
        """, (
            int(is_pinned),
            list_id,
            user_id,
            chat_id
        ))

        await db.commit()


async def get_shopping_list_info(list_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT owner_id, status
            FROM shopping_lists
            WHERE id = ?
        """, (list_id,))

        return await cursor.fetchone()


async def remove_list_member(
    list_id: int,
    user_id: int
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            DELETE FROM shopping_list_members
            WHERE list_id = ?
                AND user_id = ?
        """, (list_id, user_id))

        await db.commit()


async def get_share_candidates(exclude_user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, username, first_name
            FROM users
            WHERE user_id != ?
            ORDER BY
                CASE WHEN username IS NULL OR username = '' THEN 1 ELSE 0 END,
                username COLLATE NOCASE,
                first_name COLLATE NOCASE
        """, (exclude_user_id,))
        return await cursor.fetchall()


async def add_shopping_items(list_id: int, names: list[str]):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT COALESCE(MAX(position), 0)
            FROM shopping_items
            WHERE list_id = ?
        """, (list_id,))
        last_position = (await cursor.fetchone())[0]

        for name in names:
            last_position += 1
            await db.execute("""
                INSERT INTO shopping_items
                    (list_id, name, position, is_done, created_at)
                VALUES (?, ?, ?, 0, ?)
            """, (list_id, name, last_position, now_iso()))

        await db.commit()


async def delete_shopping_message(
    list_id: int,
    user_id: int,
    chat_id: int,
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            DELETE FROM shopping_messages
            WHERE list_id = ? AND user_id = ? AND chat_id = ?
        """, (list_id, user_id, chat_id))
        await db.commit()

