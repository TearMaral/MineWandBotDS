import asyncio
import discord
from discord.ext import commands
import config
from config import normalize_styled_text
from utils.checks import is_boss
from utils.settings import settings


GROUP_HIGH_MGMT = ["ROLE_PROJECT_LEAD_ADMIN", "ROLE_DISCORD_LEAD_ADMIN", "ROLE_LEAD_TECH_ADMIN", "ROLE_CURATOR"]
GROUP_ADMINS = ["ROLE_ADMIN_DS", "ROLE_TECH_ADMIN", "ROLE_STAFF_MANAGER"]
GROUP_SR_MODS = ["ROLE_SR_MODERATOR"]
GROUP_ALL_MODS = ["ROLE_SR_MODERATOR", "ROLE_MODERATOR", "ROLE_JR_MODERATOR", "ROLE_TRAINEE"]
GROUP_ALL_STAFF = GROUP_HIGH_MGMT + GROUP_ADMINS + GROUP_ALL_MODS + ["ROLE_TICKETS_SUPPORT", "ROLE_BUILDER", "ROLE_TESTER"]

# Структура категорий и каналов: эмодзи + разделитель ・ + обычные буквы
# Типы каналов: "text", "news" (объявления), "forum" (форум), "stage" (трибуна), "voice" (голосовой)
STYLED_SERVER_STRUCTURE = [
    (
        "🚪 Верификация",
        [
            ("text", "✅・верификация"),
        ],
    ),
    (
        "💡 Важное",
        [
            ("text", "📦・информация"),
            ("news", "📢・объявление"),
            ("text", "⛏️・правила-minecraft"),
            ("text", "📕・правила-дискорд・📕"),
            ("text", "🎬・видео"),
        ],
    ),
    (
        "📻 Общение",
        [
            ("text", "📫・чат"),
            ("text", "📹・медиа"),
            ("text", "🎉・новые-участники-и-бусты"),
        ],
    ),
    (
        "🪪 Заявки в состав проекта",
        [
            ("text", "📝・заявка"),
            ("text", "🛡️・анкета-модератора"),
            ("text", "🏗️・анкета-строителя"),
            ("text", "🧪・анкета-тестера"),
            ("text", "💻・анкета-разработчика"),
            ("text", "⚙️・анкета-техадмина"),
            ("text", "📥・прием-заявок"),
        ],
    ),
    (
        "🎫 Поддержка",
        [
            ("text", "📝・обращение"),
        ],
    ),
    (
        "🗃️ Архив обращений",
        [],
    ),
    (
        "🛡️ Состав проекта",
        [
            ("news", "📢・объявление"),
            ("text", "📰・новости"),
            ("text", "🔄・обновление-персонала"),
            ("text", "🗄️・задачи"),
            ("text", "📜・регламент"),
            ("text", "🗒️・справочник"),
        ],
    ),
    (
        "⚖️ Модерация сервера",
        [
            ("news", "📰・новости"),
            ("text", "💬・чат-модераторов"),
            ("forum", "📋・отчёты"),
        ],
    ),
    (
        "⚜️ Старшая модерация",
        [
            ("text", "🧭・смп-чат"),
            ("news", "📢・объявления"),
        ],
    ),
    (
        "🏗️ Строители",
        [
            ("text", "🧱・чат-строителей"),
            ("news", "📢・объявления"),
            ("stage", "🎭・показ-построек"),
        ],
    ),
    (
        "🎬 Медиа",
        [
            ("text", "🎥・медиа-чат"),
            ("news", "📢・объявление"),
        ],
    ),
    (
        "👑 Высший Персонал Проекта",
        [
            ("text", "☦️・чат-админов"),
            ("text", "🖊️・поставить-задачу"),
        ],
    ),
    (
        "🎙️ Голосовые каналы",
        [
            ("text", "🎛️・управление-гк"),
            ("voice", "➕・создать-комнату"),
        ],
    ),
    (
        "📊 Логи и Система",
        [
            ("text", "📑・логи"),
            ("text", "🐙・github-feed"),
        ],
    ),
]


