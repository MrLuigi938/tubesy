"""Channel and playlist subscriptions: new videos are queued on their own.

Each check lists the newest entries with yt-dlp and queues the ones the
subscription has not seen yet. Seen videos are remembered, so a deleted
download is never fetched again.
"""
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, Field, model_validator

from ..database import SessionLocal
from ..models import Download, Folder, Preset, Subscription, SubscriptionSeen, User
from . import settings as app_settings
from . import ytdlp
from .downloads import ADULT_AGE, manager, safe_component, serialize
from .events import hub
from .netcheck import LOCAL_NOT_ALLOWED, is_local

log = logging.getLogger("tubesy.subscriptions")

# How many of the newest entries a check looks at.
CHECK_LIMIT = 50
# Playlists that grow at the end have to be read to the end.
LIST_LIMIT = 5000
NOT_A_LIST = "Kein Kanal und keine Playlist"
NO_PRESET = "Kein Preset gefunden"


class Filters(BaseModel):
    """Which new videos a subscription wants. Empty means everything."""

    include: str = Field("", max_length=300)  # words separated by commas, one has to be in the title
    exclude: str = Field("", max_length=300)  # none of these may be in the title
    min_minutes: int | None = Field(None, ge=1, le=1440)
    max_minutes: int | None = Field(None, ge=1, le=1440)
    skip_shorts: bool = False
    skip_live: bool = False

    @model_validator(mode="after")
    def _range(self):
        if self.min_minutes and self.max_minutes and self.min_minutes > self.max_minutes:
            raise ValueError("Die Mindestlänge ist größer als die Höchstlänge")
        return self

    def undecided(self, entry: dict) -> bool:
        """A stream or premiere that is not over: its length is unknown, and only
        afterwards the site tells a stream from a premiere."""
        return entry.get("live_status") in ("is_live", "is_upcoming") and bool(
            self.skip_live or self.min_minutes or self.max_minutes)

    def wants(self, entry: dict) -> bool:
        title = (entry.get("title") or "").casefold()
        include, exclude = ([w.strip().casefold() for w in text.split(",") if w.strip()] for text in (self.include, self.exclude))
        if include and not any(w in title for w in include) or any(w in title for w in exclude):
            return False
        if self.skip_shorts and "/shorts/" in entry["url"]:
            return False
        if self.skip_live and entry.get("live_status") in ("was_live", "post_live"):
            return False
        minutes = entry["duration"] / 60 if entry.get("duration") else None
        if minutes is None:
            return True  # better one too many than a video that silently never comes
        return not (self.min_minutes and minutes < self.min_minutes or self.max_minutes and minutes > self.max_minutes)


def oldest_first(url: str) -> bool:
    """YouTube playlists grow at the end; channels (and their upload lists, UU…)
    have the newest video on top."""
    parts = urlsplit(url)
    list_id = parse_qs(parts.query).get("list", [""])[0]
    return (parts.hostname or "").endswith("youtube.com") and bool(list_id) and not list_id.startswith("UU")


def entry_key(entry: dict) -> str:
    return (entry.get("video_id") or entry["url"])[:512]


def preset_for(db, sub: Subscription) -> Preset | None:
    """The subscription's preset, else the user's default, else the first global one."""
    for preset_id in (sub.preset_id, sub.user.default_preset_id):
        preset = db.get(Preset, preset_id) if preset_id else None
        if preset is not None and preset.user_id in (None, sub.user_id):
            return preset
    return db.query(Preset).filter(Preset.user_id.is_(None)).order_by(Preset.id).first()


def is_due(sub: Subscription, now: datetime) -> bool:
    if not sub.enabled:
        return False
    if sub.last_checked_at is None:
        return True
    last = sub.last_checked_at if sub.last_checked_at.tzinfo else sub.last_checked_at.replace(tzinfo=timezone.utc)
    return now - last >= timedelta(hours=sub.interval_hours)


