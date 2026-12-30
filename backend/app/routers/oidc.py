"""Sign-in through identity providers, connecting accounts, and their administration."""
import logging
import re
import secrets
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config
from ..database import get_db
from ..deps import client_ip, current_session, require_admin, resolve_session
from ..models import NO_PASSWORD, OidcIdentity, OidcProvider, User, UserSession
from ..security import oidc_limiter
from ..services import oidc
from ..services import settings as app_settings
from .admin import _admin_count
from .auth import RESERVED, USERNAME_RE, start_session

log = logging.getLogger("tubesy.oidc")
router = APIRouter(prefix="/api", tags=["single sign-on"])

STATE_COOKIE = "tubesy_oidc"


def _base_url(db: Session, request: Request) -> str:
    return str(app_settings.get(db, "public_url") or "") or str(request.base_url).rstrip("/")


def _callback(db: Session, request: Request, slug: str) -> str:
    return f"{_base_url(db, request)}/api/auth/oidc/{slug}/callback"


def _provider(db: Session, slug: str) -> OidcProvider:
    p = db.query(OidcProvider).filter_by(slug=slug, enabled=True).one_or_none()
    if p is None:
        raise HTTPException(404, "Anmeldedienst nicht gefunden")
    return p


def _back(path: str, error: str | None = None) -> RedirectResponse:
    """To the interface; errors are shown there."""
    target = f"{path}{'&' if '?' in path else '?'}sso_error={quote(error)}" if error else path
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(STATE_COOKIE, path="/api/auth/oidc")
    return response


def _safe_next(value: str) -> str:
    """Only paths of this instance, never another site."""
    ok = value.startswith("/") and not value.startswith(("//", "/\\")) and not re.search(r"[\\\x00-\x1f]", value)
    return value if ok and len(value) <= 500 else "/"


def _remember_state(response: Response, request: Request, state: str) -> None:
    # Binds the sign-in to this browser: nobody can slip somebody else theirs.
    secure = config.COOKIE_SECURE == "true" or (config.COOKIE_SECURE == "auto" and request.url.scheme == "https")
    response.set_cookie(STATE_COOKIE, state, httponly=True, samesite="lax", secure=secure,
                        path="/api/auth/oidc", max_age=oidc.PENDING_TTL)


@router.get("/auth/oidc/{slug}/login")
def login(slug: str, request: Request, remember: bool = True, next: str = "/", db: Session = Depends(get_db)):
    """Sends the browser to the provider."""
    ip = client_ip(request)
    if oidc_limiter.blocked(ip):
        return _back("/login", "Zu viele Anmeldeversuche. Bitte später erneut versuchen.")
    oidc_limiter.hit(ip)
    provider = _provider(db, slug)
    try:
        url, state = oidc.begin(provider, _callback(db, request, slug), remember, _safe_next(next))
    except oidc.OidcError as exc:
        log.warning("Anmeldung über %s: %s", provider.name, exc)
        return _back("/login", str(exc))
    response = RedirectResponse(url, status_code=303)
    _remember_state(response, request, state)
    return response


