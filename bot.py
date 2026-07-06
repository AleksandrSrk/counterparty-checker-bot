import asyncio
import logging
import os
import re
from datetime import datetime

# Отключаем прокси до инициализации любых HTTP клиентов
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"
os.environ["HTTP_PROXY"] = ""
os.environ["HTTPS_PROXY"] = ""
os.environ["http_proxy"] = ""
os.environ["https_proxy"] = ""
from dataclasses import dataclass, field
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from aiogram.filters import CommandStart
from google.genai import errors as genai_errors

from core.card_builder import lookup_okved
from db import init_db, get_cached, save_to_cache, get_history, save_message, get_reputation_cache, save_reputation_cache
from analyzer import fetch_and_analyze, search_parties, classify_and_respond, SEPARATOR
from sources.reputation import get_contacts_phones, get_contacts_emails

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

bot = Bot(token=TELEGRAM_TOKEN)
dp = Dispatcher()

PAGE_SIZE = 5


# ── Search state per user (in-memory) ─────────────────────────────────────────

@dataclass
class _SearchState:
    query: str
    results: list          # full list from dadata (up to 20)
    page: int = 0
    filtered: list = None  # None = no filter active

_searches: dict[int, _SearchState] = {}


def _pool(state: _SearchState) -> list:
    return state.filtered if state.filtered is not None else state.results


def _get_city(p: dict) -> str:
    addr_data = (p.get("data") or {}).get("address", {}) or {}
    d = addr_data.get("data") or {}
    return d.get("city") or d.get("settlement") or d.get("region_with_type") or ""


def _extract_cities(results: list) -> list[str]:
    seen, out = set(), []
    for p in results:
        c = _get_city(p)
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _extract_okveds(results: list) -> list[tuple[str, str]]:
    """Returns list of (code, description) for unique OKVEDs."""
    seen, out = set(), []
    for p in results:
        code = (p.get("data") or {}).get("okved", "")
        if code and code not in seen:
            seen.add(code)
            desc = lookup_okved(code)
            out.append((code, desc))
    return out


def _page_header(state: _SearchState) -> str:
    total = len(_pool(state))
    start = state.page * PAGE_SIZE + 1
    end = min(start + PAGE_SIZE - 1, total)
    filter_note = " (с фильтром)" if state.filtered is not None else ""
    return f"Нашлось <b>{total}</b> компании{filter_note}, показываю <b>{start}–{end}</b>:"


