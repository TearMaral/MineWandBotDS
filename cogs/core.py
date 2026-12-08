import os
import sys
import time
import importlib
import discord
from discord.ext import commands
import config
from utils.checks import is_boss


class CoreCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.boot_time = time.time()

    async def _send_sys_log(self, guild: discord.Guild | None, title: str, description: str, color: discord.Color):
        if not guild:
            return
        logs_id = getattr(config, "CH_LOGS", 0)
        if not logs_id:
            return
        log_ch = guild.get_channel(logs_id)
        if isinstance(log_ch, discord.TextChannel):
            try:
                embed = discord.Embed(
                    title=title,
                    description=description,
                    color=color,
                    timestamp=discord.utils.utcnow(),
                )
                await log_ch.send(embed=embed)
            except discord.Forbidden:
                pass

    def _format_uptime(self) -> str:
        seconds = int(time.time() - self.boot_time)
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

    # --- !PING ---

    @commands.command(name="ping", aliases=["пинг"])
    async def ping(self, ctx: commands.Context):
        """Проверка отклика и аптайма бота."""
        latency = round(self.bot.latency * 1000)
        embed = discord.Embed(
            title="🏓 Бот в сети и работает исправно",
            description=(
                f"**Задержка API:** `{latency} мс`\n"
                f"**Аптайм сессии:** `{self._format_uptime()}`\n"
                f"**Активных модулей:** `{len(self.bot.extensions)}`"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # --- !COGS ---

    @commands.command(name="cogs", aliases=["modules", "модули"])
    async def list_cogs(self, ctx: commands.Context):
        """Показывает список всех загруженных и доступных модулей."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для просмотра системных модулей.", delete_after=5)

        loaded_exts = set(self.bot.extensions.keys())
        all_files = sorted(
            f[:-3] for f in os.listdir("./cogs") if f.endswith(".py") and not f.startswith("_")
        )

        lines = []
        for mod in all_files:
            ext = f"cogs.{mod}"
            if ext in loaded_exts:
                lines.append(f"🟢 `{mod}.py` — **активен**")
            else:
                lines.append(f"🔴 `{mod}.py` — **отключён**")

        embed = discord.Embed(
            title="📦 Состояние модулей MineWand",
            description="\n".join(lines) or "Модули не найдены.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Используйте !reload <имя> или !unload <имя> для управления")
        await ctx.send(embed=embed)

    # --- !RELOAD / !LOAD ---

    @commands.command(name="reload", aliases=["load", "перезагрузить"])
    async def reload_cog(self, ctx: commands.Context, module: str = "all"):
        """Загружает новый модуль или перезагружает существующий (!reload tickets или !reload all)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для управления модулями.", delete_after=5)

        # Обновляем config.py в памяти перед перезагрузкой когов
        try:
            importlib.reload(config)
        except Exception as cfg_err:
            return await ctx.send(f"❌ Ошибка синтаксиса в `config.py`:\n```py\n{cfg_err}\n```")

        if module.lower() == "all":
            loaded, reloaded, errors = [], [], []
            for filename in sorted(os.listdir("./cogs")):
                if filename.endswith(".py") and not filename.startswith("_"):
                    mod_name = filename[:-3]
                    ext = f"cogs.{mod_name}"
                    try:
                        if ext in self.bot.extensions:
                            await self.bot.reload_extension(ext)
                            reloaded.append(f"`{mod_name}`")
                        else:
                            await self.bot.load_extension(ext)
                            loaded.append(f"`{mod_name}`")
                    except Exception as e:
                        errors.append(f"• `{mod_name}`: `{e}`")

            if ctx.guild:
                self.bot.tree.copy_global_to(guild=ctx.guild)
                await self.bot.tree.sync(guild=ctx.guild)

            desc_parts = ["✅ **Конфигурация `config.py` и модули успешно обновлены!**\n"]
            if loaded:
                desc_parts.append(f"📦 **Загружены новые ({len(loaded)}):** {', '.join(loaded)}")
            if reloaded:
                desc_parts.append(f"🔄 **Перезагружены ({len(reloaded)}):** {', '.join(reloaded)}")
            if errors:
                desc_parts.append("\n❌ **Ошибки при загрузке:**\n" + "\n".join(errors))

            color = discord.Color.orange() if errors else discord.Color.green()
            embed = discord.Embed(
                title="⚙️ Массовое обновление модулей завершено",
                description="\n".join(desc_parts),
                color=color,
            )
            await ctx.send(embed=embed)
            await self._send_sys_log(
                ctx.guild,
                "🔄 Перезагрузка всех модулей",
                f"**Выполнил:** {ctx.author.mention}\n**Перезагружено:** {len(reloaded)} • **Загружено новых:** {len(loaded)}",
                color,
            )
            return

        clean_name = module.removesuffix(".py").removeprefix("cogs.")
        ext = f"cogs.{clean_name}"
        try:
            if ext in self.bot.extensions:
                await self.bot.reload_extension(ext)
                action = "перезагружен"
            else:
                await self.bot.load_extension(ext)
                action = "загружен"

            if ctx.guild:
                self.bot.tree.copy_global_to(guild=ctx.guild)
                await self.bot.tree.sync(guild=ctx.guild)

            embed = discord.Embed(
                title="✅ Операция выполнена успешно",
                description=f"Модуль `{ext}` успешно **{action}** и слэш-команды синхронизированы.",
                color=discord.Color.green(),
            )
            await ctx.send(embed=embed)
            await self._send_sys_log(
                ctx.guild,
                f"🔄 Модуль {action}",
                f"**Модуль:** `{ext}`\n**Выполнил:** {ctx.author.mention}",
                discord.Color.green(),
            )
        except Exception as e:
            await ctx.send(f"❌ Не удалось загрузить модуль `{ext}`:\n```py\n{e}\n```")

    # --- !UNLOAD ---

    @commands.command(name="unload", aliases=["выгрузить"])
    async def unload_cog(self, ctx: commands.Context, module: str):
        """Отключает указанный модуль (!unload github_feed)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для отключения модулей.", delete_after=5)

        clean_name = module.removesuffix(".py").removeprefix("cogs.")
        if clean_name == "core":
            return await ctx.send("⚠️ Нельзя выгрузить системный модуль `core`!", delete_after=5)

        ext = f"cogs.{clean_name}"
        if ext not in self.bot.extensions:
            return await ctx.send(f"ℹ️ Модуль `{ext}` сейчас не загружен.", delete_after=5)

        try:
            await self.bot.unload_extension(ext)
            embed = discord.Embed(
                title="✅ Модуль отключён",
                description=f"Модуль `{ext}` успешно **выгружен** из памяти бота.",
                color=discord.Color.green(),
            )
            await ctx.send(embed=embed)
            await self._send_sys_log(
                ctx.guild,
                "⏹️ Модуль выгружен",
                f"**Модуль:** `{ext}`\n**Выполнил:** {ctx.author.mention}",
                discord.Color.orange(),
            )
        except Exception as e:
            await ctx.send(f"❌ Ошибка при выгрузке `{ext}`:\n```py\n{e}\n```")

    # --- !SYNC ---

    @commands.command(name="sync", aliases=["синк"])
    async def sync_tree(self, ctx: commands.Context, scope: str = "guild"):
        """Синхронизирует слэш-команды (!sync — мгновенно для сервера, !sync global — глобально)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для синхронизации команд.", delete_after=5)

        status_msg = await ctx.send("⏳ Синхронизирую дерево слэш-команд...")
        try:
            if scope.lower() == "global":
                synced = await self.bot.tree.sync()
                mode_text = "глобально (для всех серверов)"
            elif ctx.guild:
                self.bot.tree.copy_global_to(guild=ctx.guild)
                synced = await self.bot.tree.sync(guild=ctx.guild)
                mode_text = f"для сервера **{ctx.guild.name}** (мгновенно)"
            else:
                synced = await self.bot.tree.sync()
                mode_text = "глобально"

            embed = discord.Embed(
                title="✅ Синхронизация завершена успешно",
                description=(
                    f"Обновлено слэш-команд: **{len(synced)}**\n"
                    f"Режим: {mode_text}\n\n"
                    f"*Если команды не обновились в интерфейсе, нажмите `Ctrl + R` в Discord.*"
                ),
                color=discord.Color.green(),
            )
            await status_msg.edit(content=None, embed=embed)
        except Exception as e:
            await status_msg.edit(content=f"❌ Ошибка синхронизации слэш-команд:\n```py\n{e}\n```")

    # --- !RESTART ---

    @commands.command(name="restart", aliases=["рестарт"])
    async def restart_bot(self, ctx: commands.Context):
        """Полный перезапуск процесса бота (обновляет config.py, database.py, main.py)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для перезапуска бота.", delete_after=5)

        embed = discord.Embed(
            title="🔄 Выполняется полный перезапуск бота...",
            description="Процесс Python перезагружается. Бот вернётся в сеть через пару секунд.",
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)
        await self._send_sys_log(
            ctx.guild,
            "🔄 Полный перезапуск бота",
            f"**Инициатор:** {ctx.author.mention}",
            discord.Color.orange(),
        )
        await self.bot.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    # --- !STOP ---

    @commands.command(name="stop", aliases=["shutdown", "стоп"])
    async def stop_bot(self, ctx: commands.Context):
        """Полностью останавливает работу бота (только для руководства)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав для остановки бота.", delete_after=5)

        embed = discord.Embed(
            title="🛑 Бот остановлен",
            description=f"Работа бота завершена по команде {ctx.author.mention}.",
            color=discord.Color.red(),
        )
        await ctx.send(embed=embed)
        await self._send_sys_log(
            ctx.guild,
            "🛑 Остановка бота",
            f"**Инициатор:** {ctx.author.mention}",
            discord.Color.red(),
        )
        await self.bot.close()

    # --- !ADMINHELP ---

    @commands.command(name="adminhelp", aliases=["syshelp", "команды"])
    async def admin_help(self, ctx: commands.Context):
        """Справка по системным !-командам управления ботом."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        embed = discord.Embed(
            title="🛠️ Системные команды управления ботом",
            description=(
                "`!ping` — проверить задержку и аптайм бота\n"
                "`!cogs` — список всех модулей и их статус\n"
                "`!reload [модуль|all]` — перезагрузить модуль (и `config.py`)\n"
                "`!unload <модуль>` — отключить указанный модуль\n"
                "`!sync [guild|global]` — синхронизировать слэш-команды\n"
                "`!restart` — полный перезапуск процесса бота\n"
                "`!stop` — выключить бота\n\n"
                "**Панели:**\n"
                "`/setup_applications` — панель набора в команду\n"
                "`!задачи` — панель постановки задач\n"
                "`!тикеты` — панель создания обращений"
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed)

    # --- ГЛОБАЛЬНЫЙ ОБРАБОТЧИК ОШИБОК !-КОМАНД ---

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ У вас нет прав для выполнения этой команды.", delete_after=6)
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(
                f"⚠️ Не указан обязательный аргумент: `{error.param.name}`.",
                delete_after=6,
            )
        elif isinstance(error, commands.BadArgument):
            await ctx.send("⚠️ Неверный тип аргумента. Проверьте правильность ввода.", delete_after=6)
        else:
            print(f"[Ошибка команды {ctx.command}]: {error}")
            await ctx.send(f"❌ Произошла ошибка при выполнении команды:\n```py\n{error}\n```")


async def setup(bot: commands.Bot):
    await bot.add_cog(CoreCog(bot))
