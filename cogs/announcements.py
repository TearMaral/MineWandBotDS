from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks
from utils.checks import is_boss

EMBED_COLORS = {
    "blurple": discord.Color.blurple(),
    "gold": discord.Color.gold(),
    "green": discord.Color.green(),
    "red": discord.Color.red(),
    "purple": discord.Color.purple(),
    "dark": discord.Color.dark_embed(),
}

DB_PATH = Path("data/scheduled_posts.db")


def get_tz() -> timezone:
    raw = (os.getenv("POST_TZ_OFFSET") or "3").strip()
    try:
        hours = int(raw)
    except ValueError:
        hours = 3
    return timezone(timedelta(hours=hours))


def parse_publish_time(raw: str | None) -> tuple[datetime | None, str | None]:
    """
    Парсит время публикации в UTC.
    Поддерживает:
    - относительное: 30m, 2h, 1d, 30м, 2ч, 1д, 1d 2h 30m
    - время сегодня/завтра: 18:30
    - дата и время: 31.12 18:30, 31.12.2026 18:30, 2026-12-31 18:30
    """
    if not raw or not raw.strip():
        return None, None

    text = raw.strip().lower()
    now_utc = datetime.now(timezone.utc)
    local_tz = get_tz()
    now_local = now_utc.astimezone(local_tz)

    # 1. Относительное время (например: "1d 2h 30m" или "через 45м")
    rel_text = re.sub(r"^(через|in)\s+", "", text).strip()
    rel_matches = re.findall(r"(\d+)\s*(d|д|дн|h|ч|час|m|м|мин|s|с|сек)", rel_text)
    if rel_matches and re.fullmatch(
        r"(\d+\s*(d|д|дн|h|ч|час|m|м|мин|s|с|сек)\s*)+", rel_text
    ):
        total = timedelta()
        for num_str, unit in rel_matches:
            num = int(num_str)
            if unit in ("d", "д", "дн"):
                total += timedelta(days=num)
            elif unit in ("h", "ч", "час"):
                total += timedelta(hours=num)
            elif unit in ("m", "м", "мин"):
                total += timedelta(minutes=num)
            elif unit in ("s", "с", "сек"):
                total += timedelta(seconds=num)
        if total.total_seconds() < 30:
            return None, "Минимальное время отложки — 30 секунд."
        return now_utc + total, None

    # 2. Только время (ЧЧ:ММ) — сегодня, или завтра если уже прошло
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        try:
            hour, minute = map(int, text.split(":"))
            candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if candidate <= now_local:
                candidate += timedelta(days=1)
            return candidate.astimezone(timezone.utc), None
        except ValueError:
            return None, "Некорректное время. Пример: `18:30`."

    # 3. Полные форматы даты и времени
    formats = (
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d %H:%M",
        "%d.%m %H:%M",
    )
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if fmt == "%d.%m %H:%M":
                dt = dt.replace(year=now_local.year)
                dt = dt.replace(tzinfo=local_tz)
                if dt <= now_local:
                    dt = dt.replace(year=now_local.year + 1)
            else:
                dt = dt.replace(tzinfo=local_tz)

            dt_utc = dt.astimezone(timezone.utc)
            if dt_utc <= now_utc + timedelta(seconds=10):
                return None, "Указанное время уже прошло."
            return dt_utc, None
        except ValueError:
            continue

    return None, (
        "Не удалось распознать время. Примеры:\n"
        "• `30m`, `2ч`, `1d 3h`\n"
        "• `18:30`\n"
        "• `31.12 18:30` или `31.12.2026 18:30` или `2026-12-31 18:30`"
    )


def parse_hex_color(raw: str | None) -> discord.Color | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        return discord.Color(int(cleaned, 16))
    return None


def build_post_embed(
    title: str | None,
    body: str,
    color: discord.Color,
    image_url: str | None = None,
    footer_text: str | None = None,
    timestamp: datetime | None = None,
) -> discord.Embed:
    embed = discord.Embed(
        title=(title or "").strip() or None,
        description=body,
        color=color,
        timestamp=timestamp or discord.utils.utcnow(),
    )
    if image_url and image_url.strip().startswith(("http://", "https://")):
        embed.set_image(url=image_url.strip())
    if footer_text and footer_text.strip():
        embed.set_footer(text=footer_text.strip())
    return embed


