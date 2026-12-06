import os
import asyncio
import discord
from discord.ext import commands
from dotenv import load_dotenv
from database import init_db

load_dotenv()


class MineWandBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.all()
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def setup_hook(self):
        # 1. Инициализируем базу данных SQLite
        await init_db()
        print("🗄️ База данных SQLite инициализирована.")

        # 2. Загружаем все модули из папки cogs
        if os.path.exists("./cogs"):
            for filename in sorted(os.listdir("./cogs")):
                if filename.endswith(".py") and not filename.startswith("_"):
                    await self.load_extension(f"cogs.{filename[:-3]}")
                    print(f"📦 Загружен модуль: {filename}")

        # 3. Синхронизируем слэш-команды
        await self.tree.sync()

    async def on_ready(self):
        activity = discord.Game(name="MineWand | Управление сервером")
        await self.change_presence(status=discord.Status.online, activity=activity)
        print(f"✅ Ядро запущено: {self.user} (ID: {self.user.id})")


async def main():
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        print("❌ Ошибка: токен DISCORD_TOKEN не найден в .env")
        return

    bot = MineWandBot()
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
