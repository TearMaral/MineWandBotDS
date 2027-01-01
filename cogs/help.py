from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

import discord
from discord import app_commands
from discord.ext import commands

from utils.checks import (
    get_mc_admin_ids as _get_mc_admin_ids,
    has_guild_perm as _has_guild_perm,
    is_boss,
    is_moderator,
    is_staff,
    is_super_owner as _is_super_owner,
)


# Человекочитаемые подписи уровней доступа
LEVEL_LABELS: dict[str, str] = {
    "everyone": "👥 Все участники",
    "staff": "🛡️ Персонал",
    "moderator": "⚔️ Модератор",
    "boss": "👑 Руководство / Админ",
    "admin": "⚙️ Администратор сервера",
    "mc_admin": "🎮 MC-администратор (.env)",
    "super_owner": "🔐 Владелец бота / сервера",
}


@dataclass(frozen=True)
class CommandMeta:
    """Расширенные метаданные для команды в /help и !help."""

    name: str
    kind: str  # "slash" | "prefix"
    category: str
    summary: str
    details: str
    usage: str
    level: str = "everyone"  # см. LEVEL_LABELS
    required_perms: tuple[str, ...] = ()  # все права из списка (AND)
    any_perms: tuple[str, ...] = ()  # хотя бы одно право (OR)
    aliases: tuple[str, ...] = ()
    args: tuple[tuple[str, str], ...] = ()  # (параметр, описание)
    examples: tuple[str, ...] = ()
    note: str = ""
    hidden_from_default: bool = False


# Категории в порядке отображения в выпадающем списке
CATEGORY_ORDER: tuple[str, ...] = (
    "Общие",
    "Модерация",
    "Персонал и статистика",
    "Публикации",
    "Minecraft-мост",
    "Настройки и набор",
    "Сервер, роли и права",
    "Бэкапы и система",
    "Панели (разовая публикация)",
    "Прочие",
)

CATEGORY_EMOJIS: dict[str, str] = {
    "Общие": "📘",
    "Модерация": "🛡️",
    "Персонал и статистика": "📊",
    "Публикации": "📢",
    "Minecraft-мост": "🎮",
    "Настройки и набор": "⚙️",
    "Сервер, роли и права": "🧱",
    "Бэкапы и система": "🧰",
    "Панели (разовая публикация)": "📌",
    "Прочие": "📦",
}


