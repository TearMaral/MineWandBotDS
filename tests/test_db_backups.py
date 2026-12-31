import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from utils.db_backups import create_database_backup


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database = self.root / "database.db"
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE sample (value TEXT)")
            db.execute("INSERT INTO sample VALUES ('original')")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_creates_valid_backup(self):
        backup = create_database_backup(
            self.database,
            self.root / "backups",
            retention_count=3,
            backup_date=date(2026, 12, 29),
        )

        self.assertIsNotNone(backup)
        with sqlite3.connect(backup) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], "original")

    def test_does_not_replace_an_existing_daily_backup(self):
        backups_dir = self.root / "backups"
        backup_date = date(2026, 12, 29)
        first_backup = create_database_backup(self.database, backups_dir, 3, backup_date)
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE sample SET value = 'updated'")

        second_backup = create_database_backup(self.database, backups_dir, 3, backup_date)

        self.assertIsNone(second_backup)
        with sqlite3.connect(first_backup) as db:
            self.assertEqual(db.execute("SELECT value FROM sample").fetchone()[0], "original")

    def test_replaces_a_corrupt_daily_backup(self):
        backups_dir = self.root / "backups"
        backups_dir.mkdir()
        backup_date = date(2026, 12, 29)
        target = backups_dir / "database_2026-12-29_UTC.sqlite3"
        target.write_bytes(b"not a sqlite database")

        backup = create_database_backup(self.database, backups_dir, 3, backup_date)

        self.assertEqual(backup, target)
        with sqlite3.connect(backup) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0], "ok")

    def test_retains_only_the_newest_configured_number_of_database_backups(self):
        backups_dir = self.root / "backups"
        backups_dir.mkdir()
        unrelated = backups_dir / "backup_full.zip"
        unrelated.touch()

        for day in (27, 28, 29):
            create_database_backup(
                self.database,
                backups_dir,
                retention_count=2,
                backup_date=date(2026, 12, day),
            )

        names = {path.name for path in backups_dir.iterdir()}
        self.assertEqual(
            names,
            {
                "database_2026-12-28_UTC.sqlite3",
                "database_2026-12-29_UTC.sqlite3",
                "backup_full.zip",
            },
        )

    def test_rejects_invalid_retention_and_missing_database(self):
        with self.assertRaises(ValueError):
            create_database_backup(self.database, self.root / "backups", 0)

        with self.assertRaises(FileNotFoundError):
            create_database_backup(self.root / "missing.db", self.root / "backups", 1)


if __name__ == "__main__":
    unittest.main()
