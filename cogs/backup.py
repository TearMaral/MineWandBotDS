import asyncio
import datetime
import json
import logging
import os
import sqlite3
import tempfile
import time
import zipfile
import discord
from discord.ext import commands, tasks
import config
from database import BASE_DIR, DB_PATH
from utils.db_backups import create_database_backup
from utils.checks import BOT_OWNERS

logger = logging.getLogger(__name__)
BACKUPS_DIR = os.path.join(BASE_DIR, "backups")
MAX_BACKUPS = 10
MAX_DISCORD_FILE_BYTES = 8 * 1024 * 1024  # 8 МБ — безопасный лимит загрузки в Discord
MAX_MESSAGES_SCAN_PER_CHANNEL = 300  # Сколько последних сообщений сканировать в каждом канале при бэкапе
PROGRESS_EDIT_INTERVAL = 1.5  # Троттлинг обновления прогресс-бара (сек)


async def _is_super_owner(
    bot: commands.Bot,
    user: discord.abc.User,
    guild: discord.Guild | None,
) -> bool:
    """Доступ владельцу бота (Developer Portal / BOT_OWNERS) или владельцу сервера."""
    if user.id in BOT_OWNERS:
        return True
    if guild and user.id == guild.owner_id:
        return True
    try:
        return await bot.is_owner(user)
    except Exception:
        return False


def _render_progress_bar(current: int, total: int, length: int = 12) -> str:
    if total <= 0:
        return "▓" * length + " 100%"
    ratio = max(0.0, min(1.0, current / total))
    filled = int(round(ratio * length))
    bar = "█" * filled + "░" * (length - filled)
    return f"{bar} {int(ratio * 100)}%"


class ProgressTracker:
    """Обновляет сообщение с прогресс-баром не чаще, чем раз в PROGRESS_EDIT_INTERVAL."""

    def __init__(self, edit_coro_factory):
        self._edit_factory = edit_coro_factory
        self._last_edit = 0.0

    async def update(
        self,
        title: str,
        stage: str,
        current: int,
        total: int,
        details: str = "",
        force: bool = False,
    ):
        now = time.monotonic()
        if not force and (now - self._last_edit) < PROGRESS_EDIT_INTERVAL:
            return
        self._last_edit = now

        bar = _render_progress_bar(current, total)
        desc = f"**Этап:** {stage}\n`[{bar}]` ({current}/{total})"
        if details:
            desc += f"\n\n{details}"

        embed = discord.Embed(
            title=title,
            description=desc,
            color=discord.Color.blurple(),
        )
        try:
            await self._edit_factory(embed)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass


def _serialize_overwrites(channel: discord.abc.GuildChannel) -> list[dict]:
    """Сохраняет overwrites ролей по имени (не по ID), чтобы пережили пересоздание ролей."""
    items: list[dict] = []
    for target, ow in channel.overwrites.items():
        if isinstance(target, discord.Role):
            allow, deny = ow.pair()
            items.append(
                {
                    "type": "role",
                    "name": "@everyone" if target.is_default() else target.name,
                    "allow": allow.value,
                    "deny": deny.value,
                }
            )
    return items


def _build_guild_snapshot(guild: discord.Guild) -> dict:
    """Собирает JSON-снимок структуры сервера (роли, категории, каналы, overwrites)."""
    roles_data = []
    for role in sorted(guild.roles, key=lambda r: r.position, reverse=True):
        if role.is_default() or role.managed:
            continue
        roles_data.append(
            {
                "name": role.name,
                "color": role.color.value,
                "hoist": role.hoist,
                "mentionable": role.mentionable,
                "permissions": role.permissions.value,
                "position": role.position,
            }
        )

    categories_data = []
    for cat in sorted(guild.categories, key=lambda c: c.position):
        categories_data.append(
            {
                "name": cat.name,
                "position": cat.position,
                "overwrites": _serialize_overwrites(cat),
            }
        )

    channels_data = []
    for ch in sorted(guild.channels, key=lambda c: (c.category.position if c.category else -1, c.position)):
        if isinstance(ch, discord.CategoryChannel):
            continue

        entry: dict = {
            "name": ch.name,
            "category": ch.category.name if ch.category else None,
            "position": ch.position,
            "overwrites": _serialize_overwrites(ch),
        }

        if isinstance(ch, discord.TextChannel):
            entry["type"] = "news" if ch.is_news() else "text"
            entry["topic"] = ch.topic
            entry["nsfw"] = ch.nsfw
            entry["slowmode_delay"] = ch.slowmode_delay
        elif isinstance(ch, discord.ForumChannel):
            entry["type"] = "forum"
            entry["topic"] = ch.topic
            entry["nsfw"] = ch.nsfw
            entry["slowmode_delay"] = ch.default_thread_slowmode_delay
        elif isinstance(ch, discord.StageChannel):
            entry["type"] = "stage"
            entry["topic"] = ch.topic
            entry["bitrate"] = ch.bitrate
            entry["user_limit"] = ch.user_limit
        elif isinstance(ch, discord.VoiceChannel):
            entry["type"] = "voice"
            entry["bitrate"] = ch.bitrate
            entry["user_limit"] = ch.user_limit
            entry["nsfw"] = ch.nsfw
        else:
            continue

        channels_data.append(entry)

    return {
        "meta": {
            "guild_id": guild.id,
            "guild_name": guild.name,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "roles_count": len(roles_data),
            "categories_count": len(categories_data),
            "channels_count": len(channels_data),
            "bot_messages_count": 0,
        },
        "default_role_permissions": guild.default_role.permissions.value,
        "roles": roles_data,
        "categories": categories_data,
        "channels": channels_data,
    }


