import os
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "expenses.db"

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

ALLOWED_USERS = {
    int(user_id.strip())
    for user_id in os.getenv("ALLOWED_USERS", "").split(",")
    if user_id.strip().isdigit()
}


def get_proxy_url():
    host = os.getenv("PROXY_HOST")
    port = os.getenv("PROXY_PORT")
    username = os.getenv("PROXY_USER")
    password = os.getenv("PROXY_PASS")

    if not host or not port:
        return None

    if username and password:
        username = quote(username, safe="")
        password = quote(password, safe="")

        return f"socks5://{username}:{password}@{host}:{port}"

    return f"socks5://{host}:{port}"


PROXY_URL = get_proxy_url()