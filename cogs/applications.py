import time
import asyncio
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks
import config
from database import DB_PATH, next_counter
from utils.checks import is_boss

# Настройки анкет:
# key: (Название, ID канала анкеты, ID выдаваемой роли, ID временной роли доступа, ID главы отдела, список вопросов)
FORMS_CONFIG = {
    "moderator": (
        "Модератор",
        config.CH_FORM_MOD,
        config.ROLE_MODERATOR,
        config.ROLE_APPLY_MOD,
        config.ROLE_CURATOR_MOD,  # Принимает только Гл. Модер (+ Владелец / Админ)
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "Сколько времени вы играете на сервере?",
            "Был ли у вас опыт модерации на других проектах? Если да, то где?",
            "Сколько часов в день вы готовы уделять слежке за порядком?",
            "Как вы поступите, если ваш друг нарушит правила сервера при вас?",
            "Оцените свою стрессоустойчивость и знание правил проекта от 1 до 10.",
        ],
    ),
    "builder": (
        "Билдер",
        config.CH_FORM_BUILDER,
        config.ROLE_BUILDER,
        config.ROLE_APPLY_BUILDER,
        config.ROLE_CURATOR_BUILDER,  # Принимает только Гл. Билдер (+ Владелец / Админ)
        [
            "Ваше настоящее имя?",
            "Ваш возраст?",
            "Сколько времени вы играете на сервере?",
            "Сколько банов/киков/мутов вы получили за всю игру на сервере?",
            "Какой стиль строительства вы любите больше всего?",
            "Вы умеете строить в стиле средневековья?",
            "Какие фэнтези фильмы/сериалы/мультфильмы вы смотрели?",
            "Отправьте нам скриншоты ваших лучших построек (можно прикрепить картинку или ссылку).",
        ],
    ),
    "techadmin": (
        "Тех. Админ",
        config.CH_FORM_TECH_ADMIN,
        config.ROLE_TECH_ADMIN,
        config.ROLE_APPLY_TECH_ADMIN,
        config.ROLE_LEAD_TECH_ADMIN,  # Принимает только Гл. Тех. Админ (+ Владелец / Админ)
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "Какой у вас опыт настройки сборок Minecraft (Paper/Velocity/BungeeCord), плагинов и Linux VDS?",
            "Приходилось ли вам оптимизировать TPS, настраивать базы данных (MySQL/Redis) и защиту от крашей?",
            "Примеры проектов, где вы работали техническим администратором:",
            "Сколько времени в неделю готовы уделять проекту?",
        ],
    ),
    "tester": (
        "Тестер",
        config.CH_FORM_TESTER,
        config.ROLE_TESTER,
        config.ROLE_APPLY_TESTER,
        config.ROLE_LEAD_TECH_ADMIN,  # Принимает Гл. Тех. Админ (+ Владелец / Админ)
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "Сколько времени вы знакомы с проектом MineWand?",
            "Есть ли у вас опыт поиска багов, дюпов или тестирования сборок/плагинов?",
            "Какие версии Minecraft и моды/клиенты вы используете?",
            "Сколько времени в неделю вы готовы уделять тестам?",
        ],
    ),
}


def can_review_role(member: discord.Member, role_key: str) -> bool:
    """Строгая проверка прав: Владелец / Администратор либо строго профильный глава отдела."""
    if role_key not in FORMS_CONFIG:
        return False

    if member.id == member.guild.owner_id or member.guild_permissions.administrator:
        return True

    member_role_ids = {r.id for r in member.roles}
    top_admins = {
        getattr(config, "ROLE_OWNER", 0),
        getattr(config, "ROLE_ADMIN_DS", 0),
    }
    if member_role_ids.intersection(top_admins):
        return True

    required_head_role_id = FORMS_CONFIG[role_key][4]
    return required_head_role_id in member_role_ids


def get_reviewer_error_text(role_key: str) -> str:
    role_title, _, _, _, head_role_id, _ = FORMS_CONFIG[role_key]
    return (
        f"❌ Рассматривать заявку на должность **{role_title}** может только "
        f"<@&{head_role_id}>, <@&{config.ROLE_ADMIN_DS}> или <@&{config.ROLE_OWNER}>."
    )


async def send_app_log(guild: discord.Guild, embed: discord.Embed):
    logs_id = getattr(config, "CH_LOGS", 0)
    if not logs_id:
        return
    ch = guild.get_channel(logs_id)
    if isinstance(ch, discord.TextChannel):
        try:
            await ch.send(embed=embed)
        except discord.Forbidden:
            pass


