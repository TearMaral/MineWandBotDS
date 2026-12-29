import aiosqlite
import discord
from discord.ext import commands
from utils.settings import settings
from database import DB_PATH
from utils.checks import is_boss
from cogs.permissions import resolve_role


# --- МОДАЛЬНЫЕ ОКНА ---

class RenameModal(discord.ui.Modal, title="Переименовать голосовой канал"):
    new_name = discord.ui.TextInput(
        label="Новое название комнаты",
        placeholder="Например: Строим спавн / Играем в BedWars",
        min_length=1,
        max_length=40,
        required=True,
    )

    def __init__(self, channel: discord.VoiceChannel):
        super().__init__()
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction):
        await self.channel.edit(name=self.new_name.value)
        await interaction.response.send_message(
            f"✅ Название канала изменено на **{self.new_name.value}**.", ephemeral=True
        )


class LimitModal(discord.ui.Modal, title="Лимит участников"):
    limit_input = discord.ui.TextInput(
        label="Количество мест (0 — без лимита)",
        placeholder="Введите число от 0 до 99",
        min_length=1,
        max_length=2,
        required=True,
    )

    def __init__(self, channel: discord.VoiceChannel):
        super().__init__()
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction):
        if not self.limit_input.value.isdigit():
            return await interaction.response.send_message(
                "❌ Введите корректное число от 0 до 99.", ephemeral=True
            )

        limit = int(self.limit_input.value)
        if not 0 <= limit <= 99:
            return await interaction.response.send_message(
                "❌ Лимит должен быть от 0 до 99.", ephemeral=True
            )

        await self.channel.edit(user_limit=limit)
        text = "без лимита" if limit == 0 else f"**{limit}** чел."
        await interaction.response.send_message(
            f"✅ Установлен лимит участников: {text}.", ephemeral=True
        )


# --- ВЫПАДАЮЩИЕ СПИСКИ УПРАВЛЕНИЯ УЧАСТНИКАМИ ---

