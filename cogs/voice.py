import aiosqlite
import discord
from discord.ext import commands
import config
from database import DB_PATH
from utils.checks import is_boss


# --- МОДАЛЬНЫЕ ОКНА ---

class RenameModal(discord.ui.Modal, title="Переименовать голосовой канал"):
    new_name = discord.ui.TextInput(
        label="Новое название комнаты",
        placeholder="Например: Строим спавн",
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


# --- ВЫПАДАЮЩИЕ СПИСКИ ---

class KickSelectView(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.channel = channel

    @discord.ui.select(
        cls=discord.ui.UserSelect,
        placeholder="Выберите участника для исключения...",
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
        await self.channel.set_permissions(target, manage_channels=True, move_members=True, connect=True)
        await interaction.response.send_message(
            f"👑 Права владельца канала переданы пользователю {target.mention}.", ephemeral=True
        )


# --- ГЛАВНАЯ ПАНЕЛЬ УПРАВЛЕНИЯ ГК ---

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
        if owner_id != member.id:
            await interaction.response.send_message(
                "❌ Управлять настройками может только создатель этого голосового канала.", ephemeral=True
            )
            return None

        return channel

    @discord.ui.button(label="Название", emoji="✏️", style=discord.ButtonStyle.secondary, custom_id="mw_vc_rename")
    async def btn_rename(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_modal(RenameModal(channel))

    @discord.ui.button(label="Лимит", emoji="👥", style=discord.ButtonStyle.secondary, custom_id="mw_vc_limit")
    async def btn_limit(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_modal(LimitModal(channel))

    @discord.ui.button(label="Закрыть", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="mw_vc_lock")
    async def btn_lock(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await channel.set_permissions(interaction.guild.default_role, connect=False)
            await interaction.response.send_message("🔒 Комната закрыта для входа других участников.", ephemeral=True)

    @discord.ui.button(label="Открыть", emoji="🔓", style=discord.ButtonStyle.secondary, custom_id="mw_vc_unlock")
    async def btn_unlock(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await channel.set_permissions(interaction.guild.default_role, connect=True)
            await interaction.response.send_message("🔓 Комната снова открыта для всех.", ephemeral=True)

    @discord.ui.button(label="Передать", emoji="👑", style=discord.ButtonStyle.primary, custom_id="mw_vc_transfer")
    async def btn_transfer(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await self._get_owned_channel(interaction)
        if channel:
            await interaction.response.send_message(
                "Выберите участника из вашей комнаты:",
                view=TransferSelectView(self.cog, channel),
                ephemeral=True,
            )

    @discord.ui.button(label="Выгнать", emoji="👢", style=discord.ButtonStyle.danger, custom_id="mw_vc_kick")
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

    # Методы работы с таблицей temp_voices в SQLite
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
        """Очищает пустые временные каналы, которые могли остаться после рестарта бота."""
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT channel_id FROM temp_voices") as cursor:
                rows = await cursor.fetchall()

        for (channel_id,) in rows:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                await self.remove_channel_record(channel_id)
            elif isinstance(channel, discord.VoiceChannel) and len(channel.members) == 0:
                await self.remove_channel_record(channel_id)
                try:
                    await channel.delete(reason="Очистка пустого временного канала после перезапуска")
                except discord.NotFound:
                    pass

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        # 1. Игрок зашёл в Creator Channel -> создаём комнату
        if after.channel and after.channel.id == config.VC_CREATOR:
            category = self.bot.get_channel(config.CAT_VOICE)
            overwrites = {
                member: discord.PermissionOverwrite(manage_channels=True, move_members=True, connect=True),
            }
            new_channel = await member.guild.create_voice_channel(
                name=f"🔊 {member.display_name}",
                category=category,
                overwrites=overwrites,
                reason="Создание временного голосового канала",
            )
            await self.set_owner(new_channel.id, member.id)
            await member.move_to(new_channel)

        # 2. Игрок вышел из временного канала -> удаляем, если там никого не осталось
        if before.channel:
            owner_id = await self.get_owner(before.channel.id)
            if owner_id is not None and len(before.channel.members) == 0:
                await self.remove_channel_record(before.channel.id)
                try:
                    await before.channel.delete(reason="Временный голосовой канал опустел")
                except discord.NotFound:
                    pass

    @commands.command(name="войспанель")
    async def send_voice_panel(self, ctx: commands.Context):
        """Публикует панель управления голосовыми каналами (только для руководства)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        embed = discord.Embed(
            title="🎙️ Управление приватным голосовым каналом",
            description=(
                f"Чтобы создать собственную комнату, зайдите в <#{config.VC_CREATOR}>.\n"
                "После перемещения вы сможете настроить её с помощью кнопок ниже:\n\n"
                "✏️ **Название** — изменить имя комнаты\n"
                "👥 **Лимит** — ограничить количество мест\n"
                "🔒 **Закрыть / 🔓 Открыть** — управлять доступом в комнату\n"
                "👑 **Передать** — передать права создателя другому участнику\n"
                "👢 **Выгнать** — исключить игрока из комнаты"
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed, view=VoiceControlView(self))
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceCog(bot))
