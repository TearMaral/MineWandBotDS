import time
import asyncio
import aiosqlite
import discord
from discord.ext import commands, tasks
import config
from database import DB_PATH, next_counter
from utils.checks import is_boss

# Настройки анкет:
# key: (Название, ID канала, ID целевой роли, ID временной роли "Заявка ...", ID куратора, список вопросов)
FORMS_CONFIG = {
    "moderator": (
        "Модератор",
        config.CH_FORM_MOD,
        config.ROLE_MODERATOR,
        config.ROLE_APPLY_MOD,
        config.ROLE_CURATOR_MOD,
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
        config.ROLE_CURATOR_BUILDER,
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
    "tester": (
        "Тестер",
        config.CH_FORM_TESTER,
        config.ROLE_TESTER,
        config.ROLE_APPLY_TESTER,
        config.ROLE_LEAD_TECH_ADMIN,
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "Сколько времени вы знакомы с проектом MineWand?",
            "Есть ли у вас опыт поиска багов, дюпов или тестирования сборок/плагинов?",
            "Какие версии Minecraft и моды/клиенты вы используете?",
            "Сколько времени в неделю вы готовы уделять тестам?",
        ],
    ),
    "coder": (
        "Разработчик",
        config.CH_FORM_CODER,
        config.ROLE_CODER,
        config.ROLE_APPLY_CODER,
        config.ROLE_CURATOR_CODER,
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "С какими языками программирования и API вы работаете (Java, Paper/Spigot, Python и т.д.)?",
            "Сколько лет/месяцев вы занимаетесь разработкой?",
            "Прикрепите ссылку на ваш GitHub / портфолио или примеры работ.",
            "Сколько времени в неделю вы готовы уделять разработке для MineWand?",
        ],
    ),
}


def can_review_role(member: discord.Member, role_key: str) -> bool:
    if member.id == member.guild.owner_id or member.guild_permissions.administrator:
        return True
    member_role_ids = {r.id for r in member.roles}
    if config.ROLE_ADMIN_DS in member_role_ids or getattr(config, "ROLE_OWNER", 0) in member_role_ids:
        return True
    if role_key in ("coder", "tester"):
        tech_reviewers = {config.ROLE_CURATOR_CODER, config.ROLE_LEAD_TECH_ADMIN, config.ROLE_TECH_ADMIN}
        return bool(member_role_ids.intersection(tech_reviewers))
    curator_id = FORMS_CONFIG[role_key][4]
    return curator_id in member_role_ids


# --- ПАНЕЛЬ ВЫБОРА ДОЛЖНОСТИ В КАНАЛЕ #ЗАЯВКА (30 МИН ДОСТУП + 24 Ч КУЛДАУН) ---

