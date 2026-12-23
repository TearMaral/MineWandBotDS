from contextlib import closing
import re
import sqlite3
import discord
from database import DB_PATH


def normalize_styled_text(text: str) -> str:
    """Убирает эмодзи, подчёркивания и разделитель ・, оставляя слова и дефисы."""
    cleaned = re.sub(r"[^\w\s\-]|_", " ", text.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", "-", cleaned).strip("-")


# =====================================================================
# 1. ДИНАМИЧЕСКИЕ РОЛИ (КЛЮЧ -> ТОЧНОЕ НАЗВАНИЕ РОЛИ НА СЕРВЕРЕ)
# =====================================================================

ROLE_DEFINITIONS: dict[str, str] = {
    # Высшее руководство
    "ROLE_OWNER": "👑 Owner",
    "ROLE_HIGH_MANAGEMENT_GROUP": "═══ High Management ═══",
    "ROLE_PROJECT_LEAD_ADMIN": "Project Lead Admin",
    "ROLE_DISCORD_LEAD_ADMIN": "Discord Lead Admin",
    "ROLE_LEAD_TECH_ADMIN": "Lead Tech Admin",
    "ROLE_CURATOR": "Curator",

    # Администрация сервера
    "ROLE_ADMIN_GROUP": "═══ Server Administration ═══",
    "ROLE_ADMIN_DS": "Discord Admin",
    "ROLE_TECH_ADMIN": "Tech Admin",
    "ROLE_STAFF_MANAGER": "Staff Manager",

    # Персонал и модерация
    "ROLE_STAFF_GROUP": "═══ Moderation & Staff ═══",
    "ROLE_SR_MODERATOR": "Sr. Moderator",
    "ROLE_MODERATOR": "Moderator",
    "ROLE_JR_MODERATOR": "Jr. Moderator",
    "ROLE_TRAINEE": "Trainee",
    "ROLE_TICKETS_SUPPORT": "Ticket Support",
    "ROLE_BUILDER": "Builder",
    "ROLE_TESTER": "Tester",

    # Сообщество и ограничения
    "ROLE_MEDIA": "Media",
    "ROLE_MEMBER": "Member",
    "ROLE_VERIFIED": "View Channels",
    "ROLE_BL_SMP": "Blacklist SMP",
    "ROLE_BL_MOD": "Blacklist Moderation",

    # Системные и языковые
    "ROLE_BOT": "Bot",
    "ROLE_LANG_RU": "RU",
    "ROLE_LANG_EN": "EN",

    # Временные роли доступа к анкетам
    "ROLE_APPLY_MOD": "Access: Moderator Form",
    "ROLE_APPLY_BUILDER": "Access: Builder Form",
    "ROLE_APPLY_TESTER": "Access: Tester Form",
    "ROLE_APPLY_CODER": "Access: Developer Form",
    "ROLE_APPLY_TECH_ADMIN": "Access: Tech Admin Form",
}

ROLE_ALIASES: dict[str, str] = {
    "ROLE_CURATOR_MOD": "ROLE_CURATOR",
    "ROLE_CURATOR_BUILDER": "ROLE_CURATOR",
    "ROLE_CODER": "ROLE_TECH_ADMIN",
    "ROLE_MODERATOR_DS": "ROLE_SR_MODERATOR",
}

BOSS_ROLE_KEYS = (
    "ROLE_OWNER",
    "ROLE_PROJECT_LEAD_ADMIN",
    "ROLE_DISCORD_LEAD_ADMIN",
    "ROLE_LEAD_TECH_ADMIN",
    "ROLE_CURATOR",
    "ROLE_ADMIN_DS",
    "ROLE_TECH_ADMIN",
    "ROLE_STAFF_MANAGER",
)

MOD_ROLE_KEYS = BOSS_ROLE_KEYS + (
    "ROLE_SR_MODERATOR",
    "ROLE_MODERATOR",
    "ROLE_JR_MODERATOR",
)

STAFF_ROLE_KEYS = MOD_ROLE_KEYS + (
    "ROLE_TRAINEE",
    "ROLE_TICKETS_SUPPORT",
    "ROLE_BUILDER",
    "ROLE_TESTER",
)

# =====================================================================
# 2. ДИНАМИЧЕСКИЕ КАНАЛЫ И КАТЕГОРИИ
# =====================================================================

CHANNEL_DEFINITIONS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    # Категории
    "CAT_IMPORTANT": ("category", ("важное",), ()),
    "CAT_GENERAL": ("category", ("общение",), ()),
    "CAT_APPLICATIONS": ("category", ("заявки-в-состав", "заявки"), ()),
    "CAT_STAFF_HUB": ("category", ("состав-проекта",), ()),
    "CAT_MODERATION": ("category", ("модерация-сервера",), ()),
    "CAT_SR_MODERATION": ("category", ("старшая-модерация",), ()),
    "CAT_BUILDERS": ("category", ("строители",), ()),
    "CAT_MEDIA": ("category", ("медиа",), ()),
    "CAT_HIGH_STAFF": ("category", ("высший-персонал",), ()),
    "CAT_TASKS": ("category", ("состав-проекта", "высший-персонал"), ()),
    "CAT_VOICE": ("category", ("голосовые", "войс", "voice"), ()),
    "CH_TICKET_ARCHIVE": ("category", ("архив-обращен", "архив-тикет", "archive"), ()),

    # Важное и Общение
    "CH_VERIFY": ("text", ("верификац", "verify"), ()),
    "CH_INFO": ("text", ("информация",), ("важное",)),
    "CH_NEWS": ("text", ("объявление", "новости"), ("важное",)),
    "CH_RULES": ("text", ("правила-дискорд", "правила-discord", "правила"), ("важное",)),
    "CH_CHAT": ("text", ("общий-чат", "чат"), ("общение",)),

    # Заявки в состав проекта
    "CH_APPLICATIONS": ("text", ("заявка", "подать-заявку", "набор"), ("заявки",)),
    "CH_FORM_MOD": ("text", ("анкета-модер",), ("заявки",)),
    "CH_FORM_BUILDER": ("text", ("анкета-строит", "анкета-билд"), ("заявки",)),
    "CH_FORM_TESTER": ("text", ("анкета-тест",), ("заявки",)),
    "CH_FORM_CODER": ("text", ("анкета-разраб",), ("заявки",)),
    "CH_FORM_TECH_ADMIN": ("text", ("анкета-техадмин", "анкета-тех"), ("заявки",)),
    "CH_APP_REVIEW": ("text", ("прием-заяв", "проверка-заяв"), ("заявки",)),

    # Состав проекта и отделы
    "CH_UPDATES": ("text", ("обновление-персонала", "обновлен"), ("состав-проекта",)),
    "CH_TASK_BOARD": ("text", ("задачи", "доска-задач"), ("состав-проекта",)),
    "CH_TASK_CREATE": ("text", ("поставить-задачу", "составление-задач"), ("высший-персонал",)),
    "CH_CHAT_MODS": ("text", ("чат-модераторов",), ("модерация",)),
    "CH_REPORTS": ("text", ("отчёты", "отчеты"), ("модерация",)),
    "CH_CHAT_BUILDERS": ("text", ("чат-строителей",), ("строители",)),
    "CH_CHAT_ADMINS": ("text", ("чат-админов",), ("высший-персонал",)),

    # Системные, логи, регламент и поддержка
    "CH_REGULATIONS": ("text", ("регламент",), ()),
    "CH_HANDBOOK": ("text", ("справочник",), ()),
    "CH_LOGS": ("text", ("логи", "logs"), ()),
    "CH_GITHUB_FEED": ("text", ("github", "гитхаб"), ()),
    "CH_TICKETS": ("text", ("обращение", "тикет", "поддержка"), ()),
    "CH_VOICE_CONTROL": ("text", ("управление-гк", "управление-войс"), ()),
    "VC_CREATOR": ("voice", ("creator", "создать", "приват"), ()),
}