def resolve_role(guild: discord.Guild, cfg_key: str) -> discord.Role | None:
    return settings.resolve_role(guild, cfg_key)


def detect_profile_by_category(category_name: str) -> str:
    """
    Определяет профиль прав по названию категории (включая любые новые категории,
    которые будут созданы в будущем).
    """
    norm = normalize_styled_text(category_name)

    if "старшая-модерац" in norm or "sr-mod" in norm or "senior-mod" in norm:
        return "sr_moderation"
    if "модерац" in norm or "moderation" in norm:
        return "moderation"
    if "высший-персонал" in norm or "администрац" in norm or "управлен" in norm or "high-management" in norm:
        return "high_staff"
    if "заявк" in norm or "набор" in norm or "анкет" in norm or "apply" in norm:
        return "applications"
    if "состав-проекта" in norm or "персонал" in norm or "сотрудник" in norm or "staff" in norm:
        return "staff_hub"
    if "строител" in norm or "билдер" in norm or "архитект" in norm or "builder" in norm:
        return "builders"
    if "медиа" in norm or "контент" in norm or "ютуб" in norm or "стрим" in norm or "media" in norm:
        return "media_dept"
    if "важное" in norm or "информац" in norm or "правил" in norm or "новост" in norm or "info" in norm:
        return "important_readonly"
    if "верификац" in norm or "вход" in norm or "проверк" in norm or "verify" in norm:
        return "verify"
    if "архив" in norm or "archive" in norm:
        return "tickets_archive"
    if "тикет" in norm or "обращен" in norm or "поддержк" in norm or "жалоб" in norm or "support" in norm:
        return "tickets"
    if "лог" in norm or "систем" in norm or "аудит" in norm or "log" in norm:
        return "logs"
    if "голосов" in norm or "войс" in norm or "комнат" in norm or "voice" in norm:
        return "voice"

    # Эвристика для новых нестандартных категорий
    if any(w in norm for w in ("тест", "разраб", "тех", "баг", "dev", "tech", "qa")):
        return "tech_dept"
    if any(w in norm for w in ("ивент", "мероприят", "турнир", "конкурс", "event")):
        return "events_public"
    if any(w in norm for w in ("закрыт", "приват", "секрет", "private", "closed")):
        return "high_staff"

    return "general_chat"


