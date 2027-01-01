import os
import time
import asyncio
import psutil
import discord
from discord import app_commands
from discord.ext import commands
from utils.checks import is_boss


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
        self.cog.active_views.add(self)

    def stop_live(self):
        self.is_running = False
        if self.live_task and not self.live_task.done():
            self.live_task.cancel()
        self.live_task = None

    async def _loop_update(self, interaction: discord.Interaction):
        try:
            for _ in range(60):
                if not self.is_running:
                    break
                await asyncio.sleep(3)
                if not self.is_running:
                    break
                await interaction.edit_original_response(embed=self.cog.build_embed(), view=self)
        except asyncio.CancelledError:
            return
        except (discord.NotFound, discord.HTTPException):
            pass
        else:
            self.is_running = False
            self.toggle_btn.label = "▶️ Включить Live (3 сек)"
            self.toggle_btn.style = discord.ButtonStyle.success
            try:
                await interaction.edit_original_response(view=self)
            except (discord.NotFound, discord.HTTPException):
                pass
        finally:
            self.is_running = False
            self.live_task = None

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
            self.stop_live()
            button.label = "▶️ Включить Live (3 сек)"
            button.style = discord.ButtonStyle.success
            await interaction.response.edit_message(embed=self.cog.build_embed(), view=self)

    @discord.ui.button(label="🔄 Обновить сейчас", style=discord.ButtonStyle.secondary)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message("❌ Это не ваша панель мониторинга.", ephemeral=True)
        await interaction.response.edit_message(embed=self.cog.build_embed(), view=self)

    async def on_timeout(self):
        self.stop_live()
        self.cog.active_views.discard(self)


class MonitorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.process = psutil.Process(os.getpid())
        self.start_time = time.time()
        self.active_views: set[LiveMonitorView] = set()
        self.process.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)

    def cog_unload(self):
        for view in list(self.active_views):
            view.stop_live()
        self.active_views.clear()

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
        with self.process.oneshot():
            bot_ram_rss = self.process.memory_info().rss
            bot_ram_percent = self.process.memory_percent()
            cpu_count = psutil.cpu_count(logical=True) or 1
            bot_cpu = self.process.cpu_percent(interval=None) / cpu_count
            threads_count = self.process.num_threads()

        sys_cpu = psutil.cpu_percent(interval=None)
        vm = psutil.virtual_memory()
        try:
            disk = psutil.disk_usage(os.path.abspath(os.sep))
            disk_line = f"**Диск:** `{format_bytes(disk.used)} / {format_bytes(disk.total)}` (`{disk.percent}%`)"
        except Exception:
            disk_line = "**Диск:** недоступно"

        ping_ms = round(self.bot.latency * 1000)

        embed = discord.Embed(
            title="📊 Мониторинг ресурсов бота в реальном времени",
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name=f"🤖 Потребление самого бота (PID: {self.process.pid})",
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
                f"{disk_line}"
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
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def stats_slash(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message("❌ Доступно только руководству.", ephemeral=True)
        view = LiveMonitorView(self, interaction.user.id)
        await interaction.response.send_message(embed=self.build_embed(), view=view)

    @commands.command(name="stats", aliases=["res", "ram"])
    async def stats_prefix(self, ctx: commands.Context):
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Доступно только руководству.", delete_after=5)
        view = LiveMonitorView(self, ctx.author.id)
        await ctx.send(embed=self.build_embed(), view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(MonitorCog(bot))