# Полный реестр описаний существующих команд MineWandBotDS.
# Новые команды из будущих модулей подхватятся автоматически из bot.tree / bot.commands.
COMMAND_REGISTRY: dict[tuple[str, str], CommandMeta] = {
    # --- ОБЩИЕ ---
    ("slash", "help"): CommandMeta(
        name="help",
        kind="slash",
        category="Общие",
        summary="Показать список доступных вам команд и справку",
        details=(
            "Автоматически определяет ваши роли и права на сервере и показывает "
            "только те команды, которыми вы реально можете пользоваться. "
            "Ответ виден только вам (ephemeral)."
        ),
        usage="/help [command]",
        level="everyone",
        args=(("command", "Название команды (необязательно) для подробной справки"),),
        examples=("/help", "/help warn", "/help !reload"),
    ),
    ("prefix", "help"): CommandMeta(
        name="help",
        kind="prefix",
        category="Общие",
        summary="Показать список доступных вам команд и справку",
        details=(
            "Автоматически проверяет ваши роли и права и выводит доступные категории команд. "
            "Можно указать конкретную команду, чтобы увидеть её синтаксис и примеры."
        ),
        usage="!help [команда]",
        level="everyone",
        aliases=("помощь", "справка", "h"),
        args=(("команда", "Имя команды с префиксом / или ! либо без него"),),
        examples=("!help", "!help mute", "!help !sync_perms"),
    ),
    ("slash", "guide"): CommandMeta(
        name="guide",
        kind="slash",
        category="Общие",
        summary="Краткий путеводитель по серверу",
        details="Показывает ссылки на основные каналы сервера: правила, верификацию, тикеты и подачу заявок.",
        usage="/guide",
        level="everyone",
        examples=("/guide",),
    ),
    ("prefix", "ping"): CommandMeta(
        name="ping",
        kind="prefix",
        category="Общие",
        summary="Проверить задержку (пинг) и аптайм бота",
        details="Выводит задержку до API Discord в миллисекундах, время работы текущей сессии и число загруженных модулей.",
        usage="!ping",
        level="everyone",
        aliases=("пинг",),
        examples=("!ping",),
    ),
    ("slash", "mc_status"): CommandMeta(
        name="mc_status",
        kind="slash",
        category="Общие",
        summary="Показать текущий статус Minecraft-сервера",
        details="Отображает состояние подключения к серверу MineWand, онлайн и основные данные из последнего пакета статуса.",
        usage="/mc_status",
        level="everyone",
        examples=("/mc_status",),
    ),
    # --- МОДЕРАЦИЯ ---
    ("slash", "warn"): CommandMeta(
        name="warn",
        kind="slash",
        category="Модерация",
        summary="Выдать предупреждение (варн) участнику",
        details=(
            "Записывает предупреждение в SQLite, отправляет уведомление нарушителю в ЛС и лог в #логи. "
            "При достижении 3 предупреждений бот автоматически выдаёт тайм-аут на 24 часа."
        ),
        usage="/warn <member> <reason>",
        level="moderator",
        args=(
            ("member", "Участник сервера (нельзя наказать бота, себя, владельца или роль >= вашей)"),
            ("reason", "Причина предупреждения"),
        ),
        examples=("/warn @Игрок Флуд в чате",),
    ),
    ("slash", "warns"): CommandMeta(
        name="warns",
        kind="slash",
        category="Модерация",
        summary="Посмотреть список предупреждений участника",
        details="Выводит историю всех активных варнов выбранного участника с их ID, модератором и датой.",
        usage="/warns <member>",
        level="staff",
        args=(("member", "Участник, чьи предупреждения нужно посмотреть"),),
        examples=("/warns @Игрок",),
    ),
    ("slash", "unwarn"): CommandMeta(
        name="unwarn",
        kind="slash",
        category="Модерация",
        summary="Снять предупреждение по его ID",
        details="Удаляет одно конкретное предупреждение из базы данных по номеру warn_id (узнать можно через /warns).",
        usage="/unwarn <warn_id>",
        level="moderator",
        args=(("warn_id", "Числовой ID предупреждения из /warns"),),
        examples=("/unwarn 14",),
    ),
    ("slash", "clearwarns"): CommandMeta(
        name="clearwarns",
        kind="slash",
        category="Модерация",
        summary="Очистить все предупреждения участника",
        details="Полностью удаляет историю предупреждений указанного участника и записывает действие в #логи.",
        usage="/clearwarns <member>",
        level="boss",
        args=(("member", "Участник, которому нужно сбросить все варны"),),
        examples=("/clearwarns @Игрок",),
    ),
    ("slash", "mute"): CommandMeta(
        name="mute",
        kind="slash",
        category="Модерация",
        summary="Выдать тайм-аут (мут) участнику",
        details=(
            "Выдаёт Discord timeout на указанное время (максимум 28 дней), уведомляет участника в ЛС и пишет лог."
        ),
        usage="/mute <member> <duration> [reason]",
        level="moderator",
        required_perms=("moderate_members",),
        args=(
            ("member", "Нарушитель"),
            ("duration", "Длительность: число + m/h/d (или м/ч/д), например 30m, 2h, 1d"),
            ("reason", "Причина мута (необязательно)"),
        ),
        examples=("/mute @Игрок 30m Оскорбления", "/mute @Игрок 1d"),
    ),
    ("slash", "unmute"): CommandMeta(
        name="unmute",
        kind="slash",
        category="Модерация",
        summary="Снять тайм-аут (мут) с участника",
        details="Досрочно снимает активный Discord timeout с выбранного участника и записывает событие в #логи.",
        usage="/unmute <member>",
        level="moderator",
        required_perms=("moderate_members",),
        args=(("member", "Участник, с которого нужно снять мут"),),
        examples=("/unmute @Игрок",),
    ),
    ("slash", "kick"): CommandMeta(
        name="kick",
        kind="slash",
        category="Модерация",
        summary="Выгнать (кикнуть) участника с сервера",
        details="Исключает участника с сервера с учётом иерархии ролей, пробует отправить причину в ЛС и логирует действие.",
        usage="/kick <member> [reason]",
        level="moderator",
        required_perms=("kick_members",),
        args=(
            ("member", "Участник для исключения"),
            ("reason", "Причина кика (необязательно)"),
        ),
        examples=("/kick @Игрок Нарушение правил",),
    ),
    ("slash", "ban"): CommandMeta(
        name="ban",
        kind="slash",
        category="Модерация",
        summary="Заблокировать пользователя на сервере",
        details="Банит участника (или пользователя по ID) с проверкой иерархии ролей и отправкой записи в #логи.",
        usage="/ban <user> [reason] [delete_days]",
        level="moderator",
        required_perms=("ban_members",),
        args=(
            ("user", "Участник или пользователь для блокировки"),
            ("reason", "Причина бана (необязательно)"),
            ("delete_days", "За сколько дней удалить сообщения (если указано)"),
        ),
        examples=("/ban @Нарушитель Реклама",),
    ),
    ("slash", "unban"): CommandMeta(
        name="unban",
        kind="slash",
        category="Модерация",
        summary="Разблокировать пользователя по его ID",
        details="Снимает бан по числовому Discord ID пользователя и логирует разбан.",
        usage="/unban <user_id>",
        level="boss",
        required_perms=("ban_members",),
        args=(("user_id", "Числовой Discord ID заблокированного пользователя"),),
        examples=("/unban 123456789012345678",),
    ),
    ("slash", "clear"): CommandMeta(
        name="clear",
        kind="slash",
        category="Модерация",
        summary="Удалить последние сообщения в текущем канале",
        details="Массово удаляет от 1 до 100 последних сообщений в канале, где вызвана команда.",
        usage="/clear <amount>",
        level="moderator",
        required_perms=("manage_messages",),
        args=(("amount", "Количество сообщений от 1 до 100"),),
        examples=("/clear 25",),
    ),
    ("slash", "slowmode"): CommandMeta(
        name="slowmode",
        kind="slash",
        category="Модерация",
        summary="Установить медленный режим в текущем канале",
        details="Задаёт задержку между сообщениями пользователей в канале (0 — выключить).",
        usage="/slowmode <seconds>",
        level="moderator",
        required_perms=("manage_messages",),
        args=(("seconds", "Задержка в секундах (0 для отключения)"),),
        examples=("/slowmode 10", "/slowmode 0"),
    ),
    ("slash", "lock"): CommandMeta(
        name="lock",
        kind="slash",
        category="Модерация",
        summary="Закрыть текущий канал для отправки сообщений",
        details="Запрещает @everyone писать в текущем канале и публикует уведомление о блокировке.",
        usage="/lock [reason]",
        level="moderator",
        any_perms=("kick_members", "manage_channels"),
        args=(("reason", "Причина блокировки (необязательно)"),),
        examples=("/lock Разбирательство модерации",),
    ),
    ("slash", "unlock"): CommandMeta(
        name="unlock",
        kind="slash",
        category="Модерация",
        summary="Открыть текущий канал для отправки сообщений",
        details="Возвращает возможность отправки сообщений в ранее закрытом канале.",
        usage="/unlock",
        level="moderator",
        any_perms=("kick_members", "manage_channels"),
        examples=("/unlock",),
    ),
    ("slash", "userinfo"): CommandMeta(
        name="userinfo",
        kind="slash",
        category="Модерация",
        summary="Информация об участнике, его варнах и статусе",
        details="Показывает профиль участника, дату регистрации и входа на сервер, роли и количество предупреждений.",
        usage="/userinfo [member]",
        level="staff",
        args=(("member", "Участник (по умолчанию — вы сами)"),),
        examples=("/userinfo", "/userinfo @Игрок"),
    ),
    # --- ПЕРСОНАЛ И СТАТИСТИКА ---
    ("slash", "staff_stats"): CommandMeta(
        name="staff_stats",
        kind="slash",
        category="Персонал и статистика",
        summary="Карточка активности сотрудника",
        details="Показывает выполненные задачи, задачи в работе, выданные варны и время в голосовых каналах.",
        usage="/staff_stats [member]",
        level="staff",
        args=(("member", "Сотрудник команды (по умолчанию — вы)"),),
        examples=("/staff_stats", "/staff_stats @Модератор"),
    ),
    ("slash", "staff_top"): CommandMeta(
        name="staff_top",
        kind="slash",
        category="Персонал и статистика",
        summary="Общий рейтинг активности всей команды",
        details="Формирует топ-15 сотрудников по задачам, варнам и времени в голосовых каналах.",
        usage="/staff_top",
        level="boss",
        examples=("/staff_top",),
    ),
    # --- ПУБЛИКАЦИИ ---
    ("slash", "post"): CommandMeta(
        name="post",
        kind="slash",
        category="Публикации",
        summary="Опубликовать или запланировать Embed-пост",
        details="Открывает конструктор красивого поста от имени бота с выбором канала, цвета, баннера, пинга и отложенной публикации.",
        usage="/post [параметры]",
        level="boss",
        examples=("/post",),
    ),
    ("slash", "scheduled_posts"): CommandMeta(
        name="scheduled_posts",
        kind="slash",
        category="Публикации",
        summary="Список запланированных постов",
        details="Показывает все отложенные Embed-посты с их ID, каналом и временем публикации.",
        usage="/scheduled_posts",
        level="boss",
        examples=("/scheduled_posts",),
    ),
    ("slash", "cancel_post"): CommandMeta(
        name="cancel_post",
        kind="slash",
        category="Публикации",
        summary="Отменить запланированный пост по ID",
        details="Удаляет запланированный пост из очереди публикации по его ID из /scheduled_posts.",
        usage="/cancel_post <post_id>",
        level="boss",
        args=(("post_id", "ID запланированного поста"),),
        examples=("/cancel_post 3",),
    ),
    ("slash", "post_now"): CommandMeta(
        name="post_now",
        kind="slash",
        category="Публикации",
        summary="Опубликовать запланированный пост прямо сейчас",
        details="Немедленно отправляет выбранный отложенный пост, не дожидаясь указанного времени.",
        usage="/post_now <post_id>",
        level="boss",
        args=(("post_id", "ID запланированного поста"),),
        examples=("/post_now 3",),
    ),
    ("slash", "edit_post"): CommandMeta(
        name="edit_post",
        kind="slash",
        category="Публикации",
        summary="Отредактировать существующий Embed-пост бота",
        details="Открывает редактор ранее отправленного Embed-поста бота по ID сообщения.",
        usage="/edit_post <message_id> [channel]",
        level="boss",
        args=(
            ("message_id", "ID сообщения бота"),
            ("channel", "Канал с сообщением (по умолчанию — текущий)"),
        ),
        examples=("/edit_post 1234567890123456789",),
    ),
    ("slash", "say"): CommandMeta(
        name="say",
        kind="slash",
        category="Публикации",
        summary="Отправить обычное текстовое сообщение от лица бота",
        details="Отправляет простой текст от имени бота в текущий или выбранный канал.",
        usage="/say <text> [channel]",
        level="boss",
        args=(
            ("text", "Текст сообщения"),
            ("channel", "Целевой канал (необязательно)"),
        ),
        examples=("/say Сервер открыт!",),
    ),
    # --- MINECRAFT-МОСТ ---
    ("slash", "mc_live_setup"): CommandMeta(
        name="mc_live_setup",
        kind="slash",
        category="Minecraft-мост",
        summary="Создать live-сообщение статуса в текущем канале",
        details="Публикует сообщение, которое автоматически обновляется каждые 15 секунд по WebSocket-мосту.",
        usage="/mc_live_setup",
        level="mc_admin",
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_live_setup",),
    ),
    ("slash", "mc_techon"): CommandMeta(
        name="mc_techon",
        kind="slash",
        category="Minecraft-мост",
        summary="Включить режим тех. работ на MC-сервере",
        details="Отправляет команду techon на подключённый Minecraft-сервер через WebSocket-мост.",
        usage="/mc_techon",
        level="mc_admin",
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_techon",),
    ),
    ("slash", "mc_techoff"): CommandMeta(
        name="mc_techoff",
        kind="slash",
        category="Minecraft-мост",
        summary="Выключить режим тех. работ на MC-сервере",
        details="Отправляет команду techoff на подключённый Minecraft-сервер через WebSocket-мост.",
        usage="/mc_techoff",
        level="mc_admin",
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_techoff",),
    ),
    ("slash", "mc_restart"): CommandMeta(
        name="mc_restart",
        kind="slash",
        category="Minecraft-мост",
        summary="Перезагрузить Minecraft-сервер",
        details="Отправляет действие restart через WebSocket-мост плагину на сервере.",
        usage="/mc_restart",
        level="mc_admin",
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_restart",),
    ),
    ("slash", "mc_cmd"): CommandMeta(
        name="mc_cmd",
        kind="slash",
        category="Minecraft-мост",
        summary="Выполнить разрешённую команду в консоли MC-сервера",
        details="Отправляет произвольную команду из белого списка плагина (без начального слэша).",
        usage="/mc_cmd <command>",
        level="mc_admin",
        args=(("command", "Команда без /, например techon"),),
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_cmd techon",),
    ),
    ("slash", "mc_reload"): CommandMeta(
        name="mc_reload",
        kind="slash",
        category="Minecraft-мост",
        summary="Перезагрузить конфиг плагина и права моста",
        details="Перечитывает MC_ADMIN_IDS / MC_CONTROL_CHANNEL_ID из .env и отправляет reload на сервер без рестарта.",
        usage="/mc_reload",
        level="mc_admin",
        note="Доступ зависит от MC_ADMIN_IDS и MC_CONTROL_CHANNEL_ID в .env.",
        examples=("/mc_reload",),
    ),
    # --- НАСТРОЙКИ И НАБОР ---
    ("slash", "settings"): CommandMeta(
        name="settings",
        kind="slash",
        category="Настройки и набор",
        summary="Интерактивная панель настроек сервера",
        details="Позволяет переопределить каналы, категории, роли и параметры набора в SQLite без правки config.py.",
        usage="/settings",
        level="admin",
        note="Команда скрыта в Discord для участников без права Administrator.",
        examples=("/settings",),
    ),
    ("slash", "setup_applications"): CommandMeta(
        name="setup_applications",
        kind="slash",
        category="Настройки и набор",
        summary="Опубликовать панели набора и кнопки анкет",
        details="Отправляет панель выбора должности в #заявка и кнопки старта анкеты в каналы анкет.",
        usage="/setup_applications",
        level="boss",
        note="В Discord по умолчанию требует право Administrator.",
        examples=("/setup_applications",),
    ),
    ("slash", "toggle_application"): CommandMeta(
        name="toggle_application",
        kind="slash",
        category="Настройки и набор",
        summary="Включить или отключить набор по выбранной анкете",
        details="Переключает доступность подачи заявки на конкретную должность (например, Модератор, Билдер).",
        usage="/toggle_application <role> <enabled>",
        level="boss",
        examples=("/toggle_application",),
    ),
    ("slash", "reset_apply_cooldown"): CommandMeta(
        name="reset_apply_cooldown",
        kind="slash",
        category="Настройки и набор",
        summary="Сбросить кулдаун подачи заявки для участника",
        details="Досрочно снимает 24-часовой кулдаун и позволяет пользователю повторно открыть анкету.",
        usage="/reset_apply_cooldown <member> [role]",
        level="boss",
        examples=("/reset_apply_cooldown @Игрок",),
    ),
    # --- СЕРВЕР, РОЛИ И ПРАВА ---
    ("prefix", "setup_roles"): CommandMeta(
        name="setup_roles",
        kind="prefix",
        category="Сервер, роли и права",
        summary="Создать и настроить иерархию ролей сервера",
        details="Разворачивает роли с цветами и гранулярными правами без лишней выдачи Administrator.",
        usage="!setup_roles",
        level="boss",
        aliases=("создать_роли",),
        examples=("!setup_roles",),
    ),
    ("prefix", "roles_audit"): CommandMeta(
        name="roles_audit",
        kind="prefix",
        category="Сервер, роли и права",
        summary="Аудит безопасности ролей сервера",
        details="Ищет роли с Administrator, опасные права у @everyone и утечки прав через декоративные плашки.",
        usage="!roles_audit",
        level="boss",
        aliases=("аудит_ролей",),
        examples=("!roles_audit",),
    ),
    ("prefix", "setup_channels"): CommandMeta(
        name="setup_channels",
        kind="prefix",
        category="Сервер, роли и права",
        summary="Создать недостающие каналы и категории бота",
        details="Автоматически разворачивает структуру каналов и категорий согласно конфигурации.",
        usage="!setup_channels",
        level="boss",
        aliases=("создать_каналы",),
        examples=("!setup_channels",),
    ),
    ("prefix", "sync_perms"): CommandMeta(
        name="sync_perms",
        kind="prefix",
        category="Сервер, роли и права",
        summary="Применить матрицу прав доступа к каналам",
        details="Настраивает overwrites для всех категорий и каналов сервера либо только для указанной категории.",
        usage="!sync_perms [категория]",
        level="boss",
        aliases=("настроить_права",),
        args=(("категория", "Название категории (необязательно — иначе все)"),),
        examples=("!sync_perms", "!sync_perms Персонал"),
    ),
    ("prefix", "channels_status"): CommandMeta(
        name="channels_status",
        kind="prefix",
        category="Сервер, роли и права",
        summary="Показать привязку каналов и категорий",
        details="Выводит диагностический список того, какие каналы/категории бот нашёл и привязал.",
        usage="!channels_status",
        level="boss",
        aliases=("статус_каналов",),
        examples=("!channels_status",),
    ),
    # --- БЭКАПЫ И СИСТЕМА ---
    ("prefix", "backup"): CommandMeta(
        name="backup",
        kind="prefix",
        category="Бэкапы и система",
        summary="Создать полный бэкап БД, сервера и сообщений бота",
        details="Собирает ZIP-архив с database.db, server.json и bot_messages.json, хранит последние копии в backups/.",
        usage="!backup",
        level="super_owner",
        aliases=("бэкап", "бекап"),
        examples=("!backup",),
    ),
    ("prefix", "backups"): CommandMeta(
        name="backups",
        kind="prefix",
        category="Бэкапы и система",
        summary="Список доступных полных бэкапов",
        details="Показывает сохранённые архивы в backups/ с размером и количеством ролей/каналов/сообщений.",
        usage="!backups",
        level="super_owner",
        aliases=("бэкапы", "бекапы"),
        examples=("!backups",),
    ),
    ("prefix", "restore"): CommandMeta(
        name="restore",
        kind="prefix",
        category="Бэкапы и система",
        summary="Восстановить БД, структуру сервера и сообщения из бэкапа",
        details="Открывает диалог подтверждения. Автоматически создаёт pre_restore_*.db перед перезаписью БД.",
        usage="!restore [имя_архива]",
        level="super_owner",
        aliases=("восстановить",),
        args=(("имя_архива", "Имя файла из !backups (по умолчанию — самый свежий)"),),
        note="⚠️ При восстановлении структуры сервера всё, что создано после бэкапа, будет удалено!",
        examples=("!restore", "!restore backup_2027-01-01.zip"),
    ),
    ("prefix", "cogs"): CommandMeta(
        name="cogs",
        kind="prefix",
        category="Бэкапы и система",
        summary="Список всех модулей бота и их статус",
        details="Показывает, какие файлы из папки cogs/ сейчас загружены, а какие отключены.",
        usage="!cogs",
        level="boss",
        aliases=("modules", "модули"),
        examples=("!cogs",),
    ),
    ("prefix", "reload"): CommandMeta(
        name="reload",
        kind="prefix",
        category="Бэкапы и система",
        summary="Загрузить или перезагрузить модуль(и) без остановки бота",
        details="Перезагружает config.py и utils/checks.py, затем указанный модуль (или все сразу) и синхронизирует /команды.",
        usage="!reload [модуль|all]",
        level="boss",
        aliases=("load", "перезагрузить"),
        args=(("модуль", "Имя модуля без .py или all (по умолчанию all)"),),
        examples=("!reload tickets", "!reload all"),
    ),
    ("prefix", "unload"): CommandMeta(
        name="unload",
        kind="prefix",
        category="Бэкапы и система",
        summary="Отключить указанный модуль из памяти",
        details="Выгружает выбранный cog (системный модуль core выгрузить нельзя).",
        usage="!unload <модуль>",
        level="boss",
        aliases=("выгрузить",),
        args=(("модуль", "Имя модуля без .py"),),
        examples=("!unload github_feed",),
    ),
    ("prefix", "sync"): CommandMeta(
        name="sync",
        kind="prefix",
        category="Бэкапы и система",
        summary="Очистить дубликаты и синхронизировать слэш-команды",
        details="Принудительно синхронизирует дерево слэш-команд с Discord API.",
        usage="!sync",
        level="boss",
        aliases=("синк",),
        note="После синхронизации нажмите Ctrl+R в Discord, чтобы обновить список.",
        examples=("!sync",),
    ),
    ("prefix", "restart"): CommandMeta(
        name="restart",
        kind="prefix",
        category="Бэкапы и система",
        summary="Полный перезапуск процесса бота",
        details="Перезапускает Python-процесс (применяет правки в main.py, database.py, config.py).",
        usage="!restart",
        level="boss",
        aliases=("рестарт",),
        examples=("!restart",),
    ),
    ("prefix", "stop"): CommandMeta(
        name="stop",
        kind="prefix",
        category="Бэкапы и система",
        summary="Корректно остановить и выключить бота",
        details="Отправляет уведомление в #логи и завершает работу бота.",
        usage="!stop",
        level="boss",
        aliases=("shutdown", "стоп"),
        examples=("!stop",),
    ),
    ("prefix", "adminhelp"): CommandMeta(
        name="adminhelp",
        kind="prefix",
        category="Бэкапы и система",
        summary="Краткая системная справка для руководства",
        details="Перенаправляет на единую интерактивную справку !help с автоопределением прав.",
        usage="!adminhelp",
        level="everyone",
        aliases=("syshelp", "команды"),
        examples=("!adminhelp",),
    ),
    ("slash", "stats"): CommandMeta(
        name="stats",
        kind="slash",
        category="Бэкапы и система",
        summary="Потребление ресурсов бота (CPU/RAM) в реальном времени",
        details="Показывает загрузку памяти, процессора и системную сводку процесса бота.",
        usage="/stats",
        level="boss",
        examples=("/stats",),
    ),
    ("prefix", "stats"): CommandMeta(
        name="stats",
        kind="prefix",
        category="Бэкапы и система",
        summary="Потребление ресурсов бота (CPU/RAM) в реальном времени",
        details="Префиксный аналог /stats с показом использования RAM/CPU.",
        usage="!stats",
        level="boss",
        aliases=("res", "ram"),
        examples=("!stats",),
    ),
    # --- ПАНЕЛИ ---
    ("prefix", "верификация"): CommandMeta(
        name="верификация",
        kind="prefix",
        category="Панели (разовая публикация)",
        summary="Опубликовать карточку верификации в текущий канал",
        details="Отправляет Persistent View верификации с кнопками-ловушками против рейдов (обычно в #верификация).",
        usage="!верификация",
        level="boss",
        examples=("!верификация",),
    ),
    ("prefix", "войспанель"): CommandMeta(
        name="войспанель",
        kind="prefix",
        category="Панели (разовая публикация)",
        summary="Опубликовать панель управления голосовыми каналами",
        details="Отправляет постоянную панель настройки временных войсов (обычно в #управление-гк).",
        usage="!войспанель",
        level="boss",
        examples=("!войспанель",),
    ),
    ("prefix", "тикеты"): CommandMeta(
        name="тикеты",
        kind="prefix",
        category="Панели (разовая публикация)",
        summary="Опубликовать панель создания тикетов",
        details="Отправляет меню с категориями обращений в службу поддержки (обычно в #обращение).",
        usage="!тикеты",
        level="boss",
        aliases=("tickets_panel",),
        examples=("!тикеты",),
    ),
    ("prefix", "задачи"): CommandMeta(
        name="задачи",
        kind="prefix",
        category="Панели (разовая публикация)",
        summary="Опубликовать панель постановки задач",
        details="Отправляет постоянную панель создания задач персонала (обычно в #составление-задач).",
        usage="!задачи",
        level="boss",
        examples=("!задачи",),
    ),
}


