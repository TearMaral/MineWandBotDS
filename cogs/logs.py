import asyncio
import discord
from discord.ext import commands
import config


class LogsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _get_log_channel(self, guild: discord.Guild | None) -> discord.TextChannel | None:
        if not guild:
            return None
        channel = guild.get_channel(config.CH_LOGS)
        return channel if isinstance(channel, discord.TextChannel) else None

    async def _find_audit_executor(
        self,
        guild: discord.Guild,
        action: discord.AuditLogAction,
        target_id: int,
    ) -> tuple[discord.abc.User | None, str | None]:
        """Пытается найти модератора и причину действия в журнале аудита за последние 5 секунд."""
        try:
            async for entry in guild.audit_logs(limit=5, action=action):
                if entry.target and getattr(entry.target, "id", None) == target_id:
                    diff = (discord.utils.utcnow() - entry.created_at).total_seconds()
                    if diff < 6:
                        return entry.user, entry.reason
        except discord.Forbidden:
            pass
        return None, None

    # --- 1. УДАЛЕНИЕ И РЕДАКТИРОВАНИЕ СООБЩЕНИЙ ---

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if not message.guild or message.author.bot:
            return
        if message.channel.id == config.CH_LOGS:
            return
        # Игнорируем системные команды самого бота (они удаляются автоматически)
        if message.content and message.content.startswith(("!верификация", "!войспанель", "!тикеты", "!анкеты", "!задачи")):
            return

        log_ch = self._get_log_channel(message.guild)
        if not log_ch:
            return

        content = message.content.strip() if message.content else "*[Без текста]*"
        if len(content) > 1000:
            content = content[:1000] + "..."

        embed = discord.Embed(
            title="🗑️ Сообщение удалено",
            description=(
                f"**Автор:** {message.author.mention} (`{message.author}` / `{message.author.id}`)\n"
                f"**Канал:** {message.channel.mention}"
            ),
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Содержимое", value=content, inline=False)

        if message.attachments:
            files_list = "\n".join(f"• [{a.filename}]({a.url})" for a in message.attachments)
            embed.add_field(name="Вложения", value=files_list[:1024], inline=False)

        embed.set_footer(text=f"ID сообщения: {message.id}")
        await log_ch.send(embed=embed)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        if not before.guild or before.author.bot:
            return
        if before.channel.id == config.CH_LOGS:
            return
        if before.content == after.content:
            return

        log_ch = self._get_log_channel(before.guild)
        if not log_ch:
            return

        old_text = (before.content or "*[Пусто]*")[:1000]
        new_text = (after.content or "*[Пусто]*")[:1000]

        embed = discord.Embed(
            title="✏️ Сообщение отредактировано",
            description=(
                f"**Автор:** {before.author.mention} (`{before.author.id}`)\n"
                f"**Канал:** {before.channel.mention} • [Перейти к сообщению]({after.jump_url})"
            ),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Было", value=old_text, inline=False)
        embed.add_field(name="Стало", value=new_text, inline=False)
        await log_ch.send(embed=embed)

    # --- 2. ВХОД И ВЫХОД УЧАСТНИКОВ ---

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        log_ch = self._get_log_channel(member.guild)
        if not log_ch:
            return

        embed = discord.Embed(
            title="📥 Участник присоединился к серверу",
            description=(
                f"**Пользователь:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Аккаунт создан:** {discord.utils.format_dt(member.created_at, style='f')} "
                f"({discord.utils.format_dt(member.created_at, style='R')})\n"
                f"**Всего участников:** `{member.guild.member_count}`"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        await log_ch.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        log_ch = self._get_log_channel(member.guild)
        if not log_ch:
            return

        await asyncio.sleep(1)
        executor, reason = await self._find_audit_executor(member.guild, discord.AuditLogAction.kick, member.id)

        if executor:
            title = "👢 Участник кикнут с сервера"
            color = discord.Color.dark_orange()
            extra = f"\n**Кикнул:** {executor.mention}\n**Причина:** {reason or 'Не указана'}"
        else:
            title = "📤 Участник покинул сервер"
            color = discord.Color.light_grey()
            extra = ""

        roles = [r.mention for r in member.roles if r != member.guild.default_role]
        roles_str = ", ".join(roles) if roles else "Нет ролей"

        embed = discord.Embed(
            title=title,
            description=(
                f"**Пользователь:** {member.mention} (`{member}` / `{member.id}`){extra}\n"
                f"**Роли:** {roles_str[:800]}"
            ),
            color=color,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        await log_ch.send(embed=embed)

    # --- 3. ИЗМЕНЕНИЕ РОЛЕЙ, НИКНЕЙМА И ТАЙМ-АУТЫ ---

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        log_ch = self._get_log_channel(after.guild)
        if not log_ch:
            return

        # А) Смена серверного никнейма
        if before.nick != after.nick:
            embed = discord.Embed(
                title="🏷️ Изменён никнейм",
                description=f"**Участник:** {after.mention} (`{after.id}`)",
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            embed.add_field(name="Старый ник", value=before.nick or before.name, inline=True)
            embed.add_field(name="Новый ник", value=after.nick or after.name, inline=True)
            await log_ch.send(embed=embed)

        # Б) Выдача или снятие ролей
        if before.roles != after.roles:
            added = [r for r in after.roles if r not in before.roles]
            removed = [r for r in before.roles if r not in after.roles]
            if added or removed:
                await asyncio.sleep(0.5)
                executor, _ = await self._find_audit_executor(
                    after.guild, discord.AuditLogAction.member_role_update, after.id
                )
                desc = f"**Участник:** {after.mention} (`{after.id}`)"
                if executor:
                    desc += f"\n**Изменил:** {executor.mention}"

                embed = discord.Embed(
                    title="🎭 Обновлены роли участника",
                    description=desc,
                    color=discord.Color.blurple(),
                    timestamp=discord.utils.utcnow(),
                )
                if added:
                    embed.add_field(name="➕ Выданы", value=", ".join(r.mention for r in added), inline=False)
                if removed:
                    embed.add_field(name="➖ Сняты", value=", ".join(r.mention for r in removed), inline=False)
                await log_ch.send(embed=embed)

        # В) Тайм-аут (Мут)
        if before.timed_out_until != after.timed_out_until:
            await asyncio.sleep(0.5)
            executor, reason = await self._find_audit_executor(
                after.guild, discord.AuditLogAction.member_update, after.id
            )
            if after.timed_out_until is not None:
                embed = discord.Embed(
                    title="🔇 Выдан тайм-аут (Мут)",
                    description=(
                        f"**Нарушитель:** {after.mention} (`{after.id}`)\n"
                        f"**Истекает:** {discord.utils.format_dt(after.timed_out_until, style='R')}\n"
                        f"**Модератор:** {executor.mention if executor else 'Неизвестно'}\n"
                        f"**Причина:** {reason or 'Не указана'}"
                    ),
                    color=discord.Color.orange(),
                    timestamp=discord.utils.utcnow(),
                )
            else:
                embed = discord.Embed(
                    title="🔊 Снят тайм-аут (Размут)",
                    description=(
                        f"**Участник:** {after.mention} (`{after.id}`)\n"
                        f"**Модератор:** {executor.mention if executor else 'Система / Истёк срок'}"
                    ),
                    color=discord.Color.green(),
                    timestamp=discord.utils.utcnow(),
                )
            await log_ch.send(embed=embed)

    # --- 4. БАНЫ И РАЗБАНЫ ---

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User | discord.Member):
        log_ch = self._get_log_channel(guild)
        if not log_ch:
            return

        await asyncio.sleep(1)
        executor, reason = await self._find_audit_executor(guild, discord.AuditLogAction.ban, user.id)

        embed = discord.Embed(
            title="🔨 Участник заблокирован (Бан)",
            description=(
                f"**Пользователь:** {user.mention} (`{user}` / `{user.id}`)\n"
                f"**Заблокировал:** {executor.mention if executor else 'Неизвестно'}\n"
                f"**Причина:** {reason or 'Не указана'}"
            ),
            color=discord.Color.dark_red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=user.display_avatar.url)
        await log_ch.send(embed=embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        log_ch = self._get_log_channel(guild)
        if not log_ch:
            return

        await asyncio.sleep(1)
        executor, _ = await self._find_audit_executor(guild, discord.AuditLogAction.unban, user.id)

        embed = discord.Embed(
            title="🕊️ Участник разблокирован",
            description=(
                f"**Пользователь:** {user.mention} (`{user}` / `{user.id}`)\n"
                f"**Разблокировал:** {executor.mention if executor else 'Неизвестно'}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        await log_ch.send(embed=embed)

    # --- 5. ГОЛОСОВЫЕ КАНАЛЫ ---

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.bot or before.channel == after.channel:
            return

        log_ch = self._get_log_channel(member.guild)
        if not log_ch:
            return

        if before.channel is None and after.channel is not None:
            text = f"🔊 {member.mention} зашёл в голосовой канал {after.channel.mention}"
            color = discord.Color.green()
        elif before.channel is not None and after.channel is None:
            text = f"🔇 {member.mention} вышел из голосового канала {before.channel.mention}"
            color = discord.Color.light_grey()
        else:
            text = f"🔁 {member.mention} перешёл из {before.channel.mention} в {after.channel.mention}"
            color = discord.Color.blurple()

        embed = discord.Embed(description=text, color=color, timestamp=discord.utils.utcnow())
        embed.set_footer(text=f"ID: {member.id}")
        await log_ch.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LogsCog(bot))
