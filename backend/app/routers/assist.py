"""Window into Tubesy's browser while a page wants to know whether you are human."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ..deps import current_session
from ..models import UserSession
from ..services import assist

router = APIRouter(prefix="/api/downloads", tags=["downloads"])


class Event(BaseModel):
    type: Literal["move", "down", "up", "wheel", "text", "key", "reload", "done"]
    x: float = Field(0, ge=0, le=1)
    y: float = Field(0, ge=-2000, le=2000)
    text: str = Field("", max_length=200)


class Events(BaseModel):
    events: list[Event] = Field(max_length=200)


def _session(download_id: int, sess: UserSession = Depends(current_session)) -> assist.Session:
    s = assist.get(download_id, sess.user_id)
    if s is None:
        raise HTTPException(404, "Hier ist gerade nichts zu bestätigen")
    return s


@router.get("/{download_id}/assist")
async def picture(s: assist.Session = Depends(_session)):
    try:
        return Response(await assist.picture(s), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except Exception:  # the page is just loading or closing
        return Response(status_code=204)


@router.post("/{download_id}/assist")
async def act(body: Events, s: assist.Session = Depends(_session)):
    try:
        await assist.act(s, body.events)
    except Exception:
        raise HTTPException(409, "Die Seite lädt gerade neu, bitte noch einmal")
    return {"ok": True}