class PermitUserView(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите игрока, которому разрешить вход...",
        min_values=1,
        max_values=1,
    )
    async def select_user(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target = select.values[0]
        if not isinstance(target, discord.Member):
            return await interaction.response.send_message("❌ Пользователь не найден на сервере.", ephemeral=True)

        await self.channel.set_permissions(
            target,
            view_channel=True,
            connect=True,
            speak=True,
            send_messages=True,
        )
        await interaction.response.send_message(
            f"✅ Игроку {target.mention} выдан персональный доступ в комнату **{self.channel.name}** (даже если она закрыта или скрыта).",
            ephemeral=True,
        )


class RejectUserView(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите игрока, у которого забрать доступ...",
        min_values=1,
        max_values=1,
    )
    async def select_user(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target = select.values[0]
        if not isinstance(target, discord.Member):
            return await interaction.response.send_message("❌ Пользователь не найден.", ephemeral=True)
        if target.id == interaction.user.id:
            return await interaction.response.send_message("❌ Нельзя забрать доступ у самого себя.", ephemeral=True)

        await self.channel.set_permissions(target, connect=False, view_channel=False)
        if target.voice and target.voice.channel == self.channel:
            try:
                await target.move_to(None)
            except discord.Forbidden:
                pass

        await interaction.response.send_message(
            f"🚫 Доступ игрока {target.mention} в комнату **{self.channel.name}** заблокирован.",
            ephemeral=True,
        )


class KickSelectView(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите участника для исключения из комнаты...",
        min_values=1,
        max_values=1,
    )
    async def select_user(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target = select.values[0]
        if not isinstance(target, discord.Member) or not target.voice or target.voice.channel != self.channel:
            return await interaction.response.send_message(
                "❌ Этого пользователя нет в вашем голосовом канале.", ephemeral=True
            )
        if target.id == interaction.user.id:
            return await interaction.response.send_message(
                "❌ Нельзя выгнать самого себя.", ephemeral=True
            )

        await target.move_to(None)
        await self.channel.set_permissions(target, connect=False)
        await interaction.response.send_message(
            f"👢 Пользователь {target.mention} исключён и заблокирован для входа в эту комнату.",
            ephemeral=True,
        )


class VoiceMuteSelectView(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите участника для мута/размута микрофона в комнате...",
        min_values=1,
        max_values=1,
    )
    async def select_user(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target = select.values[0]
        if not isinstance(target, discord.Member):
            return await interaction.response.send_message("❌ Пользователь не найден.", ephemeral=True)
        if target.id == interaction.user.id:
            return await interaction.response.send_message("❌ Нельзя заглушить самого себя.", ephemeral=True)

        current_overwrite = self.channel.overwrites_for(target)
        new_speak = False if current_overwrite.speak is not False else True
        await self.channel.set_permissions(target, speak=new_speak)

        # Мгновенно применяем или снимаем серверный мут микрофона, если игрок сидит в этой комнате
        if target.voice and target.voice.channel == self.channel:
            try:
                await target.edit(mute=not new_speak, reason="Управление микрофоном владельцем комнаты")
            except discord.Forbidden:
                pass

        if new_speak:
            await interaction.response.send_message(
                f"🔊 Игроку {target.mention} снова разрешено говорить в этой комнате.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                f"🔇 Игроку {target.mention} отключён микрофон в этой комнате.",
                ephemeral=True,
            )


class TransferSelectView(discord.ui.View):
    def __init__(self, cog: "VoiceCog", channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.cog = cog
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите нового владельца канала...",
        min_values=1,
        max_values=1,
    )
    async def select_owner(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        target = select.values[0]
        if not isinstance(target, discord.Member) or not target.voice or target.voice.channel != self.channel:
            return await interaction.response.send_message(
                "❌ Новый владелец должен находиться в вашем голосовом канале.", ephemeral=True
            )
        if target.bot:
            return await interaction.response.send_message(
                "❌ Нельзя передать права боту.", ephemeral=True
            )

        await self.cog.set_owner(self.channel.id, target.id)
        await self.channel.set_permissions(
            target,
            manage_channels=True,
            move_members=True,
            connect=True,
            view_channel=True,
            send_messages=True,
        )
        await interaction.response.send_message(
            f"👑 Права владельца канала переданы пользователю {target.mention}.", ephemeral=True
        )


# --- ГЛАВНАЯ ИНТЕРАКТИВНАЯ ДОСКА УПРАВЛЕНИЯ ГК (10 КНОПОК В 2 РЯДА) ---

class VoiceControlView(discord.ui.View):
    def __init__(self, cog: "VoiceCog"):
        super().__init__(timeout=None)
        self.cog = cog

    async def _get_owned_channel(self, interaction: discord.Interaction) -> discord.VoiceChannel | None:
        member = interaction.user
        if not isinstance(member, discord.Member) or not member.voice or not member.voice.channel:
            await interaction.response.send_message(
                "❌ Сначала зайдите в свой голосовой канал!", ephemeral=True
            )
            return None

        channel = member.voice.channel
        owner_id = await self.cog.get_owner(channel.id)
        if owner_id is None:
            await interaction.response.send_message(
                "❌ Этот голосовой канал не является приватной комнатой.", ephemeral=True
            )
            return None

        if owner_id != member.id and not is_boss(member):
            await interaction.response.send_message(
                f"❌ Управлять настройками может только владелец комнаты (<@{owner_id}>).",
                ephemeral=True,
            )
            return None

        return channel

    # === РЯД 1: НАСТРОЙКА КОМНАТЫ И ПРИВАТНОСТЬ ===

    @discord.ui.button(label="Название", emoji="✏️", style=discord.ButtonStyle.secondary, custom_id="mw_vc_rename", row=0)
    async def btn_rename(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_modal(RenameModal(channel))

    @discord.ui.button(label="Лимит", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="mw_vc_limit", row=0)
    async def btn_limit(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_modal(LimitModal(channel))

    @discord.ui.button(label="Закрыть", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="mw_vc_lock", row=0)
    async def btn_lock(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel and interaction.guild:
            await channel.set_permissions(interaction.guild.default_role, connect=False)
            verified_role = resolve_role(interaction.guild, "ROLE_VERIFIED")
            if verified_role:
                await channel.set_permissions(verified_role, connect=False)
            await interaction.response.send_message("🔒 Комната закрыта для входа других участников.", ephemeral=True)

    @discord.ui.button(label="Открыть", emoji="🔓", style=discord.ButtonStyle.secondary, custom_id="mw_vc_unlock", row=0)
    async def btn_unlock(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel and interaction.guild:
            await channel.set_permissions(interaction.guild.default_role, connect=True, view_channel=True)
            verified_role = resolve_role(interaction.guild, "ROLE_VERIFIED")
            if verified_role:
                await channel.set_permissions(verified_role, connect=True, view_channel=True)
            await interaction.response.send_message("🔓 Комната снова открыта и видна всем.", ephemeral=True)

    @discord.ui.button(label="Скрыть / Показать", emoji="👁️", style=discord.ButtonStyle.secondary, custom_id="mw_vc_hide", row=0)
    async def btn_hide_toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if not channel or not interaction.guild:
            return

        current_view = channel.overwrites_for(interaction.guild.default_role).view_channel
        new_view = False if current_view is not False else True

        await channel.set_permissions(interaction.guild.default_role, view_channel=new_view)
        verified_role = resolve_role(interaction.guild, "ROLE_VERIFIED")
        if verified_role:
            await channel.set_permissions(verified_role, view_channel=new_view)

        if new_view:
            await interaction.response.send_message("👁️ Комната снова **отображается** в списке каналов.", ephemeral=True)
        else:
            await interaction.response.send_message(
                "🙈 Комната **скрыта** от других участников (те, кто уже внутри или добавлен через «Пустить игрока», её видят).",
                ephemeral=True,
            )

    # === РЯД 2: УПРАВЛЕНИЕ ИГРОКАМИ И ВЛАДЕНИЕМ ===

    @discord.ui.button(label="Пустить игрока", emoji="✅", style=discord.ButtonStyle.success, custom_id="mw_vc_permit", row=1)
    async def btn_permit(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите игрока, которому разрешить вход в комнату:",
                view=PermitUserView(channel),
                ephemeral=True,
            )

    @discord.ui.button(label="Забрать доступ", emoji="🚫", style=discord.ButtonStyle.secondary, custom_id="mw_vc_reject", row=1)
    async def btn_reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите игрока, которому закрыть доступ и видимость комнаты:",
                view=RejectUserView(channel),
                ephemeral=True,
            )

    @discord.ui.button(label="Мут в комнате", emoji="🔇", style=discord.ButtonStyle.secondary, custom_id="mw_vc_mute", row=1)
    async def btn_mute_user(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите участника для блокировки/разблокировки микрофона в комнате:",
                view=VoiceMuteSelectView(channel),
                ephemeral=True,
            )

    @discord.ui.button(label="Передать", emoji="👑", style=discord.ButtonStyle.primary, custom_id="mw_vc_transfer", row=1)
    async def btn_transfer(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите нового владельца из участников вашей комнаты:",
                view=TransferSelectView(self.cog, channel),
                ephemeral=True,
            )

    @discord.ui.button(label="Выгнать", emoji="👢", style=discord.ButtonStyle.danger, custom_id="mw_vc_kick", row=1)
    async def btn_kick(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите кого исключить из комнаты:",
                view=KickSelectView(channel),
                ephemeral=True,
            )


# --- ОСНОВНОЙ COG ---

class VoiceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(VoiceControlView(self))

    async def get_owner(self, channel_id: int) -> int | None:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT owner_id FROM temp_voices WHERE channel_id = ?", (channel_id,)) as cursor:
                row = await cursor.fetchone()
                return row[0] if row else None

    async def set_owner(self, channel_id: int, owner_id: int):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO temp_voices (channel_id, owner_id) VALUES (?, ?) "
                "ON CONFLICT(channel_id) DO UPDATE SET owner_id = excluded.owner_id",
                (channel_id, owner_id),
            )
            await db.commit()

    async def remove_channel_record(self, channel_id: int):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM temp_voices WHERE channel_id = ?", (channel_id,))
            await db.commit()

    @commands.Cog.listener()
    async def on_ready(self):
        """Очищает пустые временные каналы и актуализирует владельцев после перезапуска бота."""
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT channel_id, owner_id FROM temp_voices") as cursor:
                rows = await cursor.fetchall()

        for channel_id, owner_id in rows:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                await self.remove_channel_record(channel_id)
            elif isinstance(channel, discord.VoiceChannel):
                humans = [m for m in channel.members if not m.bot]
                if len(humans) == 0:
                    await self.remove_channel_record(channel_id)
                    try:
                        await channel.delete(reason="Очистка пустого временного канала после перезапуска")
                    except (discord.NotFound, discord.Forbidden):
                        pass
                elif all(m.id != owner_id for m in humans):
                    await self.set_owner(channel_id, humans[0].id)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        # 1. Игрок зашёл в Creator Channel -> создаём комнату
        creator_channel = settings.resolve_channel(member.guild, "VC_CREATOR")
        if after.channel and creator_channel and after.channel.id == creator_channel.id:
            category = settings.resolve_category(member.guild, "CAT_VOICE")
            overwrites = {
                member: discord.PermissionOverwrite(
                    manage_channels=True,
                    move_members=True,
                    connect=True,
                    view_channel=True,
                    send_messages=True,
                ),
            }
            new_channel = await member.guild.create_voice_channel(
                name=f"🔊 {member.display_name}",
                category=category if isinstance(category, discord.CategoryChannel) else None,
                overwrites=overwrites,
                reason="Создание временного голосового канала",
            )
            await self.set_owner(new_channel.id, member.id)
            await member.move_to(new_channel)

        # 2. Если игрок перешёл в другой канал, снимаем мут комнаты, если он был выдан
        if before.channel and before.channel != after.channel:
            if member.voice and member.voice.mute:
                before_owner = await self.get_owner(before.channel.id)
                if before_owner is not None:
                    try:
                        await member.edit(mute=False, reason="Выход из приватной комнаты с мутом")
                    except discord.Forbidden:
                        pass

            owner_id = await self.get_owner(before.channel.id)
            if owner_id is not None:
                human_members = [m for m in before.channel.members if not m.bot]
                if len(human_members) == 0:
                    await self.remove_channel_record(before.channel.id)
                    try:
                        await before.channel.delete(reason="Временный голосовой канал опустел")
                    except (discord.NotFound, discord.Forbidden):
                        pass
                elif owner_id == member.id:
                    new_owner = human_members[0]
                    await self.set_owner(before.channel.id, new_owner.id)
                    try:
                        await before.channel.set_permissions(
                            new_owner,
                            manage_channels=True,
                            move_members=True,
                            connect=True,
                            view_channel=True,
                            send_messages=True,
                        )
                        await before.channel.send(
                            f"👑 Создатель комнаты вышел — права управления переданы {new_owner.mention}."
                        )
                    except discord.Forbidden:
                        pass

    @commands.command(name="войспанель")
    async def send_voice_panel(self, ctx: commands.Context):
        """Публикует расширенную панель управления голосовыми каналами (только для руководства)."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        creator_channel = settings.resolve_channel(ctx.guild, "VC_CREATOR") if ctx.guild else None
        creator_mention = creator_channel.mention if creator_channel else "не настроен"
        embed = discord.Embed(
            title="🎙️ Интерактивная доска управления голосовым каналом",
            description=(
                f"Чтобы создать собственную комнату, зайдите в {creator_mention}.\n"
                "Находясь внутри своей комнаты, используйте кнопки ниже:\n\n"
                "**Настройка комнаты:**\n"
                "✏️ **Название** — изменить имя комнаты\n"
                "👥 **Лимит** — задать максимальное количество участников (0–99)\n"
                "🔒 **Закрыть / 🔓 Открыть** — закрыть или открыть вход в комнату\n"
                "👁️ **Скрыть / Показать** — спрятать комнату из общего списка каналов\n\n"
                "**Управление участниками:**\n"
                "✅ **Пустить игрока** — дать доступ конкретному игроку (даже в закрытую/скрытую комнату)\n"
                "🚫 **Забрать доступ** — заблокировать вход и видимость комнаты для игрока\n"
                "🔇 **Мут в комнате** — отключить или включить микрофон игроку в комнате\n"
                "👑 **Передать** — передать права владельца другому участнику\n"
                "👢 **Выгнать** — кикнуть игрока из комнаты"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="MineWand Voice System • Если создатель выйдет, права перейдут следующему участнику")
        await ctx.send(embed=embed, view=VoiceControlView(self))
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceCog(bot))