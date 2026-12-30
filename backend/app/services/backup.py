"""Backup and restore of everything but the videos: accounts, settings, presets,
subscriptions, library entries – and the key that opens the stored secrets."""
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .. import config
from ..database import engine, prepare
from . import crypt

MAX_BYTES = 2 * 1024**3
BROKEN = "Das ist kein Backup von Tubesy, oder die Datei ist beschädigt"


class BackupError(ValueError):
    pass


def _workspace() -> str:
    return tempfile.mkdtemp(prefix="backup-", dir=config.CONFIG_DIR)


def create() -> Path:
    """Returns a ZIP in a folder of its own; the caller deletes that folder."""
    if engine.dialect.name != "sqlite":
        raise BackupError("Backups gibt es nur mit SQLite")
    crypt.encrypt("")  # makes sure the key exists
    folder = Path(_workspace())
    try:
        copy = folder / "tubesy.db"
        with closing(engine.raw_connection()) as source, closing(sqlite3.connect(copy)) as target:
            source.driver_connection.backup(target)
            target.execute("DELETE FROM sessions")  # nobody signs in with a stolen backup's cookies
            target.commit()
            target.execute("VACUUM")
        path = folder / "tubesy-backup.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy, "tubesy.db")
            z.write(crypt.key_file(), "secret.key")
            z.writestr("backup.json", json.dumps({"app": "tubesy", "version": config.VERSION, "created_at": datetime.now(timezone.utc).isoformat()}))
        copy.unlink()
        return path
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def restore(archive: Path) -> None:
    """Replaces the database with the one in the archive. Nothing changes unless
    the whole backup is readable and has an administrator who can sign in."""
    if engine.dialect.name != "sqlite":
        raise BackupError("Backups gibt es nur mit SQLite")
    folder = Path(_workspace())
    try:
        copy = folder / "tubesy.db"
        try:
            with zipfile.ZipFile(archive) as z:
                if json.loads(z.read("backup.json")).get("app") != "tubesy":
                    raise BackupError(BROKEN)
                if z.getinfo("tubesy.db").file_size > MAX_BYTES or z.getinfo("secret.key").file_size > 200:
                    raise BackupError(BROKEN)
                key = z.read("secret.key")
                with z.open("tubesy.db") as src, open(copy, "wb") as dst:
                    shutil.copyfileobj(src, dst)
            crypt.Fernet(key)
            with closing(sqlite3.connect(copy)) as db:
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise BackupError(BROKEN)
                admins = db.execute("SELECT count(*) FROM users WHERE role = 'admin' AND is_active").fetchone()[0]
        except (zipfile.BadZipFile, KeyError, ValueError, sqlite3.Error) as exc:
            raise exc if isinstance(exc, BackupError) else BackupError(BROKEN) from exc
        if not admins:
            raise BackupError("In diesem Backup gibt es keinen aktiven Administrator")
        old_key = crypt.key_file().read_bytes() if crypt.key_file().exists() else None
        crypt.write_key(key)
        try:
            with closing(sqlite3.connect(copy)) as source, closing(engine.raw_connection()) as target:
                source.backup(target.driver_connection)
        except BaseException:
            if old_key:
                crypt.write_key(old_key)
            raise
        engine.dispose()
        prepare()
        crypt.encrypt_existing(engine)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def receive_path() -> Path:
    fd, name = tempfile.mkstemp(prefix="restore-", suffix=".zip", dir=config.CONFIG_DIR)
    os.close(fd)
    return Path(name)
