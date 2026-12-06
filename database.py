import aiosqlite

DB_PATH = "database.db"


async def init_db():
    """Создаёт все необходимые таблицы при первом запуске бота."""
    async with aiosqlite.connect(DB_PATH) as db:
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

        # 4. Временные голосовые каналы (чтобы помнить владельца после рестарта)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS temp_voices (
                channel_id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL
            )
        """)

        await db.commit()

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



async def next_counter(name: str) -> int:
    """Увеличивает счётчик на 1 и возвращает новое значение."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO counters (name, value) VALUES (?, 1) "
            "ON CONFLICT(name) DO UPDATE SET value = value + 1",
            (name,),
        )
        await db.commit()
        async with db.execute("SELECT value FROM counters WHERE name = ?", (name,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 1
