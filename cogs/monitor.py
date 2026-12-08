import os
import time
import asyncio
import psutil
import discord
from discord import app_commands
from discord.ext import commands


def format_bytes(size: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} ТБ"


def make_bar(percent: float, length: int = 12) -> str:
    filled = max(0, min(length, round((percent / 100) * length)))
    return "█" * filled + "░" * (length - filled)


class LiveMonitorView(discord.ui.View):
    def __init__(self, cog: "MonitorCog", author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id
        self.live_task: asyncio.Task | None = None
        self.is_running = False

    async def _loop_update(self, interaction: discord.Interaction):
        try:
            # Обновляем карточку каждые 3 секунды (до 3 минут, чтобы не упереться в лимиты Discord)
            for _ in range(60):
                if not self.is_running:
                    break
                await asyncio.sleep(3)
                if not self.is_running:
                    break
                embed = self.cog.build_embed()
                await interaction.edit_original_response(embed=embed, view=self)
        except (discord.NotFound, discord.HTTPException):
            pass
        finally:
            self.is_running = False
            self.toggle_btn.label = "▶️ Включить Live (3 сек)"
            self.toggle_btn.style = discord.ButtonStyle.success
            try:
                await interaction.edit_original_response(view=self)
            except (discord.NotFound, discord.HTTPException):
                pass

    @discord.ui.button(label="▶️ Включить Live (3 сек)", style=discord.ButtonStyle.success)
    async def toggle_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                "❌ Управлять монитором может только тот, кто вызвал команду.",
                ephemeral=True,
            )

        if not self.is_running:
            self.is_running = True
            button.label = "⏹️ Остановить Live"
            button.style = discord.ButtonStyle.danger
            await interaction.response.edit_message(embed=self.cog.build_embed(), view=self)
            self.live_task = asyncio.create_task(self._loop_update(interaction))
        else:
            self.is_running = False
            if self.live_task:
                self.live_task.cancel()
            button.label = "▶️ Включить Live (3 сек)"
            button.style = discord.ButtonStyle.success
            await interaction.response.edit_message(embed=self.cog.build_embed(), view=self)

    @discord.ui.button(label="🔄 Обновить сейчас", style=discord.ButtonStyle.secondary)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message("❌ Это не ваша панель мониторинга.", ephemeral=True)
        await interaction.response.edit_message(embed=self.cog.build_embed(), view=self)

    async def on_timeout(self):
        self.is_running = False
        if self.live_task:
            self.live_task.cancel()


class MonitorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.process = psutil.Process(os.getpid())
        self.start_time = time.time()
        # Первый холостой вызов, чтобы cpu_percent() дальше считал реальную разницу, а не 0.0
        self.process.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)

    def _format_uptime(self) -> str:
        seconds = int(time.time() - self.start_time)
        days, rem = divmod(seconds, 86400)
        hours, rem = divmod(rem, 3600)
        minutes, secs = divmod(rem, 60)
        parts = []
        if days:
            parts.append(f"{days}д")
        if hours:
            parts.append(f"{hours}ч")
        if minutes:
            parts.append(f"{minutes}м")
        parts.append(f"{secs}с")
        return " ".join(parts)

    def build_embed(self) -> discord.Embed:
        # Метрики конкретного процесса бота
        with self.process.oneshot():
            bot_ram_rss = self.process.memory_info().rss
            bot_ram_percent = self.process.memory_percent()
            # Нормализуем по числу логических ядер, чтобы видеть реальную долю от всего ПК
            cpu_count = psutil.cpu_count(logical=True) or 1
            bot_cpu = self.process.cpu_percent(interval=None) / cpu_count
            threads_count = self.process.num_threads()

        # Общие метрики ПК / сервера
        sys_cpu = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        ping_ms = round(self.bot.latency * 1000)

        embed = discord.Embed(
            title="📊 Мониторинг ресурсов бота в реальном времени",
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )

        embed.add_field(
            name="🤖 Потребление самого бота (PID: " + str(self.process.pid) + ")",
            value=(
                f"**ОЗУ (RAM):** `{format_bytes(bot_ram_rss)}` ({bot_ram_percent:.2f}% от ПК)\n"
                f"**ЦП (CPU):** `{bot_cpu:.1f}%` `{make_bar(bot_cpu)}`\n"
                f"**Потоков Python:** `{threads_count}` • **Когов загружено:** `{len(self.bot.cogs)}`"
            ),
            inline=False,
        )

        embed.add_field(
            name="💻 Общая нагрузка машины (ПК / VPS)",
            value=(
                f"**Процессор:** `{sys_cpu:.1f}%` `{make_bar(sys_cpu)}`\n"
                f"**Память:** `{format_bytes(vm.used)} / {format_bytes(vm.total)}` (`{vm.percent}%`)\n"
                f"**Диск:** `{format_bytes(disk.used)} / {format_bytes(disk.total)}` (`{disk.percent}%`)"
            ),
            inline=False,
        )

        embed.add_field(
            name="🌐 Сеть и сессия",
            value=f"**Пинг Discord:** `{ping_ms} мс` • **Аптайм:** `{self._format_uptime()}`",
            inline=False,
        )

        embed.set_footer(text="Используй эти цифры, чтобы точно подобрать тариф VPS")
        return embed

    @app_commands.command(name="stats", description="Показать потребление ресурсов бота в реальном времени")
    @app_commands.checks.has_permissions(administrator=True)
    async def stats_slash(self, interaction: discord.Interaction):
        view = LiveMonitorView(self, interaction.user.id)
        await interaction.response.send_message(embed=self.build_embed(), view=view)

    @commands.command(name="stats", aliases=["res", "ram"])
    @commands.has_permissions(administrator=True)
    async def stats_prefix(self, ctx: commands.Context):
        view = LiveMonitorView(self, ctx.author.id)
        await ctx.send(embed=self.build_embed(), view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(MonitorCog(bot))
