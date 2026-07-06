"""
Merger — объединяет данные из разных источников в единый нормализованный dict.
Правила:
  - Только один источник имеет данные → берём его (с пометкой источника если не dadata)
  - Оба есть, совпадают → одно значение
  - Оба есть, расходятся → показываем оба с указанием источника
  - Никто не имеет → "нет данных"

Также здесь: build_llm_summary — формирует текстовый саммари для нейронки.
"""

from datetime import date
from core.formatters import fmt_money


# ── Источники ─────────────────────────────────────────────────────────────────

SOURCE_LABELS = {
    "dd":  "Dadata",
    "dn":  "DataNewton",
    "od":  "OFData",
}


def _normalize(s: str) -> str:
    """Нормализует строку для сравнения."""
    import re
    s = s.lower()
    s = re.sub(r'г\.о\.?\s*(город\s*)?', '', s)
    s = re.sub(r'\bгород\s+', '', s)
    s = re.sub(r'\b([а-яё]{1,5})\.\s*', r'\1 ', s)
    s = re.sub(r'[,.\s]+', ' ', s)
    return s.strip()


def _addr_similar(a: str, b: str) -> bool:
    """
    Сравнивает два адреса по значимым словам.
    Считаем одинаковыми если короткий адрес полностью содержится в длинном
    (по набору значимых слов длиннее 2 символов).
    """
    stop = {'г', 'ул', 'пр', 'пр-т', 'д', 'стр', 'оф', 'офис', 'обл', 'область', 'край'}
    def words(s):
        return {w for w in _normalize(s).split() if len(w) > 2 and w not in stop}
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    shorter, longer = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    # Если 80%+ слов короткого адреса есть в длинном — считаем одинаковыми
    common = shorter & longer
    return len(common) / len(shorter) >= 0.8


def merge_field(*source_values: tuple[str, any]) -> str:
    """
    Принимает список (source_key, value).
    source_key — 'dd', 'dn', 'od' и т.д.
    Возвращает отформатированную строку для HTML карточки.
    """
    present = [(k, str(v).strip()) for k, v in source_values
               if v is not None and str(v).strip() not in ("", "—", "нет данных")]

    if not present:
        return "нет данных"
    if len(present) == 1:
        k, v = present[0]
        label = SOURCE_LABELS.get(k, k)
        suffix = f" <i>({label})</i>" if k != "dd" else ""
        return f"{v}{suffix}"

    # Группируем похожие значения
    groups: list[list[tuple[str, str]]] = []
    for k, v in present:
        placed = False
        for group in groups:
            rep_v = group[0][1]
            if _normalize(v) == _normalize(rep_v) or _addr_similar(v, rep_v):
                group.append((k, v))
                placed = True
                break
        if not placed:
            groups.append([(k, v)])

    if len(groups) == 1:
        # Все похожи — берём от приоритетного источника
        all_pairs = groups[0]
        for preferred in ("dd", "od", "dn"):
            for k, v in all_pairs:
                if k == preferred:
                    return v
        return all_pairs[0][1]

    # Реально разные — показываем все группы
    parts = []
    for group in groups:
        for preferred in ("dd", "od", "dn"):
            for k, v in group:
                if k == preferred:
                    parts.append(f"{v} <i>({SOURCE_LABELS.get(k, k)})</i>")
                    break
    return " / ".join(parts)


def _normalize_phone(p: str) -> str:
    """
    Нормализует телефон к формату +7XXXXXXXXXX.
    Возвращает None если номер невалидный (меньше 10 цифр).
    """
    import re
    digits = re.sub(r'\D', '', p)
    if len(digits) < 10:
        return None  # мусор — добавочные, неполные номера
    if len(digits) == 11 and digits[0] in ('7', '8'):
        digits = '7' + digits[1:]
    elif len(digits) == 10:
        digits = '7' + digits
    else:
        return None  # непонятный формат
    return f"+{digits}"