def _page_keyboard(user_id: int, state: _SearchState) -> InlineKeyboardMarkup:
    pool = _pool(state)
    total = len(pool)
    start = state.page * PAGE_SIZE
    end = min(start + PAGE_SIZE, total)
    buttons = []

    # Company buttons
    for p in pool[start:end]:
        d = p.get("data", {})
        name = p.get("value", "—")
        inn = d.get("inn", "")
        status = (d.get("state") or {}).get("status", "")
        icon = "✅" if status == "ACTIVE" else "❌"
        city = _get_city(p)
        director = _fmt_director((d.get("management") or {}).get("name", ""))
        name_short = (name[:28] + "…") if len(name) > 29 else name
        label = f"{icon} {name_short}"
        if city:
            label += f" ({city})"
        if director:
            label += f" · {director}"
        if inn:
            label += f" · {inn}"
            buttons.append([InlineKeyboardButton(text=label[:96], callback_data=f"pick:{inn}")])

    # Navigation row: [◀] [X–Y из Z] [Дальше ▶]
    uid = str(user_id)
    nav = [InlineKeyboardButton(text=f"{start+1}–{end} из {total}", callback_data="noop")]
    if state.page > 0:
        nav.insert(0, InlineKeyboardButton(text="◀ Назад", callback_data=f"pg_prev:{uid}"))
    if end < total:
        nav.append(InlineKeyboardButton(text="Дальше ▶", callback_data=f"pg_next:{uid}"))
    buttons.append(nav)

    # Refine row — offered when >PAGE_SIZE results
    refine = []
    cities = _extract_cities(state.results)
    if len(cities) > 1:
        refine.append(InlineKeyboardButton(text="🌍 Уточнить регион", callback_data=f"ref_reg:{uid}"))
    okveds = _extract_okveds(state.results)
    if len(okveds) > 1:
        refine.append(InlineKeyboardButton(text="🏭 Уточнить сферу", callback_data=f"ref_okv:{uid}"))
    if refine:
        buttons.append(refine)

    # Reset filter button
    if state.filtered is not None:
        buttons.append([InlineKeyboardButton(text="✖ Сбросить фильтр", callback_data=f"pg_reset:{uid}")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ── Helpers ────────────────────────────────────────────────────────────────────

def extract_inn(text: str) -> str | None:
    m = re.search(r'\b(\d{12}|\d{10})\b', text)
    return m.group(1) if m else None


def is_unp(text: str) -> bool:
    """УНП Беларуси — 9 цифр."""
    return bool(re.search(r'\b\d{9}\b', text))


def _fmt_director(full_name: str) -> str:
    """'Черепанов Михаил Николаевич' → 'Черепанов М.Н.'"""
    parts = (full_name or "").strip().split()
    if not parts:
        return ""
    surname = parts[0]
    initials = "".join(f"{p[0]}." for p in parts[1:] if p)
    return f"{surname} {initials}".strip()


_PHONE_RE = re.compile(r'(?<!\d)(\+?[78](?:[\s\-.(]?\d){10})(?!\d)')

def _phone_to_link(raw: str) -> str:
    digits = re.sub(r'\D', '', raw)
    if len(digits) == 11 and digits[0] in ('7', '8'):
        digits = '7' + digits[1:]
    elif len(digits) == 10:
        digits = '7' + digits
    else:
        return raw
    href = f'+{digits}'
    d = digits[1:]
    return f'<a href="tel:{href}">+7 {d[:3]} {d[3:6]}-{d[6:8]}-{d[8:]}</a>'

def _format_phones(card: str) -> str:
    lines = []
    for line in card.split('\n'):
        if '<b>Телефон:</b>' in line or line.strip().startswith('Телефон:'):
            line = _PHONE_RE.sub(lambda m: _phone_to_link(m.group(1)), line)
        lines.append(line)
    return '\n'.join(lines)


def _gemini_error_text(e: Exception) -> str:
    code = getattr(e, 'status_code', None) or getattr(e, 'code', 0)
    if code == 429:
        retry = re.search(r"retry in (\d+)", str(e))
        secs = retry.group(1) if retry else "минуту"
        return f"⏳ Gemini перегружен, попробуй через {secs} сек."
    if code in (500, 502, 503, 504):
        return "⏳ Gemini временно недоступен, попробуй через минуту."
    if code == 401:
        return "❌ Неверный Gemini API ключ."
    return f"❌ Ошибка Gemini: {e}"


# ── Handlers ───────────────────────────────────────────────────────────────────

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Привет! Я бот для проверки контрагентов.\n\n"
        "Пришли ИНН, название компании или любой запрос — найду и проанализирую.\n\n"
        "Или просто напиши вопрос — отвечу как нейронка 🤖"
    )


@dp.message(F.text)
async def handle_message(message: Message):
    text = message.text.strip()

    # Белорусский УНП (9 цифр) — отдельное сообщение
    if not extract_inn(text) and is_unp(text):
        await message.answer(
            "⚠️ Похоже это белорусский УНП (9 цифр).\n"
            "Бот работает только с российскими компаниями (ИНН 10 или 12 цифр).\n"
            "Поддержка белорусского реестра пока не реализована."
        )
        return

    inn = extract_inn(text)
    if inn:
        cached = await get_cached(inn)
        if cached:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📋 Показать кэш", callback_data=f"show_cache:{inn}"),
                InlineKeyboardButton(text="🔄 Обновить данные", callback_data=f"refresh:{inn}"),
            ]])
            await message.answer(
                f"ℹ️ Данные по ИНН <b>{inn}</b> уже запрашивались {cached['requested_at']}.\n\n"
                "Показать старые или обновить?",
                reply_markup=kb, parse_mode="HTML",
            )
            return
        await _fetch_and_reply(message, inn)
        return

    user_id = message.from_user.id
    history = await get_history(user_id)

    wait_msg = await message.answer("💭 Думаю...")
    try:
        intent, content = await classify_and_respond(text, history=history)
    except genai_errors.APIError as e:
        logger.error(f"classify error: {getattr(e, 'status_code', e)}")
        await wait_msg.edit_text(_gemini_error_text(e))
        return
    except Exception as e:
        logger.error(f"classify error: {e}", exc_info=True)
        await wait_msg.edit_text(f"❌ Ошибка: {e}")
        return

    if intent == "search":
        await _show_results(message, wait_msg, content)
    else:
        await wait_msg.delete()
        await message.answer(content)
        await save_message(user_id, "user", text)
        await save_message(user_id, "assistant", content)


