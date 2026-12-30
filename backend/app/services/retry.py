"""Decides whether and when a failed download is tried again on its own.

Short outages, rate limits and sites that changed (fixed by the daily yt-dlp
update) go away by themselves; private, removed or unsupported videos do not.
Premieres and announced live streams wait until they are online.
"""
from datetime import datetime, timedelta, timezone

from ..models import Download

DELAYS = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=3), timedelta(hours=12), timedelta(hours=24))
UPCOMING_DELAY = timedelta(hours=3)
UPCOMING_MAX_AGE = timedelta(days=21)

_UPCOMING = ("premieres in", "premiere will begin", "live event will begin", "live event has not started", "will begin in")
_PERMANENT = (
    "unsupported url", "is not a valid url", "private video", "video unavailable", "video is unavailable",
    "no longer available", "has been removed", "been terminated", "copyright", "members-only", "join this channel",
    "confirm your age", "not available in your country", "not available from your location", "drm",
    "requested format is not available", "no video formats", "http error 404", "http error 410",
    # Our own messages: trying again changes nothing until somebody acts.
    "speicherkontingent", "keine schreibrechte", "kein speicherplatz", "auf der seite wurde kein video gefunden",
    "die seite verlangt", "die seite prüft im hintergrund", "der browser konnte nicht", "links zu lokalen adressen",
)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def schedule(d: Download, now: datetime | None = None) -> None:
    """Sets retry_at (and counts the attempt) for a download that just failed."""
    now = now or datetime.now(timezone.utc)
    error = (d.error or "").lower()
    d.retry_at = None
    if any(p in error for p in _UPCOMING):
        if now - _aware(d.created_at) < UPCOMING_MAX_AGE:
            d.retry_at = now + UPCOMING_DELAY
        return
    if any(p in error for p in _PERMANENT):
        return
    attempts = d.attempts or 0
    if attempts < len(DELAYS):
        d.retry_at = now + DELAYS[attempts]
        d.attempts = attempts + 1
