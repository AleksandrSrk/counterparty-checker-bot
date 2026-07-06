import aiosqlite
import os
import json
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "cache.db")

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS companies (
                inn TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                analysis TEXT NOT NULL,
                requested_at TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS reputation_cache (
                inn TEXT NOT NULL,
                data_type TEXT NOT NULL,
                data TEXT NOT NULL,
                saved_at TEXT NOT NULL,
                PRIMARY KEY (inn, data_type)
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_history_user ON chat_history(user_id, created_at)"
        )
        await db.commit()

async def get_cached(inn: str):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT data, analysis, requested_at FROM companies WHERE inn = ?", (inn,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return {"data": row[0], "analysis": row[1], "requested_at": row[2]}
    return None

async def save_to_cache(inn: str, data: str, analysis: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO companies (inn, data, analysis, requested_at)
            VALUES (?, ?, ?, ?)
        """, (inn, data, analysis, datetime.now().strftime("%d.%m.%Y %H:%M")))
        await db.commit()

async def get_history(user_id: int, limit: int = 10) -> list[dict]:
    """Returns last N messages in chronological order as [{"role": ..., "content": ...}]."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """SELECT role, content FROM chat_history
               WHERE user_id = ?
               ORDER BY created_at DESC, id DESC
               LIMIT ?""",
            (user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
    return [{"role": r[0], "content": r[1]} for r in reversed(rows)]

async def save_message(user_id: int, role: str, content: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO chat_history (user_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (user_id, role, content, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        await db.commit()


async def get_reputation_cache(inn: str, data_type: str) -> list | None:
    """Возвращает кэшированные данные репутации или None если нет."""
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT data FROM reputation_cache WHERE inn = ? AND data_type = ?",
            (inn, data_type)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return json.loads(row[0])
    return None


async def save_reputation_cache(inn: str, data_type: str, items: list):
    """Сохраняет данные репутации в кэш."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT OR REPLACE INTO reputation_cache (inn, data_type, data, saved_at)
               VALUES (?, ?, ?, ?)""",
            (inn, data_type, json.dumps(items, ensure_ascii=False),
             datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        )
        await db.commit()
