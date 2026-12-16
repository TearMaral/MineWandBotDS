import asyncio
import discord
from discord.ext import commands
from utils.checks import is_boss


# Структура лестницы ролей (сверху вниз по иерархии)
# Плашки-группы: hoist=True, color=0x000000 (только группируют справа, не перебивают цвет)
# Скрытые подроли: hoist=False, color=тематический HEX (красят ник сотрудника под стать его роли)
ROLE_TEMPLATE = [
    # === 1. ВЛАДЕЛЕЦ И ВЫСШЕЕ РУКОВОДСТВО (HIGH MANAGEMENT) ===
    (
        "ROLE_OWNER",
        "👑 Owner",
        0xFF1E27,  # Рубиново-алый (высший статус)
        True,
        False,
        discord.Permissions(administrator=True),
    ),
    (
        "ROLE_HIGH_MANAGEMENT_GROUP",
        "═══ High Management ═══",
        0x000000,  # Прозрачный цвет (группирует блок, цвет ника берётся от подроли ниже)
        True,
        True,
        discord.Permissions(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            connect=True,
            speak=True,
            manage_messages=True,
            kick_members=True,
            ban_members=True,
            moderate_members=True,
            manage_channels=True,
            manage_roles=True,
            manage_nicknames=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            view_audit_log=True,
        ),
    ),
    (
        "ROLE_PROJECT_LEAD_ADMIN",
        "Project Lead Admin",
        0xE53935,  # Насыщенный красный (глава проекта)
        False,
        False,
        discord.Permissions(administrator=True),
    ),
    (
        "ROLE_DISCORD_LEAD_ADMIN",
        "Discord Lead Admin",
        0x7E57C2,  # Королевский фиолетовый (глава Discord)
        False,
        False,
        discord.Permissions(administrator=True),
    ),
    (
        "ROLE_LEAD_TECH_ADMIN",
        "Lead Tech Admin",
        0xFF6D00,  # Ярко-оранжевый (главный тех. админ)
        False,
        False,
        discord.Permissions(
            manage_channels=True,
            manage_roles=True,
            manage_webhooks=True,
            view_audit_log=True,
        ),
    ),
    (
        "ROLE_CURATOR",
        "Curator",
        0xFFB300,  # Золотой (куратор)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
            kick_members=True,
            ban_members=True,
            moderate_members=True,
            mute_members=True,
            move_members=True,
            manage_nicknames=True,
            view_audit_log=True,
        ),
    ),

    # === 2. АДМИНИСТРАЦИЯ СЕРВЕРА (SERVER ADMINISTRATION) ===
    (
        "ROLE_ADMIN_GROUP",
        "═══ Server Administration ═══",
        0x000000,  # Прозрачный цвет плашки
        True,
        True,
        discord.Permissions(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            connect=True,
            speak=True,
            manage_messages=True,
            kick_members=True,
            ban_members=True,
            moderate_members=True,
            manage_channels=True,
            manage_nicknames=True,
            mute_members=True,
            deafen_members=True,
            move_members=True,
            view_audit_log=True,
        ),
    ),
    (
        "ROLE_ADMIN_DS",
        "Discord Admin",
        0x9575CD,  # Мягкий индиго-фиолетовый (админ Discord)
        False,
        False,
        discord.Permissions(administrator=True),
    ),
    (
        "ROLE_TECH_ADMIN",
        "Tech Admin",
        0xFF9100,  # Янтарно-оранжевый (тех. админ)
        False,
        False,
        discord.Permissions(
            manage_channels=True,
            manage_webhooks=True,
            view_audit_log=True,
        ),
    ),
    (
        "ROLE_STAFF_MANAGER",
        "Staff Manager",
        0x00ACC1,  # Бирюзово-лазурный (менеджер персонала / HR)
        False,
        False,
        discord.Permissions(
            manage_nicknames=True,
            moderate_members=True,
            view_audit_log=True,
        ),
    ),

    # === 3. ПЕРСОНАЛ И МОДЕРАЦИЯ (MODERATION & STAFF) ===
    (
        "ROLE_STAFF_GROUP",
        "═══ Moderation & Staff ═══",
        0x000000,  # Прозрачный цвет плашки
        True,
        True,
        discord.Permissions(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            embed_links=True,
            attach_files=True,
            connect=True,
            speak=True,
            use_voice_activation=True,
        ),
    ),
    (
        "ROLE_SR_MODERATOR",
        "Sr. Moderator",
        0x1565C0,  # Глубокий сапфирово-синий (ст. модератор)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
            kick_members=True,
            ban_members=True,
            moderate_members=True,
            mute_members=True,
            move_members=True,
            manage_nicknames=True,
            view_audit_log=True,
        ),
    ),
    (
        "ROLE_MODERATOR",
        "Moderator",
        0x1E88E5,  # Классический синий (модератор)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
            kick_members=True,
            moderate_members=True,
            mute_members=True,
            move_members=True,
        ),
    ),
    (
        "ROLE_JR_MODERATOR",
        "Jr. Moderator",
        0x42A5F5,  # Светло-синий (мл. модератор)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
            moderate_members=True,
            mute_members=True,
        ),
    ),
    (
        "ROLE_TRAINEE",
        "Trainee",
        0x90CAF9,  # Нежно-голубой (стажёр)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
        ),
    ),
    (
        "ROLE_TICKETS_SUPPORT",
        "Ticket Support",
        0x26A69A,  # Мятно-бирюзовый (поддержка тикетов)
        False,
        False,
        discord.Permissions(
            manage_messages=True,
            attach_files=True,
        ),
    ),
    (
        "ROLE_BUILDER",
        "Builder",
        0xE08E45,  # Тёплый терракотово-песочный (строитель)
        False,
        False,
        discord.Permissions.none(),
    ),
    (
        "ROLE_TESTER",
        "Tester",
        0x66BB6A,  # Свежий зелёный (тестер / QA)
        False,
        False,
        discord.Permissions.none(),
    ),

    # === 4. МЕДИА И УЧАСТНИКИ (COMMUNITY) ===
    (
        "ROLE_MEDIA",
        "Media",
        0xEC407A,  # Малиново-розовый (медиа / ютуберы)
        True,
        False,
        discord.Permissions(
            view_channel=True,
            send_messages=True,
            embed_links=True,
            attach_files=True,
            stream=True,
            use_external_emojis=True,
        ),
    ),
    (
        "ROLE_MEMBER",
        "Member",
        0x43A047,  # Изумрудно-зелёный (игрок / участник)
        True,
        False,
        discord.Permissions(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            add_reactions=True,
            use_external_emojis=True,
            embed_links=True,
            attach_files=True,
            connect=True,
            speak=True,
            stream=True,
            use_voice_activation=True,
            change_nickname=True,
        ),
    ),
    (
        "ROLE_VERIFIED",
        "View Channels",
        0x000000,  # Прозрачный (чтобы не перебивать цвет Member или Media)
        False,
        False,
        discord.Permissions(
            view_channel=True,
            read_message_history=True,
        ),
    ),

    # === 5. ЧЁРНЫЕ СПИСКИ (RESTRICTIONS) ===
    (
        "ROLE_BL_SMP",
        "Blacklist SMP",
        0x546E7A,  # Тёмный графитово-серый
        True,
        False,
        discord.Permissions.none(),
    ),
    (
        "ROLE_BL_MOD",
        "Blacklist Moderation",
        0x546E7A,  # Тёмный графитово-серый
        True,
        False,
        discord.Permissions.none(),
    ),
]