def build_pings_and_mentions(
    ping_everyone: bool,
    ping_role_id: int | None,
    guild: discord.Guild | None,
) -> tuple[str | None, discord.AllowedMentions]:
    pings: list[str] = []
    roles_list: list[discord.Role] | bool = False

    if ping_everyone:
        pings.append("@everyone")
    if ping_role_id:
        pings.append(f"<@&{ping_role_id}>")
        if guild:
            role = guild.get_role(ping_role_id)
            if role:
                roles_list = [role]

    allowed = discord.AllowedMentions(
        everyone=ping_everyone,
        roles=roles_list,
        users=False,
    )
    return (" ".join(pings) if pings else None), allowed


class PostDatabase:
    def __init__(self, path: Path = DB_PATH) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    author_id INTEGER NOT NULL,
                    title TEXT,
                    body TEXT NOT NULL,
                    image_url TEXT,
                    footer_text TEXT,
                    color_value INTEGER NOT NULL,
                    ping_everyone INTEGER NOT NULL DEFAULT 0,
                    ping_role_id INTEGER,
                    publish_at REAL NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def add_post(self, data: dict) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scheduled_posts (
                    guild_id, channel_id, author_id, title, body,
                    image_url, footer_text, color_value,
                    ping_everyone, ping_role_id, publish_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["guild_id"],
                    data["channel_id"],
                    data["author_id"],
                    data["title"],
                    data["body"],
                    data["image_url"],
                    data["footer_text"],
                    data["color_value"],
                    1 if data["ping_everyone"] else 0,
                    data["ping_role_id"],
                    data["publish_at"],
                    data["created_at"],
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get_due_posts(self, now_ts: float) -> list[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM scheduled_posts WHERE publish_at <= ? ORDER BY publish_at ASC",
                (now_ts,),
            ).fetchall()

    def list_posts(self, guild_id: int) -> list[sqlite3.Row]:
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM scheduled_posts WHERE guild_id = ? ORDER BY publish_at ASC",
                (guild_id,),
            ).fetchall()

    def get_post(self, post_id: int, guild_id: int) -> sqlite3.Row | None:
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM scheduled_posts WHERE id = ? AND guild_id = ?",
                (post_id, guild_id),
            ).fetchone()

    def delete_post(self, post_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM scheduled_posts WHERE id = ?", (post_id,))
            conn.commit()
            return cur.rowcount > 0


class PostPreviewView(discord.ui.View):
    def __init__(
        self,
        cog: "AnnouncementsCog",
        draft: dict,
        author_id: int,
    ) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.draft = draft
        self.author_id = author_id

        if draft.get("publish_dt"):
            self.confirm_btn.label = "Запланировать"
            self.confirm_btn.emoji = "⏰"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "❌ Этот предпросмотр открыт другим пользователем.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Опубликовать", style=discord.ButtonStyle.green, emoji="✅")
    async def confirm_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        publish_dt: datetime | None = self.draft.get("publish_dt")

        if publish_dt is not None:
            now_utc = datetime.now(timezone.utc)
            if publish_dt <= now_utc:
                return await interaction.response.edit_message(
                    content="❌ Выбранное время публикации уже прошло. Создайте пост заново.",
                    embed=None,
                    view=None,
                )

            post_id = self.cog.db.add_post(
                {
                    "guild_id": interaction.guild_id or 0,
                    "channel_id": self.draft["channel"].id,
                    "author_id": self.author_id,
                    "title": self.draft["title"],
                    "body": self.draft["body"],
                    "image_url": self.draft["image_url"],
                    "footer_text": self.draft["footer_text"],
                    "color_value": self.draft["color"].value,
                    "ping_everyone": self.draft["ping_everyone"],
                    "ping_role_id": self.draft["ping_role_id"],
                    "publish_at": publish_dt.timestamp(),
                    "created_at": now_utc.timestamp(),
                }
            )
            ts = int(publish_dt.timestamp())
            self.stop()
            return await interaction.response.edit_message(
                content=(
                    f"⏰ **Пост запланирован!** (ID: `{post_id}`)\n"
                    f"Канал: {self.draft['channel'].mention}\n"
                    f"Время публикации: <t:{ts}:F> (<t:{ts}:R>)\n"
                    f"Отменить: `/cancel_post post_id:{post_id}`"
                ),
                embed=None,
                view=None,
            )

        # Мгновенная публикация
        target_ch = self.draft["channel"]
        embed = build_post_embed(
            title=self.draft["title"],
            body=self.draft["body"],
            color=self.draft["color"],
            image_url=self.draft["image_url"],
            footer_text=self.draft["footer_text"],
        )
        ping_text, allowed = build_pings_and_mentions(
            self.draft["ping_everyone"],
            self.draft["ping_role_id"],
            interaction.guild,
        )

        try:
            sent_msg = await target_ch.send(
                content=ping_text,
                embed=embed,
                allowed_mentions=allowed,
            )
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.edit_message(
                content=f"❌ Не удалось отправить пост в {target_ch.mention}: `{exc}`",
                embed=None,
                view=None,
            )

        self.stop()
        await interaction.response.edit_message(
            content=(
                f"✅ Пост опубликован в {target_ch.mention}!\n"
                f"ID сообщения для редактирования: `{sent_msg.id}`"
            ),
            embed=None,
            view=None,
        )

    @discord.ui.button(label="Изменить", style=discord.ButtonStyle.blurple, emoji="✏️")
    async def edit_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.send_modal(
            CreatePostModal(
                cog=self.cog,
                target_channel=self.draft["channel"],
                color=self.draft["color"],
                ping_everyone=self.draft["ping_everyone"],
                ping_role_id=self.draft["ping_role_id"],
                publish_dt=self.draft["publish_dt"],
                default_title=self.draft["title"] or "",
                default_body=self.draft["body"] or "",
                default_image=self.draft["image_url"] or "",
                default_footer=self.draft["footer_text"] or "",
            )
        )

    @discord.ui.button(label="Отменить", style=discord.ButtonStyle.red, emoji="🗑️")
    async def cancel_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        self.stop()
        await interaction.response.edit_message(
            content="🗑️ Создание поста отменено.",
            embed=None,
            view=None,
        )


