import io
import aiosqlite
import discord
from discord.ext import commands
import config
from database import DB_PATH, next_counter
from utils.checks import is_staff

# key: (Название, Описание, список ID ролей для пинга при создании)
TICKET_CATEGORIES = {
    "question": (
        "❓ Общий вопрос",
        "Вопросы по игре, правилам и механикам сервера",
        [config.ROLE_TICKETS_SUPPORT, config.ROLE_MODERATOR_DS, config.ROLE_MODERATOR],
    ),
    "report": (
        "🚨 Жалоба",
        "Жалоба на нарушение правил игроком или персоналом",
        [config.ROLE_CURATOR_MOD, config.ROLE_MODERATOR_DS, config.ROLE_MODERATOR],
    ),
    "bug": (
        "🐞 Баг-репорт",
        "Сообщение об ошибке на сервере или в Discord",
        [config.ROLE_LEAD_TECH_ADMIN, config.ROLE_TECH_ADMIN],
    ),
}


# --- МОДАЛЬНОЕ ОКНО СОЗДАНИЯ ТИКЕТА ---

class TicketCreateModal(discord.ui.Modal):
    subject = discord.ui.TextInput(
        label="Краткая тема обращения",
        placeholder="Например: Пропали вещи после рестарта",
        min_length=3,
        max_length=80,
        required=True,
    )
    description = discord.ui.TextInput(
        label="Подробное описание ситуации",
        style=discord.TextStyle.paragraph,
        placeholder="Укажите ваш игровой ник, дату/время и все детали...",
        min_length=10,
        max_length=1500,
        required=True,
    )

    def __init__(self, category_key: str):
        cat_name = TICKET_CATEGORIES[category_key][0]
        super().__init__(title=f"Обращение: {cat_name}"[:45])
        self.category_key = category_key

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT channel_id FROM tickets WHERE user_id = ? AND status = 'open'",
                (member.id,),
            ) as cursor:
                existing = await cursor.fetchone()

        if existing:
            existing_ch = guild.get_channel(existing[0])
            if existing_ch:
                return await interaction.response.send_message(
                    f"⚠️ У вас уже есть открытое обращение: {existing_ch.mention}. Сначала закройте его.",
                    ephemeral=True,
                )

        await interaction.response.defer(ephemeral=True)

        ticket_num = await next_counter("tickets")
        cat_label, _, ping_role_ids = TICKET_CATEGORIES[self.category_key]

        base_channel = guild.get_channel(config.CH_TICKETS)
        category = base_channel.category if isinstance(base_channel, discord.TextChannel) else None

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, read_message_history=True
            ),
        }

        staff_role_ids = set(
            config.BOSS_ROLES
            + [config.ROLE_TICKETS_SUPPORT, config.ROLE_MODERATOR_DS, config.ROLE_MODERATOR]
            + ping_role_ids
        )
        for role_id in staff_role_ids:
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True, attach_files=True
                )

        safe_name = "".join(c for c in member.name.lower() if c.isalnum() or c in "-_")[:15] or "user"
        channel_name = f"тикет-{ticket_num:04d}-{safe_name}"

        ticket_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            overwrites=overwrites,
            reason=f"Обращение #{ticket_num:04d} от {member}",
        )

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO tickets (ticket_id, channel_id, user_id, category, status) VALUES (?, ?, ?, ?, 'open')",
                (ticket_num, ticket_channel.id, member.id, cat_label),
            )
            await db.commit()

        embed = discord.Embed(
            title=f"🎫 Обращение #{ticket_num:04d} — {cat_label}",
            description=(
                f"**Автор:** {member.mention} (`{member.id}`)\n"
                f"**Тема:** {self.subject.value}\n\n"
                f"**Описание:**\n{self.description.value}"
            ),
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_footer(text="Ожидайте ответа ответственного отдела. Вы можете прикрепить скриншоты в этот чат.")

        # Пингуем строго роли, привязанные к выбранной категории тикета
        pings = " ".join(f"<@&{r_id}>" for r_id in ping_role_ids if r_id)
        await ticket_channel.send(
            content=f"{member.mention} | {pings}" if pings else member.mention,
            embed=embed,
            view=TicketManageView(),
        )

        await interaction.followup.send(
            f"✅ Ваше обращение создано: {ticket_channel.mention}", ephemeral=True
        )


# --- МОДАЛЬНОЕ ОКНО ЗАКРЫТИЯ ТИКЕТА С ПРИЧИНОЙ ---

class TicketCloseModal(discord.ui.Modal, title="Закрытие обращения"):
    reason = discord.ui.TextInput(
        label="Причина закрытия",
        style=discord.TextStyle.paragraph,
        placeholder="Укажите итог решения вопроса или причину закрытия...",
        default="Вопрос решён",
        min_length=2,
        max_length=500,
        required=True,
    )

    def __init__(self, ticket_id: int, author_id: int, category: str):
        super().__init__()
        self.ticket_id = ticket_id
        self.author_id = author_id
        self.category = category

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or not guild:
            return

        close_reason = self.reason.value.strip()
        await interaction.response.send_message(
            f"🔒 Обращение закрывается...\n**Причина:** {close_reason}"
        )

        lines = [
            f"=== АРХИВ ОБРАЩЕНИЯ #{self.ticket_id:04d} ===",
            f"Категория: {self.category}",
            f"Автор ID: {self.author_id}",
            f"Закрыл: {interaction.user} ({interaction.user.id})",
            f"Причина закрытия: {close_reason}",
            "=" * 40 + "\n",
        ]
        async for msg in channel.history(limit=500, oldest_first=True):
            timestamp = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
            content = msg.content or "[Embed / Вложение]"
            attachments = " ".join(a.url for a in msg.attachments)
            lines.append(f"[{timestamp}] {msg.author}: {content} {attachments}".strip())

        transcript_bytes = io.BytesIO("\n".join(lines).encode("utf-8"))
        transcript_file = discord.File(transcript_bytes, filename=f"ticket-{self.ticket_id:04d}.txt")

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE tickets SET status = 'closed' WHERE ticket_id = ?", (self.ticket_id,))
            await db.commit()

        author = guild.get_member(self.author_id)

        archive_ch = guild.get_channel(config.CH_TICKET_ARCHIVE)
        if isinstance(archive_ch, discord.TextChannel):
            author_text = author.mention if author else f"`{self.author_id}`"
            archive_embed = discord.Embed(
                title=f"🗃️ Обращение #{self.ticket_id:04d} закрыто",
                description=(
                    f"**Категория:** {self.category}\n"
                    f"**Автор:** {author_text}\n"
                    f"**Закрыл:** {interaction.user.mention}\n"
                    f"**Причина:** {close_reason}"
                ),
                color=discord.Color.dark_grey(),
                timestamp=discord.utils.utcnow(),
            )
            await archive_ch.send(embed=archive_embed, file=transcript_file)

        if author and author.id != interaction.user.id:
            try:
                dm_embed = discord.Embed(
                    title=f"🎫 Ваше обращение #{self.ticket_id:04d} на MineWand закрыто",
                    description=(
                        f"**Категория:** {self.category}\n"
                        f"**Закрыл:** {interaction.user.mention}\n"
                        f"**Причина:** {close_reason}"
                    ),
                    color=discord.Color.blurple(),
                )
                await author.send(embed=dm_embed)
            except discord.Forbidden:
                pass

        await channel.delete(
            reason=f"Обращение #{self.ticket_id:04d} закрыто ({interaction.user}): {close_reason}"[:512]
        )


# --- ВЫПАДАЮЩЕЕ МЕНЮ В КАНАЛЕ #ОБРАЩЕНИЕ ---

class TicketCategorySelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=label,
                value=key,
                description=desc,
            )
            for key, (label, desc, _) in TICKET_CATEGORIES.items()
        ]
        super().__init__(
            placeholder="Выберите тему вашего обращения...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="mw_ticket_category_select",
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TicketCreateModal(self.values[0]))


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketCategorySelect())


