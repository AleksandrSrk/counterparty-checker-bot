"""
LLM — вызов Groq (primary) / Gemini (fallback).
Здесь же: classify_and_respond для определения интента.
"""

import os
import logging
from dotenv import load_dotenv
from groq import AsyncGroq
from google import genai

load_dotenv()

# google-genai патч для aiohttp 3.9.x
try:
    import aiohttp
    if not hasattr(aiohttp, "ClientConnectorDNSError"):
        aiohttp.ClientConnectorDNSError = aiohttp.ClientConnectorError
except ImportError:
    pass

_groq   = AsyncGroq(api_key=os.getenv("GROQ_API_KEY", ""))
_gemini = genai.Client(api_key=os.getenv("GEMINI_API_KEY", ""))

GROQ_MODEL   = "llama-3.3-70b-versatile"
GEMINI_MODEL = "gemini-2.5-flash"

log = logging.getLogger(__name__)


async def llm(prompt: str, history: list = None) -> str:
    """Groq → Gemini fallback. history = [{role, content}, ...]"""
    messages = (history or []) + [{"role": "user", "content": prompt}]
    try:
        r = await _groq.chat.completions.create(model=GROQ_MODEL, messages=messages)
        return r.choices[0].message.content
    except Exception as e:
        log.warning(f"Groq failed ({e}), falling back to Gemini")
        if history:
            ctx = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history[-6:])
            prompt = f"Предыдущий диалог:\n{ctx}\n\n{prompt}"
        r = await _gemini.aio.models.generate_content(model=GEMINI_MODEL, contents=prompt)
        return r.text


async def classify_and_respond(text: str, history: list = None) -> tuple[str, str]:
    """
    Определяет интент сообщения.
    Возвращает ('search', query) или ('chat', response).
    """
    prompt = (
        "Пользователь написал сообщение. Определи что он хочет.\n\n"
        "Если хочет найти, проверить, поискать компанию/контрагента/организацию:\n"
        "Ответь строго: SEARCH: <поисковый запрос>\n"
        "Запрос — только название компании и город (если есть). "
        "Убери глаголы (найди, проверь), роли (директор, учредитель), "
        "вводные слова (давай, пожалуйста). "
        "Если есть ИНН или ОГРН — оставь только его.\n\n"
        "Если это обычный вопрос, задание или разговор:\n"
        "Ответь строго: CHAT: <твой ответ>\n"
        "Отвечай plain text, без markdown.\n\n"
        f"Сообщение: {text}"
    )
    raw = (await llm(prompt, history)).strip()
    if raw.upper().startswith("SEARCH:"):
        return "search", raw[7:].strip()
    if raw.upper().startswith("CHAT:"):
        return "chat", raw[5:].strip()
    return "chat", raw