def _passes_level(
    level: str,
    user: discord.abc.User,
    guild: discord.Guild | None,
    bot: commands.Bot,
    super_owner: bool,
) -> bool:
    if level == "everyone":
        return True
    if level == "super_owner":
        return super_owner
    if level == "mc_admin":
        admin_ids = _get_mc_admin_ids(bot)
        return bool(admin_ids and user.id in admin_ids)
    if not isinstance(user, discord.Member) or not guild:
        return super_owner
    if level == "admin":
        return user.id == guild.owner_id or bool(user.guild_permissions.administrator)
    if level == "boss":
        return is_boss(user)
    if level == "moderator":
        return is_moderator(user)
    if level == "staff":
        return is_staff(user)
    return False


def _detect_level_from_permissions(default_perms: discord.Permissions | None) -> str:
    if not default_perms or default_perms.value == 0:
        return "everyone"
    if default_perms.administrator:
        return "admin"
    if default_perms.manage_guild or default_perms.manage_roles or default_perms.manage_channels:
        return "boss"
    if default_perms.moderate_members or default_perms.kick_members or default_perms.ban_members or default_perms.manage_messages:
        return "moderator"
    return "staff"


def _build_fallback_meta_slash(cmd: app_commands.Command) -> CommandMeta:
    level = _detect_level_from_permissions(cmd.default_permissions)
    args = tuple((p.name, p.description or "Без описания") for p in cmd.parameters)
    usage_args = " ".join(
        f"<{p.name}>" if p.required else f"[{p.name}]" for p in cmd.parameters
    )
    usage = f"/{cmd.qualified_name} {usage_args}".strip()
    return CommandMeta(
        name=cmd.qualified_name,
        kind="slash",
        category="Прочие",
        summary=cmd.description or "Без описания",
        details=cmd.description or "Автоматически обнаруженная слэш-команда.",
        usage=usage,
        level=level,
        args=args,
    )