# --- КНОПКИ УПРАВЛЕНИЯ ВНУТРИ ТИКЕТА ---

class TicketManageView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Взять в работу",
        emoji="✋",
        style=discord.ButtonStyle.primary,
        custom_id="mw_ticket_claim",
    )
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not isinstance(interaction.user, discord.Member) or not is_staff(interaction.user):
            return await interaction.response.send_message(
                "❌ Взять обращение в работу может только персонал.", ephemeral=True
            )

        button.disabled = True
        button.label = f"В работе: {interaction.user.display_name}"[:80]
        await interaction.message.edit(view=self)
        await interaction.response.send_message(
            f"✋ Сотрудник {interaction.user.mention} принял обращение в работу."
        )

    @discord.ui.button(
        label="Закрыть обращение",
        emoji="🔒",
        style=discord.ButtonStyle.danger,
        custom_id="mw_ticket_close",
    )
    async def btn_close(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT ticket_id, user_id, category FROM tickets WHERE channel_id = ?",
                (channel.id,),
            ) as cursor:
                row = await cursor.fetchone()

        if not row:
            return await interaction.response.send_message(
                "❌ Запись об этом обращении не найдена в базе.", ephemeral=True
            )

        ticket_id, author_id, category = row
        is_author = interaction.user.id == author_id
        if not is_author and not is_staff(interaction.user):
            return await interaction.response.send_message(
                "❌ Закрыть обращение может только его автор или сотрудник персонала.", ephemeral=True
            )

        await interaction.response.send_modal(TicketCloseModal(ticket_id, author_id, category))


# --- ОСНОВНОЙ COG ---

class TicketsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(TicketPanelView())
        self.bot.add_view(TicketManageView())

    @commands.command(name="тикеты")
    async def send_ticket_panel(self, ctx: commands.Context):
        """Отправляет панель создания обращений в текущий канал (только для руководства)."""
        from utils.checks import is_boss
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        embed = discord.Embed(
            title="📝 Служба поддержки MineWand",
            description=(
                "Столкнулись с проблемой, нашли баг или хотите подать жалобу?\n"
                "Выберите подходящую тему в меню ниже — бот создаст приватный чат с нужным отделом.\n\n"
                "❓ **Общий вопрос** — помощь по игре и правилам\n"
                "🚨 **Жалоба** — сообщить о нарушителе\n"
                "🐞 **Баг-репорт** — передать ошибку технической администрации"
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Не создавайте повторные обращения по одному и тому же вопросу")

        await ctx.send(embed=embed, view=TicketPanelView())
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketsCog(bot))
