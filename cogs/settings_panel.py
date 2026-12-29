from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils.settings import settings
from utils.settings_schema import SECTIONS, SETTINGS, SETTINGS_BY_KEY, SettingDef

PAGE_SIZE = 25
TEXT_CHANNEL_TYPES = [
    discord.ChannelType.text,
    discord.ChannelType.news,
]


def format_current_value(guild: discord.Guild, definition: SettingDef) -> str:
    if definition.kind == "role":
        role = settings.resolve_role(guild, definition.key)
        return f"{role.mention} (`{role.id}`)" if role else "не найдена / не задана"
    if definition.kind in ("text_channel", "voice_channel", "category"):
        channel = settings.resolve_channel(guild, definition.key)
        if not channel:
            return "не найден / не задан"
        prefix = "📁 " if isinstance(channel, discord.CategoryChannel) else ""
        return f"{prefix}{channel.mention} (`{channel.id}`)"
    return "✅ Включено" if settings.get_bool(guild.id, definition.key) else "❌ Выключено"


class SectionSelect(discord.ui.Select):
    def __init__(self, panel: SettingsPanelView) -> None:
        self.panel = panel
        options = [
            discord.SelectOption(label=section, value=section, default=section == panel.section)
            for section in SECTIONS
        ]
        super().__init__(placeholder="1. Выберите раздел настроек", options=options, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.panel.section = self.values[0]
        self.panel.page = 0
        self.panel.selected_key = None
        self.panel.rebuild()
        await interaction.response.edit_message(embed=self.panel.build_embed(), view=self.panel)


class SettingSelect(discord.ui.Select):
    def __init__(self, panel: SettingsPanelView, definitions: list[SettingDef]) -> None:
        self.panel = panel
        options = []
        for definition in definitions:
            is_override = settings.has_override(panel.guild.id, definition.key)
            options.append(
                discord.SelectOption(
                    label=f"{'🟡' if is_override else '⚪'} {definition.label}"[:100],
                    value=definition.key,
                    description=f"{definition.key} • {'переопределено' if is_override else 'default'}"[:100],
                    default=definition.key == panel.selected_key,
                )
            )
        super().__init__(placeholder="2. Выберите настройку", options=options, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        self.panel.selected_key = self.values[0]
        self.panel.rebuild()
        await interaction.response.edit_message(embed=self.panel.build_embed(), view=self.panel)


class ChannelPicker(discord.ui.ChannelSelect):
    def __init__(
        self,
        panel: SettingsPanelView,
        definition: SettingDef,
        channel_types: list[discord.ChannelType],
    ) -> None:
        self.panel = panel
        self.definition = definition
        super().__init__(
            placeholder=f"3. Выберите канал: {definition.label}"[:150],
            channel_types=channel_types,
            min_values=1,
            max_values=1,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await settings.set(self.panel.guild.id, self.definition.key, self.values[0].id)
        self.panel.rebuild()
        await interaction.response.edit_message(embed=self.panel.build_embed(), view=self.panel)


class RolePicker(discord.ui.RoleSelect):
    def __init__(self, panel: SettingsPanelView, definition: SettingDef) -> None:
        self.panel = panel
        self.definition = definition
        super().__init__(
            placeholder=f"3. Выберите роль: {definition.label}"[:150],
            min_values=1,
            max_values=1,
            row=2,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        role = self.values[0]
        if role.is_default():
            return await interaction.response.send_message(
                "Нельзя назначить @everyone для этой настройки.",
                ephemeral=True,
            )
        await settings.set(self.panel.guild.id, self.definition.key, role.id)
        self.panel.rebuild()
        await interaction.response.edit_message(embed=self.panel.build_embed(), view=self.panel)


class SettingsPanelView(discord.ui.View):
    def __init__(self, guild: discord.Guild, author_id: int) -> None:
        super().__init__(timeout=600)
        self.guild = guild
        self.author_id = author_id
        self.section = SECTIONS[0]
        self.page = 0
        self.selected_key: str | None = None
        self.rebuild()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Эту панель открыл другой администратор.",
                ephemeral=True,
            )
            return False
        return True

    def _section_definitions(self) -> list[SettingDef]:
        return [definition for definition in SETTINGS if definition.section == self.section]

    def rebuild(self) -> None:
        self.clear_items()
        definitions = self._section_definitions()
        page_count = max(1, (len(definitions) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page = min(self.page, page_count - 1)
        page_definitions = definitions[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]

        self.add_item(SectionSelect(self))
        if page_definitions:
            self.add_item(SettingSelect(self, page_definitions))

        definition = SETTINGS_BY_KEY.get(self.selected_key) if self.selected_key else None
        if definition:
            if definition.kind == "text_channel":
                self.add_item(ChannelPicker(self, definition, TEXT_CHANNEL_TYPES))
            elif definition.kind == "voice_channel":
                self.add_item(ChannelPicker(self, definition, [discord.ChannelType.voice]))
            elif definition.kind == "category":
                self.add_item(ChannelPicker(self, definition, [discord.ChannelType.category]))
            elif definition.kind == "role":
                self.add_item(RolePicker(self, definition))
            elif definition.kind == "bool":
                toggle = discord.ui.Button(
                    label="🔁 Включить / выключить",
                    style=discord.ButtonStyle.primary,
                    row=2,
                )
                toggle.callback = self._toggle_bool
                self.add_item(toggle)

        if page_count > 1:
            previous = discord.ui.Button(
                label="◀️",
                disabled=self.page == 0,
                row=3,
            )
            previous.callback = self._previous_page
            self.add_item(previous)
            following = discord.ui.Button(
                label="▶️",
                disabled=self.page >= page_count - 1,
                row=3,
            )
            following.callback = self._next_page
            self.add_item(following)

        if definition:
            reset = discord.ui.Button(
                label="↩️ Сбросить на default",
                style=discord.ButtonStyle.danger,
                disabled=not settings.has_override(self.guild.id, definition.key),
                row=3,
            )
            reset.callback = self._reset_current
            self.add_item(reset)

        close = discord.ui.Button(label="Закрыть", style=discord.ButtonStyle.secondary, row=3)
        close.callback = self._close
        self.add_item(close)

    async def _toggle_bool(self, interaction: discord.Interaction) -> None:
        if not self.selected_key:
            return
        current = settings.get_bool(self.guild.id, self.selected_key)
        await settings.set(self.guild.id, self.selected_key, not current)
        self.rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _reset_current(self, interaction: discord.Interaction) -> None:
        if not self.selected_key:
            return
        await settings.reset(self.guild.id, self.selected_key)
        self.rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _previous_page(self, interaction: discord.Interaction) -> None:
        self.page = max(0, self.page - 1)
        self.selected_key = None
        self.rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _next_page(self, interaction: discord.Interaction) -> None:
        self.page += 1
        self.selected_key = None
        self.rebuild()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def _close(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(content="Панель настроек закрыта.", embed=None, view=None)
        self.stop()

    def build_embed(self) -> discord.Embed:
        definitions = self._section_definitions()
        embed = discord.Embed(
            title=f"⚙️ Настройки сервера — {self.guild.name}",
            description=(
                f"Раздел: **{self.section}**\n"
                "⚪ — значение по умолчанию из `config.py`; 🟡 — переопределение этого сервера."
            ),
            color=discord.Color.blurple(),
        )
        definition = SETTINGS_BY_KEY.get(self.selected_key) if self.selected_key else None
        if definition:
            source = (
                "🟡 Переопределено для этого сервера"
                if settings.has_override(self.guild.id, definition.key)
                else "⚪ Default из `config.py`"
            )
            embed.add_field(
                name=f"{definition.label} (`{definition.key}`)",
                value=f"**Текущее значение:** {format_current_value(self.guild, definition)}\n"
                f"**Источник:** {source}\n{definition.description}",
                inline=False,
            )
        else:
            page_definitions = definitions[self.page * PAGE_SIZE : (self.page + 1) * PAGE_SIZE]
            lines = [
                f"{'🟡' if settings.has_override(self.guild.id, item.key) else '⚪'} "
                f"**{item.label}:** {format_current_value(self.guild, item)}"
                for item in page_definitions[:10]
            ]
            if len(page_definitions) > 10:
                lines.append(f"*…ещё {len(page_definitions) - 10}; выберите настройку из списка.*")
            embed.add_field(name="Текущие значения", value="\n".join(lines) or "В этом разделе нет настроек.", inline=False)
        return embed


class SettingsPanelCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="settings", description="Изменить каналы, роли и параметры сервера")
    @app_commands.default_permissions(administrator=True)
    @app_commands.guild_only()
    async def settings_cmd(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return await interaction.response.send_message(
                "Команда доступна только администраторам сервера.",
                ephemeral=True,
            )
        if member.id != guild.owner_id and not member.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Открыть настройки может только владелец сервера или администратор.",
                ephemeral=True,
            )

        await settings.migrate_legacy_form_settings(guild.id)
        view = SettingsPanelView(guild, member.id)
        await interaction.response.send_message(
            embed=view.build_embed(),
            view=view,
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(SettingsPanelCog(bot))
