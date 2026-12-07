# AGENTS.md

## Project Overview

Telegram-бот для учёта личных расходов.

Основной стек:
- Python 3.11+
- aiogram 3
- SQLite
- aiosqlite
- python-dotenv

## Project Structure

- `main.py` — точка входа и запуск Telegram-бота.
- `app/config.py` — конфигурация и переменные окружения.
- `app/handlers/` — обработчики сообщений и callback-запросов.
- `app/keyboards/` — Telegram-клавиатуры.
- `app/database/` — инициализация БД и SQL-запросы.
- `app/states/` — FSM-состояния.
- `app/utils/` — вспомогательная логика.
- `data/` — SQLite-база данных.
- `.env` — локальные секреты и настройки.

## Architecture Rules

1. Использовать aiogram 3.
2. Обработчики Telegram размещать только в `app/handlers/`.
3. Клавиатуры создавать в `app/keyboards/`.
4. SQL-запросы размещать в `app/database/queries.py`.
5. Инициализацию базы данных выполнять через `app/database/db.py`.
6. Бизнес-логику по возможности выносить из handlers в `app/utils/`.
7. Не размещать токены и пароли непосредственно в исходном коде.
8. Конфигурацию получать через переменные окружения.
9. Использовать асинхронные операции для работы с Telegram и базой данных.
10. Не изменять существующую архитектуру без необходимости.

## Database

Используется SQLite через aiosqlite.

Основная таблица:
- `expenses`

Поля:
- `id`
- `user_id`
- `category`
- `amount`
- `created_at`

При изменении структуры БД учитывать совместимость с существующими данными.

## Development Rules

- Соблюдать единый стиль Python.
- Использовать type hints.
- Не дублировать бизнес-логику.
- Обрабатывать возможные ошибки пользовательского ввода.
- Не удалять существующий функционал при добавлении нового.
- Проверять импорты и синтаксис после изменений.

## Running

Запуск проекта:

```bash
python main.py
```

Установка зависимостей:

```bash
pip install -r requirements.txt
```

## Environment Variables

- `BOT_TOKEN` — токен Telegram-бота.
- `ALLOWED_USERS` — список разрешённых Telegram ID.
- `PROXY_HOST` — адрес SOCKS5-прокси.
- `PROXY_PORT` — порт прокси.
- `PROXY_USER` — логин прокси.
- `PROXY_PASS` — пароль прокси.

## Security

- Не публиковать `.env`.
- Не хранить токены в Git.
- Не отключать SSL-проверку без явной необходимости.
- Не передавать секреты в логи.