import os
import traceback
import asyncio
import discord
from discord.ext import commands
from dotenv import load_dotenv
from database import close_db, init_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
COGS_DIR = os.path.join(BASE_DIR, "cogs")
load_dotenv(os.path.join(BASE_DIR, ".env"))


class MineWandBot(commands.Bot):
    def __init__(self):
        # Включаем только реально используемые интенты (presences не используется).
        intents = discord.Intents.all()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def setup_hook(self):
        # 1. Инициализируем базу данных SQLite
        await init_db()
        print("🗄️ База данных SQLite инициализирована.")
        from utils.settings import settings

        await settings.init()
        print("⚙️ Настройки серверов SQLite загружены.")

        # 2. Загружаем все модули из папки cogs (падение одного не валит всё ядро)
        if os.path.isdir(COGS_DIR):
            for filename in sorted(os.listdir(COGS_DIR)):
                if filename.endswith(".py") and not filename.startswith("_"):
                    ext = f"cogs.{filename[:-3]}"
                    try:
                        await self.load_extension(ext)
                        print(f"📦 Загружен модуль: {filename}")
                    except Exception:
                        print(f"❌ Ошибка загрузки модуля {filename}:")
                        traceback.print_exc()

        # 3. Синхронизируем слэш-команды
        try:
            synced = await self.tree.sync()
            print(f"🔁 Синхронизировано слэш-команд: {len(synced)}")
        except Exception:
            print("❌ Ошибка синхронизации слэш-команд:")
            traceback.print_exc()

    async def close(self):
        await close_db()
        await super().close()

    async def on_ready(self):
        activity = discord.Game(name="Играет на сервере MineWand")
        await self.change_presence(status=discord.Status.online, activity=activity)
        if self.user:
            print(f"✅ Бот запущен: {self.user} (ID: {self.user.id})")


async def main():
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        print("❌ Ошибка: токен DISCORD_TOKEN не найден в .env")
        return

    bot = MineWandBot()
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
