"""Podcast feed: a user's finished audio downloads for any podcast app.

Podcast apps cannot sign in, so the address itself is the key. It is off until
the user asks for it and can be replaced at any time.
"""
import mimetypes
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import format_datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_session
from ..models import Download, User, UserSession
from ..security import new_token
from ..services import settings as app_settings
from ..services.downloads import resolve_file
from ..services.sidecars import clean

router = APIRouter(tags=["podcast feed"])

ITUNES = "http://www.itunes.com/dtds/podcast-1.0.dtd"
MAX_ITEMS = 300
ET.register_namespace("itunes", ITUNES)


def _base(db: Session, request: Request, token: str) -> str:
    root = str(app_settings.get(db, "public_url") or "") or str(request.base_url).rstrip("/")
    return f"{root}/api/feeds/{token}"


def _out(db: Session, request: Request, user: User) -> dict:
    return {"url": f"{_base(db, request, user.feed_token)}/podcast.xml" if user.feed_token else None}


@router.get("/api/account/feed")
def get_feed(request: Request, sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    return _out(db, request, sess.user)


@router.post("/api/account/feed")
def new_feed(request: Request, sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    """Turns the feed on, or gives it a new address (the old one stops working)."""
    sess.user.feed_token = new_token()
    db.commit()
    return _out(db, request, sess.user)


@router.delete("/api/account/feed")
def delete_feed(sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    sess.user.feed_token = None
    db.commit()
    return {"url": None}


def _owner(token: str, db: Session = Depends(get_db)) -> User:
    user = db.query(User).filter(User.feed_token == token, User.is_active.is_(True)).first()
    if user is None:
        raise HTTPException(404, "Nicht gefunden")
    return user


def _episodes(db: Session, user: User):
    """Hidden downloads never leave Tubesy."""
    rows = (
        db.query(Download)
        .filter(Download.user_id == user.id, Download.status == "completed", Download.hidden.is_(False))
        .order_by(Download.finished_at.desc())
    )
    return (d for d in rows if (d.options or {}).get("mode") == "audio")


def _type(name: str) -> str:
    kind = mimetypes.guess_type(name)[0] or ""
    return {"audio/mp4a-latm": "audio/mp4", "audio/x-flac": "audio/flac"}.get(kind, kind) or "application/octet-stream"


@router.api_route("/api/feeds/{token}/podcast.xml", methods=["GET", "HEAD"], include_in_schema=False)
def podcast(request: Request, user: User = Depends(_owner), db: Session = Depends(get_db)):
    base = _base(db, request, user.feed_token)
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    def add(parent, tag: str, text: object = None, **attributes: str):
        node = ET.SubElement(parent, tag, attributes)
        if text is not None:
            node.text = clean(text)
        return node

    add(channel, "title", f"Tubesy – {user.username}")
    add(channel, "link", base.split("/api/feeds/")[0])
    add(channel, "description", "Audio downloads from Tubesy")
    add(channel, f"{{{ITUNES}}}image", href=f"{base.split('/api/feeds/')[0]}/icon-512.png")
    add(channel, f"{{{ITUNES}}}block", "Yes")  # keeps it out of public directories
    count = 0
    for d in _episodes(db, user):
        path = resolve_file(d)
        if path is None:
            continue
        item = add(channel, "item")
        add(item, "title", d.title or path.stem)
        add(item, "guid", f"tubesy-{d.id}", isPermaLink="false")
        if d.uploader:
            add(item, f"{{{ITUNES}}}author", d.uploader)
        if d.finished_at:
            when = d.finished_at if d.finished_at.tzinfo else d.finished_at.replace(tzinfo=timezone.utc)
            add(item, "pubDate", format_datetime(when))
        if d.duration:
            add(item, f"{{{ITUNES}}}duration", int(d.duration))
        if (d.thumbnail or "").startswith("https://"):
            add(item, f"{{{ITUNES}}}image", href=clean(d.thumbnail))
        add(item, "enclosure", url=f"{base}/{d.id}/{quote(path.name)}", length=str(path.stat().st_size), type=_type(path.name))
        count += 1
        if count >= MAX_ITEMS:
            break
    body = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    return Response(body, media_type="application/rss+xml", headers={"Cache-Control": "private, no-cache"})


@router.api_route("/api/feeds/{token}/{download_id}/{name}", methods=["GET", "HEAD"], include_in_schema=False)
def episode(download_id: int, name: str, user: User = Depends(_owner), db: Session = Depends(get_db)):
    d = db.get(Download, download_id)
    allowed = d is not None and d.user_id == user.id and d.status == "completed" and not d.hidden
    path = resolve_file(d) if allowed and (d.options or {}).get("mode") == "audio" else None
    if path is None:
        raise HTTPException(404, "Nicht gefunden")
    return FileResponse(path, media_type=_type(path.name), headers={"Content-Security-Policy": "sandbox; default-src 'none'"})