class CreatePostModal(discord.ui.Modal, title="Создание оформленного поста"):
    def __init__(
        self,
        cog: "AnnouncementsCog",
        target_channel: discord.TextChannel | discord.Thread,
        color: discord.Color,
        ping_everyone: bool = False,
        ping_role_id: int | None = None,
        publish_dt: datetime | None = None,
        default_title: str = "",
        default_body: str = "",
        default_image: str = "",
        default_footer: str = "",
    ) -> None:
        super().__init__()
        self.cog = cog
        self.target_channel = target_channel
        self.color = color
        self.ping_everyone = ping_everyone
        self.ping_role_id = ping_role_id
        self.publish_dt = publish_dt

        self.post_title = discord.ui.TextInput(
            label="Заголовок (необязательно)",
            placeholder="Например: Обновление сервера #01 — Новая система крафта",
            default=default_title,
            max_length=256,
            required=False,
        )
        self.post_body = discord.ui.TextInput(
            label="Основной текст (поддерживает Markdown)",
            style=discord.TextStyle.paragraph,
            placeholder="Используйте **жирный**, *курсив*, списки и упоминания каналов <#ID>...",
            default=default_body,
            min_length=1,
            max_length=4000,
            required=True,
        )
        self.image_url = discord.ui.TextInput(
            label="Ссылка на баннер / картинку (необязательно)",
            placeholder="https://...",
            default=default_image,
            max_length=500,
            required=False,
        )
        self.footer_text = discord.ui.TextInput(
            label="Нижний колонтитул / Подпись (необязательно)",
            placeholder="Например: Команда разработки MineWand",
            default=default_footer,
            max_length=200,
            required=False,
        )

        self.add_item(self.post_title)
        self.add_item(self.post_body)
        self.add_item(self.image_url)
        self.add_item(self.footer_text)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        draft = {
            "channel": self.target_channel,
            "color": self.color,
            "ping_everyone": self.ping_everyone,
            "ping_role_id": self.ping_role_id,
            "publish_dt": self.publish_dt,
            "title": self.post_title.value.strip() or None,
            "body": self.post_body.value,
            "image_url": self.image_url.value.strip() or None,
            "footer_text": self.footer_text.value.strip() or None,
        }

        embed = build_post_embed(
            title=draft["title"],
            body=draft["body"],
            color=draft["color"],
            image_url=draft["image_url"],
            footer_text=draft["footer_text"],
            timestamp=draft["publish_dt"] or discord.utils.utcnow(),
        )

        info_lines = [f"👁️ **Предпросмотр поста** → {self.target_channel.mention}"]
        if self.publish_dt:
            ts = int(self.publish_dt.timestamp())
            info_lines.append(f"⏰ Публикация: <t:{ts}:F> (<t:{ts}:R>)")
        if self.ping_everyone or self.ping_role_id:
            ping_preview, _ = build_pings_and_mentions(
                self.ping_everyone, self.ping_role_id, interaction.guild
            )
            info_lines.append(f"🔔 Упоминания: {ping_preview}")

        view = PostPreviewView(self.cog, draft, interaction.user.id)
        await interaction.response.send_message(
            content="\n".join(info_lines),
            embed=embed,
            view=view,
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
        self.db = PostDatabase()

    async def cog_load(self) -> None:
        self.scheduler_loop.start()

    async def cog_unload(self) -> None:
        self.scheduler_loop.cancel()

    async def _publish_db_row(self, row: sqlite3.Row) -> tuple[bool, str]:
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(row["channel_id"])
            except Exception as exc:
                return False, f"Канал недоступен: {exc}"

        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return False, "Канал не является текстовым."

        guild = self.bot.get_guild(row["guild_id"])
        embed = build_post_embed(
            title=row["title"],
            body=row["body"],
            color=discord.Color(row["color_value"]),
            image_url=row["image_url"],
            footer_text=row["footer_text"],
            timestamp=datetime.now(timezone.utc),
        )
        ping_text, allowed = build_pings_and_mentions(
            bool(row["ping_everyone"]),
            row["ping_role_id"],
            guild,
        )

        try:
            sent = await channel.send(
                content=ping_text,
                embed=embed,
                allowed_mentions=allowed,
            )
            return True, f"Опубликован в {channel.mention} (ID: `{sent.id}`)"
        except (discord.Forbidden, discord.HTTPException) as exc:
            return False, str(exc)

    @tasks.loop(seconds=15)
    async def scheduler_loop(self) -> None:
        now_ts = datetime.now(timezone.utc).timestamp()
        due_rows = self.db.get_due_posts(now_ts)
        for row in due_rows:
            ok, info = await self._publish_db_row(row)
            if ok:
                print(f"[Announcements] ✅ Отложенный пост #{row['id']}: {info}")
            else:
                print(f"[Announcements] ❌ Ошибка публикации поста #{row['id']}: {info}")
            self.db.delete_post(row["id"])

    @scheduler_loop.before_loop
    async def _before_scheduler(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="post", description="Опубликовать или запланировать Embed-пост от имени бота")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(
        channel="Канал или ветка для публикации (по умолчанию — текущий)",
        publish_at="Когда опубликовать: 30m, 2ч, 1d 3h, 18:30, 31.12.2026 18:00",
        color="Цвет боковой полоски карточки",
        custom_color="Свой HEX-цвет, например #ff8800 (перекрывает выбор color)",
        ping_everyone="Упомянуть @everyone?",
        ping_role="Упомянуть конкретную роль (необязательно)",
        image="Прикрепить картинку/баннер прямо с устройства (необязательно)",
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
        channel: discord.TextChannel | discord.Thread | None = None,
        publish_at: str | None = None,
        color: str = "blurple",
        custom_color: str | None = None,
        ping_everyone: bool = False,
        ping_role: discord.Role | None = None,
        image: discord.Attachment | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству и кураторам.", ephemeral=True
            )

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Выберите текстовый канал или ветку.", ephemeral=True
            )

        publish_dt, err = parse_publish_time(publish_at)
        if err:
            return await interaction.response.send_message(f"❌ {err}", ephemeral=True)

        embed_color = parse_hex_color(custom_color) or EMBED_COLORS.get(color, discord.Color.blurple())
        default_image = ""
        if image and (image.content_type or "").startswith("image/"):
            default_image = image.url

        await interaction.response.send_modal(
            CreatePostModal(
                cog=self,
                target_channel=target_ch,
                color=embed_color,
                ping_everyone=ping_everyone,
                ping_role_id=ping_role.id if ping_role else None,
                publish_dt=publish_dt,
                default_image=default_image,
            )
        )

    @app_commands.command(name="scheduled_posts", description="Показать список запланированных постов")
    @app_commands.default_permissions(manage_messages=True)
    async def scheduled_posts_cmd(self, interaction: discord.Interaction):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству и кураторам.", ephemeral=True
            )

        rows = self.db.list_posts(interaction.guild_id or 0)
        if not rows:
            return await interaction.response.send_message(
                "📭 Запланированных постов сейчас нет.", ephemeral=True
            )

        embed = discord.Embed(
            title=f"⏰ Запланированные посты ({len(rows)})",
            color=discord.Color.blurple(),
        )
        lines = []
        for row in rows[:20]:
            ts = int(row["publish_at"])
            title = (row["title"] or row["body"][:40]).replace("\n", " ")
            if len(title) > 50:
                title = title[:47] + "…"
            lines.append(
                f"**#{row['id']}** • <#{row['channel_id']}> • <t:{ts}:F> (<t:{ts}:R>)\n"
                f"└ `{title}`"
            )
        embed.description = "\n".join(lines)[:4000]
        embed.set_footer(text="Отменить: /cancel_post <id> • Опубликовать сразу: /post_now <id>")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="cancel_post", description="Отменить запланированный пост по ID")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(post_id="ID поста из команды /scheduled_posts")
    async def cancel_post_cmd(self, interaction: discord.Interaction, post_id: int):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству и кураторам.", ephemeral=True
            )

        row = self.db.get_post(post_id, interaction.guild_id or 0)
        if not row:
            return await interaction.response.send_message(
                f"❌ Запланированный пост `#{post_id}` не найден.", ephemeral=True
            )

        self.db.delete_post(post_id)
        await interaction.response.send_message(
            f"🗑️ Запланированный пост `#{post_id}` отменён.", ephemeral=True
        )

    @app_commands.command(name="post_now", description="Опубликовать запланированный пост прямо сейчас")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(post_id="ID поста из команды /scheduled_posts")
    async def post_now_cmd(self, interaction: discord.Interaction, post_id: int):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству и кураторам.", ephemeral=True
            )

        row = self.db.get_post(post_id, interaction.guild_id or 0)
        if not row:
            return await interaction.response.send_message(
                f"❌ Запланированный пост `#{post_id}` не найден.", ephemeral=True
            )

        ok, info = await self._publish_db_row(row)
        self.db.delete_post(post_id)
        if ok:
            await interaction.response.send_message(f"✅ Пост `#{post_id}`: {info}", ephemeral=True)
        else:
            await interaction.response.send_message(f"❌ Ошибка публикации `#{post_id}`: `{info}`", ephemeral=True)

    @app_commands.command(name="edit_post", description="Отредактировать существующий Embed-пост бота по ID")
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(
        message_id="ID сообщения бота (ПКМ по сообщению -> Копировать ID)",
        channel="Канал, в котором находится сообщение (по умолчанию — текущий)",
    )
    async def edit_post_cmd(
        self,
        interaction: discord.Interaction,
        message_id: str,
        channel: discord.TextChannel | discord.Thread | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству и кураторам.", ephemeral=True
            )

        if not message_id.isdigit():
            return await interaction.response.send_message("❌ Некорректный ID сообщения.", ephemeral=True)

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Выберите текстовый канал или ветку.", ephemeral=True
            )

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
    @app_commands.default_permissions(manage_messages=True)
    @app_commands.describe(text="Текст сообщения", channel="Канал (по умолчанию — текущий)")
    async def say_cmd(
        self,
        interaction: discord.Interaction,
        text: str,
        channel: discord.TextChannel | discord.Thread | None = None,
    ):
        if not isinstance(interaction.user, discord.Member) or not is_boss(interaction.user):
            return await interaction.response.send_message(
                "❌ Доступно только руководству.", ephemeral=True
            )

        target_ch = channel or interaction.channel
        if not isinstance(target_ch, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(
                "❌ Выберите текстовый канал или ветку.", ephemeral=True
            )

        try:
            await target_ch.send(text, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException) as exc:
            return await interaction.response.send_message(
                f"❌ Не удалось отправить сообщение: `{exc}`", ephemeral=True
            )

        await interaction.response.send_message(f"✅ Сообщение отправлено в {target_ch.mention}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(AnnouncementsCog(bot))