def _dedup_phones(*phone_strings: str) -> tuple[str, str]:
    """
    Принимает несколько строк с телефонами (через запятую),
    нормализует, дедуплицирует.
    Возвращает (valid_phones, other_phones) — нормальные и непонятные отдельно.
    """
    import re
    valid = {}   # norm → norm
    other = {}   # raw → raw (дедупл по raw)
    for phone_str in phone_strings:
        if not phone_str:
            continue
        for p in phone_str.split(','):
            p = p.strip()
            if not p:
                continue
            norm = _normalize_phone(p)
            if norm and norm not in valid:
                valid[norm] = norm
            elif not norm:
                # Мусор — оставляем только цифры для читаемости
                digits_only = re.sub(r'\D', '', p)
                if digits_only and digits_only not in other:
                    other[digits_only] = digits_only
    valid_str = ", ".join(valid.values()) if valid else "нет данных"
    other_str = ", ".join(other.values()) if other else ""
    return valid_str, other_str


def _dedup_emails(*email_strings: str) -> str:
    """
    Принимает несколько строк с email'ами (через запятую),
    дедуплицирует — считает одинаковыми адреса различающиеся только _ vs -.
    """
    import re
    seen = {}  # norm_key → original
    for email_str in email_strings:
        if not email_str:
            continue
        for e in email_str.split(','):
            e = e.strip()
            if not e or '@' not in e:
                continue
            # Нормализуем для сравнения: нижний регистр, _ и - считаем одинаковыми
            norm = re.sub(r'[-_]', '', e.lower())
            if norm not in seen:
                seen[norm] = e.lower()
    if not seen:
        return "нет данных"
    return ", ".join(seen.values())

def extract_ofdata_contacts(od: dict) -> dict:
    """Вытаскивает контакты из ответа ofdata /company."""
    if not od or not isinstance(od, dict):
        return {}
    data = od.get("data") or {}
    if not isinstance(data, dict):
        return {}
    contacts = data.get("Контакты") or {}
    phones = contacts.get("Тел") or []
    emails = contacts.get("Емэйл") or []
    site   = contacts.get("ВебСайт") or None
    return {
        "phones": ", ".join(phones) if phones else None,
        "emails": ", ".join(emails) if emails else None,
        "site":   site,
    }


def extract_ofdata_risks(od: dict) -> dict:
    """Вытаскивает флаги риска из ofdata."""
    if not od or not isinstance(od, dict):
        return {}
    data = od.get("data") or {}
    if not isinstance(data, dict):
        return {}
    return {
        "bad_supplier":         data.get("НедобПост", False),
        "bad_supplier_records": data.get("НедобПостЗап") or [],
        "mass_director":        data.get("МассРуковод", False),
        "mass_address":         data.get("МассУчред", False),
        "disqualified":         data.get("ДисквЛица", False),
        "tax_regime":           (data.get("Налоги") or {}).get("ОсобРежим") or [],
        "tax_debt":             (data.get("Налоги") or {}).get("СумНедоим"),
    }


def extract_ofdata_finances(od_finances: dict) -> dict:
    """Извлекает последний год финансов из ofdata /finances."""
    if not od_finances:
        return {}
    data = od_finances.get("data") or {}
    if not data or not isinstance(data, dict):
        return {}
    # Ключи — годы как строки, берём последний
    # Фильтруем только числовые ключи (годы), игнорируем мета-поля
    year_keys = [k for k in data.keys() if str(k).isdigit()]
    if not year_keys:
        return {}
    year = sorted(year_keys, reverse=True)[0]
    row = data[year]
    if not isinstance(row, dict):
        return {}
    return {
        "year":    year,
        "revenue": row.get("2110"),
        "profit":  row.get("2400"),
    }


# ── LLM саммари ───────────────────────────────────────────────────────────────