def _build_fallback_meta_prefix(cmd: commands.Command) -> CommandMeta:
    first_doc = (cmd.help or cmd.short_doc or "Без описания").strip()
    sig = f" {cmd.signature}" if cmd.signature else ""
    return CommandMeta(
        name=cmd.qualified_name,
        kind="prefix",
        category="Прочие",
        summary=first_doc.splitlines()[0][:100],
        details=first_doc,
        usage=f"!{cmd.qualified_name}{sig}",
        level="everyone",
        aliases=tuple(cmd.aliases),
    )


def _format_cmd_display(meta: CommandMeta) -> str:
    return f"/{meta.name}" if meta.kind == "slash" else f"!{meta.name}"


def _format_access_badge(meta: CommandMeta) -> str:
    parts = [LEVEL_LABELS.get(meta.level, meta.level)]
    if meta.required_perms:
        perms_str = " + ".join(f"`{p}`" for p in meta.required_perms)
        parts.append(f"(нужно: {perms_str})")
    elif meta.any_perms:
        perms_str = " или ".join(f"`{p}`" for p in meta.any_perms)
        parts.append(f"(нужно: {perms_str})")
    return " ".join(parts)


async def _collect_visible_commands(
    bot: commands.Bot,
    user: discord.abc.User,
    guild: discord.Guild | None,
    channel: discord.abc.Messageable | None = None,
) -> list[CommandMeta]:
    """Собирает все загруженные команды и фильтрует их по реальным правам участника."""
    super_owner = await _is_super_owner(bot, user, guild)
    visible: list[CommandMeta] = []
    seen_keys: set[tuple[str, str]] = set()

    def _can_see(meta: CommandMeta, raw_slash: app_commands.Command | None = None) -> bool:
        if meta.hidden_from_default:
            return False
        if not _passes_level(meta.level, user, guild, bot, super_owner):
            return False
        if isinstance(user, discord.Member) and guild:
            for perm in meta.required_perms:
                if not _has_guild_perm(user, perm):
                    return False
            if meta.any_perms and not any(_has_guild_perm(user, p) for p in meta.any_perms):
                return False
            # Учитываем default_permissions из Discord, если они заданы на слэш-команде
            if raw_slash and raw_slash.default_permissions and raw_slash.default_permissions.value:
                if user.id != guild.owner_id and not user.guild_permissions.is_superset(
                    raw_slash.default_permissions
                ):
                    return False
        return True

    # 1. Слэш-команды из дерева бота
    for cmd in bot.tree.walk_commands():
        if isinstance(cmd, app_commands.Group):
            continue
        key = ("slash", cmd.qualified_name)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        meta = COMMAND_REGISTRY.get(key) or _build_fallback_meta_slash(cmd)
        if _can_see(meta, raw_slash=cmd):
            visible.append(meta)

    # 2. Префиксные команды
    for cmd in bot.commands:
        if cmd.hidden:
            continue
        key = ("prefix", cmd.qualified_name)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        meta = COMMAND_REGISTRY.get(key) or _build_fallback_meta_prefix(cmd)
        if _can_see(meta):
            visible.append(meta)

    # Сортировка по порядку категорий, затем по типу (/ раньше !) и имени
    cat_index = {name: idx for idx, name in enumerate(CATEGORY_ORDER)}
    visible.sort(
        key=lambda m: (
            cat_index.get(m.category, 999),
            0 if m.kind == "slash" else 1,
            m.name.lower(),
        )
    )
    return visible


