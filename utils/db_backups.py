from contextlib import closing
import os
import sqlite3
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path


def create_database_backup(
    source_path: str | os.PathLike[str],
    backups_dir: str | os.PathLike[str],
    retention_count: int,
    backup_date: date | None = None,
) -> Path | None:
    if retention_count < 1:
        raise ValueError("retention_count must be at least 1")

    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(source)

    directory = Path(backups_dir)
    directory.mkdir(parents=True, exist_ok=True)

    backup_date = backup_date or datetime.now(timezone.utc).date()
    target = directory / f"database_{backup_date.isoformat()}_UTC.sqlite3"
    if target.exists():
        try:
            with closing(sqlite3.connect(target)) as existing_backup:
                result = existing_backup.execute("PRAGMA quick_check").fetchone()
            if result and result[0] == "ok":
                return None
        except sqlite3.DatabaseError:
            pass

    fd, temporary_name = tempfile.mkstemp(prefix=".database_backup_", suffix=".sqlite3", dir=directory)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        with closing(sqlite3.connect(source)) as source_db, closing(sqlite3.connect(temporary)) as backup_db:
            source_db.backup(backup_db)

        with closing(sqlite3.connect(temporary)) as backup_db:
            result = backup_db.execute("PRAGMA quick_check").fetchone()
        if not result or result[0] != "ok":
            raise sqlite3.DatabaseError(f"Backup integrity check failed: {result}")

        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)

    backups = sorted(directory.glob("database_*_UTC.sqlite3"))
    for expired in backups[:-retention_count]:
        expired.unlink()

    return target
