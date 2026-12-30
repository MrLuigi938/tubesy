"""Download queue: schedules queued rows onto yt-dlp subprocesses."""
import asyncio
import errno
import json
import logging
import os
import re
import secrets
import shutil
import time
from collections import deque
from collections.abc import Iterable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import config
from ..database import SessionLocal
from ..models import Download, Folder, KeptFile, User
from . import assist, browser, folders, lengths, mediaserver, notify, retry, sniffer, ytdlp
from . import settings as app_settings
from .cookies import parse as cookies_of
from .cookies import write as write_cookies_file
from .events import hub
from .netcheck import is_local, is_local_sync
from .proc import GROUP, kill_tree
from .sidecars import belongs_to, delete_with_sidecars, write_nfo
from .ytdlp import DEFAULT_TEMPLATE, FILE_PREFIX, META_PREFIX, POST_PREFIX, PROGRESS_PREFIX, PresetOptions, build_args

log = logging.getLogger("tubesy.downloads")

ACTIVE = ("downloading", "processing")
FINISHED = ("completed", "failed", "canceled")
_EMIT_INTERVAL = 0.5

_POSTPROCESSOR_LABELS = {
    "Merger": "Zusammenführen",
    "FFmpegMerger": "Zusammenführen",
    "ExtractAudio": "Audio extrahieren",
    "FFmpegExtractAudio": "Audio extrahieren",
    "EmbedThumbnail": "Thumbnail einbetten",
    "ThumbnailsConvertor": "Thumbnail umwandeln",
    "FFmpegThumbnailsConvertor": "Thumbnail umwandeln",
    "FFmpegMetadata": "Metadaten",
    "Metadata": "Metadaten",
    "EmbedSubtitle": "Untertitel einbetten",
    "SponsorBlock": "SponsorBlock",
    "ModifyChapters": "Kapitel anpassen",
    "VideoRemuxer": "Remuxen",
    "MoveFiles": "Verschieben",
}


_TURNED_AWAY = ("403", "forbidden")
# Wording of urllib3, curl and Python for a connection that broke or never came about.
_BROKEN = ("connection", "failed to resolve", "could not resolve", "getaddrinfo", "timed out", "timeout", "ssl", "recv failure", "send failure", "name_not_resolved")
_PAUSES = (2, 5, 10)
_BEFORE_DOWNLOAD = ("ThumbnailsConvertor", "SponsorBlock", "MetadataParser")


def is_broken(message: object) -> bool:
    """Whether an error is about the connection, not about the page."""
    text = str(message).lower()
    return "http error" not in text and any(word in text for word in _BROKEN)


def pause_before_next_try(tail: Iterable[str], tries: int) -> int | None:
    """Seconds to wait before a media address is tried again, None to give up on it.

    Broken connections deserve patience. A server that turns yt-dlp away gets one
    more try, as a browser.
    """
    errors = " ".join(line for line in tail if "ERROR" in line).lower()
    if is_broken(errors):
        return _PAUSES[tries - 1] if tries <= len(_PAUSES) else None
    return 0 if tries == 1 and any(word in errors for word in _TURNED_AWAY) else None


def user_root(user: User) -> Path:
    return config.DOWNLOAD_DIR / user.username