def _user_role_summary(
    bot: commands.Bot,
    user: discord.abc.User,
    guild: discord.Guild | None,
    super_owner: bool,
) -> str:
    badges: list[str] = ["Участник"]
    if isinstance(user, discord.Member) and guild:
        if is_staff(user):
            badges.append("Персонал")
        if is_moderator(user):
            badges.append("Модератор")
        if is_boss(user):
            badges.append("Руководство")
        if user.id == guild.owner_id or user.guild_permissions.administrator:
            badges.append("Администратор сервера")
    if user.id in _get_mc_admin_ids(bot):
        badges.append("MC-админ")
    if super_owner:
        badges.append("Владелец бота/сервера")
    return " · ".join(badges)


def _find_command(visible: Iterable[CommandMeta], query: str) -> CommandMeta | None:
    q = query.strip().lower()
    if not q:
        return None
    prefer_kind: str | None = None
    if q.startswith("/"):
        prefer_kind = "slash"
        q = q[1:]
    elif q.startswith("!"):
        prefer_kind = "prefix"
        q = q[1:]

    items = list(visible)
    # 1. Точное совпадение с учётом префикса
    for m in items:
        if prefer_kind and m.kind != prefer_kind:
            continue
        if m.name.lower() == q:
            return m
    # 2. Точное совпадение по алиасу
    for m in items:
        if prefer_kind and m.kind != prefer_kind:
            continue
        if q in {a.lower() for a in m.aliases}:
            return m
    # 3. Частичное совпадение
    for m in items:
        if prefer_kind and m.kind != prefer_kind:
            continue
        if q in m.name.lower():
            return m
    return None


