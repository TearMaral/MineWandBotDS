import os
import aiosqlite

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")

_db_conn: aiosqlite.Connection | None = None


async def get_db() -> aiosqlite.Connection:
    """Возвращает переиспользуемое соединение SQLite с WAL и busy_timeout."""
    global _db_conn
    if _db_conn is None or not getattr(_db_conn, "_running", False):
        _db_conn = await aiosqlite.connect(DB_PATH)
        await _db_conn.execute("PRAGMA journal_mode=WAL")
        await _db_conn.execute("PRAGMA busy_timeout=5000")
    return _db_conn


async def close_db() -> None:
    """Корректно закрывает общее соединение SQLite при остановке бота."""
    global _db_conn
    if _db_conn is not None:
        try:
            await _db_conn.close()
        finally:
            _db_conn = None


async def init_db():
    """Создаёт все необходимые таблицы при первом запуске бота."""
    db = await get_db()

    # 1. Глобальные счётчики (номер задачи, номер тикета и т.д.)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS counters (
            name TEXT PRIMARY KEY,
            value INTEGER NOT NULL DEFAULT 0
        )
    """)

    # 2. Задачи проекта (Tasks)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            department TEXT NOT NULL,
            title TEXT NOT NULL,
            author_id INTEGER NOT NULL,
            worker_id INTEGER DEFAULT 0,
            status TEXT DEFAULT 'open'
        )
    """)

    # 3. Тикеты / обращения (Tickets)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            status TEXT DEFAULT 'open'
        )
    """)

    # 4. Временные голосовые каналы (владелец после рестарта)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS temp_voices (
            channel_id INTEGER PRIMARY KEY,
            owner_id INTEGER NOT NULL
        )
    """)

    # 5. Доступ к каналам анкет (таймер на 30 мин + кулдаун 24 часа)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS apply_access (
            user_id INTEGER NOT NULL,
            role_key TEXT NOT NULL,
            expires_at REAL NOT NULL,
            cooldown_until REAL NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (user_id, role_key)
        )
    """)

    # 6. Предупреждения (варны) модерации
    await db.execute("""
        CREATE TABLE IF NOT EXISTS warns (
            warn_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            moderator_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 7. Учёт времени персонала в голосовых каналах (в секундах)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS staff_voice_time (
            user_id INTEGER PRIMARY KEY,
            total_seconds INTEGER NOT NULL DEFAULT 0
        )
    """)

    await db.commit()


async def next_counter(name: str) -> int:
    """Увеличивает счётчик на 1 и возвращает новое значение."""
    db = await get_db()
    await db.execute(
        "INSERT INTO counters (name, value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET value = value + 1",
        (name,),
    )
    await db.commit()
    async with db.execute("SELECT value FROM counters WHERE name = ?", (name,)) as cursor:
        row = await cursor.fetchone()
        return row[0] if row else 1