_DYNAMIC_ROLE_CACHE: dict[str, int] = {}
_DYNAMIC_CHANNEL_CACHE: dict[str, int] = {}
_GUILD_ROLE_CACHE: dict[int, dict[str, int]] = {}
_GUILD_CHANNEL_CACHE: dict[int, dict[str, int]] = {}
_CACHE_LOADED = False


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _init_dynamic_tables() -> None:
    try:
        with closing(_connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dynamic_roles_v2 (
                    guild_id INTEGER NOT NULL,
                    role_key TEXT NOT NULL,
                    role_id INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, role_key)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dynamic_channels_v2 (
                    guild_id INTEGER NOT NULL,
                    ch_key TEXT NOT NULL,
                    ch_id INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, ch_key)
                )
                """
            )
    except Exception as exc:
        print(f"[config] Не удалось инициализировать таблицы кэша: {exc}")


def _load_caches_from_db() -> None:
    global _CACHE_LOADED
    _init_dynamic_tables()
    _CACHE_LOADED = True
    try:
        with closing(_connect()) as conn:
            for gid, key, r_id in conn.execute(
                "SELECT guild_id, role_key, role_id FROM dynamic_roles_v2"
            ).fetchall():
                gid_int, rid_int = int(gid), int(r_id)
                _GUILD_ROLE_CACHE.setdefault(gid_int, {})[key] = rid_int
                _DYNAMIC_ROLE_CACHE[key] = rid_int

            for gid, key, c_id in conn.execute(
                "SELECT guild_id, ch_key, ch_id FROM dynamic_channels_v2"
            ).fetchall():
                gid_int, cid_int = int(gid), int(c_id)
                _GUILD_CHANNEL_CACHE.setdefault(gid_int, {})[key] = cid_int
                _DYNAMIC_CHANNEL_CACHE[key] = cid_int

            # Мягкий подхват старых таблиц без guild_id (если v2 пуста)
            if not _DYNAMIC_ROLE_CACHE:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "dynamic_roles" in tables:
                    for key, r_id in conn.execute(
                        "SELECT role_key, role_id FROM dynamic_roles"
                    ).fetchall():
                        _DYNAMIC_ROLE_CACHE[key] = int(r_id)
                if "dynamic_channels" in tables:
                    for key, c_id in conn.execute(
                        "SELECT ch_key, ch_id FROM dynamic_channels"
                    ).fetchall():
                        _DYNAMIC_CHANNEL_CACHE[key] = int(c_id)
    except Exception as exc:
        print(f"[config] Ошибка загрузки динамического кэша из БД: {exc}")


def sync_guild_roles(guild: discord.Guild) -> dict[str, int]:
    _init_dynamic_tables()
    found: dict[str, int] = {}

    for key, expected_name in ROLE_DEFINITIONS.items():
        role = discord.utils.get(guild.roles, name=expected_name)
        if role:
            found[key] = role.id

    _GUILD_ROLE_CACHE[guild.id] = dict(found)
    _DYNAMIC_ROLE_CACHE.clear()
    _DYNAMIC_ROLE_CACHE.update(found)

    try:
        with closing(_connect()) as conn, conn:
            conn.execute("DELETE FROM dynamic_roles_v2 WHERE guild_id = ?", (guild.id,))
            conn.executemany(
                "INSERT INTO dynamic_roles_v2 (guild_id, role_key, role_id) VALUES (?, ?, ?)",
                [(guild.id, k, v) for k, v in found.items()],
            )
    except Exception as exc:
        print(f"[config] Ошибка сохранения ролей гильдии {guild.id}: {exc}")

    return found


def sync_guild_channels(guild: discord.Guild) -> dict[str, int]:
    _init_dynamic_tables()
    found: dict[str, int] = {}

    categories = list(guild.categories)
    text_like_channels = [
        ch for ch in guild.channels
        if isinstance(ch, (discord.TextChannel, discord.ForumChannel))
    ]
    voice_like_channels = [
        ch for ch in guild.channels
        if isinstance(ch, (discord.VoiceChannel, discord.StageChannel))
    ]

    for key, (ch_type, keywords, cat_keywords) in CHANNEL_DEFINITIONS.items():
        if ch_type == "category":
            pool = categories
        elif ch_type == "voice":
            pool = voice_like_channels
        else:
            pool = text_like_channels

        matched_id = 0
        for kw in keywords:
            for item in pool:
                if cat_keywords and not isinstance(item, discord.CategoryChannel):
                    cat_norm = normalize_styled_text(item.category.name) if item.category else ""
                    if not any(ck in cat_norm for ck in cat_keywords):
                        continue

                norm = normalize_styled_text(item.name)
                if kw in norm:
                    matched_id = item.id
                    break
            if matched_id:
                break

        if matched_id:
            found[key] = matched_id

    if "CH_FORM_TECH_ADMIN" not in found and "CH_FORM_CODER" in found:
        found["CH_FORM_TECH_ADMIN"] = found["CH_FORM_CODER"]

    _GUILD_CHANNEL_CACHE[guild.id] = dict(found)
    _DYNAMIC_CHANNEL_CACHE.clear()
    _DYNAMIC_CHANNEL_CACHE.update(found)

    try:
        with closing(_connect()) as conn, conn:
            conn.execute("DELETE FROM dynamic_channels_v2 WHERE guild_id = ?", (guild.id,))
            conn.executemany(
                "INSERT INTO dynamic_channels_v2 (guild_id, ch_key, ch_id) VALUES (?, ?, ?)",
                [(guild.id, k, v) for k, v in found.items()],
            )
    except Exception as exc:
        print(f"[config] Ошибка сохранения каналов гильдии {guild.id}: {exc}")

    return found


def get_role_id(key: str, guild_id: int | None = None) -> int:
    real_key = ROLE_ALIASES.get(key, key)
    if not _CACHE_LOADED:
        _load_caches_from_db()
    if guild_id is not None and guild_id in _GUILD_ROLE_CACHE:
        return _GUILD_ROLE_CACHE[guild_id].get(real_key, 0)
    return _DYNAMIC_ROLE_CACHE.get(real_key, 0)


def get_channel_id(key: str, guild_id: int | None = None) -> int:
    if not _CACHE_LOADED:
        _load_caches_from_db()
    if guild_id is not None and guild_id in _GUILD_CHANNEL_CACHE:
        return _GUILD_CHANNEL_CACHE[guild_id].get(key, 0)
    return _DYNAMIC_CHANNEL_CACHE.get(key, 0)


def __getattr__(name: str):
    if name in ROLE_DEFINITIONS or name in ROLE_ALIASES:
        return get_role_id(name)

    if name in CHANNEL_DEFINITIONS:
        return get_channel_id(name)

    if name == "BOSS_ROLES":
        return [rid for k in BOSS_ROLE_KEYS if (rid := get_role_id(k)) != 0]

    if name == "MOD_ROLES":
        return [rid for k in MOD_ROLE_KEYS if (rid := get_role_id(k)) != 0]

    if name == "STAFF_ROLES":
        return [rid for k in STAFF_ROLE_KEYS if (rid := get_role_id(k)) != 0]

    raise AttributeError(f"module 'config' has no attribute '{name}'")


_load_caches_from_db()

ENABLED_FORMS = {
    "moderator": True,
    "builder": True,
    "tester": True,
    "coder": False,
    "techadmin": True,
}
