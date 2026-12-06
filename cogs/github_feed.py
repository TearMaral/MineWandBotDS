import os
import hmac
import hashlib
from aiohttp import web
import discord
from discord.ext import commands
import config


class GitHubFeedCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.runner: web.AppRunner | None = None
        self.port = int(os.getenv("GITHUB_WEBHOOK_PORT", 8080))
        self.secret = os.getenv("GITHUB_WEBHOOK_SECRET", "").encode("utf-8")

    async def cog_load(self):
        """Запускает встроенный HTTP-сервер при загрузке модуля."""
        app = web.Application()
        app.router.add_post("/github", self.handle_webhook)

        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host="0.0.0.0", port=self.port)
        await site.start()
        print(f"[GitHubFeed] Вебхук-сервер запущен на порту {self.port} (/github)")

    async def cog_unload(self):
        """Аккуратно останавливает HTTP-сервер при выгрузке или перезагрузке кога."""
        if self.runner:
            await self.runner.cleanup()
            print("[GitHubFeed] Вебхук-сервер остановлен.")

    def _verify_signature(self, payload_body: bytes, signature_header: str | None) -> bool:
        """Проверяет криптографическую подпись GitHub X-Hub-Signature-256."""
        if not self.secret:
            return True
        if not signature_header or not signature_header.startswith("sha256="):
            return False
        expected = "sha256=" + hmac.new(self.secret, payload_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature_header)

    def _get_target_channel(self) -> discord.TextChannel | None:
        channel_id = getattr(config, "CH_GITHUB_FEED", config.CH_CHAT_ADMINS)
        for guild in self.bot.guilds:
            ch = guild.get_channel(channel_id)
            if isinstance(ch, discord.TextChannel):
                return ch
        return None

    async def handle_webhook(self, request: web.Request) -> web.Response:
        raw_body = await request.read()
        signature = request.headers.get("X-Hub-Signature-256")

        if not self._verify_signature(raw_body, signature):
            return web.Response(status=401, text="Invalid signature")

        event_type = request.headers.get("X-GitHub-Event", "ping")
        try:
            data = await request.json()
        except Exception:
            return web.Response(status=400, text="Invalid JSON")

        if event_type == "ping":
            return web.Response(status=200, text="Pong! Webhook connected.")

        channel = self._get_target_channel()
        if not channel:
            return web.Response(status=200, text="Target channel not found")

        # 1. СОБЫТИЕ PUSH (НОВЫЕ КОММИТЫ)
        if event_type == "push":
            commits = data.get("commits", [])
            if not commits:
                return web.Response(status=200, text="No commits")

            repo = data.get("repository", {})
            repo_name = repo.get("full_name", "Repository")
            repo_url = repo.get("html_url", "")
            branch = data.get("ref", "").replace("refs/heads/", "")
            pusher = data.get("pusher", {}).get("name", "Unknown")
            compare_url = data.get("compare", repo_url)

            lines = []
            for c in commits[:10]:
                short_sha = c.get("id", "")[:7]
                c_url = c.get("url", repo_url)
                msg = c.get("message", "").splitlines()[0][:75]
                author = c.get("author", {}).get("name", pusher)
                lines.append(f"[`{short_sha}`]({c_url}) {msg} — *{author}*")

            if len(commits) > 10:
                lines.append(f"*...и ещё {len(commits) - 10} коммит(ов)*")

            embed = discord.Embed(
                title=f"📦 [{repo_name}:{branch}] Новые коммиты ({len(commits)})",
                url=compare_url,
                description="\n".join(lines),
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=f"Отправил: {pusher}")
            await channel.send(embed=embed)

        # 2. СОБЫТИЕ PULL REQUEST
        elif event_type == "pull_request":
            action = data.get("action")
            if action not in ("opened", "closed", "reopened"):
                return web.Response(status=200, text="Ignored PR action")

            pr = data.get("pull_request", {})
            repo_name = data.get("repository", {}).get("full_name", "Repository")
            pr_num = pr.get("number")
            pr_title = pr.get("title", "Без названия")
            pr_url = pr.get("html_url", "")
            user = pr.get("user", {}).get("login", "Unknown")
            merged = pr.get("merged", False)

            if action == "closed" and merged:
                status_text = "🟣 Pull Request влит в ветку (Merged)"
                color = discord.Color.purple()
            elif action == "closed":
                status_text = "🔴 Pull Request закрыт"
                color = discord.Color.red()
            else:
                status_text = "🟢 Новый Pull Request открыт"
                color = discord.Color.green()

            embed = discord.Embed(
                title=f"{status_text} #{pr_num}",
                url=pr_url,
                description=f"**Репозиторий:** `{repo_name}`\n**Название:** {pr_title}\n**Автор:** `{user}`",
                color=color,
                timestamp=discord.utils.utcnow(),
            )
            await channel.send(embed=embed)

        return web.Response(status=200, text="OK")


async def setup(bot: commands.Bot):
    await bot.add_cog(GitHubFeedCog(bot))
