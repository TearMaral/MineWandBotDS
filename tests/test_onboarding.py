import atexit
import tempfile
import unittest
from unittest.mock import patch

import database

_test_database_dir = tempfile.TemporaryDirectory()
atexit.register(_test_database_dir.cleanup)
database.DB_PATH = f"{_test_database_dir.name}/database.db"


class FakeChannel:
    def __init__(self, channel_id):
        self.mention = f"<#{channel_id}>"


class FakeGuild:
    id = 123

    def get_channel(self, channel_id):
        return FakeChannel(channel_id) if channel_id == 456 else None


class OnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cogs.onboarding import build_guide_embed

        cls.build_guide_embed = staticmethod(build_guide_embed)

    @patch("cogs.onboarding.config.get_channel_id")
    def test_builds_guide_from_available_channels(self, get_channel_id):
        get_channel_id.side_effect = lambda key, guild_id: 456 if key == "CH_RULES" else 0

        embed = self.build_guide_embed(FakeGuild())

        self.assertIsNotNone(embed)
        self.assertIn("<#456>", embed.fields[0].value)
        self.assertEqual(embed.fields[0].name, "Полезные каналы")

    @patch("cogs.onboarding.config.get_channel_id", return_value=0)
    def test_returns_none_when_no_guide_channels_are_configured(self, get_channel_id):
        self.assertIsNone(self.build_guide_embed(FakeGuild()))


if __name__ == "__main__":
    unittest.main()