async def _show_results(message: Message, wait_msg: Message, query: str):
    try:
        logger.info(f"dadata search: {query!r}")
        await wait_msg.edit_text(f"🔍 Ищу: {query}...")
        parties = await search_parties(query, count=20)
    except Exception as e:
        logger.error(f"search error: {e}")
        await wait_msg.edit_text(f"❌ Ошибка поиска: {e}")
        return

    if not parties:
        await wait_msg.edit_text("❌ Ничего не найдено. Попробуй уточнить название или введи ИНН.")
        return

    if len(parties) == 1:
        inn = parties[0].get("data", {}).get("inn", query)
        await wait_msg.delete()
        await _fetch_and_reply(message, inn)
        return

    user_id = message.from_user.id
    parties.sort(key=lambda p: (p.get("data", {}).get("state") or {}).get("status", "") != "ACTIVE")
    state = _SearchState(query=query, results=parties)
    _searches[user_id] = state

    await wait_msg.edit_text(
        _page_header(state),
        reply_markup=_page_keyboard(user_id, state),
        parse_mode="HTML",
    )


def _format_rep_phones(items: list) -> str:
    lines = [f"\n📞 <b>Телефоны (Репутация):</b> {len(items)}"]
    for p in items:
        num = p.get("Number", "?")
        typ = {"Landline": "стац", "Mobile": "моб", "Virtual": "вирт"}.get(p.get("Type", ""), "")
        operator = p.get("Operator", "")
        t = f" <i>({typ}, {operator})</i>" if typ and operator else f" <i>({typ or operator})</i>"
        lines.append(f"  {num}{t}")
    return "\n".join(lines)


def _format_rep_emails(items: list) -> str:
    from core.merger import _dedup_emails
    emails_str = _dedup_emails(", ".join(i.get("Address", "") for i in items))
    lines = ["\n📧 <b>Email (Репутация):</b>"] + [f"  {e}" for e in emails_str.split(", ")]
    return "\n".join(lines)


async def _send_analysis(message: Message, analysis: str, inn: str = ""):
    parts = analysis.split(SEPARATOR, 1)
    card = parts[0].strip()
    conclusion = parts[1].strip() if len(parts) > 1 else ""

    rep_phones = await get_reputation_cache(inn, "phones") if inn else None
    rep_emails = await get_reputation_cache(inn, "emails") if inn else None
    rep_saved_at = await get_reputation_cache(inn, "saved_at") if inn else None

    if rep_phones:
        card += _format_rep_phones(rep_phones)
    if rep_emails:
        card += _format_rep_emails(rep_emails)
    if (rep_phones or rep_emails) and rep_saved_at:
        card += f"\n<i>📅 Репутация получена: {rep_saved_at}</i>"

    show_phones_btn = not rep_phones
    show_emails_btn = not rep_emails
    kb = None
    if inn and (show_phones_btn or show_emails_btn):
        btns = []
        if show_phones_btn:
            btns.append(InlineKeyboardButton(text="📞 Телефоны (1.1₽)", callback_data=f"rep_phones_ask:{inn}"))
        if show_emails_btn:
            btns.append(InlineKeyboardButton(text="📧 Email (1.1₽)", callback_data=f"rep_emails_ask:{inn}"))
        kb = InlineKeyboardMarkup(inline_keyboard=[btns])

    if card:
        await message.answer(card, parse_mode="HTML", reply_markup=kb)
    if conclusion:
        await message.answer(conclusion)


async def _fetch_and_reply(message: Message, query: str):
    wait_msg = await message.answer("🔍 Загружаю данные...")
    try:
        raw_data, analysis = await fetch_and_analyze(query)
        await save_to_cache(query, raw_data, analysis)
        await wait_msg.delete()
        # Вытаскиваем ИНН юрлица (10 цифр) из raw_data для кнопок
        try:
            inn_match = re.search(r'"inn":\s*"(\d{10})"', raw_data)
            inn = inn_match.group(1) if inn_match else query
        except Exception:
            inn = query
        await _send_analysis(message, analysis, inn=inn)
    except genai_errors.APIError as e:
        logger.error(f"Gemini error '{query}': {getattr(e, 'status_code', e)}")
        await wait_msg.edit_text(_gemini_error_text(e))
    except Exception as e:
        logger.error(f"Error '{query}': {e}")
        await wait_msg.edit_text(f"❌ Не удалось получить данные: {e}")


# ── Pagination callbacks ────────────────────────────────────────────────────────

@dp.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery):
    await callback.answer()


def _stale(callback: CallbackQuery) -> bool:
    """True if search state is gone (bot restarted)."""
    uid = int(callback.data.split(":")[1])
    return uid not in _searches


async def _edit_page(callback: CallbackQuery, user_id: int):
    state = _searches[user_id]
    await callback.message.edit_text(
        _page_header(state),
        reply_markup=_page_keyboard(user_id, state),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("pg_next:"))