class SetupStyledChannelsView(discord.ui.View):
    def __init__(self, cog: "PermissionsCog", author_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.author_id = author_id

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Подтвердить может только инициатор команды.",
                ephemeral=True,
            )
            return False
        return True

    async def _apply_structure(self, interaction: discord.Interaction, delete_extra: bool):
        if not await self._guard(interaction):
            return
        guild = interaction.guild
        if not guild:
            return

        await interaction.response.edit_message(
            content=(
                "⏳ Разворачиваю структуру сервера и настраиваю права"
                + (" (лишние категории и каналы будут удалены)..." if delete_extra else "...")
            ),
            embed=None,
            view=None,
        )

        created_cats = updated_cats = 0
        created_chs = updated_chs = 0
        deleted_cats = deleted_chs = 0
        kept_current_note = ""
        delete_skipped: list[str] = []
        has_community = "COMMUNITY" in guild.features

        kept_cat_ids: set[int] = set()
        kept_ch_ids: set[int] = set()

        for cat_name, channels_list in STYLED_SERVER_STRUCTURE:
            profile = detect_profile_by_category(cat_name)
            cat_overwrites = self.cog.build_overwrites(guild, profile, channel_name=cat_name, is_category=True)

            norm_target_cat = normalize_styled_text(cat_name)
            category = next(
                (c for c in guild.categories if normalize_styled_text(c.name) == norm_target_cat),
                None,
            )
            if not category:
                category = await guild.create_category(
                    name=cat_name,
                    overwrites=cat_overwrites,
                    reason="Авторазвёртывание структуры сервера",
                )
                created_cats += 1
                await asyncio.sleep(0.35)
            else:
                try:
                    await category.edit(name=cat_name, overwrites=cat_overwrites)
                    updated_cats += 1
                except discord.Forbidden:
                    pass
            kept_cat_ids.add(category.id)

            for ch_kind, ch_name in channels_list:
                ch_overwrites = self.cog.build_overwrites(guild, profile, channel_name=ch_name, is_category=False)
                norm_target_ch = normalize_styled_text(ch_name)

                existing = next(
                    (ch for ch in category.channels if normalize_styled_text(ch.name) == norm_target_ch),
                    None,
                )
                if not existing:
                    existing = next(
                        (
                            ch for ch in guild.channels
                            if not isinstance(ch, discord.CategoryChannel)
                            and ch.id not in kept_ch_ids
                            and normalize_styled_text(ch.name) == norm_target_ch
                        ),
                        None,
                    )

                if existing:
                    try:
                        await existing.edit(name=ch_name, category=category, overwrites=ch_overwrites)
                        updated_chs += 1
                    except discord.Forbidden:
                        pass
                    kept_ch_ids.add(existing.id)
                    continue

                try:
                    if ch_kind == "voice":
                        new_ch = await guild.create_voice_channel(
                            name=ch_name,
                            category=category,
                            overwrites=ch_overwrites,
                            reason="Авторазвёртывание структуры сервера",
                        )
                    elif ch_kind == "stage" and has_community:
                        new_ch = await guild.create_stage_channel(
                            name=ch_name,
                            category=category,
                            overwrites=ch_overwrites,
                            reason="Авторазвёртывание структуры сервера",
                        )
                    elif ch_kind == "forum" and has_community:
                        new_ch = await guild.create_forum(
                            name=ch_name,
                            category=category,
                            overwrites=ch_overwrites,
                            reason="Авторазвёртывание структуры сервера",
                        )
                    elif ch_kind == "news" and has_community:
                        new_ch = await guild.create_text_channel(
                            name=ch_name,
                            category=category,
                            overwrites=ch_overwrites,
                            news=True,
                            reason="Авторазвёртывание структуры сервера",
                        )
                    else:
                        if ch_kind == "stage":
                            new_ch = await guild.create_voice_channel(
                                name=ch_name,
                                category=category,
                                overwrites=ch_overwrites,
                                reason="Авторазвёртывание структуры сервера",
                            )
                        else:
                            new_ch = await guild.create_text_channel(
                                name=ch_name,
                                category=category,
                                overwrites=ch_overwrites,
                                reason="Авторазвёртывание структуры сервера",
                            )
                    kept_ch_ids.add(new_ch.id)
                    created_chs += 1
                    await asyncio.sleep(0.35)
                except discord.HTTPException:
                    pass

        if delete_extra:
            for ch in list(guild.channels):
                if isinstance(ch, discord.CategoryChannel) or ch.id in kept_ch_ids:
                    continue
                if interaction.channel_id and ch.id == interaction.channel_id:
                    kept_current_note = f"\nℹ️ Канал <#{ch.id}> (где запущена команда) оставлен, чтобы не оборвать отчёт."
                    continue
                try:
                    await ch.delete(reason="Развёртывание шаблона сервера: удаление лишнего канала")
                    deleted_chs += 1
                    await asyncio.sleep(0.3)
                except (discord.Forbidden, discord.HTTPException):
                    delete_skipped.append(f"#{ch.name}")

            for cat in list(guild.categories):
                if cat.id in kept_cat_ids:
                    continue
                try:
                    await cat.delete(reason="Развёртывание шаблона сервера: удаление лишней категории")
                    deleted_cats += 1
                    await asyncio.sleep(0.3)
                except (discord.Forbidden, discord.HTTPException):
                    delete_skipped.append(f"cat:{cat.name}")

        synced = config.sync_guild_channels(guild)
        community_note = (
            ""
            if has_community
            else "\n⚠️ *На сервере не включено «Сообщество» (Community), поэтому форумы/трибуны/новости созданы как обычные каналы.*"
        )
        skip_note = (
            f"\n⚠️ **Не удалось удалить:** {', '.join(f'`{s}`' for s in delete_skipped[:15])}"
            if delete_skipped
            else ""
        )
        deleted_line = (
            f"• Удалено лишних: категорий `{deleted_cats}`, каналов `{deleted_chs}`\n"
            if delete_extra
            else "• Лишние категории и каналы: сохранены без изменений\n"
        )

        await interaction.edit_original_response(
            content=(
                f"✅ **Структура сервера развёрнута!**\n"
                f"• Категории: создано `{created_cats}`, найдено и сохранено `{updated_cats}`\n"
                f"• Каналы: создано `{created_chs}`, найдено и сохранено `{updated_chs}`\n"
                f"{deleted_line}"
                f"• Привязано в динамическом конфиге: `{len(synced)}` объектов"
                f"{kept_current_note}{community_note}{skip_note}"
            )
        )

    @discord.ui.button(label="Сохранить найденные, лишние удалить", emoji="🧹", style=discord.ButtonStyle.danger)
    async def confirm_clean(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_structure(interaction, delete_extra=True)

    @discord.ui.button(label="Сохранить все (обновить/добавить)", emoji="✨", style=discord.ButtonStyle.success)
    async def confirm_keep(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_structure(interaction, delete_extra=False)

    @discord.ui.button(label="Отмена", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._guard(interaction):
            return
        await interaction.response.edit_message(content="✖️ Развёртывание структуры отменено.", embed=None, view=None)



class PermissionsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _allow_write(self, channel: discord.abc.GuildChannel | None) -> discord.PermissionOverwrite:
        if isinstance(channel, discord.StageChannel):
            return discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=True,
                request_to_speak=True,
                manage_messages=True,
            )
        if isinstance(channel, discord.VoiceChannel):
            return discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=True,
                stream=True,
                use_voice_activation=True,
                send_messages=True,
            )
        return discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            send_messages_in_threads=True,
            create_public_threads=True,
            read_message_history=True,
            embed_links=True,
            attach_files=True,
            add_reactions=True,
        )

    def _allow_readonly(
        self, channel: discord.abc.GuildChannel | None, allow_threads: bool = False
    ) -> discord.PermissionOverwrite:
        if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return discord.PermissionOverwrite(
                view_channel=True,
                connect=True,
                speak=False,
                request_to_speak=True,
            )
        return discord.PermissionOverwrite(
            view_channel=True,
            send_messages=False,
            send_messages_in_threads=allow_threads,
            create_public_threads=False,
            read_message_history=True,
            add_reactions=True,
        )

    def build_overwrites(
        self,
        guild: discord.Guild,
        profile: str,
        channel: discord.abc.GuildChannel | None = None,
        channel_name: str = "",
        is_category: bool = False,
    ) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {}
        norm = normalize_styled_text(channel_name)

        everyone = guild.default_role
        r_verified = resolve_role(guild, "ROLE_VERIFIED")
        r_member = resolve_role(guild, "ROLE_MEMBER")
        r_media = resolve_role(guild, "ROLE_MEDIA")
        r_builder = resolve_role(guild, "ROLE_BUILDER")
        r_tester = resolve_role(guild, "ROLE_TESTER")
        r_support = resolve_role(guild, "ROLE_TICKETS_SUPPORT")
        r_curator = resolve_role(guild, "ROLE_CURATOR")
        r_lead_tech = resolve_role(guild, "ROLE_LEAD_TECH_ADMIN")
        r_tech = resolve_role(guild, "ROLE_TECH_ADMIN")
        r_staff_mgr = resolve_role(guild, "ROLE_STAFF_MANAGER")

        if profile == "verify":
            overwrites[everyone] = discord.PermissionOverwrite(
                view_channel=True,
                read_message_history=True,
                send_messages=False,
                add_reactions=False,
            )
            if r_verified:
                overwrites[r_verified] = discord.PermissionOverwrite(view_channel=False)
            return overwrites

        overwrites[everyone] = discord.PermissionOverwrite(view_channel=False)

        for key in ["ROLE_OWNER", "ROLE_PROJECT_LEAD_ADMIN", "ROLE_DISCORD_LEAD_ADMIN", "ROLE_CURATOR", "ROLE_ADMIN_DS"]:
            role = resolve_role(guild, key)
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    send_messages_in_threads=True,
                    create_public_threads=True,
                    read_message_history=True,
                    manage_messages=True,
                    connect=True,
                    speak=True,
                    mute_members=True,
                    move_members=True,
                )
        if r_lead_tech:
            overwrites[r_lead_tech] = self._allow_write(channel)


        if profile in ("important_readonly", "events_public"):
            if r_verified:
                overwrites[r_verified] = self._allow_readonly(channel, allow_threads=(profile == "events_public"))
            if r_member:
                overwrites[r_member] = discord.PermissionOverwrite(send_messages=False)

        elif profile == "general_chat":
            is_system_feed = "новые-участники" in norm or "буст" in norm
            if r_verified:
                overwrites[r_verified] = (
                    self._allow_readonly(channel, allow_threads=False)
                    if is_system_feed
                    else self._allow_write(channel)
                )
            if r_member and is_system_feed:
                overwrites[r_member] = discord.PermissionOverwrite(send_messages=False)

            for key in GROUP_ALL_MODS:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        view_channel=True,
                        send_messages=not is_system_feed,
                        manage_messages=True,
                    )

        elif profile == "applications":
            is_main_panel = not is_category and ("заявка" in norm or "подать" in norm or "набор" in norm) and "прием" not in norm
            is_review = not is_category and ("прием" in norm or "review" in norm)

            if is_main_panel and r_verified:
                overwrites[r_verified] = self._allow_readonly(channel)

            form_role_map = {
                "модер": "ROLE_APPLY_MOD",
                "строит": "ROLE_APPLY_BUILDER",
                "билд": "ROLE_APPLY_BUILDER",
                "тест": "ROLE_APPLY_TESTER",
                "разраб": "ROLE_APPLY_CODER",
                "техадмин": "ROLE_APPLY_TECH_ADMIN",
                "тех-админ": "ROLE_APPLY_TECH_ADMIN",
            }
            for kw, apply_key in form_role_map.items():
                if kw in norm:
                    apply_role = resolve_role(guild, apply_key)
                    if apply_role:
                        overwrites[apply_role] = self._allow_readonly(channel)

            if r_curator:
                overwrites[r_curator] = self._allow_write(channel)
            if r_lead_tech and (is_category or is_review or any(w in norm for w in ("тест", "разраб", "тех"))):
                overwrites[r_lead_tech] = self._allow_write(channel)

        elif profile == "staff_hub":
            for key in GROUP_ALL_STAFF:
                role = resolve_role(guild, key)
                if role:
                    can_post = key in (GROUP_HIGH_MGMT + GROUP_ADMINS)
                    overwrites[role] = (
                        self._allow_write(channel)
                        if can_post
                        else self._allow_readonly(channel, allow_threads=True)
                    )

        elif profile == "moderation":
            is_news_only = "новост" in norm or "объявлен" in norm
            for key in GROUP_ALL_MODS:
                role = resolve_role(guild, key)
                if role:
                    if is_news_only and key not in GROUP_SR_MODS:
                        overwrites[role] = self._allow_readonly(channel, allow_threads=True)
                    else:
                        overwrites[role] = self._allow_write(channel)
            if r_staff_mgr:
                overwrites[r_staff_mgr] = self._allow_write(channel)

        elif profile == "sr_moderation":
            for key in GROUP_SR_MODS:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = self._allow_write(channel)
            if r_staff_mgr:
                overwrites[r_staff_mgr] = self._allow_write(channel)

        elif profile == "builders":
            is_news_only = "объявлен" in norm or "новост" in norm
            if r_builder:
                overwrites[r_builder] = (
                    self._allow_readonly(channel, allow_threads=True)
                    if is_news_only
                    else self._allow_write(channel)
                )
            if r_staff_mgr:
                overwrites[r_staff_mgr] = self._allow_write(channel)

        elif profile == "media_dept":
            is_news_only = "объявлен" in norm or "новост" in norm
            if r_media:
                overwrites[r_media] = (
                    self._allow_readonly(channel, allow_threads=True)
                    if is_news_only
                    else self._allow_write(channel)
                )
            if r_staff_mgr:
                overwrites[r_staff_mgr] = self._allow_write(channel)

        elif profile == "tech_dept":
            is_news_only = "объявлен" in norm or "новост" in norm
            for role in (r_lead_tech, r_tech, r_tester):
                if role:
                    overwrites[role] = (
                        self._allow_readonly(channel, allow_threads=True)
                        if (is_news_only and role == r_tester)
                        else self._allow_write(channel)
                    )

        elif profile == "high_staff":
            for key in ["ROLE_OWNER"] + GROUP_HIGH_MGMT + GROUP_ADMINS:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = self._allow_write(channel)

        elif profile in ("tickets", "tickets_archive"):
            if profile == "tickets" and r_verified:
                overwrites[r_verified] = self._allow_readonly(channel)
            if r_support:
                overwrites[r_support] = self._allow_write(channel)
            for key in ["ROLE_SR_MODERATOR", "ROLE_MODERATOR"]:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = self._allow_write(channel)

        elif profile == "logs":
            for key in ["ROLE_OWNER"] + GROUP_HIGH_MGMT + GROUP_ADMINS + GROUP_SR_MODS:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = self._allow_readonly(channel)

        elif profile == "voice":
            if r_verified:
                overwrites[r_verified] = discord.PermissionOverwrite(
                    view_channel=True,
                    connect=True,
                    speak=True,
                    stream=True,
                    use_voice_activation=True,
                    send_messages=False,
                )
            for key in GROUP_ALL_MODS:
                role = resolve_role(guild, key)
                if role:
                    overwrites[role] = discord.PermissionOverwrite(
                        view_channel=True,
                        connect=True,
                        speak=True,
                        mute_members=True,
                        move_members=True,
                    )

        return overwrites

    async def apply_channel_permissions(self, channel: discord.abc.GuildChannel):
        if channel.name.startswith(("ticket-", "closed-")):
            return
        voice_category = settings.resolve_category(channel.guild, "CAT_VOICE")
        creator_channel = settings.resolve_channel(channel.guild, "VC_CREATOR")
        if isinstance(channel, discord.VoiceChannel) and voice_category and channel.category_id == voice_category.id:
            if not creator_channel or channel.id != creator_channel.id:
                return

        if isinstance(channel, discord.CategoryChannel):
            profile = detect_profile_by_category(channel.name)
            overwrites = self.build_overwrites(
                channel.guild, profile, channel=channel, channel_name=channel.name, is_category=True
            )
        else:
            parent_name = channel.category.name if channel.category else channel.name
            profile = detect_profile_by_category(parent_name)
            overwrites = self.build_overwrites(
                channel.guild, profile, channel=channel, channel_name=channel.name, is_category=False
            )

        try:
            await channel.edit(overwrites=overwrites, reason=f"Автонастройка прав ({profile})")
        except discord.Forbidden:
            pass

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            synced = config.sync_guild_channels(guild)
            print(f"📁 Синхронизировано динамических каналов/категорий на «{guild.name}»: {len(synced)}")

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel):
        await asyncio.sleep(0.8)
        fresh = channel.guild.get_channel(channel.id)
        if not fresh:
            return
        config.sync_guild_channels(channel.guild)
        await self.apply_channel_permissions(fresh)

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
        if before.name != after.name:
            config.sync_guild_channels(after.guild)
            if isinstance(after, discord.CategoryChannel):
                await self.apply_channel_permissions(after)
                for child in after.channels:
                    await self.apply_channel_permissions(child)
        elif before.category_id != after.category_id:
            await self.apply_channel_permissions(after)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        config.sync_guild_channels(channel.guild)

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        if role.name in config.ROLE_DEFINITIONS.values() or role.managed:
            return
        try:
            await role.edit(
                permissions=discord.Permissions.none(),
                reason="Автозащита: сброс стандартных прав для новой роли",
            )
        except discord.Forbidden:
            pass

    @commands.command(name="setup_channels", aliases=["создать_каналы"])
    async def setup_channels_cmd(self, ctx: commands.Context):
        ctx.author.id == ctx.guild.owner_id or (is_boss(ctx.author) and ctx.author.guild_permissions.manage_channels)
        """Разворачивает все категории и каналы с разделителем ・ и автонастройкой прав."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        if not ctx.guild.me.guild_permissions.manage_channels or not ctx.guild.me.guild_permissions.manage_roles:
            return await ctx.send("❌ Боту нужны права **«Управлять каналами»** и **«Управлять ролями»**!")

        preview = "\n".join(f"• **{cat}** ({len(chs)} кан.)" for cat, chs in STYLED_SERVER_STRUCTURE)
        embed = discord.Embed(
            title="✨ Развёртывание структуры сервера",
            description=(
                "Будут созданы (или переименованы и настроены) следующие категории и каналы:\n\n"
                f"{preview}"
            ),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed, view=SetupStyledChannelsView(self, ctx.author.id))

    @commands.command(name="sync_perms", aliases=["настроить_права"])
    async def sync_permissions_cmd(self, ctx: commands.Context, category: discord.CategoryChannel | None = None):
        """Применяет матрицу прав ко всем категориям и каналам сервера (или к указанной категории)."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        config.sync_guild_roles(ctx.guild)
        config.sync_guild_channels(ctx.guild)

        targets = [category] + list(category.channels) if category else list(ctx.guild.channels)
        status = await ctx.send(f"⏳ Настраиваю права для `{len(targets)}` объектов...")

        updated = 0
        for ch in targets:
            await self.apply_channel_permissions(ch)
            updated += 1
            await asyncio.sleep(0.3)

        scope = f"категории **{category.name}**" if category else "всего сервера"
        await status.edit(content=f"✅ Права и допуски успешно настроены для `{updated}` объектов ({scope})!")

    @commands.command(name="channels_status", aliases=["статус_каналов"])
    async def channels_status_cmd(self, ctx: commands.Context):
        """Показывает привязку динамических каналов и категорий."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        lines = []
        for key in config.CHANNEL_DEFINITIONS:
            channel = settings.resolve_channel(ctx.guild, key)
            if channel:
                marker = "🟡" if settings.has_override(ctx.guild.id, key) else "⚪"
                lines.append(f"{marker} `{key}` → {channel.mention}")
            else:
                lines.append(f"🔴 `{key}` — *не найден*")

        await ctx.send(
            embed=discord.Embed(
                title="📁 Статус динамических каналов (1/2)",
                description="\n".join(lines[:20]),
                color=discord.Color.blurple(),
            )
        )
        if len(lines) > 20:
            await ctx.send(
                embed=discord.Embed(
                    title="📁 Статус динамических каналов (2/2)",
                    description="\n".join(lines[20:]),
                    color=discord.Color.blurple(),
                )
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(PermissionsCog(bot))