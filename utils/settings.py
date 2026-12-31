from __future__ import annotations

import aiosqlite
import discord

import config
from database import DB_PATH
from utils.settings_schema import SETTINGS_BY_KEY, SettingDef


class SettingsManager:
    def __init__(self, db_path: str = DB_PATH) -> None:
        self.db_path = db_path
        self._cache: dict[tuple[int, str], str] = {}

    async def init(self) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild_id INTEGER NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    PRIMARY KEY (guild_id, key)
                )
                """
            )
            await db.commit()
            async with db.execute("SELECT guild_id, key, value FROM guild_settings") as cursor:
                rows = await cursor.fetchall()
        self._cache = {(int(guild_id), key): value for guild_id, key, value in rows}

    def _normalize_key(self, key: str) -> str:
        return config.ROLE_ALIASES.get(key, key)

    def has_override(self, guild_id: int, key: str) -> bool:
        return (guild_id, self._normalize_key(key)) in self._cache

    def _definition(self, key: str) -> SettingDef:
        normalized = self._normalize_key(key)
        try:
            return SETTINGS_BY_KEY[normalized]
        except KeyError as exc:
            raise KeyError(f"Unknown settings key: {key}") from exc

    def _get_default(self, guild_id: int, definition: SettingDef) -> object:
        if definition.kind == "role":
            return config.get_role_id(definition.key, guild_id)
        if definition.kind in ("text_channel", "voice_channel", "category"):
            return config.get_channel_id(definition.key, guild_id)
        if definition.default_key:
            return config.ENABLED_FORMS.get(definition.default_key, definition.default_value)
        return definition.default_value

    def get_raw(self, guild_id: int, key: str) -> object:
        normalized = self._normalize_key(key)
        value = self._cache.get((guild_id, normalized))
        if value is not None:
            return value
        return self._get_default(guild_id, self._definition(normalized))

    async def set(self, guild_id: int, key: str, value: object) -> None:
        normalized = self._normalize_key(key)
        definition = self._definition(normalized)
        if definition.kind == "bool":
            if not isinstance(value, bool):
                raise TypeError(f"{normalized} requires a bool value")
            stored_value = "1" if value else "0"
        elif definition.kind in ("role", "text_channel", "voice_channel", "category"):
            if isinstance(value, bool):
                raise TypeError(f"{normalized} requires a positive integer ID")
            try:
                id_value = int(value)
            except (TypeError, ValueError) as exc:
                raise TypeError(f"{normalized} requires a positive integer ID") from exc
            if id_value <= 0:
                raise ValueError(f"{normalized} requires a positive integer ID")
            stored_value = str(id_value)
        else:
            raise TypeError(f"Unsupported setting kind: {definition.kind}")

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(
                """
                INSERT INTO guild_settings (guild_id, key, value)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value
                """,
                (guild_id, normalized, stored_value),
            )
            await db.commit()
        self._cache[(guild_id, normalized)] = stored_value

    async def reset(self, guild_id: int, key: str) -> None:
        normalized = self._normalize_key(key)
        self._definition(normalized)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute(
                "DELETE FROM guild_settings WHERE guild_id = ? AND key = ?",
                (guild_id, normalized),
            )
            await db.commit()
        self._cache.pop((guild_id, normalized), None)

    async def reset_all(self, guild_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("DELETE FROM guild_settings WHERE guild_id = ?", (guild_id,))
            await db.commit()
        self._cache = {key: value for key, value in self._cache.items() if key[0] != guild_id}

    def get_int(self, guild_id: int, key: str, fallback: int = 0) -> int:
        value = self.get_raw(guild_id, key)
        try:
            return int(value) if value is not None and str(value) else fallback
        except (TypeError, ValueError):
            return fallback

    def get_bool(self, guild_id: int, key: str, fallback: bool = False) -> bool:
        value = self.get_raw(guild_id, key)
        if isinstance(value, bool):
            return value
        if value is None:
            return fallback
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _channel_matches(self, key: str, channel: discord.abc.GuildChannel) -> bool:
        kind = self._definition(key).kind
        if kind == "category":
            return isinstance(channel, discord.CategoryChannel)
        if kind == "voice_channel":
            return isinstance(channel, (discord.VoiceChannel, discord.StageChannel))
        if kind == "text_channel":
            return isinstance(channel, discord.TextChannel)
        return False

    def _find_default_channel(
        self,
        guild: discord.Guild,
        key: str,
    ) -> discord.abc.GuildChannel | None:
        definition = config.CHANNEL_DEFINITIONS.get(key)
        if not definition:
            return None

        channel_kind, keywords, category_keywords = definition
        if channel_kind == "category":
            candidates = list(guild.categories)
        elif channel_kind == "voice":
            candidates = [
                channel
                for channel in guild.channels
                if isinstance(channel, (discord.VoiceChannel, discord.StageChannel))
            ]
        else:
            candidates = [
                channel
                for channel in guild.channels
                if isinstance(channel, discord.TextChannel)
            ]

        for keyword in keywords:
            for channel in candidates:
                if category_keywords and not isinstance(channel, discord.CategoryChannel):
                    category_name = config.normalize_styled_text(channel.category.name) if channel.category else ""
                    if not any(item in category_name for item in category_keywords):
                        continue
                if keyword in config.normalize_styled_text(channel.name):
                    return channel
        return None

    def resolve_role(self, guild: discord.Guild, key: str) -> discord.Role | None:
        normalized = self._normalize_key(key)
        role_id = (
            self.get_int(guild.id, normalized)
            if self.has_override(guild.id, normalized)
            else config.get_role_id(normalized, guild.id)
        )
        if role_id:
            role = guild.get_role(role_id)
            if role:
                return role

        role_name = config.ROLE_DEFINITIONS.get(normalized)
        return discord.utils.get(guild.roles, name=role_name) if role_name else None

    def resolve_channel(
        self,
        guild: discord.Guild,
        key: str,
    ) -> discord.abc.GuildChannel | None:
        definition = self._definition(key)
        if definition.kind not in ("text_channel", "voice_channel", "category"):
            raise TypeError(f"{key} is not a channel setting")

        channel_id = (
            self.get_int(guild.id, key)
            if self.has_override(guild.id, key)
            else config.get_channel_id(key, guild.id)
        )
        channel = guild.get_channel(channel_id) if channel_id else None
        if channel and self._channel_matches(key, channel):
            return channel
        return self._find_default_channel(guild, key)

    def resolve_category(self, guild: discord.Guild, key: str) -> discord.CategoryChannel | None:
        channel = self.resolve_channel(guild, key)
        return channel if isinstance(channel, discord.CategoryChannel) else None

    def get_role_ids(self, guild: discord.Guild, keys: tuple[str, ...] | list[str]) -> list[int]:
        role_ids = []
        for key in keys:
            role = self.resolve_role(guild, key)
            if role:
                role_ids.append(role.id)
        return role_ids

    async def migrate_legacy_form_settings(self, guild_id: int) -> None:
        legacy_keys = {
            form_key: f"FORM_ENABLED:{form_key}"
            for form_key in config.ENABLED_FORMS
        }
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=5000")
            async with db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'form_settings'"
            ) as cursor:
                if not await cursor.fetchone():
                    return
            async with db.execute("SELECT role_key, enabled FROM form_settings") as cursor:
                rows = await cursor.fetchall()
            for role_key, enabled in rows:
                key = legacy_keys.get(role_key)
                if key:
                    await db.execute(
                        """
                        INSERT OR IGNORE INTO guild_settings (guild_id, key, value)
                        VALUES (?, ?, ?)
                        """,
                        (guild_id, key, "1" if enabled else "0"),
                    )
            await db.commit()
            async with db.execute(
                "SELECT key, value FROM guild_settings WHERE guild_id = ? AND key LIKE 'FORM_ENABLED:%'",
                (guild_id,),
            ) as cursor:
                migrated_rows = await cursor.fetchall()
        self._cache.update({(guild_id, key): value for key, value in migrated_rows})


settings = SettingsManager()
