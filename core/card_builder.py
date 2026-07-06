"""
Card builder — строит итоговую HTML карточку для Telegram.
Принимает сырые данные всех источников, использует merger для объединения полей.
"""

from core.formatters import fmt_money, fmt_date, fmt_fio
from core.merger import merge_field, extract_ofdata_contacts, extract_ofdata_risks, _dedup_phones, _dedup_emails
from pathlib import Path
import json

# ОКVED справочник
_OKVED_PATH = Path(__file__).parent.parent / "okved.json"
_OKVED: dict[str, str] = json.loads(_OKVED_PATH.read_text(encoding="utf-8")) if _OKVED_PATH.exists() else {}


def lookup_okved(code: str) -> str:
    if not code:
        return "нет данных"
    for c in [code, code.rsplit(".", 1)[0] if "." in code else None]:
        if c and c in _OKVED:
            return _OKVED[c]
    return code


def _founders_str(founders: list) -> str:
    if not founders:
        return "нет данных"
    parts = []
    for f in founders[:3]:
        fn = f.get("name") or fmt_fio(f.get("fio") or {})
        share = (f.get("share") or {}).get("value")
        if fn and fn != "—":
            parts.append(f"{fn} — {int(share)}%" if share else fn)
    result = ", ".join(parts) or "нет данных"
    if len(founders) > 3:
        result += " и др."
    return result


