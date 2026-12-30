"""Backup and media server (administrators in the browser only, no API keys)."""
import asyncio
import shutil
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..database import SessionLocal, get_db
from ..deps import current_session
from ..models import Download, User, UserSession
from ..services import backup, crypt, mediaserver
from ..services import settings as app_settings
from ..services.downloads import ACTIVE, manager
from ..services.events import hub


def admin_session(sess: UserSession = Depends(current_session)) -> UserSession:
    if not sess.user.is_admin:
        raise HTTPException(403, "Nur für Administratoren")
    return sess


router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(admin_session)])


@router.get("/backup")
def download_backup():
    try:
        path = backup.create()
    except backup.BackupError as exc:
        raise HTTPException(400, str(exc))
    return FileResponse(
        path, filename=f"tubesy-backup-{date.today()}.zip", media_type="application/zip",
        headers={"Cache-Control": "no-store"}, background=BackgroundTask(shutil.rmtree, path.parent, ignore_errors=True),
    )


@router.post("/restore")
async def restore_backup(request: Request):
    """The body is the backup file itself."""
    path, size = backup.receive_path(), 0
    try:
        with open(path, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > backup.MAX_BYTES:
                    raise HTTPException(413, "Die Datei ist zu groß")
                f.write(chunk)
        async with manager.hold():
            if not manager.idle:
                raise HTTPException(409, "Es laufen noch Downloads. Warte, bis sie fertig sind, oder brich sie ab.")
            with SessionLocal() as db:
                users = [id_ for (id_,) in db.query(User.id)]
            try:
                await asyncio.to_thread(backup.restore, path)
            except backup.BackupError as exc:
                raise HTTPException(422, str(exc))
            with SessionLocal() as db:
                db.query(Download).filter(Download.status.in_(ACTIVE)).update({"status": "queued", "progress": 0.0}, synchronize_session=False)
                db.commit()
            for user_id in users:
                hub.disconnect_user(user_id)
    finally:
        path.unlink(missing_ok=True)
    return {"ok": True}


class MediaServerBody(BaseModel):
    kind: Literal["", "jellyfin", "emby", "plex"] = ""
    url: str = Field("", max_length=300)
    token: str | None = Field(None, max_length=300)  # None keeps the stored one

    @field_validator("url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        if v and not v.lower().startswith(("http://", "https://")):
            raise ValueError("Bitte eine gültige http(s)-URL angeben")
        return v

    @field_validator("token")
    @classmethod
    def _token(cls, v: str | None) -> str | None:
        if v is not None and (not v.isascii() or not v.isprintable() or '"' in v):
            raise ValueError("Ungültiger API-Schlüssel")
        return v


def _media_out(db: Session) -> dict:
    s = app_settings.get(db, "media_server") or {}
    return {"kind": s.get("kind", ""), "url": s.get("url", ""), "token_set": bool(s.get("token"))}


@router.get("/media-server")
def get_media_server(db: Session = Depends(get_db)):
    return _media_out(db)


@router.put("/media-server")
def put_media_server(body: MediaServerBody, db: Session = Depends(get_db)):
    old = app_settings.get(db, "media_server") or {}
    token = crypt.encrypt(body.token) if body.token else None
    # A stored key only stays with the server it was entered for.
    if token is None and (old.get("kind"), old.get("url")) == (body.kind, body.url):
        token = old.get("token")
    if body.kind and not (body.url and token):
        raise HTTPException(422, "Bitte Adresse und API-Schlüssel angeben")
    app_settings.update(db, {"media_server": {"kind": body.kind, "url": body.url, "token": token} if body.kind else None})
    return _media_out(db)


@router.post("/media-server/test")
async def test_media_server():
    target = await asyncio.to_thread(mediaserver.configured)
    if target is None:
        raise HTTPException(422, "Bitte Adresse und API-Schlüssel angeben")
    try:
        await asyncio.to_thread(mediaserver.refresh, *target)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"ok": True}