# --- ПАНЕЛЬ ВЫБОРА ДОЛЖНОСТИ В КАНАЛЕ #ЗАЯВКА ---

class RequestAccessView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _grant_access(self, interaction: discord.Interaction, role_key: str):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        role_title, form_channel_id, target_role_id, apply_role_id, _, _ = FORMS_CONFIG[role_key]

        if any(r.id == target_role_id for r in member.roles):
            return await interaction.response.send_message(
                f"✅ У вас уже есть должность **{role_title}**!", ephemeral=True
            )

        now = time.time()

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT expires_at, cooldown_until, active FROM apply_access WHERE user_id = ? AND role_key = ?",
                (member.id, role_key),
            ) as cursor:
                row = await cursor.fetchone()

        if row:
            expires_at, cooldown_until, active = row
            if active == 1 and now < expires_at:
                left_min = max(1, int((expires_at - now) // 60))
                return await interaction.response.send_message(
                    f"⏳ У вас уже открыт доступ в канал <#{form_channel_id}>!\n"
                    f"Осталось **{left_min} мин.** до автоматического закрытия.",
                    ephemeral=True,
                )
            if now < cooldown_until:
                return await interaction.response.send_message(
                    f"❌ Повторный запрос доступа на должность **{role_title}** будет возможен "
                    f"{discord.utils.format_dt(discord.utils.utcnow() + discord.utils.timedelta(seconds=int(cooldown_until - now)), style='R')}.",
                    ephemeral=True,
                )

        apply_role = guild.get_role(apply_role_id)
        if not apply_role:
            return await interaction.response.send_message(
                "❌ Ошибка конфигурации: временная роль доступа не найдена. Сообщите администрации.",
                ephemeral=True,
            )

        try:
            await member.add_roles(apply_role, reason=f"Выдан доступ на 30 мин к анкете ({role_title})")
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ У бота не хватает прав для выдачи роли доступа. Проверьте иерархию ролей.",
                ephemeral=True,
            )

        expires_at = now + 30 * 60
        cooldown_until = now + 24 * 3600

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                INSERT INTO apply_access (user_id, role_key, expires_at, cooldown_until, active)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT(user_id, role_key) DO UPDATE SET
                    expires_at = excluded.expires_at,
                    cooldown_until = excluded.cooldown_until,
                    active = 1
                """,
                (member.id, role_key, expires_at, cooldown_until),
            )
            await db.commit()

        await interaction.response.send_message(
            f"✅ Вам открыт доступ в канал <#{form_channel_id}> на **30 минут**!\n"
            f"Перейдите туда и нажмите **«Подать заявку»**, чтобы пройти опрос в ЛС с ботом.",
            ephemeral=True,
        )

    @discord.ui.button(label="Модератор", emoji="🛡️", style=discord.ButtonStyle.primary, custom_id="mw_req_mod")
    async def btn_mod(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "moderator")

    @discord.ui.button(label="Билдер", emoji="🏗️", style=discord.ButtonStyle.primary, custom_id="mw_req_builder")
    async def btn_builder(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "builder")

    @discord.ui.button(label="Тестер", emoji="🧪", style=discord.ButtonStyle.primary, custom_id="mw_req_tester")
    async def btn_tester(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "tester")

    @discord.ui.button(label="Тех. Админ", emoji="⚙️", style=discord.ButtonStyle.primary, custom_id="mw_req_techadmin")
    async def btn_techadmin(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "techadmin")


# --- МОДАЛЬНОЕ ОКНО ПРИЧИНЫ ОТКАЗА ---

class RejectReasonModal(discord.ui.Modal, title="Отклонение заявки"):
    reason = discord.ui.TextInput(
        label="Причина отказа",
        style=discord.TextStyle.paragraph,
        placeholder="Укажите причину отказа (она придёт кандидату в ЛС)...",
        min_length=3,
        max_length=500,
        required=True,
    )

    def __init__(self, message: discord.Message, candidate_id: int, role_key: str):
        super().__init__()
        self.message = message
        self.candidate_id = candidate_id
        self.role_key = role_key

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member):
            return

        if not can_review_role(interaction.user, self.role_key):
            return await interaction.response.send_message(
                get_reviewer_error_text(self.role_key),
                ephemeral=True,
            )

        role_title, _, _, apply_role_id, _, _ = FORMS_CONFIG[self.role_key]
        reject_reason = self.reason.value.strip()

        candidate = guild.get_member(self.candidate_id)
        if candidate:
            apply_role = guild.get_role(apply_role_id)
            if apply_role and apply_role in candidate.roles:
                try:
                    await candidate.remove_roles(apply_role, reason=f"Заявка отклонена ({interaction.user})")
                except discord.Forbidden:
                    pass

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE apply_access SET active = 0 WHERE user_id = ? AND role_key = ?",
                (self.candidate_id, self.role_key),
            )
            await db.commit()

        embeds = self.message.embeds
        if embeds:
            embeds[-1].color = discord.Color.red()
            embeds[-1].add_field(
                name="❌ Отклонено",
                value=f"Отклонил: {interaction.user.mention}\n**Причина:** {reject_reason}",
                inline=False,
            )

        disabled_view = discord.ui.View()
        disabled_view.add_item(
            discord.ui.Button(label="DENY (Отклонено)", emoji="❌", style=discord.ButtonStyle.danger, disabled=True)
        )
        await self.message.edit(embeds=embeds, view=disabled_view)

        if self.message.thread:
            name = candidate.name if candidate else str(self.candidate_id)
            try:
                await self.message.thread.edit(name=f"Отклонено {name}"[:100], archived=True)
            except discord.Forbidden:
                pass

        if candidate:
            try:
                await candidate.send(
                    embed=discord.Embed(
                        title=f"❌ Ваша заявка на должность «{role_title}» отклонена",
                        description=f"**Рассмотрел:** {interaction.user.mention}\n**Причина:** {reject_reason}",
                        color=discord.Color.red(),
                    )
                )
            except discord.Forbidden:
                pass

        await send_app_log(
            guild,
            discord.Embed(
                title="📋 Заявка отклонена",
                description=(
                    f"**Кандидат:** <@{self.candidate_id}> (`{self.candidate_id}`)\n"
                    f"**Должность:** {role_title}\n"
                    f"**Отклонил:** {interaction.user.mention}\n"
                    f"**Причина:** {reject_reason}"
                ),
                color=discord.Color.red(),
                timestamp=discord.utils.utcnow(),
            ),
        )

        await interaction.response.send_message("❌ Заявка отклонена, кандидат уведомлён.", ephemeral=True)


# --- КНОПКИ В КАНАЛЕ #ПРИЕМ-ЗАЯВОК (DYNAMIC ITEMS) ---

class AppAcceptButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mw_app_ok:(?P<user_id>\d+):(?P<role_key>[a-z]+)",
):
    def __init__(self, candidate_id: int, role_key: str):
        super().__init__(
            discord.ui.Button(
                label="ACCEPT",
                emoji="✅",
                style=discord.ButtonStyle.success,
                custom_id=f"mw_app_ok:{candidate_id}:{role_key}",
            )
        )
        self.candidate_id = candidate_id
        self.role_key = role_key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["user_id"]), match["role_key"])

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member):
            return

        if not can_review_role(interaction.user, self.role_key):
            return await interaction.response.send_message(
                get_reviewer_error_text(self.role_key),
                ephemeral=True,
            )

        role_title, _, target_role_id, apply_role_id, _, _ = FORMS_CONFIG[self.role_key]
        candidate = guild.get_member(self.candidate_id)
        if not candidate:
            return await interaction.response.send_message("❌ Кандидат вышел с сервера.", ephemeral=True)

        target_role = guild.get_role(target_role_id)
        if target_role:
            try:
                await candidate.add_roles(target_role, reason=f"Заявка одобрена ({interaction.user})")
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "❌ Ошибка прав: поставьте роль бота выше выдаваемой роли.", ephemeral=True
                )

        apply_role = guild.get_role(apply_role_id)
        if apply_role and apply_role in candidate.roles:
            try:
                await candidate.remove_roles(apply_role, reason=f"Заявка одобрена ({interaction.user})")
            except discord.Forbidden:
                pass

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE apply_access SET active = 0 WHERE user_id = ? AND role_key = ?",
                (self.candidate_id, self.role_key),
            )
            await db.commit()

        embeds = interaction.message.embeds
        if embeds:
            embeds[-1].color = discord.Color.green()
            embeds[-1].add_field(
                name="✅ Принято",
                value=f"Принял: {interaction.user.mention}\nРоль: {target_role.mention if target_role else role_title}",
                inline=False,
            )

        disabled_view = discord.ui.View()
        disabled_view.add_item(
            discord.ui.Button(label="ACCEPTED", emoji="✅", style=discord.ButtonStyle.success, disabled=True)
        )
        await interaction.message.edit(embeds=embeds, view=disabled_view)

        if interaction.message.thread:
            try:
                await interaction.message.thread.edit(name=f"Принято {candidate.name}"[:100])
            except discord.Forbidden:
                pass

        try:
            await candidate.send(
                embed=discord.Embed(
                    title=f"🎉 Ваша заявка на должность «{role_title}» одобрена!",
                    description=(
                        f"**Принял:** {interaction.user.mention}\n"
                        f"Ознакомьтесь с <#{config.CH_REGULATIONS}> и <#{config.CH_HANDBOOK}>."
                    ),
                    color=discord.Color.green(),
                )
            )
        except discord.Forbidden:
            pass

        await send_app_log(
            guild,
            discord.Embed(
                title="📋 Заявка одобрена",
                description=(
                    f"**Кандидат:** {candidate.mention} (`{candidate.id}`)\n"
                    f"**Должность:** {role_title}\n"
                    f"**Принял:** {interaction.user.mention}"
                ),
                color=discord.Color.green(),
                timestamp=discord.utils.utcnow(),
            ),
        )

        await interaction.response.send_message(
            f"✅ Пользователь {candidate.mention} принят на должность **{role_title}**!", ephemeral=True
        )


class AppDenyButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mw_app_no:(?P<user_id>\d+):(?P<role_key>[a-z]+)",
):
    def __init__(self, candidate_id: int, role_key: str):
        super().__init__(
            discord.ui.Button(
                label="DENY",
                emoji="❌",
                style=discord.ButtonStyle.danger,
                custom_id=f"mw_app_no:{candidate_id}:{role_key}",
            )
        )
        self.candidate_id = candidate_id
        self.role_key = role_key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["user_id"]), match["role_key"])

    async def callback(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not can_review_role(interaction.user, self.role_key):
            return await interaction.response.send_message(
                get_reviewer_error_text(self.role_key),
                ephemeral=True,
            )
        await interaction.response.send_modal(
            RejectReasonModal(interaction.message, self.candidate_id, self.role_key)
        )


class ApplicationReviewView(discord.ui.View):
    def __init__(self, candidate_id: int, role_key: str):
        super().__init__(timeout=None)
        self.add_item(AppAcceptButton(candidate_id, role_key))
        self.add_item(AppDenyButton(candidate_id, role_key))


# --- КНОПКА «ПОДАТЬ ЗАЯВКУ» В КАНАЛАХ АНКЕТ ---

class ApplyStartButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"mw_apply_start:(?P<role_key>[a-z]+)",
):
    def __init__(self, role_key: str):
        super().__init__(
            discord.ui.Button(
                label="Подать заявку",
                emoji="📝",
                style=discord.ButtonStyle.success,
                custom_id=f"mw_apply_start:{role_key}",
            )
        )
        self.role_key = role_key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["role_key"])

    async def callback(self, interaction: discord.Interaction):
        cog: ApplicationsCog | None = interaction.client.get_cog("ApplicationsCog")  # type: ignore
        if cog:
            await cog.start_dm_application(interaction, self.role_key)


class ApplyStartView(discord.ui.View):
    def __init__(self, role_key: str):
        super().__init__(timeout=None)
        self.add_item(ApplyStartButton(role_key))


# --- ОСНОВНОЙ COG ---

class ApplicationsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_users: set[int] = set()
        self.bot.add_view(RequestAccessView())
        self.bot.add_dynamic_items(ApplyStartButton, AppAcceptButton, AppDenyButton)
        self.check_expired_access.start()

    def cog_unload(self):
        self.check_expired_access.cancel()

    @tasks.loop(seconds=30)
    async def check_expired_access(self):
        now = time.time()
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute(
                "SELECT user_id, role_key FROM apply_access WHERE active = 1 AND expires_at <= ?",
                (now,),
            ) as cursor:
                expired = await cursor.fetchall()

            if not expired:
                return

            await db.execute(
                "UPDATE apply_access SET active = 0 WHERE active = 1 AND expires_at <= ?",
                (now,),
            )
            await db.commit()

        for user_id, role_key in expired:
            if role_key not in FORMS_CONFIG:
                continue
            apply_role_id = FORMS_CONFIG[role_key][3]
            for guild in self.bot.guilds:
                member = guild.get_member(user_id)
                role = guild.get_role(apply_role_id)
                if member and role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Истекли 30 минут доступа к анкете")
                    except discord.Forbidden:
                        pass

    @check_expired_access.before_loop
    async def before_check_expired(self):
        await self.bot.wait_until_ready()

    async def start_dm_application(self, interaction: discord.Interaction, role_key: str):
        member = interaction.user
        guild = interaction.guild
        if not guild or not isinstance(member, discord.Member) or role_key not in FORMS_CONFIG:
            return

        role_title, _, target_role_id, apply_role_id, head_role_id, questions = FORMS_CONFIG[role_key]

        if any(r.id == target_role_id for r in member.roles):
            return await interaction.response.send_message(
                f"✅ У вас уже есть должность **{role_title}**!", ephemeral=True
            )

        if member.id in self.active_users:
            return await interaction.response.send_message(
                "⏳ Вы уже заполняете анкету в личных сообщениях! Завершите её или напишите `отмена`.",
                ephemeral=True,
            )

        try:
            dm = await member.create_dm()
            await dm.send(
                embed=discord.Embed(
                    title=f"📝 Анкета на должность: {role_title}",
                    description=(
                        f"Отвечайте на вопросы по очереди в этом чате.\n"
                        f"Всего вопросов: **{len(questions)}**.\n"
                        f"Чтобы прервать заполнение, напишите `отмена`. \n"
                        f"# :bangbang: Внимание! Некорректное заполнение заявки влечёт за собой отклонение заявки :bangbang: "
                    ),
                    color=discord.Color.blurple(),
                )
            )
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ Не удалось написать вам в ЛС! Разрешите личные сообщения от участников сервера в настройках Discord.",
                ephemeral=True,
            )

        self.active_users.add(member.id)
        await interaction.response.send_message(
            f"📩 Анкета на должность **{role_title}** отправлена вам в личные сообщения!",
            ephemeral=True,
        )

        answers: list[tuple[str, str]] = []
        try:
            for idx, question in enumerate(questions, start=1):
                await dm.send(f"**Вопрос {idx}/{len(questions)}:** {question}")

                def check(m: discord.Message) -> bool:
                    return m.author.id == member.id and m.channel.id == dm.id

                msg = await self.bot.wait_for("message", check=check, timeout=1800)
                if msg.content.strip().lower() in ("отмена", "cancel"):
                    await dm.send("❌ Заполнение анкеты отменено.")
                    return

                ans_text = msg.content.strip()
                if msg.attachments:
                    att_urls = "\n".join(a.url for a in msg.attachments)
                    ans_text = f"{ans_text}\n{att_urls}".strip()

                answers.append((question, ans_text or "—"))

            apply_role = guild.get_role(apply_role_id)
            if apply_role and apply_role in member.roles:
                try:
                    await member.remove_roles(apply_role, reason="Анкета успешно заполнена")
                except discord.Forbidden:
                    pass

            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "UPDATE apply_access SET active = 0 WHERE user_id = ? AND role_key = ?",
                    (member.id, role_key),
                )
                await db.commit()

            review_channel = guild.get_channel(config.CH_APP_REVIEW)
            if not isinstance(review_channel, discord.TextChannel):
                await dm.send("⚠️ Канал проверки заявок временно недоступен. Обратитесь к администрации.")
                return

            app_num = await next_counter("applications")
            embed = discord.Embed(
                title=f"📋 Заявка #{app_num} • {role_title}",
                description=(
                    f"**Кандидат:** {member.mention} (`{member}` / `{member.id}`)\n"
                    f"**На аккаунте с:** {discord.utils.format_dt(member.created_at, style='D')}\n"
                    f"**На сервере с:** {discord.utils.format_dt(member.joined_at, style='R') if member.joined_at else '—'}\n"
                    f"**Рассматривает:** <@&{head_role_id}>"
                ),
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_thumbnail(url=member.display_avatar.url)

            for q_text, a_text in answers[:20]:
                embed.add_field(name=q_text[:256], value=a_text[:1024], inline=False)

            embed.set_footer(text=f"ID кандидата: {member.id} • Отдел: {role_key}")

            ping_text = f"<@&{head_role_id}>" if head_role_id else None
            sent_msg = await review_channel.send(
                content=ping_text,
                embed=embed,
                view=ApplicationReviewView(member.id, role_key),
            )

            try:
                await sent_msg.create_thread(
                    name=f"Заявка #{app_num} — {member.name}"[:100],
                    auto_archive_duration=10080,
                )
            except discord.Forbidden:
                pass

            await dm.send(
                embed=discord.Embed(
                    title="✅ Анкета успешно отправлена!",
                    description=(
                        f"Ваша заявка **#{app_num}** на должность **{role_title}** передана "
                        f"руководству отдела. Ожидайте ответа в личных сообщениях."
                    ),
                    color=discord.Color.green(),
                )
            )

        except asyncio.TimeoutError:
            await dm.send("⏰ Время на заполнение анкеты (30 минут) истекло. Вы можете запросить доступ заново.")
        finally:
            self.active_users.discard(member.id)

    @app_commands.command(name="setup_applications", description="Опубликовать панели набора и кнопки подачи заявок")
    @app_commands.default_permissions(administrator=True)
    async def setup_applications(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return

        if not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Недостаточно прав для использования этой команды.",
                ephemeral=True,
            )

        main_ch = interaction.guild.get_channel(config.CH_APPLICATIONS)
        if isinstance(main_ch, discord.TextChannel):
            main_embed = discord.Embed(
                title="🪪 Набор в команду проекта MineWand",
                description=(
                    "Хочешь развивать сервер вместе с нами? Выбери интересующую должность ниже!\n\n"
                    "🛡️ **Модератор** — слежка за порядком и помощь игрокам\n"
                    "🏗️ **Билдер** — строительство локаций, спавнов и ивент-зон\n"
                    "🧪 **Тестер** — поиск багов, дюпов и проверка обновлений\n"
                    "⚙️ **Тех. Админ** — настройка сборок, плагинов, серверов и оптимизация\n\n"
                    "*После нажатия откроется доступ в канал анкетирования на **30 минут**.*"
                ),
                color=discord.Color.blurple(),
            )
            main_embed.set_footer(text="MineWand Recruitment • Нажмите на кнопку нужного отдела")
            await main_ch.send(embed=main_embed, view=RequestAccessView())

        sent_forms: set[int] = set()
        for role_key, (role_title, form_ch_id, _, _, _, _) in FORMS_CONFIG.items():
            if not form_ch_id or form_ch_id in sent_forms:
                continue
            form_ch = interaction.guild.get_channel(form_ch_id)
            if isinstance(form_ch, discord.TextChannel):
                sent_forms.add(form_ch_id)
                f_embed = discord.Embed(
                    title=f"📝 Анкетирование • {role_title}",
                    description=(
                        "Нажмите на зелёную кнопку **«Подать заявку»** ниже.\n"
                        "Бот отправит вам вопросы в личные сообщения — убедитесь, что ЛС от участников сервера открыты."
                    ),
                    color=discord.Color.green(),
                )
                await form_ch.send(embed=f_embed, view=ApplyStartView(role_key))

        await interaction.response.send_message(
            "✅ Панель выбора должностей и кнопки в каналах анкет опубликованы!",
            ephemeral=True,
        )

    @app_commands.command(name="reset_apply_cooldown", description="Сбросить кулдаун подачи заявки для участника")
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(member="Участник сервера", role_key="Код должности (moderator, builder, techadmin, tester)")
    async def reset_apply_cooldown(self, interaction: discord.Interaction, member: discord.Member, role_key: str):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Недостаточно прав для использования этой команды.",
                ephemeral=True,
            )

        role_key = role_key.lower().strip()
        if role_key not in FORMS_CONFIG:
            return await interaction.response.send_message(
                f"❌ Неверный код должности. Доступные: `{', '.join(FORMS_CONFIG.keys())}`",
                ephemeral=True,
            )

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "DELETE FROM apply_access WHERE user_id = ? AND role_key = ?",
                (member.id, role_key),
            )
            await db.commit()

        apply_role_id = FORMS_CONFIG[role_key][3]
        apply_role = interaction.guild.get_role(apply_role_id) if interaction.guild else None
        if apply_role and apply_role in member.roles:
            try:
                await member.remove_roles(apply_role, reason=f"Сброс кулдауна ({interaction.user})")
            except discord.Forbidden:
                pass

        await interaction.response.send_message(
            f"✅ Кулдаун заявки **{FORMS_CONFIG[role_key][0]}** для {member.mention} сброшен.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ApplicationsCog(bot))
