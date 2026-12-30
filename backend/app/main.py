import asyncio
import gzip
import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import config
from .database import SessionLocal
from .database import prepare as prepare_database
from .deps import api_key_from, current_user
from .models import Preset, User
from .routers import account, admin, auth, assist, downloads, feed, folders, maintenance, oidc, presets, stats, subscriptions, ws
from .routers.auth import validate_password, validate_username
from .security import hash_password
from .database import engine
from .services import ytdlp
from .services.crypt import encrypt_existing
from .services.downloads import manager
from .services.scheduler import scheduler
from .services.updates import checker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tubesy")

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _seed() -> None:
    with SessionLocal() as db:
        if db.query(Preset).filter(Preset.user_id.is_(None)).count() == 0:
            db.add_all(Preset(user_id=None, name=name, options=opts) for name, opts in ytdlp.BUILTIN_PRESETS)
        if config.ADMIN_USERNAME and config.ADMIN_PASSWORD and db.query(User).count() == 0:
            # The name is also the user's folder under /downloads, so the usual rules apply.
            try:
                username = validate_username(config.ADMIN_USERNAME)
                validate_password(config.ADMIN_PASSWORD)
            except ValueError as exc:
                log.error("ADMIN_USERNAME/ADMIN_PASSWORD ungültig (%s), Einrichtungsassistent wird angezeigt", exc)
            else:
                db.add(User(username=username, password_hash=hash_password(config.ADMIN_PASSWORD), role="admin"))
                log.info("Admin-Konto '%s' aus Umgebungsvariablen angelegt", username)
        db.commit()


async def _auto_update() -> None:
    try:
        log.info("yt-dlp aktualisiert: %s", await ytdlp.self_update())
        scheduler.ytdlp_updated()
    except Exception as exc:  # offline or read-only image: keep the bundled version
        log.warning("yt-dlp-Update fehlgeschlagen: %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.ensure_dirs()
    for column in prepare_database():
        log.info("Datenbank aktualisiert: Spalte %s ergänzt", column)
    encrypt_existing(engine)
    _seed()
    if config.YTDLP_AUTO_UPDATE:
        asyncio.create_task(_auto_update())
    await manager.start()
    checker.start()
    scheduler.start()
    yield
    scheduler.stop()
    checker.stop()
    await manager.stop()


app = FastAPI(title="Tubesy", version=config.VERSION, lifespan=lifespan, docs_url=None, openapi_url="/api/openapi.json", redoc_url=None)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    # CSRF: browsers cannot add custom headers to cross-site form posts, and a
    # cross-site fetch with one triggers a CORS preflight that we never allow.
    # Requests with an API key are authenticated by that key alone (never by the
    # cookie), so they need no CSRF header; browsers cannot add the key cross-site.
    if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/") and not api_key_from(request):
        if request.headers.get("x-requested-with") != "Tubesy":
            return JSONResponse({"detail": "CSRF-Prüfung fehlgeschlagen"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' https: data: blob:; media-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
    )
    return response


for module in (auth, oidc, account, feed, assist, maintenance, folders, downloads, presets, admin, stats, subscriptions, ws):
    app.include_router(module.router)
app.include_router(folders.admin)


@app.get("/api/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.get("/api/docs", include_in_schema=False)
def docs():
    """The page is part of the interface: nothing has to come from a CDN."""
    return RedirectResponse("/api-docs")


@app.get("/api/info", tags=["auth"])
def info(_user: User = Depends(current_user)):
    """Version for the footer and, when the check found one, the newer release."""
    return {"version": config.VERSION, "update": checker.update}


PACKED = {
    ".js": "text/javascript", ".css": "text/css", ".html": "text/html",
    ".svg": "image/svg+xml", ".json": "application/json", ".webmanifest": "application/manifest+json",
}


@lru_cache(maxsize=256)
def _packed(path: Path, _mtime: float) -> bytes:
    return gzip.compress(path.read_bytes(), 6)


async def _interface(request: Request, path: Path, cache: str) -> Response:
    """A file of the interface, compressed where it pays off.

    Only these files: videos need ranges, and answers with personal data stay
    uncompressed on purpose (their size would give away parts of the content).
    """
    headers = {"Cache-Control": cache}
    kind = PACKED.get(path.suffix)
    if kind is None:
        return FileResponse(path, headers=headers)
    headers["Vary"] = "Accept-Encoding"
    stat = path.stat()
    if stat.st_size < 1000 or "gzip" not in request.headers.get("accept-encoding", "").lower():
        return FileResponse(path, media_type=kind, headers=headers)
    body = await run_in_threadpool(_packed, path, stat.st_mtime)
    return Response(body, media_type=kind, headers={**headers, "Content-Encoding": "gzip"})


@app.exception_handler(StarletteHTTPException)
async def spa_fallback(request: Request, exc: StarletteHTTPException):
    """Serves the Svelte build; unknown non-API paths get index.html for client-side routing."""
    path = request.url.path
    if exc.status_code == 404 and request.method == "GET" and not path.startswith("/api/"):
        root = config.FRONTEND_DIR.resolve()
        candidate = (root / path.lstrip("/")).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            cache = "public, max-age=31536000, immutable" if "/_app/immutable/" in path else "no-cache"
            return await _interface(request, candidate, cache)
        index = root / "index.html"
        if index.is_file():
            return await _interface(request, index, "no-cache")
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
