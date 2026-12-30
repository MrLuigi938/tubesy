"""A user's own cookies (Netscape cookies.txt) for sites that need a login.

They are written to a private temporary file for one yt-dlp call at a time and
never leave the server otherwise; the API only tells which sites are covered.
"""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .. import config

MAX_BYTES = 512 * 1024
INVALID = "Das ist keine cookies.txt im Netscape-Format"


def parse(text: str) -> list[dict]:
    """The cookies in the form Playwright expects; raises ValueError if there are none."""
    cookies = []
    for line in text.splitlines():
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line.removeprefix("#HttpOnly_")
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7 or not parts[0] or not parts[5]:
            raise ValueError(INVALID)
        domain, _sub, path, secure, expires, name, value = parts
        try:
            until = int(float(expires or 0))
        except ValueError:
            raise ValueError(INVALID)
        cookies.append({
            "domain": domain, "path": path or "/", "secure": secure.upper() == "TRUE", "httpOnly": http_only,
            "expires": until if until > 0 else -1, "name": name, "value": value.rstrip("\r"),
        })
    if not cookies:
        raise ValueError(INVALID)
    return cookies


def normalize(text: str) -> str:
    """Checked text with the header line yt-dlp insists on."""
    text = text.replace("\r\n", "\n").strip("\ufeff\n ")
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("Die Datei ist zu groß")
    parse(text)
    if not text.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
        text = "# Netscape HTTP Cookie File\n" + text
    return text + "\n"


def domains(text: str | None) -> list[str]:
    if not text:
        return []
    return sorted({c["domain"].lstrip(".").removeprefix("www.") for c in parse(text)})


def write(text: str, path: Path) -> Path:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


@contextmanager
def temporary(text: str | None):
    """The cookies as a file for the duration of one call (None without cookies)."""
    if not text:
        yield None
        return
    fd, name = tempfile.mkstemp(prefix="cookies-", suffix=".txt", dir=config.CONFIG_DIR)
    os.close(fd)
    try:
        yield write(text, Path(name))
    finally:
        Path(name).unlink(missing_ok=True)
