import re
from datetime import timedelta
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
from database import DB_PATH
from utils.checks import has_guild_perm, is_boss, is_staff, is_moderator
from utils.settings import settings


def parse_duration(duration_str: str) -> timedelta | None:
    """Парсит строку вида 10m, 2h, 1d в timedelta (максимум 28 дней для Discord timeout)."""
    match = re.fullmatch(r"(\d+)\s*([mhdмчд])", duration_str.strip().lower())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    if amount <= 0:
        return None

    if unit in ("m", "м"):
        td = timedelta(minutes=amount)
    elif unit in ("h", "ч"):
        td = timedelta(hours=amount)
    else:
        td = timedelta(days=amount)

    # Discord ограничивает timeout максимумом в 28 дней
    if td > timedelta(days=28):
        return None
    return td


class ModerationCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _has_perm(self, member: discord.Member, perm_name: str) -> bool:
        return has_guild_perm(member, perm_name)

    async def _send_mod_log(self, guild: discord.Guild, embed: discord.Embed):
        log_ch = settings.resolve_channel(guild, "CH_LOGS")
        if isinstance(log_ch, discord.TextChannel):
            try:
                await log_ch.send(embed=embed)
            except discord.Forbidden:
                pass

    def _can_moderate(self, moderator: discord.Member, target: discord.Member) -> str | None:
        """Проверяет права и иерархию перед наказанием. Возвращает текст ошибки или None."""
        if not is_moderator(moderator):
            return "❌ У вас нет прав модератора."
        if target.id == moderator.id:
            return "❌ Нельзя применить наказание к самому себе."
        if target.bot:
            return "❌ Нельзя применить наказание к боту."
        if target.id == moderator.guild.owner_id:
            return "❌ Нельзя применить наказание к владельцу сервера."
        if moderator.id != moderator.guild.owner_id and target.top_role >= moderator.top_role:
            return "❌ Вы не можете наказывать участника с ролью выше или равной вашей."
        return None

    # --- /WARN ---

    @app_commands.command(name="warn", description="Выдать предупреждение участнику")
    @app_commands.describe(member="Нарушитель", reason="Причина предупреждения")
    async def warn_cmd(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        err = self._can_moderate(interaction.user, member)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)

        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute(
                "INSERT INTO warns (user_id, moderator_id, reason) VALUES (?, ?, ?)",
                (member.id, interaction.user.id, reason),
            )
            warn_id = cursor.lastrowid
            await db.commit()

            async with db.execute("SELECT COUNT(*) FROM warns WHERE user_id = ?", (member.id,)) as c:
                row = await c.fetchone()
                total_warns = row[0] if row else 1

        auto_muted = False
        if total_warns >= 3:
            try:
                await member.timeout(
                    timedelta(hours=24),
                    reason=f"Авто-мут: достигнуто {total_warns} предупреждений",
                )
                auto_muted = True
            except discord.Forbidden:
                pass

        extra_text = "\n🔇 **Достигнут лимит (3 варна) — выдан автоматический мут на 24 часа!**" if auto_muted else ""

        await interaction.response.send_message(
            f"⚠️ Участнику {member.mention} выдано предупреждение **#{warn_id}** (Всего: **{total_warns}/3**).\n"
            f"**Причина:** {reason}{extra_text}"
        )

        try:
            dm_embed = discord.Embed(
                title="⚠️ Вы получили предупреждение на сервере MineWand",
                description=(
                    f"**Номер варна:** `#{warn_id}`\n"
                    f"**Всего предупреждений:** `{total_warns}/3`\n"
                    f"**Модератор:** {interaction.user.mention}\n"
                    f"**Причина:** {reason}{extra_text}"
                ),
                color=discord.Color.orange(),
            )
            await member.send(embed=dm_embed)
        except discord.Forbidden:
            pass

        log_embed = discord.Embed(
            title=f"⚠️ Выдано предупреждение #{warn_id}",
            description=(
                f"**Нарушитель:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Всего варнов:** `{total_warns}/3`\n"
                f"**Причина:** {reason}{extra_text}"
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /WARNS ---

    @app_commands.command(name="warns", description="Посмотреть список предупреждений участника")
    @app_commands.describe(member="Участник сервера")
    async def warns_list_cmd(self, interaction: discord.Interaction, member: discord.Member):
        if not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только персоналу.", ephemeral=True)

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT warn_id, moderator_id, reason, created_at FROM warns WHERE user_id = ? ORDER BY warn_id ASC",
                (member.id,),
            ) as cursor:
                rows = await cursor.fetchall()

        if not rows:
            return await interaction.response.send_message(
                f"✅ У участника {member.mention} нет активных предупреждений.", ephemeral=True
            )

        embed = discord.Embed(
            title=f"📋 Предупреждения: {member.display_name} ({len(rows)})",
            color=discord.Color.orange(),
        )
        for warn_id, mod_id, reason, created_at in rows:
            date_str = str(created_at)[:16] if created_at else "—"
            embed.add_field(
                name=f"Варн #{warn_id} • {date_str}",
                value=f"**Модератор:** <@{mod_id}>\n**Причина:** {reason}",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- /UNWARN ---

    @app_commands.command(name="unwarn", description="Снять предупреждение по его ID")
    @app_commands.describe(warn_id="Номер предупреждения (например: 1)")
    async def unwarn_cmd(self, interaction: discord.Interaction, warn_id: int):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
        ):
            return await interaction.response.send_message("❌ Доступно только модерации.", ephemeral=True)

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT user_id, reason FROM warns WHERE warn_id = ?", (warn_id,)) as cursor:
                row = await cursor.fetchone()

            if not row:
                return await interaction.response.send_message(
                    f"❌ Предупреждение **#{warn_id}** не найдено.", ephemeral=True
                )

            user_id, old_reason = row
            await db.execute("DELETE FROM warns WHERE warn_id = ?", (warn_id,))
            await db.commit()

        await interaction.response.send_message(
            f"✅ Предупреждение **#{warn_id}** снято с пользователя <@{user_id}>."
        )

        log_embed = discord.Embed(
            title=f"🕊️ Снято предупреждение #{warn_id}",
            description=(
                f"**Пользователь:** <@{user_id}> (`{user_id}`)\n"
                f"**Снял:** {interaction.user.mention}\n"
                f"**Была причина:** {old_reason}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /CLEARWARNS ---

    @app_commands.command(name="clearwarns", description="Очистить все предупреждения участника")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(member="Участник сервера")
    async def clearwarns_cmd(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Полная очистка предупреждений доступна только руководству.", ephemeral=True
            )

        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute("DELETE FROM warns WHERE user_id = ?", (member.id,))
            deleted_count = cursor.rowcount
            await db.commit()

        if deleted_count == 0:
            return await interaction.response.send_message(
                f"ℹ️ У участника {member.mention} и так нет предупреждений.", ephemeral=True
            )

        await interaction.response.send_message(
            f"🧹 С участника {member.mention} сняты все предупреждения (**{deleted_count} шт.**)."
        )

        log_embed = discord.Embed(
            title="🧹 Полная очистка предупреждений",
            description=(
                f"**Пользователь:** {member.mention} (`{member.id}`)\n"
                f"**Очистил:** {interaction.user.mention}\n"
                f"**Удалено варнов:** `{deleted_count}`"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /MUTE ---

    @app_commands.command(name="mute", description="Выдать тайм-аут (мут) участнику")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(
        member="Нарушитель",
        duration="Длительность (например: 15m, 2h, 1d)",
        reason="Причина мута",
    )
    async def mute_cmd(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: str,
        reason: str = "Нарушение правил сервера",
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not self._has_perm(interaction.user, "moderate_members"):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Отправлять в тайм-аут»** (`moderate_members`).",
                ephemeral=True,
            )

        err = self._can_moderate(interaction.user, member)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)

        delta = parse_duration(duration)

        if not delta:
            return await interaction.response.send_message(
                "❌ Неверный формат времени. Используйте `10m`, `2h` или `1d` (максимум 28 дней).",
                ephemeral=True,
            )

        try:
            await member.timeout(delta, reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ У бота недостаточно прав для выдачи тайм-аута этому участнику.", ephemeral=True
            )

        until_dt = discord.utils.utcnow() + delta
        await interaction.response.send_message(
            f"🔇 Участнику {member.mention} выдан мут до {discord.utils.format_dt(until_dt, style='f')} "
            f"({discord.utils.format_dt(until_dt, style='R')}).\n**Причина:** {reason}"
        )

        try:
            await member.send(
                embed=discord.Embed(
                    title="🔇 Вам выдан тайм-аут на сервере MineWand",
                    description=(
                        f"**Истекает:** {discord.utils.format_dt(until_dt, style='R')}\n"
                        f"**Модератор:** {interaction.user.mention}\n"
                        f"**Причина:** {reason}"
                    ),
                    color=discord.Color.orange(),
                )
            )
        except discord.Forbidden:
            pass

        log_embed = discord.Embed(
            title="🔇 Выдан тайм-аут (мут)",
            description=(
                f"**Нарушитель:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Длительность:** `{duration}` (до {discord.utils.format_dt(until_dt, style='f')})\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /UNMUTE ---

    @app_commands.command(name="unmute", description="Снять тайм-аут (мут) с участника")
    @app_commands.default_permissions(moderate_members=True)
    @app_commands.describe(member="Участник сервера")
    async def unmute_cmd(self, interaction: discord.Interaction, member: discord.Member):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
            or not self._has_perm(interaction.user, "moderate_members")
        ):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Отправлять в тайм-аут»** (`moderate_members`).",
                ephemeral=True,
            )


        if not member.is_timed_out():
            return await interaction.response.send_message(
                f"ℹ️ Участник {member.mention} сейчас не находится в муте.", ephemeral=True
            )

        try:
            await member.timeout(None, reason=f"Размут от {interaction.user}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав.", ephemeral=True)

        await interaction.response.send_message(f"🔊 С участника {member.mention} снят тайм-аут.")

        log_embed = discord.Embed(
            title="🔊 Снят тайм-аут (размут)",
            description=(
                f"**Пользователь:** {member.mention} (`{member.id}`)\n"
                f"**Модератор:** {interaction.user.mention}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /KICK ---

    @app_commands.command(name="kick", description="Выгнать (кикнуть) участника с сервера")
    @app_commands.default_permissions(kick_members=True)
    @app_commands.describe(member="Нарушитель", reason="Причина кика")
    async def kick_cmd(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "Нарушение правил сервера",
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not self._has_perm(interaction.user, "kick_members"):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Выгонять участников»** (`kick_members`).",
                ephemeral=True,
            )

        err = self._can_moderate(interaction.user, member)
        if err:
            return await interaction.response.send_message(err, ephemeral=True)

        try:
            await member.send(
                embed=discord.Embed(
                    title="👢 Вы были кикнуты с сервера MineWand",
                    description=f"**Модератор:** {interaction.user.mention}\n**Причина:** {reason}",
                    color=discord.Color.red(),
                )
            )
        except discord.Forbidden:
            pass

        try:
            await member.kick(reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ У бота недостаточно прав для кика этого участника.", ephemeral=True
            )

        await interaction.response.send_message(
            f"👢 Участник **{member}** (`{member.id}`) выгнан с сервера.\n**Причина:** {reason}"
        )

        log_embed = discord.Embed(
            title="👢 Участник кикнут",
            description=(
                f"**Нарушитель:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /BAN ---

    @app_commands.command(name="ban", description="Заблокировать пользователя на сервере")
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(
        user="Участник или пользователь (можно указать ID)",
        reason="Причина блокировки",
        delete_days="Удалить сообщения за последние N дней (0-7)",
    )
    async def ban_cmd(
        self,
        interaction: discord.Interaction,
        user: discord.User,
        reason: str = "Грубое нарушение правил сервера",
        delete_days: app_commands.Range[int, 0, 7] = 0,
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not is_moderator(interaction.user) or not self._has_perm(interaction.user, "ban_members"):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Банить участников»** (`ban_members`).",
                ephemeral=True,
            )


        member = interaction.guild.get_member(user.id)
        if member:
            err = self._can_moderate(interaction.user, member)
            if err:
                return await interaction.response.send_message(err, ephemeral=True)

            try:
                await member.send(
                    embed=discord.Embed(
                        title="🔨 Вы заблокированы на сервере MineWand",
                        description=f"**Модератор:** {interaction.user.mention}\n**Причина:** {reason}",
                        color=discord.Color.dark_red(),
                    )
                )
            except discord.Forbidden:
                pass

        try:
            await interaction.guild.ban(
                user,
                reason=f"{interaction.user}: {reason}",
                delete_message_seconds=delete_days * 86400,
            )
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ У бота недостаточно прав для бана этого пользователя.", ephemeral=True
            )

        await interaction.response.send_message(
            f"🔨 Пользователь **{user}** (`{user.id}`) заблокирован.\n**Причина:** {reason}"
        )

        log_embed = discord.Embed(
            title="🔨 Пользователь заблокирован (Бан)",
            description=(
                f"**Нарушитель:** {user.mention} (`{user}` / `{user.id}`)\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Удалено сообщений за:** `{delete_days} дн.`\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.dark_red(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /UNBAN ---

    @app_commands.command(name="unban", description="Разблокировать пользователя по его ID")
    @app_commands.default_permissions(ban_members=True)
    @app_commands.describe(user_id="Discord ID пользователя", reason="Причина разбана")
    async def unban_cmd(
        self,
        interaction: discord.Interaction,
        user_id: str,
        reason: str = "Апелляция / решение руководства",
    ):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_boss(interaction.user)
            or not self._has_perm(interaction.user, "ban_members")
        ):
            return await interaction.response.send_message(
                "❌ Разбан доступен только руководству с правом **«Банить участников»** (`ban_members`).",
                ephemeral=True,
            )


        if not user_id.isdigit():
            return await interaction.response.send_message("❌ Укажите корректный числовой Discord ID.", ephemeral=True)

        target_user = discord.Object(id=int(user_id))
        try:
            await interaction.guild.unban(target_user, reason=f"{interaction.user}: {reason}")
        except discord.NotFound:
            return await interaction.response.send_message(
                "❌ Пользователь с таким ID не найден в списке банов.", ephemeral=True
            )
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав.", ephemeral=True)

        await interaction.response.send_message(
            f"🕊️ Пользователь `<@{user_id}>` (`{user_id}`) разблокирован.\n**Причина:** {reason}"
        )

        log_embed = discord.Embed(
            title="🕊️ Пользователь разблокирован (Разбан)",
            description=(
                f"**Пользователь:** <@{user_id}> (`{user_id}`)\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /CLEAR ---

    @app_commands.command(name="clear", description="Очистить последние сообщения в текущем канале")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(amount="Количество сообщений для удаления (от 1 до 100)")
    async def clear_cmd(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
            or not self._has_perm(interaction.user, "manage_messages")
        ):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Управлять сообщениями»** (`manage_messages`).",
                ephemeral=True,
            )


        if not isinstance(interaction.channel, discord.TextChannel):
            return

        await interaction.response.defer(ephemeral=True)
        deleted = await interaction.channel.purge(limit=amount)

        await interaction.followup.send(f"🧹 Удалено сообщений: **{len(deleted)}**.", ephemeral=True)

        log_embed = discord.Embed(
            title="🧹 Массовая очистка чата",
            description=(
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Канал:** {interaction.channel.mention}\n"
                f"**Удалено сообщений:** `{len(deleted)}`"
            ),
            color=discord.Color.dark_grey(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /SLOWMODE ---

    @app_commands.command(name="slowmode", description="Установить медленный режим в текущем канале")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(seconds="Задержка в секундах (0 — выключить, максимум 21600)")
    async def slowmode_cmd(
        self,
        interaction: discord.Interaction,
        seconds: app_commands.Range[int, 0, 21600],
    ):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
            or not self._has_perm(interaction.user, "manage_messages")
        ):
            return await interaction.response.send_message(
                "❌ У вашей роли нет права **«Управлять сообщениями»** (`manage_messages`).",
                ephemeral=True,
            )

        if not isinstance(interaction.channel, discord.TextChannel):
            return

        try:
            await interaction.channel.edit(

                slowmode_delay=seconds,
                reason=f"Медленный режим изменён ({interaction.user})",
            )
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав для настройки канала.", ephemeral=True)

        if seconds == 0:
            await interaction.response.send_message("⚡ Медленный режим в этом канале **отключён**.")
        else:
            await interaction.response.send_message(
                f"⏱️ В канале установлен медленный режим: **1 сообщение в {seconds} сек.**"
            )

    # --- /LOCK и /UNLOCK ---

    @app_commands.command(name="lock", description="Закрыть текущий канал для отправки сообщений участниками")
    @app_commands.describe(reason="Причина блокировки канала")
    async def lock_cmd(self, interaction: discord.Interaction, reason: str = "Временная блокировка чата модерацией"):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
            or not (
                self._has_perm(interaction.user, "kick_members")
                or self._has_perm(interaction.user, "manage_channels")
            )
        ):
            return await interaction.response.send_message(
                "❌ Закрыть канал может только модерация с правом `kick_members` или `manage_channels`.",
                ephemeral=True,
            )


        if not isinstance(interaction.channel, discord.TextChannel):
            return

        target_roles = [interaction.guild.default_role]
        verified_role = settings.resolve_role(interaction.guild, "ROLE_VERIFIED")
        if verified_role:
            target_roles.append(verified_role)

        try:
            for role in target_roles:
                overwrite = interaction.channel.overwrites_for(role)
                overwrite.send_messages = False
                await interaction.channel.set_permissions(
                    role,
                    overwrite=overwrite,
                    reason=f"Канал закрыт ({interaction.user}): {reason}",
                )
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав для блокировки канала.", ephemeral=True)

        await interaction.response.send_message(f"🔒 Канал закрыт для сообщений.\n**Причина:** {reason}")

        log_embed = discord.Embed(
            title="🔒 Канал закрыт",
            description=(
                f"**Канал:** {interaction.channel.mention}\n"
                f"**Модератор:** {interaction.user.mention}\n"
                f"**Причина:** {reason}"
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    @app_commands.command(name="unlock", description="Открыть текущий канал для отправки сообщений")
    async def unlock_cmd(self, interaction: discord.Interaction):
        if (
            not interaction.guild
            or not isinstance(interaction.user, discord.Member)
            or not is_moderator(interaction.user)
            or not (
                self._has_perm(interaction.user, "kick_members")
                or self._has_perm(interaction.user, "manage_channels")
            )
        ):
            return await interaction.response.send_message(
                "❌ Открыть канал может только модерация с правом `kick_members` или `manage_channels`.",
                ephemeral=True,
            )


        if not isinstance(interaction.channel, discord.TextChannel):
            return

        target_roles = [interaction.guild.default_role]
        verified_role = settings.resolve_role(interaction.guild, "ROLE_VERIFIED")
        if verified_role:
            target_roles.append(verified_role)

        try:
            for role in target_roles:
                overwrite = interaction.channel.overwrites_for(role)
                overwrite.send_messages = None
                await interaction.channel.set_permissions(
                    role,
                    overwrite=overwrite,
                    reason=f"Канал открыт ({interaction.user})",
                )
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав для открытия канала.", ephemeral=True)

        await interaction.response.send_message("🔓 Канал снова открыт для общения.")

        log_embed = discord.Embed(
            title="🔓 Канал открыт",
            description=(
                f"**Канал:** {interaction.channel.mention}\n"
                f"**Модератор:** {interaction.user.mention}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_mod_log(interaction.guild, log_embed)

    # --- /USERINFO ---

    @app_commands.command(name="userinfo", description="Информация об участнике, его варнах и статусе")
    @app_commands.describe(member="Участник сервера (по умолчанию — вы)")
    async def userinfo_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только персоналу.", ephemeral=True)

        target = member or interaction.user

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT COUNT(*) FROM warns WHERE user_id = ?", (target.id,)) as c:
                row = await c.fetchone()
                warns_count = row[0] if row else 0

        roles = [r.mention for r in reversed(target.roles) if not r.is_default()]
        roles_text = ", ".join(roles[:15]) if roles else "Нет ролей"
        if len(roles) > 15:
            roles_text += f" и ещё {len(roles) - 15}..."

        mute_status = (
            f"🔇 В муте до {discord.utils.format_dt(target.timed_out_until, style='R')}"
            if target.is_timed_out() and target.timed_out_until
            else "🔊 Не в муте"
        )

        embed = discord.Embed(
            title=f"👤 Информация: {target}",
            color=target.color if target.color != discord.Color.default() else discord.Color.blurple(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="ID", value=f"`{target.id}`", inline=True)
        embed.add_field(name="Активные варны", value=f"`{warns_count}/3`", inline=True)
        embed.add_field(name="Статус чата", value=mute_status, inline=True)
        embed.add_field(
            name="Аккаунт создан",
            value=discord.utils.format_dt(target.created_at, style="D"),
            inline=True,
        )
        embed.add_field(
            name="Зашёл на сервер",
            value=discord.utils.format_dt(target.joined_at, style="R") if target.joined_at else "—",
            inline=True,
        )
        embed.add_field(name=f"Роли ({len(roles)})", value=roles_text, inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ModerationCog(bot))