def safe_component(name: str, fallback: str = "Playlist") -> str:
    """Turns a playlist title into a folder name that is valid on SMB/NFS shares."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return (name[:120].rstrip(" .") or fallback)


def permission_hint() -> str:
    return (
        f"Keine Schreibrechte auf den Download-Ordner (Container läuft als UID {os.getuid()}, "
        f"GID {os.getgid()}). Auf der NAS den Ordner diesem Benutzer geben, z. B. "
        f"'chown -R {os.getuid()}:{os.getgid()} <ordner>', oder PUID/PGID anpassen."
    )


def download_dir_writable() -> bool:
    return os.access(config.DOWNLOAD_DIR, os.W_OK | os.X_OK)


def used_bytes(db: Session, user_id: int) -> int:
    total = (
        db.query(func.coalesce(func.sum(Download.file_size), 0))
        .filter(Download.user_id == user_id, Download.status == "completed")
        .scalar()
    )
    kept = db.query(func.coalesce(func.sum(KeptFile.file_size), 0)).filter(KeptFile.user_id == user_id).scalar()
    return int(total or 0) + int(kept or 0)


HIDDEN_ERROR = "Fehlgeschlagen – zum Lesen des Fehlers anzeigen"
DRM = "Das Video ist mit DRM verschlüsselt und lässt sich nicht herunterladen"
BOT_CHECK = "Die Seite verlangt eine Prüfung, ob ein Mensch davor sitzt. Versuche es erneut und bestätige sie im Fenster, das sich öffnet"
SILENT_CHECK = "Die Seite prüft im Hintergrund, ob ein Mensch davor sitzt, und lässt Tubesy nicht durch. Hier gibt es nichts zu bestätigen"
LOGIN_NEEDED = "Die Seite verlangt vermutlich eine Anmeldung. Hinterlege deine Cookies unter Konto → Cookies"
BROWSER_BROKEN = "Der Browser konnte nicht gestartet werden, und im Quelltext der Seite steht kein Video"
DISK_FULL = "Kein Speicherplatz mehr frei"
QUOTA_EXCEEDED = "Speicherkontingent würde überschritten"
NOTHING_FOUND = "Auf der Seite wurde kein Video gefunden – vermutlich lädt sie es erst per JavaScript"
UNREACHABLE = "Die Seite ist nicht erreichbar"
ADULT_AGE = 18

# What is withheld for hidden videos until they are revealed.
_HIDDEN_FIELDS = ("url", "video_id", "title", "uploader", "thumbnail", "playlist_title", "filename")


def as_utc(value: datetime | None) -> str | None:
    """ISO text with a time zone (SQLite drops it), so browsers show local time."""
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def serialize(d: Download, live: dict | None = None, reveal: bool = False) -> dict:
    """The download as the API returns it. For a hidden video, title, thumbnail and
    everything else that tells what it is stay out unless reveal is set."""
    data = {
        "id": d.id,
        "user_id": d.user_id,
        "username": d.user.username if d.user else None,
        "url": d.url,
        "video_id": d.video_id,
        "title": d.title,
        "uploader": d.uploader,
        "thumbnail": d.thumbnail,
        "duration": d.duration,
        "preset_name": d.preset_name,
        "mode": (d.options or {}).get("mode", "video"),
        "playlist_title": d.playlist_title,
        "playlist_index": d.playlist_index,
        "folder_id": d.folder_id,
        "folder_name": d.folder.name if d.folder else None,
        "subscription_id": d.subscription_id,
        "status": d.status,
        "progress": d.progress,
        "error": d.error,
        "filename": Path(d.file_path).name if d.file_path else None,
        "file_size": d.file_size,
        "created_at": as_utc(d.created_at),
        "started_at": as_utc(d.started_at),
        "finished_at": as_utc(d.finished_at),
        "speed": None,
        "eta": None,
        "downloaded_bytes": None,
        "total_bytes": None,
        "stage": None,
        "assist": False,  # the page waits for the user to answer a human check
        "hidden": d.hidden,
        "age_limit": d.age_limit,
        "protected": d.protected,
        "retry_at": as_utc(d.retry_at) if d.status == "failed" else None,
    }
    if live:
        data.update(live)
    if d.hidden and not reveal:
        data.update(dict.fromkeys(_HIDDEN_FIELDS))
        if d.error:  # yt-dlp's messages contain the video ID or the address
            data["error"] = HIDDEN_ERROR
    return data


def _inside(root: Path, relative: str) -> Path | None:
    path = (root / relative).resolve()
    return path if path.is_relative_to(root.resolve()) and path.is_file() else None


def resolve_file(d: Download) -> Path | None:
    """The finished file of a download, if it still exists inside the download
    folder or its media folder."""
    if not d.file_path or (d.folder_id and d.folder is None):
        return None
    return _inside(Path(d.folder.path) if d.folder else config.DOWNLOAD_DIR, d.file_path)


def delete_file(d: Download) -> None:
    """Deletes the file and an emptied playlist folder."""
    path = resolve_file(d)
    if path is None:
        return
    delete_with_sidecars(path)
    # Remove an emptied playlist folder, but never the user's root folder.
    folders.prune(path.parent, Path(d.folder.path) if d.folder else user_root(d.user))


def remove(db: Session, d: Download, delete_files: bool) -> None:
    """Takes a download out of the library (the caller commits). A file that stays
    on disk is remembered, so it keeps counting towards the quota."""
    if d.file_path:
        shared = db.query(Download.id).filter(
            Download.file_path == d.file_path, Download.folder_id.is_not_distinct_from(d.folder_id), Download.id != d.id).first()
        if shared is None and delete_files:
            delete_file(d)
        elif shared is None and resolve_file(d) is not None:
            db.add(KeptFile(user_id=d.user_id, file_path=d.file_path, folder_id=d.folder_id, file_size=d.file_size or 0))
    db.delete(d)
    db.flush()


def kept_files(db: Session, user_id: int | None = None) -> list[tuple[KeptFile, Path]]:
    """Files without a library entry; forgets those that are gone from the disk."""
    query = db.query(KeptFile)
    if user_id is not None:
        query = query.filter(KeptFile.user_id == user_id)
    out = []
    for k in query.all():
        folder = db.get(Folder, k.folder_id) if k.folder_id else None
        if folder is not None and not Path(folder.path).is_dir():
            continue  # the disk is only not there right now
        path = None if k.folder_id and folder is None else _inside(Path(folder.path) if folder else config.DOWNLOAD_DIR, k.file_path)
        if path is not None:
            out.append((k, path))
        else:
            db.delete(k)
    db.commit()
    return out


_naming = Lock()  # two downloads must not pick the same free name


def _free_name(target: Path) -> Path:
    n, candidate = 2, target
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


def put(src: Path, target: Path) -> Path:
    """Moves a file to target, or to a free name next to it. On another disk it is
    copied under a temporary name first; the original goes only after that."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".tubesy-{secrets.token_hex(6)}.part")
    copied = False
    try:
        try:
            os.rename(src, part)
        except OSError:
            copied = True
            shutil.copyfile(src, part)
        with _naming:
            target = _free_name(target)
            os.replace(part, target)
    except BaseException:
        if copied:
            part.unlink(missing_ok=True)
        elif part.exists():
            os.replace(part, src)
        raise
    if copied:
        src.unlink(missing_ok=True)
    return target


