import re
from datetime import timedelta
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands
import config
from database import DB_PATH
from utils.checks import is_boss, is_staff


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

    async def _send_mod_log(self, guild: discord.Guild, embed: discord.Embed):
        log_ch = guild.get_channel(config.CH_LOGS)
        if isinstance(log_ch, discord.TextChannel):
            await log_ch.send(embed=embed)

    def _can_moderate(self, moderator: discord.Member, target: discord.Member) -> str | None:
        """Проверяет права и иерархию перед наказанием. Возвращает текст ошибки или None."""
        if not is_staff(moderator):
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

        # Уведомление нарушителю в ЛС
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

        # Лог в #логи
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
            embed.add_field(
                name=f"Варн #{warn_id} • {created_at[:16]}",
                value=f"**Модератор:** <@{mod_id}>\n**Причина:** {reason}",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    # --- /UNWARN ---

    @app_commands.command(name="unwarn", description="Снять предупреждение по его ID")
    @app_commands.describe(warn_id="Номер предупреждения (например: 1)")
    async def unwarn_cmd(self, interaction: discord.Interaction, warn_id: int):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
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

    # --- /MUTE ---

    @app_commands.command(name="mute", description="Выдать тайм-аут (мут) участнику")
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

    # --- /UNMUTE ---

    @app_commands.command(name="unmute", description="Снять тайм-аут (мут) с участника")
    @app_commands.describe(member="Участник сервера")
    async def unmute_cmd(self, interaction: discord.Interaction, member: discord.Member):
        if not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только модерации.", ephemeral=True)

        if not member.is_timed_out():
            return await interaction.response.send_message(
                f"ℹ️ Участник {member.mention} сейчас не находится в муте.", ephemeral=True
            )

        try:
            await member.timeout(None, reason=f"Размут от {interaction.user}")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ Недостаточно прав.", ephemeral=True)

        await interaction.response.send_message(f"🔊 С участника {member.mention} снят тайм-аут.")

    # --- /CLEAR ---

    @app_commands.command(name="clear", description="Очистить последние сообщения в текущем канале")
    @app_commands.describe(amount="Количество сообщений для удаления (от 1 до 100)")
    async def clear_cmd(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только модерации.", ephemeral=True)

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


async def setup(bot: commands.Bot):
    await bot.add_cog(ModerationCog(bot))
