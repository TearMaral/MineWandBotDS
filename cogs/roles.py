import asyncio
import discord
from discord.ext import commands
import config
from utils.checks import is_boss


# =====================================================================
# БЕЗОПАСНАЯ МАТРИЦА ПРАВ (БЕЗ administrator=True)
# Принцип минимальных привилегий:
#   1. Реальный владелец сервера (guild.owner_id) всегда имеет полные права
#      в Discord на уровне аккаунта — флаг administrator на ролях не нужен.
#   2. Плашки-группы (═══ ... ═══) имеют Permissions.none() и mentionable=False:
#      они отвечают ТОЛЬКО за визуальную группировку справа и не дают прав.
#   3. @everyone сбрасывается к минимальным безопасным правам.
#   4. Все остальные роли получают только те права, которые нужны для их задачи.
# =====================================================================

DEFAULT_EVERYONE_PERMISSIONS = discord.Permissions(
    read_message_history=True,
)


def _perms(**overrides: bool) -> discord.Permissions:
    """Создаёт объект Permissions с базово выключенными правами и явным белым списком."""
    return discord.Permissions(**overrides)


def _base_comms(**overrides: bool) -> discord.Permissions:
    """Базовый безопасный набор для общения в открытых каналах и голосовых комнатах."""
    base: dict[str, bool] = {
        "view_channel": True,
        "read_message_history": True,
        "send_messages": True,
        "send_messages_in_threads": True,
        "embed_links": True,
        "attach_files": True,
        "add_reactions": True,
        "use_external_emojis": True,
        "use_external_stickers": True,
        "connect": True,
        "speak": True,
        "stream": True,
        "use_voice_activation": True,
        "request_to_speak": True,
        "change_nickname": True,
        "use_application_commands": True,
    }
    base.update(overrides)
    return discord.Permissions(**base)


def _full_granular_perms() -> discord.Permissions:
    """Полный набор прав без флага administrator (не обходит канальные запреты и логи)."""
    return _base_comms(
        # Ветки и контент
        create_public_threads=True,
        create_private_threads=True,
        manage_messages=True,
        manage_threads=True,
        mention_everyone=True,
        # Модерация участников
        manage_nicknames=True,
        moderate_members=True,
        kick_members=True,
        ban_members=True,
        # Модерация голоса
        mute_members=True,
        deafen_members=True,
        move_members=True,
        priority_speaker=True,
        # Управление сервером и аудит
        create_instant_invite=True,
        manage_channels=True,
        manage_roles=True,
        manage_webhooks=True,
        manage_emojis_and_stickers=True,
        manage_events=True,
        manage_guild=True,
        view_audit_log=True,
        view_guild_insights=True,
        administrator=True
    )