def deliver(out: Path, main: Path, home: Path) -> Path | None:
    """Moves everything yt-dlp produced from the working folder to the user's folder.

    An existing file is never replaced: the same video in another quality gets
    "(2)" added. Files appear under their final name only when they are complete,
    so media servers never see half a video. What belongs to the video follows its
    final name. Returns the new place of the main file."""
    moved = None
    files = sorted((p for p in out.rglob("*") if p.is_file()), key=lambda p: (p != main, p))
    for src in files:
        target = home / src.relative_to(out)
        extra = moved is not None and src.parent == main.parent and belongs_to(src, main)
        if extra:
            target = moved.with_name(moved.stem + src.name[len(main.stem):])
            if target.exists():  # from another version of the same video
                continue
        target = put(src, target)
        if src == main:
            moved = target
    return moved


class _Stopped(Exception):
    """The user canceled while no yt-dlp was running."""


def _num(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class DownloadManager:
    def __init__(self) -> None:
        self._procs: dict[int, asyncio.subprocess.Process | None] = {}
        self._meta: dict[int, dict] = {}  # what yt-dlp told about the video, for the .nfo
        self._tasks: set[asyncio.Task] = set()
        self._cancel_requested: set[int] = set()
        self._over_quota: set[int] = set()
        self._live: dict[int, dict] = {}
        self._owner: dict[int, int] = {}
        self._held = False
        self._event_loop: asyncio.AbstractEventLoop | None = None
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task | None = None

    # -- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        with SessionLocal() as db:
            # Anything that was running when the container stopped starts over.
            db.query(Download).filter(Download.status.in_(ACTIVE)).update(
                {"status": "queued", "progress": 0.0}, synchronize_session=False
            )
            db.commit()
        shutil.rmtree(config.TEMP_DIR, ignore_errors=True)
        config.TEMP_DIR.mkdir(parents=True, exist_ok=True)
        self._event_loop = asyncio.get_running_loop()
        self._loop_task = asyncio.create_task(self._loop())
        self.wake()

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
        for proc in self._procs.values():
            if proc:
                kill_tree(proc)
        for task in list(self._tasks):
            task.cancel()

    def _background(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def wake_threadsafe(self) -> None:
        if self._event_loop and not self._event_loop.is_closed():
            self._event_loop.call_soon_threadsafe(self._wake.set)

    @asynccontextmanager
    async def hold(self):
        """Starts no new downloads meanwhile (yt-dlp is being replaced)."""
        self._held = True
        try:
            yield
        finally:
            self._held = False
            self.wake()

    @property
    def idle(self) -> bool:
        return not self._procs

    def wake(self) -> None:
        self._wake.set()

    def live(self, download_id: int) -> dict | None:
        return self._live.get(download_id)

    # -- control -------------------------------------------------------------

    def cancel(self, download_id: int) -> bool:
        """Stops a running download. Returns False if it was not running."""
        if download_id not in self._procs:
            return False
        self._cancel_requested.add(download_id)
        proc = self._procs.get(download_id)
        if proc:
            kill_tree(proc)
        return True

    def cancel_user(self, user_id: int, db: Session) -> None:
        ids = [i for (i,) in db.query(Download.id).filter(Download.user_id == user_id, Download.id.in_(list(self._procs)))]
        for download_id in ids:
            self.cancel(download_id)

    # -- scheduling ----------------------------------------------------------

    async def _loop(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            try:
                self._fill_slots()
            except Exception:
                log.exception("Scheduler error")

    def _fill_slots(self) -> None:
        if self._held:
            return
        with SessionLocal() as db:
            cfg = app_settings.get_all(db)
            max_total = max(1, int(cfg["max_concurrent_downloads"]))
            max_user = max(1, int(cfg["max_concurrent_per_user"]))
            free = max_total - len(self._procs)
            if free <= 0:
                return

            per_user: dict[int, int] = {}
            for (uid,) in db.query(Download.user_id).filter(Download.id.in_(list(self._procs))):
                per_user[uid] = per_user.get(uid, 0) + 1

            queued = (
                db.query(Download.id, Download.user_id)
                .join(User, User.id == Download.user_id)
                .filter(Download.status == "queued", User.is_active.is_(True))
                .order_by(Download.created_at, Download.id)
                .all()
            )
            for download_id, uid in queued:
                if free <= 0:
                    break
                if per_user.get(uid, 0) >= max_user:
                    continue
                per_user[uid] = per_user.get(uid, 0) + 1
                free -= 1
                self._procs[download_id] = None  # reserve the slot before the task runs
                task = asyncio.create_task(self._run(download_id))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    # -- execution -----------------------------------------------------------

    async def _emit(self, d: Download) -> None:
        await hub.publish("download", serialize(d, self._live.get(d.id)), d.user_id)

    async def _run(self, download_id: int) -> None:
        temp = config.TEMP_DIR / str(download_id)
        db = SessionLocal()
        try:
            d = db.get(Download, download_id)
            if d is None or d.status != "queued":
                return
            user = d.user

            self._owner[download_id] = user.id
            quota = user.quota_bytes
            quota_left = None if quota is None else quota - used_bytes(db, user.id) - self._loading(user.id)
            if quota_left is not None and quota_left <= 0:
                d.status, d.error = "failed", "Speicherkontingent erreicht"
                d.finished_at = datetime.now(timezone.utc)
                db.commit()
                await self._emit(d)
                return

            if d.folder and not folders.writable(Path(d.folder.path)):  # better now than after the download
                raise folders.FolderError(f"Der Medienordner „{d.folder.name}“ ist nicht erreichbar oder nicht beschreibbar")
            home = user_root(user)
            if d.subfolder:
                home = home / d.subfolder
            try:
                home.mkdir(parents=True, exist_ok=True)
                temp.mkdir(parents=True, exist_ok=True)
            except PermissionError:
                d.status, d.error = "failed", permission_hint()
                d.finished_at = datetime.now(timezone.utc)
                db.commit()
                await self._emit(d)
                return

            prefix = f"{d.playlist_index:03d} - " if d.subfolder and d.playlist_index else ""
            opts = PresetOptions(**d.options)
            if d.folder:  # its name is made up when it is filed; the picture comes along
                opts, prefix = opts.model_copy(update={"media_server": True, "output_template": DEFAULT_TEMPLATE}), ""
            # yt-dlp finishes in the working folder; deliver() then finds a free name.
            out = temp / "out"
            out.mkdir(exist_ok=True)
            cookies = write_cookies_file(user.cookies, temp / "cookies.txt") if user.cookies else None
            args = build_args(opts, out, temp, d.url, prefix, impersonate=d.forced, cookies=cookies)

            d.status, d.progress, d.error = "downloading", 0.0, None
            d.started_at = datetime.now(timezone.utc)
            db.commit()
            self._live[download_id] = {"stage": "Startet"}
            await self._emit(d)

            output_file, tail, code = await self._attempt(d, args, temp, quota_left)
            stopped = download_id in self._cancel_requested or download_id in self._over_quota
            if d.forced and not stopped and (code != 0 or not output_file):
                output_file, tail, code = await self._force(d, opts, out, temp, prefix, quota_left)

            d.finished_at = datetime.now(timezone.utc)
            if download_id in self._over_quota:
                d.status, d.error = "failed", QUOTA_EXCEEDED
            elif download_id in self._cancel_requested:
                d.status, d.error = "canceled", None
            elif code == 0 and output_file and output_file.is_file():
                size = output_file.stat().st_size
                if quota is not None and used_bytes(db, user.id) + size > quota:
                    d.status, d.error = "failed", QUOTA_EXCEEDED
                else:
                    self._live[download_id] = {"stage": "Verschieben"}
                    await self._emit(d)
                    if d.folder:
                        final = await asyncio.to_thread(folders.file_away, d, output_file, d.folder, self._meta.get(d.id))
                        root = Path(d.folder.path)
                    elif opts.media_server and opts.mode == "video":
                        await asyncio.to_thread(write_nfo, output_file, d.title or output_file.stem, {**self._meta.get(d.id, {}), "duration": d.duration})
                    if not d.folder:
                        final, root = await asyncio.to_thread(deliver, out, output_file, home), config.DOWNLOAD_DIR
                    d.status, d.progress, d.attempts = "completed", 100.0, 0
                    d.file_path, d.file_size = str(final.relative_to(root)), size
            else:
                d.status = "failed"
                errors = [l.removeprefix("ERROR: ") for l in tail if l.startswith("ERROR:")]
                d.error = (errors[-1] if errors else (tail[-1] if tail else f"yt-dlp beendet mit Code {code}"))[:2000]
            if d.status == "failed" and app_settings.get(db, "auto_retry"):
                retry.schedule(d)
            db.commit()
            if d.status == "completed":
                mediaserver.soon()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Download %s crashed", download_id)
            db.rollback()
            d = db.get(Download, download_id)
            if d is not None:
                d.status, d.error = "failed", str(exc) if isinstance(exc, folders.FolderError) else f"Interner Fehler: {exc}"
                if isinstance(exc, PermissionError):
                    d.error = permission_hint()
                elif isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                    d.error = DISK_FULL
                d.finished_at = datetime.now(timezone.utc)
                db.commit()
        finally:
            self._procs.pop(download_id, None)
            self._meta.pop(download_id, None)
            self._cancel_requested.discard(download_id)
            self._over_quota.discard(download_id)
            self._live.pop(download_id, None)
            self._owner.pop(download_id, None)
            shutil.rmtree(temp, ignore_errors=True)
            try:
                d = db.get(Download, download_id)
                if d is not None:
                    await self._emit(d)
                    # Quiet while it will be tried again anyway.
                    if d.status == "completed" or (d.status == "failed" and d.retry_at is None):
                        self._background(notify.download_finished(download_id))
            finally:
                db.close()
            self.wake()

    async def _attempt(
        self, d: Download, args: list[str], temp: Path, quota_left: int | None
    ) -> tuple[Path | None, deque[str], int | None]:
        """Runs yt-dlp once; returns the file, the last output lines and the exit code."""
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=temp, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            limit=1024 * 1024, **GROUP,
        )
        self._procs[d.id] = proc
        if d.id in self._cancel_requested:
            kill_tree(proc)
        output_file, tail = await self._consume(d, proc, quota_left)
        await proc.wait()
        return output_file, tail, proc.returncode

    async def _force(
        self, d: Download, opts: PresetOptions, home: Path, temp: Path, prefix: str, quota_left: int | None
    ) -> tuple[Path | None, deque[str], int | None]:
        """yt-dlp could not handle the page: look for media on it ourselves and
        download what we find directly (the page goes along as referer)."""
        live = self._live[d.id]
        db = SessionLocal.object_session(d)
        allow_local = d.user.is_admin or app_settings.get(db, "allow_local_urls")
        own_cookies = cookies_of(d.user.cookies) if d.user.cookies else []
        reason = NOTHING_FOUND

        async def stage(text: str) -> None:
            live.update({"stage": text, "speed": None, "eta": None})
            await self._emit(d)

        async def ask(page, solved) -> bool:
            live["assist"] = True
            await stage("Bitte bestätige, dass du ein Mensch bist")
            try:
                return await assist.wait(d.id, d.user_id, page, solved, d.url)
            finally:
                live["assist"] = False
                await stage("Öffne die Seite im Browser")

        def name_after(title: str | None) -> None:
            if title and (not d.title or d.title == d.url):
                d.title = title
                db.commit()

        candidates: list[lengths.Candidate] = []
        frames: list[str] = []
        try:
            # 1. A real browser plays the page and we watch which streams it loads.
            if browser.available():
                await stage("Öffne die Seite im Browser")
                try:
                    cap = await self._or_cancel(d, browser.capture(
                        d.url, None if allow_local else is_local, own_cookies, ask))
                except _Stopped:
                    raise
                except Exception as exc:
                    log.warning("Download %s: Browser fehlgeschlagen: %s", d.id, exc)
                    if isinstance(exc, browser.LaunchError):
                        reason = BROWSER_BROKEN
                else:
                    if cap.unreachable:
                        reason = f"{UNREACHABLE}: {cap.unreachable}"
                    elif not cap.human_check:
                        name_after(cap.title)
                    frames += cap.frames
                    candidates += [
                        lengths.Candidate(m.url, m.referer or d.url, cap.user_agent, cap.cookies, m.duration, m.headers)
                        for m in cap.media[:8]
                    ]
                    if cap.drm:
                        reason = DRM
                    elif cap.human_check:
                        reason = BOT_CHECK
                    elif cap.silent_check and not cap.media:
                        reason = SILENT_CHECK
                    elif cap.login:
                        reason = LOGIN_NEEDED

            # 2. The page source: video tags, og:video, stream addresses in scripts and iframes.
            await stage("Suche Video auf der Seite")
            try:
                found = await self._or_cancel(d, asyncio.to_thread(
                    sniffer.sniff, d.url, None if allow_local else is_local_sync, own_cookies))
                name_after(found.title)
                frames += found.frames
                if found.login and reason == NOTHING_FOUND:
                    reason = LOGIN_NEEDED
                for media in found.candidates:
                    if allow_local or not await is_local(media):
                        candidates.append(lengths.Candidate(media, d.url, cookies=own_cookies))
            except _Stopped:
                raise
            except Exception as exc:
                log.warning("Download %s: Seite nicht lesbar: %s", d.id, exc)
                if not candidates and reason == NOTHING_FOUND:
                    reason = f"{UNREACHABLE}: {exc}" if is_broken(exc) and not browser.available() else f"{NOTHING_FOUND} ({exc})"

            # 3. Embedded players of sites that yt-dlp knows (YouTube, Vimeo ...).
            frames = [f for f in dict.fromkeys(frames) if allow_local or not await is_local(f)]
            for page in (await self._or_cancel(d, ytdlp.known_pages(frames)))[:3]:
                try:
                    info = await self._or_cancel(d, ytdlp.probe(page, 1, 45, d.user.cookies))
                except ytdlp.ProbeError:
                    continue
                if info["type"] == "video":
                    candidates.append(lengths.Candidate(page, d.url, duration=info.get("duration"), page=True))

            # 4. Measure them: ad clips and decoys must not win over the real video.
            if candidates:
                await stage("Prüfe gefundene Videos")
                candidates = await self._or_cancel(d, lengths.rank(candidates))
        except _Stopped:
            return None, deque(), 1

        tail: deque[str] = deque([f"ERROR: {reason}"])
        cookie_files: dict[int, Path] = {}
        for c in candidates[:4]:
            log.info("Download %s: versuche %s (%s s)", d.id, c.url, c.duration)
            cookies = None
            if c.cookies:
                key = id(c.cookies)
                if key not in cookie_files:
                    cookie_files[key] = browser.write_cookies(c.cookies, temp / f"cookies-{len(cookie_files)}.txt")
                cookies = cookie_files[key]
            elif d.user.cookies:
                cookies = write_cookies_file(d.user.cookies, temp / "cookies.txt")
            tries = 0
            while True:
                as_browser = tries % 2 == 1
                live.update({"stage": "Download"})
                args = build_args(opts, home, temp, c.url, prefix, referer=c.referer, title=None if c.page else d.title,
                                  user_agent=None if as_browser else c.user_agent, cookies=cookies,
                                  headers=c.headers, as_browser=as_browser)
                output_file, tail, code = await self._attempt(d, args, temp, quota_left)
                if code == 0 and output_file:
                    return output_file, tail, code
                if d.id in self._cancel_requested or d.id in self._over_quota:
                    return None, tail, 1
                tries += 1
                pause = pause_before_next_try(tail, tries)
                if pause is None:
                    break
                if pause:
                    await stage("Verbindung unterbrochen, neuer Versuch")
                    try:
                        await self._or_cancel(d, asyncio.sleep(pause))
                    except _Stopped:
                        return None, tail, 1
        if candidates and reason == DRM:
            tail = deque([f"ERROR: {DRM}"])
        return None, tail, 1

    def _stop_over_quota(self, d: Download, proc: asyncio.subprocess.Process) -> None:
        self._over_quota.add(d.id)
        kill_tree(proc)

    def _loading(self, user_id: int) -> int:
        """What the user's running downloads will take up, as far as known."""
        return int(sum(
            max(live.get("total_bytes") or 0, live.get("downloaded_bytes") or 0)
            for i, live in self._live.items() if self._owner.get(i) == user_id
        ))

    def move(self, download_ids: list[int], folder_id: int | None, series: str | None) -> None:
        """Files finished downloads into another folder, one after the other."""
        self._background(self._move(download_ids, folder_id, series))

    async def _move(self, download_ids: list[int], folder_id: int | None, series: str | None) -> None:
        def one(download_id: int) -> dict | None:
            with SessionLocal() as db:
                d = db.get(Download, download_id)
                folder = db.get(Folder, folder_id) if folder_id else None
                source = resolve_file(d) if d and d.status == "completed" else None
                if source is None or (folder_id and folder is None) or (d.folder_id == folder_id and (d.series or None) == series):
                    return None
                old_root = Path(d.folder.path) if d.folder else user_root(d.user)
                same = db.query(Download).filter(
                    Download.file_path == d.file_path, Download.folder_id.is_not_distinct_from(d.folder_id)).all()
                d.series = series
                final = folders.file_away(d, source, folder)
                for row in same:
                    row.file_path = str(final.relative_to(Path(folder.path) if folder else config.DOWNLOAD_DIR))
                    row.folder_id, row.series = folder_id, series
                db.commit()
                folders.prune(source.parent, old_root)
                db.expire_all()
                return serialize(db.get(Download, download_id))

        moved = False
        for download_id in download_ids:
            try:
                data = await asyncio.to_thread(one, download_id)
            except Exception as exc:
                log.warning("Download %s: Verschieben fehlgeschlagen: %s", download_id, exc)
                with SessionLocal() as db:
                    d = db.get(Download, download_id)
                    if d is not None:
                        await hub.publish("move_failed", {"id": d.id, "title": None if d.hidden else d.title, "error": str(exc)}, d.user_id)
                continue
            if data:
                moved = True
                await hub.publish("download", data, data["user_id"])
        if moved:
            mediaserver.soon()

    async def _or_cancel(self, d: Download, coro):
        """Awaits something that is not yt-dlp, but stops when the user cancels."""
        task = asyncio.ensure_future(coro)
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.3)
                if d.id in self._cancel_requested:
                    raise _Stopped
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def _apply_meta(self, d: Download, meta: dict) -> int | None:
        """Fills in what the check did not know (e.g. after "download anyway"),
        hides 18+ videos if the user wants that, and returns the expected size."""
        if not d.title or d.title == d.url:
            d.title = meta.get("title") or d.title
        d.uploader = d.uploader or meta.get("uploader") or meta.get("channel")
        d.thumbnail = d.thumbnail or meta.get("thumbnail")
        d.duration = d.duration or meta.get("duration")
        d.video_id = d.video_id or meta.get("id")
        d.upload_date = meta.get("upload_date") or d.upload_date
        age = meta.get("age_limit")
        if isinstance(age, int):
            d.age_limit = age
            if age >= ADULT_AGE and d.user.auto_hide_adult:
                d.hidden = True
        size = meta.get("filesize") or meta.get("filesize_approx")
        return int(size) if isinstance(size, (int, float)) else None

    async def _consume(
        self, d: Download, proc: asyncio.subprocess.Process, quota_left: int | None = None
    ) -> tuple[Path | None, deque[str]]:
        tail: deque[str] = deque(maxlen=40)
        output_file: Path | None = None
        streams: list[str] = []
        finished_bytes = 0.0  # earlier streams (video and audio are loaded one after the other)
        last_emit = 0.0
        live = self._live[d.id]
        db = SessionLocal.object_session(d)

        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            if not line:
                continue

            if line.startswith(PROGRESS_PREFIX):
                status, done, total, estimate, speed, eta, fmt = (line[len(PROGRESS_PREFIX):].split("|") + [""] * 7)[:7]
                if fmt not in streams:
                    streams.append(fmt)
                done_n, total_n = _num(done), _num(total) or _num(estimate)
                live.update({
                    "downloaded_bytes": done_n,
                    "total_bytes": total_n,
                    "speed": _num(speed),
                    "eta": _num(eta),
                    "stage": f"Download Stream {len(streams)}" if len(streams) > 1 else "Download",
                })
                if total_n and done_n is not None:
                    d.progress = round(min(100.0, done_n / total_n * 100), 1)
                if status == "finished":
                    d.progress = 100.0
                    finished_bytes += done_n or 0
                live["progress"] = d.progress
                if quota_left is not None and finished_bytes + (0 if status == "finished" else done_n or 0) > quota_left:
                    self._stop_over_quota(d, proc)
                # Some postprocessors (thumbnail conversion) run before the download starts.
                if d.status == "processing":
                    d.status = "downloading"
                    db.commit()
            elif line.startswith(POST_PREFIX):
                status, name = (line[len(POST_PREFIX):].split("|") + [""])[:2]
                # Thumbnails are converted before the download; ffmpeg then loads live
                # streams without any progress lines, so the stage must stay "Download".
                if status == "started" and (streams or name not in _BEFORE_DOWNLOAD):
                    if d.status != "processing":
                        d.status = "processing"
                        db.commit()
                    live.update({"stage": _POSTPROCESSOR_LABELS.get(name, name), "speed": None, "eta": None})
            elif line.startswith(META_PREFIX):
                try:
                    meta = json.loads(line[len(META_PREFIX):])
                except ValueError:
                    continue
                live["stage"] = "Download"
                self._meta[d.id] = meta
                expected = self._apply_meta(d, meta)
                db.commit()
                if quota_left is not None and expected and expected > quota_left:
                    self._stop_over_quota(d, proc)
                await self._emit(d)
                continue
            elif line.startswith(FILE_PREFIX):
                candidate = Path(line[len(FILE_PREFIX):]).resolve()
                if candidate.is_relative_to(config.TEMP_DIR):
                    output_file = candidate
                continue
            else:
                tail.append(line)
                continue

            now = time.monotonic()
            if now - last_emit >= _EMIT_INTERVAL:
                last_emit = now
                await self._emit(d)
        return output_file, tail


manager = DownloadManager()