def _build_overview_embed(
    visible: list[CommandMeta],
    role_summary: str,
) -> discord.Embed:
    grouped: dict[str, list[CommandMeta]] = {}
    for meta in visible:
        grouped.setdefault(meta.category, []).append(meta)

    embed = discord.Embed(
        title="📖 Справка по командам MineWand",
        description=(
            f"**Определённый уровень доступа:** {role_summary}\n"
            f"**Доступно команд:** `{len(visible)}`\n\n"
            "Выберите категорию в меню ниже, чтобы увидеть полные описания и синтаксис. "
            "Для одной команды: `/help command:<имя>` или `!help <имя>`."
        ),
        color=discord.Color.blurple(),
    )

    for cat in CATEGORY_ORDER:
        cmds = grouped.get(cat)
        if not cmds:
            continue
        emoji = CATEGORY_EMOJIS.get(cat, "📦")
        preview = ", ".join(f"`{_format_cmd_display(c)}`" for c in cmds[:12])
        if len(cmds) > 12:
            preview += f" … (+{len(cmds) - 12})"
        embed.add_field(
            name=f"{emoji} {cat} ({len(cmds)})",
            value=preview,
            inline=False,
        )

    embed.set_footer(text="Список сформирован автоматически под ваши текущие права")
    return embed


