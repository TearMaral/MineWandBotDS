from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands, tasks
from utils.checks import get_mc_admin_ids

logger = logging.getLogger(__name__)
LIVE_STATE_FILE = Path("mc_live_state.json")


class MCBridgeCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.host = "0.0.0.0"
        self.port = 8090
        self.token = ""
        self.admin_ids: set[int] = set()
        self.control_channel_id: int = 0

        self.runner: web.AppRunner | None = None
        self.ws: web.WebSocketResponse | None = None
        self.last_status: dict[str, Any] = {}
        self.last_seen: float = 0.0
        self.pending: dict[str, asyncio.Future[dict[str, Any] | None]] = {}

        self.live_channel_id: int = 0
        self.live_message_id: int = 0
        self._load_live_state()

    def _load_live_state(self) -> None:
        if not LIVE_STATE_FILE.exists():
            return
        try:
            data = json.loads(LIVE_STATE_FILE.read_text(encoding="utf-8"))
            self.live_channel_id = int(data.get("channel_id", 0))
            self.live_message_id = int(data.get("message_id", 0))
        except Exception:
            logger.warning("Failed to read mc_live_state.json", exc_info=True)

    def _save_live_state(self) -> None:
        LIVE_STATE_FILE.write_text(
            json.dumps(
                {
                    "channel_id": self.live_channel_id,
                    "message_id": self.live_message_id,
                }
            ),
            encoding="utf-8",
        )

    async def cog_load(self) -> None:
        self.host = (os.getenv("MC_BRIDGE_HOST") or "0.0.0.0").strip()
        self.token = (os.getenv("MC_BRIDGE_TOKEN") or "").strip()

        raw_port = (os.getenv("MC_BRIDGE_PORT") or "8090").strip()
        try:
            self.port = int(raw_port)
        except ValueError:
            self.port = 8090

        # Жёсткая привязка к пользователям и каналу из .env
        self.admin_ids = get_mc_admin_ids()
        raw_ch = os.getenv("MC_CONTROL_CHANNEL_ID", "0").strip()
        self.control_channel_id = int(raw_ch) if raw_ch.isdigit() else 0

        if not self.token:
            print("[MCBridge] ⚠️ MC_BRIDGE_TOKEN не задан в .env — сервер моста не запущен.")
            return
        await self._start_server()
        self.live_updater.start()

    async def cog_unload(self) -> None:
        self.live_updater.cancel()
        ws = self.ws
        self.ws = None
        self._resolve_all_pending_none()
        if ws is not None and not ws.closed:
            await ws.close(code=1001, message=b"Bot shutting down")
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    def _resolve_all_pending_none(self) -> None:
        for fut in self.pending.values():
            if not fut.done():
                fut.set_result(None)
        self.pending.clear()

    async def _start_server(self) -> None:
        app = web.Application()
        app.router.add_get("/ws", self._handle_ws)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host=self.host, port=self.port)
        try:
            await site.start()
            print(f"[MCBridge] 🌐 WebSocket-мост запущен на {self.host}:{self.port} (/ws)")
        except OSError as exc:
            print(f"[MCBridge] ❌ Не удалось открыть порт {self.port}: {exc}")
            await self.runner.cleanup()
            self.runner = None

    def _is_authorized(self, request: web.Request) -> bool:
        auth = request.headers.get("Authorization", "")
        provided = auth[7:].strip() if auth.startswith("Bearer ") else request.headers.get("X-Bridge-Token", "").strip()
        if not provided or not self.token:
            return False
        return hmac.compare_digest(provided.encode("utf-8"), self.token.encode("utf-8"))

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        if not self._is_authorized(request):
            raise web.HTTPUnauthorized(text="Invalid bridge token")

        ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=1024 * 1024)
        await ws.prepare(request)

        old_ws = self.ws
        self.ws = ws
        if old_ws is not None:
            self._resolve_all_pending_none()
            if not old_ws.closed:
                await old_ws.close(code=1000, message=b"Replaced by new connection")

        print("[MCBridge] ✅ Minecraft-сервер подключился.")

        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if isinstance(data, dict):
                    await self._handle_message(data)
        finally:
            if self.ws is ws:
                self.ws = None
                self._resolve_all_pending_none()
            print("[MCBridge] 🔌 Minecraft-сервер отключился.")

        return ws

    async def _handle_message(self, data: dict[str, Any]) -> None:
        msg_type = data.get("type")
        if msg_type == "status":
            self.last_status = data
            self.last_seen = time.time()
        elif msg_type == "response":
            req_id = data.get("request_id")
            if isinstance(req_id, str) and req_id in self.pending:
                fut = self.pending.pop(req_id)
                if not fut.done():
                    fut.set_result(data)

    async def send_action(
        self, action: str, payload: dict[str, Any] | None = None, timeout: float = 5.0
    ) -> dict[str, Any] | None:
        ws = self.ws
        if ws is None or ws.closed:
            return None

        req_id = uuid.uuid4().hex
        body = {"action": action, "request_id": req_id, **(payload or {})}
        fut: asyncio.Future[dict[str, Any] | None] = asyncio.get_running_loop().create_future()
        self.pending[req_id] = fut
        try:
            await ws.send_json(body)
            return await asyncio.wait_for(fut, timeout=timeout)
        except (asyncio.TimeoutError, ConnectionError, RuntimeError, OSError):
            return None
        finally:
            self.pending.pop(req_id, None)

    def _check_access(self, interaction: discord.Interaction) -> str | None:
        if self.admin_ids and interaction.user.id not in self.admin_ids:
            return "⛔ У тебя нет доступа к управлению сервером."
        if self.control_channel_id and interaction.channel_id != self.control_channel_id:
            return f"⛔ Команды управления разрешены только в <#{self.control_channel_id}>."
        if not self.admin_ids:
            return "⚠️ В `.env` не задан `MC_ADMIN_IDS` — управление заблокировано для безопасности."
        return None

    def _build_status_embed(self) -> discord.Embed:
        connected = self.ws is not None and not self.ws.closed
        if not connected or not self.last_status:
            return discord.Embed(
                title="🔴 Minecraft-сервер оффлайн",
                description="Нет активного подключения к мосту.",
                color=discord.Color.red(),
            )

        online = self.last_status.get("online", 0)
        max_players = self.last_status.get("max_players", 0)
        tps = self.last_status.get("tps", "—")
        age = max(0, int(time.time() - self.last_seen))
        raw_players = self.last_status.get("players", [])

        is_fresh = age <= 60
        embed = discord.Embed(
            title="🟢 MineWand — онлайн" if is_fresh else "🟡 MineWand — статус устарел",
            color=discord.Color.green() if is_fresh else discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Онлайн", value=f"**{online} / {max_players}**", inline=True)
        embed.add_field(name="TPS", value=f"**{tps}**", inline=True)
        embed.add_field(name="Обновлено", value=f"{age} сек. назад", inline=True)

        lines: list[str] = []
        first_uuid: str | None = None
        if isinstance(raw_players, list):
            for p in raw_players[:25]:
                if isinstance(p, dict):
                    name = str(p.get("name", "?"))
                    p_uuid = str(p.get("uuid", "")).strip()
                    prefix = str(p.get("prefix", "")).strip()
                    group = str(p.get("group", "")).strip()
                    if not first_uuid and p_uuid:
                        first_uuid = p_uuid
                    rank = prefix or (f"[{group}]" if group and group != "default" else "")
                    head_link = f"[👤](https://mc-heads.net/avatar/{p_uuid}/64)" if p_uuid else "👤"
                    lines.append(f"{head_link} `{rank}` **{name}**" if rank else f"{head_link} **{name}**")
                else:
                    lines.append(f"👤 **{p}**")

        if lines:
            embed.add_field(
                name=f"Игроки ({len(lines)})",
                value="\n".join(lines)[:1024],
                inline=False,
            )
            if first_uuid:
                embed.set_thumbnail(url=f"https://mc-heads.net/avatar/{first_uuid}/64")
        else:
            embed.add_field(name="Игроки", value="*Никого нет*", inline=False)

        embed.set_footer(text="Live-статус обновляется каждые 15 сек.")
        return embed

    @tasks.loop(seconds=15)
    async def live_updater(self) -> None:
        if not self.live_channel_id or not self.live_message_id:
            return
        channel = self.bot.get_channel(self.live_channel_id)
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return
        try:
            msg = await channel.fetch_message(self.live_message_id)
            await msg.edit(embed=self._build_status_embed())
        except discord.NotFound:
            self.live_message_id = 0
            self._save_live_state()
        except Exception:
            logger.warning("Failed to update MC live status message", exc_info=True)

    @live_updater.before_loop
    async def _before_live(self) -> None:
        await self.bot.wait_until_ready()

    # --- Команды ---
    @app_commands.command(name="mc_status", description="Показать текущий статус Minecraft-сервера")
    async def mc_status(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(embed=self._build_status_embed())

    @app_commands.command(name="mc_live_setup", description="Создать live-сообщение статуса в этом канале")
    @app_commands.default_permissions(administrator=True)
    async def mc_live_setup(self, interaction: discord.Interaction) -> None:
        err = self._check_access(interaction)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.send_message("✅ Live-статус создан.", ephemeral=True)
        msg = await interaction.channel.send(embed=self._build_status_embed())
        self.live_channel_id = interaction.channel_id
        self.live_message_id = msg.id
        self._save_live_state()

    @app_commands.command(name="mc_techon", description="Включить тех. работы на сервере (/techon)")
    @app_commands.default_permissions(administrator=True)
    async def mc_techon(self, interaction: discord.Interaction) -> None:
        await self._exec_remote_cmd(interaction, "techon")

    @app_commands.command(name="mc_techoff", description="Выключить тех. работы на сервере (/techoff)")
    @app_commands.default_permissions(administrator=True)
    async def mc_techoff(self, interaction: discord.Interaction) -> None:
        await self._exec_remote_cmd(interaction, "techoff")

    @app_commands.command(name="mc_restart", description="Перезагрузить Minecraft-сервер")
    @app_commands.default_permissions(administrator=True)
    async def mc_restart(self, interaction: discord.Interaction) -> None:
        err = self._check_access(interaction)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        reply = await self.send_action("restart", timeout=8.0)
        if not reply:
            await interaction.followup.send("❌ Сервер не ответил (возможно, оффлайн).", ephemeral=True)
            return
        icon = "✅" if reply.get("ok") else "❌"
        await interaction.followup.send(f"{icon} {reply.get('message', '')}", ephemeral=True)

    @app_commands.command(name="mc_cmd", description="Выполнить разрешённую команду в консоли сервера")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(command="Команда без слэша, например: techon")
    async def mc_cmd(self, interaction: discord.Interaction, command: str) -> None:
        await self._exec_remote_cmd(interaction, command)

    async def _exec_remote_cmd(self, interaction: discord.Interaction, command: str) -> None:
        err = self._check_access(interaction)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        reply = await self.send_action("command", {"command": command}, timeout=8.0)
        if not reply:
            await interaction.followup.send("❌ Сервер не ответил (возможно, оффлайн).", ephemeral=True)
            return
        icon = "✅" if reply.get("ok") else "❌"
        await interaction.followup.send(f"{icon} {reply.get('message', '')}", ephemeral=True)

    @app_commands.command(name="mc_reload", description="Перезагрузить конфиг плагина и права моста без рестарта")
    @app_commands.default_permissions(administrator=True)
    async def mc_reload(self, interaction: discord.Interaction) -> None:
        err = self._check_access(interaction)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)

        # Перечитываем списки доступа на стороне бота (если менял .env)
        raw_admins = os.getenv("MC_ADMIN_IDS", "")
        self.admin_ids = {
            int(x.strip()) for x in raw_admins.split(",") if x.strip().isdigit()
        }
        raw_ch = os.getenv("MC_CONTROL_CHANNEL_ID", "0").strip()
        self.control_channel_id = int(raw_ch) if raw_ch.isdigit() else 0

        reply = await self.send_action("reload", timeout=6.0)
        if not reply:
            await interaction.followup.send("⚠️ Права бота обновлены, но сервер не ответил (возможно, оффлайн).", ephemeral=True)
            return
        icon = "✅" if reply.get("ok") else "❌"
        await interaction.followup.send(f"{icon} {reply.get('message', '')}", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MCBridgeCog(bot))
