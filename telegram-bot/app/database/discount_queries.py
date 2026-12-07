
import aiosqlite
from app.config import DB_PATH
from datetime import datetime, timezone


async def get_discount_cards(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, shop_name
            FROM discount_cards
            WHERE user_id = ?
            ORDER BY shop_name COLLATE NOCASE
        """, (user_id,))
        return await cursor.fetchall()


async def get_discount_card(card_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT shop_name, photo_path
            FROM discount_cards
            WHERE id = ? AND user_id = ?
        """, (card_id, user_id))
        return await cursor.fetchone()


async def save_discount_card(
    user_id: int,
    shop_name: str,
    photo_path: str
):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT photo_path
            FROM discount_cards
            WHERE user_id = ? AND shop_name = ?
        """, (user_id, shop_name))
        old_record = await cursor.fetchone()

        old_path = old_record[0] if old_record else None

        await db.execute("""
            INSERT INTO discount_cards (
                user_id, shop_name, photo_path, created_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, shop_name)
            DO UPDATE SET
                photo_path = excluded.photo_path,
                created_at = excluded.created_at
        """, (
            user_id,
            shop_name,
            photo_path,
            datetime.now(timezone.utc).isoformat()
        ))

        await db.commit()
        return old_path
