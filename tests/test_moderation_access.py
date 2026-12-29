import atexit
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
import database

_test_database_dir = tempfile.TemporaryDirectory()
atexit.register(_test_database_dir.cleanup)
database.DB_PATH = f"{_test_database_dir.name}/database.db"


class UnwarnAccessTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from cogs.moderation import ModerationCog

        cls.moderation_cog = ModerationCog

    async def test_unwarn_denies_staff_without_moderator_permissions(self):
        cog = self.moderation_cog(bot=Mock())
        interaction = SimpleNamespace(
            guild=object(),
            user=Mock(spec=discord.Member),
            response=SimpleNamespace(send_message=AsyncMock()),
        )

        with (
            patch("cogs.moderation.is_moderator", return_value=False),
            patch("cogs.moderation.is_staff", return_value=True) as is_staff,
        ):
            await self.moderation_cog.unwarn_cmd.callback(cog, interaction, 1)

        is_staff.assert_not_called()
        interaction.response.send_message.assert_awaited_once_with(
            "❌ Доступно только модерации.",
            ephemeral=True,
        )


if __name__ == "__main__":
    unittest.main()
