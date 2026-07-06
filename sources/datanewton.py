"""
DataNewton API client.
Тянет все полезные данные по ИНН/ОГРН параллельно.
Если эндпоинт недоступен по тарифу (401, 402, 403, 409) — возвращает None, не падает.
"""

import os
import asyncio
import httpx
from dotenv import load_dotenv

load_dotenv()

DN_KEY = os.getenv("DATANEWTON_API_KEY", "")
DN_BASE = "https://api.datanewton.ru"
TIMEOUT = 15


def _available() -> bool:
    return bool(DN_KEY and DN_KEY.strip())


def _skip(status: int) -> bool:
    """True если эндпоинт закрыт тарифом или rate limit — молча пропускаем."""
    return status in (401, 402, 403, 409, 429)


async def _get(path: str, params: dict = None) -> dict | None:
    if not _available():
        return None
    p = {"key": DN_KEY}
    if params:
        p.update(params)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
            r = await c.get(f"{DN_BASE}{path}", params=p)
            if _skip(r.status_code):
                return None
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


async def _post(path: str, body: dict) -> dict | None:
    if not _available():
        return None
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as c:
            r = await c.post(f"{DN_BASE}{path}", params={"key": DN_KEY}, json=body)
            if _skip(r.status_code):
                return None
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


# ── Отдельные эндпоинты ────────────────────────────────────────────────────────

async def get_counterparty(inn: str) -> dict | None:
    """Общая информация о контрагенте."""
    return await _get("/api_ext/v1/counterparty", {"inn": inn})


async def get_finance(inn: str) -> dict | None:
    """Финансовые показатели (многолетняя динамика)."""
    return await _get("/api_ext/v1/finance", {"inn": inn})


async def get_risks(inn: str) -> dict | None:
    """Риски компании."""
    return await _get("/api_ext/v1/risks", {"inn": inn})


async def get_scoring(inn: str) -> dict | None:
    """Скоринговый балл надёжности."""
    return await _get("/api_ext/v1/scoring", {"inn": inn})


async def get_bankruptcy(inn: str) -> dict | None:
    """Банкротство."""
    return await _get("/api_ext/v1/bankruptcy", {"inn": inn, "limit": 5, "offset": 0})


async def get_blocked_accounts(inn: str) -> dict | None:
    """Блокировки счетов."""
    return await _get("/api_ext/v1/blockedBankAccounts", {"inn": inn})


async def get_corporate_actions(inn: str, ogrn: str = None) -> dict | None:
    """Корпоративные действия (смена директора, учредителей, адреса и т.д.)."""
    p = {"inn": inn, "limit": 10, "offset": 0, "order": "desc"}
    if ogrn:
        p["ogrn"] = ogrn
    return await _get("/api_ext/v1/corporateActions", p)


async def get_lease_contracts(inn: str) -> dict | None:
    """Договоры лизинга."""
    return await _get("/api_ext/v1/lease-contracts", {
        "inn": inn, "limit": 10, "offset": 0, "order": "desc"
    })


async def get_tax_info(inn: str) -> dict | None:
    """Налоги и штрафы (задолженности ФНС)."""
    return await _get("/api_ext/v1/taxInfo", {"inn": inn})


async def get_paid_taxes(inn: str) -> dict | None:
    """Уплаченные налоги."""
    return await _get("/api_ext/v1/paidTaxes", {"inn": inn})


async def get_inspections(inn: str) -> dict | None:
    """Проверки (плановые и внеплановые)."""
    return await _get("/api_ext/v1/inspections", {
        "inn": inn, "limit": 5, "offset": 0, "date_sort_order": "desc"
    })


async def get_government_contracts(inn: str) -> dict | None:
    """Госконтракты."""
    return await _get("/api_ext/v1/governmentContracts", {
        "inn": inn, "limit": 5, "offset": 0, "order": "desc", "sort": "date"
    })


