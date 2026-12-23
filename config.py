import re
import sqlite3
import discord
from database import DB_PATH


def normalize_styled_text(text: str) -> str:
    """Убирает эмодзи и разделитель ・, оставляя чистые слова и дефисы."""
    cleaned = re.sub(r"[^\w\s\-]", " ", text.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", "-", cleaned).strip("-_")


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

STAFF_ROLE_KEYS = BOSS_ROLE_KEYS + (
    "ROLE_SR_MODERATOR",
    "ROLE_MODERATOR",
    "ROLE_JR_MODERATOR",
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


def _init_dynamic_tables() -> None:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dynamic_roles (
                    role_key TEXT PRIMARY KEY,
                    role_id INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dynamic_channels (
                    ch_key TEXT PRIMARY KEY,
                    ch_id INTEGER NOT NULL
                )
                """
            )
            conn.commit()
    except Exception:
        pass


def _load_caches_from_db() -> None:
    _init_dynamic_tables()
    try:
        with sqlite3.connect(DB_PATH) as conn:
            for key, r_id in conn.execute("SELECT role_key, role_id FROM dynamic_roles").fetchall():
                _DYNAMIC_ROLE_CACHE[key] = int(r_id)
            for key, c_id in conn.execute("SELECT ch_key, ch_id FROM dynamic_channels").fetchall():
                _DYNAMIC_CHANNEL_CACHE[key] = int(c_id)
    except Exception:
        pass


def sync_guild_roles(guild: discord.Guild) -> dict[str, int]:
    _init_dynamic_tables()
    found: dict[str, int] = {}

    for key, expected_name in ROLE_DEFINITIONS.items():
        role = discord.utils.get(guild.roles, name=expected_name)
        if role:
            found[key] = role.id
            _DYNAMIC_ROLE_CACHE[key] = role.id
        else:
            _DYNAMIC_ROLE_CACHE.pop(key, None)

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("DELETE FROM dynamic_roles")
            conn.executemany(
                "INSERT INTO dynamic_roles (role_key, role_id) VALUES (?, ?)",
                list(found.items()),
            )
            conn.commit()
    except Exception:
        pass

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
            _DYNAMIC_CHANNEL_CACHE[key] = matched_id
        else:
            _DYNAMIC_CHANNEL_CACHE.pop(key, None)

    if "CH_FORM_TECH_ADMIN" not in found and "CH_FORM_CODER" in found:
        found["CH_FORM_TECH_ADMIN"] = found["CH_FORM_CODER"]
        _DYNAMIC_CHANNEL_CACHE["CH_FORM_TECH_ADMIN"] = found["CH_FORM_CODER"]

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("DELETE FROM dynamic_channels")
            conn.executemany(
                "INSERT INTO dynamic_channels (ch_key, ch_id) VALUES (?, ?)",
                list(found.items()),
            )
            conn.commit()
    except Exception:
        pass

    return found


def get_role_id(key: str) -> int:
    real_key = ROLE_ALIASES.get(key, key)
    if not _DYNAMIC_ROLE_CACHE:
        _load_caches_from_db()
    return _DYNAMIC_ROLE_CACHE.get(real_key, 0)


def get_channel_id(key: str) -> int:
    if not _DYNAMIC_CHANNEL_CACHE:
        _load_caches_from_db()
    return _DYNAMIC_CHANNEL_CACHE.get(key, 0)


def __getattr__(name: str):
    if name in ROLE_DEFINITIONS or name in ROLE_ALIASES:
        return get_role_id(name)

    if name in CHANNEL_DEFINITIONS:
        return get_channel_id(name)

    if name == "BOSS_ROLES":
        return [rid for k in BOSS_ROLE_KEYS if (rid := get_role_id(k)) != 0]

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