def _extra_blocks(dn: dict, od: dict, inn: str = "") -> str:
    """Дополнительные блоки: ФССП, арбитраж, риски, лизинги и т.д."""
    parts = []

    # OFData: реестр недобросовестных поставщиков
    od_company = od.get("company") or {}
    od_risks   = extract_ofdata_risks(od_company)
    if od_risks.get("bad_supplier"):
        recs = od_risks["bad_supplier_records"]
        parts.append(f"\n⛔ <b>Реестр недобросовестных поставщиков:</b> {len(recs)} записей")
        for rec in recs[:2]:
            date_s = rec.get("ДатаПуб", "")[:10]
            descr  = rec.get("ЗакупОпис") or rec.get("ЗаказНаимСокр") or "?"
            parts.append(f"  • {date_s} — {str(descr)[:80]}")

    # OFData: флаги риска
    risk_flags = []
    if od_risks.get("mass_director"):   risk_flags.append("массовый директор")
    if od_risks.get("mass_address"):    risk_flags.append("массовый адрес")
    if od_risks.get("disqualified"):    risk_flags.append("дисквалифицированные лица")
    if risk_flags:
        parts.append(f"\n⚠️ <b>Флаги риска:</b> {', '.join(risk_flags)}")

    # OFData: налоговый режим
    if od_risks.get("tax_regime"):
        parts.append(f"\n📑 <b>Налоговый режим:</b> {', '.join(od_risks['tax_regime'])}")

    # DataNewton: скоринг
    score = (dn.get("scoring") or {})
    score_val = score.get("score") or score.get("value")
    if score_val is not None:
        parts.append(f"\n🎯 <b>Скоринг надёжности:</b> {score_val}")

    # DataNewton: риски
    risk_items = (dn.get("risks") or {}).get("data") or (dn.get("risks") or {}).get("risks") or []
    if risk_items:
        parts.append(f"\n⚠️ <b>Риски DataNewton ({len(risk_items)}):</b>")
        for r in risk_items[:5]:
            name = r.get("name") or r.get("description") or "?"
            parts.append(f"  • {str(name)[:100]}")

    # Банкротство
    bankr_data = (dn.get("bankruptcy") or {}).get("data") or []
    bankr_total = (dn.get("bankruptcy") or {}).get("total") or len(bankr_data)
    if bankr_total:
        parts.append(f"\n🏳️ <b>Банкротство:</b> {bankr_total} записей")
        for b in bankr_data[:3]:
            d = (b.get("date") or b.get("published_date") or "")[:10]
            t = b.get("type") or b.get("stage") or "?"
            parts.append(f"  • {d} — {str(t)[:80]}")

    # Блокировки счетов
    bl_data  = (dn.get("blocked_accounts") or {}).get("data") or []
    bl_total = (dn.get("blocked_accounts") or {}).get("total") or len(bl_data)
    if bl_total:
        parts.append(f"\n🔒 <b>Блокировки счетов:</b> {bl_total}")
        for b in bl_data[:3]:
            d    = (b.get("date") or b.get("block_date") or "")[:10]
            bank = b.get("bank_name") or b.get("bank") or "?"
            parts.append(f"  • {d} — {str(bank)[:60]}")

    # Налоговая задолженность
    tax_debt = (dn.get("tax_info") or {}).get("debt") or (dn.get("tax_info") or {}).get("total_debt")
    if tax_debt:
        parts.append(f"\n💸 <b>Налоговая задолженность:</b> {fmt_money(tax_debt)}")

    # ФССП — DataNewton
    fssp_data  = (dn.get("fssp") or {}).get("data") or []
    fssp_total = (dn.get("fssp") or {}).get("total") or len(fssp_data)
    if fssp_total:
        fssp_sum = sum(float(i.get("amount") or i.get("debt_amount") or 0) for i in fssp_data)
        s = f", ~{fmt_money(fssp_sum)}" if fssp_sum else ""
        parts.append(f"\n🚨 <b>ФССП (DataNewton):</b> {fssp_total}{s}")
        for i in fssp_data[:3]:
            d    = (i.get("date") or i.get("start_date") or "")[:10]
            subj = i.get("subject") or i.get("type") or "?"
            amt  = i.get("amount") or i.get("debt_amount")
            a    = f" — {fmt_money(amt)}" if amt else ""
            parts.append(f"  • {d} — {str(subj)[:80]}{a}")

    # ФССП — OFData/Checko
    od_enf_data = (od.get("enforcements") or {}).get("data") or {}
    od_fssp_tot = od_enf_data.get("СтрВсего") or 0
    od_fssp_recs = od_enf_data.get("Записи") or []
    if od_fssp_tot and not fssp_total:
        fssp_sum_od = od_enf_data.get("Сумма") or 0
        s = f", ~{fmt_money(fssp_sum_od)}" if fssp_sum_od else ""
        parts.append(f"\n🚨 <b>ФССП:</b> {od_fssp_tot}{s}")
        for rec in od_fssp_recs[:3]:
            d    = (rec.get("Дата") or "")[:10]
            subj = rec.get("Предмет") or rec.get("Вид") or "?"
            amt  = rec.get("Сумма") or rec.get("ОстатокДолга")
            a    = f" — {fmt_money(amt)}" if amt else ""
            parts.append(f"  • {d} — {str(subj)[:80]}{a}")

    # Арбитраж — DataNewton
    arb_data  = (dn.get("arbitration") or {}).get("data") or []
    arb_total = (dn.get("arbitration") or {}).get("total") or len(arb_data)
    if arb_total:
        parts.append(f"\n⚖️ <b>Арбитраж (DataNewton):</b> {arb_total} дел")
        for c in arb_data[:3]:
            d    = (c.get("date") or c.get("start_date") or "")[:10]
            subj = c.get("subject") or c.get("category") or "без описания"
            amt  = c.get("amount") or c.get("sum")
            a    = f", {fmt_money(amt)}" if amt else ""
            parts.append(f"  • {d} — {str(subj)[:80]}{a}")

    # Арбитраж — OFData/Checko
    od_arb_data = (od.get("legal_cases") or {}).get("data") or {}
    od_arb_tot  = od_arb_data.get("СтрВсего") or 0
    od_arb_recs = od_arb_data.get("Записи") or []
    if od_arb_tot and not arb_total:
        parts.append(f"\n⚖️ <b>Арбитраж:</b> {od_arb_tot} дел")
        for rec in od_arb_recs[:5]:
            num  = rec.get("Номер") or "?"
            d    = (rec.get("Дата") or "")[:10]
            amt  = rec.get("Сумма")
            a    = f", {fmt_money(amt)}" if amt else ""
            # Ссылка: берём готовую или строим из UUID
            url  = rec.get("Ссылка") or ""
            uuid = rec.get("UUID") or ""
            if not url and uuid:
                url = f"https://kad.arbitr.ru/Card/{uuid}"
            elif not url and num != "?":
                # Формат А60-8477/2025 → ищем по номеру
                url = f"https://kad.arbitr.ru/Search?Text={num}"
            # Роль
            ists = [i.get("ИНН") for i in (rec.get("Ист") or [])]
            otvs = [i.get("ИНН") for i in (rec.get("Отв") or [])]
            role = "истец" if inn in ists else ("ответчик" if inn in otvs else "")
            role_str = f" [{role}]" if role else ""
            if url:
                parts.append(f'  • {d} <a href="{url}">{num}</a>{a}{role_str}')
            else:
                parts.append(f"  • {d} {num}{a}{role_str}")

    # Дела СОЮ
    court_data  = (dn.get("court_cases") or {}).get("data") or []
    court_total = (dn.get("court_cases") or {}).get("total") or len(court_data)
    if court_total:
        parts.append(f"\n🏛️ <b>Дела СОЮ:</b> {court_total}")
        for c in court_data[:2]:
            d    = (c.get("date") or "")[:10]
            subj = c.get("subject") or c.get("category") or "?"
            parts.append(f"  • {d} — {str(subj)[:80]}")

    # Корпоративные действия
    corp_data = (dn.get("corporate_actions") or {}).get("data") or []
    if corp_data:
        parts.append(f"\n🔄 <b>Корпоративные изменения:</b>")
        for i in corp_data[:5]:
            d = (i.get("date") or i.get("reg_date") or "")[:10]
            t = i.get("type_name") or i.get("type") or i.get("action") or "?"
            parts.append(f"  • {d} — {str(t)[:80]}")

    # Проверки — DataNewton
    insp_data  = (dn.get("inspections") or {}).get("data") or []
    insp_total = (dn.get("inspections") or {}).get("total") or len(insp_data)
    # Проверки — OFData
    od_insp_data = (od.get("inspections") or {}).get("data") or {}
    od_insp_tot  = od_insp_data.get("СтрВсего") or 0
    od_insp_recs = od_insp_data.get("Записи") or []
    combined_insp = insp_total or od_insp_tot
    if combined_insp:
        source_note = "" if insp_total else ""
        parts.append(f"\n🔍 <b>Проверки надзорных органов:</b> {combined_insp}")
        for i in insp_data[:3]:
            d   = (i.get("start_date") or i.get("date") or "")[:10]
            org = i.get("supervision") or i.get("organization") or "?"
            res = i.get("result") or i.get("status") or ""
            r   = f" → {res}" if res else ""
            parts.append(f"  • {d} — {str(org)[:60]}{r}")
        if not insp_total:
            for rec in od_insp_recs[:3]:
                d   = (rec.get("ДатаНач") or rec.get("Дата") or "")[:10]
                org = rec.get("ОргНаим") or rec.get("Орган") or "?"
                res = rec.get("Результат") or rec.get("Статус") or ""
                r   = f" → {res}" if res else ""
                parts.append(f"  • {d} — {str(org)[:60]}{r}")

    # Договоры лизинга
    lc_data  = (dn.get("lease_contracts") or {}).get("data") or []
    lc_total = (dn.get("lease_contracts") or {}).get("total") or len(lc_data)
    if lc_total:
        parts.append(f"\n🚛 <b>Договоры лизинга:</b> {lc_total}")
        for i in lc_data[:3]:
            d   = (i.get("lease_start") or i.get("date") or "")[:10]
            obj = i.get("object_name") or i.get("classifier_name") or "?"
            parts.append(f"  • {d} — {str(obj)[:60]}")

    # Госконтракты — DataNewton
    gc_data  = (dn.get("gov_contracts") or {}).get("data") or []
    gc_total = (dn.get("gov_contracts") or {}).get("total") or len(gc_data)
    # Госконтракты — OFData
    od_gc_data = (od.get("contracts") or {}).get("data") or {}
    od_gc_tot  = od_gc_data.get("СтрВсего") or 0
    combined_gc = gc_total or od_gc_tot
    if combined_gc:
        gc_sum = sum(float(i.get("price") or i.get("amount") or 0) for i in gc_data)
        s = f", ~{fmt_money(gc_sum)}" if gc_sum else ""
        source_note = "" if gc_total else " (OFData)"
        parts.append(f"\n📋 <b>Госконтракты{source_note}:</b> {combined_gc}{s}")
        for c in gc_data[:2]:
            d    = (c.get("date") or c.get("sign_date") or "")[:10]
            subj = c.get("subject") or c.get("name") or "?"
            amt  = c.get("price") or c.get("amount")
            a    = f" — {fmt_money(amt)}" if amt else ""
            parts.append(f"  • {d} — {str(subj)[:80]}{a}")

    # СРО
    sro_data = (dn.get("sro") or {}).get("data") or []
    if sro_data:
        parts.append(f"\n🏅 <b>Членство в СРО:</b>")
        for s in sro_data[:3]:
            name = s.get("sro_name") or s.get("name") or "?"
            st   = s.get("status") or ""
            parts.append(f"  • {str(name)[:80]}" + (f" ({st})" if st else ""))

    # Динамика финансов DataNewton
    fin_rows = (dn.get("finance") or {}).get("data") or (dn.get("finance") or {}).get("items") or []
    if len(fin_rows) > 1:
        parts.append(f"\n📊 <b>Динамика финансов (DataNewton):</b>")
        for row in fin_rows[:5]:
            y   = row.get("year", "?")
            rev = fmt_money(row.get("revenue") or row.get("income"))
            prf = fmt_money(row.get("net_profit") or row.get("profit"))
            parts.append(f"  • {y}: выручка {rev}, прибыль {prf}")

    # Вакансии
    vac_data  = (dn.get("vacancies") or {}).get("data") or []
    vac_total = (dn.get("vacancies") or {}).get("total") or len(vac_data)
    if vac_total:
        parts.append(f"\n👥 <b>Активные вакансии:</b> {vac_total}")
        for v in vac_data[:3]:
            title  = v.get("name") or v.get("position") or "?"
            salary = v.get("salary_from") or v.get("salary")
            s      = f" — от {fmt_money(salary)}" if salary else ""
            parts.append(f"  • {str(title)[:60]}{s}")

    # Сертификаты
    prod_total = (dn.get("products") or {}).get("total") or 0
    if prod_total:
        parts.append(f"\n✅ <b>Сертификаты/декларации:</b> {prod_total}")

    return "\n".join(parts)


