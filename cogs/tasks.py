import aiosqlite
import discord
from discord.ext import commands
import config
from database import DB_PATH, next_counter
from utils.checks import is_boss, is_staff
from utils.settings import settings

# Настройки отделов:
# key: (Название отдела, Префикс канала, Эмодзи, ключ роли исполнителей, ключ роли куратора)
DEPARTMENTS = {
    "tech": ("Тех. Администраторы", "тех", "⚙️", "ROLE_TECH_ADMIN", "ROLE_LEAD_TECH_ADMIN"),
    "build": ("Строители", "билд", "🏗️", "ROLE_BUILDER", "ROLE_CURATOR_BUILDER"),
    "mod": ("Модераторы", "мод", "🛡️", "ROLE_MODERATOR", "ROLE_CURATOR_MOD"),
    "test": ("Тестеры", "тест", "🧪", "ROLE_TESTER", "ROLE_LEAD_TECH_ADMIN"),
}

def _ch_id(guild: discord.Guild, key: str) -> int:
    channel = settings.resolve_channel(guild, key)
    return channel.id if channel else 0


def format_status_text(status: str, worker_id: int) -> str:
    worker_mention = f"<@{worker_id}>" if worker_id else "Не назначен"
    if status == "open":
        return "🟡 **Открыта** (ожидает исполнителя)"
    if status == "in_progress":
        return f"🔵 **В работе** — исполнитель: {worker_mention}"
    if status == "review":
        return f"🟣 **На проверке** — исполнитель: {worker_mention}"
    if status == "done":
        return f"✅ **Выполнено** — исполнитель: {worker_mention}"
    return status


# --- МОДАЛЬНОЕ ОКНО СОЗДАНИЯ ЗАДАЧИ ---