def _build_category_embed(
    category: str,
    cmds: list[CommandMeta],
    page: int = 0,
    per_page: int = 7,
) -> tuple[discord.Embed, int]:
    total_pages = max(1, (len(cmds) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = cmds[page * per_page : (page + 1) * per_page]

    emoji = CATEGORY_EMOJIS.get(category, "📦")
    lines: list[str] = []
    for m in chunk:
        aliases_txt = ""
        if m.aliases:
            aliases_txt = " · алиасы: " + ", ".join(f"`!{a}`" for a in m.aliases)
        lines.append(
            f"**`{m.usage}`**{aliases_txt}\n"
            f"{m.summary}\n"
            f"*{_format_access_badge(m)}*"
        )

    embed = discord.Embed(
        title=f"{emoji} {category}",
        description="\n\n".join(lines) or "В этой категории нет доступных команд.",
        color=discord.Color.blurple(),
    )
    embed.set_footer(
        text=f"Страница {page + 1}/{total_pages} · Подробнее: /help command:<имя>"
    )
    return embed, total_pages


def _build_detail_embed(meta: CommandMeta) -> discord.Embed:
    emoji = CATEGORY_EMOJIS.get(meta.category, "📦")
    embed = discord.Embed(
        title=f"{emoji} Команда `{_format_cmd_display(meta)}`",
        description=meta.details,
        color=discord.Color.green(),
    )
    embed.add_field(name="Синтаксис", value=f"`{meta.usage}`", inline=False)
    embed.add_field(name="Категория", value=meta.category, inline=True)
    embed.add_field(name="Доступ", value=_format_access_badge(meta), inline=True)

    if meta.aliases:
        embed.add_field(
            name="Алиасы",
            value=", ".join(f"`!{a}`" for a in meta.aliases),
            inline=False,
        )
    if meta.args:
        args_text = "\n".join(f"• `{k}` — {v}" for k, v in meta.args)
        embed.add_field(name="Параметры", value=args_text, inline=False)
    if meta.examples:
        embed.add_field(
            name="Примеры",
            value="\n".join(f"`{ex}`" for ex in meta.examples),
            inline=False,
        )
    if meta.note:
        embed.add_field(name="Примечание", value=meta.note, inline=False)

    embed.set_footer(text="Тип: слэш-команда (/)" if meta.kind == "slash" else "Тип: префиксная команда (!)")
    return embed


class HelpCategorySelect(discord.ui.Select):
    def __init__(self, categories: list[str], grouped: dict[str, list[CommandMeta]]):
        options = [
            discord.SelectOption(
                label="Обзор всех категорий",
                value="__overview__",
                emoji="📖",
                description="Вернуться на главную страницу справки",
            )
        ]
        for cat in categories[:24]:
            options.append(
                discord.SelectOption(
                    label=cat[:100],
                    value=cat,
                    emoji=CATEGORY_EMOJIS.get(cat, "📦"),
                    description=f"Доступных команд: {len(grouped.get(cat, []))}",
                )
            )
        super().__init__(
            placeholder="Выберите категорию команд…",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: HelpView = self.view  # type: ignore[assignment]
        selected = self.values[0]
        if selected == "__overview__":
            view.current_category = None
            view.page = 0
            view._sync_buttons(1)
            await interaction.response.edit_message(
                embed=_build_overview_embed(view.visible, view.role_summary),
                view=view,
            )
            return

        view.current_category = selected
        view.page = 0
        cmds = view.grouped.get(selected, [])
        embed, total_pages = _build_category_embed(selected, cmds, page=0)
        view._sync_buttons(total_pages)
        await interaction.response.edit_message(embed=embed, view=view)


class HelpView(discord.ui.View):
    def __init__(
        self,
        author_id: int,
        visible: list[CommandMeta],
        role_summary: str,
    ):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.visible = visible
        self.role_summary = role_summary
        self.current_category: str | None = None
        self.page = 0

        self.grouped: dict[str, list[CommandMeta]] = {}
        for m in visible:
            self.grouped.setdefault(m.category, []).append(m)

        categories = [c for c in CATEGORY_ORDER if c in self.grouped]
        self.add_item(HelpCategorySelect(categories, self.grouped))
        self._sync_buttons(1)

    def _sync_buttons(self, total_pages: int) -> None:
        show_nav = self.current_category is not None and total_pages > 1
        self.prev_page.disabled = not show_nav or self.page <= 0
        self.next_page.disabled = not show_nav or self.page >= total_pages - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Это меню вызвано другим участником. Запустите свой `/help`.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="⬅️ Назад", style=discord.ButtonStyle.secondary, row=1)
    async def prev_page(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.current_category:
            return
        self.page = max(0, self.page - 1)
        cmds = self.grouped.get(self.current_category, [])
        embed, total_pages = _build_category_embed(self.current_category, cmds, self.page)
        self._sync_buttons(total_pages)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Вперёд ➡️", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, _: discord.ui.Button):
        if not self.current_category:
            return
        cmds = self.grouped.get(self.current_category, [])
        total_pages = max(1, (len(cmds) + 6) // 7)
        self.page = min(total_pages - 1, self.page + 1)
        embed, total_pages = _build_category_embed(self.current_category, cmds, self.page)
        self._sync_buttons(total_pages)
        await interaction.response.edit_message(embed=embed, view=self)


class HelpCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _command_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        visible = await _collect_visible_commands(
            self.bot,
            interaction.user,
            interaction.guild,
            interaction.channel,
        )
        q = current.strip().lower().lstrip("/!")
        choices: list[app_commands.Choice[str]] = []
        for meta in visible:
            display = _format_cmd_display(meta)
            haystack = " ".join([meta.name.lower(), *(a.lower() for a in meta.aliases)])
            if q and q not in haystack and q not in meta.summary.lower():
                continue
            label = f"{display} — {meta.summary}"[:100]
            choices.append(app_commands.Choice(name=label, value=display))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="help",
        description="Полная справка по командам, автоматически отфильтрованная под ваши права",
    )
    @app_commands.describe(command="Конкретная команда для подробного описания (необязательно)")
    @app_commands.autocomplete(command=_command_autocomplete)
    async def help_slash(
        self,
        interaction: discord.Interaction,
        command: str | None = None,
    ):
        super_owner = await _is_super_owner(self.bot, interaction.user, interaction.guild)
        visible = await _collect_visible_commands(
            self.bot,
            interaction.user,
            interaction.guild,
            interaction.channel,
        )
        role_summary = _user_role_summary(self.bot, interaction.user, interaction.guild, super_owner)

        if command:
            found = _find_command(visible, command)
            if not found:
                await interaction.response.send_message(
                    f"❌ Команда `{command}` не найдена или недоступна для ваших текущих прав.",
                    ephemeral=True,
                )
                return
            await interaction.response.send_message(
                embed=_build_detail_embed(found),
                ephemeral=True,
            )
            return

        view = HelpView(interaction.user.id, visible, role_summary)
        await interaction.response.send_message(
            embed=_build_overview_embed(visible, role_summary),
            view=view,
            ephemeral=True,
        )

    @commands.command(name="help", aliases=["помощь", "справка", "h"])
    async def help_prefix(self, ctx: commands.Context, *, command: str | None = None):
        """Показывает полную справку по командам, доступным именно вам."""
        super_owner = await _is_super_owner(self.bot, ctx.author, ctx.guild)
        visible = await _collect_visible_commands(
            self.bot,
            ctx.author,
            ctx.guild,
            ctx.channel,
        )
        role_summary = _user_role_summary(self.bot, ctx.author, ctx.guild, super_owner)

        if command:
            found = _find_command(visible, command)
            if not found:
                await ctx.send(
                    f"❌ Команда `{command}` не найдена или недоступна для ваших текущих прав.",
                    delete_after=8,
                )
                return
            await ctx.send(embed=_build_detail_embed(found))
            return

        view = HelpView(ctx.author.id, visible, role_summary)
        await ctx.send(
            embed=_build_overview_embed(visible, role_summary),
            view=view,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpCog(bot))