def build_card(dd_raw: dict, dn_data: dict, od_data: dict) -> str:
    """
    Главная функция — строит полную HTML карточку.
    dd_raw  — ответ dadata find_party
    dn_data — словарь из sources/datanewton.get_all()
    od_data — словарь из sources/ofdata.get_all()
    """
    d    = dd_raw.get("data") or {}
    dn_cp = dn_data.get("counterparty") or {}
    _od_company_raw = od_data.get("company") or {}
    od_co = _od_company_raw.get("data") if isinstance(_od_company_raw, dict) else {}
    if not isinstance(od_co, dict):
        od_co = {}
    od_contacts = extract_ofdata_contacts(od_data.get("company"))

    # Название и статус
    name = (d.get("name") or {}).get("short_with_opf") or dd_raw.get("value") or "—"
    status = (d.get("state") or {}).get("status", "")
    status_str = {"ACTIVE": "✅ Активна", "LIQUIDATED": "❌ Ликвидирована"}.get(
        status, "⚠️ Реорганизована"
    )

    # ОКВЭД
    activity = lookup_okved(d.get("okved", "")) or (d.get("okved") or "нет данных")

    # Директор — мерж dadata + DataNewton + ofdata
    mgmt   = d.get("management") or {}
    dd_dir = mgmt.get("name") or None
    dn_dir = dn_cp.get("director") or dn_cp.get("manager_name") or None
    # ofdata: директор в списке Руковод
    od_dir = None
    od_rukov = od_co.get("Руковод") or []
    if od_rukov:
        od_dir = od_rukov[0].get("ФИО") or None
    dir_merged = merge_field(("dd", dd_dir), ("dn", dn_dir), ("od", od_dir))
    dir_post   = mgmt.get("post") or "ДИРЕКТОР"
    dir_since  = fmt_date(mgmt.get("start_date"))
    director   = f"{dir_merged}, {dir_post}, с {dir_since}" if dir_merged != "нет данных" else "нет данных"

    reg_date = fmt_date((d.get("state") or {}).get("registration_date"))
    capital  = fmt_money((d.get("capital") or {}).get("value"))
    founders_s = _founders_str(d.get("founders") or [])

    # Сотрудники
    dd_emp = str(d.get("employee_count")) if d.get("employee_count") is not None else None
    dn_emp = str(dn_cp.get("employees_count") or dn_cp.get("employee_count") or "") or None
    od_emp = str(od_co.get("СЧР") or "") or None
    employees = merge_field(("dd", dd_emp), ("dn", dn_emp), ("od", od_emp))

    # Финансы
    fin     = d.get("finance") or {}
    year    = str(fin.get("year")) if fin.get("year") else "?"
    dd_inc  = fin.get("income")
    dd_exp  = fin.get("expense")
    income_str = fmt_money(dd_inc)
    profit_str = fmt_money(dd_inc - dd_exp) if dd_inc is not None and dd_exp is not None else "нет данных"
    debts_parts = []
    if fin.get("debt"):   debts_parts.append(f"долг {fmt_money(fin['debt'])}")
    if fin.get("penalty"):debts_parts.append(f"штрафы {fmt_money(fin['penalty'])}")
    debts_str = ", ".join(debts_parts) or "нет данных"

    # Телефоны — нормализуем и дедуплицируем все источники
    dd_phones = ", ".join(p["value"] for p in (d.get("phones") or []) if p.get("value")) or None
    dn_phones = dn_cp.get("phone") or dn_cp.get("phones") or None
    if isinstance(dn_phones, list): dn_phones = ", ".join(dn_phones)
    od_phones = od_contacts.get("phones")
    phones_str, phones_other = _dedup_phones(dd_phones or "", dn_phones or "", od_phones or "")

    dd_emails = ", ".join(e["value"] for e in (d.get("emails") or []) if e.get("value")) or None
    dn_emails = dn_cp.get("email") or dn_cp.get("emails") or None
    if isinstance(dn_emails, list): dn_emails = ", ".join(dn_emails)
    od_emails = od_contacts.get("emails")
    emails_str = _dedup_emails(dd_emails or "", dn_emails or "", od_emails or "")

    dd_addr  = (d.get("address") or {}).get("value") or None
    dn_addr  = dn_cp.get("address") or dn_cp.get("legal_address") or None
    od_addr_d = od_co.get("ЮрАдрес") or {}
    od_addr  = od_addr_d.get("АдресРФ") or None
    addr_str = merge_field(("dd", dd_addr), ("dn", dn_addr), ("od", od_addr))

    dd_site  = d.get("site") or None
    dn_site  = dn_cp.get("site") or dn_cp.get("website") or None
    od_site  = od_contacts.get("site")
    site_str = merge_field(("dd", dd_site), ("dn", dn_site), ("od", od_site))

    inn  = d.get("inn")  or "—"
    ogrn = d.get("ogrn") or "—"
    kpp  = d.get("kpp")  or "—"

    card = (
        f"🏢 <b>{name}</b>  {status_str}\n\n"
        f"<b>Деятельность:</b> {activity}\n"
        f"<b>Директор:</b> {director}\n"
        f"<b>Зарегистрирована:</b> {reg_date}\n"
        f"<b>Уставной капитал:</b> {capital}\n"
        f"<b>Учредители:</b> {founders_s}\n"
        f"<b>Сотрудников:</b> {employees}\n\n"
        f"<b>Доходы ({year}):</b> {income_str}\n"
        f"<b>Прибыль ({year}):</b> {profit_str}\n"
        f"<b>Долги / штрафы:</b> {debts_str}\n\n"
        f"<b>Адрес:</b> {addr_str}\n"
        f"<b>Телефон:</b> {phones_str}\n"
    )
    if phones_other:
        card += f"<b>Другие контакты:</b> {phones_other}\n"
    card += (
        f"<b>Email:</b> {emails_str}\n"
        f"<b>Сайт:</b> {site_str}\n\n"
        f"<b>ИНН:</b> {inn}  |  <b>ОГРН:</b> {ogrn}  |  <b>КПП:</b> {kpp}"
    )

    extra = _extra_blocks(dn_data, od_data, inn=inn)
    if extra:
        card += f"\n{extra}"

    return card
