"""Media folders: where finished downloads are filed, like Sonarr and Radarr do.

An administrator names folders outside the download folder (usually those a media
server already watches). A download that goes there gets the name and place the
media server expects, and is no longer touched by the clean-up rules.
"""
import logging
import os
import re
import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Lock
import xml.etree.ElementTree as ET

from sqlalchemy.orm import Session

from .. import config
from ..models import Download, Folder, User
from .sidecars import belongs_to, clean, write_nfo

log = logging.getLogger("tubesy.folders")

KINDS = ("movies", "series", "videos", "music")
_filing = Lock()  # two downloads must not take the same episode number


class FolderError(ValueError):
    pass


def check_path(value: str) -> str:
    """The cleaned path, or a FolderError that says what is wrong with it."""
    path = Path(value.strip())
    if not path.is_absolute():
        raise FolderError("Bitte den vollständigen Pfad angeben, zum Beispiel /media/serien")
    path = path.resolve()
    if not path.is_dir():
        raise FolderError("Diesen Ordner gibt es für Tubesy nicht. Unter Docker muss er als Volume eingebunden sein")
    for own in (config.CONFIG_DIR.resolve(), config.DOWNLOAD_DIR.resolve()):
        if path.is_relative_to(own) or own.is_relative_to(path):
            raise FolderError("Der Ordner darf nicht im Download- oder Config-Ordner liegen und ihn nicht enthalten")
    if not writable(path):
        raise FolderError("Tubesy darf in diesen Ordner nicht schreiben. Prüfe die Rechte (PUID/PGID)")
    return str(path)


def writable(path: Path) -> bool:
    return path.is_dir() and os.access(path, os.W_OK | os.X_OK)


def usable(db: Session, user: User) -> list[Folder]:
    query = db.query(Folder).order_by(Folder.name)
    return query.all() if user.is_admin else query.filter(Folder.for_users.is_(True)).all()


def allowed(db: Session, user: User, folder_id: int | None) -> Folder | None:
    """The folder if the user may use it. None stands for their own area."""
    if folder_id is None:
        return None
    folder = db.get(Folder, folder_id)
    if folder is None or not (user.is_admin or folder.for_users):
        raise FolderError("Medienordner nicht gefunden")
    return folder


def _name(text: str | None, fallback: str) -> str:
    from .downloads import safe_component
    return safe_component(text or fallback, fallback)


def _day(d: Download) -> date:
    try:
        return datetime.strptime(d.upload_date or "", "%Y%m%d").date()
    except ValueError:
        # Stored in UTC; just after midnight that would still be yesterday.
        when = d.finished_at or d.created_at or datetime.now(timezone.utc)
        return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone().date()


def series_name(d: Download) -> str:
    title = d.series or d.playlist_title or d.uploader or "Videos"
    return re.sub(r" - (Videos|Shorts|Live)$", "", title)  # how YouTube names a channel's tabs


def _episode(d: Download, folder: Path) -> tuple[int, int]:
    """Season and episode: the place in a playlist, or else year and day. A number
    that another video has already is not given twice."""
    if d.playlist_index:
        season, wanted, more = 1, d.playlist_index, lambda n: max(taken, default=0) + 1
    else:
        day = _day(d)
        season, wanted = day.year, day.month * 100 + day.day
        more = lambda n: int(f"{wanted}{n}")  # noqa: E731 – 529, 5292, 5293 …
    taken = set()
    place = folder / f"Season {season:02d}"
    if place.is_dir():
        for p in place.iterdir():
            m = re.search(r" - S\d+E(\d+) - ", p.name)
            if m and not (d.video_id and f"[{d.video_id}]" in p.name):
                taken.add(int(m[1]))
    n, episode = 2, wanted
    while episode in taken:
        episode, n = more(n), n + 1
    return season, episode


def destination(d: Download, folder: Folder) -> Path:
    """Where the file belongs, without its extension."""
    root = Path(folder.path)
    title = _name(d.title, "Video")
    tag = f" [{_name(d.video_id, 'x')}]" if d.video_id else ""
    if folder.kind == "series":
        show = _name(series_name(d), "Videos")
        season, episode = _episode(d, root / show)
        return root / show / f"Season {season:02d}" / f"{show} - S{season:02d}E{episode:03d} - {title}{tag}"
    if folder.kind == "movies":
        name = f"{title} ({_day(d).year})"
        if (root / name).exists():
            name += tag or f" [{d.id}]"
        return root / name / name
    return root / _name(d.uploader, "Videos") / f"{title}{tag}"


def _old_nfo(main: Path) -> dict:
    """What an earlier .nfo knows and the database does not."""
    try:
        root = ET.parse(main.with_suffix(".nfo")).getroot()
    except (OSError, ET.ParseError):
        return {}
    return {"description": root.findtext("plot")}


def file_away(d: Download, main: Path, folder: Folder | None, meta: dict | None = None) -> Path:
    """Moves a finished file and what belongs to it to its folder and returns the
    new place. Never replaces a file; safe across disks."""
    from .downloads import put, user_root

    root = Path(folder.path) if folder else user_root(d.user)
    if folder and not writable(root):
        raise FolderError(f"Der Medienordner „{folder.name}“ ist nicht erreichbar oder nicht beschreibbar")
    siblings = [p for p in main.parent.iterdir() if p.is_file() and p != main and belongs_to(p, main)]
    meta = {**_old_nfo(main), **(meta or {})}
    with _filing:
        if folder:
            target = destination(d, folder)
        else:
            target = (root / d.subfolder if d.subfolder else root) / (
                _name(d.title, "Video") + (f" [{_name(d.video_id, 'x')}]" if d.video_id else ""))
        final = put(main, target.with_name(target.name + main.suffix))
    for p in siblings:
        place = final.with_name(final.stem + p.name[len(main.stem):])
        if p.suffix.lower() == ".nfo" and folder:
            p.unlink(missing_ok=True)  # written anew below
        elif not place.exists():
            put(p, place)
    if folder and folder.kind in ("movies", "series") and (d.options or {}).get("mode") != "audio":
        details = {"channel": d.uploader, "id": d.video_id, **{k: v for k, v in meta.items() if v}, "duration": d.duration,
                   "upload_date": _day(d).strftime("%Y%m%d")}
        write_nfo(final, d.title or final.stem, details, show=series_name(d) if folder.kind == "series" else None)
        if folder.kind == "series":
            _write_show(final.parent.parent, series_name(d))
    return final


def _write_show(folder: Path, title: str) -> None:
    path = folder / "tvshow.nfo"
    if not path.exists():
        root = ET.Element("tvshow")
        ET.SubElement(root, "title").text = clean(title)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def prune(folder: Path, root: Path) -> None:
    """Removes folders that became empty, but never the root itself."""
    root = root.resolve()
    while folder != root and folder.is_relative_to(root) and folder.is_dir():
        left = list(folder.iterdir())
        if [p.name for p in left] == ["tvshow.nfo"]:
            left[0].unlink(missing_ok=True)
        elif left:
            return
        folder.rmdir()
        folder = folder.parent


def info(folder: Folder) -> dict:
    path = Path(folder.path)
    ok = writable(path)
    return {"id": folder.id, "name": folder.name, "kind": folder.kind, "path": folder.path, "for_users": folder.for_users,
            "ok": ok, "free_bytes": shutil.disk_usage(path).free if ok else None}