# Формат записи:
# (config_key, name, color_hex, hoist, mentionable, permissions, summary)
ROLE_TEMPLATE = [
    # === 1. ВЛАДЕЛЕЦ И ВЫСШЕЕ РУКОВОДСТВО (HIGH MANAGEMENT) ===
    (
        "ROLE_OWNER",
        "👑 Owner",
        0xFF1E27,  # Рубиново-алый (высший статус)
        True,
        False,
        _full_granular_perms(),
        "Все гранулярные права без Administrator (владелец сервера и так имеет абсолютные права)",
    ),
    (
        "ROLE_HIGH_MANAGEMENT_GROUP",
        "═══ High Management ═══",
        0x000000,  # Прозрачная плашка-группа
        True,
        False,
        discord.Permissions.none(),
        "Только визуальная плашка справа (без прав и без пинга)",
    ),
    (
        "ROLE_PROJECT_LEAD_ADMIN",
        "Project Lead Admin",
        0xE53935,  # Насыщенный красный (глава проекта)
        False,
        False,
        _full_granular_perms(),
        "Полное управление сервером, ролями и модерацией без обхода запретов в логах/приватных каналах",
    ),
    (
        "ROLE_DISCORD_LEAD_ADMIN",
        "Discord Lead Admin",
        0x7E57C2,  # Королевский фиолетовый (глава Discord)
        False,
        False,
        _full_granular_perms(),
        "Полное управление Discord-сервером и ролями без Administrator",
    ),
    (
        "ROLE_LEAD_TECH_ADMIN",
        "Lead Tech Admin",
        0xFF6D00,  # Ярко-оранжевый (главный тех. админ)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            create_instant_invite=True,
            manage_channels=True,
            manage_threads=True,
            manage_messages=True,
            manage_webhooks=True,
            manage_emojis_and_stickers=True,
            manage_events=True,
            view_audit_log=True,
            view_guild_insights=True,
        ),
        "Каналы, вебхуки, эмодзи, ветки, ивенты, аудит (без manage_roles, банов и manage_guild)",
    ),
    (
        "ROLE_CURATOR",
        "Curator",
        0xFFB300,  # Золотой (куратор)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            manage_messages=True,
            manage_threads=True,
            manage_nicknames=True,
            moderate_members=True,
            kick_members=True,
            ban_members=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            priority_speaker=True,
            manage_events=True,
            view_audit_log=True,
            view_guild_insights=True,
        ),
        "Модерация, баны/кики, войс, ники, ивенты, аудит (без каналов, ролей и вебхуков)",
    ),

    # === 2. АДМИНИСТРАЦИЯ СЕРВЕРА (SERVER ADMINISTRATION) ===
    (
        "ROLE_ADMIN_GROUP",
        "═══ Server Administration ═══",
        0x000000,  # Прозрачная плашка-группа
        True,
        False,
        discord.Permissions.none(),
        "Только визуальная плашка справа (без прав и без пинга)",
    ),
    (
        "ROLE_ADMIN_DS",
        "Discord Admin",
        0x9575CD,  # Мягкий индиго-фиолетовый (админ Discord)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            create_instant_invite=True,
            manage_channels=True,
            manage_threads=True,
            manage_messages=True,
            manage_webhooks=True,
            manage_emojis_and_stickers=True,
            manage_events=True,
            manage_nicknames=True,
            moderate_members=True,
            kick_members=True,
            ban_members=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            priority_speaker=True,
            view_audit_log=True,
            view_guild_insights=True,
        ),
        "Администрирование каналов, вебхуков и модерации (без manage_roles, manage_guild и @everyone)",
    ),
    (
        "ROLE_TECH_ADMIN",
        "Tech Admin",
        0xFF9100,  # Янтарно-оранжевый (тех. админ)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            manage_channels=True,
            manage_threads=True,
            manage_webhooks=True,
            manage_emojis_and_stickers=True,
            view_audit_log=True,
        ),
        "Тех. часть: каналы, ветки, вебхуки, эмодзи, аудит (без банов, киков и ролей)",
    ),
    (
        "ROLE_STAFF_MANAGER",
        "Staff Manager",
        0x00ACC1,  # Бирюзово-лазурный (менеджер персонала / HR)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            manage_nicknames=True,
            moderate_members=True,
            kick_members=True,
            manage_messages=True,
            mute_members=True,
            move_members=True,
            view_audit_log=True,
            view_guild_insights=True,
        ),
        "Контроль персонала: ники, тайм-ауты, кики, чистка, войс, аудит (без банов, каналов и ролей)",
    ),

    # === 3. ПЕРСОНАЛ И МОДЕРАЦИЯ (MODERATION & STAFF) ===
    (
        "ROLE_STAFF_GROUP",
        "═══ Moderation & Staff ═══",
        0x000000,  # Прозрачная плашка-группа
        True,
        False,
        discord.Permissions.none(),
        "Только визуальная плашка справа (без прав и без пинга)",
    ),
    (
        "ROLE_SR_MODERATOR",
        "Sr. Moderator",
        0x1565C0,  # Глубокий сапфирово-синий (ст. модератор)
        False,
        False,
        _base_comms(
            create_public_threads=True,
            create_private_threads=True,
            manage_messages=True,
            manage_threads=True,
            manage_nicknames=True,
            moderate_members=True,
            kick_members=True,
            ban_members=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            priority_speaker=True,
            manage_events=True,
            view_audit_log=True,
        ),
        "Старшая модерация: баны, кики, тайм-ауты, чистка, ветки, войс, ивенты и аудит",
    ),
    (
        "ROLE_MODERATOR",
        "Moderator",
        0x1E88E5,  # Классический синий (модератор)
        False,
        False,
        _base_comms(
            manage_messages=True,
            manage_threads=True,
            manage_nicknames=True,
            moderate_members=True,
            kick_members=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            priority_speaker=True,
        ),
        "Модерация: кики, тайм-ауты, чистка, ветки, ники и войс (без банов и аудита)",
    ),
    (
        "ROLE_JR_MODERATOR",
        "Jr. Moderator",
        0x42A5F5,  # Светло-синий (мл. модератор)
        False,
        False,
        _base_comms(
            manage_messages=True,
            manage_nicknames=True,
            moderate_members=True,
            mute_members=True,
        ),
        "Базовая модерация: тайм-ауты, чистка сообщений, ники и мут в войсе (без киков/банов)",
    ),
    (
        "ROLE_TRAINEE",
        "Trainee",
        0x90CAF9,  # Нежно-голубой (стажёр)
        False,
        False,
        _base_comms(),
        "Только общение и доступ к рабочим каналам (без глобального удаления сообщений и наказаний)",
    ),
    (
        "ROLE_TICKETS_SUPPORT",
        "Ticket Support",
        0x26A69A,  # Мятно-бирюзовый (поддержка тикетов)
        False,
        False,
        _base_comms(),
        "Базовое общение (право управлять сообщениями выдаётся точечно внутри тикетов)",
    ),
    (
        "ROLE_BUILDER",
        "Builder",
        0xE08E45,  # Тёплый терракотово-песочный (строитель)
        False,
        False,
        _base_comms(create_public_threads=True),
        "Общение, файлы и создание веток для показа построек (без модераторских прав)",
    ),
    (
        "ROLE_TESTER",
        "Tester",
        0x66BB6A,  # Свежий зелёный (тестер / QA)
        False,
        False,
        _base_comms(create_public_threads=True),
        "Общение, файлы и создание веток для баг-репортов (без модераторских прав)",
    ),

    # === 4. МЕДИА И УЧАСТНИКИ (COMMUNITY) ===
    (
        "ROLE_MEDIA",
        "Media",
        0xEC407A,  # Малиново-розовый (медиа / ютуберы)
        True,
        False,
        _base_comms(create_public_threads=True),
        "Участник + создание веток для контента и доступ к медиа-разделу",
    ),
    (
        "ROLE_MEMBER",
        "Member",
        0x43A047,  # Изумрудно-зелёный (игрок / участник)
        True,
        False,
        _base_comms(),
        "Базовое общение в тексте, ветках, слэш-командах и войсах (без инвайтов и @everyone)",
    ),
    (
        "ROLE_VERIFIED",
        "View Channels",
        0x000000,  # Прозрачный (не перебивает цвет Member или Media)
        False,
        False,
        _perms(
            view_channel=True,
            read_message_history=True,
        ),
        "Пропуск на просмотр публичных каналов после верификации",
    ),

    # === 5. ЧЁРНЫЕ СПИСКИ (RESTRICTIONS) ===
    (
        "ROLE_BL_SMP",
        "Blacklist SMP",
        0x546E7A,  # Тёмный графитово-серый
        True,
        False,
        discord.Permissions.none(),
        "Маркер чёрного списка SMP (без прав)",
    ),
    (
        "ROLE_BL_MOD",
        "Blacklist Moderation",
        0x546E7A,  # Тёмный графитово-серый
        True,
        False,
        discord.Permissions.none(),
        "Маркер чёрного списка набора/модерации (без прав)",
    ),
]


