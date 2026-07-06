"""
Dadata source — MCP find_party + suggestions REST.
Возвращает сырой JSON, никакой бизнес-логики.
"""

import os
import json
import httpx
from dotenv import load_dotenv

load_dotenv()

_API_KEY    = os.getenv("DADATA_API_KEY", "")
_SECRET_KEY = os.getenv("DADATA_SECRET_KEY", "")
_MCP_URL    = "https://mcp.dadata.ru/mcp"
_MCP_TOKEN  = f"{_API_KEY}:{_SECRET_KEY}"
_SUGGEST_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/party"


def _parse_sse(text: str) -> list[dict]:
    results = []
    for line in text.split("\n"):
        if line.startswith("data:"):
            try:
                results.append(json.loads(line[5:].strip()))
            except json.JSONDecodeError:
                pass
    return results


async def call_dadata_tool(tool: str, arguments: dict) -> dict | list | None:
    """Вызывает MCP-инструмент Dadata. Возвращает распарсенный JSON или None."""
    headers = {
        "Authorization": f"Bearer {_MCP_TOKEN}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=20, trust_env=False) as c:
        r = await c.post(_MCP_URL, headers=headers, json={
            "jsonrpc": "2.0", "method": "initialize", "id": 1,
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "contractor-bot", "version": "1.0"},
            },
        })
        r.raise_for_status()
        sid = r.headers.get("mcp-session-id")
        if sid:
            headers["mcp-session-id"] = sid
        await c.post(_MCP_URL, headers=headers, json={
            "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
        })
        r = await c.post(_MCP_URL, headers=headers, json={
            "jsonrpc": "2.0", "method": "tools/call", "id": 2,
            "params": {"name": tool, "arguments": arguments},
        })
        r.raise_for_status()
        for msg in _parse_sse(r.text):
            if "result" in msg:
                for item in msg["result"].get("content", []):
                    if item.get("type") == "text":
                        try:
                            return json.loads(item["text"])
                        except json.JSONDecodeError:
                            return item["text"]
    return None


async def search_parties(query: str, count: int = 20) -> list[dict]:
    """Поиск компаний по названию/ИНН через suggestions API."""
    headers = {
        "Authorization": f"Token {_API_KEY}",
        "X-Secret": _SECRET_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=10, trust_env=False) as c:
        r = await c.post(_SUGGEST_URL, headers=headers, json={"query": query, "count": count})
        r.raise_for_status()
        return r.json().get("suggestions", [])