class ConfirmRolesView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=60)
        self.author_id = author_id

    @discord.ui.button(label="Создать / обновить всю лестницу ролей", emoji="🚀", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message("❌ Подтвердить может только инициатор команды.", ephemeral=True)

        guild = interaction.guild
        if not guild:
            return

        await interaction.response.edit_message(content="⏳ Создаю и выстраиваю лестницу ролей...", embed=None, view=None)

        created_map: dict[str, discord.Role] = {}
        created_count = 0
        updated_count = 0

        for cfg_key, name, color_hex, hoist, mentionable, perms in ROLE_TEMPLATE:
            existing = discord.utils.get(guild.roles, name=name)
            color = discord.Color(color_hex)

            if existing:
                try:
                    await existing.edit(
                        color=color,
                        hoist=hoist,
                        mentionable=mentionable,
                        permissions=perms,
                        reason="Обновление шаблона ролей",
                    )
                    updated_count += 1
                except discord.Forbidden:
                    pass
                created_map[cfg_key] = existing
            else:
                new_role = await guild.create_role(
                    name=name,
                    color=color,
                    hoist=hoist,
                    mentionable=mentionable,
                    permissions=perms,
                    reason="Развёртывание шаблона ролей",
                )
                created_count += 1
                created_map[cfg_key] = new_role
                await asyncio.sleep(0.35)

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
            except discord.Forbidden:
                pass

        config_lines = [f"{key} = {role.id}" for key, role in created_map.items()]
        config_block = "\n".join(config_lines)

        embed = discord.Embed(
            title="✅ Лестница ролей успешно развёрнута!",
            description=(
                f"**Создано новых ролей:** `{created_count}`\n"
                f"**Обновлено существующих:** `{updated_count}`\n\n"
                "**Как работает отображение:**\n"
                "• Открытые плашки (`═══ High Management ═══`, `═══ Server Administration ═══`, `═══ Moderation & Staff ═══`) имеют прозрачный цвет (`#000000`) и только группируют людей справа.\n"
                "• Скрытые подроли должностей имеют тематический цвет — именно в него красится ник сотрудника в чате и списке!\n\n"
                "**Готовые ID для вставки в `config.py`:**"
            ),
            color=discord.Color.green(),
        )
        await interaction.edit_original_response(content=None, embed=embed)
        await interaction.followup.send(f"```python\n{config_block}\n```")


class RolesCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="setup_roles", aliases=["создать_роли"])
    async def setup_roles_cmd(self, ctx: commands.Context):
        """Создаёт и настраивает всю иерархию ролей с прозрачными плашками и тематическими цветными подролями."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для настройки ролей сервера.", delete_after=5)

        if not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send("❌ У бота нет права **«Управлять ролями»** (`Manage Roles`)!")

        preview_lines = []
        for _, name, color_hex, hoist, _, _ in ROLE_TEMPLATE:
            if hoist:
                preview_lines.append(f"📌 **{name}** *(категория справа)*")
            else:
                hex_str = f"#{color_hex:06X}" if color_hex else "прозрачный"
                preview_lines.append(f"  ↳ `{name}` *(цвет ника: `{hex_str}`)*")

        embed = discord.Embed(
            title="🎭 Развёртывание шаблона ролей",
            description=(
                "Будет создана и выстроена по иерархии следующая лестница:\n\n"
                + "\n".join(preview_lines)
                + "\n\n⚠️ *Убедитесь, что роль самого бота находится в самом верху списка ролей сервера.*"
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed, view=ConfirmRolesView(ctx.author.id))


async def setup(bot: commands.Bot):
    await bot.add_cog(RolesCog(bot))
