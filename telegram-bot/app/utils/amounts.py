import re


def parse_amount(value: str) -> int | None:
    value = value.strip()

    # Поддерживаем:
    # 8900
    # 8 900
    # 8.900

    if not re.fullmatch(r"\d+(?:[ .]\d{3})*", value):
        return None

    normalized = value.replace(" ", "").replace(".", "")

    amount = int(normalized)

    if amount <= 0:
        return None

    return amount


def format_amount(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") 