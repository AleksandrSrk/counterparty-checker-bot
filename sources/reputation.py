"""
Репутация API (api.reputation.ru)
Авторизация: заголовок Authorization: {ApiKey}
Все запросы платные кроме /entities/id (0.00).

Структура:
1. Сначала бесплатно получаем EntityId по ИНН
2. Затем дёргаем платные эндпоинты параллельно (только если баланс > 0)

Если баланс 0 — дёргаем только бесплатные эндпоинты.
"""

import os
import asyncio
import httpx
from dotenv import load_dotenv

load_dotenv()

_KEY  = os.getenv("REPUTATION_API_KEY", "")
_BASE = "https://api.reputation.ru"
_TIMEOUT = 15


def _available() -> bool:
    return bool(_KEY and _KEY.strip())


def _headers() -> dict:
    return {
        "Authorization": _KEY,
        "Content-Type": "application/json",
    }


def _skip(status: int) -> bool:
    """402 = нет денег на счёте, 401 = неверный ключ, 403 = нет доступа."""
    return status in (401, 402, 403)


async def _get(path: str, params: dict = None) -> dict | None:
    if not _available():
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False) as c:
            r = await c.get(f"{_BASE}{path}", headers=_headers(), params=params or {})
            if _skip(r.status_code):
                return None
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


async def _post(path: str, body: dict = None) -> dict | None:
    if not _available():
        return None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False) as c:
            r = await c.post(f"{_BASE}{path}", headers=_headers(), json=body or {})
            if _skip(r.status_code):
                return None
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


# ── Бесплатные эндпоинты ──────────────────────────────────────────────────────

async def get_entity_id(inn: str) -> tuple[str, str] | tuple[None, None]:
    """
    Бесплатно! Получить внутренний EntityId по ИНН.
    Возвращает (entity_id, entity_type) или (None, None).
    entity_type: "Company" / "Entrepreneur" / "Person"
    """
    r = await _get("/api/v1/entities/id", {"inn": inn})
    if not r:
        return None, None
    items = r.get("Items") or r.get("items") or []
    if not items:
        return None, None
    first = items[0]
    return first.get("Id") or first.get("id"), first.get("Type") or first.get("type")


async def get_finance_periods(entity_id: str) -> dict | None:
    """Бесплатно! Периоды финансовой отчётности."""
    return await _get("/api/v2/finance/periods", {"id": entity_id})


# ── Платные эндпоинты (работают только при наличии баланса) ──────────────────

async def get_company(entity_id: str) -> dict | None:
    """0.17₽ — Карточка компании."""
    return await _get("/api/v1/entities/company", {"id": entity_id})


async def get_fssp(entity_id: str) -> dict | None:
    """0.33₽ — Исполнительные производства ФССП с деталями."""
    return await _get("/api/v1/fssp/proceedings", {"id": entity_id, "limit": 10})


async def get_arbitr(entity_id: str) -> dict | None:
    """0.22₽ — Арбитражные дела."""
    return await _post("/api/v1/arbitr", {"id": entity_id, "limit": 10})


async def get_taxes_arrears(entity_id: str) -> dict | None:
    """0.33₽ — Налоговые задолженности."""
    return await _get("/api/v3/taxes/arrears", {"id": entity_id})


async def get_finances(entity_id: str) -> dict | None:
    """0.55₽ — Финансовая отчётность."""
    return await _get("/api/v2/finance/reports", {"id": entity_id})


async def get_inspections(entity_id: str) -> dict | None:
    """0.33₽ — Проверки."""
    return await _get("/api/v1/inspections", {"id": entity_id, "limit": 5})


async def get_licenses(entity_id: str) -> dict | None:
    """0.33₽ — Лицензии."""
    return await _get("/api/v1/licenses", {"id": entity_id})


async def get_bankruptcy_messages(entity_id: str) -> dict | None:
    """0.17₽ — Сообщения о банкротстве."""
    return await _post("/api/v2/bankruptcy/messages", {"id": entity_id, "limit": 5})


async def get_related_entities(entity_id: str) -> dict | None:
    """0.33₽ — Связанные лица."""
    return await _get("/api/v1/relatedentities", {"id": entity_id})


async def get_registries(entity_id: str) -> dict | None:
    """0.55₽ — Сводная информация по реестрам (недобросовестные поставщики и др.)."""
    return await _get("/api/v1/registries/consolidatedinfo", {"id": entity_id})


async def get_contacts_phones(inn: str) -> dict | None:
    """1.10₽ — Телефоны компании."""
    entity_id, entity_type = await get_entity_id(inn)
    if not entity_id:
        return None
    return await _get("/api/v2/contacts/phones",
                      {"entityId": entity_id, "entityType": entity_type})


async def get_contacts_emails(inn: str) -> dict | None:
    """1.10₽ — Email компании."""
    entity_id, entity_type = await get_entity_id(inn)
    if not entity_id:
        return None
    return await _get("/api/v2/contacts/emails",
                      {"entityId": entity_id, "entityType": entity_type})


async def get_belarus(inn: str) -> dict | None:
    """0.33₽ — Компании Беларуси по УНП."""
    return await _get("/api/v2/belarus", {"inn": inn})


async def get_kazakhstan(inn: str) -> dict | None:
    """0.33₽ — Компании Казахстана по БИН."""
    return await _get("/api/v2/kazakhstan", {"inn": inn})


# ── Главная функция ───────────────────────────────────────────────────────────

async def get_all(inn: str) -> dict:
    """
    1. Бесплатно получаем EntityId (0.00₽)
    2. Бесплатно получаем периоды финансов (0.00₽)
    3. Платные эндпоинты — только если REPUTATION_PAID=true в .env

    Чтобы включить платные запросы: добавь REPUTATION_PAID=true в .env
    """
    if not _available():
        return {}

    entity_id, entity_type = await get_entity_id(inn)
    if not entity_id:
        return {"entity_id": None}

    result = {
        "entity_id":   entity_id,
        "entity_type": entity_type,
    }

    # Бесплатные всегда
    result["finance_periods"] = await get_finance_periods(entity_id)

    # Платные — только если явно включены
    paid_enabled = os.getenv("REPUTATION_PAID", "").lower() == "true"
    if not paid_enabled:
        return result

    paid = await asyncio.gather(
        get_company(entity_id),
        get_fssp(entity_id),
        get_arbitr(entity_id),
        get_taxes_arrears(entity_id),
        get_finances(entity_id),
        get_inspections(entity_id),
        get_licenses(entity_id),
        get_bankruptcy_messages(entity_id),
        get_registries(entity_id),
        return_exceptions=False,
    )
    result.update({
        "company":         paid[0],
        "fssp":            paid[1],
        "arbitr":          paid[2],
        "taxes_arrears":   paid[3],
        "finances":        paid[4],
        "inspections":     paid[5],
        "licenses":        paid[6],
        "bankruptcy_msgs": paid[7],
        "registries":      paid[8],
    })
    return result
