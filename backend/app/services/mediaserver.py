"""Tells Jellyfin, Emby or Plex to look for new videos after downloads."""
import asyncio
import logging
import urllib.error
import urllib.request

from ..database import SessionLocal
from . import settings as app_settings
from .crypt import decrypt

log = logging.getLogger("tubesy.mediaserver")

KINDS = ("jellyfin", "emby", "plex")
DELAY = 20  # seconds; the videos of a playlist cause one scan, not fifty
_task: asyncio.Task | None = None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # the key must not travel to another server


def refresh(kind: str, url: str, token: str) -> None:
    """Starts a scan of all libraries; raises ValueError with a readable reason."""
    base = url.rstrip("/")
    if kind == "plex":
        request = urllib.request.Request(f"{base}/library/sections/all/refresh", headers={"X-Plex-Token": token})
    else:
        request = urllib.request.Request(f"{base}/Library/Refresh", data=b"", method="POST", headers={
            "Authorization": f'MediaBrowser Client="Tubesy", Device="Tubesy", DeviceId="tubesy", Version="1", Token="{token}"',
            "X-Emby-Token": token,
        })
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=15):
            pass
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError("Der Medienserver lehnt den API-Schlüssel ab") from exc
        raise ValueError(f"Der Medienserver antwortet mit Fehler {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise ValueError(f"Der Medienserver ist nicht erreichbar: {getattr(exc, 'reason', exc)}") from exc


def configured() -> tuple[str, str, str] | None:
    with SessionLocal() as db:
        s = app_settings.get(db, "media_server") or {}
    token = decrypt(s.get("token"))
    return (s["kind"], s["url"], token) if s.get("kind") and s.get("url") and token else None


async def _later() -> None:
    await asyncio.sleep(DELAY)
    target = await asyncio.to_thread(configured)
    if target:
        try:
            await asyncio.to_thread(refresh, *target)
            log.info("%s sucht nach neuen Videos", target[0])
        except ValueError as exc:
            log.warning("%s", exc)


def soon() -> None:
    """After a finished download; more of them within DELAY only move the scan back."""
    global _task
    if _task is not None and not _task.done():
        _task.cancel()
    _task = asyncio.create_task(_later())
