"""
Базовые форматтеры — деньги, даты, ФИО.
Используются во всём проекте, никаких зависимостей.
"""

from datetime import datetime, timezone


def fmt_money(value) -> str:
    if value is None:
        return "нет данных"
    try:
        v = int(float(value))
        return f"{v:,}".replace(",", "\u00a0") + " ₽"
    except (ValueError, TypeError):
        return "нет данных"


def fmt_date(ts_ms) -> str:
    """Миллисекунды → дд.мм.гггг."""
    if not ts_ms:
        return "нет данных"
    try:
        return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%d.%m.%Y")
    except Exception:
        return "нет данных"


def fmt_date_str(s: str) -> str:
    """ISO строка 'YYYY-MM-DD' → 'дд.мм.гггг'."""
    if not s:
        return "нет данных"
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except Exception:
        return s[:10]


def fmt_fio(fio: dict) -> str:
    surname = fio.get("surname") or ""
    first   = fio.get("name") or ""
    patr    = fio.get("patronymic") or ""
    initials = (f" {first[0]}." if first else "") + (f"{patr[0]}." if patr else "")
    return (surname + initials).strip() or "—"