class RequestAccessView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _grant_access(self, interaction: discord.Interaction, role_key: str):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        role_title, form_channel_id, target_role_id, apply_role_id, _, _ = FORMS_CONFIG[role_key]

        # 1. Проверяем, нет ли уже этой должности
        if any(r.id == target_role_id for r in member.roles):
            return await interaction.response.send_message(
                f"✅ У вас уже есть должность **{role_title}**!", ephemeral=True
            )

        now = time.time()

        # 2. Проверяем активный доступ и 24-часовой кулдаун в SQLite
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

        expires_at = now + 30 * 60       # 30 минут доступа
        cooldown_until = now + 24 * 3600  # 24 часа кулдаун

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

    @discord.ui.button(label="Разработчик", emoji="💻", style=discord.ButtonStyle.primary, custom_id="mw_req_coder")
    async def btn_coder(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "coder")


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
        if not guild:
            return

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
                "❌ Рассматривать эту заявку может только профильный куратор или администрация.",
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
                "❌ Рассматривать эту заявку может только профильный куратор или администрация.",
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
        """Каждые 30 секунд проверяет, у кого истекли 30 минут доступа к каналу анкеты."""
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
        if not guild or not isinstance(member, discord.Member):
            return

        role_title, _, target_role_id, apply_role_id, curator_role_id, questions = FORMS_CONFIG[role_key]

        if any(r.id == target_role_id for r in member.roles):
            return await interaction.response.send_message(
                f"✅ У вас уже есть роль **{role_title}**!", ephemeral=True
            )

        if member.id in self.active_users:
            return await interaction.response.send_message(
                "⏳ Вы уже заполняете анкету в личных сообщениях с ботом! Напишите `отмена` в ЛС, чтобы прервать.",
                ephemeral=True,
            )

        try:
            dm_channel = await member.create_dm()
            intro_embed = discord.Embed(
                title=f"📝 Анкета на должность: {role_title}",
                description=(
                    "⚠️ **Внимание! При неправильном заполнении заявки она автоматически будет отклонена.**\n\n"
                    f"Вам предстоит поочерёдно ответить на **{len(questions)}** вопросов.\n"
                    "На каждый ответ даётся до 10 минут. Чтобы прервать заполнение, напишите `отмена`."
                ),
                color=discord.Color.blurple(),
            )
            await dm_channel.send(embed=intro_embed)
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ **Не удалось отправить вам личное сообщение!**\n"
                "Откройте ЛС от участников сервера в настройках конфиденциальности Discord и нажмите кнопку снова.",
                ephemeral=True,
            )

        await interaction.response.send_message(
            "📩 Я отправил вопросы вам в **личные сообщения**! Перейдите в ЛС с ботом.",
            ephemeral=True,
        )

        self.active_users.add(member.id)
        start_time = time.time()
        answers: list[tuple[str, str]] = []
        image_urls: list[str] = []

        def check(m: discord.Message) -> bool:
            return m.author.id == member.id and m.channel.id == dm_channel.id

        try:
            for idx, question in enumerate(questions, start=1):
                q_embed = discord.Embed(
                    title=f"Вопрос {idx} из {len(questions)}",
                    description=f"**{question}**",
                    color=discord.Color.dark_theme(),
                )
                await dm_channel.send(embed=q_embed)

                try:
                    reply: discord.Message = await self.bot.wait_for("message", check=check, timeout=600)
                except asyncio.TimeoutError:
                    await dm_channel.send("⏰ Время на ответ истекло (10 минут). Заполнение анкеты отменено.")
                    return

                if reply.content.strip().lower() in ("отмена", "cancel"):
                    await dm_channel.send("✖️ Заполнение анкеты отменено.")
                    return

                parts = []
                if reply.content.strip():
                    parts.append(reply.content.strip())
                for att in reply.attachments:
                    parts.append(att.url)
                    if att.content_type and att.content_type.startswith("image/"):
                        image_urls.append(att.url)

                answer_text = "\n".join(parts) if parts else "—"
                answers.append((question, answer_text))

            elapsed_sec = max(1, int(time.time() - start_time))
            duration_str = f"{elapsed_sec}s" if elapsed_sec < 60 else f"{elapsed_sec // 60}m {elapsed_sec % 60}s"
            app_num = await next_counter("applications")

            answers_embed = discord.Embed(
                title=f"📋 Анкета: {role_title}",
                color=discord.Color.dark_embed(),
            )
            for q_text, a_text in answers:
                safe_ans = a_text[:1000].replace("```", "'''")
                answers_embed.add_field(
                    name=q_text[:256],
                    value=f"```{safe_ans}```",
                    inline=False,
                )

            joined_str = (
                f"{discord.utils.format_dt(member.joined_at, style='d')} "
                f"({discord.utils.format_dt(member.joined_at, style='R')})"
                if member.joined_at
                else "Неизвестно"
            )
            created_str = (
                f"{discord.utils.format_dt(member.created_at, style='d')} "
                f"({discord.utils.format_dt(member.created_at, style='R')})"
            )

            info_embed = discord.Embed(
                title=f"Sent {discord.utils.format_dt(discord.utils.utcnow(), style='R')}",
                description=(
                    f"⏳ **completed in:** `{duration_str}`\n"
                    f"📥 **joined server:** {joined_str}\n"
                    f"🎂 **user created:** {created_str}\n"
                    f"[{member.mention}]"
                ),
                color=discord.Color.blurple(),
            )
            info_embed.set_thumbnail(url=member.display_avatar.url)
            if image_urls:
                info_embed.set_image(url=image_urls[0])
            info_embed.set_footer(text=f"# {app_num} - {member.name} ID {member.id}")

            review_channel = guild.get_channel(config.CH_APP_REVIEW)
            if isinstance(review_channel, discord.TextChannel):
                ping = f"<@&{curator_role_id}>"
                if role_key in ("coder", "tester"):
                    ping += f" <@&{config.ROLE_LEAD_TECH_ADMIN}> <@&{config.ROLE_TECH_ADMIN}>"
                if curator_role_id != config.ROLE_ADMIN_DS:
                    ping += f" <@&{config.ROLE_ADMIN_DS}>"

                msg = await review_channel.send(
                    content=ping,
                    embeds=[answers_embed, info_embed],
                    view=ApplicationReviewView(member.id, role_key),
                )
                try:
                    await msg.create_thread(name=f"{member.name}"[:100], auto_archive_duration=10080)
                except discord.Forbidden:
                    pass

            # Сразу снимаем временную роль доступа после успешной отправки анкеты
            apply_role = guild.get_role(apply_role_id)
            if apply_role and apply_role in member.roles:
                try:
                    await member.remove_roles(apply_role, reason="Анкета успешно заполнена и отправлена")
                except discord.Forbidden:
                    pass

            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "UPDATE apply_access SET active = 0 WHERE user_id = ? AND role_key = ?",
                    (member.id, role_key),
                )
                await db.commit()

            await dm_channel.send(
                "✅ **Ваша заявка успешно отправлена на рассмотрение!**\n"
                "Доступ к каналу анкеты закрыт. Ожидайте решения куратора — результат придёт вам в личные сообщения."
            )
        finally:
            self.active_users.discard(member.id)

    @commands.command(name="анкеты")
    async def deploy_all_forms(self, ctx: commands.Context):
        """Публикует панель выбора должности в #заявка и кнопки старта во все 4 канала анкет."""
        if not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        # 1. Публикуем главную панель в #заявка (как в YAGPDB на скриншоте)
        main_app_ch = ctx.guild.get_channel(config.CH_APPLICATIONS)
        if isinstance(main_app_ch, discord.TextChannel):
            main_embed = discord.Embed(
                title="Набор в команду проекта",
                description=(
                    "Выберите интересующую вас должность ниже.\n\n"
                    "После нажатия вам откроется специальный канал для подачи анкеты на **30 минут**. "
                    "Успейте заполнить заявку до закрытия доступа.\n\n"
                    "🛡️ **Модератор** — поддержание порядка и помощь игрокам\n"
                    "🏗️ **Билдер** — строительство локаций и оформление мира\n"
                    "🧪 **Тестер** — поиск багов и проверка обновлений\n"
                    "💻 **Разработчик** — написание кода, плагинов и систем"
                ),
                color=discord.Color.blurple(),
            )
            main_embed.set_footer(text="Повторный запрос доступа возможен через 24 часа после нажатия")
            await main_app_ch.send(embed=main_embed, view=RequestAccessView())

        # 2. Публикуем кнопки старта анкеты в каждый из 4 приватных каналов
        sent_channels = []
        for role_key, (role_title, channel_id, _, _, _, _) in FORMS_CONFIG.items():
            channel = ctx.guild.get_channel(channel_id)
            if isinstance(channel, discord.TextChannel):
                embed = discord.Embed(
                    description=(
                        f"**Нажми на кнопку чтобы подать заявку в команду сервера ({role_title})**\n"
                        "*(От вас потребуется ответить на ряд вопросов в личных сообщениях с ботом)*"
                    ),
                    color=discord.Color.dark_embed(),
                )
                await channel.send(embed=embed, view=ApplyStartView(role_key))
                sent_channels.append(channel.mention)

        await ctx.send(
            f"✅ Главная панель отправлена в <#{config.CH_APPLICATIONS}>, а карточки анкет — в {', '.join(sent_channels)}.",
            delete_after=10,
        )
        try:
            await ctx.message.delete()
        except discord.Forbidden:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(ApplicationsCog(bot))
