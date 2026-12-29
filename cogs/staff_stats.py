import time
from datetime import time as dt_time, timezone, timedelta
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks
import config
from database import DB_PATH
from utils.checks import is_boss, is_staff
from utils.settings import settings

# Часовой пояс отчёта (UTC+3 / МСК; при необходимости можно сменить)
REPORT_TZ = timezone(timedelta(hours=3))


def format_voice_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} сек."
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if hours > 0:
        return f"{hours} ч. {minutes} мин."
    return f"{minutes} мин."


class StaffStatsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Словарь активных голосовых сессий персонала {user_id: timestamp_входа}
        self.voice_sessions: dict[int, float] = {}
        self.weekly_report_loop.start()

    def cog_unload(self):
        self.weekly_report_loop.cancel()

    async def _flush_voice_time(self, user_id: int):
        """Фиксирует накопленное время голосовой сессии в SQLite."""
        joined_at = self.voice_sessions.pop(user_id, None)
        if not joined_at:
            return
        elapsed = int(time.time() - joined_at)
        if elapsed <= 0:
            return

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                INSERT INTO staff_voice_time (user_id, total_seconds)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET total_seconds = total_seconds + excluded.total_seconds
                """,
                (user_id, elapsed),
            )
            await db.commit()

    @commands.Cog.listener()
    async def on_ready(self):
        """Подхватывает сотрудников, которые уже сидели в войсе на момент запуска бота."""
        now = time.time()
        for guild in self.bot.guilds:
            for vc in guild.voice_channels:
                for member in vc.members:
                    if not member.bot and is_staff(member) and member.id not in self.voice_sessions:
                        self.voice_sessions[member.id] = now

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.bot or not is_staff(member):
            return

        # Зашёл в голосовой канал
        if before.channel is None and after.channel is not None:
            self.voice_sessions[member.id] = time.time()
        # Вышел из голосового канала
        elif before.channel is not None and after.channel is None:
            await self._flush_voice_time(member.id)

    async def _get_member_metrics(self, user_id: int) -> dict[str, int]:
        """Собирает все показатели сотрудника из SQLite."""
        # Если сотрудник прямо сейчас в войсе — сохраняем актуальный отрезок перед подсчётом
        if user_id in self.voice_sessions:
            await self._flush_voice_time(user_id)
            self.voice_sessions[user_id] = time.time()

        async with aiosqlite.connect(DB_PATH) as db:
            # 1. Задачи
            async with db.execute(
                "SELECT status, COUNT(*) FROM tasks WHERE worker_id = ? GROUP BY status",
                (user_id,),
            ) as c:
                task_rows = dict(await c.fetchall())

            # 2. Закрытые тикеты (считаем по сообщениям или закрытым тикетам; добавим подсчёт по базе)
            async with db.execute(
                "SELECT COUNT(*) FROM warns WHERE moderator_id = ?",
                (user_id,),
            ) as c:
                warns_issued = (await c.fetchone())[0]

            # 3. Время в голосовых каналах
            async with db.execute(
                "SELECT total_seconds FROM staff_voice_time WHERE user_id = ?",
                (user_id,),
            ) as c:
                row = await c.fetchone()
                voice_seconds = row[0] if row else 0

        return {
            "tasks_done": task_rows.get("done", 0),
            "tasks_active": task_rows.get("in_progress", 0) + task_rows.get("review", 0),
            "warns_issued": warns_issued,
            "voice_seconds": voice_seconds,
        }

    # --- /STAFF_STATS ---

    @app_commands.command(name="staff_stats", description="Посмотреть статистику активности сотрудника")
    @app_commands.describe(member="Сотрудник команды (по умолчанию — вы)")
    async def staff_stats_cmd(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только персоналу.", ephemeral=True)

        target = member or interaction.user
        metrics = await self._get_member_metrics(target.id)
        staff_role_ids = set(settings.get_role_ids(target.guild, config.STAFF_ROLE_KEYS))

        staff_roles = [
            r.mention for r in reversed(target.roles)
            if r.id in staff_role_ids
        ]
        roles_str = ", ".join(staff_roles) if staff_roles else "Не в списке должностей"

        embed = discord.Embed(
            title=f"📊 Карточка активности: {target.display_name}",
            description=f"**Должности:** {roles_str}",
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(
            name="✅ Задачи",
            value=f"Выполнено: **{metrics['tasks_done']}**\nВ работе / на проверке: **{metrics['tasks_active']}**",
            inline=True,
        )
        embed.add_field(
            name="⚠️ Модерация",
            value=f"Выдано варнов: **{metrics['warns_issued']}**",
            inline=True,
        )
        embed.add_field(
            name="🎙️ Голосовая активность",
            value=f"**{format_voice_duration(metrics['voice_seconds'])}**",
            inline=True,
        )

        await interaction.response.send_message(embed=embed)

    # --- /STAFF_TOP ---

    @app_commands.command(name="staff_top", description="Рейтинг активности всей команды проекта")
    async def staff_top_cmd(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Общий рейтинг команды доступен только руководству и кураторам.", ephemeral=True
            )

        await interaction.response.defer()

        staff_members = [m for m in interaction.guild.members if not m.bot and is_staff(m)]
        stats_list = []
        for m in staff_members:
            data = await self._get_member_metrics(m.id)
            score = data["tasks_done"] * 10 + data["warns_issued"] * 2 + (data["voice_seconds"] // 1800)
            stats_list.append((score, m, data))

        stats_list.sort(key=lambda x: x[0], reverse=True)

        lines = []
        for idx, (_, m, d) in enumerate(stats_list[:15], start=1):
            lines.append(
                f"**{idx}.** {m.mention} — "
                f"✅ задач: `{d['tasks_done']}` (в работе: `{d['tasks_active']}`) | "
                f"⚠️ варнов: `{d['warns_issued']}` | "
                f"🎙️ войс: `{format_voice_duration(d['voice_seconds'])}`"
            )

        embed = discord.Embed(
            title="🏆 Сводная статистика персонала MineWand",
            description="\n".join(lines) if lines else "Данных пока нет.",
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        await interaction.followup.send(embed=embed)

    # --- ЕЖЕНЕДЕЛЬНЫЙ АВТО-ОТЧЁТ В ЧАТ АДМИНИСТРАЦИИ ---

    @tasks.loop(time=dt_time(hour=20, minute=0, tzinfo=REPORT_TZ))
    async def weekly_report_loop(self):
        # Отправляем только по воскресеньям (weekday() == 6)
        if discord.utils.utcnow().astimezone(REPORT_TZ).weekday() != 6:
            return

        for guild in self.bot.guilds:
            admin_ch = settings.resolve_channel(guild, "CH_CHAT_ADMINS")
            if not isinstance(admin_ch, discord.TextChannel):
                continue

            staff_members = [m for m in guild.members if not m.bot and is_staff(m)]
            if not staff_members:
                continue

            lines = []
            for m in staff_members:
                d = await self._get_member_metrics(m.id)
                if d["tasks_done"] or d["tasks_active"] or d["warns_issued"] or d["voice_seconds"] >= 60:
                    lines.append(
                        f"• {m.mention}: ✅ `{d['tasks_done']}` задач | "
                        f"⚠️ `{d['warns_issued']}` варнов | "
                        f"🎙️ `{format_voice_duration(d['voice_seconds'])}`"
                    )

            embed = discord.Embed(
                title="📅 Еженедельный отчёт активности команды",
                description="\n".join(lines) if lines else "За эту неделю активность не зафиксирована.",
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            await admin_ch.send(embed=embed)

    @weekly_report_loop.before_loop
    async def before_weekly_report(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    await bot.add_cog(StaffStatsCog(bot))
    