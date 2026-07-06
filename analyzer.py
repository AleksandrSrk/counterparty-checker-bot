"""
Analyzer — оркестратор. Дёргает все источники параллельно,
собирает карточку и вывод нейронки.

Публичный интерфейс (используется bot.py):
  fetch_and_analyze(query)  → (raw_json_str, html_card_with_conclusion)
  search_parties(query)     → list[dict]
  classify_and_respond(text, history) → (intent, content)
  SEPARATOR                 → строка-разделитель карточки и вывода
"""

import json
import asyncio
import os
from datetime import date

from dotenv import load_dotenv

load_dotenv()

from sources.dadata     import call_dadata_tool, search_parties      # noqa: E402
from sources.datanewton import get_all as dn_get_all                 # noqa: E402
from sources.ofdata     import get_all as od_get_all                 # noqa: E402
from sources.checko     import get_all as ck_get_all                 # noqa: E402
from sources.reputation import get_all as rep_get_all                # noqa: E402
from core.card_builder  import build_card                            # noqa: E402
from core.merger        import build_llm_summary, merge_od_ck        # noqa: E402
from core.llm           import llm, classify_and_respond             # noqa: E402

SEPARATOR = "---ВЫВОД---"


async def fetch_and_analyze(query: str) -> tuple[str, str]:
    """
    Основная функция.
    1. Тянет dadata (синхронно — нужен ИНН/ОГРН для остальных)
    2. Параллельно тянет DataNewton + OFData
    3. Строит карточку
    4. Формирует вывод нейронки
    """
    # ── Шаг 1: Dadata ─────────────────────────────────────────────────────────
    try:
        dd_raw = await call_dadata_tool("find_party", {"query": query})
        if not isinstance(dd_raw, dict):
            raise ValueError(f"dadata вернул: {dd_raw}")
    except Exception:
        dd_raw = {}

    d    = dd_raw.get("data") or {}
    inn  = d.get("inn") or query
    ogrn = d.get("ogrn") or None

    # ── Шаг 2: Параллельно все остальные источники ────────────────────────────
    paid_enabled = os.getenv("REPUTATION_PAID", "").lower() == "true"

    gather_tasks = [
        dn_get_all(inn, ogrn=ogrn),
        od_get_all(inn),
        ck_get_all(inn),
    ]
    if paid_enabled:
        gather_tasks.append(rep_get_all(inn))

    results = await asyncio.gather(*gather_tasks)
    dn_data = results[0]
    od_raw  = results[1]
    ck_raw  = results[2]
    rep_data = results[3] if paid_enabled else {}

    # Мержим ofdata + checko: если ofdata вернул None — берём checko
    od_data = merge_od_ck(od_raw, ck_raw)

    # ── Шаг 3: Карточка ───────────────────────────────────────────────────────
    card = build_card(dd_raw, dn_data, od_data)

    # ── Шаг 4: Саммари + вывод нейронки ──────────────────────────────────────
    summary, gap_note = build_llm_summary(dd_raw, dn_data, od_data)

    conclusion = await llm(
        f"Сегодня {date.today().strftime('%d.%m.%Y')}.\n\n"
        f"Данные по компании:\n{summary}\n\n"
        f"{gap_note}"
        "Напиши вывод для бизнесмена — стоит ли работать с этой компанией. "
        "3-5 предложений, простым языком без жаргона. "
        "Опирайся только на факты выше. "
        "Если финансовые данные устарели — скажи прямо. "
        "Если есть ФССП — уточни: компания может быть как должником так и взыскателем. "
        "Если данных о роли нет — так и напиши: неизвестно кто должник. "
        "Если есть блокировки счетов или банкротство — это однозначный красный флаг. "
        "Если всё чисто — скажи что чисто. "
        "Госконтракты и лизинги — признак реально работающей компании. "
        "Без тегов, без markdown, только текст."
    )

    raw_data = json.dumps(dd_raw, ensure_ascii=False, indent=2)
    return raw_data, f"{card}\n\n{SEPARATOR}\n\n{conclusion.strip()}"
