import time
import discord
from discord.ext import commands
import config
from utils.checks import is_boss


def _get_role(guild: discord.Guild, key: str) -> discord.Role | None:
    role_id = config.get_role_id(key, guild.id)
    if role_id:
        role = guild.get_role(role_id)
        if role:
            return role
    name = config.ROLE_DEFINITIONS.get(key)
    return discord.utils.get(guild.roles, name=name) if name else None


def _fmt_ch(guild: discord.Guild, key: str, fallback: str) -> str:
    cid = config.get_channel_id(key, guild.id)
    return f"<#{cid}>" if cid else fallback


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.cooldowns: dict[int, float] = {}

    def _prune_cooldowns(self, now: float):
        expired = [uid for uid, ts in self.cooldowns.items() if ts <= now]
        for uid in expired:
            self.cooldowns.pop(uid, None)

    async def _send_log(self, guild: discord.Guild, embed: discord.Embed):
        log_id = config.get_channel_id("CH_LOGS", guild.id)
        if not log_id:
            return
        log_channel = guild.get_channel(log_id)
        if isinstance(log_channel, discord.TextChannel):
            try:
                await log_channel.send(embed=embed)
            except (discord.Forbidden, discord.HTTPException):
                pass

    async def _handle_trap(self, interaction: discord.Interaction, button_name: str):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        verified_role = _get_role(guild, "ROLE_VERIFIED")
        member_role = _get_role(guild, "ROLE_MEMBER")
        if (verified_role and verified_role in member.roles) or (member_role and member_role in member.roles):
            return await interaction.response.send_message(
                "✅ Вы уже прошли верификацию и имеете доступ ко всем каналам!", ephemeral=True
            )

        now = time.time()
        self._prune_cooldowns(now)
        self.cooldowns[member.id] = now + 60
        await interaction.response.send_message(
            "❌ **Вы нажали неверную кнопку!**\n"
            "Внимательно прочитайте инструкцию и нажмите зелёную кнопку **«Пройти верификацию»** через 1 минуту.",
            ephemeral=True,
        )

        embed = discord.Embed(
            title="⚠️ Сработала кнопка-ловушка верификации",
            description=(
                f"**Пользователь:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Нажатая кнопка:** `{button_name}`\n"
                f"**Аккаунт создан:** {discord.utils.format_dt(member.created_at, style='R')}"
            ),
            color=discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        await self._send_log(guild, embed)

    @discord.ui.button(
        label="Я робот",
        emoji="🤖",
        style=discord.ButtonStyle.secondary,
        custom_id="mw_verify_trap_1",
    )
    async def btn_trap_1(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_trap(interaction, "Я робот")

    @discord.ui.button(
        label="Пройти верификацию",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="mw_verify_pass",
    )
    async def btn_pass(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            return

        verified_role = _get_role(guild, "ROLE_VERIFIED")
        member_role = _get_role(guild, "ROLE_MEMBER")
        if not verified_role and not member_role:
            return await interaction.response.send_message(
                "❌ Роли верификации ещё не настроены на сервере. Сообщите администрации.",
                ephemeral=True,
            )

        roles_to_add = [r for r in (verified_role, member_role) if r and r not in member.roles]
        if not roles_to_add:
            return await interaction.response.send_message(
                "✅ Вы уже прошли верификацию!", ephemeral=True
            )

        now = time.time()
        self._prune_cooldowns(now)
        expire_at = self.cooldowns.get(member.id, 0)
        if now < expire_at:
            left = int(expire_at - now) + 1
            return await interaction.response.send_message(
                f"⏳ Вы недавно нажали неверную кнопку. Подождите ещё **{left} сек.** и попробуйте снова.",
                ephemeral=True,
            )

        try:
            await member.add_roles(*roles_to_add, reason="Прохождение верификации на сервере")
        except discord.Forbidden:
            return await interaction.response.send_message(
                "❌ У бота недостаточно прав для выдачи ролей. Проверьте, что роль бота стоит выше View Channels и Member.",
                ephemeral=True,
            )

        roles_mentions = ", ".join(r.mention for r in roles_to_add)
        rules_ref = _fmt_ch(guild, "CH_RULES", "канал правил")
        info_ref = _fmt_ch(guild, "CH_INFO", "канал информации")
        await interaction.response.send_message(
            f"🎉 **Верификация успешно пройдена!**\n"
            f"Вам выданы роли: {roles_mentions}. Обязательно загляните в {rules_ref} и {info_ref}!",
            ephemeral=True,
        )

        embed = discord.Embed(
            title="✅ Участник прошёл верификацию",
            description=(
                f"**Пользователь:** {member.mention} (`{member}` / `{member.id}`)\n"
                f"**Выданы роли:** {roles_mentions}\n"
                f"**Аккаунт создан:** {discord.utils.format_dt(member.created_at, style='R')}"
            ),
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        await self._send_log(guild, embed)

    @discord.ui.button(
        label="Отмена",
        emoji="✖️",
        style=discord.ButtonStyle.danger,
        custom_id="mw_verify_trap_2",
    )
    async def btn_trap_2(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_trap(interaction, "Отмена")


class VerifyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.add_view(VerifyView())

    @commands.command(name="верификация")
    async def send_verify_panel(self, ctx: commands.Context):
        """Публикует панель верификации в текущий канал (только для руководства)."""
        if not ctx.guild or not isinstance(ctx.author, discord.Member) or not is_boss(ctx.author):
            return await ctx.send("❌ Недостаточно прав.", delete_after=5)

        rules_ref = _fmt_ch(ctx.guild, "CH_RULES", "правила сервера")
        info_ref = _fmt_ch(ctx.guild, "CH_INFO", "информация")
        embed = discord.Embed(
            title="🛡️ Верификация на сервере MineWand",
            description=(
                "Добро пожаловать на официальный Discord-сервер проекта **MineWand**!\n\n"
                "Чтобы подтвердить, что вы не робот, и открыть доступ ко всем каналам сервера, "
                "нажмите на **зелёную кнопку** с галочкой ниже.\n\n"
                f"После входа рекомендуем ознакомиться с {rules_ref} и {info_ref}."
            ),
            color=discord.Color.green(),
        )
        embed.set_footer(text="Нажатие на неправильную кнопку заблокирует попытку на 1 минуту")

        await ctx.send(embed=embed, view=VerifyView())
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.HTTPException):
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(VerifyCog(bot))
