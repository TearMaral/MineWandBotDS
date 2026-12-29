import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aiosqlite
import database

_config_db = tempfile.TemporaryDirectory()
database.DB_PATH = str(Path(_config_db.name) / "config.db")

from utils.settings import SettingsManager


class SettingsManagerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.manager = SettingsManager(str(Path(self.temp_dir.name) / "settings.db"))
        await self.manager.init()

    async def asyncTearDown(self) -> None:
        self.temp_dir.cleanup()

    async def test_boolean_override_is_guild_scoped_and_reset_restores_default(self) -> None:
        guild_id = 123
        other_guild_id = 456

        self.assertFalse(self.manager.get_bool(guild_id, "FORM_ENABLED:coder", True))
        await self.manager.set(guild_id, "FORM_ENABLED:coder", True)

        self.assertTrue(self.manager.get_bool(guild_id, "FORM_ENABLED:coder"))
        self.assertFalse(self.manager.get_bool(other_guild_id, "FORM_ENABLED:coder", True))
        self.assertTrue(self.manager.has_override(guild_id, "FORM_ENABLED:coder"))

        reloaded_manager = SettingsManager(self.manager.db_path)
        await reloaded_manager.init()
        self.assertTrue(reloaded_manager.get_bool(guild_id, "FORM_ENABLED:coder"))
        self.assertFalse(reloaded_manager.get_bool(other_guild_id, "FORM_ENABLED:coder", True))

        await self.manager.reset(guild_id, "FORM_ENABLED:coder")

        self.assertFalse(self.manager.has_override(guild_id, "FORM_ENABLED:coder"))
        self.assertFalse(self.manager.get_bool(guild_id, "FORM_ENABLED:coder", True))

    async def test_legacy_form_settings_are_migrated_for_guild(self) -> None:
        async with aiosqlite.connect(self.manager.db_path) as db:
            await db.execute(
                "CREATE TABLE form_settings (role_key TEXT PRIMARY KEY, enabled INTEGER NOT NULL)"
            )
            await db.execute(
                "INSERT INTO form_settings (role_key, enabled) VALUES (?, ?)",
                ("builder", 0),
            )
            await db.commit()

        await self.manager.migrate_legacy_form_settings(789)

        self.assertFalse(self.manager.get_bool(789, "FORM_ENABLED:builder", True))
        self.assertTrue(self.manager.has_override(789, "FORM_ENABLED:builder"))

    async def test_channel_override_is_resolved_for_its_guild(self) -> None:
        guild_id = 321
        selected_channel = object()
        guild = SimpleNamespace(
            id=guild_id,
            get_channel=lambda channel_id: selected_channel if channel_id == 654 else None,
        )
        await self.manager.set(guild_id, "CH_LOGS", 654)

        with patch.object(self.manager, "_channel_matches", return_value=True):
            self.assertIs(self.manager.resolve_channel(guild, "CH_LOGS"), selected_channel)
        self.assertTrue(self.manager.has_override(guild_id, "CH_LOGS"))
