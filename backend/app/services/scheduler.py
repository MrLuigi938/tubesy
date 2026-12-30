"""Background jobs: subscriptions and retries every minute, clean-up rules hourly, yt-dlp daily."""
import asyncio
import logging
import time
from datetime import datetime, timezone

from .. import config
from ..database import SessionLocal
from ..models import Download, User
from . import cleanup, subscriptions, ytdlp
from .downloads import manager, serialize
from .events import hub

log = logging.getLogger("tubesy.scheduler")

TICK = 60
CLEANUP_EVERY = 3600
UPDATE_EVERY = 24 * 3600


async def retry_due() -> int:
    """Queues failed downloads whose waiting time is over."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        rows = (
            db.query(Download).join(User, User.id == Download.user_id)
            .filter(Download.status == "failed", Download.retry_at <= now, User.is_active.is_(True)).all()
        )
        for d in rows:
            d.status, d.progress, d.error, d.finished_at, d.retry_at = "queued", 0.0, None, None, None
        db.commit()
        out = [(serialize(d), d.user_id) for d in rows]
    for data, user_id in out:
        await hub.publish("download", data, user_id)
    if out:
        log.info("%d fehlgeschlagene Downloads werden erneut versucht", len(out))
        manager.wake()
    return len(out)


class Scheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._last_cleanup: float | None = None
        self._last_update = time.monotonic()

    def ytdlp_updated(self) -> None:
        self._last_update = time.monotonic()

    async def _update_ytdlp(self) -> None:
        """Once a day, but never while a download is using yt-dlp."""
        if not config.YTDLP_AUTO_UPDATE or time.monotonic() - self._last_update < UPDATE_EVERY or not manager.idle:
            return
        self.ytdlp_updated()  # also after a failure: next try tomorrow
        async with manager.hold():
            try:
                log.info("yt-dlp aktualisiert: %s", await ytdlp.self_update())
            except Exception as exc:  # offline or read-only image
                log.warning("yt-dlp-Update fehlgeschlagen: %s", exc)

    async def tick(self) -> None:
        await retry_due()
        await self._update_ytdlp()
        await subscriptions.check_due()
        if self._last_cleanup is None or time.monotonic() - self._last_cleanup >= CLEANUP_EVERY:
            self._last_cleanup = time.monotonic()
            await cleanup.run_rules()

    async def _loop(self) -> None:
        await asyncio.sleep(10)  # let the queue start first
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Hintergrundaufgabe fehlgeschlagen")
            await asyncio.sleep(TICK)

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()


scheduler = Scheduler()
