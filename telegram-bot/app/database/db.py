
import aiosqlite

from app.config import DB_PATH


async def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")

        # Существующая таблица расходов
        await db.execute("""
            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                amount INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_expenses_user_date
            ON expenses(user_id, created_at)
        """)

        # Пользователи бота
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                updated_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
            ON users(username COLLATE NOCASE)
            WHERE username IS NOT NULL
        """)

        # Списки покупок
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shopping_lists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                completed_at TEXT
            )
        """)

        # Товары в списках
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shopping_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                list_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                position INTEGER NOT NULL,
                is_done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (list_id)
                    REFERENCES shopping_lists(id)
                    ON DELETE CASCADE
            )
        """)

        # Участники совместных списков
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shopping_list_members (
                list_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL DEFAULT 'member',
                joined_at TEXT NOT NULL,
                PRIMARY KEY (list_id, user_id),
                FOREIGN KEY (list_id)
                    REFERENCES shopping_lists(id)
                    ON DELETE CASCADE,
                FOREIGN KEY (user_id)
                    REFERENCES users(user_id)
                    ON DELETE CASCADE
            )
        """)

        # Сообщения со списками в чатах участников
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shopping_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                list_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                UNIQUE (list_id, user_id, chat_id),
                FOREIGN KEY (list_id)
                    REFERENCES shopping_lists(id)
                    ON DELETE CASCADE
            )
        """)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_shopping_items_list
            ON shopping_items(list_id, position)
        """)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_shopping_members_user
            ON shopping_list_members(user_id)
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS discount_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                shop_name TEXT NOT NULL COLLATE NOCASE,
                photo_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(user_id, shop_name)
            )
        """)

        await db.commit()
