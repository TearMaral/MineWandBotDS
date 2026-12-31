from __future__ import annotations

import asyncio
import hmac
import json
import os
import time
import uuid
from typing import Any

import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands


class MCBridgeCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.host = "0.0.0.0"
        self.port = 8090
        self.token = ""
        self.runner: web.AppRunner | None = None
        self.ws: web.WebSocketResponse | None = None
        self.last_status: dict[str, Any] = {}
        self.last_seen: float = 0.0
        self.pending: dict[str, asyncio.Future[dict[str, Any] | None]] = {}

    async def cog_load(self) -> None:
        self.host = (os.getenv("MC_BRIDGE_HOST") or "0.0.0.0").strip()
        self.token = (os.getenv("MC_BRIDGE_TOKEN") or "").strip()

        raw_port = (os.getenv("MC_BRIDGE_PORT") or "8090").strip()
        try:
            self.port = int(raw_port)
        except ValueError:
            print(f"[MCBridge] ⚠️ Некорректный MC_BRIDGE_PORT={raw_port!r}, использую 8090.")
            self.port = 8090

        if not self.token:
            print("[MCBridge] ⚠️ MC_BRIDGE_TOKEN не задан в .env — сервер моста не запущен.")
            return
        await self._start_server()

    async def cog_unload(self) -> None:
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
        if auth.startswith("Bearer "):
            provided = auth[7:].strip()
        else:
            provided = request.headers.get("X-Bridge-Token", "").strip()
        if not provided or not self.token:
            return False
        return hmac.compare_digest(
            provided.encode("utf-8"),
            self.token.encode("utf-8"),
        )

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
                if not isinstance(data, dict):
                    continue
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

    @app_commands.command(name="mc_status", description="Показать статус Minecraft-сервера через мост")
    async def mc_status(self, interaction: discord.Interaction) -> None:
        connected = self.ws is not None and not self.ws.closed
        if not connected:
            await interaction.response.send_message(
                "🔴 Minecraft-сервер сейчас не подключён к мосту.", ephemeral=True
            )
            return
        if not self.last_status:
            await interaction.response.send_message(
                "⏳ Minecraft-сервер подключён, ожидаю первый пакет статуса...", ephemeral=True
            )
            return

        online = self.last_status.get("online", 0)
        max_players = self.last_status.get("max_players", 0)
        tps = self.last_status.get("tps", "—")
        raw_players = self.last_status.get("players", [])
        players = [str(p) for p in raw_players] if isinstance(raw_players, list) else []
        age = max(0, int(time.time() - self.last_seen))

        players_text = ", ".join(players[:30]) if players else "никого нет"
        if len(players) > 30:
            players_text += f" … и ещё {len(players) - 30}"
        if len(players_text) > 1000:
            players_text = players_text[:997] + "…"

        is_fresh = age <= 60
        embed = discord.Embed(
            title="🟢 Minecraft-сервер онлайн" if is_fresh else "🟡 Статус Minecraft-сервера устарел",
            color=discord.Color.green() if is_fresh else discord.Color.orange(),
        )
        embed.add_field(name="Онлайн", value=f"{online} / {max_players}", inline=True)
        embed.add_field(name="TPS", value=str(tps), inline=True)
        embed.add_field(name="Обновлено", value=f"{age} сек. назад", inline=True)
        embed.add_field(name="Игроки", value=players_text, inline=False)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MCBridgeCog(bot))
