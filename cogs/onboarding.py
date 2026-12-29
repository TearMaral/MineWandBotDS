import discord
from discord import app_commands
from discord.ext import commands

import config

GUIDE_CHANNELS = (
    ("Правила сервера", "CH_RULES"),
    ("Верификация", "CH_VERIFY"),
    ("Информация и новости", "CH_INFO"),
    ("Поддержка", "CH_TICKETS"),
    ("Заявки в команду", "CH_APPLICATIONS"),
)


def build_guide_embed(guild: discord.Guild) -> discord.Embed | None:
    channel_lines = []
    for label, key in GUIDE_CHANNELS:
        channel_id = config.get_channel_id(key, guild.id)
        channel = guild.get_channel(channel_id) if channel_id else None
        if channel:
            channel_lines.append(f"**{label}:** {channel.mention}")

    if not channel_lines:
        return None

    embed = discord.Embed(
        title="Добро пожаловать в MineWand!",
        description="Краткая памятка и ссылки на полезные каналы сервера.",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="Полезные каналы", value="\n".join(channel_lines), inline=False)
    embed.set_footer(text="Команда /guide всегда покажет эту памятку")
    return embed


class OnboardingCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="guide", description="Показать краткий путеводитель по серверу")
    @app_commands.guild_only()
    async def guide(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message(
                "Эта команда доступна только на сервере.",
                ephemeral=True,
            )

        embed = build_guide_embed(interaction.guild)
        if not embed:
            return await interaction.response.send_message(
                "Не удалось найти каналы путеводителя. Попросите администрацию проверить настройки каналов.",
                ephemeral=True,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(OnboardingCog(bot))