@router.post("/account/oidc/{slug}/link")
def link(slug: str, request: Request, response: Response, sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    """Starts connecting the signed-in account with one at the provider."""
    provider = _provider(db, slug)
    try:
        url, state = oidc.begin(provider, _callback(db, request, slug), True, "/account", sess.user_id)
    except oidc.OidcError as exc:
        raise HTTPException(502, str(exc))
    _remember_state(response, request, state)
    return {"url": url}


@router.get("/auth/oidc/{slug}/callback")
def callback(slug: str, request: Request, code: str = "", state: str = "", error: str = "",
             error_description: str = "", db: Session = Depends(get_db)):
    """The provider sends the browser back here."""
    own_state = request.cookies.get(STATE_COOKIE, "")
    if not state or not secrets.compare_digest(own_state.encode(), state.encode()):
        return _back("/login", "Die Anmeldung ist abgelaufen oder gehört zu einem anderen Browser. Bitte erneut versuchen.")
    pending = oidc.take(state)
    if pending is None:
        return _back("/login", "Die Anmeldung ist abgelaufen oder gehört zu einem anderen Browser. Bitte erneut versuchen.")
    origin = "/account" if pending.link_user_id else "/login"
    provider = _provider(db, slug)
    if provider.id != pending.provider_id:
        return _back(origin, "Die Anmeldung gehört zu einem anderen Dienst")
    if error or not code:
        return _back(origin, f"{provider.name}: {(error_description or error or 'keine Antwort')[:200]}")
    try:
        claims = oidc.finish(provider, pending, code)
        if pending.link_user_id:
            sess = resolve_session(db, request.cookies.get(config.SESSION_COOKIE))
            if sess is None or sess.user_id != pending.link_user_id:
                raise oidc.OidcError("Bitte zuerst in Tubesy anmelden")
            _connect(db, provider, claims, sess.user)
            return _back("/account?sso=linked")
        user = _sign_in(db, provider, claims)
    except oidc.OidcError as exc:
        log.warning("Anmeldung über %s: %s", provider.name, exc)
        return _back(origin, str(exc))
    response = _back(pending.next)
    start_session(db, request, response, user, pending.remember)
    log.info("%s über %s angemeldet", user.username, provider.name)
    return response


def _label(claims: dict) -> str | None:
    return str(claims.get("preferred_username") or claims.get("email") or claims.get("name") or "")[:255] or None


def _check_groups(provider: OidcProvider, groups: set[str]) -> None:
    allowed = oidc.wanted_groups(provider.allowed_groups)
    # Whoever may administrate may also sign in.
    if allowed and not groups & (allowed | oidc.wanted_groups(provider.admin_group)):
        raise oidc.OidcError("Dein Konto ist für Tubesy nicht freigeschaltet (Gruppe fehlt)")


def _sync_role(db: Session, provider: OidcProvider, user: User, groups: set[str]) -> None:
    admins = oidc.wanted_groups(provider.admin_group)
    if not admins:
        return  # roles are managed in Tubesy
    role = "admin" if groups & admins else "user"
    if user.role == "admin" and role == "user" and _admin_count(db) <= 1:
        log.warning("%s bleibt Administrator: sonst gäbe es keinen mehr", user.username)
        return
    user.role = role


def _connect(db: Session, provider: OidcProvider, claims: dict, user: User) -> None:
    subject = str(claims["sub"])[:255]
    _check_groups(provider, oidc.groups_of(provider, claims))
    known = db.query(OidcIdentity).filter_by(provider_id=provider.id, subject=subject).one_or_none()
    if known is not None and known.user_id != user.id:
        raise oidc.OidcError(f"Dieses {provider.name}-Konto ist schon mit einem anderen Benutzer verknüpft")
    mine = db.query(OidcIdentity).filter_by(provider_id=provider.id, user_id=user.id).one_or_none()
    if mine is None:
        db.add(OidcIdentity(provider_id=provider.id, user_id=user.id, subject=subject, label=_label(claims)))
    else:
        mine.subject, mine.label = subject, _label(claims)
    db.commit()


def _sign_in(db: Session, provider: OidcProvider, claims: dict) -> User:
    subject, groups = str(claims["sub"])[:255], oidc.groups_of(provider, claims)
    _check_groups(provider, groups)
    identity = db.query(OidcIdentity).filter_by(provider_id=provider.id, subject=subject).one_or_none()
    if identity is None:
        user = _create(db, provider, claims, subject)
    else:
        user, identity.label = identity.user, _label(claims)
    if not user.is_active:
        raise oidc.OidcError("Dein Konto ist gesperrt")
    _sync_role(db, provider, user, groups)
    db.commit()
    return user


def _create(db: Session, provider: OidcProvider, claims: dict, subject: str) -> User:
    if not provider.auto_create:
        raise oidc.OidcError(
            f"Noch kein Tubesy-Konto mit {provider.name} verknüpft. Melde dich mit Passwort an und verknüpfe es unter Konto.")
    if db.query(User).count() == 0:
        raise oidc.OidcError("Bitte zuerst Tubesy einrichten")
    wish = str(claims.get("preferred_username") or str(claims.get("email") or "").partition("@")[0] or claims.get("name") or "")
    # The name is also the folder of the user, so the usual rules apply.
    username = re.sub(r"[^a-z0-9_.-]+", "-", wish.partition("@")[0].strip().lower()).strip("-._")[:32]
    if not USERNAME_RE.fullmatch(username) or username in RESERVED:
        raise oidc.OidcError(f"Aus „{wish[:40]}“ lässt sich kein Benutzername bilden (3–32 Zeichen: a–z, 0–9, . _ -)")
    if db.query(User).filter_by(username=username).count():
        raise oidc.OidcError(
            f"Den Benutzer „{username}“ gibt es schon. Gehört er dir, melde dich mit Passwort an und verknüpfe {provider.name} unter Konto.")
    quota_gb = app_settings.get(db, "default_quota_gb")
    user = User(
        username=username, email=str(claims.get("email") or "")[:255] or None, password_hash=NO_PASSWORD, role="user",
        quota_bytes=int(float(quota_gb) * 1024**3) if quota_gb else None,
    )
    db.add(user)
    try:
        db.flush()
        db.add(OidcIdentity(provider_id=provider.id, user_id=user.id, subject=subject, label=_label(claims)))
        db.flush()
    except IntegrityError:  # signed in twice at the same moment
        db.rollback()
        raise oidc.OidcError("Bitte noch einmal anmelden")
    log.info("Konto %s über %s angelegt", username, provider.name)
    return user


# -- the user's own connections ---------------------------------------------------

@router.get("/account/oidc")
def connections(sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    mine = {i.provider_id: i for i in db.query(OidcIdentity).filter_by(user_id=sess.user_id)}
    return [
        {"slug": p.slug, "name": p.name, "kind": p.kind, "linked": p.id in mine, "label": mine[p.id].label if p.id in mine else None}
        for p in db.query(OidcProvider).filter_by(enabled=True).order_by(OidcProvider.name)
    ]


@router.delete("/account/oidc/{slug}")
def disconnect(slug: str, sess: UserSession = Depends(current_session), db: Session = Depends(get_db)):
    rows = db.query(OidcIdentity).filter_by(user_id=sess.user_id).all()
    row = next((i for i in rows if i.provider.slug == slug), None)
    if row is None:
        raise HTTPException(404, "Nicht verknüpft")
    by_password = sess.user.has_password and (sess.user.is_admin or app_settings.get(db, "password_login"))
    if not by_password and len(rows) == 1:
        raise HTTPException(409, "Ohne Passwort ist das dein einziger Weg hinein. Lass dir zuerst ein Passwort setzen.")
    db.delete(row)
    db.commit()
    return {"ok": True}


# -- administration ----------------------------------------------------------------

class ProviderBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["authentik", "authelia", "keycloak", "pocketid", "zitadel", "google", "microsoft", "generic"] = "generic"
    issuer: str = Field(max_length=500)
    client_id: str = Field(min_length=1, max_length=255)
    client_secret: str | None = Field(None, max_length=500)  # None = keep
    scopes: str = Field("openid profile email", max_length=255)
    enabled: bool = True
    auto_create: bool = False
    allowed_groups: str = Field("", max_length=500)
    admin_group: str = Field("", max_length=255)
    groups_claim: str = Field("groups", min_length=1, max_length=64)

    @field_validator("name", "client_id", "client_secret", "allowed_groups", "admin_group", "groups_claim")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None

    @field_validator("issuer")
    @classmethod
    def _issuer(cls, v: str) -> str:
        v = oidc.clean_issuer(v)
        if not v.lower().startswith(("http://", "https://")):
            raise ValueError("Bitte eine gültige http(s)-URL angeben")
        return v

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, v: str) -> str:
        scopes = v.split()
        return " ".join(["openid", *(s for s in scopes if s != "openid")])


def _provider_out(db: Session, request: Request, p: OidcProvider) -> dict:
    fields = ("id", "slug", "name", "kind", "issuer", "client_id", "scopes", "enabled", "auto_create",
              "allowed_groups", "admin_group", "groups_claim")
    return {
        **{f: getattr(p, f) for f in fields}, "client_secret_set": bool(p.client_secret),
        "redirect_uri": _callback(db, request, p.slug), "users": db.query(OidcIdentity).filter_by(provider_id=p.id).count(),
    }


def _new_slug(db: Session, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:28] or "sso"
    slug, n = base, 2
    while db.query(OidcProvider).filter_by(slug=slug).count():
        slug, n = f"{base}-{n}", n + 1
    return slug


admin_only = [Depends(require_admin)]


@router.get("/admin/oidc", dependencies=admin_only)
def list_providers(request: Request, db: Session = Depends(get_db)):
    return {
        "base_url": _base_url(db, request),
        "items": [_provider_out(db, request, p) for p in db.query(OidcProvider).order_by(OidcProvider.name)],
    }


@router.post("/admin/oidc", dependencies=admin_only)
def create_provider(body: ProviderBody, request: Request, db: Session = Depends(get_db)):
    p = OidcProvider(slug=_new_slug(db, body.name), **body.model_dump())
    db.add(p)
    db.commit()
    return _provider_out(db, request, p)


@router.put("/admin/oidc/{provider_id}", dependencies=admin_only)
def update_provider(provider_id: int, body: ProviderBody, request: Request, db: Session = Depends(get_db)):
    p = db.get(OidcProvider, provider_id)
    if p is None:
        raise HTTPException(404, "Anmeldedienst nicht gefunden")
    if body.issuer.rstrip("/") != p.issuer.rstrip("/"):
        # Another issuer gives the same subjects to other people.
        if db.query(OidcIdentity).filter_by(provider_id=p.id).count():
            raise HTTPException(409, "Die Issuer-URL lässt sich nicht ändern, solange Konten verknüpft sind. Lege den Dienst neu an.")
    for key, value in body.model_dump().items():
        if key == "client_secret" and value is None:
            continue
        setattr(p, key, value or None if key == "client_secret" else value)
    db.commit()
    return _provider_out(db, request, p)


@router.delete("/admin/oidc/{provider_id}", dependencies=admin_only)
def delete_provider(provider_id: int, db: Session = Depends(get_db)):
    p = db.get(OidcProvider, provider_id)
    if p is None:
        raise HTTPException(404, "Anmeldedienst nicht gefunden")
    db.delete(p)
    db.commit()
    return {"ok": True}


@router.post("/admin/oidc/{provider_id}/test", dependencies=admin_only)
def test_provider(provider_id: int, db: Session = Depends(get_db)):
    """Asks the provider for its description – finds typos in the issuer address."""
    p = db.get(OidcProvider, provider_id)
    if p is None:
        raise HTTPException(404, "Anmeldedienst nicht gefunden")
    try:
        doc = oidc.discover(p.issuer, fresh=True)
    except oidc.OidcError as exc:
        raise HTTPException(502, str(exc))
    supported = doc.get("scopes_supported") or []
    return {"issuer": doc["issuer"], "missing_scopes": [s for s in p.scopes.split() if supported and s not in supported]}
