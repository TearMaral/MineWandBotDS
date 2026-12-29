import io
import asyncio
import discord
from discord.ext import commands
from database import next_counter
from utils.checks import is_boss
from cogs.permissions import resolve_role
from utils.settings import settings


TICKET_TOPICS = {
    "bug": ("Сообщить о баге / дюпе", "🐞"),
    "report": ("Жалоба на игрока / персонал", "⚖️"),
    "donate": ("Вопрос по донату / аккаунту", "💎"),
    "other": ("Другой вопрос", "❓"),
}

SUPPORT_ROLE_KEYS = (
    "ROLE_OWNER",
    "ROLE_PROJECT_LEAD_ADMIN",
    "ROLE_DISCORD_LEAD_ADMIN",
    "ROLE_LEAD_TECH_ADMIN",
    "ROLE_CURATOR",
    "ROLE_ADMIN_DS",
    "ROLE_TECH_ADMIN",
    "ROLE_SR_MODERATOR",
    "ROLE_MODERATOR",
    "ROLE_TICKETS_SUPPORT",
)


def can_manage_ticket(member: discord.Member) -> bool:
    """Проверяет, имеет ли сотрудник право работать с тикетами."""
    if is_boss(member):
        return True
    for key in SUPPORT_ROLE_KEYS:
        r = resolve_role(member.guild, key)
        if r and r in member.roles:
            return True
    return False


# --- МОДАЛЬНОЕ ОКНО СОЗДАНИЯ ТИКЕТА ---

class TicketCreateModal(discord.ui.Modal, title="Создание обращения"):
    subject = discord.ui.TextInput(
        label="Краткая тема обращения",
        placeholder="Например: Пропали вещи после рестарта",
        min_length=3,
        max_length=80,
        required=True,
    )
    details = discord.ui.TextInput(
        label="Подробное описание ситуации",
        style=discord.TextStyle.paragraph,
        placeholder="Опишите проблему, укажите свой игровой ник, координаты или ники нарушителей...",
        min_length=10,
        max_length=1500,
        required=True,
    )

    def __init__(self, topic_key: str):
        super().__init__()
        self.topic_key = topic_key

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        # Проверяем, нет ли у игрока уже открытого тикета
        for ch in guild.text_channels:
            if ch.name.startswith("ticket-") and ch.topic and f"UID:{member.id}" in ch.topic:
                return await interaction.response.send_message(
                    f"❌ У вас уже есть открытое обращение: {ch.mention}!",
                    ephemeral=True,
                )

        topic_title, topic_emoji = TICKET_TOPICS.get(self.topic_key, ("Обращение", "📩"))
        ticket_num = await next_counter("tickets")

        # Строго настраиваем приватные права доступа только для автора и службы поддержки
        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
        }

        for key in SUPPORT_ROLE_KEYS:
            role = resolve_role(guild, key)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_messages=True,
                    attach_files=True,
                )

        tickets_ch = settings.resolve_channel(guild, "CH_TICKETS")
        category = tickets_ch.category if isinstance(tickets_ch, discord.TextChannel) else None

        channel = await guild.create_text_channel(
            name=f"ticket-{ticket_num:04d}",
            category=category,
            overwrites=overwrites,
            topic=f"Обращение #{ticket_num} | Автор: {member} | UID:{member.id} | Статус: OPEN",
            reason=f"Создание тикета #{ticket_num} пользователем {member}",
        )

        embed = discord.Embed(
            title=f"{topic_emoji} Обращение #{ticket_num:04d} — {topic_title}",
            description=(
                f"**Автор:** {member.mention} (`{member.id}`)\n"
                f"**Тема:** {self.subject.value}\n\n"
                f"**Описание:**\n{self.details.value}"
            ),
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text="Сотрудник поддержки скоро ответит вам • Нажмите «Закрыть» после решения вопроса")

        support_role = resolve_role(guild, "ROLE_TICKETS_SUPPORT")
        ping_str = f"{member.mention} {support_role.mention}" if support_role else member.mention

        await channel.send(
            content=ping_str,
            embed=embed,
            view=TicketManageView(member.id),
        )

        await interaction.response.send_message(
            f"✅ Ваше обращение создано: {channel.mention}",
            ephemeral=True,
        )


# --- ПАНЕЛЬ ВЫБОРА ТЕМЫ В #ОБРАЩЕНИЕ ---

class TicketTopicSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=title, value=key, emoji=emoji)
            for key, (title, emoji) in TICKET_TOPICS.items()
        ]
        super().__init__(
            placeholder="Выберите тему вашего обращения...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="mw_ticket_topic_select",
        )

    async def callback(self, interaction: discord.Interaction):
        topic_key = self.values[0]
        await interaction.response.send_modal(TicketCreateModal(topic_key))


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketTopicSelect())


# --- КНОПКИ УПРАВЛЕНИЯ ВНУТРИ ТИКЕТА (DYNAMIC ITEMS) ---

class TicketCloseButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mw_t_close:(?P<author_id>\d+)",
):
    def __init__(self, author_id: int):
        super().__init__(
            discord.ui.Button(
                label="Закрыть обращение",
                emoji="🔒",
                style=discord.ButtonStyle.secondary,
                custom_id=f"mw_t_close:{author_id}",
            )
        )
        self.author_id = author_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["author_id"]))

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        channel = interaction.channel
        member = interaction.user
        if not guild or not isinstance(channel, discord.TextChannel) or not isinstance(member, discord.Member):
            return

        if member.id != self.author_id and not can_manage_ticket(member):
            return await interaction.response.send_message(
                "❌ Закрыть обращение может только его автор или сотрудник поддержки.",
                ephemeral=True,
            )

        # Переводим автора в режим только чтения, чтобы закрытый тикет нельзя было спамить
        author = guild.get_member(self.author_id)
        if author:
            await channel.set_permissions(
                author,
                view_channel=True,
                send_messages=False,
                read_message_history=True,
            )

        archive_cat = settings.resolve_category(guild, "CH_TICKET_ARCHIVE")
        new_name = channel.name.replace("ticket-", "closed-")
        try:
            await channel.edit(
                name=new_name[:100],
                category=archive_cat if isinstance(archive_cat, discord.CategoryChannel) else channel.category,
                topic=f"UID:{self.author_id} | Статус: CLOSED ({member})",
                reason=f"Тикет закрыт пользователем {member}",
            )
        except discord.Forbidden:
            pass

        await interaction.response.send_message(
            embed=discord.Embed(
                title="🔒 Обращение закрыто",
                description=(
                    f"Тикет закрыт пользователем {member.mention}.\n"
                    "Автор переведён в режим чтения. Персонал может удалить канал с сохранением транскрипта."
                ),
                color=discord.Color.orange(),
            ),
            view=TicketClosedView(self.author_id),
        )


class TicketDeleteButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mw_t_del:(?P<author_id>\d+)",
):
    def __init__(self, author_id: int):
        super().__init__(
            discord.ui.Button(
                label="Удалить и сохранить лог",
                emoji="🗑️",
                style=discord.ButtonStyle.danger,
                custom_id=f"mw_t_del:{author_id}",
            )
        )
        self.author_id = author_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["author_id"]))

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        channel = interaction.channel
        member = interaction.user
        if not guild or not isinstance(channel, discord.TextChannel) or not isinstance(member, discord.Member):
            return

        if not can_manage_ticket(member):
            return await interaction.response.send_message(
                "❌ Удалять обращения может только служба поддержки или руководство.",
                ephemeral=True,
            )

        await interaction.response.send_message("⏳ Собираю транскрипт переписки и удаляю канал...")

        # Формируем текстовый транскрипт всей переписки
        lines = [f"Транскрипт канала #{channel.name} (Автор ID: {self.author_id}) | Удалил: {member}\n" + "=" * 60]
        async for msg in channel.history(limit=500, oldest_first=True):
            ts = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
            content = msg.content or "[Embed / Вложение]"
            if msg.attachments:
                content += " | Файлы: " + ", ".join(a.url for a in msg.attachments)
            lines.append(f"[{ts}] {msg.author} ({msg.author.id}): {content}")

        transcript_bytes = io.BytesIO("\n".join(lines).encode("utf-8"))
        transcript_file = discord.File(transcript_bytes, filename=f"{channel.name}.txt")

        logs_ch = settings.resolve_channel(guild, "CH_LOGS")
        if isinstance(logs_ch, discord.TextChannel):
            try:
                await logs_ch.send(
                    embed=discord.Embed(
                        title="🗃️ Обращение удалено (Транскрипт)",
                        description=(
                            f"**Канал:** `#{channel.name}`\n"
                            f"**Автор:** <@{self.author_id}> (`{self.author_id}`)\n"
                            f"**Удалил:** {member.mention}"
                        ),
                        color=discord.Color.dark_grey(),
                        timestamp=discord.utils.utcnow(),
                    ),
                    file=transcript_file,
                )
            except discord.Forbidden:
                pass

        await asyncio.sleep(2)
        try:
            await channel.delete(reason=f"Тикет удалён сотрудником {member}")
        except (discord.NotFound, discord.Forbidden):
            pass


class TicketManageView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=None)
        self.add_item(TicketCloseButton(author_id))


class TicketClosedView(discord.ui.View):
    def __init__(self, author_id: int):
        super().__init__(timeout=None)
        self.add_item(TicketDeleteButton(author_id))


# --- ОСНОВНОЙ COG ---

class TicketsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(TicketPanelView())
        self.bot.add_dynamic_items(TicketCloseButton, TicketDeleteButton)

    @commands.command(name="тикеты", aliases=["tickets_panel"])
    async def send_tickets_panel(self, ctx: commands.Context):
        """Публикует панель создания обращений в службу поддержки."""
        if not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        embed = discord.Embed(
            title="📝 Служба поддержки проекта MineWand",
            description=(
                "Столкнулись с багом, заметили нарушителя или возник вопрос по аккаунту?\n"
                "Выберите нужную тему в меню ниже, и бот создаст для вас приватный канал общения с поддержкой.\n\n"
                "🐞 **Сообщить о баге / дюпе**\n"
                "⚖️ **Жалоба на игрока / персонал**\n"
                "💎 **Вопрос по донату / аккаунту**\n"
                "❓ **Другой вопрос**"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Не создавайте пустые обращения без причины")
        await ctx.send(embed=embed, view=TicketPanelView())
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketsCog(bot))