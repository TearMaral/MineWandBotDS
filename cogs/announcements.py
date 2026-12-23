import discord
from discord import app_commands
from discord.ext import commands
from utils.checks import is_boss

EMBED_COLORS = {
    "blurple": discord.Color.blurple(),
    "gold": discord.Color.gold(),
    "green": discord.Color.green(),
    "red": discord.Color.red(),
    "purple": discord.Color.purple(),
    "dark": discord.Color.dark_embed(),
}


class CreatePostModal(discord.ui.Modal, title="Создание оформленного поста"):
    post_title = discord.ui.TextInput(
        label="Заголовок (необязательно)",
        placeholder="Например: Обновление сервера #01 — Новая система крафта",
        max_length=256,
        required=False,
    )
    post_body = discord.ui.TextInput(
        label="Основной текст (поддерживает Markdown)",
        style=discord.TextStyle.paragraph,
        placeholder="Используйте **жирный**, *курсив*, списки и упоминания каналов <#ID>...",
        min_length=1,
        max_length=4000,
        required=True,
    )
    image_url = discord.ui.TextInput(
        label="Ссылка на баннер / картинку (необязательно)",
        placeholder="https://...",
        max_length=500,
        required=False,
    )
    footer_text = discord.ui.TextInput(
        label="Нижний колонтитул / Подпись (необязательно)",
        placeholder="Например: Команда разработки MineWand",
        max_length=200,
        required=False,
    )

    def __init__(
        self,
        target_channel: discord.TextChannel,
        color: discord.Color,
        ping_everyone: bool = False,
        ping_role: discord.Role | None = None,
    ):
        super().__init__()
        self.target_channel = target_channel
        self.color = color
        self.ping_everyone = ping_everyone
        self.ping_role = ping_role

    async def on_submit(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title=self.post_title.value.strip() or None,
            description=self.post_body.value,
            color=self.color,
            timestamp=discord.utils.utcnow(),
        )

        img = self.image_url.value.strip()
        if img.startswith(("http://", "https://")):
            embed.set_image(url=img)

        if self.footer_text.value.strip():
            embed.set_footer(text=self.footer_text.value.strip())

        pings = []
        if self.ping_everyone:
            pings.append("@everyone")
        if self.ping_role:
            pings.append(self.ping_role.mention)
        ping_text = " ".join(pings) if pings else None

        allowed = discord.AllowedMentions(
            everyone=self.ping_everyone,
            roles=[self.ping_role] if self.ping_role else False,
            users=False,
        )

        try:
            sent_msg = await self.target_channel.send(
                content=ping_text,
                embed=embed,
                allowed_mentions=allowed,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                f"❌ Не удалось отправить пост в {self.target_channel.mention}: `{exc}`",
                ephemeral=True,
            )

        await interaction.response.send_message(
            f"✅ Пост опубликован в {self.target_channel.mention}!\n"
            f"ID сообщения для будущего редактирования: `{sent_msg.id}`",
            ephemeral=True,
        )


class EditPostModal(discord.ui.Modal, title="Редактирование поста бота"):
    def __init__(self, target_message: discord.Message, old_embed: discord.Embed):
        super().__init__()
        self.target_message = target_message
        self.old_embed = old_embed

        self.post_title = discord.ui.TextInput(
            label="Заголовок",
            default=old_embed.title or "",
            max_length=256,
            required=False,
        )
        self.post_body = discord.ui.TextInput(
            label="Основной текст",
            style=discord.TextStyle.paragraph,
            default=old_embed.description or "",
            min_length=1,
            max_length=4000,
            required=True,
        )
        self.image_url = discord.ui.TextInput(
            label="Ссылка на баннер / картинку",
            default=old_embed.image.url if old_embed.image else "",
            max_length=500,
            required=False,
        )
        self.footer_text = discord.ui.TextInput(
            label="Нижний колонтитул / Подпись",
            default=old_embed.footer.text if old_embed.footer else "",
            max_length=200,
            required=False,
        )

        self.add_item(self.post_title)
        self.add_item(self.post_body)
        self.add_item(self.image_url)
        self.add_item(self.footer_text)

    async def on_submit(self, interaction: discord.Interaction):
        updated_embed = discord.Embed(
            title=self.post_title.value.strip() or None,
            description=self.post_body.value,
            color=self.old_embed.color or discord.Color.blurple(),
            timestamp=self.old_embed.timestamp or discord.utils.utcnow(),
        )

        # Сохраняем авторство, миниатюру и поля исходной карточки
        if self.old_embed.author and self.old_embed.author.name:
            updated_embed.set_author(
                name=self.old_embed.author.name,
                url=self.old_embed.author.url or None,
                icon_url=self.old_embed.author.icon_url or None,
            )
        if self.old_embed.thumbnail and self.old_embed.thumbnail.url:
            updated_embed.set_thumbnail(url=self.old_embed.thumbnail.url)
        for field in self.old_embed.fields:
            updated_embed.add_field(name=field.name, value=field.value, inline=field.inline)

        img = self.image_url.value.strip()
        if img.startswith(("http://", "https://")):
            updated_embed.set_image(url=img)

        if self.footer_text.value.strip():
            updated_embed.set_footer(
                text=self.footer_text.value.strip(),
                icon_url=self.old_embed.footer.icon_url if self.old_embed.footer else None,
            )

        try:
            await self.target_message.edit(embed=updated_embed)
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                f"❌ Не удалось отредактировать сообщение: `{exc}`", ephemeral=True
            )

        await interaction.response.send_message(
            f"✅ Сообщение `{self.target_message.id}` успешно обновлено!", ephemeral=True
        )


class AnnouncementsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="post", description="Опубликовать красивый Embed-пост от имени бота")
    @app_commands.describe(
        channel="Канал для публикации (по умолчанию — текущий)",
        color="Цвет боковой полоски карточки",
        ping_everyone="Упомянуть @everyone?",
        ping_role="Упомянуть конкретную роль (необязательно)",
    )
    @app_commands.choices(
        color=[
            app_commands.Choice(name="Сине-фиолетовый (Blurple)", value="blurple"),
            app_commands.Choice(name="Золотой (Важное / Новости)", value="gold"),
            app_commands.Choice(name="Зелёный (Обновления / Успех)", value="green"),
            app_commands.Choice(name="Красный (Правила / Внимание)", value="red"),
            app_commands.Choice(name="Фиолетовый (Ивенты / Разработка)", value="purple"),
            app_commands.Choice(name="Тёмный (Справочник / Нейтральный)", value="dark"),
        ]
    )
    async def post_cmd(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
        color: str = "blurple",
        ping_everyone: bool = False,
        ping_role: discord.Role | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message("❌ Доступно только руководству и кураторам.", ephemeral=True)

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, discord.TextChannel):
            return await interaction.response.send_message("❌ Выберите текстовый канал.", ephemeral=True)

        embed_color = EMBED_COLORS.get(color, discord.Color.blurple())
        await interaction.response.send_modal(
            CreatePostModal(target_ch, embed_color, ping_everyone=ping_everyone, ping_role=ping_role)
        )

    @app_commands.command(name="edit_post", description="Отредактировать существующий Embed-пост бота по ID")
    @app_commands.describe(
        message_id="ID сообщения бота (ПКМ по сообщению -> Копировать ID)",
        channel="Канал, в котором находится сообщение (по умолчанию — текущий)",
    )
    async def edit_post_cmd(
        self,
        interaction: discord.Interaction,
        message_id: str,
        channel: discord.TextChannel | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message("❌ Доступно только руководству и кураторам.", ephemeral=True)

        if not message_id.isdigit():
            return await interaction.response.send_message("❌ Некорректный ID сообщения.", ephemeral=True)

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, discord.TextChannel):
            return await interaction.response.send_message("❌ Выберите текстовый канал.", ephemeral=True)

        try:
            msg = await target_ch.fetch_message(int(message_id))
        except discord.NotFound:
            return await interaction.response.send_message(
                "❌ Сообщение с таким ID не найдено в указанном канале.", ephemeral=True
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                f"❌ Не удалось прочитать сообщение: `{exc}`", ephemeral=True
            )

        if not self.bot.user or msg.author.id != self.bot.user.id:
            return await interaction.response.send_message(
                "❌ Бот может редактировать только свои собственные сообщения.", ephemeral=True
            )

        if not msg.embeds:
            return await interaction.response.send_message(
                "❌ В этом сообщении нет Embed-карточки для редактирования.", ephemeral=True
            )

        await interaction.response.send_modal(EditPostModal(msg, msg.embeds[0]))

    @app_commands.command(name="say", description="Отправить обычное текстовое сообщение от лица бота")
    @app_commands.describe(text="Текст сообщения", channel="Канал (по умолчанию — текущий)")
    async def say_cmd(
        self,
        interaction: discord.Interaction,
        text: str,
        channel: discord.TextChannel | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message("❌ Доступно только руководству.", ephemeral=True)

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, discord.TextChannel):
            return await interaction.response.send_message("❌ Выберите текстовый канал.", ephemeral=True)

        try:
            await target_ch.send(text, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                f"❌ Не удалось отправить сообщение: `{exc}`", ephemeral=True
            )

        await interaction.response.send_message(f"✅ Сообщение отправлено в {target_ch.mention}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AnnouncementsCog(bot))
