"""Media folders (see services/folders.py)."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import current_user
from ..models import Download, Folder, KeptFile, Subscription, User
from ..services import folders
from .maintenance import admin_session

router = APIRouter(tags=["media folders"])
admin = APIRouter(prefix="/api/admin/folders", tags=["admin"], dependencies=[Depends(admin_session)])


class FolderBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["movies", "series", "videos", "music"]
    path: str = Field(min_length=1, max_length=500)
    for_users: bool = False


@router.get("/api/folders")
def usable(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The folders the caller may send downloads to (without their paths)."""
    return [{"id": f.id, "name": f.name, "kind": f.kind} for f in folders.usable(db, user)]


def _out(db: Session, f: Folder) -> dict:
    return {**folders.info(f), "downloads": db.query(func.count(Download.id)).filter(Download.folder_id == f.id).scalar()}


def _save(db: Session, f: Folder, body: FolderBody) -> dict:
    try:
        path = folders.check_path(body.path)
    except folders.FolderError as exc:
        raise HTTPException(422, str(exc))
    if db.query(Folder).filter(Folder.path == path, Folder.id != (f.id or 0)).count():
        raise HTTPException(409, "Diesen Ordner gibt es schon in der Liste")
    f.name, f.kind, f.path, f.for_users = body.name.strip(), body.kind, path, body.for_users
    db.add(f)
    db.commit()
    return _out(db, f)


@admin.get("")
def list_folders(db: Session = Depends(get_db)):
    return [_out(db, f) for f in db.query(Folder).order_by(Folder.name)]


@admin.post("")
def create(body: FolderBody, db: Session = Depends(get_db)):
    return _save(db, Folder(), body)


@admin.put("/{folder_id}")
def update(folder_id: int, body: FolderBody, db: Session = Depends(get_db)):
    f = db.get(Folder, folder_id)
    if f is None:
        raise HTTPException(404, "Medienordner nicht gefunden")
    return _save(db, f, body)


@admin.delete("/{folder_id}")
def delete(folder_id: int, db: Session = Depends(get_db)):
    """Tubesy forgets the folder and the entries in it; all files stay."""
    f = db.get(Folder, folder_id)
    if f is None:
        raise HTTPException(404, "Medienordner nicht gefunden")
    if db.query(Subscription).filter(Subscription.folder_id == f.id).count():
        raise HTTPException(409, "Abos legen ihre Videos noch hier ab. Stelle sie zuerst um")
    if db.query(Download).filter(Download.folder_id == f.id, Download.status.in_(("queued", "downloading", "processing"))).count():
        raise HTTPException(409, "Es laufen noch Downloads in diesen Ordner")
    db.query(Download).filter(Download.folder_id == f.id).delete(synchronize_session=False)
    db.query(KeptFile).filter(KeptFile.folder_id == f.id).delete(synchronize_session=False)
    db.delete(f)
    db.commit()
    return {"ok": True}
