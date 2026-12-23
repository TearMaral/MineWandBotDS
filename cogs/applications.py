import time
import asyncio
import aiosqlite
import discord
from discord import app_commands
from discord.ext import commands, tasks
import config
from database import DB_PATH, next_counter
from utils.checks import is_boss
from cogs.permissions import resolve_role
from datetime import timedelta

# Формат:
# key: (Название, Эмодзи, ID канала анкеты, ключ выдаваемой роли, ключ плашки-группы, ключ временной роли, ключ главы отдела, вопросы)
FORMS_CONFIG = {
    "moderator": (
        "Модератор",
        "🛡️",
        config.CH_FORM_MOD,
        "ROLE_MODERATOR",
        "ROLE_STAFF_GROUP",
        "ROLE_APPLY_MOD",
        "ROLE_CURATOR",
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
        "🏗️",
        config.CH_FORM_BUILDER,
        "ROLE_BUILDER",
        "ROLE_STAFF_GROUP",
        "ROLE_APPLY_BUILDER",
        "ROLE_CURATOR",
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
        "🧪",
        config.CH_FORM_TESTER,
        "ROLE_TESTER",
        "ROLE_STAFF_GROUP",
        "ROLE_APPLY_TESTER",
        "ROLE_LEAD_TECH_ADMIN",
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
        "💻",
        config.CH_FORM_CODER,
        "ROLE_TECH_ADMIN",
        "ROLE_ADMIN_GROUP",
        "ROLE_APPLY_CODER",
        "ROLE_LEAD_TECH_ADMIN",
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "С какими языками программирования и API вы работаете (Java, Paper/Spigot, Python и т.д.)?",
            "Сколько лет/месяцев вы занимаетесь разработкой?",
            "Прикрепите ссылку на ваш GitHub / портфолио или примеры работ.",
            "Сколько времени в неделю вы готовы уделять разработке для MineWand?",
        ],
    ),
    "techadmin": (
        "Тех. Админ",
        "⚙️",
        config.CH_FORM_TECH_ADMIN,
        "ROLE_TECH_ADMIN",
        "ROLE_ADMIN_GROUP",
        "ROLE_APPLY_TECH_ADMIN",
        "ROLE_LEAD_TECH_ADMIN",
        [
            "Ваше настоящее имя и игровой ник?",
            "Ваш возраст?",
            "Какой у вас опыт настройки сборок Minecraft (Paper/Velocity/BungeeCord), плагинов и Linux VDS?",
            "Приходилось ли вам оптимизировать TPS, настраивать базы данных (MySQL/Redis) и защиту от крашей?",
            "Примеры проектов, где вы работали техническим администратором:",
            "Сколько времени в неделю готовы уделять проекту?",
        ],
    ),
}


def can_review_role(member: discord.Member, role_key: str) -> bool:
    """Проверяет право на одобрение/отклонение заявки в выбранный отдел."""
    if role_key not in FORMS_CONFIG:
        return False

    if member.id == member.guild.owner_id or member.guild_permissions.administrator:
        return True

    top_keys = ("ROLE_OWNER", "ROLE_PROJECT_LEAD_ADMIN", "ROLE_DISCORD_LEAD_ADMIN", "ROLE_ADMIN_DS")
    for k in top_keys:
        r = resolve_role(member.guild, k)
        if r and r in member.roles:
            return True

    head_key = FORMS_CONFIG[role_key][6]
    head_role = resolve_role(member.guild, head_key)
    return bool(head_role and head_role in member.roles)