async def get_arbitration(inn: str) -> dict | None:
    """Арбитражные дела."""
    return await _get("/api_ext/v1/arbitration-cases", {
        "inn": inn, "limit": 5, "offset": 0
    })


async def get_sro(inn: str) -> dict | None:
    """Членство в СРО."""
    return await _get("/api_ext/v1/sroMembership", {"inn": inn})


async def get_licenses(inn: str) -> dict | None:
    """Лицензии. (у этого эндпоинта нет параметров — общий справочник, пропускаем)"""
    return None  # не применимо к конкретному ИНН


async def get_nko(inn: str) -> dict | None:
    """Реестр НКО."""
    return await _get("/api_ext/v1/nkoReestr", {"inn": inn})


async def get_links(inn: str, ogrn: str = None) -> dict | None:
    """Связанные компании и физлица (v2)."""
    if not ogrn:
        return None
    return await _get("/api_ext/v2/links", {"ogrn": ogrn, "level": 1})


async def get_registration_docs(inn: str) -> dict | None:
    """Документы на госрегистрацию."""
    return await _get("/api_ext/v1/registration-docs", {"inn": inn})


async def get_fssp(inn: str) -> dict | None:
    """Исполнительные производства (ФССП)."""
    return await _post("/api_ext/v1/fssp", {"inn": inn, "limit": 5, "offset": 0})


async def get_leases(inn: str) -> dict | None:
    """Реестр лизингов (в которых компания участвует как лизингополучатель)."""
    return await _post("/api_ext/v1/leases", {
        "inn": inn, "limit": 5, "offset": 0
    })


async def get_court_cases(inn: str) -> dict | None:
    """Дела общей юрисдикции (СОЮ)."""
    return await _post("/api_ext/v1/courtCases", {
        "inn": inn, "limit": 5, "offset": 0
    })


async def get_products(inn: str) -> dict | None:
    """Сертификаты и декларации соответствия."""
    return await _post("/api_ext/v1/products", {
        "inn": inn, "limit": 5, "offset": 0
    })


async def get_vacancies(inn: str) -> dict | None:
    """Вакансии (hh.ru + ТрудВсем)."""
    return await _post("/api_ext/v1/vacancies", {
        "inn": inn, "limit": 5, "offset": 0,
        "filter": {"only_active": True}
    })


# ── Главная функция — всё параллельно ─────────────────────────────────────────

async def get_all(inn: str, ogrn: str = None) -> dict:
    """
    Запускает все полезные запросы параллельно.
    Возвращает словарь {ключ: данные | None}.
    None = недоступно по тарифу, ошибка или не применимо.
    """
    results = await asyncio.gather(
        get_counterparty(inn),
        get_finance(inn),
        get_risks(inn),
        get_scoring(inn),
        get_bankruptcy(inn),
        get_blocked_accounts(inn),
        get_corporate_actions(inn, ogrn),
        get_lease_contracts(inn),
        get_tax_info(inn),
        get_paid_taxes(inn),
        get_inspections(inn),
        get_government_contracts(inn),
        get_arbitration(inn),
        get_sro(inn),
        get_nko(inn),
        get_links(inn, ogrn),
        get_registration_docs(inn),
        get_fssp(inn),
        get_leases(inn),
        get_court_cases(inn),
        get_products(inn),
        get_vacancies(inn),
        return_exceptions=False,
    )
    return {
        "counterparty":       results[0],
        "finance":            results[1],
        "risks":              results[2],
        "scoring":            results[3],
        "bankruptcy":         results[4],
        "blocked_accounts":   results[5],
        "corporate_actions":  results[6],
        "lease_contracts":    results[7],
        "tax_info":           results[8],
        "paid_taxes":         results[9],
        "inspections":        results[10],
        "gov_contracts":      results[11],
        "arbitration":        results[12],
        "sro":                results[13],
        "nko":                results[14],
        "links":              results[15],
        "reg_docs":           results[16],
        "fssp":               results[17],
        "leases":             results[18],
        "court_cases":        results[19],
        "products":           results[20],
        "vacancies":          results[21],
    }
