import discord
from discord import app_commands
from discord.ext import commands
import config
from database import next_counter
from utils.checks import is_boss, is_staff


class ExampleCog(commands.Cog):
    """Шаблон модуля (Cog) для разработчиков MineWand.
    Файлы, начинающиеся с '_', не загружаются ботом автоматически.
    Чтобы создать новый модуль: скопируйте этот файл без '_' (например, cogs/tickets.py).
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # Пример слэш-команды (/)
    @app_commands.command(name="example", description="Тестовая команда-шаблон для разработчиков")
    async def example_slash(self, interaction: discord.Interaction):
        if not is_staff(interaction.user):
            return await interaction.response.send_message(
                "❌ Эта команда доступна только персоналу сервера.", ephemeral=True
            )

        count = await next_counter("example_usage")
        await interaction.response.send_message(
            f"✅ Шаблон работает! Команда вызвана **{count}** раз(а).", ephemeral=True
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ExampleCog(bot))