def get_reviewer_error_text(guild: discord.Guild, role_key: str) -> str:
    role_title, _, _, _, _, _, head_key, _ = FORMS_CONFIG[role_key]
    head_role = resolve_role(guild, head_key)
    head_mention = head_role.mention if head_role else f"`{head_key}`"
    return f"❌ Рассматривать заявку на должность **{role_title}** может только {head_mention} или высшее руководство."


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
    def __init__(self, enabled_map: dict[str, bool] | None = None):
        super().__init__(timeout=None)
        if enabled_map:
            self.apply_enabled_states(enabled_map)

    def apply_enabled_states(self, enabled_map: dict[str, bool]):
        btn_mapping = {
            "moderator": self.btn_mod,
            "builder": self.btn_builder,
            "tester": self.btn_tester,
            "coder": self.btn_coder,
            "techadmin": self.btn_techadmin,
        }
        for key, btn in btn_mapping.items():
            title = FORMS_CONFIG[key][0]
            is_open = enabled_map.get(key, True)
            btn.disabled = not is_open
            btn.label = title if is_open else f"{title} (Закрыто)"
            btn.style = discord.ButtonStyle.primary if is_open else discord.ButtonStyle.secondary

    async def _grant_access(self, interaction: discord.Interaction, role_key: str):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        cog: ApplicationsCog | None = interaction.client.get_cog("ApplicationsCog")  # type: ignore
        if cog and not await cog.is_form_enabled(role_key):
            return await interaction.response.send_message(
                f"🔒 Набор на должность **{FORMS_CONFIG[role_key][0]}** сейчас временно закрыт.",
                ephemeral=True,
            )

        role_title, _, form_channel_id, target_key, _, apply_key, _, _ = FORMS_CONFIG[role_key]

        target_role = resolve_role(guild, target_key)
        if target_role and target_role in member.roles:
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
                    f"{discord.utils.format_dt(discord.utils.utcnow() + timedelta(seconds=int(cooldown_until - now)), style='R')}.",
                    ephemeral=True,
                )

        apply_role = resolve_role(guild, apply_key)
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

    @discord.ui.button(label="Модератор", emoji="🛡️", style=discord.ButtonStyle.primary, custom_id="mw_req_mod", row=0)
    async def btn_mod(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "moderator")

    @discord.ui.button(label="Билдер", emoji="🏗️", style=discord.ButtonStyle.primary, custom_id="mw_req_builder", row=0)
    async def btn_builder(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "builder")

    @discord.ui.button(label="Тестер", emoji="🧪", style=discord.ButtonStyle.primary, custom_id="mw_req_tester", row=0)
    async def btn_tester(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "tester")

    @discord.ui.button(label="Разработчик", emoji="💻", style=discord.ButtonStyle.primary, custom_id="mw_req_coder", row=1)
    async def btn_coder(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._grant_access(interaction, "coder")

    @discord.ui.button(label="Тех. Админ", emoji="⚙️", style=discord.ButtonStyle.primary, custom_id="mw_req_techadmin", row=1)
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
                get_reviewer_error_text(guild, self.role_key),
                ephemeral=True,
            )

        role_title, _, _, _, _, apply_key, _, _ = FORMS_CONFIG[self.role_key]
        reject_reason = self.reason.value.strip()

        candidate = guild.get_member(self.candidate_id)
        if candidate:
            apply_role = resolve_role(guild, apply_key)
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
                get_reviewer_error_text(guild, self.role_key),
                ephemeral=True,
            )

        role_title, _, _, target_key, group_key, apply_key, _, _ = FORMS_CONFIG[self.role_key]
        candidate = guild.get_member(self.candidate_id)
        if not candidate:
            return await interaction.response.send_message("❌ Кандидат вышел с сервера.", ephemeral=True)

        group_role = resolve_role(guild, group_key)
        target_role = resolve_role(guild, target_key)
        roles_to_add = [r for r in (group_role, target_role) if r]

        if roles_to_add:
            try:
                await candidate.add_roles(*roles_to_add, reason=f"Заявка одобрена ({interaction.user})")
            except discord.Forbidden:
                return await interaction.response.send_message(
                    "❌ Ошибка прав: поставьте роль бота выше выдаваемых ролей.", ephemeral=True
                )

        apply_role = resolve_role(guild, apply_key)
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

        given_mentions = ", ".join(r.mention for r in roles_to_add) if roles_to_add else role_title
        embeds = interaction.message.embeds
        if embeds:
            embeds[-1].color = discord.Color.green()
            embeds[-1].add_field(
                name="✅ Принято",
                value=f"Принял: {interaction.user.mention}\nВыданы роли: {given_mentions}",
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
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return
        if not can_review_role(interaction.user, self.role_key):
            return await interaction.response.send_message(
                get_reviewer_error_text(interaction.guild, self.role_key),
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
        self.active_users: dict[int, str] = {}  # user_id -> role_key
        self.bot.add_view(RequestAccessView())
        self.bot.add_dynamic_items(ApplyStartButton, AppAcceptButton, AppDenyButton)
        self.check_expired_access.start()

    def cog_unload(self):
        self.check_expired_access.cancel()
        if self.active_users:
            self.bot.loop.create_task(self._cleanup_interrupted_sessions())

    async def _cleanup_interrupted_sessions(self):
        """Уведомляет кандидатов и сбрасывает кулдаун, если модуль перезагрузился во время опроса в ЛС."""
        interrupted = dict(self.active_users)
        self.active_users.clear()

        async with aiosqlite.connect(DB_PATH) as db:
            for user_id, role_key in interrupted.items():
                await db.execute(
                    "DELETE FROM apply_access WHERE user_id = ? AND role_key = ?",
                    (user_id, role_key),
                )
            await db.commit()

        for user_id, role_key in interrupted.items():
            user = self.bot.get_user(user_id)
            if user:
                try:
                    await user.send(
                        "⚠️ Бот был перезагружен во время заполнения вашей анкеты. "
                        "Ваш кулдаун сброшен — вы можете запросить доступ и начать заново в любой момент."
                    )
                except discord.Forbidden:
                    pass

    async def _ensure_settings_table(self):
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS form_settings (
                    role_key TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            await db.commit()

    async def get_enabled_map(self) -> dict[str, bool]:
        await self._ensure_settings_table()
        default_cfg = getattr(config, "ENABLED_FORMS", {})
        result = {k: bool(default_cfg.get(k, True)) for k in FORMS_CONFIG}

        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT role_key, enabled FROM form_settings") as cursor:
                rows = await cursor.fetchall()
                for role_key, enabled in rows:
                    if role_key in result:
                        result[role_key] = bool(enabled)
        return result

    async def is_form_enabled(self, role_key: str) -> bool:
        enabled_map = await self.get_enabled_map()
        return enabled_map.get(role_key, True)

    async def set_form_enabled(self, role_key: str, enabled: bool):
        await self._ensure_settings_table()
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                """
                INSERT INTO form_settings (role_key, enabled) VALUES (?, ?)
                ON CONFLICT(role_key) DO UPDATE SET enabled = excluded.enabled
                """,
                (role_key, 1 if enabled else 0),
            )
            await db.commit()

    def build_main_panel_embed(self, enabled_map: dict[str, bool]) -> discord.Embed:
        lines = [
            "Хочешь развивать сервер вместе с нами? Выбери интересующую должность ниже!\n"
        ]
        descriptions = {
            "moderator": "слежка за порядком и помощь игрокам",
            "builder": "строительство локаций, спавнов и ивент-зон",
            "tester": "поиск багов, дюпов и проверка обновлений",
            "coder": "написание плагинов, скриптов и серверных систем",
            "techadmin": "настройка сборок, серверов и оптимизация",
        }
        for key, (title, emoji, _, _, _, _, _, _) in FORMS_CONFIG.items():
            is_open = enabled_map.get(key, True)
            status_tag = "🟢 `Открыт`" if is_open else "🔴 `Набор закрыт`"
            lines.append(f"{emoji} **{title}** — {descriptions[key]} ({status_tag})")

        lines.append("\n*После нажатия откроется доступ в канал анкетирования на **30 минут**.*")
        embed = discord.Embed(
            title="🪪 Набор в команду проекта MineWand",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="MineWand Recruitment • Нажмите на кнопку нужного отдела")
        return embed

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
            apply_key = FORMS_CONFIG[role_key][5]
            for guild in self.bot.guilds:
                member = guild.get_member(user_id)
                role = resolve_role(guild, apply_key)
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

        if not await self.is_form_enabled(role_key):
            return await interaction.response.send_message(
                f"🔒 Набор на должность **{FORMS_CONFIG[role_key][0]}** сейчас закрыт.",
                ephemeral=True,
            )

        role_title, _, _, target_key, _, apply_key, head_key, questions = FORMS_CONFIG[role_key]

        target_role = resolve_role(guild, target_key)
        if target_role and target_role in member.roles:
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
                        f"Чтобы прервать заполнение, напишите `отмена`."
                    ),
                    color=discord.Color.blurple(),
                )
            )
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ Не удалось написать вам в ЛС! Разрешите личные сообщения от участников сервера в настройках Discord.",
                ephemeral=True,
            )

        self.active_users[member.id] = role_key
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

            apply_role = resolve_role(guild, apply_key)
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

            head_role = resolve_role(guild, head_key)
            head_mention = head_role.mention if head_role else "Руководство"

            app_num = await next_counter("applications")
            embed = discord.Embed(
                title=f"📋 Заявка #{app_num} • {role_title}",
                description=(
                    f"**Кандидат:** {member.mention} (`{member}` / `{member.id}`)\n"
                    f"**На аккаунте с:** {discord.utils.format_dt(member.created_at, style='D')}\n"
                    f"**На сервере с:** {discord.utils.format_dt(member.joined_at, style='R') if member.joined_at else '—'}\n"
                    f"**Рассматривает:** {head_mention}"
                ),
                color=discord.Color.blurple(),
                timestamp=discord.utils.utcnow(),
            )
            embed.set_thumbnail(url=member.display_avatar.url)

            for q_text, a_text in answers[:20]:
                embed.add_field(name=q_text[:256], value=a_text[:1024], inline=False)

            embed.set_footer(text=f"ID кандидата: {member.id} • Отдел: {role_key}")

            ping_text = head_role.mention if head_role else None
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
            self.active_users.pop(member.id, None)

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

        enabled_map = await self.get_enabled_map()

        main_ch = interaction.guild.get_channel(config.CH_APPLICATIONS)
        if isinstance(main_ch, discord.TextChannel):
            await main_ch.send(
                embed=self.build_main_panel_embed(enabled_map),
                view=RequestAccessView(enabled_map),
            )

        channel_roles: dict[int, list[str]] = {}
        for role_key, (_, _, form_ch_id, _, _, _, _, _) in FORMS_CONFIG.items():
            if not form_ch_id or not enabled_map.get(role_key, True):
                continue
            channel_roles.setdefault(form_ch_id, []).append(role_key)

        for form_ch_id, keys in channel_roles.items():
            form_ch = interaction.guild.get_channel(form_ch_id)
            if not isinstance(form_ch, discord.TextChannel):
                continue

            titles = " / ".join(FORMS_CONFIG[k][0] for k in keys)
            f_embed = discord.Embed(
                title=f"📝 Анкетирование • {titles}",
                description=(
                    "Нажмите на зелёную кнопку подачи заявки ниже.\n"
                    "Бот отправит вам вопросы в личные сообщения — убедитесь, что ЛС от участников сервера открыты."
                ),
                color=discord.Color.green(),
            )
            view = discord.ui.View(timeout=None)
            for k in keys:
                btn = ApplyStartButton(k)
                if len(keys) > 1:
                    btn.item.label = f"Подать заявку ({FORMS_CONFIG[k][0]})"
                view.add_item(btn)
            await form_ch.send(embed=f_embed, view=view)

        await interaction.response.send_message(
            "✅ Панель выбора должностей и кнопки в активных каналах анкет опубликованы!",
            ephemeral=True,
        )

    @app_commands.command(name="toggle_application", description="Включить или отключить набор по выбранной анкете")
    @app_commands.default_permissions(administrator=True)
    @app_commands.choices(
        role_key=[
            app_commands.Choice(name="Модератор (moderator)", value="moderator"),
            app_commands.Choice(name="Билдер (builder)", value="builder"),
            app_commands.Choice(name="Тестер (tester)", value="tester"),
            app_commands.Choice(name="Разработчик (coder)", value="coder"),
            app_commands.Choice(name="Тех. Админ (techadmin)", value="techadmin"),
        ],
        state=[
            app_commands.Choice(name="Включить набор (Открыть)", value="on"),
            app_commands.Choice(name="Отключить набор (Закрыть)", value="off"),
        ],
    )
    async def toggle_application(
        self,
        interaction: discord.Interaction,
        role_key: app_commands.Choice[str],
        state: app_commands.Choice[str],
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Недостаточно прав для управления набором.",
                ephemeral=True,
            )

        is_open = state.value == "on"
        await self.set_form_enabled(role_key.value, is_open)
        enabled_map = await self.get_enabled_map()

        updated_panel = False
        main_ch = interaction.guild.get_channel(config.CH_APPLICATIONS)
        if isinstance(main_ch, discord.TextChannel) and self.bot.user:
            async for msg in main_ch.history(limit=10):
                if msg.author.id == self.bot.user.id and msg.embeds:
                    try:
                        await msg.edit(
                            embed=self.build_main_panel_embed(enabled_map),
                            view=RequestAccessView(enabled_map),
                        )
                        updated_panel = True
                    except discord.Forbidden:
                        pass
                    break

        status_word = "открыт 🟢" if is_open else "закрыт 🔴"
        panel_note = (
            f"Главная панель в <#{config.CH_APPLICATIONS}> обновлена автоматически."
            if updated_panel
            else "Обновите панель через `/setup_applications`."
        )
        await interaction.response.send_message(
            f"✅ Набор на должность **{FORMS_CONFIG[role_key.value][0]}** теперь **{status_word}**.\n{panel_note}",
            ephemeral=True,
        )

    @app_commands.command(name="reset_apply_cooldown", description="Сбросить кулдаун подачи заявки для участника")
    @app_commands.default_permissions(administrator=True)
    @app_commands.choices(
        role_key=[
            app_commands.Choice(name="Модератор (moderator)", value="moderator"),
            app_commands.Choice(name="Билдер (builder)", value="builder"),
            app_commands.Choice(name="Тестер (tester)", value="tester"),
            app_commands.Choice(name="Разработчик (coder)", value="coder"),
            app_commands.Choice(name="Тех. Админ (techadmin)", value="techadmin"),
        ]
    )
    async def reset_apply_cooldown(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        role_key: app_commands.Choice[str],
    ):
        if not interaction.guild or not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Недостаточно прав для использования этой команды.",
                ephemeral=True,
            )

        key = role_key.value
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "DELETE FROM apply_access WHERE user_id = ? AND role_key = ?",
                (member.id, key),
            )
            await db.commit()

        apply_key = FORMS_CONFIG[key][5]
        apply_role = resolve_role(interaction.guild, apply_key)
        if apply_role and apply_role in member.roles:
            try:
                await member.remove_roles(apply_role, reason=f"Сброс кулдауна ({interaction.user})")
            except discord.Forbidden:
                pass

        await interaction.response.send_message(
            f"✅ Кулдаун заявки **{FORMS_CONFIG[key][0]}** для {member.mention} сброшен.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ApplicationsCog(bot))