def build_llm_summary(
    dd_raw: dict,
    dn_data: dict,
    od_data: dict,
) -> tuple[str, str]:
    """
    Собирает текстовый саммари для нейронки + gap_note про устаревшие данные.
    Возвращает (summary, gap_note).
    """
    d   = dd_raw.get("data") or {}
    fin = d.get("finance") or {}

    # Базовые поля из dadata
    lines = [
        f"Компания: {(d.get('name') or {}).get('short_with_opf') or dd_raw.get('value', '—')}",
        f"Статус: {(d.get('state') or {}).get('status', '—')}",
        f"Директор: {(d.get('management') or {}).get('name', '—')}",
        f"Сотрудников: {d.get('employee_count', '—')}",
        f"Доходы dadata ({fin.get('year', '?')}): {fmt_money(fin.get('income'))}",
        f"Долги dadata: {fmt_money(fin.get('debt')) if fin.get('debt') else 'нет'}",
    ]

    # DataNewton дополнения
    dn_fin   = dn_data.get("finance") or {}
    dn_rows  = dn_fin.get("data") or dn_fin.get("items") or []
    if dn_rows:
        r = dn_rows[0]
        lines.append(
            f"DataNewton финансы ({r.get('year','?')}): "
            f"выручка {fmt_money(r.get('revenue') or r.get('income'))}, "
            f"прибыль {fmt_money(r.get('net_profit') or r.get('profit'))}"
        )

    dn_score = (dn_data.get("scoring") or {})
    score_val = dn_score.get("score") or dn_score.get("value")
    if score_val is not None:
        lines.append(f"Скоринг надёжности: {score_val}")

    risk_items = (dn_data.get("risks") or {}).get("data") or []
    risk_strs  = [r.get("name") or r.get("description") or "" for r in risk_items[:5]]
    risk_strs  = [s for s in risk_strs if s]
    if risk_strs:
        lines.append(f"Риски DataNewton: {'; '.join(risk_strs)}")

    bankr_total = (dn_data.get("bankruptcy") or {}).get("total") or 0
    if bankr_total:
        lines.append(f"Банкротство: {bankr_total} записей")

    blocked = (dn_data.get("blocked_accounts") or {}).get("total") or 0
    if blocked:
        lines.append(f"Блокировки счетов: {blocked}")

    fssp      = dn_data.get("fssp") or {}
    fssp_tot  = fssp.get("total") or len(fssp.get("data") or [])
    fssp_sum  = sum(float(i.get("amount") or 0) for i in (fssp.get("data") or []))
    if fssp_tot:
        lines.append(f"ФССП: {fssp_tot} производств" + (f", ~{fmt_money(fssp_sum)}" if fssp_sum else ""))

    arb_tot = (dn_data.get("arbitration") or {}).get("total") or 0
    if arb_tot:
        lines.append(f"Арбитражных дел: {arb_tot}")

    court_tot = (dn_data.get("court_cases") or {}).get("total") or 0
    if court_tot:
        lines.append(f"Дел СОЮ: {court_tot}")

    tax_debt = (dn_data.get("tax_info") or {}).get("debt")
    if tax_debt:
        lines.append(f"Налоговая задолженность: {fmt_money(tax_debt)}")

    gc_tot = (dn_data.get("gov_contracts") or {}).get("total") or 0
    if gc_tot:
        lines.append(f"Госконтракты: {gc_tot}")

    leases_tot = (dn_data.get("lease_contracts") or {}).get("total") or 0
    if leases_tot:
        lines.append(f"Лизинговых договоров: {leases_tot}")

    # OFData дополнения
    od_risks = extract_ofdata_risks(od_data.get("company"))
    if od_risks.get("bad_supplier"):
        records = od_risks["bad_supplier_records"]
        lines.append(f"⛔ РЕЕСТР НЕДОБРОСОВЕСТНЫХ ПОСТАВЩИКОВ: {len(records)} записей")
    if od_risks.get("mass_director"):
        lines.append("Массовый директор (признак фирмы-однодневки)")
    if od_risks.get("mass_address"):
        lines.append("Массовый адрес регистрации")
    if od_risks.get("disqualified"):
        lines.append("Дисквалифицированные лица в руководстве")
    if od_risks.get("tax_regime"):
        lines.append(f"Налоговый режим: {', '.join(od_risks['tax_regime'])}")
    if od_risks.get("tax_debt"):
        lines.append(f"Налоговая недоимка (OFData): {fmt_money(od_risks['tax_debt'])}")

    od_fin = extract_ofdata_finances(od_data.get("finances"))
    if od_fin:
        lines.append(
            f"OFData финансы ({od_fin['year']}): "
            f"выручка {fmt_money(od_fin.get('revenue'))}, "
            f"прибыль {fmt_money(od_fin.get('profit'))}"
        )

    od_fssp = od_data.get("enforcements") or {}
    od_fssp_tot = (od_fssp.get("data") or {}).get("СтрВсего") or 0
    if od_fssp_tot:
        lines.append(f"ФССП (OFData): {od_fssp_tot} производств")

    # gap_note — про устаревшие финансы
    current_year = date.today().year
    fin_year_int = int(fin["year"]) if fin.get("year") and str(fin.get("year")).isdigit() else None
    gap_note = ""
    if fin_year_int:
        missing = list(range(fin_year_int + 1, current_year + 1))
        confirmed_zero = [y for y in missing if y < current_year - 1]
        maybe_late     = [y for y in missing if y >= current_year - 1]
        note_lines = []
        if confirmed_zero:
            note_lines.append(
                f"За {', '.join(str(y) for y in confirmed_zero)} данных нет — "
                f"ПОДТВЕРЖДЁННАЯ нулевая отчётность, компания не имела выручки."
            )
        if maybe_late:
            note_lines.append(
                f"За {', '.join(str(y) for y in maybe_late)} данных пока нет — "
                f"возможно, отчётность ещё не поступила в базу."
            )
        if confirmed_zero:
            note_lines.append(
                f"Ты ОБЯЗАН написать прямо: компания не вела деятельность "
                f"минимум {len(confirmed_zero)} лет ({confirmed_zero[0]}–{confirmed_zero[-1]})."
            )
        if note_lines:
            gap_note = "КРИТИЧЕСКИ ВАЖНО:\n" + "\n".join(note_lines) + "\n\n"

    return "\n".join(lines), gap_note


