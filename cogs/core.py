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

    @commands.command(name="reload")
    async def reload_cog(self, ctx: commands.Context, module: str):
        """Перезагружает модуль без выключения бота (например: !reload voice)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        try:
            await self.bot.reload_extension(f"cogs.{module}")
            await ctx.send(f"🔄 Модуль `cogs.{module}` успешно перезагружен!")
        except Exception as e:
            await ctx.send(f"❌ Ошибка перезагрузки `cogs.{module}`:\n```py\n{e}\n```")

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
