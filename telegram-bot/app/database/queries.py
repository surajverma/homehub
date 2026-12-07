import aiosqlite

from datetime import datetime

from app.config import DB_PATH


async def add_expense(
    user_id: int,
    category: str,
    amount: int,
    created_at: datetime
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO expenses (
                user_id,
                category,
                amount,
                created_at
            )
            VALUES (?, ?, ?, ?)
        """, (
            user_id,
            category,
            amount,
            created_at.isoformat()
        ))

        await db.commit()



async def get_expenses(
    user_id: int | None,
    start: datetime,
    end: datetime
):
    async with aiosqlite.connect(DB_PATH) as db:

        if user_id is None:
            cursor = await db.execute("""
                SELECT
                    category,
                    SUM(amount)
                FROM expenses
                WHERE created_at >= ?
                    AND created_at < ?
                GROUP BY category
                ORDER BY SUM(amount) DESC
            """, (
                start.isoformat(),
                end.isoformat()
            ))

        else:
            cursor = await db.execute("""
                SELECT
                    category,
                    SUM(amount)
                FROM expenses
                WHERE user_id = ?
                    AND created_at >= ?
                    AND created_at < ?
                GROUP BY category
                ORDER BY SUM(amount) DESC
            """, (
                user_id,
                start.isoformat(),
                end.isoformat()
            ))

        return await cursor.fetchall()

async def get_user_expenses(
    start: datetime,
    end: datetime
):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT
                user_id,
                SUM(amount) AS total
            FROM expenses
            WHERE created_at >= ?
                AND created_at < ?
            GROUP BY user_id
            ORDER BY total DESC
        """, (
            start.isoformat(),
            end.isoformat()
        ))

        return await cursor.fetchall()
