"""Encryption of secrets in the database (cookies, client secrets, media server keys).

The key lies next to the database in CONFIG_DIR/secret.key, so a copy of the
database alone gives nothing away. Whoever can read the whole folder still can.
"""
import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from .. import config

log = logging.getLogger("tubesy.crypt")

PREFIX = "enc1:"
_fernet: Fernet | None = None


def key_file() -> Path:
    return config.CONFIG_DIR / "secret.key"


def write_key(key: bytes) -> None:
    global _fernet
    Fernet(key)  # raises on anything that is not a key
    path = key_file()
    part = path.with_suffix(".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    os.replace(part, path)
    _fernet = None


def _cipher() -> Fernet:
    global _fernet
    if _fernet is None:
        path = key_file()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_key(Fernet.generate_key())
        _fernet = Fernet(path.read_bytes().strip())
    return _fernet


def encrypt(text: str) -> str:
    return PREFIX + _cipher().encrypt(text.encode()).decode()


def decrypt(value: str | None) -> str | None:
    if not value or not value.startswith(PREFIX):
        return value  # from before 1.2
    try:
        return _cipher().decrypt(value[len(PREFIX):].encode()).decode()
    except InvalidToken:
        log.error("Ein Geheimnis lässt sich nicht entschlüsseln: Passt %s zur Datenbank?", key_file())
        return None


class Encrypted(TypeDecorator):
    """A text column that is encrypted on disk and plain in Python."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(value)

    def process_result_value(self, value, dialect):
        return decrypt(value)


def encrypt_existing(engine) -> None:
    """Encrypts what an older version stored as plain text."""
    with engine.begin() as conn:
        for table, column in (("users", "cookies"), ("oidc_providers", "client_secret")):
            rows = conn.exec_driver_sql(
                f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL AND {column} != '' AND substr({column}, 1, 5) != '{PREFIX}'"
            ).fetchall()
            for id_, value in rows:
                conn.exec_driver_sql(f"UPDATE {table} SET {column} = ? WHERE id = ?", (encrypt(value), id_))
