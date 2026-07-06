"""
OFData source — ЕГРЮЛ/ЕГРИП + контакты + флаги риска.
Бесплатно отдаёт: карточку компании с контактами, реестр недобросовестных поставщиков,
флаги массового директора/адреса, налоговый режим.
Ключ: OFDATA_API_KEY в .env
"""

import os
import asyncio
import httpx
from dotenv import load_dotenv

load_dotenv()

_KEY  = os.getenv("OFDATA_API_KEY", "")
_BASE = "https://api.ofdata.ru/v2"
_TIMEOUT = 15


def _available() -> bool:
    return bool(_KEY and _KEY.strip())


def _skip(status: int) -> bool:
    """True если закрыто тарифом."""
    return status in (401, 402, 403)


async def _get(path: str, params: dict = None) -> dict | None:
    if not _available():
        return None
    p = {"key": _KEY}
    if params:
        p.update(params)
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False) as c:
            r = await c.get(f"{_BASE}{path}", params=p)
            if _skip(r.status_code):
                return None
            r.raise_for_status()
            data = r.json()
            # ofdata возвращает {"data": {...}, "meta": {...}}
            # meta.status == "ok" значит успех
            if data.get("meta", {}).get("status") == "error":
                return None
            return data
    except Exception:
        return None


# ── Отдельные эндпоинты ───────────────────────────────────────────────────────

async def get_company(inn: str) -> dict | None:
    """
    Полная карточка из ЕГРЮЛ: статус, адрес, директор, учредители,
    контакты (телефоны, email), налоговый режим, флаги риска,
    реестр недобросовестных поставщиков.
    """
    return await _get("/company", {"inn": inn})


async def get_finances(inn: str) -> dict | None:
    """Финансовая отчётность (Росстат / ГИР БО)."""
    return await _get("/finances", {"inn": inn})


async def get_enforcements(inn: str) -> dict | None:
    """Исполнительные производства ФССП."""
    return await _get("/enforcements", {"inn": inn, "limit": 5})


async def get_contracts(inn: str) -> dict | None:
    """Госконтракты по 44-ФЗ и 223-ФЗ."""
    return await _get("/contracts", {"inn": inn, "limit": 5, "sort": "-date"})


async def get_inspections(inn: str) -> dict | None:
    """Проверки (реестр Генпрокуратуры)."""
    return await _get("/inspections", {"inn": inn, "limit": 5})


async def get_legal_cases(inn: str) -> dict | None:
    """Арбитражные дела (КАД)."""
    return await _get("/legal-cases", {"inn": inn, "limit": 5})


# ── Всё параллельно ───────────────────────────────────────────────────────────

async def get_all(inn: str) -> dict:
    """
    Запускает все запросы параллельно.
    None = ключ не задан, нет доступа по тарифу или ошибка.
    """
    results = await asyncio.gather(
        get_company(inn),
        get_finances(inn),
        get_enforcements(inn),
        get_contracts(inn),
        get_inspections(inn),
        get_legal_cases(inn),
        return_exceptions=False,
    )
    return {
        "company":      results[0],
        "finances":     results[1],
        "enforcements": results[2],
        "contracts":    results[3],
        "inspections":  results[4],
        "legal_cases":  results[5],
    }