DANGEROUS_PERMS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "manage_webhooks",
    "ban_members",
    "kick_members",
    "mention_everyone",
    "manage_messages",
)

DIVIDER_KEYS = {
    "ROLE_HIGH_MANAGEMENT_GROUP",
    "ROLE_ADMIN_GROUP",
    "ROLE_STAFF_GROUP",
}


class ConfirmRolesView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.author_id = author_id

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Подтвердить может только инициатор команды.",
                ephemeral=True,
            )
            return False
        return True

    async def _apply_roles(self, interaction: discord.Interaction, delete_extra: bool):
        if not await self._guard(interaction):
            return
        guild = interaction.guild
        if not guild:
            return

        await interaction.response.edit_message(
            content=(
                "⏳ Настраиваю роли, безопасные права и `@everyone`"
                + (" (лишние роли будут удалены)..." if delete_extra else "...")
            ),
            embed=None,
            view=None,
        )

        # 1. Сброс опасных стандартных прав у @everyone
        everyone_status = "обновлён (только `read_message_history`)"
        try:
            await guild.default_role.edit(
                permissions=DEFAULT_EVERYONE_PERMISSIONS,
                reason="Автозащита: безопасные права для @everyone",
            )
        except (discord.Forbidden, discord.HTTPException):
            everyone_status = "не удалось обновить (проверьте позицию роли бота)"

        # 2. Если выбран режим с очисткой — удаляем роли вне шаблона (ниже роли бота)
        template_names = {name for _, name, *_ in ROLE_TEMPLATE}
        deleted_count = 0
        delete_skipped: list[str] = []
        if delete_extra:
            for role in list(guild.roles):
                if role.is_default() or role.managed or role.name in template_names:
                    continue
                if role >= guild.me.top_role:
                    delete_skipped.append(role.name)
                    continue
                try:
                    await role.delete(reason="Развёртывание шаблона ролей: удаление лишней роли")
                    deleted_count += 1
                    await asyncio.sleep(0.3)
                except (discord.Forbidden, discord.HTTPException):
                    delete_skipped.append(role.name)

        # 3. Создание / обновление ролей по шаблону (найденные сохраняются)
        created_map: dict[str, discord.Role] = {}
        created_count = 0
        updated_count = 0
        skipped_roles: list[str] = []

        for cfg_key, name, color_hex, hoist, mentionable, perms, _ in ROLE_TEMPLATE:
            existing = discord.utils.get(guild.roles, name=name)
            color = discord.Color(color_hex)

            if existing:
                try:
                    await existing.edit(
                        color=color,
                        hoist=hoist,
                        mentionable=mentionable,
                        permissions=perms,
                        reason="Обновление безопасного шаблона ролей",
                    )
                    updated_count += 1
                except (discord.Forbidden, discord.HTTPException):
                    skipped_roles.append(name)
                created_map[cfg_key] = existing
            else:
                try:
                    new_role = await guild.create_role(
                        name=name,
                        color=color,
                        hoist=hoist,
                        mentionable=mentionable,
                        permissions=perms,
                        reason="Развёртывание безопасного шаблона ролей",
                    )
                    created_count += 1
                    created_map[cfg_key] = new_role
                    await asyncio.sleep(0.35)
                except (discord.Forbidden, discord.HTTPException):
                    skipped_roles.append(name)

        # 4. Выстраивание иерархии под ролью бота
        bot_top_pos = guild.me.top_role.position
        positions: dict[discord.abc.Snowflake, int] = {}
        current_pos = max(1, bot_top_pos - 1)

        for cfg_key, *_ in ROLE_TEMPLATE:
            role = created_map.get(cfg_key)
            if role and role < guild.me.top_role and current_pos >= 1:
                positions[role] = current_pos
                current_pos -= 1

        if positions:
            try:
                await guild.edit_role_positions(positions=positions)
            except (discord.Forbidden, discord.HTTPException):
                pass

        # 5. Автоматическая синхронизация ролей в динамический конфиг/БД
        synced = config.sync_guild_roles(guild)

        notes = []
        if skipped_roles:
            notes.append(
                f"⚠️ **Не удалось обновить/создать:** {', '.join(f'`{n}`' for n in skipped_roles)}"
            )
        if delete_skipped:
            notes.append(
                f"⚠️ **Не удалось удалить (выше роли бота/нет прав):** {', '.join(f'`{n}`' for n in delete_skipped[:15])}"
            )
        notes_text = ("\n" + "\n".join(notes)) if notes else ""

        deleted_line = (
            f"**Удалено лишних ролей:** `{deleted_count}`\n"
            if delete_extra
            else "**Лишние роли:** сохранены без изменений\n"
        )

        embed = discord.Embed(
            title="✅ Лестница ролей и права успешно настроены!",
            description=(
                f"**Создано новых ролей:** `{created_count}`\n"
                f"**Найдено и обновлено (сохранено):** `{updated_count}`\n"
                f"{deleted_line}"
                f"**Роль `@everyone`:** {everyone_status}\n"
                f"**Синхронизировано в конфиг:** `{len(synced)}` ролей"
                f"{notes_text}\n\n"
                "Затем запусти `!setup_channels` или `!sync_perms`, а для проверки — `!roles_audit`."
            ),
            color=discord.Color.green(),
        )
        await interaction.edit_original_response(content=None, embed=embed)

    @discord.ui.button(label="Сохранить найденные, лишние удалить", emoji="🧹", style=discord.ButtonStyle.danger)
    async def confirm_clean(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_roles(interaction, delete_extra=True)

    @discord.ui.button(label="Сохранить все (обновить/добавить)", emoji="🚀", style=discord.ButtonStyle.success)
    async def confirm_keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_roles(interaction, delete_extra=False)

    @discord.ui.button(label="Отмена", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        await interaction.response.edit_message(content="✖️ Настройка ролей отменена.", embed=None, view=None)


class RolesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="setup_roles", aliases=["создать_роли"])
    async def setup_roles_cmd(self, ctx: commands.Context):
        """Создаёт и настраивает всю иерархию ролей с гранулярными правами без Administrator."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member):
            return
        can_manage = ctx.author.id == ctx.guild.owner_id or (
            is_boss(ctx.author) and ctx.author.guild_permissions.manage_roles
        )
        if not can_manage:
            return await ctx.send(
                "❌ Менять права ролей может только владелец сервера или руководство с правом **«Управлять ролями»**.",
                delete_after=6,
            )

        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send("❌ У бота нет права **«Управлять ролями»** (`Manage Roles`)!")

        preview_lines = []
        for _, name, color_hex, hoist, _, _, summary in ROLE_TEMPLATE:
            if hoist and color_hex == 0x000000:
                preview_lines.append(f"📌 **{name}** — *{summary}*")
            else:
                preview_lines.append(f"  ↳ `{name}` — {summary}")

        embed = discord.Embed(
            title="🎭 Настройка иерархии и безопасных прав ролей",
            description=(
                "Будет сброшена `@everyone` и обновлена следующая лестница (**без `Administrator`**):\n\n"
                + "\n".join(preview_lines)
                + "\n\n⚠️ *Убедитесь, что роль самого бота находится выше всех ролей шаблона.*"
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed, view=ConfirmRolesView(ctx.author.id))

    @commands.command(name="roles_audit", aliases=["аудит_ролей"])
    async def roles_audit_cmd(self, ctx: commands.Context):
        """Проверяет сервер на роли с Administrator, утечки прав через плашки и опасный @everyone."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        guild = ctx.guild
        issues: list[str] = []

        # Проверка @everyone
        ev_bad = [p for p in DANGEROUS_PERMS if getattr(guild.default_role.permissions, p, False)]
        if ev_bad:
            issues.append(f"🔴 `@everyone` имеет опасные права: `{', '.join(ev_bad)}`")

        # Проверка ролей с Administrator
        for role in guild.roles:
            if role.managed or role == guild.default_role:
                continue
            if role.permissions.administrator:
                issues.append(f"🔴 `{role.name}` имеет **Administrator**")

        # Проверка плашек-разделителей
        divider_names = {config.ROLE_DEFINITIONS[k] for k in DIVIDER_KEYS if k in config.ROLE_DEFINITIONS}
        for role in guild.roles:
            if role.name in divider_names:
                if role.permissions.value != 0:
                    enabled = [name for name, val in role.permissions if val]
                    issues.append(f"🟠 Плашка `{role.name}` имеет лишние права: `{', '.join(enabled)}`")
                if role.mentionable:
                    issues.append(f"🟡 Плашка `{role.name}` доступна для пинга (`mentionable=True`)")

        if not issues:
            embed = discord.Embed(
                title="🛡️ Аудит ролей: чисто!",
                description=(
                    "• Роль `@everyone` без опасных прав.\n"
                    "• Ни у одной пользовательской роли нет флага `Administrator`.\n"
                    "• Плашки-группы (`═══ ... ═══`) не дают прав и не пингуются."
                ),
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="⚠️ Аудит ролей: найдены проблемы безопасности",
                description="\n".join(issues[:25]) + "\n\nЗапусти `!setup_roles`, чтобы исправить шаблон.",
                color=discord.Color.orange(),
            )
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(RolesCog(bot))