async def _collect_bot_messages(
    bot: commands.Bot,
    guild: discord.Guild,
    progress: ProgressTracker | None = None,
) -> list[dict]:
    """Собирает все сообщения, отправленные самим ботом, во всех текстовых каналах."""
    if not bot.user:
        return []

    bot_id = bot.user.id
    text_channels = [ch for ch in guild.text_channels if ch.permissions_for(guild.me).read_message_history]
    total = len(text_channels)
    collected: list[dict] = []

    for idx, ch in enumerate(text_channels, start=1):
        if progress:
            await progress.update(
                "💾 Создание бэкапа",
                f"Сканирую сообщения бота: `#{ch.name}`",
                idx,
                total,
                f"Найдено своих сообщений: `{len(collected)}`",
            )
        try:
            async for msg in ch.history(limit=MAX_MESSAGES_SCAN_PER_CHANNEL):
                if msg.author.id != bot_id:
                    continue
                if not msg.content and not msg.embeds:
                    continue
                collected.append(
                    {
                        "original_id": msg.id,
                        "channel_name": ch.name,
                        "category": ch.category.name if ch.category else None,
                        "content": msg.content or "",
                        "embeds": [e.to_dict() for e in msg.embeds],
                        "pinned": bool(msg.pinned),
                        "created_at": msg.created_at.isoformat(),
                    }
                )
        except (discord.Forbidden, discord.HTTPException):
            continue

    # Сортируем от старых к новым, чтобы при восстановлении порядок сообщений сохранился
    collected.sort(key=lambda m: m["created_at"])
    return collected