async def cb_pg_next(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел, повтори запрос", show_alert=True); return
    state = _searches[user_id]
    pool = _pool(state)
    if (state.page + 1) * PAGE_SIZE < len(pool):
        state.page += 1
    await callback.answer()
    await _edit_page(callback, user_id)


@dp.callback_query(F.data.startswith("pg_prev:"))
async def cb_pg_prev(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел, повтори запрос", show_alert=True); return
    state = _searches[user_id]
    if state.page > 0:
        state.page -= 1
    await callback.answer()
    await _edit_page(callback, user_id)


@dp.callback_query(F.data.startswith("pg_reset:"))
async def cb_pg_reset(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел, повтори запрос", show_alert=True); return
    state = _searches[user_id]
    state.filtered = None
    state.page = 0
    await callback.answer("Фильтр сброшен")
    await _edit_page(callback, user_id)


@dp.callback_query(F.data.startswith("pg_back:"))
async def cb_pg_back(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел, повтори запрос", show_alert=True); return
    await callback.answer()
    await _edit_page(callback, user_id)


# ── Refine by region ────────────────────────────────────────────────────────────

@dp.callback_query(F.data.startswith("ref_reg:"))
async def cb_ref_region(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел", show_alert=True); return
    state = _searches[user_id]
    cities = _extract_cities(state.results)
    buttons = [
        [InlineKeyboardButton(text=f"📍 {c}", callback_data=f"flt_reg:{user_id}:{i}")]
        for i, c in enumerate(cities[:8])
    ]
    buttons.append([InlineKeyboardButton(text="◀ Назад", callback_data=f"pg_back:{user_id}")])
    await callback.answer()
    await callback.message.edit_text(
        "Выбери регион для фильтрации:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.callback_query(F.data.startswith("flt_reg:"))
async def cb_filter_region(callback: CallbackQuery):
    parts = callback.data.split(":")
    user_id = int(parts[1])
    idx = int(parts[2])
    if user_id not in _searches:
        await callback.answer("Поиск устарел", show_alert=True); return
    state = _searches[user_id]
    cities = _extract_cities(state.results)
    if idx >= len(cities):
        await callback.answer(); return
    city = cities[idx]
    state.filtered = [p for p in state.results if _get_city(p) == city]
    state.page = 0
    await callback.answer(f"📍 {city}")
    if not state.filtered:
        state.filtered = None
        await callback.message.edit_text(
            f"Компаний из «{city}» не нашлось, сбрасываю фильтр.",
            reply_markup=_page_keyboard(user_id, state), parse_mode="HTML"
        )
        return
    await _edit_page(callback, user_id)


# ── Refine by OKVED ────────────────────────────────────────────────────────────

@dp.callback_query(F.data.startswith("ref_okv:"))
async def cb_ref_okved(callback: CallbackQuery):
    user_id = int(callback.data.split(":")[1])
    if user_id not in _searches:
        await callback.answer("Поиск устарел", show_alert=True); return
    state = _searches[user_id]
    okveds = _extract_okveds(state.results)
    buttons = [
        [InlineKeyboardButton(
            text=f"🏭 {desc[:40]}" if desc != code else f"🏭 {code}",
            callback_data=f"flt_okv:{user_id}:{i}"
        )]
        for i, (code, desc) in enumerate(okveds[:8])
    ]
    buttons.append([InlineKeyboardButton(text="◀ Назад", callback_data=f"pg_back:{user_id}")])
    await callback.answer()
    await callback.message.edit_text(
        "Выбери сферу деятельности:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.callback_query(F.data.startswith("flt_okv:"))
async def cb_filter_okved(callback: CallbackQuery):
    parts = callback.data.split(":")
    user_id = int(parts[1])
    idx = int(parts[2])
    if user_id not in _searches:
        await callback.answer("Поиск устарел", show_alert=True); return
    state = _searches[user_id]
    okveds = _extract_okveds(state.results)
    if idx >= len(okveds):
        await callback.answer(); return
    code, desc = okveds[idx]
    state.filtered = [p for p in state.results if (p.get("data") or {}).get("okved", "") == code]
    state.page = 0
    await callback.answer(f"🏭 {desc[:30]}")
    if not state.filtered:
        state.filtered = None
        await callback.message.edit_text(
            f"Компаний со сферой «{desc[:40]}» не нашлось.",
            reply_markup=_page_keyboard(user_id, state), parse_mode="HTML"
        )
        return
    await _edit_page(callback, user_id)


# ── Other callbacks ─────────────────────────────────────────────────────────────

@dp.callback_query(F.data.startswith("pick:"))
async def cb_pick_company(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    await callback.answer()
    await callback.message.edit_text(f"🔍 Загружаю ИНН {inn}...", reply_markup=None)
    try:
        raw_data, analysis = await fetch_and_analyze(inn)
        await save_to_cache(inn, raw_data, analysis)
        await callback.message.delete()
        await _send_analysis(callback.message, analysis, inn=inn)
    except genai_errors.APIError as e:
        logger.error(f"pick error {inn}: {getattr(e, 'status_code', e)}")
        await callback.message.edit_text(_gemini_error_text(e))
    except Exception as e:
        logger.error(f"pick error {inn}: {e}")
        await callback.message.edit_text(f"❌ Ошибка: {e}")


@dp.callback_query(F.data.startswith("show_cache:"))
async def cb_show_cache(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    cached = await get_cached(inn)
    if cached:
        analysis = cached["analysis"]
        requested_at = cached["requested_at"]
        # Добавляем пометку о дате в начало карточки
        parts = analysis.split(SEPARATOR, 1)
        card = parts[0].strip()
        card += f"\n\n<i>📅 Данные получены: {requested_at}</i>"
        analysis = card + (f"\n{SEPARATOR}\n{parts[1].strip()}" if len(parts) > 1 else "")
        await _send_analysis(callback.message, analysis, inn=inn)
    await callback.answer()


@dp.callback_query(F.data.startswith("refresh:"))
async def cb_refresh(callback: CallbackQuery):
    inn = callback.data.split(":")[1]
    await callback.answer("Обновляю...")
    await _fetch_and_reply(callback.message, inn)


@dp.callback_query(F.data.startswith("rep_phones_ask:"))
async def cb_rep_phones_ask(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    await callback.answer()
    await callback.message.answer(
        "📞 Запросить телефоны из базы Репутации?\nСтоимость: <b>1.1₽</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Да, запросить", callback_data=f"rep_phones:{inn}"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="rep_cancel"),
        ]])
    )


@dp.callback_query(F.data.startswith("rep_emails_ask:"))
async def cb_rep_emails_ask(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    await callback.answer()
    await callback.message.answer(
        "📧 Запросить email из базы Репутации?\nСтоимость: <b>1.1₽</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Да, запросить", callback_data=f"rep_emails:{inn}"),
            InlineKeyboardButton(text="❌ Отмена", callback_data="rep_cancel"),
        ]])
    )


@dp.callback_query(F.data == "rep_cancel")
async def cb_rep_cancel(callback: CallbackQuery):
    await callback.answer("Отменено")
    await callback.message.delete()


@dp.callback_query(F.data.startswith("rep_phones:"))
async def cb_rep_phones(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    logger.info(f"rep_phones INN={inn!r}")
    await callback.answer("Запрашиваю...")
    await callback.message.delete()
    try:
        items = await get_reputation_cache(inn, "phones")
        if not items:
            data = await get_contacts_phones(inn)
            items = (data or {}).get("Items") or []
            if items:
                await save_reputation_cache(inn, "phones", items)
                await save_reputation_cache(inn, "saved_at", [datetime.now().strftime("%d.%m.%Y %H:%M")])
        if not items:
            await callback.message.answer("📞 Телефоны не найдены в базе Репутации")
            return
        await callback.message.answer(_format_rep_phones(items), parse_mode="HTML")
    except Exception as e:
        logger.error(f"rep_phones error {inn}: {e}")
        await callback.message.answer(f"❌ Ошибка: {e}")


@dp.callback_query(F.data.startswith("rep_emails:"))
async def cb_rep_emails(callback: CallbackQuery):
    inn = callback.data.split(":", 1)[1]
    await callback.answer("Запрашиваю...")
    await callback.message.delete()
    try:
        items = await get_reputation_cache(inn, "emails")
        if not items:
            data = await get_contacts_emails(inn)
            items = (data or {}).get("Items") or []
            if items:
                await save_reputation_cache(inn, "emails", items)
        if not items:
            await callback.message.answer("📧 Email не найдены в базе Репутации")
            return
        await callback.message.answer(_format_rep_emails(items), parse_mode="HTML")
    except Exception as e:
        logger.error(f"rep_emails error {inn}: {e}")
        await callback.message.answer(f"❌ Ошибка: {e}")


async def main():
    await init_db()
    logger.info("Бот запущен")
    await dp.start_polling(bot, drop_pending_updates=True, close_bot_session=True)


if __name__ == "__main__":
    asyncio.run(main())