class TaskCreateModal(discord.ui.Modal):
    task_title = discord.ui.TextInput(
        label="Краткое название задачи",
        placeholder="Например: Настроить меню /warp или построить хаб",
        min_length=3,
        max_length=70,
        required=True,
    )
    task_desc = discord.ui.TextInput(
        label="Подробное ТЗ (техническое задание)",
        style=discord.TextStyle.paragraph,
        placeholder="Опишите все требования, координаты, ссылки или детали реализации...",
        min_length=10,
        max_length=1500,
        required=True,
    )
    deadline = discord.ui.TextInput(
        label="Срок выполнения / Приоритет",
        placeholder="Например: До воскресенья / Высокий приоритет",
        default="Без жёсткого дедлайна",
        min_length=2,
        max_length=80,
        required=True,
    )

    def __init__(self, dept_key: str):
        dept_name = DEPARTMENTS[dept_key][0]
        super().__init__(title=f"Новая задача: {dept_name}"[:45])
        self.dept_key = dept_key

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        await interaction.response.defer(ephemeral=True)

        task_id = await next_counter("tasks")
        dept_name, prefix, emoji, role_key, curator_key = DEPARTMENTS[self.dept_key]
        dept_role = settings.resolve_role(guild, role_key)
        curator_role = settings.resolve_role(guild, curator_key)

        # 1. Создаём приватный канал задачи в категории Персонал
        category = settings.resolve_category(guild, "CAT_TASKS")
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, read_message_history=True
            ),
        }

        allowed_role_keys = set(config.BOSS_ROLE_KEYS + (role_key, curator_key, "ROLE_OWNER"))
        for allowed_role_key in allowed_role_keys:
            role = settings.resolve_role(guild, allowed_role_key)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, read_message_history=True, attach_files=True
                )

        slug = "".join(c for c in self.task_title.value.lower().replace(" ", "-") if c.isalnum() or c == "-")[:20].strip("-")
        channel_name = f"{task_id:04d}-{prefix}-{slug}" if slug else f"{task_id:04d}-{prefix}"

        task_channel = await guild.create_text_channel(
            name=channel_name[:100],
            category=category if isinstance(category, discord.CategoryChannel) else None,
            overwrites=overwrites,
            reason=f"Задача #{task_id:04d} создана пользователем {member}",
        )

        # 2. Публикуем карточку задачи на #доска-задач
        board_embed = discord.Embed(
            title=f"{emoji} Задача #{task_id:04d} — {self.task_title.value}",
            description=(
                f"**Отдел:** {dept_name} ({dept_role.mention if dept_role else 'роль не назначена'})\n"
                f"**Поставил:** {member.mention}\n"
                f"**Срок / Приоритет:** {self.deadline.value}\n"
                f"**Рабочий канал:** {task_channel.mention}\n\n"
                f"**Техническое задание:**\n{self.task_desc.value}"
            ),
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        board_embed.add_field(name="Текущий статус", value=format_status_text("open", 0), inline=False)
        board_channel = settings.resolve_channel(guild, "CH_TASK_BOARD")
        board_id = board_channel.id if board_channel else 0
        board_msg_id = 0
        if isinstance(board_channel, discord.TextChannel):
            content = dept_role.mention if dept_role else None
            board_msg = await board_channel.send(content=content, embed=board_embed)
            board_msg_id = board_msg.id

        # 3. Сохраняем задачу в SQLite
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                INSERT INTO tasks (task_id, channel_id, message_id, department, title, author_id, worker_id, status)
                VALUES (?, ?, ?, ?, ?, ?, 0, 'open')
                """,
                (task_id, task_channel.id, board_msg_id, self.dept_key, self.task_title.value, member.id),
            )
            await db.commit()

        # 4. Отправляем панель управления внутрь рабочего канала задачи
        work_embed = discord.Embed(
            title=f"{emoji} Задача #{task_id:04d}: {self.task_title.value}",
            description=(
                f"**Отдел:** {dept_name}\n"
                f"**Заказчик:** {member.mention}\n"
                f"**Срок / Приоритет:** {self.deadline.value}\n\n"
                f"**Описание задачи:**\n{self.task_desc.value}"
            ),
            color=discord.Color.gold(),
        )
        work_embed.add_field(name="Статус", value=format_status_text("open", 0), inline=False)
        work_embed.set_footer(text="Используйте кнопки ниже для смены статуса задачи")

        await task_channel.send(
            content=(
                f"{dept_role.mention if dept_role else dept_name} | "
                f"Глава отдела: {curator_role.mention if curator_role else 'не назначен'}"
            ),
            embed=work_embed,
            view=TaskControlView(),
        )

        await interaction.followup.send(
            f"✅ Задача **#{task_id:04d}** создана!\n"
            f"Рабочий канал: {task_channel.mention}\n"
            f"Карточка добавлена в <#{board_id}>." if board_id else "⚠️ Канал доски задач (`CH_TASK_BOARD`) не найден.",
            ephemeral=True,
        )


# --- ПАНЕЛЬ В #СОСТАВЛЕНИЕ-ЗАДАЧ ---

class TaskDepartmentSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=dept_name,
                value=key,
                emoji=emoji,
                description=f"Поставить задачу для отдела: {dept_name}",
            )
            for key, (dept_name, _, emoji, _, _) in DEPARTMENTS.items()
        ]
        super().__init__(
            placeholder="Выберите отдел для постановки задачи...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="mw_task_dept_select",
        )

    async def callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Ставить задачи может только руководство и главы отделов.", ephemeral=True
            )
        await interaction.response.send_modal(TaskCreateModal(self.values[0]))


class TaskCreatePanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TaskDepartmentSelect())


# --- КНОПКИ УПРАВЛЕНИЯ ВНУТРИ КАНАЛА ЗАДАЧИ ---

class TaskControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _sync_board_message(
        self,
        guild: discord.Guild,
        board_msg_id: int,
        new_status: str,
        worker_id: int,
        color: discord.Color,
        remove_channel_link: bool = False,
    ):
        if not board_msg_id:
            return
        board_ch = guild.get_channel(_ch_id(guild, "CH_TASK_BOARD"))
        if not isinstance(board_ch, discord.TextChannel):
            return
        try:
            msg = await board_ch.fetch_message(board_msg_id)
            if msg.embeds:
                embed = msg.embeds[0]
                embed.color = color
                if remove_channel_link and embed.description:
                    lines = [line for line in embed.description.splitlines() if not line.startswith("**Рабочий канал:**")]
                    embed.description = "\n".join(lines)
                if embed.fields:
                    embed.set_field_at(0, name="Текущий статус", value=format_status_text(new_status, worker_id), inline=False)
                await msg.edit(embed=embed)
        except (discord.NotFound, discord.Forbidden):
            pass

    @discord.ui.button(label="Взять в работу", emoji="✋", style=discord.ButtonStyle.primary, custom_id="mw_task_take")
    async def btn_take(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or not guild or not isinstance(interaction.user, discord.Member):
            return

        if not is_staff(interaction.user):
            return await interaction.response.send_message("❌ Доступно только персоналу.", ephemeral=True)

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT task_id, message_id, worker_id, status FROM tasks WHERE channel_id = ?",
                (channel.id,),
            ) as cursor:
                row = await cursor.fetchone()

            if not row:
                return await interaction.response.send_message("❌ Задача не найдена в базе.", ephemeral=True)

            task_id, board_msg_id, worker_id, status = row
            if status != "open" and worker_id != 0:
                return await interaction.response.send_message(
                    f"⚠️ Эту задачу уже взял <@{worker_id}>.", ephemeral=True
                )

            await db.execute(
                "UPDATE tasks SET worker_id = ?, status = 'in_progress' WHERE task_id = ?",
                (interaction.user.id, task_id),
            )
            await db.commit()

        if interaction.message.embeds:
            embed = interaction.message.embeds[0]
            embed.color = discord.Color.blurple()
            if embed.fields:
                embed.set_field_at(0, name="Статус", value=format_status_text("in_progress", interaction.user.id), inline=False)
            await interaction.message.edit(embed=embed)

        await self._sync_board_message(guild, board_msg_id, "in_progress", interaction.user.id, discord.Color.blurple())
        await interaction.response.send_message(f"🔵 {interaction.user.mention} взял задачу **#{task_id:04d}** в работу!")

    @discord.ui.button(label="На проверку", emoji="🟣", style=discord.ButtonStyle.secondary, custom_id="mw_task_review")
    async def btn_review(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or not guild or not isinstance(interaction.user, discord.Member):
            return

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT task_id, message_id, department, author_id, worker_id FROM tasks WHERE channel_id = ?",
                (channel.id,),
            ) as cursor:
                row = await cursor.fetchone()

            if not row:
                return await interaction.response.send_message("❌ Задача не найдена в базе.", ephemeral=True)

            task_id, board_msg_id, dept_key, author_id, worker_id = row
            if interaction.user.id != worker_id and not is_boss(interaction.user):
                return await interaction.response.send_message(
                    "❌ Отправить на проверку может только назначенный исполнитель или глава отдела.", ephemeral=True
                )

            final_worker = worker_id or interaction.user.id
            await db.execute(
                "UPDATE tasks SET worker_id = ?, status = 'review' WHERE task_id = ?",
                (final_worker, task_id),
            )
            await db.commit()

        if interaction.message.embeds:
            embed = interaction.message.embeds[0]
            embed.color = discord.Color.purple()
            if embed.fields:
                embed.set_field_at(0, name="Статус", value=format_status_text("review", final_worker), inline=False)
            await interaction.message.edit(embed=embed)

        await self._sync_board_message(guild, board_msg_id, "review", final_worker, discord.Color.purple())

        curator_key = DEPARTMENTS.get(dept_key, ("", "", "", "", "ROLE_ADMIN_DS"))[4]
        curator_role = settings.resolve_role(guild, curator_key)
        await interaction.response.send_message(
            f"🟣 Задача **#{task_id:04d}** отправлена на проверку! "
            f"<@{author_id}> {curator_role.mention if curator_role else ''}"
        )

    @discord.ui.button(label="Принять (Готово)", emoji="✅", style=discord.ButtonStyle.success, custom_id="mw_task_done")
    async def btn_done(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or not guild or not isinstance(interaction.user, discord.Member):
            return

        if not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Принять выполнение задачи и закрыть канал может только глава отдела или администрация.",
                ephemeral=True,
            )

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT task_id, message_id, department, title, author_id, worker_id FROM tasks WHERE channel_id = ?",
                (channel.id,),
            ) as cursor:
                row = await cursor.fetchone()

            if not row:
                return await interaction.response.send_message("❌ Задача не найдена в базе.", ephemeral=True)

            task_id, board_msg_id, dept_key, title, author_id, worker_id = row
            await db.execute("UPDATE tasks SET status = 'done' WHERE task_id = ?", (task_id,))
            await db.commit()

        await interaction.response.send_message("✅ Задача принята! Формирую отчёт и закрываю канал...")

        await self._sync_board_message(
            guild, board_msg_id, "done", worker_id, discord.Color.green(), remove_channel_link=True
        )

        # Публикуем отчёт о выполненной задаче в #отчетность
        report_ch = guild.get_channel(_ch_id(guild, "CH_REPORTS"))
        if isinstance(report_ch, discord.TextChannel):
            dept_name, _, emoji, _, _ = DEPARTMENTS.get(dept_key, ("Отдел", "", "📌", "", ""))
            worker_text = f"<@{worker_id}>" if worker_id else "Не указан"
            report_embed = discord.Embed(
                title=f"✅ Отчёт по задаче #{task_id:04d}",
                description=(
                    f"**Задача:** {title}\n"
                    f"**Отдел:** {emoji} {dept_name}\n"
                    f"**Исполнитель:** {worker_text}\n"
                    f"**Поставил:** <@{author_id}>\n"
                    f"**Принял работу:** {interaction.user.mention}"
                ),
                color=discord.Color.green(),
                timestamp=discord.utils.utcnow(),
            )
            await report_ch.send(embed=report_embed)

        await channel.delete(reason=f"Задача #{task_id:04d} выполнена и принята ({interaction.user})")

    @discord.ui.button(label="Удалить", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="mw_task_delete")
    async def btn_delete(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        guild = interaction.guild
        if not isinstance(channel, discord.TextChannel) or not guild or not isinstance(interaction.user, discord.Member):
            return

        if not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Удалить задачу может только руководство или глава отдела.", ephemeral=True
            )

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT task_id, message_id FROM tasks WHERE channel_id = ?",
                (channel.id,),
            ) as cursor:
                row = await cursor.fetchone()

            if row:
                task_id, board_msg_id = row
                await db.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
                await db.commit()

                if board_msg_id:
                    board_ch = guild.get_channel(_ch_id(guild, "CH_TASK_BOARD"))
                    if isinstance(board_ch, discord.TextChannel):
                        try:
                            msg = await board_ch.fetch_message(board_msg_id)
                            await msg.delete()
                        except (discord.NotFound, discord.Forbidden):
                            pass

        await interaction.response.send_message("🗑️ Задача отменена, канал удаляется...")
        await channel.delete(reason=f"Задача отменена пользователем {interaction.user}")


# --- ОСНОВНОЙ COG ---

class TasksCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(TaskCreatePanelView())
        self.bot.add_view(TaskControlView())

    @commands.command(name="задачи")
    async def send_task_panel(self, ctx: commands.Context):
        """Отправляет панель постановки задач в текущий канал (для #составление-задач)."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        cat_id = _ch_id(ctx.guild, "CAT_TASKS")
        board_id = _ch_id(ctx.guild, "CH_TASK_BOARD")
        cat_obj = ctx.guild.get_channel(cat_id)
        cat_label = f"«{cat_obj.name}»" if cat_obj else "«Состав проекта»"
        board_mention = f"<#{board_id}>" if board_id else "`CH_TASK_BOARD (не найден)`"

        embed = discord.Embed(
            title="🖊️ Постановка задач команде MineWand",
            description=(
                "Выберите нужный отдел в меню ниже, чтобы составить техническое задание:\n\n"
                "⚙️ **Тех. Администраторы** — настройка сборок, плагинов, серверов и фиксы\n"
                "🏗️ **Строители** — постройки, спавн, данжи и терраформинг\n"
                "🛡️ **Модераторы** — проверка правил, ивенты и работа с комьюнити\n"
                "🧪 **Тестеры** — тестирование обновлений и поиск багов\n\n"
                f"После создания бот откроет приватный канал в категории {cat_label} и разместит карточку в {board_mention}."
            ),
            color=discord.Color.gold(),
        )
        await ctx.send(embed=embed, view=TaskCreatePanelView())
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(TasksCog(bot))