def _backup_sqlite_sync(src_path: str, dst_path: str):
    """Безопасное горячее копирование SQLite (корректно работает с WAL)."""
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(dst_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _create_backup_zip_sync(guild_snapshot: dict, bot_messages: list[dict]) -> tuple[str, int]:
    """Создаёт ZIP-архив backups/backup_YYYY-MM-DD_HH-MM-SS.zip и чистит старые копии."""
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    zip_name = f"backup_{ts}.zip"
    zip_path = os.path.join(BACKUPS_DIR, zip_name)

    guild_snapshot["meta"]["bot_messages_count"] = len(bot_messages)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = os.path.join(tmp, "database.db")
        has_db = os.path.exists(DB_PATH)
        if has_db:
            _backup_sqlite_sync(DB_PATH, tmp_db)

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if has_db:
                zf.write(tmp_db, arcname="database.db")
            zf.writestr(
                "server.json",
                json.dumps(guild_snapshot, ensure_ascii=False, indent=2).encode("utf-8"),
            )
            zf.writestr(
                "bot_messages.json",
                json.dumps(bot_messages, ensure_ascii=False, indent=2).encode("utf-8"),
            )

    # Авторотация: оставляем только последние MAX_BACKUPS архивов
    archives = sorted(
        [f for f in os.listdir(BACKUPS_DIR) if f.startswith("backup_") and f.endswith(".zip")]
    )
    while len(archives) > MAX_BACKUPS:
        oldest = archives.pop(0)
        try:
            os.remove(os.path.join(BACKUPS_DIR, oldest))
        except OSError:
            pass

    return zip_path, os.path.getsize(zip_path)


def _read_backup_meta_sync(zip_path: str) -> dict:
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        has_db = "database.db" in names
        meta = {}
        if "server.json" in names:
            data = json.loads(zf.read("server.json").decode("utf-8"))
            meta = data.get("meta", {})
        if "bot_messages.json" in names and "bot_messages_count" not in meta:
            msgs = json.loads(zf.read("bot_messages.json").decode("utf-8"))
            meta["bot_messages_count"] = len(msgs)
        meta["has_db"] = has_db
        meta["has_messages"] = "bot_messages.json" in names
        return meta


def _restore_db_from_zip_sync(zip_path: str) -> tuple[bool, str]:
    """Сохраняет страховочную копию текущей БД и накатывает database.db из архива."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        if "database.db" not in zf.namelist():
            return False, "В архиве нет файла `database.db`."

        os.makedirs(BACKUPS_DIR, exist_ok=True)
        if os.path.exists(DB_PATH):
            ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            pre_path = os.path.join(BACKUPS_DIR, f"pre_restore_{ts}.db")
            _backup_sqlite_sync(DB_PATH, pre_path)

        with tempfile.TemporaryDirectory() as tmp:
            extracted_db = os.path.join(tmp, "database.db")
            with open(extracted_db, "wb") as f:
                f.write(zf.read("database.db"))
            _backup_sqlite_sync(extracted_db, DB_PATH)

    return True, "База данных восстановлена (страховочная копия сохранена в `backups/`)."


def _rebuild_overwrites(
    guild: discord.Guild,
    raw_overwrites: list[dict],
) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
    result: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {}
    for item in raw_overwrites:
        if item.get("type") != "role":
            continue
        name = item.get("name")
        role = guild.default_role if name == "@everyone" else discord.utils.get(guild.roles, name=name)
        if role:
            allow = discord.Permissions(int(item.get("allow", 0)))
            deny = discord.Permissions(int(item.get("deny", 0)))
            result[role] = discord.PermissionOverwrite.from_pair(allow, deny)
    return result


def _message_fingerprint(content: str, embeds_dicts: list[dict]) -> tuple:
    titles = tuple((e.get("title") or "", (e.get("description") or "")[:120]) for e in embeds_dicts)
    return ((content or "")[:200], titles)


class ConfirmRestoreView(discord.ui.View):
    def __init__(self, bot: commands.Bot, author_id: int, zip_path: str):
        super().__init__(timeout=60)
        self.bot = bot
        self.author_id = author_id
        self.zip_path = zip_path

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Подтвердить восстановление может только инициатор команды.",
                ephemeral=True,
            )
            return False
        return True

    async def _restore_guild_structure(
        self,
        guild: discord.Guild,
        snapshot: dict,
        bot_messages: list[dict],
        progress: ProgressTracker,
        keep_channel_id: int | None,
    ) -> str:
        has_community = "COMMUNITY" in guild.features
        roles_snap = snapshot.get("roles", [])
        cats_snap = sorted(snapshot.get("categories", []), key=lambda x: x.get("position", 0))
        chs_snap = snapshot.get("channels", [])

        # Множества того, что должно остаться после отката
        allowed_role_names = {r["name"] for r in roles_snap}
        allowed_cat_names = {c["name"] for c in cats_snap}
        allowed_ch_keys = {(c.get("category"), c["name"]) for c in chs_snap}

        # Предварительно оцениваем число шагов для прогресс-бара
        extra_channels = [
            ch for ch in guild.channels
            if not isinstance(ch, discord.CategoryChannel)
            and (ch.category.name if ch.category else None, ch.name) not in allowed_ch_keys
        ]
        extra_categories = [
            cat for cat in guild.categories
            if cat.name not in allowed_cat_names
        ]
        extra_roles = [
            r for r in guild.roles
            if not r.is_default() and not r.managed and r.name not in allowed_role_names and r < guild.me.top_role
        ]

        total_steps = (
            1  # @everyone
            + len(extra_channels)
            + len(extra_categories)
            + len(extra_roles)
            + len(roles_snap)
            + len(cats_snap)
            + len(chs_snap)
            + len(bot_messages)
        )
        step = 0

        deleted_chs = deleted_cats = deleted_roles = 0
        created_roles = updated_roles = 0
        created_cats = updated_cats = 0
        created_chs = updated_chs = 0
        restored_msgs = skipped_msgs = 0
        skipped: list[str] = []
        kept_current_note = ""

        # 1. Удаляем каналы, которых не было в бэкапе
        for ch in extra_channels:
            step += 1
            if keep_channel_id and ch.id == keep_channel_id:
                kept_current_note = f"\nℹ️ Канал <#{ch.id}> (где шёл прогресс) не удалён, чтобы не оборвать отчёт."
                continue
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Удаляю лишний канал `#{ch.name}`",
                step,
                total_steps,
                f"Удалено каналов: `{deleted_chs}` | ролей: `{deleted_roles}`",
            )
            try:
                await ch.delete(reason="Откат к бэкапу: канал создан после бэкапа")
                deleted_chs += 1
                await asyncio.sleep(0.3)
            except (discord.Forbidden, discord.HTTPException):
                skipped.append(f"#{ch.name} (del)")

        # 2. Удаляем категории, которых не было в бэкапе
        for cat in extra_categories:
            step += 1
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Удаляю лишнюю категорию `{cat.name}`",
                step,
                total_steps,
                f"Удалено каналов: `{deleted_chs}` | категорий: `{deleted_cats}`",
            )
            try:
                await cat.delete(reason="Откат к бэкапу: категория создана после бэкапа")
                deleted_cats += 1
                await asyncio.sleep(0.3)
            except (discord.Forbidden, discord.HTTPException):
                skipped.append(f"cat:{cat.name} (del)")

        # 3. Удаляем роли, которых не было в бэкапе
        for role in extra_roles:
            step += 1
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Удаляю лишнюю роль `{role.name}`",
                step,
                total_steps,
                f"Удалено ролей: `{deleted_roles}`",
            )
            try:
                await role.delete(reason="Откат к бэкапу: роль создана после бэкапа")
                deleted_roles += 1
                await asyncio.sleep(0.3)
            except (discord.Forbidden, discord.HTTPException):
                skipped.append(f"@{role.name} (del)")

        # 4. Права @everyone
        step += 1
        ev_val = snapshot.get("default_role_permissions")
        if ev_val is not None:
            try:
                await guild.default_role.edit(
                    permissions=discord.Permissions(int(ev_val)),
                    reason="Восстановление из бэкапа",
                )
            except (discord.Forbidden, discord.HTTPException):
                skipped.append("@everyone")

        # 5. Восстанавливаем / обновляем роли
        role_objs: list[tuple[int, discord.Role]] = []
        for rdata in roles_snap:
            step += 1
            name = rdata["name"]
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Восстанавливаю роль `{name}`",
                step,
                total_steps,
                f"Ролей создано/обновлено: `{created_roles}` / `{updated_roles}`",
            )
            color = discord.Color(int(rdata.get("color", 0)))
            hoist = bool(rdata.get("hoist", False))
            mentionable = bool(rdata.get("mentionable", False))
            perms = discord.Permissions(int(rdata.get("permissions", 0)))
            pos = int(rdata.get("position", 1))

            existing = discord.utils.get(guild.roles, name=name)
            if existing:
                if existing < guild.me.top_role:
                    try:
                        await existing.edit(
                            color=color,
                            hoist=hoist,
                            mentionable=mentionable,
                            permissions=perms,
                            reason="Восстановление из бэкапа",
                        )
                        updated_roles += 1
                    except (discord.Forbidden, discord.HTTPException):
                        skipped.append(name)
                else:
                    skipped.append(name)
                role_objs.append((pos, existing))
            else:
                try:
                    new_role = await guild.create_role(
                        name=name,
                        color=color,
                        hoist=hoist,
                        mentionable=mentionable,
                        permissions=perms,
                        reason="Восстановление из бэкапа",
                    )
                    created_roles += 1
                    role_objs.append((pos, new_role))
                    await asyncio.sleep(0.35)
                except (discord.Forbidden, discord.HTTPException):
                    skipped.append(name)

        # Выстраиваем порядок ролей под ролью бота
        bot_top = guild.me.top_role.position
        positions: dict[discord.abc.Snowflake, int] = {}
        cur = max(1, bot_top - 1)
        for _, role in sorted(role_objs, key=lambda x: x[0], reverse=True):
            if role < guild.me.top_role and cur >= 1:
                positions[role] = cur
                cur -= 1
        if positions:
            try:
                await guild.edit_role_positions(positions=positions)
            except (discord.Forbidden, discord.HTTPException):
                pass

        # 6. Восстанавливаем / обновляем категории
        cats_by_name: dict[str, discord.CategoryChannel] = {}
        for cdata in cats_snap:
            step += 1
            cname = cdata["name"]
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Восстанавливаю категорию `{cname}`",
                step,
                total_steps,
                f"Категорий создано/обновлено: `{created_cats}` / `{updated_cats}`",
            )
            overwrites = _rebuild_overwrites(guild, cdata.get("overwrites", []))
            existing = discord.utils.get(guild.categories, name=cname)
            if existing:
                try:
                    await existing.edit(overwrites=overwrites, reason="Восстановление из бэкапа")
                    updated_cats += 1
                except (discord.Forbidden, discord.HTTPException):
                    skipped.append(cname)
                cats_by_name[cname] = existing
            else:
                try:
                    new_cat = await guild.create_category(
                        name=cname,
                        overwrites=overwrites,
                        reason="Восстановление из бэкапа",
                    )
                    created_cats += 1
                    cats_by_name[cname] = new_cat
                    await asyncio.sleep(0.35)
                except (discord.Forbidden, discord.HTTPException):
                    skipped.append(cname)

        # 7. Восстанавливаем / обновляем каналы
        for chdata in chs_snap:
            step += 1
            ch_name = chdata["name"]
            ch_type = chdata.get("type", "text")
            cat_name = chdata.get("category")
            await progress.update(
                "🔁 Восстановление из бэкапа",
                f"Восстанавливаю канал `#{ch_name}`",
                step,
                total_steps,
                f"Каналов создано/обновлено: `{created_chs}` / `{updated_chs}`",
            )
            category = cats_by_name.get(cat_name) if cat_name else None
            overwrites = _rebuild_overwrites(guild, chdata.get("overwrites", []))

            pool = (
                category.channels
                if category
                else [c for c in guild.channels if c.category is None and not isinstance(c, discord.CategoryChannel)]
            )
            existing = discord.utils.get(pool, name=ch_name)

            if existing:
                try:
                    kwargs: dict = {"overwrites": overwrites, "reason": "Восстановление из бэкапа"}
                    if isinstance(existing, discord.TextChannel):
                        kwargs["topic"] = chdata.get("topic")
                        kwargs["nsfw"] = bool(chdata.get("nsfw", False))
                        kwargs["slowmode_delay"] = int(chdata.get("slowmode_delay", 0))
                    elif isinstance(existing, discord.VoiceChannel):
                        kwargs["bitrate"] = min(int(chdata.get("bitrate", 64000)), guild.bitrate_limit)
                        kwargs["user_limit"] = int(chdata.get("user_limit", 0))
                    await existing.edit(**kwargs)
                    updated_chs += 1
                except (discord.Forbidden, discord.HTTPException):
                    skipped.append(ch_name)
                continue

            try:
                if ch_type == "voice":
                    await guild.create_voice_channel(
                        name=ch_name,
                        category=category,
                        overwrites=overwrites,
                        bitrate=min(int(chdata.get("bitrate", 64000)), guild.bitrate_limit),
                        user_limit=int(chdata.get("user_limit", 0)),
                        reason="Восстановление из бэкапа",
                    )
                elif ch_type == "stage" and has_community:
                    await guild.create_stage_channel(
                        name=ch_name,
                        category=category,
                        overwrites=overwrites,
                        reason="Восстановление из бэкапа",
                    )
                elif ch_type == "forum" and has_community:
                    await guild.create_forum(
                        name=ch_name,
                        category=category,
                        overwrites=overwrites,
                        topic=chdata.get("topic"),
                        reason="Восстановление из бэкапа",
                    )
                elif ch_type == "news" and has_community:
                    await guild.create_text_channel(
                        name=ch_name,
                        category=category,
                        overwrites=overwrites,
                        topic=chdata.get("topic"),
                        nsfw=bool(chdata.get("nsfw", False)),
                        slowmode_delay=int(chdata.get("slowmode_delay", 0)),
                        news=True,
                        reason="Восстановление из бэкапа",
                    )
                else:
                    if ch_type == "stage":
                        await guild.create_voice_channel(
                            name=ch_name,
                            category=category,
                            overwrites=overwrites,
                            reason="Восстановление из бэкапа",
                        )
                    else:
                        await guild.create_text_channel(
                            name=ch_name,
                            category=category,
                            overwrites=overwrites,
                            topic=chdata.get("topic"),
                            nsfw=bool(chdata.get("nsfw", False)),
                            slowmode_delay=int(chdata.get("slowmode_delay", 0)),
                            reason="Восстановление из бэкапа",
                        )
                created_chs += 1
                await asyncio.sleep(0.35)
            except (discord.Forbidden, discord.HTTPException):
                skipped.append(ch_name)

        # 8. Восстанавливаем «свои» сообщения бота
        if bot_messages and self.bot.user:
            bot_id = self.bot.user.id
            existing_fps_by_ch: dict[int, set[tuple]] = {}

            for mdata in bot_messages:
                step += 1
                ch_name = mdata.get("channel_name", "")
                cat_name = mdata.get("category")
                category = cats_by_name.get(cat_name) if cat_name else None
                pool = (
                    category.channels
                    if category
                    else [c for c in guild.channels if c.category is None and isinstance(c, discord.TextChannel)]
                )
                target_ch = discord.utils.get(pool, name=ch_name)
                if not isinstance(target_ch, discord.TextChannel):
                    skipped_msgs += 1
                    continue

                if target_ch.id not in existing_fps_by_ch:
                    fps: set[tuple] = set()
                    try:
                        async for emsg in target_ch.history(limit=100):
                            if emsg.author.id == bot_id:
                                fps.add(_message_fingerprint(emsg.content, [e.to_dict() for e in emsg.embeds]))
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                    existing_fps_by_ch[target_ch.id] = fps

                content = mdata.get("content") or None
                raw_embeds = mdata.get("embeds") or []
                fp = _message_fingerprint(content or "", raw_embeds)
                if fp in existing_fps_by_ch[target_ch.id]:
                    skipped_msgs += 1
                    continue

                await progress.update(
                    "🔁 Восстановление из бэкапа",
                    f"Восстанавливаю сообщения бота в `#{ch_name}`",
                    step,
                    total_steps,
                    f"Восстановлено сообщений: `{restored_msgs}` | уже на месте/пропущено: `{skipped_msgs}`",
                )

                embeds = [discord.Embed.from_dict(e) for e in raw_embeds]
                try:
                    sent = await target_ch.send(content=content, embeds=embeds or None)
                    existing_fps_by_ch[target_ch.id].add(fp)
                    if mdata.get("pinned"):
                        try:
                            await sent.pin(reason="Восстановление из бэкапа")
                        except (discord.Forbidden, discord.HTTPException):
                            pass
                    restored_msgs += 1
                    await asyncio.sleep(0.35)
                except (discord.Forbidden, discord.HTTPException):
                    skipped_msgs += 1

        # 9. Синхронизация динамического конфига
        config.sync_guild_roles(guild)
        config.sync_guild_channels(guild)

        skip_note = f"\n⚠️ **Пропущены:** {', '.join(f'`{s}`' for s in skipped[:15])}" if skipped else ""
        return (
            f"• Удалено лишних: каналы `{deleted_chs}`, категории `{deleted_cats}`, роли `{deleted_roles}`\n"
            f"• Роли: создано `{created_roles}`, обновлено `{updated_roles}`\n"
            f"• Категории: создано `{created_cats}`, обновлено `{updated_cats}`\n"
            f"• Каналы: создано `{created_chs}`, обновлено `{updated_chs}`\n"
            f"• Сообщения бота: восстановлено `{restored_msgs}`, пропущено/уже были `{skipped_msgs}`"
            f"{kept_current_note}"
            f"{skip_note}"
        )

    async def _run_restore(self, interaction: discord.Interaction, do_db: bool, do_server: bool):
        if not await self._guard(interaction) or not interaction.guild:
            return

        await interaction.response.edit_message(
            content=None,
            embed=discord.Embed(
                title="🔁 Восстановление из бэкапа",
                description="Подготовка к восстановлению...",
                color=discord.Color.blurple(),
            ),
            view=None,
        )

        progress = ProgressTracker(lambda emb: interaction.edit_original_response(embed=emb))
        report_parts: list[str] = []

        if do_db:
            await progress.update(
                "🔁 Восстановление из бэкапа",
                "Восстанавливаю базу данных `database.db`...",
                0,
                1,
                force=True,
            )
            ok, msg = await asyncio.to_thread(_restore_db_from_zip_sync, self.zip_path)
            report_parts.append(f"**База данных:** {'✅' if ok else '❌'} {msg}")

        if do_server:
            try:
                with zipfile.ZipFile(self.zip_path, "r") as zf:
                    snapshot = json.loads(zf.read("server.json").decode("utf-8"))
                    bot_messages = (
                        json.loads(zf.read("bot_messages.json").decode("utf-8"))
                        if "bot_messages.json" in zf.namelist()
                        else []
                    )
                srv_report = await self._restore_guild_structure(
                    interaction.guild,
                    snapshot,
                    bot_messages,
                    progress,
                    keep_channel_id=interaction.channel_id,
                )
                report_parts.append(f"**Структура сервера и сообщения:**\n{srv_report}")
            except KeyError:
                report_parts.append("**Структура сервера:** ❌ В архиве нет `server.json`.")
            except Exception as exc:
                report_parts.append(f"**Структура сервера:** ❌ Ошибка: `{exc}`")

        embed = discord.Embed(
            title="✅ Восстановление завершено",
            description="\n\n".join(report_parts)
            + "\n\n*Если восстанавливалась база данных, перезапусти бота или сделай `!reload` нужных модулей. "
            "Интерактивные панели с кнопками (`!задачи`, `!тикеты`, и т.д.) при необходимости переотправь командами.*",
            color=discord.Color.green(),
        )
        await interaction.edit_original_response(content=None, embed=embed)

    @discord.ui.button(label="Восстановить всё", emoji="🔁", style=discord.ButtonStyle.danger)
    async def restore_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run_restore(interaction, do_db=True, do_server=True)

    @discord.ui.button(label="Только БД", emoji="🗄️", style=discord.ButtonStyle.primary)
    async def restore_db(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run_restore(interaction, do_db=True, do_server=False)

    @discord.ui.button(label="Только сервер", emoji="🏗️", style=discord.ButtonStyle.secondary)
    async def restore_srv(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run_restore(interaction, do_db=False, do_server=True)

    @discord.ui.button(label="Отмена", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        await interaction.response.edit_message(content="✖️ Восстановление отменено.", embed=None, view=None)


class BackupCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        try:
            self.auto_backup_retention = int(os.getenv("AUTO_DB_BACKUP_RETENTION_COUNT", "30"))
        except ValueError as exc:
            raise ValueError("AUTO_DB_BACKUP_RETENTION_COUNT must be a positive integer") from exc
        if self.auto_backup_retention < 1:
            raise ValueError("AUTO_DB_BACKUP_RETENTION_COUNT must be a positive integer")
        self.automatic_database_backup.start()

    def cog_unload(self):
        self.automatic_database_backup.cancel()

    @tasks.loop(hours=24)
    async def automatic_database_backup(self):
        try:
            backup_path = await asyncio.to_thread(
                create_database_backup,
                DB_PATH,
                BACKUPS_DIR,
                self.auto_backup_retention,
            )
            if backup_path:
                logger.info("Automatic SQLite backup created: %s", backup_path.name)
        except Exception:
            logger.exception("Automatic SQLite backup failed")

    @automatic_database_backup.before_loop
    async def wait_for_bot_ready(self):
        await self.bot.wait_until_ready()

    @commands.command(name="backup", aliases=["бэкап", "бекап"])
    async def backup_cmd(self, ctx: commands.Context):
        """Создаёт полный бэкап: database.db + структура сервера + свои сообщения бота."""
        if not await _is_super_owner(self.bot, ctx.author, ctx.guild) or not ctx.guild:
            return await ctx.send("❌ Создание бэкапа доступно только владельцу бота или сервера.", delete_after=5)

        status = await ctx.send(
            embed=discord.Embed(
                title="💾 Создание бэкапа",
                description="Собираю структуру сервера...",
                color=discord.Color.blurple(),
            )
        )
        progress = ProgressTracker(lambda emb: status.edit(content=None, embed=emb))

        snapshot = _build_guild_snapshot(ctx.guild)
        bot_messages = await _collect_bot_messages(self.bot, ctx.guild, progress=progress)

        await progress.update(
            "💾 Создание бэкапа",
            "Упаковываю `database.db`, `server.json` и `bot_messages.json`...",
            1,
            1,
            force=True,
        )
        zip_path, size_bytes = await asyncio.to_thread(_create_backup_zip_sync, snapshot, bot_messages)
        zip_name = os.path.basename(zip_path)
        meta = snapshot["meta"]

        embed = discord.Embed(
            title="💾 Бэкап успешно создан!",
            description=(
                f"**Файл:** `{zip_name}`\n"
                f"**Размер:** `{size_bytes / 1024:.1f} КБ`\n"
                f"**База данных:** `{'database.db включена' if os.path.exists(DB_PATH) else 'не найдена'}`\n"
                f"**Ролей сохранено:** `{meta['roles_count']}`\n"
                f"**Категорий сохранено:** `{meta['categories_count']}`\n"
                f"**Каналов сохранено:** `{meta['channels_count']}`\n"
                f"**Своих сообщений бота:** `{len(bot_messages)}`\n\n"
                f"Хранится последних `{MAX_BACKUPS}` копий в папке `backups/`.\n"
                f"Восстановление: `!restore {zip_name}`"
            ),
            color=discord.Color.green(),
        )

        if size_bytes <= MAX_DISCORD_FILE_BYTES:
            await status.edit(content=None, embed=embed)
            await ctx.send(file=discord.File(zip_path, filename=zip_name))
        else:
            embed.set_footer(text="Архив больше 8 МБ — сохранён только локально в папке backups/.")
            await status.edit(content=None, embed=embed)

    @commands.command(name="backups", aliases=["бэкапы", "бекапы"])
    async def backups_list_cmd(self, ctx: commands.Context):
        """Показывает список доступных бэкапов."""
        if not await _is_super_owner(self.bot, ctx.author, ctx.guild):
            return await ctx.send("❌ Доступно только владельцу бота или сервера.", delete_after=5)

        if not os.path.isdir(BACKUPS_DIR):
            return await ctx.send("📭 Папка `backups/` пока пуста. Запусти `!backup`.")

        archives = sorted(
            [f for f in os.listdir(BACKUPS_DIR) if f.startswith("backup_") and f.endswith(".zip")],
            reverse=True,
        )
        if not archives:
            return await ctx.send("📭 Сохранённых бэкапов пока нет. Запусти `!backup`.")

        lines = []
        for name in archives:
            path = os.path.join(BACKUPS_DIR, name)
            size_kb = os.path.getsize(path) / 1024
            try:
                meta = await asyncio.to_thread(_read_backup_meta_sync, path)
                db_mark = "DB" if meta.get("has_db") else "no-DB"
                lines.append(
                    f"• `{name}` — `{size_kb:.1f} КБ` ({db_mark}, "
                    f"роли: `{meta.get('roles_count', '?')}`, "
                    f"категории: `{meta.get('categories_count', '?')}`, "
                    f"каналы: `{meta.get('channels_count', '?')}`, "
                    f"сообщ.: `{meta.get('bot_messages_count', 0)}`)"
                )
            except Exception:
                lines.append(f"• `{name}` — `{size_kb:.1f} КБ` *(ошибка чтения метаданных)*")

        embed = discord.Embed(
            title="📦 Сохранённые бэкапы",
            description="\n".join(lines) + "\n\nДля восстановления: `!restore <имя_файла>` (или без имени — самый свежий).",
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed)

    @commands.command(name="restore", aliases=["восстановить"])
    async def restore_cmd(self, ctx: commands.Context, filename: str | None = None):
        """Восстанавливает базу данных, структуру сервера (с удалением лишнего) и сообщения бота."""
        if not await _is_super_owner(self.bot, ctx.author, ctx.guild) or not ctx.guild:
            return await ctx.send("❌ Восстановление доступно только владельцу бота или сервера.", delete_after=5)

        if not os.path.isdir(BACKUPS_DIR):
            return await ctx.send("❌ Нет папки `backups/` — сначала создай копию через `!backup`.")

        if filename:
            safe_name = os.path.basename(filename)
            zip_path = os.path.join(BACKUPS_DIR, safe_name)
        else:
            archives = sorted(
                [f for f in os.listdir(BACKUPS_DIR) if f.startswith("backup_") and f.endswith(".zip")],
                reverse=True,
            )
            if not archives:
                return await ctx.send("❌ Нет ни одного бэкапа.")
            safe_name = archives[0]
            zip_path = os.path.join(BACKUPS_DIR, safe_name)

        if not os.path.isfile(zip_path):
            return await ctx.send(f"❌ Архив `{safe_name}` не найден. Посмотри список через `!backups`.")

        meta = await asyncio.to_thread(_read_backup_meta_sync, zip_path)
        embed = discord.Embed(
            title="⚠️ Подтверждение ПОЛНОГО восстановления из бэкапа",
            description=(
                f"**Архив:** `{safe_name}`\n"
                f"**База данных:** `{'есть' if meta.get('has_db') else 'нет'}`\n"
                f"**Ролей / категорий / каналов:** "
                f"`{meta.get('roles_count', '?')}` / `{meta.get('categories_count', '?')}` / `{meta.get('channels_count', '?')}`\n"
                f"**Сообщений бота:** `{meta.get('bot_messages_count', 0)}`\n\n"
                "**Внимание при выборе «Восстановить всё» или «Только сервер»:**\n"
                "• Все каналы, категории и роли, созданные **после бэкапа**, будут **удалены**.\n"
                "• Сообщения самого бота будут восстановлены (без дублей, с возвратом закрепления).\n"
                "• Перед перезаписью БД автоматически создаётся `pre_restore_*.db`."
            ),
            color=discord.Color.red(),
        )
        await ctx.send(embed=embed, view=ConfirmRestoreView(self.bot, ctx.author.id, zip_path))


async def setup(bot: commands.Bot):
    await bot.add_cog(BackupCog(bot))