def _fail(sub_id: int, message: str) -> None:
    with SessionLocal() as db:
        sub = db.get(Subscription, sub_id)
        if sub is not None:
            sub.last_checked_at = datetime.now(timezone.utc)
            sub.last_error = message[:2000]
            db.commit()


async def check(sub_id: int, backfill: int | None = None) -> int:
    """Queues the new videos of a subscription and returns how many.

    backfill is for the first check: the newest N videos are queued, all others
    only marked as known."""
    with SessionLocal() as db:
        sub = db.get(Subscription, sub_id)
        if sub is None:
            return 0
        url, user_id = sub.url, sub.user_id
        local_blocked = not sub.user.is_admin and not app_settings.get(db, "allow_local_urls")
        growing = oldest_first(url)
        limit = LIST_LIMIT if growing else CHECK_LIMIT
        options = {"cookies": sub.user.cookies} if sub.user.cookies else {}
    if local_blocked and await is_local(url):
        _fail(sub_id, LOCAL_NOT_ALLOWED)
        return 0
    try:
        info = await ytdlp.probe(url, limit, **options)
    except ytdlp.ProbeError as exc:
        _fail(sub_id, str(exc))
        return 0
    if info["type"] != "playlist":
        _fail(sub_id, NOT_A_LIST)
        return 0

    with SessionLocal() as db:
        sub = db.get(Subscription, sub_id)
        if sub is None:
            return 0
        seen = {key for (key,) in db.query(SubscriptionSeen.key).filter_by(subscription_id=sub.id)}
        filters = Filters(**(sub.filters or {}))
        new: list[dict] = []
        for n, entry in enumerate(info["entries"]):
            key = entry_key(entry)
            if growing and not sub.whole_list and n >= CHECK_LIMIT and key not in seen:
                # Not new, only never looked at by older versions.
                seen.add(key)
                db.add(SubscriptionSeen(subscription_id=sub.id, key=key))
            elif key not in seen and not filters.undecided(entry):
                seen.add(key)
                new.append(entry)
                db.add(SubscriptionSeen(subscription_id=sub.id, key=key))
        wanted = [e for e in new if filters.wants(e)]
        sub.whole_list = True
        if not growing:
            wanted.reverse()  # from here on the oldest comes first
        queue = wanted if backfill is None else wanted[max(0, len(wanted) - backfill):]
        preset = preset_for(db, sub)
        sub.last_checked_at = datetime.now(timezone.utc)
        sub.last_error = None if preset is not None or not queue else NO_PRESET
        rows = []
        if preset is not None:
            folder = safe_component(sub.title) if sub.own_folder else None
            target = sub.folder_id and db.get(Folder, sub.folder_id)
            for entry in queue:
                age = entry.get("age_limit")
                rows.append(Download(
                    user_id=sub.user_id, url=entry["url"], video_id=entry.get("video_id"),
                    title=entry.get("title") or entry["url"], uploader=entry.get("uploader"),
                    thumbnail=entry.get("thumbnail"), duration=entry.get("duration"),
                    preset_name=preset.name, options=preset.options, subscription_id=sub.id,
                    subfolder=folder, playlist_title=sub.title if sub.own_folder else None,
                    folder_id=target.id if target else None, series=sub.series if target else None,
                    playlist_index=entry.get("index") if target and growing else None,
                    hidden=sub.hidden or ((age or 0) >= ADULT_AGE and sub.user.auto_hide_adult), age_limit=age,
                ))
            db.add_all(rows)
        db.commit()
        out = [serialize(d) for d in rows]
    for data in out:
        await hub.publish("download", data, user_id)
    if out:
        manager.wake()
        log.info("Abo %s: %d neue Videos eingereiht", sub_id, len(out))
    return len(out)


async def check_due() -> None:
    """Checks every subscription whose interval has passed (called by the scheduler)."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        subs = db.query(Subscription).join(User).filter(Subscription.enabled.is_(True), User.is_active.is_(True))
        due = [s.id for s in subs if is_due(s, now)]
    for sub_id in due:
        try:
            await check(sub_id)
        except Exception:
            log.exception("Abo %s: Prüfung fehlgeschlagen", sub_id)