# ── Мерж OFData + Checko ──────────────────────────────────────────────────────

def _has_records(val: dict) -> bool:
    """Проверяет есть ли реальные записи в ответе ofdata/checko."""
    if not val or not isinstance(val, dict):
        return False
    data = val.get("data")
    if not data:
        return False
    if isinstance(data, dict):
        records = data.get("Записи") or []
        return len(records) > 0
    if isinstance(data, list):
        return len(data) > 0
    return True  # finances — dict с годами


def merge_od_ck(od: dict, ck: dict) -> dict:
    """
    Объединяет результаты ofdata и checko.
    Приоритет checko если:
    - ofdata вернул None, ИЛИ
    - ofdata вернул данные но Записи пустые (бесплатный тариф — счётчик есть, деталей нет)
    """
    keys = {"company", "finances", "enforcements", "contracts", "inspections", "legal_cases"}
    result = {}
    for key in keys:
        od_val = od.get(key) if isinstance(od, dict) else None
        ck_val = ck.get(key) if isinstance(ck, dict) else None

        if od_val is None:
            result[key] = ck_val
        elif key == "company":
            # company всегда берём ofdata если есть (структура та же)
            result[key] = od_val
        elif _has_records(od_val):
            # ofdata реально отдал записи — берём его
            result[key] = od_val
        elif ck_val is not None:
            # ofdata вернул пустые записи — пробуем checko
            result[key] = ck_val
        else:
            result[key] = od_val
    return result
