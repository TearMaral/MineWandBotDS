import os
import sys
import discord
from discord.ext import commands
from utils.checks import is_boss


class CoreCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.command(name="ping")
    async def ping(self, ctx: commands.Context):
        """Проверка отклика бота."""
        latency = round(self.bot.latency * 1000)
        await ctx.send(f"🏓 Понг! Задержка: **{latency} мс**")

    @commands.command(name="reload", aliases=["load"])
    async def reload_cog(self, ctx: commands.Context, module: str = "all"):
        """Загружает новый модуль или перезагружает уже существующий (!reload voice или !reload all)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        if module.lower() == "all":
            loaded, reloaded, errors = [], [], []
            for filename in sorted(os.listdir("./cogs")):
                if filename.endswith(".py") and not filename.startswith("_"):
                    ext = f"cogs.{filename[:-3]}"
                    try:
                        if ext in self.bot.extensions:
                            await self.bot.reload_extension(ext)
                            reloaded.append(filename[:-3])
                        else:
                            await self.bot.load_extension(ext)
                            loaded.append(filename[:-3])
                    except Exception as e:
                        errors.append(f"`{filename[:-3]}`: {e}")

            await self.bot.tree.sync()
            msg = []
            if loaded:
                msg.append(f"📦 Загружены новые: **{', '.join(loaded)}**")
            if reloaded:
                msg.append(f"🔄 Перезагружены: **{', '.join(reloaded)}**")
            if errors:
                msg.append("❌ Ошибки:\n" + "\n".join(errors))
            return await ctx.send("\n".join(msg) or "⚠️ Модули не найдены.")

        ext = f"cogs.{module}"
        try:
            if ext in self.bot.extensions:
                await self.bot.reload_extension(ext)
                action = "перезагружен"
            else:
                await self.bot.load_extension(ext)
                action = "загружен"
            await self.bot.tree.sync()
            await ctx.send(f"✅ Модуль `{ext}` успешно **{action}**!")
        except Exception as e:
            await ctx.send(f"❌ Ошибка при работе с `{ext}`:\n```py\n{e}\n```")

    @commands.command(name="restart")
    async def restart_bot(self, ctx: commands.Context):
        """Полный перезапуск процесса бота (обновляет config.py, database.py, main.py)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        await ctx.send("🔄 Перезапускаю бота...")
        await self.bot.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)

    @commands.command(name="stop", aliases=["shutdown", "стоп"])
    async def stop_bot(self, ctx: commands.Context):
        """Полностью останавливает работу бота (только для руководства)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        await ctx.send("🛑 Останавливаю бота...")
        await self.bot.close()


    @commands.command(name="sync")
    async def sync_tree(self, ctx: commands.Context):
        """Принудительно обновляет слэш-команды (/) на сервере."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        synced = await self.bot.tree.sync()
        await ctx.send(f"✅ Синхронизировано слэш-команд: **{len(synced)}**")

    @commands.Cog.listener()
    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("❌ У вас нет прав для выполнения этой команды.", delete_after=5)
        elif isinstance(error, commands.MissingRequiredArgument):
            await ctx.send("⚠️ Не указан обязательный аргумент команды.", delete_after=5)
        else:
            print(f"[Ошибка команды {ctx.command}]: {error}")


async def setup(bot: commands.Bot):
    await bot.add_cog(CoreCog(bot))
